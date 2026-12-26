"""``test_scheduler_*.py`` 共用的调用辅助（TD-437 拆分时抽出）。

拆 ``test_scheduler.py`` 之前这些 helper 住在同一个文件里，跨场景复用不被察觉：
会话 API 那组 ``_start`` / ``_stop`` / ``_pause`` / ``_resume`` 定义在控制 API 段，
却被 P-011 多会话段直接调用。按场景分文件后它们必须有个共同落点。

放 ``tests/`` 下而不是 ``conftest.py``：这些是普通函数不是 fixture，显式 import
比隐式注入更容易看出每个文件真正依赖什么。
"""
from __future__ import annotations

from django.urls import reverse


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
