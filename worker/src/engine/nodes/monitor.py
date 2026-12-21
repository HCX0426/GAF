"""monitor 节点：弹窗处理/剧情跳过/异常上报"""

from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import cv2

from core.error_codes import NodeErrorCode
from core.result import AutoResult, fail_result, success_result
from engine.node import PipelineNode, register_node

if TYPE_CHECKING:
    from engine.context import PipelineContext

logger = logging.getLogger(__name__)


@register_node("monitor")
@dataclass
class MonitorNode(PipelineNode):
    """监控处理节点

    处理弹窗、剧情跳过、异常上报等监控事件。

    popup action 走真实 PopupHandler 路径 (popup_handler.check_and_handle)。
    若 context.monitor_manager 缺失或 popup_handler 抛异常，节点返回
    fail_result 暴露问题（不静默 Mock 回退，避免掩盖配置错误）。

    skip_story 走真实 StorySkipper.check_and_skip（无 skipper / 无模板时
    如实失败）；screenshot_monitor 真实截图并落盘；report_error 没有
    真实上报通道，直接返回 fail_result。

    config 参数：
    - action: 操作类型 "popup"/"skip_story"/"report_error"/"screenshot_monitor"
    - skip_key: 剧情跳过按键，默认 "esc"（StorySkipper 按模板点击，不使用该键，
      仅回显在结果里）
    - report_url: 异常上报地址（无实现，配置后仍返回 fail_result）
    - screenshot: 可选截图，若提供则传给 check_and_handle；否则由 handler 自行截图
    - save_path: screenshot_monitor 的保存路径，默认写到 context.debug_dir
    """

    node_type: str = "monitor"

    def _build_fail_diagnostics(
        self, context: PipelineContext, error_code: NodeErrorCode, **kwargs: Any,
    ) -> dict[str, Any]:
        """构建失败诊断数据 — N192 A1+A2: 让 AI 能从 result_data 看到失败上下文."""
        data: dict[str, Any] = {
            "node_id": self.id,
            "node_type": self.node_type,
            "error_code": error_code.value,
            "coord_system": getattr(context, "coord_system", "") or "legacy",
            "action": self.config.get("action", "popup"),
        }
        data.update(kwargs)
        return data

    def execute(self, context: PipelineContext) -> AutoResult:
        """执行监控处理

        Args:
            context: Pipeline 执行上下文

        Returns:
            AutoResult，data 包含处理结果
        """
        start = time.monotonic()
        action = self.config.get("action", "popup")

        if action == "popup":
            result_data, error_msg = self._handle_popup(context)
            if error_msg is not None:
                elapsed = time.monotonic() - start
                return fail_result(
                    error_msg=error_msg,
                    elapsed_time=elapsed,
                    error_code=NodeErrorCode.UNKNOWN,
                    node_id=self.id,
                    node_type=self.node_type,
                    data=self._build_fail_diagnostics(
                        context, NodeErrorCode.UNKNOWN, popup_error=error_msg,
                    ),
                )
        elif action == "skip_story":
            result_data, error_msg, error_code = self._handle_skip_story(context)
            if error_msg is not None:
                elapsed = time.monotonic() - start
                return fail_result(
                    error_msg=error_msg,
                    elapsed_time=elapsed,
                    error_code=error_code,
                    node_id=self.id,
                    node_type=self.node_type,
                    data=self._build_fail_diagnostics(
                        context, error_code, skip_story_error=error_msg,
                    ),
                )
        elif action == "report_error":
            # 失败上报通道从未实现（全仓没有上报端点）—— 以前这里直接返回
            # reported=True, 让 pipeline 以为异常已上报而继续跑。如实报错。
            elapsed = time.monotonic() - start
            return fail_result(
                error_msg=(
                    "monitor 节点 report_error 未实现: agent 侧没有异常上报通道, "
                    "report_url 配置不会被使用。请改用 stop / branch 等节点处理异常。"
                ),
                elapsed_time=elapsed,
                error_code=NodeErrorCode.PARAM_INVALID,
                node_id=self.id,
                node_type=self.node_type,
                data=self._build_fail_diagnostics(
                    context, NodeErrorCode.PARAM_INVALID, action=action,
                ),
            )
        elif action == "screenshot_monitor":
            result_data, error_msg, error_code = self._handle_screenshot(context)
            if error_msg is not None:
                elapsed = time.monotonic() - start
                return fail_result(
                    error_msg=error_msg,
                    elapsed_time=elapsed,
                    error_code=error_code,
                    node_id=self.id,
                    node_type=self.node_type,
                    data=self._build_fail_diagnostics(
                        context, error_code, screenshot_error=error_msg,
                    ),
                )
        else:
            elapsed = time.monotonic() - start
            return fail_result(
                error_msg=f"未知监控操作: {action}",
                elapsed_time=elapsed,
                error_code=NodeErrorCode.PARAM_INVALID,
                node_id=self.id,
                node_type=self.node_type,
                data=self._build_fail_diagnostics(
                    context, NodeErrorCode.PARAM_INVALID, action=action,
                ),
            )

        context.set_variable(f"{self.id}_monitor_result", result_data)
        elapsed = time.monotonic() - start
        # N192 A2: success result_data 补 coord_system
        if isinstance(result_data, dict):
            result_data["coord_system"] = getattr(context, "coord_system", "") or "legacy"
        return success_result(data=result_data, elapsed_time=elapsed)

    def _handle_popup(
        self, context: PipelineContext
    ) -> tuple[dict[str, Any] | None, str | None]:
        """Handle popup action via real PopupHandler.

        Args:
            context: Pipeline execution context

        Returns:
            (result_data, error_msg) tuple. error_msg is None on success,
            result_data is None on failure. Failures include:
              - monitor_manager missing in context
              - monitor_manager has no popup_handler attribute
              - popup_handler.check_and_handle() raised an exception
            All failures return a non-None error_msg so the caller can
            surface the problem via fail_result instead of silently
            pretending the popup was handled.
        """
        monitor_manager = getattr(context, "monitor_manager", None)
        if monitor_manager is None:
            return None, (
                "MonitorManager not available in PipelineContext — "
                "monitor 节点需要 agent 启动时调用 monitor_manager.start() "
                "(Phase 1 commit d189b8e)。请检查 agent __main__.py 生命周期。"
            )
        if not hasattr(monitor_manager, "popup_handler"):
            return None, (
                f"MonitorManager ({type(monitor_manager).__name__}) 缺少 "
                "popup_handler 属性 — 无法处理弹窗"
            )

        popup_handler = monitor_manager.popup_handler
        screenshot = self.config.get("screenshot")
        # 多设备并发时 monitor_manager 只认识「活跃设备」，必须把本任务自己的
        # 设备传下去，否则会点到别的机器上（handlers 侧 device=None 才回退）。
        device = getattr(context, "device", None)
        try:
            handled = popup_handler.check_and_handle(screenshot=screenshot, device=device)
        except Exception as exc:
            logger.exception("monitor node: popup_handler.check_and_handle failed")
            return None, f"PopupHandler.check_and_handle() 抛异常: {exc}"

        return {
            "action": "popup",
            "popup_handled": bool(handled),
            "popup_count": 1 if handled else 0,
            "click_position": None,
            "source": "popup_handler",
        }, None

    def _handle_skip_story(
        self, context: PipelineContext
    ) -> tuple[dict[str, Any] | None, str | None, NodeErrorCode]:
        """通过真实 StorySkipper 检测并跳过剧情。

        Returns:
            (result_data, error_msg, error_code)。error_msg 非 None 表示没跳过：
            可能是配置问题（无 monitor_manager / 无 story_skipper），也可能是
            当前画面没有剧情模板命中。两种情况都不能报 success —— 节点契约里
            ``skipped`` 只表示「真的点了跳过」。
        """
        monitor_manager = getattr(context, "monitor_manager", None)
        if monitor_manager is None:
            return None, (
                "MonitorManager not available in PipelineContext — "
                "monitor 节点 action=skip_story 需要 monitor_manager.story_skipper"
            ), NodeErrorCode.DEVICE_ERROR
        story_skipper = getattr(monitor_manager, "story_skipper", None)
        if story_skipper is None:
            return None, (
                f"MonitorManager ({type(monitor_manager).__name__}) 没有 story_skipper — "
                "skip_story 无可用剧情模板"
            ), NodeErrorCode.PARAM_INVALID

        device = getattr(context, "device", None)
        try:
            skipped = story_skipper.check_and_skip(
                screenshot=self.config.get("screenshot"), device=device,
            )
        except Exception as exc:
            logger.exception("monitor node: story_skipper.check_and_skip failed")
            return None, f"StorySkipper.check_and_skip() 抛异常: {exc}", NodeErrorCode.DEVICE_ERROR

        if not skipped:
            return None, "当前画面没有命中任何剧情跳过模板", NodeErrorCode.NO_MATCH

        return {
            "action": "skip_story",
            "skipped": True,
            "skip_key": self.config.get("skip_key", "esc"),
            "source": "story_skipper",
        }, None, NodeErrorCode.UNKNOWN

    def _handle_screenshot(
        self, context: PipelineContext
    ) -> tuple[dict[str, Any] | None, str | None, NodeErrorCode]:
        """从任务设备真实截图并落盘。

        Returns:
            (result_data, error_msg, error_code)
        """
        device = getattr(context, "device", None)
        if device is None or not hasattr(device, "capture_screen"):
            return None, (
                "context.device 不可用 — screenshot_monitor 需要带 capture_screen() 的设备"
            ), NodeErrorCode.DEVICE_DISCONNECTED
        try:
            screen = device.capture_screen()
        except Exception as exc:
            logger.exception("monitor node: capture_screen failed")
            return None, f"截图失败: {exc}", NodeErrorCode.DEVICE_ERROR
        if screen is None or getattr(screen, "size", 0) == 0:
            return None, "截图失败: 设备返回空画面", NodeErrorCode.DEVICE_ERROR

        save_path = self.config.get("save_path") or self._default_screenshot_path(context)
        try:
            parent = os.path.dirname(save_path)
            if parent:
                os.makedirs(parent, exist_ok=True)
            ext = os.path.splitext(save_path)[1].lower() or ".png"
            if ext not in (".png", ".jpg", ".jpeg"):
                ext = ".png"
                save_path = f"{os.path.splitext(save_path)[0]}{ext}"
            ok, buf = cv2.imencode(ext, screen)
            if not ok:
                return None, f"截图编码失败: {save_path}", NodeErrorCode.DEVICE_ERROR
            buf.tofile(save_path)
        except Exception as exc:
            logger.exception("monitor node: save screenshot failed")
            return None, f"截图落盘失败: {exc}", NodeErrorCode.DEVICE_ERROR

        return {
            "action": "screenshot_monitor",
            "screenshot_taken": True,
            "save_path": save_path,
            "width": int(screen.shape[1]),
            "height": int(screen.shape[0]),
        }, None, NodeErrorCode.UNKNOWN

    def _default_screenshot_path(self, context: PipelineContext) -> str:
        """默认落盘到 ``context.debug_dir/screenshots/monitor/<node>_<ts>.png``。"""
        debug_dir = getattr(context, "debug_dir", None) or "./debug"
        stamp = time.strftime("%Y%m%d_%H%M%S")
        return os.path.join(debug_dir, "screenshots", "monitor", f"{self.id}_{stamp}.png")
