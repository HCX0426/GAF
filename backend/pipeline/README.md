# pipeline

Pipeline 图与任务链：可视化流程（节点 + 边）、录制转 Pipeline、链式执行（节点逐个派发、
完成后续推下一个）。

## 入口

`urls.py` → `/api/v2/pipeline/`。链执行器在 `tasks.py`（`dispatch_chain_node`、
`advance_chain_execution`）；图校验在 `validators.py`，JSON Schema 在 `schema.py`。

## 职责

- 模型：`Pipeline`（表 `pipeline`）、`PipelineSnapshot`、`TaskChain`(tasks_taskchain)、
  `Recording`(recording)、`TaskChainNode`(tasks_taskchainnode)、
  `TaskChainExecution`(pipeline_task_chain_execution)。
- `services.py`：链派发复用的公共函数（给 `scheduler`、`tasks` 用）。
- `recording_converter.py`：把录制数据转成 Pipeline，与 worker 端实现镜像，改动要双份同步。
- `estimator.py`：按节点估算耗时；`validators.py`：图合法性 + 环检测。
- 管理命令：`run_pipeline`、`import_routine`。

## 依赖

依赖：`tasks` 12、`gaf_core` 11、`workers` 9、`accounts` 3、`gamestate` 2。
被依赖：`tasks` 8、`gamestate` 8、`scheduler` 7、`gaf_ai`、`protocol`。

## 接口

- REST `/api/v2/pipeline/`：`pipelines/`（含 `validate/`、`estimate-time/`）、`task-chains/`、
  `task-chain-executions/`、`recordings/`、`chain-nodes/`（含 `check-circular/`、`<pk>/`）。
- 异步任务：`pipeline.tasks.dispatch_chain_node`、`pipeline.tasks.advance_chain_execution`
  （均未进 `beat_schedule`，按事件触发）。

## 数据模型

6 个 model，迁移 10 个。注意表名跨 app：`TaskChain`/`TaskChainNode` 仍是 `tasks_*` 前缀，
`TaskChainExecution` 是 `pipeline_*`。

## 不管什么

- 单任务派发与执行状态机（`tasks.dispatch_task`）。
- 定时窗口与无人值守会话（`scheduler`）。
- 节点内部的行为实现；节点只声明调用什么技能。

## 测试

`backend/pipeline/tests/`（8 个文件）：

    uv run --no-sync pytest backend/pipeline/tests -q
