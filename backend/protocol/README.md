# protocol

Agent 通信协议层：WebSocket 帧收发、帧日志、会话、压缩、配额、跨 app 广播。
业务模型一律不在这里顶层 import，统一走 `services.py` 的函数内导入，避免循环依赖。

## 入口

- HTTP：`urls.py` → `/api/v2/protocol/`（`sessions/`、`messages/`）。
- WS：`routing.py` → `ws/protocol/agents/`（`WorkerConsumer`）、`ws/dashboard/`（`FrontendConsumer`）、
  `ws/logs/`（`LogStreamConsumer`）。`middleware.py::TokenAuthMiddleware` 做握手鉴权。

## 职责

- `consumers.py`：`WorkerConsumer` 是 agent 消息分发的总入口；`FrontendConsumer` 给前端推事件。
- `services.py`：隔离跨 app 模型导入（TD-259），consumer/middleware 只调这里的函数。
- `broadcast.py`：`broadcast_to_dashboard(...)`，所有发给 Dashboard 的 group_send 都走它，
  自动带 `trace_id`。
- `message_compressor.py`：MessagePack + zlib，>1KB 才压，Hello 阶段协商。
- `quota.py`：按连接的资源配额；`schemas.py` / `constants.py`：帧结构与会话常量。

## 依赖

依赖：`workers` 14、`gaf_core` 11、`tasks` 7、`monitors` 3、`pipeline`、`gaf_ai`、`scheduler`、
`debug`、`accounts`。
被依赖：`workers` 10、`accounts` 2、`gaf_core`、`monitors`、`notifications`、`scheduler`、`tasks`。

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
