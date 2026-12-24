---
summary: 活跃技术债务清单 — 🔧 待修/待办/待决 和 🚧 进行中 条目 (完整详情)
applies_to: [project]
last_updated: "2026-12-26 (新增 TD-441/442, TD-439 已解决待归档; 现 8 条活跃: TD-426/427/437/438/439/440/441/442)"
---

# Active Tech Debts (待修 / 进行中)

> Only active tech debts listed here. Closed/WONTFIX entries moved to `fixed.md` or `wontfix.md`.
>
> 本文件只包含真正活跃的技术债务（🔧 待修/待办/待决 和 🚧 进行中）。
> 已关闭条目（✅ FIXED / ❌ WONTFIX / ❌ INVALIDATED / ❌ EVALUATED）已迁移到 `fixed.md` 或 `wontfix.md`。
>
> **状态**: 🔧 7 项待办 (TD-426/427/437/438/440/441/442) + ✅ 1 项已解决待归档 (TD-439)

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
## TD-439: 出站 LLM 请求未绕系统代理 (✅ 已解决, 待归档)

- **状态**: ✅ 已解决（就地标记，等本轮提交后随归档脚本迁到 `fixed-tech-debt.md`；条目保留在原位，便于与下面的登记对照）
- **优先级**: P2（本机网关 + 系统代理并存时会整路失败）
- **登记时间**: 2026-12-26
- **来源**: 对照 magpie 上游 `docs/integrating.md` 核对 LLM 出站路径
- **症状**: `gaf_ai/qa_llm_client.py` 的两发 `requests.post` 都吃 `HTTP_PROXY` / `HTTPS_PROXY`。本机网关是 `127.0.0.1:3425`，机器上开了代理时这一发会被送进代理，网关回连不上或 502，报错却是"模型不可用"，看不出是代理的锅。
- **根因**: 出站没有统一的会话构造，每个调用点自己 `requests.post`，漏了 `trust_env=False`
- **影响**: 用量与降级原因都会误导排查；rolecard-agent 侧已有 `base/outbound.py` 收口，本仓没有
- **修复方案（已执行）**: 四处 `requests.*` 直接加 `trust_env=False`，不另建会话层 —— 调用点只有四处，`requests` 的 `trust_env` 就是为这件事准备的；再包一层 Session 只是多一个文件。`gaf_ai/qa_llm_client.py` 两发 `requests.post`（`chat` / `stream_chat`）、`settings/views.py` 探活与拉目录两发 `requests.get`。设置页那两发同时补上 `Authorization: Bearer magpie-gaf`（取自 `gaf_ai.magpie_gateway.MAGPIE_APP_KEY`），探活与跑模型那一发在用量页归到同一笔。
- **验证标准（已核）**: 新增 `backend/settings/tests/test_llm_provider.py::TestMagpieSettingsPath::test_probe_and_catalog_skip_system_proxy` 断言两发都带 `trust_env=False` 与 `Bearer magpie-gaf`
- **不做**: `backend/accounts/oauth_views.py` 的 4 处 `requests.*` 是真公网 OAuth，走系统代理是用户想要的，不动
- **何时修**: 已修

---

## TD-440: 模型目录下拉一次拉全就覆盖用户已选项 (🔧 待修)

- **状态**: 🔧 待修
- **优先级**: P3（体验问题，不丢配置）
- **登记时间**: 2026-12-26
- **来源**: 同上，对照上游 `GET /v1/models` 形状时核对前端消费方式
- **症状**: `frontend` 的 AI 配置页拿到目录后整段替换 `available_models`。用户手填过一个网关没报的模型名（或临时换了上游），只要目录刷新，下拉里就没有那一项了。
- **根因**: 目录被当成唯一事实源，没把当前已选值并进候选
- **影响**: 用户以为配置被清了；实际 DB 还在，但界面上选不回去
- **修复方案**: 合并而非替换——`available_models = union(目录, [当前值])`；当前值不在目录里时给它加一个"自定义"标记
- **验证标准**: 手填一个目录里没有的模型名 → 刷新目录 → 下拉仍能选中它
- **何时修**: 下次改 AI 配置页时

---

## TD-441: 无 Anthropic / Gemini 客户端 — 非 OpenAI 协议的端点会被当 OpenAI 发 (🔧 待修)

- **状态**: 🔧 待修
- **优先级**: P3（本项目只发 chat 请求，OpenAI 兼容已覆盖；接 Anthropic / Gemini 是扩面不是修 bug）
- **登记时间**: 2026-12-26
- **来源**: 对照 magpie 上游 `docs/integrating.md` 的协议面核对时发现：网关除 `/v1/chat/completions` 外还提供 `/v1/messages`、`/v1/messages/count_tokens`、`/v1beta/models/{model}:generateContent`
- **症状**: 全仓只有 `gaf_ai/qa_llm_client.OpenAIClient` 与 LangChain 的 `ChatOpenAI` 两个客户端，都只会发 OpenAI 的 `/chat/completions`。`qa_llm_client` 的 base 归一表虽然会剥掉 `/messages`、`/messages/count_tokens`、`:generateContent` 这些精确后缀，但剥完得到的 base 没有任何对应客户端能发出去 —— 用户把 Anthropic 端点粘进来，请求会被当 OpenAI 协议发，网关回 400/404，报错看起来像"模型名不对"
- **根因**: 只实现了 OpenAI 兼容协议；归一表是字符串处理，它认得出后缀不等于有客户端能发
- **影响**: 配 Anthropic / Gemini 原生端点必然失败，且失败原因指向错的地方（模型名/鉴权），排查会绕远
- **接入方式（要做时照这个）**: ① 加 `AnthropicClient`（`POST {base}/v1/messages`，`x-api-key` + `anthropic-version` 头，响应取 `content[0].text`）与 `GeminiClient`（`POST {base}/v1beta/models/{model}:generateContent`，响应取 `candidates[0].content.parts[0].text`）；② **两家的 base 都不带 `/v1`**，与 OpenAI 不同，归一表要按 provider 分档而不是一套剥法；③ 注册进 `LLMRouter` 时按 provider 选客户端，`llm_adapter` 侧用对应的 LangChain 类；④ `settings/views.py` 的目录请求对这两家要换端点（`/v1/models` 是 OpenAI 形状）
- **当前不做的理由**: 本项目只发 chat 请求，OpenAI 兼容协议已覆盖它要调的所有模型（含本机网关的路由分组）；单机自用没有 Anthropic / Gemini 订阅，加了就是无人验证的死代码。真要接，走网关的 OpenAI 兼容面即可，不必自己实现两套协议
- **验证标准**: 接之前先用真实 Anthropic / Gemini 凭据各跑通一次非流式 + 流式，再谈合入
- **何时修**: 有真实订阅且确实要走原生端点时

---

## TD-442: `context_window` / `max_output_tokens` 拉而未用 — 长文会被硬截断 (🔧 待修)

- **状态**: 🔧 待修
- **优先级**: P2（不报错，静默截断输出）
- **登记时间**: 2026-12-26
- **来源**: 同 TD-441，核对模型目录字段的实际消费方时发现
- **症状**: 设置页目录已经收下这两格（`settings/views.py` 的 `_magpie_model_row`，随 `catalog` 一起回前端），但前端只用它们拼下拉副标题（`AiConfigPage.tsx` 的 `magpieHint` 显示"xxK 上下文"）。`max_output_tokens` 进了 API 契约却没有任何请求消费它：`gaf_ai/agent/llm_adapter.py` 三级都写死 `max_tokens=1024`，`gaf_ai/qa_llm_client` 的 `chat` / `stream_chat` 只吃调用方传进来的 `max_tokens`，自己不去读目录
- **根因**: 目录字段先按"显示给人看"接入，没接到请求侧；请求侧的 `max_tokens` 是从前的固定值，没跟着目录升级
- **影响**: 长文场景（生成 pipeline、长报告）输出被硬截到 1024 token，且不报错 —— 用户看到的是"答到一半没了"。反过来，小输出上限的模型（如 8K）也可能被 4096 的默认值顶到 400
- **修复方案**: ① `LLMConfig` 的 `default_model` 选中项带上 `max_output_tokens`（前端保存时把当前选中项的这两个数一并写进 payload，或后端按 `available_models` 反查缓存）；② `llm_adapter` 的 `max_tokens` 改成 `min(配置值 or 缺省, 模型上限)`；③ `qa_llm_client.chat` 的 `max_tokens` 缺省值从写死改成"调用方不传就按模型上限"；④ 上下文超限的报错要能区分"截断"与"拒绝"
- **验证标准**: 选一个 `max_output_tokens` 很小的模型 → 请求体里的 `max_tokens` 不超过它；选长文模型 → 不再被 1024 截断
- **何时修**: 下次动 AI 配置页或 Agent 请求参数时

---

## 核对记录: LLM 配置对照 magpie 上游文档 (2026-12-26 首核, 2026-12-26 补核)

- **核对时间**: 2026-12-26 两轮
- **来源**: 用户 2026-12-26「配置LLM这块两个项目也参考magpie的GitHub改吧」
- **首核结论（已过期，保留作对照）**: 曾判"已完全对齐、无需改动"。**该结论不成立** —— 只比对了设置页那一路，漏了真正跑模型的那一路，见下面两条真缺陷。
- **补核发现并已修**:
  - 空 key 兜底一律 `not-needed`：设置页目录请求报 `Bearer magpie-gaf`（记作 `gaf`），跑模型那一发报 `not-needed`，同一应用在用量页分成两笔。修法：端口/路径/应用名收进 `gaf_ai/magpie_gateway.py` 单处定义，`magpie_api_key()` 按端点决定空 key 兜底（`gaf_ai/agent/llm_adapter.py`、`gaf_ai/llm_service.py` 两路都改走它）。
  - 探活只校验 `name`：任何回 `{"name":"magpie"}` 的占位服务都被当网关，到拉目录才炸。修法：`name` 与 `version` 都要有。
- **仍未跟的上游面**（记在 TD-439/440 与下面"刻意未跟"里，不是遗漏）：
- **上游逐条对齐情况**: 端口读 `settings.json` 的 `port`、缺省 3425；`GET /api/hello` 探活 ≤1s 且失败静默降级；`XDG_CONFIG_HOME/magpie` 优先、否则 `~/.config/magpie`（不用 `%APPDATA%`）；该文件只读；key 预填 `magpie-<应用名>`；网关作为**新增一档**供应商、不替换用户原有供应商；base 归一到 `/v1` 并砍掉精确后缀；免费路由 `group/cheap-first` 当普通模型名用、不抬 `max_tokens`。
- **实测**: 本机网关在线（`/api/hello` 回 `{"name":"magpie","version":"0.1.7463"}`）；`/v1/models` 返 14 条，首条 `group/cheap-first` 带 `display_name` / `context_window:512000` / `max_output_tokens:128000` / `reasoning_levels` / `modalities`，两个项目读的字段都在；`group/cheap-first` 在 `max_tokens=4096` 下回 200。
- **刻意未跟的上游新面**（不是欠债，是取舍）：`?kind=image,video,…` 分类（rolecard 侧按用途分档，另记）、`?format=text`、`/v1/models/{id}`、`X-Magpie-Session` / `X-Magpie-Account`、`/v1/magpie/*`（route/quotas/usage/limit）、`/v1/magpie/native/<provider>/<path>`、`POST /v1/magpie/usage/requests`、推理档位（`reasoning_levels`）。理由：两个项目只发 chat 请求、不做多模态与用量台账；要扩时按上游文档加，别自己发明字段。

---

## 核对记录: CI 与本地门禁的职责重划 (2026-12-26)

- **来源**: 用户 2026-12-26「有些冗余, 过时的钩子和CI, 测试都删了…有些github自动触发的冗余流程也不要了」
- **事实**: `.github/workflows/ci.yml` 的 backend job 从建仓起就没跑完过 —— `submodules: true` 要克隆私有子模块 `dev-skills`, 它引用的 `secrets.DEV_SKILLS_TOKEN` 从未配置（`gh secret list` 为空）, checkout 直接 fatal, 后端四步全部 skipped。同时 frontend job 的 `npm run lint` 有 3 个真实错误（`passwordStrength.ts` 两处 `any`、`LiveAnnotationTab.tsx` 一处无用赋值）, 本机复现同样是红。**结论: 这份 CI 一个月内没有产出过任何信号, 只剩每次 push 烧掉一次 runner。**
- **已改**:
  1. 修掉那 3 个 lint 错误（`any` 换成上游导出的 `ZxcvbnResult`; `templateBase64` 改声明无初值）。
  2. `gate-manifest.json` 补三步前端判据（`frontend-lint` / `frontend-test` / `frontend-build`, 均 `mode: full` 且 `cwd: frontend`）—— 此前前端质量只存在于那份从没跑通的 CI 里, 本地零覆盖。
  3. `ci.yml` 重写: 触发只剩 `workflow_dispatch`; 删 backend 的 `submodules` 与 `DEV_SKILLS_TOKEN`（拿不到私有仓权限, 这条路本机无解）; job 收窄为 `cold-install`（干净 Windows 从零装依赖 + `compileall` + `import backend, worker` 冒烟）与 `frontend`（`npm ci` + `lint` + `build`）。本地门禁已覆盖的 pytest / vitest 不再在 CI 重复。
  4. `docs/architecture/cross-cutting/pre-commit-stages.md` §4 同步: 兜底从「CI 的 backend/frontend job」改成「本地 `gate.py --full` 的 `frontend-lint` / `frontend-build` 步」, 并写明 CI 为何不再产出信号。
- **验证**: `gate.py --manifest gate-manifest.json --full` 六步全过; `npx eslint . --quiet` 零错误; `npx tsc -b` 零错误; `scripts/tests/` 605 passed。
- **刻意不动**: `.pre-commit-config.yaml` 的三组钩子（commit 热路径 + pre-push 重活）职责已分工清楚; TD-438 记的两组重复钩子仍在待办里, 不在本轮。
