---
summary: Pre-commit Hook Stages 治理文档（GAF 增量；hook 清单以配置文件为准）
applies_to: ['pre-commit', 'tooling', 'workflow']
last_updated: 2026-12-24
---

# Pre-commit Hook Stages 治理 (GAF 增量)

> **本文件只写 GAF 自己的取舍**。hook 清单、stages 划分、条数与分流规则的正文单处定义在：
> - `.pre-commit-config.yaml` —— 挂载了哪些 hook（事实源，改 hook 只改它）
> - `scripts/hooks/gaf_governance_batch.py` 的 `CHECKS` —— 24 项检查的权威顺序表
> - `dev-skills/skills/quality-gates/SKILL.md` §1 / §7 / §8 —— 通用分层与档位、pre-commit 接入、CI 增量
> - `precommit-manifest.json` 的 `_note` —— `dev-skills-precommit-gate` 为什么当前空转
>
> 本文不复述以上任何一份。历史上这里抄过三遍 hook 表，三份都漂了（同一份内容在不同位置写得不一样）。

## 1. 折叠成 batch 的理由（N150 / TD-377）

pre-commit 的 `language: python` 每调一个 hook 建一个 managed venv，单 hook ~5-6s 启动开销。
10 个独立 governance hook 累积 ~60s 纯框架开销，commit 总耗时 71s；折叠为单一
`gaf-governance-batch`（单 venv + in-process import）后降到 ~7s 量级。

**同一条理由也适用于反向决策**：新增检查优先加进 batch 的 `CHECKS`，不要再挂独立 hook。

## 2. 必须留在 batch 之外的

- **`gaf-git-status-check` 必须最后跑**（N105）。它捕获 hook 误改 working tree 造成的
  MM/MD/AM/AD；折叠进 batch 的话，batch 内前序检查的合法写操作会被误判成脏状态。
  注册顺序见 `.pre-commit-config.yaml`。
- **tree-modifying regen**（`sync_ai_memory` / `auto_archive_specs`）必须留在 commit 热路径，
  挪到 post-commit 会产生未推送的漂移。

## 3. 检查条数与分流（TD-377 option B）

清单以 `CHECKS` 为准，这里只记分流规则：

- **commit 热路径**：全量减 `--skip` 的 5 个 id（`sync_docs_index` / `sync_spec_index` /
  `deps-sync` / `scan_scripts_vs_readme` / `promote_lessons`；后者占 `--dry-run` +
  `--check-cap` 两条，命中 6 条 CHECKS），实际跑 18 项。
- **pre-push 冷路径**：`gaf-governance-batch-push` 用 `--select` 只跑被跳过的这 6 条，
  verify-only，失败阻断 push。push 不重跑 4 条 `--warn` 项，所以它们失败不会在推送时补拦。
- **WARN 分级**（Gate-4，2026-08-26）：形式合规类（session active / 3-step evidence /
  M2 review-closure / doc-path-drift）失败只告警；真防护类保持 hard。

## 4. 静态检查为什么不在门禁里

`precommit-manifest.json` 的 `"checks": []` 就是权威，原因写在它的 `_note`（ruff format
会拦 393 个文件、ruff check 全量 1031 errors、mypy 全量崩溃）。空转等于零收益，
2026-12-24 已把该 hook 从 `.pre-commit-config.yaml` 摘掉；清单补键即生效，届时按
`quality-gates/SKILL.md` §7 的 checks 格式挂回去。

静态检查目前靠两处兜底：CI 的 `lint-backend` / `typecheck` job，以及本仓
`.pre-commit-config.yaml` 摘掉 ruff/mypy/prettier 时确认过的同一组命令
（`uv run --no-sync ruff check backend/`、`uv run --no-sync mypy backend/`）。

## 5. 故障排查

| 症状 | 原因 | 修复 |
|------|------|------|
| `InvalidConfigError: ... line 9, column 7` | `stages` 写在 repo 顶层而非 hook 内 | 删除顶层 `stages:`, 移到每个 hook 的 `stages:` 字段 |
| `Executable mypy not found` | mypy 未装 (钩子已摘, 只在本地手动跑时出现) | `uv sync` 装齐 dev 依赖后重跑 |
| ruff 报历史错误 | 老 backend 代码 | 跑 `ruff check --fix` 自动修, 剩余 `# noqa` 注释 |
| `pre-commit run` 跳过某些 hook | 该 hook 在 manual stage (现在只剩 eslint) | 加 `--hook-stage manual`, 见 `.pre-commit-config.yaml` 的 `stages` |
| pre-commit commit 超时 | N111 反模式 | 加 `wait_ms_before_async=30000` (N119 规则) |

## 6. 5 层分发 (N95 闭环)

- ⬜ 层 ① `.ai-memory/lessons/2026-06-17-m2d-pre-commit-stages.md` (待写)
- ⬜ 层 ② `.ai-memory/summaries/architecture-mistakes.md #49 M2.D` (待加)
- ⬜ 层 ③ `docs/archive/pending-roadmap.md §二.18` (待加)
- ⬜ 层 ④ 反思技能: 未迁移 — 2026-12-22 迁入的 `dev-skills/skills/` 共 6 个技能, 不含反思类; 反思分级口径见 `dev-skills/docs/code-standards.md`「任务反思分级清单」
- ⬜ 层 ⑤ `rules/project_rules.md §5.10`: 未落地 — `.skills/rules/` 已删, `project_rules.md` 目前没有 §5.10
- ⬜ 附 `.ai-memory/meta/failure-modes.md` N110 + M2.D (待加)

## 7. 反模式家族

- N82 + N100 + N101 + N105 + N106 + N110 + N114 + N116 + N117 + N118 + N91 + N119 + **M2.D (本条 pre-commit stages 治理)** — 同根因 (工具调用治理缺位)
