"""``test_agent_*.py`` 共用的工厂函数（TD-437 拆分时抽出）。

拆 ``test_agent.py`` 之前这些 helper 住在同一个文件里，跨场景复用不被察觉。
按场景分文件后它们需要一个共同落点。

放 ``tests/`` 下而不是 ``conftest.py``：这些是普通函数不是 fixture，显式 import
比隐式注入更容易看出每个文件真正依赖什么。
"""
from datetime import timedelta
from types import SimpleNamespace

from django.contrib.auth import get_user_model
from django.utils import timezone

from tasks.models import ExecutionStep, Task, TaskExecution

User = get_user_model()


def _make_task(name='Test Task', **kwargs):
    """Create a minimal Task with only required fields."""
    defaults = {
        'name': name,
        'description': 'Test description',
        'execution_mode': Task.ExecutionMode.PIPELINE,
        'task_definition': {'nodes': []},
    }
    defaults.update(kwargs)
    return Task.objects.create(**defaults)


def _make_execution(task, status='failed', **kwargs):
    """Create a minimal TaskExecution."""
    defaults = {
        'task': task,
        'status': status,
        'started_at': timezone.now() - timedelta(minutes=5),
        'completed_at': timezone.now(),
        'duration': timedelta(seconds=300),
        'error_message': 'Template match failed',
        'recovery_attempts': 0,
        'recovery_layer': 0,
    }
    defaults.update(kwargs)
    return TaskExecution.objects.create(**defaults)


def _make_step(execution, index=0, name='screenshot', status='success', **kwargs):
    """Create a minimal ExecutionStep."""
    defaults = {
        'task_result': execution,
        'step_index': index,
        'step_name': name,
        'step_type': 'action',
        'status': status,
        'duration': 2.0,  # float seconds (naming-c: duration is float, not timedelta)
        'started_at': timezone.now() - timedelta(minutes=4),
        'completed_at': timezone.now() - timedelta(minutes=3),
    }
    defaults.update(kwargs)
    return ExecutionStep.objects.create(**defaults)


# ── Helper functions from test_agent_async.py ────────────────────

def _make_user(username='admin', role='admin', password='admin123'):
    user = User.objects.create_user(username=username, password=password)
    user.role = role
    user.save(update_fields=['role'])
    return user


def _make_ai_message(content='', model_name='', total_tokens=0):
    """Create a mock AIMessage whose type name is 'AIMessage'.

    The extraction logic uses ``type(msg).__name__ == 'AIMessage'``, so we
    build a class named 'AIMessage' and instantiate it (the class itself
    would have type 'type', not 'AIMessage').
    """
    cls = type('AIMessage', (object,), {})
    obj = cls()
    obj.content = content
    obj.tool_calls = []
    obj.response_metadata = {
        'model_name': model_name,
        'token_usage': {'total_tokens': total_tokens},
    }
    return obj


# ── Helper functions from test_agent_reasoning.py ────────────────

def _ai_message(content='', tool_calls=None):
    """Mock a LangChain AIMessage.

    Args:
        content: The text content of the message.
        tool_calls: Optional list of {'name': str, 'args': dict, 'id': str}.
    """
    return SimpleNamespace(
        __class__=type('AIMessage', (), {}),
        content=content,
        tool_calls=tool_calls or [],
    )


def _tool_message(content='', tool_call_id=''):
    """Mock a LangChain ToolMessage (the result of a tool call)."""
    return SimpleNamespace(
        __class__=type('ToolMessage', (), {}),
        content=content,
        tool_call_id=tool_call_id,
        tool_calls=[],
    )


def _make_reasoning_ai_message(content='', tool_calls=None):
    """Create a mock AIMessage whose type name is 'AIMessage'.

    The extraction logic uses ``type(msg).__name__ == 'AIMessage'``, so we
    need the mock's class to be named 'AIMessage'.
    """
    cls = type('AIMessage', (object,), {})
    obj = cls()
    obj.content = content
    obj.tool_calls = tool_calls or []
    return obj


def _make_reasoning_tool_message(content='', tool_call_id=''):
    """Create a mock ToolMessage whose type name is 'ToolMessage'."""
    cls = type('ToolMessage', (object,), {})
    obj = cls()
    obj.content = content
    obj.tool_call_id = tool_call_id
    obj.tool_calls = []
    return obj
