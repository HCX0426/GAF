"""恢复策略执行引擎（步骤/任务/应用/设备四级 handler）。

从 ``test_scheduler.py`` 按场景拆出（TD-437）: 只搬代码, 断言未改。
"""
from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from accounts.models import User
from scheduler.models import RecoveryLog
from scheduler.recovery_engine import (
    get_strategy_config,
    handle_agent_timeout,
    handle_app_freeze,
    handle_step_failure,
    handle_task_failure,
)

pytestmark = pytest.mark.e2e


def _unwrap(res):
    """适配 unified_response 信封。优先取 resp.data['data'], 降级到 resp.data 兼容裸响应。"""
    data = res.data
    if (isinstance(data, dict) and 'data' in data
            and 'code' in data and 'message' in data):
        return data['data']
    return data


def _get_results(resp):
    """适配信封 + 分页。先解信封, 再取分页 results 字段。"""
    data = _unwrap(resp)
    if isinstance(data, dict) and 'results' in data:
        return data['results']
    return data


# =========================================================================
# Recovery Engine Tests (from test_recovery.py)
# =========================================================================

class TestRecoveryEngine(TestCase):
    """恢复策略执行引擎测试"""

    def setUp(self):
        self.user = User.objects.create_user(
            username='recovery_test',
            password='testpass123',
        )

    def test_step_failure_retry_with_backoff(self):
        """TC-7.4-1: handle_step_failure 返回重试信息"""
        result = handle_step_failure(1, '点击超时')
        self.assertIn('success', result)
        self.assertEqual(result['action'], 'retry')

    def test_task_failure_below_threshold_continues(self):
        """TC-7.4-2: 任务连续失败未达阈值继续执行"""
        result = handle_task_failure(1, consecutive_failures=2)
        self.assertEqual(result['action'], 'continue')

    def test_task_failure_above_threshold_triggers_skip(self):
        """TC-7.4-3: 任务连续失败达阈值触发跳过"""
        result = handle_task_failure(1, consecutive_failures=5)
        self.assertEqual(result['action'], 'skip')

    def test_app_freeze_detection_triggers(self):
        """TC-7.4-4: 应用卡死超时触发恢复"""
        result = handle_app_freeze(1, freeze_duration_seconds=200)
        self.assertIn(result['action'], ['restart_app', 'relogin', 'notify_only'])

    def test_agent_timeout_triggers_system_recovery(self):
        """TC-7.4-5: Agent 超时触发系统级恢复"""
        result = handle_agent_timeout('test-agent', timeout_duration_seconds=600)
        self.assertEqual(result['action'], 'system_recovery')

    def test_get_strategy_config_returns_defaults(self):
        """get_strategy_config 返回默认值"""
        config = get_strategy_config()
        self.assertIn('stepLevel', config)
        self.assertIn('taskLevel', config)
        self.assertIn('appLevel', config)
        self.assertIn('deviceLevel', config)
        self.assertIn('systemLevel', config)


# =========================================================================
# P-020-A: RecoveryLog ViewSet API 测试
# =========================================================================

UserModel = get_user_model()


@pytest.fixture
def auth_client(db):
    """创建已认证的 API 客户端"""
    client = APIClient()
    user, _ = UserModel.objects.get_or_create(
        username="test_recovery_log",
        defaults={"email": "test_recovery@gaf.local", "is_active": True},
    )
    client.force_authenticate(user=user)
    return client


@pytest.fixture
def sample_logs(db):
    """创建测试用的 RecoveryLog 样本数据 (5 条, 跨多 level/多 success)

    显式设置 created_at 让排序测试稳定 (避免 auto_now_add 同 microsecond)
    """
    base_time = timezone.now() - timedelta(minutes=10)
    logs = []
    fixtures = [
        ("step", "点击失败", "重试 3/3 次", True, {"execution_step_id": 1}),
        ("task", "任务失败 5 次", "跳过当前任务", True, {"task_execution_id": 1}),
        ("app", "设备 1 卡死 200s", "重启游戏应用", True, {"device_id": 1}),
        ("device", "设备 2 崩溃", "重启模拟器", False, {"device_id": 2}),
        ("system", "Agent timeout", "通知+离线+重分配", True, {"agent_id": "a1"}),
    ]
    for idx, (level, event, action, success, details) in enumerate(fixtures):
        log = RecoveryLog.objects.create(
            recovery_level=level,
            trigger_event=event,
            action_taken=action,
            success=success,
            details=details,
        )
        # 强制 created_at 错开 (idx 0 最旧, idx 4 最新)
        RecoveryLog.objects.filter(pk=log.pk).update(created_at=base_time + timedelta(seconds=idx))
        log.refresh_from_db()
        logs.append(log)
    return logs


@pytest.mark.django_db
class TestRecoveryLogList:
    """测试 RecoveryLog 列表 API"""

    def test_list_returns_all_logs(self, auth_client, sample_logs):
        """GET /api/scheduler/recovery-logs/ 应返回全部 5 条记录"""
        url = reverse("recovery-log-list")
        res = auth_client.get(url)
        assert res.status_code == status.HTTP_200_OK
        # DRF 默认分页, 但我们的 ViewSet 未配 pagination_class, 应直接返回 list
        # 兼容: 既支持 list 也支持 paginated dict
        results = _get_results(res)
        assert len(results) == 5

    def test_list_ordering_desc_by_created_at(self, auth_client, sample_logs):
        """默认应按 -created_at 排序 (最新在前)"""
        url = reverse("recovery-log-list")
        res = auth_client.get(url)
        results = _get_results(res)
        # 第一条应 id 最大的 (最后创建的)
        ids = [r["id"] for r in results]
        assert ids == sorted(ids, reverse=True)

    def test_filter_by_recovery_level(self, auth_client, sample_logs):
        """?recovery_level=step 应只返回 step 级别"""
        url = reverse("recovery-log-list") + "?recovery_level=step"
        res = auth_client.get(url)
        results = _get_results(res)
        assert len(results) == 1
        assert results[0]["recovery_level"] == "step"
        assert results[0]["recovery_level_display"] == "步骤级"

    def test_filter_by_success_true(self, auth_client, sample_logs):
        """?success=true 应只返回成功的 (5 条样本中 4 条 success=True)"""
        url = reverse("recovery-log-list") + "?success=true"
        res = auth_client.get(url)
        results = _get_results(res)
        assert len(results) == 4
        for r in results:
            assert r["success"] is True

    def test_filter_by_success_false(self, auth_client, sample_logs):
        """?success=false 应只返回失败的 (5 条样本中 1 条 success=False)"""
        url = reverse("recovery-log-list") + "?success=false"
        res = auth_client.get(url)
        results = _get_results(res)
        assert len(results) == 1
        assert results[0]["success"] is False
        assert results[0]["recovery_level"] == "device"


@pytest.mark.django_db
class TestRecoveryLogDetail:
    """测试 RecoveryLog 详情 API"""

    def test_retrieve_single_log(self, auth_client, sample_logs):
        """GET /api/scheduler/recovery-logs/{id}/ 应返回单条记录"""
        log = sample_logs[0]
        url = reverse("recovery-log-detail", kwargs={"pk": log.pk})
        res = auth_client.get(url)
        assert res.status_code == status.HTTP_200_OK
        body = _unwrap(res)
        assert body["id"] == log.id
        assert body["trigger_event"] == "点击失败"
        assert body["action_taken"] == "重试 3/3 次"
        assert body["details"] == {"execution_step_id": 1}

    def test_retrieve_404_not_found(self, auth_client, sample_logs):
        """访问不存在的 ID 应返回 404"""
        url = reverse("recovery-log-detail", kwargs={"pk": 99999})
        res = auth_client.get(url)
        assert res.status_code == status.HTTP_404_NOT_FOUND

    def test_serialized_fields_complete(self, auth_client, sample_logs):
        """序列化应包含全部 8 个字段"""
        log = sample_logs[2]  # app level
        url = reverse("recovery-log-detail", kwargs={"pk": log.pk})
        res = auth_client.get(url)
        body = _unwrap(res)
        expected_fields = {
            "id",
            "recovery_level",
            "recovery_level_display",
            "trigger_event",
            "action_taken",
            "success",
            "details",
            "created_at",
        }
        assert set(body.keys()) == expected_fields
        assert body["recovery_level_display"] == "应用级"


@pytest.mark.django_db
class TestRecoveryLogAuth:
    """测试 RecoveryLog API 认证"""

    def test_unauthenticated_returns_401(self, sample_logs):
        """未认证请求应返回 401"""
        client = APIClient()  # 未 force_authenticate
        url = reverse("recovery-log-list")
        res = client.get(url)
        assert res.status_code == status.HTTP_401_UNAUTHORIZED

    def test_readonly_no_post(self, auth_client, sample_logs):
        """只读 ViewSet 不应接受 POST"""
        url = reverse("recovery-log-list")
        res = auth_client.post(url, data={}, format='json')
        # ReadOnlyModelViewSet 不允许 POST, 应返回 405
        assert res.status_code == status.HTTP_405_METHOD_NOT_ALLOWED
