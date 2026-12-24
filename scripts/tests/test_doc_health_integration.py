"""Integration + performance + read-only Tests (split from test_doc_health_check.py, s40, TD-365 7/9)."""
from __future__ import annotations

import json
import hashlib
import subprocess
import sys
import time
from pathlib import Path

import pytest

# Make scripts/ importable
SCRIPTS_DIR = Path(__file__).resolve().parents[1]
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

REPO_ROOT = SCRIPTS_DIR.parent

pytestmark = pytest.mark.unit

# ===== Task 10: Integration + performance + read-only tests =====


@pytest.fixture(scope="module")
def pipeline_run():
    """跑一次 doc_health_check 全流程，schema 与性能两个用例共用这次结果。

    两者原本各自 spawn 一次完整检查（每次 ~1.1s：解释器启动 + 七维度扫描），
    命令、仓库、输入完全相同。检查是只读的（唯一写入是 gitignored 的 .cache
    报告），共用一次不会互相污染；性能用例要的正是这次子进程的墙钟时间。

    只读用例也用这次结果：快照在 spawn 之前拍，语义不变，省掉第三次 spawn。
    """
    snapshots = _snapshot_sources(REPO_ROOT)
    output_path = REPO_ROOT / ".cache" / "test_report.json"
    start = time.perf_counter()
    result = subprocess.run(
        ["python", "scripts/governance/doc_health_check.py",
         "--output", str(output_path), "--no-fail"],
        cwd=REPO_ROOT, capture_output=True, text=True, encoding="utf-8", timeout=30,
    )
    return result, output_path, time.perf_counter() - start, snapshots


def _snapshot_sources(repo_root: Path) -> dict[str, str]:
    """Hash every .md under docs/, .ai-memory/ and rules/ (skips unreadable)."""
    snapshots: dict[str, str] = {}
    for scan_dir in [repo_root / "docs", repo_root / ".ai-memory", repo_root / "rules"]:
        if not scan_dir.exists():
            continue
        for md_file in scan_dir.rglob("*.md"):
            rel = md_file.relative_to(repo_root).as_posix()
            try:
                snapshots[rel] = hashlib.sha256(md_file.read_bytes()).hexdigest()
            except Exception:
                continue
    return snapshots


def test_doc_health_check_full_pipeline(pipeline_run):
    """End-to-end: run main entry, verify JSON output schema."""
    result, output_path, _duration, _snapshots = pipeline_run
    assert result.returncode == 0, f"script failed: {result.stderr}"
    assert output_path.exists()
    data = json.loads(output_path.read_text(encoding="utf-8"))
    assert "generated_at" in data
    assert "git_sha" in data
    assert "duration_seconds" in data
    assert "summary" in data
    assert "issues" in data
    assert isinstance(data["issues"], list)
    # Each issue has required fields
    for issue in data["issues"]:
        assert "id" in issue and len(issue["id"]) == 12
        assert "dimension" in issue
        assert "severity" in issue
        assert "evidence" in issue
        assert "consumed" in issue


def test_doc_health_check_performance_under_2s(pipeline_run):
    """N171: single execution must be fast.

    Budget breakdown:
    - Internal run_all_dimensions: ~1.0s (well under N171's <2s budget for
      a single check script).
    - subprocess.run end-to-end: adds Python interpreter startup + module
      imports + JSON write on Windows (~0.6-1.5s extra).
    - Total budget: 3.0s (gives Windows subprocess overhead ~1.5s headroom
      while still catching real regressions if internal time doubles).

    N171 explicitly allows pytest single-file < 5s; this end-to-end test
    targets 3.0s as a tighter guard.
    """
    _result, _output_path, duration, _snapshots = pipeline_run
    assert duration < 3.0, f"Performance regression: {duration:.2f}s > 3.0s budget (N171, Windows subprocess end-to-end)"


def test_doc_health_check_does_not_modify_source_files(pipeline_run):
    """Static layer is READ-ONLY: must not modify any source file."""
    # 快照由 pipeline_run 在 spawn 之前拍下（见该夹具）
    _result, _output_path, _duration, snapshots = pipeline_run
    repo_root = REPO_ROOT
    # Verify all source snapshots unchanged
    for rel, before_hash in snapshots.items():
        md_file = repo_root / rel
        if not md_file.exists():
            pytest.fail(f"File deleted by doc_health_check: {rel}")
        after_hash = hashlib.sha256(md_file.read_bytes()).hexdigest()
        assert before_hash == after_hash, f"File modified by doc_health_check: {rel}"
