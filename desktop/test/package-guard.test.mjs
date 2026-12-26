import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { createRequire } from 'node:module';
import { test } from 'node:test';

const require = createRequire(import.meta.url);
const { validatePackagedResources } = require('../scripts/after-pack.cjs');

function makeResources() {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'gaf-package-guard-'));
  const files = [
    'app/backend/manage.py',
    'app/frontend/dist/index.html',
    'app/resources/GAF Default/manifest.json',
    'app/worker/src/__main__.py',
    'app/worker/src/core/config_migrator.py',
  ];
  for (const relativePath of files) {
    const fullPath = path.join(root, relativePath);
    fs.mkdirSync(path.dirname(fullPath), { recursive: true });
    fs.writeFileSync(fullPath, '# fixture\n');
  }
  return root;
}

test('完整安装资源通过校验', () => {
  const root = makeResources();
  try {
    assert.equal(validatePackagedResources(root), 5);
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test('缺少 Worker 或配置迁移入口时拒绝发布', () => {
  const root = makeResources();
  try {
    fs.rmSync(path.join(root, 'app/worker/src/core/config_migrator.py'));
    assert.throws(
      () => validatePackagedResources(root),
      /app\/worker\/src\/core\/config_migrator\.py/,
    );
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test('缺少默认资源包时拒绝发布', () => {
  const root = makeResources();
  try {
    fs.rmSync(path.join(root, 'app/resources'), { recursive: true, force: true });
    assert.throws(() => validatePackagedResources(root), /默认资源包/);
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test('密钥、环境文件和 SQLite 运行文件不得进入安装包', () => {
  const root = makeResources();
  try {
    const backend = path.join(root, 'app/backend');
    fs.writeFileSync(path.join(backend, '.secret_key'), 'secret');
    fs.writeFileSync(path.join(backend, '.env'), 'TOKEN=secret');
    fs.writeFileSync(path.join(backend, 'db.sqlite3-shm'), 'state');
    fs.mkdirSync(path.join(backend, 'backend_logs'), { recursive: true });
    fs.writeFileSync(path.join(backend, 'backend_logs/run.log'), 'log');

    assert.throws(
      () => validatePackagedResources(root),
      (error) => {
        assert.match(error.message, /\.secret_key/);
        assert.match(error.message, /\.env/);
        assert.match(error.message, /db\.sqlite3-shm/);
        assert.match(error.message, /backend_logs\/run\.log/);
        return true;
      },
    );
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});
