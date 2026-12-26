"""``test_views_*.py`` 共用的工厂函数（TD-437 拆分时抽出）。

拆 ``test_views.py`` 之前这些 helper 住在同一个文件里，跨场景复用不被察觉。
按场景分文件后它们需要一个共同落点。

放 ``tests/`` 下而不是 ``conftest.py``：这些是普通函数不是 fixture，显式 import
比隐式注入更容易看出每个文件真正依赖什么。
"""
from datetime import timedelta

from django.utils import timezone
from pipeline.models import Pipeline

from gaf_ai.models import CustomSkill
from tasks.models import Task, TaskExecution


def _make_pipeline(user, name='Test Pipeline', graph_data=None, **kwargs):
    """Create a minimal Pipeline owned by user."""
    defaults = {
        'name': name,
        'description': 'Test pipeline',
        'graph_data': graph_data or {'nodes': [], 'edges': []},
        'version': 1,
        'is_template': False,
    }
    defaults.update(kwargs)
    return Pipeline.objects.create(user=user, **defaults)


def _make_pipeline_execution(user, task, status='success', error_message='', days_ago=1):
    """Create a TaskExecution for optimize_pipeline context (sets completed_at)."""
    started = timezone.now() - timedelta(days=days_ago)
    completed = started + timedelta(seconds=30) if status == 'success' else None
    return TaskExecution.objects.create(
        task=task,
        triggered_by=user,
        status=status,
        error_message=error_message,
        started_at=started,
        completed_at=completed,
    )


def _make_task(name='Anomaly Test Task', **kwargs):
    """Create a minimal Task with only required fields."""
    defaults = {
        'name': name,
        'execution_mode': Task.ExecutionMode.PIPELINE,
        'task_definition': {'nodes': []},
    }
    defaults.update(kwargs)
    return Task.objects.create(**defaults)


def _make_execution(task, user, status='failed', error_message='', days_ago=0):
    """Create a TaskExecution with given status and started_at offset."""
    started = timezone.now() - timedelta(days=days_ago)
    return TaskExecution.objects.create(
        task=task,
        triggered_by=user,
        status=status,
        error_message=error_message,
        started_at=started,
    )



def _make_skill(user, **kwargs):
    """Create a CustomSkill owned by user.

    All CustomSkill fields are accepted as kwargs; 'id' and 'name'
    have defaults but can be overridden.
    """
    defaults = {
        'id': 'skill-1',
        'name': 'Test Skill',
        'description': 'A test skill',
        'category': 'analysis',
        'yaml_content': 'version: "1"\nsteps: []',
        'is_active': True,
    }
    defaults.update(kwargs)
    return CustomSkill.objects.create(created_by=user, **defaults)


