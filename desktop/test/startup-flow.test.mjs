import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { test } from 'node:test';

const require = createRequire(import.meta.url);
const { runStartupFlow } = require('../dist/main/startupFlow');

function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

function fakeWindow() {
  let destroyed = false;
  let hidden = 0;
  return {
    isDestroyed: () => destroyed,
    hide: () => {
      hidden += 1;
    },
    destroy: () => {
      destroyed = true;
    },
    hidden: () => hidden,
  };
}

test('先创建并显示窗口，再与后端并行启动，健康后导航', async () => {
  const events = [];
  const backend = deferred();
  const window = fakeWindow();

  const flow = runStartupFlow({
    isQuitting: () => false,
    createWindow: () => {
      events.push('window');
      return window;
    },
    startBackend: () => {
      events.push('backend');
      return backend.promise;
    },
    hideWindow: () => {},
    navigate: () => {
      events.push('navigate');
    },
    onBackendError: () => {
      events.push('error');
    },
  });

  assert.deepEqual(events, ['window', 'backend']);
  backend.resolve();
  assert.equal(await flow, window);
  assert.deepEqual(events, ['window', 'backend', 'navigate']);
});

test('后端启动期间开始退出时不导航', async () => {
  const backend = deferred();
  let quitting = false;
  let navigated = 0;
  const window = fakeWindow();

  const flow = runStartupFlow({
    isQuitting: () => quitting,
    createWindow: () => window,
    startBackend: () => backend.promise,
    hideWindow: () => {},
    navigate: () => {
      navigated += 1;
    },
    onBackendError: () => {},
  });

  quitting = true;
  backend.resolve();
  assert.equal(await flow, null);
  assert.equal(navigated, 0);
});

test('后端失败先隐藏加载窗口，再由错误处理展示提示', async () => {
  const events = [];
  const window = fakeWindow();
  const failure = new Error('migrate failed');

  const result = await runStartupFlow({
    isQuitting: () => false,
    createWindow: () => window,
    startBackend: () => Promise.reject(failure),
    hideWindow: (target) => {
      events.push('hide');
      target.hide();
    },
    navigate: () => {
      events.push('navigate');
    },
    onBackendError: (error) => {
      events.push(error === failure ? 'error' : 'wrong-error');
    },
  });

  assert.equal(result, null);
  assert.equal(window.hidden(), 1);
  assert.deepEqual(events, ['hide', 'error']);
});

test('窗口销毁后迟到的健康结果不会再导航或重建', async () => {
  const backend = deferred();
  const window = fakeWindow();
  let created = 0;
  let navigated = 0;

  const flow = runStartupFlow({
    isQuitting: () => false,
    createWindow: () => {
      created += 1;
      return window;
    },
    startBackend: () => backend.promise,
    hideWindow: () => {},
    navigate: () => {
      navigated += 1;
    },
    onBackendError: () => {},
  });

  window.destroy();
  backend.resolve();
  assert.equal(await flow, null);
  assert.equal(created, 1);
  assert.equal(navigated, 0);
});

test('启动期间开始退出时，迟到的后端失败不再弹错误框', async () => {
  const backend = deferred();
  let quitting = false;
  let hidden = 0;
  let handled = 0;
  const window = fakeWindow();

  const flow = runStartupFlow({
    isQuitting: () => quitting,
    createWindow: () => window,
    startBackend: () => backend.promise,
    hideWindow: () => {
      hidden += 1;
    },
    navigate: () => {},
    onBackendError: () => {
      handled += 1;
    },
  });

  quitting = true;
  backend.reject(new Error('late failure'));
  assert.equal(await flow, null);
  assert.equal(hidden, 0);
  assert.equal(handled, 0);
});

test('窗口已销毁但应用未退出时，后端失败仍交给错误处理', async () => {
  const backend = deferred();
  const window = fakeWindow();
  const failure = new Error('missing runtime');
  let hidden = 0;
  let received = null;

  const flow = runStartupFlow({
    isQuitting: () => false,
    createWindow: () => window,
    startBackend: () => backend.promise,
    hideWindow: () => {
      hidden += 1;
    },
    navigate: () => {},
    onBackendError: (error) => {
      received = error;
    },
  });

  window.destroy();
  backend.reject(failure);
  assert.equal(await flow, null);
  assert.equal(hidden, 0);
  assert.equal(received, failure);
});

test('导航应用页面失败时隐藏加载窗口并进入错误处理', async () => {
  const failure = new Error('page failed to load');
  const window = fakeWindow();
  let hidden = 0;
  let received = null;

  const result = await runStartupFlow({
    isQuitting: () => false,
    createWindow: () => window,
    startBackend: () => Promise.resolve(),
    hideWindow: (target) => {
      hidden += 1;
      target.hide();
    },
    navigate: () => Promise.reject(failure),
    onBackendError: (error) => {
      received = error;
    },
  });

  assert.equal(result, null);
  assert.equal(hidden, 1);
  assert.equal(window.hidden(), 1);
  assert.equal(received, failure);
});

test('已进入退出态时不再创建窗口或启动后端', async () => {
  let created = 0;
  let started = 0;

  const result = await runStartupFlow({
    isQuitting: () => true,
    createWindow: () => {
      created += 1;
      return fakeWindow();
    },
    startBackend: () => {
      started += 1;
      return Promise.resolve();
    },
    hideWindow: () => {},
    navigate: () => {},
    onBackendError: () => {},
  });

  assert.equal(result, null);
  assert.equal(created, 0);
  assert.equal(started, 0);
});

test('导航期间窗口销毁时，迟到的加载失败不弹启动错误框', async () => {
  const navigation = deferred();
  const window = fakeWindow();
  let hidden = 0;
  let handled = 0;

  const flow = runStartupFlow({
    isQuitting: () => false,
    createWindow: () => window,
    startBackend: () => Promise.resolve(),
    hideWindow: () => {
      hidden += 1;
    },
    navigate: () => navigation.promise,
    onBackendError: () => {
      handled += 1;
    },
  });

  await Promise.resolve();
  window.destroy();
  navigation.reject(new Error('window closed during navigation'));

  assert.equal(await flow, null);
  assert.equal(hidden, 0);
  assert.equal(handled, 0);
});
