/**
 * 启动顺序编排（不依赖 Electron，便于单测）。
 *
 * 先把加载窗口亮出来，再启动后端；后端就绪且窗口仍有效时才导航。
 * 退出、窗口销毁和后端失败都必须截断后续动作，避免迟到的 Promise
 * 把正在关闭的窗口重新导向或弹出错误框。
 */

export interface StartupWindowLike {
  isDestroyed(): boolean;
}

export interface StartupFlowOptions<TWindow extends StartupWindowLike> {
  isQuitting(): boolean;
  createWindow(): TWindow;
  startBackend(): Promise<void>;
  hideWindow(window: TWindow): void;
  navigate(window: TWindow): void | Promise<void>;
  onBackendError(error: unknown): void | Promise<void>;
}

export async function runStartupFlow<TWindow extends StartupWindowLike>(
  options: StartupFlowOptions<TWindow>,
): Promise<TWindow | null> {
  if (options.isQuitting()) return null;
  const window = options.createWindow();
  if (options.isQuitting()) return null;

  try {
    await options.startBackend();
  } catch (error) {
    if (options.isQuitting()) return null;
    if (!window.isDestroyed()) options.hideWindow(window);
    await options.onBackendError(error);
    return null;
  }

  if (options.isQuitting() || window.isDestroyed()) return null;
  try {
    await options.navigate(window);
  } catch (error) {
    if (options.isQuitting() || window.isDestroyed()) return null;
    if (!window.isDestroyed()) options.hideWindow(window);
    await options.onBackendError(error);
    return null;
  }
  return options.isQuitting() || window.isDestroyed() ? null : window;
}
