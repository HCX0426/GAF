"""JSONL 观测面: 跨步骤字段 / error_code 透传 / execute.start 事件 / 字段分级截断 / post_verify。

从 ``test_pipeline_engine.py`` 按被测单元拆出（TD-437）: 只搬代码, 断言未改。
"""
from unittest.mock import MagicMock

import numpy as np
import pytest
from core.result import success_result
from engine.pipeline_engine import PipelineEngine

pytestmark = pytest.mark.integration

# ============================================================
# 辅助函数（同原文件，逐字复制）
# ============================================================
def _make_pipeline_json(nodes=None, edges=None, entry=None):
    """构建标准 Pipeline JSON"""
    data = {"nodes": nodes or [], "edges": edges or []}
    if entry:
        data["entry_node"] = entry
    elif nodes:
        data["entry_node"] = nodes[0]["id"]
    return data

def _make_mock_device():
    """Build a MagicMock device whose click/swipe/key_press/text_input
    methods do not raise, so device-dependent nodes (click/swipe/
    key_press/text_input) succeed in unit tests without real hardware.

    capture_screen returns a solid red BGR image so color_detect (default
    HSV red bounds [0,50,50]-[10,255,255]) finds a matching contour.
    """
    device = MagicMock()
    device.device_id = "mock_device"
    # MagicMock auto-creates click/swipe/key_press/text_input/activate_window
    # returning MagicMock instances (no exception) by default.
    # capture_screen must return a real numpy array for OpenCV-based nodes
    # (color_detect/template_match/feature_match) that access screen.shape.
    red_screen = np.zeros((100, 100, 3), dtype=np.uint8)
    red_screen[:, :, 2] = 255  # BGR red channel
    device.capture_screen.return_value = red_screen
    return device

# ============================================================
# Test: JSONL 跨步骤关联字段 + variables_snapshot (任务 1.4)
# ============================================================

class _FakeStructuredLogger:
    """记录所有 log_node_event 调用，便于断言 engine 传入了哪些字段。"""

    def __init__(self):
        self.events: list[dict] = []
        self.file_path = "/fake/structured.jsonl"
        self.execution_id = "exec-fake"

    def log_node_event(self, **kwargs):
        self.events.append(dict(kwargs))

    def close(self):
        pass


class TestStructuredLogCrossStepFields:
    """engine 应在 log_node_event 中传入 variables_snapshot 与跨步骤关联字段。

    覆盖 spec 阶段 3.2 (previous_node_id/previous_node_type/inter_node_gap_ms)
    和 3.3 (variables_snapshot 实际传值)。
    """

    def setup_method(self):
        self.mock_device = _make_mock_device()

    def _make_engine_with_fake_logger(self, nodes, edges=None):
        engine = PipelineEngine()
        engine.load(_make_pipeline_json(nodes=nodes, edges=edges or []),
                    device=self.mock_device)
        fake = _FakeStructuredLogger()
        # execute() 会用 get_structured_logger 重新覆盖 _structured_logger，
        # 所以必须 patch 模块级函数才能让 fake 生效。
        import engine.pipeline_engine as engine_mod
        original_get_logger = engine_mod.get_structured_logger
        engine_mod.get_structured_logger = lambda *args, **kwargs: fake
        self._original_get_logger = original_get_logger
        self._engine_mod = engine_mod
        return engine, fake

    def teardown_method(self):
        # 恢复被 patch 的函数
        if hasattr(self, "_original_get_logger"):
            self._engine_mod.get_structured_logger = self._original_get_logger

    def test_log_node_event_receives_variables_snapshot(self):
        """成功节点的 JSONL 事件应包含 variables_snapshot（白名单过滤后）。"""
        engine, fake = self._make_engine_with_fake_logger([
            {
                "id": "step_1",
                "node_type": "wait",
                "config": {"mode": "fixed", "seconds": 0.01},
            },
        ])
        # 用 monkey patch 让 wait 节点在 execute 时设置变量
        # （engine.execute() 会 context.reset() 清空预设变量，所以必须
        # 在节点内部设置才能进入 snapshot）
        from engine.nodes.wait import WaitNode

        original_execute = WaitNode.execute

        def patched_execute(self, context):
            context.set_variable("task_name", "daily_login")
            context.set_variable("retry_count", 3)
            return original_execute(self, context)

        WaitNode.execute = patched_execute
        try:
            engine.execute()
        finally:
            WaitNode.execute = original_execute

        # Task 3.3 引入 node.execute.start 事件, 每个节点产生 start+complete
        # 两个事件. 这里只关心 complete 事件 (含 variables_snapshot).
        complete_events = [e for e in fake.events if e.get("event") == "node.execute.complete"]
        assert len(complete_events) == 1
        snapshot = complete_events[0].get("variables_snapshot")
        assert snapshot is not None
        assert snapshot["task_name"] == "daily_login"
        assert snapshot["retry_count"] == 3

    def test_variables_snapshot_skips_underscore_prefix_keys(self):
        """下划线前缀的内部协议变量不应进入 snapshot。"""
        engine, fake = self._make_engine_with_fake_logger([
            {
                "id": "step_1",
                "node_type": "wait",
                "config": {"mode": "fixed", "seconds": 0.01},
            },
        ])
        from engine.nodes.wait import WaitNode

        original_execute = WaitNode.execute

        def patched_execute(self, context):
            context.set_variable("_internal_protocol", "secret")
            context.set_variable("public_var", "ok")
            return original_execute(self, context)

        WaitNode.execute = patched_execute
        try:
            engine.execute()
        finally:
            WaitNode.execute = original_execute

        # Task 3.3: 过滤 complete 事件 (start 事件不含 variables_snapshot)
        complete_events = [e for e in fake.events if e.get("event") == "node.execute.complete"]
        assert len(complete_events) == 1
        snapshot = complete_events[0]["variables_snapshot"]
        assert "public_var" in snapshot
        assert "_internal_protocol" not in snapshot

    def test_variables_snapshot_omitted_when_empty(self):
        """没有变量时 variables_snapshot 应为 None（不写入 JSONL）。"""
        engine, fake = self._make_engine_with_fake_logger([
            {
                "id": "step_1",
                "node_type": "wait",
                "config": {"mode": "fixed", "seconds": 0.01},
            },
        ])
        engine.execute()
        # variables_snapshot=None 时 log_node_event 不会写入该字段
        # Task 3.3: 过滤 complete 事件 (start 事件不含 variables_snapshot)
        complete_events = [e for e in fake.events if e.get("event") == "node.execute.complete"]
        assert len(complete_events) == 1
        assert complete_events[0].get("variables_snapshot") is None

    def test_variables_snapshot_skips_ndarray(self):
        """spec §3.3: np.ndarray 大对象不应进入 snapshot (偏差 2 修复验证).

        spec 要求 ``isinstance(value, (bytes, np.ndarray))`` 跳过, 之前实
        现误写为 ``(bytes, bytearray)`` 漏掉了 np.ndarray. ndarray 会被
        ``json.dumps(default=str)`` 转成巨大字符串污染 snapshot.
        """
        import numpy as np

        engine, fake = self._make_engine_with_fake_logger([
            {
                "id": "step_1",
                "node_type": "wait",
                "config": {"mode": "fixed", "seconds": 0.01},
            },
        ])
        from engine.nodes.wait import WaitNode

        original_execute = WaitNode.execute

        def patched_execute(self, context):
            # 模拟节点把截图 ndarray 塞进 variables (常见场景: prev_match_screenshot)
            context.set_variable("public_str", "ok")
            context.set_variable("frame_buffer", np.zeros((100, 100, 3), dtype=np.uint8))
            return original_execute(self, context)

        WaitNode.execute = patched_execute
        try:
            engine.execute()
        finally:
            WaitNode.execute = original_execute

        # Task 3.3: 过滤 complete 事件 (start 事件不含 variables_snapshot)
        complete_events = [e for e in fake.events if e.get("event") == "node.execute.complete"]
        assert len(complete_events) == 1
        snapshot = complete_events[0]["variables_snapshot"]
        assert snapshot is not None
        # 公共字符串变量应保留
        assert snapshot["public_str"] == "ok"
        # np.ndarray 应被跳过, 不进 snapshot
        assert "frame_buffer" not in snapshot, (
            f"np.ndarray 应被跳过, 但出现在 snapshot 中: {snapshot.keys()}"
        )

    def test_log_node_event_receives_previous_node_fields_for_second_step(self):
        """第二步开始的 JSONL 事件应包含 previous_node_id/previous_node_type/inter_node_gap_ms。"""
        engine, fake = self._make_engine_with_fake_logger([
            {
                "id": "step_a",
                "node_type": "wait",
                "config": {"mode": "fixed", "seconds": 0.01},
            },
            {
                "id": "step_b",
                "node_type": "wait",
                "config": {"mode": "fixed", "seconds": 0.01},
            },
        ], edges=[{"from": "step_a", "to": "step_b"}])

        engine.execute()

        # Task 3.3: 每个节点产生 start+complete 两个事件, 共 4 个.
        # 这里只校验 complete 事件 (含 previous_node_* 字段).
        complete_events = [e for e in fake.events if e.get("event") == "node.execute.complete"]
        assert len(complete_events) == 2
        # 第一个 complete 事件无前置节点（extra=None 或空 dict）
        first_extra = complete_events[0].get("extra") or {}
        assert not first_extra.get("previous_node_id")
        # 第二个 complete 事件应有前置节点信息
        second = complete_events[1]
        extra = second.get("extra") or {}
        assert extra.get("previous_node_id") == "step_a"
        assert extra.get("previous_node_type") == "wait"
        assert isinstance(extra.get("inter_node_gap_ms"), (int, float))
        assert extra["inter_node_gap_ms"] >= 0

    def test_log_node_event_first_step_has_no_previous(self):
        """首节点的 JSONL 事件 extra 中不应有 previous_node_id 字段。"""
        engine, fake = self._make_engine_with_fake_logger([
            {
                "id": "first",
                "node_type": "wait",
                "config": {"mode": "fixed", "seconds": 0.01},
            },
        ])
        engine.execute()
        extra = fake.events[0].get("extra") or {}
        # 首节点无前置，previous_node_id 不应出现或为空
        assert not extra.get("previous_node_id")


# ============================================================
# Test: error_code 透传到 JSONL (spec 阶段 5 — 任务 1.8)
# ============================================================

class TestStructuredLogErrorCodePropagation:
    """engine 应把 AutoResult.error_code 传给 log_node_event 的 error_code 参数。

    覆盖 spec 阶段 5.3：让 AI 诊断时能按 NodeErrorCode 分类失败原因，
    而非解析 error_msg 字符串。
    """

    def setup_method(self):
        self.mock_device = _make_mock_device()

    def _make_engine_with_fake_logger(self, nodes, edges=None):
        engine = PipelineEngine()
        engine.load(_make_pipeline_json(nodes=nodes, edges=edges or []),
                    device=self.mock_device)
        fake = _FakeStructuredLogger()
        import engine.pipeline_engine as engine_mod
        original_get_logger = engine_mod.get_structured_logger
        engine_mod.get_structured_logger = lambda *args, **kwargs: fake
        self._original_get_logger = original_get_logger
        self._engine_mod = engine_mod
        return engine, fake

    def teardown_method(self):
        if hasattr(self, "_original_get_logger"):
            self._engine_mod.get_structured_logger = self._original_get_logger

    def test_error_code_propagates_to_log_node_event(self):
        """节点 result.error_code 应原样传给 log_node_event.error_code。"""
        from gaf_core.error_codes import NodeErrorCode

        engine, fake = self._make_engine_with_fake_logger([
            {
                "id": "step_1",
                "node_type": "wait",
                "config": {"mode": "fixed", "seconds": 0.01},
            },
        ])
        from engine.nodes.wait import WaitNode

        original_execute = WaitNode.execute

        def patched_execute(self, context):
            # 模拟节点主动设置了 error_code（如识别失败节点）
            result = original_execute(self, context)
            result.error_code = NodeErrorCode.NO_MATCH
            return result

        WaitNode.execute = patched_execute
        try:
            engine.execute()
        finally:
            WaitNode.execute = original_execute

        # Task 3.3: 过滤 complete 事件 (start 事件不含 error_code)
        complete_events = [e for e in fake.events if e.get("event") == "node.execute.complete"]
        assert len(complete_events) == 1
        # error_code 应为字符串值（StrEnum 自动转 str）
        assert complete_events[0]["error_code"] == "NO_MATCH"

    def test_error_code_defaults_to_empty_for_successful_node(self):
        """成功节点的 error_code 默认为空字符串。"""
        engine, fake = self._make_engine_with_fake_logger([
            {
                "id": "step_1",
                "node_type": "wait",
                "config": {"mode": "fixed", "seconds": 0.01},
            },
        ])
        engine.execute()
        # engine 传 "" 给 log_node_event（log_node_event 内部会省略）
        # Task 3.3: 过滤 complete 事件 (start 事件不含 error_code)
        complete_events = [e for e in fake.events if e.get("event") == "node.execute.complete"]
        assert len(complete_events) == 1
        assert complete_events[0]["error_code"] == ""


# ============================================================
# Test: node.execute.start 事件 + previous_node_result_data (N192 A3/A4 P2)
# ============================================================

class TestStructuredLogNodeExecuteStart:
    """engine 应在节点开始执行前写 node.execute.start 事件, 并在后继节点的
    complete 事件中带 previous_node_result_data 字段.

    覆盖 N192 A3 P2 (日志分段: 让 AI 从 JSONL 反推"卡在第几个节点") 和
    N192 A4 P2 (节点链路可追溯: 前驱 result_data → 当前节点输入数据流).
    """

    def setup_method(self):
        self.mock_device = _make_mock_device()

    def _make_engine_with_fake_logger(self, nodes, edges=None):
        engine = PipelineEngine()
        engine.load(_make_pipeline_json(nodes=nodes, edges=edges or []),
                    device=self.mock_device)
        fake = _FakeStructuredLogger()
        import engine.pipeline_engine as engine_mod
        original_get_logger = engine_mod.get_structured_logger
        engine_mod.get_structured_logger = lambda *args, **kwargs: fake
        self._original_get_logger = original_get_logger
        self._engine_mod = engine_mod
        return engine, fake

    def teardown_method(self):
        if hasattr(self, "_original_get_logger"):
            self._engine_mod.get_structured_logger = self._original_get_logger

    def test_node_execute_start_event_emitted_with_input_config(self):
        """节点开始执行前应该写 node.execute.start 事件, 含 input_config."""
        engine, fake = self._make_engine_with_fake_logger([
            {
                "id": "step_1",
                "node_type": "wait",
                "config": {"mode": "fixed", "seconds": 0.01},
            },
        ])
        engine.execute()

        start_events = [e for e in fake.events if e.get("event") == "node.execute.start"]
        assert len(start_events) == 1, (
            f"Expected 1 start event, got {len(start_events)}; "
            f"all events: {[e.get('event') for e in fake.events]}"
        )
        evt = start_events[0]
        assert evt["node_id"] == "step_1"
        assert evt["node_type"] == "wait"
        # 注意: _FakeStructuredLogger 不合并 extra (与真实 log_node_event 的
        # payload.update(extra) 行为不同), extra 作为独立 dict 保留. 真实
        # JSONL 文件中 input_config 会被合并到顶层 (见 TestRetryFallbackJsonlEvents
        # 用 Path 读真实文件验证).
        assert "extra" in evt, f"missing extra in start event: {evt}"
        extra = evt["extra"] or {}
        assert "input_config" in extra, f"missing input_config in extra: {extra}"
        assert extra["input_config"].get("mode") == "fixed"
        assert extra["input_config"].get("seconds") == 0.01

    def test_node_execute_start_emitted_before_complete(self):
        """start 事件应该在 complete 事件之前."""
        engine, fake = self._make_engine_with_fake_logger([
            {
                "id": "step_1",
                "node_type": "wait",
                "config": {"mode": "fixed", "seconds": 0.01},
            },
        ])
        engine.execute()

        event_types = [e.get("event") for e in fake.events]
        # 应同时有 start 和 complete
        assert "node.execute.start" in event_types
        assert "node.execute.complete" in event_types
        # start 应该在 complete 之前
        start_idx = event_types.index("node.execute.start")
        complete_idx = event_types.index("node.execute.complete")
        assert start_idx < complete_idx, (
            f"start event should come before complete; "
            f"order: {event_types}"
        )

    def test_complete_event_includes_previous_node_result_data(self):
        """第二个节点的 complete 事件应含 previous_node_result_data."""
        from engine.nodes.wait import WaitNode

        original_execute = WaitNode.execute

        def patched_execute(self, context):
            # 让第一个节点产出 result.data 以便后继节点能看到
            result = original_execute(self, context)
            if self.id == "step_1":
                result.data = {"step1_marker": "hello", "value": 42}
            return result

        WaitNode.execute = patched_execute
        try:
            engine, fake = self._make_engine_with_fake_logger([
                {
                    "id": "step_1",
                    "node_type": "wait",
                    "config": {"mode": "fixed", "seconds": 0.01},
                },
                {
                    "id": "step_2",
                    "node_type": "wait",
                    "config": {"mode": "fixed", "seconds": 0.01},
                },
            ])
            engine.execute()
        finally:
            WaitNode.execute = original_execute

        complete_events = [
            e for e in fake.events
            if e.get("event") == "node.execute.complete"
        ]
        assert len(complete_events) == 2
        # 第二个节点的 complete 事件应含 previous_node_result_data
        # 注意: _FakeStructuredLogger 不合并 extra, previous_node_result_data
        # 在 evt["extra"] 里 (真实 JSONL 会合并到顶层).
        n2_complete = [e for e in complete_events if e.get("node_id") == "step_2"]
        assert len(n2_complete) == 1
        evt = n2_complete[0]
        assert "extra" in evt
        extra = evt["extra"] or {}
        assert "previous_node_result_data" in extra, (
            f"missing previous_node_result_data in extra: {extra}"
        )
        prev_data = extra["previous_node_result_data"]
        assert prev_data is not None
        assert prev_data.get("step1_marker") == "hello"
        assert prev_data.get("value") == 42

    def test_complete_event_no_previous_node_result_data_for_first_node(self):
        """第一个节点 (无前驱) 的 complete 事件不应有 previous_node_result_data."""
        engine, fake = self._make_engine_with_fake_logger([
            {
                "id": "step_1",
                "node_type": "wait",
                "config": {"mode": "fixed", "seconds": 0.01},
            },
        ])
        engine.execute()

        complete_events = [
            e for e in fake.events
            if e.get("event") == "node.execute.complete"
        ]
        assert len(complete_events) == 1
        # 第一个节点 _step_results 此时为空 (还没追加), extra 不含 previous_node_result_data
        # (因为 self._previous_node_id 也是空, extra 本身就是 None)
        evt = complete_events[0]
        extra = evt.get("extra") or {}
        assert "previous_node_result_data" not in extra


# ============================================================
# Test: previous_node_result_data 按字段重要性分级截断 (N193 Task 5.2)
# ============================================================

class TestPreviousNodeResultDataPriorityTruncation:
    """N193 Task 5.2: previous_node_result_data 应按字段重要性分级截断.

    P0 诊断关键字段 (confidence / match_loc / coord_system) 必须保留,
    P2 大对象 (detections / boxes) 替换为摘要, 让 AI 从 JSONL 就能定位
    失败上下文.
    """

    def test_preserves_p0_priority_fields_in_large_result(self):
        """大 result 中 P0 字段 (confidence/match_loc/coord_system) 应保留."""
        from engine.pipeline_engine import _truncate_result_data_priority

        # 模拟一个 template_match 节点的大 result_data:
        # 含 P0 字段 + P2 大对象 + P3 其他字段
        large_data = {
            # P0 必保字段
            "confidence": 0.85,
            "threshold": 0.8,
            "match_loc": {"x": 960, "y": 540},
            "coord_system": "logical",
            "source": "template_match_node",
            "success": True,
            "node_id": "step_1",
            "error_code": "",
            # P2 大对象 (应被替换为摘要)
            "detections": [{"box": [i, i, i+10, i+10]} for i in range(100)],
            "boxes": [[i, i, i+10, i+10] for i in range(100)],
            "screenshot_path": "/very/long/path/" + "x" * 200,
            # P3 其他字段
            "extra_info": "y" * 800,
        }

        result = _truncate_result_data_priority(large_data, max_chars=1000)

        # P0 字段应完整保留
        assert result["confidence"] == 0.85
        assert result["threshold"] == 0.8
        assert result["match_loc"] == {"x": 960, "y": 540}
        assert result["coord_system"] == "logical"
        assert result["source"] == "template_match_node"
        assert result["success"] is True
        assert result["node_id"] == "step_1"

    def test_truncates_p2_large_lists_to_summary(self):
        """P2 大对象 (detections/boxes) 应替换为 {_truncated, _count} 摘要."""
        from engine.pipeline_engine import _truncate_result_data_priority

        large_data = {
            "confidence": 0.9,
            "coord_system": "logical",
            "detections": [{"box": [i, i, i+10, i+10]} for i in range(50)],
            "boxes": [[i, i, i+10, i+10] for i in range(50)],
        }

        result = _truncate_result_data_priority(large_data, max_chars=1000)

        # P2 字段应被替换为摘要
        assert isinstance(result["detections"], dict)
        assert result["detections"].get("_truncated") is True
        assert result["detections"].get("_count") == 50
        assert isinstance(result["boxes"], dict)
        assert result["boxes"].get("_truncated") is True
        assert result["boxes"].get("_count") == 50

    def test_small_result_preserved_as_is(self):
        """小 result_data 应原样保留 (不截断)."""
        from engine.pipeline_engine import _truncate_result_data_priority

        small_data = {
            "confidence": 0.95,
            "match_loc": {"x": 100, "y": 200},
            "coord_system": "logical",
        }

        result = _truncate_result_data_priority(small_data, max_chars=1000)
        assert result == small_data

    def test_non_dict_returns_truncated_value(self):
        """非 dict 输入应回退到 _truncate_dict."""
        from engine.pipeline_engine import _truncate_result_data_priority

        # 字符串输入
        s = "x" * 2000
        result = _truncate_result_data_priority(s, max_chars=1000)
        assert isinstance(result, dict)
        assert result.get("_truncated") is True

    def test_none_returns_none(self):
        """None 输入应返回 None."""
        from engine.pipeline_engine import _truncate_result_data_priority

        assert _truncate_result_data_priority(None) is None

    def test_p0_always_preserved_even_when_total_exceeds_limit(self):
        """总长度超限时, P0 字段始终保留, P3/P2/P1 依次降级."""
        from engine.pipeline_engine import _truncate_result_data_priority

        # 构造超大 result: P0 字段 + 大量 P3 字段
        huge_data = {
            # P0
            "confidence": 0.88,
            "match_loc": {"x": 500, "y": 300},
            "coord_system": "physical",
            # 大量 P3 字段 (强制总长度超限)
            **{f"field_{i}": "z" * 200 for i in range(20)},
            # P2 大对象
            "detections": [{"box": [i, i, i+10, i+10]} for i in range(30)],
        }

        result = _truncate_result_data_priority(huge_data, max_chars=1000)

        # P0 必须保留
        assert result["confidence"] == 0.88
        assert result["match_loc"] == {"x": 500, "y": 300}
        assert result["coord_system"] == "physical"


# ============================================================
# Test: post_verify 强验证集成 (spec 阶段 3 — 任务 3.2)
# ============================================================

class TestPostVerifyIntegration:
    """engine 应在节点成功后执行 post_verify 配置的验证。

    场景：节点自身 execute 成功，但需要进一步验证屏幕状态符合预期
    （如点击后确认弹窗已关闭、OCR 后确认目标文字出现）。
    post_verify 失败时把节点标记为失败，error_code=POST_VERIFY_FAILED。
    """

    def setup_method(self):
        self.mock_device = _make_mock_device()

    def _make_engine_with_verifier(self, nodes, mock_verifier):
        """构造 engine 并注入 mock_verifier。"""
        engine = PipelineEngine()
        engine.load(_make_pipeline_json(nodes=nodes),
                    device=self.mock_device)
        engine.set_verifier(mock_verifier)
        return engine

    def test_post_verify_runs_when_node_succeeds(self):
        """节点成功后应调用 verifier.verify(post_verify 配置)。"""
        mock_verifier = MagicMock()
        mock_verifier.verify.return_value = success_result(data={"matched": True})

        engine = self._make_engine_with_verifier([
            {
                "id": "step_1",
                "node_type": "wait",
                "config": {
                    "mode": "fixed", "seconds": 0.01,
                    "post_verify": {"type": "exist", "template": "ok.png"},
                },
            },
        ], mock_verifier)

        result = engine.execute()
        assert result.success
        mock_verifier.verify.assert_called_once()
        # 传入 verify 的应是 post_verify 配置 dict
        call_arg = mock_verifier.verify.call_args[0][0]
        assert call_arg["type"] == "exist"
        assert call_arg["template"] == "ok.png"

    def test_post_verify_skipped_when_not_configured(self):
        """没有 post_verify 配置时不应调用 verifier。"""
        mock_verifier = MagicMock()
        engine = self._make_engine_with_verifier([
            {
                "id": "step_1",
                "node_type": "wait",
                "config": {"mode": "fixed", "seconds": 0.01},
            },
        ], mock_verifier)

        result = engine.execute()
        assert result.success
        mock_verifier.verify.assert_not_called()

    def test_post_verify_skipped_when_node_fails(self):
        """节点自身失败时不应再调用 post_verify。"""
        mock_verifier = MagicMock()
        engine = self._make_engine_with_verifier([
            {
                "id": "step_1",
                "node_type": "wait",
                "config": {
                    "mode": "invalid_mode",
                    "post_verify": {"type": "exist", "template": "ok.png"},
                },
            },
        ], mock_verifier)

        result = engine.execute()
        assert not result.success
        mock_verifier.verify.assert_not_called()

    def test_post_verify_failed_marks_node_failed(self):
        """post_verify 失败应把节点标记为失败 + error_code=POST_VERIFY_FAILED。"""
        from core.result import fail_result

        mock_verifier = MagicMock()
        mock_verifier.verify.return_value = fail_result(error_msg="模板未找到")

        engine = self._make_engine_with_verifier([
            {
                "id": "step_1",
                "node_type": "wait",
                "config": {
                    "mode": "fixed", "seconds": 0.01,
                    "post_verify": {"type": "exist", "template": "ok.png"},
                },
            },
        ], mock_verifier)

        result = engine.execute()
        # pipeline 整体失败
        assert not result.success
        assert len(result.step_results) == 1
        step = result.step_results[0]
        # 节点被标记失败
        assert not step.success
        assert step.error_code == "POST_VERIFY_FAILED"
        # 错误消息包含 post_verify 失败原因
        assert "模板未找到" in step.error_msg

    def test_post_verify_no_verifier_injected_skips_silently(self):
        """未注入 verifier 时 post_verify 配置应被静默跳过（向后兼容）。"""
        engine = PipelineEngine()
        engine.load(_make_pipeline_json([
            {
                "id": "step_1",
                "node_type": "wait",
                "config": {
                    "mode": "fixed", "seconds": 0.01,
                    "post_verify": {"type": "exist", "template": "ok.png"},
                },
            },
        ]), device=self.mock_device)
        # 不调用 set_verifier

        result = engine.execute()
        # 不应抛异常，节点成功
        assert result.success

    def test_post_verify_exception_caught_and_marks_failed(self):
        """verifier.verify 抛异常时节点应被标记失败，不应传播异常。"""
        mock_verifier = MagicMock()
        mock_verifier.verify.side_effect = RuntimeError("verifier crashed")

        engine = self._make_engine_with_verifier([
            {
                "id": "step_1",
                "node_type": "wait",
                "config": {
                    "mode": "fixed", "seconds": 0.01,
                    "post_verify": {"type": "exist", "template": "ok.png"},
                },
            },
        ], mock_verifier)

        result = engine.execute()
        assert not result.success
        step = result.step_results[0]
        assert step.error_code == "POST_VERIFY_FAILED"
        assert "verifier crashed" in step.error_msg
