---
summary: Pre-commit Hook Stages 治理文档
applies_to: ['pre-commit', 'tooling', 'workflow']
last_updated: 2026-12-23
---

# Pre-commit Hook Stages 治理 (M2.D v8.4 + N134 + M2.C + N150 + TD-321/322)

> **来源**: 2026-06-17 M2.D 闭环 — 4 lint hook 移到 manual stage, 本地 commit 不阻塞
> **扩展**: N134 (2026-06-28) post-commit reflection guard + M2.C pre-push bypass rate guard
> **扩展**: 2026-07-18 N150 性能优化 — 10 治理 hook 折叠为 1 batch hook (单 venv, commit 71s → ~22s, 3.2x speedup)
> **扩展**: 2026-08-23 TD-377 — 再将 7 个独立 pre-commit Python hook (code-rules/tier-alignment/auto-archive/b2-evidence/spec-context/spec-id-collision/evidence-completeness) 折叠进 gaf-governance-batch, 共 24 项检查, 单 interpreter 进程
> **扩展**: TD-321 / TD-322 (2026-07-21) pre-commit 新增 B2 evidence + spec_id 冲突检查
> **问题**: pre-commit `--all-files` 跑 12 hook ~ 60-90s, ruff 215 历史 errors + mypy 可执行文件缺失 → 本地 commit 必失败; 10 独立 GAF hook 各自 venv 启动 ~5-6s → commit 总耗时 71s
> **方案**: 全部 6 个 hook — pre-commit 3 (governance-batch 折叠 24 项检查 + dev-skills 门禁骨架 + git-status guard), manual 1 (eslint), pre-push 1 (governance-batch-push), post-commit 1 (batch, 含 reflection/P4/claimed-rules/M3)
> **精简**: 2026-12-23 钩子 12 → 6 — 删 prettier/ruff/mypy/gaf-audit-scripts, `gaf-lesson-diff-trigger` 并入 `gaf-post-commit-batch`, `gaf-skip-rate` 连同 其唯一数据源 `.gaf_audit.log` 一并废弃 (详见 §4)

## 1. Stage 划分

| Stage | Hooks | 耗时 | 触发 |
|:-----:|-------|:----:|------|
| **`pre-commit`** (默认) | gaf-governance-batch (24 项中热路径 18 项, 见 §3), dev-skills-precommit-gate (空转放行), gaf-git-status-check (3 hook) | ~7s | `git commit` 自动 |
| **`manual`** | eslint (1 hook) | 10-30s | `pre-commit run --hook-stage manual` |
| **`pre-push`** | gaf-governance-batch-push (6 条 pure-verify, 见 §4.1) | < 1s | `git push` 自动 |
| **`post-commit`** | gaf-post-commit-batch (reflection + P4 + claimed-rules + M3, 1 hook) | ~1.2s | `git commit` 完成后 (只提醒不阻断) |

## 2. 使用方法

### 2.1 本地 commit (默认, 走 fast hooks)

```bash
# 正常 commit, 只跑 3 pre-commit hook (含 batch 内 18 项热路径检查, ~7s)
git add <files>
git commit -m "feat(xxx): ..."
# → 3 hook 跑过 (governance-batch → dev-skills-precommit-gate → git-status-check), commit 成功
```

### 2.2 手动跑 lint (改前端 / 后端时, 按需)

```bash
# manual stage 只剩 eslint (前端)
pre-commit run --hook-stage manual eslint --files frontend/src/components/Foo.tsx

# 后端 Python lint 不再走 pre-commit (钩子已摘), 直接跑工具:
uv run --no-sync ruff check backend/     # 与 CI `lint-backend` 同一条命令
uv run --no-sync mypy backend/           # 类型检查, CI `typecheck` 也跑
```

### 2.3 CI 集成 (推荐)

```yaml
# .github/workflows/ci.yml — CI 不调用 pre-commit, 直接跑底层工具:
- name: Lint                      # job lint-frontend
  run: npm run lint
- name: Lint with ruff            # job lint-backend
  run: uv run --no-sync ruff check backend/
- name: Type check                # job typecheck
  run: uv run --no-sync mypy backend/
- name: Run dev-skills fast gate  # job governance-gate
  run: python dev-skills/scripts/gate.py --fast
```

> 因 CI 直接跑底层工具, 从 `.pre-commit-config.yaml` 摘掉 ruff/mypy/prettier
> 不会丢检查; eslint 仍留一个 manual hook 供本地改前端时按需跑。

### 2.4 跳过某 hook

**`--no-verify` 全面禁止**, `scripts/gaf-commit.sh` 检测到即直接拒绝 (exit 1)。
钩子失败必须根因修复后重试, 权威口径见 `dev-skills/docs/code-standards.md`
「Git 提交操作纪律」。

唯一的跳过手段是 pre-commit 自带的 `SKIP=<hook-id>`, 只用于明知该 hook
与本轮改动无关的场景, 不适用于 `gaf-governance-batch` / `gaf-git-status-check`。

## 3. Pre-commit Stage Hooks (3 hook)

| Hook ID | 触发命令 | 用途 | 耗时 |
|---------|----------|------|:----:|
| `gaf-governance-batch` | `python scripts/hooks/gaf_governance_batch.py` | 24 项治理检查折叠为单 hook (单 venv, 含 TD-377 内嵌的 b2-evidence/spec-id-collision/code-rules/tier-alignment/auto-archive/evidence-completeness/spec-context) | ~6.7s |
| `dev-skills-precommit-gate` | `python dev-skills/scripts/precommit-gate.py --manifest precommit-manifest.json` | 通用门禁骨架, 消费 `precommit-manifest.json`; A 组 (静态) / B 组 (产物重建) 当前均未启用 → 空转放行 (见 §3.2) | < 0.2s |
| `gaf-git-status-check` | `python scripts/hooks/check_git_status_after_hook.py` | N105 MM state guard (必须最后跑, 捕获 hook 误改 working tree) | < 0.1s |

> **为什么折叠成 batch hook (N150 性能优化)**:
> pre-commit 的 `language: python` 每次调用会创建一个 managed virtualenv, 单 hook ~5-6s venv 启动开销. 原先 10 个独立 governance hook 累积 ~60s 纯框架开销, 加上检查本身 commit 总耗时 71s.
> 折叠为单一 `gaf-governance-batch` hook (单 venv + v2 in-process import) 后, commit 总耗时 71s → ~22s (3.2x speedup).
> 见 `.pre-commit-config.yaml` 的 `gaf-governance-batch` 注释与 `scripts/hooks/gaf_governance_batch.py` 模块 docstring.
>
> **为什么 `gaf-git-status-check` 不折叠进 batch**:
> N105 要求它在所有 hook 跑完后**最后**执行, 以捕获 hook 误改 working tree 引起的 MM/MD/AM/AD 状态. 若折叠进 batch, batch 内前序检查的合法写操作会被误判为脏状态. 故保留为独立 hook, 在 batch 之后运行 (注册顺序见 `.pre-commit-config.yaml` 的 `gaf-git-status-check` 条目).
>
> **没有 bypass 通道**: `--no-verify` 已被 `scripts/gaf-commit.sh` 直接拒绝。

### 3.1 检查条数与分流

**24 项检查的清单以 `scripts/hooks/gaf_governance_batch.py` 的 `CHECKS` 为准**,
本文不复述 (改一处改到底)。

分流规则 (TD-377 option B):
- **commit 热路径**: 全量 24 项减去 `--skip` 的 5 个 id — `sync_docs_index` /
  `sync_spec_index` / `deps-sync` / `scan_scripts_vs_readme` / `promote_lessons`
  (后者占 `--dry-run` + `--check-cap` 两条, 故命中 6 条 CHECKS), 实际跑 18 项。
- **pre-push 冷路径**: `gaf-governance-batch-push` 用 `--select` 只跑被跳过的这
  6 条 (verify-only, 失败阻断 push, 见 §4.1)。
- **WARN 分级**: 形式合规类 (session active / 3-step evidence / M2 review-closure /
  doc-path-drift) 失败只告警不阻塞; 真防护类保持 hard。
- **tree-modifying regen** (`sync_ai_memory` / `auto_archive_specs`) 必须留在
  commit 热路径 — 挪到 post-commit 会产生未推送的漂移。

### 3.2 `dev-skills-precommit-gate` 当前状态

A 组 (静态: ruff check / ruff format --check / mypy, 限暂存文件) 与 B 组
(产物重建) **均未启用** — `precommit-manifest.json` 的 `"checks": []` 就是权威,
脚本此时只做空转自检并放行。

> **因此静态检查目前不在门禁覆盖内, 需要手动跑**:
> `uv run --no-sync ruff check backend/`、`uv run --no-sync mypy backend/`。
> CI 的 `lint-backend` / `typecheck` job 跑同样的命令, 所以 PR 阶段仍会拦。


## 4. Manual Hooks 列表 (1 hook)

| Hook ID | 触发命令 | 用途 | 修复命令 |
|---------|----------|------|----------|
| `eslint` | `npx --prefix frontend eslint --no-warn-ignored` | 前端 TS/TSX/JS/JSX lint (CI `lint-frontend` 依赖它) | `npx eslint --fix` |

> **为什么只有 eslint**: 2026-12-23 精简时把 prettier / ruff / mypy 从
> `.pre-commit-config.yaml` 摘掉 — CI 的 `ci.yml` 直接跑底层工具
> (`lint-backend` 跑 `uv run --no-sync ruff check backend/`, `typecheck` 跑
> `uv run --no-sync mypy backend/`), 不经过 pre-commit, 所以摘掉不丢检查。
> 本地要跑后端 lint 就敲上面那两条命令。
>
> `gaf-audit-scripts` (季度脚本审计) 也一并摘掉 — 它本就是 informational
> only, 需要时直接跑 `python scripts/bootstrap/audit_scripts.py`。

## 4.1 Pre-push Hook (1 hook)

| Hook ID | 触发命令 | 用途 |
|---------|----------|------|
| `gaf-governance-batch-push` | `python scripts/hooks/gaf_governance_batch.py --select hooks.check_deps_sync bootstrap.sync_docs_index bootstrap.scan_scripts_vs_readme lessons.promote_lessons governance.sync_spec_index` | TD-377 冷路径 — 5 个 heavy pure-verify 模块 (6 条目, promote_lessons 占 2 条) 从 commit 热路径拆出, push 时重验 (verify-only, 失败阻断 push 由用户重提交修复) |

## 4.2 Post-commit Hook (1 hook, 软提醒)

| Hook ID | 触发命令 | 用途 |
|---------|----------|------|
| `gaf-post-commit-batch` | `python scripts/hooks/gaf_post_commit_batch.py` | N171 batch — 4 项检查合入单 hook (单 venv, post-commit 2.37s → ~1.2s), 全部 advisory (always exit 0, git 限制不能阻止 commit): ① 50+ 行 commit 缺反思 evidence + A/B/C 分类时打印 WARNING (→ `dev-skills/docs/code-standards.md`「任务反思分级清单」); ② P4 auto-select Y/N reflection checklist (`select_reflection_checks.py`); ③ M2 声称-激活率回执 (`check_claimed_rules.py`); ④ M3 diff→lesson 检索 (`match_lessons_by_diff.py`, 2026-12-23 由原独立 hook `gaf-lesson-diff-trigger` 并入) |

> **为什么折叠成 batch**: 同 pre-commit batch, 避免每个 post-commit hook ~1s venv
> 启动开销。2026-12-23 又把 `gaf-lesson-diff-trigger` 并进来, post-commit 从
> 2 hook 降到 1 hook。见 `.pre-commit-config.yaml` 的 `gaf-post-commit-batch` 注释。


## 5. 故障排查

| 症状 | 原因 | 修复 |
|------|------|------|
| `InvalidConfigError: ... line 9, column 7` | `stages` 写在 repo 顶层而非 hook 内 | 删除顶层 `stages:`, 移到每个 hook 的 `stages:` 字段 |
| `Executable mypy not found` | mypy 未装 (钩子已摘, 只在本地手动跑时出现) | `uv sync` 装齐 dev 依赖后重跑 |
| ruff 报历史错误 | 老 backend 代码 | 跑 `ruff check --fix` 自动修, 剩余 `# noqa` 注释 |
| `pre-commit run` 跳过某些 hook | 该 hook 在 manual stage (现在只剩 eslint) | 加 `--hook-stage manual`, 见 §2.2 |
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
