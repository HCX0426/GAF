"""调度引擎逻辑测试（时间窗口 / 账户轮换 / 自动停止 / 执行计划）。

从 ``test_scheduler.py`` 按场景拆出（TD-437）: 只搬代码, 断言未改。
"""
import datetime
from unittest.mock import patch

import pytest
from django.test import TestCase
from django.utils import timezone
from gaf_core.error_codes import ErrorCode
from pipeline.models import TaskChain, TaskChainExecution, TaskChainNode
from rest_framework import status
from rest_framework.test import APIClient
from workers.models import Device, Worker

from accounts.models import GameAccount, User
from gamestate.models import GameProfile
from scheduler.engine import (
    calculate_account_order,
    check_auto_stop_conditions,
    check_time_window,
    generate_execution_plan,
)
from scheduler.models import (
    AutoStopCondition,
    GameAccountRotation,
    TimeWindow,
)
from tasks.models import Task

pytestmark = pytest.mark.e2e


def _gp(name):
    """测试 helper: window-centric 唯一游戏维度 (find_or_create 全局 profile)."""
    return GameProfile.objects.get_or_create(game_name=name)[0]


def _unwrap_original(resp):
    """适配 unified_response 信封。优先取 resp.data['data'], 降级到 resp.data 兼容裸响应。"""
    data = resp.data
    if (isinstance(data, dict) and 'data' in data
            and 'code' in data and 'message' in data):
        return data['data']
    return data


def _get_results_original(resp):
    """适配信封 + 分页。先解信封, 再取分页 results 字段。"""
    data = _unwrap_original(resp)
    if isinstance(data, list):
        return data
    if isinstance(data, dict) and 'results' in data:
        return data['results']
    return data


class TestTimeWindowCheck(TestCase):
    """时间窗口检查测试"""

    def test_inside_time_window(self):
        """TC-6.3.2-1：时间窗口内正常触发"""
        TimeWindow.objects.create(
            start_time=datetime.time(6, 0),
            end_time=datetime.time(12, 0),
            days_of_week=[1, 2, 3, 4, 5],
            is_enabled=True,
        )

        test_time = timezone.make_aware(
            datetime.datetime(2026, 5, 21, 8, 0, 0)  # 周四
        )
        self.assertTrue(check_time_window(test_time))

    def test_outside_time_window(self):
        """TC-6.3.2-2：时间窗口外跳过"""
        TimeWindow.objects.create(
            start_time=datetime.time(6, 0),
            end_time=datetime.time(12, 0),
            days_of_week=[1, 2, 3, 4, 5],
            is_enabled=True,
        )

        test_time = timezone.make_aware(
            datetime.datetime(2026, 5, 21, 14, 0, 0)
        )
        self.assertFalse(check_time_window(test_time))


class TestAccountRotation(TestCase):
    """账户轮换策略测试"""

    def setUp(self):
        self.user = User.objects.create_user(
            username='rotation_test',
            password='testpass123',
        )
        self.account1 = GameAccount.objects.create(
            owner=self.user,
            game_profile=_gp('TestGame'),
            username='account_a',
            server_region='官服',
            login_method='password',
            status='ok',
        )
        self.account2 = GameAccount.objects.create(
            owner=self.user,
            game_profile=_gp('TestGame'),
            username='account_b',
            server_region='官服',
            login_method='password',
            status='ok',
        )
        self.account3 = GameAccount.objects.create(
            owner=self.user,
            game_profile=_gp('TestGame'),
            username='account_banned',
            server_region='官服',
            login_method='password',
            status='error',
        )

    def test_sequential_rotation(self):
        """TC-6.3.2-3：顺序轮换策略正确计算账户顺序"""
        rule = GameAccountRotation.objects.create(
            name='测试顺序',
            rotation_strategy='sequential',
            auto_skip_blocked=True,
        )
        rule.accounts.add(self.account1, self.account2)

        accounts = rule.accounts.all()
        ordered = calculate_account_order(rule, accounts)
        self.assertEqual(len(ordered), 2)

    def test_random_rotation(self):
        """TC-6.3.2-4：随机轮换策略返回账户列表"""
        rule = GameAccountRotation.objects.create(
            name='测试随机',
            rotation_strategy='random',
            auto_skip_blocked=False,
        )
        rule.accounts.add(self.account1, self.account2)

        accounts = rule.accounts.all()
        ordered = calculate_account_order(rule, accounts)
        self.assertEqual(len(ordered), 2)

    def test_skip_blocked_account(self):
        """TC-6.3.2-6：跳过被封禁账户"""
        rule = GameAccountRotation.objects.create(
            name='测试跳过封禁',
            rotation_strategy='sequential',
            auto_skip_blocked=True,
        )
        rule.accounts.add(self.account1, self.account2, self.account3)

        accounts = rule.accounts.all()
        ordered = calculate_account_order(rule, accounts)
        self.assertEqual(len(ordered), 2)
        account_ids = [a.id for a in ordered]
        self.assertNotIn(self.account3.id, account_ids)


class TestAutoStopConditions(TestCase):
    """自动停止条件测试"""

    def test_trigger_consecutive_failures(self):
        """连续失败触发停止条件"""
        AutoStopCondition.objects.create(
            condition_type='consecutive_failures',
            is_enabled=True,
            threshold=5,
            action='stop_all',
        )

        triggered = check_auto_stop_conditions(consecutive_failures=5)
        self.assertEqual(len(triggered), 1)

    def test_no_trigger_below_threshold(self):
        """未达阈值不触发"""
        AutoStopCondition.objects.create(
            condition_type='consecutive_failures',
            is_enabled=True,
            threshold=5,
            action='stop_all',
        )

        triggered = check_auto_stop_conditions(consecutive_failures=3)
        self.assertEqual(len(triggered), 0)

    def test_trigger_device_offline(self):
        """设备离线触发停止条件"""
        AutoStopCondition.objects.create(
            condition_type='device_offline',
            is_enabled=True,
            threshold=10,
            action='stop_device',
        )

        triggered = check_auto_stop_conditions(device_offline_minutes=15)
        self.assertEqual(len(triggered), 1)

    def test_trigger_window_end(self):
        """时间窗口结束触发"""
        AutoStopCondition.objects.create(
            condition_type='window_end',
            is_enabled=True,
            action='stop_all',
        )

        triggered = check_auto_stop_conditions(in_time_window=False)
        self.assertEqual(len(triggered), 1)

    def test_condition_disabled_not_trigger(self):
        """已禁用条件不触发"""
        AutoStopCondition.objects.create(
            condition_type='all_completed',
            is_enabled=False,
            action='stop_all',
        )

        triggered = check_auto_stop_conditions(all_accounts_completed=True)
        self.assertEqual(len(triggered), 0)


class TestExecutionPlan(TestCase):
    """generate_execution_plan tests (spec §2.4.2 — window-centric, no fallback)."""

    def setUp(self):
        self.user = User.objects.create_user(
            username='plan_test',
            password='testpass123',
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_generate_7_day_plan(self):
        """days=7 generates a plan without crashing."""
        plans = generate_execution_plan(days=7)
        self.assertIsInstance(plans, list)

    def test_plan_returns_empty_when_no_default_task_chain(self):
        """TD-097: empty_fallback path removed — plan is empty when no device
        has a default_task_chain configured (no placeholder item)."""
        plans = generate_execution_plan(days=7)
        self.assertEqual(plans, [])

    def test_plan_structure_matches_spec(self):
        """Plan items have the spec §2.4.2 structure."""
        profile = GameProfile.objects.create(game_name='BD2')
        chain = TaskChain.objects.create(
            name='BD2-daily',
            game_profile=profile,
            is_enabled=True,
            is_default=True,
            created_by=self.user,
        )
        profile.default_task_chain = chain
        profile.save(update_fields=['default_task_chain'])
        Device.objects.create(
            name='Win-PC-1',
            device_type='windows',
            game_profile=profile,
        )

        plans = generate_execution_plan(days=1)
        self.assertEqual(len(plans), 1)
        plan = plans[0]
        required_keys = {
            'device_id', 'device_name', 'account_id', 'account_name',
            'task_chain_id', 'task_chain_name', 'day_offset',
        }
        self.assertTrue(required_keys.issubset(plan.keys()))
        self.assertEqual(plan['task_chain_name'], 'BD2-daily')
        self.assertEqual(plan['device_name'], 'Win-PC-1')
        self.assertEqual(plan['day_offset'], 0)
        self.assertIsNone(plan['account_id'])
        self.assertIsNone(plan['account_name'])

    def test_plan_one_item_per_device_per_day(self):
        """Each device with a default_task_chain produces exactly one item per day."""
        profile = GameProfile.objects.create(game_name='BD2')
        chain = TaskChain.objects.create(
            name='BD2-daily',
            game_profile=profile,
            is_enabled=True,
            is_default=True,
            created_by=self.user,
        )
        profile.default_task_chain = chain
        profile.save(update_fields=['default_task_chain'])
        Device.objects.create(name='Dev-A', device_type='windows', game_profile=profile)
        Device.objects.create(name='Dev-B', device_type='windows', game_profile=profile)

        plans = generate_execution_plan(days=3)
        # 2 devices × 3 days = 6 items
        self.assertEqual(len(plans), 6)
        # Each day_offset should have exactly 2 items (one per device)
        for day_offset in range(3):
            day_items = [p for p in plans if p['day_offset'] == day_offset]
            self.assertEqual(len(day_items), 2)

    def test_today_schedule_api(self):
        """Today schedule API returns correct shape."""
        res = self.client.get('/api/v2/scheduler/today/')
        self.assertIn(res.status_code, [status.HTTP_200_OK, status.HTTP_401_UNAUTHORIZED])

        if res.status_code == status.HTTP_200_OK:
            body = _unwrap_original(res)
            self.assertIn('date', body)
            self.assertIn('items', body)
            self.assertIn('total', body)
            self.assertIn('completed', body)
            self.assertIn('failed', body)

    def test_today_schedule_planned_status_and_empty_account(self):
        """N219: 计划项状态为 planned(计划中) + 无绑定账户时 account_name 为空串.

        今日日程 = 计划排期 (引擎按 Device+default_task_chain 推导), 非实际执行:
        ① 状态用 planned 而非 pending, 避免"待执行"误导 ② 未绑账户时
        account_name 为 "" (前端不渲染空段箭头), 而非 "未知账户".
        """
        profile = GameProfile.objects.create(game_name='BD2-plan')
        chain = TaskChain.objects.create(
            name='BD2-daily-plan',
            game_profile=profile,
            is_enabled=True,
            is_default=True,
            created_by=self.user,
        )
        profile.default_task_chain = chain
        profile.save(update_fields=['default_task_chain'])
        Device.objects.create(name='Win-PC-1', device_type='windows', game_profile=profile)

        res = self.client.get('/api/v2/scheduler/today/')
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        body = _unwrap_original(res)
        self.assertEqual(body['total'], 1)
        item = body['items'][0]
        self.assertEqual(item['status'], 'planned')
        self.assertEqual(item['account_name'], '')
        self.assertEqual(item['device_name'], 'Win-PC-1')
        self.assertEqual(item['task_chain_name'], 'BD2-daily-plan')


class TestPlanAPIIntegration(TestCase):
    """Execution plan API integration tests."""

    def setUp(self):
        self.user = User.objects.create_user(
            username='plan_api_test',
            password='testpass123',
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_execution_plan_api_returns_200(self):
        """Execution plan API returns 200."""
        res = self.client.get('/api/v2/scheduler/execution-plan/?days=7')
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        body = _unwrap_original(res)
        self.assertIn('days', body)
        self.assertIn('events', body)

    def test_execution_plan_api_defaults_to_7_days(self):
        """Execution plan API defaults to 7 days."""
        res = self.client.get('/api/v2/scheduler/execution-plan/')
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(_unwrap_original(res)['days'], 7)

    def test_execution_plan_api_invalid_days_returns_400(self):
        """spec-55 TD-293: invalid days param (non-int) returns 400, not 500."""
        res = self.client.get('/api/v2/scheduler/execution-plan/?days=abc')
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)
        # unified_response 信封: 错误响应字段是 message (非 error), data 为 None
        self.assertEqual(res.data['code'], ErrorCode.INVALID_PARAMS)
        self.assertIn('message', res.data)


class TestUnattendedStartRealDispatch(TestCase):
    """unattended_start_view real TaskChain dispatch (spec §2.4.1).

    Success path mocks dispatch_chain_node.delay so no Celery task runs.
    """

    def setUp(self):
        self.client = APIClient()
        self.user = User.objects.create_superuser('admin', 'admin@test.com', 'admin123')
        self.user.role = 'admin'
        self.user.save(update_fields=['role'])
        self.client.force_authenticate(user=self.user)
        # P-009 Phase 1: no module-level dict to reset — Django TestCase
        # rolls back DB transaction between tests, so each test starts
        # with no UnattendedSession records.
        # P-011: start requires game_profile_id — shared profile for tests
        # that don't construct their own profile/chain/device setup.
        self.game_profile = GameProfile.objects.create(
            game_name='Game-Scheduler-Plan-Test',
        )

    def test_already_running_returns_409(self):
        """If unattended mode is already running, POST start returns 409.

        P-009 Phase 1: replaced direct dict manipulation with a real
        POST start to create an active session, then a second POST start.
        P-011: 409 is scoped per game_profile_id — second start with the
        same game_profile_id hits the singleton guard.
        """
        url = '/api/v2/scheduler/unattended/start/'
        payload = {'game_profile_id': self.game_profile.id}
        # First start creates an active RUNNING session
        self.client.post(url, payload, format='json')
        # Second start with the same game_profile_id hits the 409 guard
        res = self.client.post(url, payload, format='json')
        self.assertEqual(res.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(res.data['code'], ErrorCode.INVALID_PARAMS)

    def test_no_devices_with_default_task_chain_returns_zero_dispatch(self):
        """No devices with default_task_chain → dispatched_count=0, status=running."""
        res = self.client.post(
            '/api/v2/scheduler/unattended/start/',
            {'game_profile_id': self.game_profile.id},
            format='json',
        )
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        body = _unwrap_original(res)
        self.assertEqual(body['status'], 'running')
        self.assertEqual(body['dispatched_count'], 0)
        self.assertEqual(body['skipped_count'], 0)
        self.assertEqual(body['failed_count'], 0)

    def test_device_with_disabled_chain_is_skipped(self):
        """Device bound to a disabled default_task_chain chain is skipped."""
        profile = GameProfile.objects.create(game_name='BD2')
        chain = TaskChain.objects.create(
            name='disabled-chain',
            game_profile=profile,
            is_enabled=False,
            is_default=True,
            created_by=self.user,
        )
        profile.default_task_chain = chain
        profile.save(update_fields=['default_task_chain'])
        agent = Worker.objects.create(
            agent_id='online-agent-1',
            hostname='host-1',
            status=Worker.Status.ONLINE,
        )
        Device.objects.create(
            name='Win-PC-1',
            device_type='windows',
            game_profile=profile,
            agent=agent,
        )

        res = self.client.post(
            '/api/v2/scheduler/unattended/start/',
            {'game_profile_id': profile.id},
            format='json',
        )
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        body = _unwrap_original(res)
        self.assertEqual(body['dispatched_count'], 0)
        self.assertEqual(body['skipped_count'], 1)
        self.assertEqual(body['skipped'][0]['reason'], 'chain_disabled')

    def test_device_without_online_agent_not_in_dispatch_list(self):
        """Device with offline/no agent is filtered out by the query."""
        profile = GameProfile.objects.create(game_name='BD2')
        chain = TaskChain.objects.create(
            name='active-chain',
            game_profile=profile,
            is_enabled=True,
            is_default=True,
            created_by=self.user,
        )
        profile.default_task_chain = chain
        profile.save(update_fields=['default_task_chain'])
        # Device with offline agent
        offline_agent = Worker.objects.create(
            agent_id='offline-agent-1',
            hostname='host-offline',
            status=Worker.Status.OFFLINE,
        )
        Device.objects.create(
            name='Win-Offline',
            device_type='windows',
            game_profile=profile,
            agent=offline_agent,
        )

        res = self.client.post(
            '/api/v2/scheduler/unattended/start/',
            {'game_profile_id': profile.id},
            format='json',
        )
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        body = _unwrap_original(res)
        # Device filtered out by agent__status__in=[online, idle] query
        self.assertEqual(body['dispatched_count'], 0)
        self.assertEqual(body['skipped_count'], 0)
        self.assertEqual(body['failed_count'], 0)

    @patch('pipeline.tasks.dispatch_chain_node.delay')
    def test_device_with_online_agent_and_enabled_chain_dispatches(self, mock_delay):
        """Device with online agent + enabled default_task_chain chain dispatches."""
        profile = GameProfile.objects.create(game_name='BD2')
        chain = TaskChain.objects.create(
            name='active-chain',
            game_profile=profile,
            is_enabled=True,
            is_default=True,
            created_by=self.user,
        )
        profile.default_task_chain = chain
        profile.save(update_fields=['default_task_chain'])
        # Chain must have at least one node
        task = Task.objects.create(name='Task A')
        TaskChainNode.objects.create(chain=chain, task=task, order=1)

        agent = Worker.objects.create(
            agent_id='online-agent-2',
            hostname='host-2',
            status=Worker.Status.ONLINE,
        )
        Device.objects.create(
            name='Win-Online',
            device_type='windows',
            game_profile=profile,
            agent=agent,
        )

        res = self.client.post(
            '/api/v2/scheduler/unattended/start/',
            {'game_profile_id': profile.id},
            format='json',
        )
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        body = _unwrap_original(res)
        self.assertEqual(body['dispatched_count'], 1)
        self.assertEqual(body['skipped_count'], 0)
        self.assertEqual(body['failed_count'], 0)
        # Verify TaskChainExecution was created
        self.assertEqual(TaskChainExecution.objects.count(), 1)
        chain_exec = TaskChainExecution.objects.first()
        self.assertIn(chain_exec.id, body['dispatched_chain_execution_ids'])
        # Verify dispatch_chain_node.delay was called
        mock_delay.assert_called_once()


class TestTimeWindowCRUD(TestCase):
    """时间窗口 CRUD 测试"""

    def setUp(self):
        self.client = APIClient()
        self.user = User.objects.create_user(
            username='scheduler_test',
            password='testpass123',
            role=User.Role.ADMIN,
        )
        self.client.force_authenticate(user=self.user)
        self.base_url = '/api/v2/scheduler/time-windows/'

    def test_create_time_window(self):
        """TC-6.3.1-1：创建单个时间窗口 -> 201 + 数据正确"""
        data = {
            'start_time': '06:00:00',
            'end_time': '12:00:00',
            'days_of_week': [1, 2, 3, 4, 5],
            'is_enabled': True,
        }
        res = self.client.post(self.base_url, data, format='json')
        self.assertEqual(res.status_code, status.HTTP_201_CREATED)
        body = _unwrap_original(res)
        self.assertEqual(body['start_time'], '06:00:00')
        self.assertEqual(body['end_time'], '12:00:00')
        self.assertEqual(body['days_of_week'], [1, 2, 3, 4, 5])
        self.assertTrue(body['is_enabled'])

    def test_list_time_windows(self):
        """TC-6.3.1-2：获取时间窗口列表 -> 200 + 返回包含创建的窗口"""
        tw1 = TimeWindow.objects.create(
            start_time=datetime.time(6, 0),
            end_time=datetime.time(12, 0),
            days_of_week=[1, 2, 3],
            is_enabled=True,
        )
        tw2 = TimeWindow.objects.create(
            start_time=datetime.time(14, 0),
            end_time=datetime.time(18, 0),
            days_of_week=[1, 2, 3],
            is_enabled=False,
        )

        res = self.client.get(self.base_url)
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        items = _get_results_original(res)
        ids = [item['id'] for item in items]
        self.assertIn(tw1.id, ids)
        self.assertIn(tw2.id, ids)

    def test_update_time_window(self):
        """TC-6.3.1-3：更新时间窗口 -> 200 + 数据已更新"""
        tw = TimeWindow.objects.create(
            start_time=datetime.time(6, 0),
            end_time=datetime.time(12, 0),
            days_of_week=[1, 2, 3],
            is_enabled=True,
        )

        data = {
            'start_time': '08:00:00',
            'end_time': '14:00:00',
            'days_of_week': [1, 2, 3, 4],
            'is_enabled': True,
        }
        res = self.client.put(f'{self.base_url}{tw.id}/', data, format='json')
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        body = _unwrap_original(res)
        self.assertEqual(body['start_time'], '08:00:00')
        self.assertEqual(body['end_time'], '14:00:00')

    def test_delete_time_window(self):
        """TC-6.3.1-4：删除时间窗口 -> 204"""
        tw = TimeWindow.objects.create(
            start_time=datetime.time(6, 0),
            end_time=datetime.time(12, 0),
            days_of_week=[1, 2, 3],
            is_enabled=True,
        )

        res = self.client.delete(f'{self.base_url}{tw.id}/')
        self.assertEqual(res.status_code, status.HTTP_204_NO_CONTENT)
        self.assertEqual(TimeWindow.objects.filter(id=tw.id).count(), 0)

    def test_overlap_validation(self):
        """TC-6.3.1-5：时间窗口重叠校验 -> 400 + 错误信息"""
        TimeWindow.objects.create(
            start_time=datetime.time(6, 0),
            end_time=datetime.time(12, 0),
            days_of_week=[1, 2, 3, 4, 5],
            is_enabled=True,
        )

        data = {
            'start_time': '08:00:00',
            'end_time': '14:00:00',
            'days_of_week': [1, 2, 3, 4, 5],
            'is_enabled': True,
        }
        res = self.client.post(self.base_url, data, format='json')
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)

    def test_filter_enabled(self):
        """TC-6.3.1-6：过滤已启用窗口 -> ?enabled=true 正确过滤"""
        tw_enabled = TimeWindow.objects.create(
            start_time=datetime.time(6, 0),
            end_time=datetime.time(12, 0),
            days_of_week=[1, 2, 3],
            is_enabled=True,
        )
        tw_disabled = TimeWindow.objects.create(
            start_time=datetime.time(14, 0),
            end_time=datetime.time(18, 0),
            days_of_week=[1, 2, 3],
            is_enabled=False,
        )

        res = self.client.get(f'{self.base_url}?enabled=true')
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        items = _get_results_original(res)
        ids = [item['id'] for item in items]
        self.assertIn(tw_enabled.id, ids)
        self.assertNotIn(tw_disabled.id, ids)
