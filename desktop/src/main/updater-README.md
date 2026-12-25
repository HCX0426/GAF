# desktop-updater-release

## 入口

`updater.ts`（`createUpdater(options)`，由 `index.ts` 注入依赖后装配）；纯判据在同目录 `updateRules.ts`，不 import Electron，`node --test` 可直测。

## 职责

- 更新判据与偏好：通道 `stable` / `beta`、镜像、检查间隔、24 小时自动下载节流、安装后是否重启。
- 下载与安装前后编排：停后端 → 等端口真空 → 备份数据库 → 安装 → 自动重启；退出时自动装走 `onQuitAttempt()`，不用 `autoInstallOnAppQuit`。
- 升级快照查看与回滚（回滚前先给当前库留副本，停后端后再覆盖）。
- **不管**：shell 生命周期、窗口/托盘创建、后端启动与自愈；dev 态（未打包）整条不装配。

## 依赖

- Electron `app`、`dialog`，`electron-updater`；注入接口 `prefs()` / `stopBackend()` / `restartBackend()` / `backendPort()`。
- `updateRules.ts` 提供纯函数与 `UpdatePrefs`；日志走 `log.ts`。
- 安装包是单一产物（壳 + Django 后端 + 便携 Python，见 `desktop/electron-builder.yml`），不做后端单独发版；不照搬 magpie 的重型 attest/delta。

## 接口

- `createUpdater(options: UpdaterOptions): Updater`、`updaterAvailable()`、`snapshotRoot()`、`latestSnapshotDb()`、`UPDATE_PREF_DEFAULTS`。
- `Updater`：`state()`、`onStateChange(fn)`、`check('startup' | 'manual')`、`download()`、`install()`、`startPeriodicCheck()`、`rescheduleIfRunning()`、`applyPrefs()`、`onQuitAttempt()`、`snapshots()`、`restoreSnapshot(name)`。
- `UpdateState`：`idle` / `checking` / `available` / `downloading` / `ready` / `uptodate` / `error`。
- 纯判据：`decideVersion()`、`shouldAutoDownload()`、`shouldRelaunchAfterInstall()`、`pickInstallerAsset()`、`feedForChannel()`、`mirrorFeed()`、快照筛选函数。
- 发版时三处版本需串行修改：`backend/config/app_info.py:8`、`desktop/package.json:3`、`pyproject.toml:5`。

## 测试/验证

`cd desktop; npm test` → `test/update-rules.test.mjs` 覆盖纯判据；安装/重启编排只能在打包后的 Windows 安装包上实测（GitHub Release 源）。
