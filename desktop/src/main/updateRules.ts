/**
 * 更新链的纯判据。electron 接线在 `updater.ts`。
 *
 * 为什么不写进 `updater.ts`：那个文件 import electron，node 直跑就崩，而这里每条
 * 判据恰好是 tsc 守不住的那类（类型全对、行为分错档，编译器看不出来）。抽成不依赖
 * electron 的独立模块，`node --test` 就能直接跑（见 `desktop/test/update-rules.test.mjs`）。
 *
 * ⚠ 本模块**只放判据**，不放文案的最终拼装、不放下载与安装动作。
 */

/**
 * 定时检查的合法间隔（分钟）。与 magpie 设置页同档：30 分钟 / 1 / 6 / 24 小时。
 *
 * 默认 6 小时：GAF 一天发不了几个版，而一次检查要问 GitHub（未登录 60 次/小时按 IP
 * 共享）。30 分钟档留给「刚发了版，想看另一台机器什么时候收到」。
 */
export const UPDATE_CHECK_INTERVALS: readonly number[] = [30, 60, 360, 1440];

/** 白名单收窄：认不出的值（含坏文件里的字符串）一律回 6 小时。 */
export function normalizeCheckInterval(value: unknown): number {
  return typeof value === 'number' && UPDATE_CHECK_INTERVALS.includes(value) ? value : 360;
}

/** 自动下载的日节流窗口：开着的机器一天最多自己下一次（magpie 同款）。 */
export const AUTO_DOWNLOAD_WINDOW_MS = 24 * 60 * 60 * 1000;

/**
 * 本机读哪个 feed。**两档**，与 rolecard-agent 的 `UpdaterChannel` 同名同义。
 *
 * 通道不是发版频率，是本机读哪个 feed。electron-updater 的 channel 只决定去 Release
 * 资产里取哪个 `<channel>.yml`（`util.js` 的 `getChannelFilename`）。GAF 的 feed 是
 * GitHub Releases 的 `latest.yml`，所以：
 *
 *   - `stable` → `latest.yml`，不认预发布
 *   - `beta`   → 收预发布。GitHub provider 下 `allowPrerelease` 为真才会把 prerelease
 *                Release 当候选；`beta.yml` 不存在时 electron-updater 的 GitHub provider
 *                自己回退 `latest.yml`（`GitHubProvider.js` 里 catch 住 404 后
 *                `fetchData(getDefaultChannelName())`）——那是上游行为，本模块**不**实现回退
 *
 * 为什么不学 magpie 的 `stable` / `daily` / `every` 三档：那三档要发布链真的产出
 * `daily.yml` / `every.yml` 才有意义，而本仓 `electron-builder.yml` 只产出 `latest.yml`、
 * `release.yml` 也只上传 `latest.yml`。照抄过来就是**三个名字一个行为**，纯误导。
 *
 * "stable 一周一次" 那种节流是**发版方的事**（CI 的 tag 策略），本机实现不了也不该
 * 假装实现 —— 这里只决定读哪个文件。
 */
export type UpdateChannel = 'stable' | 'beta';

export const UPDATE_CHANNELS: readonly UpdateChannel[] = ['stable', 'beta'];

/**
 * 认不出的值一律回 `stable`：坏文件不许把用户拐进预发布通道。
 *
 * 老配置文件里可能存着已删掉的 `daily` / `every`（三档时代的残留），它们**不是**报错
 * 条件，静默落回 `stable` 即可 —— 用户不需要知道历史档位存在过。
 */
export function normalizeChannel(value: unknown): UpdateChannel {
  return typeof value === 'string' && (UPDATE_CHANNELS as readonly string[]).includes(value)
    ? (value as UpdateChannel)
    : 'stable';
}

/**
 * 通道 → `autoUpdater.channel` 与 `allowPrerelease`。
 *
 * 直接返回 electron-updater 认的两个字段，接线层照抄即可。改 `channel` 会顺带把
 * `allowDowngrade` 置 true（`AppUpdater.js` 的 channel setter），所以切回 `stable`
 * 能把从 `beta` 装上的预发布版降回正式版 —— 这是想要的，不是副作用。
 */
export function feedForChannel(channel: UpdateChannel): {
  channel: 'latest' | 'beta';
  allowPrerelease: boolean;
} {
  return channel === 'stable'
    ? { channel: 'latest', allowPrerelease: false }
    : { channel, allowPrerelease: true };
}

/**
 * 下载镜像前缀 → GitHub provider 能吃的 `host` / `protocol`。
 *
 * **只接受纯 origin**（`https://mirror.example.com`），带路径的返回 null。理由：镜像
 * 是拼进 `githubUrl()` 的 `${protocol}://${host}`（`builder-util-runtime/publishOptions.js`），
 * 之后的 `/owner/repo/releases/...` 由 provider 自己拼。带路径的前缀会被 `new URL()`
 * 丢掉路径段，静默拼出错误的下载地址 —— 宁可判无效。
 *
 * 不接受 `file:`：那是让本地文件冒充更新源。接受 `http:` 是因为局域网镜像可能没 TLS，
 * 但校验仍由 `latest.yml` 的 sha512 兜底。
 */
export function mirrorHost(mirror: string): { host: string; protocol: 'http' | 'https' } | null {
  const trimmed = mirror.trim();
  if (!trimmed) return null;
  let url: URL;
  try {
    url = new URL(trimmed);
  } catch {
    return null;
  }
  if (url.protocol !== 'http:' && url.protocol !== 'https:') return null;
  if (!url.hostname) return null;
  // pathname 至少要有一个 `/`，除此之外非空就是带了路径 → 拼不进 provider，判无效。
  if (url.pathname !== '/' || url.search || url.hash) return null;
  return { host: url.host, protocol: url.protocol === 'http:' ? 'http' : 'https' };
}

/**
 * 收窄镜像前缀。空串 = 直连 GitHub（默认）。
 *
 * 只认 `http(s)://` 且无路径的 origin；其余（`file:`、`ftp:`、带路径、乱码）一律回
 * 空串。空串时接线层**不调** `setFeedURL`，保留安装包里 `app-update.yml` 的默认值。
 */
export function normalizeMirror(value: unknown): string {
  if (typeof value !== 'string') return '';
  const trimmed = value.trim();
  if (!trimmed) return '';
  const parsed = mirrorHost(trimmed);
  return parsed === null ? '' : trimmed;
}

/**
 * 用户能改的三档。
 *
 * 为什么分三档而不是一个总开关：三件事的打扰程度差着量级 —— 检查只发一个只读请求，
 * 下载占带宽与磁盘（整包，含 Python 运行时），装会**杀掉正在用的应用**。
 * 一个开关管三件事，等于"我允许它开机查一下"顺手买下了"它会自己重启我的程序"。
 *
 * 默认值：开机查一次开、自动下载关、退出时自动装开。自动装默认开是因为它不打扰
 * （用户已经在关应用了），而"下完就装"从来不做 —— 那会在用户干活时把应用重启掉。
 */
export interface UpdatePrefs {
  /** 开机静默查一次。 */
  checkOnStartup: boolean;
  /** 查到新版就自己下载（仍受 24 小时窗口限制）。 */
  autoDownload: boolean;
  /** 已下载好的更新在退出时自动装上（仍走后端干净退出 + 自动重启）。 */
  autoInstallOnQuit: boolean;
  /** 定时检查间隔（分钟），合法值见 {@link UPDATE_CHECK_INTERVALS}。 */
  checkIntervalMinutes: number;
  /** 读哪个 feed，见 {@link UpdateChannel}。 */
  channel: UpdateChannel;
  /** 下载镜像前缀（纯 origin），空串 = 直连 GitHub。 */
  mirror: string;
}

export const UPDATE_PREF_DEFAULTS: UpdatePrefs = {
  checkOnStartup: true,
  autoDownload: false,
  autoInstallOnQuit: true,
  checkIntervalMinutes: 360,
  channel: 'stable',
  mirror: '',
};

/**
 * 收窄更新偏好。
 *
 * 配置文件是浅合并，老文件里的 `updates` 一旦存在就会整块覆盖默认值 —— 缺键变成
 * `undefined`，而 `undefined` 在 `if (!prefs.autoInstallOnQuit)` 里是假，于是"开着
 * 自动装"被静默改成永久关。所以每个键逐个兜底，间隔再过一遍白名单。
 */
export function normalizeUpdatePrefs(raw: unknown): UpdatePrefs {
  const source = (raw && typeof raw === 'object' ? raw : {}) as Record<string, unknown>;
  const flag = (key: 'checkOnStartup' | 'autoDownload' | 'autoInstallOnQuit'): boolean =>
    typeof source[key] === 'boolean' ? (source[key] as boolean) : UPDATE_PREF_DEFAULTS[key];
  return {
    checkOnStartup: flag('checkOnStartup'),
    autoDownload: flag('autoDownload'),
    autoInstallOnQuit: flag('autoInstallOnQuit'),
    checkIntervalMinutes: normalizeCheckInterval(source.checkIntervalMinutes),
    channel: normalizeChannel(source.channel),
    mirror: normalizeMirror(source.mirror),
  };
}

export interface AutoDownloadInput {
  autoDownload: boolean;
  /** 已经拿着下载好的包在等重启 —— 再下一次只是白耗带宽。 */
  alreadyReady: boolean;
  /** 上次**真正开始下载**的时间戳（毫秒）。从没下过是 null。 */
  lastDownloadAt: number | null;
  now: number;
}

/**
 * 自动下载要不要在这一拍就开始。
 *
 * 为什么必须节流：`autoUpdater.autoDownload` 交给上游时是「每次检查发现新版就整包下一次」。
 * GAF 的包是「壳 + Python 运行时」两份（运行时上百 MB），一天查 4 次、上游一天发 3 版
 * = 一天下三次整包。magpie 的口径是「一天最多自己下一次，中间的检查只显示'有新版'」。
 * 用户手点「下载更新」**不受**这个窗口限制 —— 只有自动那一档受限。
 *
 * 时间戳必须落盘：升到新版会重启，只留内存的话窗口清零，「升级当天又下一次」正是
 * 节流要防的形状。
 */
export function shouldAutoDownload(input: AutoDownloadInput): boolean {
  if (!input.autoDownload || input.alreadyReady) return false;
  if (input.lastDownloadAt === null) return true;
  return input.now - input.lastDownloadAt >= AUTO_DOWNLOAD_WINDOW_MS;
}

/**
 * 一次检查发现的新版里，哪些能升、哪些不能。
 *
 * GAF 的安装包是**一份**产物：Electron 壳 + Django 后端 + 便携 Python 运行时打进同一个
 * NSIS 安装器（`electron-builder.yml` 的 extraResources）。运行时装在壳内，所以
 * `electron-updater` 换壳时把运行时一起换了 —— 不需要、也不该再单独发一套运行时。
 *
 * 记下这条是因为上一版设计曾是「壳与运行时各自发版、各自下载、切指针」：那份方案
 * 要求每个运行时单独打 tag、单独传 Release，还要处理「新运行时起不来回退」的指针
 * 状态机。用户的口径是「单机自用、别太复杂」，双轨的维护成本远超收益，已合并回单轨。
 *
 * 相等不算新：拿 `>` 不用 `!==`，回退版本（用户手动装了旧包）不该被当成「有更新」。
 */
export interface VersionDecisionInput {
  current: string;
  remote: string | null;
}

/** 要不要装这一版。 */
export type VersionDecision = boolean;

/** 把 `v1.2.3` / `1.2.3-beta.1` 拆成可比数字。认不出返回 null —— 认不出就不升级。 */
export function parseVersion(raw: string): number[] | null {
  const core = raw.trim().replace(/^v/i, '').split(/[-+]/)[0];
  const parts = core.split('.');
  if (parts.length === 0) return null;
  const out: number[] = [];
  for (const part of parts) {
    if (!/^\d+$/.test(part)) return null;
    out.push(Number(part));
  }
  return out;
}

/** a 严格大于 b；任一认不出返回 false。 */
export function isNewer(a: string | null, b: string): boolean {
  if (a === null) return false;
  const left = parseVersion(a);
  const right = parseVersion(b);
  if (left === null || right === null) return false;
  const len = Math.max(left.length, right.length);
  for (let i = 0; i < len; i += 1) {
    const x = left[i] ?? 0;
    const y = right[i] ?? 0;
    if (x !== y) return x > y;
  }
  return false;
}

export function decideVersion(input: VersionDecisionInput): VersionDecision {
  return isNewer(input.remote, input.current);
}

/**
 * 更新装完要不要重启。
 *
 * NSIS 装完不会自己把应用拉回来（用户是从桌面图标启动的，安装器退出就结束了）。
 * 安装包是整包替换，装完不重启的话用户眼前还是旧进程、后端还是旧代码 —— 更新「成功」
 * 了但什么都没变。所以只要这一轮装成功了就必须重启，且**后端先干净退出**再拉新的，
 * 否则旧 daphne 继续占着 8000，新后端起不来，用户看到的是「更新后连不上」。
 *
 * 用户正在关应用（`quitting`）时不拦：那一轮本来就要退出，安装器会接着装，下次启动
 * 自然是新版 —— 这时候再 `relaunch` 会跟安装器抢同一批文件。
 */
export function shouldRelaunchAfterInstall(input: {
  installed: boolean;
  quitting: boolean;
}): boolean {
  return input.installed && !input.quitting;
}

/**
 * 从 Release 资产名里挑安装包。
 *
 * Release 里同时有 `GAF-Setup-2.0.0.exe`、`GAF-Setup-2.0.0.exe.blockmap`、
 * `latest.yml`、`SHA256SUMS`。手点「去下载」时不能把 `.blockmap` 递给用户（那是给
 * 差分用的二进制，双击打不开）。`latest.yml` 里的 `path` 才是权威，认不出就退回按
 * 后缀筛 —— 宁可让用户自己挑，也不要给一个打不开的文件。
 */
export function pickInstallerAsset(
  assets: Array<{ name: string }>,
  prefer?: string | null,
): string | null {
  if (prefer) {
    const hit = assets.find((asset) => asset.name === prefer);
    if (hit) return hit.name;
  }
  const installers = assets
    .filter((asset) => /\.exe$/i.test(asset.name))
    .filter((asset) => !/\.blockmap$/i.test(asset.name));
  return installers.length > 0 ? installers[0].name : null;
}
