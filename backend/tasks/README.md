# tasks

任务本体与执行：任务 CRUD、派发到 Worker、执行状态机、超时监控、定时任务同步、执行分析。
本仓最大的 app（109 文件 / 15020 行 / 60 个迁移），新增代码前先看 `services/` 是否已有位置。

## 入口

`urls.py` → `/api/v2/tasks/`。`tasks.py::dispatch_task` 是派发主入口。
`services/monitor_service.py` 的超时任务由 `config/celery.py` 的 `beat_schedule` 驱动
（`tasks.services.sweep_timeouts`，每 60s；单机下由 `gaf_core.inproc_scheduler` 在 backend 进程内跑）。
`apps.py::ready()` 注册 `TaskExecution` 状态信号（失败触发 ActionChain 恢复）。

## 职责

- `models.py`：`Task`、`TaskDevice`、`TaskExecution`、`CustomTask`、`ScheduledTask`、`TaskVersion`、
  `ExecutionStep`、`ScreenshotFrame`、`MarketplaceItem`、`MarketplaceReview`、`TaskFolder`。
- `worker_selector.py`：按能力 + 负载选 Worker；`concurrency_controller.py`：进程内并发上限；
- `beat.py`：`BeatSchedulerService`，把 DB 里的 `ScheduledTask` 同步成 Beat 条目。
- `status_constants.py`：执行状态取值的唯一权威源，别在别处硬编码字符串。
- `analytics_views.py`：执行分析/日报/趋势；`executions_urls.py` 与 `analytics_urls.py`
  挂 `/api/v2/executions/` 与 `/api/v2/analytics/` 两个前缀（2026-12-26 从空的
  `executions` app 合并过来，视图与路由名不变）。
- `execution_views.py` / `resource_views.py` / `backup_views.py`：把视图按资源再拆开的文件。

## 依赖

依赖：`gaf_core` 27、`workers` 17、`accounts` 14、`resources` 12、`pipeline` 8、`scheduler` 4、
`notifications`、`gaf_ai`、`protocol`、`gamestate`。
被依赖：`scheduler` 11、`gaf_ai` 10、`resources` 7、`protocol` 7、`gamestate` 6、`pipeline` 12、
`monitors` 2、`settings`、`gaf_core`、`debug`、`skills`。

## 接口

- REST `/api/v2/tasks/`：`task-executions/`、`custom-tasks/`、`scheduled-tasks/`、`marketplace/`、
  `folders/`，以及 `bind-devices/`、`bind-accounts/`、`parallel-config/`、`bulk-action/`、`clone/`、
  `<pk>/{execute,cancel,validate}/`、`backup/{create,restore}/`、`versions/`。
- 周期任务（`beat_schedule` 登记，单机由进程内调度器执行）：
  `tasks.tasks.sync_scheduled_tasks`(60s)、`retry_pending_executions`(60s)、
  `flush_expired_tokens`(24h)、`archive_old_executions`(每周)、`tasks.heartbeat.check_agent_heartbeats`(5s)、
  `check_dispatch_acks`(10s)、`check_stuck_chains`(60s)、`tasks.services.sweep_timeouts`(60s)。
- 无名字任务：`dispatch_task`、`execute_scheduled_task`（默认名 `tasks.tasks.<fn>`）。
- 管理命令：`backfill_resource_pack`。

## 数据模型

11 个 model，60 个迁移。表名多为 `tasks_*`，例外：`MarketplaceItem` → `marketplace_item`、
`MarketplaceReview` → `marketplace_review`；`Task`、`TaskExecution`、`CustomTask` 用默认表名。

## 不管什么

- 链式编排与节点顺序（`pipeline`）。
- 定时窗口与无人值守（`scheduler`）。
- 协议帧收发（`protocol`）、跨平台截图与输入（`device_bridge`）。

## 测试

`backend/tasks/tests/`（16 个文件）：

    uv run --no-sync pytest backend/tasks/tests -q
