"""test_path_consistency_section_ref.py - 章节名指针校验的回归测试（2026-12-23）。

背景：``check_path_consistency.py`` 原先只查两类引用——绝对路径字面量
（``abs``）和 ``scripts/x.py`` 脚本引用（``script_ref``）。它**不查**「指向某份
markdown 里某个章节名」这种指针。上一轮就是这么漏检的：``rules/project_rules.md``
把「计划制定」指到 ``dev-skills/docs/code-standards.md``「方案自决」，而
``code-standards.md`` 里根本没有这一节（真实标题是 ``## 重构与方案自决：七维度评分``，
而「计划制定」的正文在 ``dev-skills/AGENTS.md`` §1 第 5 条）。指针写错时没有任何
机制报警，只能靠人肉发现。本文件锁住新加的 ``section_ref`` 判据。

本测试锁五件事：
1. 章节名在目标文件的某个 ATX 标题里 → 不报（避免把正常指针打成 error）；
2. 章节名不在任何标题里 → 报 error（这是判据存在的理由）；
3. **目标文件不存在 → 报 warning，不报 error**。这是刻意取舍，写死在这里：
   悬空的 md 路径已由 doc-drift hook 负责，这里再报 error 只是同一件事换个人
   喊，却会以「路径不一致」的名义挡住提交；而「文件在、章节没了」是别的检查
   都看不见的，所以那一类才是 error；
4. 围栏代码块里的 ``#`` 注释不算标题——否则写错的章节名可以靠撞上一个代码注释
   蒙混过关；
5. 真实仓库全量扫描 ``error == 0``，把「尺子本身是对的、仓里也确实干净」钉死。
6. 判据只认 ATX 标题：只存在于**粗体列表项**里的章节名会被报成 error。这是刻意
   不支持的写法（不是缺陷）——``dev-skills/AGENTS.md`` 的「任务执行靠平台原生能力」
   就是「1. 原则」下的第 5 条粗体列表项，没有对应标题。放宽到粗体条目会让「章节名」
   失去唯一定位，所以宁可明说不支持：指到粗体条目时改写指向，或改用
   ``AGENTS.md`` §1 第 5 条这种不走本判据的形式。

关于存量：新判据首次全量跑出 0 个新增 error（15 处「」指针全部命中真实标题），
所以这里断言的是 0 而不是某个「已知存量 N」。若将来真有 >5 处存量错指针，按
约定应当只报数、不清仓，届时把断言改成 ``== N`` 并在本 docstring 写明 N 的来历。

Run with: ``python -m pytest scripts/tests/test_path_consistency_section_ref.py -v``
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

# Pointer syntax is backticked path + 「section name」. Both brackets are built
# from escapes so this test file can itself be scanned without the checker
# reading the fixture strings as real pointers.
LB, RB = "\u300c", "\u300d"

REPO_ROOT = SCRIPTS_DIR.parent

STD_DOC_BODY = (
    "# 编码标准\n"
    "\n"
    "## 重构与方案自决：七维度评分\n"
    "\n"
    "正文\n"
    "\n"
    "### 宣称完成前的证据口径\n"
    "\n"
    "```python\n"
    "# 这是围栏里的注释，不是标题\n"
    "```\n"
)


def _make_std_doc(root: Path) -> None:
    """Write the target doc the positive cases point at."""
    docs = root / "docs"
    docs.mkdir(parents=True, exist_ok=True)
    (docs / "std.md").write_text(STD_DOC_BODY, encoding="utf-8")


def _evaluate(root: Path, md_name: str, body: str) -> tuple[int, int, list[str]]:
    """Scan one fixture markdown and evaluate it."""
    source = root / md_name
    source.write_text(body, encoding="utf-8")
    hits = {source: cpc.scan_file(source)}
    return cpc.evaluate(hits, [], root)


def test_existing_section_is_not_reported(tmp_path: Path) -> None:
    """章节名命中真实标题 → 不报 error，也不报 warning。"""
    _make_std_doc(tmp_path)
    pointer = f"- 口径 → `docs/std.md`{LB}重构与方案自决{RB}\n"

    errors, warnings, messages = _evaluate(tmp_path, "rules.md", pointer)

    assert (errors, warnings) == (0, 0), messages


def test_missing_section_is_an_error(tmp_path: Path) -> None:
    """章节名不存在 → error，且消息指出目标文件里没有这一节。"""
    _make_std_doc(tmp_path)
    pointer = f"- 计划制定 → `docs/std.md`{LB}完全没有这一节{RB}\n"

    errors, _warnings, messages = _evaluate(tmp_path, "rules.md", pointer)

    assert errors == 1
    assert "section pointer" in messages[0]
    assert "has no such heading" in messages[0]
    assert "完全没有这一节" in messages[0]


def test_missing_target_file_is_a_warning_not_an_error(tmp_path: Path) -> None:
    """目标文件不存在 → warning（doc-drift hook 管悬空路径），不挡提交。"""
    pointer = f"- 见 `docs/not-there.md`{LB}任意章节{RB}\n"

    errors, warnings, messages = _evaluate(tmp_path, "rules.md", pointer)

    assert errors == 0
    assert warnings == 1
    assert "target file not found" in messages[0]


def test_fenced_code_comment_is_not_a_heading(tmp_path: Path) -> None:
    """围栏代码块里的 `#` 注释不算标题，不能让错指针蒙混过关。"""
    _make_std_doc(tmp_path)
    pointer = f"- 见 `docs/std.md`{LB}这是围栏里的注释{RB}\n"

    errors, _warnings, messages = _evaluate(tmp_path, "rules.md", pointer)

    assert errors == 1, messages
    assert "has no such heading" in messages[0]


def test_bare_path_pointer_is_checked(tmp_path: Path) -> None:
    """不带反引号的同一指针（路径后紧跟书名号，中间无空格）也要被查到。"""
    _make_std_doc(tmp_path)
    pointer = f"- 见 docs/std.md{LB}没有的章节{RB}\n"

    errors, _warnings, messages = _evaluate(tmp_path, "rules.md", pointer)

    assert errors == 1, messages


def test_space_before_bracket_is_not_a_pointer(tmp_path: Path) -> None:
    """路径与「」之间有空格 → 是普通行文，不是指针，不该报。"""
    _make_std_doc(tmp_path)
    pointer = f"- 见 `docs/std.md` 和{LB}随便什么{RB}\n"

    errors, warnings, messages = _evaluate(tmp_path, "rules.md", pointer)

    assert (errors, warnings) == (0, 0), messages


def test_ancestor_relative_pointer_resolves(tmp_path: Path) -> None:
    """指针按「所属文档」所在目录的祖先解析（`templates/x.md` 写在 docs/ 下）。"""
    nested = tmp_path / "docs"
    nested.mkdir()
    (tmp_path / "templates").mkdir()
    (tmp_path / "templates" / "guide.md").write_text("## 目录\n\n正文\n", encoding="utf-8")
    pointer = f"- 结构见 `templates/guide.md`{LB}目录{RB}\n"
    source = nested / "integration.md"
    source.write_text(pointer, encoding="utf-8")

    hits = {source: cpc.scan_file(source)}
    errors, warnings, messages = cpc.evaluate(hits, [], tmp_path)

    assert (errors, warnings) == (0, 0), messages


def test_repo_full_scan_has_no_section_pointer_errors() -> None:
    """真实仓库全量扫描：章节名指针 0 error（判据成立 + 仓里确实干净）。"""
    hits_by_file = {}
    for path in cpc.walk_repo(REPO_ROOT):
        hits = [hit for hit in cpc.scan_file(path) if hit[2] == "section_ref"]
        if hits:
            hits_by_file[path] = hits

    assert hits_by_file, "全仓扫不到任何 section_ref，判据大概率已失效"
    errors, _warnings, messages = cpc.evaluate(hits_by_file, [], REPO_ROOT)

    assert errors == 0, "\n".join(messages)


def test_bold_list_item_is_not_a_section_heading(tmp_path: Path) -> None:
    """粗体列表项不算章节：判据只认 ATX 标题，这条限制是刻意写死的。"""
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "principles.md").write_text(
        "## 1. 原则\n"
        "\n"
        "1. 第一条。\n"
        "2. **任务执行靠平台原生能力**：多步骤任务先写计划。\n",
        encoding="utf-8",
    )
    pointer = f"- 计划制定 → `docs/principles.md`{LB}任务执行靠平台原生能力{RB}\n"

    errors, _warnings, messages = _evaluate(tmp_path, "rules.md", pointer)

    assert errors == 1, messages
    assert "has no such heading" in messages[0]
