/** 后端崩溃自愈的纯退避口径（不依赖 Electron，可直测）。 */
export const RESPAWN_BASE_MS = 1000;
export const RESPAWN_MAX_MS = 30_000;
export const RESPAWN_MAX_ATTEMPTS = 8;
export const RESPAWN_STABLE_MS = 60_000;

/** 第 attempt 次（从 0 起）拉回该等多久：1s/2s/4s… 封顶 30s。 */
export function respawnDelay(attempt: number): number {
  return Math.min(RESPAWN_BASE_MS * 2 ** attempt, RESPAWN_MAX_MS);
}
