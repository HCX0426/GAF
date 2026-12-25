"""Process-local Channels layer safe across Django threads and event loops.

Channels' stock ``InMemoryChannelLayer`` stores asyncio queues in plain dicts.
GAF serves ASGI consumers on Daphne's event loop while synchronous DRF views,
signals and logging handlers broadcast from worker threads. Sharing the stock
layer across those loops is not thread-safe, so all layer state lives on one
private event-loop thread and callers marshal operations onto it.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Awaitable, Callable
from typing import Any, TypeVar

from channels.layers import BaseChannelLayer, InMemoryChannelLayer

_T = TypeVar("_T")


class ThreadSafeInMemoryChannelLayer(BaseChannelLayer):
    extensions = ["groups", "flush"]

    def __init__(
        self,
        expiry: float = 60,
        group_expiry: float = 86400,
        capacity: int = 100,
        channel_capacity: dict | None = None,
    ) -> None:
        super().__init__(
            expiry=expiry,
            capacity=capacity,
            channel_capacity=channel_capacity,
        )
        self.group_expiry = group_expiry
        self._inner = InMemoryChannelLayer(
            expiry=expiry,
            group_expiry=group_expiry,
            capacity=capacity,
            channel_capacity=channel_capacity,
        )
        self._loop: asyncio.AbstractEventLoop | None = None
        self._loop_lock = threading.Lock()

    def _ensure_loop(self) -> asyncio.AbstractEventLoop:
        with self._loop_lock:
            if self._loop is not None:
                return self._loop

            ready = threading.Event()

            def run() -> None:
                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)
                self._loop = loop
                ready.set()
                loop.run_forever()

            threading.Thread(
                target=run,
                name="gaf-channel-layer",
                daemon=True,
            ).start()
            if not ready.wait(timeout=5):
                raise RuntimeError("channel layer event loop failed to start")
            return self._loop

    async def _run(self, operation: Callable[[], Awaitable[_T]]) -> _T:
        loop = self._ensure_loop()
        future = asyncio.run_coroutine_threadsafe(operation(), loop)
        return await asyncio.wrap_future(future)

    def group_send_sync(
        self,
        group: str,
        message: dict[str, Any],
        timeout: float = 5.0,
    ) -> None:
        """Send from any sync context, including a thread running an event loop."""
        try:
            running_loop = asyncio.get_running_loop()
        except RuntimeError:
            running_loop = None
        if running_loop is self._loop:
            raise RuntimeError("cannot call group_send_sync from the layer loop")

        loop = self._ensure_loop()
        future = asyncio.run_coroutine_threadsafe(
            self._inner.group_send(group, message),
            loop,
        )
        try:
            future.result(timeout=timeout)
        except TimeoutError:
            future.cancel()
            raise TimeoutError(f"group_send timed out after {timeout}s") from None

    async def send(self, channel: str, message: dict[str, Any]) -> None:
        await self._run(lambda: self._inner.send(channel, message))

    async def receive(self, channel: str) -> dict[str, Any]:
        return await self._run(lambda: self._inner.receive(channel))

    async def new_channel(self, prefix: str = "specific.") -> str:
        return await self._run(lambda: self._inner.new_channel(prefix))

    async def group_add(self, group: str, channel: str) -> None:
        await self._run(lambda: self._inner.group_add(group, channel))

    async def group_discard(self, group: str, channel: str) -> None:
        await self._run(lambda: self._inner.group_discard(group, channel))

    async def group_send(self, group: str, message: dict[str, Any]) -> None:
        await self._run(lambda: self._inner.group_send(group, message))

    async def flush(self) -> None:
        await self._run(self._inner.flush)

    async def close(self) -> None:
        # The configured layer is a process-lifetime singleton; its daemon loop
        # exits with the interpreter.
        return None


def send_group_sync(
    channel_layer: Any,
    group: str,
    message: dict[str, Any],
    timeout: float = 5.0,
) -> None:
    """Bridge a sync caller to a channel layer without relying on its loop."""
    sender = getattr(type(channel_layer), "group_send_sync", None)
    if callable(sender):
        sender(channel_layer, group, message, timeout=timeout)
        return

    from asgiref.sync import async_to_sync

    async_to_sync(channel_layer.group_send)(group, message)
