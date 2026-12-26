# desktop-shell-lifecycle

## 入口

`index.ts`（Electron 主进程入口，`app.setName('GAF')` → 单实例锁 → `installLogTee` → `registerBackendCleanup()` → `bootstrap()`）。

## 职责

- 单实例锁、日志接管、窗口创建与激活、托盘/自启、IPC 注册。
- 拉起并自愈本地后端（`daphne`）与 Worker（`python -m src`）：探端口、8000 被占则顺延（最多 50 个）、崩溃退避重启、退出回收整棵子进程树。
- 数据目录与配置原子落盘、升级迁移指纹；启动失败弹窗带数据库快照还原提示。
- **不管**：更新包下载、Release 清单、安装与重启（交给 `desktop-updater-release`），也不管后端业务路由。

## 依赖

- Electron、Node 内置模块；同目录 `backend.ts`、`config.ts`、`atomicWrite.ts`、`migrateStamp.ts`、`window.ts`、`startupFlow.ts`、`quitRules.ts`、`tray.ts`、`autostart.ts`、`ipc.ts`、`log.ts`、`respawnBackoff.ts`。
- 对 `updateRules.ts` **只读**（经 `config.ts` 取 `UPDATE_PREF_DEFAULTS` / `normalizeUpdatePrefs`）；`updater.ts` 由 `bootstrap()` 注入依赖后装配。
- 根由 Electron `userData` 与运行时布局推导，禁止硬编码绝对路径。

## 接口

- `backend.ts`：`startBackend()`、`stopBackend()`、`restartBackend()`、`registerBackendCleanup()`、`getBackendPort()`、`isBackendPortProbed()`、`findFreePort(start = 8000, signal?)`、`resolveRuntimeLayout()`、`isPackagedRuntime(layout)`。后端健康后再拉起 Worker，端口由同一个 `getBackendPort()` 注入 `GAF_SERVER_URL`。
- `startupFlow.ts`：`runStartupFlow()`（先亮加载窗、并行起后端、就绪后导航，退出/销毁/失败时截断）；`quitRules.ts`：`createQuitState()`、`hideOnWindowClose()`、`coordinateBeforeQuit()`。
- `config.ts`：`loadConfig()`、`saveConfig(config: Partial<AppConfig>)`（`AppConfig` 含 `serverUrl` / `minimizeToTray` / `autoStart` / `windowBounds` / `updates`）。
- `atomicWrite.ts`：`writeJsonAtomic(filePath, data)`、`readJsonOrNull(filePath)`、`readJsonWithBackup(filePath)`。
- `migrateStamp.ts`：`migrationFingerprint(backendDir)`、`alreadyMigrated(dataDir, backendDir)`、`recordMigrated(dataDir, backendDir)`。
- `tray.ts`：`createTray(mainWindow, updater?, updatesReady?)`、`refreshTrayMenu()`、`showTrayNotification(title, body)`；`autostart.ts`：`getAutoStart()`、`setAutoStart(enabled)`。

## 测试/验证

`cd desktop; npm test`（先 `tsc -p tsconfig.json`，再 `node --test "test/*.test.mjs"`）。相关用例：`test/atomic-write.test.mjs`、`test/backend-start-cancel.test.mjs`、`test/backend-respawn.test.mjs`、`test/builder-speed.test.mjs`、`test/migrate-stamp.test.mjs`、`test/package-guard.test.mjs`、`test/quit-rules.test.mjs`、`test/startup-flow.test.mjs`。
