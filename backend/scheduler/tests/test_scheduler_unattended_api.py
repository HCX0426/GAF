"""Unattended 控制 API（start / stop / pause / resume / preflight / status）。

从 ``test_scheduler.py`` 按场景拆出（TD-437）: 只搬代码, 断言未改。
"""
import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse
from gaf_core.error_codes import ErrorCode
from rest_framework import status
from rest_framework.test import APIClient

from gamestate.models import GameProfile

pytestmark = pytest.mark.e2e


def _unwrap(res):
    """适配 unified_response 信封。优先取 resp.data['data'], 降级到 resp.data 兼容裸响应。"""
    data = res.data
    if (isinstance(data, dict) and 'data' in data
            and 'code' in data and 'message' in data):
        return data['data']
    return data


# =========================================================================
# Unattended Control API Tests (from test_unattended.py)
# =========================================================================

UserModel = get_user_model()


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def api_client():
    """Create authenticated API client for unattended endpoints."""
    client = APIClient()
    user, _ = UserModel.objects.get_or_create(
        username='test_unattended',
        defaults={'email': 'test@gaf.local', 'is_active': True},
    )
    client.force_authenticate(user=user)
    return client


@pytest.fixture
def game_profile(db):
    """GameProfile for unattended control tests (P-011 required param)."""
    return GameProfile.objects.create(game_name='Game-Unattended-Test')


# ---------------------------------------------------------------------------
# Helpers — every call site passes the P-011 required parameter
# ---------------------------------------------------------------------------

def _start(client, game_profile_id, **extra):
    """POST unattended-start with game_profile_id (P-011 required)."""
    payload = {'game_profile_id': game_profile_id, **extra}
    return client.post(reverse('unattended-start'), data=payload, format='json')


def _stop(client, session_id, reason='manual'):
    """POST unattended-stop with session_id (P-011 required)."""
    return client.post(
        reverse('unattended-stop'),
        data={'session_id': session_id, 'reason': reason},
        format='json',
    )


def _pause(client, session_id):
    """POST unattended-pause with session_id (P-011 required)."""
    return client.post(
        reverse('unattended-pause'),
        data={'session_id': session_id},
        format='json',
    )


def _resume(client, session_id):
    """POST unattended-resume with session_id (P-011 required)."""
    return client.post(
        reverse('unattended-resume'),
        data={'session_id': session_id},
        format='json',
    )


@pytest.mark.django_db
class TestUnattendedStart:
    """Tests for unattended start API (P-011: scoped by game_profile_id)."""

    def test_start_success(self, api_client, game_profile):
        """POST start with game_profile_id returns 200 and running status."""
        res = _start(api_client, game_profile.id, reason='test')
        assert res.status_code == status.HTTP_200_OK
        body = _unwrap(res)
        assert body['status'] == 'running'
        assert body['session_id'] is not None
        assert body['game_profile_id'] == game_profile.id
        assert body['game_profile_name'] == game_profile.game_name
        assert body['started_at'] is not None
        # No devices configured in test -> dispatched_count == 0
        assert body['dispatched_count'] == 0

    def test_start_missing_game_profile_id_returns_400(self, api_client):
        """POST start without game_profile_id returns 400 missing_game_profile_id."""
        res = api_client.post(reverse('unattended-start'), format='json')
        assert res.status_code == status.HTTP_400_BAD_REQUEST
        assert res.data['code'] == ErrorCode.INVALID_PARAMS

    def test_start_already_running_returns_409(self, api_client, game_profile):
        """Repeated start with the same game_profile returns 409 already_running."""
        _start(api_client, game_profile.id)
        res = _start(api_client, game_profile.id)
        assert res.status_code == status.HTTP_409_CONFLICT
        assert res.data['code'] == ErrorCode.INVALID_PARAMS


@pytest.mark.django_db
class TestUnattendedStop:
    """Tests for unattended stop API (P-011: operates by session_id)."""

    def test_stop_success(self, api_client, game_profile):
        """POST stop with session_id returns stopped status."""
        start_res = _start(api_client, game_profile.id)
        session_id = _unwrap(start_res)['session_id']

        res = _stop(api_client, session_id, reason='manual')
        assert res.status_code == status.HTTP_200_OK
        body = _unwrap(res)
        assert body['status'] == 'stopped'
        assert body['stop_reason'] == 'manual'
        assert body['session_id'] == session_id
        assert body['stopped_at'] is not None

    def test_stop_session_not_found_returns_404(self, api_client):
        """POST stop with unknown session_id returns 404 session_not_found."""
        res = _stop(api_client, session_id=999999)
        assert res.status_code == status.HTTP_404_NOT_FOUND
        assert res.data['code'] == ErrorCode.NOT_FOUND

    def test_stop_already_stopped_returns_409(self, api_client, game_profile):
        """POST stop on a STOPPED session returns 409 already_stopped."""
        start_res = _start(api_client, game_profile.id)
        session_id = _unwrap(start_res)['session_id']
        _stop(api_client, session_id)
        res = _stop(api_client, session_id)
        assert res.status_code == status.HTTP_409_CONFLICT
        assert res.data['code'] == ErrorCode.INVALID_PARAMS


@pytest.mark.django_db
class TestUnattendedPauseResume:
    """Tests for pause/resume API (P-011: operates by session_id)."""

    def test_pause_success(self, api_client, game_profile):
        """POST pause on a RUNNING session returns paused."""
        start_res = _start(api_client, game_profile.id)
        session_id = _unwrap(start_res)['session_id']

        res = _pause(api_client, session_id)
        assert res.status_code == status.HTTP_200_OK
        body = _unwrap(res)
        assert body['status'] == 'paused'
        assert body['session_id'] == session_id

    def test_pause_session_not_found_returns_404(self, api_client):
        """POST pause with unknown session_id returns 404 session_not_found."""
        res = _pause(api_client, session_id=999999)
        assert res.status_code == status.HTTP_404_NOT_FOUND
        assert res.data['code'] == ErrorCode.NOT_FOUND

    def test_pause_not_running_returns_409(self, api_client, game_profile):
        """POST pause on a PAUSED session returns 409 not_running."""
        start_res = _start(api_client, game_profile.id)
        session_id = _unwrap(start_res)['session_id']
        _pause(api_client, session_id)
        res = _pause(api_client, session_id)
        assert res.status_code == status.HTTP_409_CONFLICT
        assert res.data['code'] == ErrorCode.INVALID_PARAMS

    def test_resume_success(self, api_client, game_profile):
        """POST resume on a PAUSED session returns running."""
        start_res = _start(api_client, game_profile.id)
        session_id = _unwrap(start_res)['session_id']
        _pause(api_client, session_id)

        res = _resume(api_client, session_id)
        assert res.status_code == status.HTTP_200_OK
        body = _unwrap(res)
        assert body['status'] == 'running'
        assert body['session_id'] == session_id

    def test_resume_session_not_found_returns_404(self, api_client):
        """POST resume with unknown session_id returns 404 session_not_found."""
        res = _resume(api_client, session_id=999999)
        assert res.status_code == status.HTTP_404_NOT_FOUND
        assert res.data['code'] == ErrorCode.NOT_FOUND

    def test_resume_not_paused_returns_409(self, api_client, game_profile):
        """POST resume on a RUNNING session returns 409 not_paused."""
        start_res = _start(api_client, game_profile.id)
        session_id = _unwrap(start_res)['session_id']
        res = _resume(api_client, session_id)
        assert res.status_code == status.HTTP_409_CONFLICT
        assert res.data['code'] == ErrorCode.INVALID_PARAMS


@pytest.mark.django_db
class TestUnattendedPreflight:
    """Tests for preflight checklist API (unchanged by P-011)."""

    def test_preflight_returns_checks(self, api_client):
        """Preflight API returns 5 check items."""
        url = reverse('unattended-preflight')
        res = api_client.get(url)
        assert res.status_code == status.HTTP_200_OK
        checks = _unwrap(res).get('checks', [])
        assert len(checks) == 5
        check_types = {c['check_type'] for c in checks}
        expected_types = {
            'device_online', 'account_valid', 'resource_ready',
            'agent_connection', 'scheduler_rules',
        }
        assert check_types == expected_types

    def test_preflight_has_overall_status(self, api_client):
        """Preflight result includes an overall field."""
        url = reverse('unattended-preflight')
        res = api_client.get(url)
        assert res.status_code == status.HTTP_200_OK
        overall = _unwrap(res).get('overall')
        assert overall in ('pass', 'fail', 'warning')

    def test_preflight_can_start_field(self, api_client):
        """can_start field is a boolean."""
        url = reverse('unattended-preflight')
        res = api_client.get(url)
        assert isinstance(_unwrap(res).get('can_start'), bool)


@pytest.mark.django_db
class TestUnattendedStatus:
    """Tests for status matrix API (P-011: active_sessions + mode_status)."""

    def test_status_returns_matrix(self, api_client):
        """Status API returns a matrix list."""
        url = reverse('unattended-status')
        res = api_client.get(url)
        assert res.status_code == status.HTTP_200_OK
        matrix = _unwrap(res).get('matrix', [])
        assert isinstance(matrix, list)

    def test_status_mode_field(self, api_client):
        """mode_status is one of the valid values."""
        url = reverse('unattended-status')
        res = api_client.get(url)
        mode = _unwrap(res).get('mode_status')
        assert mode in ('running', 'paused', 'stopped')

    def test_status_no_session_returns_stopped(self, api_client):
        """Status with no active session returns mode_status=stopped + empty list."""
        res = api_client.get(reverse('unattended-status'))
        assert res.status_code == status.HTTP_200_OK
        body = _unwrap(res)
        assert body['mode_status'] == 'stopped'
        assert body['active_sessions'] == []

    def test_status_running_session_returns_running(self, api_client, game_profile):
        """Status with a RUNNING session returns mode_status=running + 1 entry."""
        _start(api_client, game_profile.id)
        res = api_client.get(reverse('unattended-status'))
        assert res.status_code == status.HTTP_200_OK
        body = _unwrap(res)
        assert body['mode_status'] == 'running'
        active = body['active_sessions']
        assert len(active) == 1
        assert active[0]['game_profile_id'] == game_profile.id
        assert active[0]['game_profile_name'] == game_profile.game_name


@pytest.mark.django_db
class TestUnattendedQueue:
    """Tests for execution queue API (unchanged by P-011)."""

    def test_queue_returns_list(self, api_client):
        """Queue API returns a task list."""
        url = reverse('unattended-queue')
        res = api_client.get(url)
        assert res.status_code == status.HTTP_200_OK
        queue = _unwrap(res).get('queue', [])
        assert isinstance(queue, list)

    def test_queue_limit_param(self, api_client):
        """limit param caps the returned count."""
        url = reverse('unattended-queue') + '?limit=3'
        res = api_client.get(url)
        queue = _unwrap(res).get('queue', [])
        assert len(queue) <= 3


@pytest.mark.django_db
class TestUnattendedProgress:
    """Tests for today progress API (unchanged by P-011)."""

    def test_progress_returns_stats(self, api_client):
        """Progress API returns statistics fields."""
        url = reverse('unattended-progress')
        res = api_client.get(url)
        assert res.status_code == status.HTTP_200_OK
        body = _unwrap(res)
        required_fields = [
            'date', 'total_accounts', 'completed',
            'success', 'failed', 'skipped', 'success_rate',
        ]
        for field in required_fields:
            assert field in body, f"missing field: {field}"

    def test_progress_rate_range(self, api_client):
        """success_rate is within 0-100."""
        url = reverse('unattended-progress')
        res = api_client.get(url)
        rate = _unwrap(res).get('success_rate', 0)
        assert 0 <= rate <= 100
