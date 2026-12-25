"""任务执行链路：`task.dispatch` / `task.progress` / `task.cancel` / `task.result`
的处理，执行步骤落库、执行结果回写、失败事件发布与资源释放，以及派发确认
`event.ack` / `_record_dispatch_ack`。

不管什么：不实现任务状态机与超时（`tasks` app 负责），不决定调度策略
（`scheduler` 负责），也不处理设备侧指令（`consumers_devices`）。

"""

from __future__ import annotations

import logging
from typing import Any

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncWebsocketConsumer
from django.utils import timezone as django_timezone

from protocol.broadcast import async_broadcast_to_dashboard
from protocol.constants import FrontendEventType, MessageType
from protocol.quota import check_agent_quota
from protocol.serializers import build_error_frame, serialize_frame
from protocol.services import update_task_execution_result, upsert_execution_step

logger = logging.getLogger(__name__)


class TaskMixin(AsyncWebsocketConsumer):
    """Agent 上报的任务生命周期帧处理。

    执行结果回写与失败事件发布拆成 `database_sync_to_async` 的独立方法，
    保证 async 处理器里不出现同步 ORM 调用。
    """

    async def _handle_task_dispatch(self, frame):
        """处理任务分发消息（Server→Agent 下行）：校验资源配额后确认接收任务。

        Args:
            frame: 已校验的消息帧，payload 包含 execution_id / task_id / pipeline
        """
        payload = frame.get("payload", {})
        execution_id = payload.get("execution_id", "")

        if self._agent_session_id:
            session = await self._db_get_agent_session(self._agent_session_id)
            allowed, reason = check_agent_quota(session)
            if not allowed:
                logger.warning(
                    "任务分发被配额校验拒绝: agent_id=%s, execution_id=%s, reason=%s",
                    self.agent_id,
                    execution_id,
                    reason,
                )
                error_frame = build_error_frame(f"资源配额不足: {reason}", trace_id=frame["trace_id"])
                await self.send(text_data=error_frame)
                return

        logger.info(
            "任务分发: agent_id=%s, execution_id=%s, trace_id=%s",
            self.agent_id,
            execution_id,
            frame["trace_id"],
        )
        ack = serialize_frame(
            msg_type=MessageType.EVENT_ACK,
            payload={"ack_type": MessageType.TASK_DISPATCH, "execution_id": execution_id},
        )
        await self.send(text_data=ack)

    async def _handle_task_progress(self, frame):
        """处理任务进度消息（Agent→Server 上行）：记录步骤进度并推送到前端。

        P-010 Phase 2: when the payload carries step_index (pipeline mode),
        persist an ExecutionStep row so step-level failures become visible
        to the recovery engine via the post_save signal wired in Phase 3.
        Non-step progress frames (status=running without step_index) are
        treated as task-level heartbeats and skip ExecutionStep persistence.

        Args:
            frame: 已校验的消息帧，payload 包含 execution_id / step_index / status / message
        """
        payload = frame.get("payload", {})
        execution_id = payload.get("execution_id", "")
        status = payload.get("status", "")
        message = payload.get("message", "")
        step_index = payload.get("step_index")
        logger.info(
            "任务进度: agent_id=%s, execution_id=%s, step=%s, status=%s, trace_id=%s",
            self.agent_id,
            execution_id,
            step_index,
            status,
            frame["trace_id"],
        )

        # P-010 Phase 2: persist ExecutionStep when the agent sends a
        # step-level progress frame (pipeline mode). Step frames always
        # carry step_index + step_name; without step_index this is a
        # task-level heartbeat and we skip persistence.
        if step_index is not None:
            await self._persist_execution_step(payload)

        # Forward agent progress as a frontend execution_log event so the
        # ExecutionMonitorPanel log terminal shows real-time agent activity.
        # Include status/reason so the frontend can show a paused indicator
        # when the window background monitor pauses the pipeline.
        log_level = "OK" if status in ("running", "completed", "success") else "INFO"
        log_payload = {
            "execution_id": execution_id,
            "timestamp": django_timezone.now().isoformat(),
            "level": log_level,
            "source": "agent",
            "message": message or f"[task.progress] status={status}",
            "status": status,
        }
        reason = payload.get("reason", "")
        if reason:
            log_payload["reason"] = reason
        await async_broadcast_to_dashboard(
            FrontendEventType.EXECUTION_LOG,
            log_payload,
        )

    @database_sync_to_async
    def _persist_execution_step(self, payload: dict[str, Any]) -> None:
        """Persist or update an ExecutionStep row from a task.progress payload.

        Delegates to ``protocol.services.upsert_execution_step``
        (TD-259 #29: cross-app TaskExecution/ExecutionStep model imports
        isolated in service).

        P-010 Phase 2: mirrors the legacy ``agents/consumers.py`` pattern of
        ``ExecutionStep.objects.update_or_create(task_result, step_index)``
        so re-sends (retry) upsert instead of duplicating. Maps the new
        schema fields (step_name/error_msg/elapsed_time) to the model.

        Non-fatal: any DB error is logged and swallowed so a bad payload
        never crashes the WebSocket consumer.
        """
        upsert_execution_step(payload)

    async def _handle_task_cancel(self, frame):
        """处理任务取消消息（Server→Agent 下行或 Agent 确认取消）。

        Args:
            frame: 已校验的消息帧，payload 包含 execution_id / reason
        """
        payload = frame.get("payload", {})
        execution_id = payload.get("execution_id", "")
        logger.info(
            "任务取消: agent_id=%s, execution_id=%s, reason=%s, trace_id=%s",
            self.agent_id,
            execution_id,
            payload.get("reason", ""),
            frame["trace_id"],
        )
        ack = serialize_frame(
            msg_type=MessageType.EVENT_ACK,
            payload={"ack_type": MessageType.TASK_CANCEL, "execution_id": execution_id},
        )
        await self.send(text_data=ack)

    async def _handle_task_result(self, frame):
        """处理任务执行结果消息（Agent→Server 上行）：更新 TaskExecution 状态并发送 ACK。

        Args:
            frame: 已校验的消息帧，payload 包含 execution_id / success / data / elapsed_time / error_msg / error_code
        """
        payload = frame.get("payload", {})
        execution_id = payload.get("execution_id", "")
        success = bool(payload.get("success", False))
        elapsed_time = payload.get("elapsed_time", 0)
        error_msg = payload.get("error_msg", "")
        error_code = payload.get("error_code", "") or ""
        result_data = payload.get("data", {}) or {}
        # N190 (2026-07-26): agent 在 task.result payload 顶层携带
        # structured_log_path (agent 本地 <debug_dir>/structured/<exec_id>.jsonl)。
        # 写入 execution_snapshot.structured_log_path, 供 AI 工具
        # (_search_similar_errors_via_jsonl / get_structured_log) 和
        # pack_execution_logs 读取。
        structured_log_path = payload.get("structured_log_path", "") or ""
        # P0-2: worker 对"用户取消"回报 success=False + cancelled=True.
        # 取消不是故障 — 不打失败监控点, 前端日志记 WARN 而不是 ERROR,
        # 否则每次手动取消都会触发失败通知.
        cancelled = bool(payload.get("cancelled", False))

        logger.info(
            "任务结果: agent_id=%s, execution_id=%s, success=%s, cancelled=%s, elapsed=%ss, error_code=%s, trace_id=%s, structured_log=%s",
            self.agent_id,
            execution_id,
            success,
            cancelled,
            elapsed_time,
            error_code or "<none>",
            frame["trace_id"],
            structured_log_path or "<none>",
        )

        # Update TaskExecution record (N145 L1 fix: previously only ACK was sent,
        # leaving execution status stuck at "pending" forever).
        if execution_id:
            await self._db_update_execution_result(
                execution_id=execution_id,
                success=success,
                elapsed_time=elapsed_time,
                error_msg=error_msg,
                result_data=result_data,
                structured_log_path=structured_log_path,
                error_code=error_code,
            )
            # TD-421 (2026-08-29): 执行失败 → 通知链路打点. Agent 执行失败
            # (含 OCR/模板匹配/步骤超时等) 是目前 dev 环境最真实的监控事件源,
            # 通过 EventBus.persist 落 MonitorEvent, 供通知中心升级链路消费.
            # 只有失败才打点 (成功是常态, 避免 MonitorEvent 刷屏).
            if not success and not cancelled:
                await self._publish_task_failure_event(execution_id, error_msg, error_code, frame)
            # TD-267 fix: release ConcurrencyController slot + restore
            # Device.status to ONLINE. The wiring was lost in spec-29c
            # (commit 8f184734) when the legacy agents/consumers.py:WorkerConsumer
            # was deleted. Without these calls, slots leak (agent eventually
            # permanently "full") and Device.status stays BUSY forever.
            await self._release_resources_for_execution(execution_id, payload)

        # Forward the final result to the frontend execution log so users can see
        # why a task failed directly in the ExecutionMonitorPanel.
        log_level = "OK" if success else ("WARN" if cancelled else "ERROR")
        log_message = f"[task.result] execution={execution_id} success={success}"
        if cancelled:
            log_message += " cancelled=true"
        if error_msg:
            log_message += f" error={error_msg}"
        await async_broadcast_to_dashboard(
            FrontendEventType.EXECUTION_LOG,
            {
                "execution_id": execution_id,
                "timestamp": django_timezone.now().isoformat(),
                "level": log_level,
                "message": log_message,
                "trace_id": frame.get("trace_id", ""),
            },
        )

        ack = serialize_frame(
            msg_type=MessageType.EVENT_ACK,
            payload={
                "ack_type": MessageType.TASK_RESULT,
                "execution_id": execution_id,
            },
        )
        await self.send(text_data=ack)

    @database_sync_to_async
    def _db_update_execution_result(
        self, *, execution_id, success, elapsed_time, error_msg, result_data, structured_log_path="", error_code=""
    ):
        """Sync ORM update wrapped for async consumer (N145 L1 fix).

        Delegates to ``protocol.services.update_task_execution_result``
        (TD-259 #29: cross-app TaskExecution model import isolated in
        service; chain advancement ``transaction.on_commit`` also moved
        into the service so the consumer no longer touches
        ``tasks.models`` or ``pipeline.tasks`` directly).

        Args:
            execution_id: TaskExecution pk (string or int from agent payload)
            success: bool — agent's success flag
            elapsed_time: float seconds (or None / non-numeric)
            error_msg: str — failure reason (empty on success)
            result_data: dict — pipeline result on success
            structured_log_path: str — agent-local JSONL path
                (N190: written to execution_snapshot.structured_log_path)
            error_code: str — task-level error code from agent (N192 fix)
        """
        update_task_execution_result(
            execution_id=execution_id,
            success=success,
            elapsed_time=elapsed_time,
            error_msg=error_msg,
            result_data=result_data,
            structured_log_path=structured_log_path,
            error_code=error_code,
        )

    @database_sync_to_async
    def _publish_task_failure_event(self, execution_id, error_msg, error_code, frame):
        """TD-421: 广播+持久化执行失败监控事件 (Agent 执行失败 → 通知链路).

        Agent 执行失败 (OCR/模板匹配/超时/异常) 是监控告警链路的真实输入源.
        通过 ``memories/events.Events`` 的 ``MonitoringEvent.error`` 构造事件,
        走 EventBus 广播到 Dashboard + 持久化 ``monitors.MonitorEvent``.
        升级任务 (P-024 escalate) 定时扫描这些事件生成通知.

        N190: 该函数是 ``database_sync_to_async``, 内部做同步 ORM 合理.

        Args:
            execution_id: TaskExecution pk
            error_msg: 失败原因 (可能是空字符串)
            error_code: 任务级错误码 (agent payload, 可能为空)
            frame: 原始消息帧 (用于 trace_id)
        """
        from monitors.bus import EventBus
        from monitors.events import MonitoringEvent

        error_text = error_msg or (error_code or "unknown")
        error_text = error_text[:200]
        try:
            event = MonitoringEvent.error(
                source="agent",
                category="task_execution",
                message=f"执行失败: {error_text}",
                execution_id=execution_id,
                error_code=error_code or "",
                agent_id=self.agent_id,
            )
            event.trace_id = frame.get("trace_id", "") or ""
            # EventBus.broadcast 内部以 event.trace_id 注入 trace_id;
            # 不能再通过 kwargs 传 trace_id (会与关键字冲突).
            EventBus.broadcast(event, persist=True)
        except Exception as exc:  # pragma: no cover - 打点失败不应阻断结果处理
            logger.warning("执行失败打点 MonitorEvent 失败 (非致命): %s", exc)

    @database_sync_to_async
    def _release_resources_for_execution(self, execution_id, payload):
        """Release ConcurrencyController slot + restore Device.status (TD-267 fix).

        Wraps the two helpers in ``tasks.services`` that were previously
        called by the legacy ``agents/consumers.py:WorkerConsumer`` but lost
        in spec-29c. Sync ORM work is wrapped for async consumer (mirrors
        ``_db_update_execution_result`` pattern).

        Safe to call when no slot was acquired (release is silent on
        unknown pairs) or when execution has no device (restore no-ops).

        Args:
            execution_id: TaskExecution pk (string or int from agent payload).
            payload: agent message payload dict; passed through to
                ``_restore_device_status_by_msg`` which extracts
                ``execution_id`` itself.
        """
        from tasks.services import (
            _release_concurrency_slot,
            _restore_device_status_by_msg,
        )

        _release_concurrency_slot(self.agent_id, execution_id)
        _restore_device_status_by_msg(payload)

    async def _handle_event_ack(self, frame):
        """Handle event.ack frames from the agent (S1 dispatch acknowledgment).

        S1 (2026-08-16): previously an intentional no-op — the agent never
        sent event.ack upstream. Now the agent acknowledges task.dispatch
        receipt immediately upon handling the assign frame, so the backend
        can distinguish "dispatch frame delivered + accepted" from "frame
        silently dropped" (group_send has no queue/ack, so a healthy agent
        whose dispatch frame was lost would leave the execution RUNNING
        forever).

        Supported ack_types:
        - ``task.dispatch``: agent received the task.assign/task.dispatch
          frame. Persist ``dispatch_ack_at`` into execution_snapshot; the
          ``check_dispatch_acks`` beat task uses it to stop re-dispatching.
        - other ack_types (heartbeat/progress/result acks from legacy
          flows): debug-level logging only, unchanged behavior.

        Args:
            frame: validated message frame; payload carries
                ``{"ack_type": "...", "execution_id": "..."}``
        """
        payload = frame.get("payload", {})
        ack_type = payload.get("ack_type", "")
        if ack_type == "task.dispatch":
            await self._record_dispatch_ack(
                execution_id=payload.get("execution_id", ""),
            )
            return
        logger.debug(
            "事件确认 (legacy ack_type=%s, no-op): trace_id=%s",
            ack_type,
            frame.get("trace_id", ""),
        )

    @database_sync_to_async
    def _record_dispatch_ack(self, *, execution_id):
        """Persist dispatch_ack_at into TaskExecution.execution_snapshot (S1).

        Called when the agent acknowledges receipt of a task.dispatch frame.
        The ``check_dispatch_acks`` beat task scans RUNNING executions with
        dispatch_sent_at set but dispatch_ack_at missing — once this lands,
        the execution is excluded from re-dispatch / fail sweeps.

        Non-fatal: unknown execution_id / already-terminal states are
        logged and swallowed.
        """
        if not execution_id:
            return
        from tasks.models import TaskExecution

        try:
            execution = TaskExecution.objects.get(pk=execution_id)
        except (TaskExecution.DoesNotExist, ValueError, TypeError):
            logger.warning(
                "event.ack(task.dispatch): execution_id=%s 不存在或无效, 忽略",
                execution_id,
            )
            return
        snap = dict(execution.execution_snapshot or {})
        snap["dispatch_ack_at"] = django_timezone.now().isoformat()
        execution.execution_snapshot = snap
        execution.save(update_fields=["execution_snapshot"])
        logger.info(
            "Dispatch ACK recorded: execution_id=%s, attempts=%s",
            execution_id,
            snap.get("dispatch_attempts"),
        )
