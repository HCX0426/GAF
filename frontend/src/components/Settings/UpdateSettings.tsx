/**
 * UpdateSettings — 热更新设置面板
 *
 * 与托盘菜单读写同一份偏好（都落在 `app.getPath('userData')/config.json` 的 `updates` 键），
 * 主进程持有更新状态，这里只是显示器与按钮，不自己缓存状态。
 *
 * 三件事刻意不做：
 * 1. 不订阅推送事件 —— 主进程不发；轮询状态就够，且轮询能覆盖「托盘里点过检查」的情形。
 * 2. 不在这里直接 `quitAndInstall` —— 走主进程 `install-update`，它负责先停后端、等端口真空。
 * 3. 浏览器里打开（没有 Electron 桥）时明说不可用，不显示点了没反应的按钮。
 */

import { useCallback, useEffect, useRef, useState } from 'react';
import {
  Card,
  Switch,
  Select,
  Input,
  Button,
  Space,
  Typography,
  Alert,
  Descriptions,
  Tag,
  App,
  Modal,
} from 'antd';
import { useTranslation } from '@/i18n';
import type { UpdatePrefs, UpdateSnapshot, UpdateSnapshotFile, UpdateState } from '@/types/electron';

const { Text, Paragraph } = Typography;

/** 与 `desktop/src/main/updateRules.ts` 的白名单一致，顺序即菜单顺序。 */
const INTERVAL_OPTIONS = [30, 60, 360, 1440];

/** 同上：通道两档的顺序与主进程 `UPDATE_CHANNELS` 一致。 */
const CHANNEL_OPTIONS = ['stable', 'beta'] as const;

const PREF_DEFAULTS: UpdatePrefs = {
  checkOnStartup: true,
  autoDownload: false,
  autoInstallOnQuit: true,
  checkIntervalMinutes: 360,
  channel: 'stable',
  mirror: '',
};

/** 后台还在跑（检查中/下载中）时轮询快些，其余时候慢些 —— 闲着别空转。 */
const POLL_ACTIVE_MS = 1000;
const POLL_IDLE_MS = 10_000;

function isBusy(state: UpdateState | null): boolean {
  return state?.kind === 'checking' || state?.kind === 'downloading';
}

export default function UpdateSettings() {
  const { message } = App.useApp();
  const t = useTranslation();
  const api = typeof window !== 'undefined' ? window.electronAPI : undefined;
  const [prefs, setPrefs] = useState<UpdatePrefs>(PREF_DEFAULTS);
  const [snapshot, setSnapshot] = useState<UpdateSnapshot | null>(null);
  /** 快照清单：只在用户展开还原区时才读盘，首屏不多一次 IPC。 */
  const [backups, setBackups] = useState<UpdateSnapshotFile[] | null>(null);
  const [restoring, setRestoring] = useState(false);
  const [saving, setSaving] = useState(false);
  const [acting, setActing] = useState(false);
  /** 存一份最新状态供轮询回调判间隔，避免把 snapshot 塞进 effect 依赖导致定时器重建。 */
  const busyRef = useRef(false);
  /** 上次落盘的镜像值：失焦时与它比，没改过就不重复保存、不重复弹「已保存」。 */
  const savedMirrorRef = useRef('');

  const refresh = useCallback(async () => {
    if (!api) return;
    try {
      setSnapshot(await api.getUpdateState());
    } catch {
      /* 桥还在但主进程没应答：下一次轮询会再来，不刷错误弹窗 */
    }
  }, [api]);

  // 首屏：配置读一次，状态读一次。
  useEffect(() => {
    if (!api) return;
    let alive = true;
    void (async () => {
      try {
        const cfg = await api.getAppConfig();
        const raw = cfg?.updates;
        if (alive && raw && typeof raw === 'object') {
          // 缺键用默认值兜底：主进程那边的 normalizeUpdatePrefs 是权威，
          // 这里兜一次是为了首帧不闪 undefined。
          setPrefs({ ...PREF_DEFAULTS, ...(raw as Partial<UpdatePrefs>) });
          savedMirrorRef.current = (raw as Partial<UpdatePrefs>).mirror ?? '';
        }
      } catch {
        /* 读不到就按默认值显示 */
      }
      await refresh();
    })();
    return () => {
      alive = false;
    };
  }, [api, refresh]);

  // 状态轮询：主进程是唯一状态源，界面不自己推测进度。
  useEffect(() => {
    if (!api) return;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let alive = true;
    const tick = async () => {
      if (!alive) return;
      await refresh();
      if (!alive) return;
      timer = setTimeout(tick, busyRef.current ? POLL_ACTIVE_MS : POLL_IDLE_MS);
    };
    timer = setTimeout(tick, busyRef.current ? POLL_ACTIVE_MS : POLL_IDLE_MS);
    return () => {
      alive = false;
      if (timer) clearTimeout(timer);
    };
  }, [api, refresh]);

  busyRef.current = isBusy(snapshot?.state ?? null);

  /**
   * 改一项偏好。`save-app-config` 在 main 里是浅合并，所以只传 `updates` 整块，
   * 不把整个配置回写一遍（那会把别的键用旧值覆盖回去）。
   */
  const patchPrefs = useCallback(
    async (patch: Partial<UpdatePrefs>) => {
      if (!api) return;
      const next = { ...prefs, ...patch };
      setPrefs(next);
      setSaving(true);
      try {
        await api.saveAppConfig({ updates: next });
        // 回读一次：主进程的 normalizeUpdatePrefs 是权威，非法镜像会被收窄成空串、
        // 认不出的通道会被打回 stable —— 界面得显示真正落盘的值，不是用户敲的值。
        const cfg = await api.getAppConfig();
        const saved = cfg?.updates;
        if (saved && typeof saved === 'object') {
          const landed = { ...PREF_DEFAULTS, ...(saved as Partial<UpdatePrefs>) };
          setPrefs(landed);
          savedMirrorRef.current = landed.mirror;
          // 用户敲了镜像但落盘是空串 = 主进程判无效（非 http / 乱码）。明说，
          // 否则输入框自己变空会像丢了设置。
          if (next.mirror !== '' && landed.mirror === '') {
            message.warning(t('settings.update_mirror_rejected'));
            return;
          }
        }
        message.success(t('settings.update_saved'));
      } catch {
        setPrefs(prefs);
        message.error(t('settings.update_save_failed'));
      } finally {
        setSaving(false);
      }
    },
    [api, prefs, message, t],
  );

  const run = useCallback(
    async (fn: () => Promise<boolean>, okKey: string) => {
      setActing(true);
      try {
        const ok = await fn();
        if (ok) message.success(t(okKey));
      } catch (err) {
        message.error(err instanceof Error ? err.message : t('settings.update_action_failed'));
      } finally {
        setActing(false);
        await refresh();
      }
    },
    [message, refresh, t],
  );

  /**
   * 读快照清单。失败当空表：主进程没应答不该让整张卡片炸掉，
   * 但按钮会因此禁用 —— 不假装"有东西可还原"。
   */
  const loadBackups = useCallback(async () => {
    if (!api) return;
    try {
      setBackups(await api.getUpdateSnapshots());
    } catch {
      setBackups([]);
    }
  }, [api]);

  /**
   * 还原。结果由主进程给（成功/失败都带原因），这里不自己判断成功 ——
   * 还原是改数据的操作，"看起来点了没报错"不等于换成功。
   */
  const restore = useCallback(
    async (name: string) => {
      if (!api) return;
      setRestoring(true);
      try {
        const result = await api.restoreUpdateSnapshot(name);
        if (result.ok) {
          message.success(t('settings.update_restore_done'));
        } else {
          message.error(result.message ?? t('settings.update_restore_failed'));
        }
      } catch (err) {
        message.error(err instanceof Error ? err.message : t('settings.update_restore_failed'));
      } finally {
        setRestoring(false);
        await loadBackups();
      }
    },
    [api, loadBackups, message, t],
  );

  if (!api) {
    return (
      <div style={{ maxWidth: 720 }}>
        <Card title={t('settings.update_title')}>
          <Alert type="info" showIcon title={t('settings.update_no_shell')} />
        </Card>
      </div>
    );
  }

  const state = snapshot?.state ?? null;
  const available = snapshot?.available ?? false;
  const currentVersion = snapshot?.currentVersion ?? '—';
  const busy = isBusy(state);

  const stateTag = (() => {
    if (!available) return <Tag color="default">{t('settings.update_dev_only')}</Tag>;
    switch (state?.kind) {
      case 'checking':
        return <Tag color="processing">{t('settings.update_checking')}</Tag>;
      case 'available':
        return <Tag color="warning">{t('settings.update_available', { version: state.version })}</Tag>;
      case 'downloading':
        return <Tag color="processing">{t('settings.update_downloading', { percent: state.percent })}</Tag>;
      case 'ready':
        return <Tag color="success">{t('settings.update_ready', { version: state.version })}</Tag>;
      case 'uptodate':
        return <Tag color="success">{t('settings.update_uptodate')}</Tag>;
      case 'error':
        return <Tag color="error">{t('settings.update_failed')}</Tag>;
      default:
        return <Tag color="default">{t('settings.update_idle')}</Tag>;
    }
  })();

  return (
    <div style={{ maxWidth: 720 }}>
      <Card title={t('settings.update_title')}>
        <Descriptions column={1} size="small" style={{ marginBottom: 16 }}>
          <Descriptions.Item label={t('settings.update_current')}>{currentVersion}</Descriptions.Item>
          <Descriptions.Item label={t('settings.update_status')}>{stateTag}</Descriptions.Item>
        </Descriptions>

        {state?.kind === 'error' && (
          <Alert type="error" showIcon style={{ marginBottom: 16 }} title={state.message} />
        )}
        {!available && (
          <Alert type="info" showIcon style={{ marginBottom: 16 }} title={t('settings.update_dev_hint')} />
        )}

        <Space wrap>
          <Button loading={acting} disabled={!available || busy} onClick={() => void run(() => api.checkForUpdates(), 'settings.update_checked')}>
            {t('settings.update_check_now')}
          </Button>
          <Button
            type="primary"
            loading={acting}
            disabled={!available || state?.kind !== 'available'}
            onClick={() => void run(() => api.downloadUpdate(), 'settings.update_download_started')}
          >
            {t('settings.update_download_now')}
          </Button>
          <Button
            danger
            disabled={!available || state?.kind !== 'ready'}
            onClick={() => void run(() => api.installUpdate(), 'settings.update_installing')}
          >
            {t('settings.update_install_now')}
          </Button>
          <Button onClick={() => void api.openLogFile()}>{t('settings.update_open_log')}</Button>
        </Space>

        <Paragraph type="secondary" style={{ marginTop: 12, marginBottom: 0 }}>
          {t('settings.update_install_hint')}
        </Paragraph>
      </Card>

      {/*
        升级快照还原。只在安装版显示：dev 态根本没有快照目录，画出来也点不动。
        默认折叠、展开才读盘 —— 绝大多数会话不需要它，不该为此多一次 IPC。
      */}
      {available && (
        <Card
          title={t('settings.update_restore_title')}
          style={{ marginTop: 16 }}
          extra={
            <Button
              size="small"
              loading={backups === null}
              onClick={() => void (backups === null ? loadBackups() : setBackups(null))}
            >
              {backups === null
                ? t('settings.update_restore_show')
                : t('settings.update_restore_hide')}
            </Button>
          }
        >
          <Paragraph type="secondary" style={{ marginTop: 0 }}>
            {t('settings.update_restore_desc')}
          </Paragraph>
          {backups !== null &&
            (backups.length === 0 ? (
              <Text type="secondary">{t('settings.update_restore_empty')}</Text>
            ) : (
              <Space orientation="vertical" size="small" style={{ width: '100%' }}>
                {backups.map((b) => (
                  <div key={b.name} className="gaf-flex-between">
                    <div>
                      <Text strong>
                        {b.at
                          ? new Date(b.at).toLocaleString()
                          : t('settings.update_restore_unknown_time')}
                      </Text>
                      <div>
                        <Text type="secondary">
                          {(b.size / 1024 / 1024).toFixed(1)} MB · {b.name}
                        </Text>
                      </div>
                    </div>
                    <Button
                      danger
                      size="small"
                      // size 为 0 = 只有目录没有库（复制中途断电），这种还原了也是空文件。
                      disabled={b.size === 0 || restoring || busy}
                      loading={restoring}
                      onClick={() => {
                        Modal.confirm({
                          title: t('settings.update_restore_confirm_title'),
                          content: t('settings.update_restore_confirm_body'),
                          okButtonProps: { danger: true },
                          onOk: () => restore(b.name),
                        });
                      }}
                    >
                      {t('settings.update_restore_action')}
                    </Button>
                  </div>
                ))}
              </Space>
            ))}
        </Card>
      )}

      <Card title={t('settings.update_prefs_title')} style={{ marginTop: 16 }} loading={saving}>
        <Space orientation="vertical" size="middle" style={{ width: '100%' }}>
          <div className="gaf-flex-between">
            <div>
              <Text strong>{t('settings.update_check_on_startup')}</Text>
              <div>
                <Text type="secondary">{t('settings.update_check_on_startup_desc')}</Text>
              </div>
            </div>
            <Switch
              checked={prefs.checkOnStartup}
              onChange={(v) => void patchPrefs({ checkOnStartup: v })}
            />
          </div>

          <div className="gaf-flex-between">
            <div>
              <Text strong>{t('settings.update_auto_download')}</Text>
              <div>
                <Text type="secondary">{t('settings.update_auto_download_desc')}</Text>
              </div>
            </div>
            <Switch
              checked={prefs.autoDownload}
              onChange={(v) => void patchPrefs({ autoDownload: v })}
            />
          </div>

          <div className="gaf-flex-between">
            <div>
              <Text strong>{t('settings.update_auto_install')}</Text>
              <div>
                <Text type="secondary">{t('settings.update_auto_install_desc')}</Text>
              </div>
            </div>
            <Switch
              checked={prefs.autoInstallOnQuit}
              onChange={(v) => void patchPrefs({ autoInstallOnQuit: v })}
            />
          </div>

          <div className="gaf-flex-between">
            <div>
              <Text strong>{t('settings.update_interval')}</Text>
              <div>
                <Text type="secondary">{t('settings.update_interval_desc')}</Text>
              </div>
            </div>
            <Select
              style={{ width: 160 }}
              value={prefs.checkIntervalMinutes}
              onChange={(v) => void patchPrefs({ checkIntervalMinutes: v })}
              options={INTERVAL_OPTIONS.map((m) => ({
                value: m,
                label: t(`settings.update_interval_${m}`),
              }))}
            />
          </div>

          <div className="gaf-flex-between">
            <div style={{ maxWidth: 460 }}>
              <Text strong>{t('settings.update_channel')}</Text>
              <div>
                <Text type="secondary">{t('settings.update_channel_desc')}</Text>
              </div>
            </div>
            <Select
              style={{ width: 160 }}
              value={prefs.channel}
              onChange={(v) => void patchPrefs({ channel: v })}
              options={CHANNEL_OPTIONS.map((c) => ({
                value: c,
                label: t(`settings.update_channel_${c}`),
              }))}
            />
          </div>

          <div>
            <Text strong>{t('settings.update_mirror')}</Text>
            <div style={{ marginBottom: 8 }}>
              <Text type="secondary">{t('settings.update_mirror_desc')}</Text>
            </div>
            <Input
              style={{ maxWidth: 460 }}
              value={prefs.mirror}
              placeholder={t('settings.update_mirror_placeholder')}
              // 失焦再存：逐字符保存会每敲一个字母就重设一次 provider。
              onChange={(value) => setPrefs({ ...prefs, mirror: value.target.value })}
              onBlur={() => {
                if (prefs.mirror === savedMirrorRef.current) return;
                savedMirrorRef.current = prefs.mirror;
                void patchPrefs({ mirror: prefs.mirror });
              }}
            />
          </div>
        </Space>
      </Card>
    </div>
  );
}
