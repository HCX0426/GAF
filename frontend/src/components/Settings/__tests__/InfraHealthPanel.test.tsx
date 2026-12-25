import { render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import InfraHealthPanel from '@/components/Settings/InfraHealthPanel';
import { getSystemHealth } from '@/api/init';

vi.mock('@/api/init', () => ({
  getSystemHealth: vi.fn(),
}));

describe('InfraHealthPanel', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(getSystemHealth).mockResolvedValue({
      db: 'pass',
      db_message: '连接正常',
      celery: 'pass',
      celery_message: '进程内 eager 模式（无需独立 Worker）',
      ws: 'pass',
      ws_message: 'WebSocket 可用',
      disk: 'pass',
      disk_message: '空间充足',
      memory: 'pass',
      memory_message: '内存正常',
    });
  });

  it('将实际健康响应映射为五项状态', async () => {
    render(<InfraHealthPanel />);

    await waitFor(() => {
      expect(getSystemHealth).toHaveBeenCalledTimes(1);
      expect(screen.getByText('数据库')).toBeInTheDocument();
    });

    expect(screen.getAllByText('任务队列').length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText('连接正常')).toBeInTheDocument();
    expect(screen.getByText('进程内 eager 模式（无需独立 Worker）')).toBeInTheDocument();
    expect(screen.getByText('5/5')).toBeInTheDocument();
  });
});
