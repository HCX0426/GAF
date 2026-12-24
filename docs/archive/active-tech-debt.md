---
summary: 活跃技术债务清单 — 🔧 待修/待办/待决 和 🚧 进行中 条目 (完整详情)
applies_to: [project]
last_updated: "2026-12-25 (TD-432 闭环: magpie 接入对齐官方文档)"
---

# Active Tech Debts (待修 / 进行中)

> Only active tech debts listed here. Closed/WONTFIX entries moved to `fixed.md` or `wontfix.md`.
>
> 本文件只包含真正活跃的技术债务（🔧 待修/待办/待决 和 🚧 进行中）。
> 已关闭条目（✅ FIXED / ❌ WONTFIX / ❌ INVALIDATED / ❌ EVALUATED）已迁移到 `fixed.md` 或 `wontfix.md`。
>
> **状态**: 🔧 3 项待修 (TD-426/427 2026-09-05, TD-433 2026-12-25)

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

---

## TD-433: magpie 接入对齐官方文档的最后两步 — 跑模型那一发没带网关 key（可观测性）

- **状态**: 🔧 待修
- **优先级**: P3（不影响功能，只影响 Usage 页的归因）
- **登记时间**: 2026-12-25
- **来源**: 用户要求「配置 LLM 这块参考 magpie 官方文档改」。对照 `yetone/magpie` 的
  `docs/integrating.md` §1「The key names your app」：本机网关接受任意 key，
  但只有带上 `magpie-<应用名>` 才会在 Usage / Requests / 按 agent 匹配的路由规则里
  记成本应用的名字；不带则按 `User-Agent` 首词记账，SDK 自己的 UA 会被记成那个 SDK。
- **症状**: `settings/views.py` 的模型目录探测与 `test_qa_llm_client.py` 的夹具都带
  `Bearer magpie-gaf`，但用户真正跑问答 / 摘要 / 路由时发出去的那一发是否带同一个 key
  没有断言覆盖 —— 不带就等于把用量记到 SDK 名下。
- **根因**: 供应商档位是用户手填的 base_url + key，magpie 这一档没有把
  `magpie-gaf` 设成缺省 key；`_magpie_model_row()` 与探活是后补的，只覆盖了目录接口。
- **影响**: Usage 页看不到 GAF 的调用；按 agent 分流的网关规则匹配不到 GAF。
  单机自用下不影响功能，只是账目与可观测性缺口。
- **修复方案**: 在供应商目录的 magpie 档把缺省 key 设成 `magpie-gaf`（用户改过则不覆盖）；
  补一条测试断言「跑模型那一发的 Authorization 是 `Bearer magpie-gaf`」。
- **验证标准**: 跑一次问答后，magpie Usage 页出现以 `gaf` 归因的记录；
  新增测试在 `settings/tests/test_llm_provider.py` 或 `gaf_ai/tests/` 里绿。
- **何时修**: 下一轮 LLM 配置对齐时（低优先，单机自用不阻塞）
- **同批已做（2026-12-25）**: 探活与拉目录的超时从 3s 收到 1s（`_MAGPIE_TIMEOUT_S`）。
  这两发都在设置页首屏同步跑，3s 卡顿用户能感觉到。补了
  `test_probe_timeouts_are_under_one_second` 钉住上限。口径见
  `dev-skills/docs/project-integration.md` §6.1 第 4 条。

---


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

