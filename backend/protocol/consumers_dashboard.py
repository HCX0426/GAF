"""前端 Dashboard 消费者 `FrontendConsumer`：JWT 鉴权、加入 dashboard group、
接收 ping 并转发后端事件。

不管什么：不解析 Agent 帧（`consumers_lifecycle` 等），不写业务库；
所有事件由后端 `broadcast_to_dashboard` 广播，本消费者只做转发与鉴权。

"""

from __future__ import annotations

import json
import logging
from typing import Any

from channels.generic.websocket import AsyncWebsocketConsumer
from gaf_core.mixins.auth import JWTAuthMixin
from gaf_core.tracing.context import current_trace_id

from protocol.constants import DASHBOARD_GROUP, FrontendEventType

logger = logging.getLogger(__name__)


class FrontendConsumer(JWTAuthMixin, AsyncWebsocketConsumer):
    """前端 Dashboard WebSocket 消费者
    浏览器前端连接到 WS，监听 dashboard 组的广播消息（心跳/状态变更/截图帧）
    前端 WS 路径: /ws/

    鉴权 (C6 修复): connect() 中解析 query string 的 ``token`` 参数，
    校验 SimpleJWT Access Token。Token 无效或缺失时关闭连接 (code=4003)。
    """

    async def connect(self):
        # C6+C8 fix: verify JWT access token before accepting.
        user = await self._authenticate()
        if user is None:
            await self.close(code=self.WS_CLOSE_CODE_AUTH_FAILED)
            return

        self.user = user
        # Join the dashboard broadcast group. spec-29a #30: legacy "clients"
        # group membership removed — all backend senders now broadcast to
        # DASHBOARD_GROUP (defined in protocol.constants). The legacy
        # /ws/clients/ route (ClientConsumer in agents/consumers.py) is dead
        # code scheduled for spec-29c removal.
        self.group_name = DASHBOARD_GROUP
        await self.channel_layer.group_add(self.group_name, self.channel_name)
        # C8: echo the requested subprotocol so the browser accepts the handshake.
        subprotocols = self.scope.get("subprotocols", [])
        chosen = subprotocols[0] if subprotocols else None
        await self.accept(subprotocol=chosen)
        await self.send(
            text_data=json.dumps(
                {
                    "type": FrontendEventType.CONNECTED,
                    "trace_id": current_trace_id.get() or "",
                    "payload": {"status": "ok", "group": self.group_name},
                }
            )
        )

    async def disconnect(self, close_code):
        if hasattr(self, "group_name"):
            await self.channel_layer.group_discard(self.group_name, self.channel_name)

    async def receive(self, text_data=None, bytes_data=None):
        """Handle messages coming from the browser (e.g., screenshot stream control).

        The frontend uses this channel to ask the backend to relay control
        commands to the agent. Keep this lightweight — business logic stays in
        the agent.
        """
        if text_data is None:
            return
        try:
            data = json.loads(text_data)
        except json.JSONDecodeError:
            logger.warning("FrontendConsumer 收到无效 JSON")
            return

        msg_type = data.get("type", "")
        payload = data.get("payload", {})
        agent_id = payload.get("agent_id", "")

        # L10: reply to the frontend's application-level ping so its heartbeat
        # sees a live pong. Without this the frontend counts 2 missed pongs
        # (~75s) and force-closes the socket, causing a reconnect loop.
        if msg_type == "ping":
            await self.send(
                text_data=json.dumps({"type": "pong", "trace_id": current_trace_id.get() or "", "payload": {}})
            )
            return

        if msg_type == "request_screenshot_stream" and agent_id:
            device_ids = payload.get("device_ids")  # None or [] = all devices
            logger.info(
                "[BACKEND] 收到截图流开启请求: agent_id=%s, device_ids=%s, channel=%s",
                agent_id,
                device_ids,
                self.channel_name,
            )
            start_payload: dict[str, Any] = {"action": "start", "agent_id": agent_id}
            if device_ids is not None:
                start_payload["device_ids"] = list(device_ids)
            await self.channel_layer.group_send(
                f"agent_{agent_id}",
                {
                    "type": FrontendEventType.SCREENSHOT_STREAM_CONTROL,
                    "payload": start_payload,
                },
            )
        elif msg_type == "stop_screenshot_stream" and agent_id:
            logger.info(
                "[BACKEND] 收到截图流停止请求: agent_id=%s, channel=%s",
                agent_id,
                self.channel_name,
            )
            await self.channel_layer.group_send(
                f"agent_{agent_id}",
                {
                    "type": FrontendEventType.SCREENSHOT_STREAM_CONTROL,
                    "payload": {"action": "stop", "agent_id": agent_id},
                },
            )

    async def agent_heartbeat(self, event):
        # H25 fix: use canonical `payload` with legacy `data` fallback.
        payload = event.get("payload", {})
        await self.send(
            text_data=json.dumps(
                {
                    "type": FrontendEventType.AGENT_HEARTBEAT,
                    "trace_id": current_trace_id.get() or "",
                    "payload": payload,
                }
            )
        )

    async def agent_status(self, event):
        payload = event.get("payload", {})
        await self.send(
            text_data=json.dumps(
                {
                    "type": FrontendEventType.AGENT_STATUS,
                    "trace_id": current_trace_id.get() or "",
                    "payload": payload,
                }
            )
        )

    async def device_status(self, event):
        payload = event.get("payload", {})
        await self.send(
            text_data=json.dumps(
                {
                    "type": FrontendEventType.DEVICE_STATUS,
                    "trace_id": current_trace_id.get() or "",
                    "payload": payload,
                }
            )
        )

    async def screenshot_frame(self, event):
        """Broadcast screenshot frame to frontend dashboard clients.

        Args:
            event: Contains device_id, image_base64, width, height, captured_at
        """
        payload = event.get("payload", {})
        await self.send(
            text_data=json.dumps(
                {
                    "type": FrontendEventType.SCREENSHOT_FRAME,
                    "trace_id": current_trace_id.get() or "",
                    "payload": payload,
                }
            )
        )

    async def execution_step_update(self, event):
        """Forward single-step progress updates to the frontend (P3-2).

        The ExecutionStep post_save signal broadcasts to the "dashboard"
        group so the ExecutionMonitorPanel can upsert step status in real
        time without polling the REST endpoint.
        """
        payload = event.get("payload", {})
        await self.send(
            text_data=json.dumps(
                {
                    "type": FrontendEventType.EXECUTION_STEP_UPDATE,
                    "trace_id": current_trace_id.get() or "",
                    "payload": payload,
                }
            )
        )

    async def execution_log(self, event):
        """Forward real-time execution logs to the frontend.

        WorkerConsumer converts task.progress / task.result / log_stream
        frames into execution_log group messages; FrontendConsumer echoes
        them to browser clients so the ExecutionMonitorPanel log terminal
        is populated.
        """
        payload = event.get("payload", {})
        await self.send(
            text_data=json.dumps(
                {
                    "type": FrontendEventType.EXECUTION_LOG,
                    "trace_id": current_trace_id.get() or "",
                    "payload": payload,
                }
            )
        )

    async def device_updated(self, event):
        """Forward device field updates to the frontend dashboard.

        agents/signals.py broadcasts device.updated to the "clients" group;
        FrontendConsumer joins that group so the browser wsClient receives
        these events and useDeviceStore refetches the device list.
        """
        payload = event.get("payload", {})
        await self.send(
            text_data=json.dumps(
                {
                    "type": FrontendEventType.DEVICE_UPDATED,
                    "trace_id": current_trace_id.get() or "",
                    "payload": payload,
                }
            )
        )

    async def device_metrics_updated(self, event):
        """Forward screenshot test metrics updates to the frontend."""
        payload = event.get("payload", {})
        await self.send(
            text_data=json.dumps(
                {
                    "type": FrontendEventType.DEVICE_METRICS_UPDATED,
                    "trace_id": current_trace_id.get() or "",
                    "payload": payload,
                }
            )
        )

    async def device_registered(self, event):
        """Forward device registration/update events to the frontend."""
        payload = event.get("payload", {})
        await self.send(
            text_data=json.dumps(
                {
                    "type": FrontendEventType.DEVICE_REGISTERED,
                    "trace_id": current_trace_id.get() or "",
                    "payload": payload,
                }
            )
        )

    async def device_capabilities_updated(self, event):
        """Forward available_methods cache refresh events to the frontend."""
        payload = event.get("payload", {})
        await self.send(
            text_data=json.dumps(
                {
                    "type": FrontendEventType.DEVICE_CAPABILITIES_UPDATED,
                    "trace_id": current_trace_id.get() or "",
                    "payload": payload,
                }
            )
        )
