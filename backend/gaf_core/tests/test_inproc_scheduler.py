"""Tests for the in-process periodic scheduler (single-machine Beat replacement).

The scheduler decides on its own whether to start, so the gating rules get as
much coverage as the loop itself: starting it in the wrong process is the one
failure mode that would corrupt migrations and test runs.
"""

from __future__ import annotations

import sys
import threading
import time
from datetime import datetime, timezone
from unittest.mock import patch

import pytest
from celery.schedules import crontab

from gaf_core import inproc_scheduler


@pytest.fixture
def serving_context(monkeypatch):
    """Pretend to be the long-lived ASGI process, not a test/CLI run.

    ``_is_test_context`` short-circuits on ``pytest`` being imported, so it is
    stubbed out rather than fought with: the gating rules under test here are
    the env/argv/settings ones.
    """
    monkeypatch.setenv("GAF_INPROC_SCHEDULER", "1")
    monkeypatch.setenv("GAF_SERVE_PROCESS", "1")
    monkeypatch.delenv("GAF_TESTING", raising=False)
    monkeypatch.setattr(inproc_scheduler, "_is_test_context", lambda: False)
    monkeypatch.setattr(sys, "argv", ["daphne", "config.asgi:application"])


class TestShouldStart:
    """Gating rules — a wrong ``True`` here runs jobs inside migrations."""

    def test_disabled_by_default(self, monkeypatch):
        monkeypatch.delenv("GAF_INPROC_SCHEDULER", raising=False)
        assert inproc_scheduler._should_start() is False

    def test_off_in_test_context(self, monkeypatch):
        monkeypatch.setenv("GAF_INPROC_SCHEDULER", "1")
        monkeypatch.setenv("GAF_SERVE_PROCESS", "1")
        monkeypatch.setenv("GAF_TESTING", "1")
        assert inproc_scheduler._should_start() is False

    def test_off_for_management_commands(self, monkeypatch, serving_context):
        monkeypatch.setattr(sys, "argv", ["manage.py", "migrate"])
        assert inproc_scheduler._should_start() is False

    def test_off_for_autoreload_parent(self, monkeypatch, serving_context):
        monkeypatch.delenv("RUN_MAIN", raising=False)
        monkeypatch.setattr(sys, "argv", ["manage.py", "runserver"])
        assert inproc_scheduler._should_start() is False

    def test_off_when_not_serving(self, monkeypatch, serving_context):
        monkeypatch.delenv("GAF_SERVE_PROCESS", raising=False)
        monkeypatch.setattr(sys, "argv", ["python", "-c", "pass"])
        assert inproc_scheduler._should_start() is False

    def test_off_in_celery_mode(self, monkeypatch, serving_context):
        """Celery deployments keep using real Beat."""
        from django.conf import settings

        monkeypatch.setattr(settings, "CELERY_TASK_ALWAYS_EAGER", False)
        assert inproc_scheduler._should_start() is False

    def test_on_for_serving_process(self, serving_context):
        assert inproc_scheduler._should_start() is True


class TestScheduleMath:
    """``beat_schedule`` mixes bare numbers with crontabs; both must work."""

    def test_interval_is_seconds(self):
        assert inproc_scheduler._initial_delay(5.0) == 5.0
        assert inproc_scheduler._initial_delay(60) == 60.0

    def test_advance_interval_from_now(self):
        assert inproc_scheduler._advance(30.0, 1000.0) == 1030.0

    def test_cron_first_delay_is_positive_and_bounded(self):
        schedule = crontab(hour=3, minute=30)
        delay = inproc_scheduler._initial_delay(schedule)
        assert 0 < delay <= 24 * 3600

    def test_cron_advance_lands_on_the_cron_time(self):
        """``_advance`` must return a time that matches the crontab's own zone.

        ``crontab()`` inherits ``CELERY_TIMEZONE`` (Asia/Shanghai here), so the
        assertion converts the result into that zone rather than assuming UTC —
        a UTC assumption would silently accept an eight-hour drift.
        """
        schedule = crontab(hour=3, minute=30)
        now = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc).timestamp()
        nxt = inproc_scheduler._advance(schedule, now)
        in_tz = datetime.fromtimestamp(nxt, timezone.utc).astimezone(schedule.tz)
        assert (in_tz.hour, in_tz.minute) == (3, 30)
        assert nxt > now
        assert inproc_scheduler._advance(schedule, nxt - 1) == nxt

    def test_cron_advance_respects_schedule_timezone(self):
        """A non-UTC crontab fires at its local hour, not at the same hour in UTC."""
        schedule = crontab(hour=3, minute=30)
        offset = datetime.now(schedule.tz).utcoffset()
        if offset is None or offset.total_seconds() == 0:
            pytest.skip("crontab resolves to UTC; nothing to distinguish")
        now = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc).timestamp()
        nxt = datetime.fromtimestamp(inproc_scheduler._advance(schedule, now), timezone.utc)
        local = nxt.astimezone(schedule.tz)
        assert (local.hour, local.minute) == (3, 30)
        assert nxt.hour != local.hour

    def test_cron_advance_is_always_in_the_future(self):
        """A zero/negative estimate would spin the loop."""
        schedule = crontab(minute="*")
        now = time.time()
        assert inproc_scheduler._advance(schedule, now) > now


class TestLoadEntries:
    """Every ``beat_schedule`` entry must resolve to a callable."""

    def test_all_beat_entries_resolve(self):
        entries = inproc_scheduler._load_entries()
        from config.celery import app as celery_app

        expected = set(celery_app.conf.beat_schedule)
        assert {e["name"] for e in entries} == expected
        assert all(callable(e["func"]) for e in entries)

    def test_expires_option_is_carried(self):
        entries = {e["name"]: e for e in inproc_scheduler._load_entries()}
        assert entries["sweep-timeouts"]["expires"] == 50

    def test_broken_entry_is_skipped_not_fatal(self, monkeypatch):
        from config.celery import app as celery_app

        table = dict(celery_app.conf.beat_schedule)
        table["ghost-task"] = {"task": "no.such.module.task", "schedule": 5.0}
        monkeypatch.setattr(celery_app.conf, "beat_schedule", table)
        names = {e["name"] for e in inproc_scheduler._load_entries()}
        assert "ghost-task" not in names
        assert len(names) == len(table) - 1


class TestLoop:
    """The loop must fire due jobs, survive exceptions and stay stoppable."""

    def test_due_job_runs(self):
        calls = threading.Event()
        entry = {
            "name": "probe",
            "func": lambda: calls.set(),
            "schedule": 3600.0,
            "kwargs": {},
            "expires": None,
            "next_due": 0.0,
        }
        stop = threading.Event()
        thread = threading.Thread(
            target=inproc_scheduler._loop, args=(stop, [entry]), daemon=True
        )
        thread.start()
        try:
            assert calls.wait(timeout=5), "due job never ran"
        finally:
            stop.set()
            thread.join(timeout=5)
        assert not thread.is_alive()

    def test_failing_job_does_not_kill_loop(self):
        fired = threading.Event()
        runs: list[int] = []

        def boom() -> None:
            runs.append(1)
            if len(runs) == 1:
                raise RuntimeError("boom")
            fired.set()

        entry = {
            "name": "boom",
            "func": boom,
            "schedule": 0.05,
            "kwargs": {},
            "expires": None,
            "next_due": 0.0,
        }
        stop = threading.Event()
        thread = threading.Thread(
            target=inproc_scheduler._loop, args=(stop, [entry]), daemon=True
        )
        thread.start()
        try:
            assert fired.wait(timeout=5), "loop died after the first exception"
        finally:
            stop.set()
            thread.join(timeout=5)

    def test_kwargs_are_passed(self):
        seen: dict[str, int] = {}
        done = threading.Event()

        def record(value: int) -> None:
            seen["value"] = value
            done.set()

        entry = {
            "name": "kw",
            "func": record,
            "schedule": 3600.0,
            "kwargs": {"value": 7},
            "expires": None,
            "next_due": 0.0,
        }
        stop = threading.Event()
        thread = threading.Thread(
            target=inproc_scheduler._loop, args=(stop, [entry]), daemon=True
        )
        thread.start()
        try:
            assert done.wait(timeout=5)
        finally:
            stop.set()
            thread.join(timeout=5)
        assert seen == {"value": 7}

    def test_future_entry_does_not_run(self):
        called = threading.Event()
        entry = {
            "name": "later",
            "func": called.set,
            "schedule": 3600.0,
            "kwargs": {},
            "expires": None,
            "next_due": time.time() + 3600,
        }
        stop = threading.Event()
        thread = threading.Thread(
            target=inproc_scheduler._loop, args=(stop, [entry]), daemon=True
        )
        thread.start()
        try:
            assert not called.wait(timeout=0.5)
        finally:
            stop.set()
            thread.join(timeout=5)


class TestStartStop:
    """``start()``/``stop()`` are the public surface used by ``apps.ready()``."""

    def test_start_is_noop_when_gated_off(self, monkeypatch):
        monkeypatch.delenv("GAF_INPROC_SCHEDULER", raising=False)
        assert inproc_scheduler.start() is False

    def test_start_then_stop_cleans_up(self, monkeypatch, serving_context):
        from config.celery import app as celery_app

        monkeypatch.setattr(
            celery_app.conf,
            "beat_schedule",
            {"noop": {"task": "tasks.tasks.flush_expired_tokens", "schedule": 3600.0}},
        )
        assert inproc_scheduler.start() is True
        try:
            assert inproc_scheduler._thread is not None
            assert inproc_scheduler._thread.is_alive()
            assert inproc_scheduler.start() is False, "second start must be a no-op"
        finally:
            inproc_scheduler.stop()
        assert inproc_scheduler._thread is None

    def test_stop_without_start_is_safe(self):
        inproc_scheduler.stop()
        inproc_scheduler.stop()
