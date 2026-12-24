# monitors

可观测性与运维：SLA 指标、监控规则、告警事件、系统状态面板、服务重启、设备健康与自诊断。

## 入口

`urls.py` → `/api/v2/monitors/`。事件总线 `bus.py`（`MonitoringEvent` → Dashboard WS）。
定时任务 `tasks.py::escalate_unhandled_alerts`（`beat_schedule` 每 300s）。

## 职责

- `models.py`：`SLAMetric`、`MonitorRule`、`MonitorEvent`。
- `events.py`：Pydantic 事件契约；`bus.py`：发到 `DASHBOARD_GROUP`。
- `archival.py`：`ArchiveService`——执行记录 >30 天归档、监控事件 >90 天删除。
- 视图组：`status/`、`services/`（含 `logs/`、`restart/`）、`alerts/`、`alerts/history/`、
  `device-health/`、`diagnose/`、`fix/`、`chain-health/`。

## 依赖

依赖：`workers` 6、`gaf_core` 5、`tasks` 2、`notifications`、`scheduler`、`protocol`、`accounts`。
被依赖：`accounts`、`resources`、`protocol`。

## 接口

- REST `/api/v2/monitors/`：`monitor-rules/`、`monitor-events/`、`sla/`，以及上面那组运维端点。
- Celery：`monitors.tasks.escalate_unhandled_alerts`（P1 告警超阈值升级为 P0）。

## 数据模型

`SLAMetric`(monitors_slametric)、`MonitorRule`(默认表名)、`MonitorEvent`(monitors_monitorevent)。
迁移 9 个。

## 不管什么

- 通知渠道投递（`notifications`）。
- 执行本身与超时判定（`tasks.monitor_service`）。
- 设备心跳采集（`workers`），本 app 只消费。

## 测试

`backend/monitors/tests/`（4 个文件）：

    uv run --no-sync pytest backend/monitors/tests -q
