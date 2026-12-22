"""TD-425 邻域: DB ScheduledTask 与 Celery Beat 同步 (2026-12-22 P1-1).

P1-1 移除 APScheduler 后，同步逻辑由 tasks.beat.BeatSchedulerService 承担
（经 tasks.tasks.sync_scheduled_tasks 挂到 beat 每 60s 执行一次）。
本测试锁定业务语义：DB 禁用 → 移除对应 PeriodicTask；DB 启用 → 注册；
无关任务不动。
"""

from django.test import TestCase

from tasks.factories import TaskFactory
from tasks.models import ScheduledTask


def _make_scheduled_task(enabled=True):
    task = TaskFactory.create()
    return ScheduledTask.objects.create(
        task=task,
        is_enabled=enabled,
        schedule_type=ScheduledTask.ScheduleType.PERIODIC,
        cron_expression="0 * * * *",
    )


class TestSyncDbScheduledTasks(TestCase):
    """sync_scheduled_tasks: DB 状态 → Celery Beat PeriodicTask 对齐."""

    def test_disabled_task_not_registered(self):
        from tasks.beat import BeatSchedulerService

        st = _make_scheduled_task(enabled=False)
        BeatSchedulerService.sync_scheduled_tasks()
        self.assertFalse(
            self._periodic_exists(st),
            "禁用的 ScheduledTask 不应出现在 Beat PeriodicTask 中",
        )

    def test_enabled_task_registered(self):
        from tasks.beat import BeatSchedulerService

        st = _make_scheduled_task(enabled=True)
        BeatSchedulerService.sync_scheduled_tasks()
        self.assertTrue(
            self._periodic_exists(st),
            "启用的 ScheduledTask 必须注册到 Beat",
        )

    def test_disabled_task_stale_periodic_removed(self):
        from tasks.beat import BeatSchedulerService

        st = _make_scheduled_task(enabled=False)
        BeatSchedulerService.register_periodic_task(st)
        self.assertTrue(self._periodic_exists(st), "precondition: 已注册")
        BeatSchedulerService.sync_scheduled_tasks()
        self.assertFalse(
            self._periodic_exists(st),
            "DB 禁用后 sync 必须清理遗留的 Beat PeriodicTask",
        )

    def test_unrelated_periodic_untouched(self):
        from django_celery_beat.models import CrontabSchedule, PeriodicTask

        from tasks.beat import BeatSchedulerService

        _make_scheduled_task(enabled=True)
        crontab, _ = CrontabSchedule.objects.get_or_create(
            minute="*",
            hour="*",
            day_of_month="*",
            month_of_year="*",
            day_of_week="*",
        )
        PeriodicTask.objects.create(
            name="check-stuck-chains",
            task="tasks.heartbeat.check_stuck_chains",
            crontab=crontab,
        )
        BeatSchedulerService.sync_scheduled_tasks()
        self.assertTrue(PeriodicTask.objects.filter(name="check-stuck-chains").exists())

    @staticmethod
    def _periodic_exists(scheduled_task):
        from django_celery_beat.models import PeriodicTask

        return PeriodicTask.objects.filter(
            name=f"scheduled_task_{scheduled_task.id}",
        ).exists()
