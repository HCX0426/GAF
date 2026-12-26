import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { test } from 'node:test';

const require = createRequire(import.meta.url);
const { DEFAULT_COMPRESSION_LEVEL, buildEnv } = require('../scripts/run-electron-builder.cjs');

test('NSIS 默认使用打包速度优先的 7z level 3', () => {
  assert.equal(DEFAULT_COMPRESSION_LEVEL, '3');
  assert.equal(buildEnv({}).ELECTRON_BUILDER_COMPRESSION_LEVEL, '3');
});

test('允许显式覆盖压缩级别，非法值回退 3', () => {
  assert.equal(
    buildEnv({ ELECTRON_BUILDER_COMPRESSION_LEVEL: '9' }).ELECTRON_BUILDER_COMPRESSION_LEVEL,
    '9',
  );
  assert.equal(
    buildEnv({ ELECTRON_BUILDER_COMPRESSION_LEVEL: '0' }).ELECTRON_BUILDER_COMPRESSION_LEVEL,
    '3',
  );
});
