/**
 * IPC 通信处理
 * 主进程与渲染进程通信、文件对话框、系统信息获取
 */
import { ipcMain, BrowserWindow, dialog, app, shell } from 'electron';
import fs from 'fs';
import path from 'path';
import { setAutoStart, getAutoStart } from './autostart';
import { loadConfig, saveConfig } from './config';
import { logFilePath } from './log';
import type { Updater } from './updater';

/** 注册所有 IPC 处理器 */
export function registerIpcHandlers(mainWindow: BrowserWindow, updater: Updater | null = null): void {
  ipcMain.handle('get-system-info', () => {
    return {
      platform: process.platform,
      arch: process.arch,
      electronVersion: process.versions.electron,
      chromeVersion: process.versions.chrome,
      nodeVersion: process.versions.node,
      appVersion: app.getVersion(),
      appPath: app.getAppPath(),
    };
  });

  ipcMain.handle('get-auto-start', () => {
    return getAutoStart();
  });

  ipcMain.handle('set-auto-start', (_event, enabled: boolean) => {
    setAutoStart(enabled);
    return true;
  });

  ipcMain.handle('get-app-config', () => {
    return loadConfig();
  });

  ipcMain.handle('save-app-config', (_event, config: Record<string, unknown>) => {
    saveConfig(config);
    // 更新偏好也在同一份配置里：改完立刻重排定时检查（改间隔要当场生效），
    // 并把通道与镜像推到 electron-updater（改完不用重启就能换 feed）。
    updater?.applyPrefs();
    updater?.rescheduleIfRunning();
    return true;
  });

  // 更新链。前端（和以后的控制台页）按需读状态、点按钮；拿不到 updater 就是 dev 态，
  // 明确回 `available: false` 而不是让界面显示一个点了没反应的按钮。
  ipcMain.handle('get-update-state', () => ({
    available: updater !== null,
    currentVersion: app.getVersion(),
    state: updater ? updater.state() : null,
  }));
  ipcMain.handle('check-update', () => {
    updater?.check('manual');
    return updater !== null;
  });
  ipcMain.handle('download-update', () => {
    updater?.download();
    return updater !== null;
  });
  ipcMain.handle('install-update', async () => {
    if (!updater) return false;
    await updater.install();
    return true;
  });
  // 升级快照：列出与还原。dev 态 updater 为 null，回空表/false，界面照常画但按钮禁用。
  ipcMain.handle('get-update-snapshots', () => (updater ? updater.snapshots() : []));
  ipcMain.handle('restore-update-snapshot', async (_event, name: string) => {
    if (!updater) return { ok: false, message: '当前是开发模式，没有升级快照可用。' };
    return updater.restoreSnapshot(String(name));
  });
  ipcMain.handle('open-log-file', () => {
    const file = logFilePath();
    if (file) shell.showItemInFolder(file);
    return file !== null;
  });

  ipcMain.handle(
    'open-file-dialog',
    async (
      _event,
      options: {
        title?: string;
        filters?: Array<{ name: string; extensions: string[] }>;
      }
    ) => {
      const result = await dialog.showOpenDialog(mainWindow, {
        title: options.title || '选择文件',
        properties: ['openFile'],
        filters: options.filters || [{ name: '所有文件', extensions: ['*'] }],
      });
      return result.canceled ? null : result.filePaths[0];
    }
  );

  ipcMain.handle('open-directory-dialog', async (_event, title?: string) => {
    const result = await dialog.showOpenDialog(mainWindow, {
      title: title || '选择目录',
      properties: ['openDirectory'],
    });
    return result.canceled ? null : result.filePaths[0];
  });

  ipcMain.handle('open-external', (_event, url: string) => {
    // S9/P1: only allow http(s) URLs — prevents pulling up non-web schemes
    // (file://, ms-msdt:, etc.) from an injected renderer.
    try {
      const parsed = new URL(url);
      if (parsed.protocol !== 'https:' && parsed.protocol !== 'http:') return;
    } catch {
      return;
    }
    shell.openExternal(url);
  });

  ipcMain.handle('read-file', async (_event, filePath: string) => {
    // S7/P1-7: deep-defense — the renderer is untrusted, so restrict reads to
    // an explicit allowlist of root directories (env override supported via
    // GAF_DESKTOP_READ_ROOTS, path.delimiter-separated). The renderer currently
    // does not use readFile, so this cannot break existing flows.
    try {
      const allowedRoots = (process.env.GAF_DESKTOP_READ_ROOTS || '')
        .split(path.delimiter)
        .map((root) => root.trim())
        .filter(Boolean)
        .map((root) => path.resolve(root));
      allowedRoots.push(app.getPath('userData'));
      const resolved = path.resolve(filePath);
      const allowed = allowedRoots.some(
        (root) => resolved === root || resolved.startsWith(root + path.sep)
      );
      if (!allowed) {
        return { success: false, error: `路径不在允许的读取范围内: ${filePath}` };
      }
      const content = fs.readFileSync(resolved, 'utf-8');
      return { success: true, content };
    } catch (err: any) {
      return { success: false, error: err.message };
    }
  });

  ipcMain.handle('get-server-status', async () => {
    try {
      // 地址只从配置里取一份: loadConfig() 已经按实际后端端口推导过,
      // 这里再写一遍默认值就会在端口顺延后去探旧端口, 状态显示成"离线"。
      const serverUrl = loadConfig().serverUrl;
      const apiPrefix = process.env.GAF_API_PREFIX || 'api/v2';
      const accountsRoute = process.env.GAF_ROUTE_ACCOUNTS || 'accounts';
      const { net } = require('electron');
      const request = net.request(`${serverUrl}/${apiPrefix}/${accountsRoute}/init/health/`);
      return new Promise((resolve) => {
        request.on('response', (response: any) => {
          resolve({ online: response.statusCode === 200, statusCode: response.statusCode });
        });
        request.on('error', () => {
          resolve({ online: false, statusCode: null });
        });
        request.end();
      });
    } catch {
      return { online: false, statusCode: null };
    }
  });
}
