"""gaf_post_commit_batch.py - Run post-commit reflection checks in one hook.

Why this exists
---------------
pre-commit with ``language: python`` adds ~1s venv activation overhead per
hook. With 2 post-commit hooks registered, that's ~2s of pure framework
overhead on every ``git commit`` (observed: 2.37s total, 0.45s actual work).

This batch script collapses 4 post-commit checks into a single hook
invocation, reducing post-commit time from ~2.37s to ~1.2s.

All 4 checks are **advisory, not gates** (post-commit hooks run AFTER the
commit is created; git gives them no way to fail it). Nothing here blocks
anything — the ones that need to block already run as hard checks on the
pre-commit hot-path (``gaf_governance_batch``). They only print WARNINGS to
stderr to remind the developer. Do not cite this batch as a gate.

What it runs (all advisory, none of them a gate)
-----------------------------------------------
    1. post_commit_reflection_check.py  (N134 evidence + A/B/C classification)
       advisory — 无硬门禁兜底: 反思分级是自述, 机器无法验证
    2. select_reflection_checks.py --diff HEAD~1  (P4 auto-select Y/N items)
       advisory — 打印勾选清单供人工用, 输出即用途
    3. check_claimed_rules.py (M2 声称-激活率回执: commit message N## vs diff 证据)
       硬门禁在 pre-commit: `check_claimed_rules.check_unclosed_review` (M2
       review-closure, CHECKS 内 hard)。此处只跑回执+写记录, 不重复拦截
    4. lessons.match_lessons_by_diff.py --base HEAD~1 --head HEAD
       (M3 diff→lesson 检索; 2026-12-23 由独立 hook `gaf-lesson-diff-trigger`
         并入, 使 post-commit 钩子从 2 个减到 1 个)
       advisory — 检索结果供人工判断, 无"必须命中"语义

Exit codes
----------
    Always 0 (post-commit hooks cannot fail a commit). 4 项全部 advisory,
    不构成门禁; 需要拦截的检查放 pre-commit hot-path。

Usage
-----
    - id: gaf-post-commit-batch
      name: GAF post-commit batch (reflection + P4 + claimed-rules + M3)
      entry: python scripts/hooks/gaf_post_commit_batch.py
      language: python
      pass_filenames: false
      always_run: true
      stages: [post-commit]
"""
from __future__ import annotations

import contextlib
import importlib
import io
import json
import sys
import time
from collections.abc import Callable
from pathlib import Path

# (module_path, function_name, args, display_name)
CHECKS: list[tuple[str, str, list[str], str]] = [
    ("hooks.post_commit_reflection_check", "main", [], "N134 reflection"),
    ("select_reflection_checks", "main", ["--diff", "HEAD~1"], "P4 checklist"),
    ("hooks.check_claimed_rules", "main", [], "M2 claimed-rules"),
    (
        "lessons.match_lessons_by_diff",
        "main",
        ["--base", "HEAD~1", "--head", "HEAD"],
        "M3 lesson diff",
    ),
]


def _ensure_scripts_on_path(root: Path) -> None:
    """Add scripts/ and scripts/hooks/ to sys.path."""
    for p in [root / "scripts", root / "scripts" / "hooks"]:
        p_str = str(p)
        if p_str not in sys.path:
            sys.path.insert(0, p_str)


def _load_check(module_path: str, func_name: str) -> Callable:
    """Import the check module and return its main() function."""
    if module_path in sys.modules:
        module = importlib.reload(sys.modules[module_path])
    else:
        module = importlib.import_module(module_path)
    return getattr(module, func_name)


def _run_check_in_process(
    func: Callable,
    args: list[str],
    display: str,
) -> tuple[int, float, str]:
    """Run a check's main() in-process, capturing stdout/stderr.

    Returns (exit_code, elapsed_seconds, output_tail).
    """
    buf_out = io.StringIO()
    buf_err = io.StringIO()
    start = time.monotonic()
    try:
        with contextlib.redirect_stdout(buf_out), contextlib.redirect_stderr(buf_err):
            try:
                code = func(args)
            except TypeError:
                old_argv = sys.argv
                sys.argv = [display] + args
                try:
                    code = func()
                finally:
                    sys.argv = old_argv
    except Exception as e:
        elapsed = time.monotonic() - start
        return 1, elapsed, f"EXCEPTION: {type(e).__name__}: {e}"
    elapsed = time.monotonic() - start
    out_lines = [ln for ln in buf_out.getvalue().splitlines() if ln.strip()][-3:]
    err_lines = [ln for ln in buf_err.getvalue().splitlines() if ln.strip()][-3:]
    tail = "\n".join(out_lines + (["---stderr---"] + err_lines if err_lines else []))
    return code, elapsed, tail


def _append_baseline_from_last_run(root: Path) -> None:
    """把 pre-commit 那趟的耗时记录写进 `docs/reference/performance-baseline.md`。

    记录本身由 `gaf_governance_batch._record_last_run` 落在 `.cache/`（被 git 忽略），
    这里只负责读它再写 tracked 文件。**必须在 commit 之后**：commit 之前写 tracked
    文件，就得自己 `git add` 修索引，否则 MM 状态让 pre-commit 判定"hook 改了文件"
    而拦下这一笔（2026-12-24 前就是这么绕的）。best-effort：读不到/写失败一律静默跳过。
    """
    cache_path = root / ".cache" / "governance-last-run.json"
    if not cache_path.is_file():
        return
    try:
        payload = json.loads(cache_path.read_text(encoding="utf-8"))
        from gaf_governance_batch import _append_performance_baseline

        _append_performance_baseline(
            repo_root=root,
            batch_pass=int(payload["pass"]),
            batch_total=int(payload["total"]),
            elapsed_s=float(payload["elapsed_s"]),
            failures=list(payload.get("failures") or []),
        )
        # 一次性消费：不删的话，下一次 commit 的 post-commit 会把这条旧结果
        # 再写一遍（手动跑一次 governance-batch 也会留下它，等到下一笔 commit
        # 才被回放），基线里就多出一行与那次 commit 无关的记录。
        cache_path.unlink(missing_ok=True)
    except (OSError, ValueError, KeyError, ImportError):
        return


def main() -> int:
    root = Path(__file__).resolve().parents[2]
    _ensure_scripts_on_path(root)

    print(
        f"[post-commit-batch] Running {len(CHECKS)} checks in-process "
        "(v2 import-based, N171 optimized)"
    )
    print()

    total_start = time.monotonic()
    for module_path, func_name, check_args, display in CHECKS:
        try:
            func = _load_check(module_path, func_name)
        except (ImportError, AttributeError) as e:
            print(f"  [SKIP] {display:25} module load failed: {e}")
            continue
        code, elapsed, tail = _run_check_in_process(func, check_args, display)
        # 4 项全部 advisory（post-commit 无法阻断 commit）: 打印状态但永不失败。
        # 需要硬拦的检查在 pre-commit hot-path（gaf_governance_batch）。
        status = "OK" if code == 0 else "WARN"
        print(f"  [{status}] {display:25} {elapsed:5.2f}s  {module_path}")
        if tail and code != 0:
            for ln in tail.splitlines():
                print(f"          | {ln}")

    total_elapsed = time.monotonic() - total_start
    print(
        f"[post-commit-batch] {len(CHECKS)} checks in {total_elapsed:.2f}s "
        "(all advisory, not a gate; always exit 0)"
    )

    # Wave 3 耗时记录：pre-commit 那趟把结果落在 .cache/，这里在 commit 之后
    # 写进 docs/reference/performance-baseline.md。写在这里而不是 commit 之前，
    # 是因为那时索引已冻结 —— 从前在热路径写、再 `git add` 修索引，是个自我循环。
    _append_baseline_from_last_run(root)
    return 0


if __name__ == "__main__":
    sys.exit(main())
