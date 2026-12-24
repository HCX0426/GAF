# gaf_core

跨 app 基础设施：中间件、日志（文件日志 handler、检索、前端上报）、追踪、i18n、全局搜索、
错误码、审计 mixin、性能监控、启动自检、进程内调度器。

## 入口

- HTTP：`urls.py` → `/api/v2/logs/`；`search_urls.py` → `/api/v2/search/`；
  `i18n_urls.py` → `/api/v2/i18n/`；`system_urls.py` → `/api/v2/system/`（`healthz/`、`perf/`）。
- `middleware.py`：`UnifiedResponseMiddleware`（`GAF_UNIFIED_RESPONSE_ENABLED` 开关）、`PerfMiddleware`。
- `apps.py::ready()`：装 DB 查询与 Celery 任务计时信号，再启动进程内调度器
  （单机替代 Celery Beat；测试/管理命令/autoreload 父进程下自动关闭）。

## 职责

- 日志：`handlers.py`（文件 handler）、`task_logger.py`、`frontend_logger.py`、
  `log_files.py`（`SERVICE_ORDER = [redis, backend, agent, frontend, daemon]`）。
- 追踪：`tracing/`（`context.py` 生成/传播 trace_id，`middleware.py`、`channels_middleware.py`）。
- 其他：`responses.py`、`exceptions.py`、`error_codes.py`、`error_messages.py`、
  `mixins/`（`AuditMixin`、`JWTAuthMixin`）、`utils/tokens.py`、`async_utils.py`（有界 group_send）、
  `startup_checks.py`、`debug_path.py`（与 worker 端镜像，需双份同步）、`inproc_scheduler.py`。

## 依赖

依赖：`accounts` 6、`debug` 2、`scheduler` 2、`gaf_ai` 1、`tasks` 1、`protocol` 1、`settings` 1、`workers` 1。
被依赖（次数最高）：`tasks` 27、`protocol` 11、`pipeline` 11、`workers` 9、`monitors` 5、
`accounts` 3、`debug` 3、`notifications` 4、`gaf_ai` 2。

## 接口

- REST 四组见上。周期任务（`beat_schedule` 登记）：`gaf_core.tasks.cleanup_old_archives`(03:30)、
  `gaf_core.tasks.scheduled_backup`(02:30)。管理命令：`run_startup_checks`。

## 数据模型

`LogEntry`（表 `core_log_entry`，**已废弃只读**，docstring 写明新代码不得写入）。迁移 4 个。

## 不管什么

- 业务日志的文案与内容（各 app 自己写）。
- 通知投递与告警升级（`notifications`、`monitors`）。
- Celery Beat 的常驻调度；单机由 `inproc_scheduler.py` 在进程内替代。

## 测试

`backend/gaf_core/tests/`（16 个文件，含 `test_inproc_scheduler.py`）：

    uv run --no-sync pytest backend/gaf_core/tests -q
