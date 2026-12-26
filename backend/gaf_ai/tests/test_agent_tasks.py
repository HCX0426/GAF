"""Agent 分析任务与异步端点测试（analyze dispatch / session status / eager / Celery 任务）。

从 ``test_agent.py`` 按被测单元拆出（TD-437）: 只搬代码, 断言未改。
"""
import json
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from rest_framework import status
from rest_framework.test import APIClient

from gaf_ai.agent.models import AgentSession
from gaf_ai.tasks import run_agent_analysis_task
from gaf_ai.tests.agent_test_helpers import (
    _make_ai_message,
    _make_execution,
    _make_reasoning_ai_message,
    _make_reasoning_tool_message,
    _make_task,
    _make_user,
)

User = get_user_model()

pytestmark = pytest.mark.unit

@override_settings(GAF_UNIFIED_RESPONSE_ENABLED=False)
class AgentAnalyzeDispatchTest(TestCase):
    """Tests for POST /api/v2/ai/agent/analyze/ dispatch behavior."""

    def setUp(self):
        self.client = APIClient()
        self.admin = _make_user('admin_user')
        self.client.force_authenticate(user=self.admin)
        self.task = _make_task()
        self.task_result = _make_execution(self.task, triggered_by=self.admin)

    def test_post_returns_202_with_session_id_and_pending_status(self):
        """POST creates a PENDING AgentSession and returns 202 immediately."""
        with patch('gaf_ai.tasks.run_agent_analysis_task.delay') as mock_delay:
            response = self.client.post(
                '/api/v2/ai/agent/analyze/',
                data=json.dumps({'execution_id': self.task_result.id}),
                content_type='application/json',
            )
        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)
        self.assertEqual(response.data['status'], 'pending')
        self.assertIn('session_id', response.data)
        # Celery delay() was called once with (session_id, execution_id)
        mock_delay.assert_called_once()
        session_id = response.data['session_id']
        self.assertEqual(mock_delay.call_args[0][0], session_id)
        self.assertEqual(mock_delay.call_args[0][1], self.task_result.id)

        # Session was persisted with PENDING status
        session = AgentSession.objects.get(pk=session_id)
        self.assertEqual(session.status, AgentSession.Status.PENDING)
        self.assertEqual(session.target_id, self.task_result.id)

    def test_post_missing_execution_id_returns_400(self):
        response = self.client.post(
            '/api/v2/ai/agent/analyze/',
            data=json.dumps({}),
            content_type='application/json',
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('error', response.data)

    def test_post_nonexistent_execution_returns_404(self):
        response = self.client.post(
            '/api/v2/ai/agent/analyze/',
            data=json.dumps({'execution_id': 999999}),
            content_type='application/json',
        )
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_post_dispatches_task_with_session_running_transition(self):
        """When delay() is called for real (no mock), the session is PENDING;
        the task will later transition it to RUNNING. We verify dispatch only.
        """
        # Use a mock that does nothing — we just want to verify the session
        # was created in PENDING and the task was dispatched.
        with patch('gaf_ai.tasks.run_agent_analysis_task.delay'):
            response = self.client.post(
                '/api/v2/ai/agent/analyze/',
                data=json.dumps({'execution_id': self.task_result.id}),
                content_type='application/json',
            )
        session_id = response.data['session_id']
        session = AgentSession.objects.get(pk=session_id)
        self.assertEqual(session.status, AgentSession.Status.PENDING)


@override_settings(GAF_UNIFIED_RESPONSE_ENABLED=False)
class AgentSessionStatusTest(TestCase):
    """Tests for GET /api/v2/ai/agent/sessions/<id>/ polling endpoint."""

    def setUp(self):
        self.client = APIClient()
        self.admin = _make_user('admin_user')
        self.other_user = _make_user('other_user', role='viewer')
        self.client.force_authenticate(user=self.admin)
        self.session = AgentSession.objects.create(
            user=self.admin,
            session_type=AgentSession.SessionType.LOG_ANALYSIS,
            target_id=42,
            status=AgentSession.Status.PENDING,
        )

    def test_get_pending_session_returns_status(self):
        """GET on a PENDING session returns status='pending' with empty result."""
        response = self.client.get(f'/api/v2/ai/agent/sessions/{self.session.id}/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['status'], 'pending')
        self.assertEqual(response.data['session_id'], self.session.id)
        self.assertEqual(response.data['reasoning_steps'], [])
        self.assertEqual(response.data['summary'], '')
        self.assertEqual(response.data['suggestions'], [])
        self.assertEqual(response.data['total_tokens'], 0)
        self.assertIsNone(response.data['error'])

    def test_get_completed_session_returns_full_result(self):
        """GET on a COMPLETED session returns reasoning chain + summary."""
        self.session.status = AgentSession.Status.COMPLETED
        self.session.model_used = 'deepseek-chat'
        self.session.reasoning_steps = [
            {'thought': 'checking', 'action': 'get_execution_detail',
             'action_input': {'execution_id': 42}, 'observation': '{}'},
        ]
        self.session.final_summary = '执行 #42 模板匹配失败'
        self.session.final_suggestions = ['更新模板 X']
        self.session.total_tokens = 1500
        self.session.trajectory = [
            {'step': 1, 'type': 'router', 'tool_calls': [{'name': 'get_execution_detail', 'args': {}}]},
            {'step': 2, 'type': 'responder', 'tokens': {'total_tokens': 1500}},
        ]
        self.session.save()

        response = self.client.get(f'/api/v2/ai/agent/sessions/{self.session.id}/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['status'], 'completed')
        self.assertEqual(response.data['model_used'], 'deepseek-chat')
        self.assertEqual(len(response.data['reasoning_steps']), 1)
        self.assertEqual(response.data['summary'], '执行 #42 模板匹配失败')
        self.assertEqual(response.data['suggestions'], ['更新模板 X'])
        self.assertEqual(response.data['total_tokens'], 1500)
        self.assertEqual(len(response.data['trajectory']), 2)
        self.assertEqual(response.data['trajectory'][0]['type'], 'router')

    def test_get_failed_session_returns_error(self):
        """GET on a FAILED session surfaces the error_message."""
        self.session.status = AgentSession.Status.FAILED
        self.session.error_message = 'LLM provider timeout'
        self.session.save()

        response = self.client.get(f'/api/v2/ai/agent/sessions/{self.session.id}/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['status'], 'failed')
        self.assertEqual(response.data['error'], 'LLM provider timeout')

    def test_get_nonexistent_session_returns_404(self):
        response = self.client.get('/api/v2/ai/agent/sessions/999999/')
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_get_session_as_non_owner_non_admin_returns_403(self):
        """A regular user cannot view another user's session."""
        self.client.force_authenticate(user=self.other_user)
        response = self.client.get(f'/api/v2/ai/agent/sessions/{self.session.id}/')
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_get_session_as_owner_returns_200(self):
        """The session owner (non-admin) can view their own session."""
        self.session.user = self.other_user
        self.session.save()
        self.client.force_authenticate(user=self.other_user)
        response = self.client.get(f'/api/v2/ai/agent/sessions/{self.session.id}/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['session_id'], self.session.id)

    def test_admin_can_view_other_users_session(self):
        """Admin can view any session regardless of owner."""
        self.session.user = self.other_user
        self.session.save()
        # self.admin is already authenticated
        response = self.client.get(f'/api/v2/ai/agent/sessions/{self.session.id}/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_get_session_returns_evidence_check(self):
        """P2: 状态接口透出 evidence_check (旧数据默认 None)."""
        self.session.status = AgentSession.Status.COMPLETED
        self.session.evidence = ['tool get_error_log returned exit_code=1']
        self.session.evidence_check = {
            'verified': ['tool get_error_log returned exit_code=1'],
            'unverified': [],
        }
        self.session.save()

        response = self.client.get(f'/api/v2/ai/agent/sessions/{self.session.id}/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            response.data['evidence_check'],
            {'verified': ['tool get_error_log returned exit_code=1'], 'unverified': []},
        )

    def test_get_session_evidence_check_defaults_none(self):
        """P2: 旧 session 无 evidence_check → 接口返回 None."""
        self.session.status = AgentSession.Status.COMPLETED
        self.session.save()

        response = self.client.get(f'/api/v2/ai/agent/sessions/{self.session.id}/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIsNone(response.data['evidence_check'])


@override_settings(GAF_UNIFIED_RESPONSE_ENABLED=False)
class AgentAnalyzeEagerTest(TestCase):
    """End-to-end test with CELERY_TASK_ALWAYS_EAGER=True.

    In eager mode, .delay() runs the task synchronously, so by the time
    POST returns, the session should already be COMPLETED (or FAILED if
    the LLM call fails — we mock the agent to control the outcome).
    """

    def setUp(self):
        self.client = APIClient()
        self.admin = _make_user('admin_user')
        self.client.force_authenticate(user=self.admin)
        self.task = _make_task()
        self.task_result = _make_execution(self.task, triggered_by=self.admin)

    @override_settings(CELERY_TASK_ALWAYS_EAGER=True, CELERY_TASK_EAGER_PROPAGATES=True)
    def test_eager_dispatch_runs_task_and_completes_session(self):
        """With eager mode + mocked LangGraph agent, POST → session COMPLETED."""
        # Mock the LangGraph agent to return a canned response
        fake_ai_message = _make_ai_message(
            content=json.dumps({'summary': 'Test summary', 'suggestions': ['Fix X']}),
            model_name='deepseek-chat',
            total_tokens=500,
        )
        fake_agent = patch('gaf_ai.agent.graph.build_log_analysis_agent')
        mock_build = fake_agent.start()
        mock_build.return_value.invoke.return_value = {
            'messages': [fake_ai_message],
        }
        try:
            response = self.client.post(
                '/api/v2/ai/agent/analyze/',
                data=json.dumps({'execution_id': self.task_result.id}),
                content_type='application/json',
            )
        finally:
            fake_agent.stop()

        # In eager mode, POST dispatches AND the task completes synchronously.
        # The POST response still returns 202 + 'pending' (because the view
        # returns before the session status is re-read), but the session in
        # the DB is now COMPLETED.
        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)
        session_id = response.data['session_id']
        session = AgentSession.objects.get(pk=session_id)
        self.assertEqual(session.status, AgentSession.Status.COMPLETED)
        # S3 P5: 无 evidence → summary 附弱校验注记
        self.assertTrue(session.final_summary.startswith('Test summary'))
        self.assertIn('请人工复核', session.final_summary)
        self.assertEqual(session.final_suggestions, ['Fix X'])
        self.assertEqual(session.evidence, [])
        self.assertEqual(session.model_used, 'deepseek-chat')
        self.assertEqual(session.total_tokens, 500)

        # Subsequent GET returns the completed result
        get_response = self.client.get(f'/api/v2/ai/agent/sessions/{session_id}/')
        self.assertEqual(get_response.status_code, status.HTTP_200_OK)
        self.assertEqual(get_response.data['status'], 'completed')
        self.assertTrue(get_response.data['summary'].startswith('Test summary'))
        self.assertEqual(get_response.data['evidence'], [])

    @override_settings(CELERY_TASK_ALWAYS_EAGER=True, CELERY_TASK_EAGER_PROPAGATES=True)
    def test_eager_dispatch_task_failure_marks_session_failed(self):
        """When the agent raises, the session is marked FAILED with error_message."""
        fake_agent = patch('gaf_ai.agent.graph.build_log_analysis_agent')
        mock_build = fake_agent.start()
        mock_build.return_value.invoke.side_effect = RuntimeError('LLM provider down')
        try:
            response = self.client.post(
                '/api/v2/ai/agent/analyze/',
                data=json.dumps({'execution_id': self.task_result.id}),
                content_type='application/json',
            )
        finally:
            fake_agent.stop()

        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)
        session_id = response.data['session_id']
        session = AgentSession.objects.get(pk=session_id)
        self.assertEqual(session.status, AgentSession.Status.FAILED)
        self.assertIn('LLM provider down', session.error_message)


class RunAgentAnalysisTaskUnitTest(TestCase):
    """Unit tests for run_agent_analysis_task Celery function.

    These call the task function directly (not via .delay()) to verify
    the session lifecycle transitions without involving Celery.
    """

    def setUp(self):
        self.admin = _make_user('admin_user')
        self.session = AgentSession.objects.create(
            user=self.admin,
            session_type=AgentSession.SessionType.LOG_ANALYSIS,
            target_id=42,
            status=AgentSession.Status.PENDING,
        )

    def test_task_returns_failed_for_nonexistent_session(self):
        """Calling the task with a bad session_id returns failed dict."""
        result = run_agent_analysis_task.run(session_id=999999, execution_id=42)
        self.assertEqual(result['status'], 'failed')
        self.assertIn('not found', result['error'])

    def test_task_transitions_to_failed_on_agent_exception(self):
        """When the agent raises, the task marks the session FAILED."""
        with patch('gaf_ai.agent.graph.build_log_analysis_agent') as mock_build:
            mock_build.return_value.invoke.side_effect = RuntimeError('boom')
            result = run_agent_analysis_task.run(
                session_id=self.session.id, execution_id=42,
            )
        self.assertEqual(result['status'], 'failed')
        self.assertIn('boom', result['error'])
        self.session.refresh_from_db()
        self.assertEqual(self.session.status, AgentSession.Status.FAILED)
        self.assertIn('boom', self.session.error_message)
        self.assertIsNotNone(self.session.completed_at)

    def test_task_transitions_to_running_then_completed(self):
        """A successful task transitions session PENDING → RUNNING → COMPLETED."""
        fake_ai_message = _make_ai_message(
            content=json.dumps({'summary': 'OK', 'suggestions': []}),
            model_name='gpt-4o',
            total_tokens=100,
        )
        with patch('gaf_ai.agent.graph.build_log_analysis_agent') as mock_build:
            mock_build.return_value.invoke.return_value = {
                'messages': [fake_ai_message],
            }
            result = run_agent_analysis_task.run(
                session_id=self.session.id, execution_id=42,
            )
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(result['model_used'], 'gpt-4o')
        self.assertEqual(result['total_tokens'], 100)
        self.session.refresh_from_db()
        self.assertEqual(self.session.status, AgentSession.Status.COMPLETED)
        self.assertEqual(self.session.model_used, 'gpt-4o')
        self.assertIsNotNone(self.session.completed_at)

    def test_task_persists_trajectory_to_session(self):
        """Phase 2: the LangGraph trajectory (nodes/tools/tokens) is persisted
        to AgentSession and returned for the frontend timeline."""
        fake_ai_message = _make_ai_message(
            content=json.dumps({'summary': 'OK', 'suggestions': []}),
            model_name='gpt-4o',
            total_tokens=100,
        )
        trajectory = [
            {
                'step': 1, 'type': 'router',
                'tokens': {'prompt_tokens': 20, 'completion_tokens': 5, 'total_tokens': 25},
                'tool_calls': [{'name': 'get_execution_detail', 'args': {'execution_id': 42}}],
            },
            {'step': 2, 'type': 'tools', 'count': 1, 'names': ['get_execution_detail']},
            {
                'step': 3, 'type': 'responder',
                'tokens': {'prompt_tokens': 60, 'completion_tokens': 40, 'total_tokens': 100},
            },
        ]
        with patch('gaf_ai.agent.graph.build_log_analysis_agent') as mock_build:
            mock_build.return_value.invoke.return_value = {
                'messages': [fake_ai_message],
                'trajectory': trajectory,
            }
            result = run_agent_analysis_task.run(
                session_id=self.session.id, execution_id=42,
            )
        self.assertEqual(result['trajectory'], trajectory)
        self.session.refresh_from_db()
        self.assertEqual(self.session.trajectory, trajectory)

    def test_task_trajectory_defaults_empty_when_absent(self):
        """agent_result without a trajectory key → stored/returned as []."""
        fake_ai_message = _make_ai_message(
            content=json.dumps({'summary': 'OK', 'suggestions': []}),
            model_name='gpt-4o',
        )
        with patch('gaf_ai.agent.graph.build_log_analysis_agent') as mock_build:
            mock_build.return_value.invoke.return_value = {'messages': [fake_ai_message]}
            result = run_agent_analysis_task.run(
                session_id=self.session.id, execution_id=42,
            )
        self.assertEqual(result['trajectory'], [])
        self.session.refresh_from_db()
        self.assertEqual(self.session.trajectory, [])

    def test_task_weak_check_annotates_summary_without_evidence(self):
        """S3 P5: 无 evidence 的最终答案 → summary 附人工复核注记."""
        fake_ai_message = _make_ai_message(
            content=json.dumps({'summary': 'OK', 'suggestions': []}),
            model_name='gpt-4o',
        )
        with patch('gaf_ai.agent.graph.build_log_analysis_agent') as mock_build:
            mock_build.return_value.invoke.return_value = {
                'messages': [fake_ai_message],
            }
            result = run_agent_analysis_task.run(
                session_id=self.session.id, execution_id=42,
            )
        self.assertEqual(result['evidence'], [])
        self.assertIn('请人工复核', result['summary'])
        self.session.refresh_from_db()
        self.assertEqual(self.session.evidence, [])
        self.assertIn('请人工复核', self.session.final_summary)

    def test_task_stores_evidence_on_session(self):
        """S3 P5: evidence 提取后存入 AgentSession 并随结果返回.

        P2 (2026-08-17): 无工具观测时 evidence 无法强校验通过 → 附强校验注记
        (行为变化: 单条 AI 消息无工具链, evidence 必然 unverified).
        """
        fake_ai_message = _make_ai_message(
            content=json.dumps({
                'summary': 'OCR node failed.',
                'suggestions': ['Retry'],
                'evidence': ['tool get_error_log returned exit_code=1'],
            }),
            model_name='gpt-4o',
        )
        with patch('gaf_ai.agent.graph.build_log_analysis_agent') as mock_build:
            mock_build.return_value.invoke.return_value = {
                'messages': [fake_ai_message],
            }
            result = run_agent_analysis_task.run(
                session_id=self.session.id, execution_id=42,
            )
        self.assertEqual(result['evidence'], ['tool get_error_log returned exit_code=1'])
        # P2: 无工具观测 → 强校验未通过注记 (行为变化)
        self.assertIn('强校验未通过', result['summary'])
        self.assertEqual(
            result['evidence_check'],
            {
                'verified': [],
                'unverified': ['tool get_error_log returned exit_code=1'],
            },
        )
        self.session.refresh_from_db()
        self.assertEqual(self.session.evidence, ['tool get_error_log returned exit_code=1'])
        self.assertEqual(self.session.evidence_check['unverified'], [
            'tool get_error_log returned exit_code=1',
        ])

    # ── P2 (2026-08-17): 幻觉防线强校验 (evidence ↔ 工具观测比对) ──────

    def _run_with_steps(self, steps_messages: list, final_content: str):
        """Run the task with a canned ReAct message chain + final answer."""
        fake_ai_message = _make_ai_message(
            content=final_content,
            model_name='gpt-4o',
        )
        messages = list(steps_messages) + [fake_ai_message]
        with patch('gaf_ai.agent.graph.build_log_analysis_agent') as mock_build:
            mock_build.return_value.invoke.return_value = {
                'messages': messages,
            }
            return run_agent_analysis_task.run(
                session_id=self.session.id, execution_id=42,
            )

    def test_strong_check_all_verified(self):
        """evidence 与工具观测高度相似 → 全部 verified, 无附注."""
        call_msg = _make_reasoning_ai_message(
            content='Calling get_error_log',
            tool_calls=[{'name': 'get_error_log', 'args': {}, 'id': 'c1'}],
        )
        obs = _make_reasoning_tool_message(
            'get_error_log returned exit_code=1 for execution 42', tool_call_id='c1',
        )
        result = self._run_with_steps(
            [call_msg, obs],
            json.dumps({
                'summary': 'OCR node failed.',
                'suggestions': ['Retry'],
                'evidence': ['get_error_log returned exit_code=1'],
            }),
        )
        self.assertEqual(
            result['evidence_check'],
            {'verified': ['get_error_log returned exit_code=1'], 'unverified': []},
        )
        self.assertNotIn('强校验未通过', result['summary'])
        self.session.refresh_from_db()
        self.assertEqual(
            self.session.evidence_check['verified'],
            ['get_error_log returned exit_code=1'],
        )

    def test_strong_check_partial_unverified(self):
        """一条 evidence 无观测支撑 → unverified + summary 附注."""
        call_msg = _make_reasoning_ai_message(
            content='Calling get_error_log',
            tool_calls=[{'name': 'get_error_log', 'args': {}, 'id': 'c1'}],
        )
        obs = _make_reasoning_tool_message(
            'get_error_log returned exit_code=1 for execution 42', tool_call_id='c1',
        )
        result = self._run_with_steps(
            [call_msg, obs],
            json.dumps({
                'summary': 'Diagnosis.',
                'suggestions': [],
                'evidence': [
                    'get_error_log returned exit_code=1',
                    'the database was completely wiped last night',
                ],
            }),
        )
        check = result['evidence_check']
        self.assertEqual(check['verified'], ['get_error_log returned exit_code=1'])
        self.assertEqual(
            check['unverified'], ['the database was completely wiped last night'],
        )
        self.assertIn('强校验未通过', result['summary'])
        self.assertIn('the database was completely wiped last night', result['summary'])

    def test_strong_check_all_unverified_no_observations(self):
        """无工具调用 (observations 空) → 全部 unverified + 附注."""
        result = self._run_with_steps(
            [],
            json.dumps({
                'summary': 'Guess without tools.',
                'suggestions': [],
                'evidence': ['claimed fact with no observation'],
            }),
        )
        check = result['evidence_check']
        self.assertEqual(check['verified'], [])
        self.assertEqual(check['unverified'], ['claimed fact with no observation'])
        self.assertIn('强校验未通过', result['summary'])

    def test_strong_check_empty_evidence_preserves_weak_check(self):
        """evidence 为空 → evidence_check 空 dict + 弱校验注记保留."""
        result = self._run_with_steps(
            [],
            json.dumps({'summary': 'OK', 'suggestions': []}),
        )
        self.assertEqual(result['evidence_check'], {'verified': [], 'unverified': []})
        self.assertIn('请人工复核', result['summary'])
        self.assertNotIn('强校验未通过', result['summary'])
        self.session.refresh_from_db()
        self.assertEqual(
            self.session.evidence_check, {'verified': [], 'unverified': []},
        )
