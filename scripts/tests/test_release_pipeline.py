"""发布链的静态判据：打包只构建、上传只走一处。

为什么要有这条（2026-12-26）：发布链从前是「`--publish always` 让 electron-builder 自己
建 Release 并上传，workflow 再补挂一个 SHA256SUMS」。这条路上传发生了**两次**，而
builder 的 GitHub publisher 并发上传时会竞争创建同一个 tag 的 Release —— 同仓的
rolecard-agent 在 v0.7.2 实测撞出过两个同 tag Release（其中一个只有 blockmap）。
现在的形状是：打包固定 `--publish never`，建 Release 与上传资产集中在 workflow 的
「Publish to GitHub Release」一步，幂等（已存在就复用）且一次传全。

判据按**真实命令**判，不按注释判：注释里提一句 `--publish always` 是允许的（解释为什么
不用它），而 `run:` 里真出现它才是回退。
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "release.yml"
DESKTOP_PKG = REPO_ROOT / "desktop" / "package.json"
BUILDER_YML = REPO_ROOT / "desktop" / "electron-builder.yml"

pytestmark = pytest.mark.unit


def _workflow_text() -> str:
    assert WORKFLOW.is_file(), "发布 workflow 不见了"
    return WORKFLOW.read_text(encoding="utf-8")


def _run_blocks() -> list[str]:
    """workflow 里所有 `run:` 后面的脚本体（多行块按缩进收齐）。

    只看命令体，不看注释：这条判据要拦的是"真的又让 builder 自己发布"，而注释里
    写清楚为什么不用它，恰恰是我们要留的知识。
    """
    lines = _workflow_text().splitlines()
    blocks: list[str] = []
    for i, line in enumerate(lines):
        stripped = line.strip()
        if not stripped.startswith("run:"):
            continue
        inline = stripped[len("run:") :].strip()
        if inline and inline != "|":
            blocks.append(inline)
            continue
        indent = len(line) - len(line.lstrip())
        body: list[str] = []
        for follow in lines[i + 1 :]:
            if follow.strip() and (len(follow) - len(follow.lstrip())) <= indent:
                break
            body.append(follow)
        blocks.append("\n".join(body))
    return blocks


def test_workflow_build_step_pins_publish_never() -> None:
    """打包那一步的**真实命令**必须显式带 `--publish never`。

    判的是 workflow 自己的 `run`，不是 `release:win` 里怎么写：这个 job checkout 的是
    **被发布的那个 ref**（tag），而 workflow 取自默认分支 —— 重跑旧 tag 时，跑的是旧 tag 里
    的 `package.json`。2026-12-26 实测：改成 `--publish never` 之后手动重跑 v2.0.1 直接红在
    "GH_TOKEN 未设置"，因为那个 tag 里的 `release:win` 还是 `--publish always`。
    所以这条命令必须写在 workflow 里，与被 checkout 的版本无关。
    """
    builders = [block for block in _run_blocks() if "run-electron-builder" in block]
    assert len(builders) == 1, f"打包命令应该只有一处：{builders}"
    command = builders[0]
    assert "--publish never" in command, f"打包没固定只构建：{command}"
    assert "--publish always" not in command, f"打包又把发布交给 builder 了：{command}"
    assert "release:win" not in command, "别经 release:win 转一手 —— 那个写法跟着 tag 走"


def test_release_win_script_also_never() -> None:
    """`release:win` 自己也固定成只构建：本机手动打发布包时不该顺手把包传上去。"""
    scripts = json.loads(DESKTOP_PKG.read_text(encoding="utf-8"))["scripts"]
    release = scripts["release:win"]
    assert "--publish never" in release, f"release:win 没固定只构建：{release}"
    assert "--publish always" not in release, f"release:win 又把发布交给 builder 了：{release}"


def test_workflow_never_publishes_always() -> None:
    """workflow 的真实命令里不许再有 `--publish always`（注释里解释它不算）。"""
    offenders = [block for block in _run_blocks() if "--publish always" in block]
    assert not offenders, f"发布又交回 builder 了：{offenders}"


def test_upload_has_single_idempotent_entry() -> None:
    """建 Release 只在一处：先查、没有才建、有就复用；上传一次带全资产。"""
    commands = "\n".join(_run_blocks())
    assert commands.count("gh release create") == 1, "建 Release 必须只有一处"
    assert "gh release upload" in commands, "没有任何一步真正上传资产"
    # 幂等：创建前先查一次，已存在就复用（重跑同一 tag 不该建出第二个 Release）。
    assert "releases?per_page=100" in commands, "建 Release 前没有先查是否存在"
    assert "--clobber" in commands, "重跑同一 tag 会死在 asset already exists"
    assert "--notes-from-tag" in commands, "Release 说明应取自 tag 的注释"


def test_uploaded_assets_include_update_manifest() -> None:
    """`latest.yml` 必须在**上传那一步**里被点名：缺了检查更新会静默失灵。

    只判"仓库里出现过 latest.yml"是不够的 —— 那可以由 SHA256SUMS 那一段或注释喂绿。
    这里要求它在同一个 `gh release upload` 的资产集合里：上传范围是按
    `desktop/release` 目录现取的，所以判的是"取目录的那一步 + upload 同处一个 run 块"。
    """
    blocks = [block for block in _run_blocks() if "gh release upload" in block]
    assert len(blocks) == 1, "上传应该只有一处"
    upload = blocks[0]
    assert "desktop/release" in upload, "上传资产不是从产物目录现取的"
    assert "latest.yml" in _workflow_text(), "workflow 里没有任何地方提 latest.yml"
    # 目录现取必须排除 builder 的调试日志与清单自身，否则会传一个不该给用户的文件。
    assert "builder-debug.yml" in upload, "上传范围没排除 builder-debug.yml"
    assert "SHA256SUMS" in upload, "上传范围没排除 SHA256SUMS 自身"


def test_publish_section_still_emits_manifest() -> None:
    """`publish:` 段要留着：latest.yml 与包内 app-update.yml 的产出看它在不在。"""
    yml = BUILDER_YML.read_text(encoding="utf-8")
    assert re.search(r"(?m)^publish:\s*$", yml), "publish 段没了 —— 清单也就不会产出"
    assert re.search(r"(?m)^\s{2}provider:\s*github\s*$", yml)
    assert re.search(r"(?m)^\s{2}releaseType:\s*release\s*$", yml), "将来恢复 publisher 时会落回 draft"
