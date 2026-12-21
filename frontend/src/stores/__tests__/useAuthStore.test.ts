import { describe, it, expect, beforeEach, vi } from 'vitest';
import { useAuthStore } from '@/stores/useAuthStore';
import * as tokenStore from '@/utils/tokenStore';
import { register as apiRegister, refreshToken as apiRefreshToken } from '@/api/auth';
import { fetchCurrentUser } from '@/api/misc';

// Mock the auth API layer so the store can be tested in isolation.
vi.mock('@/api/auth', () => ({
  login: vi.fn(),
  logout: vi.fn(),
  changePassword: vi.fn(),
  refreshToken: vi.fn(),
  login2FA: vi.fn(),
  register: vi.fn(),
}));

vi.mock('@/api/misc', () => ({
  fetchCurrentUser: vi.fn(),
}));

const mockedRegister = vi.mocked(apiRegister);
const mockedRefreshToken = vi.mocked(apiRefreshToken);
const mockedFetchCurrentUser = vi.mocked(fetchCurrentUser);

describe('authStore', () => {
  beforeEach(() => {
    useAuthStore.setState({
      user: null,
      isAuthenticated: false,
      accessToken: null,
      mustChangePassword: false,
      loading: false,
      isRefreshing: false,
      requires2FA: false,
      tempToken: null,
    });
    tokenStore.clearTokens();
    localStorage.clear();
  });

  it('initial state should be unauthenticated', () => {
    const state = useAuthStore.getState();
    expect(state.isAuthenticated).toBe(false);
    expect(state.accessToken).toBeNull();
    expect(state.user).toBeNull();
    expect(state.mustChangePassword).toBe(false);
  });

  it('setUser should update user info', () => {
    const { setUser } = useAuthStore.getState();
    const user = {
      id: 1,
      username: 'testuser',
      role: 'viewer',
      must_change_password: false,
      is_active: true,
      is_first_login: false,
      totp_enabled: false,
      last_login: null,
      created_at: '2026-01-01T00:00:00Z',
    };
    setUser(user as import('@/types/models').User);

    const state = useAuthStore.getState();
    expect(state.user?.username).toBe('testuser');
  });

  it('logout should clear auth state', async () => {
    useAuthStore.setState({
      user: { id: 1, username: 'testuser' } as import('@/types/models').User,
      isAuthenticated: true,
      accessToken: 'test-access-token',
    });

    const { logout } = useAuthStore.getState();
    await logout();

    const state = useAuthStore.getState();
    expect(state.isAuthenticated).toBe(false);
    expect(state.accessToken).toBeNull();
    expect(state.user).toBeNull();
  });

  it('clear2FA should reset 2FA state', () => {
    useAuthStore.setState({ requires2FA: true, tempToken: 'temp' });

    const { clear2FA } = useAuthStore.getState();
    clear2FA();

    const state = useAuthStore.getState();
    expect(state.requires2FA).toBe(false);
    expect(state.tempToken).toBeNull();
  });

  it('register should sign the user in (the register endpoint returns tokens)', async () => {
    const user = { id: 7, username: 'newbie', role: 'viewer' } as import('@/types/models').User;
    mockedRegister.mockResolvedValueOnce({
      access: 'new-access',
      refresh: 'new-refresh',
      user,
    } as unknown as Awaited<ReturnType<typeof apiRegister>>);

    await useAuthStore.getState().register({
      username: 'newbie',
      password: 'pw',
      confirm_password: 'pw',
    });

    const state = useAuthStore.getState();
    expect(state.isAuthenticated).toBe(true);
    expect(state.user?.username).toBe('newbie');
    expect(state.accessToken).toBe('new-access');
    expect(tokenStore.getAccessToken()).toBe('new-access');
    expect(state.loading).toBe(false);
  });

  it('initAuth should skip the refresh call for anonymous visitors', async () => {
    tokenStore.setRememberMe(false);
    mockedRefreshToken.mockClear();

    await useAuthStore.getState().initAuth();

    expect(mockedRefreshToken).not.toHaveBeenCalled();
    expect(useAuthStore.getState().isRefreshing).toBe(false);
  });

  it('initAuth should recover the session from the httpOnly Cookie after a browser restart', async () => {
    // Browser restart: sessionStorage (access token) is gone, only the
    // remember-me flag in localStorage and the refresh Cookie survive.
    tokenStore.clearTokens();
    tokenStore.setRememberMe(true);
    const user = { id: 3, username: 'returning', role: 'admin' } as import('@/types/models').User;
    mockedRefreshToken.mockResolvedValueOnce({ access: 'recovered-access' } as Awaited<
      ReturnType<typeof apiRefreshToken>
    >);
    mockedFetchCurrentUser.mockResolvedValueOnce(user);

    await useAuthStore.getState().initAuth();

    expect(mockedRefreshToken).toHaveBeenCalledTimes(1);
    // No override token — the backend falls back to reading the Cookie.
    expect(mockedRefreshToken).toHaveBeenCalledWith();
    const state = useAuthStore.getState();
    expect(state.isAuthenticated).toBe(true);
    expect(state.user?.username).toBe('returning');
    expect(state.accessToken).toBe('recovered-access');
    expect(state.isRefreshing).toBe(false);
  });
});
