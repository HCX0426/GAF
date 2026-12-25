"""设备上行帧：`screenshot.frame` / `screenshot.control` / `device.action` /
`device.sync` 的处理，agent 设备标识到 DB `Device.id` 的映射（含进程内缓存），
以及前端 DB 设备 id 到 agent 设备字符串的反向映射 `_map_db_device_ids_to_agent`。

不管什么：不做设备控制决策与截图编码（`workers` / `device_bridge`），
也不处理设备指令的执行结果回执（`consumers_recovery`）。

缓存 `_AGENT_DEVICE_ID_CACHE` 由 `agents.signals` 在 Device 保存/删除时
经 `clear_agent_device_id_cache()` 整体失效。

"""

from __future__ import annotations

import logging

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncWebsocketConsumer
from django.utils import timezone as django_timezone

from protocol.broadcast import async_broadcast_to_dashboard
from protocol.constants import FrontendEventType
from protocol.services import lookup_device_id_by_agent, map_db_device_ids_to_agent_strings

logger = logging.getLogger(__name__)


# TD-259 #22: process-local cache for _map_agent_device_id (called per
# screenshot frame at ~30 FPS). Keyed by (agent_id, agent_device_id,
# device_name, device_type, window_handle). Invalidated wholesale on any
# Device post_save / post_delete (see agents/signals.py). Read-mostly dict;
# the check-then-set race is benign (worst case = duplicate DB lookup with
# identical result).
_AGENT_DEVICE_ID_CACHE: dict[tuple, int | None] = {}


def clear_agent_device_id_cache() -> None:
    """Clear the agent_device_id -> Device.id mapping cache.

    Invoked by ``agents.signals`` on Device post_save / post_delete so that
    stale mappings do not persist after device configuration changes.
    """
    _AGENT_DEVICE_ID_CACHE.clear()


class DeviceMixin(AsyncWebsocketConsumer):
    """Agent 侧设备上行帧与设备标识映射。

    截图帧按 ~30 FPS 到达，映射结果缓存在进程内字典，避免每帧查库。
    """

    async def _handle_screenshot_frame(self, frame):
        """Handle screenshot frame from Agent and broadcast to dashboard group.

        Args:
            frame: Validated message frame with device_id, image_base64, width, height, captured_at
        """
        payload = frame.get("payload", {})
        agent_device_id = payload.get("device_id")
        # Map the agent-side device identifier to the backend Device primary key
        # so the frontend can match frames against its numeric device ids.
        db_device_id = await self._map_agent_device_id(
            agent_device_id=agent_device_id,
            device_name=payload.get("device_name", ""),
            device_type=payload.get("device_type", ""),
            window_handle=payload.get("window_handle", ""),
        )
        logger.info(
            "Screenshot frame: agent_id=%s, agent_device_id=%s, db_device_id=%s, trace_id=%s, img_size=%d",
            self.agent_id,
            agent_device_id,
            db_device_id,
            frame.get("trace_id", ""),
            len(str(payload.get("image_base64", ""))),
        )

        try:
            await async_broadcast_to_dashboard(
                FrontendEventType.SCREENSHOT_FRAME,
                {
                    # Prefer the backend Device.id when available; fall back to
                    # the raw agent identifier so the frame is still useful.
                    "device_id": db_device_id if db_device_id is not None else agent_device_id,
                    "agent_device_id": agent_device_id,
                    "image_base64": payload.get("image_base64", ""),
                    "width": payload.get("width", 0),
                    "height": payload.get("height", 0),
                    "captured_at": payload.get("captured_at", ""),
                },
            )
        except Exception as exc:
            logger.exception("group_send screenshot_frame failed: %s", exc)

    async def _handle_screenshot_control(self, frame):
        """处理 agent 上行的截图流控制消息（罕见 — 主要用于 agent 自检）。

        Agent 通常只发送 ``screenshot.frame``，不会主动发送 control 消息。
        本 handler 仅记录日志便于调试，不实装业务逻辑。

        Args:
            frame: 已校验的消息帧
        """
        payload = frame.get("payload", {})
        logger.info(
            "截图控制上行: trace_id=%s action=%s device_ids=%s",
            frame["trace_id"],
            payload.get("action", ""),
            payload.get("device_ids"),
        )

    async def _handle_device_action(self, frame):
        """Handle device.action frames (protocol reserved, no agent sender yet).

        TD-134 (2026-07-18): The agent (worker/src/) has no send_message call
        for 'device.action' — the protocol reserves this msg_type for future
        device remote-control commands, but no agent-side sender is wired.
        Handler kept to avoid KeyError in handler_map dispatch and to log
        unexpected frames if a future agent version starts sending them.

        Args:
            frame: validated message frame
        """
        logger.info("设备动作 (protocol reserved, no agent sender): trace_id=%s", frame["trace_id"])

    async def _handle_device_sync(self, frame):
        """处理 Agent 上报的本地设备同步消息。

        Agent 在连接建立后通过 ``connection.py:_sync_devices`` 发送
        ``device.sync`` 帧，payload 为 ``{'devices': [...], 'count': N}``，
        其中每个 device 包含 device_id / name / device_type / status /
        adb_serial / emulator。本方法逐个 upsert 到 Device 表并广播到
        前端 Dashboard，使 Agent 自动发现的设备无需手动注册即可在
        设备列表中可见。

        Args:
            frame: 已校验的消息帧，payload 包含 devices 列表
        """
        payload = frame.get("payload", {})
        devices = payload.get("devices", [])
        if not devices:
            logger.debug("device.sync: 无设备需要同步 (agent_id=%s)", self.agent_id)
            return

        synced = 0
        for dev_data in devices[:50]:  # Match agent's 50-device cap
            try:
                result = await self._db_register_device(dev_data)
                if result.get("created") or result.get("updated"):
                    await async_broadcast_to_dashboard(
                        FrontendEventType.DEVICE_STATUS,
                        {
                            "action": "device_updated",
                            "device": {
                                "id": result.get("id"),
                                "name": dev_data.get("name", ""),
                                "device_type": dev_data.get("device_type", ""),
                                "status": dev_data.get("status", "online"),
                                "agent_id": self.agent_id,
                            },
                            "agent_id": self.agent_id,
                            "timestamp": django_timezone.now().isoformat(),
                        },
                    )
                    synced += 1
            except Exception:
                logger.exception(
                    "device.sync: 同步设备失败 device_id=%s, agent_id=%s",
                    dev_data.get("device_id", ""),
                    self.agent_id,
                )

        logger.info(
            "device.sync: 同步完成 agent_id=%s, 共 %d/%d 台设备已 upsert, trace_id=%s",
            self.agent_id,
            synced,
            len(devices),
            frame["trace_id"],
        )

    async def _map_agent_device_id(self, *, agent_device_id, device_name, device_type, window_handle):
        """Map an agent-side device identifier to the backend Device.id (cached).

        Wraps :meth:`_lookup_agent_device_id_uncached` with a process-local
        in-memory cache (``_AGENT_DEVICE_ID_CACHE``) keyed by the full
        ``(agent_id, agent_device_id, device_name, device_type, window_handle)``
        tuple. The cache is invalidated wholesale on any Device save/delete via
        ``agents.signals._invalidate_agent_device_id_cache``.

        Cache hits return without touching the DB, which is the hot path at
        ~30 FPS screenshot frame rate (TD-259 #22).
        """
        if not self.agent_id:
            return None

        cache_key = (
            self.agent_id,
            agent_device_id,
            device_name,
            device_type,
            window_handle,
        )
        if cache_key in _AGENT_DEVICE_ID_CACHE:
            return _AGENT_DEVICE_ID_CACHE[cache_key]

        result = await self._lookup_agent_device_id_uncached(
            agent_device_id=agent_device_id,
            device_name=device_name,
            device_type=device_type,
            window_handle=window_handle,
        )
        _AGENT_DEVICE_ID_CACHE[cache_key] = result
        return result

    @database_sync_to_async
    def _lookup_agent_device_id_uncached(self, *, agent_device_id, device_name, device_type, window_handle):
        """DB-backed implementation of agent_device_id -> Device.id mapping.

        Delegates to ``protocol.services.lookup_device_id_by_agent``
        (TD-259 #29: cross-app Agent/Device model imports isolated in
        service).

        Performs up to 7 lookup strategies (exact id, window_handle, hwnd
        prefix, device_name, window_title prefix, ADB serial, type-only). See
        :meth:`_map_agent_device_id` for the cached public entry point.

        Agent device ids are opaque strings such as ``windows-0``,
        ``windows-hwnd-0x12345``, ``windows-title-BrownDust II``, or an ADB
        serial like ``127.0.0.1:5555``. The frontend uses the backend's numeric
        Device.id, so we resolve the mapping here before broadcasting the frame.

        Args:
            agent_device_id: The agent's internal device id.
            device_name: Human-readable device name reported by the agent.
            device_type: Agent-reported device type (e.g. ``windows``).
            window_handle: Agent-reported window handle (hex string).

        Returns:
            The backend Device.id (int) or None if no match is found.
        """
        return lookup_device_id_by_agent(
            agent_id=self.agent_id,
            agent_device_id=agent_device_id,
            device_name=device_name,
            device_type=device_type,
            window_handle=window_handle,
        )

    async def _map_db_device_ids_to_agent(self, db_device_ids: list) -> list[str] | None:
        """Translate DB Device.id values to agent-side device_id strings.

        Delegates to ``protocol.services.map_db_device_ids_to_agent_strings``
        (TD-259 #29: cross-app Agent/Device model imports isolated in
        service). The original implementation made two separate
        ``database_sync_to_async`` round-trips (Agent lookup, then Device
        filter); the service folds both into a single sync block wrapped
        by one ``database_sync_to_async`` call below.

        Args:
            db_device_ids: List of DB Device.id (int or str) from the frontend.

        Returns:
            List of agent device_id strings, or None if the agent is unknown.
            Unknown DB ids are silently skipped (the agent will simply not
            filter on those devices).
        """
        if not self.agent_id:
            return None
        return await database_sync_to_async(map_db_device_ids_to_agent_strings)(
            self.agent_id,
            db_device_ids,
        )
