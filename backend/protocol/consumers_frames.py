"""消息帧日志：开关常量、payload 归一化纯函数、DB 写入、`FrameLogMixin._log_frame`。

不管什么：不决定哪些帧需要记录（调用点在 `LifecycleMixin.receive` 与
`CompressionMixin.send`），不负责压缩与路由。写入失败只记 warning，
绝不阻塞消息处理。

"""

from __future__ import annotations

import json
import logging
import os
from typing import Any

from asgiref.sync import sync_to_async

logger = logging.getLogger(__name__)


# spec 2026-08-29-logging-system-consolidation P1-1: 消息帧日志开关.
# 记录 agent↔backend 每帧 (inbound/outbound) 到 MessageFrameLog, 供日志中心
# "消息帧日志" tab + AI 调试回溯. 高帧率截图场景可设 0 关闭.
PROTOCOL_FRAME_LOG_ENABLED = os.getenv("PROTOCOL_FRAME_LOG_ENABLED", "1") == "1"
# 截图/大 payload 帧: 只记元信息不存 body (防表膨胀)
_FRAME_LOG_SKIP_BODY_TYPES = {"screenshot.frame", "screenshot.control", "device.action_result", "device.action"}
_FRAME_LOG_MAX_PAYLOAD_CHARS = 2048


def frame_log_enabled() -> bool:
    """帧日志当前是否开启 (运行时读取, 便于测试与运维动态关闭).

    必须经 ``protocol.consumers`` 读: 那个模块是本包的公开门面, 测试用
    ``patch('protocol.consumers.PROTOCOL_FRAME_LOG_ENABLED', False)`` 关日志,
    直接读本模块的全局变量会绕过 patch。
    """
    from protocol import consumers as consumers_module

    return consumers_module.PROTOCOL_FRAME_LOG_ENABLED


def _normalize_frame_payload(message_type: str, frame: dict) -> dict:
    """收起/截断帧 payload 生成日志体 (纯函数, 便于单测).

    - 截图/大 payload 帧: 只记元信息不存 body (防表膨胀)
    - 普通帧: 过 JSON round-trip 保证可序列化 (帧内 UUID/datetime 等对象
      转 str, 否则 JSONField 写入报错), 超过 _FRAME_LOG_MAX_PAYLOAD_CHARS 截断
    """
    if message_type in _FRAME_LOG_SKIP_BODY_TYPES:
        return {"_skipped": True, "message_type": message_type}
    payload = dict(frame)
    rendered = json.dumps(payload, ensure_ascii=False, default=str)
    if len(rendered) > _FRAME_LOG_MAX_PAYLOAD_CHARS:
        return {"_truncated": True, "preview": rendered[:_FRAME_LOG_MAX_PAYLOAD_CHARS]}
    return json.loads(rendered)


def _create_frame_log(*, message_type: str, direction: str, trace_id: Any, payload: dict, agent_id: Any) -> None:
    """sync DB insert for 消息帧日志 (由 _log_frame 经 sync_to_async 调用).

    agent_id 是 WorkerSession.agent_id (UUID), 需先解析出 PK 再关联 FK —
    不能直接当作 agent_session_id (PK int) 使用 (否则 'Field id expected number').
    """
    try:
        from protocol.models import MessageFrameLog, WorkerSession

        session = None
        if agent_id:
            session = WorkerSession.objects.filter(agent_id=agent_id).order_by("-id").first()
        MessageFrameLog.objects.create(
            message_type=message_type,
            direction=direction,
            trace_id=trace_id,
            payload=payload,
            agent_session=session,
        )
    except Exception as exc:  # noqa: BLE001 - 帧日志不阻塞消息处理
        logger.warning("消息帧日志写入失败 (%s/%s): %s", message_type, direction, exc)


class FrameLogMixin:
    """消息帧日志能力（由 `WorkerConsumer` 混入）。"""

    async def _log_frame(self, message_type: str, direction: str, frame: dict) -> None:
        """写消息帧日志 (best-effort: 失败仅 debug, 不阻塞消息处理).

        spec 2026-08-29-logging-system-consolidation P1-1. 截图/大 payload 帧
        只记元信息; 普通帧 payload 截断到 _FRAME_LOG_MAX_PAYLOAD_CHARS.

        写入必须走 ``sync_to_async(thread_sensitive=False)``:
        - 裸同步 ORM 在 async 上下文抛 SynchronousOnlyOperation (实测 2026-08-29)
        - ``database_sync_to_async`` (thread_sensitive=True) 会与 heartbeat 等
          处理器的主线程同步 DB 访问在同一连接上并发 → TransactionManagementError
        - thread_sensitive=False 用独立线程/独立连接, 与主流程事务彻底隔离
        """
        await sync_to_async(_create_frame_log, thread_sensitive=False)(
            message_type=message_type[:50],
            direction=direction,
            trace_id=frame.get("trace_id") or None,
            payload=_normalize_frame_payload(message_type, frame),
            agent_id=self._agent_session_id or None,
        )
