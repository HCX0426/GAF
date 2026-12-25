"""test_check_evidence_completeness.py — tests for the evidence-chain gate.

``check_evidence_completeness.py`` is now the single evidence gate: in
2026-12-26 it absorbed the remaining rules of the deleted
``check_3step_evidence.py``. These cases cover the merged surface:

1. triplet present and clean                    → exit 0
2. missing file                                 → exit 1
3. empty file                                   → exit 1
4. placeholder in an active dir                 → exit 1
5. allowlisted dir skipped                      → exit 0
6. verification without a runnable command      → warning by default
7. same, with --require-runnable                → exit 1
8. placeholder in an archived history dir       → exit 1
9. --no-history skips the history scan          → exit 0
10. templates dir present but incomplete        → exit 1

Run with:
    .venv\\Scripts\\python.exe -m pytest scripts/tests/test_check_evidence_completeness.py -q
"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parents[1]
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from hooks import check_evidence_completeness as cec  # noqa: E402

pytestmark = pytest.mark.unit

GOOD_PROBLEM = "# Problem\n\n## Symptom\nX is broken.\n\n## Root Cause\nA real cause.\n"
GOOD_SOLUTION = "# Solution\n\n## Fix\nPatched the branch.\n\n## Verification\n$ pytest\n"
GOOD_VERIFICATION = "# Verification\n\n## Verification\n$ pytest -v scripts/tests\n"
PROSE_VERIFICATION = "# Verification\n\n## Verification\nI ran it and it works fine.\n"


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _seed_active(
    root: Path,
    name: str = "2026-01-01-task",
    **overrides: str | None,
) -> Path:
    """Create an active evidence dir with the 3-file triplet.

    Pass ``problem=None`` / ``solution=None`` / ``verification=None`` to
    omit that file entirely.
    """
    bodies = {
        "problem.md": overrides.get("problem", GOOD_PROBLEM),
        "solution.md": overrides.get("solution", GOOD_SOLUTION),
        "verification.md": overrides.get("verification", GOOD_VERIFICATION),
    }
    d = root / ".ai-memory" / "evidence" / "active" / name
    for fname, text in bodies.items():
        if text is None:
            continue
        _write(d / fname, text)
    d.mkdir(parents=True, exist_ok=True)
    return d


class EvidenceCompletenessTest(unittest.TestCase):
    """Merged rule set of the evidence gate."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.active = self.root / ".ai-memory" / "evidence" / "active"
        self.active.mkdir(parents=True, exist_ok=True)
        # Never touch the repo's real templates / allowlist.
        self.templates = self.root / "no-templates"
        self.allowlist = self.root / ".ai-memory" / "evidence" / ".incomplete-allowlist"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _run(self, *extra: str) -> int:
        argv = [
            "--path",
            str(self.active),
            "--allowlist",
            str(self.allowlist),
            "--templates",
            str(self.templates),
            *extra,
        ]
        return cec.main(argv)

    def test_complete_dir_passes(self) -> None:
        _seed_active(self.root)
        self.assertEqual(self._run(), 0)

    def test_missing_file_fails(self) -> None:
        _seed_active(self.root, solution=None)
        self.assertEqual(self._run(), 1)

    def test_empty_file_fails(self) -> None:
        _seed_active(self.root, problem="")
        self.assertEqual(self._run(), 1)

    def test_placeholder_fails(self) -> None:
        _seed_active(self.root, solution="# Solution\n\nTODO: fill this in later\n")
        self.assertEqual(self._run(), 1)

    def test_allowlisted_dir_skipped(self) -> None:
        _seed_active(self.root, name="legacy-task", solution=None)
        _write(self.allowlist, "legacy-task\n")
        self.assertEqual(self._run(), 0)

    def test_verification_without_command_warns(self) -> None:
        _seed_active(self.root, verification=PROSE_VERIFICATION)
        self.assertEqual(self._run(), 0)

    def test_verification_without_command_fails_when_required(self) -> None:
        _seed_active(self.root, verification=PROSE_VERIFICATION)
        self.assertEqual(self._run("--require-runnable"), 1)

    def test_history_placeholder_fails(self) -> None:
        _seed_active(self.root)
        archived = (
            self.root
            / ".ai-memory"
            / "evidence"
            / "archived"
            / "2026-08"
            / "old-task"
        )
        _write(archived / "problem.md", "# Problem\n\nlorem ipsum dolor\n")
        self.assertEqual(self._run(), 1)

    def test_no_history_skips_history_scan(self) -> None:
        _seed_active(self.root)
        archived = (
            self.root
            / ".ai-memory"
            / "evidence"
            / "archived"
            / "2026-08"
            / "old-task"
        )
        _write(archived / "problem.md", "# Problem\n\nlorem ipsum dolor\n")
        self.assertEqual(self._run("--no-history"), 0)

    def test_incomplete_templates_fail(self) -> None:
        _seed_active(self.root)
        self.templates.mkdir(parents=True, exist_ok=True)
        _write(self.templates / "problem.md", GOOD_PROBLEM)
        self.assertEqual(self._run(), 1)


if __name__ == "__main__":
    unittest.main()
