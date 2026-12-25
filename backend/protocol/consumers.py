"""WebSocket Consumer：Agent 连接路由，消息帧解析与分发。

本模块现在是**薄壳**：只做再导出与组合，实现按职责拆在同目录的子模块里。
外部 `from protocol.consumers import X` 的用法保持不变。

子模块（详见 `README.md`「子模块」）：

- `consumers_lifecycle`  —— 连接生命周期、帧分发入口、兜底处理器
- `consumers_frames`     —— 消息帧日志（开关、payload 归一化、写入）
- `consumers_compression` —— 压缩协商与发送侧压缩
- `consumers_session`    —— agent 注册 / 心跳 / 在线状态
- `consumers_tasks`      —— 任务执行帧与结果回写
- `consumers_devices`    —— 设备上行帧与设备标识映射
- `consumers_recovery`   —— 指令回执与自愈分级
- `consumers_alerts`     —— 事件告警落库
- `consumers_llm`        —— LLM RPC 转发
- `consumers_group_events` —— 后端 → Agent 的 group_send 下行事件
- `consumers_db`         —— consumer 用到的数据库适配
- `consumers_dashboard`  —— 前端 Dashboard 消费者
- `consumers_logs`       —— 日志中心实时日志流消费者
"""

from __future__ import annotations

import sys

from channels.generic.websocket import AsyncWebsocketConsumer

from protocol.consumers_alerts import AlertMixin
from protocol.consumers_compression import CompressionMixin
from protocol.consumers_dashboard import FrontendConsumer
from protocol.consumers_db import DbMixin
from protocol.consumers_devices import _AGENT_DEVICE_ID_CACHE, DeviceMixin, clear_agent_device_id_cache
from protocol.consumers_frames import (
    PROTOCOL_FRAME_LOG_ENABLED,
    FrameLogMixin,
    _create_frame_log,
    _normalize_frame_payload,
)
from protocol.consumers_group_events import GroupEventMixin
from protocol.consumers_lifecycle import LifecycleMixin
from protocol.consumers_llm import LlmMixin
from protocol.consumers_logs import LogStreamConsumer
from protocol.consumers_recovery import RecoveryMixin
from protocol.consumers_session import (
    HEARTBEAT_CHECK_INTERVAL,
    HEARTBEAT_OFFLINE_SECONDS,
    HEARTBEAT_WARNING_SECONDS,
    SessionMixin,
)
from protocol.consumers_tasks import TaskMixin

_SUB_MODULES = (
    "protocol.consumers_frames",
    "protocol.consumers_compression",
    "protocol.consumers_lifecycle",
    "protocol.consumers_session",
    "protocol.consumers_tasks",
    "protocol.consumers_devices",
    "protocol.consumers_recovery",
    "protocol.consumers_alerts",
    "protocol.consumers_llm",
    "protocol.consumers_group_events",
    "protocol.consumers_db",
    "protocol.consumers_dashboard",
    "protocol.consumers_logs",
)


def __getattr__(name: str):
    """把子模块里的名字转发到本模块命名空间。

    拆分前本模块是单文件，`serialize_frame`、`MessageType`、`logger` 这类被间接 import
    的名字天然是本模块属性；拆分后它们散在各子模块里。这里按需转发，保证
    `from protocol.consumers import X` 的可见面与拆分前一致，同时不在 import 期把名字
    抄进本模块（那会重新引入导入顺序造成的命名遮蔽）。

    只在正常查找失败时触发，所以子模块内部互相引用不会走到这里，无循环导入风险。
    """
    for module_name in _SUB_MODULES:
        module = sys.modules.get(module_name)
        if module is not None and hasattr(module, name):
            return getattr(module, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    """把转发来的名字并入 `dir()`，与 `__getattr__` 保持一致。"""
    names = set(globals())
    for module_name in _SUB_MODULES:
        module = sys.modules.get(module_name)
        if module is not None:
            names.update(dir(module))
    return sorted(names)


__all__ = [
    "HEARTBEAT_CHECK_INTERVAL",
    "HEARTBEAT_OFFLINE_SECONDS",
    "HEARTBEAT_WARNING_SECONDS",
    "PROTOCOL_FRAME_LOG_ENABLED",
    "FrontendConsumer",
    "LogStreamConsumer",
    "WorkerConsumer",
    "_AGENT_DEVICE_ID_CACHE",
    "_create_frame_log",
    "_normalize_frame_payload",
    "clear_agent_device_id_cache",
]


class WorkerConsumer(
    FrameLogMixin,
    CompressionMixin,
    LifecycleMixin,
    SessionMixin,
    TaskMixin,
    DeviceMixin,
    RecoveryMixin,
    AlertMixin,
    LlmMixin,
    GroupEventMixin,
    DbMixin,
    AsyncWebsocketConsumer,
):
    """Worker WebSocket 连接消费者（异步），解析消息帧并按类型分发到对应处理器。

    术语 (OQ-10, 2026-08-29): 本消费者服务 **Worker**（执行节点/进程，原
    "Agent"）；"Agent" 保留给 AI 智能体（`backend/gaf_ai`）。帧携带的
    `agent_id` 为 wire 字段（Worker 注册标识）。

    连接生命周期：
      connect → 接收消息帧 → 类型路由 → stub handler (echo/log) → disconnect
    """
