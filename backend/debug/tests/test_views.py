"""Tests for debug.views (API layer).

Covers: CrashReport CRUD, DebugLogArchive CRUD + analyze action,
LLMAnalysisResult read + review action, permission matrix.

URL prefix: /api/v2/debug/
Global pagination is ON (PageNumberPagination, PAGE_SIZE=20), so list
responses are dicts with 'count', 'next', 'previous', 'results'.
"""

from unittest import mock

from django.test import TestCase
from rest_framework import status
from rest_framework.test import APIClient

from accounts.models import User
from debug.models import (
    CrashReport,
    DebugLogArchive,
    LLMAnalysisResult,
)
from skills.models import SkillDefinition

CRASH_URL = '/api/v2/debug/crash-reports/'
DEBUG_LOG_URL = '/api/v2/debug/debug-logs/'
ANALYSIS_URL = '/api/v2/debug/analysis-results/'


def _login(client, username, password):
    """Login and set Bearer token on client."""
    resp = client.post('/api/v2/accounts/auth/login/', {
        'username': username, 'password': password,
    }, format='json')
    assert resp.status_code == 200, f'Login failed: {resp.status_code} {resp.data}'
    assert isinstance(resp.data, dict), f'Login resp not dict: {resp.data}'
    # Task 4.49 (P0-12, 2026-07-28): 修复 token 取值路径 (unified_response 信封)。
    if isinstance(resp.data.get('data'), dict) and 'access' in resp.data['data']:
        token = resp.data['data']['access']
    elif 'access' in resp.data:
        token = resp.data['access']
    else:
        raise AssertionError(f'Login resp missing access token: {resp.data}')
    client.credentials(HTTP_AUTHORIZATION=f'Bearer {token}')
    return resp


def _unwrap(resp):
    """适配 unified_response 信封。优先取 resp.data['data'], 降级到 resp.data 兼容裸响应。"""
    data = resp.data
    if (isinstance(data, dict) and 'data' in data
            and 'code' in data and 'message' in data):
        return data['data']
    return data


def _get_results(resp):
    """Extract results list from a possibly-paginated response."""
    data = _unwrap(resp)
    if isinstance(data, dict) and 'results' in data:
        return data['results']
    return data


def _make_skill(name='Analyze Skill', version='1.0'):
    return SkillDefinition.objects.create(
        name=name, yaml_content='key: value', version=version,
    )


class CrashReportViewSetTests(TestCase):
    """CrashReport ViewSet: CRUD (view read, manage write), filter, search."""

    def setUp(self):
        self.client = APIClient()
        self.admin = User.objects.create_user(
            username='crash_admin', password='AdminPass123!', role=User.Role.ADMIN,
        )
        _login(self.client, 'crash_admin', 'AdminPass123!')

    def test_list_empty(self):
        resp = self.client.get(CRASH_URL)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(len(_get_results(resp)), 0)

    def test_create_crash_report(self):
        resp = self.client.post(CRASH_URL, {
            'component': 'agent',
            'error_type': 'RuntimeError',
            'stack_trace': 'trace line 1',
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        self.assertEqual(_unwrap(resp)['component'], 'agent')

    def test_create_with_service_name_alias(self):
        # TD-084: service_name (source='component', required=False) can now
        # be used alone. Previously `component` was auto-required by
        # ModelSerializer (model CharField has no blank=True), so validation
        # rejected the request before create() could map the alias. The fix
        # adds extra_kwargs={'component': {'required': False}} so create()
        # receives the alias and applies setdefault('component', service_name).
        resp = self.client.post(CRASH_URL, {
            'service_name': 'backend',
            'error_type': 'ValueError',
            'stack_trace': 'trace',
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        self.assertEqual(_unwrap(resp)['component'], 'backend')

    def test_retrieve_crash_report(self):
        crash = CrashReport.objects.create(
            component='agent', error_type='Error', stack_trace='trace',
        )
        resp = self.client.get(f'{CRASH_URL}{crash.id}/')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(_unwrap(resp)['component'], 'agent')

    def test_filter_by_resolved(self):
        CrashReport.objects.create(
            component='a', error_type='e', stack_trace='t', resolved=False,
        )
        CrashReport.objects.create(
            component='b', error_type='e', stack_trace='t', resolved=True,
        )
        resp = self.client.get(f'{CRASH_URL}?resolved=true')
        results = _get_results(resp)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]['component'], 'b')

    def test_search_by_component(self):
        CrashReport.objects.create(
            component='agent-main', error_type='e', stack_trace='t',
        )
        CrashReport.objects.create(
            component='backend-api', error_type='e', stack_trace='t',
        )
        resp = self.client.get(f'{CRASH_URL}?search=agent')
        results = _get_results(resp)
        self.assertEqual(len(results), 1)
        self.assertIn('agent', results[0]['component'])


class DebugLogArchiveViewSetTests(TestCase):
    """DebugLogArchive ViewSet: list/retrieve/create (debug perm), analyze action."""

    def setUp(self):
        self.client = APIClient()
        self.admin = User.objects.create_user(
            username='log_admin', password='AdminPass123!', role=User.Role.ADMIN,
        )
        _login(self.client, 'log_admin', 'AdminPass123!')

    def test_list_debug_logs(self):
        DebugLogArchive.objects.create(zip_file_path='/tmp/a.zip')
        DebugLogArchive.objects.create(zip_file_path='/tmp/b.zip')
        resp = self.client.get(DEBUG_LOG_URL)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(len(_get_results(resp)), 2)

    def test_retrieve_debug_log(self):
        archive = DebugLogArchive.objects.create(zip_file_path='/tmp/x.zip')
        resp = self.client.get(f'{DEBUG_LOG_URL}{archive.id}/')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(_unwrap(resp)['zip_file_path'], '/tmp/x.zip')

    def test_create_sets_uploaded_by(self):
        resp = self.client.post(DEBUG_LOG_URL, {
            'zip_file_path': '/tmp/uploaded.zip',
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        archive = DebugLogArchive.objects.get(pk=_unwrap(resp)['id'])
        self.assertEqual(archive.uploaded_by, self.admin)

    @mock.patch('debug.tasks.analyze_log_archive')
    def test_analyze_success(self, mock_task):
        skill = _make_skill()
        archive = DebugLogArchive.objects.create(zip_file_path='/tmp/log.zip')
        resp = self.client.post(f'{DEBUG_LOG_URL}{archive.id}/analyze/', {
            'skill_id': skill.id,
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        # LLMAnalysisResult was created
        result = LLMAnalysisResult.objects.get(pk=_unwrap(resp)['id'])
        self.assertEqual(result.log_archive, archive)
        self.assertEqual(result.skill, skill)
        # Archive status changed to ANALYZING
        archive.refresh_from_db()
        self.assertEqual(
            archive.analysis_status, DebugLogArchive.AnalysisStatus.ANALYZING,
        )
        # Celery task was triggered
        mock_task.delay.assert_called_once()

    def test_analyze_nonexistent_skill(self):
        archive = DebugLogArchive.objects.create(zip_file_path='/tmp/log.zip')
        resp = self.client.post(f'{DEBUG_LOG_URL}{archive.id}/analyze/', {
            'skill_id': 99999,
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    @mock.patch('debug.tasks.analyze_log_archive')
    def test_analyze_already_analyzing(self, mock_task):
        archive = DebugLogArchive.objects.create(
            zip_file_path='/tmp/log.zip',
            analysis_status=DebugLogArchive.AnalysisStatus.ANALYZING,
        )
        skill = _make_skill()
        resp = self.client.post(f'{DEBUG_LOG_URL}{archive.id}/analyze/', {
            'skill_id': skill.id,
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        mock_task.delay.assert_not_called()


class LLMAnalysisResultViewSetTests(TestCase):
    """LLMAnalysisResult ViewSet: read-only list/retrieve + review action."""

    def setUp(self):
        self.client = APIClient()
        self.admin = User.objects.create_user(
            username='llm_admin', password='AdminPass123!', role=User.Role.ADMIN,
        )
        _login(self.client, 'llm_admin', 'AdminPass123!')
        self.archive = DebugLogArchive.objects.create(zip_file_path='/tmp/log.zip')
        self.result = LLMAnalysisResult.objects.create(log_archive=self.archive)

    def test_list_analysis_results(self):
        LLMAnalysisResult.objects.create(log_archive=self.archive)
        resp = self.client.get(ANALYSIS_URL)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(len(_get_results(resp)), 2)

    def test_retrieve_analysis_result(self):
        resp = self.client.get(f'{ANALYSIS_URL}{self.result.id}/')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)

    def test_review_valid_status(self):
        resp = self.client.put(f'{ANALYSIS_URL}{self.result.id}/review/', {
            'review_status': 'adopted',
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.result.refresh_from_db()
        self.assertEqual(self.result.review_status, LLMAnalysisResult.ReviewStatus.ADOPTED)

    def test_review_invalid_status(self):
        resp = self.client.put(f'{ANALYSIS_URL}{self.result.id}/review/', {
            'review_status': 'invalid_status',
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)


class DebugPermissionTests(TestCase):
    """Permission matrix: viewer no access, operator debug access, admin full."""

    def setUp(self):
        self.client = APIClient()
        self.viewer = User.objects.create_user(
            username='d_viewer', password='ViewerPass123!', role=User.Role.VIEWER,
        )
        self.operator = User.objects.create_user(
            username='d_operator', password='OpPass123!', role=User.Role.OPERATOR,
        )
        self.admin = User.objects.create_user(
            username='d_admin', password='AdminPass123!', role=User.Role.ADMIN,
        )

    def test_unauthenticated_denied(self):
        resp = self.client.get(CRASH_URL)
        self.assertEqual(resp.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_viewer_can_read_crash_reports(self):
        _login(self.client, 'd_viewer', 'ViewerPass123!')
        resp = self.client.get(CRASH_URL)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)

    def test_viewer_cannot_create_crash_report(self):
        _login(self.client, 'd_viewer', 'ViewerPass123!')
        resp = self.client.post(CRASH_URL, {
            'component': 'a', 'error_type': 'e', 'stack_trace': 't',
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_operator_cannot_create_crash_report(self):
        _login(self.client, 'd_operator', 'OpPass123!')
        resp = self.client.post(CRASH_URL, {
            'component': 'a', 'error_type': 'e', 'stack_trace': 't',
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_admin_can_create_crash_report(self):
        _login(self.client, 'd_admin', 'AdminPass123!')
        resp = self.client.post(CRASH_URL, {
            'component': 'a', 'error_type': 'e', 'stack_trace': 't',
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)

    def test_viewer_cannot_access_debug_logs(self):
        _login(self.client, 'd_viewer', 'ViewerPass123!')
        resp = self.client.get(DEBUG_LOG_URL)
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_operator_can_access_debug_logs(self):
        _login(self.client, 'd_operator', 'OpPass123!')
        resp = self.client.get(DEBUG_LOG_URL)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)

    def test_viewer_cannot_access_analysis_results(self):
        _login(self.client, 'd_viewer', 'ViewerPass123!')
        resp = self.client.get(ANALYSIS_URL)
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_operator_can_access_analysis_results(self):
        _login(self.client, 'd_operator', 'OpPass123!')
        resp = self.client.get(ANALYSIS_URL)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
