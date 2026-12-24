# scheduler

调度与无人值守：时间窗口、账号轮换、预检、5 层恢复、无人值守会话（启动/暂停/恢复/停止）、
应用卡死检测。

## 入口

`urls.py` → `/api/v2/scheduler/`。核心逻辑在 `engine.py`（窗口/轮换/计划生成/自动停止）与
`services/scheduler_service.py`。`unattended_views.py` 是无人值守那组端点。
`apps.py::ready()` 注册 `TaskChainExecution` post_save 信号（终态钩子）。

## 职责

- 模型：`GameAccountRotation`、`PreflightCheck`、`RecoveryLog`、`TimeWindow`、`WarmupConfig`、
  `AutoStopCondition`、`UnattendedSession`。
- `recovery_engine.py`：5 层恢复（步骤 → 任务 → 应用 → 设备 → 系统）。
- `tasks.py`：`tick_unattended_session`（60s 驱动无人值守循环）、`detect_app_freeze`（60s）、
  `on_chain_execution_completed`（由信号调用，不在 Beat 表）。

## 依赖

依赖：`tasks` 11、`workers` 11、`pipeline` 7、`accounts` 4、`gaf_core` 2、`settings` 2、
`protocol`、`resources`、`gamestate`。
被依赖：`accounts` 3、`tasks` 4、`monitors`、`gaf_core` 2、`protocol`。

## 接口

- REST `/api/v2/scheduler/`：`time-windows/`、`recovery-logs/`、`warmup-config/`、
  `auto-stop-conditions/`、`execution-plan/`、`executions/`、`today/`，
  `unattended/{start,stop,pause,resume,preflight,status,queue,progress,sessions}/`。
- 周期任务（`beat_schedule` 登记）：`scheduler.tasks.detect_app_freeze`(60s)、
  `scheduler.tasks.tick_unattended_session`(60s)。

## 数据模型

7 个 model，表名统一 `scheduler_*`（`scheduler_unattended_session` 带旋转索引）。迁移 13 个。

## 不管什么

- 单次任务怎么派发（`tasks`）。
- 链怎么跑（`pipeline`）。
- 设备在不在线（`workers`），本 app 只按结果调度。

## 测试

`backend/scheduler/tests/`（6 个文件）：

    uv run --no-sync pytest backend/scheduler/tests -q
