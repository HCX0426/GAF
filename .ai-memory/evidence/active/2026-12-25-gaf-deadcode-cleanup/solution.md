## Solution（解决步骤）

1. 逐条取证：`rg -n "APP_ROUTES\[" backend` 与 `rg -n "'metrics'|\"metrics\"" backend frontend/src`，
   确认 `metrics` 键除定义处外零引用（前端命中项全是 SLA 指标 / WS 事件名同名词）。
2. 删 `backend/config/app_info.py` 的 `metrics` 键，同步删 `backend/README.md` 对应登记行。
3. 读 `backend/executions/` 全部文件，再搜 `rg -n "executions/|analytics/" frontend/src/api`：
   命中 `frontend/src/api/executions.ts`、`frontend/src/api/ops.ts`、`frontend/src/api/tasks.ts`、
   `frontend/src/api/ai.ts`、`frontend/src/api/settings.ts`，判定有真实消费方，不删，只报告。
4. 搜 `rg -n "/ai/qa|/qa/" frontend/src backend`：前端与后端测试全部只用 `/api/v2/qa/`，
   `/api/v2/ai/qa/` 零引用；删 `backend/gaf_ai/urls.py` 末尾的嵌套挂载与随之失效的 `include` 导入。
5. 同步 `backend/gaf_ai/README.md` 与 `backend/README.md` 的过期说明，三处改动分三笔独立提交。
