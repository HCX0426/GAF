"""Agent 工具层输出类测试（装饰器接口 / 异常隔离 / 截图 / 结构化日志 / 文本相似度）。

从 ``test_agent.py`` 按被测单元拆出（TD-437）: 只搬代码, 断言未改。
"""
import json
import os
import tempfile
from unittest.mock import patch

import pytest
from django.db import OperationalError
from django.test import TestCase

from gaf_ai.agent.tools import (
    get_execution_detail,
    get_execution_steps,
    get_screenshot_base64,
    get_structured_log,
    get_task_config,
    search_similar_errors,
    text_similarity,
)
from gaf_ai.tests.agent_test_helpers import _make_execution, _make_step, _make_task

pytestmark = pytest.mark.unit

# ── Tool decorator interface tests ──────────────────────────────
class ToolDecoratorInterfaceTest(TestCase):
    """Verify the @tool decorator metadata is correctly set up.

    LangChain @tool decorator wraps functions in StructuredTool objects
    with .name, .description, .args_schema properties. These tests verify
    the wrapping didn't break anything.
    """

    def test_all_tools_have_names(self):
        for tool_obj in [get_execution_detail, get_execution_steps,
                         search_similar_errors, get_task_config,
                         get_screenshot_base64, get_structured_log]:
            self.assertIsNotNone(tool_obj.name, f'{tool_obj} has no name')
            self.assertIsInstance(tool_obj.name, str)

    def test_all_tools_have_descriptions(self):
        for tool_obj in [get_execution_detail, get_execution_steps,
                         search_similar_errors, get_task_config,
                         get_screenshot_base64, get_structured_log]:
            self.assertIsNotNone(tool_obj.description)
            self.assertIsInstance(tool_obj.description, str)
            self.assertTrue(len(tool_obj.description) > 10,
                            f'{tool_obj.name} description too short')

    def test_tool_names_match_function_names(self):
        """The @tool decorator should use the function name as the tool name."""
        self.assertEqual(get_execution_detail.name, 'get_execution_detail')
        self.assertEqual(get_execution_steps.name, 'get_execution_steps')
        self.assertEqual(search_similar_errors.name, 'search_similar_errors')
        self.assertEqual(get_task_config.name, 'get_task_config')
        self.assertEqual(get_screenshot_base64.name, 'get_screenshot_base64')
        self.assertEqual(get_structured_log.name, 'get_structured_log')

    def test_tools_are_callable_via_invoke(self):
        """Each tool should be callable via .invoke() with dict args."""
        task = _make_task()
        ex = _make_execution(task)

        # Should not raise
        result = get_execution_detail.invoke({'execution_id': ex.id})
        self.assertIsInstance(result, str)

        result = get_execution_steps.invoke({'execution_id': ex.id})
        self.assertIsInstance(result, str)

        result = search_similar_errors.invoke({'error_text': 'test error xyz'})
        self.assertIsInstance(result, str)

        result = get_task_config.invoke({'task_id': task.id})
        self.assertIsInstance(result, str)

        result = get_screenshot_base64.invoke({
            'execution_id': ex.id, 'raw': False,
        })
        self.assertIsInstance(result, str)

        result = get_structured_log.invoke({'execution_id': ex.id})
        self.assertIsInstance(result, str)


# ── Exception isolation tests (S5 Task A2 / P2-3) ──────────────
class ToolExceptionIsolationTest(TestCase):
    """Verify each @tool returns a JSON error envelope on unexpected exceptions.

    P2-3 contract: a tool that raises an unhandled exception would crash the
    ReAct loop. Each @tool is wrapped in a top-level try/except that returns
    ``{"error": "...", "tool": "<name>"}`` instead. These tests force the
    underlying DB query to raise OperationalError and assert the tool result
    is a JSON error string — never a propagated exception.
    """

    def _assert_error_envelope(self, result_str: str, expected_tool: str):
        """Helper: parse the tool result and assert it is an error envelope.

        Args:
            result_str: The string returned by the @tool.
            expected_tool: The expected ``tool`` field in the error envelope.
        """
        self.assertIsInstance(result_str, str)
        result = json.loads(result_str)
        self.assertIn('error', result)
        self.assertIn('Tool execution failed', result['error'])
        self.assertEqual(result.get('tool'), expected_tool)

    def test_get_execution_detail_returns_error_on_db_failure(self):
        """Mock TaskExecution.objects.get to raise OperationalError → JSON error."""
        with patch('tasks.models.TaskExecution.objects') as mock_objects:
            mock_objects.select_related.return_value.get.side_effect = OperationalError(
                'DB connection lost'
            )
            result = get_execution_detail.invoke({'execution_id': 1})
        self._assert_error_envelope(result, 'get_execution_detail')

    def test_get_execution_steps_returns_error_on_db_failure(self):
        """Mock ExecutionStep.objects.filter to raise OperationalError → JSON error."""
        with patch('tasks.models.ExecutionStep.objects') as mock_objects:
            mock_objects.filter.side_effect = OperationalError('DB connection lost')
            result = get_execution_steps.invoke({'execution_id': 1})
        self._assert_error_envelope(result, 'get_execution_steps')

    def test_search_similar_errors_returns_error_on_unexpected_failure(self):
        """Force _rag_search_errors AND _search_similar_errors_via_jsonl to raise → JSON error.

        The RAG helper already swallows its own exceptions internally (returns
        []), so to exercise the outer isolation we patch the JSONL fallback
        helper to raise. The outer try/except must catch it and return an
        error envelope.
        """
        with patch('gaf_ai.agent.tools._rag_search_errors', return_value=[]), \
             patch(
                 'gaf_ai.agent.tools._search_similar_errors_via_jsonl',
                 side_effect=OperationalError('archive read failure'),
             ):
            result = search_similar_errors.invoke({'error_text': 'some error text'})
        self._assert_error_envelope(result, 'search_similar_errors')

    def test_get_task_config_returns_error_on_db_failure(self):
        """Mock Task.objects.get to raise OperationalError → JSON error."""
        with patch('tasks.models.Task.objects') as mock_objects:
            mock_objects.get.side_effect = OperationalError('DB connection lost')
            result = get_task_config.invoke({'task_id': 1})
        self._assert_error_envelope(result, 'get_task_config')


# ── get_screenshot_base64 tests (spec §7.2.1) ──────────────────
class GetScreenshotBase64Test(TestCase):
    """Tests for get_screenshot_base64 @tool.

    Verifies:
      - execution/step lookup (incl. auto-pick first failed step)
      - raw=True path: reads raw_screenshot_path from JSONL
      - raw=False path: reads ExecutionStep.screenshot_path
      - 5MB cap + missing-file handling
      - error envelopes never crash the ReAct loop
    """

    def test_nonexistent_execution_returns_error(self):
        result_str = get_screenshot_base64.invoke({'execution_id': 999999})
        result = json.loads(result_str)
        self.assertIn('error', result)
        self.assertIn('not found', result['error'])
        self.assertEqual(result['tool'], 'get_screenshot_base64')

    def test_explicit_step_not_found_returns_error(self):
        task = _make_task()
        ex = _make_execution(task)
        result_str = get_screenshot_base64.invoke({
            'execution_id': ex.id, 'step_index': 42, 'raw': False,
        })
        result = json.loads(result_str)
        self.assertIn('error', result)
        self.assertIn('Step #42', result['error'])

    def test_no_failed_step_returns_error_with_hint(self):
        """When step_index omitted and no failed step exists, surface a clear error."""
        task = _make_task()
        ex = _make_execution(task, status='success')
        _make_step(ex, index=0, status='success')

        result_str = get_screenshot_base64.invoke({'execution_id': ex.id})
        result = json.loads(result_str)
        self.assertIn('error', result)
        self.assertIn('No failed step', result['error'])
        self.assertIn('step_index', result['error'])

    def test_raw_false_reads_annotated_png_from_step(self):
        """raw=False should read ExecutionStep.screenshot_path and return base64."""
        task = _make_task()
        ex = _make_execution(task)
        # Create a small PNG file
        with tempfile.NamedTemporaryFile(suffix='.png', delete=False) as f:
            f.write(b'\x89PNG\r\n\x1a\n' + b'\x00' * 100)
            png_path = f.name
        try:
            _make_step(
                ex, index=0, status='failed',
                screenshot_path=png_path, error_message='no match',
            )
            result_str = get_screenshot_base64.invoke({
                'execution_id': ex.id, 'raw': False,
            })
            result = json.loads(result_str)
            self.assertNotIn('error', result, f'got error: {result}')
            self.assertEqual(result['format'], 'png')
            self.assertEqual(result['path'], png_path)
            self.assertEqual(result['size_bytes'], 108)
            # base64 should decode back to the original bytes
            import base64 as b64
            decoded = b64.b64decode(result['base64'])
            self.assertTrue(decoded.startswith(b'\x89PNG'))
        finally:
            os.unlink(png_path)

    def test_raw_false_missing_screenshot_path_returns_error(self):
        """raw=False with empty screenshot_path → error envelope."""
        task = _make_task()
        ex = _make_execution(task)
        _make_step(ex, index=0, status='failed', screenshot_path='')
        result_str = get_screenshot_base64.invoke({
            'execution_id': ex.id, 'raw': False,
        })
        result = json.loads(result_str)
        self.assertIn('error', result)
        self.assertIn('No screenshot_path', result['error'])

    def test_raw_false_file_not_found_returns_error(self):
        """screenshot_path points to missing file → error envelope with path."""
        task = _make_task()
        ex = _make_execution(task)
        _make_step(
            ex, index=0, status='failed',
            screenshot_path='/nonexistent/path.png',
        )
        result_str = get_screenshot_base64.invoke({
            'execution_id': ex.id, 'raw': False,
        })
        result = json.loads(result_str)
        self.assertIn('error', result)
        self.assertIn('not found', result['error'])
        self.assertEqual(result['path'], '/nonexistent/path.png')

    def test_raw_true_no_snapshot_returns_error_with_fallback_hint(self):
        """raw=True but execution_snapshot has no structured_log_path → fallback hint."""
        task = _make_task()
        ex = _make_execution(task, status='failed')
        _make_step(ex, index=0, status='failed', screenshot_path='/x.png')

        result_str = get_screenshot_base64.invoke({
            'execution_id': ex.id, 'raw': True,
        })
        result = json.loads(result_str)
        # No JSONL available → raw_screenshot_path lookup returns ''
        # → tool returns error with fallback_hint
        self.assertIn('error', result)
        self.assertEqual(
            result.get('fallback_hint'),
            'call again with raw=False to get annotated PNG',
        )

    def test_raw_true_reads_raw_screenshot_path_from_jsonl(self):
        """raw=True should parse JSONL and return the raw_screenshot_path file."""
        task = _make_task()
        ex = _make_execution(task, status='failed')

        # Create raw JPEG + JSONL file
        with tempfile.NamedTemporaryFile(suffix='.jpg', delete=False) as f:
            f.write(b'\xff\xd8\xff\xe0' + b'\x00' * 50)
            jpg_path = f.name
        with tempfile.NamedTemporaryFile(
            suffix='.jsonl', delete=False, mode='w', encoding='utf-8',
        ) as f:
            f.write(json.dumps({
                'step_index': 0,
                'node_type': 'template_match',
                'raw_screenshot_path': jpg_path,
                'screenshot_path': '/annotated.png',
                'success': False,
            }) + '\n')
            jsonl_path = f.name
        try:
            ex.execution_snapshot = {'structured_log_path': jsonl_path}
            ex.save()
            _make_step(ex, index=0, status='failed', screenshot_path='/annotated.png')

            result_str = get_screenshot_base64.invoke({
                'execution_id': ex.id, 'raw': True,
            })
            result = json.loads(result_str)
            self.assertNotIn('error', result, f'got error: {result}')
            self.assertEqual(result['format'], 'jpeg')
            self.assertEqual(result['path'], jpg_path)
            self.assertEqual(result['size_bytes'], 54)
        finally:
            os.unlink(jpg_path)
            os.unlink(jsonl_path)

    def test_raw_true_step_without_raw_in_jsonl_returns_fallback_hint(self):
        """raw=True but JSONL has no raw_screenshot_path for this step → hint."""
        task = _make_task()
        ex = _make_execution(task, status='failed')
        with tempfile.NamedTemporaryFile(
            suffix='.jsonl', delete=False, mode='w', encoding='utf-8',
        ) as f:
            # Entry has no raw_screenshot_path (action node, e.g. click)
            f.write(json.dumps({
                'step_index': 0,
                'node_type': 'click',
                'screenshot_path': '/annotated.png',
                'success': False,
            }) + '\n')
            jsonl_path = f.name
        try:
            ex.execution_snapshot = {'structured_log_path': jsonl_path}
            ex.save()
            _make_step(ex, index=0, status='failed', screenshot_path='/annotated.png')

            result_str = get_screenshot_base64.invoke({
                'execution_id': ex.id, 'raw': True,
            })
            result = json.loads(result_str)
            self.assertIn('error', result)
            self.assertIn('raw_screenshot_path', result['error'])
            self.assertEqual(
                result.get('fallback_hint'),
                'call again with raw=False to get annotated PNG',
            )
        finally:
            os.unlink(jsonl_path)

    def test_file_over_5mb_returns_too_large_error(self):
        """Files >5MB should be rejected to protect LLM context."""
        task = _make_task()
        ex = _make_execution(task)
        # 6MB of zeros
        with tempfile.NamedTemporaryFile(suffix='.png', delete=False) as f:
            f.write(b'\x89PNG\r\n\x1a\n' + b'\x00' * (6 * 1024 * 1024))
            big_path = f.name
        try:
            _make_step(
                ex, index=0, status='failed',
                screenshot_path=big_path, error_message='fail',
            )
            result_str = get_screenshot_base64.invoke({
                'execution_id': ex.id, 'raw': False,
            })
            result = json.loads(result_str)
            self.assertIn('error', result)
            self.assertIn('too large', result['error'])
            self.assertGreater(result['size_bytes'], 5 * 1024 * 1024)
        finally:
            os.unlink(big_path)

    def test_auto_picks_first_failed_step_when_step_index_omitted(self):
        """When step_index omitted, tool auto-selects the first failed step."""
        task = _make_task()
        ex = _make_execution(task)
        # Step 0 success, step 1 failed (target), step 2 failed (later)
        with tempfile.NamedTemporaryFile(suffix='.png', delete=False) as f:
            f.write(b'\x89PNG\r\n\x1a\n' + b'\x00' * 100)
            png_path = f.name
        try:
            _make_step(ex, index=0, status='success', screenshot_path='')
            _make_step(
                ex, index=1, status='failed',
                screenshot_path=png_path, error_message='fail-1',
                step_name='template_match_step',
            )
            _make_step(
                ex, index=2, status='failed',
                screenshot_path='/other.png', error_message='fail-2',
            )
            result_str = get_screenshot_base64.invoke({
                'execution_id': ex.id, 'raw': False,
            })
            result = json.loads(result_str)
            self.assertNotIn('error', result, f'got error: {result}')
            self.assertEqual(result['step_index'], 1)
            self.assertEqual(result['step_name'], 'template_match_step')
        finally:
            os.unlink(png_path)


# ── get_structured_log tests (spec §7.3.1) ─────────────────────
class GetStructuredLogTest(TestCase):
    """Tests for get_structured_log @tool.

    Verifies JSONL parsing, failed/successful step separation,
    optional field extraction (confidence/threshold/error_code/
    raw_screenshot_path), and graceful degradation when the JSONL
    file is missing/unreachable.
    """

    def test_nonexistent_execution_returns_error(self):
        result_str = get_structured_log.invoke({'execution_id': 999999})
        result = json.loads(result_str)
        self.assertIn('error', result)
        self.assertIn('not found', result['error'])
        self.assertEqual(result['tool'], 'get_structured_log')

    def test_no_structured_log_path_returns_error_with_hint(self):
        """When execution_snapshot lacks structured_log_path → hint to fall back."""
        task = _make_task()
        ex = _make_execution(task)
        ex.execution_snapshot = {}
        ex.save()

        result_str = get_structured_log.invoke({'execution_id': ex.id})
        result = json.loads(result_str)
        self.assertIn('error', result)
        self.assertIn('structured_log_path', result['error'])
        self.assertEqual(
            result.get('hint'),
            'fall back to get_execution_steps for SQL-based step data',
        )

    def test_jsonl_file_missing_returns_error_with_hint(self):
        """structured_log_path set but file does not exist → error + hint."""
        task = _make_task()
        ex = _make_execution(task)
        ex.execution_snapshot = {
            'structured_log_path': '/nonexistent/path.jsonl',
        }
        ex.save()

        result_str = get_structured_log.invoke({'execution_id': ex.id})
        result = json.loads(result_str)
        self.assertIn('error', result)
        self.assertIn('not found', result['error'])
        self.assertEqual(result['raw_log_path'], '/nonexistent/path.jsonl')
        self.assertIn('hint', result)

    def test_empty_jsonl_returns_error(self):
        """Empty JSONL file → error envelope (not a crash)."""
        task = _make_task()
        ex = _make_execution(task)
        with tempfile.NamedTemporaryFile(
            suffix='.jsonl', delete=False, mode='w', encoding='utf-8',
        ) as f:
            f.write('')  # empty
            jsonl_path = f.name
        try:
            ex.execution_snapshot = {'structured_log_path': jsonl_path}
            ex.save()

            result_str = get_structured_log.invoke({'execution_id': ex.id})
            result = json.loads(result_str)
            self.assertIn('error', result)
            self.assertIn('empty', result['error'])
        finally:
            os.unlink(jsonl_path)

    def test_parses_failed_and_successful_steps(self):
        """JSONL with mixed success/failure → structured summary."""
        task = _make_task()
        ex = _make_execution(task)
        with tempfile.NamedTemporaryFile(
            suffix='.jsonl', delete=False, mode='w', encoding='utf-8',
        ) as f:
            f.write(json.dumps({
                'step_index': 0, 'node_id': 'screenshot', 'node_type': 'screenshot',
                'success': True, 'elapsed_ms': 100.0,
            }) + '\n')
            f.write(json.dumps({
                'step_index': 1, 'node_id': 'match_btn', 'node_type': 'template_match',
                'success': True, 'elapsed_ms': 200.0,
                'confidence': 0.95, 'threshold': 0.8,
            }) + '\n')
            f.write(json.dumps({
                'step_index': 2, 'node_id': 'click_btn', 'node_type': 'click',
                'success': False, 'elapsed_ms': 50.0,
                'error_msg': 'SCREEN_UNCHANGED: click did not navigate',
                'error_code': 'SCREEN_UNCHANGED',
                'screenshot_path': '/debug/click_btn.png',
                'retry_count': 1,
            }) + '\n')
            jsonl_path = f.name
        try:
            ex.execution_snapshot = {'structured_log_path': jsonl_path}
            ex.save()

            result_str = get_structured_log.invoke({'execution_id': ex.id})
            result = json.loads(result_str)

            self.assertEqual(result['total_steps'], 3)
            self.assertEqual(result['failed_count'], 1)
            self.assertEqual(result['success_count'], 2)
            self.assertEqual(result['raw_log_path'], jsonl_path)

            # failed_steps has structured fields
            self.assertEqual(len(result['failed_steps']), 1)
            failed = result['failed_steps'][0]
            self.assertEqual(failed['step_index'], 2)
            self.assertEqual(failed['node_type'], 'click')
            self.assertEqual(failed['error_code'], 'SCREEN_UNCHANGED')
            self.assertEqual(failed['retry_count'], 1)
            self.assertEqual(failed['screenshot_path'], '/debug/click_btn.png')
            self.assertIn('SCREEN_UNCHANGED', failed['error_msg'])

            # successful_summary has both successful steps
            self.assertIn('step=0', result['successful_summary'])
            self.assertIn('screenshot', result['successful_summary'])
            self.assertIn('step=1', result['successful_summary'])
            self.assertIn('template_match', result['successful_summary'])

            # failed_detail is a non-empty human-readable string
            self.assertIn('step=2', result['failed_detail'])
            self.assertIn('click', result['failed_detail'])
            self.assertIn('error_code=SCREEN_UNCHANGED', result['failed_detail'])
        finally:
            os.unlink(jsonl_path)

    def test_failed_step_includes_optional_fields_when_present(self):
        """confidence/threshold/roi_physical/raw_screenshot_path in JSONL → in failed_steps."""
        task = _make_task()
        ex = _make_execution(task)
        with tempfile.NamedTemporaryFile(
            suffix='.jsonl', delete=False, mode='w', encoding='utf-8',
        ) as f:
            f.write(json.dumps({
                'step_index': 0, 'node_id': 'match', 'node_type': 'template_match',
                'success': False, 'elapsed_ms': 300.0,
                'confidence': 0.42, 'threshold': 0.8,
                'match_location': {'x': 960, 'y': 540},
                'roi_physical': [100, 100, 800, 600],
                'raw_screenshot_path': '/raw/match.jpg',
                'screenshot_path': '/ann/match.png',
                'error_code': 'LOW_CONFIDENCE',
                'error_msg': 'confidence 0.42 < threshold 0.8',
                'auto_heal_attempts': ['retry_with_threshold'],
            }) + '\n')
            jsonl_path = f.name
        try:
            ex.execution_snapshot = {'structured_log_path': jsonl_path}
            ex.save()

            result_str = get_structured_log.invoke({'execution_id': ex.id})
            result = json.loads(result_str)
            failed = result['failed_steps'][0]
            self.assertEqual(failed['confidence'], 0.42)
            self.assertEqual(failed['threshold'], 0.8)
            self.assertEqual(failed['match_location'], {'x': 960, 'y': 540})
            self.assertEqual(failed['roi_physical'], [100, 100, 800, 600])
            self.assertEqual(failed['raw_screenshot_path'], '/raw/match.jpg')
            self.assertEqual(failed['error_code'], 'LOW_CONFIDENCE')
            self.assertEqual(failed['auto_heal_attempts'], ['retry_with_threshold'])

            # failed_detail mentions confidence/threshold
            self.assertIn('confidence=0.42', result['failed_detail'])
            self.assertIn('threshold=0.8', result['failed_detail'])
            self.assertIn('error_code=LOW_CONFIDENCE', result['failed_detail'])
            self.assertIn('raw_screenshot=/raw/match.jpg', result['failed_detail'])
        finally:
            os.unlink(jsonl_path)

    def test_skips_invalid_json_lines(self):
        """Malformed JSON lines should be silently skipped, not crash."""
        task = _make_task()
        ex = _make_execution(task)
        with tempfile.NamedTemporaryFile(
            suffix='.jsonl', delete=False, mode='w', encoding='utf-8',
        ) as f:
            f.write('this is not json\n')
            f.write(json.dumps({
                'step_index': 0, 'node_id': 'ok', 'node_type': 'wait',
                'success': True, 'elapsed_ms': 100.0,
            }) + '\n')
            f.write('  \n')  # blank line
            jsonl_path = f.name
        try:
            ex.execution_snapshot = {'structured_log_path': jsonl_path}
            ex.save()

            result_str = get_structured_log.invoke({'execution_id': ex.id})
            result = json.loads(result_str)
            self.assertEqual(result['total_steps'], 1)
            self.assertEqual(result['success_count'], 1)
        finally:
            os.unlink(jsonl_path)


# ── text_similarity unit tests (spec §7.3.2 — 任务 4.6) ────────
class TextSimilarityTest(TestCase):
    """Pure-function tests for text_similarity (difflib-based).

    No Django DB, no settings, no I/O — just the SequenceMatcher
    wrapper. Verifies case-insensitivity, whitespace stripping,
    empty-string handling, and the [0.0, 1.0] range contract.
    """

    def test_identical_strings_return_1(self):
        self.assertEqual(text_similarity('hello', 'hello'), 1.0)

    def test_identical_after_normalization_returns_1(self):
        """Case-insensitive + whitespace-stripped identical → 1.0."""
        self.assertEqual(text_similarity('  Hello  ', 'HELLO'), 1.0)
        self.assertEqual(text_similarity('Template Match Failed',
                                        'template match failed'), 1.0)

    def test_completely_different_returns_low_score(self):
        """No common subsequences → ratio near 0.0."""
        sim = text_similarity('abc', 'xyz')
        self.assertLess(sim, 0.3)

    def test_empty_string_returns_zero(self):
        self.assertEqual(text_similarity('', 'something'), 0.0)
        self.assertEqual(text_similarity('something', ''), 0.0)
        self.assertEqual(text_similarity('', ''), 0.0)

    def test_none_like_input_returns_zero(self):
        """None should be treated like empty (defensive)."""
        self.assertEqual(text_similarity(None, 'x'), 0.0)
        self.assertEqual(text_similarity('x', None), 0.0)

    def test_partial_match_returns_intermediate_score(self):
        """Shared substrings should produce 0 < sim < 1."""
        sim = text_similarity(
            'Template match failed: btn.png not found',
            'Template match failed: icon.png not found',
        )
        self.assertGreater(sim, 0.5)
        self.assertLess(sim, 1.0)

    def test_returns_float_in_zero_one_range(self):
        """All similarities must be clamped to [0.0, 1.0]."""
        sim = text_similarity('a quick brown fox', 'a slow blue turtle')
        self.assertGreaterEqual(sim, 0.0)
        self.assertLessEqual(sim, 1.0)
