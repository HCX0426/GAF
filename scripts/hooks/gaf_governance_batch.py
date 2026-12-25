"""gaf_governance_batch.py - Run all GAF governance checks in one pre-commit hook.

Why this exists
---------------
pre-commit with ``language: python`` creates a managed virtualenv per hook
and adds ~5-6s venv activation overhead on every invocation, so the previous
per-hook registration paid pure framework overhead on every ``git commit``.

This batch script collapses every governance check into a single
pre-commit hook invocation while preserving per-check status reporting.
Timing measurements and the hot-path/pre-push split are in
``docs/architecture/cross-cutting/pre-commit-stages.md`` §1/§3 (not repeated here).
TD-377 (2026-08-23) 折叠了 7 个原独立的 `language: python` hook；被折叠项
清单与理由见 ``docs/architecture/cross-cutting/pre-commit-stages.md`` §1。

How it works (v2 — import-based, N171 optimization)
----------------------------------------------------
Originally this script used ``subprocess.run`` to launch each check as a
separate Python process, costing ~0.3s per subprocess startup × 10 = 3s
overhead. Under N171 (script performance measurement discipline), this
was flagged as exceeding the < 1s ideal baseline for batch scripts.

v2 switches to in-process imports: each check script's ``main()``
function is invoked directly via ``importlib``. This eliminates 10 × 0.3s
subprocess startup overhead. Expected: 3.08s → ~1.5s.

What it runs
------------
Authoritative ordered list is the ``CHECKS`` tuple below — this docstring
does not repeat it (it used to, and drifted to 20 entries while CHECKS had 24).

Tier split: ``--stage commit`` runs the COMMIT hot-path (HEAVY checks skipped),
``--stage push`` runs only the HEAVY checks. The authoritative grouping is
``HEAVY`` below; ``.pre-commit-config.yaml`` only passes ``--stage``.
Both stages are hard; there is no advisory downgrade tier.

What it does NOT run (must stay separate)
------------------------------------------
    - check_git_status_after_hook.py (N105 MM state guard)
      Must run LAST after all hooks have had a chance to modify the working
      tree. Registered as a separate ``gaf-git-status-check`` hook that
      runs after this batch.

Exit codes
----------
    0 - all checks passed (or warnings only)
    1 - at least one check failed
    2 - configuration error (script not found, etc.)

Usage
-----
    # Registered in .pre-commit-config.yaml as:
    - id: gaf-governance-batch
      name: GAF governance batch (commit hot-path — TD-377 split)
      entry: python scripts/hooks/gaf_governance_batch.py
      language: python
      pass_filenames: false
      always_run: true
      stages: [pre-commit]

    # Manual run for debugging:
    python scripts/hooks/gaf_governance_batch.py --stage commit
    python scripts/hooks/gaf_governance_batch.py --stage push
    python scripts/hooks/gaf_governance_batch.py --root <p> # different repo
"""
from __future__ import annotations

import argparse
import contextlib
import datetime
import fnmatch
import importlib
import io
import json
import sys
import time
from collections.abc import Callable
from pathlib import Path

# (module_path, function_name, args, display_name)
# module_path is relative to scripts/ dir (e.g. "bootstrap.check_session_active")
# Order matters: sync_ai_memory runs early so downstream checks see fresh state.
CHECKS: list[tuple[str, str, list[str], str]] = [
    ("bootstrap.check_session_active", "main", ["--check"], "session active"),
    ("bootstrap.sync_ai_memory", "main", [], "sync_ai_memory"),
    # 2026-12-25 摘除 check_3step_evidence：它的核心判据「当天必须建
    # .ai-memory/evidence/active/<date>-<task>/」已无规则来源（rules/project_rules.md
    # 只剩「大阶段完成必跑 3 步验证」，没有每日证据目录要求），实际效果是每次
    # commit 都要先补一个占位目录才放行。占位符扫描已并入 check_evidence_completeness
    # （同一批 active/ 目录，读一次文件同时判存在性/大小/占位符）。
    # 2026-12-26 该脚本已删除，其余判据（可执行命令/历史占位符/模板齐全）
    # 全部并入 check_evidence_completeness，证据链只剩这一个闸门。
    ("hooks.check_lessons_updated", "main", [], "lessons front-matter"),
    # 2026-12-24 摘除：check_spec_consistency / check_tier_alignment 恒返回 0
    # （前者只对 docs/specs/legacy-trae/ 打印 ⚠️，后者是纯提示），挂在热路径上
    # 只增加噪声与耗时。B2 硬拦仍由 check_big_change_hook 承担。
    # 2026-12-22 迁移：sync_skills 已随 .skills/ 移除（GAF 专属技能分发机制被新框架替代）
    ("lessons.promote_lessons", "main", ["--check-cap"], "active N## cap (v9.2)"),
    ("bootstrap.sync_docs_index", "main", ["--check", "--stale-report-only"], "docs/ index"),
    ("hooks.check_path_consistency", "main", [], "path consistency"),
    ("hooks.check_yn_matrices_index", "main", [], "Y/N matrices index"),
    # 2026-12-25 摘除：governance.sync_spec_index --check 扫的是冻结的
    # docs/specs/legacy-trae/（85 文件，2026-09-01 后未动），恒报 5 组同号
    # 多版本 WARN 且恒 exit 0 —— 挂在热路径上只产噪声不产信号。
    # 新 spec 的冲突仍由 hooks.check_spec_id_collision 对 active/ 拦。
    ("hooks.check_doc_code_sync", "main", [], "doc-code sync"),
    ("hooks.check_doc_path_drift", "main", [], "doc-path-drift"),
    ("hooks.check_section_numbers", "main", [], "section numbers"),
    ("hooks.check_claimed_rules", "check_unclosed_review", [], "M2 review-closure"),
    ("hooks.check_deps_sync", "main", [], "deps-sync"),
    ("bootstrap.scan_scripts_vs_readme", "main", ["--check"], "scripts-readme"),
    # --- TD-377 已折叠 6 hook（auto-archive/spec-id-collision/evidence-completeness/
    #     B2-evidence/spec-context/code-rules），细节见 pre-commit-stages.md §1。
    # 2026-12-25 摘除 bootstrap.auto_archive_specs：main() 四条返回路径全是 return 0
    # （无失败信号），却会在 commit 过程中 shutil.move 把 spec 移进 archived/<YYYY-MM>/
    # —— 热路径上「从不拦、只会改工作树」的组合最差。脚本保留，归档改为手动跑
    # `python scripts/bootstrap/auto_archive_specs.py --plan` 确认后再执行。
    ("hooks.check_spec_id_collision", "main", [], "spec-id collision"),
    ("hooks.check_evidence_completeness", "main", [], "evidence completeness"),
    ("hooks.check_big_change_hook", "main", [], "B2 evidence"),
    ("hooks.check_spec_context", "main", [], "spec-context carrier"),
    ("hooks.check_code_rules", "main", [], "code rules (M1)"),
    ("bootstrap.sync_error_codes_i18n", "main", ["--check"], "error-code i18n"),
]

# 纯 verify 的重型校验挪到 pre-push，commit 热路径不跑；与 CHECKS 同源，
# 避免 .pre-commit-config.yaml 两处重复维护 --skip / --select 字面量。
HEAVY: frozenset[str] = frozenset(
    {
        "hooks.check_deps_sync",
        "bootstrap.sync_docs_index",
        "bootstrap.scan_scripts_vs_readme",
        "lessons.promote_lessons",
        "hooks.check_yn_matrices_index",
        "hooks.check_doc_path_drift",
        "hooks.check_section_numbers",
        "bootstrap.sync_error_codes_i18n",
    }
)


def _ensure_scripts_on_path(root: Path) -> None:
    """Add scripts/ dir to sys.path so check modules can be imported."""
    scripts_dir = root / "scripts"
    scripts_str = str(scripts_dir)
    if scripts_str not in sys.path:
        sys.path.insert(0, scripts_str)


def _check_matches(
    check: tuple[str, str, list[str], str], patterns: list[str]
) -> bool:
    """True if a check's module_path or display matches any fnmatch pattern."""
    module_path, _func, _check_args, display = check
    return any(
        fnmatch.fnmatch(module_path, p) or fnmatch.fnmatch(display, p)
        for p in patterns
    )


def _load_check(module_path: str, func_name: str) -> Callable:
    """Import the check module and return its main() function.

    Uses importlib with full module reload to avoid stale state when
    the batch script is invoked multiple times in the same Python
    session (e.g. during development).
    """
    # Force reimport in case module was loaded before (dev loop)
    if module_path in sys.modules:
        module = importlib.reload(sys.modules[module_path])
    else:
        module = importlib.import_module(module_path)
    return getattr(module, func_name)


def _run_check_in_process(
    func: Callable,
    args: list[str],
    display: str,
) -> tuple[bool, float, str]:
    """Run a check's main() in-process, capturing stdout/stderr.

    Supports both signatures:
        main(argv: list[str] | None = None) -> int   # preferred
        main() -> int                                 # legacy, uses sys.argv

    For legacy signatures, we monkey-patch sys.argv temporarily.
    """
    buf_out = io.StringIO()
    buf_err = io.StringIO()
    start = time.monotonic()
    try:
        with contextlib.redirect_stdout(buf_out), contextlib.redirect_stderr(buf_err):
            # Try the modern signature first (argv parameter)
            try:
                code = func(args)
            except TypeError:
                # Legacy signature: main() reads sys.argv
                old_argv = sys.argv
                sys.argv = [display] + args
                try:
                    code = func()
                finally:
                    sys.argv = old_argv
    except SystemExit as e:
        # A folded hook that still calls sys.exit() (e.g. outside __main__
        # guard) must not terminate the whole batch. Treat exit 0 as pass.
        elapsed = time.monotonic() - start
        code = e.code if isinstance(e.code, int) else 1
        passed = code == 0
        return passed, elapsed, f"SystemExit({code})"
    except Exception as e:
        elapsed = time.monotonic() - start
        return False, elapsed, f"EXCEPTION: {type(e).__name__}: {e}"
    elapsed = time.monotonic() - start
    passed = code == 0
    out_lines = [ln for ln in buf_out.getvalue().splitlines() if ln.strip()][-5:]
    err_lines = [ln for ln in buf_err.getvalue().splitlines() if ln.strip()][-3:]
    tail = "\n".join(out_lines + (["---stderr---"] + err_lines if err_lines else []))
    return passed, elapsed, tail


#: 本趟结果落在 `.cache/`（.gitignore 已忽略），供人工排查热路径耗时。
#: 2026-12-24 起不再写回 tracked 的性能基线表：写 tracked 文件就得自己
#: `git add` 修索引，否则 MM 状态让 pre-commit 判定「hook 改了文件」而拦下这一笔
#: —— 那是个自我实现的循环。基线只保留在 git 历史与 `.cache/` 里。
_LAST_RUN_CACHE = Path(".cache/governance-last-run.json")


def _record_last_run(
    repo_root: Path,
    batch_pass: int,
    batch_total: int,
    elapsed_s: float,
    failures: list[str],
) -> None:
    """把本趟 pass/total/耗时/失败清单落进 `.cache/`（best-effort，从不抛）。

    只在 pre-commit 热路径（既无 `--select` 也无 `--skip`）记：pre-push 那一趟
    是 commit 之后的另一次运行，把它的数记进去会让基线出现重复行。
    """
    payload = json.dumps(
        {
            "pass": batch_pass,
            "total": batch_total,
            "elapsed_s": round(elapsed_s, 3),
            "failures": failures,
        },
        ensure_ascii=False,
    )
    try:
        cache_path = repo_root / _LAST_RUN_CACHE
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(payload, encoding="utf-8")
    except OSError:
        pass


def main() -> int:
    parser = argparse.ArgumentParser(description="GAF governance batch checker (all CHECKS in one hook)")
    parser.add_argument("--root", default=".", help="repo root (default: cwd)")
    parser.add_argument(
        "--stage",
        choices=("commit", "push"),
        default="commit",
        help="commit: hot-path (skip HEAVY); push: HEAVY only",
    )
    args = parser.parse_args()

    root = Path(args.root).resolve()
    if not (root / ".git").exists() and not (root / ".pre-commit-config.yaml").exists():
        print(f"[governance-batch] ERROR: {root} is not a git repo root", file=sys.stderr)
        return 2

    _ensure_scripts_on_path(root)

    checks = [
        check
        for check in CHECKS
        if (check[0] in HEAVY) == (args.stage == "push")
    ]
    unknown_heavy = HEAVY - {check[0] for check in CHECKS}
    if unknown_heavy:
        print(f"[governance-batch] ERROR: HEAVY has unknown modules: {sorted(unknown_heavy)}", file=sys.stderr)
        return 2

    print(f"[governance-batch] Running {len(checks)} checks in-process (v2 import-based, N171 optimized)")
    print(f"[governance-batch] repo: {root}")
    print()

    failures: list[str] = []
    total_start = time.monotonic()
    for module_path, func_name, check_args, display in checks:
        check = (module_path, func_name, check_args, display)
        try:
            func = _load_check(module_path, func_name)
        except (ImportError, AttributeError) as e:
            print(f"  [SKIP] {display:30} module load failed: {e}")
            failures.append(f"{display} (module load failed)")
            continue
        passed, elapsed, tail = _run_check_in_process(func, check_args, display)
        if passed:
            status = "PASS"
        else:
            status = "FAIL"
            failures.append(display)
        print(f"  [{status}] {display:30} {elapsed:5.2f}s  {module_path}")
        if not passed and tail:
            for ln in tail.splitlines():
                print(f"          | {ln}")

    total_elapsed = time.monotonic() - total_start
    print()
    print(
        f"[governance-batch] {len(checks) - len(failures)}/{len(checks)} passed "
        f"in {total_elapsed:.2f}s"
    )

    # 只把本趟结果落进被忽略的 `.cache/`；不写任何 tracked 文件
    # （写 tracked 就得自己 `git add` 修索引，那是个自我实现的循环）。
    # pre-push 那一趟是同一批检查的另一次运行，跳过以免覆盖热路径读数。
    if args.stage == "commit":
        _record_last_run(root, len(checks) - len(failures), len(checks), total_elapsed, failures)

    if failures:
        print(f"[governance-batch] FAILED: {', '.join(failures)}", file=sys.stderr)
        return 1

    print("[governance-batch] All checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
