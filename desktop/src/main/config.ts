/**
 * 应用配置管理
 * 读写本地配置文件（server URL、开机自启、最小化到托盘、更新偏好）
 */
import fs from 'fs';
import path from 'path';
import { app } from 'electron';

import { UPDATE_PREF_DEFAULTS, normalizeUpdatePrefs, type UpdatePrefs } from './updateRules';
import { getBackendPort, isBackendPortProbed } from './backend';

interface AppConfig {
  serverUrl: string;
  minimizeToTray: boolean;
  autoStart: boolean;
  windowBounds: { width: number; height: number; x?: number; y?: number } | null;
  updates: UpdatePrefs;
}

/**
 * 本地后端的 HTTP base URL。
 *
 * 端口不是常量: 壳启动时会先探一次, 8000 被别的程序占着就顺延 (见
 * `backend.ts` 的 `selectBackendPort`)。所以这里必须在**每次读配置时**
 * 重新推导, 不能在模块加载时算死 —— 那会把"探测之前"的 8000 固化下来,
 * 换了端口后窗口仍去开旧端口, 用户看到白屏。
 */
function deriveDefaultServerUrl(): string {
  const wsPath = process.env.GAF_WS_AGENT_PATH || 'ws/protocol/agents/';
  const wsUrl = process.env.GAF_SERVER_URL || `ws://127.0.0.1:${getBackendPort()}/${wsPath}`;
  try {
    const url = new URL(wsUrl);
    const scheme = url.protocol === 'wss:' ? 'https' : 'http';
    return `${scheme}://${url.hostname}${url.port ? `:${url.port}` : ''}`;
  } catch {
    return `http://127.0.0.1:${getBackendPort()}`;
  }
}

/** 回环地址 —— 指向本机后端的配置, 端口由壳决定 */
function isLoopbackUrl(raw: string): boolean {
  try {
    const host = new URL(raw).hostname;
    return host === '127.0.0.1' || host === 'localhost' || host === '::1' || host === '[::1]';
  } catch {
    return false;
  }
}

/**
 * 合并持久化的 `serverUrl` 与运行时推导值。
 *
 * 打包态的后端端口是运行时才定的, 而 `config.json` 里存的是上一次的地址
 * (任何一次保存窗口位置都会把它一起写下去) —— 端口变了还照用, 窗口就开到
 * 空端口上。所以打包态下持久化的**回环**地址一律以实际端口为准; 用户显式
 * 配的远端地址 (`GAF_SERVER_URL` 或非回环 URL) 照旧尊重, 不覆盖。
 * 开发态没有壳托管的后端, 持久化值原样保留。
 */
function resolveServerUrl(persisted: string | undefined, fallback: string): string {
  if (process.env.GAF_SERVER_URL) return fallback;
  if (!persisted) return fallback;
  if (!app.isPackaged || !isBackendPortProbed() || !isLoopbackUrl(persisted)) return persisted;
  return fallback;
}

/** 出厂默认值 (每次读配置时重新算, 不缓存 serverUrl) */
function defaultConfig(): AppConfig {
  return {
    serverUrl: deriveDefaultServerUrl(),
    minimizeToTray: true,
    autoStart: false,
    windowBounds: null,
    updates: { ...UPDATE_PREF_DEFAULTS },
  };
}

/** 获取配置文件路径 */
function getConfigPath(): string {
  const userDataPath = app.getPath('userData');
  return path.join(userDataPath, 'config.json');
}

/** 加载应用配置 */
export function loadConfig(): AppConfig {
  const defaults = defaultConfig();
  try {
    const configPath = getConfigPath();
    if (fs.existsSync(configPath)) {
      const content = fs.readFileSync(configPath, 'utf-8');
      const parsed = JSON.parse(content) as Partial<AppConfig>;
      return {
        ...defaults,
        ...parsed,
        serverUrl: resolveServerUrl(parsed.serverUrl, defaults.serverUrl),
        updates: normalizeUpdatePrefs(parsed.updates),
      };
    }
  } catch {
    // 配置读取失败，使用默认值
  }
  return defaults;
}

/** 保存应用配置 */
export function saveConfig(config: Partial<AppConfig>): void {
  try {
    const currentConfig = loadConfig();
    const newConfig = { ...currentConfig, ...config };
    // 更新偏好单独收窄：界面可能只送一个键过来，其余必须沿用旧值而不是被抹成 undefined。
    newConfig.updates = normalizeUpdatePrefs({ ...currentConfig.updates, ...(config.updates ?? {}) });
    const configPath = getConfigPath();
    fs.writeFileSync(configPath, JSON.stringify(newConfig, null, 2), 'utf-8');
  } catch (err) {
    console.error('保存配置失败:', err);
  }
}
