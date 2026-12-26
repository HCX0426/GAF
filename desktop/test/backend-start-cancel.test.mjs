/** 后端启动取消竞态：Electron 壳退出后，探测/迁移/健康轮询不得再派生进程。 */
import assert from 'node:assert/strict';
import { EventEmitter } from 'node:events';
import fs from 'node:fs';
import { createRequire } from 'node:module';
import net from 'node:net';
import os from 'node:os';
import path from 'node:path';
import { test } from 'node:test';

const require = createRequire(import.meta.url);
const childProcess = require('node:child_process');
const Module = require('node:module');

function createFixture() {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'gaf-backend-cancel-'));
  const resourcesRoot = path.join(root, 'resources');
  const runtimeDir = path.join(resourcesRoot, 'runtime', 'python');
  const backendDir = path.join(resourcesRoot, 'app', 'backend');
  const migrationDir = path.join(backendDir, 'demo', 'migrations');
  const workerDir = path.join(resourcesRoot, 'app', 'worker');
  const userDataDir = path.join(root, 'userData');
  fs.mkdirSync(runtimeDir, { recursive: true });
  fs.mkdirSync(migrationDir, { recursive: true });
  fs.mkdirSync(path.join(workerDir, 'src'), { recursive: true });
  fs.mkdirSync(userDataDir, { recursive: true });
  fs.writeFileSync(path.join(runtimeDir, 'python.exe'), '');
  fs.writeFileSync(path.join(migrationDir, '0001_initial.py'), '# fixture\n');
  fs.writeFileSync(path.join(workerDir, 'src', '__main__.py'), '# fixture\n');

  const hadResourcesPath = Object.prototype.hasOwnProperty.call(process, 'resourcesPath');
  const previousResourcesPath = process.resourcesPath;
  process.resourcesPath = resourcesRoot;
  return {
    root,
    resourcesRoot,
    userDataDir,
    restore() {
      if (hadResourcesPath) process.resourcesPath = previousResourcesPath;
      else delete process.resourcesPath;
      fs.rmSync(root, { recursive: true, force: true });
    },
  };
}

function loadBackend(root) {
  const originalLoad = Module._load;
  Module._load = function patchedLoad(request, parent, isMain) {
    if (request === 'electron') {
      return {
        app: {
          isPackaged: true,
          getPath: () => path.join(root, 'userData'),
        },
      };
    }
    return originalLoad.call(this, request, parent, isMain);
  };
  try {
    const backendPath = require.resolve('../dist/main/backend');
    delete require.cache[backendPath];
    return require(backendPath);
  } finally {
    Module._load = originalLoad;
  }
}

function fakeChild() {
  const child = new EventEmitter();
  child.stdout = null;
  child.stderr = null;
  child.pid = undefined;
  return child;
}

function installNetMock(mode) {
  const originalCreateServer = net.createServer;
  const servers = [];
  net.createServer = () => {
    const server = new EventEmitter();
    server.listening = false;
    server.listen = (port) => {
      servers.push(server);
      server.port = port;
      if (mode === 'free') {
        server.listening = true;
        queueMicrotask(() => server.emit('listening'));
      } else if (mode === 'occupied') {
        queueMicrotask(() => {
          const error = new Error('address already in use');
          error.code = 'EADDRINUSE';
          server.emit('error', error);
        });
      }
    };
    server.close = (callback) => {
      server.listening = false;
      callback?.();
    };
    return server;
  };
  return {
    servers,
    restore() {
      net.createServer = originalCreateServer;
    },
  };
}

async function waitFor(predicate, timeoutMs = 1000) {
  const deadline = Date.now() + timeoutMs;
  while (!predicate()) {
    if (Date.now() >= deadline) throw new Error('等待测试条件超时');
    await new Promise((resolve) => setTimeout(resolve, 5));
  }
}

async function withTimeout(promise, timeoutMs = 1000) {
  let timer;
  try {
    return await Promise.race([
      promise,
      new Promise((_, reject) => {
        timer = setTimeout(() => reject(new Error(`操作超过 ${timeoutMs}ms 未结束`)), timeoutMs);
      }),
    ]);
  } finally {
    clearTimeout(timer);
  }
}

test('停止会取消端口探测，且不再派生任何进程', async () => {
  const fixture = createFixture();
  const netMock = installNetMock('pending');
  const originalSpawn = childProcess.spawn;
  let spawnCount = 0;
  childProcess.spawn = () => {
    spawnCount += 1;
    return fakeChild();
  };
  let backend;
  try {
    backend = loadBackend(fixture.root);
    const startup = backend.startBackend();
    await waitFor(() => netMock.servers.length === 1);

    backend.stopBackend();
    await withTimeout(assert.rejects(startup, { name: 'AbortError' }));
    await new Promise((resolve) => setTimeout(resolve, 20));
    assert.equal(spawnCount, 0);
  } finally {
    backend?.stopBackend();
    childProcess.spawn = originalSpawn;
    netMock.restore();
    fixture.restore();
  }
});

test('占用端口身份检查卡住时，停止会立即取消请求', async () => {
  const fixture = createFixture();
  const netMock = installNetMock('occupied');
  const originalSpawn = childProcess.spawn;
  const originalFetch = globalThis.fetch;
  let spawnCount = 0;
  let fetchCalls = 0;
  childProcess.spawn = () => {
    spawnCount += 1;
    return fakeChild();
  };
  globalThis.fetch = () => {
    fetchCalls += 1;
    return new Promise(() => {});
  };
  let backend;
  try {
    backend = loadBackend(fixture.root);
    const startup = backend.startBackend();
    await waitFor(() => fetchCalls === 1);

    backend.stopBackend();
    await withTimeout(assert.rejects(startup, { name: 'AbortError' }));
    await new Promise((resolve) => setTimeout(resolve, 20));
    assert.equal(spawnCount, 0);
  } finally {
    backend?.stopBackend();
    globalThis.fetch = originalFetch;
    childProcess.spawn = originalSpawn;
    netMock.restore();
    fixture.restore();
  }
});

test('迁移中停止会立即取消等待，不写迁移指纹也不启动 daphne', async () => {
  const fixture = createFixture();
  const netMock = installNetMock('free');
  const originalSpawn = childProcess.spawn;
  const spawned = [];
  childProcess.spawn = (_command, args) => {
    const child = fakeChild();
    spawned.push({ args, child });
    return child;
  };
  let backend;
  try {
    backend = loadBackend(fixture.root);
    const startup = backend.startBackend();
    await waitFor(() => spawned.length === 1);
    assert.deepEqual(spawned[0].args, ['manage.py', 'migrate', '--noinput']);

    backend.stopBackend();
    await withTimeout(assert.rejects(startup, { name: 'AbortError' }));
    await new Promise((resolve) => setTimeout(resolve, 20));
    assert.equal(spawned.length, 1);
    assert.equal(fs.existsSync(path.join(fixture.userDataDir, 'migrate-stamp.txt')), false);
  } finally {
    backend?.stopBackend();
    childProcess.spawn = originalSpawn;
    netMock.restore();
    fixture.restore();
  }
});

test('健康轮询中停止会立即结束，不等 90 秒超时也不再派生进程', async () => {
  const fixture = createFixture();
  const netMock = installNetMock('free');
  const originalSpawn = childProcess.spawn;
  const originalFetch = globalThis.fetch;
  const spawned = [];
  let fetchCalls = 0;
  childProcess.spawn = (_command, args) => {
    const child = fakeChild();
    spawned.push({ args, child });
    if (args.includes('migrate')) queueMicrotask(() => child.emit('exit', 0, null));
    return child;
  };
  globalThis.fetch = () => {
    fetchCalls += 1;
    return new Promise(() => {});
  };
  let backend;
  try {
    backend = loadBackend(fixture.root);
    const startup = backend.startBackend();
    await waitFor(() => spawned.length === 2 && fetchCalls === 1);

    backend.stopBackend();
    await withTimeout(assert.rejects(startup, { name: 'AbortError' }));
    await new Promise((resolve) => setTimeout(resolve, 20));
    assert.equal(spawned.length, 2);
  } finally {
    backend?.stopBackend();
    globalThis.fetch = originalFetch;
    childProcess.spawn = originalSpawn;
    netMock.restore();
    fixture.restore();
  }
});

test('已有外部 GAF 后端时继续复用，不派生也不误杀', async () => {
  const fixture = createFixture();
  const netMock = installNetMock('occupied');
  const originalSpawn = childProcess.spawn;
  const originalFetch = globalThis.fetch;
  let spawnCount = 0;
  childProcess.spawn = () => {
    spawnCount += 1;
    return fakeChild();
  };
  globalThis.fetch = async () => ({
    ok: true,
    json: async () => ({ status: 'degraded', checks: { db: 'pass' } }),
  });
  let backend;
  try {
    backend = loadBackend(fixture.root);
    await backend.startBackend();
    assert.equal(netMock.servers.length, 1);
    assert.equal(spawnCount, 0);
    assert.equal(backend.isBackendPortProbed(), true);
    assert.equal(backend.getBackendPort(), 8000);
  } finally {
    backend?.stopBackend();
    globalThis.fetch = originalFetch;
    childProcess.spawn = originalSpawn;
    netMock.restore();
    fixture.restore();
  }
});

test('后端就绪后会拉起本地 Worker，并带上真实端口与用户数据目录', async () => {
  const fixture = createFixture();
  const netMock = installNetMock('free');
  const originalSpawn = childProcess.spawn;
  const originalSpawnSync = childProcess.spawnSync;
  const originalFetch = globalThis.fetch;
  const spawned = [];
  const kills = [];
  let nextPid = 100;
  childProcess.spawn = (command, args, options) => {
    const child = fakeChild();
    child.pid = nextPid;
    nextPid += 1;
    spawned.push({ command, args, options, child });
    if (args.includes('migrate')) queueMicrotask(() => child.emit('exit', 0, null));
    return child;
  };
  childProcess.spawnSync = (command, args) => {
    kills.push({ command, args });
    return { status: 0 };
  };
  globalThis.fetch = async () => ({
    ok: true,
    json: async () => ({ status: 'pass', checks: { db: 'pass' } }),
  });
  let backend;
  try {
    backend = loadBackend(fixture.root);
    await backend.startBackend();

    assert.equal(spawned.length, 3);
    assert.deepEqual(spawned[0].args, ['manage.py', 'migrate', '--noinput']);
    assert.ok(spawned[1].args.includes('daphne'));
    assert.deepEqual(spawned[2].args, ['-m', 'src', '--log-level', 'INFO']);
    assert.equal(spawned[2].options.cwd, path.join(fixture.resourcesRoot, 'app', 'worker'));
    assert.equal(
      spawned[2].options.env.GAF_SERVER_URL,
      'ws://127.0.0.1:8000/ws/protocol/agents/',
    );
    assert.equal(spawned[2].options.env.GAF_ALLOW_LOCALHOST_BYPASS, '1');
    assert.equal(spawned[2].options.env.GAF_DATA_DIR, fixture.userDataDir);
    assert.equal(
      spawned[2].options.env.GAF_DEBUG_DIR,
      path.join(fixture.userDataDir, 'debug'),
    );

    backend.stopBackend();
    assert.equal(kills.length, 2);
    assert.deepEqual(
      new Set(kills.map((entry) => entry.args.join(' '))),
      new Set(['/PID 101 /T /F', '/PID 102 /T /F']),
    );
  } finally {
    backend?.stopBackend();
    globalThis.fetch = originalFetch;
    childProcess.spawn = originalSpawn;
    childProcess.spawnSync = originalSpawnSync;
    netMock.restore();
    fixture.restore();
  }
});

test('停止后重启会使用新的启动令牌，旧启动不能复活', async () => {
  const fixture = createFixture();
  const netMock = installNetMock('pending');
  const originalSpawn = childProcess.spawn;
  let spawnCount = 0;
  childProcess.spawn = () => {
    spawnCount += 1;
    return fakeChild();
  };
  let backend;
  try {
    backend = loadBackend(fixture.root);
    const firstStartup = backend.startBackend();
    const firstRejected = assert.rejects(firstStartup, { name: 'AbortError' });
    await waitFor(() => netMock.servers.length === 1);

    backend.stopBackend();
    backend.restartBackend();
    await waitFor(() => netMock.servers.length === 2);
    backend.stopBackend();
    await withTimeout(firstRejected);
    await new Promise((resolve) => setTimeout(resolve, 20));
    assert.equal(spawnCount, 0);
  } finally {
    backend?.stopBackend();
    childProcess.spawn = originalSpawn;
    netMock.restore();
    fixture.restore();
  }
});
