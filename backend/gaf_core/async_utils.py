"""Bounded async-call helpers for the sync side of the backend (TD-396).

channels_redis can wedge on a half-open TCP connection: ``group_send``
awaits forever and the coroutine may ignore ``asyncio.wait_for``
cancellation (the underlying socket read never reaches an await point
that accepts CancelledError). From a sync context (request thread,
logging handler, dispatch_task) that hang stalls the whole thread.

Rather than relying on cooperative cancellation, we park the stuck
coroutine on a shared worker thread and give the *caller* a hard
wall-clock deadline via ``concurrent.futures.Future.result(timeout=)``.
On timeout the worker thread is abandoned (it can never finish) — the
calling thread returns and the service keeps responding. Callers must
back off after a timeout so abandoned threads stay bounded (~1 every
60-300s at most, per call site).
"""

import concurrent.futures
import queue
import threading

from asgiref.sync import async_to_sync

_logger = None


def __getattr__(name: str):
    """Lazy logger import to avoid a circular import at module load."""
    if name == "logger":
        global _logger
        if _logger is None:
            import logging
            _logger = logging.getLogger(__name__)
        return _logger
    raise AttributeError(name)


# Shared daemon workers. max_workers=2 so a wedged broadcast doesn't block a
# concurrent dispatch; calls queue up but each caller still enforces its own
# timeout (queued time counts toward it).
#
# Why a hand-rolled pool instead of ThreadPoolExecutor: ``concurrent.futures``
# registers ``_python_exit`` with ``threading``, which joins every worker with
# no timeout. An abandoned (wedged) worker therefore keeps the interpreter
# alive at exit for as long as the socket hangs -- measured at ~2s per exit on
# this machine. Daemon threads are skipped by that join, so the process exits
# immediately and the OS reclaims the thread.
_WORKERS = 2
_queue: "queue.SimpleQueue[tuple[concurrent.futures.Future, object]]" = queue.SimpleQueue()


def _worker_loop() -> None:
    while True:
        future, coro_factory = _queue.get()
        if not future.set_running_or_notify_cancel():
            continue
        try:
            future.set_result(async_to_sync(coro_factory)())
        except BaseException as exc:  # noqa: BLE001 - must reach the caller
            future.set_exception(exc)


for _index in range(_WORKERS):
    threading.Thread(
        target=_worker_loop,
        name=f"gaf-async-bounded_{_index}",
        daemon=True,
    ).start()


def _submit(coro_factory) -> concurrent.futures.Future:
    future: concurrent.futures.Future = concurrent.futures.Future()
    _queue.put((future, coro_factory))
    return future


def call_async_with_timeout(coro_factory, timeout: float = 3.0):
    """Run ``coro_factory()`` (a zero-arg coroutine factory) on a worker
    thread and wait up to ``timeout`` seconds for it.

    Returns the coroutine's result. Raises ``TimeoutError`` if the call
    exceeds ``timeout`` — the worker thread is left to hang on its own,
    never blocking the caller. Other exceptions propagate as-is.
    """
    future = _submit(coro_factory)
    try:
        return future.result(timeout=timeout)
    except concurrent.futures.TimeoutError:
        raise TimeoutError(
            f"async call exceeded {timeout}s (worker abandoned)"
        ) from None
