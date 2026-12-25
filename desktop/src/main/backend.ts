/**
 * 后端子进程管理
 *
 * 单机安装形态: 用户双击图标就要能用, 不装 Python、不装 Node、不装 Redis、
 * 不开公网。后端 (daphne + celery worker) 由 Electron 壳拉起, 退出时连整棵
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
import { spawn, ChildProcess } from 'child_process';
import { app } from 'electron';
import fs from 'fs';
import net from 'net';
import path from 'path';

/** 后端 HTTP 端口 (与 backend/config 的默认值一致, 全绑回环) */
export const BACKEND_PORT = 8000;
const BACKEND_HOST = '127.0.0.1';

/** 健康检查: 端口刚 listen 时 Django 可能还没 import 完, 要重试 */
const HEALTH_TIMEOUT_MS = 90_000;
const HEALTH_INTERVAL_MS = 500;

/** 一份安装目录的路径解析结果 */
export interface RuntimeLayout {
  /** 应用资源根 (打包态 = process.resourcesPath, 开发态 = 仓库根) */
  root: string;
  /** 便携 Python 解释器 */
  pythonExe: string;
  /** Django 工程目录 (manage.py 所在) */
  appRoot: string;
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

/** 端口是否已有进程在听 (复用已有实例, 不再起第二份) */
export function probePort(port: number, host = BACKEND_HOST, timeout = 400): Promise<boolean> {
  return new Promise((resolve) => {
    const socket = net.connect({ port, host });
    const done = (result: boolean) => {
      socket.removeAllListeners();
      socket.destroy();
      resolve(result);
    };
    socket.setTimeout(timeout, () => done(false));
    socket.once('connect', () => done(true));
    socket.once('error', () => done(false));
  });
}

/** 子进程收集器: 记下所有 spawn 出来的进程, 退出时统一回收 */
const children = new Set<ChildProcess>();
let shuttingDown = false;

/**
 * 杀进程树。
 *
 * Windows 上 `child.kill()` 只杀直接子进程, daphne 里再 fork 出来的
 * (celery worker 的 prefork 子进程、跑脚本的 python) 会变成孤儿继续占端口。
 * `taskkill /T /F` 按 PID 递归, 是 Windows 上唯一可靠的做法。
 */
function killTree(pid: number | undefined): void {
  if (!pid) return;
  try {
    if (process.platform === 'win32') {
      spawn('taskkill', ['/PID', String(pid), '/T', '/F'], {
        stdio: 'ignore',
        windowsHide: true,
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
  for (const child of children) {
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
  void startBackend().catch((err) => {
    console.error('[backend] 中止更新后拉回后端失败:', err instanceof Error ? err.message : err);
  });
}

/** 起一个后台子进程, 输出汇到主进程 stdout (打包态无控制台, 日志进文件) */
function spawnChild(
  label: string,
  command: string,
  args: string[],
  options: { cwd: string; env: NodeJS.ProcessEnv },
): ChildProcess {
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
    if (!shuttingDown) {
      console.error(`[${label}] 进程退出 code=${code} signal=${signal}`);
    }
  });
  child.on('error', (err) => {
    console.error(`[${label}] 启动失败:`, err.message);
  });
  return child;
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
  };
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
 */
async function migrateOnce(layout: RuntimeLayout): Promise<void> {
  const backendDir = path.join(layout.appRoot, 'backend');
  await new Promise<void>((resolve, reject) => {
    const child = spawnChild(
      'migrate',
      layout.pythonExe,
      ['manage.py', 'migrate', '--noinput'],
      { cwd: backendDir, env: backendEnv(layout) },
    );
    child.on('exit', (code) => {
      if (code === 0) resolve();
      else reject(new Error(`数据库初始化失败 (migrate 退出码 ${code})`));
    });
    child.on('error', (err) => reject(new Error(`数据库初始化失败: ${err.message}`)));
  });
}

/** 轮询后端健康端点, 直到可用或超时 */
async function waitHealthy(debugDir: string): Promise<void> {
  const url = `http://${BACKEND_HOST}:${BACKEND_PORT}/api/v2/system/healthz/`;
  const deadline = Date.now() + HEALTH_TIMEOUT_MS;
  while (Date.now() < deadline) {
    try {
      const res = await fetch(url, { signal: AbortSignal.timeout(2000) });
      if (res.ok) return;
    } catch {
      // 还没起来, 继续等
    }
    await new Promise((r) => setTimeout(r, HEALTH_INTERVAL_MS));
  }
  throw new Error(
    `后端在 ${HEALTH_TIMEOUT_MS / 1000} 秒内没有就绪。\n` +
      `日志: ${path.join(debugDir, 'logs')}`,
  );
}

/**
 * 拉起后端并等到可用。
 *
 * 顺序: 端口已在听 → 直接复用 (用户可能同时开着开发版 daemon); 否则
 * migrate → daphne。
 *
 * 只起 daphne 一个进程: 单机形态没有 Celery worker, 定时任务由 daphne
 * 进程内的 inproc_scheduler 跑 (与 scripts/gaf_daemon.py 一致)。少一个进程
 * = 少一处能挂、少一条要回收的进程树。
 */
export async function startBackend(): Promise<void> {
  const layout = resolveRuntimeLayout();
  if (!isPackagedRuntime(layout)) return;

  if (await probePort(BACKEND_PORT)) {
    console.log(`[backend] ${BACKEND_PORT} 已有实例在听, 复用`);
    return;
  }

  if (!fs.existsSync(layout.pythonExe)) {
    throw new Error(
      `安装不完整: 找不到 Python 运行时 ${layout.pythonExe}。请重新安装 GAF。`,
    );
  }

  await migrateOnce(layout);

  const env = backendEnv(layout);
  const backendDir = path.join(layout.appRoot, 'backend');

  // daphne 是 ASGI server, 同源托管 API + 前端产物 (GAF_SERVE_MODE=static)
  spawnChild(
    'daphne',
    layout.pythonExe,
    ['-m', 'daphne', '-b', BACKEND_HOST, '-p', String(BACKEND_PORT), 'config.asgi:application'],
    { cwd: backendDir, env },
  );

  await waitHealthy(env.DEBUG_DIR || path.join(layout.appRoot, 'debug'));
}

/**
 * 装好退出钩子。
 *
 * 三个路径都要覆盖: 正常退出 (`before-quit`)、主进程异常 (`exit`)、
 * 未捕获异常。漏一个就会留下一堆孤儿进程占着 8000 端口, 用户下次打不开。
 */
export function registerBackendCleanup(): void {
  app.on('before-quit', stopBackend);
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
