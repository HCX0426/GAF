"""PipelineNode 基类与 15 种节点类型的 execute。

从 ``test_pipeline_engine.py`` 按被测单元拆出（TD-437）: 只搬代码, 断言未改。
"""
import base64
from unittest.mock import MagicMock, patch

import cv2
import numpy as np
import pytest
from engine.context import PipelineContext
from engine.node import PIPELINE_NODE_REGISTRY, PipelineNode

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
# Test: PipelineNode 基础
# ============================================================

class TestPipelineNodeBase:
    """PipelineNode 基类测试"""

    def test_node_to_dict(self):
        """测试节点序列化为字典"""
        node = PipelineNode(id="n1", name="测试节点", node_type="click", config={"x": 10, "y": 20})
        d = node.to_dict()
        assert d["id"] == "n1"
        assert d["name"] == "测试节点"
        assert d["node_type"] == "click"
        assert d["config"] == {"x": 10, "y": 20}

    def test_node_from_dict(self):
        """测试从字典反序列化节点"""
        data = {"id": "n2", "name": "节点2", "node_type": "wait", "config": {"seconds": 3}}
        node = PipelineNode.from_dict(data)
        assert node.id == "n2"
        assert node.name == "节点2"
        assert node.node_type == "wait"
        assert node.config == {"seconds": 3}

    def test_node_to_from_dict_roundtrip(self):
        """测试序列化/反序列化往返一致性"""
        node = PipelineNode(
            id="n3", name="往返", node_type="click",
            config={"x": 50, "y": 60}, next_node_id="n4"
        )
        d = node.to_dict()
        restored = PipelineNode.from_dict(d)
        assert restored.id == node.id
        assert restored.name == node.name
        assert restored.node_type == node.node_type
        assert restored.config == node.config
        assert restored.next_node_id == node.next_node_id

    def test_node_factory_create_click(self):
        """测试工厂方法创建 click 节点"""
        data = {"id": "nc", "node_type": "click", "config": {"x": 100, "y": 200}}
        node = PipelineNode.create(data)
        assert node.node_type == "click"
        assert node.id == "nc"
        assert isinstance(node, PipelineNode)

    def test_node_factory_unknown_type(self):
        """测试工厂方法对未知类型抛出异常"""
        data = {"id": "nx", "node_type": "unknown_node_type"}
        with pytest.raises(ValueError, match="未知的节点类型"):
            PipelineNode.create(data)

    def test_node_factory_all_15_types_registered(self):
        """测试所有 15 种节点类型已注册"""
        expected_types = {
            "template_match", "ocr", "color_detect", "feature_match",
            "click", "swipe", "key_press", "text_input", "wait",
            "branch", "loop", "goto", "device_control", "monitor", "sub_pipeline",
        }
        assert expected_types.issubset(set(PIPELINE_NODE_REGISTRY.keys()))


# ============================================================
# Test: 15 种节点类型 execute
# ============================================================

class TestAllNodeTypes:
    """所有节点类型的 execute 测试"""

    def setup_method(self):
        self.context = PipelineContext()
        self.mock_device = _make_mock_device()

    def _exec(self, node_type, config=None):
        """辅助：创建节点并执行"""
        data = {"id": f"t_{node_type}", "node_type": node_type, "config": config or {}}
        node = PipelineNode.create(data)
        return node.execute(self.context)

    def test_template_match_node(self):
        """模板匹配节点成功执行"""
        self.context.device = self.mock_device
        self.mock_device.capture_screen.return_value = _make_patterned_screen()
        result = self._exec("template_match", {"threshold": 0.8, "template": _TEMPLATE_B64})
        assert result.success
        assert result.data["confidence"] >= 0.8

    def test_template_match_node_below_threshold(self):
        """模板匹配低于阈值失败"""
        self.context.device = self.mock_device
        result = self._exec("template_match", {"threshold": 0.99})
        assert not result.success

    def test_ocr_node(self):
        """OCR 节点执行"""
        # Force _fallback_mock path: empty registry + RapidOCR import fails
        # so the node returns mock_text='识别文本' without a real OCR engine.
        mock_registry = MagicMock()
        mock_registry.engine_names = []
        self.context.set_variable('_ocr_registry', mock_registry)
        with patch('recognition.ocr.rapid_engine.RapidOCREngine', side_effect=ImportError("test")):
            result = self._exec("ocr", {"expected_text": "识别文本"})
        assert result.success
        assert result.data["text"] == "识别文本"

    def test_ocr_node_mismatch(self):
        """OCR 文本不匹配失败"""
        # Same mock setup as test_ocr_node; mock_text='识别文本' won't match
        # expected_text='不匹配的文本'.
        mock_registry = MagicMock()
        mock_registry.engine_names = []
        self.context.set_variable('_ocr_registry', mock_registry)
        with patch('recognition.ocr.rapid_engine.RapidOCREngine', side_effect=ImportError("test")):
            result = self._exec("ocr", {"expected_text": "不匹配的文本"})
        assert not result.success

    def test_color_detect_node(self):
        """颜色检测节点"""
        self.context.device = self.mock_device
        result = self._exec("color_detect", {"min_area": 10})
        assert result.success
        assert result.data["matched"] is True

    def test_feature_match_node(self):
        """特征匹配节点"""
        self.context.device = self.mock_device
        self.mock_device.capture_screen.return_value = _make_patterned_screen()
        result = self._exec("feature_match", {"min_matches": 10, "template": _TEMPLATE_B64})
        assert result.success
        assert result.data["num_matches"] >= 10

    def test_click_node(self):
        """点击节点"""
        self.context.device = self.mock_device
        result = self._exec("click", {"x": 10, "y": 20})
        assert result.success
        assert result.data["x"] == 10
        assert result.data["y"] == 20

    def test_swipe_node(self):
        """滑动节点"""
        self.context.device = self.mock_device
        result = self._exec("swipe", {"x1": 0, "y1": 0, "x2": 100, "y2": 200})
        assert result.success
        assert result.data["from"] == {"x": 0, "y": 0}
        assert result.data["to"] == {"x": 100, "y": 200}

    def test_key_press_node(self):
        """按键节点"""
        self.context.device = self.mock_device
        result = self._exec("key_press", {"key": "enter"})
        assert result.success
        assert result.data["key"] == "enter"

    def test_key_press_empty(self):
        """按键名为空时失败"""
        result = self._exec("key_press", {})
        assert not result.success

    def test_text_input_node(self):
        """文字输入节点"""
        self.context.device = self.mock_device
        result = self._exec("text_input", {"text": "hello"})
        assert result.success
        assert result.data["text"] == "hello"

    def test_wait_node_fixed(self):
        """等待节点 - 固定时间"""
        result = self._exec("wait", {"mode": "fixed", "seconds": 1.0})
        assert result.success
        assert result.data["mode"] == "fixed"

    def test_wait_node_stable(self):
        """等待节点 - 画面稳定（无 device 时应失败，不再返回 mock 数据）"""
        result = self._exec("wait", {"mode": "stable", "max_wait": 5.0})
        # Real implementation requires a device for screen capture;
        # without one it must fail gracefully instead of returning mock data.
        assert not result.success
        assert "no device" in result.error_msg

    def test_wait_node_template(self):
        """等待节点 - 模板出现（无 device 时应失败，不再返回 mock 数据）"""
        result = self._exec("wait", {"mode": "template", "max_wait": 10.0})
        # Real implementation requires a device for screen capture;
        # without one it must fail gracefully instead of returning mock data.
        assert not result.success
        assert "no device" in result.error_msg

    def test_wait_node_disappear_no_device(self):
        """等待节点 - 模板消失（无 device 时应失败）"""
        result = self._exec("wait", {"mode": "disappear", "max_wait": 5.0})
        assert not result.success
        assert "no device" in result.error_msg

    def test_wait_node_disappear_missing_template(self):
        """等待节点 - 模板消失（缺 template 配置应失败）"""
        # Provide a mock device so we pass the device check, then fail on
        # the missing 'template' config.
        class _StubDevice:
            pass
        self.context.device = _StubDevice()
        result = self._exec("wait", {"mode": "disappear", "max_wait": 5.0})
        assert not result.success
        assert "template" in result.error_msg

    def test_wait_node_disappear_unknown_mode(self):
        """等待节点 - 未知模式应失败"""
        result = self._exec("wait", {"mode": "unknown_mode_xyz", "max_wait": 5.0})
        assert not result.success
        assert "未知等待模式" in result.error_msg

    def test_branch_node_true(self):
        """分支节点 - 条件为真"""
        self.context.set_variable("score", 100)
        result = self._exec("branch", {
            "condition_variable": "score",
            "condition_operator": "gt",
            "condition_value": 50,
            "true_node_id": "n_true",
            "false_node_id": "n_false",
        })
        assert result.success
        assert result.data["condition_result"] is True
        assert result.data["branch_taken"] == "n_true"

    def test_branch_node_false(self):
        """分支节点 - 条件为假"""
        self.context.set_variable("score", 30)
        result = self._exec("branch", {
            "condition_variable": "score",
            "condition_operator": "gt",
            "condition_value": 50,
            "true_node_id": "n_true",
            "false_node_id": "n_false",
        })
        assert result.success
        assert result.data["condition_result"] is False
        assert result.data["branch_taken"] == "n_false"

    def test_loop_node_for(self):
        """循环节点 - for 模式"""
        result = self._exec("loop", {"loop_type": "for", "max_iterations": 5, "body_nodes": ["n1", "n2"]})
        assert result.success
        assert result.data["loop_type"] == "for"
        assert result.data["max_iterations"] == 5

    def test_loop_node_while(self):
        """循环节点 - while 模式"""
        result = self._exec("loop", {"loop_type": "while", "condition_variable": "running"})
        assert result.success
        assert result.data["loop_type"] == "while"

    def test_goto_node(self):
        """跳转节点"""
        result = self._exec("goto", {"target_node_id": "n_target"})
        assert result.success
        assert result.data["target_node_id"] == "n_target"

    def test_device_control_node(self):
        """设备控制节点"""
        result = self._exec("device_control", {"action": "switch_window", "window_title": "Test"})
        assert result.success
        assert result.data["action"] == "switch_window"

    def test_device_control_unknown_action(self):
        """设备控制未知操作"""
        result = self._exec("device_control", {"action": "unknown_op"})
        assert not result.success

    def test_monitor_node_no_manager_fails(self):
        """监控节点：context.monitor_manager 缺失时返回 fail_result 暴露配置错误（不静默 Mock 回退）"""
        result = self._exec("monitor", {"action": "popup"})
        assert not result.success
        assert "MonitorManager not available" in result.error_msg

    def test_monitor_node_with_manager(self):
        """监控节点：context.monitor_manager 存在时走真实 PopupHandler 路径"""
        from unittest.mock import MagicMock

        mock_manager = MagicMock()
        mock_manager.popup_handler.check_and_handle.return_value = True
        self.context.monitor_manager = mock_manager

        result = self._exec("monitor", {"action": "popup"})
        assert result.success
        assert result.data["popup_handled"] is True
        assert result.data["source"] == "popup_handler"
        mock_manager.popup_handler.check_and_handle.assert_called_once()

    def test_monitor_node_handler_exception_fails(self):
        """监控节点：popup_handler 抛异常时返回 fail_result 暴露问题"""
        from unittest.mock import MagicMock

        mock_manager = MagicMock()
        mock_manager.popup_handler.check_and_handle.side_effect = RuntimeError("handler boom")
        self.context.monitor_manager = mock_manager

        result = self._exec("monitor", {"action": "popup"})
        assert not result.success
        assert "handler boom" in result.error_msg

    def test_sub_pipeline_node(self):
        """子 Pipeline 节点"""
        sub_json = _make_pipeline_json(
            nodes=[{"id": "sub1", "node_type": "wait", "config": {"mode": "fixed", "seconds": 0.01}}],
        )
        result = self._exec("sub_pipeline", {
            "pipeline_id": "sub_001",
            "pipeline_json": sub_json,
            "parameters": {"k": "v"},
        })
        assert result.success
        assert result.data["pipeline_id"] == "sub_001"
        assert result.data["sub_steps_executed"] == 1
