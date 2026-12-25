"""Startup background work must not compete with the first screen."""

from types import SimpleNamespace

from gaf_ai import apps as gaf_ai_apps
from workers import worker_runtime


def test_rag_warmup_waits_before_loading_model(monkeypatch):
    events = []
    monkeypatch.setenv("GAF_DISABLE_RAG_WARMUP", "0")
    monkeypatch.setenv("GAF_RAG_WARMUP_DELAY", "0.25")
    monkeypatch.setattr(
        gaf_ai_apps,
        "time",
        SimpleNamespace(sleep=lambda seconds: events.append(("sleep", seconds))),
    )
    monkeypatch.setitem(
        __import__("sys").modules,
        "gaf_ai.rag",
        SimpleNamespace(
            warmup_rag_retriever=lambda: events.append(("warmup", None))
        ),
    )

    class InlineThread:
        def __init__(self, *, target, **_kwargs):
            self.target = target

        def start(self):
            self.target()

    monkeypatch.setattr(gaf_ai_apps.threading, "Thread", InlineThread)

    gaf_ai_apps.GafAiConfig.ready(None)

    assert events == [("sleep", 0.25), ("warmup", None)]


def test_rag_warmup_skips_pytest_processes(monkeypatch):
    events = []
    monkeypatch.delenv("GAF_DISABLE_RAG_WARMUP", raising=False)

    class ShouldNotStart:
        def __init__(self, **_kwargs):
            events.append("thread")

    monkeypatch.setattr(gaf_ai_apps.threading, "Thread", ShouldNotStart)
    gaf_ai_apps.GafAiConfig.ready(None)

    assert events == []


def test_rag_warmup_delay_rejects_invalid_values(monkeypatch):
    monkeypatch.setenv("GAF_RAG_WARMUP_DELAY", "-1")

    assert (
        gaf_ai_apps.resolve_rag_warmup_delay()
        == gaf_ai_apps.DEFAULT_RAG_WARMUP_DELAY_SECONDS
    )


def test_heartbeat_waits_before_touching_database(monkeypatch):
    waits = []

    class StopImmediately:
        def wait(self, timeout=None):
            waits.append(timeout)
            return True

    monkeypatch.setenv("GAF_HEARTBEAT_INITIAL_DELAY", "2.5")
    monkeypatch.setattr(
        worker_runtime, "_heartbeat_stop_event", StopImmediately()
    )

    worker_runtime._device_heartbeat_loop()

    assert waits == [2.5]
