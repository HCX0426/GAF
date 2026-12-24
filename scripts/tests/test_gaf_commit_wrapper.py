"""test_gaf_commit_wrapper.py — Tests for gaf-commit.sh bash wrapper (M2.A-5)

Covers 4 cases (Appendix G §G.7):
1. test_no_session_rejected            — no .trash/.gaf_session_active → exit 1
2. test_no_verify_rejected_without_reason — --no-verify → exit 1（无 bypass 通道）
3. test_no_verify_with_reason_still_rejected — --no-verify + GAF_BYPASS_REASON → 仍 exit 1
4. test_binding_validation_failed      — session binding verification fails → exit 1

Uses subprocess to invoke the bash script in a tmp git repo.

Run with:
    python -m unittest GAF/scripts/tests/test_gaf_commit_wrapper.py -v
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import pytest

# Make the parent scripts/ directory importable
SCRIPTS_DIR = Path(__file__).resolve().parents[1]
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

# 本组用例不碰外部服务, 摘掉 e2e 标记进默认档 (2026-12-25)

# Path to the gaf-commit.sh script under test
GAF_COMMIT_SH = SCRIPTS_DIR / "gaf-commit.sh"
CHECK_SESSION_PY = SCRIPTS_DIR / "bootstrap" / "check_session_active.py"

# Find bash.exe (Git for Windows ships with bash at <Git>/bin/bash.exe).
# Fall back to "bash" on PATH for non-Windows.
def _find_bash() -> str:
    candidates = [
        r"D:\code\environment\git\bin\bash.exe",  # path-check-ignore: test fixture
        r"D:\Programming\Programming software\Git\bin\bash.exe",  # path-check-ignore: test fixture
        r"C:\Program Files\Git\bin\bash.exe",  # path-check-ignore: test fixture
        r"C:\Program Files (x86)\Git\bin\bash.exe",  # path-check-ignore: test fixture
    ]
    for c in candidates:
        if Path(c).exists():
            return c
    # Last resort: assume bash is on PATH (Linux/macOS/CI)
    return "bash"


BASH_EXE = _find_bash()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _run_bash(cmd: list[str], *, cwd: Path, env: dict, timeout: int = 30) -> tuple[int, str, str]:
    """Run a bash command and return (exit_code, stdout, stderr)."""
    proc = subprocess.run(
        cmd,
        cwd=str(cwd),
        env=env,
        capture_output=True,
        timeout=timeout,
        text=True,
        encoding="utf-8",
        errors="replace",
        shell=False,
    )
    return (proc.returncode, proc.stdout, proc.stderr)


def _init_git_repo(repo: Path) -> None:
    """Initialize a tiny git repo with one commit so we have something to amend."""
    env = os.environ.copy()
    env["GIT_AUTHOR_NAME"] = "test"
    env["GIT_AUTHOR_EMAIL"] = "test@test"
    env["GIT_COMMITTER_NAME"] = "test"
    env["GIT_COMMITTER_EMAIL"] = "test@test"
    subprocess.check_call(["git", "init", "-q", str(repo)], shell=False, env=env)
    subprocess.check_call(["git", "-C", str(repo), "config", "user.email", "test@test"], shell=False)
    subprocess.check_call(["git", "-C", str(repo), "config", "user.name", "test"], shell=False)
    (repo / "README.md").write_text("# test", encoding="utf-8")
    subprocess.check_call(["git", "-C", str(repo), "add", "-A"], shell=False)
    subprocess.check_call(
        ["git", "-C", str(repo), "commit", "-m", "initial", "-q"], shell=False, env=env,
    )


def _copy_session_script_files(repo: Path, scripts_dir: Path) -> None:
    """Copy the check_session_active.py and gaf-commit.sh into the tmp repo.

    Also copies `_encoding_safe.py` because check_session_active.py imports
    it as the first non-docstring statement.

    Layout mirrors the real GAF repo after the scripts/ reorg:
      scripts/gaf-commit.sh            (top-level shell script)
      scripts/_encoding_safe.py        (top-level library module)
      scripts/bootstrap/check_session_active.py  (moved to bootstrap/ subdir)
    """
    scripts_target = repo / "scripts"
    scripts_target.mkdir(parents=True, exist_ok=True)
    # gaf-commit.sh and _encoding_safe.py stay at top level.
    for fname in ("gaf-commit.sh", "_encoding_safe.py"):
        src = scripts_dir / fname
        if src.exists():
            shutil.copy(str(src), str(scripts_target / fname))
    # check_session_active.py was moved to scripts/bootstrap/ in the reorg.
    bootstrap_target = scripts_target / "bootstrap"
    bootstrap_target.mkdir(parents=True, exist_ok=True)
    src = scripts_dir / "bootstrap" / "check_session_active.py"
    if src.exists():
        shutil.copy(str(src), str(bootstrap_target / "check_session_active.py"))


def _create_valid_session(repo: Path) -> None:
    """Create a valid .trash/.gaf_session_active file in the tmp repo."""
    now = int(time.time())
    payload = {
        "created_at": now,
        "expires_at": now + 24 * 3600,
        "pid": 12345,
        "user": "tester",
        "platform": "Test",
    }
    # The script's compute_binding_hash strips binding_hash then re-canonicalises
    # with sort_keys=True, ensure_ascii=False, NO indent. We must match that.
    import hashlib
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    binding = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]
    payload["binding_hash"] = binding
    session_file = repo / ".trash" / ".gaf_session_active"
    session_file.parent.mkdir(parents=True, exist_ok=True)
    session_file.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8",
    )


def _build_env(repo: Path) -> dict:
    """Build a clean env for running gaf-commit.sh in a tmp repo."""
    env = os.environ.copy()
    # Strip GAF_BYPASS_REASON so tests start with a clean slate
    env.pop("GAF_BYPASS_REASON", None)
    env["PYTHONIOENCODING"] = "utf-8"
    return env


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


class TestGafCommitWrapper(unittest.TestCase):
    """4-test suite for gaf-commit.sh (Appendix G §G.7)."""

    def setUp(self) -> None:
        if not Path(BASH_EXE).exists() and shutil.which(BASH_EXE) is None:
            self.skipTest(f"bash not found: {BASH_EXE}")
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_root = Path(self.tmp.name)
        self.repo = self.tmp_root / "test_repo"
        self.repo.mkdir(parents=True, exist_ok=True)
        _init_git_repo(self.repo)
        _copy_session_script_files(self.repo, SCRIPTS_DIR)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    # ---- 1. no session → exit 1 ----------------------------------------

    def test_no_session_rejected(self) -> None:
        """When .trash/.gaf_session_active does not exist, the script exits 1."""
        env = _build_env(self.repo)
        # Run gaf-commit.sh with a benign no-op commit
        code, stdout, stderr = _run_bash(
            [BASH_EXE, "scripts/gaf-commit.sh", "-m", "test: no-session"],
            cwd=self.repo, env=env,
        )
        self.assertEqual(
            code, 1,
            f"expected exit 1 (no session), got {code}\nstdout: {stdout}\nstderr: {stderr}",
        )
        self.assertIn(
            "session", (stdout + stderr).lower(),
            f"output should mention 'session': {(stdout + stderr)!r}",
        )

    # ---- 2. --no-verify without reason → exit 1 ------------------------

    def test_no_verify_rejected_without_reason(self) -> None:
        """--no-verify 一律拒绝（无 bypass 通道），exit 1 并点名 --no-verify。"""
        _create_valid_session(self.repo)
        env = _build_env(self.repo)

        code, stdout, stderr = _run_bash(
            [BASH_EXE, "scripts/gaf-commit.sh", "--no-verify", "-m", "test: no-reason"],
            cwd=self.repo, env=env,
        )
        self.assertEqual(
            code, 1,
            f"expected exit 1 (no BYPASS_REASON), got {code}\nstdout: {stdout}\nstderr: {stderr}",
        )
        combined = (stdout + stderr).lower()
        self.assertTrue(
            "no-verify" in combined,
            f"output should name --no-verify as refused: {(stdout + stderr)!r}",
        )

    # ---- 3. --no-verify + reason → still rejected (no bypass path) ------

    def test_no_verify_with_reason_still_rejected(self) -> None:
        """--no-verify 没有 bypass 通道：带 GAF_BYPASS_REASON 也一样拒绝。"""
        _create_valid_session(self.repo)
        env = _build_env(self.repo)
        env["GAF_BYPASS_REASON"] = "test: deliberate bypass"

        # Stage a change
        (self.repo / "extra.txt").write_text("test", encoding="utf-8")
        subprocess.check_call(["git", "-C", str(self.repo), "add", "extra.txt"], shell=False)

        code, stdout, stderr = _run_bash(
            [BASH_EXE, "scripts/gaf-commit.sh", "--no-verify", "-m", "test: bypass allowed"],
            cwd=self.repo, env=env,
        )
        self.assertEqual(
            code, 1,
            f"expected exit 1 (--no-verify refused), got {code}\nstdout: {stdout}\nstderr: {stderr}",
        )
        combined = (stdout + stderr).lower()
        self.assertIn(
            "no-verify", combined,
            f"output should name --no-verify as refused: {(stdout + stderr)!r}",
        )
        self.assertFalse(
            (self.repo / ".gaf_audit.log").exists(),
            "no audit log should be written — the bypass path no longer exists",
        )

    # ---- 4. binding validation failed → exit 1 -------------------------

    def test_binding_validation_failed(self) -> None:
        """When the session file is corrupted (invalid binding), script exits 1."""
        # Write a session file with a known-bad binding hash
        now = int(time.time())
        payload = {
            "created_at": now,
            "expires_at": now + 24 * 3600,
            "pid": 12345,
            "user": "tester",
            "platform": "Test",
            "binding_hash": "deadbeefdeadbeef",  # wrong binding
        }
        session_file = self.repo / ".trash" / ".gaf_session_active"
        session_file.parent.mkdir(parents=True, exist_ok=True)
        session_file.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8",
        )
        env = _build_env(self.repo)
        (self.repo / "extra.txt").write_text("test", encoding="utf-8")
        subprocess.check_call(["git", "-C", str(self.repo), "add", "extra.txt"], shell=False)

        code, stdout, stderr = _run_bash(
            [BASH_EXE, "scripts/gaf-commit.sh", "-m", "test: bad binding"],
            cwd=self.repo, env=env,
        )
        self.assertEqual(
            code, 1,
            f"expected exit 1 (bad binding), got {code}\nstdout: {stdout}\nstderr: {stderr}",
        )


if __name__ == "__main__":
    unittest.main()
