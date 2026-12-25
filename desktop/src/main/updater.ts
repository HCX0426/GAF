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
 *      还活着就是文件占用 —— 装到一半失败。`stopBackend()` 会等进程树回收，仍再
 *      **等端口真空出来**才许进安装器，防止系统尚未及时释放端口。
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
 * 两条与"数据回滚"有关的口径：
 *   - **还原快照要停后端**。和安装同一条红线：库被 daphne 握着的时候覆盖文件，
 *     写进去的可能是半截页，还原比不还原更糟。
 *   - **还原前先给当前库留一份**。还原是"退回升级前"，但用户点它的时候，库里可能
 *     已经有升级后新增的数据 —— 不给这份留副本，还原就成了不可撤销的删数据。
 *     留副本失败就中止还原，别赌。
 *
 * dev 态（未打包）整条不装配：没有 `app-update.yml`，electron-updater 只会抛错，
 * 而"看得见但永远无效"的托盘条目比没有更糟。
 */
import { app, dialog } from 'electron';
import { autoUpdater, type ProgressInfo, type UpdateInfo } from 'electron-updater';
import {
  copyFileSync,
  existsSync,
  mkdirSync,
  readFileSync,
  readdirSync,
  rmSync,
  statSync,
  writeFileSync,
} from 'fs';
import net from 'net';
import path from 'path';

import { logLine } from './log';
import {
  allowDowngradeForChannel,
  feedForChannel,
  isRestorableSnapshot,
  mirrorFeed,
  normalizeCheckInterval,
  shouldAutoDownload,
  shouldRelaunchAfterInstall,
  snapshotDirName,
  snapshotTimeFromName,
  snapshotsToEvict,
  type UpdateSnapshotInfo,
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
  /** 盘上现存的升级快照，新的在前。没升级过就是空表。 */
  snapshots: () => UpdateSnapshotInfo[];
  /**
   * 把库退回某一份升级快照。
   *
   * 走的是与安装同一条红线：停后端 → 等端口真空 → **给当前库留副本** → 覆盖 →
   * 重启后端。返回 `{ ok: true }` 表示库已经换好、后端在回来的路上；失败带上原因，
   * 由界面原样显示（不静默 —— 还原失败还当成功，用户会以为数据回来了）。
   */
  restoreSnapshot: (name: string) => Promise<{ ok: boolean; message?: string }>;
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

/** 升级前快照放在 `userData` 旁边，不放进 `GAF_DATA_DIR` 里面 —— 否则会被下一次快照递归复制。 */
export function snapshotRoot(): string {
  return path.join(path.dirname(app.getPath('userData')), 'GAF-update-snapshots');
}

/**
 * 最近一份升级快照的库文件路径；没有快照返回 null。
 *
 * 导出给启动失败那条路用（`index.ts`）：升级完 `migrate` 挂掉时，用户眼前只有
 * 一句「数据库初始化失败」，而唯一能救他的动作是「把这份文件拷回 `userData`」。
 * 路径必须由代码算出来，不能让用户自己去翻目录。
 */
export function latestSnapshotDb(): string | null {
  const root = snapshotRoot();
  let names: string[];
  try {
    names = readdirSync(root).filter((entry) => entry.startsWith('snapshot-')).sort();
  } catch {
    return null;
  }
  const newest = names.at(-1);
  if (!newest) return null;
  const db = path.join(root, newest, 'db.sqlite3');
  return existsSync(db) ? db : null;
}

/**
 * 装之前把库复制一份。
 *
 * 为什么必须做：新包的 `migrate` 会改表结构，而 Django 的迁移**没有数据回退**。升级完
 * 打不开旧数据时，用户唯一的出路就是这一份文件。所以这条不是"锦上添花"，是安装的前置
 * 条件之一 —— 复制失败就中止升级，别赌。
 *
 * 只复制 `db.sqlite3`：媒体、截图、日志都在同一个 `GAF_DATA_DIR` 下，但它们的体量
 * 随使用无限增长，整目录复制会让"点更新"变成"等几分钟"。迁移只碰库，回滚只需要库。
 *
 * 用 `copyFileSync` 而不是 `sqlite3.backup()`：调用点在 `stopBackend()` **之前**，
 * 此时库还在被 daphne 用着。SQLite 在 WAL 模式下单文件复制可能拿到不一致的快照，
 * 所以顺序改成**先停后端再复制**（见 `doInstall` 的注释），停完库文件是静的。
 *
 * 复制失败**抛错**（由 `doInstall` 接住中止），不返回 null —— 与"没有库所以不用备份"
 * 是两件事：全新机器还没 migrate 过，那时 `db.sqlite3` 不存在，属于合法跳过。
 */
function snapshotDatabase(): string | null {
  const dataDir = app.getPath('userData');
  const dbPath = path.join(dataDir, 'db.sqlite3');
  if (!existsSync(dbPath)) {
    logLine('updater', '升级快照跳过：库里还没有 db.sqlite3（首次安装尚未建库）');
    return null;
  }
  const root = snapshotRoot();
  const name = snapshotDirName(new Date());
  const dest = path.join(root, name);
  mkdirSync(dest, { recursive: true });
  copyFileSync(dbPath, path.join(dest, 'db.sqlite3'));

  const all = readdirSync(root)
    .filter((entry) => entry.startsWith('snapshot-'))
    .sort();
  for (const doomed of snapshotsToEvict(all, name)) {
    rmSync(path.join(root, doomed), { recursive: true, force: true });
    logLine('updater', `升级快照已裁：${doomed}（只留最近两份，刚写的那份永远不删）`);
  }
  logLine('updater', `升级快照已写：${dest}（升级后打不开旧数据就从这里还原 db.sqlite3）`);
  return dest;
}

/** 盘上现有的快照，新的在前。读不到目录（从没升级过）就是空表，不是错误。 */
function listSnapshots(): UpdateSnapshotInfo[] {
  const root = snapshotRoot();
  let names: string[];
  try {
    names = readdirSync(root).filter((entry) => entry.startsWith('snapshot-'));
  } catch {
    return [];
  }
  return names
    .map((name): UpdateSnapshotInfo => {
      let size = 0;
      try {
        size = statSync(path.join(root, name, 'db.sqlite3')).size;
      } catch {
        /* 只有目录没有库（复制中途断电）：size 留 0，界面标成不可还原 */
      }
      return { name, at: snapshotTimeFromName(name), size };
    })
    .sort((a, b) => (a.name < b.name ? 1 : a.name > b.name ? -1 : 0));
}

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
   * **镜像**（`mirror`）：非空时换 **GenericProvider** —— 清单读 `<prefix>/<channel>.yml`、
   * 安装包读 `<prefix>/` + 清单里的 `path`，只要求镜像把 Release 资产原样铺在一个目录下。
   * 为什么不换 GitHubProvider 的 `host`：那会走 `computeGithubBasePath()` 的 `/api/v3`
   * 前缀并去读 `releases.atom`（企业版服务端形状），静态镜像过不了这一关。形状推导与
   * 代价（没有 Release Notes）写在 `updateRules.normalizeMirror()`，这里不重复。
   *
   * **直连那档不调 `setFeedURL`**：保留安装包里 `app-update.yml` 的默认值（owner/repo
   * 只在那里，写死等于给通用层留硬编码）。代价是「从镜像切回直连」要重启一次才生效 ——
   * `setFeedURL` 一旦调过，`clientPromise` 就钉住了，`configOnDisk` 不会再被读。
   */
  const applyPrefs = (): void => {
    const prefs = options.prefs();
    const feed = feedForChannel(prefs.channel);
    autoUpdater.channel = feed.channel;
    autoUpdater.allowPrerelease = feed.allowPrerelease;
    autoUpdater.allowDowngrade = allowDowngradeForChannel(feed.channel, app.getVersion());

    const mirror = mirrorFeed(prefs.mirror);
    if (mirror.provider === 'generic') {
      autoUpdater.setFeedURL({ provider: 'generic', url: mirror.url });
      logLine('updater', `更新下载走镜像 ${mirror.url}`);
    }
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

    // 约束 1：后端先停，再等端口真空出来。
    options.stopBackend();
    const port = options.backendPort();
    if (!(await waitForPortFree(port, 10_000))) {
      abortInstall(`端口 ${port} 上仍有应答：后端没退干净，已中止更新（强装会撞上文件占用）。`);
      return;
    }

    // 约束 1.5：库快照。**排在停后端之后**是有原因的 —— 停之前 daphne 还握着库，
    // 复制出来可能是不一致的半截文件。停完之后库是静的，`copyFileSync` 才等于快照。
    // 复制失败就中止：这一次升级没有回滚路径，不该放行。
    try {
      snapshotDatabase();
    } catch (error) {
      abortInstall(`升级前数据库快照失败，已中止更新：${String(error).slice(0, 160)}`);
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

  /**
   * 还原到某份升级快照。
   *
   * 四步的顺序都是承重的：
   *   1. 停后端、等端口空 —— 与安装同一条红线，库被握着时覆盖只会写出半截页；
   *   2. **给当前库留一份** —— 还原前库里可能已有升级后新增的数据，不留副本这次
   *      还原就不可撤销。留副本失败就中止，宁可不动；
   *   3. 覆盖 `userData/db.sqlite3`；
   *   4. 把后端拉回来（`restartBackend`）—— 用户在设置页点按钮，期待的是"点完能用"，
   *      不是"点完自己去重开应用"。
   *
   * 名字只认清单里的：渲染进程传什么都可能，`../../..` 拼进来就是任意文件覆盖。
   */
  const restoreSnapshot = async (name: string): Promise<{ ok: boolean; message?: string }> => {
    const available = listSnapshots().filter((s) => s.size > 0).map((s) => s.name);
    if (!isRestorableSnapshot(available, name)) {
      return { ok: false, message: `找不到这份快照（${name}），可能已被新升级挤掉。` };
    }
    if (installing) {
      return { ok: false, message: '正在安装更新，等它装完再还原。' };
    }
    const src = path.join(snapshotRoot(), name, 'db.sqlite3');

    options.stopBackend();
    const port = options.backendPort();
    if (!(await waitForPortFree(port, 10_000))) {
      options.restartBackend();
      return { ok: false, message: `端口 ${port} 上仍有应答：后端没退干净，已中止还原。` };
    }

    let savedCurrent: string | null;
    try {
      savedCurrent = snapshotDatabase();
    } catch (error) {
      options.restartBackend();
      return {
        ok: false,
        message: `还原前没能给当前数据留副本，已中止（当前库没动）：${String(error).slice(0, 160)}`,
      };
    }

    try {
      copyFileSync(src, path.join(app.getPath('userData'), 'db.sqlite3'));
    } catch (error) {
      options.restartBackend();
      const backup = savedCurrent ? `当前数据已留在 ${savedCurrent}。` : '';
      return { ok: false, message: `还原失败，库没换：${String(error).slice(0, 160)}${backup}` };
    }

    logLine(
      'updater',
      `已还原到 ${name}${savedCurrent ? `（还原前的数据留在 ${savedCurrent}）` : ''}`,
    );
    options.restartBackend();
    return { ok: true };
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
    snapshots: () => listSnapshots(),
    restoreSnapshot,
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
