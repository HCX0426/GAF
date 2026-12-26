"""``test_structured_logger_*.py`` 共用的辅助（TD-437 拆分时抽出）。

拆 ``test_structured_logger.py`` 之前 ``_read_jsonl`` 住在同一个文件里，
被三段共用。按场景分文件后它需要一个共同落点。

放 ``tests/`` 下而不是 ``conftest.py``：这是普通函数不是 fixture，
显式 import 比隐式注入更容易看出每个文件真正依赖什么。
"""
from __future__ import annotations

import json


def _read_jsonl(path: str) -> list:
    """Read a JSONL file and return the list of parsed JSON objects."""
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]

