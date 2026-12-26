"""会话与心跳：`agent.register` / `agent.heartbeat` / `agent.status` 三个上行帧的
处理，以及后台心跳巡检任务 `_heartbeat_checker`。

不管什么：不写任务/执行结果（`consumers_tasks`），不碰设备映射
（`consumers_devices`），也不负责连接的建立与关闭（`consumers_lifecycle`）。

心跳阈值 `HEARTBEAT_*` 由 `consumers` 再导出，文档与前端共用同一组数值。

"""

from __future__ import annotations

import asyncio
import logging
import time

from channels.generic.websocket import AsyncWebsocketConsumer
from django.utils import timezone as django_timezone

from protocol.broadcast import async_broadcast_to_dashboard
from protocol.constants import FrontendEventType, MessageType
from protocol.serializers import build_error_frame, serialize_frame

logger = logging.getLogger(__name__)

HEARTBEAT_WARNING_SECONDS = 15
HEARTBEAT_OFFLINE_SECONDS = 30
HEARTBEAT_CHECK_INTERVAL = 10


class SessionMixin(AsyncWebsocketConsumer):
    """Agent 会话注册、心跳与在线状态。

    `_heartbeat_checker` 每 `HEARTBEAT_CHECK_INTERVAL` 秒巡检一次，超过
    `HEARTBEAT_WARNING_SECONDS` 记警告、超过 `HEARTBEAT_OFFLINE_SECONDS` 判离线。
    """

    async def _handle_agent_register(self, frame):
        """处理 Agent 注册消息：创建/更新 Agent 与 WorkerSession 记录，声明能力，分配资源配额。
        注册成功后加入 agent_{id} Channel group 以接收 Celery 下发的任务。

        Args:
            frame: 已校验的消息帧，payload 包含 agent_id / hostname / capabilities 等
        """
        payload = frame.get("payload", {})
        self.agent_id = payload.get("agent_id", self.agent_id)

        if not self.agent_id:
            error_frame = build_error_frame("Agent 注册缺少 agent_id", trace_id=frame["trace_id"])
            await self.send(text_data=error_frame)
            return

        session_id = await self._db_create_or_update_agent(payload)
        self._agent_session_id = session_id
        self._last_heartbeat = time.time()

        await self.channel_layer.group_add(f"agent_{self.agent_id}", self.channel_name)
        logger.info(
            "Agent 注册成功: agent_id=%s, hostname=%s, trace_id=%s (已加入组 agent_%s)",
            self.agent_id,
            payload.get("hostname", ""),
            frame["trace_id"],
            self.agent_id,
        )

        ack = serialize_frame(
            msg_type=MessageType.WORKER_STATUS,
            payload={
                "status": "registered",
                "agent_id": self.agent_id,
                "message": "Agent 注册成功",
            },
        )
        await self.send(text_data=ack)

    async def _handle_agent_heartbeat(self, frame):
        """处理 Agent 心跳消息：更新心跳时间、资源统计及 WorkerSession 资源字段。

        Args:
            frame: 已校验的消息帧，payload 包含 stats / status 等
        """
        payload = frame.get("payload", {})
        stats = payload.get("stats", {})

        if self.agent_id:
            await self._db_update_heartbeat(self.agent_id, payload)

        if self._agent_session_id:
            await self._db_update_agent_session_resource(self._agent_session_id, stats)

        self._last_heartbeat = time.time()

        cpu = stats.get("cpu", 0)
        memory = stats.get("memory", 0)
        fps = stats.get("fps", 0)
        logger.debug(
            "Agent 心跳: agent_id=%s, trace_id=%s, cpu=%.1f%%, mem=%.1f%%, fps=%.1f",
            self.agent_id,
            frame["trace_id"],
            cpu,
            memory,
            fps,
        )

        ack = serialize_frame(
            msg_type=MessageType.EVENT_ACK,
            payload={"ack_type": MessageType.WORKER_HEARTBEAT},
        )
        await self.send(text_data=ack)

        await async_broadcast_to_dashboard(
            FrontendEventType.AGENT_HEARTBEAT,
            {
                "agent_id": self.agent_id,
                "stats": {
                    "cpu": stats.get("cpu", 0),
                    "memory": stats.get("memory", 0),
                    "fps": stats.get("fps", 0),
                },
                "status": payload.get("status", "idle"),
                "timestamp": django_timezone.now().isoformat(),
            },
        )

    async def _handle_agent_status(self, frame):
        """处理 Agent 状态变更消息：广播到 dashboard 组前端可以实时更新"""
        payload = frame.get("payload", {})
        logger.info("Agent 状态消息: agent_id=%s, trace_id=%s", self.agent_id, frame["trace_id"])

        if self.agent_id:
            status = payload.get("status", "idle")
            await async_broadcast_to_dashboard(
                FrontendEventType.AGENT_STATUS,
                {
                    "agent_id": self.agent_id,
                    "status": status,
                    "timestamp": django_timezone.now().isoformat(),
                },
            )

    async def _heartbeat_checker(self):
        """后台心跳超时检测任务：15s 警告 / 30s 标记离线。

        每 HEARTBEAT_CHECK_INTERVAL 秒检查一次，
        若距最后心跳超过阈值则分别记录警告或更新数据库状态。
        """
        try:
            while True:
                await asyncio.sleep(HEARTBEAT_CHECK_INTERVAL)
                if self.agent_id is None or self._last_heartbeat is None:
                    continue

                # spec P4: 僵尸自愈 — 若 active_channel 已不是自己, 说明已被
                # 新连接接管, 立即取消本任务 (不依赖 disconnect 触发清理).
                still_owner = await self._db_am_i_active_owner()
                if not still_owner:
                    logger.info(
                        "Agent active_channel 已被新连接接管 (曾属 %s), 僵尸 checker 自愈退出",
                        self.agent_id,
                    )
                    return

                elapsed = time.time() - self._last_heartbeat
                if elapsed > HEARTBEAT_OFFLINE_SECONDS:
                    logger.warning(
                        "Agent 心跳超时 %ds，标记为离线: agent_id=%s",
                        int(elapsed),
                        self.agent_id,
                    )
                    await self._db_set_agent_offline(self.agent_id)
                elif elapsed > HEARTBEAT_WARNING_SECONDS:
                    logger.warning(
                        "Agent 心跳超时 %ds，进入警告状态: agent_id=%s",
                        int(elapsed),
                        self.agent_id,
                    )
        except asyncio.CancelledError:
            logger.debug("心跳检测任务已取消: agent_id=%s", self.agent_id)
