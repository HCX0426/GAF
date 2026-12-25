import { render, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import HeaderStatusIndicator from '@/components/Layout/HeaderStatusIndicator';
import { fetchSystemStatus } from '@/api/misc';

vi.mock('@/api/misc', () => ({
  fetchSystemStatus: vi.fn(),
}));

vi.mock('@/stores/useAuthStore', () => ({
  useAuthStore: () => ({ isAuthenticated: true }),
}));

const statusResponse = {
  overall: 'running',
  devicesOnline: 1,
  devicesIdle: 1,
  devicesTotal: 1,
  activeExecutions: 0,
  todayCompleted: 2,
  unattendedActive: false,
  recentWarnings: [],
  recentErrors: [],
  updatedAt: '2026-12-23T00:00:00Z',
};

describe('HeaderStatusIndicator', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(fetchSystemStatus).mockResolvedValue(statusResponse);
  });

  it('生产态首次挂载会加载并结束转圈', async () => {
    const { container } = render(<HeaderStatusIndicator />);

    await waitFor(() => {
      expect(fetchSystemStatus).toHaveBeenCalledTimes(1);
      expect(container.querySelector('[title="运行中"]')).toBeInTheDocument();
    });
    expect(container.querySelector('.ant-spin')).not.toBeInTheDocument();
  });
});
