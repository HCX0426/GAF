"""PipelineEngine 执行、步骤超时与 AutoResult 元数据自动填充。

从 ``test_pipeline_engine.py`` 按被测单元拆出（TD-437）: 只搬代码, 断言未改。
"""
import base64
import threading
import time
from unittest.mock import MagicMock

import cv2
import numpy as np
import pytest
from engine.context import PipelineContext, PipelineState, StepState
from engine.pipeline_engine import PipelineEngine

pytestmark = pytest.mark.integration

# ============================================================
# 辅助函数（同原文件，逐字复制）
# ============================================================
# Deterministic noise pattern used as a template image for template_match
# and feature_match tests. Encoded as base64 PNG so it can be passed via
# the "template" config key (the node treats strings without path
# separators or image extensions as base64 data).
_rng = np.random.RandomState(42)
_TEMPLATE_PATTERN = _rng.randint(0, 256, size=(100, 100, 3), dtype=np.uint8)

def _encode_bgr_to_b64(img_bgr: np.ndarray) -> str:
    """Encode a BGR numpy array as a base64 PNG string for template configs."""
    ok, buf = cv2.imencode('.png', img_bgr)
    if not ok:
        raise RuntimeError("cv2.imencode failed")
    return base64.b64encode(buf.tobytes()).decode('ascii')

_TEMPLATE_B64 = _encode_bgr_to_b64(_TEMPLATE_PATTERN)

def _make_patterned_screen() -> np.ndarray:
    """Build a 200x200 BGR screen for template/feature match tests.

    Red background satisfies color_detect's HSV red bounds; a 100x100 noise
    patch at top-left provides detectable features for template_match
    (cv2.matchTemplate) and feature_match (ORB/SIFT) to find.
    """
    screen = np.zeros((200, 200, 3), dtype=np.uint8)
    screen[:, :, 2] = 255  # BGR red background
    screen[0:100, 0:100] = _TEMPLATE_PATTERN
    return screen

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
# Test: PipelineEngine
# ============================================================

class TestPipelineEngineBasic:
    """PipelineEngine 基础测试"""

    def setup_method(self):
        self.mock_device = _make_mock_device()

    def test_engine_load_and_execute_simple(self):
        """测试简单两步骤 Pipeline 执行"""
        engine = PipelineEngine()
        engine.load(_make_pipeline_json(
            nodes=[
                {"id": "step1", "node_type": "click", "config": {"x": 10, "y": 20}},
                {"id": "step2", "node_type": "wait", "config": {"seconds": 0.1}},
            ],
            edges=[{"from": "step1", "to": "step2"}],
        ), device=self.mock_device)
        result = engine.execute()
        assert result.success
        assert result.state == PipelineState.COMPLETED
        assert len(result.step_results) == 2

    def test_engine_screenshot_template_click_e2e(self):
        """E2E 测试：截图→模板匹配→点击（全 Mock）"""
        self.mock_device.capture_screen.return_value = _make_patterned_screen()
        engine = PipelineEngine()
        engine.load(_make_pipeline_json(
            nodes=[
                {"id": "screenshot", "node_type": "device_control", "config": {"action": "screenshot"}},
                {"id": "match", "node_type": "template_match", "config": {"threshold": 0.8, "template": _TEMPLATE_B64}},
                {"id": "click_btn", "node_type": "click", "config": {"x": 100, "y": 200}},
            ],
            edges=[
                {"from": "screenshot", "to": "match"},
                {"from": "match", "to": "click_btn"},
            ],
        ), device=self.mock_device)
        result = engine.execute()
        assert result.success
        assert len(result.step_results) == 3
        # 验证中间结果被存储到 context
        ctx = engine.context
        assert ctx.get_variable("match_match_result") is not None

    def test_engine_pause_resume(self):
        """测试 pause/resume 流程"""
        engine = PipelineEngine()
        engine.load(_make_pipeline_json(
            nodes=[
                {"id": "s1", "node_type": "click", "config": {"x": 1, "y": 1}},
                {"id": "s2", "node_type": "wait", "config": {"mode": "fixed", "seconds": 2.0}},
                {"id": "s3", "node_type": "click", "config": {"x": 2, "y": 2}},
            ],
            edges=[
                {"from": "s1", "to": "s2"},
                {"from": "s2", "to": "s3"},
            ],
        ), device=self.mock_device)

        results = []
        pause_applied = []

        def runner():
            results.append(engine.execute())

        t = threading.Thread(target=runner)
        t.start()

        # 等待第一个步骤完成，然后暂停
        time.sleep(0.2)
        engine.pause()
        pause_applied.append(True)
        assert engine.get_current_state() == PipelineState.PAUSED

        # 恢复执行
        time.sleep(0.2)
        engine.resume()
        t.join(timeout=10)

        assert len(results) == 1
        assert results[0].success

    def test_engine_cancel(self):
        """测试 cancel 流程"""
        engine = PipelineEngine()
        engine.load(_make_pipeline_json(
            nodes=[
                {"id": "s1", "node_type": "click", "config": {"x": 1, "y": 1}},
                {"id": "s2", "node_type": "wait", "config": {"mode": "fixed", "seconds": 5.0}},
            ],
            edges=[{"from": "s1", "to": "s2"}],
        ), device=self.mock_device)

        results = []

        def runner():
            results.append(engine.execute())

        t = threading.Thread(target=runner)
        t.start()
        time.sleep(0.2)
        engine.cancel()
        t.join(timeout=10)

        assert len(results) == 1
        assert results[0].state == PipelineState.CANCELLED

    def test_engine_skip_step(self):
        """测试 skip_step"""
        engine = PipelineEngine()
        engine.load(_make_pipeline_json(
            nodes=[
                {"id": "s1", "node_type": "click", "config": {"x": 1, "y": 1}},
                {"id": "s2", "node_type": "wait", "config": {"seconds": 0.1}},
            ],
            edges=[{"from": "s1", "to": "s2"}],
        ), device=self.mock_device)
        # skip_step 在运行时调用才有效，这里先测试接口不报错
        engine.execute()
        engine.skip_step(0)  # 执行完成后跳过已执行的步骤
        assert engine.context.step_states[0].state == StepState.SKIPPED

    def test_engine_get_current_state(self):
        """测试状态获取"""
        engine = PipelineEngine()
        assert engine.get_current_state() == PipelineState.PENDING
        engine.load(_make_pipeline_json(
            nodes=[{"id": "s1", "node_type": "click", "config": {}}],
        ), device=self.mock_device)
        engine.execute()
        assert engine.get_current_state() == PipelineState.COMPLETED

    def test_engine_execute_without_load(self):
        """测试未加载时执行抛出异常"""
        engine = PipelineEngine()
        with pytest.raises(RuntimeError, match="未加载"):
            engine.execute()

    def test_engine_serialize_restore_context(self):
        """测试引擎上下文序列化/恢复"""
        engine = PipelineEngine()
        engine.load(_make_pipeline_json(
            nodes=[
                {"id": "s1", "node_type": "click", "config": {"x": 1}},
                {"id": "s2", "node_type": "wait", "config": {"seconds": 0.1}},
            ],
            edges=[{"from": "s1", "to": "s2"}],
        ), device=self.mock_device)
        engine.execute()

        ctx_data = engine.get_execution_context()
        assert ctx_data is not None
        assert "current_step_index" in ctx_data
        assert "step_states" in ctx_data

        # 恢复到新引擎
        engine2 = PipelineEngine()
        engine2.load(_make_pipeline_json(
            nodes=[
                {"id": "s1", "node_type": "click", "config": {"x": 1}},
                {"id": "s2", "node_type": "wait", "config": {"seconds": 0.1}},
            ],
            edges=[{"from": "s1", "to": "s2"}],
        ))
        engine2.restore_context(ctx_data)
        assert engine2.context.current_step_index > 0

    def test_engine_branch_flow(self):
        """测试带分支的 Pipeline 执行"""
        engine = PipelineEngine()
        engine.load(_make_pipeline_json(
            nodes=[
                {"id": "s1", "node_type": "click", "config": {"x": 1, "y": 1}},
                {"id": "branch1", "node_type": "branch", "config": {
                    "condition_variable": "score",
                    "condition_operator": "gt",
                    "condition_value": 50,
                    "true_node_id": "s_true",
                    "false_node_id": "s_false",
                }},
                {"id": "s_true", "node_type": "click", "config": {"x": 10, "y": 10}},
                {"id": "s_false", "node_type": "wait", "config": {"mode": "fixed", "seconds": 0.1}},
            ],
            edges=[
                {"from": "s1", "to": "branch1"},
                {"from": "s_true", "to": ""},
                {"from": "s_false", "to": ""},
            ],
            entry="s1",
        ), device=self.mock_device)
        # 设置 score > 50，应走 true 分支
        engine._context = PipelineContext(device=self.mock_device)
        engine._context.set_variable("score", 100)

        result = engine.execute()
        assert result.success
        # 应该执行了 s1 + branch1 + s_true (共3步)
        assert len(result.step_results) >= 2

    def test_engine_step_failure_stops(self):
        """测试节点失败导致 Pipeline 停止"""
        engine = PipelineEngine()
        engine.load(_make_pipeline_json(
            nodes=[
                {"id": "s1", "node_type": "key_press", "config": {}},  # 缺少 key 会失败
                {"id": "s2", "node_type": "click", "config": {"x": 1, "y": 1}},
            ],
            edges=[{"from": "s1", "to": "s2"}],
        ), device=self.mock_device)
        result = engine.execute()
        assert not result.success
        assert result.state == PipelineState.FAILED

    def test_max_iterations_reached(self):
        """测试超过最大迭代次数"""
        engine = PipelineEngine()
        engine.set_max_iterations(1)
        engine.load(_make_pipeline_json(
            nodes=[
                {"id": "s1", "node_type": "click", "config": {"x": 1, "y": 1}},
                {"id": "s2", "node_type": "click", "config": {"x": 2, "y": 2}},
            ],
            edges=[{"from": "s1", "to": "s2"}],
        ), device=self.mock_device)
        result = engine.execute()
        assert not result.success
        assert "最大迭代次数" in result.error_msg


class TestStepTimeout:
    """Step-level timeout tests (spec 阶段 2.2)."""

    def setup_method(self):
        self.mock_device = _make_mock_device()

    def test_step_timeout_not_triggered_when_fast(self):
        """A fast node with a generous timeout should complete normally."""
        engine = PipelineEngine()
        engine.load(_make_pipeline_json(
            nodes=[
                {
                    "id": "fast",
                    "node_type": "wait",
                    "config": {"mode": "fixed", "seconds": 0.05, "timeout": 5.0},
                },
            ],
        ), device=self.mock_device)
        result = engine.execute()
        assert result.success
        assert result.state == PipelineState.COMPLETED
        assert len(result.step_results) == 1
        assert result.step_results[0].success

    def test_step_timeout_fires_when_node_hangs(self):
        """A node that sleeps longer than `timeout` should be timed out."""
        engine = PipelineEngine()
        # wait(fixed, seconds=10) would block for 10s; step timeout=0.5s
        # should fire and produce a failure result.
        engine.load(_make_pipeline_json(
            nodes=[
                {
                    "id": "slow",
                    "node_type": "wait",
                    "config": {"mode": "fixed", "seconds": 10.0, "timeout": 0.5},
                },
            ],
        ), device=self.mock_device)
        start = time.monotonic()
        result = engine.execute()
        elapsed = time.monotonic() - start

        # Should fail due to timeout, not succeed after 10s
        assert not result.success
        assert result.state == PipelineState.FAILED
        assert "超时" in result.error_msg or "timeout" in result.error_msg.lower()
        # Should return quickly (well under the 10s the node wanted to sleep)
        assert elapsed < 5.0, f"engine.execute took {elapsed:.1f}s, expected < 5s"

    def test_step_timeout_default_when_not_configured(self):
        """Nodes without `timeout` config use MAX_STEP_TIMEOUT (300s)."""
        from engine.pipeline_engine import MAX_STEP_TIMEOUT
        assert MAX_STEP_TIMEOUT == 300.0

    def test_step_timeout_negative_falls_back_to_max(self):
        """A negative timeout should be rejected by schema validation (minimum: 0)."""
        engine = PipelineEngine()
        engine.load(_make_pipeline_json(
            nodes=[
                {
                    "id": "fast",
                    "node_type": "wait",
                    "config": {"mode": "fixed", "seconds": 0.05, "timeout": -1},
                },
            ],
        ), device=self.mock_device)
        result = engine.execute()
        # Schema validation catches negative timeout before execution
        assert not result.success
        assert "param_invalid" in result.error_msg

    def test_step_timeout_continue_on_error(self):
        """A timed-out node with continue_on_error should not stop the pipeline."""
        engine = PipelineEngine()
        engine.load(_make_pipeline_json(
            nodes=[
                {
                    "id": "slow",
                    "node_type": "wait",
                    "config": {
                        "mode": "fixed", "seconds": 10.0,
                        "timeout": 0.3, "continue_on_error": True,
                    },
                },
                {
                    "id": "next",
                    "node_type": "wait",
                    "config": {"mode": "fixed", "seconds": 0.05},
                },
            ],
            edges=[{"from": "slow", "to": "next"}],
        ), device=self.mock_device)
        result = engine.execute()
        # Pipeline continues past the timed-out node
        assert result.success
        assert len(result.step_results) == 2
        assert not result.step_results[0].success  # slow node timed out
        assert result.step_results[1].success  # next node ran fine


# ============================================================
# Test: AutoResult 节点元数据自动填充 (spec 阶段 3.4.2 — 任务 1.2)
# ============================================================

class TestAutoResultNodeMetadataFilling:
    """engine 应在 _execute_node_step 返回前自动填充 node_id/node_type。

    场景：节点自己返回的 AutoResult 不带 node_id/node_type（向后兼容旧节点），
    engine 拿到 result 后应补全这两个字段，便于后续 JSONL 诊断与失败定位。
    """

    def setup_method(self):
        self.mock_device = _make_mock_device()

    def test_engine_fills_node_id_and_node_type_on_success(self):
        """成功节点的 result 应被 engine 自动填充 node_id/node_type。"""
        engine = PipelineEngine()
        engine.load(_make_pipeline_json(
            nodes=[
                {
                    "id": "step_1",
                    "node_type": "wait",
                    "config": {"mode": "fixed", "seconds": 0.01},
                },
            ],
        ), device=self.mock_device)
        result = engine.execute()
        assert result.success
        assert len(result.step_results) == 1
        step_result = result.step_results[0]
        assert step_result.node_id == "step_1"
        assert step_result.node_type == "wait"

    def test_engine_fills_node_id_and_node_type_on_failure(self):
        """失败节点的 result 也应被填充 node_id/node_type 用于诊断。"""
        engine = PipelineEngine()
        # wait(mode=template, template="") 通过 schema 校验，但执行时立即 fail
        engine.load(_make_pipeline_json(
            nodes=[
                {
                    "id": "bad_step",
                    "node_type": "wait",
                    "config": {"mode": "template", "template": "", "timeout": 0.1},
                },
            ],
        ), device=self.mock_device)
        result = engine.execute()
        # 失败的 pipeline 整体 success=False
        assert not result.success
        assert len(result.step_results) == 1
        step_result = result.step_results[0]
        assert step_result.node_id == "bad_step"
        assert step_result.node_type == "wait"

    def test_engine_does_not_overwrite_node_set_node_id(self):
        """如果节点本身已填充 node_id（如内部子步骤），engine 不应覆盖。"""

        engine = PipelineEngine()
        engine.load(_make_pipeline_json(
            nodes=[
                {
                    "id": "outer_step",
                    "node_type": "wait",
                    "config": {"mode": "fixed", "seconds": 0.01},
                },
            ],
        ), device=self.mock_device)

        # 用 monkey patch 覆盖 wait 节点的 execute，让它返回带 node_id 的 result
        from engine.nodes.wait import WaitNode

        original_execute = WaitNode.execute

        def patched_execute(self, context):
            result = original_execute(self, context)
            # 模拟节点主动设置了 node_id（如子步骤标识）
            result.node_id = "inner_sub_step"
            return result

        WaitNode.execute = patched_execute
        try:
            result = engine.execute()
        finally:
            WaitNode.execute = original_execute

        assert result.success
        # engine 不应覆盖节点主动设置的 node_id
        assert result.step_results[0].node_id == "inner_sub_step"
        # node_type 仍由 engine 填充（节点未主动设置）
        assert result.step_results[0].node_type == "wait"
