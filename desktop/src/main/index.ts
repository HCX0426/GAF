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
import { checkForUpdates } from './updater';
import { registerBackendCleanup, startBackend, stopBackend } from './backend';

// 配置目录固定为 %APPDATA%\GAF。默认值是 package.json 的 name
// (gaf-desktop), 换名字会让老配置"丢失"——统一成产品名。
app.setName('GAF');

let mainWindow: BrowserWindow | null = null;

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
  createTray(mainWindow);
  registerIpcHandlers(mainWindow);
  checkForUpdates();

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
