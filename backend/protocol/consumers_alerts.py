"""事件告警：`event.alert` 上行帧处理，把 Agent 侧告警落成 `MonitorEvent`
（`_db_persist_agent_alert`），作为通知链路的输入。

不管什么：不负责通知分发与渠道选择（`notifications` app），也不做告警
聚合或去重。

"""

from __future__ import annotations

import logging

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncWebsocketConsumer

logger = logging.getLogger(__name__)


class AlertMixin(AsyncWebsocketConsumer):
    """Agent 事件告警落库。

    落库走 `database_sync_to_async`，处理器本身只做 severity 映射与调用。
    """

    async def _handle_event_alert(self, frame):
        """Handle event.alert frames from the Agent (TD-421: 打通协议打点).

        原为 protocol reserved stub (TD-134), 仅日志不处理. TD-421 将其落地:
        agent 主动上报的告警事件 (如 OCR 低置信度 / 弹窗救助) 广播到
        Dashboard 并持久化 ``monitors.MonitorEvent``, 与执行失败打点共用
        通知链路 (P-024 escalate → Notification).

        Args:
            frame: validated message frame; payload carries
                ``{"event_type": str, "message": str, "severity": "P0|P1|P2|P3",
                  "event_data": dict}`` (severity 与 event_data 可选)
        """
        payload = frame.get("payload", {})
        event_type = str(payload.get("event_type", "agent.report"))[:100]
        message = str(payload.get("message", ""))[:512]
        logger.info(
            "事件告警 (agent 上报): agent_id=%s, event_type=%s, trace_id=%s",
            self.agent_id,
            event_type,
            frame["trace_id"],
        )
        try:
            await self._db_persist_agent_alert(
                event_type=event_type,
                message=message,
                severity=payload.get("severity", "P1"),
                event_data=payload.get("event_data", {}) or {},
                trace_id=frame.get("trace_id", ""),
            )
        except Exception as exc:
            logger.warning("持久化 agent 告警失败 (非致命): %s", exc)

    @database_sync_to_async
    def _db_persist_agent_alert(self, *, event_type, message, severity, event_data, trace_id):
        """持久化 agent 上报的告警到 monitors.MonitorEvent (同步 ORM)."""
        from monitors.models import MonitorEvent

        valid_severity = {
            "P0": MonitorEvent.Severity.P0_CRITICAL,
            "P1": MonitorEvent.Severity.P1_HIGH,
            "P2": MonitorEvent.Severity.P2_MEDIUM,
            "P3": MonitorEvent.Severity.P3_LOW,
        }
        MonitorEvent.objects.create(
            event_type=f"agent.{event_type}",
            severity=valid_severity.get(str(severity).upper(), MonitorEvent.Severity.P1_HIGH),
            handling_result=message,
            event_data=dict(event_data) if isinstance(event_data, dict) else {},
        )
