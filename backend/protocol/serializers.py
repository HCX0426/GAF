"""消息帧序列化/反序列化工具：帧构造与 Schema 校验。

DRF 校验器本体拆在 ``protocol.drf_serializers`` —— 本模块在 ASGI 启动路径上
（``config.asgi`` → ``protocol.routing`` → ``protocol.consumers``），DRF 的
``serializers`` 一导入要 250ms 上下，没必要为了几条 ``json.dumps`` 付这笔钱。
这里的 ``serialize_frame`` / ``build_error_frame`` 是纯标准库实现；只有
``deserialize_frame`` / ``validate_payload`` 真的需要 Schema 校验时才把 DRF
那半边 import 进来。

``from protocol.serializers import WorkerRegisterPayloadSerializer`` 这类老写法
仍然可用（PEP 562 惰性属性转发到 ``protocol.drf_serializers``）。
"""

import json
import logging
import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from protocol.constants import MessageType

if TYPE_CHECKING:  # pragma: no cover - 只给类型检查器
    from protocol.drf_serializers import MessageFrameLogSerializer as MessageFrameLogSerializer
    from protocol.drf_serializers import MessageFrameSerializer as MessageFrameSerializer
    from protocol.drf_serializers import TaskCancelPayloadSerializer as TaskCancelPayloadSerializer
    from protocol.drf_serializers import TaskDispatchPayloadSerializer as TaskDispatchPayloadSerializer
    from protocol.drf_serializers import TaskProgressPayloadSerializer as TaskProgressPayloadSerializer
    from protocol.drf_serializers import TaskResultPayloadSerializer as TaskResultPayloadSerializer
    from protocol.drf_serializers import WorkerHeartbeatPayloadSerializer as WorkerHeartbeatPayloadSerializer
    from protocol.drf_serializers import WorkerRegisterPayloadSerializer as WorkerRegisterPayloadSerializer
    from protocol.drf_serializers import WorkerSessionListSerializer as WorkerSessionListSerializer
    from protocol.drf_serializers import WorkerSessionSerializer as WorkerSessionSerializer

logger = logging.getLogger(__name__)

# 惰性转发名单：这些名字只在第一次 ``from protocol.serializers import X`` 或
# ``protocol.serializers.X`` 时才真正从 drf_serializers 取。
_DRF_EXPORTS = frozenset(
    {
        "MessageFrameLogSerializer",
        "MessageFrameSerializer",
        "TaskCancelPayloadSerializer",
        "TaskDispatchPayloadSerializer",
        "TaskProgressPayloadSerializer",
        "TaskResultPayloadSerializer",
        "WorkerHeartbeatPayloadSerializer",
        "WorkerRegisterPayloadSerializer",
        "WorkerSessionListSerializer",
        "WorkerSessionSerializer",
    }
)

__all__ = (
    "build_error_frame",
    "deserialize_frame",
    "serialize_frame",
    "validate_payload",
    *_DRF_EXPORTS,
)


def __getattr__(name: str):
    if name in _DRF_EXPORTS:
        from protocol import drf_serializers

        return getattr(drf_serializers, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted(__all__)


def serialize_frame(msg_type, payload=None, trace_id=None, seq=1):
    """将消息内容序列化为标准 JSON 消息帧字符串。

    B3-1 (spec 2026-07-30-debug-directory-restructure) 断点②修复:
    ``trace_id=None`` 时优先从 ``current_trace_id`` ContextVar 取
    (HTTP 请求经由 ``TracingMiddleware`` 注入), ContextVar 也未设置时
    才回退到 ``uuid.uuid4()``. 这样 15 个调用点零改动即可让所有 WS 帧
    自动携带当前请求的 trace_id, 实现 HTTP → WS trace 全链路贯穿.

    优先级 (高 → 低):
    1. 显式传入的 ``trace_id`` 参数 (调用方明确指定时覆盖一切)
    2. ``current_trace_id`` ContextVar (HTTP 请求 scope 内)
    3. ``uuid.uuid4()`` 兜底 (CLI / 测试 / 无请求上下文)
    """
    # TD-426: 旧帧名（agent.*）先归一到规范名 worker.*，再校验。
    # 不归一的话，服务端还在用旧常量回 ack 的场景会被这里直接拒掉。
    msg_type = MessageType.legacy_aliases().get(msg_type, msg_type)
    if msg_type not in MessageType.all_types():
        raise ValueError(f"无效的消息类型: {msg_type}")
    # B3-1: 优先用显式参数, 其次 ContextVar, 最后 uuid 兜底.
    if trace_id is None:
        # Lazy import to avoid circular dependency at module load time
        # (tracing.context has no dependency on protocol, but importing
        # at module level would couple the two packages tighter than
        # necessary — F段 will归一化 the trace_id resolution into a
        # shared helper).
        from gaf_core.tracing.context import current_trace_id
        trace_id = current_trace_id.get()
    frame = {
        "trace_id": str(trace_id or uuid.uuid4()),
        "type": msg_type,
        "seq": seq,
        "timestamp": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "payload": payload or {},
    }
    return json.dumps(frame, ensure_ascii=False)


def deserialize_frame(raw_data):
    """将 JSON 字符串或 dict 反序列化为消息帧，执行 Schema + DRF 双重校验。"""
    if isinstance(raw_data, str):
        try:
            data = json.loads(raw_data)
        except json.JSONDecodeError:
            logger.warning("消息帧 JSON 解析失败")
            raise
    elif isinstance(raw_data, dict):
        data = raw_data
    else:
        raise ValueError(f"不支持的数据类型: {type(raw_data)}")

    from protocol.drf_serializers import MessageFrameSerializer

    serializer = MessageFrameSerializer(data=data)
    serializer.is_valid(raise_exception=True)
    return serializer.validated_data


def build_error_frame(message, trace_id=None):
    """构建标准错误响应帧。"""
    return serialize_frame(
        msg_type=MessageType.WORKER_STATUS,
        payload={"status": "error", "message": message},
        trace_id=trace_id,
    )


def validate_payload(msg_type, payload):
    """根据消息类型校验负载，返回校验通过的数据。"""
    from protocol.drf_serializers import PAYLOAD_SERIALIZERS

    serializer_cls = PAYLOAD_SERIALIZERS.get(msg_type)
    if serializer_cls is None:
        return payload
    serializer = serializer_cls(data=payload)
    serializer.is_valid(raise_exception=True)
    return serializer.validated_data
