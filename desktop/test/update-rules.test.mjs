/**
 * `updateRules.ts` 的直测：node --test desktop/test/update-rules.test.mjs
 *
 * 不引测试框架：这个壳没有 vitest/jest，而判据恰好不依赖 electron，node 自带 runner
 * 就够。跑之前要先 `npm run build`（tsc 出 dist），下面从编译产物 import。
 */
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { test } from 'node:test';

// 壳编译成 commonjs（`tsconfig.json` 的 `module: "commonjs"`），ESM 具名导入不了。
const require = createRequire(import.meta.url);
const {
  AUTO_DOWNLOAD_WINDOW_MS,
  UPDATE_PREF_DEFAULTS,
  UPDATE_CHECK_INTERVALS,
  UPDATE_CHANNELS,
  allowDowngradeForChannel,
  decideVersion,
  feedForChannel,
  isNewer,
  mirrorFeed,
  normalizeCheckInterval,
  normalizeChannel,
  normalizeMirror,
  normalizeUpdatePrefs,
  parseVersion,
  pickInstallerAsset,
  shouldAutoDownload,
  shouldRelaunchAfterInstall,
  SNAPSHOT_KEEP,
  snapshotDirName,
  snapshotTimeFromName,
  isRestorableSnapshot,
  snapshotsToEvict,
} = require('../dist/main/updateRules.js');

test('检查间隔白名单：认不出的值回 6 小时', () => {
  assert.deepEqual([...UPDATE_CHECK_INTERVALS], [30, 60, 360, 1440]);
  assert.equal(normalizeCheckInterval(30), 30);
  assert.equal(normalizeCheckInterval(1440), 1440);
  // 坏文件里的字符串、超范围数字、null 都回默认
  assert.equal(normalizeCheckInterval('360'), 360);
  assert.equal(normalizeCheckInterval(45), 360);
  assert.equal(normalizeCheckInterval(null), 360);
  assert.equal(normalizeCheckInterval(undefined), 360);
});

test('自动下载：关着不下、已在等重启不下、24 小时内不下', () => {
  const base = { autoDownload: true, alreadyReady: false, lastDownloadAt: null, now: 1e12 };
  assert.equal(shouldAutoDownload(base), true);
  assert.equal(shouldAutoDownload({ ...base, autoDownload: false }), false);
  assert.equal(shouldAutoDownload({ ...base, alreadyReady: true }), false);
  assert.equal(shouldAutoDownload({ ...base, lastDownloadAt: base.now - 1000 }), false);
  assert.equal(
    shouldAutoDownload({ ...base, lastDownloadAt: base.now - AUTO_DOWNLOAD_WINDOW_MS }),
    true,
  );
});

test('版本比较：相等与回退都不算新', () => {
  assert.deepEqual(parseVersion('v1.2.3'), [1, 2, 3]);
  assert.deepEqual(parseVersion('2.0.0-beta.1'), [2, 0, 0]);
  assert.equal(parseVersion('latest'), null);
  assert.equal(isNewer('1.2.4', '1.2.3'), true);
  assert.equal(isNewer('1.2.3', '1.2.3'), false);
  assert.equal(isNewer('1.2.2', '1.2.3'), false);
  assert.equal(isNewer('1.10.0', '1.9.9'), true);
  assert.equal(isNewer('1.2', '1.2.0'), false);
  assert.equal(isNewer(null, '1.2.3'), false);
  assert.equal(isNewer('garbage', '1.2.3'), false);
});

test('单轨判定：整包比线上旧才装', () => {
  assert.equal(decideVersion({ current: '2.0.0', remote: '2.0.1' }), true);
  assert.equal(decideVersion({ current: '2.0.1', remote: '2.0.1' }), false);
  assert.equal(decideVersion({ current: '2.0.2', remote: '2.0.1' }), false);
  assert.equal(decideVersion({ current: '2.0.0', remote: null }), false);
});

test('稳定版不把更旧 Release 当更新；仅 beta 或预发布回落允许降级', () => {
  assert.equal(allowDowngradeForChannel('latest', '2.0.1'), false);
  assert.equal(allowDowngradeForChannel('latest', '2.0.1-beta.1'), true);
  assert.equal(allowDowngradeForChannel('beta', '2.0.1'), true);
});

test('装完必须重启：用户已在退出时不跟安装器抢文件', () => {
  assert.equal(shouldRelaunchAfterInstall({ installed: true, quitting: false }), true);
  assert.equal(shouldRelaunchAfterInstall({ installed: true, quitting: true }), false);
  assert.equal(shouldRelaunchAfterInstall({ installed: false, quitting: false }), false);
});

test('挑安装包：优先 latest.yml 的 path，绝不给 blockmap', () => {
  const assets = [
    { name: 'latest.yml' },
    { name: 'GAF-Setup-2.0.1.exe' },
    { name: 'GAF-Setup-2.0.1.exe.blockmap' },
    { name: 'SHA256SUMS' },
  ];
  assert.equal(pickInstallerAsset(assets), 'GAF-Setup-2.0.1.exe');
  assert.equal(pickInstallerAsset(assets, 'GAF-Setup-2.0.1.exe'), 'GAF-Setup-2.0.1.exe');
  // prefer 指向不存在的资产时退回后缀筛，而不是返回 null
  assert.equal(pickInstallerAsset(assets, 'nope.exe'), 'GAF-Setup-2.0.1.exe');
  // 没有 exe 就没有可下的安装包
  assert.equal(pickInstallerAsset([{ name: 'latest.yml' }]), null);
});

test('更新偏好：缺键逐个兜底，坏间隔回白名单默认值', () => {
  assert.deepEqual(normalizeUpdatePrefs(undefined), UPDATE_PREF_DEFAULTS);
  assert.deepEqual(normalizeUpdatePrefs(null), UPDATE_PREF_DEFAULTS);
  // 老配置文件里只有一部分键：缺的必须回默认值，而不是留 undefined
  // （undefined 在 `if (!prefs.autoInstallOnQuit)` 里是假，会把"开着自动装"静默关掉）
  assert.deepEqual(normalizeUpdatePrefs({ autoDownload: true }), {
    ...UPDATE_PREF_DEFAULTS,
    autoDownload: true,
  });
  // 类型不对的键同样回默认值
  assert.equal(normalizeUpdatePrefs({ autoInstallOnQuit: 'yes' }).autoInstallOnQuit, true);
  assert.equal(normalizeUpdatePrefs({ checkIntervalMinutes: 7 }).checkIntervalMinutes, 360);
  assert.equal(normalizeUpdatePrefs({ checkIntervalMinutes: 30 }).checkIntervalMinutes, 30);
});

test('通道：只认两档，坏值回 stable（不许拐进预发布）', () => {
  assert.deepEqual([...UPDATE_CHANNELS], ['stable', 'beta']);
  assert.equal(normalizeChannel('stable'), 'stable');
  assert.equal(normalizeChannel('beta'), 'beta');
  // 大小写、前后空格、老字段名、非字符串全部回 stable
  assert.equal(normalizeChannel('Beta'), 'stable');
  assert.equal(normalizeChannel(' beta '), 'stable');
  assert.equal(normalizeChannel('nightly'), 'stable');
  assert.equal(normalizeChannel(1), 'stable');
  assert.equal(normalizeChannel(null), 'stable');
  assert.equal(normalizeChannel(undefined), 'stable');
  // 偏好里带的坏通道同样被收窄
  assert.equal(normalizeUpdatePrefs({ channel: 'nightly' }).channel, 'stable');
  assert.equal(normalizeUpdatePrefs({ channel: 'beta' }).channel, 'beta');
  assert.equal(normalizeUpdatePrefs({}).channel, 'stable');
});

test('通道：老配置里的 daily / every 静默落回 stable（不报错、不崩）', () => {
  // 三档时代存下来的值：两档收窄后它们不再是合法档位，但老文件必须能直接读
  assert.equal(normalizeChannel('daily'), 'stable');
  assert.equal(normalizeChannel('every'), 'stable');
  assert.equal(normalizeUpdatePrefs({ channel: 'daily' }).channel, 'stable');
  assert.equal(normalizeUpdatePrefs({ channel: 'every' }).channel, 'stable');
  // 整块偏好照样能读出来，其余键不受影响
  assert.deepEqual(normalizeUpdatePrefs({ channel: 'daily', autoDownload: true }), {
    ...UPDATE_PREF_DEFAULTS,
    autoDownload: true,
  });
});

test('通道 → feed：只有 stable 不认预发布，beta 读 beta.yml', () => {
  assert.deepEqual(feedForChannel('stable'), { channel: 'latest', allowPrerelease: false });
  assert.deepEqual(feedForChannel('beta'), { channel: 'beta', allowPrerelease: true });
});

test('镜像前缀：收 http/https、允许带路径、尾斜杠归一，其余回空串', () => {
  assert.equal(normalizeMirror('https://mirror.example.com'), 'https://mirror.example.com');
  assert.equal(normalizeMirror('https://mirror.example.com/'), 'https://mirror.example.com');
  // GenericProvider 是字符串拼接，前缀可以带路径（不会像 host 覆盖那样被丢掉）
  assert.equal(
    normalizeMirror('https://mirror.example.com/gaf'),
    'https://mirror.example.com/gaf',
  );
  assert.equal(
    normalizeMirror('https://mirror.example.com/gaf//'),
    'https://mirror.example.com/gaf',
  );
  // 端口要带上（前缀是拼 `/<channel>.yml` 的 base，端口丢了就连错地方）
  assert.equal(normalizeMirror('http://10.0.0.5:8080/gaf'), 'http://10.0.0.5:8080/gaf');
  // file:// 是让本地文件冒充更新源，必须拒；ftp 同理
  assert.equal(normalizeMirror('file:///C:/fake'), '');
  assert.equal(normalizeMirror('ftp://mirror.example.com'), '');
  assert.equal(normalizeMirror('mirror.example.com'), '');
  assert.equal(normalizeMirror('   '), '');
  assert.equal(normalizeMirror(42), '');
  assert.equal(normalizeMirror(null), '');
  assert.equal(normalizeMirror(undefined), '');
  // 偏好里带的坏镜像同样被收窄成空串（= 直连）
  assert.equal(normalizeUpdatePrefs({ mirror: 'file:///C:/fake' }).mirror, '');
  assert.equal(normalizeUpdatePrefs({}).mirror, '');
  assert.equal(
    normalizeUpdatePrefs({ mirror: ' https://mirror.example.com/gaf/ ' }).mirror,
    'https://mirror.example.com/gaf',
  );
});

test('镜像 → feed：空串走默认 github，非空换 generic', () => {
  assert.deepEqual(mirrorFeed(''), { provider: 'github' });
  assert.deepEqual(mirrorFeed('https://mirror.example.com/gaf'), {
    provider: 'generic',
    url: 'https://mirror.example.com/gaf',
  });
});

test('升级快照：只留最近两份，刚写的那份永远不删', () => {
  assert.equal(SNAPSHOT_KEEP, 2);
  const names = ['snapshot-2026-01-01T00-00-00', 'snapshot-2026-01-02T00-00-00', 'snapshot-2026-01-03T00-00-00'];
  // 刚写的是最后一个 → 裁掉最旧那份，其余不动
  assert.deepEqual(snapshotsToEvict(names, names[2]), [names[0]]);
  // 份数没超 → 一个都不删（包括保护最新那份的规则不该凭空产生删除）
  assert.deepEqual(snapshotsToEvict(names.slice(0, 2), names[1]), []);
  // 只写了一份 → 空列表
  assert.deepEqual(snapshotsToEvict([names[0]], names[0]), []);
  // 空目录
  assert.deepEqual(snapshotsToEvict([], 'snapshot-x'), []);
});

test('升级快照：名字排错也不会裁掉刚写的那份', () => {
  const newest = 'snapshot-2026-01-01T00-00-00';
  // 故意让"最新"排在第一个：判据保护的是名字而不是下标，所以仍要跳过它。
  const names = [newest, 'snapshot-2026-01-03T00-00-00', 'snapshot-2026-01-02T00-00-00'];
  const doomed = snapshotsToEvict(names, newest);
  assert.equal(doomed.includes(newest), false);
  assert.equal(doomed.length, 1);
});

test('升级快照：keep 小于 1 时除刚写的那份外全删', () => {
  const names = ['a', 'b', 'c'];
  assert.deepEqual(snapshotsToEvict(names, 'c', 0), ['a', 'b']);
  assert.deepEqual(snapshotsToEvict(names, 'a', 0), ['b', 'c']);
});

test('快照目录名：Windows 文件名合法、秒级、可排序', () => {
  const name = snapshotDirName(new Date('2026-03-04T05:06:07.890Z'));
  assert.equal(name, 'snapshot-2026-03-04T05-06-07');
  assert.equal(/[:.]/.test(name), false);
  // 字典序 = 时间序：后一天的名字更大
  assert.ok(snapshotDirName(new Date('2026-03-05T00:00:00Z')) > name);
});

test('快照还原：目录名反解回 UTC 时刻', () => {
  // 写进去时是 UTC，读出来也必须按 UTC —— 少了 Z 会被当本地时间，界面差几个时区。
  assert.equal(
    snapshotTimeFromName('snapshot-2026-03-04T05-06-07'),
    '2026-03-04T05:06:07Z',
  );
  // 时间戳按 UTC 落盘，所以和刚构造的时刻是同一个瞬间（不因机器时区而偏）。
  const now = new Date('2026-03-04T05:06:07.890Z');
  assert.equal(Date.parse(snapshotTimeFromName(snapshotDirName(now))), now.setMilliseconds(0));
  // 不合规的名字返回 null，界面显示「时间不明」而不是崩。
  for (const bad of ['snapshot-x', '', 'snapshot-2026-03-04', 'other-2026-03-04T05-06-07']) {
    assert.equal(snapshotTimeFromName(bad), null);
  }
});

test('快照还原：只认清单里的名字（挡住目录穿越）', () => {
  const available = ['snapshot-2026-03-04T05-06-07', 'snapshot-2026-03-03T05-06-07'];
  assert.equal(isRestorableSnapshot(available, available[0]), true);
  // 渲染进程传什么都可能：拼出去的路径一律不放行。
  for (const evil of ['../../../config.json', 'snapshot-2026-01-01T00-00-00', '', '.']) {
    assert.equal(isRestorableSnapshot(available, evil), false);
  }
  assert.equal(isRestorableSnapshot([], 'snapshot-2026-03-04T05-06-07'), false);
});
