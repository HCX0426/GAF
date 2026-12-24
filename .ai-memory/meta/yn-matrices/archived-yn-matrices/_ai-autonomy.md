---
summary: AI 决策/节奏/入口/推进自决 Y/N 矩阵 — 自决范围/命令超时/节奏/入口/推进/大修改架构视角
applies_to: [ai-decision, command-timeout, task-progression, architecture, reflection]
last_updated: 2026-12-24
source: Split from yn-matrices.md (Phase 4 Task 4.2)
---

## §2 ai-autonomy — AI 决策/节奏/入口/推进

### ⑨ N109 AI 自决范围 Y/N 矩阵（必填，M1.A 闭环加项）

> **触发条件**（任意一条即触发）:
> - 用户问"下一步做啥" / AI 给多个候选让用户选
> - AI 推进遇到分叉点 (选哪个 P1/P2) 想停下等用户
> - 用户原话触发: "以后这种已经有计划的任务，不用问我决定，让ai决定"
> - 反思时发现"计划选择权" 还在用户手里 (N93 变种)

**Y/N 检查表**:
| # | 检查项 | Y/N | 验证命令 |
|:-:|--------|:---:|----------|
| 1 | 任务已在 pending-roadmap.md 列出 (有 ID P-###/A#/C#/M#/U#) | | `grep -E "P-[0-9]+\|A[0-9]\|C[0-9]\|M[0-9]\|U[0-9]" docs/pending-roadmap.md` |
| 2 | 任务在 spec.md §N.M / tasks.md checkbox 列出 | | `grep -E "^- \[ \]" docs/specs/legacy-trae/.../tasks.md` |
| 3 | AI 选 X 不选 Y 有理由 (ROI/依赖/优先级), 已写到 plan | | `cat docs/pending-roadmap.md` 看本轮选 X 理由 |
| 4 | 跨工作区/重写 history/不可逆删除未自决 (仅这 3 类需授权) | | `git status` 无 push/drop/clean |
| 5 | 本地验证跑通 (lint/test/sync) + commit 验证 (git log --oneline -1) | | `git log --oneline -1` |

**AI 必做**:
- ✅ "已计划任务" 5 类判定 (pending-roadmap.md ID / spec.md §N.M / tasks.md checkbox / completed-features.md ❌ / 用户最近 3 轮对话)
- ✅ AI 可自决: 选任务/拆子任务/写代码/建文件/写教训/commit (按 §3.4 流程)
- ✅ 仍需授权仅 3 类: 跨工作区 (push/pull --rebase/remote add) / 重写 history (rebase -i/amend 已 push) / 不可逆删除 (branch -D/tag -d/stash drop/clean -f/API DELETE/DB DROP)
- ❌ NEVER 自创任务 (pending-roadmap.md 没有的) → 需用户确认 (避免 scope creep)
- ❌ NEVER 跳过验证 (本地 lint/test/sync 跑通才 commit)
- ❌ NEVER 把 P1/P2 已有计划任务推给用户选 (N93+N109 反模式)
- ❌ NEVER 等命令到 Trae session 5min 强制 timeout (AI 应主动提前 StopCommand, N111)

### ㉙ N172 AI 主动用 subagent + 真沉淀 Y/N 矩阵（必填, 按 lessons-rules 落层）

> **触发条件**（任意一条即触发）:
> - AI 在 L3 循环中或处理 TD 列表时, 剩余 ≥ 2 个独立任务
> - AI 在回复末尾写 "应该沉淀到 lessons" / "后续会主动..." 类语句
> - 用户原话触发: "为什么不用子agent了" / "ai思维链没子agent吗" / "真沉淀了？"
> - AI 思维链中识别到 "选下一个 TD" (串行思维信号)

**Y/N 检查表**:
| # | 检查项 | Y/N | 验证命令 |
|:-:|--------|:---:|----------|
| 1 | 剩余 ≥ 2 个独立 TD (无文件冲突 + 无顺序依赖) 时, 是否主动用 `Task` 工具并行启动 subagent? | ☐ | 思维链检查点: 选下一个 TD 前先评估并行可能性 |
| 2 | 评估类 TD 是否用 `subagent_type: search` (只研究不改文件)? | ☐ | Task 工具调用参数 |
| 3 | 修复类 TD (无共享文件) 是否用 `subagent_type: general_purpose_task`? | ☐ | Task 工具调用参数 |
| 4 | 主会话是否统一更新 `active.md` + commit (避免 subagent 并行 commit 冲突)? | ☐ | git log + active.md diff |
| 5 | AI 说"应该沉淀" 时, 是否在同一回复内调用 Write/Edit 工具写文档? | ☐ | 工具调用记录 |
| 6 | 沉淀完成是否列出实际修改的文件路径 (lesson + failure-modes + handbook + rules + yn-matrices)? | ☐ | 回复中文件路径列表 |
| 7 | 沉淀是否按写入门槛/查重/升级标准落层, 未过度分发? | ☐ | 对照 `dev-skills/docs/lessons-rules.md` §3–§6 |
| 8 | (spec-49) 隐性冲突 Grep 检测: subagent 任务描述中提到的 "目标文件引用" 是否 Grep 交叉? | ☐ | Grep 任务描述中提到的 .md 文件 |
| 9 | (spec-49) 质量抽查 1 文件: 每个 subagent 至少 Read 1 个修改文件验证内容? | ☐ | Read 工具调用记录 |
| 10 | (spec-49) subagent prompt 必含 3 条规则摘要 (commit 规范 + 禁 --no-verify + 禁版本号)? | ☐ | Task 工具 prompt 内容检查 |

**硬约束**:
- ✅ 剩余 ≥ 2 个独立 TD → 必主动用 subagent (不等用户提醒)
- ✅ "应该沉淀" = 立即调用工具写文档 (非口头修辞)
- ✅ 沉淀完成必列文件路径 (evidence)
- ❌ NEVER 串行处理多个独立 TD (用户每次都说"继续" = 反模式信号)
- ❌ NEVER 回复末尾说"应该沉淀"但不调用工具 (假沉淀)
- ❌ NEVER 只说"已沉淀"但不列文件路径 (无 evidence = 未沉淀)

**反模式信号** (用户原话):
- "为什么不用子agent了？" → AI 未识别并行场景
- "每次都要我继续，很麻烦的" → AI 串行处理, 用户疲劳
- "ai思维链没子agent吗？" → AI 思维链缺陷, 未主动并行
- "真沉淀了？" → AI 假沉淀, 口头说没做

**家族关系**:
- N109 AI 自决 (计划内任务完全自治) → N172 补充: 自决包括执行方式选择 (串行 vs 并行)
- N166 沉淀纪律 (边执行边沉淀) → N172 强化: "边执行" = 立即调用工具, 非口头
- N160 上下文预算 (子 agent 分发根本解法) → N172 强化: 不等上下文告警才用, 主动用
- `dispatching-parallel-agents` skill → N172 强化触发: 不等用户提醒

### ⑩ N111 命令超时主动中止 Y/N 矩阵（必填，M1.A 闭环加项）

> **触发条件**（任意一条即触发）:
> - AI 跑 `pytest` / `migrate` / `pip install` / `npm install` 等长时命令
> - 命令跑 > 预期时间 (按 5 段判别: 0-30s/30s-2min/2-5min/5-15min/>15min)
> - 默认 blocking=true 但 0 输出超 2min
> - 用户反馈 "ai运行终端命令时，要是时间超过预期时间要会主动结束那次的命令看报错"

**Y/N 检查表**:
| # | 检查项 | Y/N | 验证命令 |
|:-:|--------|:---:|----------|
| 1 | 跑了 > 预期时间 (按命令类型基线 §5.3 判别) | | `Get-Date` 与命令起始时间对比 |
| 2 | CheckCommandStatus 查过最新输出 (不带 wait_ms) | | `CheckCommandStatus` 工具调用 |
| 3 | 输出为 0 行 + 超预期 → 主动 StopCommand 杀 | | `StopCommand` 工具调用 |
| 4 | 主动结束后报 "命令疑似卡死, 已结束, 请确认" (N101 状态诚实) | | 文本输出 |
| 5 | 长命令改用 `blocking=false` + `wait_ms_before_async=10000` 异步 | | 参数配置 |
| 6 | 杀命令后**换替代方案继续** (不放弃任务目标, 见 §3.5 换方式策略表) | | 文本输出证明换方式 |

**AI 必做**:
- ✅ 5 段超时判别: 0-30s (短) / 30s-2min (中) / 2-5min (中长) / 5-15min (长) / >15min (超长)
- ✅ 命令类型预期基线 (10+ 类: pytest/lint/migrate/sync/pip/npm 各自有标准时间)
- ✅ 6 步超时应对: 超时 → CheckCommandStatus 查 → 0 输出 StopCommand → 报原因 → 异步 → **换方式继续**
- ✅ 主动结束 ≠ 失败 = AI 成熟标志 (N111 §3.2)
- ✅ 杀命令后必换方式继续 (不放弃任务目标, 见 §3.5)
- ❌ NEVER 命令跑超 2min 0 输出仍傻等
- ❌ NEVER 跑长命令不设预期时间
- ❌ NEVER 等到 Trae session 5min 强制 timeout (AI 应主动提前)
- ❌ NEVER 主动结束命令后不报原因 (违反 N101 状态诚实)
- ❌ NEVER 杀命令后直接放弃任务目标 (必须换方式继续)
- ❌ NEVER inline 拼路径 (违反 N106)
- ❌ NEVER 跑通 sync 工具就声称"路径正确" (违反 N106)

**§3.5 换方式策略表** (杀命令后必选一种继续):

| 策略 | 适用场景 | 操作 |
|:----:|---------|------|
| **拆分** | 长命令跑全量 (pytest 全套 / npm build) | 拆成 per-app / per-module 分段跑, 缩小范围定位卡点 |
| **异步** | 命令本身需长跑 (dev server / celery) | `blocking=false` + `wait_ms_before_async=10000`, 后台跑 + 定期 CheckCommandStatus |
| **子 agent** | 命令输出过大 / 需独立调试 | `Task` 工具分发, 保护主 context window |
| **降级** | 全量跑不通但急需验证 | 跑关键子集 + 标注"降级验证, 全量待补" |
| **换工具** | RunCommand 卡死 / 输出截断 | Write 临时 .py/.ps1 脚本 → RunCommand 跑脚本 (绕过 inline 限制) |
| **根因修复** | 命令报错 (非卡死) | 先根因分析 (§2.0), 能当场修则修, 不能则登记 tech-debt (§4.8) |

### ⑫ N113/N115/N127 AI 推进自决合并 Y/N 矩阵 (2026-07-18 合并 — 消除三矩阵重复)

> **合并理由**: 原三矩阵 (N113 节奏 / N115 入口 / N127 推进) 的 "AI 必做" 段内容高度重复 (都含 "commit 后推进 + 报告 ≤5 行 + NEVER 问是否继续"), 现合并为单一矩阵 + 共用硬约束块 + 各自保留差异化检查项。
> **触发条件** (任意一条即触发):
> - AI 完成任务 commit 成功 + 教训已按 lessons-rules 落层，准备推进下一段
> - 用户原话 "继续" / "做完后继续" / "下一步" / 没说"停下来"
> - AI 想报告完停下问"下一步开始吗?" / "是否继续?" / "你想做 X 还是 Y?"
> - ROADMAP.md 全部 P1/P2 都完成 (停下报告，不需推)
> - 教训未按 lessons-rules 落层 (停下报告)

**Y/N 检查表** (合并, 差异化项标来源):
| # | 检查项 | 来源 | Y/N | 验证 |
|:-:|--------|:---:|:---:|------|
| 1 | 本轮 commit 成功 (`git log --oneline -1` 有新 hash) | 共用 | | `git log --oneline -1` |
| 2 | 教训已按 `dev-skills/docs/lessons-rules.md` §3/§5 落层 (门槛 + 查重 + 升级) | 共用 | | `grep N113/N115/N127 <各层文件>` |
| 3 | R## 阶段标 ✅ 已更新 (如有阶段) | 共用 | | `pending-roadmap.md` 阶段行 |
| 4 | pending-roadmap.md 还有 P1/P2 未完成 | 共用 | | `grep "❌ 待开始" docs/pending-roadmap.md` |
| 5 | 报告内容 ≤ 5 行 (commit hash + 沉淀落层 + ROADMAP 状态 + 下一段任务) | N115 | | 文本输出行数 |
| 6 | 立即按 7 步流程第 1 步选下一段 (不需问"go"/"开始") | N113 | | 文本输出证明 |
| 7 | 跨类别推进: 当前类别完成后立即推进下一类别 | N127 | | 观察对话流 |
| 8 | 自决选任务: 按 ROI/依赖/优先级自选, 写理由到 plan (N109 §3.6) | N115/N127 | | pending-roadmap.md |
| 9 | 反思清单跑完 (§4.6 循环迭代反思 ≥ 2 轮, 大修改) | N127 | | 反思记录 |

**AI 必做 (共用硬约束 — 适用于 N113/N115/N127 全部)**:
- ✅ **完成 commit 后立即进入下一段** (无停顿, 无问"是否开始" / "是否继续" / "下一步")
- ✅ **报告 ≤ 5 行** (commit hash + 沉淀落层 + R## 标 + 下一段预告)
- ✅ **AI 自选下一任务** (按 ROI/依赖/优先级, 写理由到 plan)
- ✅ **跨类别推进**: 当前类别完成 → 立即推进下一类别 (不等用户回应)
- ✅ **N109 + N113/N115/N127 关系**: N109 决策自决 (选任务/拆子任务) + N113/N115/N127 推进自决 (不停下等用户) = AI 完全自治

**停 vs 推判别表 (AI 必记)**:
| 用户原话 / 状态 | AI 行为 |
|----------------|---------|
| "继续" / "做完后继续" / "下一步" | **立即**进入第 1 步选下一段 |
| "停下来" / "暂停" / "等我决定" | 停下报告, 等用户 |
| 没有用户消息 + 本轮已 commit + 仍有 pending | 默认进入第 1 步 (节奏自决) |
| 没有用户消息 + 本轮已 commit + 全部 P1/P2 完成 | 停下报告 (N101 状态诚实) |
| 教训未按 lessons-rules 落层 | 停下报告, 提醒补足 |
| 跨工作区/重写 history/不可逆删除 (N109 3 类需授权) | 停下报告, 等用户授权 |

**报告模板 (≤ 5 行, 必背)**:
```text
✅ P-020-D 完成, commit 7a8b9c0, 沉淀落层 OK. 进入 P-024-2 升级阈值配置
✅ R24 阶段完成 (8 commit). 下一段: P-020-A 恢复日志 API
✅ P-020 全套完成 (4 commit, 30 测试). 下一段: M1.A.2 j 类收尾
```

**❌ NEVER (共用反模式)**:
- ❌ 停下问 "是否继续" / "是否开始" / "下一步" / "需要我继续吗"
- ❌ 把 P1/P2 已有计划任务推给用户选 ("你想做 X 还是 Y?")
- ❌ AI 推完停下等 "go"
- ❌ 完成后发空 message 让用户决定下一步
- ❌ 用 AskUserQuestion 让用户选下一步 (N109 + N115 已禁)
- ❌ 推到 TODO 列表但停下等确认
- ❌ 误读为 "AI 可做一切" → 仍受 N109 硬约束 (3 类需授权: 跨工作区/重写 history/不可逆删除)

**同根因家族**: N93 (甩命令) + N108 (commit 规则过严) + N109 (问决定) + N111 (傻等命令) + **N113/N115/N127 (本合并条 AI 推进自决缺位)** —— 同根因 (AI 决策/节奏/入口/推进自决缺位)

#### N127 i18n 接入模式 (参考子段, 无独立 Y/N 矩阵)

> **来源**: 合并自孤儿文件 `_i18n.md` (Phase 4 A14)。
> **完整规则**: `project_rules.md` + `frontend/src/i18n/` (4 语言 locale 文件)。

**i18n 接入模式 (可复用)**:
- ✅ **必须用 `useTranslation()` hook**: 不能手动传 locale, hook 自动绑定当前 locale + 语言切换自动重渲染
- ✅ **`t(key, params)` 插值**: 支持 `{{var}}` 占位符, 用于错误消息拼接 (如 `t('login.register_failed', { message })`)
- ✅ **每页一个 namespace**: `login.*` / `dashboard.*` / `tasks.*`, 4 语言 (zh-CN/en-US/ja-JP/ko-KR) 同步补全
- ✅ **日期/数字本地化**: 用 `getLocale()` 获取当前 locale, 传给 `toLocaleString()` (不能硬编码 `'zh-CN'`)

### ㉕ N151 大修改架构视角原则 Y/N 矩阵 (加项)

> **触发条件** (任意一条即触发):
> - 大修改场景: > 500 行 diff / 架构变更 / 跨模块 / DB 迁移 / API 契约变更
> - 发现双套并存 (两套实现 schema 不同 + 用途不同 + 都活跃)
> - AI 在 N109/N113/N115/N127 自决权下准备自决大修改方向
> - 用户原话 "ai自决也要从架构看，所有大修改都以架构来看，最小化原则不太好" / "不要保留两套，要重架构看"
> - refactor 分支 step_3_assess_impact 或 gaf-task-execution §3 step_1_impact_assessment 触发

**Y/N 检查表 (大修改决策前必跑)**:
| # | 检查项 | Y/N | 验证 |
|:-:|--------|:---:|------|
| 1 | 是否完成 Step 1 架构盘点 (4 维度: 数据/依赖/调用/历史) | | 盘点文档/报告存在 |
| 2 | 是否识别 Step 2 反模式 (双套并存/越界/重复/schema 分裂) | | 反模式清单列出 |
| 3 | 是否产出 ≥ 2 个备选方案 (A/B/C) | | 决策备忘录存在 |
| 4 | 每个方案是否列出 5 项架构依据 (当前问题/架构影响/长期可维护性/迁移成本/连带影响) | | 备忘录 5 项齐全 |
| 5 | 是否拒绝"保留双套各管一摊"反模式路径 | | 备忘录显式拒绝 |
| 6 | 是否拒绝"最小化修补 (下游 workaround)"反模式路径 | | 备忘录显式拒绝 |
| 7 | KEEP 决策 (如适用) 是否基于架构判定 (无目标 app / FK 在原 app 更合理) | | KEEP 理由是架构的, 非最小化 |
| 8 | 连带影响 (其他 TD/模型/模块) 是否列出 | | 连带影响清单存在 |
| 9 | 大修改方向是否用七维度评分自决 (见 `_refactor-dimensions.md`, 总分 ≥ 19 且领先 ≥ 5 分 → 自决; 否则 AskUserQuestion 附评分表) | | 评分表存在 + 4 类硬场景检查 (FK/schema/业务语义/不可逆) |

**AI 必做 (N151 大修改架构视角硬约束)**:
- ✅ **大修改前必跑 5 步架构视角流程**: ① 架构盘点 → ② 识别反模式 → ③ 产出 A/B/C → ④ 拒绝反模式路径 → ⑤ AI 自决同样适用
- ✅ **架构盘点 4 维度**: 数据 (DB 行数/schema/字段差异) + 依赖 (FK/import) + 调用 (前端/Agent/Serializer/View/URL) + 历史 (评估报告/TD/历史决策)
- ✅ **A/B/C 备选每个 5 项架构依据**: 当前问题 / 架构影响 / 长期可维护性 / 迁移成本风险 / 连带影响
- ✅ **拒绝两类反模式路径**: ❌ "保留两套各管一摊" (双套并存=决策推迟) + ❌ "最小化修补" (下游 workaround 适配架构缺陷)
- ✅ **KEEP 是合法决策**: 盘点后确认无目标 app / 数据无 FK / 模型在原 app 更合理 → KEEP, 但必须基于架构判定不是"最小化"借口
- ✅ **AI 自决权扩展 (v2 放权, N167 升级七维度)**: N109/N113/N115/N127 在大修改场景仍生效 (不需问"是否开始"); 大修改方向默认由 AI 用 N167 评分阈值自决 (七维度评分: 架构长远性/全局归一化/新旧兼容/现有业务完善/性能资源优化/安全合规加固/长期维护成本, 门槛与分制以 `dev-skills/docs/code-standards.md`「重构与方案自决：七维度评分」为准 → 自决执行; 评分模板见 `_refactor-dimensions.md`; 原指针 `gaf-reflect-and-evolve/SKILL.md §7` **已失效**——该技能已随 `.skills/` 删除); 仅 4 类硬场景仍需 AskUserQuestion: ① FK 绊住 ② schema 分裂无法消除 ③ 业务语义判断 AI 无法判定 ④ §3.5 不可逆/远程操作
- ✅ **决策点用 AskUserQuestion**: 仅当七维度评分不满足自决条件 (总分 < 19 或差距 < 5 分) 或命中 4 类硬场景时, 附评分表让用户选方向
- ❌ **NEVER 凭"最小改动"自决大修改方向** (N151 核心反模式)
- ❌ **NEVER 保留双套并存不决策** (双套并存不是方案, 是决策推迟)
- ❌ **NEVER 在下游加 workaround 适配架构缺陷** (与 §2.0 三原则一致)
- ❌ **NEVER 跳过架构盘点直接选方案** (盘点是决策的前提)
- ❌ **NEVER 把 KEEP 决策当"最小化"借口** (KEEP 必须基于架构判定)

**N151 vs N150 区别**:
- N150: "从整体框架看问题" — **bug fix 视角** (修一个 bug 检查同类 bug 是否存在其他文件)
- **N151 (本条)**: "大修改架构视角原则" — **架构决策视角** (盘点+备选+拒绝反模式)
- N150 限 bug fix 场景, N151 限大修改场景; 互补不冲突

**N151 vs §2.0 三原则 区别**:
- §2.0 三原则: **写代码层** (扩展性/逻辑正确性/命名正确性)
- **N151**: **架构决策层** (大修改前盘点+备选+拒绝反模式)
- 写代码时遵循 §2.0, 大修改决策时遵循 N151, 互补不冲突

**同根因家族**: N109 (决策自决) + N113 (节奏自决) + N115 (入口自决) + N127 (推进自决) + **N151 (本条 架构视角约束)** —— 同根因 (AI 自决家族 + 架构视角约束补丁) + N150 (整体框架, 限 bug fix) + §2.0 三原则 (写代码层, 互补)

**正向模板 (N167 推荐, 升级自 N151 v2 放权)**:
- "TD-061 Pipeline split-brain 决策: 已完成 ① 架构盘点 (4 维度) + ② 识别反模式 (双套并存) + ③ 产出 A/B/C 备选 (每个 5 项架构依据) + ④ 拒绝保留双套/最小化修补. 七维度评分 (见 `_refactor-dimensions.md`): A=合并到 pipeline app (22 分, 总分 ≥ 19 领先 B 12 分 → 自决执行); B=明确分工 (10 分); C=下游 workaround (8 分). 硬场景检查: ① FK 绊住? N ② schema 分裂? N ③ 业务语义? N ④ 不可逆? N. 执行 A 方案."
- 不超过 12 行, AI 用七维度评分自决方向, 仅命中 4 类硬场景才 AskUserQuestion


