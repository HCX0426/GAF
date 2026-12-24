# executions

空壳 app：只有 URL 路由和 `apps.py`，**无 models、无 migrations、不在 `INSTALLED_APPS`**。
视图全部来自 `tasks/analytics_views.py`，本 app 只是保留历史 URL 前缀。

## 入口

`urls.py` → `/api/v2/executions/`；`analytics_urls.py` → `/api/v2/analytics/`。
两个文件都只 `from tasks.analytics_views import ...`，没有自己的代码。

## 职责

- 仅做路由兼容：`<pk>/steps/`、`<pk>/intervene/`、`<pk>/analysis/`、`daily-report/`、
  `unattended-logs/`、`trend/`（executions 侧）；`trend/`、`step-heatmap/`、`agent-performance/`、
  `weekly-report/`、`task-stats/`（analytics 侧）。
- 不含任何业务逻辑，改逻辑请去 `tasks/analytics_views.py`。
- 合并建议（未执行）：把两条路由搬进 `tasks/urls.py` 后整体删除本目录。

## 依赖

`executions/urls.py` 依赖 `tasks.analytics_views`。反向无依赖。

## 接口

见上两条前缀。无 WS、无 Celery、无管理命令。

## 数据模型

无。

## 不管什么

- 任何业务逻辑——视图全在 `tasks/analytics_views.py`，改行为去那里。
- 数据模型与迁移；本 app 无 models，不要为它新建。
- 新增 URL 前缀；只保留历史兼容的两条。

## 测试

`backend/executions/tests/`（1 个文件，测的是 `/api/v2/executions/` 与 analytics 路由）：

    uv run --no-sync pytest backend/executions/tests -q
