/**
 * 应用退出时的窗口关闭判据。
 *
 * Electron 的 `before-quit` 会先于窗口的 `close` 触发。它一旦出现，就说明本轮是真正
 * 退出（包括托盘退出与更新安装），不能再把窗口藏回托盘，否则 `app.quit()` 永远等不到
 * 最后一个窗口关闭。
 */

export interface QuitState {
  isQuitting: boolean;
  markQuitting(): void;
}

export interface CloseEventLike {
  preventDefault(): void;
}

export interface BeforeQuitEventLike {
  preventDefault(): void;
}

export function createQuitState(): QuitState {
  return {
    isQuitting: false,
    markQuitting() {
      this.isQuitting = true;
    },
  };
}

/**
 * 普通点 X 尊重“最小化到托盘”；真正退出时一律放行。
 * 返回 `true` 表示本次 close 已被拦截并改为隐藏。
 */
export function hideOnWindowClose(
  event: CloseEventLike,
  minimizeToTray: boolean,
  quitState: QuitState,
  hide: () => void,
): boolean {
  if (!minimizeToTray || quitState.isQuitting) return false;
  event.preventDefault();
  hide();
  return true;
}

/**
 * 统一处理 `before-quit`：更新流程可以借走这一轮退出，否则立即标记退出并回收后端。
 * 返回 `true` 表示本次退出已交给更新流程接管。
 */
export function coordinateBeforeQuit(
  event: BeforeQuitEventLike,
  shouldDeferToUpdater: () => boolean,
  markQuitting: () => void,
  stopBackend: () => void,
): boolean {
  if (shouldDeferToUpdater()) {
    event.preventDefault();
    return true;
  }
  markQuitting();
  stopBackend();
  return false;
}
