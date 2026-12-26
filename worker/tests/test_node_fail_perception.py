"""感知类节点（ocr / feature_match / color_detect）的 fail_result 诊断字段。

从 ``test_node_fail_diagnostics.py`` 按被测场景拆出（TD-437）: 只搬代码, 断言未改。
"""
from unittest.mock import patch

import numpy as np
import pytest
from core.error_codes import NodeErrorCode

from worker.tests.node_fail_test_helpers import (
    _make_capture_device,
    _make_context,
    _make_node,
)

pytestmark = pytest.mark.unit

class TestOCRFailDiagnostics:
    """Task 1.2 + 1.3: ocr 节点 fail_result 诊断字段测试."""

    def test_no_image_device_error(self):
        """无图像 + 无设备 → DEVICE_ERROR + 诊断字段 (coord_system/region/expected_text/engine)."""
        node = _make_node("ocr", node_id="ocr_1", config={
            "region": {"x": 0, "y": 0, "w": 100, "h": 50},
            "expected_text": "hello",
        })
        ctx = _make_context(device=None)
        result = node.execute(ctx)

        assert not result.success
        assert result.error_code == NodeErrorCode.DEVICE_ERROR.value
        assert result.node_id == "ocr_1"
        assert result.node_type == "ocr"
        # 诊断字段 (Task 1.3)
        assert result.data is not None
        assert result.data.get("coord_system") == "legacy"
        assert result.data.get("region") == {"x": 0, "y": 0, "w": 100, "h": 50}
        assert result.data.get("expected_text") == "hello"
        # engine 字段存在 (可能为 None / 'unavailable' / 引擎名)
        assert "engine" in result.data

    def test_mock_expected_text_mismatch_ocr_empty(self):
        """mock 路径 expected_text 不匹配 → OCR_EMPTY + 诊断字段."""
        node = _make_node("ocr", node_id="ocr_2", config={
            "mock_text": "actual text",
            "expected_text": "expected different",
            "region": {"x": 10, "y": 20, "w": 100, "h": 80},
        })
        ctx = _make_context(device=None)
        with patch.object(type(node), "_get_ocr_engine", return_value=(None, None)):
            result = node.execute(ctx)

        assert not result.success
        assert result.error_code == NodeErrorCode.OCR_EMPTY.value
        assert result.node_id == "ocr_2"
        assert result.node_type == "ocr"
        # 诊断字段 + result_data 合并
        assert result.data is not None
        assert result.data.get("coord_system") == "legacy"
        assert result.data.get("region") == {"x": 10, "y": 20, "w": 100, "h": 80}
        assert result.data.get("expected_text") == "expected different"
        # mock 路径合并的 result_data 字段
        assert result.data.get("text") == "actual text"


# ============================================================
# FeatureMatchNode
# ============================================================

class TestFeatureMatchFailDiagnostics:
    """Task 1.2 + 1.3: feature_match 节点 fail_result 诊断字段测试."""

    def test_device_none_device_disconnected(self):
        """device=None → DEVICE_DISCONNECTED + 诊断字段 (method/min_matches/ratio_threshold)."""
        node = _make_node("feature_match", node_id="fm_1", config={
            "template": "x.png",
            "method": "sift",
            "min_matches": 15,
            "ratio_threshold": 0.7,
        })
        ctx = _make_context(device=None)
        result = node.execute(ctx)

        assert not result.success
        assert result.error_code == NodeErrorCode.DEVICE_DISCONNECTED.value
        assert result.node_id == "fm_1"
        assert result.node_type == "feature_match"
        # 诊断字段
        assert result.data is not None
        assert result.data.get("coord_system") == "legacy"
        assert result.data.get("method") == "sift"
        assert result.data.get("min_matches") == 15
        assert result.data.get("ratio_threshold") == 0.7

    def test_invalid_method_param_invalid(self):
        """不支持的方法 → PARAM_INVALID + 诊断字段."""
        node = _make_node("feature_match", node_id="fm_2", config={
            "template": "x.png",
            "method": "invalid_detector",
        })
        ctx = _make_context(device=None)
        result = node.execute(ctx)

        assert not result.success
        assert result.error_code == NodeErrorCode.PARAM_INVALID.value
        assert result.node_id == "fm_2"
        assert result.node_type == "feature_match"
        assert result.data is not None
        # method 字段保留原配置值, 让 AI 看到出错时的参数
        assert result.data.get("method") == "invalid_detector"

    def test_template_load_fail_param_invalid(self):
        """模板加载失败 → PARAM_INVALID + 诊断字段."""
        node = _make_node("feature_match", node_id="fm_3", config={
            "template": "/nonexistent/path/missing.png",
            "method": "orb",
        })
        screen = np.zeros((100, 100, 3), dtype=np.uint8)
        device = _make_capture_device(screen=screen)
        ctx = _make_context(device=device)
        result = node.execute(ctx)

        assert not result.success
        assert result.error_code == NodeErrorCode.PARAM_INVALID.value
        assert result.node_id == "fm_3"
        assert result.node_type == "feature_match"
        # 诊断字段
        assert result.data is not None
        assert result.data.get("coord_system") == "legacy"
        assert result.data.get("method") == "orb"

    def test_screen_none_device_error(self):
        """截图返回 None → DEVICE_ERROR + 诊断字段."""
        node = _make_node("feature_match", node_id="fm_4", config={
            "template": "x.png",
        })
        device = _make_capture_device(screen=None)
        ctx = _make_context(device=device)
        result = node.execute(ctx)

        assert not result.success
        assert result.error_code == NodeErrorCode.DEVICE_ERROR.value
        assert result.node_id == "fm_4"
        assert result.node_type == "feature_match"
        assert result.data is not None
        assert result.data.get("coord_system") == "legacy"

    def test_solid_image_no_match(self):
        """纯色图像 → detectAndCompute 返回 None → NO_MATCH + 诊断字段.

        纯色图像没有特征点, ORB/SIFT 都返回 desc=None, 走"特征点提取失败"路径.
        """
        node = _make_node("feature_match", node_id="fm_5", config={
            "template": "x.png",  # 会 fallback 到全黑 screen 一起失败
            "method": "orb",
            "min_matches": 5,
        })
        # 全黑 screen + 全黑 template (template 加载失败先触发, 这里走 PARAM_INVALID)
        # 改用真实小图像让 template 加载成功, 但 screen 是纯色 → 特征点提取失败
        # 直接用 base64 编码一个噪声 template
        import base64

        import cv2
        rng = np.random.RandomState(42)
        noise_template = rng.randint(0, 256, size=(30, 30, 3), dtype=np.uint8)
        ok, buf = cv2.imencode('.png', noise_template)
        assert ok
        template_b64 = base64.b64encode(buf.tobytes()).decode('ascii')

        node = _make_node("feature_match", node_id="fm_5", config={
            "template": template_b64,
            "method": "orb",
            "min_matches": 5,
        })
        # screen 是纯色 (零方差), ORB 检测不到特征点
        screen = np.zeros((100, 100, 3), dtype=np.uint8)
        device = _make_capture_device(screen=screen)
        ctx = _make_context(device=device)
        result = node.execute(ctx)

        assert not result.success
        # 纯色 screen → desc_screen=None → NO_MATCH (特征点提取失败)
        # 也可能 template 自身有特征点但 screen 没有, 走 NO_MATCH
        assert result.error_code in (
            NodeErrorCode.NO_MATCH.value,
            NodeErrorCode.LOW_CONFIDENCE.value,
        )
        assert result.node_id == "fm_5"
        assert result.node_type == "feature_match"
        # 诊断字段
        assert result.data is not None
        assert result.data.get("coord_system") == "legacy"
        assert result.data.get("method") == "orb"


# ============================================================
# ColorDetectNode
# ============================================================

class TestColorDetectFailDiagnostics:
    """Task 1.2 + 1.3: color_detect 节点 fail_result 诊断字段测试."""

    def test_device_none_device_disconnected(self):
        """device=None → DEVICE_DISCONNECTED + 诊断字段 (lower/upper/min_area)."""
        node = _make_node("color_detect", node_id="cd_1", config={
            "lower": [0, 50, 50],
            "upper": [10, 255, 255],
            "min_area": 50,
        })
        ctx = _make_context(device=None)
        result = node.execute(ctx)

        assert not result.success
        assert result.error_code == NodeErrorCode.DEVICE_DISCONNECTED.value
        assert result.node_id == "cd_1"
        assert result.node_type == "color_detect"
        # 诊断字段
        assert result.data is not None
        assert result.data.get("coord_system") == "legacy"
        assert result.data.get("lower") == [0, 50, 50]
        assert result.data.get("upper") == [10, 255, 255]
        assert result.data.get("min_area") == 50

    def test_screen_none_device_error(self):
        """截图返回 None → DEVICE_ERROR + 诊断字段."""
        node = _make_node("color_detect", node_id="cd_2")
        device = _make_capture_device(screen=None)
        ctx = _make_context(device=device)
        result = node.execute(ctx)

        assert not result.success
        assert result.error_code == NodeErrorCode.DEVICE_ERROR.value
        assert result.node_id == "cd_2"
        assert result.node_type == "color_detect"
        assert result.data is not None
        assert result.data.get("coord_system") == "legacy"

    def test_color_not_found_includes_mask_pixels(self):
        """颜色不匹配 → COLOR_NOT_FOUND + mask_nonzero_pixels 诊断字段.

        用全黑 screen + 蓝色 HSV 阈值 → mask 全零 → 无轮廓 → COLOR_NOT_FOUND.
        """
        node = _make_node("color_detect", node_id="cd_3", config={
            "lower": [100, 50, 50],   # 蓝色 HSV
            "upper": [130, 255, 255],
            "min_area": 10,
        })
        # 全黑 screen (BGR), HSV 阈值为蓝色 → mask 全零
        screen = np.zeros((100, 100, 3), dtype=np.uint8)
        device = _make_capture_device(screen=screen)
        ctx = _make_context(device=device)
        result = node.execute(ctx)

        assert not result.success
        assert result.error_code == NodeErrorCode.COLOR_NOT_FOUND.value
        assert result.node_id == "cd_3"
        assert result.node_type == "color_detect"
        # 诊断字段 + mask_nonzero_pixels (中间值)
        assert result.data is not None
        assert result.data.get("coord_system") == "legacy"
        assert result.data.get("lower") == [100, 50, 50]
        assert result.data.get("upper") == [130, 255, 255]
        assert result.data.get("min_area") == 10
        # mask 非零像素应为 0 (全黑 screen 不匹配蓝色阈值)
        assert "mask_nonzero_pixels" in result.data
        assert result.data.get("mask_nonzero_pixels") == 0
