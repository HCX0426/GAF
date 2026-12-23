"""Tests for ``scripts/_test_utils.force_rmtree``.

The bug this guards against is silent: ``shutil.rmtree(ignore_errors=True)``
returns normally on Windows even when git's read-only ``.git/objects/**``
files stopped the delete half-way, so 144 temp dirs piled up unnoticed. These
tests assert the *observable* outcome (is the path gone) rather than "did not
raise".
"""
from __future__ import annotations

import os
import stat
import tempfile
from pathlib import Path

import pytest

from _test_utils import force_rmtree

pytestmark = pytest.mark.unit


def _make_readonly_tree(root: Path) -> None:
    """Mimic a git object store: nested dirs with read-only files inside."""
    objects = root / ".git" / "objects" / "ab"
    objects.mkdir(parents=True)
    blob = objects / "cdef0123"
    blob.write_bytes(b"x")
    os.chmod(blob, stat.S_IREAD)


def test_removes_tree_with_readonly_files():
    root = Path(tempfile.mkdtemp(prefix="gaf_test_force_"))
    _make_readonly_tree(root)
    assert any(p.is_file() for p in root.rglob("*"))

    assert force_rmtree(root) is True
    assert not root.exists()


def test_removes_plain_tree():
    root = Path(tempfile.mkdtemp(prefix="gaf_test_force_"))
    (root / "a" / "b").mkdir(parents=True)
    (root / "a" / "b" / "f.txt").write_text("x", encoding="utf-8")

    assert force_rmtree(root) is True
    assert not root.exists()


def test_missing_path_is_not_an_error():
    root = Path(tempfile.mkdtemp(prefix="gaf_test_force_"))
    missing = root / "does-not-exist"

    assert force_rmtree(missing) is True
    force_rmtree(root)
    assert not root.exists()
