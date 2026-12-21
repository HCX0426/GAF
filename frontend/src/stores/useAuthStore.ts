/**
 * auth status management Store
 *
 * management user info, Access Token (memory + sessionStorage), refresh token
 * (httpOnly Cookie `gaf_refresh`; "remember me" keeps it alive for 30 days),
 * login / logout / register / change password / refresh Token etc. operation.
 */
import { create } from 'zustand';
import axios from 'axios';
import {
  login as apiLogin,
  logout as apiLogout,
  changePassword as apiChangePassword,
  refreshToken as apiRefreshToken,
  login2FA as apiLogin2FA,
  register as apiRegister,
} from '@/api/auth';
import { fetchCurrentUser } from '@/api/misc';
import {
  setAccessToken,
  getAccessToken,
  clearTokens,
  setRememberMe,
  getRememberMe,
  setSavedUsername,
  getSavedAccounts,
  removeAccount as removeAccountFromStore,
} from '@/utils/tokenStore';
import type { User } from '@/types/models';
import type { SavedAccount } from '@/utils/tokenStore';
import { getErrorMessage } from '@/utils/errorHandler';

/** P0-2: Classify errors — only auth errors (401/403) should clear tokens + redirect */
function isAuthError(err: unknown): boolean {
  if (axios.isAxiosError(err)) {
    return err.response?.status === 401 || err.response?.status === 403;
  }
  return false;
}

/** Auth Store state interface */
interface AuthState {
  /**
   * Current user info. Typed as `User & { is_first_login?: boolean }`
   * because the login endpoint (`CustomTokenObtainPairSerializer.validate`)
   * attaches `is_first_login` to the response `user` dict at runtime
   * (computed from `user.last_login is None`). `useAuthStore` stores the
   * login response `user` directly into this field, so consumers can
   * read `user?.is_first_login`. Not part of the `User` schema.
   */
  user: (User & { is_first_login?: boolean }) | null;
  /** Whether authenticated */
  isAuthenticated: boolean;
  /** In-memory access token (mirrors tokenStore for React reactivity) */
  accessToken: string | null;
  /** Whether first login requires password change */
  mustChangePassword: boolean;
  /** Login/refresh loading state */
  loading: boolean;
  /** Whether token refresh is in progress */
  isRefreshing: boolean;
  /** Whether 2FA verification is required */
  requires2FA: boolean;
  /** Temporary token for 2FA flow */
  tempToken: string | null;
  /** User login */
  login: (username: string, password: string, rememberMe?: boolean) => Promise<void>;
  /** Self-registration — the backend returns tokens immediately, so this also signs the user in */
  register: (data: { username: string; email?: string; password: string; confirm_password: string }) => Promise<void>;
  /** User logout */
  logout: () => Promise<void>;
  /** Change password */
  changePassword: (oldPassword: string, newPassword: string) => Promise<void>;
  /** 2FA login step 2 */
  login2FA: (totpCode: string, rememberMe?: boolean) => Promise<void>;
  /** Initialize auth state (silent recovery on page load) */
  initAuth: () => Promise<void>;
  /** Manual token refresh */
  refreshToken: () => Promise<void>;
  /** Set user info */
  setUser: (user: User & { is_first_login?: boolean }) => void;
  /** Refresh current user info from backend */
  refreshUser: () => Promise<void>;
  /** Clear 2FA state */
  clear2FA: () => void;
  /** Switch to another saved account by username */
  switchAccount: (username: string) => Promise<void>;
  /** Get all saved accounts for display */
  getSavedAccountsList: () => SavedAccount[];
  /** Remove a saved account from storage */
  removeSavedAccount: (username: string) => void;
}

/** auth status management */
export const useAuthStore = create<AuthState>((set, get) => ({
  user: null,
  isAuthenticated: false,
  accessToken: null,
  mustChangePassword: false,
  loading: false,
  isRefreshing: false,
  requires2FA: false,
  tempToken: null,

  /** User login, save tokens to memory/localStorage on success */
  login: async (username: string, password: string, rememberMe = false) => {
    set({ loading: true });
    try {
      const res = await apiLogin({ username, password, remember_me: rememberMe });
      setRememberMe(rememberMe);
      if (rememberMe) {
        setSavedUsername(username);
      }
      if (res.requires_2fa && res.temp_token) {
        set({
          requires2FA: true,
          tempToken: res.temp_token,
          loading: false,
        });
        return;
      }
      // S6 延伸: login() 已将 parked 令牌写入 sessionStorage (gaf_saved_accounts),
      // 活跃 refresh token 由后端写入 httpOnly Cookie —— 此处不再读 JS 可读存储。
      if (res.access) {
        setAccessToken(res.access);
      }
      set({
        user: res.user,
        isAuthenticated: true,
        accessToken: res.access ?? null,
        mustChangePassword: res.must_change_password ?? false,
        loading: false,
      });
    } catch (error) {
      set({ loading: false });
      // Re-throw original error so callers can classify (network/auth/2FA) accurately
      throw error;
    }
  },

  /**
   * Self-registration. The register endpoint returns a user + JWT pair (and sets
   * the httpOnly refresh Cookie), so registration is also a sign-in: without
   * this the store stayed unauthenticated and AuthGuard bounced the new user
   * back to /login right after a successful registration.
   */
  register: async (data: { username: string; email?: string; password: string; confirm_password: string }) => {
    set({ loading: true });
    try {
      const res = await apiRegister(data);
      if (res.access) {
        setAccessToken(res.access);
      }
      set({
        user: res.user,
        isAuthenticated: true,
        accessToken: res.access ?? null,
        mustChangePassword: res.must_change_password ?? false,
        loading: false,
      });
    } catch (error) {
      set({ loading: false });
      // Re-throw so the caller can classify (network / duplicate username / validation)
      throw error;
    }
  },

  /** user logout, clear inside storage Token and localStorage and reset status */
  logout: async () => {
    try {
      await apiLogout();
    } catch (err) {
      console.warn('[authStore] Logout API call failed:', getErrorMessage(err));
    } finally {
      // C2 fix: explicitly clear tokens even if logout API failed — prevents
      // session-fixation where stale tokens persist on network/401 errors.
      clearTokens();
      set({
        user: null,
        isAuthenticated: false,
        accessToken: null,
        mustChangePassword: false,
      });
    }
  },

  /** change password, success after clear mustChangePassword mark */
  changePassword: async (oldPassword: string, newPassword: string) => {
    await apiChangePassword({ old_password: oldPassword, new_password: newPassword });
    set({ mustChangePassword: false });
  },

  /** page load when silent recovery auth: use Refresh Token exchange for new Access Token */
  initAuth: async () => {
    // S6 延伸: 活跃 refresh token 已迁移至 httpOnly Cookie, JS 不再持有可读副本。
    // 两种情况需要静默刷新:
    //   1. 页面刷新 —— Access Token 还在 sessionStorage, 直接换新;
    //   2. 浏览器重启后「记住我」—— Access Token (sessionStorage) 已随标签页销毁,
    //      但 httpOnly Cookie 仍是 30 天有效期, localStorage 的 remember_me 标记是
    //      唯一线索; 不带 body 调刷新接口, 由后端从 Cookie 取 refresh。
    // 两个条件都不满足时直接返回, 避免匿名访问每次都打一次必然 401 的刷新接口。
    const hasAccessToken = !!getAccessToken();
    const rememberMeCookieOnly = !hasAccessToken && getRememberMe();
    if (!hasAccessToken && !rememberMeCookieOnly) {
      set({ isRefreshing: false });
      return;
    }

    set({ isRefreshing: true });
    try {
      const res = await apiRefreshToken();
      if (res.access) {
        setAccessToken(res.access);
      }
      // get user info
      try {
        const user = await fetchCurrentUser();
        set({
          user,
          isAuthenticated: true,
          accessToken: res.access ?? null,
          isRefreshing: false,
        });
      } catch (err) {
        console.warn('[authStore] initAuth: Failed to fetch user info:', getErrorMessage(err));
        set({ isAuthenticated: true, accessToken: res.access ?? null, isRefreshing: false });
      }
    } catch (err) {
      // P0-2: classify error — only clear tokens + redirect on auth error (401)
      // Network/server errors retain tokens so user can retry
      if (isAuthError(err)) {
        clearTokens();
        set({ isRefreshing: false, user: null, isAuthenticated: false, accessToken: null });
        if (typeof window !== 'undefined' && window.location.pathname !== '/login') {
          window.location.replace('/login');
        }
      } else {
        // Network error / server error — keep tokens, user can retry
        console.warn('[authStore] initAuth: Network/server error, tokens retained:', getErrorMessage(err));
        set({ isRefreshing: false });
      }
    }
  },

  /** manually refresh Token */
  refreshToken: async () => {
    set({ isRefreshing: true });
    try {
      const res = await apiRefreshToken();
      setAccessToken(res.access);
      set({ accessToken: res.access, isRefreshing: false });
    } catch (err) {
      // P0-2: classify error — only clear on auth error
      if (isAuthError(err)) {
        clearTokens();
        set({
          user: null,
          isAuthenticated: false,
          accessToken: null,
          isRefreshing: false,
        });
        throw new Error(`Token 刷新失败: ${getErrorMessage(err)}`, { cause: err });
      } else {
        // Network/server error — keep tokens, don't logout
        set({ isRefreshing: false });
        throw new Error(`Token 刷新失败（网络/服务器错误，token 已保留）: ${getErrorMessage(err)}`, { cause: err });
      }
    }
  },

  /** settings user info ( used for change password after update local status ) */
  setUser: (user: User & { is_first_login?: boolean }) => {
    set({ user });
  },

  /** re- pull current user info */
  refreshUser: async () => {
    try {
      const user = await fetchCurrentUser();
      set({ user });
    } catch (err) {
      console.warn('[authStore] refreshUser failed:', getErrorMessage(err));
      throw err;
    }
  },

  /** 2FA login step 2 */
  login2FA: async (totpCode: string, rememberMe = false) => {
    const { tempToken } = get();
    if (!tempToken) {
      throw new Error('No temp token available');
    }
    set({ loading: true });
    try {
      const res = await apiLogin2FA({
        temp_token: tempToken,
        totp_code: totpCode,
        remember_me: rememberMe,
      });
      if (res.access) {
        setAccessToken(res.access);
      }
      // P2-8: save account credentials for multi-account switching (was missing in 2FA flow)
      setRememberMe(rememberMe);
      if (rememberMe && res.user?.username) {
        setSavedUsername(res.user.username);
      }
      // S6 延伸: login2FA() 已将 parked 令牌写入 sessionStorage, 活跃令牌在 httpOnly Cookie。
      set({
        user: res.user,
        isAuthenticated: true,
        accessToken: res.access ?? null,
        mustChangePassword: res.must_change_password,
        requires2FA: false,
        tempToken: null,
        loading: false,
      });
    } catch (error) {
      set({ loading: false });
      throw error;
    }
  },

  /** Clear 2FA state */
  clear2FA: () => {
    set({ requires2FA: false, tempToken: null });
  },

  /**
   * Switch to a saved account by using its stored refresh token.
   * Clears current state, sets the target refresh token, then calls initAuth.
   * @param username - Target account username to switch to
   */
  switchAccount: async (username: string) => {
    const accounts = getSavedAccounts();
    const target = accounts.find((a) => a.username === username);
    if (!target) {
      throw new Error(`Account "${username}" not found in saved accounts`);
    }
    /** Clear current session first */
    set({
      user: null,
      isAuthenticated: false,
      accessToken: null,
      loading: true,
    });
    clearTokens();
    /** S6 延伸: 直接把目标账户的 parked refresh token 经 body 提交给刷新接口
        (不落入 JS 可读的活跃令牌位); 切换成功后后端会把新活跃账户的 refresh
        写回 httpOnly Cookie。 */
    try {
      const res = await apiRefreshToken(target.refreshToken);
      if (res.access) {
        setAccessToken(res.access);
      }
      const user = await fetchCurrentUser();
      set({
        user,
        isAuthenticated: true,
        accessToken: res.access ?? null,
        loading: false,
      });
    } catch (err) {
      // P0-2: classify error — only clear tokens on auth error
      if (isAuthError(err)) {
        clearTokens();
        set({ accessToken: null, loading: false });
        throw new Error(`切换账户 "${username}" 失败：凭证可能已过期`, { cause: err });
      } else {
        // Network/server error — don't clear, user can retry
        set({ loading: false });
        throw new Error(`切换账户 "${username}" 失败（网络错误，请重试）`, { cause: err });
      }
    }
  },

  /**
   * Get all saved accounts for display in AccountSwitcher dropdown.
   * @returns Array of SavedAccount objects
   */
  getSavedAccountsList: (): SavedAccount[] => {
    return getSavedAccounts();
  },

  /**
   * Remove a saved account from localStorage storage.
   * @param username - Username of account to remove
   */
  removeSavedAccount: (username: string) => {
    removeAccountFromStore(username);
  },
}));
