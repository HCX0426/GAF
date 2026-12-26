"""异常检测视图与错误分类 / 严重度 / 模式抽取纯函数。

从 ``test_views.py`` 按被测单元拆出（TD-437）: 只搬代码, 断言未改。
"""
from unittest import mock

from django.test import TestCase
from rest_framework import status
from rest_framework.test import APIClient

from accounts.models import User
from gaf_ai.tests.views_test_helpers import _make_execution, _make_task
from gaf_ai.views_anomaly import (
    _categorize_error,
    _estimate_severity,
    _extract_patterns,
)


class CategorizeErrorTest(TestCase):
    """_categorize_error: keyword-based classification."""

    def test_timeout_keywords(self):
        self.assertEqual(_categorize_error('Operation timed out after 30s'), 'timeout')
        self.assertEqual(_categorize_error('Request timeout'), 'timeout')

    def test_recognition_keywords(self):
        self.assertEqual(_categorize_error('Template not found in screenshot'), 'recognition')
        self.assertEqual(_categorize_error('Image match threshold too high'), 'recognition')

    def test_device_keywords(self):
        self.assertEqual(_categorize_error('ADB connection refused'), 'device')
        self.assertEqual(_categorize_error('Network unreachable'), 'device')

    def test_permission_keywords(self):
        self.assertEqual(_categorize_error('Permission denied'), 'permission')
        self.assertEqual(_categorize_error('access forbidden to resource'), 'permission')

    def test_resource_keywords(self):
        self.assertEqual(_categorize_error('Out of memory (OOM)'), 'resource')
        self.assertEqual(_categorize_error('Process killed: oom'), 'resource')

    def test_unknown_fallback(self):
        self.assertEqual(_categorize_error('Something weird happened'), 'unknown')
        self.assertEqual(_categorize_error(''), 'unknown')

    def test_case_insensitive(self):
        """Keywords match regardless of case."""
        self.assertEqual(_categorize_error('TIMEOUT'), 'timeout')
        self.assertEqual(_categorize_error('Connection Refused'), 'device')


class EstimateSeverityTest(TestCase):
    """_estimate_severity: count + category → severity level."""

    def test_count_based_critical(self):
        """count >= 10 → critical."""
        self.assertEqual(_estimate_severity(10, 'unknown'), 'critical')
        self.assertEqual(_estimate_severity(15, 'recognition'), 'critical')

    def test_count_based_high(self):
        """5 <= count < 10 → high (for non-critical categories)."""
        self.assertEqual(_estimate_severity(5, 'unknown'), 'high')
        self.assertEqual(_estimate_severity(8, 'recognition'), 'high')

    def test_count_based_medium(self):
        """3 <= count < 5 → medium (for non-critical/high categories)."""
        self.assertEqual(_estimate_severity(3, 'unknown'), 'medium')
        self.assertEqual(_estimate_severity(4, 'recognition'), 'medium')

    def test_count_based_low(self):
        """count < 3 → low (for non-critical/high/medium categories)."""
        self.assertEqual(_estimate_severity(1, 'unknown'), 'low')
        self.assertEqual(_estimate_severity(2, 'recognition'), 'low')

    def test_device_category_always_critical(self):
        """device category → critical regardless of count."""
        self.assertEqual(_estimate_severity(1, 'device'), 'critical')
        self.assertEqual(_estimate_severity(2, 'device'), 'critical')

    def test_permission_category_always_critical(self):
        """permission category → critical regardless of count."""
        self.assertEqual(_estimate_severity(1, 'permission'), 'critical')

    def test_resource_category_always_high(self):
        """resource category → high (or critical if count >= 10)."""
        self.assertEqual(_estimate_severity(1, 'resource'), 'high')
        self.assertEqual(_estimate_severity(10, 'resource'), 'critical')


class ExtractPatternsTest(TestCase):
    """_extract_patterns: regex normalization + Counter grouping."""

    def test_empty_input_returns_empty(self):
        self.assertEqual(_extract_patterns([], min_occurrences=2), [])

    def test_single_message_below_threshold(self):
        """Single occurrence < min_occurrences → no patterns."""
        result = _extract_patterns(['error once'], min_occurrences=2)
        self.assertEqual(result, [])

    def test_repeated_messages_grouped(self):
        """Identical messages → 1 pattern with occurrence_count=N."""
        msgs = ['timeout error'] * 3
        result = _extract_patterns(msgs, min_occurrences=2)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]['occurrence_count'], 3)
        self.assertEqual(result[0]['pattern_text'], 'timeout error')

    def test_numbers_normalized_to_num(self):
        """Numbers are replaced with <NUM> so similar errors group together."""
        msgs = ['failed after 30s', 'failed after 60s', 'failed after 90s']
        result = _extract_patterns(msgs, min_occurrences=2)
        self.assertEqual(len(result), 1)
        self.assertIn('<NUM>', result[0]['pattern_text'])
        self.assertNotIn('30', result[0]['pattern_text'])

    def test_hashes_normalized(self):
        """Long hex strings are replaced with <HASH>."""
        msgs = [
            'commit abc123def456 failed',
            'commit 7890abcdef1234 failed',
        ]
        result = _extract_patterns(msgs, min_occurrences=2)
        self.assertEqual(len(result), 1)
        self.assertIn('<HASH>', result[0]['pattern_text'])

    def test_paths_normalized(self):
        """File paths are replaced with <PATH>."""
        msgs = [
            'failed to load /app/src/main.py',
            'failed to load /app/src/utils.py',
        ]
        result = _extract_patterns(msgs, min_occurrences=2)
        self.assertEqual(len(result), 1)
        # Note: the regex also strips leading slashes inside the path
        self.assertIn('<PATH>', result[0]['pattern_text'])

    def test_pattern_includes_sample_messages(self):
        """Each pattern includes up to 3 sample original messages."""
        msgs = ['timeout error'] * 5
        result = _extract_patterns(msgs, min_occurrences=2)
        self.assertEqual(len(result), 1)
        self.assertEqual(len(result[0]['sample_messages']), 3)

    def test_pattern_includes_first_seen(self):
        """Each pattern has a first_seen field (first original message)."""
        msgs = ['error A', 'error A']
        result = _extract_patterns(msgs, min_occurrences=2)
        self.assertEqual(result[0]['first_seen'], 'error A')

    def test_pattern_includes_category_and_severity(self):
        """Each pattern has category and severity fields."""
        msgs = ['timeout error'] * 5
        result = _extract_patterns(msgs, min_occurrences=2)
        self.assertEqual(result[0]['category'], 'timeout')
        self.assertEqual(result[0]['severity'], 'high')

    def test_patterns_sorted_by_count_descending(self):
        """Most frequent patterns come first."""
        msgs = ['rare error', 'common error', 'common error', 'common error']
        result = _extract_patterns(msgs, min_occurrences=1)
        self.assertEqual(len(result), 2)
        self.assertEqual(result[0]['occurrence_count'], 3)
        self.assertEqual(result[1]['occurrence_count'], 1)

    def test_max_20_patterns_returned(self):
        """Pattern list is capped at 20 entries."""
        # Generate 25 distinct patterns with 2 occurrences each.
        # Use non-numeric, non-hex labels so normalization doesn't
        # collapse them (digits → <NUM>, hex → <HASH>).
        labels = ['alpha', 'beta', 'gamma', 'delta', 'epsilon',
                  'zeta', 'eta', 'theta', 'iota', 'kappa',
                  'lambda', 'mu', 'nu', 'xi', 'omicron',
                  'pi', 'rho', 'sigma', 'tau', 'upsilon',
                  'phi', 'chi', 'psi', 'omega', 'final']
        msgs = []
        for label in labels:
            msgs.append(f'distinct error {label} variant')
            msgs.append(f'distinct error {label} variant')
        result = _extract_patterns(msgs, min_occurrences=2)
        self.assertEqual(len(result), 20)

    def test_pattern_text_truncated_to_200_chars(self):
        """Long pattern text is truncated to 200 chars."""
        long_msg = 'x' * 300
        msgs = [long_msg, long_msg]
        result = _extract_patterns(msgs, min_occurrences=2)
        self.assertEqual(len(result[0]['pattern_text']), 200)

    def test_min_occurrences_filter(self):
        """Patterns below min_occurrences are excluded."""
        msgs = ['frequent', 'frequent', 'rare']
        result = _extract_patterns(msgs, min_occurrences=2)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]['pattern_text'], 'frequent')


# ── View integration tests ───────────────────────────────────────
class AnomalyDetectionViewTest(TestCase):
    """POST /api/v2/ai/anomaly-detection/ — integration with DB + LLM."""

    def setUp(self):
        self.client = APIClient()
        self.user = User.objects.create_user(
            username='anomaly_user',
            password='TestPass123!',
            role=User.Role.ADMIN,
        )
        self.client.force_authenticate(user=self.user)
        self.task = _make_task()

    def test_unauthenticated_denied(self):
        """Anonymous request → 401."""
        client = APIClient()
        resp = client.post('/api/v2/ai/anomaly-detection/', {}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_no_failed_executions_returns_empty_patterns(self):
        """When user has no failed executions, returns empty pattern list."""
        resp = self.client.post('/api/v2/ai/anomaly-detection/', {}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # UnifiedResponseMiddleware 包装为 {code, message, data}
        d = resp.data['data']
        self.assertEqual(d['patterns'], [])
        self.assertEqual(d['total_analyzed'], 0)
        self.assertEqual(d['stats']['failed_count'], 0)

    @mock.patch('gaf_ai.views_anomaly.call_llm')
    def test_failed_executions_extract_patterns(self, mock_call_llm):
        """Failed executions with repeated errors → pattern extracted."""
        mock_call_llm.return_value = {
            'content': 'Root cause: timeout. Fix: increase timeout.',
            'model': 'gpt-4o-mini',
        }
        # Create 3 failed executions with similar error messages
        for _ in range(3):
            _make_execution(
                self.task, self.user, status='failed',
                error_message='timeout after 30s',
            )
        # Create 1 success execution (should be counted in total_count)
        _make_execution(
            self.task, self.user, status='success',
            error_message='',
        )

        resp = self.client.post('/api/v2/ai/anomaly-detection/', {}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # UnifiedResponseMiddleware 包装为 {code, message, data}
        d = resp.data['data']
        self.assertEqual(len(d['patterns']), 1)
        self.assertEqual(d['patterns'][0]['occurrence_count'], 3)
        self.assertEqual(d['patterns'][0]['category'], 'timeout')
        self.assertEqual(d['stats']['failed_count'], 3)
        self.assertEqual(d['stats']['total_count'], 4)
        # LLM analysis should be present (call_llm was mocked)
        self.assertIsNotNone(d['llm_analysis'])
        mock_call_llm.assert_called_once()

    @mock.patch('gaf_ai.views_anomaly.call_llm')
    def test_llm_failure_graceful_degrade(self, mock_call_llm):
        """When call_llm raises, llm_analysis is None but patterns still returned."""
        mock_call_llm.side_effect = Exception('LLM unavailable')
        for _ in range(2):
            _make_execution(
                self.task, self.user, status='failed',
                error_message='permission denied',
            )

        resp = self.client.post('/api/v2/ai/anomaly-detection/', {}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # UnifiedResponseMiddleware 包装为 {code, message, data}
        d = resp.data['data']
        self.assertEqual(len(d['patterns']), 1)
        self.assertIsNone(d['llm_analysis'])

    @mock.patch('gaf_ai.views_anomaly.call_llm')
    def test_llm_returns_error_no_analysis(self, mock_call_llm):
        """When call_llm returns {'error': ...}, llm_analysis stays None."""
        mock_call_llm.return_value = {'error': 'all clients failed'}
        for _ in range(2):
            _make_execution(
                self.task, self.user, status='failed',
                error_message='connection refused',
            )

        resp = self.client.post('/api/v2/ai/anomaly-detection/', {}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # UnifiedResponseMiddleware 包装为 {code, message, data}
        self.assertIsNone(resp.data['data']['llm_analysis'])

    def test_days_filter_excludes_old_failures(self):
        """days=1 excludes failures older than 1 day."""
        # Recent failure (within 1 day)
        _make_execution(
            self.task, self.user, status='failed',
            error_message='recent error', days_ago=0,
        )
        # Old failure (3 days ago)
        _make_execution(
            self.task, self.user, status='failed',
            error_message='old error', days_ago=3,
        )

        resp = self.client.post(
            '/api/v2/ai/anomaly-detection/',
            {'days': 1, 'min_occurrences': 1},
            format='json',
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # UnifiedResponseMiddleware 包装为 {code, message, data}
        # Only 1 failure within 1 day, so total_analyzed=1
        self.assertEqual(resp.data['data']['total_analyzed'], 1)

    def test_user_isolation(self):
        """Failures from other users are not counted."""
        other_user = User.objects.create_user(
            username='other_user',
            password='TestPass123!',
            role=User.Role.ADMIN,
        )
        # Other user's failures
        for _ in range(5):
            _make_execution(
                self.task, other_user, status='failed',
                error_message='other user timeout',
            )
        # My success
        _make_execution(
            self.task, self.user, status='success',
            error_message='',
        )

        resp = self.client.post(
            '/api/v2/ai/anomaly-detection/',
            {'min_occurrences': 1},
            format='json',
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # UnifiedResponseMiddleware 包装为 {code, message, data}
        d = resp.data['data']
        # I have 0 failures
        self.assertEqual(d['stats']['failed_count'], 0)
        self.assertEqual(d['patterns'], [])

    def test_failure_rate_calculation(self):
        """stats.failure_rate is computed as failed/total*100."""
        for _ in range(3):
            _make_execution(self.task, self.user, status='failed', error_message='err')
        for _ in range(7):
            _make_execution(self.task, self.user, status='success', error_message='')

        resp = self.client.post(
            '/api/v2/ai/anomaly-detection/',
            {'min_occurrences': 1},
            format='json',
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # UnifiedResponseMiddleware 包装为 {code, message, data}
        stats = resp.data['data']['stats']
        self.assertEqual(stats['failed_count'], 3)
        self.assertEqual(stats['total_count'], 10)
        self.assertEqual(stats['failure_rate'], 30.0)

    def test_min_occurrences_param_respected(self):
        """min_occurrences=3 excludes patterns with only 2 occurrences."""
        for _ in range(2):
            _make_execution(
                self.task, self.user, status='failed',
                error_message='rare error',
            )

        resp = self.client.post(
            '/api/v2/ai/anomaly-detection/',
            {'min_occurrences': 3},
            format='json',
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # UnifiedResponseMiddleware 包装为 {code, message, data}
        # 2 occurrences < min_occurrences=3 → no patterns
        self.assertEqual(resp.data['data']['patterns'], [])

    def test_executions_without_error_message_skipped(self):
        """Failed executions with empty error_message are not analyzed."""
        _make_execution(
            self.task, self.user, status='failed',
            error_message='',  # empty
        )

        resp = self.client.post(
            '/api/v2/ai/anomaly-detection/',
            {'min_occurrences': 1},
            format='json',
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # UnifiedResponseMiddleware 包装为 {code, message, data}
        d = resp.data['data']
        # failed_count counts all failed (1), but total_analyzed only
        # counts those with non-empty error_message (0)
        self.assertEqual(d['stats']['failed_count'], 1)
        self.assertEqual(d['total_analyzed'], 0)
        self.assertEqual(d['patterns'], [])

    def test_summary_string_includes_counts(self):
        """Response summary mentions day count and pattern count."""
        for _ in range(2):
            _make_execution(
                self.task, self.user, status='failed',
                error_message='recurring error',
            )

        resp = self.client.post(
            '/api/v2/ai/anomaly-detection/',
            {'days': 7, 'min_occurrences': 1},
            format='json',
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # UnifiedResponseMiddleware 包装为 {code, message, data}
        summary = resp.data['data']['summary']
        self.assertIn('7', summary)
        self.assertIn('1', summary)  # 1 pattern
