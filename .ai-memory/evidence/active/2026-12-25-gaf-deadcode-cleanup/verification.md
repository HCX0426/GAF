## Verification（验证）

$ cd D:\code\GAF\backend ; ..\.venv\Scripts\python.exe manage.py check
$ cd D:\code\GAF ; uv run --no-sync pytest scripts/tests/ -q
$ cd D:\code\GAF ; uv run --no-sync pytest backend -q
$ cd D:\code\GAF ; .venv/Scripts/python.exe scripts/hooks/check_3step_evidence.py --strict

预期：

- `manage.py check` 输出 `System check identified no issues`，rc=0。
- `scripts/tests` 630 passed, 2 skipped。
- `backend` 全量 2304 passed, 2 skipped, 0 failed（既有的 3 条 AMQP 5672 失败本轮未触发）。
- 删 `gaf_ai` 重复挂载后实测 URL 解析：`/api/v2/qa/ask/`、`/api/v2/qa/qa-sessions/`、
  `/api/v2/qa/messages/by_session/` 仍可解析，`/api/v2/ai/qa/ask/` 与 `/api/v2/ai/qa/qa-sessions/`
  已 404，`/api/v2/metrics/sla/` 在删 `metrics` 键后仍 404（无回归）。
- `executions` 未删：`/api/v2/executions/daily-report/` 与 `/api/v2/analytics/trend/` 仍可解析。
