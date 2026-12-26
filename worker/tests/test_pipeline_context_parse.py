"""PipelineContext 序列化 / Parser / Validator / Result / Edge / Graph 边界 / 枚举。

从 ``test_pipeline_engine.py`` 按被测单元拆出（TD-437）: 只搬代码, 断言未改。
"""
import json

import pytest
from core.result import success_result
from engine.context import PipelineContext, PipelineState, StepSnapshot, StepState
from engine.node import PipelineNode
from engine.parser import PipelineEdge, PipelineGraph, PipelineParser
from engine.pipeline_engine import PipelineResult
from engine.validator import PipelineValidator, ValidationError

pytestmark = pytest.mark.integration

# ============================================================
# Test: PipelineContext 序列化
# ============================================================

class TestPipelineContext:
    """PipelineContext 测试"""

    def test_context_serialize_restore(self):
        """测试上下文序列化/恢复往返"""
        ctx = PipelineContext(
            current_step_index=3,
            variables={"key1": "val1", "key2": 42},
            pipeline_snapshot={"entry_node": "start"},
        )
        ctx.record_step("n1", "click", StepState.COMPLETED, {"x": 10})
        ctx.record_step("n2", "wait", StepState.COMPLETED, {"s": 1.0})

        data = ctx.serialize()
        restored = PipelineContext.restore(data)

        assert restored.current_step_index == 3
        assert restored.variables == {"key1": "val1", "key2": 42}
        assert restored.pipeline_snapshot == {"entry_node": "start"}
        assert len(restored.step_states) == 2
        assert restored.step_states[0].node_id == "n1"
        assert restored.step_states[1].node_id == "n2"

    def test_context_variable_operations(self):
        """测试上下文变量读写"""
        ctx = PipelineContext()
        ctx.set_variable("name", "test")
        assert ctx.get_variable("name") == "test"
        assert ctx.get_variable("missing", "default") == "default"

    def test_context_get_completed_step_ids(self):
        """测试获取已完成步骤 ID"""
        ctx = PipelineContext()
        ctx.record_step("a", "click", StepState.COMPLETED)
        ctx.record_step("b", "wait", StepState.FAILED)
        ctx.record_step("c", "ocr", StepState.COMPLETED)
        assert ctx.get_completed_step_ids() == ["a", "c"]

    def test_context_reset(self):
        """测试上下文重置"""
        ctx = PipelineContext(current_step_index=5, variables={"k": "v"})
        ctx.record_step("n1", "click", StepState.COMPLETED)
        ctx.reset()
        assert ctx.current_step_index == 0
        assert ctx.variables == {}
        assert ctx.step_states == []

    def test_step_snapshot_serialize_restore(self):
        """测试 StepSnapshot 序列化/恢复"""
        snap = StepSnapshot(
            step_index=0,
            node_id="n1",
            node_type="click",
            state=StepState.COMPLETED,
            result_data={"x": 10},
            error_msg="",
            elapsed_time=0.5,
        )
        d = snap.to_dict()
        restored = StepSnapshot.from_dict(d)
        assert restored.step_index == 0
        assert restored.node_id == "n1"
        assert restored.state == StepState.COMPLETED
        assert restored.result_data == {"x": 10}


# ============================================================
# Test: PipelineParser
# ============================================================

class TestPipelineParser:
    """PipelineParser 测试"""

    def test_parse_standard_json(self):
        """解析标准格式 JSON"""
        json_str = json.dumps({
            "nodes": [
                {"id": "n1", "node_type": "click", "config": {"x": 10, "y": 20}},
                {"id": "n2", "node_type": "wait", "config": {"seconds": 1}},
            ],
            "edges": [
                {"from": "n1", "to": "n2"},
            ],
            "entry_node": "n1",
        })
        graph = PipelineParser.parse(json_str)
        assert graph.entry_node == "n1"
        assert len(graph.nodes) == 2
        assert graph.get_node("n1").node_type == "click"
        assert graph.get_node("n2").node_type == "wait"
        assert graph.get_next_node_id("n1") == "n2"

    def test_parse_simplified_format(self):
        """解析简化格式（type 而非 node_type）"""
        json_str = json.dumps({
            "entry": "start",
            "steps": [
                {"id": "start", "type": "click", "config": {"x": 5, "y": 5}},
                {"id": "end", "type": "wait", "config": {"seconds": 1}},
            ],
            "edges": [{"from": "start", "to": "end"}],
        })
        graph = PipelineParser.parse(json_str)
        assert graph.entry_node == "start"
        assert graph.get_node("start").node_type == "click"

    def test_parse_auto_entry_inference(self):
        """测试自动推断入口节点"""
        json_str = json.dumps({
            "nodes": [
                {"id": "first", "node_type": "click", "config": {}},
                {"id": "second", "node_type": "wait", "config": {}},
            ],
        })
        graph = PipelineParser.parse(json_str)
        assert graph.entry_node == "first"

    def test_parse_unknown_node_type_detected(self):
        """测试未知节点类型触发验证"""
        json_str = json.dumps({
            "nodes": [
                {"id": "n1", "node_type": "click", "config": {}},
            ],
        })
        graph = PipelineParser.parse(json_str)
        # click 已知，应成功
        assert graph.get_node("n1").node_type == "click"

    def test_pipeline_graph_to_dict(self):
        """测试 PipelineGraph 序列化"""
        graph = PipelineParser.parse(json.dumps({
            "nodes": [
                {"id": "a", "node_type": "click", "config": {"x": 1}},
            ],
            "entry_node": "a",
        }))
        d = graph.to_dict()
        assert len(d["nodes"]) == 1
        assert d["entry_node"] == "a"


# ============================================================
# Test: PipelineValidator
# ============================================================

class TestPipelineValidator:
    """PipelineValidator 测试"""

    def test_valid_graph(self):
        """测试有效图通过校验"""
        json_str = json.dumps({
            "nodes": [
                {"id": "n1", "node_type": "click", "config": {"x": 1}},
                {"id": "n2", "node_type": "wait", "config": {"seconds": 1}},
            ],
            "edges": [{"from": "n1", "to": "n2"}],
            "entry_node": "n1",
        })
        graph = PipelineParser.parse(json_str)
        errors = PipelineValidator.validate(graph)
        assert len(errors) == 0

    def test_missing_entry(self):
        """测试缺少入口节点"""
        graph = PipelineGraph(
            nodes={
                "n1": PipelineNode(id="n1", node_type="click"),
            },
            entry_node="",
        )
        errors = PipelineValidator.validate(graph)
        assert any(e.error_type == "missing_entry" for e in errors)

    def test_invalid_entry(self):
        """测试入口节点不存在"""
        graph = PipelineGraph(
            nodes={
                "n1": PipelineNode(id="n1", node_type="click"),
            },
            entry_node="n_nonexistent",
        )
        errors = PipelineValidator.validate(graph)
        assert any(e.error_type == "invalid_entry" for e in errors)

    def test_orphan_node(self):
        """测试孤立节点检测"""
        json_str = json.dumps({
            "nodes": [
                {"id": "n1", "node_type": "click", "config": {}},
                {"id": "n2", "node_type": "wait", "config": {}},
            ],
            "edges": [{"from": "n1", "to": "n2"}],
            "entry_node": "n1",
        })
        # n2 有入边，n1 有出边，所以没有孤立节点
        graph = PipelineParser.parse(json_str)
        errors = PipelineValidator.validate(graph)
        assert not any(e.error_type == "orphan_node" for e in errors)

    def test_circular_ref_detected(self):
        """测试循环引用检测"""
        json_str = json.dumps({
            "nodes": [
                {"id": "n1", "node_type": "click", "config": {}},
                {"id": "n2", "node_type": "wait", "config": {}},
                {"id": "n3", "node_type": "click", "config": {}},
            ],
            "edges": [
                {"from": "n1", "to": "n2"},
                {"from": "n2", "to": "n3"},
                {"from": "n3", "to": "n1"},
            ],
            "entry_node": "n1",
        })
        graph = PipelineParser.parse(json_str)
        errors = PipelineValidator.validate(graph)
        assert any(e.error_type == "circular_ref" for e in errors)

    def test_validator_is_valid(self):
        """测试 is_valid 快捷方法"""
        json_str = json.dumps({
            "nodes": [
                {"id": "n1", "node_type": "click", "config": {}},
            ],
            "entry_node": "n1",
        })
        graph = PipelineParser.parse(json_str)
        assert PipelineValidator.is_valid(graph) is True


# ============================================================
# Test: PipelineResult
# ============================================================

class TestPipelineResult:
    """PipelineResult 测试"""

    def test_result_bool(self):
        """测试布尔转换"""
        r = PipelineResult(success=True, state=PipelineState.COMPLETED)
        assert bool(r) is True
        r2 = PipelineResult(success=False, state=PipelineState.FAILED)
        assert bool(r2) is False

    def test_result_fields(self):
        """测试结果字段"""
        r = PipelineResult(
            success=False,
            state=PipelineState.FAILED,
            error_msg="something wrong",
            elapsed_time=1.5,
            step_results=[success_result()],
        )
        assert r.state == PipelineState.FAILED
        assert r.error_msg == "something wrong"
        assert r.elapsed_time == 1.5
        assert len(r.step_results) == 1


# ============================================================
# Test: PipelineEdge
# ============================================================

class TestPipelineEdge:
    """PipelineEdge 测试"""

    def test_edge_to_from_dict(self):
        """测试边的序列化/反序列化"""
        edge = PipelineEdge(from_node="a", to_node="b", label="true", condition="x > 0")
        d = edge.to_dict()
        assert d["from"] == "a"
        assert d["to"] == "b"
        assert d["label"] == "true"
        assert d["condition"] == "x > 0"

        restored = PipelineEdge.from_dict(d)
        assert restored.from_node == "a"
        assert restored.to_node == "b"
        assert restored.label == "true"

    def test_edge_from_dict_minimal(self):
        """测试最小字段反序列化"""
        edge = PipelineEdge.from_dict({"from": "a", "to": "b"})
        assert edge.from_node == "a"
        assert edge.to_node == "b"
        assert edge.label == ""
        assert edge.condition is None


# ============================================================
# Test: PipelineGraph 边界情况
# ============================================================

class TestPipelineGraphEdgeCases:
    """PipelineGraph 边界情况测试"""

    def test_empty_graph(self):
        """测试空图"""
        graph = PipelineGraph()
        assert graph.get_node("x") is None
        assert graph.get_next_node_id("x") is None
        assert graph.get_all_node_ids() == []

    def test_graph_from_nodes_with_next_node_id(self):
        """测试从节点 next_node_id 推断边"""
        data = {
            "nodes": [
                {"id": "a", "node_type": "click", "config": {}, "next_node_id": "b"},
                {"id": "b", "node_type": "wait", "config": {}},
            ],
            "entry_node": "a",
        }
        graph = PipelineGraph.from_dict(data)
        assert graph.get_next_node_id("a") == "b"

    def test_validation_error_str(self):
        """测试 ValidationError 字符串表示"""
        err = ValidationError(
            error_type="missing_entry",
            message="缺少入口",
            node_id="n1",
        )
        s = str(err)
        assert "missing_entry" in s
        assert "n1" in s
        assert "缺少入口" in s


# ============================================================
# Test: 枚举类型
# ============================================================

class TestEnums:
    """枚举类型测试"""

    def test_pipeline_state_values(self):
        """测试 PipelineState 枚举值"""
        assert PipelineState.PENDING.value == "pending"
        assert PipelineState.RUNNING.value == "running"
        assert PipelineState.PAUSED.value == "paused"
        assert PipelineState.COMPLETED.value == "completed"
        assert PipelineState.FAILED.value == "failed"
        assert PipelineState.CANCELLED.value == "cancelled"

    def test_step_state_values(self):
        """测试 StepState 枚举值"""
        assert StepState.PENDING.value == "pending"
        assert StepState.COMPLETED.value == "completed"
        assert StepState.FAILED.value == "failed"
        assert StepState.SKIPPED.value == "skipped"
