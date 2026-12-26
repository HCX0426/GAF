"""``test_node_fail_*.py`` 共用的工厂函数（TD-437 拆分时抽出）。

拆 ``test_node_fail_diagnostics.py`` 之前这三个 helper 住在同一个文件里，
跨场景复用不被察觉。按场景分文件后它们需要一个共同落点。

放 ``tests/`` 下而不是 ``conftest.py``：这些是普通函数不是 fixture，显式 import
比隐式注入更容易看出每个文件真正依赖什么。
"""
from __future__ import annotations

from unittest.mock import MagicMock

from engine.context import PipelineContext
from engine.node import PIPELINE_NODE_REGISTRY


def _make_node(node_type, node_id="test_node", config=None):
    """通过工厂创建节点实例."""
    return PIPELINE_NODE_REGISTRY[node_type].from_dict({
        "id": node_id,
        "node_type": node_type,
        "config": config or {},
    })


def _make_capture_device(screen=None, raise_exc=None):
    """Build mock device whose capture_screen returns screen / raises raise_exc."""
    dev = MagicMock()
    dev.device_id = "mock"
    if raise_exc is not None:
        dev.capture_screen.side_effect = raise_exc
    else:
        dev.capture_screen.return_value = screen
    return dev


def _make_context(device=None, debug_mode=False, transformer=None):
    """Build a real PipelineContext with given device / transformer."""
    ctx = PipelineContext()
    ctx.device = device
    ctx.debug_mode = debug_mode
    ctx.coord_transformer = transformer  # None → legacy raw-pixel path
    return ctx


