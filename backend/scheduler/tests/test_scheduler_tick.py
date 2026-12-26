"""P-009 Phase 2: tick_unattended_session Celery 任务测试。

从 ``test_scheduler.py`` 按场景拆出（TD-437）: 只搬代码, 断言未改。
"""
from unittest.mock import patch

import pytest
from django.utils import timezone
from pipeline.models import TaskChain, TaskChainExecution
from workers.models import Device, Worker

from accounts.models import GameAccount, User
from gamestate.models import GameProfile
from scheduler.models import GameAccountRotation, UnattendedSession
from scheduler.tasks import tick_unattended_session

pytestmark = pytest.mark.e2e


def _gp(name):
    """测试 helper: window-centric 唯一游戏维度 (find_or_create 全局 profile)."""
    return GameProfile.objects.get_or_create(game_name=name)[0]


# =========================================================================
# P-009 Phase 2: tick_unattended_session Celery task tests
# =========================================================================

# ---------------------------------------------------------------------------
# Fixtures for tick tests
# ---------------------------------------------------------------------------

@pytest.fixture
def tick_user(db):
    """User that triggers the unattended session."""
    return User.objects.create_user(
        username='tick_user', password='Pass123!',
    )


@pytest.fixture
def tick_game_profile(db):
    """GameProfile with an enabled default_task_chain TaskChain."""
    chain = TaskChain.objects.create(
        name='Tick Test Chain',
        is_enabled=True,
    )
    return GameProfile.objects.create(
        game_name='TickGame',
        default_task_chain=chain,
    )


@pytest.fixture
def online_agent(db):
    """Agent with status=ONLINE."""
    return Worker.objects.create(
        agent_id='tick-agent-001',
        hostname='tick-host',
        status=Worker.Status.ONLINE,
    )


@pytest.fixture
def idle_device(tick_game_profile, online_agent):
    """Device bound to game_profile + online agent."""
    return Device.objects.create(
        name='tick-device',
        device_type=Device.DeviceType.WINDOWS,
        status=Device.Status.ONLINE,
        agent=online_agent,
        game_profile=tick_game_profile,
    )


@pytest.fixture
def running_session(tick_user, tick_game_profile):
    """RUNNING UnattendedSession bound to game_profile (P-011 multi-session).

    P-011: every session is scoped to a GameProfile — `_tick_session` filters
    devices by `session.game_profile_id`. The fixture binds the session to
    the same `game_profile` fixture that `idle_device` uses so they match.
    """
    return UnattendedSession.objects.create(
        status=UnattendedSession.Status.RUNNING,
        started_at=timezone.now(),
        triggered_by=tick_user,
        game_profile=tick_game_profile,
    )


def _make_chain_execution(chain, user, device=None, account=None):
    """Helper: create a real TaskChainExecution row.

    Uses status=SUCCESS so the row does NOT trigger the tick's
    ``has_active`` guard (which checks for PENDING/RUNNING). This
    lets us pre-create the mock return value without blocking the
    device we want to test.
    """
    return TaskChainExecution.objects.create(
        chain=chain,
        triggered_by=user,
        device=device,
        game_account=account,
        status=TaskChainExecution.Status.SUCCESS,
    )


def _patch_dispatch_success(chain_exec):
    """Patch create_chain_execution_and_dispatch to return chain_exec."""
    return patch(
        'pipeline.services.create_chain_execution_and_dispatch',
        return_value=chain_exec,
    )


# ---------------------------------------------------------------------------
# Tick gate tests (no-session / paused / time-window)
# ---------------------------------------------------------------------------

@pytest.mark.django_db
def test_tick_no_session_does_nothing():
    """tick with no active session is a no-op (no exception)."""
    with patch('scheduler.engine.check_time_window', return_value=True):
        # Should not raise even with zero sessions
        tick_unattended_session()
    assert UnattendedSession.objects.count() == 0


@pytest.mark.django_db
def test_tick_paused_session_not_processed(running_session, idle_device, tick_user):
    """PAUSED session is not processed by the tick (only RUNNING)."""
    running_session.status = UnattendedSession.Status.PAUSED
    running_session.save(update_fields=['status'])

    chain_exec = _make_chain_execution(
        idle_device.game_profile.default_task_chain,
        tick_user,
    )

    with patch('scheduler.engine.check_time_window', return_value=True), \
         _patch_dispatch_success(chain_exec) as mock_dispatch:
        tick_unattended_session()
        mock_dispatch.assert_not_called()


@pytest.mark.django_db
def test_tick_outside_time_window_skipped(running_session, idle_device, tick_user):
    """tick returns early when check_time_window returns False."""
    chain_exec = _make_chain_execution(
        idle_device.game_profile.default_task_chain,
        tick_user,
    )

    with patch('scheduler.engine.check_time_window', return_value=False), \
         _patch_dispatch_success(chain_exec) as mock_dispatch:
        tick_unattended_session()
        mock_dispatch.assert_not_called()


# ---------------------------------------------------------------------------
# Dispatch success path tests
# ---------------------------------------------------------------------------

@pytest.mark.django_db
def test_tick_dispatches_for_idle_device_no_rotation(
    running_session, idle_device, tick_user,
):
    """tick dispatches chain for idle device (legacy one-shot mode)."""
    # Bind a game_account to the device (legacy mode uses device.game_account)
    account = GameAccount.objects.create(
        owner=tick_user,
        game_profile=_gp('TickGame'),
        username='tick-acct-1',
        login_method='password',
    )
    idle_device.game_account = account
    idle_device.save(update_fields=['game_account'])

    chain_exec = _make_chain_execution(
        idle_device.game_profile.default_task_chain,
        tick_user,
        device=idle_device,
        account=account,
    )

    with patch('scheduler.engine.check_time_window', return_value=True), \
         _patch_dispatch_success(chain_exec) as mock_dispatch:
        tick_unattended_session()

    mock_dispatch.assert_called_once()
    # Account ID should be tracked on session
    running_session.refresh_from_db()
    assert account.id in (running_session.dispatched_account_ids or [])
    # Chain execution linked to session
    assert chain_exec in running_session.active_chain_executions.all()


@pytest.mark.django_db
def test_tick_skips_already_dispatched_account_no_rotation(
    running_session, idle_device, tick_user,
):
    """Legacy mode: already-dispatched account is not dispatched again."""
    account = GameAccount.objects.create(
        owner=tick_user,
        game_profile=_gp('TickGame'),
        username='tick-acct-2',
        login_method='password',
    )
    idle_device.game_account = account
    idle_device.save(update_fields=['game_account'])

    # Pre-mark account as dispatched on session
    running_session.dispatched_account_ids = [account.id]
    running_session.save(update_fields=['dispatched_account_ids'])

    chain_exec = _make_chain_execution(
        idle_device.game_profile.default_task_chain,
        tick_user,
    )

    with patch('scheduler.engine.check_time_window', return_value=True), \
         _patch_dispatch_success(chain_exec) as mock_dispatch:
        tick_unattended_session()

    mock_dispatch.assert_not_called()


@pytest.mark.django_db
def test_tick_skips_device_with_active_chain_execution(
    running_session, idle_device, tick_user,
):
    """Device that already has a PENDING/RUNNING chain_execution is skipped."""
    account = GameAccount.objects.create(
        owner=tick_user,
        game_profile=_gp('TickGame'),
        username='tick-acct-3',
        login_method='password',
    )
    idle_device.game_account = account
    idle_device.save(update_fields=['game_account'])

    # Create an existing RUNNING chain_execution for this device
    TaskChainExecution.objects.create(
        chain=idle_device.game_profile.default_task_chain,
        triggered_by=tick_user,
        device=idle_device,
        status=TaskChainExecution.Status.RUNNING,
    )

    chain_exec = _make_chain_execution(
        idle_device.game_profile.default_task_chain,
        tick_user,
    )

    with patch('scheduler.engine.check_time_window', return_value=True), \
         _patch_dispatch_success(chain_exec) as mock_dispatch:
        tick_unattended_session()

    mock_dispatch.assert_not_called()


@pytest.mark.django_db
def test_tick_skips_disabled_chain(
    running_session, idle_device, tick_user,
):
    """Disabled chain (is_enabled=False) is skipped."""
    chain = idle_device.game_profile.default_task_chain
    chain.is_enabled = False
    chain.save(update_fields=['is_enabled'])

    account = GameAccount.objects.create(
        owner=tick_user,
        game_profile=_gp('TickGame'),
        username='tick-acct-4',
        login_method='password',
    )
    idle_device.game_account = account
    idle_device.save(update_fields=['game_account'])

    chain_exec = _make_chain_execution(chain, tick_user)

    with patch('scheduler.engine.check_time_window', return_value=True), \
         _patch_dispatch_success(chain_exec) as mock_dispatch:
        tick_unattended_session()

    mock_dispatch.assert_not_called()


# ---------------------------------------------------------------------------
# Rotation rule tests
# ---------------------------------------------------------------------------

@pytest.mark.django_db
def test_tick_dispatches_with_rotation_rule(
    running_session, idle_device, tick_user,
):
    """tick with rotation_rule picks next undispatched account.

    The exact account picked depends on ``calculate_account_order`` which,
    for 'sequential' strategy without an ``account_order`` field, returns
    the queryset as-is (GameAccount.Meta.ordering = ['-created_at']).
    Rather than asserting on a specific account, we compute the expected
    first pick and assert against it.
    """
    from scheduler.engine import calculate_account_order

    acct1 = GameAccount.objects.create(
        owner=tick_user, game_profile=_gp('TickGame'),
        username='rot-acct-1', login_method='password',
    )
    acct2 = GameAccount.objects.create(
        owner=tick_user, game_profile=_gp('TickGame'),
        username='rot-acct-2', login_method='password',
    )

    rotation = GameAccountRotation.objects.create(
        name='tick-rotation',
        rotation_strategy='sequential',
    )
    rotation.accounts.add(acct1, acct2)

    running_session.rotation_rule = rotation
    running_session.save(update_fields=['rotation_rule'])

    # Compute the expected first pick (deterministic given the rotation rule)
    ordered = calculate_account_order(rotation, list(rotation.accounts.all()))
    expected_account = ordered[0]

    chain_exec = _make_chain_execution(
        idle_device.game_profile.default_task_chain,
        tick_user,
        device=idle_device,
        account=expected_account,
    )

    with patch('scheduler.engine.check_time_window', return_value=True), \
         _patch_dispatch_success(chain_exec) as mock_dispatch:
        tick_unattended_session()

    mock_dispatch.assert_called_once()
    kwargs = mock_dispatch.call_args.kwargs
    assert kwargs['game_account_id'] == expected_account.id
    running_session.refresh_from_db()
    assert expected_account.id in (running_session.dispatched_account_ids or [])


@pytest.mark.django_db
def test_tick_rotation_skips_already_dispatched(
    running_session, idle_device, tick_user,
):
    """Rotation: already-dispatched account is skipped, next one is used."""
    acct1 = GameAccount.objects.create(
        owner=tick_user, game_profile=_gp('TickGame'),
        username='rot-acct-3', login_method='password',
    )
    acct2 = GameAccount.objects.create(
        owner=tick_user, game_profile=_gp('TickGame'),
        username='rot-acct-4', login_method='password',
    )

    rotation = GameAccountRotation.objects.create(
        name='tick-rotation-2',
        rotation_strategy='sequential',
    )
    rotation.accounts.add(acct1, acct2)

    running_session.rotation_rule = rotation
    # Pre-mark acct1 as dispatched
    running_session.dispatched_account_ids = [acct1.id]
    running_session.save(update_fields=['rotation_rule', 'dispatched_account_ids'])

    chain_exec = _make_chain_execution(
        idle_device.game_profile.default_task_chain,
        tick_user,
        device=idle_device,
        account=acct2,
    )

    with patch('scheduler.engine.check_time_window', return_value=True), \
         _patch_dispatch_success(chain_exec) as mock_dispatch:
        tick_unattended_session()

    mock_dispatch.assert_called_once()
    kwargs = mock_dispatch.call_args.kwargs
    # Should dispatch acct2 (acct1 already dispatched)
    assert kwargs['game_account_id'] == acct2.id


@pytest.mark.django_db
def test_tick_rotation_all_dispatched_skips(
    running_session, idle_device, tick_user,
):
    """Rotation: when all accounts already dispatched, no dispatch happens."""
    acct1 = GameAccount.objects.create(
        owner=tick_user, game_profile=_gp('TickGame'),
        username='rot-acct-5', login_method='password',
    )

    rotation = GameAccountRotation.objects.create(
        name='tick-rotation-3',
        rotation_strategy='sequential',
    )
    rotation.accounts.add(acct1)

    running_session.rotation_rule = rotation
    running_session.dispatched_account_ids = [acct1.id]
    running_session.save(update_fields=['rotation_rule', 'dispatched_account_ids'])

    chain_exec = _make_chain_execution(
        idle_device.game_profile.default_task_chain,
        tick_user,
    )

    with patch('scheduler.engine.check_time_window', return_value=True), \
         _patch_dispatch_success(chain_exec) as mock_dispatch:
        tick_unattended_session()

    mock_dispatch.assert_not_called()


# ---------------------------------------------------------------------------
# Error handling tests
# ---------------------------------------------------------------------------

@pytest.mark.django_db
def test_tick_handles_dispatch_error(
    running_session, idle_device, tick_user,
):
    """ChainDispatchError is caught; tick continues without crashing."""
    from pipeline.services import ChainDispatchError

    account = GameAccount.objects.create(
        owner=tick_user, game_profile=_gp('TickGame'),
        username='tick-acct-err', login_method='password',
    )
    idle_device.game_account = account
    idle_device.save(update_fields=['game_account'])

    with patch('scheduler.engine.check_time_window', return_value=True), \
         patch(
             'pipeline.services.create_chain_execution_and_dispatch',
             side_effect=ChainDispatchError('simulated failure'),
         ):
        # Should not raise
        tick_unattended_session()

    # Account ID should NOT be tracked (dispatch failed)
    running_session.refresh_from_db()
    assert account.id not in (running_session.dispatched_account_ids or [])
    # No chain execution linked
    assert running_session.active_chain_executions.count() == 0


@pytest.mark.django_db
def test_tick_continues_after_device_exception(running_session, tick_user):
    """tick continues to next device after one device raises."""
    # Set up 2 devices sharing the same GameProfile/chain as running_session
    # (P-011: _tick_session filters devices by session.game_profile_id, so
    # the devices must be bound to the session's game_profile to be seen).
    # The dispatch mock fails for the first call and succeeds for the
    # second; both devices must be attempted, and the successful one's
    # account must be tracked.
    profile = running_session.game_profile
    agent = Worker.objects.create(
        agent_id='tick-agent-002',
        hostname='tick-host-2',
        status=Worker.Status.ONLINE,
    )

    dev1 = Device.objects.create(
        name='dev-fail', device_type=Device.DeviceType.WINDOWS,
        status=Device.Status.ONLINE,
        agent=agent, game_profile=profile,
    )
    dev2 = Device.objects.create(
        name='dev-ok', device_type=Device.DeviceType.WINDOWS,
        status=Device.Status.ONLINE,
        agent=agent, game_profile=profile,
    )

    acct1 = GameAccount.objects.create(
        owner=tick_user, game_profile=profile,
        username='dev1-acct', login_method='password',
    )
    acct2 = GameAccount.objects.create(
        owner=tick_user, game_profile=profile,
        username='dev2-acct', login_method='password',
    )
    dev1.game_account = acct1
    dev1.save(update_fields=['game_account'])
    dev2.game_account = acct2
    dev2.save(update_fields=['game_account'])

    chain_exec_ok = _make_chain_execution(
        profile.default_task_chain, tick_user, device=dev2, account=acct2,
    )

    from pipeline.services import ChainDispatchError

    dispatch_calls = [0]

    def side_effect(*args, **kwargs):
        # Order-independent: fail when called with acct1, succeed with acct2.
        # Device.Meta ordering = ['-id'] so iteration order is not creation
        # order; this side_effect is robust to either order.
        dispatch_calls[0] += 1
        if kwargs.get('game_account_id') == acct1.id:
            raise ChainDispatchError('dev1 fails')
        return chain_exec_ok

    with patch('scheduler.engine.check_time_window', return_value=True), \
         patch(
             'pipeline.services.create_chain_execution_and_dispatch',
             side_effect=side_effect,
         ):
        tick_unattended_session()

    # Both devices were attempted
    assert dispatch_calls[0] == 2
    # acct2 (the successful one) is tracked; acct1 is not (dispatch failed)
    running_session.refresh_from_db()
    assert acct2.id in (running_session.dispatched_account_ids or [])
    assert acct1.id not in (running_session.dispatched_account_ids or [])


@pytest.mark.django_db
def test_tick_scopes_devices_by_session_game_profile(
    running_session, idle_device, tick_user,
):
    """P-011: tick only dispatches devices bound to session.game_profile.

    Regression guard for the `_tick_session` bug where the device query
    lacked `game_profile_id=session.game_profile_id` filtering — without
    it, a session for game_profile A would also dispatch devices bound to
    game_profile B (cross-session candidate contamination).
    """
    # Create a second GameProfile + device that should NOT be touched by
    # running_session's tick (running_session is bound to the `game_profile`
    # fixture via the running_session fixture).
    other_profile = GameProfile.objects.create(
        game_name='OtherGame',
        default_task_chain=TaskChain.objects.create(
            name='Other Chain', is_enabled=True,
        ),
    )
    other_agent = Worker.objects.create(
        agent_id='other-agent',
        hostname='other-host',
        status=Worker.Status.ONLINE,
    )
    other_device = Device.objects.create(
        name='other-device',
        device_type=Device.DeviceType.WINDOWS,
        status=Device.Status.ONLINE,
        agent=other_agent,
        game_profile=other_profile,
    )
    other_account = GameAccount.objects.create(
        owner=tick_user,
        game_profile=other_profile,
        username='other-acct',
        login_method='password',
    )
    other_device.game_account = other_account
    other_device.save(update_fields=['game_account'])

    # running_session's own device (idle_device) gets a real account too
    own_account = GameAccount.objects.create(
        owner=tick_user,
        game_profile=running_session.game_profile,
        username='own-acct',
        login_method='password',
    )
    idle_device.game_account = own_account
    idle_device.save(update_fields=['game_account'])

    own_chain_exec = _make_chain_execution(
        running_session.game_profile.default_task_chain,
        tick_user,
        device=idle_device,
        account=own_account,
    )

    dispatched_device_ids: list[int] = []

    def side_effect(*args, **kwargs):
        chain_exec = own_chain_exec
        # Persist the dispatched device so we can assert which device was used
        if kwargs.get('device_id') is not None:
            dispatched_device_ids.append(kwargs['device_id'])
        return chain_exec

    with patch('scheduler.engine.check_time_window', return_value=True), \
         patch(
             'pipeline.services.create_chain_execution_and_dispatch',
             side_effect=side_effect,
         ):
        tick_unattended_session()

    # Only idle_device (bound to running_session.game_profile) was dispatched
    assert dispatched_device_ids == [idle_device.id]
    # other_device was NOT touched
    assert other_device.id not in dispatched_device_ids
    # other_account is not tracked on running_session
    running_session.refresh_from_db()
    tracked = running_session.dispatched_account_ids or []
    assert own_account.id in tracked
    assert other_account.id not in tracked
