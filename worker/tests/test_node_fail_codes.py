"""错误码与 fail_result 契约（click / branch / app_control + 全部节点通用契约）。

从 ``test_node_fail_diagnostics.py`` 按被测场景拆出（TD-437）: 只搬代码, 断言未改。
"""
from unittest.mock import MagicMock

import numpy as np
import pytest
from core.error_codes import NodeErrorCode

from worker.tests.node_fail_test_helpers import (
    _make_capture_device,
    _make_context,
    _make_node,
)

pytestmark = pytest.mark.unit

class TestClickFailErrorCodes:
    """Task 1.2: click 节点 fail_result error_code 测试 (无 Task 1.3 诊断字段要求)."""

    def test_device_none_device_disconnected(self):
        """device=None → DEVICE_DISCONNECTED."""
        node = _make_node("click", node_id="clk_1", config={"x": 10, "y": 20})
        ctx = _make_context(device=None)
        result = node.execute(ctx)

        assert not result.success
        assert result.error_code == NodeErrorCode.DEVICE_DISCONNECTED.value
        assert result.node_id == "clk_1"
        assert result.node_type == "click"

    def test_coord_invalid_for_unsupported_type(self):
        """坐标解析失败 (list 类型) → COORD_INVALID."""
        # list 类型不在 _resolve_coordinate 支持范围 → ValueError → COORD_INVALID
        node = _make_node("click", node_id="clk_2", config={"x": [1, 2, 3], "y": 20})
        device = MagicMock()
        ctx = _make_context(device=device)
        result = node.execute(ctx)

        assert not result.success
        assert result.error_code == NodeErrorCode.COORD_INVALID.value
        assert result.node_id == "clk_2"
        assert result.node_type == "click"

    def test_param_invalid_for_zero_clicks(self):
        """clicks < 1 → PARAM_INVALID."""
        node = _make_node("click", node_id="clk_3", config={
            "x": 10, "y": 20, "clicks": 0,
        })
        device = MagicMock()
        ctx = _make_context(device=device)
        result = node.execute(ctx)

        assert not result.success
        assert result.error_code == NodeErrorCode.PARAM_INVALID.value
        assert result.node_id == "clk_3"
        assert result.node_type == "click"


# ============================================================
# BranchNode
# ============================================================

class TestBranchFailErrorCodes:
    """Task 1.2: branch 节点 fail_result error_code 测试."""

    def test_empty_var_name_param_invalid(self):
        """condition_variable 为空 → PARAM_INVALID."""
        node = _make_node("branch", node_id="br_1", config={})
        ctx = _make_context(device=None)
        result = node.execute(ctx)

        assert not result.success
        assert result.error_code == NodeErrorCode.PARAM_INVALID.value
        assert result.node_id == "br_1"
        assert result.node_type == "branch"


# ============================================================
# StartAppNode / StopAppNode
# ============================================================

class TestAppControlFailErrorCodes:
    """Task 1.2: start_app / stop_app 节点 fail_result error_code 测试."""

    def test_start_app_no_device_device_disconnected(self):
        """start_app device=None → DEVICE_DISCONNECTED."""
        node = _make_node("start_app", node_id="sa_1", config={"package": "com.x"})
        ctx = _make_context(device=None)
        result = node.execute(ctx)

        assert not result.success
        assert result.error_code == NodeErrorCode.DEVICE_DISCONNECTED.value
        assert result.node_id == "sa_1"
        assert result.node_type == "start_app"

    def test_start_app_android_no_package_param_invalid(self):
        """start_app Android + 空 package → PARAM_INVALID."""
        device = MagicMock()
        device.device_type = "emulator"
        node = _make_node("start_app", node_id="sa_2", config={})
        ctx = _make_context(device=device)
        result = node.execute(ctx)

        assert not result.success
        assert result.error_code == NodeErrorCode.PARAM_INVALID.value
        assert result.node_id == "sa_2"
        assert result.node_type == "start_app"

    def test_start_app_windows_no_command_param_invalid(self):
        """start_app Windows + 空 command → PARAM_INVALID."""
        device = MagicMock()
        device.device_type = "windows"
        node = _make_node("start_app", node_id="sa_3", config={})
        ctx = _make_context(device=device)
        result = node.execute(ctx)

        assert not result.success
        assert result.error_code == NodeErrorCode.PARAM_INVALID.value
        assert result.node_id == "sa_3"
        assert result.node_type == "start_app"

    def test_stop_app_no_device_device_disconnected(self):
        """stop_app device=None → DEVICE_DISCONNECTED."""
        node = _make_node("stop_app", node_id="sp_1", config={"package": "com.x"})
        ctx = _make_context(device=None)
        result = node.execute(ctx)

        assert not result.success
        assert result.error_code == NodeErrorCode.DEVICE_DISCONNECTED.value
        assert result.node_id == "sp_1"
        assert result.node_type == "stop_app"

    def test_stop_app_android_no_package_param_invalid(self):
        """stop_app Android + 空 package → PARAM_INVALID."""
        device = MagicMock()
        device.device_type = "emulator"
        node = _make_node("stop_app", node_id="sp_2", config={})
        ctx = _make_context(device=device)
        result = node.execute(ctx)

        assert not result.success
        assert result.error_code == NodeErrorCode.PARAM_INVALID.value
        assert result.node_id == "sp_2"
        assert result.node_type == "stop_app"


# ============================================================
# 扫描性测试: 所有失败场景都应返回非空 error_code + node_id + node_type
# ============================================================

class TestAllNodesFailResultContract:
    """Task 1.2 contract: 所有 fail_result 调用必须带 error_code / node_id / node_type 三要素."""

    def test_all_fail_paths_have_three_element_metadata(self):
        """扫描性测试: 多种失败场景都应返回 node_id + node_type + 非空 error_code."""
        screen_none = object()  # sentinel for capture_screen returns None
        device_none = object()  # sentinel for device=None

        def build_ctx(marker):
            if marker is device_none:
                return _make_context(device=None)
            if marker is screen_none:
                return _make_context(device=_make_capture_device(screen=None))
            return _make_context(device=_make_capture_device(screen=marker))

        scenarios = [
            # (node_type, config, marker, description)
            ("ocr", {"region": {"x": 0, "y": 0, "w": 10, "h": 10}}, device_none, "ocr device none"),
            ("ocr", {"expected_text": "x"}, device_none, "ocr no image"),
            ("feature_match", {"template": "x.png"}, device_none, "fm device none"),
            ("feature_match", {"template": "x.png", "method": "bad"}, device_none, "fm bad method"),
            ("feature_match", {"template": "/missing.png"}, np.zeros((50, 50, 3), dtype=np.uint8), "fm template fail"),
            ("color_detect", {}, device_none, "cd device none"),
            ("color_detect", {}, screen_none, "cd screen none"),
            ("color_detect", {"lower": [100, 50, 50], "upper": [130, 255, 255]},
             np.zeros((50, 50, 3), dtype=np.uint8), "cd no match"),
            ("click", {"x": 0, "y": 0}, device_none, "click device none"),
            ("click", {"x": 0, "y": 0, "clicks": 0}, device_none, "click zero clicks"),
            ("branch", {}, device_none, "branch empty var"),
            ("start_app", {}, device_none, "start_app no device"),
            ("stop_app", {}, device_none, "stop_app no device"),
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
            assert result.error_code != NodeErrorCode.UNKNOWN.value or "unknown" in desc.lower(), (
                f"场景 {desc} 不应默认 UNKNOWN (应分类到具体错误码)"
            )
