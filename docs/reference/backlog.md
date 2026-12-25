---
summary: 跨仓待办与冗余清理清单（钩子/CI/孤儿脚本），做完即删条目
applies_to: ['governance', 'pre-commit', 'ci']
last_updated: 2026-12-26
---

# Backlog

> 只记「还没做、且已确认真需要做」的事，做完即删（历史归 `docs/archive/`）。每条必须落到具体文件与判断依据。

## 待清冗余钩子与 CI

> 口径：钩子不要太多（太复杂不好写代码），且本项目已定**单机安装即用**（无服务器/容器/公网）。实测时间为 `.venv` 下串行单跑。

| 位置 | 类型 | 判断依据 | 建议动作 |
|---|---|---|---|
| `.github/workflows/ci.yml:23` | 过时 | `ruff check backend/` 是全仓唯一 ruff 执行点，但 workflow 已改 `workflow_dispatch`（`:6-7`），日常不产出信号。**不进本地门禁是刻意取舍**，理由与降噪数据见 `docs/architecture/cross-cutting/pre-commit-stages.md` §4（全量 1031 errors，接进门禁会诱导 `--no-verify`） | 保留该 step 作为「想跑 lint 时的手动通道」，但在 §4 里点明它与下方手动命令等价；真要接回门禁，先按 §4 降噪到 0 error 再加 |
| `pyproject.toml:56` | 过时 | `dev` extra 含 `mypy`，全仓 0 处调用、0 份配置，且 §4 实测「全量 backend 崩溃（INTERNAL ERROR）」——依赖装了也用不了 | 删该依赖；要恢复就按 §4 先修到能跑 |
| `.github/workflows/ci.yml:32` | 重复 | `frontend` job 的 `npm run lint` + `npm run build` 与 `gate-manifest.json` 的 `frontend-lint` / `frontend-build` 两步完全同命令同 cwd，且 `--full` 已覆盖 | 删整个 `frontend` job，只留 `cold-install` 验证「干净 Windows 装依赖」 |
| `.pre-commit-config.yaml:19` + `:45` | 重复 | 同一 entry（`gaf_governance_batch.py`）注册两次，`--skip` 的 7 项与 `--select` 的 7 项是逐字相同的字符串，改一处漏一处即静默失拦 | 抽成脚本内 `LIGHT` / `HEAVY` 两组，配置只写 `--stage commit\|push`，字符串列表归单一处 |
| `.pre-commit-config.yaml:11` | 重复 | `--skip` 让路的重型校验在 pre-push 再跑一遍，7 项实测合计约 1.44s（`check_deps_sync` 380ms、`check_doc_path_drift` 415ms、`scan_scripts_vs_readme` 189ms、`sync_docs_index` 130ms、`promote_lessons` 120ms、`check_section_numbers` 106ms、`check_yn_matrices_index` 101ms），且 7 项当前全 rc=0 | 保留分流（重活确实不该堵 commit），但先按上一条并成一组，去掉两处重复字面量 |
| `scripts/hooks/check_spec_context.py:14` | 保留（已复核） | 曾被误判为 `check_big_change_hook.py` 的重复；实测是链式下游闸门：B2 过闸后才判 spec-context 承载体 + N173 用时字段，合并会丢顺序保证 | 不删；文件头已写「别重开」结论 |
| `check_3step_evidence.py` + `test_check_3step_evidence.py` | 已删（本条已闭环） | 判据全部并入 `check_evidence_completeness.py`（可执行命令 / 历史目录占位符 / 模板齐全），脚本与测试已移除，白名单与文档 7 处引用同批改完 | 无待办；留此一行防止再被当成「待合并」重开 |
| `scripts/bootstrap/sync_tech_debt_archive.py` | 过时 | 文件头 `:3-7` 自述「已休眠（2026-08-09 迁移），不再主动调用」，其使命对象 `docs/tech-debt/fixed.md` 已迁入 `docs/archive/fixed-tech-debt*.md` | 删脚本 + `scripts/tests/test_sync_tech_debt_archive.py` |
| `scripts/bootstrap/jsonl_query.py` | 死流程 | 0 调用方；其输入目录 `.ai-memory/jsonl` 不存在，全仓 `rg --files -g '*.jsonl'` 0 命中 → 整个功能对象已消失 | 删脚本 + 对应测试 |
| `scripts/bootstrap/check_env.py` | 孤儿 | `scripts/README.md:74` 声称由 `gaf_init.sh --full` 调用，实测 `rg -c check_env scripts/gaf_init.sh` 与 `.ps1` 均 0 命中；只剩 README 与 `check_path_consistency.py:297` 登记 | 改 README 承认「手动跑」，或删脚本 |
| `scripts/gaf-commit.sh` | 死流程 | 唯一用途是 Linux 下免 `--no-verify` 提交，而 `--no-verify` 自 2026-12-23 全面禁用、该脚本检测到即 exit 1（`docs/reference/version-compat.md:188`）；`README.md:51` 已硬要求 Windows 10/11 | 删脚本，同步清 `docs/reference/cli-cheatsheet.md:14,110-112,267,313` |
| `scripts/bootstrap/audit_scripts.py` | 孤儿 | 0 调用方，只被 `scripts/README.md:76` 与 `scan_scripts_vs_readme.py:17-18` 的 docstring 提及；其职能（脚本必须登记 README）已由 `scan_scripts_vs_readme --check` 在 pre-push 硬拦 | 删脚本 |
| `scripts/lessons/extract_lessons.py`、`append_lesson_block.py`、`generate_architecture_mistakes_summary.py` | 孤儿 | 三者均 0 调用方（仅自述 docstring + `check_path_consistency.py:300-303` 白名单；`extract_lessons` 另有 `test_extract_lessons.py`） | 删脚本 + `test_extract_lessons.py` + 清白名单 |
| `scripts/bootstrap/track_n_trigger.py`、`archive_low_trigger_lessons.py` | 孤儿 | 0 调用方；N## 触发计数是季度手工动作，未接任何 gate | 降级为「手动跑」并在 README 注明，或删 |
| `scripts/bootstrap/split_active_tech_debts.py` | 孤儿 | 0 调用方；tech-debt 已按 `active/fixed/wontfix` 三文件拆好，拆分动作已完成 | 删脚本 |
| `scripts/bootstrap/sync_error_codes_i18n.py` | 孤儿 | 自带 `--check` 模式（前后端错误码契约漂移检测）却不在 `CHECKS` 也不在 gate，契约漂移实际无人拦 | 把 `--check` 接进 gate 的 fast 步（判据有真信号），或删脚本 |
| `scripts/bootstrap/build_memory_index.py` | 过时 | 只被 `gaf_init.ps1:95` / `gaf_init.sh:100` 调用，建 ChromaDB 语义检索索引；与上条 `jsonl_query` 同属已休眠的记忆检索层 | 待确认：与 `jsonl_query` 一并退休（会牵动 `chromadb` 依赖） |
| `scripts/hooks/check_section_numbers.py`、`check_git_status_after_hook.py` | 保留 | 前者实测 106ms、三份登记文档当前 rc=0，是防「新增章节重号」的真守卫；后者必须最后跑以捕获其他 hook 改动已暂存文件造成的 MM/MD/AM/AD，已独立于 batch 注册（`.pre-commit-config.yaml:29`） | 均保留：前者可并入「纯文档校验」统一入口，后者勿动顺序 |

### 优先级建议

1. **可立刻删（零风险）**：`ci.yml` 的 `frontend` job、`sync_tech_debt_archive.py`、`jsonl_query.py`、`audit_scripts.py`、`split_active_tech_debts.py`、`gaf-commit.sh`、`lessons/` 三个孤儿脚本。
2. **顺手清残留**：`scripts/README.md` 里若干「调用方」说法与实测不符（`check_env` 即一例，见上表）。
3. **要先确认**：`build_memory_index.py` + `chromadb` 是否整体退休；`gaf_init.sh` 是否还维护 Linux（`tech-stack.md:316` 与 `README.md:51` 自相矛盾）；`sync_error_codes_i18n --check` 接 gate 还是删。
4. **配置侧**：`.pre-commit-config.yaml` 的双份 `--skip` / `--select` 字面量并成脚本内分组——这是最容易反复出错的点。Python lint 本地零执行是**已定取舍**（`pre-commit-stages.md` §4），不在待确认项里，别再当作缺口重开。
