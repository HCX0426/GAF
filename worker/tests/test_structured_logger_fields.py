"""字符串字段截断保护与 node.execute.start 事件字段省略。

从 ``test_structured_logger.py`` 按被测单元拆出（TD-437）: 只搬代码, 断言未改。
"""
from __future__ import annotations

from utils.structured_logger import get_logger, new_execution_id

from worker.tests.structured_logger_test_helpers import _read_jsonl

# ============================================================
# N192 A6 P3: 字符串字段截断保护
# ============================================================

class TestStringFieldTruncation:
    """log_node_event 的字符串字段 (error_msg / comment / rationale) 应被
    截断到 MAX_STR_FIELD_LEN, 防止大堆栈撑爆 JSONL 单行.

    覆盖 N192 A6 P3: 截断保护.
    """

    def test_long_error_msg_is_truncated(self, tmp_path):
        """error_msg 超 2000 字符应被截断, 含 _truncated 标记."""
        eid = new_execution_id()
        log = get_logger(eid, debug_dir=str(tmp_path))
        long_msg = "x" * 5000
        log.log_node_event(
            event="node.execute.complete",
            node_id="n1",
            node_type="template_match",
            step_index=0,
            success=False,
            elapsed_ms=100,
            error_msg=long_msg,
        )
        log.close()
        events = _read_jsonl(log.file_path)
        assert len(events) == 1
        evt = events[0]
        truncated = evt["error_msg"]
        # 截断后长度应远小于 5000
        assert len(truncated) < 5000
        # 应含 _truncated 标记和原始长度
        assert "_truncated" in truncated
        assert "original_len=5000" in truncated

    def test_short_error_msg_not_truncated(self, tmp_path):
        """短 error_msg 不应被截断."""
        eid = new_execution_id()
        log = get_logger(eid, debug_dir=str(tmp_path))
        log.log_node_event(
            event="node.execute.complete",
            node_id="n1",
            node_type="click",
            step_index=0,
            success=False,
            elapsed_ms=50,
            error_msg="点击失败: 元素未找到",
        )
        log.close()
        events = _read_jsonl(log.file_path)
        assert events[0]["error_msg"] == "点击失败: 元素未找到"

    def test_long_comment_is_truncated(self, tmp_path):
        """comment 字段超长也应被截断."""
        eid = new_execution_id()
        log = get_logger(eid, debug_dir=str(tmp_path))
        long_comment = "这是节点注释 " * 500  # 约 4000 字符
        log.log_node_event(
            event="node.execute.complete",
            node_id="n1",
            node_type="click",
            step_index=0,
            success=True,
            elapsed_ms=50,
            comment=long_comment,
        )
        log.close()
        events = _read_jsonl(log.file_path)
        comment = events[0]["comment"]
        assert "_truncated" in comment
        assert "original_len=" in comment

    def test_long_rationale_is_truncated(self, tmp_path):
        """rationale 字段超长也应被截断."""
        eid = new_execution_id()
        log = get_logger(eid, debug_dir=str(tmp_path))
        long_rationale = "因为..." * 1000  # 约 4000 字符
        log.log_node_event(
            event="node.execute.complete",
            node_id="n1",
            node_type="click",
            step_index=0,
            success=True,
            elapsed_ms=50,
            rationale=long_rationale,
        )
        log.close()
        events = _read_jsonl(log.file_path)
        rationale = events[0]["rationale"]
        assert "_truncated" in rationale

    def test_truncation_preserves_prefix(self, tmp_path):
        """截断后前缀应保留 (让 AI 能看到错误的开头部分)."""
        eid = new_execution_id()
        log = get_logger(eid, debug_dir=str(tmp_path))
        # 构造一个有意义的开头 + 超长尾部
        msg = "KeyError: 'steps' in pipeline config. " + "x" * 5000
        log.log_node_event(
            event="node.execute.complete",
            node_id="n1",
            node_type="template_match",
            step_index=0,
            success=False,
            elapsed_ms=50,
            error_msg=msg,
        )
        log.close()
        events = _read_jsonl(log.file_path)
        truncated = events[0]["error_msg"]
        # 前缀 "KeyError: 'steps'..." 应保留
        assert truncated.startswith("KeyError: 'steps'")

    def test_orchestrator_error_msg_also_truncated(self, tmp_path):
        """log_orchestrator_event 的 error_msg 也应被截断 (与 node 级一致)."""
        eid = new_execution_id()
        log = get_logger(eid, debug_dir=str(tmp_path))
        long_msg = "y" * 5000
        log.log_orchestrator_event(
            event="orchestrator.task.failed",
            task_state="failed",
            success=False,
            error_msg=long_msg,
        )
        log.close()
        events = _read_jsonl(log.file_path)
        assert len(events) == 1
        truncated = events[0]["error_msg"]
        assert len(truncated) < 5000
        assert "_truncated" in truncated
        assert "original_len=5000" in truncated


class TestNodeExecuteStartEventOmitsSuccessField:
    """N193 Task 5.1: node.execute.start 事件省略 success / error_msg /
    error_code 字段.

    start 事件语义是"节点开始执行", 尚无成功/失败概念. 写 success=True
    会让 AI 误判为"成功完成", 写 success=False 会让 AI 误判为"已失败".
    这些字段是 complete 事件专属.
    """

    def test_start_event_omits_success_field(self, tmp_path):
        """start 事件的 payload 不应含 success 字段."""
        eid = new_execution_id()
        log = get_logger(eid, debug_dir=str(tmp_path))
        log.log_node_event(
            event="node.execute.start",
            node_id="n1",
            node_type="click",
            step_index=0,
            success=True,  # 调用方传 True 作占位, logger 应忽略
            elapsed_ms=0,
        )
        log.close()
        events = _read_jsonl(log.file_path)
        assert len(events) == 1
        evt = events[0]
        assert "success" not in evt, (
            f"start 事件不应含 success 字段, 实际: {list(evt.keys())}"
        )

    def test_start_event_omits_error_msg_field(self, tmp_path):
        """start 事件的 payload 不应含 error_msg 字段."""
        eid = new_execution_id()
        log = get_logger(eid, debug_dir=str(tmp_path))
        log.log_node_event(
            event="node.execute.start",
            node_id="n1",
            node_type="click",
            step_index=0,
            success=True,
            elapsed_ms=0,
            error_msg="不应出现",  # 调用方误传, logger 应忽略
        )
        log.close()
        events = _read_jsonl(log.file_path)
        evt = events[0]
        assert "error_msg" not in evt, (
            f"start 事件不应含 error_msg 字段, 实际: {list(evt.keys())}"
        )

    def test_start_event_omits_error_code_field(self, tmp_path):
        """start 事件的 payload 不应含 error_code 字段."""
        from core.error_codes import NodeErrorCode

        eid = new_execution_id()
        log = get_logger(eid, debug_dir=str(tmp_path))
        log.log_node_event(
            event="node.execute.start",
            node_id="n1",
            node_type="template_match",
            step_index=0,
            success=True,
            elapsed_ms=0,
            error_code=NodeErrorCode.NO_MATCH,  # 调用方误传, logger 应忽略
        )
        log.close()
        events = _read_jsonl(log.file_path)
        evt = events[0]
        assert "error_code" not in evt, (
            f"start 事件不应含 error_code 字段, 实际: {list(evt.keys())}"
        )

    def test_complete_event_still_has_success_field(self, tmp_path):
        """complete 事件应正常保留 success / error_msg / error_code 字段."""
        from core.error_codes import NodeErrorCode

        eid = new_execution_id()
        log = get_logger(eid, debug_dir=str(tmp_path))
        log.log_node_event(
            event="node.execute.complete",
            node_id="n1",
            node_type="template_match",
            step_index=0,
            success=False,
            elapsed_ms=100,
            error_msg="模板未匹配",
            error_code=NodeErrorCode.NO_MATCH,
        )
        log.close()
        events = _read_jsonl(log.file_path)
        evt = events[0]
        assert evt["success"] is False
        assert evt["error_msg"] == "模板未匹配"
        assert evt["error_code"] == "NO_MATCH"
