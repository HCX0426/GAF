"""check_path_consistency.py - N107 路径一致性检查器 (v8.4 M1.A 后续 [B] 类)

Scans the GAF repository for code that uses inline path construction
(``Path(\"foo\") / \"bar.json\"``) instead of the module-level constants
that act as a single source of truth (N106 fix / SYNC_STATE pattern).

This is the enforcement companion to the N106 lesson (sync_ai_memory.py
path drift) and the SYNC_STATE constant convention (module-level path
constants instead of inline construction).

Severity levels
---------------
* **error** - The path appears in ``.gitignore`` AND is referenced
  multiple times. Drift in such a path is invisible to ``git status``
  and high-risk. The hook will exit 1 and block the commit.
* **warning** - The path is constructed inline (single reference)
  but the literal string matches a known canonical name (e.g.
  ``sync-state.json``). The hook will emit a non-fatal warning.

The known-path catalogue mirrors the SYNC_STATE constants in
``scripts/bootstrap/sync_ai_memory.py``. Adding a new canonical file requires
updating KNOWN_CANONICAL_PATHS below.

Usage
-----
    python scripts/hooks/check_path_consistency.py                # scan default repo
    python scripts/hooks/check_path_consistency.py --root <repo>  # explicit root
    python scripts/hooks/check_path_consistency.py --no-fail      # warn-only mode
    python scripts/hooks/check_path_consistency.py --fix         # auto-fix (Phase 2)

Exit codes
----------
    0 - no error-level violations (warnings may be present)
    1 - error-level violations found
    2 - configuration / argument error
"""
# ruff: noqa: I001  # _encoding_safe must stay first; do not reorder imports
from __future__ import annotations

# Bootstrap: make scripts/ importable when this file lives in a subdir.
import sys as _sys
from pathlib import Path as _Path
_SCRIPTS_DIR = _Path(__file__).resolve().parents[1]
if str(_SCRIPTS_DIR) not in _sys.path:
    _sys.path.insert(0, str(_SCRIPTS_DIR))

import _encoding_safe  # noqa: E402,F401  (must be first; reconfigures stdout to UTF-8)

import argparse  # noqa: E402
import json  # noqa: E402
import re  # noqa: E402
import sys  # noqa: E402
from collections import defaultdict  # noqa: E402
from pathlib import Path  # noqa: E402

REPO_ROOT_DEFAULT = Path(__file__).resolve().parents[2]
SCRIPTS_DIR = REPO_ROOT_DEFAULT / "scripts"
GITIGNORE_PATH = REPO_ROOT_DEFAULT / ".gitignore"


# ---------------------------------------------------------------------------
# TD-348: mtime-based manifest cache (复用 sync_ai_memory.py / check_doc_path_drift.py 模式)
# ---------------------------------------------------------------------------

CACHE_FILE_NAME = ".path-consistency-cache.json"


def _cache_path(root: Path) -> Path:
    """Return path to .ai-memory/.path-consistency-cache.json."""
    return root / ".ai-memory" / CACHE_FILE_NAME


def _file_signature(path: Path) -> str:
    """Return "<mtime_ns>:<size>" — a signature that survives coarse clocks.

    mtime alone misses real edits: two writes in the same clock tick share
    ``st_mtime_ns`` on Windows (measured delta 0 ns). Same helper exists in
    check_doc_path_drift.py and ai_memory_sync/mtime_cache.py — change all
    three together, they must agree on cache-key semantics.
    """
    st = path.stat()
    return f"{st.st_mtime_ns}:{st.st_size}"


def _build_mtime_manifest(repo_root: Path) -> dict[str, str]:
    """Build {relative_path: signature} for all scanned files.

    Walks the repo with the same SKIP_DIRS / SCAN_EXTENSIONS filter as the
    main scan, plus .gitignore (severity depends on gitignore patterns).
    If this manifest is unchanged since the last successful scan, the
    error_count / warning_count result is guaranteed identical.

    TD-348 fix: use ``repo_root/.gitignore`` (not module-level GITIGNORE_PATH)
    so cache invalidation actually fires when the target repo's .gitignore
    changes. The module-level constant was a pre-existing bug that made the
    cache silently miss invalidation on non-default repos.

    Implementation note: uses an explicit ``os.scandir`` stack instead of
    ``os.walk`` + ``Path.relative_to``. Same filter, same result dict — but
    ``DirEntry.stat()`` reuses the stat data the directory scan already
    returned (no extra syscall per file) and the relative path is a string
    slice rather than a ``Path`` construction. Measured on the GAF repo
    (1569 files): 0.399s → ~0.09s per call, and this function runs on every
    commit via both cache validation and the miss path.
    """
    import os

    manifest: dict[str, str] = {}
    # Include .gitignore in manifest (severity depends on patterns).
    # TD-348: use repo_root/.gitignore, not module-level GITIGNORE_PATH.
    gitignore = repo_root / ".gitignore"
    if gitignore.is_file():
        try:
            manifest[".gitignore"] = _file_signature(gitignore)
        except OSError:
            pass
    # Include this checker script itself: logical changes (SKIP_DIRS,
    # regexes, exemption rules) must invalidate the cache, otherwise a
    # stale cached count persists after the rule set shrinks — e.g. a
    # cache built at 186 warnings kept reporting 186 after the warnings
    # were eliminated, because none of the scanned files had changed.
    self_path = Path(__file__).resolve()
    try:
        self_rel = str(self_path.relative_to(repo_root)).replace("\\", "/")
        manifest[self_rel] = _file_signature(self_path)
    except (OSError, ValueError):
        pass
    # performance-baseline.md is a frozen timestamp log (governance-batch no longer
    # appends to it); its content doesn't affect hook results, so scanning it only
    # costs time.
    AUTO_WRITTEN_PATHS = frozenset({
        "docs/reference/performance-baseline.md",  # frozen historical log, not a rule input
    })
    root_str = str(repo_root)
    # +1 drops the separator that follows the root, so the slice is the
    # relative path. Windows paths use "\\", normalised below.
    root_prefix_len = len(root_str) + 1
    stack = [root_str]
    while stack:
        dirpath = stack.pop()
        try:
            entries = os.scandir(dirpath)
        except OSError:
            continue
        with entries:
            for entry in entries:
                try:
                    if entry.is_dir(follow_symlinks=False):
                        # Prune SKIP_DIRS (same as walk_repo).
                        if entry.name not in SKIP_DIRS:
                            stack.append(entry.path)
                        continue
                    if not entry.name.endswith(SCAN_EXTENSIONS):
                        continue
                    rel = entry.path[root_prefix_len:].replace("\\", "/")
                    if rel in AUTO_WRITTEN_PATHS:
                        continue
                    st = entry.stat()
                    manifest[rel] = f"{st.st_mtime_ns}:{st.st_size}"
                except OSError:
                    continue
    return manifest


def _load_cache(repo_root: Path) -> dict | None:
    """Load cache JSON. Returns None if missing or corrupt."""
    path = _cache_path(repo_root)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return None
        return data
    except (json.JSONDecodeError, OSError):
        return None


def _write_cache(
    repo_root: Path,
    manifest: dict[str, int],
    last_exit_code: int,
    last_error_count: int,
    last_warning_count: int,
    per_file_hits: dict[str, list[tuple[int, str, str]]] | None = None,
) -> None:
    """Write cache JSON with per-file hits (TD-390 incremental).

    ``per_file_hits`` maps rel_path → its list of (line, literal, category).
    On a later cache miss caused by a small change, the caller can re-scan
    only the changed files and reuse these results for everything else,
    instead of re-scanning the whole repo.
    """
    path = _cache_path(repo_root)
    cache = {
        "manifest": manifest,
        "last_exit_code": last_exit_code,
        "last_error_count": last_error_count,
        "last_warning_count": last_warning_count,
        "per_file_hits": dict(per_file_hits) if per_file_hits is not None else {},
        "version": 2,
    }
    try:
        path.write_text(
            json.dumps(cache, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except OSError:
        # Non-fatal: cache write failure should not break the hook.
        pass


def _check_cache_valid(repo_root: Path) -> tuple[bool, int, int, int]:
    """Check if cache is valid (all mtimes match last successful scan).

    Returns (cache_hit, cached_exit_code, cached_error_count,
    cached_warning_count). Cache hit means safe to skip full scan.
    """
    cache = _load_cache(repo_root)
    if cache is None:
        return False, 0, 0, 0
    cached_manifest = cache.get("manifest")
    if not isinstance(cached_manifest, dict):
        return False, 0, 0, 0
    cached_exit_code = cache.get("last_exit_code", 0)
    cached_error_count = cache.get("last_error_count", 0)
    cached_warning_count = cache.get("last_warning_count", 0)
    if not isinstance(cached_exit_code, int):
        return False, 0, 0, 0
    if not isinstance(cached_error_count, int):
        return False, 0, 0, 0
    if not isinstance(cached_warning_count, int):
        return False, 0, 0, 0
    current_manifest = _build_mtime_manifest(repo_root)
    if cached_manifest != current_manifest:
        return False, 0, 0, 0
    return True, cached_exit_code, cached_error_count, cached_warning_count

# File extensions we scan for inline path literals
# spec-13 Phase 3 [A]-R4-4: include `.md` to catch script path drift in docs.
# 2026-12-23: include `.yml`/`.yaml` — `.pre-commit-config.yaml` 的 `entry:` 和
# `.github/workflows/*.yml` 的 `run:` 是**真正驱动执行**的脚本引用，却是本检查
# 唯一的盲区（此前只被 check_doc_path_drift 的禁止路径正则覆盖，不校验
# KNOWN_SCRIPTS 子目录）。补扫实测：`--root .` 下新增 0 个 error（现有
# `.pre-commit-config.yaml` / `ci.yml` 的 scripts/ 引用子目录全部正确）。
#
# `.ps1` / `.sh` 刻意**不**纳入：补扫实测新增 10 个 error，全部是
# `gaf_init.ps1` / `setup-dev-env.ps1` 里的 conda / venv
# **安装位置探测候选**（`D:\code\environment\conda\Miniconda3` 等）。这些绝对
# 路径是「逐个 Test-Path 试」的候选表，不是「指向本仓某文件的字面量」，正是
# KNOWN_EXTERNAL_PATH_RE 记录的那类合法例外；为它们再放宽正则会把真正该报的
# 本机绝对路径一起放掉。取舍已记录，勿凭「后缀不全」再加回来。
SCAN_EXTENSIONS = (".py", ".ts", ".tsx", ".js", ".jsx", ".md", ".yml", ".yaml")

# Directories we never scan (3rd-party, build artefacts, generated docs)
SKIP_DIRS = frozenset(
    {
        "node_modules",
        "dist",
        "build",
        ".git",
        "__pycache__",
        "venv",
        ".venv",
        "runtime",  # 便携 Python 运行时(scripts/build-runtime.ps1 现场铺): 第三方 site-packages, 不是本仓代码
        "migrations",
        "evidence",  # evidence files are docs, not code paths
        "_templates",
        "archive",  # archived one-off helpers are not subject to active checks
        ".trash",  # spec-13 Phase 4: temp scripts, not subject to active checks
        ".ai-memory",  # AI memory store (lessons/specs/meta) is prose, not project code; absolute paths there are legitimate examples, not constant-able literals
        "dev-skills",  # 通用层子模块: 其文档由 dev-skills 自己的 check-path-consistency 负责,
        # 项目侧扫描它只会制造与本仓改动无关的假红, 且本仓无法修复(修了会被指针覆盖)
    }
)

# Canonical filenames that should be referenced via module-level
# constants. The full path "GAF/.ai-memory/<name>" matches spec.md §5.
# Each entry carries a severity hint: "error" if it appears in
# .gitignore (drift invisible), "warning" otherwise.
KNOWN_CANONICAL_PATHS: dict[str, str] = {
    "sync-state.json": "error",  # .gitignore line 133
    "sync-state.yaml": "warning",
    "lessons.json": "warning",
    "docs-index.md": "warning",
}

# spec-13 Phase 3 [A]-R4-4: Known script canonical paths.
# Maps script basename → required subdirectory under `scripts/`.
# Used by the new SCRIPT_REF_RE check to detect drift like
# `python scripts/sync_ai_memory.py` (should be `scripts/bootstrap/sync_ai_memory.py`).  # path-check-ignore
KNOWN_SCRIPTS: dict[str, str] = {
    # scripts/bootstrap/
    "sync_ai_memory.py": "scripts/bootstrap/",
    "sync_docs_index.py": "scripts/bootstrap/",
    "sync_session_context.py": "scripts/bootstrap/",
    "check_session_active.py": "scripts/bootstrap/",
    "check_env.py": "scripts/bootstrap/",
    # scripts/lessons/
    "promote_lessons.py": "scripts/lessons/",
    "extract_lessons.py": "scripts/lessons/",
    "append_lesson_block.py": "scripts/lessons/",
    "weekly_summary.py": "scripts/lessons/",
    "generate_architecture_mistakes_summary.py": "scripts/lessons/",
    # scripts/hooks/
    "check_lessons_updated.py": "scripts/hooks/",
    "check_git_status_after_hook.py": "scripts/hooks/",
    "check_yn_matrices_index.py": "scripts/hooks/",
    "check_path_consistency.py": "scripts/hooks/",
    # scripts/ (root)
    "check_big_change.py": "scripts/",
    "gaf_init.sh": "scripts/",
    "gaf-commit.sh": "scripts/",
}

# Regex to match inline path construction patterns.
# Examples that match:
#   Path("foo") / "bar.json"
#   pathlib.Path(root) / "sync-state.json"
#   Path(__file__).parent / "x.json"
# The pattern captures the trailing string literal after the last `/`.
INLINE_PATH_RE = re.compile(
    r"""(?:Path|pathlib\.Path)\s*\([^)]*\)\s*/\s*['"]([^'"]+)['"]"""
)

# A looser pattern for plain string concatenation that is not Path-anchored.
#   "foo" / "bar.json"
# We intentionally keep this conservative (only catches the "literal / literal"
# shape) to avoid false positives on dict keys.
STRING_SLASH_RE = re.compile(r"""['\"]([a-zA-Z0-9_\-./]+\.(?:json|ya?ml|md))['\"]\s*/\s*['\"]""")

# Absolute Windows path literals inside string quotes.
# Catches both raw strings (r"C:\...") and escaped strings ("C:\\...").
# Examples: Path(r"d:\foo\bar.md") or r"C:/Users/x.json"
ABS_PATH_RE = re.compile(r"""(?i)(?:r|R)?['\"]([a-zA-Z]:\\+[^'\"\n]+)['\"]""")

# Absolute paths that point at external tools / OS install locations
# (Android emulators, ADB, Program Files / System32, user game dirs) are
# legitimate discovery targets and MUST stay absolute. Exempting them from
# the "prefer repo-relative constant" rule avoids N106 false positives on
# emulator/ADB discovery code (e.g. emulator_discovery.py enumerating
# LDPlayer/MuMu/BlueStacks/Nox/Memu install paths).
KNOWN_EXTERNAL_PATH_RE = re.compile(
    r"(?i)"
    r"ldplayer|bluestacks|nox|memu|mumu"
    r"|adb\.exe|hd-adb\.exe"
    r"|\.vbox"
    r"|program files|system32|leidian"
    r"|\\\\game\\\\"
)

# spec-13 Phase 3 [A]-R4-4: Script reference patterns in docs/code.
# Catches `python scripts/X.py`, `python GAF/scripts/X.py`, `bash scripts/X.sh`,
# and bare `scripts/X.py` forms inside backticks or quotes.
# Captures the full path (e.g. "scripts/bootstrap/sync_ai_memory.py") so we can verify
# the subdirectory matches KNOWN_SCRIPTS.
SCRIPT_REF_RE = re.compile(
    r"""(?x)
    (?:`|'|"|)
    (?:python\s+|bash\s+|conda\s+run\s+-n\s+\w+\s+python\s+)?  # optional launcher
    (?:GAF/)?                                                    # optional repo prefix
    (scripts/[^\s`'"]+\.py|scripts/[^\s`'"]+\.sh)               # capture script path
    (?:`|'|"|)
    """
)

# Section-name pointers: a markdown path followed by a 「...」 section name, e.g.
#   `dev-skills/docs/code-standards.md`「Git 提交操作纪律」
# Accepted shapes (the section name is the only pointer form we can verify):
#   A. backticked path + 「section」   -- the canonical form used across this repo
#   B. bare path + 「section」       -- same pointer with the backticks dropped
# The 「 must come *immediately* after the path (backtick optional in between);
# a space before it means the bracket is ordinary prose, not a pointer, and is skipped.
# Limitations, both deliberate and both measured (2026-12-23):
#   * Only 「」 is accepted, not ASCII quotes. ``a.md "x"`` is indistinguishable
#     from a quote attribution, so accepting it would buy false errors, not signal.
#   * A pointer can only name an **ATX heading**. A section that exists only as a
#     bold list item is not found: ``dev-skills/AGENTS.md`` has no heading for
#     "任务执行靠平台原生能力" -- it is 「1. 原则」 下的第 5 条粗体列表项。这是
#     markdown 结构本身给不了的可验证性，不是判据缺陷：指到粗体条目时请改写成
#     指章节标题（或直接写 「AGENTS.md」 §1 第 5 条，那种形式不走本判据）。
#     把判据放宽到粗体条目会让「章节名」失去唯一定位，宁可在这里明说不支持。
SECTION_REF_RE = re.compile(
    r"""(?x)
    (?P<path> (?:[A-Za-z0-9_.\-]+/)*[A-Za-z0-9_.\-]+\.md )   # md path, repo- or file-relative
    `?                                                          # closing backtick of shape A
    「(?P<section>[^」\n]{1,60})」                # 「section name」
    """
)

# ATX heading lines inside a markdown target (``#``..``######`` + text).
# ``_markdown_headings`` skips fenced code blocks, so a ``#`` comment inside a
# ```python fence is not mistaken for a heading.
ATX_HEADING_RE = re.compile(r"^\s{0,3}(#{1,6})\s+(.+?)\s*#*\s*$")
FENCE_RE = re.compile(r"^\s{0,3}(`{3,}|~{3,})")

# Message delimiters for section pointers.
LB_QUOTE = "「"
RB_QUOTE = "」"


def load_gitignore(repo_root: Path) -> list[str]:
    """Return the list of patterns declared in .gitignore (best-effort).

    TD-348 fix: use ``repo_root/.gitignore`` (not module-level GITIGNORE_PATH)
    so the patterns actually reflect the target repo. The module-level
    constant was a pre-existing bug that always loaded D:\\code\\GAF\\.gitignore
    regardless of --root.
    """
    gitignore = repo_root / ".gitignore"
    if not gitignore.exists():
        return []
    patterns: list[str] = []
    for raw in gitignore.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        # Strip trailing slash for filename matching
        patterns.append(line.rstrip("/"))
    return patterns


def is_gitignored(basename: str, patterns: list[str]) -> bool:
    """Return True if the basename matches any gitignore pattern."""
    for pat in patterns:
        if pat == basename:
            return True
        # Wildcard patterns: *.json, sync-state.*, etc.
        if "*" in pat:
            # Convert shell-style wildcard to a simple regex
            regex = "^" + re.escape(pat).replace(r"\*", ".*") + "$"
            if re.match(regex, basename):
                return True
    return False


def is_canonical_basename(basename: str) -> bool:
    """True if basename (e.g. sync-state.json) is a known canonical path."""
    return basename in KNOWN_CANONICAL_PATHS


def _line_has_triple_quote(line: str, quote: str) -> bool:
    """Return True if the line contains an odd number of `quote` triples."""
    return line.count(quote) % 2 == 1


def scan_file(path: Path) -> list[tuple[int, str, str]]:
    """Return [(line_no, literal_string, category), ...] for path hits.

    Categories:
        - "inline": Path(...) / "literal" or "literal" / "literal"
        - "abs":    absolute path literal such as r"C:\\foo\\bar.md"
        - "script_ref": scripts/X.py reference (spec-13 Phase 3 — verify subdir)
        - "section_ref": md path + 「section name」 pointer (verify the heading exists)

    N171 performance optimization (2026-07-18):
    Pre-filters file content with cheap ``str.find()`` checks before
    running any regex. Most files (docs, configs) contain none of the
    trigger tokens, so we skip all 4 regex.finditer calls per line.
    Measured: 1.28s → ~0.3s on 1263-file repo (4x speedup).
    """
    hits: list[tuple[int, str, str]] = []
    try:
        text = path.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError):
        return hits

    # N171 optimization: pre-filter with cheap substring checks.
    # If none of the trigger tokens appear in the file, skip all regex.
    # This avoids 1.1M+ finditer calls on files that have no path literals.
    # Use lowercase for case-insensitive prefix matching where safe.
    text_lower = text.lower()
    has_path_construct = "path(" in text_lower or "pathlib" in text_lower
    has_slash_literal = "/" in text and ('.json' in text_lower or '.yaml' in text_lower or '.yml' in text_lower or '.md' in text_lower)
    has_abs_path = ":\\" in text or ":/" in text
    has_script_ref = "scripts/" in text_lower and (".py" in text or ".sh" in text)
    # Section pointers only exist in markdown; both tokens must be present.
    has_section_ref = ".md" in text_lower and "「" in text
    if not (
        has_path_construct
        or has_slash_literal
        or has_abs_path
        or has_script_ref
        or has_section_ref
    ):
        return hits

    # Build per-file regex tuple based on pre-filter (avoid running 4 regex
    # when only 1 category is relevant).
    active_regexes: list[tuple[re.Pattern, str]] = []
    if has_path_construct or has_slash_literal:
        active_regexes.append((INLINE_PATH_RE, "inline"))
        if has_slash_literal:
            active_regexes.append((STRING_SLASH_RE, "inline"))
    if has_abs_path:
        active_regexes.append((ABS_PATH_RE, "abs"))
    if has_script_ref:
        active_regexes.append((SCRIPT_REF_RE, "script_ref"))
    if has_section_ref:
        # Two groups (path, section) — handled separately below.
        active_regexes.append((SECTION_REF_RE, "section_ref"))

    in_docstring: str | None = None  # None, '"""', or "'''"
    for idx, line in enumerate(text.splitlines(), start=1):
        # Skip pure comments and lines explicitly marked as intentional.
        stripped = line.lstrip()
        if stripped.startswith("#") or stripped.startswith("//"):
            continue
        if "# path-check-ignore" in line or "# noqa: path-check" in line:
            continue

        # Skip triple-quoted docstrings; literal examples inside them are
        # documentation, not executable code.
        if in_docstring is not None:
            if in_docstring in line:
                in_docstring = None
            continue
        for quote in ('"""', "'''"):
            if quote in line:
                # Single-line docstring: skip entire line.
                # Multi-line: enter skip mode.
                if _line_has_triple_quote(line, quote):
                    in_docstring = quote
                break
        if in_docstring is not None:
            continue

        for regex, category in active_regexes:
            for match in regex.finditer(line):
                if category == "section_ref":
                    # Pack "<path>::<section>" so ``evaluate`` can resolve the
                    # target file and look the heading up without a second pass.
                    hits.append((idx, f"{match.group('path')}::{match.group('section')}", category))
                    continue
                hits.append((idx, match.group(1), category))
    return hits


def markdown_headings(path: Path) -> list[str] | None:
    """Return the ATX heading texts of ``path``, or None if it cannot be read.

    Fenced code blocks (``` / ~~~) are skipped: a ``#`` inside a fence is a
    comment, not a heading, and treating it as one would let a bogus section
    name pass by matching a code comment.
    """
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (UnicodeDecodeError, OSError):
        return None
    headings: list[str] = []
    fence: str | None = None
    for line in lines:
        fence_match = FENCE_RE.match(line)
        if fence_match:
            marker = fence_match.group(1)[0] * 3
            if fence is None:
                fence = marker
            elif marker == fence:
                fence = None
            continue
        if fence is not None:
            continue
        heading = ATX_HEADING_RE.match(line)
        if heading:
            headings.append(heading.group(2).strip())
    return headings


def _normalize_heading(text: str) -> str:
    """Strip markdown emphasis/backticks and collapse whitespace for comparison.

    A pointer may omit ``**`` / `` `` `` that the real heading carries
    (``"**Git 提交纪律**"`` vs ``"Git 提交纪律"``), so both sides are normalized
    before the substring test.
    """
    return " ".join(text.replace("**", "").replace("`", "").split())


def resolve_section_target(source: Path, literal_path: str, repo_root: Path) -> Path | None:
    """Resolve a pointer's path literal to an existing file, or None.

    Two readings of the literal are both in real use, so both are tried:

    1. **repo-root relative** -- ``dev-skills/docs/code-standards.md`` written
       from the repo root.
    2. **ancestor relative** -- ``templates/project/README.md`` written inside
       ``dev-skills/docs/project-integration.md``, and ``SKILL.md`` written
       inside ``dev-skills/skills/code-pitfalls/scripts/gen-case-index.py``.
       Pointers are written relative to the doc that owns them, not relative
       to the immediate directory, so every ancestor up to the repo root is
       tried (nearest first).

    Both of those were measured as false "file not found" hits before the
    ancestor walk existed. Returns None only when no reading resolves, which
    the caller reports as a warning (the doc-drift hook owns dangling paths).
    """
    seen: set[Path] = set()
    candidates: list[Path] = [repo_root / literal_path]
    current = source.parent
    while True:
        candidates.append(current / literal_path)
        if current == repo_root or current.parent == current:
            break
        current = current.parent
    for candidate in candidates:
        try:
            resolved = candidate.resolve()
        except OSError:
            continue
        if resolved in seen:
            continue
        seen.add(resolved)
        if resolved.is_file():
            return resolved
    return None


def walk_repo(repo_root: Path) -> list[Path]:
    """Yield candidate files under repo_root matching SCAN_EXTENSIONS.

    Uses os.walk with directory pruning (dirs[:] modification) to skip
    SKIP_DIRS entries during traversal, avoiding expensive rglob descent
    into node_modules and other large 3rd-party directories.
    """
    import os

    candidates: list[Path] = []
    for dirpath, dirs, files in os.walk(repo_root):
        # Prune SKIP_DIRS in-place so os.walk does not descend into them.
        # This is dramatically faster than rglob("*") + post-filter on
        # large repos with node_modules (50k+ files).
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for fname in files:
            if not fname.endswith(SCAN_EXTENSIONS):
                continue
            candidates.append(Path(dirpath) / fname)
    return candidates


def evaluate(
    hits_by_file: dict[Path, list[tuple[int, str, str]]],
    patterns: list[str],
    repo_root: Path | None = None,
) -> tuple[int, int, list[str]]:
    """Aggregate hits and return (error_count, warning_count, messages).

    Categories handled here: ``abs`` (absolute-path literals), ``script_ref``
    (script subdirectory drift) and ``section_ref`` (md path + section-name
    pointer whose heading must exist). ``inline`` hits fall through to the
    canonical-basename branch.

    TD-348 fix: ``repo_root`` parameter replaces hardcoded ``REPO_ROOT_DEFAULT``
    in ``path.relative_to(...)``. Without this, the hook crashes on any
    non-default repo (e.g. temp dirs in tests, or alternate checkouts).
    Defaults to ``REPO_ROOT_DEFAULT`` for backwards compatibility.
    """
    error_count = 0
    warning_count = 0
    messages: list[str] = []

    # Group by basename to detect "referenced multiple times" (error severity)
    basename_files: dict[str, list[Path]] = defaultdict(list)
    for path, hits in hits_by_file.items():
        for _line_no, literal, category in hits:
            if category != "inline":
                continue
            basename = Path(literal).name
            if is_canonical_basename(basename) and path not in basename_files[basename]:
                basename_files[basename].append(path)

    # TD-348: use caller-supplied repo_root for relative path computation.
    root_for_rel = repo_root if repo_root is not None else REPO_ROOT_DEFAULT
    for path in sorted(hits_by_file.keys()):
        rel = path.relative_to(root_for_rel)
        under_scripts = "scripts" in rel.parts
        for line_no, literal, category in hits_by_file[path]:
            if category == "abs":
                # N106 false-positive guard: absolute paths inside test
                # fixtures or pointing at external tools / OS install
                # locations (emulator/ADB discovery) are legitimate and
                # exempt from the "prefer repo-relative constant" warning.
                if (
                    "tests" in rel.parts
                    or rel.suffix == ".md"
                    or KNOWN_EXTERNAL_PATH_RE.search(literal)
                ):
                    continue
                snippet = literal if len(literal) <= 60 else literal[:57] + "..."
                if under_scripts:
                    error_count += 1
                    messages.append(
                        f"ERROR {rel}:{line_no} absolute path literal "
                        f"'{snippet}' (use repo-relative module constant)"
                    )
                else:
                    warning_count += 1
                    messages.append(
                        f"warn  {rel}:{line_no} absolute path literal "
                        f"'{snippet}' (prefer repo-relative constant)"
                    )
                continue

            if category == "section_ref":
                # A pointer "`docs/x.md`" + LB + "section" + RB + " must name a heading that
                # actually exists. ``literal`` is "<path>::<section>" (see scan_file).
                #
                # Severity split, chosen from measurement, not taste:
                #   * missing target file  -> WARNING. A dangling md path is already
                #     covered by the doc-drift hook; flagging it as error here would
                #     duplicate that signal and block commits for an unrelated bug.
                #   * target exists, heading missing -> ERROR. This is the case no
                #     other checker sees: the pointer resolves, so nothing breaks at
                #     runtime, but the reader is sent to a section that is not there.
                target_rel, _, section = literal.partition("::")
                target = resolve_section_target(path, target_rel, root_for_rel)
                if target is None:
                    warning_count += 1
                    messages.append(
                        f"warn  {rel}:{line_no} section pointer {target_rel}"
                        f" " + LB_QUOTE + section + RB_QUOTE + " (target file not found)"
                    )
                    continue
                headings = markdown_headings(target)
                if headings is None:
                    warning_count += 1
                    messages.append(
                        f"warn  {rel}:{line_no} section pointer {target_rel}"
                        f" " + LB_QUOTE + section + RB_QUOTE + " (target unreadable, skipped)"
                    )
                    continue
                wanted = _normalize_heading(section)
                if not any(wanted in _normalize_heading(h) for h in headings):
                    try:
                        shown = target.relative_to(root_for_rel).as_posix()
                    except ValueError:
                        shown = target.as_posix()
                    error_count += 1
                    messages.append(
                        f"ERROR {rel}:{line_no} section pointer {target_rel}"
                        f" " + LB_QUOTE + section + RB_QUOTE + f" -> {shown} has no such heading"
                    )
                continue

            if category == "script_ref":
                # spec-13 Phase 3 [A]-R4-4: verify script reference subdir.
                # `literal` is like "scripts/bootstrap/sync_ai_memory.py". Extract
                # basename and check KNOWN_SCRIPTS for the canonical prefix.
                # Skip self-references (this checker itself) to avoid noise.
                basename = Path(literal).name
                if basename == "check_path_consistency.py":
                    continue
                expected_prefix = KNOWN_SCRIPTS.get(basename)
                if expected_prefix is None:
                    # Unknown script — not necessarily wrong, skip silently.
                    continue
                # `literal` already starts with "scripts/". Verify the
                # substring right after "scripts/" matches expected_prefix
                # minus the trailing "scripts/" prefix.
                expected_subdir = expected_prefix  # e.g. "scripts/bootstrap/"
                # Normalize: strip leading "scripts/" from expected_prefix
                expected_after_scripts = expected_subdir[len("scripts/"):]
                actual_after_scripts = literal[len("scripts/"):]
                # If actual path starts with the expected subdir, it's correct.
                # Otherwise, drift detected.
                if not actual_after_scripts.startswith(expected_after_scripts):
                    error_count += 1
                    messages.append(
                        f"ERROR {rel}:{line_no} script path drift: "
                        f"'{literal}' should be '{expected_prefix}{basename}'"
                    )
                continue

            basename = Path(literal).name
            severity = KNOWN_CANONICAL_PATHS.get(basename)
            if severity is None:
                continue
            if severity == "error" and is_gitignored(basename, patterns):
                # Promote to error if referenced from 2+ files
                if len(basename_files[basename]) >= 2:
                    error_count += 1
                    messages.append(
                        f"ERROR {rel}:{line_no} inline path '{literal}' "
                        f"(basename gitignored + {len(basename_files[basename])} files)"
                    )
                else:
                    warning_count += 1
                    messages.append(
                        f"warn  {rel}:{line_no} inline path '{literal}' "
                        f"(basename gitignored, single reference)"
                    )
            else:
                warning_count += 1
                messages.append(
                    f"warn  {rel}:{line_no} inline path '{literal}' "
                    f"(known canonical, prefer module constant)"
                )
    return error_count, warning_count, messages


def main() -> int:
    parser = argparse.ArgumentParser(description="GAF path consistency checker (N107)")
    parser.add_argument("--root", default=str(REPO_ROOT_DEFAULT), help="Repository root to scan")
    parser.add_argument("--no-fail", action="store_true", help="Warn-only mode (do not exit 1 on errors)")
    parser.add_argument(
        "--fix",
        action="store_true",
        help="No-op: the checker only surfaces (a) intentionally-exempt absolute paths "
        "and (b) structural path-drift that must be reviewed and fixed by hand, so there "
        "is nothing safe to auto-rewrite. Kept as an explicit flag for clarity.",
    )
    args = parser.parse_args()

    repo_root = Path(args.root).resolve()
    # Check for a stable GAF marker file. gate-manifest.json sits at the repo
    # root and is the canonical root definition for every dev-skills gate script,
    # so it is also the most reliable "is this a GAF checkout" probe.
    if not (repo_root / "gate-manifest.json").exists():
        print(f"ERROR: {repo_root} does not look like a GAF checkout", file=sys.stderr)
        return 2

    if args.fix:
        # Intentionally a no-op: see --fix help. All ``abs`` warnings are
        # deliberately exempted legitimate paths (emulator/ADB/OS installs,
        # doc examples, tests, .ai-memory); the ``error`` class is structural
        # path-drift that must be reviewed manually, not blindly rewritten.
        print(
            "--fix is a no-op: this checker surfaces only exempt/structural path issues "
            "with nothing safe to auto-rewrite. Fix the printed messages by hand.",
            file=sys.stderr,
        )
        return 0

    # TD-348: mtime cache hit → skip full scan, return last result
    cache_hit, cached_exit_code, cached_error_count, cached_warning_count = _check_cache_valid(repo_root)
    if cache_hit:
        print(
            f"cache hit: {cached_error_count} error(s), {cached_warning_count} warning(s) [from last scan]"
        )
        return cached_exit_code

    patterns = load_gitignore(repo_root)
    current_manifest = _build_mtime_manifest(repo_root)
    prior_cache = _load_cache(repo_root)
    prior_manifest = prior_cache.get("manifest") if prior_cache else None
    prior_pv = prior_cache.get("per_file_hits") if prior_cache else None
    # TD-390 incremental: on a miss (e.g. one file changed), re-scan ONLY the
    # files whose mtime changed (or were added/removed), reusing the cached
    # per-file hits for everything else. Full-repo correctness is preserved
    # because untouched files keep their cached result; only the changed set
    # is re-read, cutting scan I/O from all files to just those.
    if isinstance(prior_pv, dict) and prior_manifest != current_manifest:
        changed = [
            rel for rel in current_manifest
            if prior_manifest.get(rel) != current_manifest[rel]
        ]
        changed += [rel for rel in prior_manifest if rel not in current_manifest]
        # A cache written before a directory joined SKIP_DIRS still lists that
        # directory's files; without this filter the "vanished from manifest"
        # branch below would resurrect them (and re-write them into the cache)
        # on every run, so the skip never takes effect.
        changed = sorted(
            rel for rel in set(changed)
            if not SKIP_DIRS.intersection(Path(rel).parts)
        )
        candidates = [(repo_root / rel, rel) for rel in changed]
        seen_cache = True
    else:
        candidates = [(p, str(p.relative_to(repo_root)).replace("\\", "/")) for p in walk_repo(repo_root)]
        seen_cache = False

    print(f"{'incremental' if seen_cache else 'full'} scanning "
          f"{'changed' if seen_cache else len(candidates)} files under {repo_root}")

    # Rebuild hits_by_file: start from cached non-empty hits of unchanged
    # files, then overwrite entries for changed files (dropping any that now
    # have no hits), and drop entries for deleted files.
    hits_by_file: dict[Path, list[tuple[int, str, str]]] = {}
    if prior_pv is not None:
        changed_rel = {rel for _, rel in candidates}
        for rel, hits in prior_pv.items():
            if SKIP_DIRS.intersection(Path(rel).parts):
                continue
            if (repo_root / rel).is_file() and rel not in changed_rel:
                hits_by_file[repo_root / rel] = [tuple(h) for h in hits]

    for full, rel in candidates:
        if not full.is_file():
            continue
        hits = scan_file(full)
        if hits:
            hits_by_file[full] = hits
        else:
            hits_by_file.pop(full, None)

    error_count, warning_count, messages = evaluate(hits_by_file, patterns, repo_root)

    for line in messages:
        print(line)

    print(f"---\nsummary: {error_count} error(s), {warning_count} warning(s)")
    if error_count and not args.no_fail:
        exit_code = 1
    else:
        exit_code = 0

    # TD-348/TD-390: refresh cache after a scan so the next run can reuse it.
    per_file_hits = {str(p.relative_to(repo_root)).replace("\\", "/"): hits
                     for p, hits in hits_by_file.items()}
    _write_cache(
        repo_root,
        current_manifest,
        exit_code,
        error_count,
        warning_count,
        per_file_hits,
    )

    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
