# gaf_ai

AI 能力总集：LLM 路由与调用、RAG 检索、LangGraph ReAct Agent、问答（QA）、异常扫描、
模型评估、Pipeline 生成/优化、用量计费。

## 入口

- HTTP：`urls.py` → `/api/v2/ai/`；`qa_urls.py` 只在 `/api/v2/qa/` 挂一次（由
  `config/urls.py` 挂载）。`urls.py` 不再嵌套 `qa/`——那个前缀零消费方，已删。
- `apps.py::ready()`：起 daemon 线程预热 RAG 的 embedding 模型（`GAF_DISABLE_RAG_WARMUP=1` 关闭，
  pytest 默认关闭）。
- 任务：`tasks.py`、`tasks_rag.py`。

## 职责

- 模型层：`llm_router.py`、`base_client.py`、`llm_service.py`、`pricing.py`、`token_tracker.py`。
- RAG：`rag.py`（`get_rag_retriever()` 带锁单例）、`tasks_rag.py::auto_index_rag`。
- Agent：`agent/` 下 `graph.py`、`langgraph_graph.py`、`tools.py`、`tool_registry.py`、
  `skill_tool_adapter.py`、`llm_adapter.py`、`views.py`、`mcp/`（MCP server 与 client）。
- QA：`qa_views.py`、`qa_llm_client.py`、`qa_cost_control.py`、`qa_context_builder.py`、`qa_serializers.py`。
- 其他：`pipeline_guard.py`、`evaluation.py`、`context_collector.py`、`feature_flags.py`。

## 依赖

依赖：`tasks` 10、`accounts` 5、`settings` 4、`skills` 3、`gaf_core` 2、`pipeline`。
被依赖：`gaf_core`、`protocol`、`debug`、`skills` 3、`settings`。

## 接口

- REST `/api/v2/ai/`：`custom-skills/`、`model-evaluations/`、`generate-pipeline/`、
  `generate-pipeline-stream/`、`optimize-pipeline/`、`usage-stats/`、`agent-evaluation/`、`chat/`、
  `anomaly-detection/`、`agent/analyze/`、`agent/sessions/<id>/`、`qa/`。
- 周期任务（`beat_schedule` 登记）：`gaf_ai.tasks_rag.auto_index_rag`(300s)、
  `gaf_ai.tasks.daily_anomaly_scan`(02:00)、
  `gaf_ai.tasks.cleanup_stale_sessions`(03:00)、`gaf_ai.tasks.run_agent_analysis_task`（无名字，按需）。
- 管理命令：`index_rag`。

## 数据模型

`CustomSkill`(ai_custom_skill)、`ModelEvaluation`、`ModelEvaluationResult`、`QASession`、
`QAMessage`、`LLMUsageLog`。迁移 11 个（`ai_*` 前缀保留，只改了 app_label）。

## 不管什么

- Pipeline 图执行（`pipeline`）。
- 技能 YAML 定义与匹配（`skills`，与 `CustomSkill` 是两套）。
- 站内通知投递（`notifications`）。

## 测试

`backend/gaf_ai/tests/`（20 个文件 + `conftest.py`）：

    uv run --no-sync pytest backend/gaf_ai/tests -q
