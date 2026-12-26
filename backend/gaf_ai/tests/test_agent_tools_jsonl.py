"""``_search_similar_errors_via_jsonl`` 直测（JSONL 归档扫描）。

从 ``test_agent.py`` 按被测单元拆出（TD-437）: 只搬代码, 断言未改。
"""
import json
import os
import shutil
import tempfile
from unittest.mock import MagicMock

import pytest
from django.test import TestCase

from gaf_ai.agent.tools import _search_similar_errors_via_jsonl

pytestmark = pytest.mark.unit

# ── _search_similar_errors_via_jsonl unit tests (任务 4.6, 2026-07-26 修正) ─────
class JsonlArchiveScanTest(TestCase):
    """Direct tests for _search_similar_errors_via_jsonl.

    These tests bypass the @tool layer and call the helper directly,
    isolating the JSONL scan + similarity ranking logic from RAG.
    Each test creates a temp dir for JSONL files and passes a list of
    mock execution objects (with .id and .execution_snapshot attrs)
    via the ``executions`` parameter — no DB queryset is queried.

    This isolates the file-scan + ranking logic from the DB layer,
    while still exercising the real data flow:
    execution.execution_snapshot['structured_log_path'] → read file → rank.
    """

    def setUp(self):
        self._jsonl_dir = tempfile.mkdtemp(prefix='gaf_test_scan_')

    def tearDown(self):
        shutil.rmtree(self._jsonl_dir, ignore_errors=True)

    def _make_mock_execution(self, exec_id: int, events: list[dict]):
        """Build a mock TaskExecution-like object with a JSONL file on disk.

        Returns an object with ``.id`` and ``.execution_snapshot`` attrs
        that point at a real JSONL file under self._jsonl_dir.
        """
        jsonl_path = os.path.join(self._jsonl_dir, f'{exec_id}.jsonl')
        with open(jsonl_path, 'w', encoding='utf-8') as f:
            for evt in events:
                f.write(json.dumps(evt) + '\n')
        mock_ex = MagicMock()
        mock_ex.id = exec_id
        mock_ex.execution_snapshot = {'structured_log_path': jsonl_path}
        return mock_ex

    def test_empty_executions_returns_empty(self):
        """When executions=[] is passed, scan returns [] without DB hit."""
        self.assertEqual(
            _search_similar_errors_via_jsonl('any error', executions=[]),
            [],
        )

    def test_skips_executions_without_structured_log_path(self):
        """Executions whose snapshot has no structured_log_path are skipped."""
        mock_ex = MagicMock()
        mock_ex.id = 9001
        mock_ex.execution_snapshot = {}  # no structured_log_path
        # Plus a real one to verify scan continues past the bad one.
        good_ex = self._make_mock_execution(9002, [
            {'execution_id': 9002, 'success': False,
             'error_msg': 'Template match failed in good exec',
             'node_id': 's1', 'node_type': 'template_match'},
        ])

        matches = _search_similar_errors_via_jsonl(
            'Template match failed', executions=[mock_ex, good_ex],
        )
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0]['execution_id'], 9002)

    def test_skips_executions_with_missing_jsonl_file(self):
        """Executions whose JSONL file is gone are skipped silently."""
        mock_ex = MagicMock()
        mock_ex.id = 9003
        mock_ex.execution_snapshot = {
            'structured_log_path': '/nonexistent/path/missing.jsonl',
        }
        good_ex = self._make_mock_execution(9004, [
            {'execution_id': 9004, 'success': False,
             'error_msg': 'Template match failed in good exec',
             'node_id': 's1'},
        ])

        matches = _search_similar_errors_via_jsonl(
            'Template match failed', executions=[mock_ex, good_ex],
        )
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0]['execution_id'], 9004)

    def test_only_success_false_events_included(self):
        """success=True events with matching error_msg must be skipped."""
        mock_ex = self._make_mock_execution(10001, [
            {'execution_id': 10001, 'success': True,
             'error_msg': 'Template match failed',  # would match but skipped
             'node_id': 's1', 'node_type': 'template_match'},
            {'execution_id': 10001, 'success': False,
             'error_msg': 'Template match failed real error',
             'node_id': 's2', 'node_type': 'template_match'},
        ])

        matches = _search_similar_errors_via_jsonl(
            'Template match failed', executions=[mock_ex],
        )
        self.assertEqual(len(matches), 1)
        self.assertIn('real error', matches[0]['error'])

    def test_events_without_error_msg_skipped(self):
        """Failed events with empty/missing error_msg must be skipped."""
        mock_ex = self._make_mock_execution(10002, [
            {'execution_id': 10002, 'success': False, 'node_id': 's1'},
            {'execution_id': 10002, 'success': False, 'error_msg': '',
             'node_id': 's2'},
            {'execution_id': 10002, 'success': False,
             'error_msg': 'Template match failed with msg',
             'node_id': 's3', 'node_type': 'template_match'},
        ])

        matches = _search_similar_errors_via_jsonl(
            'Template match failed', executions=[mock_ex],
        )
        self.assertEqual(len(matches), 1)

    def test_threshold_filters_low_similarity(self):
        """Matches below similarity_threshold must be excluded."""
        # 'abc' vs 'xyz' = ~0.0 similarity — below default 0.5 threshold.
        mock_ex = self._make_mock_execution(10003, [
            {'execution_id': 10003, 'success': False,
             'error_msg': 'xyz', 'node_id': 's1'},
        ])

        matches = _search_similar_errors_via_jsonl(
            'abc', executions=[mock_ex],
        )
        self.assertEqual(matches, [])

        # Identical string has similarity 1.0 — always included by
        # any reasonable threshold < 1.0. Use threshold=0.99 to prove
        # the filter is a strict greater-than comparison (sim > threshold).
        mock_ex2 = self._make_mock_execution(10003, [
            {'execution_id': 10003, 'success': False,
             'error_msg': 'abc', 'node_id': 's1'},
        ])
        matches = _search_similar_errors_via_jsonl(
            'abc', executions=[mock_ex2], similarity_threshold=0.99,
        )
        self.assertEqual(len(matches), 1)
        # threshold above max possible similarity excludes everything.
        matches = _search_similar_errors_via_jsonl(
            'abc', executions=[mock_ex2], similarity_threshold=2.0,
        )
        self.assertEqual(matches, [])

    def test_sorted_by_similarity_descending(self):
        """Top match should have the highest similarity."""
        ex_partial = self._make_mock_execution(10004, [
            {'execution_id': 10004, 'success': False,
             'error_msg': 'Template match failed partial', 'node_id': 's1'},
        ])
        ex_diff = self._make_mock_execution(10005, [
            {'execution_id': 10005, 'success': False,
             'error_msg': 'Template match failed completely different wording',
             'node_id': 's1'},
        ])
        ex_exact = self._make_mock_execution(10006, [
            {'execution_id': 10006, 'success': False,
             'error_msg': 'Template match failed', 'node_id': 's1'},
        ])

        matches = _search_similar_errors_via_jsonl(
            'Template match failed',
            executions=[ex_partial, ex_diff, ex_exact],
        )
        sims = [m['similarity'] for m in matches]
        self.assertEqual(sims, sorted(sims, reverse=True))
        # Exact match should be the top hit.
        self.assertEqual(matches[0]['error'], 'Template match failed')
        self.assertEqual(matches[0]['execution_id'], 10006)

    def test_top_k_caps_result_count(self):
        """top_k=2 must return at most 2 matches even if 5 exist."""
        executions = [
            self._make_mock_execution(10007 + i, [
                {'execution_id': 10007 + i, 'success': False,
                 'error_msg': 'Template match failed',
                 'node_id': 's1', 'node_type': 'template_match'},
            ])
            for i in range(5)
        ]

        matches = _search_similar_errors_via_jsonl(
            'Template match failed', executions=executions, top_k=2,
        )
        self.assertEqual(len(matches), 2)

    def test_rerank_correctness(self):
        """Rerank correctness: threshold + top_k + descending sort.

        Given multiple candidate executions with varying error messages,
        the function must:
        1. Only include matches with similarity > threshold.
        2. Sort matches by similarity descending.
        3. Return at most top_k matches.
        """
        # Create executions with different error messages → different similarities
        ex_high = self._make_mock_execution(10020, [
            {'execution_id': 10020, 'success': False,
             'error_msg': 'Template match failed: btn.png', 'node_id': 's1',
        }])
        ex_medium = self._make_mock_execution(10021, [
            {'execution_id': 10021, 'success': False,
             'error_msg': 'Template match failed partial', 'node_id': 's1',
        }])
        ex_low = self._make_mock_execution(10022, [
            {'execution_id': 10022, 'success': False,
             'error_msg': 'Some totally different error', 'node_id': 's1',
        }])
        executions = [ex_high, ex_medium, ex_low]

        # similarity_threshold=0.5 should include high and medium (both >0.5),
        # exclude low (<0.5); top_k=1 returns only the best match. Note the
        # prefix-match "partial" error ranks highest (SequenceMatcher ratio on
        # a shared prefix) — assert behaviour, not a specific id.
        matches = _search_similar_errors_via_jsonl(
            'Template match failed', executions=executions, similarity_threshold=0.5, top_k=1,
        )
        self.assertEqual(len(matches), 1)
        self.assertIn(matches[0]['execution_id'], (10020, 10021))
        # Verify similarity descending order when multiple pass threshold
        matches2 = _search_similar_errors_via_jsonl(
            'Template match failed', executions=executions, similarity_threshold=0.3,
        )
        sims = [m['similarity'] for m in matches2]
        self.assertEqual(sims, sorted(sims, reverse=True))
        # low doc ("Some totally different error") scores < 0.3 → filtered out
        self.assertEqual(len(matches2), 2)

    def test_match_dict_has_expected_fields(self):
        """Each match must include all fields spec §7.3.2 lists."""
        mock_ex = self._make_mock_execution(10010, [
            {'execution_id': 10010, 'success': False,
             'error_msg': 'Template match failed: btn.png',
             'node_id': 'match_btn', 'node_type': 'template_match',
             'error_code': 'TEMPLATE_NOT_FOUND',
             'timestamp': '2026-07-26T10:00:00+08:00'},
        ])

        matches = _search_similar_errors_via_jsonl(
            'Template match failed', executions=[mock_ex],
        )
        self.assertEqual(len(matches), 1)
        m = matches[0]
        for field in ('execution_id', 'error', 'similarity', 'jsonl_path',
                      'node_id', 'node_type', 'error_code', 'timestamp'):
            self.assertIn(field, m, f'missing field: {field}')
        self.assertEqual(m['execution_id'], 10010)
        self.assertEqual(m['node_id'], 'match_btn')
        self.assertEqual(m['node_type'], 'template_match')
        self.assertEqual(m['error_code'], 'TEMPLATE_NOT_FOUND')
        self.assertEqual(m['timestamp'], '2026-07-26T10:00:00+08:00')
        self.assertIsInstance(m['similarity'], float)
        self.assertGreater(m['similarity'], 0.5)

    def test_corrupted_jsonl_files_skipped(self):
        """One corrupted JSONL file should not block scanning others."""
        # File 1: corrupted (not JSON at all).
        bad_path = os.path.join(self._jsonl_dir, '10011.jsonl')
        with open(bad_path, 'w', encoding='utf-8') as f:
            f.write('this is not json\n')
        bad_ex = MagicMock()
        bad_ex.id = 10011
        bad_ex.execution_snapshot = {'structured_log_path': bad_path}

        # File 2: valid JSONL with a matching error.
        good_ex = self._make_mock_execution(10012, [
            {'execution_id': 10012, 'success': False,
             'error_msg': 'Template match failed in second file',
             'node_id': 's1'},
        ])

        matches = _search_similar_errors_via_jsonl(
            'Template match failed', executions=[bad_ex, good_ex],
        )
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0]['execution_id'], 10012)

    def test_always_uses_taskexecution_pk_not_agent_uuid(self):
        """execution_id must be TaskExecution.pk (int), not the JSONL's agent UUID12.

        JSONL events contain ``execution_id`` = agent's UUID12 string (e.g.
        "exec-abc123def456"), but callers (get_execution_detail) expect the
        DB pk (int). Verify we always return ex.id, regardless of whether
        the JSONL event has an execution_id field.
        """
        # Event WITH agent UUID12 execution_id — must still return TaskExecution.pk.
        mock_ex = self._make_mock_execution(10014, [
            {'execution_id': 'exec-abc123def456', 'success': False,
             'error_msg': 'Template match failed with agent uuid',
             'node_id': 's1', 'node_type': 'template_match'},
        ])

        matches = _search_similar_errors_via_jsonl(
            'Template match failed', executions=[mock_ex],
        )
        self.assertEqual(len(matches), 1)
        # Must be int (TaskExecution.pk), not str (agent UUID12).
        self.assertEqual(matches[0]['execution_id'], 10014)
        self.assertIsInstance(matches[0]['execution_id'], int)

        # Event WITHOUT execution_id — also returns TaskExecution.pk.
        mock_ex2 = self._make_mock_execution(10015, [
            {'success': False,
             'error_msg': 'Template match failed no event id',
             'node_id': 's1', 'node_type': 'template_match'},
        ])
        matches2 = _search_similar_errors_via_jsonl(
            'Template match failed', executions=[mock_ex2],
        )
        self.assertEqual(matches2[0]['execution_id'], 10015)
        self.assertIsInstance(matches2[0]['execution_id'], int)

    def test_unicode_error_messages_handled(self):
        """Chinese / non-ASCII error_msg must round-trip correctly.

        Note: difflib.SequenceMatcher uses code-point-level matching,
        so a short Chinese query against a longer Chinese error_msg
        can fall below the default 0.5 threshold (e.g. '模板匹配失败'
        vs '模板匹配失败: 找不到 btn.png' = 0.48). Use a query long
        enough to clear the threshold.
        """
        mock_ex = self._make_mock_execution(10013, [
            {'execution_id': 10013, 'success': False,
             'error_msg': '模板匹配失败: 找不到 btn.png',
             'node_id': 's1', 'node_type': 'template_match'},
        ])

        # Use the full error_msg as query → similarity 1.0.
        matches = _search_similar_errors_via_jsonl(
            '模板匹配失败: 找不到 btn.png', executions=[mock_ex],
        )
        self.assertEqual(len(matches), 1)
        self.assertIn('btn.png', matches[0]['error'])

        # A longer partial query (12 chars vs 19) clears 0.5: ratio ≈ 0.69.
        matches = _search_similar_errors_via_jsonl(
            '模板匹配失败: 找不到', executions=[mock_ex],
        )
        self.assertEqual(len(matches), 1)
