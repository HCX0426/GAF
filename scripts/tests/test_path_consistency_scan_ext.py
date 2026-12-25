"""test_path_consistency_scan_ext.py - 扫描后缀覆盖的回归测试（2026-12-23）。

背景：``check_path_consistency.py`` 的 ``SCAN_EXTENSIONS`` 长期只有
``.py/.ts/.tsx/.js/.jsx/.md``，而 ``.pre-commit-config.yaml`` 的 ``entry:`` 和
``.github/workflows/*.yml`` 的 ``run:`` 是**真正驱动执行**的脚本引用。这些文件
是检查的唯一盲区：一旦其中 ``scripts/`` 引用子目录写错，hook 会静默跳过，commit
仍然通过，直到 CI 才炸（2026-12-23 在 rolecard 侧遇到过同类「尺子盲区」）。

本测试锁三件事：
1. ``.yml`` / ``.yaml`` 在 ``SCAN_EXTENSIONS`` 内（防被悄悄收窄）；
2. yaml 里的 ``scripts/x.py`` 引用能被 ``scan_file`` 识别为 ``script_ref``；
3. ``.ps1`` / ``.sh`` **不在**清单内——不是遗漏，而是实测取舍：补扫这两个后缀会
   新增 10 个 error，全部是 conda/venv 安装位置探测候选（合法例外）。放宽正则去
   迎合它们，会把真正该报的本机绝对路径一起放掉。

Run with: ``python -m pytest scripts/tests/test_path_consistency_scan_ext.py -v``
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parents[1]
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from hooks import check_path_consistency as cpc  # noqa: E402

pytestmark = pytest.mark.unit


def test_yml_yaml_are_scanned() -> None:
    """`.yml` / `.yaml` 必须在扫描后缀里（pre-commit 与 CI 引用的载体）。"""
    assert ".yml" in cpc.SCAN_EXTENSIONS
    assert ".yaml" in cpc.SCAN_EXTENSIONS


def test_ps1_sh_are_deliberately_excluded() -> None:
    """`.ps1` / `.sh` 是记录在案的取舍，不是漏项；改这里前先读 SCAN_EXTENSIONS 注释。"""
    assert ".ps1" not in cpc.SCAN_EXTENSIONS
    assert ".sh" not in cpc.SCAN_EXTENSIONS


def test_scan_file_detects_script_ref_in_yaml(tmp_path: Path) -> None:
    """yaml 的 `entry: python scripts/hooks/x.py` 要能被识别成 script_ref。"""
    yml = tmp_path / ".pre-commit-config.yaml"
    yml.write_text(
        "repos:\n"
        "  - repo: local\n"
        "    hooks:\n"
        "      - id: demo\n"
        "        entry: python scripts/hooks/check_lessons_updated.py\n",
        encoding="utf-8",
    )

    hits = cpc.scan_file(yml)

    categories = [cat for _line, _literal, cat in hits]
    literals = [literal for _line, literal, _cat in hits]
    assert "script_ref" in categories
    assert "scripts/hooks/check_lessons_updated.py" in literals


def test_wrong_subdir_in_yaml_is_reported_as_error(tmp_path: Path) -> None:
    """yaml 里的脚本引用写错子目录 → evaluate 必须报 error（不是静默跳过）。"""
    # 负例里的错误路径在运行时拼出来：本文件自身也会被 check_path_consistency
    # 扫描，写成字面量会让「故意写错的样例」被当成真的漂移报出来（首次提交时
    # 门禁正是这样抓到它的）。
    wrong_path = "/".join(("scripts", "check_lessons_updated.py"))
    yml = tmp_path / "ci.yml"
    yml.write_text(
        "jobs:\n"
        "  build:\n"
        "    steps:\n"
        f"      - run: python {wrong_path}\n",
        encoding="utf-8",
    )

    hits = {yml: cpc.scan_file(yml)}
    error_count, _warn, messages = cpc.evaluate(hits, [], tmp_path)

    assert error_count == 1
    assert "script path drift" in messages[0]
    assert "scripts/hooks/check_lessons_updated.py" in messages[0]
