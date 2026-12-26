/**
 * 后端子进程管理
 *
 * 单机安装形态: 用户双击图标就要能用, 不装 Python、不装 Node、无需 Redis、
 * 不开公网。后端 (daphne) 与 Worker 都由 Electron 壳拉起, 退出时连整棵
 * 进程树一起回收。
 *
 * 为什么不用 PyInstaller 冻结: 后端要 import cv2 / chromadb / onnxruntime,
 * 这三个的原生二进制在冻结后经常找不到自己的 .pyd 和模型文件, 打出来的包
 * 换台机器就崩。改成「便携 Python 运行时 + 已装好的 site-packages」, 与开发
 * 机跑的是同一套 wheel, 失败面小得多。
 *
 * 目录约定 (安装后):
 *   resources/runtime/python/python.exe   python-build-standalone
 *   resources/runtime/python/Lib/site-packages  uv export --extra worker 装出来的依赖
 *   resources/app/backend                 Django 工程
 *   resources/app/worker/src              Worker 客户端源码
 *   resources/app/frontend/dist           前端构建产物 (daphne 同源托管)
 *   resources/app/scripts                 启动脚本 (本文件的 spawn 目标)
 *
 * 依赖为什么不另开目录、靠 PYTHONPATH 注入: `.pth` 只在解释器自身的
 * site-packages 里执行。pywin32 靠 `pywin32.pth` 注册 win32 / win32\lib /
 * pythonwin 并跑 bootstrap; 注入式布局下 `.pth` 被忽略, import win32api 直接
 * DLL load failed —— Windows 的窗口发现和截图全走 pywin32, 那样装出来必崩。
 *
 * 开发态 (<仓>/desktop 下跑 npm run dev) 没有 runtime/, 这时不起后端 ——
 * 开发者用 scripts/gaf_daemon.py start 自己管服务, 前端走 vite dev server。
 */
import { spawn, spawnSync, ChildProcess } from 'child_process';
import { app } from 'electron';
import fs from 'fs';
import net from 'net';
import path from 'path';

import { alreadyMigrated, recordMigrated } from './migrateStamp';
import {
  RESPAWN_MAX_ATTEMPTS,
  RESPAWN_STABLE_MS,
  respawnDelay,
} from './respawnBackoff';

const WORKER_WS_PATH = 'ws/protocol/agents/';

/**
 * 后端 HTTP 端口首选值 (全绑回环)。
 *
 * 只是"先试这个", 不是事实: 新机器上 8000 可能被别的东西占着 (Skype、
 * 另一份调试服务、用户的 docker), 真占住时 daphne 起不来, 用户看到的是
 * "后端连不上"。启动前先探, 占用了就往上找, 实际值由 {@link getBackendPort}
 * 给出 —— 全进程只认那一个来源。
 */
const PREFERRED_BACKEND_PORT = 8000;
/** 往上找空端口的范围上限 (避开常见动态端口段) */
const BACKEND_PORT_SEARCH_LIMIT = 50;

/**
 * 实际在用的端口。null = 还没探过。
 *
 * 探测发生在 {@link startBackend} 里, 早于任何 URL 拼装: 窗口加载、健康检查、
 * daphne `-p`、更新安装前的端口等待、后端自己的 CORS 都从这里取, 不许各自
 * 再写一份默认值。
 */
let backendPort: number | null = null;

/** 当前实际端口; 尚未探测时返回首选值 (仅用于探测之前的日志与兜底) */
export function getBackendPort(): number {
  return backendPort ?? PREFERRED_BACKEND_PORT;
}

/**
 * 端口是否已探测过。
 *
 * 调用方据此区分"真的在用这个端口"和"还没探, 这是占位值": 壳没托管后端
 * (开发态、`GAF_EMBEDDED_BACKEND=0`) 时永远不会探测, 那时不能拿占位值去
 * 覆盖用户配好的地址。
 */
export function isBackendPortProbed(): boolean {
  return backendPort !== null;
}
const BACKEND_HOST = '127.0.0.1';

/** 健康检查: 端口刚 listen 时 Django 可能还没 import 完, 要重试 */
const HEALTH_TIMEOUT_MS = 90_000;
const HEALTH_INTERVAL_MS = 500;

/** 创建可识别的取消异常；正常退出时调用方据此安静收尾。 */
function createAbortError(message = '后端启动已取消'): Error {
  const error = new Error(message);
  error.name = 'AbortError';
  return error;
}

/** 取消信号已经触发时，不再进入任何会派生进程或发起请求的下一步。 */
function throwIfAborted(signal?: AbortSignal): void {
  if (!signal?.aborted) return;
  const reason = signal.reason;
  throw reason instanceof Error ? reason : createAbortError();
}

/** 给不支持取消的异步操作补一层退出护栏，保证取消后立即结束等待。 */
function waitWithSignal<T>(promise: Promise<T>, signal: AbortSignal): Promise<T> {
  if (signal.aborted) return Promise.reject(signal.reason);
  return new Promise<T>((resolve, reject) => {
    const onAbort = () => {
      cleanup();
      reject(signal.reason);
    };
    const cleanup = () => signal.removeEventListener('abort', onAbort);
    signal.addEventListener('abort', onAbort, { once: true });
    promise.then(
      (value) => {
        cleanup();
        resolve(value);
      },
      (error) => {
        cleanup();
        reject(error);
      },
    );
  });
}

/** 单次 HTTP 请求的超时信号，同时响应整个启动过程的取消信号。 */
function createRequestSignal(
  parent: AbortSignal,
  timeoutMs: number,
): { signal: AbortSignal; dispose: () => void } {
  const controller = new AbortController();
  const onAbort = () => controller.abort(parent.reason);
  parent.addEventListener('abort', onAbort, { once: true });
  if (parent.aborted) controller.abort(parent.reason);
  const timer = setTimeout(() => {
    const error = new Error(`请求超过 ${timeoutMs}ms`);
    error.name = 'TimeoutError';
    controller.abort(error);
  }, timeoutMs);
  timer.unref?.();
  return {
    signal: controller.signal,
    dispose: () => {
      clearTimeout(timer);
      parent.removeEventListener('abort', onAbort);
    },
  };
}

/** 可取消的延迟；退出时清掉定时器，不留晚到回调。 */
function waitFor(ms: number, signal: AbortSignal): Promise<void> {
  if (signal.aborted) return Promise.reject(signal.reason);
  return new Promise<void>((resolve, reject) => {
    const onAbort = () => {
      clearTimeout(timer);
      cleanup();
      reject(signal.reason);
    };
    const cleanup = () => signal.removeEventListener('abort', onAbort);
    const timer = setTimeout(() => {
      cleanup();
      resolve();
    }, ms);
    timer.unref?.();
    signal.addEventListener('abort', onAbort, { once: true });
  });
}

/** 一份安装目录的路径解析结果 */
export interface RuntimeLayout {
  /** 应用资源根 (打包态 = process.resourcesPath, 开发态 = 仓库根) */
  root: string;
  /** 便携 Python 解释器 */
  pythonExe: string;
  /** Django 工程目录 (manage.py 所在) */
  appRoot: string;
  /** Worker 目录 (执行 python -m src 的 cwd) */
  workerDir: string;
}

/**
 * 解析安装目录布局。
 *
 * 打包态用 `process.resourcesPath`; 开发态回落到仓库根, 但那时通常没有
 * `runtime/`, 由 {@link isPackagedRuntime} 判定后跳过 spawn。
 */
export function resolveRuntimeLayout(): RuntimeLayout {
  const packaged = app.isPackaged;
  const root = packaged ? process.resourcesPath : path.join(__dirname, '../../..');
  const appRoot = packaged ? path.join(root, 'app') : root;
  return {
    root,
    pythonExe: path.join(root, 'runtime', 'python', 'python.exe'),
    appRoot,
    workerDir: path.join(appRoot, 'worker'),
  };
}

/**
 * 是否该由本进程拉起后端。
 *
 * 开发态 (未打包) 且没显式给 `GAF_EMBEDDED_BACKEND=1` 时返回 false:
 * 开发机上的后端由 `scripts/gaf_daemon.py` 管, 免得两边抢 8000 端口。
 */
export function isPackagedRuntime(layout: RuntimeLayout): boolean {
  if (process.env.GAF_EMBEDDED_BACKEND === '0') return false;
  if (app.isPackaged) return true;
  return process.env.GAF_EMBEDDED_BACKEND === '1' && fs.existsSync(layout.pythonExe);
}

/**
 * 端口能否由我们绑定。
 *
 * 真起服务前要问的是"我能不能用", 不是"有没有人在听": Windows 上被独占
 * 绑定的端口照样能连上, 但 bind 不了。所以这里实际 listen 一次再关掉。
 * 绑不上(含 EACCES 保留段)一律当不可用。
 */
function canBindPort(
  port: number,
  host = BACKEND_HOST,
  signal?: AbortSignal,
): Promise<boolean> {
  try {
    throwIfAborted(signal);
  } catch (error) {
    return Promise.reject(error);
  }
  return new Promise((resolve, reject) => {
    const server = net.createServer();
    let settled = false;
    const cleanup = () => {
      signal?.removeEventListener('abort', onAbort);
      server.removeListener('error', onError);
      server.removeListener('listening', onListening);
    };
    const done = (result: boolean) => {
      if (settled) return;
      settled = true;
      cleanup();
      resolve(result);
    };
    const onAbort = () => {
      if (settled) return;
      settled = true;
      cleanup();
      const closePending = () => {
        try {
          server.close();
        } catch {
          // 监听尚未真正建立或已经关闭，没有需要回收的句柄。
        }
      };
      if (server.listening) closePending();
      else server.once('listening', closePending);
      server.once('error', () => {});
      reject(signal?.reason ?? createAbortError());
    };
    const onError = () => done(false);
    const onListening = () => {
      if (settled) {
        try {
          server.close();
        } catch {
          // 已经关闭。
        }
        return;
      }
      server.close(() => done(true));
    };
    signal?.addEventListener('abort', onAbort, { once: true });
    server.once('error', onError);
    server.once('listening', onListening);
    server.listen(port, host);
  });
}

/**
 * 从 `start` 起找一个能用的端口。
 *
 * 新机器上 8000 空着就用 8000 (与文档、`scripts/gaf_daemon.py` 的开发习惯
 * 一致); 被占用就顺延, 找到的第一个写进 {@link backendPort}。整段都占满属于
 * 极端情况, 直接抛错让上层弹可读提示, 不要静默退到"随机端口"。
 */
export async function findFreePort(
  start = PREFERRED_BACKEND_PORT,
  signal?: AbortSignal,
): Promise<number> {
  for (let port = start; port < start + BACKEND_PORT_SEARCH_LIMIT; port += 1) {
    throwIfAborted(signal);
    if (await canBindPort(port, BACKEND_HOST, signal)) {
      throwIfAborted(signal);
      return port;
    }
  }
  throw new Error(
    `${start}-${start + BACKEND_PORT_SEARCH_LIMIT - 1} 端口段全被占用, 起不了后端。` +
      '请关掉占用这些端口的程序后重开 GAF。',
  );
}

/**
 * 端口上听着的那个服务是不是本应用的后端。
 *
 * 光"端口有人听"不能复用: 用户机器上任何 Web 服务都可能占着 8000, 复用了
 * 就是把 GAF 的窗口指到别人的服务上, 界面空白而日志里一句错都没有。
 * `/system/healthz/` 是本应用的探针 (返回 `{status, checks:{db}}`),
 * 响应形状对得上才认。健康检查降级成 503 也算"是我们的" —— 状态码不代表
 * 身份, 形状才代表。这里只认身份, 不据此判断数据库是否已经可用。
 */
async function isOurBackend(port: number, signal: AbortSignal): Promise<boolean> {
  throwIfAborted(signal);
  const request = createRequestSignal(signal, 2000);
  try {
    const res = await waitWithSignal(
      fetch(`http://${BACKEND_HOST}:${port}/api/v2/system/healthz/`, {
        signal: request.signal,
      }),
      request.signal,
    );
    const body = (await waitWithSignal(
      res.json() as Promise<{ status?: unknown; checks?: unknown }>,
      request.signal,
    )) as { status?: unknown; checks?: unknown };
    throwIfAborted(signal);
    return typeof body?.status === 'string' && typeof body?.checks === 'object' && body.checks !== null;
  } catch (error) {
    if (signal.aborted) throw signal.reason;
    return false;
  } finally {
    request.dispose();
  }
}

/**
 * 决定这次用哪个端口, 结果记进模块状态。
 *
 * 三种情况:
 * 1. 首选端口空 → 用它。
 * 2. 首选端口听着的正是我们自己的后端 → 复用 (用户在开发机上也开着
 *    daemon 时, 不起第二份)。
 * 3. 首选端口被别的程序占着 → 顺延找空端口, 并记一条日志说明为什么换了
 *    (换端口是用户可见的变化, 不能悄悄发生)。
 */
async function selectBackendPort(
  signal: AbortSignal,
): Promise<{ port: number; reused: boolean }> {
  throwIfAborted(signal);
  if (await canBindPort(PREFERRED_BACKEND_PORT, BACKEND_HOST, signal)) {
    throwIfAborted(signal);
    return { port: PREFERRED_BACKEND_PORT, reused: false };
  }
  throwIfAborted(signal);
  if (await isOurBackend(PREFERRED_BACKEND_PORT, signal)) {
    throwIfAborted(signal);
    return { port: PREFERRED_BACKEND_PORT, reused: true };
  }
  const port = await findFreePort(PREFERRED_BACKEND_PORT + 1, signal);
  throwIfAborted(signal);
  console.warn(
    `[backend] ${PREFERRED_BACKEND_PORT} 已被别的程序占用, 改用 ${port} (界面与后端都已指向新端口)`,
  );
  return { port, reused: false };
}

/** 子进程收集器: 记下所有 spawn 出来的进程, 退出时统一回收 */
const children = new Set<ChildProcess>();
const expectedStops = new WeakSet<ChildProcess>();
const activeStartups = new Set<AbortController>();
let shuttingDown = false;
let daphneChild: ChildProcess | null = null;
let daphneStartedAt = 0;
let respawnTimer: ReturnType<typeof setTimeout> | null = null;
let respawnAttempts = 0;
let workerChild: ChildProcess | null = null;
let workerEndpoint = '';
let workerRespawnTimer: ReturnType<typeof setTimeout> | null = null;
let workerRespawnAttempts = 0;

/**
 * 杀进程树。
 *
 * Windows 上 `child.kill()` 只杀直接子进程, daphne 里再 fork 出来的
 * (跑脚本的 python 等子进程) 会变成孤儿继续占端口。
 * `taskkill /T /F` 按 PID 递归, 是 Windows 上唯一可靠的做法。等它完成再返回,
 * 否则 Electron 先退出后 daphne 仍可能活着并占着端口。
 */
function killTree(pid: number | undefined): void {
  if (!pid) return;
  try {
    if (process.platform === 'win32') {
      spawnSync('taskkill', ['/PID', String(pid), '/T', '/F'], {
        stdio: 'ignore',
        windowsHide: true,
        timeout: 3000,
      });
    } else {
      process.kill(pid, 'SIGTERM');
    }
  } catch {
    // 进程可能已经退出 —— 回收是尽力而为, 不抛
  }
}

/** 回收所有子进程树 (幂等, 可在 before-quit / exit / 异常路径反复调用) */
export function stopBackend(): void {
  if (shuttingDown) return;
  shuttingDown = true;
  if (respawnTimer) {
    clearTimeout(respawnTimer);
    respawnTimer = null;
  }
  if (workerRespawnTimer) {
    clearTimeout(workerRespawnTimer);
    workerRespawnTimer = null;
  }
  daphneChild = null;
  workerChild = null;
  workerEndpoint = '';
  for (const controller of activeStartups) {
    controller.abort(createAbortError());
  }
  for (const child of children) {
    expectedStops.add(child);
    killTree(child.pid);
  }
  children.clear();
}

/**
 * 把刚被 {@link stopBackend} 停掉的后端拉回来。
 *
 * 只有一条路要用: 更新安装**中止**时。那条路必然落在"后端已停"之后 (要先停库才
 * 能备份、才能进安装器), 中止了就没人再把后端拉起来 —— 用户看到的是"应用活着但
 * 连不上后端"。复位 `shuttingDown` 是必须的: 不复位的话新起的进程退出时会被当成
 * 正在关闭, 崩溃自愈那条日志就不打了。
 *
 * 失败只记日志不抛: 调用方已经在错误处理路径上, 再抛就是嵌套失败。
 */
export function restartBackend(): void {
  shuttingDown = false;
  respawnAttempts = 0;
  workerRespawnAttempts = 0;
  void startBackend().catch((err) => {
    if (shuttingDown && err instanceof Error && err.name === 'AbortError') return;
    console.error('[backend] 中止更新后拉回后端失败:', err instanceof Error ? err.message : err);
  });
}

/** 起一个后台子进程, 输出汇到主进程 stdout (打包态无控制台, 日志进文件) */
function spawnChild(
  label: string,
  command: string,
  args: string[],
  options: { cwd: string; env: NodeJS.ProcessEnv },
  signal?: AbortSignal,
): ChildProcess {
  throwIfAborted(signal);
  const child = spawn(command, args, {
    cwd: options.cwd,
    env: options.env,
    stdio: ['ignore', 'pipe', 'pipe'],
    windowsHide: true,
  });
  children.add(child);

  child.stdout?.on('data', (chunk: Buffer) => {
    process.stdout.write(`[${label}] ${chunk.toString()}`);
  });
  child.stderr?.on('data', (chunk: Buffer) => {
    process.stderr.write(`[${label}] ${chunk.toString()}`);
  });
  child.on('exit', (code, signal) => {
    children.delete(child);
    if (label !== 'daphne' && code !== 0 && !shuttingDown && !expectedStops.has(child)) {
      console.error(`[${label}] 进程退出 code=${code} signal=${signal}`);
    }
    if (label === 'daphne') onDaphneExit(child, code, signal);
  });
  child.on('error', (err) => {
    console.error(`[${label}] 启动失败:`, err.message);
  });
  return child;
}

/** Worker 端 WebSocket 地址：沿用后端实际选中的端口，不能写死 8000。 */
function workerUrl(port: number): string {
  return `ws://${BACKEND_HOST}:${port}/${WORKER_WS_PATH}`;
}

/** 拉起本地 Worker；后端先就绪，Worker 连接失败时由自身重连逻辑恢复。 */
function startWorker(layout: RuntimeLayout, port: number, signal?: AbortSignal): void {
  throwIfAborted(signal);
  const workerDir = layout.workerDir;
  const entry = path.join(workerDir, 'src', '__main__.py');
  if (!fs.existsSync(entry)) {
    throw new Error(`安装不完整: 找不到 Worker 入口 ${entry}。请重新安装 GAF。`);
  }

  const endpoint = workerUrl(port);
  if (workerChild && workerChild.exitCode === null && workerEndpoint === endpoint) return;
  if (workerChild) {
    expectedStops.add(workerChild);
    children.delete(workerChild);
    killTree(workerChild.pid);
    workerChild = null;
  }

  const env = backendEnv(layout);
  env.GAF_SERVER_URL = endpoint;
  env.GAF_DEBUG_DIR = env.DEBUG_DIR || path.join(layout.appRoot, 'debug');
  const child = spawnChild(
    'worker',
    layout.pythonExe,
    ['-m', 'src', '--log-level', 'INFO'],
    {
      cwd: workerDir,
      env,
    },
    signal,
  );
  const startedAt = Date.now();
  workerChild = child;
  workerEndpoint = endpoint;
  child.on('exit', (code, exitSignal) => {
    if (workerChild !== child) return;
    workerChild = null;
    workerEndpoint = '';
    onWorkerExit(child, code, exitSignal, Date.now() - startedAt);
  });
}

function onWorkerExit(
  child: ChildProcess,
  code: number | null,
  signal: NodeJS.Signals | null,
  ranMs: number,
): void {
  if (shuttingDown || expectedStops.has(child) || (code === 0 && signal === null)) return;
  if (ranMs > RESPAWN_STABLE_MS) workerRespawnAttempts = 0;
  console.error(`[worker] Worker 意外退出 code=${String(code)} signal=${String(signal)}`);
  scheduleWorkerRespawn();
}

function scheduleWorkerRespawn(): void {
  if (shuttingDown || workerRespawnTimer) return;
  if (workerRespawnAttempts >= RESPAWN_MAX_ATTEMPTS) {
    console.error(
      `[worker] Worker 连续 ${RESPAWN_MAX_ATTEMPTS} 次拉回失败, 停止自动重启 —— ` +
        '查看 logs/main.log 后从托盘重启应用',
    );
    return;
  }
  const delay = respawnDelay(workerRespawnAttempts);
  workerRespawnAttempts += 1;
  const attempt = workerRespawnAttempts;
  console.error(`[worker] ${delay}ms 后第 ${attempt} 次拉回`);
  const port = getBackendPort();
  workerRespawnTimer = setTimeout(() => {
    workerRespawnTimer = null;
    try {
      startWorker(resolveRuntimeLayout(), port);
    } catch (err) {
      const message = err instanceof Error ? err.message : String(err);
      console.error(`[worker] 第 ${attempt} 次拉回失败: ${message}`);
      scheduleWorkerRespawn();
    }
  }, delay);
  workerRespawnTimer.unref?.();
}

/** 子进程共享的环境变量 */
function backendEnv(layout: RuntimeLayout): NodeJS.ProcessEnv {
  return {
    ...process.env,
    // 单机形态: 同源静态托管, 不起 vite。
    GAF_SERVE_MODE: 'static',
    // 后端自己的子进程 (跑脚本/探针) 复用同一个便携解释器。
    GAF_PYTHON_EXE: layout.pythonExe,
    // 日志与截图产物必须落用户可写目录: 安装到 Program Files 时应用目录只读,
    // 后端往那儿写会 500。开发态沿用仓库里的 debug/ 方便直接翻。
    // GAF_DATA_DIR 同理, 而且更要紧: 库和截图落安装目录的话, 覆盖安装会把
    // resources/ 整目录换掉, 用户历史记录直接丢。
    ...(app.isPackaged
      ? {
          DEBUG_DIR: path.join(app.getPath('userData'), 'debug'),
          GAF_DATA_DIR: app.getPath('userData'),
        }
      : {}),
    // 这三个与 scripts/gaf_daemon.py 的 backend 服务保持一致, 缺一个行为就不同:
    // 回环请求免令牌 (单机单用户, 没有远端调用方)、进程内定时调度、
    // 让 config.apps 知道这是真服务进程 (不是管理命令/测试)。
    GAF_ALLOW_LOCALHOST_BYPASS: '1',
    GAF_INPROC_SCHEDULER: '1',
    GAF_SERVE_PROCESS: '1',
    // 打包态没有 .env, 由 config.settings.runtime_defaults 兜底降级。
    PYTHONUTF8: '1',
    PYTHONIOENCODING: 'utf-8',
    // 端口只有一份事实: 后端据此生成 CORS 白名单与 OAuth 回调地址,
    // 否则换了端口, 后端还认为自己在 8000, 同源页面直接被 CORS 拒掉。
    BACKEND_PORT: String(getBackendPort()),
  };
}

/**
 * daphne 意外退出后的自愈。
 *
 * 身份守卫 (`daphneChild !== child`) 不可省: 更新中止 / 主动重启时 `stopBackend()`
 * 杀旧进程与 `restartBackend()` 起新进程在时间上可能交错, 迟到的旧 `exit` 事件
 * 不该把新子进程的引用抹掉, 更不该触发第三次拉起。
 *
 * 退出码 0 视作主动退出 (例如 daphne 接到外部停机信号), 不自动拉回; 非零或
 * 信号终止才按退避重启。连续失败封顶后留一句可操作日志, 不无限空转。
 */
function onDaphneExit(
  child: ChildProcess,
  code: number | null,
  signal: NodeJS.Signals | null,
): void {
  if (daphneChild !== child) return;
  const ranMs = Date.now() - daphneStartedAt;
  daphneChild = null;
  if (shuttingDown || (code === 0 && signal === null)) return;
  if (ranMs > RESPAWN_STABLE_MS) respawnAttempts = 0;
  console.error(`[backend] 后端意外退出 code=${String(code)} signal=${String(signal)}`);
  scheduleRespawn();
}

/** 拉回失败 / 后端再崩时排下一次退避; 与意外退出共用同一计数与上限。 */
function scheduleRespawn(reason?: string): void {
  if (shuttingDown || respawnTimer) return;
  if (reason) console.error(`[backend] ${reason}`);
  if (respawnAttempts >= RESPAWN_MAX_ATTEMPTS) {
    console.error(
      `[backend] 后端连续 ${RESPAWN_MAX_ATTEMPTS} 次拉回失败, 停止自动重启 —— ` +
        '查看 logs/main.log 后从托盘重启应用',
    );
    return;
  }
  const delay = respawnDelay(respawnAttempts);
  respawnAttempts += 1;
  const attempt = respawnAttempts;
  console.error(`[backend] ${delay}ms 后第 ${attempt} 次拉回`);
  respawnTimer = setTimeout(() => {
    respawnTimer = null;
    void startBackend()
      .then(() => {
        respawnAttempts = 0;
      })
      .catch((err) => {
        const message = err instanceof Error ? err.message : String(err);
        scheduleRespawn(`第 ${attempt} 次拉回失败: ${message}`);
      });
  }, delay);
  respawnTimer.unref?.();
}

/**
 * 首次启动建库。
 *
 * 仓库里没有任何地方自动跑 migrate —— 开发机上是手工跑过一次所以
 * `backend/db.sqlite3` 才存在。装到别人机器上必须先建表, 否则每个 API 都 500。
 * 库的位置由 GAF_DATA_DIR 决定 (打包态 = %APPDATA%\GAF), 不是 backend/。
 * `--noinput` 保证不交互; 已有库时是幂等空跑。
 *
 * cwd 必须是 backend/ (manage.py 在那里), 不是 appRoot: 与 daphne 用同一个
 * 目录, Django 才能按 BASE_DIR 找到 settings 与 db.sqlite3。
 *
 * **迁移集合没变就跳过** (见 `migrateStamp.ts`): 这一跑固定 2.5~3 秒, 而绝大多数
 * 启动库里什么都没变。判据是指纹而不是「表存不存在」—— 后者会把升级包新增的迁移
 * 静默跳过, 症状是启动正常、某张表缺字段, 报错要到很久以后才浮现。
 */
async function migrateOnce(layout: RuntimeLayout, signal: AbortSignal): Promise<void> {
  throwIfAborted(signal);
  const backendDir = path.join(layout.appRoot, 'backend');
  // 开发态没有 GAF_DATA_DIR, 库就落在 backend/ 里, 指纹也跟着落那儿。
  const dataDir = app.isPackaged ? app.getPath('userData') : layout.appRoot;

  if (alreadyMigrated(dataDir, backendDir)) {
    console.log('[backend] 迁移集合未变, 跳过 migrate');
    return;
  }

  throwIfAborted(signal);
  await new Promise<void>((resolve, reject) => {
    const child = spawnChild(
      'migrate',
      layout.pythonExe,
      ['manage.py', 'migrate', '--noinput'],
      { cwd: backendDir, env: backendEnv(layout) },
      signal,
    );
    let settled = false;
    const cleanup = () => {
      signal.removeEventListener('abort', onAbort);
      child.removeListener('exit', onExit);
      child.removeListener('error', onError);
    };
    const finish = (error?: Error) => {
      if (settled) return;
      settled = true;
      cleanup();
      if (error) reject(error);
      else resolve();
    };
    const onAbort = () => finish(signal.reason);
    const onExit = (code: number | null) => {
      if (signal.aborted) {
        finish(signal.reason);
        return;
      }
      finish(code === 0 ? undefined : new Error(`数据库初始化失败 (migrate 退出码 ${code})`));
    };
    const onError = (err: Error) => {
      if (signal.aborted) {
        finish(signal.reason);
        return;
      }
      finish(new Error(`数据库初始化失败: ${err.message}`));
    };
    signal.addEventListener('abort', onAbort, { once: true });
    child.once('exit', onExit);
    child.once('error', onError);
  });

  throwIfAborted(signal);
  // 跑完才记指纹: 半途失败不能留下「已迁移」的假信号。
  recordMigrated(dataDir, backendDir);
}

/** 轮询后端健康端点, 直到可用或超时 */
async function waitHealthy(debugDir: string, signal: AbortSignal): Promise<void> {
  const port = getBackendPort();
  const url = `http://${BACKEND_HOST}:${port}/api/v2/system/healthz/`;
  const deadline = Date.now() + HEALTH_TIMEOUT_MS;
  while (Date.now() < deadline) {
    throwIfAborted(signal);
    const request = createRequestSignal(signal, 2000);
    try {
      const res = await waitWithSignal(fetch(url, { signal: request.signal }), request.signal);
      if (res.ok) {
        const body = (await waitWithSignal(
          res.json() as Promise<{ status?: unknown; checks?: { db?: unknown } }>,
          request.signal,
        )) as { status?: unknown; checks?: { db?: unknown } };
        if (body?.status === 'pass' && body?.checks?.db === 'pass') {
          throwIfAborted(signal);
          return;
        }
      }
    } catch (error) {
      if (signal.aborted) throw signal.reason;
      // 还没起来, 继续等
    } finally {
      request.dispose();
    }
    await waitFor(HEALTH_INTERVAL_MS, signal);
  }
  throwIfAborted(signal);
  throw new Error(
    `后端在 ${HEALTH_TIMEOUT_MS / 1000} 秒内没有就绪 (端口 ${port})。\n` +
      `日志: ${path.join(debugDir, 'logs')}`,
  );
}

/**
 * 拉起后端并等到可用。
 *
 * 顺序: 端口已在听 → 直接复用 (用户可能同时开着开发版 daemon); 否则
 * migrate → daphne。
 *
 * 单机形态没有 Redis / Celery，但仍需 daphne + 本地 Worker 两个进程：
 * daphne 托管 API 与进程内定时任务，Worker 负责设备发现、截图与任务执行。
 */
export async function startBackend(): Promise<void> {
  const layout = resolveRuntimeLayout();
  if (!isPackagedRuntime(layout)) return;
  if (shuttingDown) throw createAbortError();

  const controller = new AbortController();
  const signal = controller.signal;
  activeStartups.add(controller);
  try {
    const { port, reused } = await selectBackendPort(signal);
    throwIfAborted(signal);
    backendPort = port;

    if (reused) {
      console.log(`[backend] ${port} 上已有一份 GAF 后端在听, 复用`);
      return;
    }

    if (!fs.existsSync(layout.pythonExe)) {
      throw new Error(
        `安装不完整: 找不到 Python 运行时 ${layout.pythonExe}。请重新安装 GAF。`,
      );
    }

    await migrateOnce(layout, signal);
    throwIfAborted(signal);

    const env = backendEnv(layout);
    const backendDir = path.join(layout.appRoot, 'backend');

    // daphne 是 ASGI server, 同源托管 API + 前端产物 (GAF_SERVE_MODE=static)
    daphneChild = spawnChild(
      'daphne',
      layout.pythonExe,
      ['-m', 'daphne', '-b', BACKEND_HOST, '-p', String(port), 'config.asgi:application'],
      { cwd: backendDir, env },
      signal,
    );
    daphneStartedAt = Date.now();
    respawnAttempts = 0;

    await waitHealthy(env.DEBUG_DIR || path.join(layout.appRoot, 'debug'), signal);
    throwIfAborted(signal);
    workerRespawnAttempts = 0;
    startWorker(layout, port, signal);
  } finally {
    activeStartups.delete(controller);
  }
}

/**
 * 装好退出钩子。
 *
 * 正常退出由 `index.ts` 的 `before-quit` 协调；这里覆盖主进程异常 (`exit`)、
 * 信号与未捕获异常。漏一个就会留下一堆孤儿进程占着 8000 端口, 用户下次打不开。
 */
export function registerBackendCleanup(): void {
  process.on('exit', stopBackend);
  process.on('SIGINT', () => {
    stopBackend();
    process.exit(0);
  });
  process.on('SIGTERM', () => {
    stopBackend();
    process.exit(0);
  });
  process.on('uncaughtException', (err) => {
    console.error('[backend] 未捕获异常, 回收子进程:', err);
    stopBackend();
    process.exit(1);
  });
}
