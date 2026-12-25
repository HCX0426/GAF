"""check_evidence_completeness.py — Evidence completeness validator.

Enforces the N126 honest-marking contract: each evidence directory under
``.ai-memory/evidence/active/`` must contain the 3-file triplet
``problem.md`` / ``solution.md`` / ``verification.md``. Incomplete
evidence directories are blocked from commit.

Validation rules:
  - Each evidence dir must contain all 3 files.
  - Missing file → ERROR + exit 1.
  - Empty file (0 bytes) → ERROR + exit 1.
  - File < 50 bytes → WARNING (does not block).
  - Unfilled placeholder (``TODO`` / ``[fill in]`` / ``xxx`` / ``lorem ipsum``)
    → ERROR + exit 1. 2026-12-25 从 check_3step_evidence 并入：两者扫的是同一批
    目录，占位符判据不该再走第二个 hook（3step 已从 CHECKS 摘除）。
  - Allowlist (``.ai-memory/evidence/.incomplete-allowlist``) skips
    specified dirs (legacy transition, one dir name per line).
  - 2026-12-26 并入 check_3step_evidence 的其余判据（该 hook 已删除，本文件是
    证据链唯一闸门）：
      - ``verification.md`` 的 ``## Verification`` 段必须含可执行命令；
        默认 WARNING，加 ``--require-runnable`` 才 ERROR（原 3step ``--strict``）。
      - 历史证据（``evidence/archived/YYYY-MM/`` 与 ``evidence/`` 根下遗留目录）
        也扫占位符，只查这一项——历史目录已冻结，不再要求补缺文件。
      - ``evidence/templates/`` 存在时必须三模板齐全。

Usage:
    python check_evidence_completeness.py             # scan active/
    python check_evidence_completeness.py --path <p>  # scan custom dir
    python check_evidence_completeness.py --no-strict # warn only
    python check_evidence_completeness.py --verbose    # list files per dir
    python check_evidence_completeness.py --allow-incomplete <dir>...
    python check_evidence_completeness.py --require-runnable  # 无命令即失败
    python check_evidence_completeness.py --no-history        # 不扫历史目录

Exit codes:
    0 — All evidence complete (or warnings only with --no-strict)
    1 — One or more evidence directories incomplete
    2 — Configuration error (active/ dir missing)
"""
from __future__ import annotations

# Bootstrap: make scripts/ importable when this file lives in a subdir.
import sys as _sys
from pathlib import Path as _Path

_SCRIPTS_DIR = _Path(__file__).resolve().parents[1]
if str(_SCRIPTS_DIR) not in _sys.path:
    _sys.path.insert(0, str(_SCRIPTS_DIR))

import _encoding_safe  # noqa: E402,F401  (must be first; reconfigures stdout to UTF-8)

import argparse  # noqa: E402
import re  # noqa: E402
import sys  # noqa: E402
from pathlib import Path  # noqa: E402

REPO_ROOT_DEFAULT = Path(__file__).resolve().parents[2]
EVIDENCE_ROOT_DEFAULT = REPO_ROOT_DEFAULT / ".ai-memory" / "evidence"
ACTIVE_DIR_DEFAULT = EVIDENCE_ROOT_DEFAULT / "active"
ALLOWLIST_PATH_DEFAULT = EVIDENCE_ROOT_DEFAULT / ".incomplete-allowlist"
TEMPLATES_DIR_DEFAULT = EVIDENCE_ROOT_DEFAULT / "templates"
ARCHIVED_DIR_DEFAULT = EVIDENCE_ROOT_DEFAULT / "archived"

REQUIRED_FILES = (
    "problem.md",
    "solution.md",
    "verification.md",
)

# Files below this size are flagged as suspiciously short (warning only).
MIN_CONTENT_BYTES = 50

# 占位符：AI 常写进模板后忘记替换（原 check_3step_evidence.PLACEHOLDER_PATTERNS）。
PLACEHOLDER_PATTERNS = (
    re.compile(r"TODO", re.IGNORECASE),
    re.compile(r"\[fill in\]", re.IGNORECASE),
    re.compile(r"\bxxx\b", re.IGNORECASE),
    re.compile(r"lorem ipsum", re.IGNORECASE),
)

# 「可执行命令」：行首出现 $ / 解释器 / 构建工具即算。用于挡住
# 「我验证过了，能用」这种纯叙述（原 check_3step_evidence.RUNNABLE_HINT）。
RUNNABLE_HINT = re.compile(
    r"(?m)^[\s>]*(\$|python|bash|sh|cmd|powershell|ps1|pip|conda|git|npm|"
    r"pytest|ruff|mypy|pre-commit)",
)


def _find_placeholders(text: str) -> list[str]:
    """Return the placeholder phrases present in ``text``."""
    return [p.pattern for p in PLACEHOLDER_PATTERNS if p.search(text)]


def _is_verification_runnable(text: str) -> bool:
    """Return True if the ``## Verification`` section holds a real command.

    Looks for the ``## Verification`` heading, then checks whether any
    runnable line follows before the next ``##`` heading or EOF.
    """
    match = re.search(r"^##\s*Verification.*$", text, re.MULTILINE | re.IGNORECASE)
    if not match:
        return False
    tail = text[match.end():]
    next_heading = re.search(r"^##\s+", tail, re.MULTILINE)
    section = tail if next_heading is None else tail[: next_heading.start()]
    return bool(RUNNABLE_HINT.search(section))


def _load_allowlist(path: Path) -> set[str]:
    """Return allowlist dir names (one per line). Empty set if file missing.

    Lines starting with ``#`` and blank lines are ignored. Whitespace
    around dir names is stripped.
    """
    if not path.is_file():
        return set()
    names: set[str] = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        names.add(stripped)
    return names


def _append_to_allowlist(path: Path, names: list[str]) -> None:
    """Append ``names`` to the allowlist file (idempotent, deduped).

    Creates the file (and parent dir) if missing. Existing entries are
    preserved; only new names are appended.
    """
    existing = _load_allowlist(path)
    new_names = [n for n in names if n and n not in existing]
    if not new_names:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    # Preserve existing content; append a trailing newline if missing.
    prefix = ""
    if path.is_file():
        old = path.read_text(encoding="utf-8")
        if old and not old.endswith("\n"):
            prefix = "\n"
    with path.open("a", encoding="utf-8") as fh:
        for name in new_names:
            fh.write(f"{prefix}{name}\n")
            prefix = ""


def _iter_evidence_dirs(root: Path) -> list[Path]:
    """Return sorted subdirectories of ``root`` (non-recursive).

    Hidden dirs (starting with ``.`` or ``_``) and non-dir entries are
    skipped.
    """
    if not root.is_dir():
        return []
    dirs: list[Path] = []
    for child in sorted(root.iterdir()):
        if not child.is_dir():
            continue
        if child.name.startswith(".") or child.name.startswith("_"):
            continue
        dirs.append(child)
    return dirs


def _check_dir(
    dir_path: Path,
    *,
    verbose: bool,
    require_runnable: bool = False,
) -> dict[str, list[str]]:
    """Validate one evidence directory.

    Returns a dict with keys ``errors`` and ``warnings`` (lists of
    human-readable messages). Empty lists mean the dir is complete.

    ``require_runnable`` promotes the "``## Verification`` has no runnable
    command" warning to an error (原 3step 的 ``--strict`` 语义).
    """
    errors: list[str] = []
    warnings: list[str] = []
    for name in REQUIRED_FILES:
        target = dir_path / name
        if not target.is_file():
            errors.append(f"  ❌ missing: {name}")
            continue
        size = target.stat().st_size
        if size == 0:
            errors.append(f"  ❌ empty (0 bytes): {name}")
            continue
        elif size < MIN_CONTENT_BYTES:
            warnings.append(
                f"  ⚠️  small ({size} bytes < {MIN_CONTENT_BYTES}): {name}"
            )
        text = target.read_text(encoding="utf-8", errors="replace")
        found = _find_placeholders(text)
        if found:
            errors.append(f"  ❌ placeholders still present: {name}: {found}")
        if name == "verification.md" and not _is_verification_runnable(text):
            msg = "  '## Verification' has no runnable command"
            if require_runnable:
                errors.append(f"  ❌ {msg.lstrip()}")
            else:
                warnings.append(f"  ⚠️  {msg.lstrip()}")
        if verbose:
            print(f"    {name}: {size} bytes")
    return {"errors": errors, "warnings": warnings}


def _iter_history_dirs(evidence_root: Path, skip: Path) -> list[Path]:
    """Return frozen evidence dirs outside ``active/``, sorted by name.

    Covers ``evidence/archived/YYYY-MM/<date>-<task>/`` and the legacy
    flat ``evidence/<date>-<task>/`` layout. Hidden / ``_``-prefixed dirs,
    ``templates``, ``active`` and ``archived`` themselves are skipped.
    ``skip`` (the dir already scanned as the active set) is excluded.
    """
    dirs: list[Path] = []
    if not evidence_root.is_dir():
        return dirs

    def _usable(child: Path) -> bool:
        return (
            child.is_dir()
            and not child.name.startswith((".", "_"))
            and child.name not in ("templates", "active", "archived")
            and child != skip
        )

    archived_root = evidence_root / "archived"
    if archived_root.is_dir():
        for month_dir in sorted(archived_root.iterdir()):
            if not month_dir.is_dir():
                continue
            dirs.extend(sorted(c for c in month_dir.iterdir() if _usable(c)))
    dirs.extend(sorted(c for c in evidence_root.iterdir() if _usable(c)))
    return dirs


def _scan_history(dirs: list[Path], allowlist: set[str]) -> list[str]:
    """Return placeholder errors for frozen history dirs (placeholders only).

    History is frozen: only leftover placeholders are reported, missing or
    tiny files are not re-litigated.
    """
    errors: list[str] = []
    for d in dirs:
        if d.name in allowlist:
            continue
        for name in REQUIRED_FILES:
            target = d / name
            if not target.is_file():
                continue
            text = target.read_text(encoding="utf-8", errors="replace")
            found = _find_placeholders(text)
            if found:
                errors.append(f"  ❌ {d.name}/{name}: placeholders still present: {found}")
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="GAF evidence completeness validator (N126)",
    )
    parser.add_argument(
        "--path",
        default=str(ACTIVE_DIR_DEFAULT),
        help=(
            "Evidence directory to scan (default: %(default)s). "
            "Only direct subdirectories are checked."
        ),
    )
    parser.add_argument(
        "--strict",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Exit 1 on incomplete evidence (default: on; use --no-strict to warn only).",
    )
    parser.add_argument(
        "--allow-incomplete",
        nargs="+",
        default=[],
        metavar="DIR_NAME",
        help=(
            "Append dir name(s) to the allowlist file and skip them this run. "
            "Use for legacy incomplete evidence during transition."
        ),
    )
    parser.add_argument(
        "--allowlist",
        default=str(ALLOWLIST_PATH_DEFAULT),
        help="Path to allowlist file (default: %(default)s).",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Print file list and sizes for each scanned directory.",
    )
    parser.add_argument(
        "--require-runnable",
        action="store_true",
        help=(
            "Treat '## Verification has no runnable command' as an error "
            "(default: warning only)."
        ),
    )
    parser.add_argument(
        "--no-history",
        action="store_true",
        help=(
            "Skip the placeholder scan of archived/legacy evidence dirs "
            "(only active/ is checked)."
        ),
    )
    parser.add_argument(
        "--templates",
        default=str(TEMPLATES_DIR_DEFAULT),
        help="Evidence templates dir (default: %(default)s).",
    )
    args = parser.parse_args(argv)

    allowlist_path = Path(args.allowlist).resolve()
    # If user passed --allow-incomplete, persist names before scanning.
    if args.allow_incomplete:
        _append_to_allowlist(allowlist_path, args.allow_incomplete)

    scan_root = Path(args.path).resolve()
    if not scan_root.is_dir():
        print(f"❌ scan path is not a directory: {scan_root}")
        return 2

    allowlist = _load_allowlist(allowlist_path)

    # 0. templates — 只在目录存在时校验（允许把三模板内联进 evidence 的布局）。
    template_errors: list[str] = []
    templates_dir = Path(args.templates).resolve()
    if templates_dir.is_dir():
        for name in REQUIRED_FILES:
            if not (templates_dir / name).is_file():
                template_errors.append(f"  ❌ template missing: {name}")

    dirs = _iter_evidence_dirs(scan_root)
    if not dirs and not template_errors:
        print(f"ℹ️  no evidence subdirectories under {scan_root}")
        print(f"   allowlist: {allowlist_path} ({len(allowlist)} entries)")
        return 0

    complete = 0
    incomplete_dirs: list[str] = []
    skipped_dirs: list[str] = []
    all_warnings: list[str] = []

    print(f" scanning: {scan_root}")
    print(f" allowlist: {allowlist_path} ({len(allowlist)} entries)")
    print(f" scanned {len(dirs)} evidence directory(ies)")
    print("-" * 60)

    for d in dirs:
        if d.name in allowlist:
            skipped_dirs.append(d.name)
            print(f" SKIP  {d.name} (allowlisted)")
            continue
        if args.verbose:
            print(f" DIR   {d.name}")
        result = _check_dir(
            d,
            verbose=args.verbose,
            require_runnable=args.require_runnable,
        )
        if result["errors"]:
            incomplete_dirs.append(d.name)
            print(f" FAIL  {d.name}")
            for msg in result["errors"]:
                print(msg)
            for msg in result["warnings"]:
                print(msg)
                all_warnings.append(f"{d.name}: {msg}")
        elif result["warnings"]:
            complete += 1
            print(f" WARN  {d.name}")
            for msg in result["warnings"]:
                print(msg)
                all_warnings.append(f"{d.name}: {msg}")
        else:
            complete += 1
            print(f" OK    {d.name}")

    # 历史证据：只扫占位符（目录已冻结，不要求补缺文件）。
    history_errors: list[str] = []
    history_dirs: list[Path] = []
    if not args.no_history:
        evidence_root = scan_root.parent if scan_root.name == "active" else scan_root
        history_dirs = _iter_history_dirs(evidence_root, skip=scan_root)
        history_errors = _scan_history(history_dirs, allowlist)
        if history_dirs:
            print("-" * 60)
            print(f" history: {len(history_dirs)} frozen dir(s) scanned for placeholders")
            for msg in history_errors:
                print(msg)

    if template_errors:
        print("-" * 60)
        print(f" templates: {templates_dir}")
        for msg in template_errors:
            print(msg)

    print("-" * 60)
    print(f" scanned: {len(dirs)}  complete: {complete}  "
          f"incomplete: {len(incomplete_dirs)}  skipped: {len(skipped_dirs)}")
    if incomplete_dirs:
        print(" incomplete list:")
        for name in incomplete_dirs:
            print(f"   - {name}")
    if all_warnings:
        print(f" warnings: {len(all_warnings)} (small files, non-blocking)")

    if template_errors or (history_errors and args.strict):
        return 1
    if incomplete_dirs and args.strict:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
