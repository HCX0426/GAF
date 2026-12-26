"""new_execution_id / 基本写入 / 并发 / best-effort 语义。

从 ``test_structured_logger.py`` 按被测单元拆出（TD-437）: 只搬代码, 断言未改。
"""
from __future__ import annotations

import threading

from utils.structured_logger import get_logger, new_execution_id

from worker.tests.structured_logger_test_helpers import _read_jsonl

# ============================================================
# new_execution_id
# ============================================================

class TestNewExecutionId:
    def test_format_prefix(self):
        eid = new_execution_id()
        assert eid.startswith("exec-")
        assert len(eid) == len("exec-") + 12  # 12 hex chars

    def test_unique(self):
        ids = {new_execution_id() for _ in range(100)}
        assert len(ids) == 100


# ============================================================
# StructuredLogger basic
# ============================================================

class TestStructuredLoggerBasic:
    def test_creates_file_under_structured_dir(self, tmp_path):
        eid = new_execution_id()
        log = get_logger(eid, debug_dir=str(tmp_path))
        log.log_node_event(
            event="node.execute.complete",
            node_id="n1",
            node_type="click",
            step_index=0,
            success=True,
            elapsed_ms=12.5,
        )
        expected = tmp_path / "structured" / f"{eid}.jsonl"
        assert expected.is_file()

    def test_writes_one_json_object_per_line(self, tmp_path):
        eid = new_execution_id()
        log = get_logger(eid, debug_dir=str(tmp_path))
        log.log_node_event(
            event="node.execute.complete",
            node_id="n1", node_type="click",
            step_index=0, success=True, elapsed_ms=10,
        )
        log.log_node_event(
            event="node.execute.complete",
            node_id="n2", node_type="template_match",
            step_index=1, success=False, elapsed_ms=20,
            error_msg="threshold not met",
        )

        entries = _read_jsonl(str(tmp_path / "structured" / f"{eid}.jsonl"))
        assert len(entries) == 2
        assert entries[0]["node_id"] == "n1"
        assert entries[1]["node_id"] == "n2"
        assert entries[1]["error_msg"] == "threshold not met"

    def test_required_fields_present(self, tmp_path):
        eid = new_execution_id()
        log = get_logger(eid, debug_dir=str(tmp_path))
        log.log_node_event(
            event="node.execute.complete",
            node_id="n1", node_type="click",
            step_index=0, success=True, elapsed_ms=10.0,
        )
        entries = _read_jsonl(str(tmp_path / "structured" / f"{eid}.jsonl"))
        e = entries[0]
        # Required fields per spec schema
        for key in (
            "timestamp", "execution_id", "node_id", "node_type",
            "step_index", "event", "success", "elapsed_ms",
            "retry_count", "error_msg",
        ):
            assert key in e, f"missing required field {key}"
        assert e["execution_id"] == eid
        assert e["timestamp"].endswith("Z")
        assert e["retry_count"] == 0

    def test_optional_fields_omitted_when_none(self, tmp_path):
        eid = new_execution_id()
        log = get_logger(eid, debug_dir=str(tmp_path))
        log.log_node_event(
            event="node.execute.complete",
            node_id="n1", node_type="click",
            step_index=0, success=True, elapsed_ms=10,
            confidence=None, threshold=None,
            match_location=None, roi_base=None,
            screenshot_path=None, variables_snapshot=None,
            auto_heal_attempts=None,
        )
        entries = _read_jsonl(str(tmp_path / "structured" / f"{eid}.jsonl"))
        e = entries[0]
        # Optional fields must NOT be present when None
        for key in (
            "confidence", "threshold", "match_location",
            "roi_base", "screenshot_path",
            "variables_snapshot", "auto_heal_attempts",
        ):
            assert key not in e, f"optional field {key} should be omitted"

    def test_optional_fields_present_when_set(self, tmp_path):
        eid = new_execution_id()
        log = get_logger(eid, debug_dir=str(tmp_path))
        log.log_node_event(
            event="node.execute.complete",
            node_id="n1", node_type="template_match",
            step_index=0, success=True, elapsed_ms=10,
            confidence=0.95,
            threshold=0.8,
            match_location={"x": 100, "y": 200},
            roi_base=[10, 20, 30, 40],
            screenshot_path="debug/match_success_n1.png",
            variables_snapshot={"current_screen": "main"},
            auto_heal_attempts=["WGC", "DXGI"],
        )
        entries = _read_jsonl(str(tmp_path / "structured" / f"{eid}.jsonl"))
        e = entries[0]
        assert e["confidence"] == 0.95
        assert e["threshold"] == 0.8
        assert e["match_location"] == {"x": 100, "y": 200}
        assert e["roi_base"] == [10, 20, 30, 40]
        assert e["screenshot_path"] == "debug/match_success_n1.png"
        assert e["variables_snapshot"] == {"current_screen": "main"}
        assert e["auto_heal_attempts"] == ["WGC", "DXGI"]

    def test_extra_fields_merged(self, tmp_path):
        eid = new_execution_id()
        log = get_logger(eid, debug_dir=str(tmp_path))
        log.log_node_event(
            event="node.execute.complete",
            node_id="n1", node_type="ocr",
            step_index=0, success=True, elapsed_ms=10,
            extra={"recognized_text": "hello", "ocr_engine": "paddle"},
        )
        entries = _read_jsonl(str(tmp_path / "structured" / f"{eid}.jsonl"))
        e = entries[0]
        assert e["recognized_text"] == "hello"
        assert e["ocr_engine"] == "paddle"

    def test_error_code_omitted_when_empty(self, tmp_path):
        """成功节点 error_code 默认空字符串，JSONL 中应省略该字段。"""
        eid = new_execution_id()
        log = get_logger(eid, debug_dir=str(tmp_path))
        log.log_node_event(
            event="node.execute.complete",
            node_id="n1", node_type="click",
            step_index=0, success=True, elapsed_ms=10,
        )
        entries = _read_jsonl(str(tmp_path / "structured" / f"{eid}.jsonl"))
        assert "error_code" not in entries[0]

    def test_error_code_written_when_provided(self, tmp_path):
        """失败节点传入 error_code 时应写入 JSONL。"""
        eid = new_execution_id()
        log = get_logger(eid, debug_dir=str(tmp_path))
        log.log_node_event(
            event="node.execute.complete",
            node_id="step_3", node_type="template_match",
            step_index=2, success=False, elapsed_ms=1500.0,
            error_msg="模板匹配失败",
            error_code="NO_MATCH",
        )
        entries = _read_jsonl(str(tmp_path / "structured" / f"{eid}.jsonl"))
        e = entries[0]
        assert e["success"] is False
        assert e["error_msg"] == "模板匹配失败"
        assert e["error_code"] == "NO_MATCH"

    def test_error_code_accepts_node_error_code_enum(self, tmp_path):
        """error_code 应接受 NodeErrorCode 枚举值（StrEnum 自动转 str）。"""
        from gaf_core.error_codes import NodeErrorCode

        eid = new_execution_id()
        log = get_logger(eid, debug_dir=str(tmp_path))
        log.log_node_event(
            event="node.execute.complete",
            node_id="step_1", node_type="click",
            step_index=0, success=False, elapsed_ms=200.0,
            error_msg="点击后画面未变化",
            error_code=NodeErrorCode.SCREEN_UNCHANGED,
        )
        entries = _read_jsonl(str(tmp_path / "structured" / f"{eid}.jsonl"))
        # StrEnum 子类实例在 json.dumps 中应输出为字符串值
        assert entries[0]["error_code"] == "SCREEN_UNCHANGED"

    def test_raw_screenshot_path_omitted_when_none(self, tmp_path):
        """raw_screenshot_path 为 None 时应从 JSONL 省略（动作类节点）。"""
        eid = new_execution_id()
        log = get_logger(eid, debug_dir=str(tmp_path))
        log.log_node_event(
            event="node.execute.complete",
            node_id="n1", node_type="click",
            step_index=0, success=True, elapsed_ms=10,
            screenshot_path="/tmp/annotated.png",
            # raw_screenshot_path 不传 → 默认 None → 省略
        )
        entries = _read_jsonl(str(tmp_path / "structured" / f"{eid}.jsonl"))
        e = entries[0]
        assert e["screenshot_path"] == "/tmp/annotated.png"
        assert "raw_screenshot_path" not in e

    def test_raw_screenshot_path_written_when_provided(self, tmp_path):
        """raw_screenshot_path 有值时应写入 JSONL（识别类节点）。"""
        eid = new_execution_id()
        log = get_logger(eid, debug_dir=str(tmp_path))
        log.log_node_event(
            event="node.execute.complete",
            node_id="step_3", node_type="template_match",
            step_index=2, success=True, elapsed_ms=120.0,
            screenshot_path="/tmp/screenshots/annotated/match_success_btn_143025.png",
            raw_screenshot_path="/tmp/screenshots/raw/match_success_btn_143025.jpg",
        )
        entries = _read_jsonl(str(tmp_path / "structured" / f"{eid}.jsonl"))
        e = entries[0]
        assert e["screenshot_path"].endswith("match_success_btn_143025.png")
        assert e["raw_screenshot_path"].endswith("match_success_btn_143025.jpg")


# ============================================================
# Thread safety
# ============================================================

class TestStructuredLoggerConcurrency:
    def test_concurrent_writes_do_not_corrupt_lines(self, tmp_path):
        """N threads each writing M lines -> all lines must parse as JSON."""
        eid = new_execution_id()
        log = get_logger(eid, debug_dir=str(tmp_path))
        n_threads = 8
        m_lines = 50

        def writer(thread_idx: int) -> None:
            for i in range(m_lines):
                log.log_node_event(
                    event="node.execute.complete",
                    node_id=f"t{thread_idx}_n{i}",
                    node_type="click",
                    step_index=i,
                    success=True,
                    elapsed_ms=float(i),
                )

        threads = [threading.Thread(target=writer, args=(t,)) for t in range(n_threads)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        path = str(tmp_path / "structured" / f"{eid}.jsonl")
        entries = _read_jsonl(path)
        # Every line must parse as JSON (already asserted by _read_jsonl).
        assert len(entries) == n_threads * m_lines
        # Every entry has required fields
        for e in entries:
            assert "node_id" in e
            assert "execution_id" in e
            assert e["execution_id"] == eid

    def test_same_execution_id_shares_one_file(self, tmp_path):
        """get_logger(eid, dir) returns the same instance for same eid+dir."""
        eid = new_execution_id()
        log1 = get_logger(eid, debug_dir=str(tmp_path))
        log2 = get_logger(eid, debug_dir=str(tmp_path))
        assert log1 is log2
        assert log1.file_path == log2.file_path

    def test_different_execution_ids_get_different_files(self, tmp_path):
        eid1 = new_execution_id()
        eid2 = new_execution_id()
        log1 = get_logger(eid1, debug_dir=str(tmp_path))
        log2 = get_logger(eid2, debug_dir=str(tmp_path))
        assert log1.file_path != log2.file_path


# ============================================================
# Best-effort semantics
# ============================================================

class TestStructuredLoggerBestEffort:
    def test_close_blocks_future_writes(self, tmp_path):
        eid = new_execution_id()
        log = get_logger(eid, debug_dir=str(tmp_path))
        log.log_node_event(
            event="node.execute.complete",
            node_id="n1", node_type="click",
            step_index=0, success=True, elapsed_ms=10,
        )
        log.close()
        # After close, log_node_event should be a no-op
        log.log_node_event(
            event="node.execute.complete",
            node_id="n2", node_type="click",
            step_index=1, success=True, elapsed_ms=10,
        )
        path = str(tmp_path / "structured" / f"{eid}.jsonl")
        entries = _read_jsonl(path)
        # Only the pre-close line should be present
        assert len(entries) == 1
        assert entries[0]["node_id"] == "n1"
