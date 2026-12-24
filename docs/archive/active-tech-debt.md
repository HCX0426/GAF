---
summary: 活跃技术债务清单 — 🔧 待修/待办/待决 和 🚧 进行中 条目 (完整详情)
applies_to: [project]
last_updated: "2026-12-26 (新增 TD-437/438; 现 4 项活跃: TD-426/427/437/438)"
---

# Active Tech Debts (待修 / 进行中)

> Only active tech debts listed here. Closed/WONTFIX entries moved to `fixed.md` or `wontfix.md`.
>
> 本文件只包含真正活跃的技术债务（🔧 待修/待办/待决 和 🚧 进行中）。
> 已关闭条目（✅ FIXED / ❌ WONTFIX / ❌ INVALIDATED / ❌ EVALUATED）已迁移到 `fixed.md` 或 `wontfix.md`。
>
> **状态**: 🔧 4 项待办 (TD-426/427/437/438)

## TD 处理顺序 (2026-07-18 spec-26 强化)

> **来源**: 用户反馈 2026-07-18 — "要是有技术债务，为啥会延后，延后也是指在做完上一个类别接着做，而不是等我的指令"
> **硬约束**: 见 `project_rules.md §4.8` — "延后" = 做完上一个 spec/类别后立即接着做, **不是等用户指令**

**AI 自动接修规则**:
1. 当前 spec 全部 ✅ 后, AI **主动**按优先级 + 登记时间接修下一个 TD, 不等用户指令
2. 优先级排序: P1 > P2 > P3; 同优先级按登记时间 (先登记先修)
3. 批量合并: 若剩余 TD 均 P3 且合计 < 500 行, 合并 1 个 spec 批量处理
4. 单独 spec: 若单个 TD > 500 行或跨模块, 单独开 spec

**"何时修" 字段语义**:
- ✅ 合法写法: "spec-XX 完成后立即接修" / "下一 spec" / "L3 Round N 后接修" (明确触发点)
- ❌ 禁止写法: "后续 Phase" / "下次重构" / "待定" / "看情况" (模糊延后 = 等用户指令)

**完整待修 TD 清单见 tech-debt/README.md 总览表**

---

## TD-XXX: <title> (🔧 待修)

- **状态**: 🔧 待修
- **优先级**: P1/P2/P3
- **登记时间**: YYYY-MM-DD
- **来源**: <where this TD was discovered>
- **症状**: <observable symptom>
- **根因**: <root cause>
- **影响**: <impact on functionality/performance/etc>
- **修复方案**: <proposed fix>
- **验证标准**: <how to verify the fix>
- **何时修**: <when to fix>
-->


## TD-426: Agent/worker 命名不统一 — 协议层与 worker 进程内部仍叫 Agent (🔧 待修)

- **状态**: 🔧 待修
- **优先级**: P3（不影响功能，纯一致性）
- **登记时间**: 2026-09-05
- **来源**: 用户 2026-09-05 质疑"为啥还叫 agent 端，不是改名叫 worker 了吗"——进程/服务/后端模型已统一叫 worker，但协议层/进程内部仍是 Agent
- **症状**: 进程目录 `worker/src/`、服务名 `gaf_daemon.py` 里叫 worker、后端 `Worker` 模型；但线协议帧类型仍是 `agent.register`/`agent.status`/`task.assign` 的 `agent_*`、worker 进程日志前缀 `[AGENT]`、后端字段 `agent_id`、`WorkerConnection` 内部概念也叫 Agent
- **根因**: 早期"Agent"概念遗留；命名归一化（naming-c-* 系列）覆盖了前端/DB/字段层，未覆盖线协议帧类型与 worker 进程内部符号
- **影响**: 概念混淆（调试/文档/新人理解），用户明确质疑；与 Worker 模型/进程名不一致
- **修复方案**: 开命名归一化 spec（仿 naming-c-* 5 层 sweep）：① 线协议帧类型 `agent.*`→`worker.*`（含 backend protocol consumers 与 worker client 双向）② 日志前缀 `[AGENT]`→`[WORKER]` ③ `worker/src/client/connection.py` 内部 Agent 概念 → Worker ④ 文档/规范同步
- **验证标准**: 全仓 grep 协议帧 `"agent\."` 与 `[AGENT]` 归零（兼容层除外）；前后端 + agent e2e 全绿
- **何时修**: 下一命名归一化 spec（低优先，不影响功能执行）

---

## TD-427: task 21/22/23 同名 "D" 空定义占位任务（数据卫生） (🔧 待修)

- **状态**: 🔧 待修
- **优先级**: P3
- **登记时间**: 2026-09-05
- **来源**: 补 task 22 pipeline 时发现——task 21/22/23 均名 "D" 且 `task_definition={}`（早期批量测试占位）；task 22 已补模拟器验证 pipeline（ScheduledTask 2 绑定），task 21/23 仍空
- **症状**: tasks 表有 3 条同名 "D" 空定义任务（task 24 "Debug Task"、25 "Test Task" 亦空）；空任务若被引用会执行失败（"Pipeline 缺少入口节点"）
- **根因**: 早期测试批量创建占位任务，未清理
- **影响**: 数据卫生；空任务误引用时产生失败记录
- **修复方案**: 删除 task 21/23（及 24/25 如需），保留 task 22（已补定义）；需用户确认这些占位任务不再需要
- **验证标准**: tasks 表无空定义任务（`task_definition` 非空或已删除）
- **何时修**: 用户确认后清理（低优先）

---

## TD-437: 10 个超大测试文件待按场景拆分 (🔧 待修)

- **状态**: 🔧 待修
- **优先级**: P3（不影响功能，纯可维护性）
- **登记时间**: 2026-12-26
- **来源**: 文档/规则清洗时顺带盘点测试规模，发现 10 个文件单文件 ≥1000 行
- **症状**: 单文件测试体量过大，按行数降序（2026-12-26 实测）：
  - `backend/scheduler/tests/test_scheduler.py` — 3002 行
  - `worker/tests/test_pipeline_engine.py` — 2603 行
  - `backend/gaf_ai/tests/test_agent.py` — 2534 行
  - `backend/protocol/tests/test_protocol.py` — 1780 行
  - `worker/tests/test_node_fail_diagnostics.py` — 1428 行
  - `backend/gaf_ai/tests/test_views.py` — 1308 行
  - `worker/tests/test_ldopengl.py` — 1276 行
  - `backend/gaf_ai/tests/test_llm.py` — 1113 行
  - `backend/pipeline/tests/test_views.py` — 1062 行
  - `worker/tests/test_structured_logger.py` — 1000 行
- **根因**: 长期增量追加用例，未按场景拆分文件；单文件混了多个被测单元的用例
- **影响**: 定位/审阅成本高；改一处要翻大文件；并行跑 pytest 时单文件成为粒度上限
- **修复方案**: 每个文件按被测场景拆成同目录下多个 `test_<模块>_<场景>.py`，只搬测试不改断言；先拆行数最大的 `test_scheduler.py`
- **验证标准**: 拆分后各文件 < 1000 行；`uv run --no-sync pytest <目录> -n 4 -q` 用例总数与拆分前一致、全绿
- **何时修**: 按行数降序，下次改动对应模块时顺带拆该文件

---

## TD-438: 两组重复钩子待合并 (🔧 待修)

- **状态**: 🔧 待修
- **优先级**: P3（不影响功能，纯去重）
- **登记时间**: 2026-12-26
- **来源**: 文档/规则清洗时核对 `scripts/hooks/` 清单，发现两组钩子职责重叠
- **症状**: 两组钩子各守一半重叠判据：
  - `check_3step_evidence.py`（302 行）vs `check_evidence_completeness.py`（252 行）— 都在校验证据链完整性
  - `check_big_change_hook.py`（118 行）vs `check_spec_context.py`（355 行）— 都在校验大改动是否带 spec/context
- **根因**: 不同时期各自加钩子，后来者未合并前者判据
- **影响**: 同一改动被两套规则各判一次，口径不一致时结论互相打脸；维护要改两处
- **修复方案**: 每组保留判据更全的那个（证据组取 `check_3step_evidence`、spec 组取 `check_spec_context`），把另一组的独有判据并进去后删掉被合并的钩子，同步改 `.pre-commit-config.yaml` / `gaf_governance_batch.py` CHECKS
- **验证标准**: 两组各只剩 1 个钩子；门禁总数与合并前一致（被并判据不丢）；pre-commit 热路径全绿
- **何时修**: 下次改门禁配置时顺带合并

---

## 核对记录: LLM 配置对照 magpie 上游文档 (已对齐, 非债务)

- **核对时间**: 2026-12-26
- **来源**: 用户 2026-12-26「配置LLM这块两个项目也参考magpie的GitHub改吧」
- **结论**: 本仓与 rolecard-agent 都已对齐上游 `docs/integrating.md` §1「Talk to the gateway」，无需改动。逐条对照：端口读 `settings.json` 的 `port`、缺省 3425；`GET /api/hello` 探活 ≤1s 且失败静默降级；`XDG_CONFIG_HOME/magpie` 优先、否则 `~/.config/magpie`（不用 `%APPDATA%`）；该文件只读；key 预填 `magpie-<应用名>`；网关作为**新增一档**供应商、不替换用户原有供应商；base 归一到 `/v1` 并砍掉六种精确后缀；免费路由 `group/cheap-first` 当普通模型名用、不抬 `max_tokens`。
- **实测**: 本机网关在线（`/api/hello` 回 `{"name":"magpie","version":"0.1.7463"}`）；`/v1/models` 返 14 条，首条 `group/cheap-first` 带 `display_name` / `context_window:512000` / `max_output_tokens:128000` / `reasoning_levels` / `modalities`，两个项目读的字段都在；`group/cheap-first` 在 `max_tokens=4096` 下回 200。
- **刻意未跟的上游新面**（不是欠债，是取舍）：`?kind=image,video,…` 分类、`?format=text`、`/v1/models/{id}`、`X-Magpie-Session` / `X-Magpie-Account`、`/v1/magpie/*`（route/quotas/usage/limit）、`/v1/magpie/native/<provider>/<path>`、`POST /v1/magpie/usage/requests`、推理档位（`reasoning_levels`）。理由：两个项目只发 chat 请求、不做多模态与用量台账；要扩时按上游文档加，别自己发明字段。
- **再核时机**: 上游 `docs/integrating.md` 的 §1 有改动时（尤其新增必填 header 或改动探活形状）。

---
