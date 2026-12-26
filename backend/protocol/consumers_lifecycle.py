"""连接生命周期与消息分发入口：`__init__`/`connect`/`disconnect`/`receive`，
以及按帧类型查表分发的 `_get_handler` 与兜底 `_handle_unknown`。

不管什么：不含任何业务处理逻辑——`receive` 只做解帧、schema 校验、
inbound 帧日志与分发；具体帧语义在 `consumers_session` / `consumers_tasks` /
`consumers_devices` / `consumers_recovery` / `consumers_alerts` / `consumers_llm` /
`consumers_compression`。

帧日志开关按运行时读取（`consumers_module.PROTOCOL_FRAME_LOG_ENABLED`），
便于测试与运维在不重启进程的情况下关闭高帧率截图场景的日志。

"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time

from channels.generic.websocket import AsyncWebsocketConsumer

from protocol.constants import MessageType
from protocol.consumers_frames import frame_log_enabled
from protocol.message_compressor import MessageCompressor, MessageCompressorError
from protocol.serializers import build_error_frame, deserialize_frame, serialize_frame

logger = logging.getLogger(__name__)


class LifecycleMixin(AsyncWebsocketConsumer):
    """Worker 连接生命周期：鉴权绑定、group 加入、active_channel 抢占、帧分发入口。

    状态由 `__init__` 初始化；`connect` 绑定 `scope['agent']`、加入
    `agent_<agent_id>` group、CAS 抢占 active_channel 并启动心跳检测任务；
    `disconnect` 收尾（取消心跳、退出 group、标记离线）。
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.agent_id = None
        self._agent_pk = None
        self._agent_session_id = None
        self._seq = 0
        self._last_heartbeat = None
        self._heartbeat_task = None
        # spec-42 compression negotiation state. Stays False for legacy
        # agents that never send a Hello frame — they keep using JSON
        # text_data end-to-end. Switched to True only after the agent
        # advertises a supported algorithm and we acknowledge it.
        self._compression_negotiated = False
        self._compressor: MessageCompressor | None = None

    async def connect(self):
        """接受 Agent WebSocket 连接，初始化连接状态并启动心跳检测任务。"""
        # Defense-in-depth: TokenAuthMiddleware should have set scope['agent'].
        # Reject if missing (e.g. middleware bypassed or path mismatch).
        agent = self.scope.get("agent")
        if not agent:
            logger.warning("Agent WebSocket rejected: no agent in scope (auth middleware bypassed?)")
            await self.close(code=4003)
            return

        # Bind agent_id from the authenticated scope immediately. The middleware
        # already validated the token and resolved the Agent record, so the id
        # is trustworthy. Previously connect() did NOT set self.agent_id here —
        # it waited for _handle_agent_register to read agent_id from the
        # register payload, but the agent never sends agent_id in that payload.
        # As a result registration failed ("Agent 注册缺少 agent_id"),
        # group_add never ran, and group_send messages (pipeline.execute /
        # task.dispatch) were silently dropped — Pipeline execution stayed
        # "pending" forever.
        self.agent_id = str(agent.agent_id)
        # Cache the Agent row's PK (integer) for LogEntry.agent_id FK writes.
        # self.agent_id above is the human-readable Agent.agent_id string
        # (e.g. "agent-001"); LogEntry.agent_id is an IntegerField storing
        # the Agent.id PK, so we keep both.
        self._agent_pk = agent.pk

        await self.accept()
        logger.info(
            "Agent WebSocket 连接已建立: channel=%s, agent_id=%s",
            self.channel_name,
            self.agent_id,
        )

        # Join the agent's channel group immediately so group_send messages
        # reach this consumer even before the agent.register frame arrives.
        # _handle_agent_register calls group_add again (idempotent in Channels).
        await self.channel_layer.group_add(f"agent_{self.agent_id}", self.channel_name)

        # spec P4: CAS 抢占 active_channel — 新连接接管 agent 所有权.
        # 旧的僵尸连接 channel 与 active_channel 不匹配 → 其 heartbeat/offline
        # 写入全部被 service 层校验拦截, 无法再污染 Agent 状态.
        claimed = await self._db_claim_active_channel()
        if not claimed:
            logger.warning(
                "Agent active_channel CAS 抢占失败 (可能已有更新连接): agent_id=%s channel=%s",
                self.agent_id,
                self.channel_name,
            )
            await self.close(code=4003)
            return

        self._heartbeat_task = asyncio.create_task(self._heartbeat_checker())

        ack_frame = serialize_frame(
            msg_type=MessageType.WORKER_STATUS,
            payload={"status": "connected", "message": "连接已建立"},
        )
        await self.send(text_data=ack_frame)

    async def disconnect(self, close_code):
        """Agent 断开连接时取消心跳检测、离开 Channel Group 并标记 Agent 离线。

        Args:
            close_code: WebSocket 关闭码
        """
        if self._heartbeat_task:
            self._heartbeat_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._heartbeat_task
            self._heartbeat_task = None

        if self.agent_id:
            await self.channel_layer.group_discard(f"agent_{self.agent_id}", self.channel_name)
            await self._db_set_agent_offline(self.agent_id)

        logger.info(
            "Agent WebSocket 连接断开: channel=%s, code=%s, agent_id=%s",
            self.channel_name,
            close_code,
            self.agent_id,
        )

    async def receive(self, text_data=None, bytes_data=None):
        """接收 Agent 消息帧，解析并路由到对应处理器。

        支持两种 wire 路径 (spec-42):
        - JSON text_data: 旧路径 / fallback / Hello/Hello.ack 协商帧本身
        - compressed bytes_data: 协商成功后, 大帧走 MessageCompressor envelope

        Args:
            text_data: JSON 文本消息 (legacy / fallback / negotiation frames)
            bytes_data: 压缩二进制消息 (post-negotiation)
        """
        # Path 1: compressed bytes_data (only meaningful post-negotiation).
        if bytes_data is not None and self._compression_negotiated and self._compressor is not None:
            try:
                frame_dict = self._compressor.decompress(bytes_data)
            except MessageCompressorError as e:
                logger.warning("压缩帧 decompress 失败: %s", e)
                error_frame = build_error_frame(f"压缩帧解析失败: {e}")
                await self.send(text_data=error_frame)
                return
            try:
                # Re-validate the decompressed dict through the same DRF
                # schema used for text_data frames — agent is authenticated
                # but a corrupted wire byte could still produce a malformed
                # dict, and the downstream handler dispatch assumes a
                # validated frame (frame["type"], frame["trace_id"]).
                frame = deserialize_frame(frame_dict)
            except Exception as e:
                logger.warning("压缩帧 schema 校验失败: %s", e)
                error_frame = build_error_frame(f"压缩帧 schema 校验失败: {e}")
                await self.send(text_data=error_frame)
                return
        # Path 2: JSON text_data (legacy / fallback / negotiation frames).
        elif text_data is not None:
            try:
                frame = deserialize_frame(text_data)
            except Exception as e:
                logger.warning("消息帧解析失败: %s", str(e))
                error_frame = build_error_frame(f"消息帧解析失败: {str(e)}")
                await self.send(text_data=error_frame)
                return
        else:
            # Both None — ignore (mirrors legacy `if text_data is None: return`).
            return

        self._seq = max(self._seq, frame.get("seq", 0))

        # spec 2026-08-29-logging-system-consolidation P1-1: 记录 inbound 帧
        if frame_log_enabled():
            await self._log_frame(frame["type"], "inbound", frame)

        msg_type = frame["type"]

        # 性能计量: 计算 WebSocket 消息端到端延迟.
        sent_at = frame.get("sent_at")
        if sent_at is not None:
            try:
                from gaf_core.perf_monitor import PerfMonitor

                _mon = PerfMonitor.get_instance()
                _latency_ms = (time.time() - sent_at) * 1000.0
                _mon.record(
                    "ws.message.e2e_latency",
                    _latency_ms,
                    {"msg_type": msg_type},
                )
            except Exception:
                logger.debug("perf monitor 记录失败 (非关键)", exc_info=True)

        handler = self._get_handler(msg_type)

        try:
            await handler(frame)
        except Exception:
            logger.exception("消息处理器异常: type=%s", msg_type)
            error_frame = build_error_frame(f"消息处理异常: {msg_type}", trace_id=str(frame.get("trace_id", "")))
            await self.send(text_data=error_frame)

    def _get_handler(self, msg_type):
        """根据消息类型返回对应的 async handler。

        Args:
            msg_type: 消息类型字符串

        Returns:
            callable: 异步处理器函数
        """
        # TD-426: 旧客户端仍发 agent.*，先归一到规范帧名 worker.*。
        # 只在收帧这一个入口做，分发表本身只写规范名。
        msg_type = MessageType.legacy_aliases().get(msg_type, msg_type)
        handler_map = {
            MessageType.WORKER_REGISTER: self._handle_agent_register,
            MessageType.WORKER_HEARTBEAT: self._handle_agent_heartbeat,
            MessageType.WORKER_STATUS: self._handle_agent_status,
            MessageType.TASK_DISPATCH: self._handle_task_dispatch,
            MessageType.TASK_PROGRESS: self._handle_task_progress,
            MessageType.TASK_CANCEL: self._handle_task_cancel,
            MessageType.TASK_RESULT: self._handle_task_result,
            MessageType.SCREENSHOT_FRAME: self._handle_screenshot_frame,
            MessageType.SCREENSHOT_CONTROL: self._handle_screenshot_control,
            MessageType.DEVICE_ACTION: self._handle_device_action,
            MessageType.DEVICE_ACTION_RESULT: self._handle_device_action_result,
            MessageType.DEVICE_SYNC: self._handle_device_sync,
            MessageType.EVENT_ALERT: self._handle_event_alert,
            MessageType.EVENT_ACK: self._handle_event_ack,
            # spec-42 compression negotiation (agent → server).
            MessageType.HELLO: self._handle_hello,
            # Task 2.1: LLM call via WebSocket RPC (agent → server).
            MessageType.LLM_CALL: self._handle_llm_call,
        }
        return handler_map.get(msg_type, self._handle_unknown)

    async def _handle_unknown(self, frame):
        """处理未知类型的消息帧，返回错误。

        Args:
            frame: 已校验的消息帧
        """
        logger.warning("未知消息类型: type=%s, trace_id=%s", frame["type"], frame["trace_id"])
        error_frame = build_error_frame(
            f"未知消息类型: {frame['type']}",
            trace_id=str(frame.get("trace_id", "")),
        )
        await self.send(text_data=error_frame)
