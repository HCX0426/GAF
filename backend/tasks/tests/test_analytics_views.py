"""TD-389: 恢复(recovery)指标聚合后端测试�?
验证真实前端消费�?analytics 端点(executions/views.py)已返回恢复指标：
- /api/v2/analytics/weekly-report/  (weekly_report_view)
- /api/v2/analytics/task-stats/     (task_stats_view)
"""

import pytest
from rest_framework.test import APIClient

from tasks.models import Task, TaskExecution

pytestmark = pytest.mark.django_db


@pytest.fixture
def user(db):
    from accounts.models import User
    return User.objects.create_user(
        username='td389user', password='td389pass', role='admin'
    )


@pytest.fixture
def task(user):
    return Task.objects.create(name='TD389 任务', execution_mode='pipeline', is_enabled=True)


def _make_execution(task, user, recovery_attempts, status):
    return TaskExecution.objects.create(
        task=task,
        triggered_by=user,
        status=status,
        recovery_attempts=recovery_attempts,
    )


def _auth_client(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def test_weekly_report_includes_recovery_metrics(user, task):
    # 本周�? 2 次触发恢�?均成�?, 1 次未触发恢复(成功)
    _make_execution(task, user, 2, 'success')
    _make_execution(task, user, 1, 'success')
    _make_execution(task, user, 0, 'success')

    client = _auth_client(user)
    resp = client.get('/api/v2/analytics/weekly-report/')
    assert resp.status_code == 200, resp.data

    data = resp.data['data']
    assert data['recovery_triggered_count'] == 2
    assert data['avg_recovery_attempts'] == pytest.approx(1.0, abs=0.01)
    assert data['recovery_success_rate'] == 100.0
    # 扁平字段契约(修复此前 undefined)
    assert data['total_executions'] == 3


def test_weekly_report_recovery_success_rate_none_when_no_recovery(user, task):
    _make_execution(task, user, 0, 'success')

    client = _auth_client(user)
    resp = client.get('/api/v2/analytics/weekly-report/')
    assert resp.status_code == 200, resp.data

    data = resp.data['data']
    assert data['recovery_triggered_count'] == 0
    assert data['recovery_success_rate'] is None


def test_task_stats_includes_recovery_metrics(user, task):
    _make_execution(task, user, 3, 'success')
    _make_execution(task, user, 1, 'failed')

    client = _auth_client(user)
    resp = client.get('/api/v2/analytics/task-stats/')
    assert resp.status_code == 200, resp.data

    item = next(r for r in resp.data['data']['results'] if r['task_id'] == task.id)
    assert item['recovery_triggered_count'] == 2
    assert item['avg_recovery_attempts'] == pytest.approx(2.0, abs=0.01)
    assert item['recovery_success_rate'] == 50.0


# ---------------------------------------------------------------------------
# 权限口径与参数校验：viewer/operator 只能看到自己触发的执行
# ---------------------------------------------------------------------------


@pytest.fixture
def viewer(db):
    from accounts.models import User
    return User.objects.create_user(
        username='analytics_viewer', password='viewerpass', role='viewer'
    )


@pytest.fixture
def other_user(db):
    from accounts.models import User
    return User.objects.create_user(
        username='analytics_other', password='otherpass', role='operator'
    )


@pytest.fixture
def scoped_executions(task, user, viewer):
    """admin 1 条成功 + viewer 1 条成功 + viewer 1 条失败"""
    _make_execution(task, user, 0, 'success')
    _make_execution(task, viewer, 0, 'success')
    _make_execution(task, viewer, 0, 'failed')


def test_weekly_report_scoped_to_non_admin(scoped_executions, viewer, user):
    resp = _auth_client(viewer).get('/api/v2/analytics/weekly-report/')
    assert resp.status_code == 200, resp.data
    assert resp.data['data']['total_executions'] == 2

    # admin 仍是全站口径
    resp = _auth_client(user).get('/api/v2/analytics/weekly-report/')
    assert resp.data['data']['total_executions'] == 3


def test_task_stats_scoped_to_non_admin(task, scoped_executions, viewer):
    resp = _auth_client(viewer).get('/api/v2/analytics/task-stats/')
    assert resp.status_code == 200, resp.data
    item = next(r for r in resp.data['data']['results'] if r['task_id'] == task.id)
    assert item['total_executions'] == 2
    assert item['success_rate'] == 50.0


def test_trend_scoped_to_non_admin(scoped_executions, viewer):
    resp = _auth_client(viewer).get('/api/v2/analytics/trend/?days=7')
    assert resp.status_code == 200, resp.data
    body = resp.data if 'trend' in resp.data else resp.data['data']
    assert sum(p['execution_count'] for p in body['trend']) == 2


def test_trend_rejects_non_integer_days(viewer):
    resp = _auth_client(viewer).get('/api/v2/analytics/trend/?days=abc')
    assert resp.status_code == 400


def test_trend_rejects_out_of_range_days(viewer):
    for days in ('0', '-3', '400'):
        resp = _auth_client(viewer).get(f'/api/v2/analytics/trend/?days={days}')
        assert resp.status_code == 400, days


def test_step_heatmap_scoped_to_non_admin(task, user, viewer):
    from tasks.models import ExecutionStep

    def _step(owner, name):
        ex = _make_execution(task, owner, 0, 'success')
        ExecutionStep.objects.create(
            task_result=ex,
            step_name=name,
            step_index=0,
            step_type='action',
            status='success',
        )

    _step(user, 'admin-only-step')
    _step(viewer, 'viewer-step')

    resp = _auth_client(viewer).get('/api/v2/analytics/step-heatmap/')
    assert resp.status_code == 200, resp.data
    body = resp.data if 'results' in resp.data else resp.data['data']
    names = {s['step_name'] for s in body['results']}
    assert 'viewer-step' in names
    assert 'admin-only-step' not in names


def test_agent_performance_scoped_to_non_admin(scoped_executions, viewer):
    resp = _auth_client(viewer).get('/api/v2/analytics/agent-performance/')
    assert resp.status_code == 200, resp.data


def test_weekly_report_uses_local_date_at_utc_day_boundary(user, task, monkeypatch):
    """TD-428: created_at__date is local (Asia/Shanghai); the week window must be too.

    At UTC 00:30 (Beijing 08:30) a just-created execution belongs to the
    Beijing date, while ``timezone.now().date()`` still returns yesterday's
    UTC date. Patch only ``views.timezone.now`` so ``localdate()`` (which
    converts that value) also follows the fixed clock.
    """
    import datetime as dt

    from django.utils import timezone as dj_timezone
    from executions import views as analytics_views

    class _FrozenTimezone:
        def __init__(self, real):
            self._real = real

        def now(self):
            return dt.datetime(2026, 12, 22, 0, 30, tzinfo=dt.timezone.utc)

        def __getattr__(self, name):
            return getattr(self._real, name)

    monkeypatch.setattr(analytics_views, 'timezone', _FrozenTimezone(dj_timezone))
    _make_execution(task, user, 2, 'success')

    resp = _auth_client(user).get('/api/v2/analytics/weekly-report/')
    assert resp.status_code == 200, resp.data
    data = resp.data['data']
    assert data['week_start'] == '2026-12-21'
    assert data['total_executions'] == 1
    assert data['recovery_triggered_count'] == 1
