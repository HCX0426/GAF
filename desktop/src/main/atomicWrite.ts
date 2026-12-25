/**
 * JSON 文件的原子写与容错读。
 *
 * 为什么不用裸 `writeFileSync`：进程在写盘中途被杀（升级重启、崩溃、任务管理器结束）
 * 会留下半截 JSON；读侧对坏文件一律回默认值，于是用户的全部设置无声清零，而且看起来
 * 像"程序忘了我的选择"。写临时文件 → fsync → rename 覆盖，任何时刻磁盘上都有一份完整
 * 的旧内容；旧主文件另存 `.bak`，主文件坏了还能从它恢复。
 *
 * 单独一个文件而不是塞进 `config.ts`：这里不碰 electron，能被 `node --test` 直接测。
 */
import fs from 'fs';
import path from 'path';

export function writeJsonAtomic(filePath: string, data: unknown): void {
  fs.mkdirSync(path.dirname(filePath), { recursive: true });
  const tmpPath = `${filePath}.tmp`;
  const fd = fs.openSync(tmpPath, 'w');
  try {
    fs.writeFileSync(fd, JSON.stringify(data, null, 2), 'utf-8');
    fs.fsyncSync(fd);
  } finally {
    fs.closeSync(fd);
  }
  if (fs.existsSync(filePath)) {
    fs.renameSync(filePath, `${filePath}.bak`);
  }
  fs.renameSync(tmpPath, filePath);
}

/** 读并解析；文件不存在、读不动、内容不完整都返回 null（由调用方决定回什么默认值）。 */
export function readJsonOrNull(filePath: string): unknown {
  try {
    if (!fs.existsSync(filePath)) return null;
    return JSON.parse(fs.readFileSync(filePath, 'utf-8')) as unknown;
  } catch {
    return null;
  }
}

/** 主文件优先，坏了读 `.bak`；两个都不行才是 null。 */
export function readJsonWithBackup(filePath: string): unknown {
  return readJsonOrNull(filePath) ?? readJsonOrNull(`${filePath}.bak`);
}
