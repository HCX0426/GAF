# notifications

通知中心：站内通知、Webhook 配置、告警规则、用户偏好，以及 `/ws/notifications/` 实时推送。

## 入口

`urls.py` → `/api/v2/notifications/`。WS：`routing.py` → `ws/notifications/`（`NotificationConsumer`）。
`consumers.py::broadcast_notification` 是全站发通知的唯一函数。

## 职责

- `Notification`：站内消息（含 `channel` 字段，自由文本，无固定枚举）。
- `WebhookConfig`：每用户每渠道一条 URL。
- `AlertRule`（表 `alert_rule`）：告警触发规则。
- `NotificationPreference`：五个开关——`desktop_notification`、`sound_alert`、`system_notification`、
  `alert_notification`、`community_notification`。

## 依赖

依赖：`gaf_core` 4、`protocol` 1、`accounts` 1。
被依赖：`accounts`、`monitors`、`tasks`。

## 接口

- REST `/api/v2/notifications/`：根路由 `NotificationViewSet`、`webhooks/`、`alert-rules/`、
  `preferences/`。
- WS `ws/notifications/`。无 Celery 任务、无管理命令。

## 数据模型

`Notification`、`WebhookConfig`、`AlertRule`(alert_rule)、`NotificationPreference`。迁移 3 个。

## 不管什么

- 告警升级与规则触发（`monitors.tasks`）。
- 事件产生与 SLA 判定（`monitors.bus`）。
- 设备在线状态判定（`workers`）。

## 测试

`backend/notifications/tests/`（3 个文件）：

    uv run --no-sync pytest backend/notifications/tests -q
