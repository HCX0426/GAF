"""执行分析路由（`/api/v2/executions/`）。

这个前缀原先挂在空的 `executions` app 下 —— 那个目录只有两个 URL 文件，
视图全在 `tasks/analytics_views.py`，自己没有一行业务代码。2026-12-26 合并到
`tasks`：URL 前缀、路径名与路由名（`app_name = 'executions'`）全部不变，
前端与外部调用方感知不到这次搬家。
"""

from django.urls import path

from tasks.analytics_views import (
    daily_report_view,
    execution_analysis_view,
    execution_intervene_view,
    execution_steps_view,
    trend_view,
    unattended_logs_view,
)

#: 保留原命名空间：include("tasks.executions_urls") 挂出来的路由名仍是
#: `executions:<name>`，与合并前完全一致。
app_name = 'executions'

#: `/api/v2/executions/` 下的执行分析端点。
urlpatterns = [
    path('<int:pk>/steps/', execution_steps_view, name='execution-steps'),
    path('<int:pk>/intervene/', execution_intervene_view, name='execution-intervene'),
    path('<int:pk>/analysis/', execution_analysis_view, name='execution-analysis'),
    path('daily-report/', daily_report_view, name='daily-report'),
    path('unattended-logs/', unattended_logs_view, name='unattended-logs'),
    path('trend/', trend_view, name='trend'),
]
