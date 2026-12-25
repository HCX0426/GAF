---
summary: 跨仓待办清单（钩子/CI/孤儿脚本/增量 lint 前置），做完即删条目
applies_to: ['governance', 'pre-commit', 'ci']
last_updated: 2026-12-28
---

# Backlog

> 只记「还没做、且已确认真需要做」的事，做完即删（历史归 `docs/archive/`）。每条必须落到具体文件与判断依据。

## 待清冗余钩子与 CI

> 口径：钩子不要太多（太复杂不好写代码），且本项目已定**单机安装即用**（无服务器/容器/公网）。实测时间为 `.venv` 下串行单跑。

| 位置 | 类型 | 判断依据 | 建议动作 |
|---|---|---|---|
| 增量 ruff（只查改动文件） | **不做（已判定）** | 门禁现有一条零噪声 `F821` 快档步（全量 0 error、0.19s），已覆盖「拼错名字/漏 import」这类真 bug。按改动文件跑全规则不可行：近 8 次提交涉及 39 个 `.py`，实测 14 条既存告警（`SIM105`/`E402`/`I001`/`F401`），「碰过的文件就查」必红在别人留下的风格问题上，等于教人 `--no-verify` | 前置动作是先把这 39 个文件降到 0 error，再考虑给 `gate-manifest.json` 加顶层 `affected` 段；降噪完成前不再当作缺口重开 |
| `scripts/hooks/check_spec_context.py:14` | 保留（已复核） | 曾被误判为 `check_big_change_hook.py` 的重复；实测是链式下游闸门：B2 过闸后才判 spec-context 承载体 + N173 用时字段，合并会丢顺序保证 | 不删；文件头已写「别重开」结论 |
| `scripts/bootstrap/check_env.py` | 孤儿 | `scripts/README.md:74` 声称由 `gaf_init.sh --full` 调用，实测 `rg -c check_env scripts/gaf_init.sh` 与 `.ps1` 均 0 命中；只剩 README 与 `check_path_consistency.py:297` 登记 | 改 README 承认「手动跑」，或删脚本 |
| `scripts/bootstrap/track_n_trigger.py`、`archive_low_trigger_lessons.py` | 孤儿 | 0 调用方；N## 触发计数是季度手工动作，未接任何 gate | 降级为「手动跑」并在 README 注明，或删 |
| `scripts/bootstrap/sync_error_codes_i18n.py` | 孤儿 | 自带 `--check` 模式（前后端错误码契约漂移检测）却不在 `CHECKS` 也不在 gate，契约漂移实际无人拦 | 把 `--check` 接进 gate 的 fast 步（判据有真信号），或删脚本 |
| `scripts/bootstrap/build_memory_index.py` | 过时 | 只被 `gaf_init.ps1:95` / `gaf_init.sh:100` 调用，建 ChromaDB 语义检索索引；与上条 `jsonl_query` 同属已休眠的记忆检索层 | 待确认：与 `jsonl_query` 一并退休（会牵动 `chromadb` 依赖） |
| `scripts/hooks/check_section_numbers.py`、`check_git_status_after_hook.py` | 保留 | 前者实测 106ms、三份登记文档当前 rc=0，是防「新增章节重号」的真守卫；后者必须最后跑以捕获其他 hook 改动已暂存文件造成的 MM/MD/AM/AD，已独立于 batch 注册（`.pre-commit-config.yaml:29`） | 均保留：前者可并入「纯文档校验」统一入口，后者勿动顺序 |

### 优先级建议

1. **顺手清残留**：`scripts/README.md` 里若干「调用方」说法与实测不符（`check_env` 即一例，见上表）。
2. **要先确认**：`build_memory_index.py` + `chromadb` 是否整体退休；`gaf_init.sh` 是否还维护 Linux（`tech-stack.md:316` 与 `README.md:51` 自相矛盾）；`sync_error_codes_i18n --check` 接 gate 还是删。
3. **配置侧**：Python lint 的口径是**只接零噪声判据**（`pre-commit-stages.md` §4），已落的 `F821` 就是它，别再当作缺口重开。

### 本轮已处理（2026-12-27）

- `.pre-commit-config.yaml` 的双份 `--skip` / `--select` 并成 `gaf_governance_batch.py` 的 `HEAVY` 分组，配置只传 `--stage commit|push`（`a32955a`）。
- 删 CI 的 `frontend` job、`ruff check backend/` 步、`dev` extra 的 `mypy`，以及无调用方的孤儿脚本 `sync_tech_debt_archive.py`、`jsonl_query.py`、`gaf-commit.sh`、`audit_scripts.py`、`split_active_tech_debts.py`、`lessons/` 三个孤儿与对应测试（`0a37cfd` 等）。
- 删 CI 的 `frontend` job：与门禁 `frontend-lint` / `frontend-build` 同命令同 cwd，`--full` 已覆盖。
- 删 CI 的 `ruff check backend/` 步：手动 workflow 里的全量 lint 不产出日常信号，改由门禁 `py-undefined-names`（`F821`）承担真 bug 那部分。
- 删 `dev` extra 的 `mypy` + 两个 stubs 与 `[tool.mypy]` / `[tool.django-stubs]` 段：实测单文件也 `INTERNAL ERROR`，依赖留着只增加同步成本；`uv.lock` 已同步。
- 门禁新增 fast 档 `py-undefined-names` 步：`ruff --select F821`，全量 0 error、0.19s。
- `deployment-design.md` 补 §0.1「一份配置 + 一个调试开关」，正面陈述单机运行语义。
- `version-compat.md` 的 migration 纪律去掉 staging/prod 两轨，改成「先在数据副本上跑通」。
- `PerfAPIView` docstring 去掉「development / production 两种响应」的过期描述。
- 删两个 `PerfMonitor` 的 `MODE_PRODUCTION` / `MODE_DEVELOPMENT` / `is_development`：`GAF_CELERY_MODE=celery` 本产品不提供，`_detect_mode()` 恒返回 development，属假分叉；`PerfAPIView` 响应里的 `mode` 字段同删（前端不消费）。
- `PerfMiddleware` 去掉 `_is_active()`（恒真），`worker/src/client/connection.py` 去掉 `sent_at` 的 celery 判断：两者都是同一假分叉的调用点。
- `dispatch-flow.md` §8.4「模式区分」表改成单机语义的「运行形态」表，§8.6 响应示例去掉 `mode` 字段。
- `workers/apps.py` 删 gunicorn 分支：`gunicorn.conf.py`、依赖、启动脚本全无，`is_gunicorn` 永假；单机只有 `gaf_daemon` 一个入口。
- `docs/health/procedure.md` K 节从「部署就绪度」改为「本机安装就绪度」：去掉 `check --deploy`（HTTPS/HSTS 语义）与 `collectstatic`（无静态托管方），换成配置加载 + 换机器可迁移性。
- `ci.yml` 的 import 冒烟从「compileall 全仓 + 导入 GAF 自身模块」缩成「关键运行时依赖能 import」：语法面归门禁 `syntax-check`，GAF 模块导入归门禁 pytest。
