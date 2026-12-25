/**
 * 热更新（electron-updater + GitHub Releases）。
 *
 * 上一版这个文件是 60 行：`checkForUpdates` 里挂四个监听器、查一次，`downloadAndUpdate`
 * 与 `quitAndInstall` 谁都没 import —— 三条导出里两条是死代码，托盘那项「检查更新」
 * 发一条没人收的消息。所以整条链在这里重写，判据在 `updateRules.ts`（不 import electron，
 * 能被 `node --test` 直测）。
 *
 * 安装包是**一份**产物（壳 + Django 后端 + 便携 Python 运行时，见 `electron-builder.yml`
 * 的 extraResources），所以只有一条升级轨：换壳时后端与运行时一起换。不做运行时单独发版。
 *
 * 三条硬约束，顺序承重：
 *
 *   1. **装之前后端必须干净退出**。NSIS 覆盖安装要替换 `resources/` 下的文件，旧 daphne
 *      还活着就是文件占用 —— 装到一半失败。而 `stopBackend()` 是 fire-and-forget
 *      （`taskkill` 不等），所以停完还要**等端口真空出来**才许进安装器。
 *   2. **装完自动重启**。NSIS 不负责把应用拉回来：`oneClick: false` 下装完就结束了，
 *      用户眼前还是旧进程、旧后端，更新"成功"了却什么都没变。`relaunch` 排在
 *      `quitAndInstall` **之后**、`before-quit` **之前**，顺序反了要么被打断、要么根本
 *      到不了（进程已经退了）。用户正在关应用时不 relaunch：那一轮本来就要退出，安装器
 *      会接着装，下次启动自然是新版。
 *   3. **自动下载一天最多一次**（{@link shouldAutoDownload}）。`autoUpdater.autoDownload`
 *      交给上游就是"每次检查发现新版就整包下一次"，一天查四次 = 一天下三次整包。
 *
 * 另外两条从 magpie 抄来的、不涉及"多复杂"的口径：
 *   - **定时检查不看 `checkOnStartup`**。那个开关管的是"开机查一次"；应用挂在托盘里
 *     几天不重启是常态，只有开机检查的机器永远收不到中间发的那版。
 *   - **改间隔当场重排**。否则把 24 小时改成 30 分钟之后还得等一整天。
 *
 * dev 态（未打包）整条不装配：没有 `app-update.yml`，electron-updater 只会抛错，
 * 而"看得见但永远无效"的托盘条目比没有更糟。
 */
import { app, dialog } from 'electron';
import { autoUpdater, type ProgressInfo, type UpdateInfo } from 'electron-updater';
import { readFileSync, writeFileSync } from 'fs';
import net from 'net';
import path from 'path';

import { logLine } from './log';
import {
  feedForChannel,
  mirrorHost,
  normalizeCheckInterval,
  shouldAutoDownload,
  shouldRelaunchAfterInstall,
  type UpdatePrefs,
} from './updateRules';

// 偏好的形状与默认值住在 `updateRules.ts`（纯判据，node 可直测）；这里只消费。
export type { UpdatePrefs } from './updateRules';
export { UPDATE_PREF_DEFAULTS } from './updateRules';

/** 界面上能拿到的状态。`error` 带 message 供设置页与托盘直接显示。 */
export type UpdateState =
  | { kind: 'idle' }
  | { kind: 'checking' }
  | { kind: 'available'; version: string }
  | { kind: 'downloading'; percent: number }
  | { kind: 'ready'; version: string }
  | { kind: 'uptodate' }
  | { kind: 'error'; message: string };

export interface UpdaterOptions {
  /** 当前偏好（每次读都取最新 —— 设置页可能刚改过）。 */
  prefs: () => UpdatePrefs;
  /** 回收本壳 spawn 的后端。 */
  stopBackend: () => void;
  /** 把刚停掉的后端拉回来（只在安装中止路上用）。 */
  restartBackend: () => void;
  /** 后端端口，等它空出来才许进安装器。 */
  backendPort: () => number;
}

export interface Updater {
  state: () => UpdateState;
  onStateChange: (listener: (state: UpdateState) => void) => void;
  check: (source?: 'startup' | 'manual') => void;
  download: () => void;
  install: () => Promise<void>;
  /** 挂上定时检查（窗口起来之后调一次；幂等）。 */
  startPeriodicCheck: () => void;
  /** 改间隔时当场重排下一次。 */
  rescheduleIfRunning: () => void;
  /**
   * 把通道与镜像推到 electron-updater。
   *
   * 启动时调一次，设置页改完也调（`ipc.ts` 的 `save-app-config`）。幂等：同样的
   * 输入重复调只是重设同一个 provider。
   */
  applyPrefs: () => void;
  /**
   * 应用退出时给自动装留的一手。返回 true = 这一轮退出被安装借走，调用方不该再 quit。
   * 刻意**不用** electron-updater 的 `autoInstallOnAppQuit`：那个标志会在 quit 时直接
   * `quitAndInstall`，绕过"后端干净退出"与"等端口空出来"这两条。
   */
  onQuitAttempt: () => boolean;
}

/**
 * 上次自动下载的时间戳落盘。
 *
 * 必须落盘而不是只留内存：窗口是 24 小时，而升到新版就是一次重启 —— 只留内存的话
 * 升级当天重启后又算"今天还没下过"，于是又下一整包。存不下只丢节流，不打断用户。
 */
function fetchedFile(): string {
  return path.join(app.getPath('userData'), 'update-fetched.json');
}

function loadLastDownloadAt(): number | null {
  try {
    const raw = JSON.parse(readFileSync(fetchedFile(), 'utf8')) as Record<string, unknown>;
    return typeof raw.lastDownloadAt === 'number' ? raw.lastDownloadAt : null;
  } catch {
    return null;
  }
}

function saveLastDownloadAt(stamp: number): void {
  try {
    writeFileSync(fetchedFile(), JSON.stringify({ lastDownloadAt: stamp }), 'utf8');
  } catch (error) {
    logLine('updater', `自动下载节流时间没存下：${String(error)}`);
  }
}

const sleep = (ms: number): Promise<void> => new Promise((resolve) => setTimeout(resolve, ms));

/** 端口还能连上 = 后端还没死透。连不上（ECONNREFUSED / 超时）才算空。 */
function portBusy(port: number): Promise<boolean> {
  return new Promise((resolve) => {
    const socket = net.createConnection({ host: '127.0.0.1', port });
    const done = (value: boolean): void => {
      socket.destroy();
      resolve(value);
    };
    socket.setTimeout(300);
    socket.once('connect', () => done(true));
    socket.once('timeout', () => done(false));
    socket.once('error', () => done(false));
  });
}

async function waitForPortFree(port: number, timeoutMs: number): Promise<boolean> {
  const deadline = Date.now() + timeoutMs;
  for (;;) {
    if (!(await portBusy(port))) return true;
    if (Date.now() >= deadline) return false;
    await sleep(250);
  }
}

/**
 * 读安装包里的 `app-update.yml`（electron-builder 写进 `resources/` 的 publish 配置）。
 *
 * 为什么要读它：镜像只改下载域名，`owner` / `repo` 还得照旧。这两个值唯一的事实源是
 * 打包时生成的 yml —— 在代码里写死等于给通用层留硬编码。
 *
 * 为什么用正则不用 YAML 解析器：`js-yaml` 是 electron-updater 的传递依赖，不是本壳的
 * 直接依赖，import 它等于蹭别人的 node_modules。这个文件是 electron-builder 的
 * `serializeToYaml` 生成的**扁平**结构，取两个标量用正则够了。
 *
 * 读不到（dev 态、yml 坏了）返回 null：调用方据此**不调** `setFeedURL`，保留
 * electron-updater 自己的 `configOnDisk` 加载路径。
 */
function readAppUpdateConfig(): Record<string, unknown> | null {
  try {
    // `autoUpdater.app` 是 electron-updater 的 ElectronAppAdapter，`appUpdateConfigPath`
    // 是它算出来的：打包态 = `resources/app-update.yml`，dev 态 = 项目根 dev-app-update.yml。
    const file = (autoUpdater as unknown as { app?: { appUpdateConfigPath?: string } }).app
      ?.appUpdateConfigPath;
    if (!file) return null;
    const text = readFileSync(file, 'utf8');
    const pick = (key: string): string | undefined =>
      new RegExp(`^${key}\\s*:\\s*["']?([^"'\r\n]+?)["']?\\s*$`, 'm').exec(text)?.[1];
    const owner = pick('owner');
    const repo = pick('repo');
    return owner && repo ? { owner, repo } : null;
  } catch {
    return null;
  }
}

export function createUpdater(options: UpdaterOptions): Updater {
  let current: UpdateState = { kind: 'idle' };
  /** 装正在跑：挡住"退出触发的第二次装"（quitAndInstall 自己会走 quit 链）。 */
  let installing = false;
  /** 这一次装是不是**退出触发**的 —— 中止路要据此决定是否把退出交回去。 */
  let quitDriven = false;
  /** 定时检查的计时器。只存一个：改间隔先清后挂，不会叠出两条。 */
  let periodicTimer: NodeJS.Timeout | null = null;
  const listeners: ((state: UpdateState) => void)[] = [];

  const setState = (state: UpdateState): void => {
    current = state;
    for (const listener of listeners) listener(state);
  };

  // 两个自动档都恒关，自动下载由下面的 24 小时窗口接管（见文件头第 3 条）。
  autoUpdater.autoDownload = false;
  // 自动装走 onQuitAttempt → install()，理由见 Updater.onQuitAttempt。
  autoUpdater.autoInstallOnAppQuit = false;
  autoUpdater.logger = null; // 日志只走 log.ts 一个入口

  /**
   * 通道与镜像落到 electron-updater。
   *
   * **通道**（`channel`）：两档，只决定去 Release 里取哪个 feed，不是发版频率。
   * `beta` 收预发布（`allowPrerelease` 为真时 GitHub provider 才把 prerelease Release
   * 当候选；`beta.yml` 缺失回退 `latest.yml` 是 electron-updater 自己的行为）。
   * 设 `autoUpdater.channel` 会顺带把 `allowDowngrade` 置 true（`AppUpdater.js` 的
   * channel setter），所以从 `beta` 切回 `stable` 能降回正式版 —— 想要的。
   *
   * **镜像**（`mirror`）：GitHub provider 的下载域名来自 `githubUrl(options)` =
   * `${protocol}://${host}`（`builder-util-runtime/out/publishOptions.js`），`host`
   * 支持自定义（`publishOptions.d.ts` 的 `host` / `protocol`）。所以镜像 = 换下载域名，
   * **自动更新也走镜像**，不是只影响手动下载。
   *
   * 代价必须写清楚：非 github.com 的 host 会让 `computeGithubBasePath()` 加 `/api/v3`
   * 前缀，并去读 `{mirror}/{owner}/{repo}/releases.atom`（`GitHubProvider.js` 的
   * `getLatestVersion`）。所以镜像必须是 **GitHub Enterprise 兼容代理**：要提供
   * `/api/v3/repos/.../releases/latest`、`releases.atom`、`releases/download/...` 三条。
   * 只镜像静态文件的 CDN 用不了。
   *
   * 空镜像**不调** `setFeedURL`：那会绕开 `app-update.yml`，而 owner/repo 只在 yml 里。
   * 所以「从镜像切回直连」要重启一次才生效（`setFeedURL` 一旦调过，clientPromise
   * 就钉住了，`configOnDisk` 不会再被读）。
   */
  const applyPrefs = (): void => {
    const prefs = options.prefs();
    const feed = feedForChannel(prefs.channel);
    autoUpdater.channel = feed.channel;
    autoUpdater.allowPrerelease = feed.allowPrerelease;

    const mirror = mirrorHost(prefs.mirror);
    if (mirror === null) return;
    const config = readAppUpdateConfig();
    if (config === null) {
      logLine('updater', '读不到 app-update.yml：镜像这次没接上（自动更新仍直连 GitHub）');
      return;
    }
    const owner = typeof config.owner === 'string' ? config.owner : '';
    const repo = typeof config.repo === 'string' ? config.repo : '';
    if (!owner || !repo) {
      logLine('updater', 'app-update.yml 里没有 owner/repo：镜像这次没接上');
      return;
    }
    autoUpdater.setFeedURL({
      provider: 'github',
      owner,
      repo,
      host: mirror.host,
      protocol: mirror.protocol,
    });
    logLine('updater', `更新下载走镜像 ${mirror.protocol}://${mirror.host}`);
  };

  applyPrefs();

  /**
   * 排下一次定时检查。
   *
   * `unref()`：计时器不该把进程钉在内存里。正在下载 / 已下载好时跳过这一拍
   * （`ready` 那条会在下次启动装上）。
   */
  const scheduleNextCheck = (): void => {
    if (periodicTimer !== null) clearTimeout(periodicTimer);
    periodicTimer = setTimeout(() => {
      periodicTimer = null;
      if (current.kind === 'ready' || current.kind === 'downloading') {
        logLine('updater', `定时检查跳过：当前状态 ${current.kind}`);
      } else {
        void autoUpdater.checkForUpdates().catch((error) => {
          logLine('updater', `定时检查失败：${String(error).slice(0, 160)}`);
        });
      }
      scheduleNextCheck();
    }, normalizeCheckInterval(options.prefs().checkIntervalMinutes) * 60_000);
    periodicTimer.unref?.();
  };

  autoUpdater.on('checking-for-update', () => setState({ kind: 'checking' }));

  autoUpdater.on('update-available', (info: UpdateInfo) => {
    logLine('updater', `发现新版本 ${info.version}`);
    setState({ kind: 'available', version: info.version });
    const prefs = options.prefs();
    const auto = shouldAutoDownload({
      autoDownload: prefs.autoDownload,
      alreadyReady: current.kind === 'ready',
      lastDownloadAt: loadLastDownloadAt(),
      now: Date.now(),
    });
    if (!auto) return;
    logLine('updater', `自动下载（24 小时窗口已过）：${info.version}`);
    // 时间戳**在发起之前**写：一个必然失败的环境（断网）否则会在每轮检查后重试一次。
    saveLastDownloadAt(Date.now());
    void autoUpdater.downloadUpdate().catch((error) => {
      logLine('updater', `自动下载失败：${String(error).slice(0, 160)}`);
    });
  });

  autoUpdater.on('update-not-available', () => {
    logLine('updater', `已是最新版本（${app.getVersion()}）`);
    setState({ kind: 'uptodate' });
  });

  autoUpdater.on('download-progress', (progress: ProgressInfo) => {
    setState({ kind: 'downloading', percent: Math.round(progress.percent) });
  });

  autoUpdater.on('update-downloaded', (info: UpdateInfo) => {
    logLine('updater', `更新包下载完成：${info.version}`);
    setState({ kind: 'ready', version: info.version });
  });

  // **失败读数的唯一主人**：electron-updater 在 reject 之前先 emit('error')，
  // 调用方的 .catch 再报一次就是同一次失败两条日志。
  autoUpdater.on('error', (error) => {
    const message = String(error?.message ?? error).slice(0, 200);
    logLine('updater', `更新流程报错：${message}`);
    setState({ kind: 'error', message });
  });

  /**
   * 中止安装：复位旗子、落读数、按档位收尾。
   *
   * 中止路必然落在"后端已停"之后 ⇒ 手点那一档必须把后端拉回来，否则修一个文件占用
   * 换来一个"应用活着但连不上后端"；退出触发那一档直接把退出交回应用
   * （`onQuitAttempt` 那时 kind 已是 error，判 false，走普通收尾，不死循环）。
   */
  const abortInstall = (reason: string): void => {
    installing = false;
    logLine('updater', `安装已中止：${reason}`);
    setState({ kind: 'error', message: reason });
    dialog.showErrorBox('更新已中止', reason);
    if (quitDriven) {
      quitDriven = false;
      app.quit();
    } else {
      options.restartBackend();
    }
  };

  const doInstall = async (): Promise<void> => {
    if (installing) return;
    installing = true;

    // 约束 1：后端先停，再等端口真空出来（taskkill 是 fire-and-forget）。
    options.stopBackend();
    const port = options.backendPort();
    if (!(await waitForPortFree(port, 10_000))) {
      abortInstall(`端口 ${port} 上仍有应答：后端没退干净，已中止更新（强装会撞上文件占用）。`);
      return;
    }

    // 约束 2：装完自动重启。relaunch 必须排在 quitAndInstall 之前 —— 它会把当前
    // 进程换成新装的 exe，排在后面就执行不到了。两个参都是 true：isSilent 走 `/S`
    // （这个包是 oneClick:false，false 会弹 NSIS 向导拦住"退出时自动装"），
    // isForceRunAfter 让安装器自己把新版拉起来，与下面的 relaunch 互为兜底。
    if (shouldRelaunchAfterInstall({ installed: true, quitting: quitDriven })) {
      logLine('updater', '安装完成后自动重启');
      app.relaunch();
    }
    const version = current.kind === 'ready' ? current.version : '?';
    logLine('updater', `进入安装：quitAndInstall（版本 ${version}）`);
    autoUpdater.quitAndInstall(true, true);
  };

  return {
    state: () => current,
    onStateChange: (listener) => listeners.push(listener),
    check: (source = 'manual') => {
      logLine('updater', `检查更新（${source}）`);
      void autoUpdater.checkForUpdates().catch((error) => {
        // 只记日志：状态与报错由上面那个 'error' 监听器认领。
        logLine('updater', `检查更新失败（${source}）：${String(error).slice(0, 160)}`);
      });
    },
    download: () => {
      logLine('updater', '手动下载更新');
      void autoUpdater.downloadUpdate().catch((error) => {
        logLine('updater', `下载更新失败：${String(error).slice(0, 160)}`);
      });
    },
    install: doInstall,
    startPeriodicCheck: () => {
      if (periodicTimer !== null) return; // 幂等
      scheduleNextCheck();
      logLine('updater', `定时检查已挂：每 ${options.prefs().checkIntervalMinutes} 分钟一次`);
    },
    rescheduleIfRunning: () => {
      if (periodicTimer !== null) scheduleNextCheck();
    },
    applyPrefs,
    onQuitAttempt: () => {
      const prefs = options.prefs();
      if (!prefs.autoInstallOnQuit || current.kind !== 'ready' || installing) return false;
      const version = current.kind === 'ready' ? current.version : '?';
      logLine('updater', `退出时自动装（版本 ${version}）`);
      // 旗子必须在 doInstall() 之前置：它的开头是同步的，中止可能发生在第一个 await
      // 之后，而 abortInstall 要读到正确的档位。
      quitDriven = true;
      void doInstall();
      return true;
    },
  };
}

/** dev 态判定（`index.ts` 用）。未打包 = 没有 app-update.yml，整条不接。 */
export const updaterAvailable = (): boolean => app.isPackaged && process.platform === 'win32';
