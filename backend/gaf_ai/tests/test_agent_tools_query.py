"""Agent 工具层查询类测试（执行详情 / 执行步骤 / 相似错误 / 任务配置）。

从 ``test_agent.py`` 按被测单元拆出（TD-437）: 只搬代码, 断言未改。
"""
import json
import os
import shutil
import tempfile
from datetime import timedelta
from unittest.mock import MagicMock, patch

import pytest
from django.test import TestCase
from django.utils import timezone

from gaf_ai.agent.tools import (
    get_execution_detail,
    get_execution_steps,
    get_task_config,
    search_similar_errors,
)
from gaf_ai.tests.agent_test_helpers import _make_execution, _make_step, _make_task
from tasks.models import TaskExecution

pytestmark = pytest.mark.unit

# ── get_execution_detail tests ──────────────────────────────────
class GetExecutionDetailTest(TestCase):
    """Tests for get_execution_detail @tool."""

    def test_existing_execution_returns_json(self):
        task = _make_task(name='MyTask')
        ex = _make_execution(task, status='failed', error_message='boom')

        # @tool wraps the function in a StructuredTool; .invoke() calls it.
        result_str = get_execution_detail.invoke({'execution_id': ex.id})
        result = json.loads(result_str)

        self.assertEqual(result['execution_id'], ex.id)
        self.assertEqual(result['task_name'], 'MyTask')
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(result['last_error'], 'boom')
        self.assertEqual(result['duration_seconds'], 300.0)

    def test_nonexistent_execution_returns_error_message(self):
        result = get_execution_detail.invoke({'execution_id': 999999})

        self.assertIn('not found', result)
        self.assertIn('999999', result)

    def test_execution_without_task_shows_unknown(self):
        """If task FK is null, task_name should be 'Unknown'."""
        ex = _make_execution(task=None, status='success')

        result_str = get_execution_detail.invoke({'execution_id': ex.id})
        result = json.loads(result_str)

        self.assertEqual(result['task_name'], 'Unknown')

    def test_execution_without_error_shows_none(self):
        """error_message null → 'last_error': None."""
        task = _make_task()
        ex = _make_execution(task, error_message='')

        result_str = get_execution_detail.invoke({'execution_id': ex.id})
        result = json.loads(result_str)

        self.assertIsNone(result['last_error'])


# ── get_execution_steps tests ───────────────────────────────────
class GetExecutionStepsTest(TestCase):
    """Tests for get_execution_steps @tool."""

    def test_execution_with_multiple_steps_returns_list(self):
        task = _make_task()
        ex = _make_execution(task)
        _make_step(ex, index=0, name='screenshot', status='success')
        _make_step(ex, index=1, name='template_match', status='failed',
                   error_message='not found')
        _make_step(ex, index=2, name='click', status='skipped')

        result_str = get_execution_steps.invoke({'execution_id': ex.id})
        result = json.loads(result_str)

        self.assertEqual(len(result), 3)
        self.assertEqual(result[0]['index'], 0)
        self.assertEqual(result[0]['name'], 'screenshot')
        self.assertEqual(result[1]['status'], 'failed')
        self.assertEqual(result[1]['error'], 'not found')
        self.assertEqual(result[2]['status'], 'skipped')

    def test_execution_with_no_steps_returns_message(self):
        task = _make_task()
        ex = _make_execution(task)

        result = get_execution_steps.invoke({'execution_id': ex.id})

        self.assertIn('no steps', result)
        self.assertIn(str(ex.id), result)

    def test_nonexistent_execution_returns_no_steps_message(self):
        """An execution that doesn't exist will have no steps (queryset empty)."""
        result = get_execution_steps.invoke({'execution_id': 999999})

        self.assertIn('no steps', result)

    def test_steps_ordered_by_step_index(self):
        """Steps should be returned in step_index order, not creation order."""
        task = _make_task()
        ex = _make_execution(task)
        # Create out of order
        _make_step(ex, index=2, name='third')
        _make_step(ex, index=0, name='first')
        _make_step(ex, index=1, name='second')

        result_str = get_execution_steps.invoke({'execution_id': ex.id})
        result = json.loads(result_str)

        self.assertEqual(result[0]['name'], 'first')
        self.assertEqual(result[1]['name'], 'second')
        self.assertEqual(result[2]['name'], 'third')

    def test_step_with_retry_count(self):
        task = _make_task()
        ex = _make_execution(task)
        _make_step(ex, index=0, name='retry_step', status='failed', retry_count=3)

        result_str = get_execution_steps.invoke({'execution_id': ex.id})
        result = json.loads(result_str)

        self.assertEqual(result[0]['retry_count'], 3)


# ── search_similar_errors tests (JSONL fallback path) ──────────
class SearchSimilarErrorsTest(TestCase):
    """Tests for search_similar_errors @tool — JSONL fallback path.

    spec §7.3.2 (任务 4.6, 2026-07-26 修正): SQL fallback replaced by
    JSONL log scan. The fallback queries
    ``TaskExecution.execution_snapshot['structured_log_path']`` for
    failed executions (default last 30 days) and reads the structured
    JSONL log at that path. Tests create real TaskExecution rows (with
    execution_snapshot.structured_log_path) + real JSONL files on disk,
    exercising the full data flow.

    These tests mock RAG to return [] so the JSONL fallback path is
    exercised in isolation. The RAG-primary path is covered by
    SearchSimilarErrorsRAGTest below.
    """

    def setUp(self):
        """Mock RAG to return empty + create temp dir for JSONL files."""
        fake_retriever = MagicMock()
        fake_retriever.search.return_value = []
        self._rag_patch = patch('gaf_ai.rag.get_rag_retriever', return_value=fake_retriever)
        self._rag_patch.start()

        # Temp dir for JSONL files (one per execution). The path is
        # stored in TaskExecution.execution_snapshot['structured_log_path']
        # — the fallback scans DB, not the filesystem, so we just need
        # a writable location.
        self._jsonl_dir = tempfile.mkdtemp(prefix='gaf_test_jsonl_')

    def tearDown(self):
        self._rag_patch.stop()
        shutil.rmtree(self._jsonl_dir, ignore_errors=True)

    def _make_failed_execution_with_jsonl(
        self, exec_id: int, events: list[dict], **exec_kwargs,
    ) -> TaskExecution:
        """Create a failed TaskExecution + write its structured.jsonl.

        Args:
            exec_id: Used as TaskExecution pk (must not clash with other
                tests in the same DB fixture — use unique values).
            events: List of dicts to serialize as JSONL lines.
            **exec_kwargs: Override default TaskExecution fields.

        Returns:
            The saved TaskExecution instance.
        """
        task = _make_task(name=f'Task for exec {exec_id}')
        # Write JSONL file: <jsonl_dir>/<exec_id>.jsonl
        jsonl_path = os.path.join(self._jsonl_dir, f'{exec_id}.jsonl')
        with open(jsonl_path, 'w', encoding='utf-8') as f:
            for evt in events:
                f.write(json.dumps(evt) + '\n')
        defaults = {
            'status': TaskExecution.Status.FAILED,
            'started_at': timezone.now() - timedelta(minutes=10),
            'completed_at': timezone.now() - timedelta(minutes=5),
            'duration': timedelta(seconds=300),
            'error_message': 'Template match failed',
            'execution_snapshot': {'structured_log_path': jsonl_path},
        }
        defaults.update(exec_kwargs)
        return _make_execution(task, **defaults)

    def test_finds_matching_errors_via_jsonl_fallback(self):
        """When RAG returns nothing, JSONL fallback finds matches."""
        self._make_failed_execution_with_jsonl(1001, [
            {'execution_id': 1001, 'success': False,
             'error_msg': 'Template match failed: btn.png not found',
             'node_id': 'match_btn', 'node_type': 'template_match',
             'error_code': 'TEMPLATE_NOT_FOUND', 'timestamp': '2026-07-26T10:00:00+08:00'},
        ])
        self._make_failed_execution_with_jsonl(1002, [
            {'execution_id': 1002, 'success': False,
             'error_msg': 'Template match failed: icon.png not found',
             'node_id': 'match_icon', 'node_type': 'template_match',
             'error_code': 'TEMPLATE_NOT_FOUND', 'timestamp': '2026-07-26T11:00:00+08:00'},
        ])

        result_str = search_similar_errors.invoke({'error_text': 'Template match failed'})
        result = json.loads(result_str)

        self.assertEqual(result['source'], 'jsonl_fallback')
        self.assertEqual(len(result['matches']), 2)
        for m in result['matches']:
            self.assertIn('Template match failed', m['error'])
            self.assertGreater(m['similarity'], 0.5)
            self.assertIn('jsonl_path', m)
            self.assertIn('node_type', m)

    def test_too_short_error_text_returns_message(self):
        result = search_similar_errors.invoke({'error_text': 'ab'})

        self.assertIn('too short', result)

    def test_empty_error_text_returns_message(self):
        result = search_similar_errors.invoke({'error_text': ''})

        self.assertIn('too short', result)

    def test_no_matches_returns_none_source(self):
        """When neither RAG nor JSONL finds matches, source is 'none'."""
        # Failed execution exists, but its error_msg is unrelated.
        self._make_failed_execution_with_jsonl(1001, [
            {'execution_id': 1001, 'success': False,
             'error_msg': 'completely unrelated error text xyz',
             'node_id': 's1', 'node_type': 'click'},
        ])

        result_str = search_similar_errors.invoke({'error_text': 'nonexistent_error_xyz123'})
        result = json.loads(result_str)

        self.assertEqual(result['source'], 'none')
        self.assertEqual(result['matches'], [])
        self.assertIn('No similar errors', result['message'])

    def test_searches_error_msg_field_in_jsonl(self):
        """The JSONL fallback scans error_msg field of failed events."""
        self._make_failed_execution_with_jsonl(2001, [
            {'execution_id': 2001, 'success': False,
             'error_msg': 'DB connection lost at startup',
             'node_id': 's1', 'node_type': 'init'},
        ])

        result_str = search_similar_errors.invoke({'error_text': 'DB connection'})
        result = json.loads(result_str)

        self.assertEqual(result['source'], 'jsonl_fallback')
        self.assertEqual(len(result['matches']), 1)
        self.assertIn('DB connection', result['matches'][0]['error'])

    def test_returns_at_most_10_results(self):
        """JSONL fallback caps matches at top_k=10."""
        # 15 failed executions each with one matching error.
        for i in range(15):
            self._make_failed_execution_with_jsonl(3000 + i, [
                {'execution_id': 3000 + i, 'success': False,
                 'error_msg': f'Template match failed #{i}',
                 'node_id': 's1', 'node_type': 'template_match'},
            ])

        result_str = search_similar_errors.invoke({'error_text': 'Template match failed'})
        result = json.loads(result_str)

        self.assertEqual(len(result['matches']), 10)
        # Verify sorted by similarity descending.
        sims = [m['similarity'] for m in result['matches']]
        self.assertEqual(sims, sorted(sims, reverse=True))

    def test_skips_successful_events(self):
        """JSONL fallback must only scan success=False events."""
        self._make_failed_execution_with_jsonl(4001, [
            {'execution_id': 4001, 'success': True,
             'error_msg': 'Template match failed',  # would match if scanned
             'node_id': 's1', 'node_type': 'template_match'},
        ])

        result_str = search_similar_errors.invoke({'error_text': 'Template match failed'})
        result = json.loads(result_str)

        self.assertEqual(result['source'], 'none')

    def test_corrupted_jsonl_lines_are_skipped(self):
        """Malformed JSON lines in JSONL must not crash the scan."""
        # Write a JSONL file with corrupted + valid lines.
        exec_id = 5001
        jsonl_path = os.path.join(self._jsonl_dir, f'{exec_id}.jsonl')
        with open(jsonl_path, 'w', encoding='utf-8') as f:
            f.write('this is not json\n')
            f.write('  \n')  # blank line
            f.write(json.dumps({
                'execution_id': exec_id, 'success': False,
                'error_msg': 'Template match failed after corruption',
                'node_id': 's1', 'node_type': 'template_match',
            }) + '\n')
        task = _make_task(name=f'Task for exec {exec_id}')
        _make_execution(
            task, status=TaskExecution.Status.FAILED,
            started_at=timezone.now() - timedelta(minutes=10),
            completed_at=timezone.now() - timedelta(minutes=5),
            duration=timedelta(seconds=300),
            error_message='Template match failed',
            execution_snapshot={'structured_log_path': jsonl_path},
        )

        result_str = search_similar_errors.invoke({'error_text': 'Template match failed'})
        result = json.loads(result_str)

        self.assertEqual(result['source'], 'jsonl_fallback')
        self.assertEqual(len(result['matches']), 1)
        self.assertIn('Template match failed', result['matches'][0]['error'])

    def test_skips_executions_without_structured_log_path(self):
        """Failed executions with no structured_log_path are skipped silently."""
        # Execution 1: no execution_snapshot.structured_log_path.
        task = _make_task(name='No snapshot task')
        _make_execution(
            task, status=TaskExecution.Status.FAILED,
            error_message='Template match failed',
            execution_snapshot={},  # no structured_log_path
        )
        # Execution 2: has structured_log_path, will be scanned.
        ex2 = self._make_failed_execution_with_jsonl(6002, [
            {'execution_id': 6002, 'success': False,
             'error_msg': 'Template match failed in second exec',
             'node_id': 's1', 'node_type': 'template_match'},
        ])

        result_str = search_similar_errors.invoke({'error_text': 'Template match failed'})
        result = json.loads(result_str)

        self.assertEqual(result['source'], 'jsonl_fallback')
        self.assertEqual(len(result['matches']), 1)
        # execution_id is TaskExecution.pk (DB auto-increment), not the
        # helper's exec_id arg (which is only used for file naming).
        self.assertEqual(result['matches'][0]['execution_id'], ex2.pk)

    def test_skips_executions_with_missing_jsonl_file(self):
        """Failed executions whose JSONL file is gone are skipped silently."""
        # Point structured_log_path at a path that does not exist.
        task = _make_task(name='Missing file task')
        _make_execution(
            task, status=TaskExecution.Status.FAILED,
            error_message='Template match failed',
            execution_snapshot={
                'structured_log_path': '/nonexistent/path/missing.jsonl',
            },
        )
        # Add a real matching execution to ensure scan continues.
        ex2 = self._make_failed_execution_with_jsonl(6004, [
            {'execution_id': 6004, 'success': False,
             'error_msg': 'Template match failed in real exec',
             'node_id': 's1', 'node_type': 'template_match'},
        ])

        result_str = search_similar_errors.invoke({'error_text': 'Template match failed'})
        result = json.loads(result_str)

        self.assertEqual(result['source'], 'jsonl_fallback')
        self.assertEqual(len(result['matches']), 1)
        # execution_id is TaskExecution.pk (DB auto-increment), not the
        # helper's exec_id arg (which is only used for file naming).
        self.assertEqual(result['matches'][0]['execution_id'], ex2.pk)

    def test_skips_non_failed_executions(self):
        """Only status=FAILED executions are scanned by default queryset."""
        # Successful execution with a matching error_msg — should be skipped.
        self._make_failed_execution_with_jsonl(
            6005,
            [{'execution_id': 6005, 'success': False,
              'error_msg': 'Template match failed', 'node_id': 's1'}],
            status=TaskExecution.Status.SUCCESS,  # override to success
        )

        result_str = search_similar_errors.invoke({'error_text': 'Template match failed'})
        result = json.loads(result_str)

        self.assertEqual(result['source'], 'none')


# ── search_similar_errors RAG path tests ────────────────────────
class SearchSimilarErrorsRAGTest(TestCase):
    """Tests for the RAG-primary path of search_similar_errors.

    Mocks ai.rag.get_rag_retriever to control whether RAG returns
    matches, empty list, or raises — verifying the fallback contract.
    """

    def setUp(self):
        self._jsonl_dir = tempfile.mkdtemp(prefix='gaf_test_rag_jsonl_')

    def tearDown(self):
        shutil.rmtree(self._jsonl_dir, ignore_errors=True)

    def _mock_rag(self, docs):
        """Patch ai.rag.get_rag_retriever to return a fake retriever yielding `docs`.

        Mocks both ``search`` and ``search_reranked`` since
        ``_rag_search_errors`` prefers the Phase-3 reranked path when present.
        """
        fake_retriever = MagicMock()
        fake_retriever.search.return_value = docs
        fake_retriever.search_reranked.return_value = docs
        return patch('gaf_ai.rag.get_rag_retriever', return_value=fake_retriever)

    def _make_failed_execution_with_jsonl(self, exec_id, events):
        """Create a failed TaskExecution + JSONL file (data flow helper)."""
        jsonl_path = os.path.join(self._jsonl_dir, f'{exec_id}.jsonl')
        with open(jsonl_path, 'w', encoding='utf-8') as f:
            for evt in events:
                f.write(json.dumps(evt) + '\n')
        task = _make_task(name=f'Task for exec {exec_id}')
        _make_execution(
            task, status=TaskExecution.Status.FAILED,
            started_at=timezone.now() - timedelta(minutes=10),
            completed_at=timezone.now() - timedelta(minutes=5),
            duration=timedelta(seconds=300),
            error_message='Template match failed',
            execution_snapshot={'structured_log_path': jsonl_path},
        )

    def test_rag_returns_matches_uses_rag_source(self):
        """When RAG returns matches, source='rag' and JSONL is not scanned."""
        docs = [
            {'content': 'def foo(): ...', 'filepath': '/a/b.py', 'filename': 'b.py', 'type': 'code', 'score': 0.1},
            {'content': 'Q: how to fix X', 'filepath': '', 'filename': '', 'type': 'qa_history', 'score': 0.3},
        ]

        with self._mock_rag(docs):
            result_str = search_similar_errors.invoke({'error_text': 'Template match failed'})
        result = json.loads(result_str)

        self.assertEqual(result['source'], 'rag')
        self.assertEqual(len(result['matches']), 2)
        self.assertEqual(result['matches'][0]['filepath'], '/a/b.py')
        self.assertEqual(result['matches'][1]['type'], 'qa_history')

    def test_rag_returns_empty_falls_back_to_jsonl(self):
        """When RAG returns [], source='jsonl_fallback' with archive matches."""
        self._make_failed_execution_with_jsonl(7001, [
            {'execution_id': 7001, 'success': False,
             'error_msg': 'Template match failed: btn.png not found',
             'node_id': 's1', 'node_type': 'template_match'},
        ])

        with self._mock_rag([]):
            result_str = search_similar_errors.invoke({'error_text': 'Template match failed'})
        result = json.loads(result_str)

        self.assertEqual(result['source'], 'jsonl_fallback')
        self.assertEqual(len(result['matches']), 1)
        self.assertIn('Template match failed', result['matches'][0]['error'])

    def test_rag_raises_falls_back_to_jsonl(self):
        """When RAG raises an exception, source='jsonl_fallback' (never block)."""
        self._make_failed_execution_with_jsonl(8001, [
            {'execution_id': 8001, 'success': False,
             'error_msg': 'Template match failed: icon.png',
             'node_id': 's1', 'node_type': 'template_match'},
        ])
        fake_retriever = MagicMock()
        fake_retriever.search.side_effect = RuntimeError('chromadb down')
        with patch('gaf_ai.rag.get_rag_retriever', return_value=fake_retriever):
            result_str = search_similar_errors.invoke({'error_text': 'Template match failed'})
        result = json.loads(result_str)

        self.assertEqual(result['source'], 'jsonl_fallback')
        self.assertEqual(len(result['matches']), 1)

    def test_rag_empty_and_jsonl_empty_returns_none_source(self):
        """When both RAG and JSONL return nothing, source='none'."""
        with self._mock_rag([]):
            result_str = search_similar_errors.invoke({'error_text': 'unique_error_xyz'})
        result = json.loads(result_str)

        self.assertEqual(result['source'], 'none')
        self.assertEqual(result['matches'], [])


# ── get_task_config tests ───────────────────────────────────────
class GetTaskConfigTest(TestCase):
    """Tests for get_task_config @tool."""

    def test_existing_task_returns_json(self):
        task = _make_task(
            name='MyPipeline',
            description='A test pipeline',
            execution_mode='pipeline',
            params_config={'retry': True},
            # spec-2026-07-27-execution-path-unification: task_definition
            # 使用 pipeline schema ({nodes: [{node_type, ...}]}), chain schema
            # ({steps: [{action, ...}]}) 已废弃.
            task_definition={'nodes': [{'id': 'step1', 'name': 'step1', 'node_type': 'click'}]},
        )

        result_str = get_task_config.invoke({'task_id': task.id})
        result = json.loads(result_str)

        self.assertEqual(result['task_id'], task.id)
        self.assertEqual(result['task_name'], 'MyPipeline')
        self.assertEqual(result['description'], 'A test pipeline')
        # S3 P3: use real Task fields (execution_mode / task_definition /
        # params_config) instead of nonexistent task_type / pipeline_config
        self.assertEqual(result['execution_mode'], 'pipeline')
        self.assertEqual(result['params_config'], {'retry': True})
        self.assertEqual(
            result['task_definition'],
            {'nodes': [{'id': 'step1', 'name': 'step1', 'node_type': 'click'}]},
        )

    def test_nonexistent_task_returns_error_message(self):
        result = get_task_config.invoke({'task_id': 999999})

        self.assertIn('not found', result)
        self.assertIn('999999', result)

    def test_disabled_task_shows_is_enabled_false(self):
        task = _make_task(name='Disabled', is_enabled=False)

        result_str = get_task_config.invoke({'task_id': task.id})
        result = json.loads(result_str)

        self.assertFalse(result['is_enabled'])
