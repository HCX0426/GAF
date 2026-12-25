/**
 * Electron 主进程入口
 *
 * 单机安装形态的生命周期: 抢单实例锁 → 拉起后端 → 开窗口。
 * 后端由 {@link startBackend} 管, 退出由 {@link registerBackendCleanup} 回收。
 */
import { app, BrowserWindow, dialog } from 'electron';
import { createMainWindow } from './window';
import { createTray } from './tray';
import { registerIpcHandlers } from './ipc';
import { installLogTee, logLine } from './log';
import { loadConfig } from './config';
import { createUpdater, latestSnapshotDb, updaterAvailable, type Updater } from './updater';
import { coordinateBeforeQuit, createQuitState } from './quitRules';
import {
  getBackendPort,
  registerBackendCleanup,
  restartBackend,
  startBackend,
  stopBackend,
} from './backend';

// 配置目录固定为 %APPDATA%\GAF。默认值是 package.json 的 name
// (gaf-desktop), 换名字会让老配置"丢失"——统一成产品名。
app.setName('GAF');

let mainWindow: BrowserWindow | null = null;
let updater: Updater | null = null;
const quitState = createQuitState();

/**
 * 退出只在这一处协调：先让更新流程决定是否接管，再标记窗口退出并同步回收后端。
 * 更新流程中止时会再次 `app.quit()`；那时它不再接管，走普通收尾。
 */
app.on('before-quit', (event) => {
  coordinateBeforeQuit(
    event,
    () => updater?.onQuitAttempt() ?? false,
    () => quitState.markQuitting(),
    stopBackend,
  );
});

/**
 * 单实例锁。
 *
 * 两个 GAF 会抢同一个 8000 端口和同一个 SQLite 文件 —— 第二个进程起后端必然
 * 失败, 但它的窗口照样弹出来, 用户看到的是"后端连不上"。抢不到锁就把已有
 * 窗口提到前台然后退出。
 */
if (!app.requestSingleInstanceLock()) {
  app.quit();
} else {
  app.on('second-instance', () => {
    if (mainWindow) {
      if (mainWindow.isMinimized()) mainWindow.restore();
      mainWindow.show();
      mainWindow.focus();
    }
  });

  // 日志要在任何子进程之前接上：后端崩在第一秒的话，那几行是唯一的现场。
  // `userData` 在 app ready 之前就能读，所以这里可以提前。
  installLogTee(app.getPath('userData'));
  logLine('shell', `GAF ${app.getVersion()} 启动 (packaged=${app.isPackaged})`);

  registerBackendCleanup();
  bootstrap();
}

/** 应用就绪 → 起后端 → 开窗口 */
async function bootstrap(): Promise<void> {
  await app.whenReady();

  try {
    await startBackend();
  } catch (err) {
    // 后端起不来就没有可用界面: 给可读错误而不是一个白窗口
    const base = err instanceof Error ? err.message : String(err);
    // 升级完起不来的第一嫌疑是 `migrate`。升级前留过库快照的话，把还原路径直接
    // 写进对话框 —— 用户不会知道 `GAF-update-snapshots` 这个目录存在，更不会想到
    // 那是他唯一的回滚路径。
    const snapshot = latestSnapshotDb();
    const hint = snapshot
      ? `\n\n上一次升级前的数据库快照:\n${snapshot}\n` +
        `把它复制回 ${app.getPath('userData')}\\db.sqlite3 即可回滚到升级前。`
      : '';
    const message = base + hint;
    dialog.showErrorBox('GAF 启动失败', message);
    stopBackend();
    app.exit(1);
    return;
  }

  mainWindow = createMainWindow(quitState);
  updater = updaterAvailable()
    ? createUpdater({
        prefs: () => loadConfig().updates,
        stopBackend,
        restartBackend,
        backendPort: () => getBackendPort(),
      })
    : null;
  createTray(mainWindow, updater);
  registerIpcHandlers(mainWindow, updater);

  // 开机检查看开关，定时检查**不看**：那个开关管的是"开机查一次"，而应用挂在托盘里
  // 几天不重启是常态，只有开机检查的机器永远收不到中间发的那版。
  if (updater) {
    if (loadConfig().updates.checkOnStartup) updater.check('startup');
    updater.startPeriodicCheck();
  }

  app.on('activate', () => {
    if (BrowserWindow.getAllWindows().length === 0) {
      mainWindow = createMainWindow(quitState);
    }
  });
}

/** 所有窗口关闭回调（macOS 除外） */
app.on('window-all-closed', () => {
  if (process.platform !== 'darwin') {
    app.quit();
  }
});
