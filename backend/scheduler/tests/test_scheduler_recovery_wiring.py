"""P-048: 5 层恢复引擎接线（信号 / 卡死检测 / 心跳超时 / 真实动作 / 端到端）。

从 ``test_scheduler.py`` 按场景拆出（TD-437）: 只搬代码, 断言未改。
"""
from datetime import timedelta
from unittest.mock import MagicMock, patch

import pytest
from django.test import TestCase
from django.utils import timezone
from workers.models import Device, Worker

from accounts.models import User
from scheduler.models import RecoveryLog
from scheduler.recovery_engine import (
    execute_recovery_action,
)
from tasks.models import ExecutionStep, Task, TaskExecution

pytestmark = pytest.mark.e2e



# =========================================================================
# P-048: 5 层恢复引擎接线测试
# =========================================================================

# ─────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────


def _make_agent(*, status=Worker.Status.ONLINE, last_heartbeat=None, agent_id='agent-1'):
    """Create a minimal Agent for testing."""
    return Worker.objects.create(
        agent_id=agent_id,
        hostname=f'host-{agent_id}',
        status=status,
        last_heartbeat=last_heartbeat or timezone.now(),
    )


def _make_device(agent, *, status=Device.Status.ONLINE, name='test-device'):
    """Create a minimal Device bound to an agent."""
    return Device.objects.create(
        agent=agent,
        name=name,
        device_type=Device.DeviceType.WINDOWS,
        status=status,
    )


# ─────────────────────────────────────────────
# 1. Device crash recovery signal
# ─────────────────────────────────────────────


class TestDeviceCrashRecoverySignal(TestCase):
    """agents/signals.py: trigger_device_crash_recovery"""

    def setUp(self):
        self.agent = _make_agent()
        self.device = _make_device(self.agent, status=Device.Status.ONLINE)

    def test_online_to_error_triggers_handle_device_crash(self):
        """Device.status ONLINE → ERROR: handle_device_crash 应被调用 1 次."""
        with (
            patch('scheduler.recovery_engine.handle_device_crash') as mock_handler,
            self.captureOnCommitCallbacks(execute=True),
        ):
            self.device.status = Device.Status.ERROR
            self.device.save(update_fields=['status'])

        mock_handler.assert_called_once_with(device_id=self.device.id)

    def test_error_to_error_does_not_trigger(self):
        """ERROR → ERROR: 不应重复触发 (避免 recovery storm)."""
        # 先把 device 置为 ERROR
        with (
            patch('scheduler.recovery_engine.handle_device_crash') as mock_first,
            self.captureOnCommitCallbacks(execute=True),
        ):
            self.device.status = Device.Status.ERROR
            self.device.save(update_fields=['status'])
        self.assertEqual(mock_first.call_count, 1)

        # 再次保存, 仍是 ERROR (改 extra_info 触发 full save)
        with (
            patch('scheduler.recovery_engine.handle_device_crash') as mock_second,
            self.captureOnCommitCallbacks(execute=True),
        ):
            self.device.extra_info = {'note': 'still broken'}
            self.device.save()

        mock_second.assert_not_called()

    def test_error_to_online_does_not_trigger(self):
        """ERROR → ONLINE: 恢复成功路径, 不应触发 crash recovery."""
        # 先置为 ERROR
        with self.captureOnCommitCallbacks(execute=True):
            self.device.status = Device.Status.ERROR
            self.device.save(update_fields=['status'])

        # 再恢复为 ONLINE
        with (
            patch('scheduler.recovery_engine.handle_device_crash') as mock_handler,
            self.captureOnCommitCallbacks(execute=True),
        ):
            self.device.status = Device.Status.ONLINE
            self.device.save(update_fields=['status'])

        mock_handler.assert_not_called()

    def test_update_fields_excluding_status_skips_trigger(self):
        """update_fields 不含 status 时跳过 crash recovery."""
        with (
            patch('scheduler.recovery_engine.handle_device_crash') as mock_handler,
            self.captureOnCommitCallbacks(execute=True),
        ):
            self.device.name = 'renamed-device'
            self.device.save(update_fields=['name'])

        mock_handler.assert_not_called()

    def test_created_device_skips_trigger(self):
        """新建设备 (created=True) 不触发 crash recovery (由 register 流程处理)."""
        with (
            patch('scheduler.recovery_engine.handle_device_crash') as mock_handler,
            self.captureOnCommitCallbacks(execute=True),
        ):
            _make_device(self.agent, name='brand-new', status=Device.Status.ERROR)

        mock_handler.assert_not_called()


# ─────────────────────────────────────────────
# 2. App freeze detection Celery task
# ─────────────────────────────────────────────


class TestDetectAppFreezeTask(TestCase):
    """scheduler/tasks.py: detect_app_freeze"""

    def setUp(self):
        self.user = User.objects.create_user(username='p048_user', password='test123')
        self.agent = _make_agent(agent_id='freeze-agent')
        self.device = _make_device(self.agent, name='freeze-device')
        self.task = Task.objects.create(name='p048-freeze-task')
        self.task_result = TaskExecution.objects.create(
            task=self.task,
            agent=self.agent,
            device=self.device,
            triggered_by=self.user,
            status=TaskExecution.Status.RUNNING,
        )

    def _make_frozen_step(self, freeze_seconds=200):
        """Create a RUNNING ExecutionStep started ``freeze_seconds`` ago."""
        step = ExecutionStep.objects.create(
            task_result=self.task_result,
            step_index=0,
            node_id='frozen-node',
            step_type='pipeline_node',
            step_name='frozen-node',
            status=ExecutionStep.Status.RUNNING,
        )
        # Backdate started_at so the step looks frozen
        step.started_at = timezone.now() - timedelta(seconds=freeze_seconds)
        step.save(update_fields=['started_at'])
        return step

    def test_frozen_step_triggers_handle_app_freeze(self):
        """RUNNING step 超 freezeTimeoutSeconds 应触发 handle_app_freeze."""
        self._make_frozen_step(freeze_seconds=200)  # > default 120s

        with patch('scheduler.recovery_engine.handle_app_freeze') as mock_handler:
            from scheduler.tasks import detect_app_freeze
            detect_app_freeze()

        mock_handler.assert_called_once()
        call_kwargs = mock_handler.call_args.kwargs
        self.assertEqual(call_kwargs['device_id'], self.device.id)
        self.assertGreaterEqual(call_kwargs['freeze_duration_seconds'], 120)

    def test_short_running_step_does_not_trigger(self):
        """RUNNING step 未达 freezeTimeoutSeconds 不应触发."""
        self._make_frozen_step(freeze_seconds=30)  # < default 120s

        with patch('scheduler.recovery_engine.handle_app_freeze') as mock_handler:
            from scheduler.tasks import detect_app_freeze
            detect_app_freeze()

        mock_handler.assert_not_called()

    def test_freeze_detection_disabled_skips_scan(self):
        """freezeDetection=False 时跳过整个扫描."""
        self._make_frozen_step(freeze_seconds=300)

        with (
            patch(
                'scheduler.recovery_engine.get_strategy_config',
                return_value={'appLevel': {'freezeDetection': False}},
            ),
            patch('scheduler.recovery_engine.handle_app_freeze') as mock_handler,
        ):
            from scheduler.tasks import detect_app_freeze
            detect_app_freeze()

        mock_handler.assert_not_called()

    def test_dedup_skips_recent_recovery_log(self):
        """同设备在 dedup 窗口内已有 app-level RecoveryLog 时跳过."""
        self._make_frozen_step(freeze_seconds=200)

        # 预先写一条 app-level RecoveryLog, target_id = device.id
        RecoveryLog.objects.create(
            recovery_level='app',
            trigger_event='device 1 游戏卡死 200 秒',
            action_taken='ActionChain: 2/2 步完成',
            success=True,
            details={'target_id': self.device.id},
        )

        with patch('scheduler.recovery_engine.handle_app_freeze') as mock_handler:
            from scheduler.tasks import detect_app_freeze
            detect_app_freeze()

        mock_handler.assert_not_called()

    def test_terminal_task_execution_not_scanned(self):
        """TaskExecution 已 FAILED 时, 其 RUNNING step 不会被扫描."""
        self._make_frozen_step(freeze_seconds=200)
        self.task_result.status = TaskExecution.Status.FAILED
        self.task_result.save(update_fields=['status'])

        with patch('scheduler.recovery_engine.handle_app_freeze') as mock_handler:
            from scheduler.tasks import detect_app_freeze
            detect_app_freeze()

        mock_handler.assert_not_called()

    def test_device_without_device_id_skipped(self):
        """TaskExecution.device_id 为 null 时跳过 (无法 map 到 device-level chain)."""
        self.task_result.device = None
        self.task_result.save(update_fields=['device'])
        self._make_frozen_step(freeze_seconds=200)

        with patch('scheduler.recovery_engine.handle_app_freeze') as mock_handler:
            from scheduler.tasks import detect_app_freeze
            detect_app_freeze()

        mock_handler.assert_not_called()


# ─────────────────────────────────────────────
# 3. Heartbeat → handle_agent_timeout wiring
# ─────────────────────────────────────────────


class TestHeartbeatAgentTimeoutWiring(TestCase):
    """tasks/heartbeat.py: check_agent_heartbeats → handle_agent_timeout"""

    def setUp(self):
        # ONLINE agent with stale heartbeat (>30s threshold)
        self.stale_heartbeat = timezone.now() - timedelta(seconds=60)
        self.agent = _make_agent(
            agent_id='stale-agent',
            status=Worker.Status.ONLINE,
            last_heartbeat=self.stale_heartbeat,
        )

    def test_stale_agent_triggers_handle_agent_timeout(self):
        """ONLINE agent 心跳超时 → 调用 handle_agent_timeout."""
        with patch('scheduler.recovery_engine.handle_agent_timeout') as mock_handler:
            mock_handler.return_value = {
                'success': True,
                'action': 'system_recovery',
                'details': {},
            }
            from tasks.heartbeat import check_agent_heartbeats
            check_agent_heartbeats()

        mock_handler.assert_called_once()
        call_kwargs = mock_handler.call_args.kwargs
        self.assertEqual(call_kwargs['agent_id'], self.agent.agent_id)
        # timeout_duration_seconds 应是 now - last_heartbeat 的秒数
        self.assertGreaterEqual(call_kwargs['timeout_duration_seconds'], 30)

    def test_agent_marked_offline_after_timeout(self):
        """超时 agent 应被标记为 OFFLINE (detection 层职责)."""
        with patch('scheduler.recovery_engine.handle_agent_timeout') as mock_handler:
            mock_handler.return_value = {
                'success': True,
                'action': 'system_recovery',
            }
            from tasks.heartbeat import check_agent_heartbeats
            check_agent_heartbeats()

        self.agent.refresh_from_db()
        self.assertEqual(self.agent.status, Worker.Status.OFFLINE)

    def test_never_heartbeated_agent_marked_offline(self):
        """ONLINE agent 从未心跳 (last_heartbeat=None) 也应被标记 OFFLINE.

        Regression (2026-08-27): 原实现 ``last_heartbeat__lt=threshold`` 在 SQL 中
        不匹配 NULL (NULL < timestamp 结果为 NULL, Django filter 不会选中),
        导致扫描时未心跳过的 legacy Agent 记录永远保持 ONLINE, 工作台显示
        幻影 agent。修复后 IS NULL 与超时联合判定。
        """
        # NOTE: 不能走 _make_agent — 它会把 last_heartbeat=None 兜底成当前时间。
        # 这里直接建一条真的"从未心跳"记录 (last_heartbeat IS NULL)。
        phantom_agent = Worker.objects.create(
            agent_id='phantom-agent',
            hostname='host-phantom-agent',
            status=Worker.Status.ONLINE,
            last_heartbeat=None,
        )
        # Agent 离线后其管理的窗口必须联动离线 (一致性, mark_agent_devices_offline)
        phantom_device = _make_device(phantom_agent, name='phantom-window')
        with patch('scheduler.recovery_engine.handle_agent_timeout') as mock_handler:
            mock_handler.return_value = {
                'success': True,
                'action': 'system_recovery',
            }
            from tasks.heartbeat import check_agent_heartbeats
            check_agent_heartbeats()

        # setUp 的 stale-agent 也会同时被检测, 这里只断言 phantom-agent 被处理到
        phantom_calls = [
            c.kwargs for c in mock_handler.call_args_list
            if c.kwargs.get('agent_id') == 'phantom-agent'
        ]
        self.assertEqual(len(phantom_calls), 1)
        phantom_kwargs = phantom_calls[0]
        # never-heartbeated → 按最大超时处理, 不应为负或极小
        self.assertGreaterEqual(phantom_kwargs['timeout_duration_seconds'], 30)
        phantom_agent.refresh_from_db()
        self.assertEqual(phantom_agent.status, Worker.Status.OFFLINE)
        # 窗口联动离线
        phantom_device.refresh_from_db()
        self.assertEqual(phantom_device.status, Device.Status.OFFLINE)

    def test_waiting_action_fails_running_executions(self):
        """handle_agent_timeout 返回 'waiting' (grace period 未到) → 标记 task FAILED."""
        user = User.objects.create_user(username='hb_user', password='test123')
        task = Task.objects.create(name='hb-task')
        execution = TaskExecution.objects.create(
            task=task,
            agent=self.agent,
            triggered_by=user,
            status=TaskExecution.Status.RUNNING,
        )

        with patch('scheduler.recovery_engine.handle_agent_timeout') as mock_handler:
            mock_handler.return_value = {
                'success': True,
                'action': 'waiting',
            }
            from tasks.heartbeat import check_agent_heartbeats
            check_agent_heartbeats()

        execution.refresh_from_db()
        self.assertEqual(execution.status, TaskExecution.Status.FAILED)

    def test_handle_agent_timeout_exception_falls_back_to_fail_executions(self):
        """handle_agent_timeout 抛异常 → fallback 直接 fail task execution."""
        user = User.objects.create_user(username='hb_user2', password='test123')
        task = Task.objects.create(name='hb-task-2')
        execution = TaskExecution.objects.create(
            task=task,
            agent=self.agent,
            triggered_by=user,
            status=TaskExecution.Status.RUNNING,
        )

        with patch('scheduler.recovery_engine.handle_agent_timeout') as mock_handler:
            mock_handler.side_effect = RuntimeError('recovery engine down')
            from tasks.heartbeat import check_agent_heartbeats
            check_agent_heartbeats()

        execution.refresh_from_db()
        self.assertEqual(execution.status, TaskExecution.Status.FAILED)

    def test_healthy_agent_not_affected(self):
        """ONLINE agent 心跳未超时 → 不应被处理."""
        fresh_agent = _make_agent(
            agent_id='fresh-agent',
            status=Worker.Status.ONLINE,
            last_heartbeat=timezone.now(),
        )

        with patch('scheduler.recovery_engine.handle_agent_timeout') as mock_handler:
            from tasks.heartbeat import check_agent_heartbeats
            check_agent_heartbeats()

        # stale_agent 应被处理 (setUp 创建的)
        # fresh_agent 不应被处理
        mock_handler.assert_called_once_with(
            agent_id=self.agent.agent_id,
            timeout_duration_seconds=mock_handler.call_args.kwargs['timeout_duration_seconds'],
        )
        fresh_agent.refresh_from_db()
        self.assertEqual(fresh_agent.status, Worker.Status.ONLINE)


# ─────────────────────────────────────────────
# 4. execute_recovery_action 真实动作
# ─────────────────────────────────────────────


class TestExecuteRecoveryActionRealActions(TestCase):
    """scheduler/recovery_engine.py: _action_notify / _action_mark_offline / _action_reassign"""

    def setUp(self):
        self.user = User.objects.create_user(username='action_user', password='test123')
        self.agent = _make_agent(agent_id='action-agent', status=Worker.Status.ONLINE)
        # 第二个 agent 作为 reassign 备用
        self.backup_agent = _make_agent(agent_id='backup-agent', status=Worker.Status.ONLINE)
        self.task = Task.objects.create(name='action-task')
        self.task_result = TaskExecution.objects.create(
            task=self.task,
            agent=self.agent,
            triggered_by=self.user,
            status=TaskExecution.Status.RUNNING,
        )

    def test_action_notify_broadcasts_via_channel_layer(self):
        """_action_notify 应通过 channel_layer.group_send 广播 dashboard 通知.

        Note: ``async_to_sync`` is also called by the GAF log broadcast
        system (sends to 'logs' group with 'log.entry' type) on every
        logger.info call inside ``_action_notify``. We therefore cannot
        assert ``assert_called_once`` — instead we look for any call
        whose 2nd arg has type='notification' and group='dashboard'.
        """

        with (
            patch('channels.layers.get_channel_layer') as mock_get_layer,
            patch('asgiref.sync.async_to_sync') as mock_async,
        ):
            mock_layer = MagicMock()
            mock_get_layer.return_value = mock_layer
            # async_to_sync(coro_func) → callable mock; calling it sends the message.
            mock_send = MagicMock(return_value=None)
            mock_async.return_value = mock_send

            result = execute_recovery_action(
                action_type='notify',
                target_id='admin',
                config={'message': 'test alert', 'level': 'warning'},
            )

        self.assertTrue(result['success'])
        self.assertEqual(result['action'], 'notify')

        # Find the notification call (group='dashboard', type='notification')
        # among all group_send calls (log broadcasts use 'logs' + 'log.entry').
        notify_calls = [
            c for c in mock_send.call_args_list
            if len(c.args) == 2
            and c.args[0] == 'dashboard'
            and c.args[1].get('type') == 'notification'
        ]
        self.assertEqual(
            len(notify_calls), 1,
            f'expected exactly 1 dashboard notification call, got {len(notify_calls)}',
        )
        payload = notify_calls[0].args[1]['payload']
        self.assertEqual(payload['message'], 'test alert')
        self.assertEqual(payload['level'], 'warning')
        self.assertEqual(payload['target_id'], 'admin')

    def test_action_notify_channel_layer_none_returns_error(self):
        """channel_layer 为 None 时返回 success=False."""

        with patch('channels.layers.get_channel_layer', return_value=None):
            result = execute_recovery_action(
                action_type='notify',
                target_id='admin',
                config={'message': 'test alert'},
            )

        self.assertFalse(result['success'])
        self.assertIn('error', result)

    def test_action_mark_offline_sets_agent_offline(self):
        """_action_mark_offline 应将 Agent 状态置为 OFFLINE."""

        result = execute_recovery_action(
            action_type='mark_offline',
            target_id=self.agent.agent_id,
            config={},
        )

        self.assertTrue(result['success'])
        self.agent.refresh_from_db()
        self.assertEqual(self.agent.status, Worker.Status.OFFLINE)

    def test_action_mark_offline_agent_not_found(self):
        """target_id 不存在时返回 success=False."""

        result = execute_recovery_action(
            action_type='mark_offline',
            target_id='non-existent-agent',
            config={},
        )

        self.assertFalse(result['success'])
        self.assertIn('agent not found', result.get('error', ''))

    def test_action_reassign_moves_task_to_backup_agent(self):
        """_action_reassign 应将 TaskExecution.agent 切换到备用 agent."""

        # 创建 RUNNING step, reassign 后应被重置为 PENDING
        step = ExecutionStep.objects.create(
            task_result=self.task_result,
            step_index=0,
            node_id='running-node',
            step_type='pipeline_node',
            step_name='running-node',
            status=ExecutionStep.Status.RUNNING,
        )

        result = execute_recovery_action(
            action_type='reassign',
            target_id=self.task_result.id,
            config={},
        )

        self.assertTrue(result['success'])
        self.task_result.refresh_from_db()
        self.assertEqual(self.task_result.agent_id, self.backup_agent.id)
        self.assertEqual(self.task_result.recovery_layer, 5)  # system level

        step.refresh_from_db()
        self.assertEqual(step.status, ExecutionStep.Status.PENDING)

    def test_action_reassign_no_available_agent(self):
        """无可用 agent 时返回 success=False."""

        # backup_agent 设为 BUSY, 不可用
        self.backup_agent.status = Worker.Status.BUSY
        self.backup_agent.save(update_fields=['status'])
        self.agent.status = Worker.Status.OFFLINE
        self.agent.save(update_fields=['status'])

        result = execute_recovery_action(
            action_type='reassign',
            target_id=self.task_result.id,
            config={},
        )

        self.assertFalse(result['success'])
        self.assertIn('no available agent', result.get('error', ''))

    def test_action_reassign_target_not_task_execution_id(self):
        """target_id 不是 int 时返回 success=False."""

        result = execute_recovery_action(
            action_type='reassign',
            target_id='not-a-task-id',
            config={},
        )

        self.assertFalse(result['success'])

    def test_device_command_action_dispatches_ws_frame(self):
        """P-048 升级: device-command action 通过 WS device.command 帧派发到 agent.

        替换原 placeholder 测试 (2026-07-29): restart_app / restart_emulator 等
        不再返回 'placeholder' note, 而是通过 channel_layer.group_send 发送
        device.command 帧到 agent 拥有的设备.

        Note: ``async_to_sync`` is also called by the GAF log broadcast
        system (sends to 'logs' group with 'log.entry' type) on every
        logger.info call. We therefore cannot assert ``call_count == 1``
        — instead we filter calls by group name = ``agent_{agent_id}`` and
        type = ``device.command``.
        """

        device = _make_device(self.agent, name='device-command-target')

        for action_type in ('restart_app', 'relogin', 'notify_only',
                            'restart_emulator', 'reconnect_adb', 'switch_backup'):
            with (
                patch('channels.layers.get_channel_layer') as mock_get_layer,
                patch('asgiref.sync.async_to_sync') as mock_async,
            ):
                mock_layer = MagicMock()
                mock_get_layer.return_value = mock_layer
                mock_send = MagicMock(return_value=None)
                mock_async.return_value = mock_send

                result = execute_recovery_action(
                    action_type=action_type,
                    target_id=device.id,  # Device.id → _resolve_agent_or_device_owner
                    config={'emulator_type': 'ldplayer', 'instance_id': 0},
                )

                self.assertTrue(
                    result['success'],
                    f'{action_type} should dispatch successfully, '
                    f'got: {result}',
                )
                self.assertEqual(result['action'], action_type)
                self.assertEqual(result['target_id'], device.id)
                self.assertIn('agent_id', result['details'])
                self.assertEqual(result['details']['agent_id'], self.agent.agent_id)
                # 过滤出 device.command 派发调用 (排除 log broadcast 的 log.entry 调用)
                expected_group = f'agent_{self.agent.agent_id}'
                device_command_calls = [
                    c for c in mock_send.call_args_list
                    if len(c.args) == 2
                    and c.args[0] == expected_group
                    and c.args[1].get('type') == 'device.command'
                ]
                self.assertEqual(
                    len(device_command_calls), 1,
                    f'{action_type}: expected 1 device.command group_send call, '
                    f'got {len(device_command_calls)} (total calls: '
                    f'{mock_send.call_count})',
                )
                send_args = device_command_calls[0].args
                self.assertEqual(send_args[1]['payload']['command'], action_type)
                self.assertEqual(send_args[1]['payload']['target_id'], device.id)
                # DB Device.id is meaningless to the agent; the payload must
                # also carry the agent-side id (windows-title-{name} here,
                # since this device has no window_handle).
                self.assertEqual(
                    send_args[1]['payload']['agent_device_id'],
                    f'windows-title-{device.name}',
                )

    def test_device_command_payload_carries_agent_side_device_id(self):
        """agent_device_id 按 map_db_device_ids_to_agent_strings 规则映射.

        Windows + window_handle → ``windows-hwnd-{hwnd}``；非 Windows →
        ``str(Device.id)``。agent 端据此定位设备，而不是落到 active device。
        """
        from workers.models import Device as DeviceModel

        windows_device = _make_device(self.agent, name='hwnd-device')
        windows_device.window_handle = '123456'
        windows_device.save(update_fields=['window_handle'])
        android_device = DeviceModel.objects.create(
            agent=self.agent,
            name='emulator-device',
            device_type=DeviceModel.DeviceType.EMULATOR,
            status=DeviceModel.Status.ONLINE,
        )

        cases = [
            (windows_device, 'windows-hwnd-123456'),
            (android_device, str(android_device.id)),
        ]
        for device, expected in cases:
            with (
                patch('channels.layers.get_channel_layer') as mock_get_layer,
                patch('asgiref.sync.async_to_sync') as mock_async,
            ):
                mock_layer = MagicMock()
                mock_get_layer.return_value = mock_layer
                mock_send = MagicMock(return_value=None)
                mock_async.return_value = mock_send

                result = execute_recovery_action(
                    action_type='restart_app',
                    target_id=device.id,
                    config={},
                )

            self.assertTrue(result['success'], f'got: {result}')
            self.assertEqual(result['details']['agent_device_id'], expected)
            payload = next(
                c.args[1]['payload'] for c in mock_send.call_args_list
                if len(c.args) == 2
                and c.args[1].get('type') == 'device.command'
            )
            self.assertEqual(payload['agent_device_id'], expected)

    def test_device_command_action_unresolvable_target_returns_error(self):
        """target_id 无法解析到 agent 时返回 success=False."""

        # 999999 是一个不存在的 Device.id
        result = execute_recovery_action(
            action_type='restart_app',
            target_id=999999,
            config={},
        )

        self.assertFalse(result['success'])
        self.assertIn('cannot resolve agent', result['error'])

    def test_device_command_action_channel_layer_none_returns_error(self):
        """channel_layer 为 None 时返回 success=False."""

        device = _make_device(self.agent, name='no-channel-layer-target')
        with patch('channels.layers.get_channel_layer', return_value=None):
            result = execute_recovery_action(
                action_type='restart_emulator',
                target_id=device.id,
                config={'emulator_type': 'ldplayer', 'instance_id': 0},
            )

        self.assertFalse(result['success'])
        self.assertIn('channel layer', result['error'])

    def test_semantic_action_returns_success(self):
        """语义性 action (retry/skip) 返回 success=True.

        S2-2.7 (2026-08-17): restart / switch_account 不再无条件下成功 —
        需解析到执行 agent 的 ONLINE 设备才派发 device.command; 无执行
        上下文时返回显式 error (不再返回假 success). retry/skip 保持
        原地语义.
        """

        # 不存在的 target → retry/skip 宽容处理, restart/switch_account 显式 error
        for action_type in ('retry', 'skip'):
            result = execute_recovery_action(
                action_type=action_type,
                target_id=999999,
                config={},
            )
            self.assertIn('success', result)

        for action_type in ('restart', 'switch_account'):
            result = execute_recovery_action(
                action_type=action_type,
                target_id=999999,
                config={},
            )
            self.assertFalse(result['success'])
            self.assertIn('cannot resolve target', result['error'])

        # 已有 execution (RUNNING + agent) 但无 ONLINE 设备 → 设备缺失 error
        result = execute_recovery_action(
            action_type='restart',
            target_id=self.task_result.id,
            config={},
        )
        self.assertFalse(result['success'])
        self.assertIn('ONLINE device', result['error'])

    def test_unknown_action_returns_error(self):
        """未知 action_type 应返回 success=False + error."""

        result = execute_recovery_action(
            action_type='unknown_action',
            target_id=1,
            config={},
        )

        self.assertFalse(result['success'])
        self.assertIn('unknown action_type', result.get('error', ''))


# ─────────────────────────────────────────────
# 5. End-to-end: handle_device_crash via signal → ActionChain → RecoveryLog
# ─────────────────────────────────────────────


class TestDeviceCrashRecoveryEndToEnd(TestCase):
    """端到端: Device ERROR → signal → handle_device_crash → RecoveryLog 写入."""

    def setUp(self):
        self.agent = _make_agent(agent_id='e2e-agent')
        self.device = _make_device(self.agent, status=Device.Status.ONLINE)

    def test_device_error_writes_recovery_log(self):
        """Device ONLINE → ERROR 应产生 app/device level RecoveryLog 记录."""
        before = RecoveryLog.objects.filter(recovery_level='device').count()

        with self.captureOnCommitCallbacks(execute=True):
            self.device.status = Device.Status.ERROR
            self.device.save(update_fields=['status'])

        after = RecoveryLog.objects.filter(recovery_level='device').count()
        self.assertEqual(after, before + 1)

        log = RecoveryLog.objects.filter(
            recovery_level='device',
        ).order_by('-created_at').first()
        self.assertIsNotNone(log)
        self.assertIn(str(self.device.id), log.trigger_event)
        self.assertIn('崩溃', log.trigger_event)
