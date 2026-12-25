/**
 * BrowserWindow 管理
 * 创建主窗口、管理窗口生命周期
 */
import { BrowserWindow, nativeTheme, shell } from 'electron';
import path from 'path';
import { loadConfig } from './config';
import { hideOnWindowClose, type QuitState } from './quitRules';

export type MainWindowMode = 'startup' | 'app';

const STARTUP_HTML = `<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>GAF - 正在启动</title>
  <style>
    :root { color-scheme: light dark; font-family: "Segoe UI", "Microsoft YaHei", sans-serif; }
    body {
      margin: 0; min-height: 100vh; display: grid; place-items: center;
      background: #f5f7fa; color: #1f2937;
    }
    main { width: min(360px, 78vw); text-align: center; }
    h1 { margin: 0 0 12px; font-size: 28px; letter-spacing: .08em; }
    p { margin: 0 0 24px; font-size: 14px; color: #6b7280; }
    .track { height: 3px; overflow: hidden; border-radius: 99px; background: #dbe3ee; }
    .bar {
      width: 38%; height: 100%; border-radius: inherit; background: #2563eb;
      animation: startup-progress 1.15s ease-in-out infinite;
    }
    @keyframes startup-progress {
      from { transform: translateX(-120%); }
      to { transform: translateX(365%); }
    }
    @media (prefers-reduced-motion: reduce) { .bar { animation: none; width: 100%; opacity: .55; } }
    @media (prefers-color-scheme: dark) {
      body { background: #111827; color: #f3f4f6; }
      p { color: #9ca3af; }
      .track { background: #374151; }
      .bar { background: #60a5fa; }
    }
  </style>
</head>
<body>
  <main aria-live="polite">
    <h1>GAF</h1>
    <p>正在启动 GAF…</p>
    <div class="track" aria-hidden="true"><div class="bar"></div></div>
  </main>
</body>
</html>`;

export const STARTUP_PAGE_URL = `data:text/html;charset=UTF-8,${encodeURIComponent(STARTUP_HTML)}`;

const pendingInitialShow = new WeakSet<BrowserWindow>();

/** 隐藏主窗口，同时撤销尚未触发的首次显示（启动失败、最小化到托盘都走这里）。 */
export function hideMainWindow(mainWindow: BrowserWindow): void {
  pendingInitialShow.delete(mainWindow);
  if (!mainWindow.isDestroyed()) mainWindow.hide();
}

/** 后端就绪后把窗口导航到实际应用地址。 */
export async function navigateMainWindow(mainWindow: BrowserWindow): Promise<void> {
  if (mainWindow.isDestroyed()) return;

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
  const target = devServerUrl || loadConfig().serverUrl;
  await mainWindow.loadURL(target);
  if (devServerUrl && !mainWindow.isDestroyed()) mainWindow.webContents.openDevTools();
}

/**
 * 创建主窗口。
 *
 * 首次启动用 `startup` 立即显示轻量加载页，后端就绪后再由
 * {@link navigateMainWindow} 导航；后续 `activate` 重建窗口时直接进应用。
 */
export function createMainWindow(
  quitState: QuitState,
  mode: MainWindowMode = 'app',
): BrowserWindow {
  const config = loadConfig();
  const showImmediately = mode === 'startup';
  const startupBackground = nativeTheme.shouldUseDarkColors ? '#111827' : '#f5f7fa';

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
    // Startup must be visible immediately; waiting for ready-to-show made the
    // loading page appear only after a slow cold backend had finished.
    show: showImmediately,
    backgroundColor: showImmediately ? startupBackground : undefined,
  });

  if (!showImmediately) {
    pendingInitialShow.add(mainWindow);
    mainWindow.once('ready-to-show', () => {
      if (!pendingInitialShow.has(mainWindow)) return;
      pendingInitialShow.delete(mainWindow);
      if (!mainWindow.isDestroyed() && !quitState.isQuitting) mainWindow.show();
    });
  }

  if (mode === 'startup') {
    void mainWindow.loadURL(STARTUP_PAGE_URL).catch((error) => {
      if (!mainWindow.isDestroyed()) {
        console.error('[window] 加载启动页失败:', error instanceof Error ? error.message : error);
      }
    });
  } else {
    void navigateMainWindow(mainWindow).catch((error) => {
      // 退出与导航同时发生时 Chromium 会拒绝本轮 loadURL；窗口已销毁就不再刷噪音日志。
      if (!mainWindow.isDestroyed()) {
        console.error('[window] 加载应用页面失败:', error instanceof Error ? error.message : error);
      }
    });
  }

  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    if (url.startsWith('https://') || url.startsWith('http://')) {
      shell.openExternal(url);
    }
    return { action: 'deny' };
  });

  mainWindow.on('close', (event) => {
    hideOnWindowClose(event, config.minimizeToTray, quitState, () => hideMainWindow(mainWindow));
  });

  return mainWindow;
}
