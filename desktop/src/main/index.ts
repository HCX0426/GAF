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
import { createUpdater, updaterAvailable, type Updater } from './updater';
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
    const message = err instanceof Error ? err.message : String(err);
    dialog.showErrorBox('GAF 启动失败', message);
    stopBackend();
    app.exit(1);
    return;
  }

  mainWindow = createMainWindow();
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
      mainWindow = createMainWindow();
    }
  });
}

/** 所有窗口关闭回调（macOS 除外） */
app.on('window-all-closed', () => {
  if (process.platform !== 'darwin') {
    app.quit();
  }
});

/**
 * 退出时自动装（`autoInstallOnQuit` 开着且已下载好）。
 *
 * `preventDefault` 把这一轮退出交给安装器：它内部会先停后端、等端口空出来、
 * 再 `quitAndInstall`。中止路上安装器自己调 `app.quit()`，那时状态已是 error，
 * `onQuitAttempt` 返回 false，走普通收尾 —— 不会死循环。
 *
 * 排在 `backend.ts` 的 `before-quit` 收尾之后注册：即使这里判 false，后端照常被回收。
 */
app.on('before-quit', (event) => {
  if (updater && updater.onQuitAttempt()) {
    event.preventDefault();
  }
});
