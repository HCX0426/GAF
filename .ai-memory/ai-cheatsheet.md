# GAF AI Cheat Sheet

<!-- meta: {version: "1.0", created: "2026-08-06", max_lines: 150} -->

## 环境与命令
- Python: 一律 `.venv\Scripts\python.exe`（版本由 `pyproject.toml` + `uv.lock` 决定）
- Start all services: `scripts/gaf_services.ps1 start` (Redis → Backend → Worker → Beat → Agent → Frontend)
- Agent tests: `.venv\Scripts\python.exe -m pytest worker/tests/ -p no:django -o addopts=""` (2.5min vs 2h, disables pytest-django)
- Backend tests: `.venv\Scripts\python.exe -m pytest backend/` (needs Django, no -p no:django needed)

## Shell (PowerShell)
> 硬约束全文在 `rules/env-hardrules.md` §Shell (N190)，此处不复述。
- `conda run -n gaf` doesn't support multi-line `-c` — write temp .py file

## 跨层约束
- API version from `GAF_API_PREFIX` env var, never hardcode `/api/v2` <!-- meta: {last_used: "2026-08-06", trigger_count: 0, expire_days: 90} -->
- URL route paths from `APP_ROUTES` mapping, never hardcode in `config/urls.py` <!-- meta: {last_used: "2026-08-06", trigger_count: 0, expire_days: 90} -->
- Schema changes MUST run data-flow full-chain scan (7-item checklist) — see N191 <!-- meta: {last_used: "2026-08-06", trigger_count: 0, expire_days: 90} -->
- ROI sub-image coords MUST add back ROI origin offset (common bug) <!-- meta: {last_used: "2026-08-06", trigger_count: 0, expire_days: 90} -->
- Task findings belong to current task — never throw to user as "suggestion" <!-- meta: {last_used: "2026-08-06", trigger_count: 0, expire_days: 90} -->

## 常见坑
- pytest-django forces `django.setup()`: disable with `-p no:django` for agent/scripts tests <!-- meta: {last_used: "2026-08-06", trigger_count: 0, expire_days: 90} -->
- pre-commit hook failure / `git stash` 前先看原因（口径见 `rules/env-hardrules.md`）
- No real `time.sleep` in tests — mock `time.time` or use `freezegun` <!-- meta: {last_used: "2026-08-06", trigger_count: 0, expire_days: 90} -->
- No real large files in tests (>10MB) — write 1-byte placeholder + mock `Path.stat` <!-- meta: {last_used: "2026-08-06", trigger_count: 0, expire_days: 90} -->
- No real network requests in tests — use `responses` / `httpx_mock` <!-- meta: {last_used: "2026-08-06", trigger_count: 0, expire_days: 90} -->

## 提交规范
- spec-68: no "continue?" prompts — AI proceeds to next TD/spec in circular mode <!-- meta: {last_used: "2026-08-06", trigger_count: 0, expire_days: 90} -->
- AskUserQuestion only for: rule-uncovered ambiguity / irreversible auth / scoring-fail / 4 hard scenarios <!-- meta: {last_used: "2026-08-06", trigger_count: 0, expire_days: 90} -->
- Commit size: 1 commit per spec (default); complex tasks can split
- 提交纪律（暂存、`--no-verify`、message 格式）见 `rules/project_rules.md` §3.4，此处不复述

## 诊断脚本
- Hardcoded pattern scan: `python scripts/governance/scan_hardcoded_patterns.py --diff-only` <!-- meta: {last_used: "2026-08-06", trigger_count: 0, expire_days: 90} -->
- Change scope check: `python scripts/governance/check_change_scope.py` <!-- meta: {last_used: "2026-08-06", trigger_count: 0, expire_days: 90} -->
- Reflection evidence gen: `python scripts/governance/gen_reflection_checks.py --task-type <type> --diff-lines <N>` <!-- meta: {last_used: "2026-08-06", trigger_count: 0, expire_days: 90} -->

<!-- Usage: L2 hard-loaded via ai-operating-handbook.md. Updated as needed when new patterns are discovered. -->