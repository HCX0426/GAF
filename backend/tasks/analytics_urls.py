"""分析报表路由（`/api/v2/analytics/`）。

原挂在空的 `executions` app 下（那个目录只有 URL 文件，视图全在
`tasks/analytics_views.py`）。2026-12-26 合并进 `tasks`：URL 前缀与路由名
保持不变 —— 这个模块原本**没有** `app_name`，所以路由名是全局的
`analytics-trend` 等，不能改成带命名空间的形式，否则 reverse() 会断。
"""

from django.urls import path

from tasks.analytics_views import (
    agent_performance_view,
    step_heatmap_view,
    task_stats_view,
    trend_view,
    weekly_report_view,
)

urlpatterns = [
    path('trend/', trend_view, name='analytics-trend'),
    path('step-heatmap/', step_heatmap_view, name='analytics-step-heatmap'),
    path('agent-performance/', agent_performance_view, name='analytics-agent-performance'),
    path('weekly-report/', weekly_report_view, name='analytics-weekly-report'),
    path('task-stats/', task_stats_view, name='analytics-task-stats'),
]
