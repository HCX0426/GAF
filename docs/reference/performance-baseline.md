# GAF 性能基线 (已冻结的历史数据)

> **状态**: 2026-12-25 起不再自动 append; governance-batch / pytest 两段堆积表已删除
> **保留原因**: N171/N173 基线被 pre-commit-stages.md 与教训条目引用
> **创建**: 2026-07-26, spec-2026-07-26-ai-governance-execution-rate-fix Wave 3

## N171 基线 (脚本性能)

| 脚本类型 | 基线 | 实测范围 (近 7 天) | 是否达标 |
|---------|------|-------------------|:---:|
| 单 pre-commit hook | < 0.5s | 0.00-0.33s (单 check) | ✅ |
| governance-batch (15 check, commit 热路径: CHECKS 23 项减去 `--skip` 的 8 项) | < 5s | 2.73-6.67s (cache miss 6.67s / cache hit 2.73s, TD-347 修复后) | ✅ (cache hit) / ❌ (cache miss) |
| sync_ai_memory | < 1s | 0.03-0.20s (cache hit 0.03s / miss 0.20s) | ✅ |
| sync_docs_index | < 3s | 0.02-2.84s (cache hit 0.02s / miss 2.84s, TD-347 修复后 cache 不再被 performance-baseline.md 触发失效) | ✅ |
| check_path_consistency | < 1s | 0.73-1.00s | ✅ (临界, TD-348 待优化) |
| check_doc_path_drift | < 2s | 1.31-1.97s | ✅ (临界, TD-348 待优化) |

## N173 基线 (spec/plan 用时)

| spec 规模 | 基线 | 实测 (本 spec) | 是否达标 |
|----------|------|---------------|:---:|
| 小修改 | < 5min | N/A | N/A |
| 中修改 | < 15min | N/A | N/A |
| 大修改 | < 60min | 67min (Wave 1) | ❌ (超 7min, 根因 #2 + #3) |
| 沉淀 | < 5min | N/A | N/A |

## 治理/产品 commit 占比 (gate-3 月度指标 — 2026-08-26 新增)

> **阈值**: 治理-only commit 占比 ≤ 40%（近 30 天 `git log --name-only`）。超阈 = 治理预算侵蚀产品开发期。
> **计算**: `git log --since=30d --name-only`，commit 未 touch `agent/backend/frontend/desktop` 即治理-only。
> **2026-08-26 基线**: 总 249 / 治理-only 151 (60.6%) / 涉及产品 98 (39.4%) → ⚠️ 超阈（当月为治理瘦身月）。

| 测期 | 总 commit | 治理-only | 涉及产品 | 治理占比 | 状态 |
|------|:---:|:---:|:---:|:---:|:---:|
| 2026-08-26 (基线) | 249 | 151 | 98 | 60.6% | ⚠️ 超阈 |
