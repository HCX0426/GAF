/**
 * 壳的日志。
 *
 * 打包态的 GAF 没有控制台 —— 双击图标起来，`console.log` 一个字都看不到。
 * 更新链尤其不能这样：检查失败、下载卡住、装完没起来，用户能给的唯一证据就是
 * 一个日志文件。所以主进程的每一声都走这里，落到 `%APPDATA%\GAF\logs\main.log`。
 *
 * 为什么要自己接线而不是只在调用点 `appendFileSync`：`backend.ts` 里有六处
 * `process.stdout.write` / `console.error`，后端崩溃的现场全在那些行上。接线一次
 * （见 `installLogTee`），两边的输出就都进文件，不用在每个调用点记一遍该往哪写。
 *
 * 落盘纪律：单文件超过 {@link MAX_BYTES} 就改名成 `main.log.1`（只留一份旧的），
 * 追加失败只吞不抛 —— 日志坏了不该让应用起不来。
 */
import { appendFileSync, existsSync, mkdirSync, renameSync, statSync } from 'fs';
import path from 'path';

/** 单个日志文件的上限：1 MB ≈ 上万行，够覆盖十几次升级的现场。 */
const MAX_BYTES = 1024 * 1024;

let logFile: string | null = null;
let dirReady = false;
let teeInstalled = false;

/** 写一行（带时间戳）。文件还没接上就什么都不做 —— 早期调用不该炸。 */
export function logLine(scope: string, text: string): void {
  if (logFile === null) return;
  try {
    if (!dirReady) {
      mkdirSync(path.dirname(logFile), { recursive: true });
      dirReady = true;
    }
    if (existsSync(logFile) && statSync(logFile).size > MAX_BYTES) {
      renameSync(logFile, `${logFile}.1`);
    }
    appendFileSync(logFile, `${new Date().toISOString()} [${scope}] ${text}\n`, 'utf8');
  } catch {
    // 磁盘满 / 目录只读：日志丢就丢了，不打断主流程
  }
}

/** 日志文件路径（还没接线时返回 null）。界面要"打开日志"时用。 */
export function logFilePath(): string | null {
  return logFile;
}

/**
 * 接上日志文件，并把 `console` 与 `process.stdout/stderr` 一起分流进去。
 *
 * 分流而不是替换：开发态跑 `npm run dev` 时终端里还得看得见（`tee` 的两头都要通）。
 * 幂等 —— 重复调用只接一次，否则每行日志会写两遍。
 */
export function installLogTee(userDataDir: string): string {
  logFile = path.join(userDataDir, 'logs', 'main.log');
  if (teeInstalled) return logFile;
  teeInstalled = true;

  const raw = { out: process.stdout.write.bind(process.stdout), err: process.stderr.write.bind(process.stderr) };

  const tee = (target: 'out' | 'err', chunk: unknown): boolean => {
    const text = typeof chunk === 'string' ? chunk : String(chunk);
    for (const line of text.split(/\r?\n/)) {
      if (line.trim().length > 0) logLine(target === 'out' ? 'out' : 'err', line);
    }
    return true;
  };
  process.stdout.write = ((chunk: unknown, ...rest: unknown[]) => {
    tee('out', chunk);
    return (raw.out as (...args: unknown[]) => boolean)(chunk, ...rest);
  }) as typeof process.stdout.write;
  process.stderr.write = ((chunk: unknown, ...rest: unknown[]) => {
    tee('err', chunk);
    return (raw.err as (...args: unknown[]) => boolean)(chunk, ...rest);
  }) as typeof process.stderr.write;

  // 更新链的日志走 `logLine('updater', …)`，与后端输出落在同一个文件里。
  return logFile;
}
