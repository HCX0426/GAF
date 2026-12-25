/**
 * `migrateStamp.ts` 的直测：node --test desktop/test/migrate-stamp.test.mjs
 *
 * 这块判据的全部风险在「该跑的时候跳过了」：跳过一次 migrate 不报错，只是某张表
 * 缺字段，症状很久以后才浮现。所以下面每条都针对一个「本来会误判成已迁移」的形状。
 */
import assert from 'node:assert/strict';
import { mkdtempSync, mkdirSync, writeFileSync, rmSync, utimesSync } from 'node:fs';
import { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { test } from 'node:test';

const require = createRequire(import.meta.url);
const { alreadyMigrated, migrationFingerprint, recordMigrated } = require('../dist/main/migrateStamp');

/** 造一个最小 Django 工程：两个 app，各带 migrations/ */
function makeProject() {
  const root = mkdtempSync(path.join(tmpdir(), 'gaf-stamp-'));
  const backend = path.join(root, 'backend');
  const data = path.join(root, 'data');
  mkdirSync(data, { recursive: true });
  for (const [app, files] of [
    ['accounts', ['0001_initial.py', '0002_add_field.py']],
    ['tasks', ['0001_initial.py']],
  ]) {
    const dir = path.join(backend, app, 'migrations');
    mkdirSync(dir, { recursive: true });
    writeFileSync(path.join(dir, '__init__.py'), '');
    for (const name of files) writeFileSync(path.join(dir, name), `# ${name}\n`);
  }
  return { root, backend, data };
}

function cleanup(dir) {
  rmSync(dir, { recursive: true, force: true });
}

test('迁移集合没变时判为已迁移', () => {
  const { root, backend, data } = makeProject();
  try {
    assert.equal(alreadyMigrated(data, backend), false, '没记过指纹，必须跑');
    recordMigrated(data, backend);
    assert.equal(alreadyMigrated(data, backend), true);
  } finally {
    cleanup(root);
  }
});

test('新增一个迁移就判为需要重跑', () => {
  const { root, backend, data } = makeProject();
  try {
    recordMigrated(data, backend);
    writeFileSync(path.join(backend, 'tasks', 'migrations', '0002_more.py'), '# new\n');
    assert.equal(alreadyMigrated(data, backend), false, '升级包带来的新迁移不能被跳过');
  } finally {
    cleanup(root);
  }
});

test('同名同大小的迁移内容被改写仍判为需要重跑', () => {
  const { root, backend, data } = makeProject();
  try {
    recordMigrated(data, backend);
    const target = path.join(backend, 'accounts', 'migrations', '0001_initial.py');
    writeFileSync(target, '# 0001_changed.py\n');
    assert.equal(alreadyMigrated(data, backend), false);
  } finally {
    cleanup(root);
  }
});

test('只改 mtime 不触发重跑（安装器会重写文件时间）', () => {
  const { root, backend, data } = makeProject();
  try {
    recordMigrated(data, backend);
    const target = path.join(backend, 'accounts', 'migrations', '0001_initial.py');
    const future = new Date(Date.now() + 60_000);
    utimesSync(target, future, future);
    assert.equal(alreadyMigrated(data, backend), true);
  } finally {
    cleanup(root);
  }
});

test('__init__.py 与非迁移文件不算进指纹', () => {
  const { root, backend, data } = makeProject();
  try {
    recordMigrated(data, backend);
    writeFileSync(path.join(backend, 'accounts', 'migrations', '__init__.py'), '# 改了也没关系\n');
    writeFileSync(path.join(backend, 'accounts', 'migrations', 'helpers.py'), '# 不是迁移\n');
    assert.equal(alreadyMigrated(data, backend), true);
  } finally {
    cleanup(root);
  }
});

test('没有迁移文件时算不出指纹，绝不判为已迁移', () => {
  const root = mkdtempSync(path.join(tmpdir(), 'gaf-stamp-'));
  try {
    const backend = path.join(root, 'backend');
    mkdirSync(backend, { recursive: true });
    assert.equal(migrationFingerprint(backend), null);
    assert.equal(alreadyMigrated(path.join(root, 'data'), backend), false);
  } finally {
    cleanup(root);
  }
});

test('backend 目录不存在时算不出指纹，绝不判为已迁移', () => {
  const root = mkdtempSync(path.join(tmpdir(), 'gaf-stamp-'));
  try {
    assert.equal(alreadyMigrated(path.join(root, 'data'), path.join(root, 'nope')), false);
  } finally {
    cleanup(root);
  }
});

test('指纹文件内容坏了判为需要重跑，不抛错', () => {
  const { root, backend, data } = makeProject();
  try {
    writeFileSync(path.join(data, 'migrate-stamp.txt'), 'garbage\n');
    assert.equal(alreadyMigrated(data, backend), false);
  } finally {
    cleanup(root);
  }
});

test('recordMigrated 在 data 目录不存在时自己建目录', () => {
  const { root, backend, data } = makeProject();
  try {
    const fresh = path.join(data, 'nested', 'deep');
    recordMigrated(fresh, backend);
    assert.equal(alreadyMigrated(fresh, backend), true);
  } finally {
    cleanup(root);
  }
});

test('指纹与文件遍历顺序无关', () => {
  const { root, backend, data } = makeProject();
  try {
    recordMigrated(data, backend);
    const first = migrationFingerprint(backend);
    const second = migrationFingerprint(backend);
    assert.equal(first, second);
    assert.match(first, /^[0-9a-f]{64}$/);
  } finally {
    cleanup(root);
  }
});
