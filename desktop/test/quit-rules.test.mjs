import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { test } from 'node:test';

const require = createRequire(import.meta.url);
const {
  coordinateBeforeQuit,
  createQuitState,
  hideOnWindowClose,
} = require('../dist/main/quitRules');

function closeWindow(minimizeToTray, quitState) {
  let prevented = false;
  let hidden = false;
  const handled = hideOnWindowClose(
    {
      preventDefault() {
        prevented = true;
      },
    },
    minimizeToTray,
    quitState,
    () => {
      hidden = true;
    },
  );
  return { handled, prevented, hidden };
}

test('普通点击关闭按钮时按设置最小化到托盘', () => {
  const result = closeWindow(true, createQuitState());
  assert.deepEqual(result, { handled: true, prevented: true, hidden: true });
});

test('app.quit 触发 before-quit 后放行窗口关闭', () => {
  const quitState = createQuitState();
  quitState.markQuitting();
  const result = closeWindow(true, quitState);
  assert.deepEqual(result, { handled: false, prevented: false, hidden: false });
});

test('关闭最小化到托盘时不拦截普通关窗', () => {
  const result = closeWindow(false, createQuitState());
  assert.deepEqual(result, { handled: false, prevented: false, hidden: false });
});

test('普通退出会标记窗口退出并回收后端', () => {
  let prevented = false;
  let marked = 0;
  let stopped = 0;
  const taken = coordinateBeforeQuit(
    {
      preventDefault() {
        prevented = true;
      },
    },
    () => false,
    () => {
      marked += 1;
    },
    () => {
      stopped += 1;
    },
  );
  assert.equal(taken, false);
  assert.equal(prevented, false);
  assert.equal(marked, 1);
  assert.equal(stopped, 1);
});

test('更新流程接管退出时保留窗口和后端', () => {
  let prevented = false;
  let marked = 0;
  let stopped = 0;
  const taken = coordinateBeforeQuit(
    {
      preventDefault() {
        prevented = true;
      },
    },
    () => true,
    () => {
      marked += 1;
    },
    () => {
      stopped += 1;
    },
  );
  assert.equal(taken, true);
  assert.equal(prevented, true);
  assert.equal(marked, 0);
  assert.equal(stopped, 0);
});
