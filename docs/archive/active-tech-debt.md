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
> **状态**: 🔧 4 项待修 (TD-424 2026-09-01, TD-426/427 2026-09-05, TD-429 覆盖率阈值未生效)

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

## TD-424: 对外 API Key 管理无鉴权消费点（僵尸 CRUD） (🔧 待修)

- **状态**: 🔧 待修
- **优先级**: P2
- **登记时间**: 2026-09-01
- **来源**: 2026-09-01 用户审查"系统 API Key 管理与 AI 模块是否冗余"——评估确认与 `LLMConfig` 用途不同（**不冗余**），但发现 `APIKey` 无生产消费点
- **症状**: `accounts.APIKey`（[models.py](backend/accounts/models.py#L248)）+ `/system/api-keys` 页面提供完整 CRUD（key_hash/权限/IP 白名单/调用计数/过期），但全仓无任何 middleware / authentication backend / 业务代码消费该密钥做鉴权
- **根因**: 早期规划"对外 API 开放"能力未完成，CRUD 先行、鉴权接入未落地
- **影响**: 用户可在界面创建 API key 但无法用其调用任何接口（功能形同虚设）；与 AI 模块 `LLMConfig.api_key` 概念混淆（两者都叫 API Key 但用途不同：对外密钥 vs LLM 服务商密钥）
- **修复方案**: 已实现 `accounts.APIKeyAuthentication`（[authentication.py](backend/accounts/authentication.py)）— sha256 key_hash 校验 + is_active + 过期 + IP 白名单 + call_count 递增，8 项测试通过；按"暂不对外开放"决策，**尚未接入任何公开端点**
- **验证标准**: 接入端点后，用创建的 API key 能调用受保护接口且 call_count 递增; 当前鉴权后端单测 8 项通过
- **何时修**: 对外 API 有开放需求时，把 `APIKeyAuthentication` 加入目标视图的 `authentication_classes`（2026-09-01 已实现功能代码）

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

## TD-430: LLM 首选层欠费 402，但降级链静默吞掉、界面无信号 (✅ 已修)

- **状态**: ✅ 已修
- **优先级**: P1
- **登记时间**: 2026-12-24
- **来源**: 按用户要求「配置 LLM 参考 magpie 的 GitHub 改」做本机实测时撞见
- **症状**: 首选层（siliconflow）实测返回 `402 Payment Required`（账号已欠费），
  调用自动降到下一档并正常返回 `PONG`，但从 GAF 侧**看不到任何降级痕迹**——
  界面上与「首选层健康」完全一样。用户以为在用 A，实际在用 B。
- **根因**: 4 级降级链 `preferred(DB LLMConfig) → backup → local → offline` 是纯 try/except，
  降级路径不留痕、不计数、不告警；`402` 与「网络抖动」在代码里是同一类异常
  （都只是「这一档失败了」），而两者需要的处置完全不同（一个要充值，一个要重试）。
- **影响**: 付费额度耗尽、key 失效、模型下线这几种「不会自己好」的故障，
  会以「一切正常」的外观长期存在；账单恢复后也无人知道该切回去。
- **修复方案**: 降级链加一层可观测，不新增机制——
  ① 每次降级记一条结构化日志（`from_level/to_level/reason/status_code`），
     按 `reason` 分档：`auth(401/403)`、`quota(402/429)`、`transport(timeout/conn)`；
  ② `quota` 与 `auth` 记入现有健康检查的读数，服务页该行标黄并给一句话处置
     （「首选层已欠费，当前走本机网关」）；
  ③ 首选层恢复后首次成功即记一条「已切回」，让人知道什么时候不用再操心。
- **验证标准**: 把首选层 key 改成必然 402 的假值，跑一次对话——服务页出现黄色降级提示，
  日志里 `reason=quota` 而非泛化的异常；改回可用 key 后再跑一次，出现「已切回」。
- **何时修**: 与 TD-431 同批做（两者都改 LLM 配置面，合成一次改动）。
- **实施记录**:
  - `backend/gaf_ai/base_client.py`：`LLMAPIError` 带出 `status_code` / `reason`；
    新增 `classify_llm_failure()` 按 401/403 → `auth`、402/429 → `quota`、
    超时/连接 → `transport` 分档。
  - `backend/gaf_ai/qa_llm_client.py`：4 处 `except` 改抛带结构化字段的 `LLMAPIError`，
    降级链不再只能看到「这一档失败了」。
  - `backend/gaf_ai/llm_router.py`：`_record_degradation()` 每降一档记一条
    `from_level/to_level/reason/status_code`；`_note_success()` 在首选层恢复后
    首次成功记一条「已切回」（只记一次）。`chat()` 与 `stream_chat()` 共用同一路径。
  - `backend/gaf_ai/llm_service.py`：`get_router_info()` 增 `last_degradation` /
    `needs_action` / `action_hint`；只有 `quota` 与 `auth` 需要人工处置。
  - `backend/monitors/views.py`：`_llm_service_row()` 把 LLM 链作为服务页的一行；
    `needs_action` 时 `degraded=true`。
  - 前端：`ServicesPage.tsx` 对 `degraded` 行标黄 + 「已降级 X → Y」标签 + 处置文案
    （不标红——调用其实还在正常返回）。
  - 验证：`test_llm.py` 新增 7 条（结构化字段 / 原因分档 / 后备层继续降档 /
    恢复记一次 / 无降级时不记 / stream 同样留痕 / action_hint），
    `test_services_api.py` 服务数 5 → 6。

---

## TD-431: LLM 端点配置散在 .env 四个前缀里，本机网关要手填五处 (✅ 已修)

- **状态**: ✅ 已修
- **优先级**: P2
- **登记时间**: 2026-12-24
- **来源**: 用户要求「两个项目都参考 magpie 的 GitHub 改 LLM 配置」后的对照
- **症状**: 接一个 OpenAI 兼容端点要在 `.env` 里手填 `LLM_LOCAL_BASE_URL` /
  `LLM_LOCAL_API_KEY` / `LLM_LOCAL_PROVIDER` / `LLM_LOCAL_MODEL` 四行，且要先想清楚
  自己填的是哪一档（preferred / backup / local）。端点的 `…/v1` 后缀也必须写对，
  多写一段路径会被拼成 `…/v1/chat/completions/v1/chat/completions`。
- **根因**: 分档是按「可靠性等级」设计的（首选/备份/兜底），但实际使用里
  更常见的是「同一类端点，换一个 URL」——分档与端点身份被绑成了一件事，
  于是加一个端点等于占掉一个可靠性等级。
- **影响**: 换端点成本高、容易填错档位；本机网关这种「最该被默认打开」的档
  反而因为要抄 key 而没人配。
- **修复方案**: 对齐 magpie 的官方集成文档
  （`yetone/magpie` 的 `docs/integrating.md`），只借它**已写进文档的三条约定**，
  不抄网关实现——
  ① **端点归一**：`LLM_*_BASE_URL` 允许整条端点（`…/v1/chat/completions`、
     `…/v1/responses`）或 base（`…/v1`），一律归一到 base；
  ② **发现而非写死**：本机 `127.0.0.1` 端点先 `GET /api/hello` 认一下是不是 magpie，
     是就从 `/v1/models` 拉模型列表供选，不在代码里内置模型名表；
     端口读 `~/.config/magpie/settings.json` 的 `port` 字段，**没有该字段就用 3425**
     （本机实测：`settings.json` 里没有 `port`，网关确实在 3425）；
  ③ **自己的名字**：请求带 `Authorization: Bearer magpie-gaf`，Usage 里按 `gaf` 记账。
     **不需要**读 `caller-keys.json`——那份文件是跨机共享才用的，本机网关接受任意 key。
  另：magpie 找不到时照常走自己的供应商，不把它设成唯一出口（同一份文档的
  「Keep the user's providers」）。
- **验证标准**: `.env` 里只写 `LLM_LOCAL_BASE_URL=http://127.0.0.1:3425/v1` +
  `LLM_LOCAL_API_KEY=magpie-gaf` 两行即可跑通对话；写成整条 `…/v1/chat/completions` 同样跑通；
  magpie 关掉时降级链按原样走 backup/local，不报「找不到网关」。
- **何时修**: 与 TD-430 同批。**契约字段不动**——`gate.py` 的声明式字段与本条无关，
  改的是 GAF 自己的 `.env` 解析层。
- **实施记录**:
  - `backend/gaf_ai/qa_llm_client.py`：新增 `normalize_llm_base_url()`（纯字符串，
    无网络），只剥 `/v1/chat/completions`、`/v1/responses`、`/v1/completions`
    三个精确后缀，其余路径一字不动；`OpenAIClient.__init__` 改为先归一后校验。
  - `backend/gaf_ai/agent/llm_adapter.py`：三处 `ChatOpenAI(base_url=...)` 同样过归一。
  - `backend/settings/views.py` + `urls.py`：`GET /api/v2/settings/llm/magpie-models/`
    先 `GET /api/hello` 认 `name=="magpie"`，再带 `Bearer magpie-gaf` 拉 `/v1/models`；
    端口读 `~/.config/magpie/settings.json` 的 `port`，缺失或坏文件退回 3425。
    任何失败返回 `available=false` + 200，前端退回手动输入，不阻塞保存。
  - 前端：`AiConfigPage.tsx` 的 `PROVIDER_PRESETS` 加 `magpie` 一条（与 openai/ollama 等并列，
    **不替换用户自己的供应商**）；选中时自动填 `magpie-gaf` 并现拉模型列表；
    拉不到就保留原 tags 输入框。i18n 四种语言各补两条文案。
  - 验证：`test_qa_llm_client.py` 新增 7 条（剥三后缀 / 自定义路径不动 / 去尾斜杠 /
    客户端构造后 `base_url` 已归一 / 402→quota / 401→auth / 超时→transport）；
    `test_llm_provider.py` 新增 3 条端点用例（可用 / 端口无人 / 端口被非 magpie 占用）。

---

> 2026-08-26 迁移记录：
> - TD-395/396/397/398/399 → fixed（spec-2026-08-26 闭环，commit - 等；TD-396 由 2026-08-26 连续 10 次执行全 success 终确）
> - TD-400 → fixed（loop rotation 实现 + 关闭，commit - / -）
> - TD-401 → fixed（18 vitest 用例，commit -）
> - TD-402 → fixed（链执行器可靠性 5 项，commit -）
> - TD-403 → fixed（伪失败确认：tasks 全量 215 passed --create-db 干净库，判定为并发 create-db 重建窗口假象）
> - TD-404 → fixed（前端 tsc 归零：NodePropertyPanel TS1117 重复键 + test TS6133 未用导入）
> - TD-405 → fixed（doc_health P1=0：docs-index.md 补 last_manual_edit）
> **Note**: TD 状态迁移 (✅ FIXED → fixed-tech-debt.md) 按 §4.5 执行。
> - TD-406 → fixed（策略页恢复流程摘要改为随配置动态拼接，commit -）
> - TD-407 → fixed（TaskExecutionSerializer 增 task_name/agent_hostname + 执行列表渲染名称，commit -）
> - TD-408 → fixed（backend ruff 79 条归零，commit -）
> - TD-409 → fixed（frontend eslint 165 条归零：compiler 规则降级 warn + 31 真实问题修复，commit -）
> - TD-410 → fixed（agent ruff 276 条归零，commit -）
> - TD-411 → fixed（frontend prettier 全仓 272 文件格式收敛，commit -）
> - TD-412 → fixed（N105 出清 + N201 行修复，check-cap 35 ≤ 35，2026-08-28）
> - TD-414 → fixed（N209/N210/N211 补 yn-matrices 条目，doc_health 0，2026-08-28）
> - TD-413 → fixed（SKILL.md 27.6KB→18.3KB 瘦身，9 处冗余外迁/压缩，2026-08-28）

---

> 2026-08-29 迁移记录:
> - TD-415 → fixed（log_rotation 跨天自愈 + 测试，见 fixed.md）
> - TD-416 → fixed（消息帧日志写入，commit 2fcff72，7+1 测试）
> - TD-417 → fixed（应用日志文件数据源收口，commit 2fcff72）
> - TD-418 → fixed（审计双入口收敛，commit d484c39/2fcff72）
> - TD-419 → fixed（服务管理 e2e + AI 调试文档，spec P4/P5）
> - TD-420 → fixed（MonitorRule.rule_kind 拆分，见 fixed.md）
> - TD-421 → fixed（通知链路打点 + chain-health，见 fixed.md）
