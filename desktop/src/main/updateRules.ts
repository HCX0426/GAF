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
 * 收窄下载镜像前缀。空串 = 直连 GitHub（默认）。
 *
 * 为什么走 GenericProvider 而不是给 GitHubProvider 换个 `host`：`setFeedURL({ provider:
 * 'github', host, protocol })` 看着能覆盖，但 `GitHubProvider.js` 的 `computeGithubBasePath()`
 * 对任何非 github.com 的 host 都会拼出 `/api/v3/repos/<owner>/<repo>/releases/latest`
 * （那是 GitHub 企业版的服务端形状），`getLatestVersion` 还去读 `releases.atom`。于是镜像
 * 必须同时假冒企业版的 API 与 Atom feed —— 一个只铺静态文件的国内镜像根本过不了这一关。
 *
 * GenericProvider 的形状是纯静态的（`GenericProvider.js` 逐行核过）：
 *   - 清单 = `<prefix>/<channel>.yml`，Windows 无平台后缀（`Provider.js` 原话
 *     "for windows we use channel name without platform specifier"），`channel` 仍由
 *     `applyPrefs` 映射成 latest/beta —— 与直连那档是同一批文件名；
 *   - 安装包 = `<prefix>/` + 清单里的 `path`（electron-builder 写进去的就是 `artifactName`，
 *     仓根 `electron-builder.yml` 保证它与 Release 资产同名）；
 *   - sha512 仍按清单校验（`Provider.js` 的 `resolveFiles` 先拒无校验和的条目）。
 * 所以镜像只要做到「把 Release 的资产原样铺在一个目录下」就行，不需要会讲 GitHub API。
 * 前缀因此**允许带路径**（`https://cdn.example.com/gaf`）：GenericProvider 是字符串拼接，
 * 不像 host 覆盖会被 `new URL()` 丢掉路径段。
 *
 * 代价如实写：没有 Atom feed 也就没有 Release Notes（GenericProvider 不填 `releaseName` /
 * `releaseNotes`）。一台装不上更新的机器要 release notes 没有意义，这条换掉 API 兼容。
 *
 * 从镜像切回直连要**重启一次**才生效：直连那档不调 `setFeedURL`（保留安装包里
 * `app-update.yml` 的默认值），而 `setFeedURL` 一旦调过，`clientPromise` 就钉住了，
 * `configOnDisk` 不会再被读 —— 同一次进程里回不到默认 feed。
 *
 * 坏值一律回空串（= 直连）：坏偏好不该让更新彻底不可用，与间隔/通道同一条纪律。
 */
export function normalizeMirror(value: unknown): string {
  if (typeof value !== 'string') return '';
  const trimmed = value.trim();
  if (!trimmed) return '';
  let parsed: URL;
  try {
    parsed = new URL(trimmed);
  } catch {
    return '';
  }
  // 只收 http(s)：`file:` 会把更新源变成任意本地路径（等于让偏好文件决定装什么）。
  // 收 `http:` 是因为局域网镜像可能没 TLS，校验仍由清单里的 sha512 兜底。
  if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') return '';
  // 去掉尾部斜杠，免得拼出 `//latest.yml`。
  return trimmed.replace(/\/+$/, '');
}

/** 镜像下更新器要知道的形状（拼 feed URL 与日志用）。 */
export type MirrorFeed = { provider: 'generic'; url: string } | { provider: 'github' };

/**
 * 偏好 → `setFeedURL` 的参数。空镜像返回 github（= 用打包时写进 `app-update.yml` 的
 * owner/repo，与发布链同一个事实面），非空返回 generic。
 */
export function mirrorFeed(mirror: string): MirrorFeed {
  return mirror === '' ? { provider: 'github' } : { provider: 'generic', url: mirror };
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
  /** 下载镜像前缀（可带路径），空串 = 直连 GitHub。 */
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
 * Beta 通道允许在同通道内回退；stable 只在当前本身就是预发布版时允许降级
 * （例如从 beta 切回 stable）。普通 stable 版本绝不能把更旧的 Release 当更新。
 */
export function allowDowngradeForChannel(
  channel: 'latest' | 'beta',
  currentVersion: string,
): boolean {
  return channel === 'beta' || currentVersion.includes('-');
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

/** 升级前快照保留份数。库只有一份 sqlite，两份够「这次坏了下这次、下两次坏了才发现」。 */
export const SNAPSHOT_KEEP = 2;

/**
 * 升级前快照要留哪几份、删哪几份。
 *
 * 为什么要有这一层：装新版会**换掉后端代码**，而新库第一次启动就跑 `migrate`。
 * 迁移不可逆（Django 的 `migrate` 不回退数据），升级完打不开旧数据时，唯一的出路
 * 是升级前那一份库文件。所以装之前必须复制一份，且**装完不删** —— 它是回滚路径，
 * 不是临时文件。
 *
 * 只裁份数不裁字节：GAF 的库是 sqlite 单文件（`DATA_DIR/db.sqlite3`），媒体与截图
 * 不在快照范围内，单份量级是几十 MB，两份封顶不会失控。rolecard 那边还要按字节裁，
 * 是因为它整目录快照（含 OCR 缓存），前提不同，不照抄。
 *
 * `names` 必须是**已按时间序排好**的快照目录名（`snapshot-<ISO>`，字典序 = 时间序）。
 * `newest` 是这一轮刚写的那份 —— **永远不删**，哪怕份数已经超了：删掉它等于这次
 * 升级没有回滚路径，而份数超了只是多占几十 MB。判据写成"保护一个名字"而不是
 * "保护最后一个下标"，调用方排错了也不会把刚写的那份裁掉。
 */
export function snapshotsToEvict(
  names: readonly string[],
  newest: string,
  keep: number = SNAPSHOT_KEEP,
): string[] {
  if (keep < 1) return names.filter((name) => name !== newest);
  const excess = names.length - keep;
  if (excess <= 0) return [];
  const doomed: string[] = [];
  for (const name of names) {
    if (doomed.length >= excess) break;
    if (name === newest) continue;
    doomed.push(name);
  }
  return doomed;
}

/**
 * 快照目录名。ISO 时间戳去掉 `:` 与 `.`（Windows 文件名不许），秒级即可 ——
 * 两次升级不会落在同一秒里。
 */
export function snapshotDirName(now: Date): string {
  const stamp = now.toISOString().replace(/[:.]/g, '-').slice(0, 19);
  return `snapshot-${stamp}`;
}

/** 界面上一份可还原的快照。`at` 是目录名反解出来的时刻，给用户看"哪一次升级前"。 */
export interface UpdateSnapshotInfo {
  /** 目录名，还原时原样回传（主进程只认这个，不接任意路径）。 */
  name: string;
  /** ISO 时刻；目录名不合规时为 null，界面显示"时间不明"而不是崩。 */
  at: string | null;
  /** 库文件字节数；读不到为 0。 */
  size: number;
}

/**
 * 从目录名反解时刻。
 *
 * `snapshotDirName` 写的是 `2026-12-23T04-15-30`（去掉了 `:` 与 `.`）。`Date.parse`
 * 认不出这种带横线的时刻，所以按位重建再补回 `Z`——文件名里存的是 UTC，不补 `Z`
 * 会被当本地时间，界面显示差几个时区。
 */
export function snapshotTimeFromName(name: string): string | null {
  const m = /^snapshot-(\d{4})-(\d{2})-(\d{2})T(\d{2})-(\d{2})-(\d{2})$/.exec(name);
  if (!m) return null;
  const iso = `${m[1]}-${m[2]}-${m[3]}T${m[4]}:${m[5]}:${m[6]}Z`;
  const ms = Date.parse(iso);
  return Number.isNaN(ms) ? null : iso;
}

/**
 * 还原请求要不要放行。
 *
 * 只接受**本次列出来的那些名字**：IPC 那一层收到的是渲染进程给的字符串，直接
 * `path.join(root, name)` 就是目录穿越（`../../..`）。名字不在清单里一律 false。
 * 拼路径留给调用方 —— 这里不 import `path`，保持纯判据。
 */
export function isRestorableSnapshot(available: readonly string[], wanted: string): boolean {
  return available.includes(wanted);
}
