/**
 * InfraHealthPanel — base facility health panel
 *
 * from GET /api/v2/accounts/init/health/ get base facility check results,
 * with card + list form show every item status light, metric value and message.
 * supports every 30 seconds auto refresh and manual refresh, exception item show suggested operation Alert.
 */

import { useState, useEffect, useCallback, useRef } from 'react';
import { getSystemHealth, type HealthResponse as ApiHealthResponse } from '@/api/init';
import { Card, Badge, Tag, Button, Alert, Statistic, Spin, Space, Row, Col, Typography } from 'antd';
import {
  DatabaseOutlined,
  ThunderboltOutlined,
  WifiOutlined,
  HddOutlined,
  MobileOutlined,
  ReloadOutlined,
} from '@ant-design/icons';

const { Text } = Typography;

/** single item health check result */
interface HealthCheckItem {
  key: string;
  name: string;
  status: 'healthy' | 'warning' | 'critical';
  value: string;
  message: string;
  suggestion?: string;
}

/** health check API response structure */
interface HealthResponse {
  status: 'healthy' | 'warning' | 'critical';
  checks: HealthCheckItem[];
  timestamp: string;
}

/** status → color mapping */
const STATUS_COLOR_MAP: Record<string, string> = {
  healthy: '#52c41a',
  warning: '#faad14',
  critical: '#ff4d4f',
};

// F010 fix: map lookup replaces 3-level nested ternary for status display label
const STATUS_LABEL_MAP: Record<string, string> = {
  healthy: '正常',
  warning: '警告',
  critical: '严重',
};

/** status → text label color */
const STATUS_TAG_COLOR: Record<string, string> = {
  healthy: 'success',
  warning: 'warning',
  critical: 'error',
};

/** each check item to corresponding icon */
const CHECK_ICONS: Record<string, React.ReactNode> = {
  database: <DatabaseOutlined />,
  celery: <ThunderboltOutlined />,
  websocket: <WifiOutlined />,
  disk: <HddOutlined />,
  memory: <MobileOutlined />,
};

const API_STATUS_MAP: Record<ApiHealthResponse['db'], HealthCheckItem['status']> = {
  pass: 'healthy',
  warning: 'warning',
  fail: 'critical',
};

function toHealthCheck(
  key: string,
  name: string,
  status: ApiHealthResponse['db'],
  message: string,
): HealthCheckItem {
  const normalized = API_STATUS_MAP[status] ?? 'critical';
  return {
    key,
    name,
    status: normalized,
    value: STATUS_LABEL_MAP[normalized],
    message: message || '未返回状态信息',
  };
}

function buildHealthResponse(source: ApiHealthResponse): HealthResponse {
  const checks = [
    toHealthCheck('database', '数据库', source.db, source.db_message),
    toHealthCheck('celery', '任务队列', source.celery, source.celery_message),
    toHealthCheck('websocket', 'WebSocket', source.ws, source.ws_message),
    toHealthCheck('disk', '磁盘空间', source.disk, source.disk_message),
    toHealthCheck('memory', '内存', source.memory, source.memory_message),
  ];
  const status = checks.some((item) => item.status === 'critical')
    ? 'critical'
    : checks.some((item) => item.status === 'warning')
      ? 'warning'
      : 'healthy';
  return { status, checks, timestamp: new Date().toISOString() };
}

/**
 * from after end get health check data
 * @returns health check response data,API unavailable when return null
 */
async function fetchHealthData(): Promise<HealthResponse | null> {
  try {
    const json = await getSystemHealth();
    if (!json || typeof json !== 'object') return null;
    return buildHealthResponse(json);
  } catch {
    // API unavailable when return null
  }
  return null;
}

export function InfraHealthPanel() {
  const [data, setData] = useState<HealthResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const timerRef = useRef<ReturnType<typeof setInterval> | null>(null);

  /** load health data */
  const loadHealth = useCallback(async () => {
    try {
      const result = await fetchHealthData();
      setData(result);
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, []);

  /** first load + fixed when poll */
  useEffect(() => {
    loadHealth();
    // 30s polling (down from 10s). Infrastructure health (DB/task queue/WebSocket)
    // does not fluctuate sub-10s; manual refresh is available for on-demand.
    timerRef.current = setInterval(loadHealth, 30000);
    return () => {
      if (timerRef.current) clearInterval(timerRef.current);
    };
  }, [loadHealth]);

  /** manual refresh */
  const handleManualRefresh = useCallback(() => {
    setRefreshing(true);
    loadHealth();
  }, [loadHealth]);

  if (loading) {
    return (
      <Card title="基础设施健康" size="small">
        <div style={{ textAlign: 'center', padding: 48 }}>
          <Spin size="large" description="正在检测基础设施状态..." />
        </div>
      </Card>
    );
  }

  if (!data) {
    return (
      <Card title="基础设施健康" size="small">
        <Alert type="error" title="无法获取健康检查数据" />
      </Card>
    );
  }

  const unhealthyItems = data.checks.filter((c) => c.status !== 'healthy');
  const healthyCount = data.checks.filter((c) => c.status === 'healthy').length;

  return (
    <Card
      title={
        <Space>
          <Text strong>基础设施健康</Text>
          <Badge
            count={`${healthyCount}/${data.checks.length}`}
            style={{ backgroundColor: STATUS_COLOR_MAP[data.status] }}
          />
        </Space>
      }
      size="small"
      extra={
        <Button
          icon={<ReloadOutlined spin={refreshing} />}
          size="small"
          onClick={handleManualRefresh}
          loading={refreshing}
        >
          刷新
        </Button>
      }
    >
      {/* 全局状态摘要 */}
      <Row gutter={[16, 16]} className="gaf-mb-lg">
        <Col span={8}>
          <Statistic
            title="总体状态"
            value={STATUS_LABEL_MAP[data.status] || '严重'}
            styles={{ content: { color: STATUS_COLOR_MAP[data.status] } }}
          />
        </Col>
        <Col span={8}>
          <Statistic
            title="健康项"
            value={healthyCount}
            suffix={`/ ${data.checks.length}`}
            styles={{ content: { color: '#52c41a' } }}
          />
        </Col>
        <Col span={8}>
          <Statistic
            title="异常项"
            value={unhealthyItems.length}
            styles={{ content: { color: unhealthyItems.length > 0 ? '#ff4d4f' : '#52c41a' } }}
          />
        </Col>
      </Row>

      {/* 各项检查列表 */}
      <div>
        {data.checks.map((item) => {
          const color = STATUS_COLOR_MAP[item.status];
          return (
            <div
              key={item.key}
              className="gaf-mb-sm gaf-py-sm gaf-px-md"
              style={{
                borderLeft: `4px solid ${color}`,
                paddingLeft: 12,
                backgroundColor: item.status !== 'healthy' ? '#fff7e6' : undefined,
                borderRadius: 4,
              }}
            >
              <div className="gaf-w-full">
                <div className="gaf-flex-center gaf-gap-sm gaf-mb-xs">
                  <span className="gaf-text-lg" style={{ color }}>
                    {CHECK_ICONS[item.key]}
                  </span>
                  <Text strong>{item.name}</Text>
                  <Tag color={STATUS_TAG_COLOR[item.status]}>{item.status.toUpperCase()}</Tag>
                  <Text type="secondary" style={{ marginLeft: 'auto' }}>
                    {item.value}
                  </Text>
                </div>
                <Text type="secondary" style={{ fontSize: 13 }}>
                  {item.message}
                </Text>
              </div>
            </div>
          );
        })}
      </div>

      {/* 异常项建议操作 */}
      {unhealthyItems.length > 0 && (
        <Alert
          type="warning"
          showIcon
          className="gaf-mt-lg"
          title={`发现 ${unhealthyItems.length} 项异常`}
          description={
            <div>
              {unhealthyItems.map((item) => (
                <div key={item.key} className="gaf-mb-xs">
                  <Text strong style={{ color: STATUS_COLOR_MAP[item.status] }}>
                    {item.name}
                  </Text>
                  ：{item.suggestion || item.message}
                </div>
              ))}
            </div>
          }
        />
      )}

      <Text type="secondary" className="gaf-text-xxs gaf-mt-sm" style={{ display: 'block', textAlign: 'right' }}>
        最后更新：{new Date(data.timestamp).toLocaleString('zh-CN')} · 每 10 秒自动刷新
      </Text>
    </Card>
  );
}

export default InfraHealthPanel;
