"""Shared test fixtures for worker/tests/.

One specific responsibility of this conftest: keep the repo clean of
test-generated JSONL files.

Background
----------
``PipelineEngine.execute()`` (engine/engine.py) always creates a
``StructuredLogger`` via ``get_structured_logger(execution_id, debug_dir=...)``
and writes JSONL files to the debug directory.

``debug_dir`` is read from ``context.debug_dir`` (default ``./debug``).
Several test modules (e.g. ``test_engine_lifecycle.py``) call
``engine.load(pipeline_json, device=device)`` *without* passing
``debug_dir``, so the context falls back to ``./debug`` relative to CWD.
When pytest runs from the repo root, this accumulates test
JSONL files that are never cleaned up.

Fix
---
This autouse fixture monkeypatches
``engine.pipeline_engine.get_structured_logger`` so that every call is redirected
to the per-test ``tmp_path``. Tests that already pass ``debug_dir=str(tmp_path)``
explicitly (e.g. ``test_engine_structured_log_integration.py``,
``test_structured_logger_*.py``) are unaffected — same ``tmp_path`` is used.

``test_structured_logger_*.py`` import ``get_logger`` directly from
``utils.structured_logger`` (not via ``engine.pipeline_engine``), so it is also
unaffected by this patch.
"""

import sys
from pathlib import Path

# Make ``src/`` importable for all tests under worker/tests/. Individual
# test modules also do this themselves; duplicating here is harmless and
# ensures conftest-level imports (engine.pipeline_engine) resolve even if a future
# test module drops its own sys.path manipulation.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import pytest


@pytest.fixture
def base_mock_context():
    """Mock ``PipelineContext`` 的超集默认值 —— 全 ``worker/tests/`` 共用一份。

    此前这份构造在 10 个测试文件里各抄一遍，副本之间逐渐分叉（有的漏
    ``execution_history``、有的漏 ``_leaked_thread_count``），于是同一个节点
    在不同文件里拿到的 context 形状不一致，测试表现也就跟着不一致。这里取
    **各副本的并集**，逐条都对应一个真实原因，不是防御性堆砌：

    * ``coord_transformer=None`` / ``coord_system=""`` / ``structured_logger=None``
      / ``device_type=""`` / ``transformer_id=""``：N191 §10.10（2026-07-27）。
      MagicMock 对未设属性会自动造 truthy 的 Mock，于是 click/swipe/wheel 等节点
      的 ``getattr(ctx, "coord_transformer", None)`` 拿到 Mock，走 transformer 分支
      调 ``convert_original_to_current_client``，返回值 unpack 失败。
    * ``custom_tasks_base_dir="."`` 与 ``_leaked_thread_count=0``：``python_call``
      用 ``getattr`` 读这两个，Mock 值会让路径拼接与 ``> int`` 比较失败。
    * ``variables`` + ``set_variable`` / ``get_variable`` 的 ``side_effect``：节点靠
      这两个方法读写变量表，光有 dict 不够。

    需要偏离默认值的用例自己 ``@pytest.fixture def mock_context(base_mock_context)``
    覆盖（例如 ``test_python_call`` 要带 ``device_id`` 的 device、
    ``test_uia_control_nodes`` 要 ``coord_system="legacy"``）。
    """
    from unittest.mock import MagicMock

    ctx = MagicMock()
    ctx.variables = {}
    ctx.device = None
    ctx.debug_mode = False
    ctx.execution_history = []
    ctx.coord_transformer = None
    ctx.coord_system = ""
    ctx.structured_logger = None
    ctx.device_type = ""
    ctx.transformer_id = ""
    ctx.custom_tasks_base_dir = "."
    ctx._leaked_thread_count = 0

    def set_var(key, value):
        ctx.variables[key] = value

    def get_var(key, default=None):
        return ctx.variables.get(key, default)

    ctx.set_variable.side_effect = set_var
    ctx.get_variable.side_effect = get_var
    return ctx


@pytest.fixture
def mock_context(base_mock_context):
    """默认形状的 context；偏离默认值的文件自己覆盖本 fixture。"""
    return base_mock_context


@pytest.fixture(autouse=True)
def _structured_logger_to_tmp(tmp_path, monkeypatch):
    """Redirect all StructuredLogger output to a per-test tmp directory.

    Patches ``engine.pipeline_engine.get_structured_logger`` (the binding used by
    ``PipelineEngine.execute``) to ignore the ``debug_dir`` argument
    coming from ``context.debug_dir`` and always write under ``tmp_path``.
    This prevents test runs from polluting the repo-root ``debug/``
    directory.
    """
    from engine import pipeline_engine as engine_mod

    original = engine_mod.get_structured_logger

    def _patched(execution_id, debug_dir="./debug", **kwargs):
        # Always write to the per-test tmp_path, regardless of what
        # debug_dir the caller (engine.execute) read from context.
        # **kwargs absorbs new parameters (e.g. pipeline_name) added by
        # engine.load() so the mock doesn't break when engine evolves.
        return original(execution_id, debug_dir=str(tmp_path), **kwargs)

    monkeypatch.setattr(engine_mod, "get_structured_logger", _patched)
