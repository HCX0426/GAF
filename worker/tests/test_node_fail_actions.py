"""动作类节点的 fail_result 三要素（long_press / swipe / key_press / wait 等 14 个）。

从 ``test_node_fail_diagnostics.py`` 按被测场景拆出（TD-437）: 只搬代码, 断言未改。
"""
from unittest.mock import MagicMock

import pytest
from core.error_codes import NodeErrorCode

from worker.tests.node_fail_test_helpers import _make_context, _make_node

pytestmark = pytest.mark.unit

class TestLongPressFailDiagnostics:
    """long_press 节点 fail_result 诊断字段测试."""

    def test_device_none_device_disconnected(self):
        """device=None → DEVICE_DISCONNECTED + 诊断字段 (button/duration_ms)."""
        node = _make_node("long_press", node_id="lp_1", config={
            "x": 10, "y": 20, "button": "right", "duration_ms": 500,
        })
        ctx = _make_context(device=None)
        result = node.execute(ctx)

        assert not result.success
        assert result.error_code == NodeErrorCode.DEVICE_DISCONNECTED.value
        assert result.node_id == "lp_1"
        assert result.node_type == "long_press"
        assert result.data is not None
        assert result.data.get("coord_system") == "legacy"
        assert result.data.get("button") == "right"
        assert result.data.get("duration_ms") == 500

    def test_coord_invalid_for_unsupported_type(self):
        """坐标解析失败 (list 类型) → COORD_INVALID + 诊断字段."""
        node = _make_node("long_press", node_id="lp_2", config={
            "x": [1, 2], "y": 20,
        })
        device = MagicMock()
        ctx = _make_context(device=device)
        result = node.execute(ctx)

        assert not result.success
        assert result.error_code == NodeErrorCode.COORD_INVALID.value
        assert result.node_id == "lp_2"
        assert result.node_type == "long_press"
        assert result.data is not None
        assert result.data.get("coord_system") == "legacy"


class TestSwipeFailDiagnostics:
    """swipe 节点 fail_result 诊断字段测试."""

    def test_device_none_device_disconnected(self):
        """device=None → DEVICE_DISCONNECTED + 诊断字段 (duration)."""
        node = _make_node("swipe", node_id="sw_1", config={
            "x1": 0, "y1": 0, "x2": 100, "y2": 100, "duration": 500,
        })
        ctx = _make_context(device=None)
        result = node.execute(ctx)

        assert not result.success
        assert result.error_code == NodeErrorCode.DEVICE_DISCONNECTED.value
        assert result.node_id == "sw_1"
        assert result.node_type == "swipe"
        assert result.data is not None
        assert result.data.get("coord_system") == "legacy"
        assert result.data.get("duration") == 500


class TestKeyPressFailDiagnostics:
    """key_press 节点 fail_result 诊断字段测试."""

    def test_device_none_device_disconnected(self):
        """device=None → DEVICE_DISCONNECTED + 诊断字段 (key/modifiers)."""
        node = _make_node("key_press", node_id="kp_1", config={
            "key": "enter", "modifiers": ["ctrl"],
        })
        ctx = _make_context(device=None)
        result = node.execute(ctx)

        assert not result.success
        assert result.error_code == NodeErrorCode.DEVICE_DISCONNECTED.value
        assert result.node_id == "kp_1"
        assert result.node_type == "key_press"
        assert result.data is not None
        assert result.data.get("coord_system") == "legacy"
        assert result.data.get("key") == "enter"
        assert result.data.get("modifiers") == ["ctrl"]

    def test_empty_key_param_invalid(self):
        """空 key → PARAM_INVALID + 诊断字段."""
        node = _make_node("key_press", node_id="kp_2", config={"key": ""})
        device = MagicMock()
        ctx = _make_context(device=device)
        result = node.execute(ctx)

        assert not result.success
        assert result.error_code == NodeErrorCode.PARAM_INVALID.value
        assert result.node_id == "kp_2"
        assert result.node_type == "key_press"
        assert result.data is not None
        assert result.data.get("coord_system") == "legacy"


class TestTextInputFailDiagnostics:
    """text_input 节点 fail_result 诊断字段测试."""

    def test_device_none_device_disconnected(self):
        """device=None → DEVICE_DISCONNECTED + 诊断字段 (text/clear_before)."""
        node = _make_node("text_input", node_id="ti_1", config={
            "text": "hello", "clear_before": True,
        })
        ctx = _make_context(device=None)
        result = node.execute(ctx)

        assert not result.success
        assert result.error_code == NodeErrorCode.DEVICE_DISCONNECTED.value
        assert result.node_id == "ti_1"
        assert result.node_type == "text_input"
        assert result.data is not None
        assert result.data.get("coord_system") == "legacy"
        assert result.data.get("text") == "hello"
        assert result.data.get("clear_before") is True

    def test_empty_text_param_invalid(self):
        """空 text → PARAM_INVALID + 诊断字段."""
        node = _make_node("text_input", node_id="ti_2", config={"text": ""})
        device = MagicMock()
        ctx = _make_context(device=device)
        result = node.execute(ctx)

        assert not result.success
        assert result.error_code == NodeErrorCode.PARAM_INVALID.value
        assert result.node_id == "ti_2"
        assert result.node_type == "text_input"
        assert result.data is not None
        assert result.data.get("coord_system") == "legacy"


class TestWheelFailDiagnostics:
    """wheel 节点 fail_result 诊断字段测试."""

    def test_device_none_device_disconnected(self):
        """device=None → DEVICE_DISCONNECTED + 诊断字段 (delta)."""
        node = _make_node("wheel", node_id="wh_1", config={
            "x": 10, "y": 20, "delta": 240,
        })
        ctx = _make_context(device=None)
        result = node.execute(ctx)

        assert not result.success
        assert result.error_code == NodeErrorCode.DEVICE_DISCONNECTED.value
        assert result.node_id == "wh_1"
        assert result.node_type == "wheel"
        assert result.data is not None
        assert result.data.get("coord_system") == "legacy"
        assert result.data.get("delta") == 240

    def test_coord_invalid_for_unsupported_type(self):
        """坐标解析失败 (list 类型) → COORD_INVALID + 诊断字段."""
        node = _make_node("wheel", node_id="wh_2", config={
            "x": [1, 2], "y": 20,
        })
        device = MagicMock()
        ctx = _make_context(device=device)
        result = node.execute(ctx)

        assert not result.success
        assert result.error_code == NodeErrorCode.COORD_INVALID.value
        assert result.node_id == "wh_2"
        assert result.node_type == "wheel"
        assert result.data is not None
        assert result.data.get("coord_system") == "legacy"


class TestMultiSwipeFailDiagnostics:
    """multi_swipe 节点 fail_result 诊断字段测试."""

    def test_device_none_device_disconnected(self):
        """device=None → DEVICE_DISCONNECTED + 诊断字段 (parallel/swipes_count)."""
        node = _make_node("multi_swipe", node_id="ms_1", config={
            "swipes": [{"x1": 0, "y1": 0, "x2": 100, "y2": 100}],
            "parallel": True,
        })
        ctx = _make_context(device=None)
        result = node.execute(ctx)

        assert not result.success
        assert result.error_code == NodeErrorCode.DEVICE_DISCONNECTED.value
        assert result.node_id == "ms_1"
        assert result.node_type == "multi_swipe"
        assert result.data is not None
        assert result.data.get("coord_system") == "legacy"
        assert result.data.get("parallel") is True
        assert result.data.get("swipes_count") == 1

    def test_empty_swipes_param_invalid(self):
        """空 swipes 列表 → PARAM_INVALID + 诊断字段."""
        node = _make_node("multi_swipe", node_id="ms_2", config={"swipes": []})
        device = MagicMock()
        ctx = _make_context(device=device)
        result = node.execute(ctx)

        assert not result.success
        assert result.error_code == NodeErrorCode.PARAM_INVALID.value
        assert result.node_id == "ms_2"
        assert result.node_type == "multi_swipe"
        assert result.data is not None
        assert result.data.get("coord_system") == "legacy"
        assert result.data.get("swipes_count") == 0


class TestMultiTouchFailDiagnostics:
    """multi_touch 节点 fail_result 诊断字段测试."""

    def test_device_none_device_disconnected(self):
        """device=None → DEVICE_DISCONNECTED + 诊断字段 (parallel/touches_count)."""
        node = _make_node("multi_touch", node_id="mt_1", config={
            "touches": [{"action": "down", "x": 0, "y": 0}],
            "parallel": False,
        })
        ctx = _make_context(device=None)
        result = node.execute(ctx)

        assert not result.success
        assert result.error_code == NodeErrorCode.DEVICE_DISCONNECTED.value
        assert result.node_id == "mt_1"
        assert result.node_type == "multi_touch"
        assert result.data is not None
        assert result.data.get("coord_system") == "legacy"
        assert result.data.get("parallel") is False
        assert result.data.get("touches_count") == 1

    def test_empty_touches_param_invalid(self):
        """空 touches 列表 → PARAM_INVALID + 诊断字段."""
        node = _make_node("multi_touch", node_id="mt_2", config={"touches": []})
        device = MagicMock()
        ctx = _make_context(device=device)
        result = node.execute(ctx)

        assert not result.success
        assert result.error_code == NodeErrorCode.PARAM_INVALID.value
        assert result.node_id == "mt_2"
        assert result.node_type == "multi_touch"
        assert result.data is not None
        assert result.data.get("coord_system") == "legacy"

    def test_invalid_action_param_invalid(self):
        """非法 action → PARAM_INVALID + 诊断字段 (touch_index/action)."""
        node = _make_node("multi_touch", node_id="mt_3", config={
            "touches": [{"action": "invalid_action", "x": 0, "y": 0}],
        })
        device = MagicMock()
        ctx = _make_context(device=device)
        result = node.execute(ctx)

        assert not result.success
        assert result.error_code == NodeErrorCode.PARAM_INVALID.value
        assert result.node_id == "mt_3"
        assert result.node_type == "multi_touch"
        assert result.data is not None
        assert result.data.get("coord_system") == "legacy"
        assert result.data.get("touch_index") == 0
        assert result.data.get("action") == "invalid_action"


class TestMultiScrollFailDiagnostics:
    """multi_scroll 节点 fail_result 诊断字段测试."""

    def test_device_none_device_disconnected(self):
        """device=None → DEVICE_DISCONNECTED + 诊断字段 (parallel/scrolls_count)."""
        node = _make_node("multi_scroll", node_id="msc_1", config={
            "scrolls": [{"x": 0, "y": 0, "delta": 120}],
            "parallel": True,
        })
        ctx = _make_context(device=None)
        result = node.execute(ctx)

        assert not result.success
        assert result.error_code == NodeErrorCode.DEVICE_DISCONNECTED.value
        assert result.node_id == "msc_1"
        assert result.node_type == "multi_scroll"
        assert result.data is not None
        assert result.data.get("coord_system") == "legacy"
        assert result.data.get("parallel") is True
        assert result.data.get("scrolls_count") == 1

    def test_empty_scrolls_param_invalid(self):
        """空 scrolls 列表 → PARAM_INVALID + 诊断字段."""
        node = _make_node("multi_scroll", node_id="msc_2", config={"scrolls": []})
        device = MagicMock()
        ctx = _make_context(device=device)
        result = node.execute(ctx)

        assert not result.success
        assert result.error_code == NodeErrorCode.PARAM_INVALID.value
        assert result.node_id == "msc_2"
        assert result.node_type == "multi_scroll"
        assert result.data is not None
        assert result.data.get("coord_system") == "legacy"


class TestWaitFailDiagnostics:
    """wait 节点 fail_result 诊断字段测试."""

    def test_unknown_mode_param_invalid(self):
        """未知 mode → PARAM_INVALID + 诊断字段 (mode)."""
        node = _make_node("wait", node_id="wt_1", config={"mode": "invalid_mode"})
        ctx = _make_context(device=None)
        result = node.execute(ctx)

        assert not result.success
        assert result.error_code == NodeErrorCode.PARAM_INVALID.value
        assert result.node_id == "wt_1"
        assert result.node_type == "wait"
        assert result.data is not None
        assert result.data.get("coord_system") == "legacy"
        assert result.data.get("mode") == "invalid_mode"

    def test_stable_no_device_device_disconnected(self):
        """stable 模式 device=None → DEVICE_DISCONNECTED + 诊断字段."""
        node = _make_node("wait", node_id="wt_2", config={
            "mode": "stable", "max_wait": 1.0,
        })
        ctx = _make_context(device=None)
        result = node.execute(ctx)

        assert not result.success
        assert result.error_code == NodeErrorCode.DEVICE_DISCONNECTED.value
        assert result.node_id == "wt_2"
        assert result.node_type == "wait"
        assert result.data is not None
        assert result.data.get("coord_system") == "legacy"
        assert result.data.get("mode") == "stable"

    def test_template_no_device_device_disconnected(self):
        """template 模式 device=None → DEVICE_DISCONNECTED + 诊断字段."""
        node = _make_node("wait", node_id="wt_3", config={
            "mode": "template", "template": "x.png", "max_wait": 1.0,
        })
        ctx = _make_context(device=None)
        result = node.execute(ctx)

        assert not result.success
        assert result.error_code == NodeErrorCode.DEVICE_DISCONNECTED.value
        assert result.node_id == "wt_3"
        assert result.node_type == "wait"
        assert result.data is not None
        assert result.data.get("coord_system") == "legacy"

    def test_ocr_no_text_param_invalid(self):
        """ocr 模式无 text → PARAM_INVALID + 诊断字段."""
        node = _make_node("wait", node_id="wt_4", config={
            "mode": "ocr", "max_wait": 1.0,
        })
        device = MagicMock()
        ctx = _make_context(device=device)
        result = node.execute(ctx)

        assert not result.success
        assert result.error_code == NodeErrorCode.PARAM_INVALID.value
        assert result.node_id == "wt_4"
        assert result.node_type == "wait"
        assert result.data is not None
        assert result.data.get("coord_system") == "legacy"


class TestMonitorFailDiagnostics:
    """monitor 节点 fail_result 诊断字段测试."""

    def test_unknown_action_param_invalid(self):
        """未知 action → PARAM_INVALID + 诊断字段 (action)."""
        node = _make_node("monitor", node_id="mn_1", config={"action": "invalid_action"})
        ctx = _make_context(device=None)
        result = node.execute(ctx)

        assert not result.success
        assert result.error_code == NodeErrorCode.PARAM_INVALID.value
        assert result.node_id == "mn_1"
        assert result.node_type == "monitor"
        assert result.data is not None
        assert result.data.get("coord_system") == "legacy"
        assert result.data.get("action") == "invalid_action"


class TestDeviceControlFailDiagnostics:
    """device_control 节点 fail_result 诊断字段测试."""

    def test_unknown_action_param_invalid(self):
        """未知 action → PARAM_INVALID + 诊断字段 (action)."""
        node = _make_node("device_control", node_id="dc_1", config={"action": "invalid_action"})
        ctx = _make_context(device=None)
        result = node.execute(ctx)

        assert not result.success
        assert result.error_code == NodeErrorCode.PARAM_INVALID.value
        assert result.node_id == "dc_1"
        assert result.node_type == "device_control"
        assert result.data is not None
        assert result.data.get("coord_system") == "legacy"
        assert result.data.get("action") == "invalid_action"


class TestGotoFailDiagnostics:
    """goto 节点 fail_result 诊断字段测试."""

    def test_empty_target_param_invalid(self):
        """空 target_node_id + label → PARAM_INVALID + 诊断字段 (target_node_id/label)."""
        node = _make_node("goto", node_id="gt_1", config={})
        ctx = _make_context(device=None)
        result = node.execute(ctx)

        assert not result.success
        assert result.error_code == NodeErrorCode.PARAM_INVALID.value
        assert result.node_id == "gt_1"
        assert result.node_type == "goto"
        assert result.data is not None
        assert result.data.get("coord_system") == "legacy"
        assert result.data.get("target_node_id") == ""
        assert result.data.get("label") == ""


class TestDirectHitFailDiagnostics:
    """direct_hit 节点 fail_result 诊断字段测试."""

    def test_device_none_device_disconnected(self):
        """device=None → DEVICE_DISCONNECTED + 诊断字段 (button/clicks)."""
        node = _make_node("direct_hit", node_id="dh_1", config={
            "x": 10, "y": 20, "button": "right", "clicks": 2,
        })
        ctx = _make_context(device=None)
        result = node.execute(ctx)

        assert not result.success
        assert result.error_code == NodeErrorCode.DEVICE_DISCONNECTED.value
        assert result.node_id == "dh_1"
        assert result.node_type == "direct_hit"
        assert result.data is not None
        assert result.data.get("coord_system") == "legacy"
        assert result.data.get("button") == "right"
        assert result.data.get("clicks") == 2

    def test_coord_invalid_for_unsupported_type(self):
        """坐标解析失败 (list 类型) → COORD_INVALID + 诊断字段."""
        node = _make_node("direct_hit", node_id="dh_2", config={
            "x": [1, 2], "y": 20,
        })
        device = MagicMock()
        ctx = _make_context(device=device)
        result = node.execute(ctx)

        assert not result.success
        assert result.error_code == NodeErrorCode.COORD_INVALID.value
        assert result.node_id == "dh_2"
        assert result.node_type == "direct_hit"
        assert result.data is not None
        assert result.data.get("coord_system") == "legacy"

    def test_zero_clicks_param_invalid(self):
        """clicks < 1 → PARAM_INVALID + 诊断字段 (clicks)."""
        node = _make_node("direct_hit", node_id="dh_3", config={
            "x": 10, "y": 20, "clicks": 0,
        })
        device = MagicMock()
        ctx = _make_context(device=device)
        result = node.execute(ctx)

        assert not result.success
        assert result.error_code == NodeErrorCode.PARAM_INVALID.value
        assert result.node_id == "dh_3"
        assert result.node_type == "direct_hit"
        assert result.data is not None
        assert result.data.get("coord_system") == "legacy"
        assert result.data.get("clicks") == 0


class TestNNClassifierFailDiagnostics:
    """nn_classifier 节点 fail_result 诊断字段测试."""

    def test_no_model_path_param_invalid(self):
        """空 model_path → PARAM_INVALID + 诊断字段 (model_path/roi/top_k)."""
        node = _make_node("nn_classifier", node_id="nnc_1", config={
            "roi": {"x": 0, "y": 0, "w": 100, "h": 100},
            "top_k": 3,
        })
        ctx = _make_context(device=None)
        result = node.execute(ctx)

        assert not result.success
        assert result.error_code == NodeErrorCode.PARAM_INVALID.value
        assert result.node_id == "nnc_1"
        assert result.node_type == "nn_classifier"
        assert result.data is not None
        assert result.data.get("coord_system") == "legacy"
        assert result.data.get("model_path") == ""
        assert result.data.get("roi") == {"x": 0, "y": 0, "w": 100, "h": 100}
        assert result.data.get("top_k") == 3

    def test_no_image_device_error(self):
        """有 model_path 但无图像 → DEVICE_ERROR + 诊断字段 (image_var_checked)."""
        node = _make_node("nn_classifier", node_id="nnc_2", config={
            "model_path": "/fake/path.onnx",
        })
        ctx = _make_context(device=None)
        result = node.execute(ctx)

        assert not result.success
        assert result.error_code == NodeErrorCode.DEVICE_ERROR.value
        assert result.node_id == "nnc_2"
        assert result.node_type == "nn_classifier"
        assert result.data is not None
        assert result.data.get("coord_system") == "legacy"
        assert result.data.get("model_path") == "/fake/path.onnx"
        assert result.data.get("image_var_checked") == ["image", "screenshot", "last_frame"]


class TestNNRegressorFailDiagnostics:
    """nn_regressor 节点 fail_result 诊断字段测试."""

    def test_no_model_path_param_invalid(self):
        """空 model_path → PARAM_INVALID + 诊断字段 (model_path/roi/output_names)."""
        node = _make_node("nn_regressor", node_id="nnr_1", config={
            "roi": {"x": 0, "y": 0, "w": 100, "h": 100},
            "output_names": ["score"],
        })
        ctx = _make_context(device=None)
        result = node.execute(ctx)

        assert not result.success
        assert result.error_code == NodeErrorCode.PARAM_INVALID.value
        assert result.node_id == "nnr_1"
        assert result.node_type == "nn_regressor"
        assert result.data is not None
        assert result.data.get("coord_system") == "legacy"
        assert result.data.get("model_path") == ""
        assert result.data.get("roi") == {"x": 0, "y": 0, "w": 100, "h": 100}
        assert result.data.get("output_names") == ["score"]

    def test_no_image_device_error(self):
        """有 model_path 但无图像 → DEVICE_ERROR + 诊断字段 (image_var_checked)."""
        node = _make_node("nn_regressor", node_id="nnr_2", config={
            "model_path": "/fake/path.onnx",
        })
        ctx = _make_context(device=None)
        result = node.execute(ctx)

        assert not result.success
        assert result.error_code == NodeErrorCode.DEVICE_ERROR.value
        assert result.node_id == "nnr_2"
        assert result.node_type == "nn_regressor"
        assert result.data is not None
        assert result.data.get("coord_system") == "legacy"
        assert result.data.get("model_path") == "/fake/path.onnx"
        assert result.data.get("image_var_checked") == ["image", "screenshot", "last_frame"]
