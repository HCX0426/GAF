---
summary: Pre-commit Hook Stages 治理文档（GAF 增量；hook 清单以配置文件为准）
applies_to: ['pre-commit', 'tooling', 'workflow']
last_updated: 2026-12-25
---

# Pre-commit Hook Stages 治理 (GAF 增量)

> **本文件只写 GAF 自己的取舍**。hook 清单、stages 划分、条数与分流规则的正文单处定义在：
> - `.pre-commit-config.yaml` —— 挂载了哪些 hook（事实源，改 hook 只改它）
> - `scripts/hooks/gaf_governance_batch.py` 的 `CHECKS` —— 检查条目的权威顺序表（条数以其 `len(CHECKS)` 为准，本文不抄数字）
> - `dev-skills/skills/quality-gates/SKILL.md` §1 / §7 / §8 —— 通用分层与档位、pre-commit 接入、CI 增量
> - 本文 §4 —— 静态检查（ruff / mypy / prettier）为什么不在门禁里
>
> 本文不复述以上任何一份。历史上这里抄过三遍 hook 表，三份都漂了（同一份内容在不同位置写得不一样）。

## 1. 折叠成 batch 的理由（N150 / TD-377）

pre-commit 的 `language: python` 每调一个 hook 建一个 managed venv，单 hook ~5-6s 启动开销。
10 个独立 governance hook 累积 ~60s 纯框架开销，commit 总耗时 71s；折叠为单一
`gaf-governance-batch`（单 venv + in-process import）后降到 ~7s 量级。

> ⚠️ **以上为 TD-377 折叠前的历史值**（10 hook / ~60s / commit 71s → ~7s），保留只为说明折叠动机。
> 当前耗时、条数与达标判定见 `docs/reference/performance-baseline.md`「N171 基线 (脚本性能)」，本文不再抄一遍。

**同一条理由也适用于反向决策**：新增检查优先加进 batch 的 `CHECKS`，不要再挂独立 hook。

## 2. 必须留在 batch 之外的

- **`gaf-git-status-check` 必须最后跑**（N105）。它捕获 hook 误改 working tree 造成的
  MM/MD/AM/AD；折叠进 batch 的话，batch 内前序检查的合法写操作会被误判成脏状态。
  注册顺序见 `.pre-commit-config.yaml`。
- **tree-modifying regen** `sync_ai_memory` 必须留在 commit 热路径，挪到 post-commit 会产生
  未推送的漂移。`auto_archive_specs` 2026-12-25 已从热路径摘除：它的 `main()` 四条返回
  路径全是 `return 0`（从不拦 commit），却会在提交过程中 `shutil.move` 把 spec 移进
  `archived/<YYYY-MM>/`——「从不拦、只改工作树」是热路径上最差的组合。归档改为手动跑
  `python scripts/bootstrap/auto_archive_specs.py --plan` 看计划、确认后再执行。

## 3. 检查条数与分流（TD-377 option B）

条数（见页首 `CHECKS` 指针）、`--skip` 与 `--select` 的 id 清单，事实源是
`scripts/hooks/gaf_governance_batch.py` 的 `CHECKS` 与 `.pre-commit-config.yaml` 的 `args`，本文不复述。
分流只记两条取舍：纯 verify 项搬到 pre-push 后失败会阻断 push；tree-modifying regen 见 §2。

**`--skip` 与 `--select` 必须互补**：pre-push 的 `--select` 集合要等于 commit 的 `--skip` 集合。
少一项就等于该检查两条路都不跑（2026-12-24 就发现 `bootstrap.sync_docs_index` 这样漏了
——commit 跳过它，pre-push 又没选它）。核对方式：两个列表排序后逐行 diff，必须为空。

**无 WARN 分级**（2026-12-24）：commit 热路径上的检查全部硬拦。原 `--warn` 降级段与
参数机制已一并删除——失败即真问题的三项升为 hard，纯文档校验三项挪到 pre-push。

## 4. 静态检查：只接零噪声判据

**现状（2026-12-26 起）**：Python 侧进本地门禁的只有一条**零噪声**规则，其余仍手动。

| 判据 | 在哪 | 为什么是这个口径 |
|------|------|-----------------|
| `ruff --select F821`（未定义名） | `gate-manifest.json` 的 `py-undefined-names` 步（fast 档） | 全量 `backend/ worker/ scripts/` 实测 **0 error、0.19s**，只抓真 bug（拼错名字、漏 import），不产生风格争议 |
| 其余 ruff 规则（1031 errors） | 手动 | 大量是 `UP006`/`E402` 既存风格，接进门禁等于每次 commit 都失败 |
| `prettier --check`（393 文件） | 手动 | 同上，未格式化是既存状态 |
| `mypy` | **依赖已删**（2026-12-26） | 单文件也 `INTERNAL ERROR`（`django-stubs` 插件构造失败，实测 mypy 1.20.2），装着也用不了 |
| eslint + `tsc` | `gate.py --full` 的 `frontend-lint` / `frontend-build` 步 | 前端这两步本身 rc=0，属真判据，保留 |

为什么不做「只查改动文件的增量 ruff」：本仓 `gate-manifest.json` 没有顶层 `affected`
段，而按改动文件跑 ruff 的前提是被查文件本身干净——近 8 次提交涉及 39 个 `.py`，实测
14 条既存告警（`SIM105`/`E402`/`I001`/`F401`），于是「碰过的文件就查」会红在别人留下的
风格问题上，仍是在教人 `--no-verify`。真要做增量 lint，前置动作是先把这 39 个文件降到
0 error，见 `docs/reference/backlog.md`。

**CI 不再兜底 lint**（2026-12-26）：本仓此前每次 push 都红，而且红在第一个 job——
`submodules: true` 要克隆私有子模块 `dev-skills`，它引用的 `secrets.DEV_SKILLS_TOKEN`
从未配置，checkout 直接 fatal，后端四步全部 skipped。一个从没跑完过的 job 不构成保险。
现在 CI 只剩 `workflow_dispatch` + 一个 `cold-install` job，职责收窄为「干净 Windows 从
零装依赖 + 导入冒烟」，那是本机 `.venv` 复现不出的失败面。原 `frontend` job（`npm ci` /
lint / build）与门禁 `frontend-lint`、`frontend-build` 同命令同 cwd，已删。

**原因**（2026-12-22 实测，不是推测）：`ruff format --check` 拦下 393 个文件、`ruff check`
全量 1031 errors、`mypy` 全量 backend 崩溃（INTERNAL ERROR）。此时接进门禁等于每次 commit
都失败，反而诱导 `--no-verify`。

**手动跑**：

```bash
uv run --no-sync ruff check backend scripts
npx --prefix frontend prettier --check "frontend/src/**/*.{ts,tsx,css}"
```

**要接回门禁时**：不要重挂独立 hook（§1 的启动开销），在 `gaf-governance-batch.py` 的
`CHECKS` 里加条目；通用层的 `precommit-gate.py` 走 `precommit-manifest.json` 的 `checks`
格式，见 `dev-skills/skills/quality-gates/SKILL.md` §7。GAF 现在**没有**这个文件——它是空壳
（`checks: []`、无 `build`），已于 2026-12-24 连同消费它的空转 hook 一起删除，需要时按 §7
重建即可，脚本侧无需改动。

## 5. 故障排查

| 症状 | 原因 | 修复 |
|------|------|------|
| `InvalidConfigError: ... line 9, column 7` | `stages` 写在 repo 顶层而非 hook 内 | 删除顶层 `stages:`, 移到每个 hook 的 `stages:` 字段 |
| `Executable mypy not found` | `dev` extra 已不含 mypy（2026-12-26 删） | 不再需要；类型检查走 IDE / 运行时测试 |
| ruff 报历史错误 | 老 backend 代码 | 跑 `ruff check --fix` 自动修, 剩余 `# noqa` 注释 |
| `pre-commit run` 跳过某些 hook | 该 hook 挂在别的 stage（现在只有 `pre-push` 的两条） | 加 `--hook-stage pre-push`，见 `.pre-commit-config.yaml` 的 `stages` |
| pre-commit commit 超时 | N111 反模式 | 加 `wait_ms_before_async=30000` (N119 规则) |

## 6. 反模式家族

- N82 + N100 + N101 + N105 + N106 + N110 + N114 + N116 + N117 + N118 + N91 + N119 + **M2.D (本条 pre-commit stages 治理)** — 同根因 (工具调用治理缺位)
