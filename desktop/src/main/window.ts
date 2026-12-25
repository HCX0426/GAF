/**
 * BrowserWindow 管理
 * 创建主窗口、管理窗口生命周期
 */
import { BrowserWindow, shell } from 'electron';
import path from 'path';
import { loadConfig } from './config';
import { hideOnWindowClose, type QuitState } from './quitRules';

/** 创建主窗口 */
export function createMainWindow(quitState: QuitState): BrowserWindow {
  const config = loadConfig();

  const mainWindow = new BrowserWindow({
    width: 1280,
    height: 800,
    minWidth: 960,
    minHeight: 600,
    title: 'GAF - 通用自动化框架',
    icon: path.join(__dirname, '../../resources/icon.png'),
    webPreferences: {
      preload: path.join(__dirname, '../preload/index.js'),
      contextIsolation: true,
      nodeIntegration: false,
    },
    show: false,
  });

  mainWindow.once('ready-to-show', () => {
    mainWindow.show();
  });

  // 默认连后端端口。单机形态下 daphne 同源托管前端产物 (GAF_SERVE_MODE=static),
  // 所以 http://127.0.0.1:<后端端口>/ 本身就是完整 SPA —— 不需要单独的前端服务器。
  // 端口由壳在启动时探测 (8000 被占用会顺延), 地址一律来自 loadConfig()。
  //
  // 不能用 loadFile 直接开 dist/index.html: 前端是 BrowserRouter, file:// 下
  // 路由基址是盘符路径, 刷新和深链都会 404, WebSocket 也会因 origin=null 被拒。
  // 走 http 后路由、静态资源、WS 全部同源, 和浏览器里打开没区别。
  //
  // 只有开发者显式给了 dev server 地址才走 dev 分支, 那时改前端代码即时生效。
  // 地址来源: GAF_DEV_SERVER_URL, 或 vite 自己注入的 VITE_DEV_SERVER_URL。
  const devServerUrl = process.env.GAF_DEV_SERVER_URL || process.env.VITE_DEV_SERVER_URL;
  if (devServerUrl) {
    mainWindow.loadURL(devServerUrl);
    mainWindow.webContents.openDevTools();
  } else {
    mainWindow.loadURL(config.serverUrl);
  }

  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    if (url.startsWith('https://') || url.startsWith('http://')) {
      shell.openExternal(url);
    }
    return { action: 'deny' };
  });

  mainWindow.on('close', (event) => {
    hideOnWindowClose(event, config.minimizeToTray, quitState, () => mainWindow.hide());
  });

  return mainWindow;
}
