"""指令结果与自愈：`device.action_result` 回执处理、`_handle_command_result` 的
失败分支、`_recovery_level_for_command` 分级判据，以及恢复日志落库
`_db_upsert_recovery_log`。

不管什么：不执行恢复动作本身（只记录与广播），不处理任务执行结果
（`consumers_tasks`）。

`_recovery_level_for_command` 是纯静态判据，测试直接以类属性调用。

"""

from __future__ import annotations

import logging

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncWebsocketConsumer
from django.utils import timezone as django_timezone

from protocol.broadcast import async_broadcast_to_dashboard
from protocol.constants import FrontendEventType

logger = logging.getLogger(__name__)


class RecoveryMixin(AsyncWebsocketConsumer):
    """设备指令回执处理与自愈分级。

    分级只依赖指令名字符串，不查库、不看连接状态，便于单测。
    """

    @staticmethod
    def _recovery_level_for_command(command: str) -> str:
        """Map a device command to its recovery level (P-048).

        'app' level commands: restart_app, relogin, notify_only
        'device' level commands: restart_emulator, reconnect_adb, switch_backup (default)
        """
        app_level_commands = {"restart_app", "relogin", "notify_only"}
        return "app" if command in app_level_commands else "device"

    async def _handle_device_action_result(self, frame):
        """处理设备动作执行结果消息。

        Agent 通过此消息上报设备发现/截图/输入等操作结果。
        设备发现结果会被写入数据库并广播到前端 Dashboard。
        P-048: 新增 command 分支 — 处理设备命令执行结果, 写入 RecoveryLog。

        Args:
            frame: 已校验的消息帧
        """
        payload = frame.get("payload", {})
        action = payload.get("action", "")
        command = payload.get("command", "")
        logger.info(
            "设备动作结果: agent_id=%s, action=%s, command=%s, trace_id=%s",
            self.agent_id,
            action,
            command,
            frame["trace_id"],
        )

        # P-048: command 分支 — 处理设备命令执行结果
        if command:
            await self._handle_command_result(payload, frame["trace_id"])
            return

        if action == "device_discovered":
            device_data = payload.get("device", {})
            if device_data:
                result = await self._db_register_device(device_data)
                if result.get("created") or result.get("updated"):
                    await async_broadcast_to_dashboard(
                        FrontendEventType.DEVICE_STATUS,
                        {
                            "action": "device_updated",
                            "device": {
                                "id": result.get("id"),
                                "name": device_data.get("name", ""),
                                "device_type": device_data.get("device_type", ""),
                                "status": device_data.get("status", "online"),
                                "agent_id": self.agent_id,
                            },
                            "agent_id": self.agent_id,
                            "timestamp": django_timezone.now().isoformat(),
                        },
                    )
                    logger.info(
                        "设备 %s (created=%s, updated=%s)，已广播到前端",
                        device_data.get("name"),
                        result.get("created"),
                        result.get("updated"),
                    )

    async def _handle_command_result(self, payload: dict, trace_id: str) -> None:
        """Handle device command result: create/update RecoveryLog and broadcast.

        P-048: when payload carries a ``command`` field, the agent is reporting
        the result of a recovery action (e.g. restart_app / restart_emulator).
        We write to RecoveryLog so the recovery engine can track outcomes.

        Args:
            payload: The message payload (contains command, target_id, success,
                output, recovery_log_id, execution_id).
            trace_id: The trace id from the original frame for logging.
        """
        command = payload.get("command", "")
        target_id = payload.get("target_id")
        success = bool(payload.get("success", False))
        output = payload.get("output", {}) or {}
        recovery_log_id = payload.get("recovery_log_id")
        execution_id = payload.get("execution_id", "")
        recovery_level = self._recovery_level_for_command(command)

        logger.info(
            "命令结果处理: agent_id=%s, command=%s, target_id=%s, success=%s, recovery_log_id=%s, trace_id=%s",
            self.agent_id,
            command,
            target_id,
            success,
            recovery_log_id,
            trace_id,
        )

        await self._db_upsert_recovery_log(
            recovery_log_id=recovery_log_id,
            recovery_level=recovery_level,
            command=command,
            success=success,
            output=output,
            target_id=target_id,
            execution_id=execution_id,
        )

        # Broadcast to dashboard for real-time visibility (N192-B6).
        await async_broadcast_to_dashboard(
            FrontendEventType.EXECUTION_LOG,
            {
                "command": command,
                "target_id": target_id,
                "success": success,
                "recovery_level": recovery_level,
                "output": output,
                "execution_id": execution_id,
                "agent_id": self.agent_id,
                "timestamp": django_timezone.now().isoformat(),
            },
        )

    @database_sync_to_async
    def _db_upsert_recovery_log(
        self, *, recovery_log_id, recovery_level, command, success, output, target_id, execution_id
    ):
        """Create or update a RecoveryLog entry for a device command result.

        P-048: if recovery_log_id is provided, update the existing log
        (e.g. the log was created when the command was dispatched). Otherwise
        create a new log entry.
        """
        from scheduler.models import RecoveryLog

        details = {
            "target_id": target_id,
            "command": command,
            "output": output,
        }
        if execution_id:
            details["execution_id"] = execution_id

        if recovery_log_id:
            try:
                log = RecoveryLog.objects.get(id=recovery_log_id)
                log.success = success
                log.action_taken = f"{command} (已确认)"
                log.details = details
                log.save(update_fields=["success", "action_taken", "details", "updated_at"])
                logger.info(
                    "RecoveryLog 已更新: id=%s, command=%s, success=%s",
                    recovery_log_id,
                    command,
                    success,
                )
            except RecoveryLog.DoesNotExist:
                logger.warning(
                    "RecoveryLog 不存在: id=%s, 回退到新建",
                    recovery_log_id,
                )
                RecoveryLog.objects.create(
                    recovery_level=recovery_level,
                    trigger_event=f"device command result: {command}",
                    action_taken=f"{command} (已确认)",
                    success=success,
                    details=details,
                )
        else:
            RecoveryLog.objects.create(
                recovery_level=recovery_level,
                trigger_event=f"device command result: {command}",
                action_taken=f"{command} (已确认)",
                success=success,
                details=details,
            )
            logger.info(
                "RecoveryLog 已创建: command=%s, level=%s, success=%s",
                command,
                recovery_level,
                success,
            )
