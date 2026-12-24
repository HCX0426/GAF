---
summary: 活跃技术债务清单 — 🔧 待修/待办/待决 和 🚧 进行中 条目 (完整详情)
applies_to: [project]
last_updated: "2026-12-22 (TD-428 闭环: weekly-report 改用 localdate())"
---

# Active Tech Debts (待修 / 进行中)

> Only active tech debts listed here. Closed/WONTFIX entries moved to `fixed.md` or `wontfix.md`.
>
> 本文件只包含真正活跃的技术债务（🔧 待修/待办/待决 和 🚧 进行中）。
> 已关闭条目（✅ FIXED / ❌ WONTFIX / ❌ INVALIDATED / ❌ EVALUATED）已迁移到 `fixed.md` 或 `wontfix.md`。
>
> **状态**: 🔧 4 项待修 (TD-426/427 2026-09-05, TD-429 覆盖率阈值未生效, TD-432 magpie 接入口径)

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

## TD-429: 覆盖率阈值配了但没进门禁，等于没生效 (🔧 待修)

- **状态**: 🔧 待修
- **优先级**: P2
- **登记时间**: 2026-12-24
- **来源**: 通用层审计发现「文档声称的机制脚本里没有」时顺带查出
- **症状**: `pyproject.toml` 写了 `fail_under = 30`，`frontend/vitest.config.ts` 写了 lines=40
  等四项阈值，`testing-conventions.md` 也写「覆盖率不达标 = commit 失败」——但
  `gate-manifest.json` 的 4 个步骤没有一个带 `--cov`，pre-commit 不跑，
  `.github/workflows/ci.yml` 的三条 pytest 也不带；`pytest-cov` 根本不在依赖里。
  也就是说覆盖率从 CI 到本地全程无人测量，阈值恒真。
- **根因**: 阈值与文档先落地，测量环节后补时漏了——典型「搬一半」，是最安静的死法
  （配置看着存在、实际空转）
- **影响**: 覆盖率只会跌不会涨，没人知道真实水位；`fail_under=30` 给人「有守门」的错觉
- **修复方案**: 二选一，需先量出现状再定——
  ① 接进门禁：加 `pytest-cov` 依赖，`backend-pytest` 步骤改 `--cov=backend --cov-report=json`，
  再接通用层 `dev-skills/scripts/coverage_checks.py`（`floor` + `diff` 两把尺子，
  只靠全局 `fail_under` 挡不住「单个文件烂到底、其余都很高」），需新建 `coverage-checks.json`；
  ② 明确不接：删掉 `pyproject.toml` 的 `fail_under` 与 vitest 的四项阈值，
  让配置不再暗示有门禁，`testing-conventions.md` §6 只留手动跑法
- **验证标准**: 选 ① 时 `gate.py --full` 里能看到覆盖率步骤、故意降覆盖会判红；
  选 ② 时 `rg -n 'fail_under' pyproject.toml` 为空且文档不再声称「不达标即 commit 失败」
- **何时修**: 用户决定方向后；优先级 P2（当前不阻塞开发，但会持续误导读数）

---

## TD-432: magpie 网关接入未对齐官方 integrating.md 的三条（XDG_CONFIG_HOME / 只读 settings.json / 目录字段透传） (🔧 待修)

- **状态**: 🔧 待修
- **优先级**: P2
- **登记时间**: 2026-12-25
- **来源**: 用户要求「配置 LLM 这块两个项目也参考 magpie 的 GitHub 改」。实读官方文档
  `docs/integrating.md` §1「Talk to the gateway」（https://github.com/yetone/magpie/blob/main/docs/integrating.md ）后逐条比对
- **已符合的**（不要动）: `backend/settings/views.py` 的 `_magpie_base_url()` 读
  `settings.json` 的 `port`、缺省 3425；`magpie_models_view()` 先 `GET /api/hello`
  校验 `name == "magpie"` 再 `GET /v1/models`；请求带 `Bearer magpie-gaf` 让 Usage 按应用名记账；
  任何一步失败返回 `available=false` 而非报错。这四点与文档一致
- **症状**: ① `_magpie_base_url()` 只拼 `Path.home()/".config"`，文档要求的
  `$XDG_CONFIG_HOME/magpie/settings.json` 没走；② `magpie_models_view()` 只取 `id`，
  文档给的 `display_name` / `context_window` / `max_output_tokens` / `supported_reasoning_levels`
  全丢了，用户选模型时看不到上下文长度；③ 文档「Read that file, never write it」这条约束
  在代码与文档里都没有落成显式规矩，后人容易去写 magpie 的配置
- **根因**: 接入时按「先跑起来」做的最小实现，只补了必需的端口与模型 id，文档里
  「可选但对用户有用」的字段与路径口径没跟上
- **影响**: 设了 `XDG_CONFIG_HOME` 的机器读不到真实端口（退回 3425，端口被改过就连不上）；
  模型下拉只有裸 id，看不出上下文长度；「只读」没有文字约束，存在被后来人违反的风险
- **修复方案**:
  ① 抽一个 `magpie_settings_path()`：`XDG_CONFIG_HOME` 有值 → `$XDG_CONFIG_HOME/magpie/settings.json`，
     否则 `~/.config/magpie/settings.json`（Windows 上 `.config` 就在用户目录下，**不要**改用 `%APPDATA%`）。
     `_magpie_base_url()` 改为调它
  ② `magpie_models_view()` 的模型项从 `id` 扩成
     `{"id", "display_name", "context_window", "max_output_tokens", "owned_by", "reasoning"}`，
     前端 `AiConfigPage.tsx` 的下拉副标题显示 `display_name` 与上下文长度；
     **不新增页面、不新增门禁步骤**
  ③ 在 `docs/standards/backend-conventions.md` 加一条：magpie 的 `settings.json` 只读不写，
     路径解析统一走 `magpie_settings_path()`，禁止各处自己拼 `Path.home()/".config"`
- **验证标准**: `XDG_CONFIG_HOME` 指到临时目录并写入 `port: 9999` 时 `_magpie_base_url()` 返回 9999；
  未设该变量时回落到 `~/.config`；`rg -n 'magpie.*settings\.json' backend/` 里除
  `magpie_settings_path()` 外无第二处拼接；前端 magpie 档下拉能看到上下文长度
- **何时修**: 下一个 settings 相关 spec 一并做；优先级 P2（不阻塞使用，影响端口改过与选模型两类机器）
