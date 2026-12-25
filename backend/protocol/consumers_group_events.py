"""Channel-layer 下行入口：后端经 `group_send` 推给 agent 连接的处理器
（`task.assign` / `task.cancel` / `screenshot.stream_control` /
`pipeline.execute` / `device.command` / `monitor.rule_update`）。

不管什么：不生成业务数据、不写库，只把事件转成 wire 帧后 `send` 出去；
前端侧事件转发在 `consumers_dashboard`。

方法名即 Channels 的事件类型（点号换成下划线），改名会静默断掉路由。

"""

from __future__ import annotations

import logging
from typing import Any

from channels.generic.websocket import AsyncWebsocketConsumer

from protocol.constants import MessageType
from protocol.serializers import serialize_frame

logger = logging.getLogger(__name__)


class GroupEventMixin(AsyncWebsocketConsumer):
    """后端 → Agent 的 group_send 下行事件。

    每个方法都只做「事件 payload → 帧 → send」，没有状态。
    """

    async def task_assign(self, event):
        """接收 Celery/Channel 分发的任务指派，转发给 Agent WebSocket 客户端"""
        data = event.get("payload", {})
        logger.info(
            "向 Agent 分发任务: agent_id=%s, execution_id=%s, has_device_info=%s",
            self.agent_id,
            data.get("execution_id", ""),
            bool(data.get("device_info")),
        )
        frame = serialize_frame(
            msg_type=MessageType.TASK_DISPATCH,
            payload={
                "execution_id": data.get("execution_id", ""),
                "task_id": data.get("task_id", ""),
                "task_name": data.get("task_name", ""),
                "execution_mode": data.get("execution_mode", "manual"),
                "task_definition": data.get("task_definition", {}),
                "params": data.get("params", {}),
                "timeout": data.get("timeout", 300),
                "retry_policy": data.get("retry_policy", {}),
                "preflight_checks": data.get("preflight_checks", []),
                "recovery_config": data.get("recovery_config", {}),
                # Forward device metadata so the agent can resolve and connect
                # the correct target device before executing the task. Mirrors
                # pipeline_execute behavior (without this the agent falls back
                # to a disconnected discovered device).
                "device_info": data.get("device_info"),
                # N194 fix (2026-07-28): 透传归一化 debug 目录 + 游戏账号 +
                # 资源包 + retry-from-step 参数. 原实现只挑选了部分字段,
                # 导致 agent 收到 debug_dir='' 兜底用 ./debug, structured.jsonl
                # 和 screenshots 写到 worker/debug/ 而非归一化目录; 同时
                # game_account_id / resource_pack 丢失, agent 无法绑定资源.
                "debug_dir": data.get("debug_dir", ""),
                "debug_mode": data.get("debug_mode", False),
                "game_account_id": data.get("game_account_id"),
                "game_account_name": data.get("game_account_name"),
                "resource_pack": data.get("resource_pack"),
                "start_step_index": data.get("start_step_index", 0),
                "previous_results": data.get("previous_results"),
            },
        )
        await self.send(text_data=frame)

    async def task_cancel(self, event):
        """接收 Celery/Channel 分发的任务取消指令，转发给 Agent WebSocket 客户端"""
        data = event.get("payload", {})
        logger.info(
            "向 Agent 发送取消指令: agent_id=%s, execution_id=%s",
            self.agent_id,
            data.get("execution_id", ""),
        )
        frame = serialize_frame(
            msg_type=MessageType.TASK_CANCEL,
            payload={
                "execution_id": data.get("execution_id", ""),
                "reason": data.get("reason", "用户取消"),
            },
        )
        await self.send(text_data=frame)

    async def screenshot_stream_control(self, event):
        """Receive frontend screenshot stream control and forward to the Agent.

        The frontend sends `request_screenshot_stream` / `stop_screenshot_stream`
        messages; FrontendConsumer relays them as group events. This method
        re-serializes them into agent protocol frames so the agent can start or
        stop the periodic screenshot capture thread.

        Per-device control (P-004 R37-P2 + TD-014): ``device_ids`` optional
        field lets the frontend request frames for a subset of devices only.
        The frontend sends DB numeric Device.id values; we translate them to
        agent-side device_id strings here so the agent can match its internal
        device registry. None or empty list = all devices (backward compatible).
        """
        data = event.get("payload", {})
        action = data.get("action", "")
        agent_id = data.get("agent_id", self.agent_id)
        device_ids = data.get("device_ids")  # None or [] = all devices

        # TD-014: translate DB Device.id to agent-side device_id strings.
        # The agent constructs device_ids as:
        #   Windows + window_handle → "windows-hwnd-{hwnd}"
        #   Windows + no handle     → "windows-title-{name}"
        #   Emulator                → str(device.id) or adb_serial
        agent_device_ids = None
        if device_ids:
            agent_device_ids = await self._map_db_device_ids_to_agent(device_ids)

        logger.info(
            "[BACKEND->AGENT] 转发截图流控制: agent_id=%s, action=%s, db_device_ids=%s, agent_device_ids=%s",
            agent_id,
            action,
            device_ids,
            agent_device_ids,
        )
        payload: dict[str, Any] = {"action": action, "agent_id": agent_id}
        if agent_device_ids is not None:
            payload["device_ids"] = agent_device_ids
        elif device_ids is not None:
            # Fallback: pass original DB ids if mapping returned None
            payload["device_ids"] = list(device_ids)
        frame = serialize_frame(
            msg_type=MessageType.SCREENSHOT_CONTROL,
            payload=payload,
        )
        await self.send(text_data=frame)

    async def pipeline_execute(self, event):
        """接收 PipelineViewSet.execute 下发的 Pipeline 执行指令，转发给 Agent。

        Channels 把 group_send 的 ``{'type': 'pipeline.execute'}`` 路由到本方法
        （点号 → 下划线）。若本方法缺失，消息会被 Channels 静默丢弃，Agent 永远
        收不到 Pipeline 执行指令，TaskExecution 会一直停留在 pending。

        Args:
            event: group_send 事件，payload/data 字段携带 task_data
                （execution_id / task_id / task_name / pipeline_id / graph_data /
                 device_id / device_info）

        Note:
            ``device_info`` MUST be forwarded to the agent. The agent's
            ``handle_pipeline_execute`` uses it to resolve the target device
            (by window_title / name / hwnd for Windows, by adb_serial for
            emulators) and set it active before running the pipeline. Without
            device_info the agent falls back to whatever device happens to be
            active in DeviceManager — which was a disconnected LDPlayer ADB
            device when the user targeted the BrownDust II window. Dropping
            the key here silently defeated the backend's device_info fix.
        """
        data = event.get("payload", {})
        logger.info(
            "向 Agent 分发 Pipeline: agent_id=%s, execution_id=%s, pipeline_id=%s, device_id=%s, has_device_info=%s",
            self.agent_id,
            data.get("execution_id", ""),
            data.get("pipeline_id", ""),
            data.get("device_id"),
            bool(data.get("device_info")),
        )
        frame = serialize_frame(
            msg_type=MessageType.PIPELINE_EXECUTE,
            payload={
                "execution_id": data.get("execution_id", ""),
                "task_id": data.get("task_id", ""),
                "task_name": data.get("task_name", ""),
                "pipeline_id": data.get("pipeline_id", ""),
                "graph_data": data.get("graph_data", {}),
                "device_id": data.get("device_id"),
                "device_info": data.get("device_info"),
                "debug_mode": data.get("debug_mode", False),
                "debug_dir": data.get("debug_dir", ""),
                "wait_when_background": data.get("wait_when_background", {}),
            },
        )
        await self.send(text_data=frame)

    async def device_command(self, event):
        """接收恢复引擎 device.command 下发的命令，转发给 Agent。

        Channels 把 group_send 的 ``{'type': 'device.command'}`` 路由到
        本方法（点号 → 下划线）。若本方法缺失，消息会被 Channels 静默
        丢弃 — 恢复动作（restart_app / relogin / restart_emulator 等）
        报告 success 但 Agent 永远收不到命令（S2 评估发现的死代码路径，
        与 ``pipeline_execute`` 相同的失败模式）。

        Args:
            event: group_send 事件，payload 携带 command / target_id /
                config（由 scheduler/recovery_engine._action_device_command
                构造）。
        """
        payload = event.get("payload", {})
        command = payload.get("command", "")
        logger.info(
            "向 Agent 下发设备恢复命令: agent_id=%s, command=%s, target_id=%s",
            self.agent_id,
            command,
            payload.get("target_id"),
        )
        frame = serialize_frame(
            msg_type=MessageType.DEVICE_COMMAND,
            payload=payload,
        )
        await self.send(text_data=frame)

    async def monitor_rule_update(self, event):
        """Forward monitor rule hot-update to the connected Agent.

        Channels routes ``group_send({'type': 'monitor.rule.update'})`` to
        this method (dot → underscore). If this method is missing the message
        is silently dropped — same failure mode as ``pipeline_execute``
        documented above. The agent's ``handle_monitor_rule_update`` receives
        the frame and calls ``MonitorManager.update_rules(rules)`` to swap
        the active rule set without restarting the agent process.

        Args:
            event: group_send event; ``payload``/``data`` carries ``rules``
                (list of serialized MonitorRule dicts) and optional
                ``agent_id`` for logging.
        """
        data = event.get("payload", {})
        rules = data.get("rules", [])
        logger.info(
            "向 Agent 推送监控规则热更新: agent_id=%s, rules=%d",
            self.agent_id,
            len(rules),
        )
        frame = serialize_frame(
            msg_type=MessageType.MONITOR_RULE_UPDATE,
            payload={"rules": rules},
        )
        await self.send(text_data=frame)
