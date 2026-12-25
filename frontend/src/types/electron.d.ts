/**
 * Electron 壳通过 preload 暴露的桥。
 *
 * 只有装进壳里才有；纯浏览器打开（`npm run dev` 直接开 vite）时是 `undefined`，
 * 所以调用点一律先判 `window.electronAPI` 在不在，别直接点进去。
 *
 * 声明只覆盖前端真正用到的那几项，不是 `preload/index.ts` 的完整镜像 ——
 * 全量镜像会逼着两边同步改，而前端根本不用那些。
 */

/** 与 `desktop/src/main/updater.ts` 的 `UpdateState` 同形。改一边就要改另一边。 */
export type UpdateState =
  | { kind: 'idle' }
  | { kind: 'checking' }
  | { kind: 'available'; version: string }
  | { kind: 'downloading'; percent: number }
  | { kind: 'ready'; version: string }
  | { kind: 'uptodate' }
  | { kind: 'error'; message: string };

export interface UpdatePrefs {
  checkOnStartup: boolean;
  autoDownload: boolean;
  autoInstallOnQuit: boolean;
  checkIntervalMinutes: number;
  /** 本机读哪个 feed（`stable` / `beta`）。不是发版频率。 */
  channel: 'stable' | 'beta';
  /** 下载镜像前缀（可带路径），空串 = 直连 GitHub。 */
  mirror: string;
}

export interface UpdateSnapshot {
  /** dev 态（没起 electron-updater）是 false，界面据此显示「仅安装版可用」。 */
  available: boolean;
  currentVersion: string;
  state: UpdateState | null;
}

/** 升级前留下的库快照。`at` 为 null = 目录名不合规，界面显示「时间不明」。 */
export interface UpdateSnapshotFile {
  name: string;
  at: string | null;
  /** 库字节数；0 = 只有目录没有库，不可还原。 */
  size: number;
}

export interface ElectronApi {
  getAppConfig: () => Promise<Record<string, unknown>>;
  saveAppConfig: (config: Record<string, unknown>) => Promise<boolean>;
  getUpdateState: () => Promise<UpdateSnapshot>;
  checkForUpdates: () => Promise<boolean>;
  downloadUpdate: () => Promise<boolean>;
  installUpdate: () => Promise<boolean>;
  getUpdateSnapshots: () => Promise<UpdateSnapshotFile[]>;
  /** 名字必须来自 `getUpdateSnapshots()` 的返回值，主进程只认清单内的。 */
  restoreUpdateSnapshot: (name: string) => Promise<{ ok: boolean; message?: string }>;
  openLogFile: () => Promise<boolean>;
}

declare global {
  interface Window {
    electronAPI?: ElectronApi;
  }
}
