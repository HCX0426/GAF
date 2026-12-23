---
maintainer: manual
source: GAF/.ai-memory/meta/spec-evolution.md
load_when:
- spec 改版
- spec ↔ code 不一致
- 旧 spec 引用
- 反思历史决策
- 季度决策树 review (§6 模板)
priority: low
symptom:
- kb:spec-evolution
- spec-version
- spec-drift
- spec-deprecation
- quarterly-review
solution: v8.x 历史摘要 + v9.x 指针 (季度 review / 决策树 changelog 已于 2026-12-22 退役, 仅留历史说明); v9.x 详细变更见 failure-modes.md / archived-lessons.md
related_files:
- .ai-memory/meta/docs-index.md
- .ai-memory/summaries/architecture-mistakes.md
- .ai-memory/meta/failure-modes.md
- .ai-memory/meta/archived-lessons.md
- .ai-memory/lessons/N117-m1h-decision-tree-changelog.md
created_by: AI
last_updated: 2026-07-18
---

# GAF Spec 演进史 (v9.1 简化版 — TD-139 修复 2026-07-18)

> **用途**: (1) 旧 v8.x spec 引用映射; (2) 季度决策树 review 模板 (§6, M1.H 闭环 N117)
> **覆盖**: v8.0 → v8.4 (2026-05-30 → 2026-06-16) 历史摘要 + v9.x 指针
> **原则**: spec 改动必须留痕, 旧 spec 引用要可映射; v9.x 详细变更见 `failure-modes.md` + `archived-lessons.md` (原决策树 changelog 已于 2026-12-22 退役)

---

## 1. v8.x 演进时间线 (历史摘要)

| 版本 | 日期 | 阶段 | 关键变更 | commit |
|:----:|:----:|------|---------|:------:|
| **v8.0** | 2026-05-30 | 初始 | 顶层 11 文件 + 5 skills + 1 rule 体系建立 | `-` |
| **v8.1** | 2026-06-01 | 闭环 | N95 5 层分发机制实装 | `-` |
| **v8.2** | 2026-06-08 | 安全 | 路径一致性 + 锁机制 + N82 审计 | `-` |
| **v8.3** | 2026-06-15 | 知识库 | (动态计数 docs) 分组索引 + N104 过期文档警告 | `-` |
| **v8.4** | 2026-06-16 | 闭环 | M0.M 5 层分发硬约束 + M0.N N105 hook 透传修复 + M1.A .ai-memory 顶层 + meta/rules/games/platforms 补全 | `-` |

> v8.x 详细变更记录见 git log (2026-05-30 ~ 2026-06-16); v9.0+ 重构后大部分 v8.x 机制已被替代, 仅保留时间线作历史参考

---

## 2. v9.x 演进 (当前 — 详细变更见外部 changelog)

| 版本 | 日期 | 关键变更 | 权威源 |
|:----:|:----:|---------|--------|
| **v9.0** | 2026-07-07 | gaf-workflow-v9-slim 闭环: 决策树单一权威源 + L0/L1 真二分制 + lessons topic 分类 + archived-early/ 子目录 | `failure-modes.md` + `archived-lessons.md` |
| **v9.1** | 2026-07-14 | project_rules.md 瘦身 (N## 索引迁到 failure-modes.md) + 5 组家族合并 + N140 文件命名规则 | `failure-modes.md` §归档流程 |
| **v9.1+** | 2026-07-16~18 | N165-N171 新教训 + Y/N 矩阵 sub-file 分片 (8 个) + spec 粒度提交 + L3 循环 + 七维度评估 | `failure-modes.md` + `archived-lessons.md` |

> v9.x 决策树变更原由 `sync_skills.py --changelog` 自动记录。**该机制已于 2026-12-22 随 `.skills/` 迁移删除**, 决策树与 changelog 不复存在, 上表「权威源」列已改指现存文件。

---

## 3. 旧 spec 引用映射表 (v8.x → v9.x)

| 旧引用 (v8.x) | 新路径 (v9.x) | 说明 |
|--------|--------|------|
| `.ai-memory/sync-state.json` (仓库根) | `.ai-memory/sync-state.json` | N106 修复: 移到 .ai-memory/ 下 |
| `.trae/specs/...` (related_files) | `docs/specs/legacy-trae/...` 或 `docs/specs/active/...` | hook 解析: 路径基于 GAF 根; spec-2026-07-26-trae-specs-plans-merge 迁移 .trae/specs/ → docs/specs/legacy-trae/ + 新 spec 流程用 docs/specs/active/ |
| `git commit` (需用户授权) | `git commit` (AI 自执行, spec 粒度) | N108 放开 + §3.4 spec 粒度提交 |
| `gaf-commit.sh --no-verify` | (已作废 2026-12-23) 无 bypass 通道 | N105 透传 bug 已随 `--no-verify` 全面禁用闭环; 门禁失败必须根因修复 |
| `evidence/templates/{problem,solution,verification}.md` (today dir) | `evidence/{date}/_session_*.md` | hook 强校验 today dir 模板占位符 |
| `specs/` (历史 spec) | `docs/specs/legacy-trae/` (历史) + `docs/specs/active/` (新) | TD-178 修正: 已迁至 .trae/specs/; spec-2026-07-26-trae-specs-plans-merge 再迁到 docs/specs/ |
| `project_rules.md §6.4 N## 索引` | `failure-modes.md` §Active/Dormant/Retired | v9.1 归一化: 单一权威源在 failure-modes.md |
| `project_rules.md §6.5 通用硬约束` | `ai-operating-handbook.md` Part 2 | v9.3 合并: AI 行为红线 43 条 |
| `loading-strategy.md` + `ai-behavior-redlines.md` | `ai-operating-handbook.md` | v9.3 合并为单一 L2 文件 |

---

## 4. 改 spec 流程 (AI 必读)

### 4.1 改 spec 前必做 3 问

1. **是 spec 错了还是 code 错了?** (N95 双向验证)
2. **改后旧引用怎么办?** (本表 §3 映射)
3. **要不要分发到 5 层?** (N95 5 层分发硬约束, v9.0 后按 L0/L1 真二分制分级)

### 4.2 改 spec 后必做 5 步

1. ~~决策树 changelog~~ (已移除 2026-12-22: sync_skills.py 随 .skills/ 迁移删除, 此步不再需要)
2. **更新映射表**: 本文件 §3 加旧引用 → 新路径 (如有路径变更)
3. **更新 docs-index**: 重跑 `python scripts/bootstrap/sync_docs_index.py`
4. **分发**: 规则正文见 `dev-skills/docs/lessons-rules.md` (§3 写入门槛 / §5 升级标准 / §6 防膨胀); GAF 落点见 `project_rules.md §3.8`
5. **反思 + 沉淀**: 按 `dev-skills/docs/lessons-rules.md` §2 触发判定 + §4 追加方式; 反思清单由 `scripts/select_reflection_checks.py` 按 diff 自动选 3-6 项

---

## 5. 🆕 M1.H: 季度 review 提示

> **已移除 (2026-12-22)**: M1.H 决策树 changelog + 季度 review 依赖的 `sync_skills.py` / `gaf-orchestrator` 决策树随 `.skills/` 迁移删除, 5 步 review、输出模板、A/B/C 跳过条件一并作废, 不再保留正文。
> 现行做法: 反模式覆盖与 KB 路径存在性由 pre-commit 治理批 (`scripts/hooks/gaf_governance_batch.py`) 每次 commit 校验, 不需要季度人工 review。历史矩阵见 `yn-matrices/_workflow-commit.md` ⑰ N117 段 (同样标注已退役)。

---

## 6. 历史回顾 (v8.x 详细记录 — 已简化)

> v8.x 详细变更记录 (§2.1-§2.5 v8.0~v8.4 各版本细节 + §3 兼容性矩阵 + §5.3 旧 spec 引用处理) 已在 TD-139 修复 (2026-07-18) 时简化, 因 v9.0+ 重构后大部分 v8.x 机制已被替代。如需查看 v8.x 完整历史, 见 git log 2026-05-30 ~ 2026-06-16 commit 历史。
