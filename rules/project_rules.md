# GAF 项目开发规则

> **口径 (TD-369)**: 只留 GAF 专属判据 + 指针。通用机制（原则/计划/验证/提交/教训/反思）
> 的正文在 `dev-skills/`，本文件不重复写。
> **注入预算**: 本文件 + env-hardrules.md 均为常驻 L0，保持精简（无硬阈值；通用机制已外移，此处只留 GAF 专属判据）。

## AI 元规则文件导航
**5 层**: rules=GAF 专属判据+指针 / handbook=L2 / failure-modes=N## 索引 / yn-matrices=Y/N / lessons=历史（分级分发见 §6）。
**开发工作流（强制）**: 任何代码/功能/Bug 修复/测试任务开始前必先读 `dev-skills/AGENTS.md`（L0 入口），不可跳过。

## 0. 执行宪法（指针）
任务规模分级、七维度评分、反思分级、测试分级、加载分级、用时基线等通用口径全部外移，
本文件不写正文，只按用途指向：

- 方案自决与七维度评分 → `dev-skills/docs/code-standards.md`「重构与方案自决：七维度评分」
- 任务反思分级（含行数阈值、Round 终止条件）→ `dev-skills/docs/code-standards.md`「任务反思分级清单」
- 计划制定、并行分发判据（≥2 个独立无依赖任务才并行）→ `dev-skills/AGENTS.md` §1 第 5 条
  「任务执行靠平台原生能力」（`code-standards.md` 里没有这两节，旧指针指错了地方）
- 验证分层（含超时、空转检测）→ `dev-skills/skills/quality-gates/SKILL.md` §1 / §3（`timeout` / `expect: nonempty` 等清单字段在 §3）
- Git 提交纪律 → `dev-skills/AGENTS.md` §4
- 教训沉淀与夜间 review 清单 → `dev-skills/docs/lessons-rules.md` §2–§4 / §8

**三份核心文档**: docs/architecture/ 下 optimal-solution（为什么）/ features-overview（做什么）/ overview（怎么做）。

## 1. 项目环境

> Python 环境硬约束权威源在 `env-hardrules.md`（N188）。本节仅速查。

- 仓库内 `.venv`（uv 管理）；始终用 `main` 分支；backend :8000 / frontend :5173（代理指向 8000）
- 测试账号 `admin`/`admin123`；默认终端 PowerShell 7.x
- 后端和前端**独立终端**分别启动，不可合并
- 打开 GAF 界面必启动 console_monitor.py（`scripts/e2e/scenarios/`）+ 每 2-5min Read log
- Agent 默认关闭由 backend 自动拉起；测试时 `$env:GAF_AUTO_START_AGENT=1`；backend .py 编辑不需确认
- Vite dev proxy 用 `127.0.0.1`；worker 单例锁/heartbeat 见 `.ai-memory/lessons/N186-agent-standalone-process-no-pid-lock.md`
- 所有服务统一用 `.venv\Scripts\python.exe`；禁止手动 `python -m src`，必须 `python scripts/gaf_daemon.py` 管理
- 临时文件 → `.trash/`；工具缓存 → `.cache/`；pytest/mypy/ruff 从仓库根目录跑

## 2. 代码规范

- 注释英文；保持现有风格；避免硬编码；文件名禁带 `v1/v2/v3`
- **质量三原则**: 扩展性 / 逻辑正确性 / 命名正确性
- **硬约束**: 改动范围由正确性决定 / 反模式根因修复 / ❌ 下游 workaround / ❌ 测试用非法 choices
- **URL 路由约定**: app 多资源挂 `f"{API_PREFIX}/"`；单资源且 app 名=资源名挂 `f"{API_PREFIX}/<app>/"`；禁止挂载前缀与资源路径重复

### 2.0 核心约束（跨平台与实现边界）

- GAF 只控制 PC 窗口（Win/macOS/Linux）+ 模拟器（ADB），不需要手机端
- 新模块必须定义跨平台抽象接口，Windows 专用代码封装在 `worker/src/platforms/windows/` 和 `backend/device_bridge/platforms/windows/`；禁止业务逻辑直接调用 Win32 API
- 禁止自行发明截图/输入/任务引擎方案；状态标记诚实：✅可用 / 🔧代码存在 / ❌未实现
- 技术债务不堆积：发现违背约束的既有代码当次任务内迁移/修复；教训入口 `.ai-memory/lessons/`

**通用规范** (写码前必读对应): 前端 `docs/standards/frontend-conventions.md` / 后端 `backend-conventions.md` / API `api-contract.md` / 测试 `testing-conventions.md`。

### 2.0.x 强制原则（详细矩阵见 yn-matrices 对应分片）

- **大修改架构视角（N151）**: >500 行 diff/架构变更/跨模块/DB 迁移/API 契约变更前必跑 5 步；禁止双套并存、最小化修补自决
- **七维度评估（N167）**: 不得默认"最小改动"。通用刻度（5 分制/满分 35/自决门槛/按改动规模跑几维）见 `dev-skills/docs/code-standards.md`「重构与方案自决：七维度评分」，本文件不另写一套；GAF 对照分片 `.ai-memory/meta/yn-matrices/_refactor-dimensions.md`
- **节点截图归一化 + 契约文档化（spec-88/TD-336）**: 识别节点自给自足（节点内 `device.capture_screen()`，context 仅 override），context 依赖节点须 device fallback，wait 截图写回 context；节点类型明示截图模式/前置要求/能力边界三项契约，新增节点必更新，详见 `docs/business/tasks/pipeline-authoring-guide.md` §2.8

### 2.1 文档分层与归属（强制 — N200）

| 层级 | 路径 |
|:----:|------|
| AI 元规则 | `rules/`（本项目规则，迁移后 2026-12-22） |
| AI skills | `dev-skills/skills/`（通用集；本项目领域技能留项目侧 `skills/`） |
| AI 工作产物 | `docs/specs/active/`、`docs/architecture/` |
| AI 记忆 | `.ai-memory/`；项目级跨 app → `docs/`；后端子 app 约定 → `backend/<app>/README.md` |

创建新文档前自问归属（通用机制 → `dev-skills/`；项目领域 → `rules/` 或项目文档；执行产物 → `docs/specs/active/`）。Spec 完成即归档 `docs/specs/archived/YYYY-MM/` + 更新状态。

## 3. Git 操作规范（强制）

> 通用提交纪律（`git add` 明确路径、`git status` 二次确认、message 单行 `-m`、禁 `--no-verify`）
> 见 `dev-skills/AGENTS.md` §4。本节只写 GAF 独有的破坏性操作边界与提交粒度。

### 3.1 禁止（destructive 永远禁止）
- 禁止 AI 主动 git 回退（reset/revert/回退 checkout 只能用户手动）；禁止 force push；禁止 amend 已 push commit；禁止读旧版本覆盖当前文件；AI 不可 push 到远程（除用户显式要求）

### 3.2 允许（AI 可自执行）
- `git add` + `git commit`（按 §3.4 粒度）；只读命令；`git stash` / `stash pop` / `checkout -b`

### 3.3 pre-commit 失败处理（强制）
- 预存错误当场处理（修复或登记 `docs/archive/active-tech-debt.md`）；修 bug 时检查同类问题其他文件 + 上下游链路归一化评估
- GAF Python hooks 必须 `language: python`（managed venv；`language: system` 会让 `python` 落到 Windows Store stub，exit 9009）；`language: system` 只用于调外部 CLI 的 lint hook（eslint 等）
- **静态检查当前未进门禁**：原因与手动跑的命令见 `docs/architecture/cross-cutting/pre-commit-stages.md` §4，此处不复述

### 3.4 提交纪律（GAF 粒度）
- 按 spec 粒度提交：同一 spec 全部阶段完成后 1 次 commit；各阶段只 add 不 commit；**spec 完成即 commit（自决不问用户），commit 后停下等用户再开下一 spec**——"完成即提交 vs 完成后停下"唯一定义
- 分段提交（>500 行/跨模块/DB 迁移/API 契约）保证回滚精度
- commit 前必本地验证（lint + test + sync 或显式标注已知问题）
- message 格式与「不带凭据 / 空 commit」的通用纪律见 `dev-skills/docs/code-standards.md`「Git 提交操作纪律」；
  type 枚举：`feat|fix|docs|style|refactor|perf|test|build|ci|chore|revert`，可带 `(scope)`、可带 `!`
  （原出处是 PR title 校验工作流，那份工作流 2026-12-25 已随 CI 收窄删除，枚举落在本行）
- ❌ message 写 N## 声称（M2 核验 diff 证据，无证据阻塞）
- **N176**: 一次对话内多 spec 合并 1 次 commit；hash 回填 spec 文件；message 含所有 spec 名
- **TD-380 元数据 commit 收敛**: 每 spec ≤1 条 metadata commit — 归档+hash 回填+状态表更新+active 副本移除合为 1 条 `docs(sXX): archive + hash backfill + features record` commit（紧邻功能 commit 后）；禁止拆多条 docs commit；`auto_archive_specs.py` 仅检查不自动提交

### 3.5 需用户授权 vs 自决
- ❓ 授权: push 远程 / pull --rebase 跨分支 / remote add / 不可逆删除（branch -D / tag -d / stash drop / clean -f / API DELETE / DB DROP）
- ✅ 自决: 重写 history（需无未保存变更+执行后验证）；本地文件删除（git 追踪可恢复；`.trash/`+`.cache/` 直接删；未追踪重要文件先问）

### 3.6 AI 自决范围（指针）
> 自治边界正文 = `.ai-memory/meta/ai-operating-handbook.md` Part 2（唯一权威源）；详细 Y/N 见 `.ai-memory/meta/yn-matrices/archived-yn-matrices/_ai-autonomy.md`。
> 通用并行分发判据（≥2 个独立无依赖任务才并行）→ `dev-skills/AGENTS.md` §1 第 5 条。
- GAF 增量: spec 内偏离阈值——Phase 数 +50% 或 diff +30% 必更新 deviation log；+100% 不更新 → 停下问用户

### 3.7 L3 循环模式（GAF 被动触发机制）
- 触发与流程: 扫描 9 维度 → 分级 [A]立即修/[B]登记 TD/[C]wontfix → [A] 开 spec → 终止判定 → 实测验证 → 七维度评估
- 终止条件: 通用 Round 终止口径（含「连续 2 轮无新增」）见 `dev-skills/docs/code-standards.md`
  「任务反思分级清单」；GAF 追加的阈值：≥15 轮上下文告警 / 用户叫停 / 连续 2 spec 强制停下 / 弱触发 1 spec 后停
- 涉及 UI/WS/Agent 修改才启动浏览器实测；纯逻辑跑 pytest 即可

### 3.8 沉淀纪律（指针）
沉淀判定/查重/升级/上限/`reviewed-through` 正文、落层与落点表见 §6（单处定义，此处不重复）。

## 4. 变更操作规范

### 4.1 删除 / 文档驱动 / 浏览器测试
- 删除优先 Move-Item 到 `.trash/`（已 gitignore）；删除前评估影响范围
- 重构/新功能前读三份核心文档相关章节；文档与代码不一致以文档为准；严格遵循 api-contract + frontend-conventions
- browser-use 测试必须点击全部交互元素，每类至少一次；结果表格记录 ✅/❌ + JS 错误数

### 4.5 同步检查（强制）
> **路径约定**: 本文件各处提到的 `active.md` / `fixed.md` / `wontfix.md` / `completed-features` / `pending-roadmap`（含 `active-tech-debt` 等裸名）是简写，实体全在 `docs/archive/`（如 `docs/archive/active-tech-debt.md`）。`docs/` 根下没有这些文件，别按简写去根目录找。

- 修改完成后必跑同步更新检查（引用路径/计数/状态标记/TD 状态迁移）
- 同步三层次: 立即同步（引用/计数/状态/TD 迁移出 active.md）→ 同 spec 内（跨文件引用/索引）→ 跨 spec 待办（登记 active-tech-debt）
- TD 修复 commit 时必把段落从 `docs/archive/active-tech-debt.md` 剪切到 `docs/archive/fixed-tech-debt.md` / `docs/archive/wontfix-tech-debt.md`；禁止原地标 ✅ 不迁出
- 工具: `sync_ai_memory.py` / `check_yn_matrices_index.py` / `check_path_consistency.py`（`sync_skills.py` 已随 `.skills/` 迁移移除，2026-12-22）

### 4.6 反思分级（强制 — 指针）
反思分级正文（含行数阈值、循环迭代反思的 Round 终止条件）→ `dev-skills/docs/code-standards.md`「任务反思分级清单」。
GAF 增量: [A]/[B]/[C] 必落地；大修改后更新 completed-features + pending-roadmap；
M2 复盘按 Q1-Q4 模板写回 claimed-activation.md，否则 pre-commit 阻塞（handbook Part 2）。

### 4.8 技术债务（强制）
- 范围外 TD 必登记 active-tech-debt.md（症状/根因/影响/修复方案/**验证标准**/何时修/三维根因评估/登记时间）；编号分配前 grep 三文件确认未占用
- 修复后 ✅ FIXED + hash + evidence 并迁出；debt 留 🔧 不超 3 轮，每轮 plan 后挑 1-2 个推进
- Debug 模式节点失败先穷尽自动修复再通知用户；"延后"= 完成上一 spec 立即接着做

### 4.9 阶段验收 + 测试分级（强制）
- 大阶段完成必跑阶段验收（3 步验证）；全部完成必跑全量回归；evidence 落地 completed-features.md
- 用时测量: 必记 start_ts/end_ts/duration 对照基线（基线值见 handbook Part 2 §spec/plan 用时测量），超基线根因检查
- 测试分级口径 → `dev-skills/skills/quality-gates/SKILL.md` §1 / §4（改动规模分级 `scale`）；GAF 增量: agent chain e2e 至少 1 冒烟；循环模式每 2 spec 全套回归

### 4.10 Spec 分阶段（复杂修复 >1500 行 diff 时）
- 拆多阶段（单阶段 <1500 行 diff）+ spec 首部"阶段状态表"；单文件多阶段不拆多文件
- 每阶段完成更新: 状态表 + completed-features + pending-roadmap；新对话续接从第一个 ⏳ 开始
- 上下文预算: `--tb=short -q`；E2E 调试 ≤2 轮；≥15 轮提示新对话

### 4.11 元评估闭环（指针）
元评估口径 → `dev-skills/docs/code-standards.md`「宣称完成前的证据口径」。
GAF 增量: 报告写进对应 spec 的 `docs/specs/active/`。

### 4.12 N## 出清机制（强制 — v9.2 Spec A）
- 防膨胀的通用口径（活跃条目 15 条上限 / 合并同主题 / 归档不删）见 `dev-skills/docs/lessons-rules.md` §6；GAF 收紧为下面的硬上限：
- **Active 硬上限 35 条**（`promote_lessons.py` `ACTIVE_N_CAP`）：超限时机械出清最陈旧条目到 archived-lessons.md
- 出清判据（全满足）: last_triggered >30 天 && trigger_count ≤5 && 未被 rules 层引用（阈值单一权威源在 `.ai-memory/meta/failure-modes.md` N## 出清节）；棘轮语义——有候选未清则 check-cap 阻塞 commit，无可候选放行；编号永不复用
- **新增门槛（强制 — 治理瘦身 gate-1）**: 新 N## 入库前必问"未来 30 天会触发 ≥3 次吗?"；不会 → 只进 lessons/，不进 rules + Active 索引；防"一次性事故 → 永久规则"膨胀

## 5. 工具使用规范
- HTTP 用 `Invoke-WebRequest`；单行命令用 `;` 连接；多行 Python 写临时 .py 执行
- 教训加载/收集: 由 `dev-skills/docs/lessons-rules.md` 接管（magpie 范式，2026-12-22 迁移；旧 `gaf-lesson-router` 已并入）
- 命令/脚本/性能测量完整细节见 handbook Part 2（命令使用 N111/N160 + 脚本性能测量 N171 段）

## 6. 教训分发（指针）
> 沉淀判定/查重/加载/分级分发/升级/上限/`reviewed-through`/promote 闭环/N## 归档正文全部在 `dev-skills/docs/lessons-rules.md` §2–§8；查 N## → `.ai-memory/meta/failure-modes.md`；查 Y/N → `yn-matrices`。
- **GAF 用 `N##` 账本，不建 `LESSONS.md`**：通用层的 `LESSONS.md` 是纯文本条目，GAF 的 `N##` 编号是不可再生标识（`failure-modes.md` / `yn-matrices` / `env-hardrules` / 本文件 §4.12 / `promote_lessons.py` / `track_n_trigger.py` 全靠编号互引）。两套数据结构不同，别合并，也别按通用层口径在 GAF 根新建 `LESSONS.md`。
- GAF 落点: 流程 → `rules/` + handbook；反模式 → failure-modes 表格 + `lessons/N##`（需要可复算的 Y/N 检查表时才追加 `yn-matrices/_<topic>.md`）；架构原则 → §2.0.x；命令用法 → handbook Part 2
- **spec-context 承载体（B2 大修改）**: 必写 `docs/archive/spec-context/<spec-name>-context.md`（用户决策/N151 评估/N167 评分/关键决策/用时），pre-commit 强制；豁免小修改/纯文档/hotfix
