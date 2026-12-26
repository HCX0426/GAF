"""P-011 多会话并行 API（会话记录按 game_profile 归属）。

从 ``test_scheduler.py`` 按场景拆出（TD-437）: 只搬代码, 断言未改。
"""
import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse
from gaf_core.error_codes import ErrorCode
from rest_framework import status
from rest_framework.test import APIClient

from gamestate.models import GameProfile
from scheduler.models import UnattendedSession
from scheduler.tests.scheduler_api_helpers import _pause, _resume, _start, _stop

UserModel = get_user_model()

pytestmark = pytest.mark.e2e


def _unwrap(res):
    """适配 unified_response 信封。优先取 resp.data['data'], 降级到 resp.data 兼容裸响应。"""
    data = res.data
    if (isinstance(data, dict) and 'data' in data
            and 'code' in data and 'message' in data):
        return data['data']
    return data


# =========================================================================
# P-011: UnattendedSession multi-session parallel API tests
# =========================================================================

@pytest.fixture
def api_client_p011():
    """Create authenticated API client for P-011 session tests."""
    client = APIClient()
    user, _ = UserModel.objects.get_or_create(
        username='test_p011_session',
        defaults={'email': 'p011@gaf.local', 'is_active': True},
    )
    client.force_authenticate(user=user)
    return client


@pytest.fixture
def game_profile_a(db):
    """GameProfile A for multi-session tests."""
    return GameProfile.objects.create(game_name='GameA-P011')


@pytest.fixture
def game_profile_b(db):
    """GameProfile B for multi-session tests."""
    return GameProfile.objects.create(game_name='GameB-P011')


@pytest.mark.django_db
class TestUnattendedSessionStart:
    """P-011: start creates a DB session record scoped to game_profile."""

    def test_start_creates_session_record(self, api_client_p011, game_profile_a):
        """POST start with game_profile_id creates UnattendedSession(RUNNING)."""
        res = _start(api_client_p011, game_profile_a.id, reason='p011-test')
        assert res.status_code == status.HTTP_200_OK
        body = _unwrap(res)
        assert body['status'] == 'running'
        assert 'session_id' in body
        assert body['game_profile_id'] == game_profile_a.id
        assert body['game_profile_name'] == game_profile_a.game_name
        assert body['started_at'] is not None
        # No devices configured in test → dispatched_count == 0
        assert body['dispatched_count'] == 0

        session = UnattendedSession.objects.get(id=body['session_id'])
        assert session.status == UnattendedSession.Status.RUNNING
        assert session.game_profile_id == game_profile_a.id
        assert session.started_at is not None
        assert session.stopped_at is None
        assert session.stop_reason == ''

    def test_start_missing_game_profile_id_returns_400(self, api_client_p011):
        """POST start without game_profile_id returns 400 missing_game_profile_id."""
        res = api_client_p011.post(reverse('unattended-start'), format='json')
        assert res.status_code == status.HTTP_400_BAD_REQUEST
        assert res.data['code'] == ErrorCode.INVALID_PARAMS

    def test_start_already_running_returns_409(self, api_client_p011, game_profile_a):
        """Repeated start with the same game_profile returns 409 already_running."""
        _start(api_client_p011, game_profile_a.id)
        res = _start(api_client_p011, game_profile_a.id)
        assert res.status_code == status.HTTP_409_CONFLICT
        assert res.data['code'] == ErrorCode.INVALID_PARAMS
        # No duplicate session for this game_profile
        assert UnattendedSession.objects.filter(
            game_profile_id=game_profile_a.id,
        ).count() == 1

    def test_start_blocked_when_paused(self, api_client_p011, game_profile_a):
        """Start while the same game_profile has a PAUSED session returns 409."""
        start_res = _start(api_client_p011, game_profile_a.id)
        _pause(api_client_p011, _unwrap(start_res)['session_id'])
        res = _start(api_client_p011, game_profile_a.id)
        assert res.status_code == status.HTTP_409_CONFLICT
        assert UnattendedSession.objects.filter(
            game_profile_id=game_profile_a.id,
        ).count() == 1


@pytest.mark.django_db
class TestUnattendedSessionStop:
    """P-011: stop transitions a session to STOPPED by session_id."""

    def test_stop_transitions_session(self, api_client_p011, game_profile_a):
        """POST stop with session_id sets status=STOPPED + stopped_at + stop_reason."""
        start_res = _start(api_client_p011, game_profile_a.id)
        session_id = _unwrap(start_res)['session_id']

        res = _stop(api_client_p011, session_id, reason='manual')
        assert res.status_code == status.HTTP_200_OK
        body = _unwrap(res)
        assert body['status'] == 'stopped'
        assert body['stop_reason'] == 'manual'
        assert body['session_id'] == session_id
        assert body['stopped_at'] is not None

        session = UnattendedSession.objects.get(id=session_id)
        assert session.status == UnattendedSession.Status.STOPPED
        assert session.stopped_at is not None
        assert session.stop_reason == 'manual'
        assert session.paused_at is None  # cleared on stop

    def test_stop_session_not_found_returns_404(self, api_client_p011):
        """POST stop with unknown session_id returns 404 session_not_found."""
        res = _stop(api_client_p011, session_id=999999)
        assert res.status_code == status.HTTP_404_NOT_FOUND
        assert res.data['code'] == ErrorCode.NOT_FOUND

    def test_stop_already_stopped_returns_409(self, api_client_p011, game_profile_a):
        """POST stop on a STOPPED session returns 409 already_stopped."""
        start_res = _start(api_client_p011, game_profile_a.id)
        session_id = _unwrap(start_res)['session_id']
        _stop(api_client_p011, session_id)
        res = _stop(api_client_p011, session_id)
        assert res.status_code == status.HTTP_409_CONFLICT
        assert res.data['code'] == ErrorCode.INVALID_PARAMS


@pytest.mark.django_db
class TestUnattendedSessionPauseResume:
    """P-011: pause/resume transition DB status by session_id."""

    def test_pause_transitions_session(self, api_client_p011, game_profile_a):
        """POST pause with session_id sets status=PAUSED + paused_at."""
        start_res = _start(api_client_p011, game_profile_a.id)
        session_id = _unwrap(start_res)['session_id']

        res = _pause(api_client_p011, session_id)
        assert res.status_code == status.HTTP_200_OK
        body = _unwrap(res)
        assert body['status'] == 'paused'
        assert body['session_id'] == session_id

        session = UnattendedSession.objects.get(id=session_id)
        assert session.status == UnattendedSession.Status.PAUSED
        assert session.paused_at is not None

    def test_resume_transitions_session(self, api_client_p011, game_profile_a):
        """POST resume with session_id sets status=RUNNING + clears paused_at."""
        start_res = _start(api_client_p011, game_profile_a.id)
        session_id = _unwrap(start_res)['session_id']
        _pause(api_client_p011, session_id)

        res = _resume(api_client_p011, session_id)
        assert res.status_code == status.HTTP_200_OK
        body = _unwrap(res)
        assert body['status'] == 'running'
        assert body['session_id'] == session_id

        session = UnattendedSession.objects.get(id=session_id)
        assert session.status == UnattendedSession.Status.RUNNING
        assert session.paused_at is None

    def test_pause_session_not_found_returns_404(self, api_client_p011):
        """POST pause with unknown session_id returns 404 session_not_found."""
        res = _pause(api_client_p011, session_id=999999)
        assert res.status_code == status.HTTP_404_NOT_FOUND
        assert res.data['code'] == ErrorCode.NOT_FOUND

    def test_pause_not_running_returns_409(self, api_client_p011, game_profile_a):
        """POST pause on a PAUSED session returns 409 not_running."""
        start_res = _start(api_client_p011, game_profile_a.id)
        session_id = _unwrap(start_res)['session_id']
        _pause(api_client_p011, session_id)
        res = _pause(api_client_p011, session_id)
        assert res.status_code == status.HTTP_409_CONFLICT
        assert res.data['code'] == ErrorCode.INVALID_PARAMS

    def test_resume_session_not_found_returns_404(self, api_client_p011):
        """POST resume with unknown session_id returns 404 session_not_found."""
        res = _resume(api_client_p011, session_id=999999)
        assert res.status_code == status.HTTP_404_NOT_FOUND
        assert res.data['code'] == ErrorCode.NOT_FOUND

    def test_resume_not_paused_returns_409(self, api_client_p011, game_profile_a):
        """POST resume on a RUNNING session returns 409 not_paused."""
        start_res = _start(api_client_p011, game_profile_a.id)
        session_id = _unwrap(start_res)['session_id']
        res = _resume(api_client_p011, session_id)
        assert res.status_code == status.HTTP_409_CONFLICT
        assert res.data['code'] == ErrorCode.INVALID_PARAMS


@pytest.mark.django_db
class TestUnattendedStatusMapping:
    """P-011: status endpoint returns active_sessions list + aggregated mode_status.

    N112 contract: frontend ``useUnattendedStore.session`` expects
    mode_status in {"running", "paused", "stopped"} — preserved as the
    aggregated status across all active sessions.
    """

    def test_status_no_session_returns_stopped(self, api_client_p011):
        """status endpoint with no active session returns mode_status=stopped + empty list."""
        res = api_client_p011.get(reverse('unattended-status'))
        assert res.status_code == status.HTTP_200_OK
        body = _unwrap(res)
        assert body['mode_status'] == 'stopped'
        assert body['active_sessions'] == []

    def test_status_running_session_returns_running(self, api_client_p011, game_profile_a):
        """status endpoint with a RUNNING session returns mode_status=running + 1 entry."""
        _start(api_client_p011, game_profile_a.id)
        res = api_client_p011.get(reverse('unattended-status'))
        assert res.status_code == status.HTTP_200_OK
        body = _unwrap(res)
        assert body['mode_status'] == 'running'
        active = body['active_sessions']
        assert len(active) == 1
        assert active[0]['game_profile_id'] == game_profile_a.id
        assert active[0]['game_profile_name'] == game_profile_a.game_name
        assert active[0]['status'] == UnattendedSession.Status.RUNNING
        assert active[0]['mode_status'] == 'running'

    def test_status_paused_session_returns_paused(self, api_client_p011, game_profile_a):
        """status endpoint with a PAUSED session returns mode_status=paused."""
        start_res = _start(api_client_p011, game_profile_a.id)
        _pause(api_client_p011, _unwrap(start_res)['session_id'])
        res = api_client_p011.get(reverse('unattended-status'))
        assert res.status_code == status.HTTP_200_OK
        body = _unwrap(res)
        assert body['mode_status'] == 'paused'
        active = body['active_sessions']
        assert len(active) == 1
        assert active[0]['mode_status'] == 'paused'

    def test_status_stopped_session_returns_stopped(self, api_client_p011, game_profile_a):
        """status endpoint after stop returns mode_status=stopped + empty list."""
        start_res = _start(api_client_p011, game_profile_a.id)
        _stop(api_client_p011, _unwrap(start_res)['session_id'])
        res = api_client_p011.get(reverse('unattended-status'))
        assert res.status_code == status.HTTP_200_OK
        body = _unwrap(res)
        assert body['mode_status'] == 'stopped'
        assert body['active_sessions'] == []


@pytest.mark.django_db
class TestUnattendedSessionsList:
    """P-011: sessions list endpoint returns history (unchanged contract)."""

    def test_sessions_list_empty(self, api_client_p011):
        """GET sessions returns empty list when no sessions exist."""
        res = api_client_p011.get(reverse('unattended-sessions'))
        assert res.status_code == status.HTTP_200_OK
        assert _unwrap(res)['sessions'] == []

    def test_sessions_list_after_start(self, api_client_p011, game_profile_a):
        """GET sessions returns 1 entry after start."""
        _start(api_client_p011, game_profile_a.id)
        res = api_client_p011.get(reverse('unattended-sessions'))
        assert res.status_code == status.HTTP_200_OK
        sessions = _unwrap(res)['sessions']
        assert len(sessions) == 1
        session = sessions[0]
        assert session['status'] == UnattendedSession.Status.RUNNING
        assert session['started_at'] is not None

    def test_sessions_list_most_recent_first(self, api_client_p011, game_profile_a):
        """GET sessions returns most recent first (ordering = ['-created_at'])."""
        # First session (start + stop) — same game_profile is OK after stop
        start_res_1 = _start(api_client_p011, game_profile_a.id)
        _stop(api_client_p011, _unwrap(start_res_1)['session_id'])
        # Second session (running)
        _start(api_client_p011, game_profile_a.id)

        res = api_client_p011.get(reverse('unattended-sessions'))
        assert res.status_code == status.HTTP_200_OK
        sessions = _unwrap(res)['sessions']
        assert len(sessions) == 2
        # Most recent first
        assert sessions[0]['status'] == UnattendedSession.Status.RUNNING
        assert sessions[1]['status'] == UnattendedSession.Status.STOPPED


@pytest.mark.django_db
class TestUnattendedMultiSessionParallel:
    """P-011: multiple game_profiles can run unattended sessions in parallel."""

    def test_different_game_profiles_can_start_parallel(
        self, api_client_p011, game_profile_a, game_profile_b,
    ):
        """Start on two different game_profiles succeeds without 409."""
        res_a = _start(api_client_p011, game_profile_a.id)
        res_b = _start(api_client_p011, game_profile_b.id)
        assert res_a.status_code == status.HTTP_200_OK
        assert res_b.status_code == status.HTTP_200_OK
        assert _unwrap(res_a)['session_id'] != _unwrap(res_b)['session_id']
        # Two active sessions coexist
        assert UnattendedSession.objects.filter(
            status__in=[
                UnattendedSession.Status.RUNNING,
                UnattendedSession.Status.PAUSED,
            ],
        ).count() == 2

    def test_same_game_profile_second_start_returns_409(
        self, api_client_p011, game_profile_a, game_profile_b,
    ):
        """Second start on the same game_profile returns 409; different one succeeds."""
        res_a = _start(api_client_p011, game_profile_a.id)
        assert res_a.status_code == status.HTTP_200_OK

        # Same game_profile -> 409 already_running
        res_a2 = _start(api_client_p011, game_profile_a.id)
        assert res_a2.status_code == status.HTTP_409_CONFLICT
        assert res_a2.data['code'] == ErrorCode.INVALID_PARAMS

        # Different game_profile -> 200 (parallel allowed)
        res_b = _start(api_client_p011, game_profile_b.id)
        assert res_b.status_code == status.HTTP_200_OK

    def test_multi_session_independent_stop(
        self, api_client_p011, game_profile_a, game_profile_b,
    ):
        """Stopping one session does not affect the other."""
        res_a = _start(api_client_p011, game_profile_a.id)
        res_b = _start(api_client_p011, game_profile_b.id)
        sid_a = _unwrap(res_a)['session_id']
        sid_b = _unwrap(res_b)['session_id']

        # Stop only session A
        stop_res = _stop(api_client_p011, sid_a)
        assert stop_res.status_code == status.HTTP_200_OK

        # Session A is STOPPED, session B is still RUNNING
        sa = UnattendedSession.objects.get(id=sid_a)
        sb = UnattendedSession.objects.get(id=sid_b)
        assert sa.status == UnattendedSession.Status.STOPPED
        assert sb.status == UnattendedSession.Status.RUNNING

    def test_multi_session_independent_pause_resume(
        self, api_client_p011, game_profile_a, game_profile_b,
    ):
        """Pausing one session does not affect the other; both resume independently."""
        res_a = _start(api_client_p011, game_profile_a.id)
        res_b = _start(api_client_p011, game_profile_b.id)
        sid_a = _unwrap(res_a)['session_id']
        sid_b = _unwrap(res_b)['session_id']

        # Pause only session A
        pause_res = _pause(api_client_p011, sid_a)
        assert pause_res.status_code == status.HTTP_200_OK

        # Session A is PAUSED, session B is still RUNNING
        sa = UnattendedSession.objects.get(id=sid_a)
        sb = UnattendedSession.objects.get(id=sid_b)
        assert sa.status == UnattendedSession.Status.PAUSED
        assert sb.status == UnattendedSession.Status.RUNNING

        # Resume session A; pause session B (independent transitions)
        resume_res = _resume(api_client_p011, sid_a)
        assert resume_res.status_code == status.HTTP_200_OK
        pause_res_b = _pause(api_client_p011, sid_b)
        assert pause_res_b.status_code == status.HTTP_200_OK

        sa.refresh_from_db()
        sb.refresh_from_db()
        assert sa.status == UnattendedSession.Status.RUNNING
        assert sb.status == UnattendedSession.Status.PAUSED

    def test_multi_session_status_returns_list(
        self, api_client_p011, game_profile_a, game_profile_b,
    ):
        """status endpoint returns all active sessions in active_sessions list."""
        _start(api_client_p011, game_profile_a.id)
        _start(api_client_p011, game_profile_b.id)

        res = api_client_p011.get(reverse('unattended-status'))
        assert res.status_code == status.HTTP_200_OK
        body = _unwrap(res)
        # Aggregated mode_status is running (at least one RUNNING)
        assert body['mode_status'] == 'running'
        active = body['active_sessions']
        assert len(active) == 2
        # Both game_profiles represented
        gp_ids = {s['game_profile_id'] for s in active}
        assert gp_ids == {game_profile_a.id, game_profile_b.id}

    def test_multi_session_mixed_statuses_aggregated_running(
        self, api_client_p011, game_profile_a, game_profile_b,
    ):
        """Aggregated mode_status is 'running' when any session is RUNNING."""
        res_a = _start(api_client_p011, game_profile_a.id)
        _start(api_client_p011, game_profile_b.id)
        # Pause session A -> A=PAUSED, B=RUNNING -> aggregated = running
        _pause(api_client_p011, _unwrap(res_a)['session_id'])

        res = api_client_p011.get(reverse('unattended-status'))
        assert res.status_code == status.HTTP_200_OK
        body = _unwrap(res)
        assert body['mode_status'] == 'running'  # B is still RUNNING
        assert len(body['active_sessions']) == 2

    def test_multi_session_all_paused_aggregated_paused(
        self, api_client_p011, game_profile_a, game_profile_b,
    ):
        """Aggregated mode_status is 'paused' when all active sessions are PAUSED."""
        res_a = _start(api_client_p011, game_profile_a.id)
        res_b = _start(api_client_p011, game_profile_b.id)
        _pause(api_client_p011, _unwrap(res_a)['session_id'])
        _pause(api_client_p011, _unwrap(res_b)['session_id'])

        res = api_client_p011.get(reverse('unattended-status'))
        assert res.status_code == status.HTTP_200_OK
        body = _unwrap(res)
        assert body['mode_status'] == 'paused'
        assert len(body['active_sessions']) == 2
