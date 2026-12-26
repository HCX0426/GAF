"""AI pipeline 生成 / 优化 / 用量统计 / 对话视图。

从 ``test_views.py`` 按被测单元拆出（TD-437）: 只搬代码, 断言未改。
"""
import json
from datetime import timedelta
from unittest import mock

from django.test import TestCase
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from accounts.models import User
from gaf_ai.models import LLMUsageLog
from gaf_ai.tests.views_test_helpers import (
    _make_pipeline,
    _make_pipeline_execution,
    _make_task,
)


class GeneratePipelineTest(TestCase):
    """POST /api/v2/ai/generate-pipeline/ — NL → pipeline JSON."""

    def setUp(self):
        self.client = APIClient()
        self.user = User.objects.create_user(
            username='gen_user',
            password='TestPass123!',
            role=User.Role.ADMIN,
        )
        self.client.force_authenticate(user=self.user)

    def test_unauthenticated_denied(self):
        client = APIClient()
        resp = client.post('/api/v2/ai/generate-pipeline/', {'description': 'x'}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_missing_description_returns_400(self):
        resp = self.client.post('/api/v2/ai/generate-pipeline/', {}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        # UnifiedResponseMiddleware 包装错误响应为 {code, message, data}
        self.assertIn('message', resp.data)

    def test_empty_description_returns_400(self):
        resp = self.client.post('/api/v2/ai/generate-pipeline/', {'description': ''}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    @mock.patch('gaf_ai.views.call_llm')
    def test_successful_generation_with_valid_json(self, mock_call_llm):
        """LLM returns valid JSON with 'nodes' → graph_data extracted."""
        graph = {'nodes': [{'id': 'n1', 'label': 'Step 1'}], 'edges': []}
        mock_call_llm.return_value = {
            'content': f'Here is the pipeline:\n{json.dumps(graph)}\nDone.',
            'input_tokens': 100,
            'output_tokens': 200,
            'cost': 0.005,
            'model': 'gpt-4o-mini',
        }
        resp = self.client.post('/api/v2/ai/generate-pipeline/', {
            'description': 'Login and click button',
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # UnifiedResponseMiddleware 包装为 {code, message, data}
        d = resp.data['data']
        self.assertIsNotNone(d['graph_data'])
        self.assertEqual(d['graph_data']['nodes'][0]['id'], 'n1')
        self.assertEqual(d['usage']['input_tokens'], 100)
        self.assertEqual(d['usage']['cost'], 0.005)
        # TD-390: 响应须含 validation 守门字段
        self.assertIn('validation', d)
        self.assertIsInstance(d['validation'], dict)
        self.assertIn('risk_level', d['validation'])
        # LLMUsageLog should be created
        self.assertEqual(
            LLMUsageLog.objects.filter(
                user=self.user, call_type='generate_pipeline'
            ).count(), 1
        )

    @mock.patch('gaf_ai.views.call_llm')
    def test_high_risk_generation_flagged(self, mock_call_llm):
        """TD-390: 含高危 node_type 的生成物须标记为 high 风险。"""
        graph = {
            'nodes': [
                {'id': 'a', 'node_type': 'screenshot'},
                {'id': 'b', 'node_type': 'shell_command', 'cmd': 'rm -rf /'},
            ],
            'edges': [{'source': 'a', 'target': 'b'}],
        }
        mock_call_llm.return_value = {
            'content': json.dumps(graph),
            'input_tokens': 100,
            'output_tokens': 200,
            'cost': 0.005,
            'model': 'gpt-4o-mini',
        }
        resp = self.client.post('/api/v2/ai/generate-pipeline/', {
            'description': 'do something dangerous',
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        d = resp.data['data']
        self.assertEqual(d['validation']['risk_level'], 'high')
        self.assertEqual(d['validation']['high_risk_nodes'], ['b'])

    @mock.patch('gaf_ai.views.call_llm')
    def test_llm_returns_non_json_returns_warning(self, mock_call_llm):
        """LLM returns plain text → graph_data=None, warning issued."""
        mock_call_llm.return_value = {
            'content': 'I cannot generate a pipeline for this.',
            'input_tokens': 50,
            'output_tokens': 30,
            'cost': 0.001,
        }
        resp = self.client.post('/api/v2/ai/generate-pipeline/', {
            'description': 'vague task',
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # UnifiedResponseMiddleware 包装为 {code, message, data}
        d = resp.data['data']
        self.assertIsNone(d['graph_data'])
        self.assertIn('warning', d)
        self.assertEqual(d['raw_content'], 'I cannot generate a pipeline for this.')

    @mock.patch('gaf_ai.views.call_llm')
    def test_llm_returns_json_without_nodes_returns_warning(self, mock_call_llm):
        """JSON without 'nodes' key → treated as non-standard, warning issued."""
        mock_call_llm.return_value = {
            'content': '{"foo": "bar"}',
            'input_tokens': 10,
            'output_tokens': 5,
            'cost': 0.0,
        }
        resp = self.client.post('/api/v2/ai/generate-pipeline/', {
            'description': 'test',
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # UnifiedResponseMiddleware 包装为 {code, message, data}
        d = resp.data['data']
        self.assertIsNone(d['graph_data'])
        self.assertIn('warning', d)

    @mock.patch('gaf_ai.views.call_llm')
    def test_llm_returns_error_status_500(self, mock_call_llm):
        """LLM returns {'error': ...} → 500 with error message."""
        mock_call_llm.return_value = {'error': 'all clients failed'}
        resp = self.client.post('/api/v2/ai/generate-pipeline/', {
            'description': 'test',
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)
        # UnifiedResponseMiddleware 包装错误响应为 {code, message, data}
        self.assertIn('message', resp.data)

    @mock.patch('gaf_ai.views.call_llm')
    def test_model_parameter_forwarded(self, mock_call_llm):
        """The 'model' field from request is forwarded to call_llm."""
        mock_call_llm.return_value = {
            'content': '{"nodes": []}',
            'input_tokens': 1, 'output_tokens': 1, 'cost': 0,
        }
        self.client.post('/api/v2/ai/generate-pipeline/', {
            'description': 'test', 'model': 'deepseek-chat',
        }, format='json')
        # call_llm should have been called with model='deepseek-chat'
        _, kwargs = mock_call_llm.call_args
        self.assertEqual(kwargs.get('model'), 'deepseek-chat')

    @mock.patch('gaf_ai.views.call_llm')
    def test_json_extraction_from_markdown_code_block(self, mock_call_llm):
        """JSON wrapped in markdown ```json ... ``` blocks is still extracted."""
        graph = {'nodes': [{'id': 'n1'}], 'edges': []}
        mock_call_llm.return_value = {
            'content': f'```json\n{json.dumps(graph)}\n```',
            'input_tokens': 1, 'output_tokens': 1, 'cost': 0,
        }
        resp = self.client.post('/api/v2/ai/generate-pipeline/', {
            'description': 'test',
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # UnifiedResponseMiddleware 包装为 {code, message, data}
        d = resp.data['data']
        self.assertIsNotNone(d['graph_data'])
        self.assertIn('nodes', d['graph_data'])


# ── optimize_pipeline tests ─────────────────────────────────────
class OptimizePipelineTest(TestCase):
    """POST /api/v2/ai/optimize-pipeline/ — LLM optimization suggestions."""

    def setUp(self):
        self.client = APIClient()
        self.user = User.objects.create_user(
            username='opt_user',
            password='TestPass123!',
            role=User.Role.ADMIN,
        )
        self.client.force_authenticate(user=self.user)
        self.pipeline = _make_pipeline(self.user, name='My Pipeline')
        self.task = _make_task()

    def test_unauthenticated_denied(self):
        client = APIClient()
        resp = client.post('/api/v2/ai/optimize-pipeline/', {'pipeline_id': 1}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_missing_pipeline_id_returns_400(self):
        resp = self.client.post('/api/v2/ai/optimize-pipeline/', {}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_nonexistent_pipeline_returns_404(self):
        resp = self.client.post('/api/v2/ai/optimize-pipeline/', {
            'pipeline_id': 99999,
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

    def test_other_users_pipeline_returns_404(self):
        """Pipeline owned by another user → 404 (query filters by user)."""
        other = User.objects.create_user(
            username='other', password='Pass123!', role=User.Role.ADMIN,
        )
        other_pipeline = _make_pipeline(other, name='Other Pipeline')
        resp = self.client.post('/api/v2/ai/optimize-pipeline/', {
            'pipeline_id': other_pipeline.id,
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

    @mock.patch('gaf_ai.views.call_llm')
    def test_successful_optimization_with_suggestions(self, mock_call_llm):
        """LLM returns valid JSON suggestions → extracted and returned."""
        _make_pipeline_execution(self.user, self.task, status='failed', error_message='timeout')
        suggestions = {
            'suggestions': [
                {'type': 'performance', 'message': 'Add retry for step 1'},
                {'type': 'reliability', 'message': 'Increase timeout'},
            ]
        }
        mock_call_llm.return_value = {
            'content': json.dumps(suggestions),
            'input_tokens': 200,
            'output_tokens': 150,
            'cost': 0.003,
        }
        resp = self.client.post('/api/v2/ai/optimize-pipeline/', {
            'pipeline_id': self.pipeline.id,
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # UnifiedResponseMiddleware 包装为 {code, message, data}
        d = resp.data['data']
        self.assertEqual(len(d['suggestions']['suggestions']), 2)
        self.assertEqual(d['usage']['input_tokens'], 200)
        # LLMUsageLog should be created
        self.assertEqual(
            LLMUsageLog.objects.filter(
                user=self.user, call_type='optimize_pipeline'
            ).count(), 1
        )

    @mock.patch('gaf_ai.views.call_llm')
    def test_optimize_llm_returns_non_json_empty_suggestions(self, mock_call_llm):
        """LLM returns plain text → suggestions = {'suggestions': []}."""
        mock_call_llm.return_value = {
            'content': 'I cannot analyze this.',
            'input_tokens': 10, 'output_tokens': 10, 'cost': 0,
        }
        resp = self.client.post('/api/v2/ai/optimize-pipeline/', {
            'pipeline_id': self.pipeline.id,
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # UnifiedResponseMiddleware 包装为 {code, message, data}
        d = resp.data['data']
        self.assertEqual(d['suggestions'], {'suggestions': []})
        self.assertEqual(d['raw_content'], 'I cannot analyze this.')

    @mock.patch('gaf_ai.views.call_llm')
    def test_optimize_llm_returns_error_500(self, mock_call_llm):
        mock_call_llm.return_value = {'error': 'all clients failed'}
        resp = self.client.post('/api/v2/ai/optimize-pipeline/', {
            'pipeline_id': self.pipeline.id,
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)

    @mock.patch('gaf_ai.views.call_llm')
    def test_optimize_includes_execution_history(self, mock_call_llm):
        """call_llm is called with execution context from past TaskExecutions."""
        # Create some executions
        for _ in range(3):
            _make_pipeline_execution(self.user, self.task, status='failed', error_message='err')
        mock_call_llm.return_value = {
            'content': '{"suggestions": []}',
            'input_tokens': 1, 'output_tokens': 1, 'cost': 0,
        }
        self.client.post('/api/v2/ai/optimize-pipeline/', {
            'pipeline_id': self.pipeline.id,
        }, format='json')
        # call_llm should have been called with messages including execution history
        args, _ = mock_call_llm.call_args
        messages = args[0] if args else None
        if messages is None:
            self.skipTest('call_llm signature uses kwargs only')
        # The user message should include execution history JSON
        user_msg = messages[-1]['content']
        self.assertIn('execution_history', user_msg)


# ── ai_usage_stats_view tests ───────────────────────────────────
class AIUsageStatsTest(TestCase):
    """GET /api/v2/ai/usage-stats/ — usage statistics aggregation."""

    def setUp(self):
        self.client = APIClient()
        self.user = User.objects.create_user(
            username='stats_user',
            password='TestPass123!',
            role=User.Role.ADMIN,
        )
        self.client.force_authenticate(user=self.user)

    def test_unauthenticated_denied(self):
        client = APIClient()
        resp = client.get('/api/v2/ai/usage-stats/')
        self.assertEqual(resp.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_empty_logs_returns_zero_stats(self):
        """When no LLMUsageLog entries exist, returns zero defaults."""
        resp = self.client.get('/api/v2/ai/usage-stats/')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # UnifiedResponseMiddleware 包装为 {code, message, data}
        d = resp.data['data']
        self.assertEqual(d['total_requests'], 0)
        self.assertEqual(d['total_tokens'], 0)
        self.assertEqual(d['cost_estimate_usd'], 0)
        self.assertEqual(d['by_model'], [])
        self.assertEqual(d['daily_trend'], [])

    def test_stats_with_logs(self):
        """LLMUsageLog entries are aggregated correctly."""
        LLMUsageLog.objects.create(
            user=self.user,
            model_name='gpt-4o-mini',
            input_tokens=100,
            output_tokens=50,
            cost_estimate=0.005,
            call_type='generate_pipeline',
        )
        LLMUsageLog.objects.create(
            user=self.user,
            model_name='gpt-4o-mini',
            input_tokens=200,
            output_tokens=100,
            cost_estimate=0.010,
            call_type='optimize_pipeline',
        )
        LLMUsageLog.objects.create(
            user=self.user,
            model_name='deepseek-chat',
            input_tokens=50,
            output_tokens=25,
            cost_estimate=0.001,
            call_type='qa',
        )
        resp = self.client.get('/api/v2/ai/usage-stats/')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # UnifiedResponseMiddleware 包装为 {code, message, data}
        d = resp.data['data']
        self.assertEqual(d['total_requests'], 3)
        # 100+50 + 200+100 + 50+25 = 525
        self.assertEqual(d['total_tokens'], 525)
        self.assertEqual(d['avg_tokens_per_request'], 175)
        # by_model: gpt-4o-mini (2 req, 450 tokens), deepseek-chat (1 req, 75 tokens)
        models = {m['model']: m for m in d['by_model']}
        self.assertEqual(models['gpt-4o-mini']['requests'], 2)
        self.assertEqual(models['gpt-4o-mini']['tokens'], 450)
        self.assertEqual(models['deepseek-chat']['requests'], 1)

    def test_days_filter(self):
        """?days=N filters logs to last N days."""
        # Recent log (today)
        LLMUsageLog.objects.create(
            user=self.user, model_name='m1',
            input_tokens=10, output_tokens=5, cost_estimate=0,
        )
        # Old log (30 days ago) — set created_at manually
        old_log = LLMUsageLog.objects.create(
            user=self.user, model_name='m2',
            input_tokens=100, output_tokens=50, cost_estimate=0,
        )
        LLMUsageLog.objects.filter(pk=old_log.pk).update(
            created_at=timezone.now() - timedelta(days=30)
        )

        resp = self.client.get('/api/v2/ai/usage-stats/?days=7')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # UnifiedResponseMiddleware 包装为 {code, message, data}
        # Only 1 recent log within 7 days
        self.assertEqual(resp.data['data']['total_requests'], 1)


# ── ai_chat_view tests (config-missing path only) ───────────────
class AIChatViewTest(TestCase):
    """POST /api/v2/ai/chat/ — config-missing path.

    Full LLM-backed path is integration-tested elsewhere; here we
    test the graceful degrade when LLMConfig is missing/inactive.
    """

    def setUp(self):
        self.client = APIClient()
        self.user = User.objects.create_user(
            username='chat_user',
            password='TestPass123!',
            role=User.Role.ADMIN,
        )
        self.client.force_authenticate(user=self.user)

    def test_unauthenticated_denied(self):
        client = APIClient()
        resp = client.post('/api/v2/ai/chat/', {'message': 'hi'}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_missing_message_returns_400(self):
        resp = self.client.post('/api/v2/ai/chat/', {}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_empty_message_returns_400(self):
        resp = self.client.post('/api/v2/ai/chat/', {'message': ''}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_no_llm_config_returns_config_missing(self):
        """When no LLMConfig exists, returns reply with config_missing=True."""
        from settings.models import LLMConfig
        LLMConfig.objects.all().delete()

        resp = self.client.post('/api/v2/ai/chat/', {'message': 'hello'}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # UnifiedResponseMiddleware 包装为 {code, message, data}
        d = resp.data['data']
        self.assertTrue(d['config_missing'])
        self.assertIn('LLM', d['reply'])
        self.assertEqual(d['tokens_used'], 0)

    def test_inactive_llm_config_returns_config_missing(self):
        """When LLMConfig exists but is_active=False, returns config_missing."""
        from settings.models import LLMConfig
        LLMConfig.objects.all().delete()
        LLMConfig.objects.create(
            provider='openai',
            api_key='sk-test',
            is_active=False,
        )

        resp = self.client.post('/api/v2/ai/chat/', {'message': 'hello'}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # UnifiedResponseMiddleware 包装为 {code, message, data}
        self.assertTrue(resp.data['data']['config_missing'])

    def test_llm_config_without_api_key_returns_config_missing(self):
        """When LLMConfig has empty api_key, returns config_missing."""
        from settings.models import LLMConfig
        LLMConfig.objects.all().delete()
        LLMConfig.objects.create(
            provider='openai',
            api_key='',
            is_active=True,
        )

        resp = self.client.post('/api/v2/ai/chat/', {'message': 'hello'}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # UnifiedResponseMiddleware 包装为 {code, message, data}
        self.assertTrue(resp.data['data']['config_missing'])
