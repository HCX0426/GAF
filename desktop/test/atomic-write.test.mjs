/**
 * `atomicWrite.ts` 的直测：node --test desktop/test/atomic-write.test.mjs
 *
 * 这块的全部风险是「写坏了还装作成功」：升级重启恰好落在写盘中间会留下半截 JSON，
 * 读侧回默认值，用户设置清零且无声。所以下面每条都对着一个「本该失败却被吞掉」的形状。
 */
import assert from 'node:assert/strict';
import { mkdtempSync, rmSync, writeFileSync, existsSync } from 'node:fs';
import { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { test } from 'node:test';

const require = createRequire(import.meta.url);
const { writeJsonAtomic, readJsonOrNull, readJsonWithBackup } = require('../dist/main/atomicWrite');

function withDir(fn) {
  const dir = mkdtempSync(path.join(tmpdir(), 'gaf-atomic-'));
  try {
    fn(dir);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

test('写出来的内容能原样读回，且不留临时文件', () => {
  withDir((dir) => {
    const file = path.join(dir, 'config.json');
    writeJsonAtomic(file, { serverUrl: 'http://127.0.0.1:8000', updates: { channel: 'beta' } });
    assert.deepEqual(readJsonOrNull(file), {
      serverUrl: 'http://127.0.0.1:8000',
      updates: { channel: 'beta' },
    });
    assert.equal(existsSync(`${file}.tmp`), false, '临时文件必须被 rename 走');
  });
});

test('目录不存在时自己建', () => {
  withDir((dir) => {
    const file = path.join(dir, 'nested', 'deep', 'config.json');
    writeJsonAtomic(file, { ok: true });
    assert.deepEqual(readJsonOrNull(file), { ok: true });
  });
});

test('覆盖时旧内容留成 .bak', () => {
  withDir((dir) => {
    const file = path.join(dir, 'config.json');
    writeJsonAtomic(file, { v: 1 });
    writeJsonAtomic(file, { v: 2 });
    assert.deepEqual(readJsonOrNull(file), { v: 2 });
    assert.deepEqual(readJsonOrNull(`${file}.bak`), { v: 1 }, '.bak 该是上一份完整内容');
  });
});

test('主文件是半截 JSON 时读回 .bak，而不是回默认值', () => {
  withDir((dir) => {
    const file = path.join(dir, 'config.json');
    writeJsonAtomic(file, { theme: 'dark', keep: true });
    writeJsonAtomic(file, { theme: 'light', keep: true });
    // 模拟写到一半被杀：主文件只剩前 20 个字符
    writeFileSync(file, JSON.stringify({ theme: 'light', keep: true }).slice(0, 20));
    assert.equal(readJsonOrNull(file), null, '坏文件必须判为读不出来');
    assert.deepEqual(readJsonWithBackup(file), { theme: 'dark', keep: true }, '该退回 .bak 而不是默认值');
  });
});

test('主文件与 .bak 都没有才是 null', () => {
  withDir((dir) => {
    const file = path.join(dir, 'config.json');
    assert.equal(readJsonWithBackup(file), null);
    assert.equal(readJsonOrNull(path.join(dir, 'missing.json')), null);
  });
});
