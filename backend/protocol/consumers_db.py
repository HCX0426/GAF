"""连接相关的数据库适配层：active_channel 抢占与校验、心跳写库、会话资源统计、
agent 行创建/更新、设备注册与离线标记。全部是 `database_sync_to_async`
包装的薄适配，业务规则留在 `protocol.services`。

不管什么：不写业务规则（跨 app 模型导入统一走 `protocol.services`，
见 TD-259），不做错误恢复与重试策略。

"""

from __future__ import annotations

import logging

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncWebsocketConsumer
from django.utils import timezone as django_timezone

from protocol.models import WorkerSession
from protocol.services import (
    register_agent_device,
    set_agent_offline,
    update_agent_heartbeat,
    update_or_create_agent_with_session,
)

logger = logging.getLogger(__name__)


class DbMixin(AsyncWebsocketConsumer):
    """Consumer 用到的数据库适配方法。

    每个方法都是一行委托到 `protocol.services` 的同步函数，保持 async 处理器
    里不出现同步 ORM。
    """

    @database_sync_to_async
    def _db_claim_active_channel(self) -> bool:
        """spec P4: 原子接管 agent 所有权 (active_channel = 自身 channel).

        新连接无条件接管 — 它总是比旧连接新. 被覆盖的旧连接其后续心跳/离线
        写入均因 active_channel 不匹配而失效 (见 update_agent_heartbeat /
        set_agent_offline 的 channel 守卫).

        若 Agent 记录尚不存在 (首次连接 / 测试用 MagicMock scope), 返回 True
        放行 — 记录由后续 register/心跳路径创建并接管.
        """
        from workers.models import Worker

        exists = Worker.objects.filter(agent_id=self.agent_id).exists()
        if exists:
            Worker.objects.filter(agent_id=self.agent_id).update(
                active_channel=self.channel_name,
                status=Worker.Status.ONLINE,
                last_heartbeat=django_timezone.now(),
            )
        # 记录不存在 → 只是没得接管, 放行 (测试/首次连接, 后续 register 会 create)
        return True

    @database_sync_to_async
    def _db_am_i_active_owner(self) -> bool:
        """spec P4: 查询 DB 确认自己仍是 agent 的现任 active_channel."""
        from workers.models import Worker

        return Worker.objects.filter(
            agent_id=self.agent_id,
            active_channel=self.channel_name,
        ).exists()

    @database_sync_to_async
    def _db_update_heartbeat(self, agent_id, payload):
        """更新 Agent 心跳时间和资源统计。

        Delegates to ``protocol.services.update_agent_heartbeat``
        (TD-259 #29: cross-app Agent model import isolated in service).
        spec P4: 传入当前 channel, 僵尸连接的心跳 UPDATE 被 active_channel 校验挡住.

        Args:
            agent_id: Agent 唯一标识
            payload: 心跳消息负载，包含 resource_stats / status 等
        """
        update_agent_heartbeat(agent_id, payload, channel=self.channel_name)

    @database_sync_to_async
    def _db_update_agent_session_resource(self, session_id, stats):
        """更新 WorkerSession 的资源使用字段（cpu_usage / memory_usage / screenshot_fps）。

        Args:
            session_id: WorkerSession 的 UUID 字符串
            stats: 资源统计数据，包含 cpu / memory / fps 键
        """
        cpu = stats.get("cpu")
        memory = stats.get("memory")
        fps = stats.get("fps")

        update_fields = {
            "last_heartbeat": django_timezone.now(),
        }
        if cpu is not None and cpu >= 0:
            update_fields["cpu_usage"] = cpu
        if memory is not None and memory >= 0:
            update_fields["memory_usage"] = memory
        if fps is not None and fps >= 0:
            update_fields["screenshot_fps"] = fps

        try:
            WorkerSession.objects.filter(agent_id=session_id).update(**update_fields)
        except Exception as exc:
            logger.warning("更新 WorkerSession 资源字段失败: session_id=%s, err=%s", session_id, exc)

    @database_sync_to_async
    def _db_get_agent_session(self, session_id):
        """从数据库获取 WorkerSession 实例。

        Args:
            session_id: WorkerSession 的 UUID 字符串

        Returns:
            WorkerSession 实例，若不存在返回 None
        """
        try:
            return WorkerSession.objects.filter(agent_id=session_id).first()
        except Exception as exc:
            logger.warning("获取 WorkerSession 失败: session_id=%s, err=%s", session_id, exc)
            return None

    @database_sync_to_async
    def _db_create_or_update_agent(self, payload):
        """在数据库中创建或更新 Agent 与 WorkerSession 记录，含能力声明与资源配额。

        Delegates to ``protocol.services.update_or_create_agent_with_session``
        (TD-259 #29: cross-app Agent model import isolated in service;
        WorkerSession is a local protocol model imported inline inside
        the service for cohesion).

        Args:
            payload: 注册消息负载，包含 agent_id / capabilities / resource_quota 等

        Returns:
            str: WorkerSession 的 UUID 字符串
        """
        return update_or_create_agent_with_session(self.agent_id, payload)

    @database_sync_to_async
    def _db_register_device(self, device_data):
        """根据 Agent 上报的设备信息创建或更新 Device 记录。

        Delegates to ``protocol.services.register_agent_device``
        (TD-259 #29: cross-app Agent/Device model imports isolated in
        service; ``agents.game_binding.bind_game_profile_by_title`` also
        moved into the service so the consumer no longer imports it).

        优先级: adb_serial > window_handle > name 前缀匹配。
        避免同一设备被重复创建。

        Args:
            device_data: 设备信息字典，包含 name/device_type/adb_serial/window_handle 等

        Returns:
            dict: {id, created, updated}
        """
        return register_agent_device(self.agent_id, device_data)

    @database_sync_to_async
    def _db_set_agent_offline(self, agent_id):
        """将指定 Agent 标记为离线。

        Delegates to ``protocol.services.set_agent_offline``
        (TD-259 #29: cross-app Agent model import isolated in service).
        spec P4: 仅当前连接 (channel) 是 agent 现任 owner 时才生效 —
        僵尸连接的离线写入被 service 内 active_channel 校验拦截.

        Args:
            agent_id: Agent 唯一标识
        """
        set_agent_offline(agent_id, channel=self.channel_name)
