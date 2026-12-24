"""test_e2e_run_all.py — pytest wrapper around scripts/e2e/run_all.py.

M2.B deliverable: re-export each e2e scenario as a unittest TestCase so
pytest picks them up. We also add a few negative tests that exercise the
N91 hook-failure → fix-command mapping by deliberately passing bad
arguments to ``run_all.py`` and asserting the runner's exit code.

This is intentionally a thin wrapper: the scenarios themselves are the
``@register``-decorated functions inside ``run_all.py``. We invoke them
directly here rather than re-implementing the logic.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import unittest
from pathlib import Path

# Ensure UTF-8 output (N92 CJK garble fix on Windows cp936/cp437).
os.environ.setdefault("PYTHONIOENCODING", "utf-8")
os.environ.setdefault("LC_ALL", "C.UTF-8")

# Add repo root to sys.path so ``from scripts.e2e.run_all import ...`` works.
_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

# scripts/ needs to be on sys.path for sync_lock + _encoding_safe imports
# inside the collaboration scenario.
_SCRIPTS = _REPO_ROOT / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

import pytest  # noqa: E402

from scripts.e2e.run_all import BROWSER_SCENARIOS, SCENARIOS, run_all  # noqa: E402

pytestmark = pytest.mark.e2e

REPO = _REPO_ROOT


class E2EScenarioTests(unittest.TestCase):
    """Each scenario should run individually and report OK."""

    def test_cold_start(self) -> None:
        ok, detail = SCENARIOS["cold_start"](REPO)
        self.assertTrue(ok, msg=detail)

    def test_new_feature(self) -> None:
        ok, detail = SCENARIOS["new_feature"](REPO)
        self.assertTrue(ok, msg=detail)

    def test_bug_fix(self) -> None:
        ok, detail = SCENARIOS["bug_fix"](REPO)
        self.assertTrue(ok, msg=detail)

    def test_documentation(self) -> None:
        ok, detail = SCENARIOS["documentation"](REPO)
        self.assertTrue(ok, msg=detail)

    def test_refactor(self) -> None:
        ok, detail = SCENARIOS["refactor"](REPO)
        self.assertTrue(ok, msg=detail)

    def test_cross_repo(self) -> None:
        ok, detail = SCENARIOS["cross_repo"](REPO)
        self.assertTrue(ok, msg=detail)

    def test_collaboration(self) -> None:
        ok, detail = SCENARIOS["collaboration"](REPO)
        self.assertTrue(ok, msg=detail)


class E2ERunnerTests(unittest.TestCase):
    """Test the run_all() harness itself."""

    def test_run_all_returns_zero_on_full_success(self) -> None:
        # Playwright scenarios launch a browser subprocess, which pytest's
        # SelectorEventLoop cannot create on Windows (NotImplementedError
        # from _make_subprocess_transport). They are covered end-to-end by
        # test_cli_strict_all_passes, which runs run_all.py as a fresh
        # subprocess with the default ProactorEventLoop. Here we exercise
        # the run_all() harness in-process with the non-browser scenarios.
        # The list comes from BROWSER_SCENARIOS so new browser scenarios are
        # excluded automatically.
        non_browser = [n for n in SCENARIOS if n not in BROWSER_SCENARIOS]
        code = run_all(REPO, only=non_browser, strict=True)
        self.assertEqual(code, 0)

    def test_run_all_subselection(self) -> None:
        # Running just one scenario should not fail.
        code = run_all(REPO, only=["cold_start"], strict=True)
        self.assertEqual(code, 0)

    def test_unknown_scenario_is_skipped(self) -> None:
        # ``run_all`` should not crash on an unknown name; it just logs SKIP.
        code = run_all(REPO, only=["__nonexistent__"], strict=False)
        self.assertEqual(code, 0)


class E2ECLITests(unittest.TestCase):
    """End-to-end CLI smoke tests: invoke run_all.py as a subprocess."""

    def test_cli_list(self) -> None:
        """``python scripts/e2e/run_all.py --list`` lists every registered scenario."""
        proc = subprocess.run(
            [sys.executable, str(REPO / "scripts" / "e2e" / "run_all.py"), "--list"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env={**os.environ, "PYTHONIOENCODING": "utf-8", "LC_ALL": "C.UTF-8"},
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        names = proc.stdout.strip().splitlines()
        # Count and membership come from SCENARIOS: adding a scenario must
        # not require editing this test.
        self.assertEqual(sorted(names), sorted(SCENARIOS))
        for expected in ("cold_start", "new_feature", "bug_fix",
                          "documentation", "refactor", "cross_repo",
                          "collaboration"):
            self.assertIn(expected, names)

    def test_cli_strict_all_passes(self) -> None:
        """``--strict`` exits 0 when every runnable scenario passes.

        Scenarios whose Chromium build is missing are reported SKIP and
        excluded from the tally, so a machine without ``playwright install``
        does not get a permanently red suite.
        """
        proc = subprocess.run(
            [sys.executable, str(REPO / "scripts" / "e2e" / "run_all.py"), "--strict"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env={**os.environ, "PYTHONIOENCODING": "utf-8", "LC_ALL": "C.UTF-8"},
            timeout=60,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stdout + "\n" + proc.stderr)
        # Tally is "<passed>/<executed>"; browser scenarios skipped for a
        # missing Chromium are excluded from both numbers, so the run is
        # green either way. Assert the shape and that nothing failed.
        summary = re.search(r"\[e2e\] (\d+)/(\d+) passed", proc.stdout)
        self.assertIsNotNone(summary, msg=proc.stdout)
        passed, executed = (int(g) for g in summary.groups())
        self.assertEqual(passed, executed, msg=proc.stdout)
        self.assertGreaterEqual(
            executed, len([n for n in SCENARIOS if n not in BROWSER_SCENARIOS])
        )

    def test_cli_subselection(self) -> None:
        """``run_all.py cold_start`` runs a single scenario."""
        proc = subprocess.run(
            [sys.executable, str(REPO / "scripts" / "e2e" / "run_all.py"),
             "new_feature", "bug_fix"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env={**os.environ, "PYTHONIOENCODING": "utf-8", "LC_ALL": "C.UTF-8"},
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stdout + "\n" + proc.stderr)
        self.assertIn("2/2 passed", proc.stdout)

    def test_failure_log_written_on_failure(self) -> None:
        """If a scenario fails, .trash/.e2e-failures.log must be appended.

        We force a failure by monkey-patching one scenario to always
        return ``(False, 'forced')`` and assert the log file gains a
        ``FAIL  forced`` line. Clean up afterwards so the real log is
        preserved.
        """
        log_path = REPO / ".trash" / ".e2e-failures.log"
        before = log_path.read_text(encoding="utf-8", errors="replace") if log_path.exists() else ""
        # Temporarily override the cold_start scenario.
        from scripts.e2e import run_all as run_all_mod

        original = run_all_mod.SCENARIOS["cold_start"]
        run_all_mod.SCENARIOS["cold_start"] = lambda repo: (False, "forced")
        why_before = ""
        why_path = REPO / ".ai-memory" / "ops" / "why-skipped.md"
        if why_path.exists():
            why_before = why_path.read_text(encoding="utf-8", errors="replace")
        try:
            code = run_all_mod.run_all(REPO, only=["cold_start"], strict=False)
        finally:
            run_all_mod.SCENARIOS["cold_start"] = original
        self.assertEqual(code, 0)  # strict=False → exit 0 even on failure
        after = log_path.read_text(encoding="utf-8", errors="replace")
        # Restore the files to their pre-test state so the real run stays clean.
        log_path.write_text(before, encoding="utf-8")
        why_path.write_text(why_before, encoding="utf-8")
        self.assertNotEqual(before, after, msg="failure log not appended")
        self.assertIn("FAIL  cold_start: forced", after)


if __name__ == "__main__":
    unittest.main()
