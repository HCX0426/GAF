/** `respawnBackoff.ts` 的退避口径直测：只测纯函数，起进程与 Electron 不进单测。 */
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { test } from 'node:test';

const require = createRequire(import.meta.url);
const { respawnDelay } = require('../dist/main/respawnBackoff');

test('退避按 1s/2s/4s… 指数增长并封顶 30s', () => {
  assert.deepEqual(
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 12].map(respawnDelay),
    [1000, 2000, 4000, 8000, 16000, 30000, 30000, 30000, 30000, 30000],
  );
});
