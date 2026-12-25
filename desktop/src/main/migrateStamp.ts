/**
 * 「迁移跑过了吗」的廉价判据 —— 不启动 Django 就能回答。
 *
 * 每次启动都 `manage.py migrate` 要 2.5~3 秒（194 个迁移文件全解析一遍 + 系统检查），
 * 而绝大多数启动库里什么都没变。这里用内容指纹代替那次启动：迁移文件的
 * `(相对路径, sha256(内容))` 排序后哈希。集合或内容一变（升级装了新迁移、或者
 * 开发者改了某个迁移文件）指纹就变，`migrate` 照跑；安装器重写 mtime 不触发重跑。
 *
 * **为什么不用「库里有 django_migrations 表」当判据**：那只能证明「跑过一次」，
 * 证明不了「跑的是当前这版」。升级包里新增了迁移时，这种判据会把新迁移整个跳过，
 * 结果是启动正常、某张表缺字段，报错要到很久以后才浮现 —— 比慢 3 秒贵得多。
 *
 * 指纹是**保守**的：多跑一次 `migrate` 只是慢，少跑一次是坏。所以任何读不懂的情况
 * （目录不存在、权限不足、指纹文件坏了）一律返回「需要跑」。
 */
import { createHash } from 'crypto';
import fs from 'fs';
import path from 'path';

/** 指纹文件名，落在 `GAF_DATA_DIR` 里 —— 与库同目录，库被删时指纹也跟着失效。 */
const STAMP_NAME = 'migrate-stamp.txt';

/**
 * 迁移集合的指纹。
 *
 * 只认 `migrations/` 下 `[0-9]*.py` 形状的文件（Django 的迁移命名约定），
 * `__init__.py` 不算。内容进哈希：同一个文件名被改写也要换指纹。
 *
 * 返回 null 表示「算不出来」，调用方按「需要跑」处理。
 */
export function migrationFingerprint(backendDir: string): string | null {
  let apps: string[];
  try {
    apps = fs
      .readdirSync(backendDir, { withFileTypes: true })
      .filter((entry) => entry.isDirectory())
      .map((entry) => entry.name);
  } catch {
    return null;
  }

  const rows: string[] = [];
  for (const app of apps) {
    const dir = path.join(backendDir, app, 'migrations');
    let names: string[];
    try {
      names = fs.readdirSync(dir);
    } catch {
      continue; // 这个 app 没有 migrations/，正常
    }
    for (const name of names) {
      if (!/^\d.*\.py$/.test(name)) continue;
      try {
        const content = fs.readFileSync(path.join(dir, name));
        const digest = createHash('sha256').update(content).digest('hex');
        rows.push(`${app}/migrations/${name}:${digest}`);
      } catch {
        return null;
      }
    }
  }

  // 一个迁移都没有只可能是路径给错了（真工程至少有 django 自带的那些）。
  // 空集合算出的指纹会让 `migrate` 永久跳过，所以这里宁可返回 null。
  if (rows.length === 0) return null;
  rows.sort();
  return createHash('sha256').update(rows.join('\n')).digest('hex');
}

/**
 * 这次的迁移集合是否已经跑过。
 *
 * @param dataDir 库所在目录（`GAF_DATA_DIR`），指纹写在这里
 * @returns true = 指纹与上次一致，可以跳过 `migrate`
 */
export function alreadyMigrated(dataDir: string, backendDir: string): boolean {
  const current = migrationFingerprint(backendDir);
  if (current === null) return false;
  try {
    return fs.readFileSync(path.join(dataDir, STAMP_NAME), 'utf8').trim() === current;
  } catch {
    return false;
  }
}

/**
 * 记下「这套迁移已经跑完」。
 *
 * 写盘失败不算错误：那只会让下次启动重跑一遍 `migrate`（幂等空跑，慢 3 秒），
 * 不值得让整个启动流程失败。
 */
export function recordMigrated(dataDir: string, backendDir: string): void {
  const current = migrationFingerprint(backendDir);
  if (current === null) return;
  try {
    fs.mkdirSync(dataDir, { recursive: true });
    fs.writeFileSync(path.join(dataDir, STAMP_NAME), `${current}\n`, 'utf8');
  } catch {
    // 见函数注释：失败只是下次重跑
  }
}
