"""In-process periodic scheduler — replaces Celery Beat for single-machine runs.

Background
----------
Until 2026-12-22 the project scheduled periodic work with APScheduler. That was
removed in favour of Celery Beat, but the default ``GAF_CELERY_MODE`` is
``eager``: no Worker and no Beat process are started, so **none** of the
sixteen entries in ``config/celery.py:beat_schedule`` ever fired. Heartbeat
sweeps, stuck-chain cleanup, dispatch-ack recovery, unattended-session ticks
and the nightly backup were all dead in the default single-machine setup.

Deployment target changed: one installation per machine, no containers, no
public network, at most a handful of devices. A Celery Worker + Beat pair per
machine is pure overhead there. This module runs the same ``beat_schedule``
inside the Django process instead.

Design
------
* The schedule table is read from ``config.celery.app.conf.beat_schedule`` — one
  source of truth, so adding a periodic task still means editing one dict.
* ``celery.schedules`` computes the next fire time; no new dependency.
* The thread runs jobs on a private single-thread pool, so a slow job delays
  only other jobs (like Celery's ``worker_concurrency=1``) and never blocks the
  caller.
* ``celery``-mode deployments keep using real Beat; this module is a no-op when
  ``CELERY_TASK_ALWAYS_EAGER`` is false.

Startup gating
--------------
``ready()`` runs for ``makemigrations``, ``migrate``, ``test``, shell one-offs
and every management command. Starting background work there would corrupt
those runs, so the thread only starts when ``_should_start()`` says so:

* disabled by default (``GAF_INPROC_SCHEDULER``);
* off under pytest / test settings / Django's test runner;
* off for the autoreload parent process;
* off unless we are the server entry point (ASGI/WSGI) or the daemon, which
  sets ``GAF_SERVE_PROCESS=1``.
"""

from __future__ import annotations

import logging
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

logger = logging.getLogger(__name__)

_TICK_SECONDS = 1.0
_THREAD_NAME = "gaf-inproc-scheduler"

_thread: threading.Thread | None = None
_stop: threading.Event | None = None
_lock = threading.Lock()


# ---------------------------------------------------------------------------
# gating
# ---------------------------------------------------------------------------


def _is_test_context() -> bool:
    if os.environ.get("GAF_TESTING") == "1":
        return True
    if "pytest" in sys.modules:
        return True
    argv = " ".join(sys.argv)
    return "test" in sys.argv or "pytest" in argv


def _is_reload_parent() -> bool:
    """True in the autoreload watcher process (which must not run jobs)."""
    if os.environ.get("RUN_MAIN") != "true" and "runserver" in sys.argv:
        return True
    return False


def _is_server_process() -> bool:
    """True only for the long-lived serving process."""
    if os.environ.get("GAF_SERVE_PROCESS") == "1":
        return True
    entry = os.path.basename(sys.argv[0]).lower() if sys.argv else ""
    if entry.startswith("daphne") or entry.startswith("uvicorn"):
        return True
    return "daphne" in sys.argv


def _should_start() -> bool:
    if os.environ.get("GAF_INPROC_SCHEDULER", "0") != "1":
        return False
    try:
        from django.conf import settings

        if not getattr(settings, "CELERY_TASK_ALWAYS_EAGER", False):
            return False
    except Exception:  # settings not configured — never start
        return False
    if _is_management_command():
        return False
    if _is_test_context() or _is_reload_parent() or not _is_server_process():
        return False
    return True


#: Subcommands that must never spawn background work.
_NON_SERVING_COMMANDS = frozenset(
    {
        "makemigrations",
        "migrate",
        "collectstatic",
        "shell",
        "shell_plus",
        "dbshell",
        "createsuperuser",
        "showmigrations",
        "sqlmigrate",
        "loaddata",
        "dumpdata",
        "test",
        "check",
        "spectacular",
        "flush",
        "changepassword",
    }
)


def _is_management_command() -> bool:
    """True when ``sys.argv`` is a manage.py subcommand that is not serving."""
    if len(sys.argv) < 2:
        return False
    if "manage.py" not in " ".join(sys.argv[:2]):
        return False
    return sys.argv[1] in _NON_SERVING_COMMANDS


# ---------------------------------------------------------------------------
# schedule table
# ---------------------------------------------------------------------------


def _resolve_task(dotted: str) -> Callable[..., Any]:
    """Return the callable for a task name.

    Prefer the Celery task registry: task names are registered by
    ``@shared_task(name=...)`` and need not match a module attribute. A name
    like ``tasks.services.sweep_timeouts`` lives in ``monitor_service`` and is
    not re-exported from the package ``__init__``, so attribute import fails
    where the registry succeeds.

    Beat normally runs ``autodiscover_tasks()`` + ``conf.imports`` first, which
    is what registers those names. In-process startup happens inside
    ``AppConfig.ready()`` — before Celery's finalize — so the registry can be
    empty. Import the declared modules here to force registration, then retry
    the lookup; attribute import stays as the last resort.
    """
    from config.celery import app as celery_app

    registered = celery_app.tasks.get(dotted)
    if registered is not None:
        return registered

    for module_name in celery_app.conf.imports or ():
        try:
            __import__(module_name)
        except ImportError:
            logger.debug("conf.imports module %s not importable", module_name)
    registered = celery_app.tasks.get(dotted)
    if registered is not None:
        return registered

    module_name, _, attr = dotted.rpartition(".")
    if not module_name:
        raise ImportError(f"task name needs a module: {dotted!r}")
    module = __import__(module_name, fromlist=[attr])
    return getattr(module, attr)


def _load_entries() -> list[dict[str, Any]]:
    """Flatten ``beat_schedule`` into a list of runnable entries.

    Each entry gets a ``next_due`` epoch computed from the schedule object, so
    the loop below stays a simple sleep-until-due.
    """
    from config.celery import app as celery_app

    schedule_table = celery_app.conf.beat_schedule or {}
    now = time.time()
    entries: list[dict[str, Any]] = []
    for name, spec in schedule_table.items():
        schedule = spec.get("schedule")
        task_name = spec.get("task")
        if schedule is None or not task_name:
            logger.warning("beat_schedule entry %r is incomplete, skipped", name)
            continue
        try:
            func = _resolve_task(task_name)
        except (ImportError, AttributeError) as exc:
            logger.warning("beat_schedule entry %r cannot import %s: %s", name, task_name, exc)
            continue
        entries.append(
            {
                "name": name,
                "func": func,
                "schedule": schedule,
                "kwargs": spec.get("kwargs") or {},
                "expires": (spec.get("options") or {}).get("expires"),
                "next_due": now + _initial_delay(schedule),
            }
        )
    return entries


def _initial_delay(schedule: Any) -> float:
    """Seconds until the first run.

    Interval schedules start one period out (Celery Beat semantics: a 5s task
    first fires 5s after startup, not immediately). Cron schedules ask the
    schedule object for the real next time.

    ``beat_schedule`` uses bare numbers for interval tasks (``'schedule': 5.0``)
    and schedule objects only for crontabs, so numbers are the common case.
    """
    if isinstance(schedule, (int, float)):
        return float(schedule)
    if hasattr(schedule, "remaining_delta"):
        now = datetime.now(timezone.utc)
        try:
            return max((_next_cron_fire(schedule, now) - now).total_seconds(), 1.0)
        except Exception:
            return 60.0
    return 60.0


def _next_cron_fire(schedule: Any, dt: datetime) -> datetime:
    """Absolute next fire time of a crontab after ``dt``.

    ``schedule.remaining_estimate(dt)`` reads as "time left until the next slot
    after dt", but Celery measures it against the **real wall clock**
    (``remaining(..., now=datetime.now())``). Handing it a historical ``dt``
    therefore returns a huge negative number instead of an offset from ``dt``.
    ``remaining_delta(dt)`` returns the forward jump itself together with
    ``dt`` rebased into the crontab's own timezone; adding the jump to that
    rebased base is what keeps ``Asia/Shanghai`` crontabs at their local hour
    instead of drifting to the same hour in UTC.
    """
    cur = dt
    for _ in range(3):
        base, delta, _ = schedule.remaining_delta(cur)
        nxt = base + delta
        if nxt > cur:
            return nxt.astimezone(timezone.utc)
        cur = base.replace(second=0, microsecond=0) + timedelta(minutes=1)
    return cur


def _advance(schedule: Any, now: float) -> float:
    """Epoch of the next fire time after ``now``."""
    if isinstance(schedule, (int, float)):
        return now + float(schedule)
    if hasattr(schedule, "remaining_delta"):
        try:
            cur = datetime.fromtimestamp(now, timezone.utc)
            return max(_next_cron_fire(schedule, cur).timestamp(), now + 1.0)
        except Exception:
            return now + 60.0
    return now + 60.0


# ---------------------------------------------------------------------------
# runner
# ---------------------------------------------------------------------------


def _run_once(pool: ThreadPoolExecutor, entry: dict[str, Any]) -> None:
    """Submit one job, logging (never raising) so the loop survives."""

    def _job() -> None:
        started = time.perf_counter()
        try:
            entry["func"](**entry["kwargs"])
        except Exception:
            logger.exception("in-process task %r failed", entry["name"])
        else:
            elapsed = time.perf_counter() - started
            logger.debug("in-process task %r finished in %.2fs", entry["name"], elapsed)

    try:
        pool.submit(_job)
    except RuntimeError:
        logger.warning("in-process task %r dropped: pool already shut down", entry["name"])


def _loop(stop: threading.Event, entries: list[dict[str, Any]]) -> None:
    pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="gaf-task")
    logger.info("in-process scheduler started with %d entries", len(entries))
    try:
        while not stop.is_set():
            now = time.time()
            for entry in entries:
                if entry["next_due"] <= now:
                    _run_once(pool, entry)
                    entry["next_due"] = _advance(entry["schedule"], now)
            stop.wait(_TICK_SECONDS)
    finally:
        pool.shutdown(wait=False)
        logger.info("in-process scheduler stopped")


def start() -> bool:
    """Start the scheduler thread once. Returns True when it was started."""
    global _thread, _stop
    if not _should_start():
        return False
    with _lock:
        if _thread is not None and _thread.is_alive():
            return False
        try:
            entries = _load_entries()
        except Exception:
            logger.exception("in-process scheduler could not load beat_schedule")
            return False
        if not entries:
            logger.warning("in-process scheduler found no runnable entries")
            return False
        _stop = threading.Event()
        _thread = threading.Thread(
            target=_loop,
            args=(_stop, entries),
            name=_THREAD_NAME,
            daemon=True,
        )
        _thread.start()
        return True


def stop() -> None:
    """Stop the scheduler thread (tests / shutdown hooks)."""
    global _thread, _stop
    with _lock:
        thread, _thread = _thread, None
        event, _stop = _stop, None
    if event is not None:
        event.set()
    if thread is not None and thread.is_alive():
        thread.join(timeout=2.0)
