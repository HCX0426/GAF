/**
 * UpdateSettings 的两条关键分支：
 * 1. 浏览器里没有 Electron 桥 → 明说不可用，不显示会空点的按钮。
 * 2. 桥可用且已下载完成 → 显示版本号，「重启并安装」可点，点下去调的是 install-update。
 *
 * 不测轮询细节：那是 setTimeout + 主进程状态的组合，测了也锁不住真实行为，
 * 真行为由 `desktop/test/update-rules.test.mjs` 与托盘手测覆盖。
 */
import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import { App } from 'antd';
import UpdateSettings from '@/components/Settings/UpdateSettings';
import type { ElectronApi } from '@/types/electron';

function renderPanel() {
  return render(
    <App>
      <UpdateSettings />
    </App>,
  );
}

afterEach(() => {
  delete window.electronAPI;
  vi.clearAllMocks();
});

describe('UpdateSettings', () => {
  it('没有 Electron 桥时说明只在安装版可用', () => {
    renderPanel();
    expect(screen.getByText(/只在桌面安装版里可用/)).toBeDefined();
    expect(screen.queryByText('立即检查')).toBeNull();
  });

  it('桥可用且已下载完成时可点重启安装', async () => {
    const installUpdate = vi.fn().mockResolvedValue(true);
    const api: ElectronApi = {
      getAppConfig: vi.fn().mockResolvedValue({
        updates: {
          checkOnStartup: true,
          autoDownload: false,
          autoInstallOnQuit: true,
          checkIntervalMinutes: 60,
        },
      }),
      saveAppConfig: vi.fn().mockResolvedValue(true),
      getUpdateState: vi.fn().mockResolvedValue({
        available: true,
        currentVersion: '2.0.0',
        state: { kind: 'ready', version: '2.1.0' },
      }),
      checkForUpdates: vi.fn().mockResolvedValue(true),
      downloadUpdate: vi.fn().mockResolvedValue(true),
      installUpdate,
      openLogFile: vi.fn().mockResolvedValue(true),
    };
    window.electronAPI = api;

    renderPanel();

    await waitFor(() => expect(screen.getByText('2.0.0')).toBeDefined());
    expect(screen.getByText(/已下载，重启后装 2\.1\.0/)).toBeDefined();

    const btn = screen.getByRole('button', { name: /重启并安装/ });
    expect((btn as HTMLButtonElement).disabled).toBe(false);
    fireEvent.click(btn);
    await waitFor(() => expect(installUpdate).toHaveBeenCalledTimes(1));
  });

  it('改间隔只回写 updates 整块，不把别的配置键覆盖掉', async () => {
    const saveAppConfig = vi.fn().mockResolvedValue(true);
    window.electronAPI = {
      getAppConfig: vi.fn().mockResolvedValue({
        updates: {
          checkOnStartup: true,
          autoDownload: false,
          autoInstallOnQuit: true,
          checkIntervalMinutes: 360,
        },
      }),
      saveAppConfig,
      getUpdateState: vi.fn().mockResolvedValue({
        available: true,
        currentVersion: '2.0.0',
        state: { kind: 'idle' },
      }),
      checkForUpdates: vi.fn(),
      downloadUpdate: vi.fn(),
      installUpdate: vi.fn(),
      openLogFile: vi.fn(),
    } as unknown as ElectronApi;

    renderPanel();
    await waitFor(() => expect(screen.getByText('2.0.0')).toBeDefined());

    // 三个开关：启动检查 / 自动下载 / 退出时自动装；取最后一个改它。
    const switches = screen.getAllByRole('switch');
    expect(switches).toHaveLength(3);
    fireEvent.click(switches[switches.length - 1]);

    await waitFor(() => expect(saveAppConfig).toHaveBeenCalled());
    const payload = saveAppConfig.mock.calls[0][0] as Record<string, unknown>;
    expect(Object.keys(payload)).toEqual(['updates']);
  });
});
