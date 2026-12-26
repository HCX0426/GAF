"""Agent 推理步骤 / 消息序列化 / 结果解析 / evidence 校验的纯函数测试。

从 ``test_agent.py`` 按被测单元拆出（TD-437）: 只搬代码, 断言未改。
"""
import json

import pytest
from django.test import SimpleTestCase

from gaf_ai.tasks import (
    _extract_reasoning_steps,
    _parse_agent_result,
    _serialize_messages,
    _verify_evidence,
)
from gaf_ai.tests.agent_test_helpers import (
    _make_reasoning_ai_message,
    _make_reasoning_tool_message,
)

pytestmark = pytest.mark.unit

# ── _extract_reasoning_steps tests ──────────────────────────────
class ExtractReasoningStepsTest(SimpleTestCase):
    """Tests for _extract_reasoning_steps()."""

    def test_empty_messages_returns_empty_list(self):
        self.assertEqual(_extract_reasoning_steps([]), [])

    def test_final_answer_only(self):
        """AIMessage with no tool_calls and no pending → single thought step."""
        msg = _make_reasoning_ai_message(content='Final analysis: all good', tool_calls=[])
        steps = _extract_reasoning_steps([msg])

        self.assertEqual(len(steps), 1)
        self.assertEqual(steps[0]['thought'], 'Final analysis: all good')
        self.assertIsNone(steps[0]['action'])
        self.assertIsNone(steps[0]['action_input'])
        self.assertIsNone(steps[0]['observation'])

    def test_single_tool_call_paired_with_tool_message(self):
        """AIMessage(tool_calls=[X]) → ToolMessage → 1 step with action+observation."""
        ai = _make_reasoning_ai_message(
            content='I need to check the execution',
            tool_calls=[{'name': 'get_execution_detail', 'args': {'execution_id': 63}, 'id': 'call_1'}],
        )
        tool = _make_reasoning_tool_message(content='Execution 63: failed', tool_call_id='call_1')

        steps = _extract_reasoning_steps([ai, tool])

        self.assertEqual(len(steps), 1)
        self.assertEqual(steps[0]['thought'], 'I need to check the execution')
        self.assertEqual(steps[0]['action'], 'get_execution_detail')
        self.assertEqual(steps[0]['action_input'], {'execution_id': 63})
        self.assertEqual(steps[0]['observation'], 'Execution 63: failed')

    def test_multi_step_react_chain(self):
        """Full ReAct: AI(tool) → Tool → AI(tool) → Tool → AI(final) → 3 steps."""
        ai1 = _make_reasoning_ai_message(
            content='Step 1: get execution detail',
            tool_calls=[{'name': 'get_execution_detail', 'args': {'execution_id': 63}, 'id': 'c1'}],
        )
        tool1 = _make_reasoning_tool_message(content='detail result', tool_call_id='c1')
        ai2 = _make_reasoning_ai_message(
            content='Step 2: search similar errors',
            tool_calls=[{'name': 'search_similar_errors', 'args': {'error_text': 'fail'}, 'id': 'c2'}],
        )
        tool2 = _make_reasoning_tool_message(content='found 4 similar', tool_call_id='c2')
        ai3 = _make_reasoning_ai_message(content='Final summary here', tool_calls=[])

        steps = _extract_reasoning_steps([ai1, tool1, ai2, tool2, ai3])

        self.assertEqual(len(steps), 3)
        self.assertEqual(steps[0]['action'], 'get_execution_detail')
        self.assertEqual(steps[0]['observation'], 'detail result')
        self.assertEqual(steps[1]['action'], 'search_similar_errors')
        self.assertEqual(steps[1]['observation'], 'found 4 similar')
        # The final AI message (no tool_calls, no pending) becomes a thought-only step.
        self.assertEqual(steps[2]['thought'], 'Final summary here')
        self.assertIsNone(steps[2]['action'])

    def test_multiple_tool_calls_in_one_ai_message(self):
        """AIMessage with multiple tool_calls → multiple pending → paired in order."""
        ai = _make_reasoning_ai_message(content='Need both', tool_calls=[
            {'name': 'get_execution_detail', 'args': {'execution_id': 1}, 'id': 'c1'},
            {'name': 'get_execution_steps', 'args': {'execution_id': 1}, 'id': 'c2'},
        ])
        tool1 = _make_reasoning_tool_message(content='detail', tool_call_id='c1')
        tool2 = _make_reasoning_tool_message(content='steps', tool_call_id='c2')

        steps = _extract_reasoning_steps([ai, tool1, tool2])

        self.assertEqual(len(steps), 2)
        self.assertEqual(steps[0]['action'], 'get_execution_detail')
        self.assertEqual(steps[0]['observation'], 'detail')
        self.assertEqual(steps[1]['action'], 'get_execution_steps')
        self.assertEqual(steps[1]['observation'], 'steps')

    def test_tool_message_without_preceding_ai_ignored(self):
        """A ToolMessage with no pending tool_calls is ignored (defensive)."""
        tool = _make_reasoning_tool_message(content='orphan result', tool_call_id='c1')

        steps = _extract_reasoning_steps([tool])

        self.assertEqual(steps, [])

    def test_long_observation_truncated_to_2000_chars(self):
        """Observations longer than 2000 chars are truncated."""
        long_obs = 'x' * 5000
        ai = _make_reasoning_ai_message(
            content='check',
            tool_calls=[{'name': 'tool', 'args': {}, 'id': 'c1'}],
        )
        tool = _make_reasoning_tool_message(content=long_obs, tool_call_id='c1')

        steps = _extract_reasoning_steps([ai, tool])

        self.assertEqual(len(steps[0]['observation']), 2000)

    def test_long_final_answer_thought_truncated_to_500_chars(self):
        """Final-answer thought (no tool_calls) is truncated to 500 chars."""
        long_thought = 'y' * 1000
        ai = _make_reasoning_ai_message(content=long_thought, tool_calls=[])

        steps = _extract_reasoning_steps([ai])

        self.assertEqual(len(steps[0]['thought']), 500)

    def test_empty_content_with_tool_calls_uses_fallback_thought(self):
        """When AI has tool_calls but empty content, thought defaults to 'Calling X'."""
        ai = _make_reasoning_ai_message(
            content='',
            tool_calls=[{'name': 'get_task_config', 'args': {}, 'id': 'c1'}],
        )
        tool = _make_reasoning_tool_message(content='result', tool_call_id='c1')

        steps = _extract_reasoning_steps([ai, tool])

        self.assertEqual(steps[0]['thought'], 'Calling get_task_config')

    def test_non_string_tool_message_content_stringified(self):
        """ToolMessage with non-str content (e.g. dict) is stringified."""
        ai = _make_reasoning_ai_message(
            content='check',
            tool_calls=[{'name': 'tool', 'args': {}, 'id': 'c1'}],
        )
        # Non-string content — e.g. a dict (some providers do this)
        tool = _make_reasoning_tool_message(content={'key': 'value'}, tool_call_id='c1')

        steps = _extract_reasoning_steps([ai, tool])

        # Should be stringified, not crash
        self.assertIsInstance(steps[0]['observation'], str)
        self.assertIn('key', steps[0]['observation'])


# ── _serialize_messages tests ───────────────────────────────────
class SerializeMessagesTest(SimpleTestCase):
    """Tests for _serialize_messages()."""

    def test_empty_list(self):
        self.assertEqual(_serialize_messages([]), [])

    def test_simple_ai_message(self):
        msg = _make_reasoning_ai_message(content='hello', tool_calls=[])
        result = _serialize_messages([msg])

        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]['type'], 'AIMessage')
        self.assertEqual(result[0]['content'], 'hello')
        self.assertEqual(result[0]['tool_calls'], [])
        self.assertEqual(result[0]['tool_call_id'], '')

    def test_tool_message_with_id(self):
        msg = _make_reasoning_tool_message(content='result', tool_call_id='c1')
        result = _serialize_messages([msg])

        self.assertEqual(result[0]['type'], 'ToolMessage')
        self.assertEqual(result[0]['content'], 'result')
        self.assertEqual(result[0]['tool_call_id'], 'c1')

    def test_tool_calls_extracted(self):
        msg = _make_reasoning_ai_message(content='plan', tool_calls=[
            {'name': 'tool_a', 'args': {'x': 1}, 'id': 'c1'},
            {'name': 'tool_b', 'args': {'y': 2}, 'id': 'c2'},
        ])
        result = _serialize_messages([msg])

        self.assertEqual(len(result[0]['tool_calls']), 2)
        self.assertEqual(result[0]['tool_calls'][0], {'name': 'tool_a', 'args': {'x': 1}})
        self.assertEqual(result[0]['tool_calls'][1], {'name': 'tool_b', 'args': {'y': 2}})

    def test_list_content_json_dumped(self):
        """Content that is a list (block format) is JSON-dumped."""
        cls = type('AIMessage', (object,), {})
        obj = cls()
        obj.content = [{'type': 'text', 'text': 'hello'}]
        obj.tool_calls = []

        result = _serialize_messages([obj])

        self.assertIsInstance(result[0]['content'], str)
        # Should be valid JSON.
        parsed = json.loads(result[0]['content'])
        self.assertEqual(parsed[0]['text'], 'hello')

    def test_non_str_non_list_content_stringified(self):
        """Content that is neither str nor list is stringified."""
        cls = type('AIMessage', (object,), {})
        obj = cls()
        obj.content = 42  # int
        obj.tool_calls = []

        result = _serialize_messages([obj])

        self.assertEqual(result[0]['content'], '42')


# ── _parse_agent_result tests ───────────────────────────────────
class ParseAgentResultTest(SimpleTestCase):
    """Tests for _parse_agent_result() — the final-JSON parser with fallback."""

    def test_empty_content_returns_default(self):
        summary, suggestions, evidence = _parse_agent_result('')
        self.assertEqual(summary, 'Agent completed but returned no summary.')
        self.assertEqual(suggestions, [])
        self.assertEqual(evidence, [])

    def test_valid_json_with_summary_and_suggestions(self):
        content = json.dumps({
            'summary': 'The execution failed due to template mismatch.',
            'suggestions': ['Lower threshold to 0.7', 'Add retry logic'],
        })

        summary, suggestions, evidence = _parse_agent_result(content)

        self.assertEqual(summary, 'The execution failed due to template mismatch.')
        self.assertEqual(suggestions, ['Lower threshold to 0.7', 'Add retry logic'])
        # S3 P5: no evidence key → empty list
        self.assertEqual(evidence, [])

    def test_json_with_evidence(self):
        """S3 P5: evidence array is extracted from the final answer JSON."""
        content = json.dumps({
            'summary': 'OCR node failed.',
            'suggestions': ['Retry with higher resolution'],
            'evidence': [
                'tool get_error_log returned exit_code=1',
                'tool search_similar_errors returned 3 matches',
            ],
        })

        summary, suggestions, evidence = _parse_agent_result(content)

        self.assertEqual(summary, 'OCR node failed.')
        self.assertEqual(suggestions, ['Retry with higher resolution'])
        self.assertEqual(evidence, [
            'tool get_error_log returned exit_code=1',
            'tool search_similar_errors returned 3 matches',
        ])

    def test_json_with_string_evidence(self):
        """S3 P5: string evidence is wrapped in a list."""
        content = json.dumps({'summary': 'ok', 'evidence': 'single evidence string'})

        summary, suggestions, evidence = _parse_agent_result(content)

        self.assertEqual(evidence, ['single evidence string'])

    def test_markdown_fence_json(self):
        """JSON wrapped in ```json ... ``` fences is parsed correctly."""
        content = '```json\n{"summary": "fenced", "suggestions": ["a"]}\n```'

        summary, suggestions, evidence = _parse_agent_result(content)

        self.assertEqual(summary, 'fenced')
        self.assertEqual(suggestions, ['a'])
        self.assertEqual(evidence, [])

    def test_plain_markdown_fence(self):
        """Plain ``` fence (no json lang) also stripped."""
        content = '```\n{"summary": "plain", "suggestions": []}\n```'

        summary, suggestions, evidence = _parse_agent_result(content)

        self.assertEqual(summary, 'plain')
        self.assertEqual(evidence, [])

    def test_non_json_text_fallback(self):
        """Non-JSON text returns raw content (truncated to 1000) as summary, empty suggestions."""
        content = 'This is just plain text, not JSON.'

        summary, suggestions, evidence = _parse_agent_result(content)

        self.assertEqual(summary, 'This is just plain text, not JSON.')
        self.assertEqual(suggestions, [])
        self.assertEqual(evidence, [])

    def test_long_non_json_text_truncated_to_1000(self):
        """Plain-text fallback is truncated to 1000 chars."""
        long_text = 'a' * 2000

        summary, suggestions, evidence = _parse_agent_result(long_text)

        self.assertEqual(len(summary), 1000)
        self.assertEqual(evidence, [])

    def test_json_with_string_suggestion(self):
        """If 'suggestions' is a string instead of list, it's wrapped in a list."""
        content = json.dumps({'summary': 'ok', 'suggestions': 'single string suggestion'})

        summary, suggestions, evidence = _parse_agent_result(content)

        self.assertEqual(suggestions, ['single string suggestion'])
        self.assertEqual(evidence, [])

    def test_json_with_invalid_suggestions_type(self):
        """If 'suggestions' is int/dict/None, returns empty list."""
        content = json.dumps({'summary': 'ok', 'suggestions': 42})

        summary, suggestions, evidence = _parse_agent_result(content)

        self.assertEqual(suggestions, [])
        self.assertEqual(evidence, [])

    def test_json_with_empty_summary(self):
        """Empty summary string falls back to 'Analysis completed.'."""
        content = json.dumps({'summary': '', 'suggestions': []})

        summary, suggestions, evidence = _parse_agent_result(content)

        self.assertEqual(summary, 'Analysis completed.')
        self.assertEqual(evidence, [])

    def test_json_missing_summary_key(self):
        """Missing 'summary' key also falls back to 'Analysis completed.'."""
        content = json.dumps({'suggestions': []})

        summary, suggestions, evidence = _parse_agent_result(content)

        self.assertEqual(summary, 'Analysis completed.')
        self.assertEqual(evidence, [])


class VerifyEvidenceTest(SimpleTestCase):
    """P2 (2026-08-17): 幻觉防线强校验 — evidence ↔ 工具观测比对."""

    def test_all_verified(self):
        evidence = ['get_error_log returned exit_code=1']
        observations = ['tool get_error_log returned exit_code=1 for execution 42']
        result = _verify_evidence(evidence, observations)
        self.assertEqual(result['verified'], evidence)
        self.assertEqual(result['unverified'], [])

    def test_paraphrase_verified(self):
        """evidence 为观测的转述 (含关键 token) → 通过 (阈值 0.3)."""
        evidence = ['get_error_log shows exit_code=1 for execution 42']
        observations = [
            'tool get_error_log returned exit_code=1 for execution 42'
        ]
        result = _verify_evidence(evidence, observations)
        self.assertEqual(
            result['verified'], ['get_error_log shows exit_code=1 for execution 42'],
        )

    def test_unrelated_evidence_unverified(self):
        evidence = ['the database was completely wiped last night']
        observations = ['tool get_error_log returned exit_code=1']
        result = _verify_evidence(evidence, observations)
        self.assertEqual(result['verified'], [])
        self.assertEqual(result['unverified'], evidence)

    def test_empty_evidence_returns_empty_lists(self):
        result = _verify_evidence([], ['some observation'])
        self.assertEqual(result, {'verified': [], 'unverified': []})

    def test_no_observations_all_unverified(self):
        result = _verify_evidence(['claimed fact'], [])
        self.assertEqual(result['verified'], [])
        self.assertEqual(result['unverified'], ['claimed fact'])
