"""E2 (spec 2026-07-30-debug-directory-restructure) — monitor 路径 coord_trace.

验证 PopupHandler._handle_popup 和 StorySkipper._skip_story/_handle_confirm
在调用 device.click 前通过 device.emit_coord_trace(step="monitor_click", ...)
记录 trace, 让 AI 调试时能看到 monitor 触发的点击来源 (popup/skip/confirm) 和坐标.
"""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock

# Ensure src on path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import pytest
from monitor.handlers import (
    MonitorActionError,
    PopupHandler,
    PopupTemplate,
    StorySkipper,
    StorySkipTemplate,
    screenshot_point_to_click,
)

pytestmark = pytest.mark.unit


def _make_device_mock() -> MagicMock:
    """Create a mock device with emit_coord_trace + click."""
    device = MagicMock()
    device.emit_coord_trace = MagicMock()
    # 不挂 _input_handler → click 期望 physical, 坐标原样传入
    device._input_handler = None
    # 默认点击成功: _click_at 会读 result.error, 裸 MagicMock 的属性恒为真值
    device.click.return_value = MagicMock(success=True, error=None)
    return device


def _make_windows_device_mock(dpi_ratio: float) -> MagicMock:
    """Windows 类设备替身: 带 _input_handler, click 期望 logical 坐标."""
    device = _make_device_mock()
    handler = MagicMock()
    handler._dpi_ratio = dpi_ratio
    device._input_handler = handler
    return device


def _make_device_manager_mock(device: MagicMock) -> MagicMock:
    """Create a mock DeviceManager returning the given device."""
    mgr = MagicMock()
    mgr.get_active_device.return_value = device
    return mgr


def _make_image_processor_mock(match: dict | None = None) -> MagicMock:
    """Create a mock ImageProcessor returning the given match or None."""
    ip = MagicMock()
    ip.find_template.return_value = match
    return ip


# ── PopupHandler tests ────────────────────────────────────────────────


class TestPopupHandlerCoordTrace:
    """PopupHandler._handle_popup 调用 device.click 前必须记 trace."""

    def test_popup_template_target_emits_coord_trace_before_click(self):
        """action_target 匹配后, emit_coord_trace 在 click 前被调用."""
        device = _make_device_mock()
        device_mgr = _make_device_manager_mock(device)
        image_processor = _make_image_processor_mock(
            match={"x": 100, "y": 50, "w": 40, "h": 30}
        )
        handler = PopupHandler(device_mgr, image_processor)

        template = PopupTemplate(
            name="test_popup",
            detect_template="detect.png",
            action_type="click",
            action_target="target.png",
        )

        handler._execute_action(template)

        # 验证 emit_coord_trace 被调用
        device.emit_coord_trace.assert_called_once()
        call_kwargs = device.emit_coord_trace.call_args.kwargs
        assert call_kwargs["step"] == "monitor_click", (
            f"Expected step=monitor_click, got {call_kwargs.get('step')}"
        )
        # center = (100 + 40//2, 50 + 30//2) = (120, 65)
        assert call_kwargs["raw"] == (120, 65), (
            f"Expected raw=(120, 65), got {call_kwargs['raw']}"
        )
        assert call_kwargs["extra"]["source"] == "popup_handler"
        assert call_kwargs["extra"]["template_name"] == "test_popup"
        # 验证 click 在 emit_coord_trace 之后被调用
        device.click.assert_called_once_with(120, 65)

    def test_popup_coordinates_emits_coord_trace_before_click(self):
        """action_coordinates 直接点击时, emit_coord_trace 在 click 前被调用."""
        device = _make_device_mock()
        device_mgr = _make_device_manager_mock(device)
        image_processor = _make_image_processor_mock()  # no match needed
        handler = PopupHandler(device_mgr, image_processor)

        template = PopupTemplate(
            name="coord_popup",
            detect_template="detect.png",
            action_type="click",
            action_coordinates=(500, 300),
        )

        handler._execute_action(template)

        device.emit_coord_trace.assert_called_once()
        call_kwargs = device.emit_coord_trace.call_args.kwargs
        assert call_kwargs["step"] == "monitor_click"
        assert call_kwargs["raw"] == (500, 300)
        assert call_kwargs["extra"]["source"] == "popup_handler"
        device.click.assert_called_once_with(500, 300)

    def test_popup_no_device_raises(self):
        """无活跃设备时抛 MonitorActionError, 不静默返回."""
        device_mgr = MagicMock()
        device_mgr.get_active_device.return_value = None
        image_processor = _make_image_processor_mock()
        handler = PopupHandler(device_mgr, image_processor)

        template = PopupTemplate(
            name="no_device",
            detect_template="detect.png",
            action_type="click",
            action_coordinates=(100, 100),
        )

        with pytest.raises(MonitorActionError, match="无活跃设备"):
            handler._execute_action(template)


# ── StorySkipper tests ────────────────────────────────────────────────


class TestStorySkipperCoordTrace:
    """StorySkipper._skip_story 和 _handle_confirm 调用 device.click 前必须记 trace."""

    def test_skip_button_template_emits_coord_trace_before_click(self):
        """skip_button_template 匹配后, emit_coord_trace 在 click 前被调用."""
        device = _make_device_mock()
        device_mgr = _make_device_manager_mock(device)
        image_processor = _make_image_processor_mock(
            match={"x": 200, "y": 100, "w": 50, "h": 40}
        )
        skipper = StorySkipper(device_mgr, image_processor)

        template = StorySkipTemplate(
            name="test_skip",
            detect_template="detect.png",
            skip_button_template="skip_btn.png",
            skip_delay=0,
        )

        skipper._skip_story(template)

        # 验证 emit_coord_trace 被调用 (skip 阶段)
        device.emit_coord_trace.assert_called_once()
        call_kwargs = device.emit_coord_trace.call_args.kwargs
        assert call_kwargs["step"] == "monitor_click"
        # center = (200 + 50//2, 100 + 40//2) = (225, 120)
        assert call_kwargs["raw"] == (225, 120), (
            f"Expected raw=(225, 120), got {call_kwargs['raw']}"
        )
        assert call_kwargs["extra"]["source"] == "story_skipper_skip"
        assert call_kwargs["extra"]["template_name"] == "test_skip"
        device.click.assert_called_once_with(225, 120)

    def test_skip_coordinates_emits_coord_trace_before_click(self):
        """skip_button_coordinates 直接点击时, emit_coord_trace 在 click 前被调用."""
        device = _make_device_mock()
        device_mgr = _make_device_manager_mock(device)
        image_processor = _make_image_processor_mock()
        skipper = StorySkipper(device_mgr, image_processor)

        template = StorySkipTemplate(
            name="coord_skip",
            detect_template="detect.png",
            skip_button_coordinates=(800, 600),
            skip_delay=0,
        )

        skipper._skip_story(template)

        device.emit_coord_trace.assert_called_once()
        call_kwargs = device.emit_coord_trace.call_args.kwargs
        assert call_kwargs["step"] == "monitor_click"
        assert call_kwargs["raw"] == (800, 600)
        assert call_kwargs["extra"]["source"] == "story_skipper_skip"
        device.click.assert_called_once_with(800, 600)

    def test_confirm_template_emits_coord_trace_before_click(self):
        """confirm_template 匹配后, emit_coord_trace 在 click 前被调用."""
        device = _make_device_mock()
        device_mgr = _make_device_manager_mock(device)
        image_processor = _make_image_processor_mock(
            match={"x": 50, "y": 50, "w": 30, "h": 20}
        )
        skipper = StorySkipper(device_mgr, image_processor)

        template = StorySkipTemplate(
            name="test_confirm",
            detect_template="detect.png",
            skip_button_coordinates=(100, 100),
            confirm_template="confirm.png",
            confirm_coordinates=None,
            skip_delay=0,
        )

        skipper._handle_confirm(template)

        device.emit_coord_trace.assert_called_once()
        call_kwargs = device.emit_coord_trace.call_args.kwargs
        assert call_kwargs["step"] == "monitor_click"
        # center = (50 + 30//2, 50 + 20//2) = (65, 60)
        assert call_kwargs["raw"] == (65, 60), (
            f"Expected raw=(65, 60), got {call_kwargs['raw']}"
        )
        assert call_kwargs["extra"]["source"] == "story_skipper_confirm"
        assert call_kwargs["extra"]["template_name"] == "test_confirm"
        device.click.assert_called_once_with(65, 60)

    def test_confirm_coordinates_emits_coord_trace_before_click(self):
        """confirm_coordinates 直接点击时, emit_coord_trace 在 click 前被调用."""
        device = _make_device_mock()
        device_mgr = _make_device_manager_mock(device)
        image_processor = _make_image_processor_mock()
        skipper = StorySkipper(device_mgr, image_processor)

        template = StorySkipTemplate(
            name="coord_confirm",
            detect_template="detect.png",
            skip_button_coordinates=(100, 100),
            confirm_coordinates=(400, 250),
            skip_delay=0,
        )

        skipper._handle_confirm(template)

        device.emit_coord_trace.assert_called_once()
        call_kwargs = device.emit_coord_trace.call_args.kwargs
        assert call_kwargs["step"] == "monitor_click"
        assert call_kwargs["raw"] == (400, 250)
        assert call_kwargs["extra"]["source"] == "story_skipper_confirm"
        device.click.assert_called_once_with(400, 250)

    def test_skip_no_device_raises_but_confirm_no_device_returns(self):
        """_skip_story 无设备必须抛异常; _handle_confirm 无设备直接返回."""
        device_mgr = MagicMock()
        device_mgr.get_active_device.return_value = None
        image_processor = _make_image_processor_mock()
        skipper = StorySkipper(device_mgr, image_processor)

        template = StorySkipTemplate(
            name="no_device",
            detect_template="detect.png",
            skip_button_coordinates=(100, 100),
            skip_delay=0,
        )

        with pytest.raises(MonitorActionError, match="无活跃设备"):
            skipper._skip_story(template)
        # 确认弹窗是跳过之后的可选步骤, 无设备时不应报错
        skipper._handle_confirm(template)


# ── DPI 换算 (Windows click 期望 logical) ─────────────────────────────


class TestMonitorDpiConversion:
    """截图坐标 (physical) 必须换算成 WindowsDevice.click 期望的 logical 坐标."""

    def test_dpi_scaled_device_clicks_logical_coords(self):
        """_dpi_ratio=1.5 时 click 收到 logical 坐标, trace 如实标注两侧坐标系."""
        device = _make_windows_device_mock(1.5)
        device_mgr = _make_device_manager_mock(device)
        image_processor = _make_image_processor_mock(
            match={"x": 150, "y": 75, "w": 60, "h": 30}
        )
        handler = PopupHandler(device_mgr, image_processor)

        template = PopupTemplate(
            name="dpi_popup",
            detect_template="detect.png",
            action_type="click",
            action_target="target.png",
        )

        handler._execute_action(template)

        # center = (180, 90) physical → /1.5 → (120, 60) logical
        device.click.assert_called_once_with(120, 60)
        kwargs = device.emit_coord_trace.call_args.kwargs
        assert kwargs["raw"] == (180, 90)
        assert kwargs["converted"] == (120, 60)
        assert kwargs["coord_system_in"] == "physical"
        assert kwargs["coord_system_out"] == "logical"

    def test_dpi_scaled_skip_coordinates_clicks_logical_coords(self):
        """StorySkipper 的直接坐标点击同样走 DPI 换算."""
        device = _make_windows_device_mock(2.0)
        device_mgr = _make_device_manager_mock(device)
        skipper = StorySkipper(device_mgr, _make_image_processor_mock())

        template = StorySkipTemplate(
            name="dpi_skip",
            detect_template="detect.png",
            skip_button_coordinates=(800, 600),
            skip_delay=0,
        )

        skipper._skip_story(template)

        device.click.assert_called_once_with(400, 300)
        assert device.emit_coord_trace.call_args.kwargs["converted"] == (400, 300)

    def test_no_input_handler_keeps_physical_coords(self):
        """非 Windows 设备 (无 _input_handler) 保持 physical 原样."""
        assert screenshot_point_to_click(MagicMock(_input_handler=None), 300, 200) == (
            (300, 200),
            "physical",
        )

    @pytest.mark.parametrize("bad_ratio", [0, -1.0, None, "1.5", True])
    def test_invalid_dpi_ratio_falls_back_to_one(self, bad_ratio):
        """非法 _dpi_ratio 兜底为 1.0, 不放大/缩小坐标."""
        device = MagicMock()
        device._input_handler = MagicMock(_dpi_ratio=bad_ratio)
        assert screenshot_point_to_click(device, 300, 200) == ((300, 200), "logical")

    def test_click_failure_is_reported(self):
        """device.click 返回失败结果时抛 MonitorActionError 而非假装成功."""
        device = _make_windows_device_mock(1.0)
        device.click.return_value = MagicMock(success=False, error="UIPI 拒绝")
        handler = PopupHandler(_make_device_manager_mock(device), _make_image_processor_mock())

        template = PopupTemplate(
            name="fail_popup",
            detect_template="detect.png",
            action_type="click",
            action_coordinates=(10, 10),
        )

        with pytest.raises(MonitorActionError, match="UIPI"):
            handler._execute_action(template)

    def test_confirm_click_failure_is_reported(self):
        """_handle_confirm 点击确认失败时同样抛 MonitorActionError."""
        device = _make_device_mock()
        device.click.return_value = MagicMock(success=False, error="前台锁定")
        skipper = StorySkipper(_make_device_manager_mock(device), _make_image_processor_mock())

        template = StorySkipTemplate(
            name="confirm_fail",
            detect_template="detect.png",
            skip_button_coordinates=(100, 100),
            confirm_coordinates=(400, 250),
            skip_delay=0,
        )

        with pytest.raises(MonitorActionError, match="前台锁定"):
            skipper._handle_confirm(template)
