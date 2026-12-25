/**
 * Preload 脚本
 * 暴露安全的 IPC API 给渲染进程
 */
import { contextBridge, ipcRenderer } from 'electron';

contextBridge.exposeInMainWorld('electronAPI', {
  getSystemInfo: () => ipcRenderer.invoke('get-system-info'),
  getAutoStart: () => ipcRenderer.invoke('get-auto-start'),
  setAutoStart: (enabled: boolean) => ipcRenderer.invoke('set-auto-start', enabled),
  getAppConfig: () => ipcRenderer.invoke('get-app-config'),
  saveAppConfig: (config: Record<string, unknown>) => ipcRenderer.invoke('save-app-config', config),
  openFileDialog: (options: { title?: string; filters?: Array<{ name: string; extensions: string[] }> }) => ipcRenderer.invoke('open-file-dialog', options),
  openDirectoryDialog: (title?: string) => ipcRenderer.invoke('open-directory-dialog', title),
  openExternal: (url: string) => ipcRenderer.invoke('open-external', url),
  readFile: (filePath: string) => ipcRenderer.invoke('read-file', filePath),
  getServerStatus: () => ipcRenderer.invoke('get-server-status'),

  // 更新链：状态由主进程持有（托盘与设置页看到的是同一份），渲染进程只读不缓存。
  // 从前这里有三个 `ipcRenderer.on` 订阅，而主进程一个都没发 —— 死代码。
  getUpdateState: () => ipcRenderer.invoke('get-update-state'),
  checkForUpdates: () => ipcRenderer.invoke('check-update'),
  downloadUpdate: () => ipcRenderer.invoke('download-update'),
  installUpdate: () => ipcRenderer.invoke('install-update'),
  getUpdateSnapshots: () => ipcRenderer.invoke('get-update-snapshots'),
  restoreUpdateSnapshot: (name: string) => ipcRenderer.invoke('restore-update-snapshot', name),
  openLogFile: () => ipcRenderer.invoke('open-log-file'),
});
