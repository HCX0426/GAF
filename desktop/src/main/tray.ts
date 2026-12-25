/**
 * 系统托盘管理
 * 最小化到托盘、右键菜单、托盘图标通知、更新入口
 */
import { Tray, Menu, BrowserWindow, app, nativeImage } from 'electron';
import path from 'path';

import { UPDATE_CHANNELS, UPDATE_CHECK_INTERVALS, type UpdateChannel } from './updateRules';
import { loadConfig, saveConfig } from './config';
import type { Updater, UpdateState } from './updater';

let tray: Tray | null = null;
let refreshMenu: (() => void) | null = null;

/** 间隔的中文标签：分钟档只在 30 上说得通，其余按小时更好读。 */
function intervalLabel(minutes: number): string {
  return minutes < 60 ? `${minutes} 分钟` : `${minutes / 60} 小时`;
}

/** 通道标签。`beta` 收预发布；没有 `beta.yml` 时回退 `latest.yml` 是 electron-updater 的行为。 */
function channelLabel(channel: UpdateChannel): string {
  return channel === 'stable' ? '正式版' : '灰度（beta）';
}

/** 创建系统托盘 */
export function createTray(
  mainWindow: BrowserWindow,
  updater: Updater | null = null,
  updatesReady: () => boolean = () => true,
): Tray {
  const iconPath = path.join(__dirname, '../../resources/tray-icon.png');
  const icon = nativeImage.createFromPath(iconPath);

  tray = new Tray(icon.resize({ width: 16, height: 16 }));
  tray.setToolTip('GAF - 通用自动化框架');

  /**
   * 菜单是**每次打开时重建**的，不是一个固定模板。
   *
   * 更新那一项的文案与动作随状态变（"有新版 v2.0.1 → 点它下载"，"下载中 42%"，
   * "重启并更新"）。用 `setContextMenu` 一次钉死的话，用户得先知道去哪看才知道
   * 有没有新版 —— 而托盘菜单是打开那一刻的快照，收起后就再也看不见了。
   */
  const buildMenu = (): Menu => {
    const state: UpdateState | null = updater ? updater.state() : null;
    const items: Electron.MenuItemConstructorOptions[] = [
      {
        label: '显示主窗口',
        click: () => {
          mainWindow.show();
          mainWindow.focus();
        },
      },
      { type: 'separator' },
    ];

    if (!updatesReady()) {
      items.push({ label: '应用启动完成后可检查更新', enabled: false });
    } else if (state === null) {
      // dev 态（未打包）：整条更新链不装配，"看得见但永远无效"的条目比没有更糟。
      items.push({ label: '检查更新（仅安装版可用）', enabled: false });
    } else {
      const label =
        state.kind === 'available'
          ? `发现新版本 ${state.version}，点此下载`
          : state.kind === 'downloading'
            ? `正在下载更新 ${state.percent}%`
            : state.kind === 'ready'
              ? `重启并更新到 ${state.version}`
              : state.kind === 'checking'
                ? '正在检查更新…'
                : state.kind === 'uptodate'
                  ? `已是最新版本（${app.getVersion()}）`
                  : state.kind === 'error'
                    ? '检查更新失败，点此重试'
                    : '检查更新';
      const enabled = state.kind !== 'checking' && state.kind !== 'downloading';
      items.push({
        label,
        enabled,
        click: () => {
          if (state.kind === 'available') updater?.download();
          else if (state.kind === 'ready') void updater?.install();
          else updater?.check('manual');
        },
      });
      const interval = loadConfig().updates.checkIntervalMinutes;
      items.push({
        label: `自动检查间隔（当前 ${intervalLabel(interval)}）`,
        submenu: UPDATE_CHECK_INTERVALS.map((minutes) => ({
          label: intervalLabel(minutes),
          type: 'radio' as const,
          checked: minutes === interval,
          click: () => {
            // 改完当场重排：否则把 24 小时改成 30 分钟之后还得等一整天。
            saveConfig({ updates: { ...loadConfig().updates, checkIntervalMinutes: minutes } });
            updater?.rescheduleIfRunning();
          },
        })),
      });
      const channel = loadConfig().updates.channel;
      items.push({
        label: `更新通道（当前 ${channelLabel(channel)}）`,
        submenu: UPDATE_CHANNELS.map((value) => ({
          label: channelLabel(value),
          type: 'radio' as const,
          checked: value === channel,
          click: () => {
            // 改通道不用重排定时器，但必须立刻推到 updater，否则下次检查还读旧 feed。
            saveConfig({ updates: { ...loadConfig().updates, channel: value } });
            updater?.applyPrefs();
          },
        })),
      });
    }

    items.push({ type: 'separator' });
    items.push({
      label: '退出',
      click: () => {
        app.quit();
      },
    });
    return Menu.buildFromTemplate(items);
  };

  tray.setContextMenu(buildMenu());
  // 每次右键前重建一次，读到的是最新状态。
  refreshMenu = () => tray?.setContextMenu(buildMenu());
  tray.on('right-click', refreshMenu);
  updater?.onStateChange(() => {
    refreshMenu?.();
    if (tray) tray.setToolTip(`GAF - ${updater.state().kind === 'ready' ? '有新版本待安装' : '通用自动化框架'}`);
  });

  tray.on('double-click', () => {
    mainWindow.show();
    mainWindow.focus();
  });

  return tray;
}

/** 启动完成/外部状态切换后主动重建托盘菜单，溢出区不会触发 right-click 事件。 */
export function refreshTrayMenu(): void {
  refreshMenu?.();
}

/** 显示托盘通知 */
export function showTrayNotification(title: string, body: string): void {
  if (tray) {
    tray.displayBalloon({
      title,
      content: body,
      iconType: 'info',
    });
  }
}
