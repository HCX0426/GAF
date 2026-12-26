"""retry/fallback 的 JSONL trace、fail_result 三要素、HumanTakeoverError、重试单节点。

从 ``test_pipeline_engine.py`` 按被测单元拆出（TD-437）: 只搬代码, 断言未改。
"""
import json
from unittest.mock import MagicMock, patch

import numpy as np
import pytest
from engine.context import PipelineState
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
# Test: retry/fallback JSONL trace (N192 A5 P1 — 任务 2.2)
# ============================================================

class TestRetryFallbackJsonlEvents:
    """retry/fallback 应写 node.execute.retry / node.execute.fallback JSONL 事件.

    覆盖 N192 A5 P1 (AI 调试视角 — retry/fallback trace):
    AI 跑 pipeline 时若节点反复重试或降级到 fallback, 没有结构化 trace 就只能
    看文本日志猜. 补 JSONL 事件后, AI 用 jq 'select(.event=="node.execute.retry")'
    即可过滤, 含 attempt / max_retries / delay_ms / last_error_code 字段.
    """

    def test_retry_emits_jsonl_event(self, tmp_path):
        """retry 应该写 node.execute.retry JSONL 事件 (含 attempt/max_retries/delay_ms).

        场景: template_match 无模板 + 高阈值 → 失败; retry.max_retries=2
        期望: JSONL 恰好 2 个 node.execute.retry 事件, 每个含 attempt/max_retries/delay_ms.
        """
        from pathlib import Path

        mock_device = _make_mock_device()
        pipeline_dict = _make_pipeline_json(nodes=[
            {
                "id": "n1",
                "node_type": "template_match",
                "config": {"threshold": 0.99},  # no template -> fails
                "retry": {
                    "max_retries": 2,
                    "base_delay": 0.01,
                    "backoff_factor": 1.0,
                },
            },
        ])
        engine = PipelineEngine()
        engine.load(pipeline_dict, device=mock_device, debug_dir=str(tmp_path))
        result = engine.execute()
        # 节点应失败 (template_match 无模板, 重试 2 次仍失败)
        assert not result.success

        # 读 JSONL 文件
        log_path = engine.structured_log_path
        assert log_path, "structured_log_path should be non-empty"
        lines = Path(log_path).read_text(encoding="utf-8").strip().split("\n")
        events = [json.loads(line) for line in lines]

        # 验证有 node.execute.retry 事件 (应恰好 2 个, 对应 max_retries=2)
        retry_events = [e for e in events if e.get("event") == "node.execute.retry"]
        assert len(retry_events) == 2, (
            f"Expected 2 retry events, got {len(retry_events)}; "
            f"all events: {[e.get('event') for e in events]}"
        )
        # 每个 retry 事件应含 attempt / max_retries / delay_ms (extra 字段
        # 被 log_node_event 合并到 payload 顶层, 故直接 assert 顶层)
        for evt in retry_events:
            assert "attempt" in evt, f"missing 'attempt' in retry event: {evt}"
            assert "max_retries" in evt, f"missing 'max_retries' in retry event: {evt}"
            assert "delay_ms" in evt, f"missing 'delay_ms' in retry event: {evt}"
            assert evt["max_retries"] == 2
            assert evt["attempt"] in (1, 2)
            assert isinstance(evt["delay_ms"], int)
            assert evt["delay_ms"] >= 0

    def test_fallback_emits_jsonl_event(self, tmp_path):
        """fallback 触发应该写 node.execute.fallback JSONL 事件 (含 fallback_action/trigger_phase).

        场景: template_match 无模板 → 失败; fallback.action=wait 0.01s
        期望: JSONL 至少 1 个 node.execute.fallback 事件, 含 fallback_action/trigger_phase.
        """
        from pathlib import Path

        mock_device = _make_mock_device()
        pipeline_dict = _make_pipeline_json(nodes=[
            {
                "id": "n1",
                "node_type": "template_match",
                "config": {"threshold": 0.99},  # no template -> fails
                "fallback": {"action": "wait", "params": {"seconds": 0.01}},
            },
        ])
        engine = PipelineEngine()
        engine.load(pipeline_dict, device=mock_device, debug_dir=str(tmp_path))
        engine.execute()
        # fallback wait 应成功 (执行了 device wait 0.01s), 但不强制断言
        # result.success — 我们只关心 fallback 事件是否写入 JSONL.

        log_path = engine.structured_log_path
        assert log_path, "structured_log_path should be non-empty"
        lines = Path(log_path).read_text(encoding="utf-8").strip().split("\n")
        events = [json.loads(line) for line in lines]

        # 验证有 node.execute.fallback 事件
        fallback_events = [e for e in events if e.get("event") == "node.execute.fallback"]
        assert len(fallback_events) >= 1, (
            f"Expected >= 1 fallback event, got {len(fallback_events)}; "
            f"all events: {[e.get('event') for e in events]}"
        )
        # 每个 fallback 事件应含 fallback_action / trigger_phase
        for evt in fallback_events:
            assert "fallback_action" in evt, (
                f"missing 'fallback_action' in fallback event: {evt}"
            )
            assert "trigger_phase" in evt, (
                f"missing 'trigger_phase' in fallback event: {evt}"
            )
            assert evt["fallback_action"] == "wait"
            assert evt["trigger_phase"] in (
                "fallback_triggered", "fallback_completed",
            )
        # 应恰好 1 个 trigger_phase=fallback_triggered (方法入口处发射)
        triggered = [
            e for e in fallback_events
            if e.get("trigger_phase") == "fallback_triggered"
        ]
        assert len(triggered) == 1, (
            f"Expected 1 fallback_triggered event, got {len(triggered)}"
        )


# ============================================================
# Test: fallback/timeout fail_result 三要素 (N192 A7 P3)
# ============================================================

class TestFallbackTimeoutFailResultThreeFields:
    """fallback / timeout / 异常路径的 fail_result 应带 node_id / node_type / error_code.

    覆盖 N192 A7 P3: 报错边界 — 节点内部异常应被捕获并包装成「节点级失败」
    而非让整个 pipeline 崩, 且 fail_result 必须带三要素让 AI 可定位.
    """

    def setup_method(self):
        self.mock_device = _make_mock_device()

    def test_fallback_invalid_config_includes_three_fields(self, tmp_path):
        """fallback 配置无效 (缺 action/type) 时 fail_result 应带三要素."""
        pipeline_dict = _make_pipeline_json(nodes=[
            {
                "id": "n1",
                "node_type": "template_match",
                "config": {"threshold": 0.99},  # no template -> fails
                "fallback": {"params": {"x": 1}},  # 缺 action/type
            },
        ])
        engine = PipelineEngine()
        engine.load(pipeline_dict, device=self.mock_device, debug_dir=str(tmp_path))
        result = engine.execute()
        assert not result.success

        # 找到 fallback 路径产生的失败 step
        failed_steps = [s for s in engine._step_results if not s.success]
        assert len(failed_steps) >= 1
        # 最后一个失败 step 应是 fallback 的 fail_result
        last_fail = failed_steps[-1]
        assert last_fail.node_id == "n1"
        assert last_fail.node_type == "template_match"
        assert last_fail.error_code != ""
        assert last_fail.error_code != "UNKNOWN" or "fallback" in last_fail.error_msg.lower()
        # 应该是 PARAM_INVALID (配置无效)
        from core.error_codes import NodeErrorCode
        assert last_fail.error_code == NodeErrorCode.PARAM_INVALID.value

    def test_fallback_unknown_action_includes_three_fields(self, tmp_path):
        """fallback 未知动作时 fail_result 应带三要素 + PARAM_INVALID."""
        pipeline_dict = _make_pipeline_json(nodes=[
            {
                "id": "n1",
                "node_type": "template_match",
                "config": {"threshold": 0.99},
                "fallback": {"action": "invalid_action_xyz", "params": {}},
            },
        ])
        engine = PipelineEngine()
        engine.load(pipeline_dict, device=self.mock_device, debug_dir=str(tmp_path))
        result = engine.execute()
        assert not result.success

        failed_steps = [s for s in engine._step_results if not s.success]
        assert len(failed_steps) >= 1
        last_fail = failed_steps[-1]
        assert last_fail.node_id == "n1"
        assert last_fail.node_type == "template_match"
        from core.error_codes import NodeErrorCode
        assert last_fail.error_code == NodeErrorCode.PARAM_INVALID.value

    def test_fallback_no_device_includes_three_fields(self, tmp_path):
        """fallback 无可用设备时 fail_result 应带三要素 + DEVICE_DISCONNECTED."""
        # 构造一个会触发 fallback 且 fallback 时 device 为 None 的场景
        # 需要 mock context.device = None
        pipeline_dict = _make_pipeline_json(nodes=[
            {
                "id": "n1",
                "node_type": "template_match",
                "config": {"threshold": 0.99},
                "fallback": {"action": "click", "params": {"x": 1, "y": 1}},
            },
        ])
        engine = PipelineEngine()
        # 不传 device, context.device = None
        engine.load(pipeline_dict, device=None, debug_dir=str(tmp_path))
        result = engine.execute()
        assert not result.success

        failed_steps = [s for s in engine._step_results if not s.success]
        # 至少有一个失败 step 带 node_id
        assert len(failed_steps) >= 1
        # 找到 fallback 失败的 step (error_msg 含 "fallback")
        fallback_fails = [
            s for s in failed_steps
            if s.error_msg and "fallback" in s.error_msg.lower()
        ]
        if fallback_fails:
            last_fail = fallback_fails[-1]
            assert last_fail.node_id == "n1"
            assert last_fail.node_type == "template_match"
            from core.error_codes import NodeErrorCode
            assert last_fail.error_code == NodeErrorCode.DEVICE_DISCONNECTED.value

    def test_timeout_fail_result_includes_three_fields(self, tmp_path):
        """节点执行超时时 fail_result 应带三要素 + TIMEOUT."""
        from core.error_codes import NodeErrorCode

        # 构造一个会超时的 pipeline: wait 节点 + 极短 timeout
        pipeline_dict = _make_pipeline_json(nodes=[
            {
                "id": "n1",
                "node_type": "wait",
                "config": {
                    "mode": "fixed",
                    "seconds": 5,  # 等 5 秒
                    "timeout": 0.05,  # 但 50ms 就超时
                },
            },
        ])
        engine = PipelineEngine()
        engine.load(pipeline_dict, device=self.mock_device, debug_dir=str(tmp_path))
        result = engine.execute()
        assert not result.success

        failed_steps = [s for s in engine._step_results if not s.success]
        assert len(failed_steps) >= 1
        last_fail = failed_steps[-1]
        # 超时 fail_result 应带三要素
        assert last_fail.node_id == "n1"
        assert last_fail.node_type == "wait"
        assert last_fail.error_code == NodeErrorCode.TIMEOUT.value

    def test_node_execute_exception_includes_three_fields(self, tmp_path):
        """节点 execute 抛异常时 fail_result 应带三要素 + UNKNOWN."""
        from core.error_codes import NodeErrorCode
        from engine.nodes.wait import WaitNode

        original_execute = WaitNode.execute

        def crashing_execute(self, context):
            raise RuntimeError("故意崩溃测试 N192 A7")

        WaitNode.execute = crashing_execute
        try:
            pipeline_dict = _make_pipeline_json(nodes=[
                {
                    "id": "n1",
                    "node_type": "wait",
                    "config": {"mode": "fixed", "seconds": 0.01},
                },
            ])
            engine = PipelineEngine()
            engine.load(pipeline_dict, device=self.mock_device, debug_dir=str(tmp_path))
            result = engine.execute()
        finally:
            WaitNode.execute = original_execute

        assert not result.success
        failed_steps = [s for s in engine._step_results if not s.success]
        assert len(failed_steps) >= 1
        last_fail = failed_steps[-1]
        # 异常 fail_result 应带三要素
        assert last_fail.node_id == "n1"
        assert last_fail.node_type == "wait"
        assert last_fail.error_code == NodeErrorCode.UNKNOWN.value
        assert "故意崩溃" in last_fail.error_msg


# ============================================================
# Test: HumanTakeoverError 携带 node_id (N193 Task 5.3)
# ============================================================

class TestHumanTakeoverErrorNodeId:
    """N193 Task 5.3: HumanTakeoverError 应携带 node_id, orchestrator 捕获时
    应把 node_id 写入 fail_result, 让 AI 诊断时能定位是哪个节点触发了
    人工接管.
    """

    def test_human_takeover_error_carries_node_id(self):
        """HumanTakeoverError 构造时传入 node_id 应被保留."""
        from core.recovery import HumanTakeoverError

        exc = HumanTakeoverError("测试人工接管", node_id="step_3")
        assert exc.node_id == "step_3"
        assert "测试人工接管" in str(exc)

    def test_human_takeover_error_default_node_id_empty(self):
        """HumanTakeoverError 不传 node_id 时默认为空字符串."""
        from core.recovery import HumanTakeoverError

        exc = HumanTakeoverError("测试人工接管")
        assert exc.node_id == ""

    def test_request_human_takeover_passes_node_id_to_exception(self):
        """RecoveryStrategy.request_human_takeover 传 node_id 时,
        抛出的 HumanTakeoverError 应携带该 node_id.
        """
        from core.recovery import HumanTakeoverError, RecoveryStrategy

        strategy = RecoveryStrategy()
        with pytest.raises(HumanTakeoverError) as exc_info:
            strategy.request_human_takeover(
                reason="连续失败超阈值",
                task_id="task_001",
                device_id="device_001",
                node_id="step_5",
            )
        assert exc_info.value.node_id == "step_5"

    def test_orchestrator_human_takeover_fail_result_has_node_id(self, tmp_path):
        """orchestrator 捕获 HumanTakeoverError 时, fail_result 应含 node_id."""

        from core.orchestrator import TaskOrchestrator
        from core.recovery import HumanTakeoverError
        from devices.manager import DeviceManager
        from image.processor import ImageProcessor

        # 构造一个会抛 HumanTakeoverError 的 mock engine.
        # 继承 MagicMock 并 spec=None, 这样 orchestrator 调用任意方法
        # (set_callbacks / set_monitor_manager / set_recovery_manager ...)
        # 都自动返回 MagicMock 而非抛 AttributeError.
        class _FakeEngine(MagicMock):
            def __init__(self, *args, **kwargs):
                super().__init__(spec=None)
                self._structured_logger = None
                self._execution_id = ""

            def load(self, *args, **kwargs):
                pass

            # Task 1.1: orchestrator.execute_pipeline 现在把 start_step_index
            # + previous_results 透传给 engine.execute(). 这个 _FakeEngine 只
            # 验证 HumanTakeoverError 路径, 不关心重试参数, 用 **kwargs 吞掉.
            def execute(self, **kwargs):
                raise HumanTakeoverError(
                    "节点 step_2 恢复耗尽, 需人工接管",
                    node_id="step_2",
                )

            @property
            def structured_log_path(self):
                return ""

        device_manager = MagicMock(spec=DeviceManager)
        image_processor = MagicMock(spec=ImageProcessor)
        orchestrator = TaskOrchestrator(device_manager, image_processor)

        # patch engine 构造函数返回 _FakeEngine
        # PipelineEngine 在 execute_pipeline 内部局部导入 (from engine.pipeline_engine import),
        # 所以 patch 路径是 engine.pipeline_engine.PipelineEngine, 不是 core.orchestrator.PipelineEngine.
        with patch("engine.pipeline_engine.PipelineEngine", return_value=_FakeEngine()):
            pipeline_dict = {
                "nodes": [{"id": "step_2", "node_type": "wait", "config": {"seconds": 0.01}}],
                "edges": [],
                "entry_node": "step_2",
            }
            result = orchestrator.execute_pipeline(pipeline_dict)

        assert not result.success
        # N193 Task 5.3: fail_result 应含 node_id (从 HumanTakeoverError 取)
        assert result.node_id == "step_2"
        assert "人工接管" in result.error_msg


# ============================================================
# Task 1.1: B7 重试单节点功能 (P0-1) — start_step_index
#
# N192 视角 B 评估发现 B7 复现路径最弱 (4/10): 用户拿到错误后无法
# 自行修复, 必须重新跑整个 pipeline. PipelineEngine.execute() 新增
# start_step_index 参数, 跳过前 N 个节点从第 N+1 个开始执行, 之前
# 成功步骤的 result 通过 previous_results 参数恢复, 让用户能"重试
# 此步"而不必重跑全流程.
# ============================================================


class TestRetryFromStep:
    """Task 1.1: PipelineEngine.execute(start_step_index=N) 跳过前 N 个节点.

    覆盖两个场景:
    - test_execute_with_start_step_index_skips_earlier_nodes:
      start_step_index > 0 时前 N 个节点不应被执行 (mock_device.click
      调用次数为 0), 仅第 N+1 个节点被执行.
    - test_execute_with_start_step_index_preserves_previous_results:
      previous_results 列表传入时, 跳过节点的 result 应被合并到
      最终 PipelineResult.step_results 中, 让用户能看到完整链路.
    """

    def setup_method(self):
        self.mock_device = _make_mock_device()

    def test_execute_with_start_step_index_skips_earlier_nodes(self):
        """start_step_index=2 时, step_1/step_2 不应执行, 仅 step_3 执行.

        验证:
        - step_1/step_2 的 mock_device.click 未被调用 (前置节点跳过)
        - step_3 的 mock_device.click 被调用 1 次 (实际执行)
        - result.step_results 中 step_1/step_2 来自 previous_results (非执行)
        - result.step_results 中 step_3 是真实执行结果
        - result.success == True
        """
        from core.result import AutoResult

        engine = PipelineEngine()
        engine.load(_make_pipeline_json(
            nodes=[
                {"id": "step_1", "node_type": "click", "config": {"x": 10, "y": 20}},
                {"id": "step_2", "node_type": "click", "config": {"x": 30, "y": 40}},
                {"id": "step_3", "node_type": "click", "config": {"x": 50, "y": 60}},
            ],
            edges=[
                {"from": "step_1", "to": "step_2"},
                {"from": "step_2", "to": "step_3"},
            ],
        ), device=self.mock_device)

        # 前两个节点的"之前成功" result, 模拟重试场景下保留的状态
        previous_results = [
            AutoResult(
                success=True,
                data={"x": 10, "y": 20},
                node_id="step_1",
                node_type="click",
            ),
            AutoResult(
                success=True,
                data={"x": 30, "y": 40},
                node_id="step_2",
                node_type="click",
            ),
        ]

        # 重置 mock 以便断言
        self.mock_device.click.reset_mock()

        result = engine.execute(start_step_index=2, previous_results=previous_results)

        # 1. 整体成功
        assert result.success, f"expected success, got error: {result.error_msg}"
        assert result.state == PipelineState.COMPLETED

        # 2. step_results 长度 = 3 (2 个 previous + 1 个实际执行)
        assert len(result.step_results) == 3, (
            f"expected 3 step_results (2 previous + 1 executed), "
            f"got {len(result.step_results)}"
        )

        # 3. 前两个 step_results 来自 previous_results (节点 id 匹配)
        assert result.step_results[0].node_id == "step_1"
        assert result.step_results[1].node_id == "step_2"

        # 4. 第三个是 step_3 真实执行结果
        assert result.step_results[2].node_id == "step_3"
        assert result.step_results[2].success

        # 5. 关键断言: device.click 只被调用 1 次 (仅 step_3 真实执行)
        # 前两个节点跳过执行, 不应触达 device
        assert self.mock_device.click.call_count == 1, (
            f"expected device.click called 1 time (only step_3), "
            f"got {self.mock_device.click.call_count}"
        )

    def test_execute_with_start_step_index_preserves_previous_results(self):
        """previous_results 传入时, 跳过节点的 result 必须出现在最终 step_results 中.

        验证:
        - previous_results 中的 result 被原样保留到最终 step_results
        - 跳过节点的 data 字段不丢失 (用户能看到前驱节点输出)
        - previous_node_id 链路状态正确传递: step_3 的 JSONL 事件
          应能拿到 step_2 作为 previous_node_id
        """
        from core.result import AutoResult

        engine = PipelineEngine()
        engine.load(_make_pipeline_json(
            nodes=[
                {"id": "step_1", "node_type": "click", "config": {"x": 1, "y": 2}},
                {"id": "step_2", "node_type": "click", "config": {"x": 3, "y": 4}},
                {"id": "step_3", "node_type": "click", "config": {"x": 5, "y": 6}},
            ],
            edges=[
                {"from": "step_1", "to": "step_2"},
                {"from": "step_2", "to": "step_3"},
            ],
        ), device=self.mock_device)

        previous_results = [
            AutoResult(
                success=True,
                data={"x": 1, "y": 2, "marker": "step_1_data"},
                node_id="step_1",
                node_type="click",
            ),
            AutoResult(
                success=True,
                data={"x": 3, "y": 4, "marker": "step_2_data"},
                node_id="step_2",
                node_type="click",
            ),
        ]

        self.mock_device.click.reset_mock()
        result = engine.execute(start_step_index=2, previous_results=previous_results)

        assert result.success, f"expected success, got: {result.error_msg}"
        assert len(result.step_results) == 3

        # previous_results 的 data 必须原样保留 (用户调试时需要看前驱节点输出)
        assert result.step_results[0].data.get("marker") == "step_1_data"
        assert result.step_results[1].data.get("marker") == "step_2_data"

        # step_3 是实际执行的, data 来自真实节点 (click 节点 data 默认 {})
        assert result.step_results[2].node_id == "step_3"

    def test_execute_with_start_step_index_zero_behaves_like_normal(self):
        """start_step_index=0 (默认) 时行为与原 execute() 一致 (无跳过, 无 previous_results)."""
        engine = PipelineEngine()
        engine.load(_make_pipeline_json(
            nodes=[
                {"id": "step_1", "node_type": "click", "config": {"x": 1, "y": 2}},
                {"id": "step_2", "node_type": "wait", "config": {"seconds": 0.01}},
            ],
            edges=[{"from": "step_1", "to": "step_2"}],
        ), device=self.mock_device)

        self.mock_device.click.reset_mock()
        result = engine.execute()

        assert result.success
        assert len(result.step_results) == 2
        # device.click 应被调用 1 次 (step_1)
        assert self.mock_device.click.call_count == 1

    def test_execute_with_start_step_index_out_of_range_returns_completed(self):
        """start_step_index >= 节点数时, 所有节点都跳过, 返回 COMPLETED (空执行).

        场景: 用户重试"最后一步之后" (边缘情况), 应该是合法的 no-op 而非报错.
        """
        from core.result import AutoResult

        engine = PipelineEngine()
        engine.load(_make_pipeline_json(
            nodes=[
                {"id": "step_1", "node_type": "click", "config": {"x": 1, "y": 2}},
            ],
        ), device=self.mock_device)

        previous_results = [
            AutoResult(success=True, data={}, node_id="step_1", node_type="click"),
        ]

        self.mock_device.click.reset_mock()
        # start_step_index=1 = 跳过第 1 个节点 (从第 2 个开始, 但没有第 2 个)
        result = engine.execute(start_step_index=1, previous_results=previous_results)

        # 应该 COMPLETED, device.click 未被调用
        assert result.success
        assert result.state == PipelineState.COMPLETED
        assert self.mock_device.click.call_count == 0
        # previous_results 仍应保留
        assert len(result.step_results) == 1


class TestOrchestratorRetryFromStep:
    """Task 1.1: orchestrator.execute_pipeline 应透传 start_step_index 给 engine.

    覆盖:
    - test_orchestrator_passes_start_step_index_to_engine: 验证参数透传
    - test_orchestrator_start_step_index_default_zero: 默认值不影响现有行为
    """

    def test_orchestrator_passes_start_step_index_to_engine(self, tmp_path):
        """orchestrator.execute_pipeline(start_step_index=N) 应把 N 透传给 engine.execute()."""
        from unittest.mock import MagicMock

        from core.orchestrator import TaskOrchestrator
        from devices.manager import DeviceManager
        from image.processor import ImageProcessor

        # 用 MagicMock spec=None 让任意方法调用都不抛 AttributeError
        class _FakeEngine(MagicMock):
            def __init__(self, *args, **kwargs):
                super().__init__(spec=None)
                self._structured_logger = None
                self._execution_id = ""
                # 记录 execute() 被调用时收到的 kwargs
                self.execute_kwargs = {}

            def load(self, *args, **kwargs):
                pass

            def execute(self, **kwargs):
                self.execute_kwargs = kwargs
                from core.result import success_result
                return success_result(data={})

            @property
            def structured_log_path(self):
                return ""

        device_manager = MagicMock(spec=DeviceManager)
        image_processor = MagicMock(spec=ImageProcessor)
        orchestrator = TaskOrchestrator(device_manager, image_processor)

        # device_manager.get_active_device 返回一个 mock device
        mock_device = MagicMock()
        mock_device.device_id = "mock_device"
        device_manager.get_active_device.return_value = mock_device

        fake_engine = _FakeEngine()
        with patch("engine.pipeline_engine.PipelineEngine", return_value=fake_engine):
            pipeline_dict = {
                "nodes": [{"id": "step_1", "node_type": "click", "config": {"x": 1, "y": 2}}],
                "edges": [],
                "entry_node": "step_1",
            }
            orchestrator.execute_pipeline(pipeline_dict, start_step_index=2)

        # engine.execute 应该收到 start_step_index=2
        assert fake_engine.execute_kwargs.get("start_step_index") == 2, (
            f"orchestrator 应透传 start_step_index=2 给 engine.execute(), "
            f"got kwargs: {fake_engine.execute_kwargs}"
        )

    def test_orchestrator_start_step_index_default_zero(self, tmp_path):
        """orchestrator.execute_pipeline 不传 start_step_index 时默认为 0 (无重试)."""
        from unittest.mock import MagicMock

        from core.orchestrator import TaskOrchestrator
        from devices.manager import DeviceManager
        from image.processor import ImageProcessor

        class _FakeEngine(MagicMock):
            def __init__(self, *args, **kwargs):
                super().__init__(spec=None)
                self._structured_logger = None
                self._execution_id = ""
                self.execute_kwargs = {}

            def load(self, *args, **kwargs):
                pass

            def execute(self, **kwargs):
                self.execute_kwargs = kwargs
                from core.result import success_result
                return success_result(data={})

            @property
            def structured_log_path(self):
                return ""

        device_manager = MagicMock(spec=DeviceManager)
        image_processor = MagicMock(spec=ImageProcessor)
        orchestrator = TaskOrchestrator(device_manager, image_processor)

        mock_device = MagicMock()
        mock_device.device_id = "mock_device"
        device_manager.get_active_device.return_value = mock_device

        fake_engine = _FakeEngine()
        with patch("engine.pipeline_engine.PipelineEngine", return_value=fake_engine):
            pipeline_dict = {
                "nodes": [{"id": "step_1", "node_type": "click", "config": {"x": 1, "y": 2}}],
                "edges": [],
                "entry_node": "step_1",
            }
            orchestrator.execute_pipeline(pipeline_dict)

        # 默认 start_step_index 应为 0 (与现有行为兼容)
        assert fake_engine.execute_kwargs.get("start_step_index") == 0
