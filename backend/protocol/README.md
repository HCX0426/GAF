# protocol

Agent 通信协议层：WebSocket 帧收发、帧日志、会话、压缩、配额、跨 app 广播。
业务模型一律不在这里顶层 import，统一走 `services.py` 的函数内导入，避免循环依赖。

## 入口

- HTTP：`urls.py` → `/api/v2/protocol/`（`sessions/`、`messages/`）。
- WS：`routing.py` → `ws/protocol/agents/`（`WorkerConsumer`）、`ws/dashboard/`（`FrontendConsumer`）、
  `ws/logs/`（`LogStreamConsumer`）。`middleware.py::TokenAuthMiddleware` 做握手鉴权。

## 职责

- `consumers.py`：`WorkerConsumer` 是 agent 消息分发的总入口；`FrontendConsumer` 给前端推事件。
  该文件现在是**薄壳**（只做再导出与多继承组合），实现在同目录 `consumers_*.py` 里，见「子模块」。
- `services.py`：隔离跨 app 模型导入（TD-259），consumer/middleware 只调这里的函数。
- `broadcast.py`：`broadcast_to_dashboard(...)`，所有发给 Dashboard 的 group_send 都走它，
  自动带 `trace_id`。
- `message_compressor.py`：MessagePack + zlib，>1KB 才压，Hello 阶段协商。
- `quota.py`：按连接的资源配额；`schemas.py` / `constants.py`：帧结构与会话常量。

## 依赖

依赖：`workers` 14、`gaf_core` 11、`tasks` 7、`monitors` 3、`pipeline`、`gaf_ai`、`scheduler`、
`debug`、`accounts`。
被依赖：`workers` 10、`accounts` 2、`gaf_core`、`monitors`、`notifications`、`scheduler`、`tasks`。

## 子模块

`consumers.py` 曾是本层最重的单文件（2243 行，约 52 个 `WorkerConsumer` 成员）。
现在它只保留 `WorkerConsumer` 的类定义与再导出，实现按**职责边界**拆在同目录的
`consumers_*.py` 里，每个文件是一个 mixin，靠 MRO 组合回 `WorkerConsumer`：

    FrameLogMixin -> CompressionMixin -> LifecycleMixin -> SessionMixin -> TaskMixin
    -> DeviceMixin -> RecoveryMixin -> AlertMixin -> LlmMixin -> GroupEventMixin
    -> DbMixin -> AsyncWebsocketConsumer

**MRO 顺序有语义，不是随手排的**：`CompressionMixin` 必须排在 `LifecycleMixin` 之前才能拦到
`send`；`LifecycleMixin._get_handler` 的分发表引用后面各 mixin 的 handler，靠 `self` 上的 MRO
解析，所以新增一种帧 = 在对应 mixin 加方法 + 在分发表加一行，不必改别的文件。

**顶层命名空间靠 `__getattr__` 转发**：单文件时代，`serialize_frame`、`MessageType`、`logger`
这类被间接 import 的名字天然是 `protocol.consumers` 的属性；拆分后它们在子模块里。薄壳用模块级
`__getattr__` / `__dir__` 按需转发，所以拆分前的可见面一个不少，但**不在 import 期把名字抄进
顶层**——那会重新引入单文件时代导入顺序造成的命名遮蔽。代价：整体替换对象类名字（例如把
`_AGENT_DEVICE_ID_CACHE` patch 成新 dict）不再影响子模块内部引用，就地修改（`.clear()`）才有效。
新增子模块时记得把模块名加进 `consumers.py` 的 `_SUB_MODULES`。

### `consumers_frames.py` - 消息帧日志

- **入口**：`FrameLogMixin._log_frame()`；模块级 `frame_log_enabled()`、`_create_frame_log()`、
  `_normalize_frame_payload()`。
- **职责**：按开关决定是否把帧落 `MessageFrameLog`；归一化 payload（大体积类型跳过 body，
  超长截断成 `{"_truncated": true, "preview": ...}`）。
- **不管什么**：不解析业务字段、不判断帧该发给谁；写库交给调用方的 `database_sync_to_async`。
- **依赖**：`protocol.models.MessageFrameLog`。
- **对外接口**：`PROTOCOL_FRAME_LOG_ENABLED`、`_create_frame_log`、`_normalize_frame_payload`
  从 `protocol.consumers` 再导出。开关按**运行时**读（`frame_log_enabled()` 内 `from protocol import
  consumers` 再取属性），所以 `patch("protocol.consumers.PROTOCOL_FRAME_LOG_ENABLED")` 仍生效；
  不要在 import 时把值抄进局部变量。
- **测试**：`backend/protocol/tests/test_message_frame_log.py`。

### `consumers_compression.py` - 压缩协商与发送侧压缩

- **入口**：`CompressionMixin._handle_hello()`（Hello 阶段协商 MessagePack + zlib）、
  `CompressionMixin.send()`（发送侧压缩，失败回退 text_data）。
- **职责**：连接级压缩能力协商，以及 `send` 的覆写。
- **不管什么**：不管消息内容；阈值与算法在 `message_compressor.py`。
- **依赖**：`protocol.message_compressor`。
- **对外接口**：`_handle_hello` 由分发表按 `MessageType.HELLO` 调；`send` 是 Channels 覆写点，
  位置由 MRO 决定。
- **测试**：`backend/protocol/tests/test_protocol.py`。

### `consumers_lifecycle.py` - 连接生命周期与帧分发

- **入口**：`LifecycleMixin.connect()` / `disconnect()` / `receive()`，分发表 `_get_handler()`，
  兜底 `_handle_unknown()`；`__init__` 初始化连接级状态。
- **职责**：连接建立、断连清理、解帧校验、按 `MessageType` 查表分发，以及 handler 抛异常时
  回一帧 `build_error_frame`。
- **不管什么**：不含任何具体业务 handler；表里每个 handler 都由别的 mixin 提供。
- **依赖**：`protocol.constants`、`protocol.serializers`、`protocol.services`、
  `protocol.consumers_frames.frame_log_enabled`。
- **对外接口**：`WorkerConsumer` 的三个 Channels 钩子；新增帧类型 = 在 `_get_handler` 的表加一行。
- **测试**：`backend/protocol/tests/test_consumer_lifecycle.py`、`test_auth_middleware.py`。

### `consumers_session.py` - 注册、心跳与在线状态

- **入口**：`_handle_agent_register()`、`_handle_agent_heartbeat()`、`_handle_agent_status()`、
  巡检 `_heartbeat_checker()`；模块级 `HEARTBEAT_WARNING_SECONDS=15`、
  `HEARTBEAT_OFFLINE_SECONDS=30`、`HEARTBEAT_CHECK_INTERVAL=10`。
- **职责**：Worker 注册/心跳/状态帧落库，以及心跳超时的告警与下线判定。
- **不管什么**：不判定任务归属、不碰任务状态机（`tasks` 与 `consumers_tasks`）。
- **依赖**：`protocol.constants`、`protocol.services`。
- **对外接口**：三个 `_handle_*` 进分发表；三个 `HEARTBEAT_*` 常量从 `protocol.consumers` 再导出。
- **测试**：`backend/protocol/tests/test_consumer_lifecycle.py`、`test_register_device_status.py`。

### `consumers_tasks.py` - 任务执行帧与结果回写

- **入口**：`_handle_task_dispatch()`、`_handle_task_progress()`、`_handle_task_cancel()`、
  `_handle_task_result()`、`_handle_event_ack()`；内部步骤 `_db_update_execution_result()`、
  `_persist_execution_step()`、`_publish_task_failure_event()`、`_release_resources_for_execution()`、
  `_record_dispatch_ack()`。
- **职责**：任务派发/进度/取消/结果的协议侧处理，执行结果与步骤落库，失败事件广播，配额槽释放。
- **不管什么**：任务状态机与超时策略在 `tasks` app；本文件只做「收到帧 -> 落库 -> 广播」。
- **依赖**：`protocol.broadcast`、`protocol.quota`、`protocol.serializers`、`protocol.services`。
- **对外接口**：五个 `_handle_*` 进分发表；其余是内部步骤，测试可直接调用。
- **测试**：`backend/protocol/tests/test_task_protocol.py`、`test_task_result_db_side_effects.py`、
  `test_step_execution.py`、`backend/tasks/tests/test_dispatch_ack.py`。

### `consumers_devices.py` - 设备上行帧与标识映射

- **入口**：`_handle_screenshot_frame()`、`_handle_screenshot_control()`、`_handle_device_action()`、
  `_handle_device_sync()`；模块级 `_AGENT_DEVICE_ID_CACHE` 与 `clear_agent_device_id_cache()`。
- **职责**：设备同步与截图流控制，以及 agent 侧 `device_id` 与 DB `Device.id` 的映射（带进程内缓存）。
- **不管什么**：不直接操作设备、不抓屏（`workers` / `device_bridge`）；查库实现在 `services.py`。
- **依赖**：`protocol.services`、`protocol.broadcast`、`protocol.constants`。
- **对外接口**：`_AGENT_DEVICE_ID_CACHE`、`clear_agent_device_id_cache` 从 `protocol.consumers`
  再导出且是**同一对象**（不是副本）；映射走 `_map_agent_device_id()` / `_map_db_device_ids_to_agent()`。
- **测试**：`backend/protocol/tests/test_screenshot_stream_control.py`、`test_register_device_status.py`、
  `backend/workers/tests/test_device_identity.py`。

### `consumers_recovery.py` - 指令回执与自愈分级

- **入口**：`_handle_device_action_result()`、`_handle_command_result()`、
  `_recovery_level_for_command()`（staticmethod）、`_db_upsert_recovery_log()`。
- **职责**：设备动作回执与指令回执的处理，按命令类型判自愈分级、落恢复日志、广播给 Dashboard。
- **不管什么**：不决定任务成败，只上报与记录；分级表是本文件的，改阈值只改这里。
- **依赖**：`protocol.broadcast`、`protocol.constants`。
- **对外接口**：`_recovery_level_for_command` 保持 `staticmethod`（可直接在类上调用，不绑实例）。
- **测试**：`backend/protocol/tests/test_p048_device_command_result.py`。

### `consumers_alerts.py` - 事件告警落库

- **入口**：`_handle_event_alert()`、`_db_persist_agent_alert()`。
- **职责**：agent 上报的 `event.alert` 帧落库（message 截断 512 字符）。
- **不管什么**：不做通知分发、不发邮件（`notifications` app 负责）。
- **依赖**：`protocol.services`。
- **测试**：`backend/notifications/tests/test_consumers.py`。

### `consumers_llm.py` - LLM RPC 转发

- **入口**：`_handle_llm_call()`、`_send_llm_result()`。
- **职责**：把 agent 发来的 `llm.call` 帧转成后端 LLM 调用，再把结果作为帧回发。
- **不管什么**：不实现 provider 适配与工具循环（`gaf_ai`）。
- **依赖**：`protocol.serializers`、`protocol.constants`。
- **测试**：`backend/gaf_ai/tests/test_ws_rpc.py`、`test_skill_tool_adapter.py`。

### `consumers_group_events.py` - 后端到 Worker 的下行事件

- **入口**：`task_assign()`、`task_cancel()`、`screenshot_stream_control()`、`pipeline_execute()`、
  `device_command()`、`monitor_rule_update()`。
- **职责**：Channels group_send 的接收端（方法名即事件类型），把后端指令序列化成帧下发。
- **不管什么**：不发起 group_send（发起方在 `broadcast.py` 与各业务 app）；不处理上行帧。
- **依赖**：`protocol.serializers`、`protocol.constants`。
- **测试**：`backend/protocol/tests/test_screenshot_stream_control.py`。

### `consumers_db.py` - consumer 的数据库适配

- **入口**：`_db_claim_active_channel()`、`_db_am_i_active_owner()`、`_db_update_heartbeat()`、
  `_db_update_agent_session_resource()`、`_db_get_agent_session()`、`_db_create_or_update_agent()`、
  `_db_register_device()`、`_db_set_agent_offline()`。
- **职责**：把同步 ORM 操作包成 `database_sync_to_async`，供各 mixin 的 async handler 调用。
- **不管什么**：不含业务判据；模型 import 一律走 `services.py` 的函数内导入（TD-259）。
- **依赖**：`protocol.models.WorkerSession`、`protocol.services`。
- **测试**：`backend/protocol/tests/test_consumer_lifecycle.py`、`test_register_device_status.py`。

### `consumers_dashboard.py` - 前端 Dashboard 消费者

- **入口**：`FrontendConsumer`（`routing.py` 挂 `ws/dashboard/`）。
- **职责**：浏览器侧 WebSocket，鉴权后加入 `DASHBOARD_GROUP`，把 group 事件推给前端；含 ping/pong 保活。
- **不管什么**：不接收 Worker 上行帧；不产生业务事件。
- **依赖**：`protocol.constants`、`gaf_core` 的 `JWTAuthMixin`。
- **测试**：`backend/protocol/tests/test_auth_middleware.py`。

### `consumers_logs.py` - 日志中心实时日志流

- **入口**：`LogStreamConsumer`（`routing.py` 挂 `ws/logs/`）。
- **职责**：加入 `LOGS_GROUP`，把日志 handler 广播的条目回显给浏览器订阅者。
- **不管什么**：不写日志、不过滤级别；写入与广播在日志 handler 侧。
- **依赖**：`protocol.constants`（`LOGS_GROUP`、`FrontendEventType`）、`gaf_core` 的 `JWTAuthMixin`。
- **测试**：`backend/protocol/tests/test_auth_middleware.py`。

### 拆分后的验证口径

公开 API 不变是硬约束（所有 `from protocol.consumers import X` 的调用点一行未改），
所以验证不是「看代码像不像」，而是跑命令：

    # 1. protocol 自身全部测试
    uv run --no-sync pytest backend/protocol/tests -o addopts="" -q
    # 2. 跨 app 集成测试（全集用 rg -l "protocol.consumers" backend --glob "*test*" 找）
    uv run --no-sync pytest backend/notifications/tests/test_consumers.py ^
        backend/workers/tests/test_device_identity.py backend/gaf_core/tests/test_tracing.py ^
        backend/gaf_ai/tests/test_ws_rpc.py backend/gaf_ai/tests/test_skill_tool_adapter.py ^
        backend/tasks/tests/test_dispatch_ack.py backend/tests/test_trace_id_format.py ^
        backend/tests/test_trace_id_e2e.py -o addopts="" -q
    # 3. 静态检查（本仓 format 未进门禁，见 docs/architecture/cross-cutting/pre-commit-stages.md）
    uv run --no-sync ruff check backend/protocol
    uv run --no-sync ruff format --check backend/protocol/consumers.py backend/protocol/consumers_*.py

新加子模块时：在本文件补一段（入口 / 职责含「不管什么」 / 依赖 / 对外接口 / 测试），
在 `consumers.py` 加 import 与 MRO 位置，并在分发表登记 handler。不要建全局总索引。

## 接口

- REST `/api/v2/protocol/`：`sessions/`、`messages/`。
- WS 三入口见上。无 Celery 任务、无管理命令。

## 数据模型

`WorkerSession`(protocol_workersession)、`MessageFrameLog`(protocol_messageframelog)。迁移 4 个。

## 不管什么

- 任务状态机与超时（`tasks`）。
- 设备控制与截图（`workers`、`device_bridge`）。
- 业务消息的内容语义；本层只管帧格式、会话与配额。

## 测试

`backend/protocol/tests/`（11 个文件）：

    uv run --no-sync pytest backend/protocol/tests -q
