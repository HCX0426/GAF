# backend — 模块索引

本目录是 Django 后端，`pythonpath = ["backend"]`，所以 app 名就是包名（`import tasks.models`）。
**接手任何一个 app 之前，先读它目录下的 `README.md`**：每份都按同一模板写（入口 / 职责 / 依赖 /
接口 / 数据模型 / 不管什么 / 测试），一份文件足够判断该改哪里。本文件只做索引，不复述细节。

「不管什么」是范围护栏：写清不归本模块的两三条，避免同一份职责被两个模块各写一遍。

**分派口径**：改一个模块只需读它自己的 `README.md` 与本文件对应的那一行，不必通读 `backend/`。
子代理的边界就是该模块目录；改动越出目录时，先在提交说明里写清跨了哪两个模块、为什么不能各自改。

统一测试命令（下表「测试」列给的是 `backend/<app>/tests/` 下的 `test_*.py` 个数）：

    uv run --no-sync pytest backend/<app>/tests -q

## 模块一览

| app | 一句话职责 | 入口 | 测试 |
|---|---|---|---|
| `accounts` | 用户、游戏账号、登录/JWT、API Key、审计日志 | `urls.py` → `/api/v2/accounts/` | 5 |
| `workers` | Worker 与 Device 登记、心跳、令牌、设备远程操作 | `urls.py` → `/api/v2/` 根挂载（`agents/`、`devices/`） | 6 |
| `device_bridge` | 跨平台设备抽象（发现/截图/输入/验证），非 Django app | `platforms/registry.py` | 6 |
| `tasks` | 任务 CRUD、派发、执行状态机、超时、定时任务同步、执行分析 | `tasks.py::dispatch_task` | 16 |
| `pipeline` | Pipeline 图与任务链（节点逐个派发） | `urls.py` → `/api/v2/pipeline/` | 8 |
| `scheduler` | 时间窗口、账号轮换、5 层恢复、无人值守会话 | `urls.py` → `/api/v2/scheduler/` | 6 |
| `gamestate` | 游戏档案 `GameProfile`、状态规则与快照 | `urls.py` → `/api/v2/gamestate/` | 3 |
| `resources` | 资源包与模板图（模板图以 `resources/` 为事实源） | `urls.py` → `/api/v2/resources/` | 1 |
| `skills` | 技能 YAML 定义、加载校验、场景匹配、执行 | `urls.py` → `/api/v2/skills/` | 2 |
| `plugins` | 插件上传/安装/启停/重载、沙箱 hook | `urls.py` → `/api/v2/plugins/` | 3 |
| `protocol` | Agent 通信协议层：WS 帧、会话、压缩、配额 | `routing.py` → `ws/protocol/agents/` | 11 |
| `notifications` | 站内通知、Webhook、告警规则、用户偏好 | `consumers.py::broadcast_notification` | 3 |
| `monitors` | SLA、监控规则、告警事件、系统状态、设备健康 | `urls.py` → `/api/v2/monitors/` | 4 |
| `debug` | 日志打包 tar.gz、LLM 分析、崩溃报告、备份记录 | `urls.py` → `/api/v2/debug/` | 3 |
| `settings` | 无人值守策略、LLM 配置（Key 加密）、功能开关 | `urls.py` → `/api/v2/settings/` | 4 |
| `gaf_ai` | LLM 路由、RAG、ReAct Agent、QA、异常扫描、用量计费 | `urls.py` → `/api/v2/ai/` | 20 |
| `gaf_core` | 跨 app 基础设施：中间件、日志、追踪、i18n、搜索、进程内调度器 | `apps.py::ready()` | 15 |
| `executions` | 空壳：只有两条 URL 前缀，视图在 `tasks/analytics_views.py` | `urls.py` → `/api/v2/executions/` | 1 |
| `backend/tests` | 跨 app 的集成测试（认证流、trace_id、平台层、资源包） | — | 7 |

`INSTALLED_APPS` 里共 16 个自研 app（`accounts` 到 `gaf_core`），定义在
`backend/config/settings/base.py`。`executions` 已被注释掉但 URL 仍挂载；`device_bridge` 是纯包，
不需要登记。

## 非 app 目录

| 目录 | 作用 |
|---|---|
| `config/` | Django 配置包：`settings/{base,test}.py`、`urls.py`、`asgi.py`、`celery.py`（有 README） |
| `certs/` | 自签证书与 `generate_dev_cert.ps1`（有 README） |
| `plugins_data/` | 插件运行时解压目录，仓库里只有 `.gitkeep`，由 `plugins/views.py` 写入 |
| `data/`、`locale/`、`media/` | 本地数据、翻译、上传文件；纯数据目录，无 README |
| `requirements/` | `base.txt` / `dev.txt`，改动后 `scripts/hooks/check_deps_sync.py` 会核对 |
| `tests/` | 跨 app 集成测试（认证流、trace_id、平台层、资源包），不在任何 app 目录内 |

## 新增 app 检查清单

1. 建目录 `backend/<app>/`，至少 `__init__.py`、`apps.py`、`models.py`、`urls.py`、`views.py`。
2. `apps.py` 写 `name = "<app>"` 和一句 `verbose_name`；`ready()` 只在确实要挂信号时才有。
3. 写 `backend/<app>/README.md`，照本目录其他 app 的七节模板（**「不管什么」不能空**）；依赖用 `rg -n "from <app>|import <app>"`
   实测，不凭印象。
4. 登记到 `backend/config/settings/base.py` 的 `INSTALLED_APPS`（按业务顺序插，不追加到末尾）。
5. 在 `backend/config/urls.py` 挂前缀；需要 WS 就在 `asgi.py` 的 routing 里加。
6. 有周期任务就加进 `backend/config/celery.py` 的 `beat_schedule`（单机由进程内调度器读同一张表）。
7. 补上本文件「模块一览」的一行。
8. 跑 `uv run --no-sync pytest backend/<app>/tests -q`，再跑一次 `python scripts/hooks/check_doc_path_drift.py`。

## 已知冗余与重叠（只登记，暂不动）

| 现象 | 证据 | 建议 |
|---|---|---|
| `executions` 空壳 | 无 `models.py`/`migrations/`，`urls.py` 只有 2 个 import | 两条路由搬进 `tasks/urls.py` 后删目录 |
| `tasks` 过大 | 109 文件 / 15020 行 / 60 迁移，占 backend 非迁移 Python 的约 15% | 分析类与备份类视图可拆成独立 app |
| `debug/` 混放运行时产物 | `backend/debug/` 下 16 个日期目录（`20260816`…`20261224`） | 产物移到 `build/` 或 `data/` |
| `settings` 与 `config/settings` 同名 | 前者是 app（用户可配的设置项），后者是 Django 配置包 | 命名已定型，靠 README 区分 |
| `gamestate` 依赖 `pipeline` 10 处 | `rg -c "from pipeline\|import pipeline" backend/gamestate` | 状态推进逻辑可回收到 `pipeline` |
| `resource_lock.py` 未接线 | 文件 docstring 自认尚未接入 `dispatch_task` | 接线或删除 |
| `monitor_service` 只挂 1 个周期任务 | 5 个任务函数只有 `sweep_timeouts` 在 `beat_schedule` | 确认其余是否该删 |
