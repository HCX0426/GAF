"""_test_utils.py — helpers shared by test suites that live in different trees.

Why this module exists
----------------------
``shutil.rmtree(path, ignore_errors=True)`` is not cleanup on Windows: git
writes ``.git/objects/**`` as read-only files, ``rmtree`` raises
``PermissionError [WinError 5]`` on the first one, and ``ignore_errors=True``
swallows the exception *after* it has already deleted everything else. The
caller sees a successful cleanup while a half-emptied directory stays behind.

That is how ``%TEMP%`` accumulated 144 ``gaf_test_mm_*`` directories, each
left holding only ``.git/``: every test ran ``rmtree(..., ignore_errors=True)``
in a ``finally`` block and every one of them silently failed.

``force_rmtree`` clears the read-only attribute first, so the delete actually
completes. It still never raises -- a temp dir that cannot be removed must not
turn a green test red -- but "it returned False" is now an observable signal
instead of a silent one (covered by ``scripts/tests/test_test_utils.py``).

Callers outside ``scripts/`` (``backend/`` has its own rootdir and does not
import this package) load it by path; see ``backend/gaf_test_utils.py``.
"""
from __future__ import annotations

import os
import shutil
import stat
import sys
import tempfile
from pathlib import Path


def _clear_readonly(func, path, _exc) -> None:
    """rmtree onexc hook: make the entry writable, then retry the same op."""
    try:
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
        func(path)
    except OSError:
        # Already gone, or still held open by another process. Nothing useful
        # to do here: the caller checks "is it gone afterwards" instead.
        pass


def force_rmtree(path) -> bool:
    """Remove ``path`` recursively, clearing read-only bits; never raises.

    Returns True when the path is gone afterwards. POSIX has no read-only
    directory-removal problem, but the hook is harmless there and keeps one
    code path for both platforms.
    """
    target = Path(path)
    if not target.exists():
        return True
    if sys.version_info >= (3, 12):
        # onexc replaces onerror in 3.12; passing onerror there raises a
        # DeprecationWarning, and pyproject targets 3.11 so both are live.
        shutil.rmtree(target, onexc=_clear_readonly)
    else:
        shutil.rmtree(target, onerror=lambda f, p, e: _clear_readonly(f, p, e))
    return not target.exists()


def import_temp_dir(prefix="gaf_test_pack_"):
    """Create a fresh temp dir inside the repo tree; caller removes it.

    The ResourcePack import API only accepts directories under the project
    root (the S3 allowlist in ``resources/views/pack_import.py``), so a dir under
    ``%TEMP%`` is rejected with 400. ``build/`` is gitignored, so a scratch
    dir there is inside the allowlist without polluting the working tree.

    Remove the returned path with :func:`force_rmtree`.
    """
    base = Path(__file__).resolve().parent.parent / "build" / "tmp"
    base.mkdir(parents=True, exist_ok=True)
    return tempfile.mkdtemp(prefix=prefix, dir=str(base))
