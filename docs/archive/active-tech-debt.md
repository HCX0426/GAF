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
> **状态**: 🔧 4 项待办 (TD-426/427/435/436)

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

## TD-436: 模块化只落了一半 — 模块 README 缺「不管什么」, 缺模块根索引 (🔧 待办)

- **状态**: 🔧 待办
- **优先级**: P2（直接决定「一个子代理改一个模块」能不能并行跑起来）
- **登记时间**: 2026-12-25
- **来源**: 用户 2026-12-25「能不能之后对两个项目开始模块化，这样加载、优化，一个子代理改一个模块，这样比较快吧」
- **症状**: 后端 21 个模块目录里 19 个已有 `README.md`（缺 `certs`、`config`），节名是 `入口/职责/依赖/接口/数据模型/测试` —— 与通用层约定的五节有两处偏离：① 少了「**不管什么**」一节（`rg -c 不管 backend/*/README.md` 零命中），而这一节是范围蔓延的唯一护栏；② 多了「数据模型」，与「接口」里的签名重复表述。另外模块数已达 19，超过通用层「≥6 就在模块根放薄索引」的门槛，但 `backend/` 下没有那份索引表。
- **根因**: 这些 README 是逐个模块随手补的，没有统一模板；当时也没打算按模块分派子代理，所以「读一份就能开工」不是验收条件
- **影响**: 并行分派时子代理拿不到边界，「不管什么」缺失导致同一份职责被两个模块各写一遍；没有索引就要先 `ls` 21 个目录才知道有哪些模块、入口在哪、跑哪条测试，每个子代理都重复付这份成本
- **修复方案**: ① 19 份 README 各补一节「## 不管什么」，写清楚不归本模块的两三条（从既有边界实测得出，不凭印象）；「数据模型」并入「接口」，不单列；② `backend/README.md` 建薄索引：一张 `模块 | 一句话职责 | 入口 | 测试` 表 + 新增模块检查清单，**不复述任何模块细节**；③ 补齐 `certs`、`config` 两份 README；④ 索引里登记「改一个模块只读它的 README」这条分派口径，供子代理直接引用。**不做**：不按文件数拆模块，不为拆而拆；不把功能视角（业务流程、时序）写进模块 README，那留在架构总览
- **验证标准**: `backend/` 下每个非工具目录都有 `README.md`；每份都含「不管什么」一节且非空；`backend/README.md` 的表行数与模块目录数一致；抽 3 个模块按 README 独立改一处小改动，改动范围不出该目录
- **何时修**: 下一轮开新功能 spec 前先做（并行分派要靠它，越早越省）

---

## TD-435: LLM 供应商接入只对齐了 magpie 文档的一半 — 推理档与模型类别没透传 (🔧 待修)

- **状态**: 🔧 待修
- **优先级**: P3（不影响现有功能，缺的是「网关那边新东西本项目看不见」）
- **登记时间**: 2026-12-25
- **来源**: 用户 2026-12-25「配置 LLM 这块两个项目也参考 magpie 的 GitHub 改」——要求把上游官方集成文档当唯一口径再对一遍，而不是只看本机网关现在能跑什么
- **症状**: 已经对齐的三件（XDG 路径、`GET /api/hello` 探活、`GET /v1/models` 现拉 + 字段透传）都在 `backend/settings/views.py`。再读官方 `docs/integrating.md` §1「Talk to the gateway」还剩三件没做：
  ① **推理档没透传**：文档说 `/v1/models` 每行带 `supported_reasoning_levels`（`[{"effort":"low"},…]`）与平铺的 `reasoning_levels`，本项目只取了布尔 `reasoning`，界面上只能表达「能开/不能开」，表达不了「能开几档」。② **只拉 chat 一类**：文档说默认列表只含 chat 模型，图像/嵌入/语音要 `?kind=image,video,embedding,rerank,speech,transcription,decision`（或 `?kind=all`）。本项目当前只做 chat，属有意为之，但文档没在代码里留痕，下一个人读代码会以为是漏了。③ **多协议端点没记**：文档给的 base 是「OpenAI 客户端 `…/v1`，Anthropic 与 Gemini 客户端用裸 host」，`qa_llm_client.normalize_llm_base_url` 目前只认 OpenAI 那三个后缀，别的协议的后缀会被原样保留、拼成重复路径。
- **根因**: TD-432/433 当时的目标是「让本机网关能用」，不是「把文档读全」；推理档属于网关侧新字段，本项目的模型配置表单还没有放它的位置
- **影响**: 用户在 magpie 里给某模型只开了 low 档，本项目既看不见也传不了，请求会走网关默认档；想换 Anthropic/Gemini 协议的网关端点只能自己把 URL 裁对
- **修复方案**: ① `_magpie_model_row` 增加 `reasoning_levels`（字符串列表）与 `supported_reasoning_levels`（原形状）两项透传，前端下拉副标题显示「可推理：low/medium/high」；② `?kind=` 的取舍写进 `_magpie_model_row` 上方的 docstring（「只拉 chat，因为本项目只发 chat 请求」），不留无声省略；③ `normalize_llm_base_url` 的后缀表按文档补 `/messages`、`/messages/count_tokens`、`:generateContent` 与 `:streamGenerateContent`，仍只做精确后缀匹配，其余一字不动。**不做** `X-Magpie-Session` / `/v1/magpie/route` / quotas：本项目不消费路由追溯，属网关自己的活
- **验证标准**: `backend/settings/tests/test_llm_provider.py` 补三条：推理档字段透传、缺字段不塞空值、Anthropic/Gemini 后缀归一；`backend/gaf_ai/tests/test_qa_llm_client.py` 的归一化表补两行
- **何时修**: 下一轮碰 LLM 配置时接修（不动则零风险：现有三条对齐已让网关可用）
- **进度（2026-12-25）**: ③ 已落地 —— `normalize_llm_base_url` 的后缀表补了 Anthropic（`/messages`、`/messages/count_tokens`）与 Gemini（`:generateContent`、`:streamGenerateContent`）两族，长后缀在前、一律小写（比较的是 `url.lower()`）。`test_qa_llm_client.py` 的归一化表补了四行。①② 仍待修。
- **免费路由（同批实测，不需要改代码）**: 网关的 `/v1/models` 返回 14 条，其中 `group/cheap-first`（显示名「免费优先」，`owned_by: opencode-zen-free`）就是免费路由，另有 `opencode-zen-free/*-free` 单项。本项目无模型 id 前缀校验、无计费展示，routing group 直接当普通模型名选即可：`_magpie_base_url()` 归一成 `/v1`、列表能拉到它、`POST /v1/chat/completions` 返回 200。**留意** `max_tokens` 上限在 group 的子模型间不一致，请求值过大可能 400 —— 本项目发默认值，未实测到；真要抬先单发一次确认。

---

