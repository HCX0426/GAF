"""test_governance_batch_baseline.py — retention cap for the auto-appended
timing table in docs/reference/performance-baseline.md.

Background: governance-batch appends one row per run. Nothing ever removed a
row, so the file reached 1105 lines / 71 KB / 1061 data rows and became the
largest document under docs/. The cap keeps the newest `_BASELINE_MAX_ROWS`
rows; the dropped ones stay in git history.

Run with: `python -m pytest scripts/tests/test_governance_batch_baseline.py -v`
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parents[1]
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

pytestmark = pytest.mark.unit

from hooks import gaf_governance_batch as batch  # noqa: E402


_HEADER = """\
# GAF 性能基线 (自动维护, 勿手改)

## governance-batch 耗时记录

| timestamp | batch_pass | batch_total | elapsed_s | notes |
|-----------|:---:|:---:|:---:|------|
"""

_TAIL = """
## pytest 耗时记录

| timestamp | passed | elapsed_s |
|-----------|:---:|:---:|
| 2026-08-01T00:00:00+08:00 | 600 | 300.00 |
"""


def _make_baseline(tmp_path: Path, rows: int) -> Path:
    path = tmp_path / "docs" / "reference" / "performance-baseline.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    body = "".join(
        f"| 2026-08-01T00:{i // 60:02d}:{i % 60:02d}+08:00 | 24 | 24 | 1.00 | all pass |\n"
        for i in range(rows)
    )
    path.write_text(_HEADER + body + _TAIL, encoding="utf-8")
    return path


def _data_rows(text: str) -> list[str]:
    section = text[text.find("## governance-batch 耗时记录") : text.find("## pytest 耗时记录")]
    return [ln for ln in section.splitlines() if ln.startswith("| 2")]


def test_appends_one_row_under_cap(tmp_path):
    path = _make_baseline(tmp_path, rows=3)

    batch._append_performance_baseline(tmp_path, 24, 24, 1.5, [])

    rows = _data_rows(path.read_text(encoding="utf-8"))
    assert len(rows) == 4
    assert "| 24 | 24 | 1.50 | all pass |" in rows[-1]


def test_caps_table_and_keeps_newest_rows(tmp_path):
    path = _make_baseline(tmp_path, rows=batch._BASELINE_MAX_ROWS + 50)

    batch._append_performance_baseline(tmp_path, 23, 24, 2.0, ["check_a"])

    text = path.read_text(encoding="utf-8")
    rows = _data_rows(text)
    assert len(rows) == batch._BASELINE_MAX_ROWS
    assert "FAILED: check_a" in rows[-1]
    # The oldest rows are the ones dropped.
    assert rows[0] != "| 2026-08-01T00:00:00+08:00 | 24 | 24 | 1.00 | all pass |"


def test_other_sections_untouched(tmp_path):
    path = _make_baseline(tmp_path, rows=batch._BASELINE_MAX_ROWS + 10)
    before = path.read_text(encoding="utf-8")
    tail_before = before[before.find("## pytest 耗时记录") :]

    batch._append_performance_baseline(tmp_path, 24, 24, 1.0, [])

    after = path.read_text(encoding="utf-8")
    assert after[after.find("## pytest 耗时记录") :] == tail_before
    assert after.startswith("# GAF 性能基线")


def test_missing_file_is_a_noop(tmp_path):
    # No baseline file: must not create one.
    batch._append_performance_baseline(tmp_path, 24, 24, 1.0, [])
    assert not (tmp_path / "docs" / "reference" / "performance-baseline.md").exists()
