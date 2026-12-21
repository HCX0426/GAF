"""弹窗处理器和剧情跳过器：自动检测并处理游戏中的弹窗和剧情对话"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from core.constants import EventType

if TYPE_CHECKING:
    from devices.manager import DeviceManager
    from image.processor import ImageProcessor

logger = logging.getLogger(__name__)


class MonitorActionError(RuntimeError):
    """匹配到了弹窗/剧情, 但动作没有真正执行 (无设备 / 设备输入失败)。

    ``check_and_handle`` / ``check_and_skip`` 以前无论点击是否成功都返回
    True, monitor 节点据此上报「已处理」——实际什么都没点出去。设备层现在
    会为输入失败抛 ``DeviceError``, 但仍有返回失败结果的实现, 这里统一转成
    异常, 让上层如实失败而不是假装成功。
    """


def screenshot_point_to_click(
    device: Any, x: int, y: int,
) -> tuple[tuple[int, int], str]:
    """把截图 (physical) 坐标换算成 ``device.click`` 期望的坐标系。

    monitor 侧所有坐标都来自 ``capture_screen()`` 的像素 (physical), 而
    ``Device.click`` 的坐标系契约见 ``devices/base.py``: WindowsDevice 期望
    logical (client) 坐标, ADBDevice 期望 physical。DPI>100% 时 logical 比
    physical 小 ``_dpi_ratio`` 倍, 直接把 physical 坐标喂给 WindowsDevice.click
    会点偏。

    Args:
        device: 活跃设备 (WindowsDevice / ADBDevice / 测试替身)
        x, y: 截图像素坐标

    Returns:
        ((click_x, click_y), coord_system_out)，coord_system_out 为
        ``"logical"`` / ``"physical"``，供 coord_trace 如实标注。
    """
    input_handler = getattr(device, "_input_handler", None)
    if input_handler is None:
        # 非 Windows 设备 (ADB) 或无输入层: click 期望 physical, 原样返回
        return (x, y), "physical"
    ratio = getattr(input_handler, "_dpi_ratio", 1.0)
    if not isinstance(ratio, (int, float)) or isinstance(ratio, bool) or ratio <= 0:
        logger.warning("无效的 DPI 比例 %r, 按 1.0 处理", ratio)
        ratio = 1.0
    if ratio == 1.0:
        return (x, y), "logical"
    return (round(x / ratio), round(y / ratio)), "logical"


def _click_at(
    device: Any, x: int, y: int, *, formula: str, extra: dict[str, Any],
) -> tuple[bool, str | None]:
    """按设备期望坐标系点击截图坐标点, 并 emit 如实的 coord_trace。

    Returns:
        (clicked, error): clicked 为 False 表示设备点击失败 (error 非 None)。
    """
    (click_x, click_y), coord_out = screenshot_point_to_click(device, x, y)
    emit_trace = getattr(device, "emit_coord_trace", None)
    if callable(emit_trace):
        emit_trace(
            step="monitor_click",
            raw=(x, y),
            converted=(click_x, click_y),
            formula=f"{formula}: physical ({x},{y}) -> {coord_out} ({click_x},{click_y})",
            coord_system_in="physical",
            coord_system_out=coord_out,
            extra=extra,
        )
    result = device.click(click_x, click_y)
    error = getattr(result, "error", None)
    if error:
        return False, str(error)
    return True, None


@dataclass
class PopupTemplate:
    """弹窗模板定义"""
    name: str
    detect_template: str
    detect_roi: dict[str, int] | None = None
    detect_threshold: float = 0.8
    action_type: str = "click"
    action_target: str | None = None
    action_coordinates: tuple[int, int] | None = None
    action_roi: dict[str, int] | None = None
    priority: int = 0
    cooldown: float = 1.0
    last_triggered: float = 0.0

    def __post_init__(self):
        """校验模板参数"""
        if not self.name:
            raise ValueError("弹窗模板名称不能为空")
        if self.action_type == EventType.CLICK and not self.action_target and not self.action_coordinates:
            raise ValueError(f"弹窗模板 {self.name} 的 click 操作必须指定 action_target 或 action_coordinates")


@dataclass
class StorySkipTemplate:
    """剧情跳过模板定义"""
    name: str
    detect_template: str
    detect_roi: dict[str, int] | None = None
    detect_threshold: float = 0.85
    skip_button_template: str | None = None
    skip_button_coordinates: tuple[int, int] | None = None
    confirm_template: str | None = None
    confirm_coordinates: tuple[int, int] | None = None
    skip_delay: float = 0.5

    def __post_init__(self):
        """校验模板参数"""
        if not self.name:
            raise ValueError("剧情跳过模板名称不能为空")
        if not self.skip_button_template and not self.skip_button_coordinates:
            raise ValueError(f"剧情跳过模板 {self.name} 必须指定 skip_button_template 或 skip_button_coordinates")


class PopupHandler:
    """弹窗处理器：自动检测并关闭游戏中的各类弹窗

    支持多种弹窗类型：
    - 系统公告弹窗
    - 活动推荐弹窗
    - 奖励领取弹窗
    - 网络异常弹窗
    - 更新提示弹窗
    """

    def __init__(
        self,
        device_manager: DeviceManager,
        image_processor: ImageProcessor,
        event_callback: Callable[[str, dict[str, Any]], None] | None = None,
    ):
        self._device_manager = device_manager
        self._image_processor = image_processor
        self._event_callback = event_callback or self._default_event_callback
        self._templates: dict[str, PopupTemplate] = {}

    def add_template(self, template: PopupTemplate) -> None:
        """添加弹窗模板

        Args:
            template: 弹窗模板实例
        """
        self._templates[template.name] = template
        logger.info("已添加弹窗模板: %s (priority=%d)", template.name, template.priority)

    def remove_template(self, name: str) -> None:
        """移除弹窗模板

        Args:
            name: 模板名称
        """
        if name in self._templates:
            del self._templates[name]
            logger.info("已移除弹窗模板: %s", name)

    def check_and_handle(
        self, screenshot: Any | None = None, device: Any | None = None,
    ) -> bool:
        """检查并处理弹窗

        按优先级遍历所有弹窗模板，检测是否存在匹配的弹窗，
        如果存在则执行对应的关闭操作

        Args:
            screenshot: 当前截图，为 None 时自动截图
            device: 目标设备。多设备并发执行时 orchestrator 按 ``device_id``
                解析出本次任务自己的设备并注入 ``context.device``，此时必须
                显式传入；为 None 时回退到 ``get_active_device()``（单设备/
                旧调用方行为不变）。用活跃设备代替任务设备会在多设备并发时
                点错机器。

        Returns:
            是否处理了弹窗

        Raises:
            MonitorActionError: 匹配到弹窗但动作没有真正执行
        """
        if device is None:
            device = self._device_manager.get_active_device()
        if screenshot is None:
            screenshot = self._take_screenshot(device)
        if screenshot is None:
            return False

        sorted_templates = sorted(self._templates.values(), key=lambda t: t.priority, reverse=True)

        for template in sorted_templates:
            now = time.monotonic()
            if now - template.last_triggered < template.cooldown:
                continue

            match = self._image_processor.find_template(
                screenshot,
                template.detect_template,
                roi=template.detect_roi,
                threshold=template.detect_threshold,
            )
            if match is None:
                continue

            logger.info("检测到弹窗: %s (confidence=%.2f)", template.name, match.get("confidence", 0))
            # 动作失败会抛 MonitorActionError, 不能在这里吞掉 —— 上层据此
            # 判定「弹窗已处理」, 吞掉就等于上报了虚假的成功。
            self._execute_action(template, device)
            template.last_triggered = now

            self._event_callback(template.name, {
                "type": "popup_handled",
                "template_name": template.name,
                "match": match,
                "timestamp": time.time(),
            })
            return True

        return False

    def _execute_action(self, template: PopupTemplate, device: Any | None = None) -> None:
        """执行弹窗关闭操作

        Args:
            template: 匹配到的弹窗模板
            device: 目标设备；None 时回退到活跃设备

        Raises:
            MonitorActionError: 没有可用设备, 或点击没有真正发出去
        """
        if device is None:
            device = self._device_manager.get_active_device()
        if device is None:
            logger.warning("无活跃设备，无法执行弹窗操作")
            raise MonitorActionError(f"弹窗 {template.name}: 无活跃设备, 无法点击")

        if template.action_type == EventType.CLICK:
            if template.action_target:
                screenshot = self._take_screenshot(device)
                if screenshot is not None:
                    match = self._image_processor.find_template(
                        screenshot,
                        template.action_target,
                        roi=template.action_roi,
                    )
                    if match:
                        center_x = match["x"] + match["w"] // 2
                        center_y = match["y"] + match["h"] // 2
                        clicked, error = _click_at(
                            device, center_x, center_y,
                            formula=f"popup_handler click template target of {template.name} at ({center_x},{center_y})",
                            extra={"source": "popup_handler", "template_name": template.name, "action_target": template.action_target},
                        )
                        if not clicked:
                            logger.warning("弹窗 %s: 点击模板目标失败: %s", template.name, error)
                            raise MonitorActionError(f"弹窗 {template.name}: 点击模板目标失败: {error}")
                        logger.debug("弹窗 %s: 点击模板目标 (%d, %d)", template.name, center_x, center_y)
                        return

            if template.action_coordinates:
                click_x, click_y = template.action_coordinates
                clicked, error = _click_at(
                    device, click_x, click_y,
                    formula=f"popup_handler click coordinates of {template.name} at {template.action_coordinates}",
                    extra={"source": "popup_handler", "template_name": template.name, "action_coordinates": template.action_coordinates},
                )
                if not clicked:
                    logger.warning("弹窗 %s: 点击坐标失败: %s", template.name, error)
                    raise MonitorActionError(f"弹窗 {template.name}: 点击坐标失败: {error}")
                logger.debug("弹窗 %s: 点击坐标 %s", template.name, template.action_coordinates)

    def _take_screenshot(self, device: Any | None = None) -> Any | None:
        """截取当前屏幕画面

        Args:
            device: 目标设备；None 时使用活跃设备
        """
        try:
            if device is None:
                device = self._device_manager.get_active_device()
            if device:
                return device.capture_screen()
        except Exception as exc:
            logger.warning("弹窗处理器截图失败: %s", exc)
        return None

    @staticmethod
    def _default_event_callback(rule_name: str, data: dict[str, Any]) -> None:
        """默认事件回调"""
        logger.info("弹窗事件: %s, data=%s", rule_name, data)


class StorySkipper:
    """剧情跳过器：自动检测并跳过游戏中的剧情对话

    支持两种跳过方式：
    1. 直接点击跳过按钮
    2. 点击跳过按钮后确认（二次确认弹窗）
    """

    def __init__(
        self,
        device_manager: DeviceManager,
        image_processor: ImageProcessor,
        event_callback: Callable[[str, dict[str, Any]], None] | None = None,
    ):
        self._device_manager = device_manager
        self._image_processor = image_processor
        self._event_callback = event_callback or self._default_event_callback
        self._templates: dict[str, StorySkipTemplate] = {}

    def add_template(self, template: StorySkipTemplate) -> None:
        """添加剧情跳过模板

        Args:
            template: 剧情跳过模板实例
        """
        self._templates[template.name] = template
        logger.info("已添加剧情跳过模板: %s", template.name)

    def remove_template(self, name: str) -> None:
        """移除剧情跳过模板

        Args:
            name: 模板名称
        """
        if name in self._templates:
            del self._templates[name]
            logger.info("已移除剧情跳过模板: %s", name)

    def check_and_skip(
        self, screenshot: Any | None = None, device: Any | None = None,
    ) -> bool:
        """检查并跳过剧情

        遍历所有剧情跳过模板，检测是否存在剧情对话界面，
        如果存在则执行跳过操作

        Args:
            screenshot: 当前截图，为 None 时自动截图
            device: 目标设备；None 时回退到活跃设备（原因同
                ``PopupHandler.check_and_handle``）

        Returns:
            是否跳过了剧情

        Raises:
            MonitorActionError: 匹配到剧情但跳过动作没有真正执行
        """
        if device is None:
            device = self._device_manager.get_active_device()
        if screenshot is None:
            screenshot = self._take_screenshot(device)
        if screenshot is None:
            return False

        for template in self._templates.values():
            match = self._image_processor.find_template(
                screenshot,
                template.detect_template,
                roi=template.detect_roi,
                threshold=template.detect_threshold,
            )
            if match is None:
                continue

            logger.info("检测到剧情对话: %s (confidence=%.2f)", template.name, match.get("confidence", 0))
            # 同 _execute_action: 点击失败会抛 MonitorActionError, 不吞。
            self._skip_story(template, device)

            self._event_callback(template.name, {
                "type": "story_skipped",
                "template_name": template.name,
                "match": match,
                "timestamp": time.time(),
            })
            return True

        return False

    def _skip_story(self, template: StorySkipTemplate, device: Any | None = None) -> None:
        """执行剧情跳过操作

        Args:
            template: 匹配到的剧情跳过模板
            device: 目标设备；None 时回退到活跃设备

        Raises:
            MonitorActionError: 没有可用设备, 或点击没有真正发出去
        """
        if device is None:
            device = self._device_manager.get_active_device()
        if device is None:
            logger.warning("无活跃设备，无法跳过剧情")
            raise MonitorActionError(f"剧情 {template.name}: 无活跃设备, 无法点击跳过")

        if template.skip_button_template:
            screenshot = self._take_screenshot(device)
            if screenshot is not None:
                match = self._image_processor.find_template(screenshot, template.skip_button_template)
                if match:
                    center_x = match["x"] + match["w"] // 2
                    center_y = match["y"] + match["h"] // 2
                    clicked, error = _click_at(
                        device, center_x, center_y,
                        formula=f"story_skipper click skip button of {template.name} at ({center_x},{center_y})",
                        extra={"source": "story_skipper_skip", "template_name": template.name, "skip_button_template": template.skip_button_template},
                    )
                    if not clicked:
                        logger.warning("剧情 %s: 点击跳过按钮失败: %s", template.name, error)
                        raise MonitorActionError(
                            f"剧情 {template.name}: 点击跳过按钮失败: {error}"
                        )
                    logger.debug("剧情 %s: 点击跳过按钮 (%d, %d)", template.name, center_x, center_y)
                    self._handle_confirm(template, device)
                    return

        if template.skip_button_coordinates:
            click_x, click_y = template.skip_button_coordinates
            clicked, error = _click_at(
                device, click_x, click_y,
                formula=f"story_skipper click skip coordinates of {template.name} at {template.skip_button_coordinates}",
                extra={"source": "story_skipper_skip", "template_name": template.name, "skip_button_coordinates": template.skip_button_coordinates},
            )
            if not clicked:
                logger.warning("剧情 %s: 点击跳过坐标失败: %s", template.name, error)
                raise MonitorActionError(
                    f"剧情 {template.name}: 点击跳过坐标失败: {error}"
                )
            logger.debug("剧情 %s: 点击跳过坐标 %s", template.name, template.skip_button_coordinates)
            self._handle_confirm(template, device)

    def _handle_confirm(self, template: StorySkipTemplate, device: Any | None = None) -> None:
        """处理跳过后的确认弹窗

        确认弹窗是跳过之后的可选第二步, 所以没有活跃设备时直接返回; 但一旦
        匹配到了确认按钮/坐标, 点击失败就必须抛异常, 否则上层会认为确认也
        已经点掉了。

        Args:
            template: 剧情跳过模板
            device: 目标设备；None 时回退到活跃设备

        Raises:
            MonitorActionError: 点击确认按钮或确认坐标没有真正发出去
        """
        time.sleep(template.skip_delay)

        if device is None:
            device = self._device_manager.get_active_device()
        if device is None:
            return

        if template.confirm_template:
            screenshot = self._take_screenshot(device)
            if screenshot is not None:
                match = self._image_processor.find_template(screenshot, template.confirm_template)
                if match:
                    center_x = match["x"] + match["w"] // 2
                    center_y = match["y"] + match["h"] // 2
                    clicked, error = _click_at(
                        device, center_x, center_y,
                        formula=f"story_skipper click confirm button of {template.name} at ({center_x},{center_y})",
                        extra={"source": "story_skipper_confirm", "template_name": template.name, "confirm_template": template.confirm_template},
                    )
                    if not clicked:
                        logger.warning("剧情 %s: 点击确认按钮失败: %s", template.name, error)
                        raise MonitorActionError(
                            f"剧情 {template.name}: 点击确认按钮失败: {error}"
                        )
                    logger.debug("剧情 %s: 点击确认按钮 (%d, %d)", template.name, center_x, center_y)
                    return

        if template.confirm_coordinates:
            click_x, click_y = template.confirm_coordinates
            clicked, error = _click_at(
                device, click_x, click_y,
                formula=f"story_skipper click confirm coordinates of {template.name} at {template.confirm_coordinates}",
                extra={"source": "story_skipper_confirm", "template_name": template.name, "confirm_coordinates": template.confirm_coordinates},
            )
            if not clicked:
                logger.warning("剧情 %s: 点击确认坐标失败: %s", template.name, error)
                raise MonitorActionError(
                    f"剧情 {template.name}: 点击确认坐标失败: {error}"
                )
            logger.debug("剧情 %s: 点击确认坐标 %s", template.name, template.confirm_coordinates)

    def _take_screenshot(self, device: Any | None = None) -> Any | None:
        """截取当前屏幕画面

        Args:
            device: 目标设备；None 时使用活跃设备
        """
        try:
            if device is None:
                device = self._device_manager.get_active_device()
            if device:
                return device.capture_screen()
        except Exception as exc:
            logger.warning("剧情跳过器截图失败: %s", exc)
        return None

    @staticmethod
    def _default_event_callback(rule_name: str, data: dict[str, Any]) -> None:
        """默认事件回调"""
        logger.info("剧情跳过事件: %s, data=%s", rule_name, data)
