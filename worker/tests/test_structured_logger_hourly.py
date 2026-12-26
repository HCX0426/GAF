"""A1 小时桶路径结构、trace_id 注入与整点轮转。

从 ``test_structured_logger.py`` 按被测单元拆出（TD-437）: 只搬代码, 断言未改。
"""
from __future__ import annotations

from utils.structured_logger import get_logger, new_execution_id

from worker.tests.structured_logger_test_helpers import _read_jsonl

# ============================================================
# A1 (spec 2026-07-30-debug-directory-restructure): 新路径结构
# debug/YYYYMMDD/agent/<pipeline>/HH/structured.jsonl
# ============================================================

class TestA1NewHourBucketPath:
    """A1: pipeline_name + trace_id 触发新结构路径 (小时桶).

    旧路径 ``<debug_dir>/structured/<execution_id>.jsonl`` 在 pipeline_name
    和 trace_id 都为空时仍走 (兼容 CLI 模式 / 现有测试).
    """

    def test_pipeline_name_triggers_new_path(self, tmp_path):
        """pipeline_name 非空时, 文件应写到 <debug_dir>/<YYYYMMDD>/agent/<pipeline>/HH/."""
        from utils.structured_logger import _now_local, get_logger
        eid = new_execution_id()
        log = get_logger(
            eid, debug_dir=str(tmp_path),
            pipeline_name="get_email", trace_id="trace-001",
        )
        log.log_node_event(
            event="node.execute.complete",
            node_id="n1", node_type="click",
            step_index=0, success=True, elapsed_ms=10,
        )
        log.close()

        now = _now_local()
        date_part = now.strftime("%Y%m%d")
        hour_part = now.strftime("%H")
        expected = tmp_path / date_part / "agent" / "get_email" / hour_part / "structured.jsonl"
        assert expected.is_file(), f"文件应写到 {expected}, 实际 file_path={log.file_path}"

    def test_trace_id_only_triggers_new_path(self, tmp_path):
        """trace_id 非空 (pipeline_name 空) 也走新路径, pipeline 段用 unknown 兜底."""
        from utils.structured_logger import _now_local, get_logger
        eid = new_execution_id()
        log = get_logger(
            eid, debug_dir=str(tmp_path),
            pipeline_name="", trace_id="trace-002",
        )
        log.log_node_event(
            event="node.execute.complete",
            node_id="n1", node_type="click",
            step_index=0, success=True, elapsed_ms=10,
        )
        log.close()

        now = _now_local()
        date_part = now.strftime("%Y%m%d")
        hour_part = now.strftime("%H")
        expected = tmp_path / date_part / "agent" / "unknown" / hour_part / "structured.jsonl"
        assert expected.is_file(), f"pipeline_name 空应用 unknown 兜底, 期望 {expected}"

    def test_both_empty_uses_legacy_path(self, tmp_path):
        """pipeline_name 和 trace_id 都空时走 legacy 路径 (向后兼容)."""
        eid = new_execution_id()
        log = get_logger(eid, debug_dir=str(tmp_path))
        log.log_node_event(
            event="node.execute.complete",
            node_id="n1", node_type="click",
            step_index=0, success=True, elapsed_ms=10,
        )
        log.close()
        # Legacy: <debug_dir>/structured/<execution_id>.jsonl
        expected = tmp_path / "structured" / f"{eid}.jsonl"
        assert expected.is_file()

    def test_pipeline_name_sanitized_in_path(self, tmp_path):
        """pipeline_name 含特殊字符时应被 sanitize (替换为 _)."""
        from utils.structured_logger import _now_local, get_logger
        eid = new_execution_id()
        log = get_logger(
            eid, debug_dir=str(tmp_path),
            pipeline_name="get email/test", trace_id="t1",
        )
        log.log_node_event(
            event="node.execute.complete",
            node_id="n1", node_type="click",
            step_index=0, success=True, elapsed_ms=10,
        )
        log.close()

        now = _now_local()
        date_part = now.strftime("%Y%m%d")
        hour_part = now.strftime("%H")
        # "get email/test" → "get_email_test"
        expected = tmp_path / date_part / "agent" / "get_email_test" / hour_part / "structured.jsonl"
        assert expected.is_file(), f"特殊字符应被 sanitize, 期望 {expected}"


class TestA1TraceIdInjection:
    """A1: payload 注入 trace_id 和 pipeline_name 字段 (非空时)."""

    def test_trace_id_injected_into_payload(self, tmp_path):
        """log_node_event 写入的 JSONL 行应含 trace_id 字段."""
        eid = new_execution_id()
        log = get_logger(
            eid, debug_dir=str(tmp_path),
            pipeline_name="p1", trace_id="550e8400-e29b-41d4-a716-446655440000",
        )
        log.log_node_event(
            event="node.execute.complete",
            node_id="n1", node_type="click",
            step_index=0, success=True, elapsed_ms=10,
        )
        log.close()
        entries = _read_jsonl(log.file_path)
        assert entries[0]["trace_id"] == "550e8400-e29b-41d4-a716-446655440000"

    def test_pipeline_name_injected_into_payload(self, tmp_path):
        """log_node_event 写入的 JSONL 行应含 pipeline_name 字段."""
        eid = new_execution_id()
        log = get_logger(
            eid, debug_dir=str(tmp_path),
            pipeline_name="get_email", trace_id="t1",
        )
        log.log_node_event(
            event="node.execute.complete",
            node_id="n1", node_type="click",
            step_index=0, success=True, elapsed_ms=10,
        )
        log.close()
        entries = _read_jsonl(log.file_path)
        assert entries[0]["pipeline_name"] == "get_email"

    def test_trace_id_omitted_when_empty(self, tmp_path):
        """trace_id 为空时, JSONL 行不应含 trace_id 字段 (legacy 模式)."""
        eid = new_execution_id()
        log = get_logger(eid, debug_dir=str(tmp_path))
        log.log_node_event(
            event="node.execute.complete",
            node_id="n1", node_type="click",
            step_index=0, success=True, elapsed_ms=10,
        )
        log.close()
        entries = _read_jsonl(log.file_path)
        assert "trace_id" not in entries[0]
        assert "pipeline_name" not in entries[0]

    def test_orchestrator_event_injects_trace_id(self, tmp_path):
        """log_orchestrator_event 写入的 JSONL 行也应含 trace_id 字段."""
        eid = new_execution_id()
        log = get_logger(
            eid, debug_dir=str(tmp_path),
            pipeline_name="p1", trace_id="trace-orch-001",
        )
        log.log_orchestrator_event(
            event="orchestrator.task.start",
            task_state="running",
        )
        log.close()
        entries = _read_jsonl(log.file_path)
        assert entries[0]["trace_id"] == "trace-orch-001"


class TestA1HourRotation:
    """A1: 小时切换时, 后续事件写到新小时桶的文件.

    用 monkeypatch 模拟时间变化, 验证 _maybe_rotate_for_hour 切换路径.
    """

    def test_hour_change_rotates_file(self, tmp_path, monkeypatch):
        """小时变化后, 后续 log_node_event 写到新文件."""
        from utils import structured_logger as sl_module

        # 第一次写入 (current hour)
        eid = new_execution_id()
        log = sl_module.get_logger(
            eid, debug_dir=str(tmp_path),
            pipeline_name="p1", trace_id="t1",
        )
        # get_logger 已自动设置 _debug_dir_root (A1 fix), 无需手动赋值

        # 模拟时间: 第一次写入在 10 点
        import datetime as dt
        base_time = dt.datetime(2026, 7, 30, 10, 30, 0)
        monkeypatch.setattr(sl_module, "_now_local", lambda: base_time)

        log.log_node_event(
            event="node.execute.complete",
            node_id="n1", node_type="click",
            step_index=0, success=True, elapsed_ms=10,
        )

        # 模拟时间: 第二次写入在 11 点 (小时切换)
        new_time = dt.datetime(2026, 7, 30, 11, 5, 0)
        monkeypatch.setattr(sl_module, "_now_local", lambda: new_time)

        log.log_node_event(
            event="node.execute.complete",
            node_id="n2", node_type="click",
            step_index=1, success=True, elapsed_ms=20,
        )
        log.close()

        # 旧小时桶 (10) 应有 n1
        old_file = tmp_path / "20260730" / "agent" / "p1" / "10" / "structured.jsonl"
        # 新小时桶 (11) 应有 n2
        new_file = tmp_path / "20260730" / "agent" / "p1" / "11" / "structured.jsonl"

        assert old_file.is_file(), f"旧小时桶文件应存在: {old_file}"
        assert new_file.is_file(), f"新小时桶文件应存在: {new_file}"

        old_entries = _read_jsonl(str(old_file))
        new_entries = _read_jsonl(str(new_file))
        assert len(old_entries) == 1
        assert old_entries[0]["node_id"] == "n1"
        assert len(new_entries) == 1
        assert new_entries[0]["node_id"] == "n2"

    def test_no_rotation_when_hour_unchanged(self, tmp_path, monkeypatch):
        """小时未变化时, 所有事件写到同一文件."""
        import datetime as dt

        from utils import structured_logger as sl_module

        fixed_time = dt.datetime(2026, 7, 30, 10, 30, 0)
        monkeypatch.setattr(sl_module, "_now_local", lambda: fixed_time)

        eid = new_execution_id()
        log = sl_module.get_logger(
            eid, debug_dir=str(tmp_path),
            pipeline_name="p2", trace_id="t2",
        )
        # get_logger 已自动设置 _debug_dir_root (A1 fix), 无需手动赋值

        log.log_node_event(
            event="node.execute.complete",
            node_id="n1", node_type="click",
            step_index=0, success=True, elapsed_ms=10,
        )
        log.log_node_event(
            event="node.execute.complete",
            node_id="n2", node_type="click",
            step_index=1, success=True, elapsed_ms=20,
        )
        log.close()

        # 同一小时桶
        same_file = tmp_path / "20260730" / "agent" / "p2" / "10" / "structured.jsonl"
        assert same_file.is_file()
        entries = _read_jsonl(str(same_file))
        assert len(entries) == 2
        assert entries[0]["node_id"] == "n1"
        assert entries[1]["node_id"] == "n2"
