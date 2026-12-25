"""实时日志流消费者 `LogStreamConsumer`：`/ws/logs/`，JWT 鉴权后加入
`LOGS_GROUP`，把 `log.entry` 事件回显给日志中心页面。

不管什么：只读——不接受浏览器上行消息，不产生日志记录；日志由服务端
`DatabaseLogHandler` 写入并广播。

"""

from __future__ import annotations

import json

from channels.generic.websocket import AsyncWebsocketConsumer
from gaf_core.mixins.auth import JWTAuthMixin
from gaf_core.tracing.context import current_trace_id

from protocol.constants import LOGS_GROUP, FrontendEventType


class LogStreamConsumer(JWTAuthMixin, AsyncWebsocketConsumer):
    """Real-time log stream WebSocket consumer for the LogCenterPage frontend.

    Mounted at ``/ws/logs/``. Browser clients connect with a JWT access token
    (via subprotocol ``access.<jwt>`` or ``?token=`` query string) and
    receive a push for every new ``LogEntry`` record written by
    ``DatabaseLogHandler`` via ``group_send`` to ``LOGS_GROUP``.

    Lifecycle:
      connect → JWT auth → join ``LOGS_GROUP`` → receive ``log.entry`` events
      → echo to browser → disconnect leaves group.

    The consumer is read-only: it does not accept any incoming messages from
    the browser. All log records originate server-side.
    """

    async def connect(self):
        user = await self._authenticate()
        if user is None:
            await self.close(code=self.WS_CLOSE_CODE_AUTH_FAILED)
            return
        self.user = user
        self.group_name = LOGS_GROUP
        await self.channel_layer.group_add(self.group_name, self.channel_name)
        # Echo the requested subprotocol so browser clients complete the
        # handshake (mirrors FrontendConsumer.connect behavior).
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
        """No-op: LogStreamConsumer is read-only.

        Browser clients cannot inject log entries via this socket — all
        records must originate from an authenticated Agent connection or
        the server-side ``DatabaseLogHandler``. Silently ignore any inbound
        traffic to keep the connection alive.
        """
        return

    async def log_entry(self, event):
        """Echo a new LogEntry to all connected LogCenterPage clients.

        Channels routes ``group_send({'type': 'log.entry'})`` to this method.
        The payload is the LogEntry dict produced by
        ``WorkerConsumer._db_write_log_entry``.
        """
        payload = event.get("payload") or {}
        await self.send(
            text_data=json.dumps(
                {
                    "type": FrontendEventType.LOG_ENTRY,
                    "trace_id": current_trace_id.get() or "",
                    "payload": payload,
                }
            )
        )
