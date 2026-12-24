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

Tier split (TD-377 option B, 2026-08-23): COMMIT hot-path runs every CHECKS
entry except the heavy pure-verify modules passed via ``--skip``; PRE-PUSH
cold-path re-runs those via ``--select``. Counts and the id list are derived
from ``CHECKS`` and the hook ``args`` — see pre-commit-stages.md §3.
Tree-modifying regen (sync_ai_memory, auto_archive_specs) stays on COMMIT.

No advisory tier (2026-12-24): every check on the commit hot-path is hard —
a failure blocks the commit. The ``--warn`` downgrade tier and its argparse
option were removed (3 checks promoted to hard, 3 pure-doc checks moved to
pre-push).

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
    python scripts/hooks/gaf_governance_batch.py
    python scripts/hooks/gaf_governance_batch.py --no-fail   # warn only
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
    ("hooks.check_3step_evidence", "main", [], "3-step evidence"),
    ("hooks.check_lessons_updated", "main", [], "lessons front-matter"),
    # 2026-12-24 摘除：check_spec_consistency / check_tier_alignment 恒返回 0
    # （前者只对 docs/specs/legacy-trae/ 打印 ⚠️，后者是纯提示），挂在热路径上
    # 只增加噪声与耗时。B2 硬拦仍由 check_big_change_hook 承担。
    # 2026-12-22 迁移：sync_skills 已随 .skills/ 移除（GAF 专属技能分发机制被新框架替代）
    ("lessons.promote_lessons", "main", ["--check-cap"], "active N## cap (v9.2)"),
    ("bootstrap.sync_docs_index", "main", ["--check", "--stale-report-only"], "docs/ index"),
    ("hooks.check_path_consistency", "main", [], "path consistency"),
    ("hooks.check_yn_matrices_index", "main", [], "Y/N matrices index"),
    ("governance.sync_spec_index", "main", ["--check"], "spec index drift"),
    ("hooks.check_doc_code_sync", "main", [], "doc-code sync"),
    ("hooks.check_doc_path_drift", "main", [], "doc-path-drift"),
    ("hooks.check_section_numbers", "main", [], "section numbers"),
    ("hooks.check_claimed_rules", "check_unclosed_review", [], "M2 review-closure"),
    ("hooks.check_deps_sync", "main", [], "deps-sync"),
    ("bootstrap.scan_scripts_vs_readme", "main", ["--check"], "scripts-readme"),
    # --- TD-377 已折叠 6 hook（auto-archive/spec-id-collision/evidence-completeness/
    #     B2-evidence/spec-context/code-rules），细节见 pre-commit-stages.md §1。
    ("bootstrap.auto_archive_specs", "main", [], "auto-archive specs"),
    ("hooks.check_spec_id_collision", "main", [], "spec-id collision"),
    ("hooks.check_evidence_completeness", "main", [], "evidence completeness"),
    ("hooks.check_big_change_hook", "main", [], "B2 evidence"),
    ("hooks.check_spec_context", "main", [], "spec-context carrier"),
    ("hooks.check_code_rules", "main", [], "code rules (M1)"),
]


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


# Retention cap for the auto-appended timing table. Older rows are dropped from
# the working file; git history keeps them.
_BASELINE_MAX_ROWS = 200


#: 本趟结果落在 `.cache/`（.gitignore 已忽略），由 post-commit batch 读走再写基线。
#: 用文件而不是 stdout：post-commit 是另一个进程，两个 hook 之间没有共享变量。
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


def _baseline_row_is_new(
    rows: list[str], batch_pass: int, batch_total: int, notes: str
) -> bool:
    """True when this run adds information over the last recorded run.

    A repeated "all pass" with the same pass/total count is noise; a change in
    outcome (new failure set, different counts) is always worth a row.
    """
    if not rows:
        return True
    if not notes.startswith("all pass"):
        return True
    last = rows[-1]
    cells = [c.strip() for c in last.strip().strip("|").split("|")]
    if len(cells) < 5:
        return True
    last_pass, last_total, last_notes = cells[1], cells[2], cells[4]
    if last_notes != "all pass":
        return True
    return not (last_pass == str(batch_pass) and last_total == str(batch_total))


def _append_performance_baseline(
    repo_root: Path,
    batch_pass: int,
    batch_total: int,
    elapsed_s: float,
    failures: list[str],
) -> None:
    """Append a row to docs/reference/performance-baseline.md (Wave 3 — N171/N173).

    spec-2026-07-26-ai-governance-execution-rate-fix Wave 3: governance-batch
    完成时自动 append (timestamp + pass/total + elapsed + notes). 失败时也
    append (notes 字段标 "FAILED: <failures>").

    Idempotent: if the file does not exist, no-op (sync_docs_index will create
    it on next run; for first-time setup, see docs/reference/performance-baseline.md
    template in spec §5 Wave 3).
    """
    baseline_path = repo_root / "docs" / "reference" / "performance-baseline.md"
    if not baseline_path.is_file():
        # File missing — skip auto-append (avoid creating partial file)
        return

    timestamp = datetime.datetime.now(datetime.UTC).astimezone().isoformat(timespec="seconds")
    notes = f"FAILED: {', '.join(failures)}" if failures else "all pass"
    # Escape pipes in notes to avoid breaking the markdown table
    notes_escaped = notes.replace("|", "\\|")

    new_row = f"| {timestamp} | {batch_pass} | {batch_total} | {elapsed_s:.2f} | {notes_escaped} |\n"

    # Find the "## governance-batch 耗时记录" section and append after the last table row.
    # Strategy: read file, find the section header, find the table header + separator,
    # then insert the new row after the last data row (before the next blank line or section).
    try:
        content = baseline_path.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError):
        return

    section_marker = "## governance-batch 耗时记录"
    section_idx = content.find(section_marker)
    if section_idx == -1:
        # Section missing — skip (don't silently create partial structure)
        return

    # Find the table header line (| timestamp | batch_pass | ...)
    table_header_marker = "| timestamp | batch_pass |"
    header_idx = content.find(table_header_marker, section_idx)
    if header_idx == -1:
        return

    # Find the separator line (|---|---|...) after the header
    sep_idx = content.find("|---", header_idx)
    if sep_idx == -1:
        return

    # Find the end of the separator line
    sep_end_idx = content.find("\n", sep_idx)
    if sep_end_idx == -1:
        return

    # Find the next blank line or section header after the separator — that's the
    # boundary of the table.
    table_start = sep_end_idx + 1
    rest = content[table_start:]
    rows: list[str] = []
    consumed = 0
    for ln in rest.splitlines(keepends=True):
        stripped = ln.strip()
        if not stripped or stripped.startswith("#"):
            # Blank line or next section header — table ends here
            break
        if not ln.lstrip().startswith("|"):
            break
        rows.append(ln)
        consumed += len(ln)

    # Noise filter: a successful run with an identical pass/total signature as the
    # last recorded success adds no trend information, but it does leave the
    # working tree modified after every commit (the baseline file is tracked, so
    # each commit produced a stray "M docs/reference/performance-baseline.md").
    # Only append when the outcome differs from the last row; failed runs always
    # append so regressions stay visible.
    if not _baseline_row_is_new(rows, batch_pass, batch_total, notes_escaped):
        return

    # Retention: keep the most recent _BASELINE_MAX_ROWS rows. The table used to
    # grow without bound (1100+ rows, 71 KB) and this file became the largest
    # document in docs/. Dropped rows stay in git history.
    rows.append(new_row)
    if len(rows) > _BASELINE_MAX_ROWS:
        rows = rows[-_BASELINE_MAX_ROWS:]

    new_content = content[:table_start] + "".join(rows) + content[table_start + consumed:]
    try:
        baseline_path.write_text(new_content, encoding="utf-8")
    except OSError:
        pass
    # 2026-12-24 起本函数由 post-commit batch 调用（见 gaf_post_commit_batch.py），
    # 不再在 pre-commit 热路径写盘 —— 从前这里写完还要 `git add` 一次把索引改回
    # 原样，那是"hook 改了 tracked 文件、再自己修索引"的循环；commit 之后写就
    # 没有这个问题，索引早已冻结。


def main() -> int:
    parser = argparse.ArgumentParser(description="GAF governance batch checker (all CHECKS in one hook)")
    parser.add_argument("--root", default=".", help="repo root (default: cwd)")
    parser.add_argument("--no-fail", action="store_true", help="warn only, always exit 0")
    parser.add_argument(
        "--skip",
        nargs="*",
        default=[],
        help="fnmatch patterns (module_path or display) of checks to SKIP",
    )
    parser.add_argument(
        "--select",
        nargs="*",
        default=[],
        help="if given, run ONLY checks whose module_path/display matches any pattern",
    )
    args = parser.parse_args()

    root = Path(args.root).resolve()
    if not (root / ".git").exists() and not (root / ".pre-commit-config.yaml").exists():
        print(f"[governance-batch] ERROR: {root} is not a git repo root", file=sys.stderr)
        return 2

    _ensure_scripts_on_path(root)

    # Apply --select / --skip filters (TD-377 option B: split hot/cold paths)
    checks = CHECKS
    if args.select:
        checks = [c for c in checks if _check_matches(c, args.select)]
    if args.skip:
        checks = [c for c in checks if not _check_matches(c, args.skip)]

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

    # Wave 3 的耗时记录已挪到 post-commit batch（见 gaf_post_commit_batch.py）：
    # 在 commit 之前写 tracked 文件，就得自己 `git add` 修索引，否则 MM 状态让
    # pre-commit 判定「hook 改了文件」而拦下这一笔 —— 那是个自我实现的循环。
    # 这里只把本趟结果落进被忽略的 `.cache/`，post-commit 读它再写基线文件。
    # pre-push 那一趟是 commit 之后的另一次运行，记它的数会让基线出重复行。
    if not args.select and not args.skip:
        _record_last_run(root, len(checks) - len(failures), len(checks), total_elapsed, failures)

    if failures:
        print(f"[governance-batch] FAILED: {', '.join(failures)}", file=sys.stderr)
        return 0 if args.no_fail else 1

    print("[governance-batch] All checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
