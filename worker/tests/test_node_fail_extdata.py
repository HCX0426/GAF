"""扩展动作节点与 data.coord_system 诊断字段。

从 ``test_node_fail_diagnostics.py`` 按被测场景拆出（TD-437）: 只搬代码, 断言未改。
"""
from unittest.mock import MagicMock, patch

import pytest
from core.error_codes import NodeErrorCode
from core.result import fail_result
from engine.nodes._child_runner import run_child

from worker.tests.node_fail_test_helpers import (
    _make_capture_device,
    _make_context,
    _make_node,
)

pytestmark = pytest.mark.unit

class TestAllActionNodesFailResultContract:
    """14 个动作类节点 fail_result 契约: 三要素 + data.coord_system."""

    def test_all_action_node_fail_paths_have_full_metadata(self):
        """扫描性测试: 14 个动作类节点失败场景都返回 node_id + node_type +
        非空 error_code + data.coord_system."""
        screen_none = object()
        device_none = object()

        def build_ctx(marker):
            if marker is device_none:
                return _make_context(device=None)
            if marker is screen_none:
                return _make_context(device=_make_capture_device(screen=None))
            return _make_context(device=_make_capture_device(screen=marker))

        scenarios = [
            # (node_type, config, marker, description)
            ("long_press", {"x": 0, "y": 0}, device_none, "long_press device none"),
            ("long_press", {"x": [1], "y": 0}, MagicMock(), "long_press bad coord"),
            ("swipe", {"x1": 0, "y1": 0, "x2": 1, "y2": 1}, device_none, "swipe device none"),
            ("key_press", {"key": "enter"}, device_none, "key_press device none"),
            ("key_press", {"key": ""}, MagicMock(), "key_press empty key"),
            ("text_input", {"text": "x"}, device_none, "text_input device none"),
            ("text_input", {"text": ""}, MagicMock(), "text_input empty text"),
            ("wheel", {"x": 0, "y": 0}, device_none, "wheel device none"),
            ("wheel", {"x": [1], "y": 0}, MagicMock(), "wheel bad coord"),
            ("multi_swipe", {"swipes": [{"x1": 0, "y1": 0, "x2": 1, "y2": 1}]}, device_none, "multi_swipe device none"),
            ("multi_swipe", {"swipes": []}, MagicMock(), "multi_swipe empty"),
            ("multi_touch", {"touches": [{"action": "down", "x": 0, "y": 0}]}, device_none, "multi_touch device none"),
            ("multi_touch", {"touches": []}, MagicMock(), "multi_touch empty"),
            ("multi_touch", {"touches": [{"action": "bad", "x": 0, "y": 0}]}, MagicMock(), "multi_touch bad action"),
            ("multi_scroll", {"scrolls": [{"x": 0, "y": 0, "delta": 120}]}, device_none, "multi_scroll device none"),
            ("multi_scroll", {"scrolls": []}, MagicMock(), "multi_scroll empty"),
            ("wait", {"mode": "bad_mode"}, device_none, "wait bad mode"),
            ("wait", {"mode": "stable", "max_wait": 0.5}, device_none, "wait stable no device"),
            ("wait", {"mode": "template", "max_wait": 0.5}, device_none, "wait template no device"),
            ("wait", {"mode": "ocr", "max_wait": 0.5}, MagicMock(), "wait ocr no text"),
            ("wait", {"mode": "disappear", "max_wait": 0.5}, device_none, "wait disappear no device"),
            ("monitor", {"action": "bad_action"}, device_none, "monitor bad action"),
            ("device_control", {"action": "bad_action"}, device_none, "device_control bad action"),
            ("goto", {}, device_none, "goto empty target"),
            ("direct_hit", {"x": 0, "y": 0}, device_none, "direct_hit device none"),
            ("direct_hit", {"x": [1], "y": 0}, MagicMock(), "direct_hit bad coord"),
            ("direct_hit", {"x": 0, "y": 0, "clicks": 0}, MagicMock(), "direct_hit zero clicks"),
            ("nn_classifier", {}, device_none, "nn_classifier no model"),
            ("nn_classifier", {"model_path": "/fake.onnx"}, device_none, "nn_classifier no image"),
            ("nn_regressor", {}, device_none, "nn_regressor no model"),
            ("nn_regressor", {"model_path": "/fake.onnx"}, device_none, "nn_regressor no image"),
        ]
        for node_type, config, marker, desc in scenarios:
            node = _make_node(node_type, node_id=f"test_{desc.replace(' ', '_')}", config=config)
            ctx = build_ctx(marker)
            result = node.execute(ctx)
            assert not result.success, f"场景 {desc} 应失败"
            assert result.node_id, f"场景 {desc} 缺 node_id"
            assert result.node_type == node_type, f"场景 {desc} node_type 不匹配"
            assert result.error_code, f"场景 {desc} 缺 error_code"
            assert result.error_code != "", f"场景 {desc} error_code 为空"
            # data 必须含 coord_system (N191 schema 归一化 + N192 A2 诊断字段)
            assert result.data is not None, f"场景 {desc} 缺 data (诊断字段)"
            assert result.data.get("coord_system") == "legacy", (
                f"场景 {desc} data.coord_system 应为 'legacy'"
            )


# ============================================================
# Task 4.28 (P1-17): 7 个节点 fail_result 诊断字段测试
# branch / click / template_match_any / random_delay /
# roi_resolver / neural_network / _child_runner
# ============================================================

class TestBranchFailDiagnosticsData:
    """Task 4.28: branch 节点 fail_result data 诊断字段测试."""

    def test_empty_var_param_invalid_with_data(self):
        """condition_variable 为空 → PARAM_INVALID + data 含 coord_system/condition_variable/expected_value."""
        node = _make_node("branch", node_id="br_d1", config={
            "condition_operator": "eq",
            "condition_value": "expected",
        })
        ctx = _make_context(device=None)
        result = node.execute(ctx)

        assert not result.success
        assert result.error_code == NodeErrorCode.PARAM_INVALID.value
        assert result.node_id == "br_d1"
        assert result.node_type == "branch"
        assert result.data is not None
        assert result.data.get("coord_system") == "legacy"
        assert result.data.get("condition_variable") == ""
        assert result.data.get("expected_value") == "expected"


class TestClickFailDiagnosticsData:
    """Task 4.28: click 节点 fail_result data 诊断字段测试."""

    def test_device_none_with_data(self):
        """device=None → DEVICE_DISCONNECTED + data 含 coord_system/x/y."""
        node = _make_node("click", node_id="clk_d1", config={
            "x": 10, "y": 20, "button": "right",
        })
        ctx = _make_context(device=None)
        result = node.execute(ctx)

        assert not result.success
        assert result.error_code == NodeErrorCode.DEVICE_DISCONNECTED.value
        assert result.node_id == "clk_d1"
        assert result.node_type == "click"
        assert result.data is not None
        assert result.data.get("coord_system") == "legacy"
        assert result.data.get("x") == 10
        assert result.data.get("y") == 20
        assert result.data.get("button") == "right"

    def test_coord_invalid_with_data(self):
        """坐标解析失败 → COORD_INVALID + data 含 coord_system/x/y/resolve_error."""
        node = _make_node("click", node_id="clk_d2", config={
            "x": [1, 2, 3], "y": 20,
        })
        device = MagicMock()
        ctx = _make_context(device=device)
        result = node.execute(ctx)

        assert not result.success
        assert result.error_code == NodeErrorCode.COORD_INVALID.value
        assert result.node_id == "clk_d2"
        assert result.node_type == "click"
        assert result.data is not None
        assert result.data.get("coord_system") == "legacy"
        assert "resolve_error" in result.data

    def test_zero_clicks_with_data(self):
        """clicks < 1 → PARAM_INVALID + data 含 coord_system/x/y/clicks."""
        node = _make_node("click", node_id="clk_d3", config={
            "x": 10, "y": 20, "clicks": 0,
        })
        device = MagicMock()
        ctx = _make_context(device=device)
        result = node.execute(ctx)

        assert not result.success
        assert result.error_code == NodeErrorCode.PARAM_INVALID.value
        assert result.node_id == "clk_d3"
        assert result.node_type == "click"
        assert result.data is not None
        assert result.data.get("coord_system") == "legacy"
        assert result.data.get("x") == 10
        assert result.data.get("y") == 20
        assert result.data.get("clicks") == 0

    def test_success_path_has_coord_system(self):
        """Task 4.33 (P1-22): click 成功路径 result_data 含 coord_system 字段."""
        device = MagicMock()
        device.capture_screen.return_value = None  # 避免 debug 截图
        node = _make_node("click", node_id="clk_s1", config={
            "x": 10, "y": 20, "clicks": 1, "expect_screen_change": False,
        })
        ctx = _make_context(device=device)
        result = node.execute(ctx)

        assert result.success
        assert result.data is not None
        assert result.data.get("coord_system") == "legacy"


class TestTemplateMatchAnyFailDiagnosticsData:
    """Task 4.28: template_match_any 节点 fail_result data 诊断字段测试."""

    def test_empty_templates_param_invalid_with_data(self):
        """templates 为空 → PARAM_INVALID + data 含 coord_system/templates_count/threshold."""
        node = _make_node("template_match_any", node_id="tma_d1", config={
            "threshold": 0.9,
        })
        ctx = _make_context(device=None)
        result = node.execute(ctx)

        assert not result.success
        assert result.error_code == NodeErrorCode.PARAM_INVALID.value
        assert result.node_id == "tma_d1"
        assert result.node_type == "template_match_any"
        assert result.data is not None
        assert result.data.get("coord_system") == "legacy"
        assert result.data.get("templates_count") == 0
        assert result.data.get("threshold") == 0.9

    def test_all_templates_fail_with_data(self):
        """全部模板失败 → NO_MATCH + data 含 coord_system/failed_templates_count."""
        node = _make_node("template_match_any", node_id="tma_d2", config={
            "templates": ["a.png", "b.png"],
            "threshold": 0.8,
        })
        ctx = _make_context(device=None)
        # mock run_child 返回失败, 模拟全部模板未命中
        with patch("engine.nodes.template_match_any.run_child") as mock_rc:
            mock_rc.return_value = fail_result(error_msg="mock fail")
            result = node.execute(ctx)

        assert not result.success
        assert result.error_code == NodeErrorCode.NO_MATCH.value
        assert result.node_id == "tma_d2"
        assert result.node_type == "template_match_any"
        assert result.data is not None
        assert result.data.get("coord_system") == "legacy"
        assert result.data.get("failed_templates_count") == 2
        assert result.data.get("successful_templates_count") == 0


class TestRandomDelayFailDiagnosticsData:
    """Task 4.28: random_delay 节点 fail_result data 诊断字段测试."""

    def test_invalid_min_max_with_data(self):
        """min/max 非法 (字符串) → PARAM_INVALID + data 含 coord_system/min/max."""
        node = _make_node("random_delay", node_id="rd_d1", config={
            "min": "abc", "max": "def",
        })
        ctx = _make_context(device=None)
        result = node.execute(ctx)

        assert not result.success
        assert result.error_code == NodeErrorCode.PARAM_INVALID.value
        assert result.node_id == "rd_d1"
        assert result.node_type == "random_delay"
        assert result.data is not None
        assert result.data.get("coord_system") == "legacy"
        assert result.data.get("min") == "abc"
        assert result.data.get("max") == "def"

    def test_invalid_range_with_data(self):
        """min < 0 → PARAM_INVALID + data 含 coord_system/min/max."""
        node = _make_node("random_delay", node_id="rd_d2", config={
            "min": -1.0, "max": 2.0,
        })
        ctx = _make_context(device=None)
        result = node.execute(ctx)

        assert not result.success
        assert result.error_code == NodeErrorCode.PARAM_INVALID.value
        assert result.node_id == "rd_d2"
        assert result.node_type == "random_delay"
        assert result.data is not None
        assert result.data.get("coord_system") == "legacy"
        assert result.data.get("min") == -1.0
        assert result.data.get("max") == 2.0


class TestROIResolverFailDiagnosticsData:
    """Task 4.28: roi_resolver 节点 fail_result data 诊断字段测试."""

    def test_missing_roi_param_invalid_with_data(self):
        """roi 缺失 → PARAM_INVALID + data 含 coord_system/roi/variable_name."""
        node = _make_node("roi_resolver", node_id="rr_d1", config={})
        ctx = _make_context(device=None)
        result = node.execute(ctx)

        assert not result.success
        assert result.error_code == NodeErrorCode.PARAM_INVALID.value
        assert result.node_id == "rr_d1"
        assert result.node_type == "roi_resolver"
        assert result.data is not None
        assert result.data.get("coord_system") == "legacy"
        assert result.data.get("variable_name") == "rr_d1_roi"
        assert result.data.get("resolved_value") is None

    def test_invalid_roi_param_invalid_with_data(self):
        """roi 为非法 dict → PARAM_INVALID + data 含 coord_system/roi."""
        node = _make_node("roi_resolver", node_id="rr_d2", config={
            "roi": {"x": "abc", "y": 0, "w": 100, "h": 100},
        })
        ctx = _make_context(device=None)
        result = node.execute(ctx)

        assert not result.success
        assert result.error_code == NodeErrorCode.PARAM_INVALID.value
        assert result.node_id == "rr_d2"
        assert result.node_type == "roi_resolver"
        assert result.data is not None
        assert result.data.get("coord_system") == "legacy"


class TestNeuralNetworkFailDiagnosticsData:
    """Task 4.28: neural_network 节点 fail_result data 诊断字段测试."""

    def test_import_error_with_data(self):
        """ImportError → PARAM_INVALID + data 含 coord_system/model_path/framework/mode."""
        node = _make_node("neural_network", node_id="nn_d1", config={
            "mode": "classifier",
            "model_path": "/fake/path.onnx",
            "framework": "onnx",
        })
        ctx = _make_context(device=None)
        # mock nn_recognition 模块导入失败
        with patch.dict("sys.modules", {"engine.nodes.nn_recognition": None}):
            result = node.execute(ctx)

        assert not result.success
        assert result.error_code == NodeErrorCode.PARAM_INVALID.value
        assert result.node_id == "nn_d1"
        assert result.node_type == "neural_network"
        assert result.data is not None
        assert result.data.get("coord_system") == "legacy"
        assert result.data.get("model_path") == "/fake/path.onnx"
        assert result.data.get("framework") == "onnx"
        assert result.data.get("mode") == "classifier"


class TestChildRunnerFailDiagnosticsData:
    """Task 4.28: _child_runner.run_child fail_result data 诊断字段测试."""

    def test_non_dict_spec_with_data(self):
        """非 dict spec → PARAM_INVALID + data 含 coord_system/spec_type."""
        ctx = _make_context(device=None)
        result = run_child("not_a_dict", ctx)

        assert not result.success
        assert result.error_code == NodeErrorCode.PARAM_INVALID.value
        assert result.data is not None
        assert result.data.get("coord_system") == "legacy"
        assert result.data.get("spec_type") == "str"
        assert result.data.get("child_pipeline_id") == ""

    def test_missing_node_type_with_data(self):
        """缺 node_type → PARAM_INVALID + data 含 coord_system/missing_key."""
        ctx = _make_context(device=None)
        result = run_child({"id": "child_1"}, ctx)

        assert not result.success
        assert result.error_code == NodeErrorCode.PARAM_INVALID.value
        assert result.data is not None
        assert result.data.get("coord_system") == "legacy"
        assert result.data.get("missing_key") == "node_type"
        assert result.data.get("child_pipeline_id") == "child_1"

    def test_child_create_exception_with_data(self):
        """child 创建异常 → UNKNOWN + data 含 coord_system/exception_type."""
        ctx = _make_context(device=None)
        # 用一个不存在的 node_type 触发 PipelineNode.create 异常
        result = run_child({
            "id": "child_2",
            "node_type": "nonexistent_node_type_xyz",
            "config": {},
        }, ctx)

        assert not result.success
        assert result.error_code == NodeErrorCode.UNKNOWN.value
        assert result.data is not None
        assert result.data.get("coord_system") == "legacy"
        assert "exception_type" in result.data
        assert result.data.get("child_pipeline_id") == "child_2"
        assert result.data.get("parent_node_id") == ""
        assert result.data.get("depth") == 0
