---
summary: GAF 全栈架构优化评审报告（后端 / Worker / 前端 / 部署 / 测试速度），按 P0/P1/P2 排序，逐项给出 改动 / 目的 / 影响 / 风险 / 验证 / 回滚
applies_to: ['architecture', 'backend', 'worker', 'frontend', 'deploy', 'testing']
status: 'draft | 创建: 2026-12-21 | 评审范围: 只读审计，未改任何代码'
implemented: >
  2026-12-22 落地进度（对应 commit 见每条条目末尾）：
  P0-2 / P0-3 / P0-4 / P0-5 / P0-6 / P1-3 / P1-4 / P1-6 / P1-7 / P2-1 / P2-2 / P2-6 已实施；
  P2-3 核实后部分实施：monitor 三个 action 已在评审后改为真实行为/如实失败，不能按报告删除；
  已删零使用的 worker/src/core/pipeline_nodes.py 及其测试，实验节点默认隐藏未做（UI 偏好，非死代码）。
  P2-4 已实施：execute 拆为 _prepare/_run_loop/_finalize，保留 _get_structured_logger
  测试 patch 点（反向 import 未删，避免波及 conftest 与多个测试文件）。
  P2-5 已实施：gunicorn→daphne 文档纠错、Dockerfile 非 root + Python 3.12、
  setup-dev-env.ps1 路径参数化、两份 nginx 加同步维护注释。nginx include 重构未做
  （两份差异大且本机无 nginx 验证环境，只做注释同步）。
  P1-1 已实施：删除 APScheduler（config/scheduler.py 与 asgi 启动段），
  sync-db-scheduled-tasks beat 目标改为 tasks.tasks.sync_scheduled_tasks，
  test_scheduler_sync.py 改写为测 BeatSchedulerService，apscheduler 依赖移除，
  依赖清单重新导出，deploy/dev 文档同步（eager 模式需跑 celery beat）。
  P1-5 阶段 1 已实施：validate / validate-payload / import_utils 的校验与推断
  来源改为按 task_definition 是否含 module（与 worker 分发端对齐）；
  数据体检确认 25 个存量任务无不一致。阶段 2（前端编辑器）/阶段 3（DB 删字段）排期。
  P1-2（AI 栈可选，需前端同步+数据迁移）记录为待排期，不贸然实施（详见条目内说明）。
  P0-1′ 未采纳为默认 addopts：`--no-migrations` 实测 8 个失败（5 个默认用户 + 2 个
  resource_pack + 1 个 analytics），比撰写时的 7 个多 1 个（TD-428）。
verified_baseline: >
  数据来源分三类，正文中逐条标注：
  ①【实测】本机直接运行的命令与输出（CPython 3.12.13 / Django 5.2.20 / pytest 8.4.2 / Node v26.15.1 / npm 11.21.3）；
  ②【核实】评审中逐条 grep / 读源码复核过的事实；
  ③【子代理】由 4 个子代理分别评审 后端 / Worker / 前端+桌面 / 部署，经本会话抽查复核。
  凡未实测或未复核的内容都在条目里注明"未验证"。
---

# GAF 架构优化评审报告

> 阅读者：主会话（用于按序落地）。
> 本文只提方案，不改代码。每条方案都可以单独拆 commit，回滚粒度 = 该 commit。
> **基线状态**：撰写期间本会话与主会话共享工作区；截至 2026-12-21 最后一次复核，`git status --porcelain` 只剩本报告这一个未跟踪文件，主会话此前的改动已提交（`aaaf4a5`、`d1315c7`、`bf00efd`、`3c5f4fd`），因此下文所有行号都对应当前 HEAD 的工作树，可直接实施。落地前若主会话又有未提交改动，请对触及的文件重跑一次 grep 核对行号。

---

## 0. 结论摘要

### 0.1 架构现状（一句话）

**一个 Django 单体后端 + 一个 WebSocket Worker + 一个 React 前端**，主体结构是合理的；问题几乎全部集中在**"可选的东西没有真正可选"** 与 **"两套实现并存但只有一套在用"** 这两类：

| 类别 | 现状 | 代价 |
|---|---|---|
| 双调度器 | APScheduler（daphne 进程内）+ Celery Beat 同时存在 | 两套语义、两处注册、一处是 no-op |
| 双执行引擎 | `orchestrator._execute_state_machine`（死代码）+ `TaskExecutor`/`StateMachineEngine` | ~415 行要同时理解，日志/事件语义不一致 |
| AI 栈名义可选 | LangChain/LangGraph/ChromaDB/fastembed 无条件安装、无条件预热、feature flag 恒为 True | 每个测试进程都加载 fastembed ONNX；API 进程常驻 AI 依赖 |
| 测试层 | 后端全量 214s，其中 **每个 worker 一次 ~21s 的 DB 建库** 是主要瓶颈；前端在 Node 26 上 58 个测试文件全挂 | 本地反馈慢；新机器/新 Node 版本直接跑不起来 |
| 依赖声明 | 4+ 份依赖清单互相漂移，`worker` 里装了 `worker/src` 根本不 import 的 pywin32/comtypes，真正要用的 `uiautomation` 两边都没声明 | 干净环境装完仍 ImportError |
| 部署 | compose 不设 `GAF_CELERY_MODE`，而默认值是 `eager`；同时 `celery-beat` 服务在跑 | 线上调度行为取决于一个没人设的默认值 |

### 0.2 测试速度基线（本机实测）

| 项目 | 数值 | 命令 |
|---|---|---|
| 后端全量 | **2 failed, 2257 passed, 2 skipped in 214.47s** | `pytest backend -n 4 -q` |
| 后端单进程启动（`django.setup()`） | **2.33s**，且日志出现 "RAG retriever warmed up (embedding model loaded)" | 见 §6.2 |
| 单个 `@pytest.mark.django_db` 测试的 setup | **~21s**（`-n 1` 也一样） | `--durations` |
| 4 个平凡测试（无 DB） | `-n 1` 6.12s / `-n 4` 8.47s | 探针文件 |
| 空库跑全部迁移 | **25.3s**（209 个迁移文件） | `migrate` 到新文件 DB |
| 文件型测试库 + `--reuse-db`（**已验证不可行**） | **93 failed**, 2166 passed in 304.78s | 见 §1 P0-1′ |
| Worker 全量 | **2064 passed, 18 failed, 3 skipped in 66.93s**（`-n 4`）；collect 2085/2318、**0 error**。18 个失败全部来自本机 pynput/uiautomation 环境（`test_recording.py`、`test_uia_control_nodes.py`），见 §6.4 | `pytest worker/tests -n 4 -q` |
| 前端 | **58 个测试文件全失败，0 用例**（`setup.ts:68` `localStorage` 为 undefined） | `npx vitest run` |
| 前端构建 | 1.55s OK；首屏 `index-*.js` 1,393 kB / gzip 673 kB | `npm run build` |

> 关于 `--reuse-db`：**单纯加 `--reuse-db` 在后端全量上无效**（实测 27s → 41s，没有提速）。原因是 Django 在 SQLite 下默认把测试库建成 **共享内存库**（`file:memorydb_<alias>?mode=memory&cache=shared`），进程退出即消失，`--reuse-db` 没有东西可复用。
> 而"改成文件型测试库 + `--reuse-db`"这条路**已实测否决**：`-n 4` 下 Django 给每个 worker 追加 `_gw{n}` 后缀，等于建 4 次库，且出现 **93 个失败**（`database is locked`）。锁的根因是"测试用外层事务 + 代码在别的线程里另开连接写库"，**去掉 `WAL`/`IMMEDIATE` 等 pragma 并不能解决**（实测仍 9/10 失败）。详见 §1 P0-1′。

### 0.3 优先级总表

| 编号 | 标题 | 严重度 | 预估工作量 | 行为风险 |
|---|---|---|---|---|
| P0-1 | 测试提速：`--no-migrations` + `-n` 显式并发（文件库路线已否决） | **P0** | 0.5 天 | 低（仅测试） |
| P0-2 | 测试进程禁用 RAG 预热（`ready()` 加测试模式守卫） | **P0** | 0.5 小时 | 低 |
| P0-3 | 前端测试在 Node 26 崩溃：守卫 `setup.ts` 的 `localStorage`，收紧 `engines` | **P0** | 0.5 小时 | 低 |
| P0-4 | compose 显式钉住 `GAF_CELERY_MODE=celery` | **P0** | 0.5 小时 | 低（但需确认现有部署行为） |
| P0-5 | 删除 `orchestrator` 里死代码 `_execute_state_machine*` | **P0** | 0.5 小时 | 极低（零调用） |
| P0-6 | 补 `python_call` 的节点注册（或三端一起下架） | **P0** | 1 小时 | 低 |
| P1-1 | 删除 APScheduler，统一到 Celery Beat | **P1** | 1–2 天 | 中（影响调度） |
| P1-2 | AI 栈改为真正可选（extras + 显式开关 + 迁移） | **P1** | 2–3 天 | 中（影响线上 API 路由） |
| P1-3 | 依赖清单单一来源：pyproject + extras，删 `environment.yml` | **P1** | 1–2 天 | 中（影响 CI / 镜像） |
| P1-4 | Worker 依赖声明修正（pywin32/comtypes/uiautomation/opencv 上限） | **P1** | 0.5 天 | 低 |
| P1-5 | `execution_mode` 三阶段收敛 | **P1** | 3–5 天 | 中 |
| P1-6 | 前端首屏瘦身（zxcvbn、i18n 静态全量、Monaco） | **P1** | 2–3 天 | 低 |
| P1-7 | 前端状态双写（Zustand + TanStack Query）按域收敛 | **P1** | 按域滚动 | 中 |
| P2-1 | 合并空壳 app `executions` → `tasks`，`debug` 加开关（`plugins`/`skills` 不合并） | P2 | 0.5–1 天 | 中 |
| P2-2 | 心跳/超时任务合并为单一 sweep | P2 | 1 天 | 中 |
| P2-3 | 删除零使用节点类型 / 空壳 action | P2 | 1 天 | 低 |
| P2-4 | `pipeline_execution.py` 663 行拆 `_prepare/_run_loop/_finalize` | P2 | 2 天 | 中（主执行路径） |
| P2-5 | 部署收敛（裸机 `deploy/` vs Docker、nginx 双份、Dockerfile 非 root） | P2 | 1–2 天 | 低 |
| P2-6 | 仓库卫生（裸 `pytest` 2 个收集错误 → 新建 `worker/__init__.py` + `testpaths`；冒烟脚本改名；`MagicMock/`、`dump.rdb`） | P2 | 0.5 天 | 极低 |

---

## 1. 测试速度专项（P0-1 ~ P0-3）

这是本报告里**投入产出比最高**的部分。注意：原先设想的"文件型测试库 + `--reuse-db` 降到 60–90s"**已被实测否决**（见 P0-1′），当前对后端提速的预期应下调为"先消掉 RAG 预热的 2s×N 与建库 21s×N"，具体数值以 `--no-migrations` 实验结果为准；前端则从"完全跑不起来"变成能跑。

### P0-1 测试库改文件型 + 默认复用 —— **已实测否定，改写为 P0-1′**

> **2026-12-21 追加实测：本方案的原始形态被实测否决，不要照原样实施。**
>
> | 方案 | 全量 `-n 4` 结果 | 耗时 |
> |---|---|---|
> | 内存共享库（现状基线） | 2 failed, 2257 passed, 2 skipped | **214.47s** |
> | 文件型测试库 + `--reuse-db`（本方案原样） | **93 failed**, 2166 passed, 2 skipped | **304.78s** |
>
> 单 worker 下，文件型库每个 worker 得到独立文件（`test_reuse.sqlite3_gw0..gw3`），所以"建一次库"实际变成"建 4 次"，首次运行反而更慢。
>
> 更关键的是 **93 个失败**：串行复跑 `backend/protocol/tests/test_step_execution.py` 仍是 9/10 失败，日志里明确是
> `消息帧日志写入失败 (agent.status/outbound): database is locked`，随后 `TimeoutError`。
>
> **根因（已实测定位，注意与直觉不同）**：问题**不在** `backend/config/settings/base.py:108-111` 那段 pragma 本身。
> 我用一个把 `TEST.NAME` 指向文件库、同时 `OPTIONS = {}`（即去掉 WAL / `busy_timeout` / `IMMEDIATE` 全部 pragma）的探针配置复跑，
> 结果仍是 **9 failed in 72.40s**，报错一模一样：
>
> ```
> WARNING protocol.consumers 消息帧日志写入失败 (agent.status/outbound): database is locked
> asyncio.TimeoutError  (asyncio/timeouts.py:115)
> ```
>
> 真正的机制是"**测试的外层事务 vs 另一个线程的连接**"：
> - `backend/protocol/consumers.py:100-120` 的 `_create_frame_log()` 是一次**同步 ORM 写入**，通过 `sync_to_async` 从 async consumer 调用，
>   因此它在**线程**里执行、拿的是**另一条 SQLite 连接**；
> - pytest-django 的 `TestCase` 把每个测试包在一个**不提交的外层事务**里，这条事务在文件库上持有写锁；
> - 线程侧连接看不见测试事务里的未提交数据，只能等锁，等不到就是 `database is locked`。
>
> 内存测试库（`file:memorydb_x?mode=memory&cache=shared`）走的是 SQLite 共享缓存，同一进程内多连接共享同一份内存数据与锁状态，所以这个场景"碰巧"不冲突；**换成文件库就必然暴露**。
> Django 5.2 的 SQLite backend 没有 `read_uncommitted` 选项可用，无法靠配置绕开。
>
> 结论：**只要"测试用 `TestCase` 外层事务 + 被测代码在别的线程写库"这对组合不变，文件库就不可用**。要绕开只能改代码或改测试写法（例如相关用例改 `TransactionTestCase`、或让帧日志写入不阻塞），
> 这已经超出"测试提速"的范围，属行为改动，**本报告不推荐为此改生产代码**。文件库路线因此维持否决。

**改写后的 P0-1′（(a) 为背景说明，(b)(c) 是可实施项）**

**(a) ~~测试库 OPTIONS 与生产解耦~~ —— 已实测证伪，不要做**

> 原方案：`test.py` 里 `DATABASES["default"]["OPTIONS"] = {}`，期望去掉 `WAL`/`IMMEDIATE` 后文件库不再撞锁。
> **实测结果：不成立。** 同一探针（文件库 + `OPTIONS = {}`）跑 `test_step_execution.py` 仍是 **9 failed in 72.40s**，
> 单跑一个用例仍复现 `database is locked`，并伴随 `PytestWarning: Error when trying to teardown test databases: PermissionError(13, '另一个程序正在使用此文件')`。
> 根因见上：不是 pragma，而是"外层事务 + 另一线程的另一条连接"。改 pragma 只会让生产配置与测试配置无谓地分叉，收益为零。
>
> **结论：不做。** 保留这一小节只是为了避免后来者重复踩同一个坑（"看着像生产配置泄漏，其实是并发写入模型"）。

**(b) 提速：优先降"每个 worker 的固定启动成本"，而不是换库**

已实测的固定成本构成（单 worker）：`django.setup()` 2.33s（含 RAG 预热）+ 首次 `django_db` 建库/迁移 ~21s + 约 2s 的 daphne/twisted/celery 导入。
其中 21s 是 **209 个迁移** 跑一遍的成本（空库 `migrate` 实测 25.3s），换文件库只是把它从"每 worker 一次"变成"每 worker 一次文件建库"，并不省——`--reuse-db` 要靠 `TEST.NAME` 才能跨进程共享，而 pytest-xdist 的 `-n` 会让 Django 追加 `_gw{n}` 后缀，所以"一次建库、四次复用"在当前架构下拿不到。

因此建议：

1. 先做 P0-2（禁 RAG 预热）和 P0-3（前端测试），它们是无争议的净收益。
2. **`--no-migrations` + 按 models 直接建表 —— ①已实测，提速成立、但有确定性的 5 个假失败**：

   | 命令 | 结果 |
   |---|---|
   | 基线 `pytest backend -n 4`（内存库 + 迁移） | 2 failed, 2257 passed, **214.47s** |
   | `pytest backend -n 4 --no-migrations`（③全量实跑） | 7 failed, 2252 passed, 2 skipped, **151.41s（-29%）** |
   | 文件库 + `--reuse-db` `-n 4`（已否决） | 93 failed, 2166 passed, 304.78s |
   | `pytest backend/executions`（③子代理实测） | 有迁移 25.98s → `--no-migrations` 9.39s（-64%） |
   | `pytest backend/gaf_ai/tests`（③子代理实测） | 有迁移 167.48s → `--no-migrations` 141.28s（-16%） |

   `--no-migrations` 的 7 个失败里，**5 个是同一根因**：`backend/accounts/migrations/0002_create_default_user.py:3-13` 是 `RunPython` 数据迁移，创建默认 `user/user` 账号。跳过迁移后该账号不存在，于是
   `test_accounts::TestCreateDefaultUser::test_create_default_user`、`test_auth_flow::{test_login_with_default_user,test_token_refresh,test_viewer_permissions}`、`test_integration::AuthFlowIntegrationTests::test_default_user_login` 全部失败。另有 `test_integration::ResourcePackFlowIntegrationTests::test_resource_pack_create_and_activate` 与 `test_resource_pack::ResourcePackAPITest::test_resource_pack_create`（`400 != 201`）——后者在基线里本来就失败，属主会话正在修的那 2 个。

   全仓 `RunPython` 共 20 处（`accounts` 2、`gaf_ai` 2、`gaf_core` 1、`gamestate` 3、`monitors` 2、`protocol` 1、`resources` 1、`settings` 2、`tasks` 4、`workers` 4，另 `backend/workers/game_binding.py` 是运行时代码不是迁移）；真正影响测试语义的是"预置数据"类（默认用户、预设功能开关），其余多为数据搬迁，测试里自行建数据，不依赖。

   落地方式（三选一，按推荐顺序）：
   - **(b-1) 在 `conftest.py` 里补一条 fixture 创建默认用户**：测试环境显式表达"默认用户是数据迁移的产物"，`addopts` 加 `--no-migrations`。改动最小、语义最诚实；风险是 fixture 与迁移逻辑会漂移（两处都要维护）。
   - **(b-2) 只对本地/PR 快速反馈用 `--no-migrations`，CI 全量仍跑迁移**，并单独留一个 `pytest backend/executions --create-db` 迁移冒烟 job（③子代理同样建议）。风险最低，但 CI 拿不到这 -29%。
   - **(b-3) 迁移拆分**：把 `RunPython` 从 schema 迁移里剥到独立的 data 迁移，让 `--no-migrations` 之后用 `loaddata` 补数据。工作量大，不建议现在做。
3. 文件库路线**不要再尝试**：仅"测试外层事务 + 另一线程写库"这一条就足以否决它，且去掉 pragma 无效（见 (a) 实测）。若将来确实需要文件库，前提是先把那些"线程内写库"的用例改写成 `TransactionTestCase`，那是另一项独立工作。

**(c) `-n` 不要用 `auto`**（③子代理实测，`ci.yml:61,122,139` 目前写的是 `-n auto`）

| `pytest backend/executions --nomigrations` | pytest 时间 |
|---|---|
| 串行 | 8.92s |
| `-n 2` | 11.88s |
| `-n 4` | 14.50s |
| `-n auto`（本机 32 核） | 34.34s |

每 worker 的 setup 随并发线性上涨（2.56–5.22s），说明瓶颈是**每 worker 的固定初始化**而不是 SQLite 写锁；小 app 上 `-n auto` 反而慢 3.8 倍。建议 CI 改成显式 `-n 2`（本机最优）或上限 `-n 4`，但 **CI runner 核数与本机不同，必须在目标 runner 上用同一命令复测后再定**。这条与 P0-2（禁 RAG 预热）叠加收益最大——预热正是那 2–5s 的每 worker setup 的主要成分。

**验证（P0-1′ 整体）**
```powershell
python -m pytest backend -n 4 --no-migrations -q --durations=30
# 期望：failed 数不高于基线 2（若采纳 b-1 则应为 2）；总时长目标 < 160s（已实测 151.41s）
```

**回滚**：改动都在 `backend/config/settings/test.py` 与 `pyproject.toml` 的 `addopts`，单 commit 可整体回退。

> 原方案保留在下方，仅作为"被否定的选项"存档，**不要实施**。

<details>
<summary>原方案（已实测否决）</summary>

**改动**
1. `backend/config/settings/test.py` 增加：
   ```python
   DATABASES["default"]["TEST"] = {
       "NAME": str(BASE_DIR / ".cache" / "pytest" / "test_db.sqlite3"),
   }
   ```
   （路径放到已有的 `.cache/pytest` 下，与 `cache_dir` 一致，已在 `.gitignore` 覆盖范围内。）
2. `pyproject.toml` 的 `addopts` 加 `--reuse-db`。
3. CI（`.github/workflows/ci.yml:61`）改为 `pytest backend/ -n 8 --reuse-db --maxfail=20 -q`；worker/scripts 两个 job 同理。
4. 迁移变更后需要重建：文档里写明 `pytest --create-db`，或在 CI 里缓存 `.cache/pytest`。

**目的**：把"每个测试 worker 进程各建一次库"的 21s 固定开销，变成"整个会话建一次、后续运行 ~2s"。

**影响**：仅测试配置；生产/开发数据库不受影响（`TEST` 键只在跑测试时生效）。

**风险**：
- 文件库比内存库慢（每个测试都有 flush，单测执行时间会略升）。
- 并发写入同一文件库会串行（注：调 pragma 不管用，真正卡死的是 §1 说的"外层事务 + 另一线程连接"）。
- `--reuse-db` 在 schema 变更后不会自动重建 → 必须先 `--create-db`。

**回滚**：删除 `TEST` 键与 `--reuse-db` 两行即可。

</details>

---

### P0-2 测试进程禁用 RAG 预热

**改动**
1. `backend/gaf_ai/apps.py` 的 `ready()` 开头加守卫：
   ```python
   import os
   if os.environ.get("GAF_DISABLE_RAG_WARMUP") == "1":
       return
   ```
2. 在 `backend/conftest.py` 的 `pytest_configure()` 里、**`django.setup()` 之前**设置该变量（`conftest.py:18-25` 就是唯一一处 `django.setup()`，`ready()` 只会在它之后执行）：
   ```python
   def pytest_configure():
       os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.test")
       os.environ.setdefault("GAF_DISABLE_RAG_WARMUP", "1")   # ← 新增，必须在 django.setup() 之前
       settings.DEBUG = False
       import django
       django.setup()
   ```
   放 `conftest.py` 而不是 `settings/test.py`：`ready()` 在 `django.setup()` 期间执行，此时 `settings/test.py` 虽已加载，但把"只给测试用"的开关集中在测试入口更不容易漏；且 `conftest.py` 已是被 pytest 强制执行的第一处代码。若偏好配置集中，也可以写在 `settings/test.py` 顶部（同样在 `django.setup()` 之前生效），二选一即可。
3. **已知边界**：该环境变量不会传递给测试通过 `subprocess` 启动的子进程（例如契约测试里 `import engine.nodes` 的那种探针）。目前没有子进程会 `django.setup()`，因此不影响；将来若新增，需要在子进程命令里显式带上。

**目的**：`django.setup()` 在每个 pytest worker 进程里都会启动 `rag-warmup` 线程加载 fastembed ONNX 模型（实测 2.33s，日志 "RAG retriever warmed up"）。`-n 4` 就是 4 份重复加载，且会争 GIL（`apps.py:24-45` 的 TD-396 注释正是因为这个）。

**影响**：测试中 `gaf_ai` 的 RAG 相关测试（`test_retrieval_quality.py`、`test_llm.py::AutoIndexRagTaskTest`）需要自己懒加载 retriever —— `get_rag_retriever()` 本来就是懒加载的，只是少了预热。

**风险**：低。预热失败本来就是被吞掉并 warning 的（`apps.py:42`），所以禁用预热不会让"本该暴露的错误"隐藏。

**验证**
```powershell
python -m pytest backend/gaf_ai -q --durations=5
```
预期 `test_retrieval_quality` 由 setup 22s 变成首次调用时 1.8s 左右（仍在预算内）。

**回滚**：删环境变量即可。

---

### P0-3 前端测试在 Node 26 上崩溃

**实测**：Node v26.15.1 下 `npx vitest run` → 58 个测试文件全失败，`TypeError: Cannot read properties of undefined (reading 'getItem')` @ `frontend/src/test/setup.ts:68:19`。
根因：Node 26 在 `globalThis` 上定义了 `localStorage` getter 返回 `undefined`，vitest 的 jsdom 环境对"已存在的全局"不做覆盖，于是 `setup.ts` 里 `window.localStorage.getItem(...)` 拿到 `undefined`。CI 钉的是 Node 22，所以 CI 没事；但 `package.json` 的 `engines: "^20.19.0 || >=22.12.0"` 允许 26。

**改动**（二选一，推荐两个都做）
1. `setup.ts` 在用到之前显式兜底：
   ```ts
   const storage = globalThis.localStorage ?? {
     getItem: () => null, setItem: () => {}, removeItem: () => {}, clear: () => {},
   };
   Object.defineProperty(globalThis, "localStorage", { value: storage, configurable: true });
   ```
2. `package.json` 的 `engines` 改为 `"^20.19.0 || >=22.12.0 <26"`，并加 `.nvmrc`（`22`）。

**目的**：让"能在 CI 跑"和"能在本机跑"一致。

**影响**：仅前端测试环境。

**风险**：低。

**验证**
```powershell
cd frontend; npm test -- --run
```
预期 0 个文件级错误。

**回滚**：还原 `setup.ts` 与 `engines`。

---

## 2. 后端（P0-4、P0-6、P1-1 ~ P1-3、P1-5、P2-1、P2-2）

### P0-4 compose 显式钉住调度模式

**核实**：`docker-compose.yml` 全文没有 `GAF_CELERY_MODE`；`backend/config/settings/base.py:356` 的默认值是 `eager`；同时 compose 里有 `celery-beat:` 服务（`docker-compose.yml:64`，命令 `celery -A config beat`）。
另：仓库根 `.env` **未被 git 跟踪**（`git ls-files --error-unmatch .env` → no match），所以"仓库里写了 eager"这种说法不成立 —— 实际行为取决于每台机器上本地的 `.env`。

**改动**：在 compose 的三个服务 `backend`（daphne，`:12`）、`celery-worker`（`:46`）、`celery-beat`（`:64`）的环境块（`:14-27`、`:48-58`、`:66-76`）里统一加：
```yaml
GAF_CELERY_MODE: celery
CELERY_TASK_ALWAYS_EAGER: "false"
```
并顺手把三处重复的环境块合并为 YAML anchor（`x-app-env: &app-env`）。

同时**按部署方式拆开 `.env` 的职责**，避免裸机与容器互相污染：
- 容器部署：`.env` 只放凭据与端口，**不放** `GAF_CELERY_MODE`；调度模式由 compose 环境块显式给出，`backend/.dockerignore` 已把 `.env` 排除在镜像外。
- 裸机部署：`settings/base.py:11` 的 `load_dotenv()` 会读根目录 `.env`，这里的 `GAF_CELERY_MODE` 应写成 `eager`（或直接不写、用默认值）——因为裸机通常只起 daphne，没有 beat/worker。
- 在 `deploy/README.md` 与 compose 注释里各写一句，说明"这个变量只在裸机模式下省略"。

**目的**：让"有 Beat 进程"和"模式是 celery"保持一致；避免本地 `.env` 漏掉时线上退化成 eager（此时 Beat 进程和 APScheduler 可能同时跑）。

**影响**：生产调度路径。若现网确实靠 eager（daphne 进程内 APScheduler + eager 任务）在跑，切到 celery 后行为变化——定时任务改由 `celery-beat` 触发，`backend` 服务里不再有 APScheduler。

**风险**：中 —— 上线前必须先确认现网的实际值，不能凭默认值推断。

**验证**：
```powershell
docker compose config | Select-String GAF_CELERY_MODE
docker compose exec backend python manage.py shell -c "from django.conf import settings; print(settings.GAF_CELERY_MODE)"
docker compose exec backend celery -A config inspect registered
```
> 本机 `docker` 不可用，以上未实测。

**回滚**：删掉该环境变量行，恢复原样。

> **优先级与排期的矛盾（已记录）**：本条被定为 P0（不设就可能在线上跑错调度模式），但实际实施要等 §7 第 3 批，因为切到 `celery` 后 APScheduler 不再启动，必须与 P1-1 一起验收。若只想要"止血"，可先单独加 `GAF_CELERY_MODE` + `CELERY_TASK_ALWAYS_EAGER` 两行（0.5 小时、可独立回滚），把 anchor 合并留给 P1-1。

---

### P0-6 `python_call` 节点注册缺失

**实测核实**：`backend/pipeline/schema.py:24` 声明了 `python_call`，`worker/src/engine/nodes/python_call.py:43` 有 `@register_node("python_call")`，但 `worker/src/engine/nodes/__init__.py` 没有 import 它。运行 `import engine.nodes` 后注册表共 **47** 个类型，**不含** `python_call`。
而 `scripts/tests/test_pipeline_node_contract.py` 用**文本扫描**比对三端列表，不执行 import，所以永远发现不了这个缺口（实测 4 passed）。

**改动**（二选一，先确认意图）
- 若 `python_call` 仍在用：在 `worker/src/engine/nodes/__init__.py` 补 `from . import python_call`。
- 若已废弃：从 `backend/pipeline/schema.py` 与前端 `NODE_TYPE_LIBRARY` 一起移除。

无论选哪个，都建议把契约测试升级为"真实注册"校验：子进程里 `import engine.nodes`，读 `PIPELINE_NODE_REGISTRY.keys()` 与 backend 列表比对（文本扫描保留作为快速失败）。

**目的**：用户在编辑器里配了 `python_call` 节点，运行时会得到 unknown node type，而且只有跑到真实任务才暴露。

**风险**：补 import 是纯增益；删节点需 `grep -rn '"python_call"' resources/` 确认无存量任务（目前只有 docs 命中）。

**验证**
```powershell
python -c "import sys; sys.path.insert(0,'worker/src'); import engine.nodes, engine.node as n; print(len(n.PIPELINE_NODE_REGISTRY), 'python_call' in n.PIPELINE_NODE_REGISTRY)"
python -m pytest scripts/tests/test_pipeline_node_contract.py -q
```

**回滚**：单行还原。

---

### P1-1 删除 APScheduler，统一到 Celery Beat

**核实**
- `backend/config/scheduler.py`（312 行）在 `config/asgi.py:13-19` 被 daphne 进程启动；只在 `GAF_CELERY_MODE=eager` 下生效（`celery.py` 注释：省掉 ~26s 的 Worker+Beat 启动）。
- 但 compose 同时起了 beat 服务（`docker-compose.yml:64` `celery-beat:`，`:80` 命令 `celery -A config beat`）→ 若模式是 celery，APScheduler 不启动、Beat 启动；若模式是 eager，APScheduler 启动、Beat 也在跑 → **两套都跑**。
- 3 条 `ScheduledTask` 注册路径：`config/scheduler.py:136-245` 与 `tasks/beat.py:10-104`。
- `beat_schedule` 里的 `sync-db-scheduled-tasks` 指向 `config.scheduler.sync_db_scheduled_tasks`，而它在 celery 模式下是 no-op；真正的包装 `tasks.tasks.sync_scheduled_tasks`（`tasks/tasks.py:665-670`）从未被调度。
- `day_of_week` 语义在两处不同（`scheduler.py:35-37,54-59` vs `:172-177`）—— APScheduler 的 `day_of_week` 用 `mon/tue/...` 或 0=周一，Celery 用 0=周一…6=周日（且 crontab 的 `day_of_week` 接受 `0-6` 或 `mon-sun`），同一个 DB 值经两套解释会落到不同星期。
- `stop_scheduler()` 没有调用者。

**改动**
1. 删除 `config/scheduler.py` 的 APScheduler 部分（`BackgroundScheduler` 相关）与 `config/asgi.py:13-19` 的启动段（含那 6 行注释），保留 `sync_db_scheduled_tasks` 等被别处引用的函数或一并迁移。
2. `sync-db-scheduled-tasks` 的 beat 目标改为 `tasks.tasks.sync_scheduled_tasks`。
3. 删除 `apscheduler` 依赖（`pyproject.toml`、`environment.yml`、`backend/requirements/base.txt` 三处）。
4. 删除 `test_scheduler_sync.py` 中只测 APScheduler 的用例；**新增一条 `day_of_week` 语义回归用例**：在 DB 里建 `day_of_week="1"`（周一的两种解释）的 ScheduledTask，断言经 `tasks/beat.py` 注册后下一次触发时间是周一 —— 迁移前先用它证明旧行为有歧义，迁移后用它锁住新语义。
5. 开发环境文档（`deploy/README.md`、`scripts/`）补一句"本地开发也要跑 `celery beat`"。

**目的**：一种调度语义、一处注册、一处 `day_of_week` 定义；同时消掉"eager 模式下 APScheduler 与 Beat 双跑"的隐患。

**影响**：`GAF_CELERY_MODE=eager` 的部署（本地开发）将不再有 APScheduler，需要同时跑 `celery beat`（`scripts/` 里已有启动入口）。定时任务在 eager 模式下的首次触发时间可能变化（取决于 `day_of_week` 语义统一后的结果）。

**风险**：中。需先确认开发环境不依赖"只跑 daphne 就有定时任务"；`day_of_week` 语义统一会让某些已有计划改变触发日 —— 上线前先跑一次新用例比对 DB 里所有 ScheduledTask 的 `next_run_time`（旧值 vs 新值），差异逐条确认。

**验证**
```powershell
python -m pytest backend/scheduler backend/tasks/tests -q
```
+ 本地启动后 `celery -A config inspect scheduled` 看到 DB 里的 ScheduledTask 都进了 Beat；`docker compose exec backend python -c "import apscheduler"` 应 ImportError。

**回滚**：保留 `scheduler.py` 文件直到确认稳定，再删；回滚 = 恢复 asgi 启动段与 `apscheduler` 依赖行（`git` 历史里两者在同一个 commit，一起还原即可）。

---

### P1-2 AI 栈从"名义可选"变成"真正可选"

> **2026-12-22 落地复核**：本轮**不实施**，记录为待排期。核实修正了两点：
> feature_flags 并非"恒 True"，而是"flag 行缺失时 fail-open True，行存在时读 DB 值"
> （有 preset 迁移种为 True）；RAG 预热线程已增加 `GAF_DISABLE_RAG_WARMUP=1` 开关
> （gaf_ai/apps.py:42-44）。该改动是**跨端行为变化**：把 langchain 等挪到 `ai` extra
> 会使**现有部署的 AI 助手默认关闭**（需数据迁移 0010 + 反向迁移写回 True + 前端按
> flag 隐藏入口 + 发布说明），无法只靠后端测试闭环（前端 AI 入口会 404）。
> 建议单独立项排期，与前端同步实施。

**核实**
- `pyproject.toml:28-38`、`backend/requirements/base.txt:19,22,26-29` 把 langchain / langgraph / chromadb / fastembed 全放进了基础依赖。
- `backend/gaf_ai/feature_flags.py:34,47` 两个开关都 `return True`（fail-open），`settings/migrations/0006_preset_ai_feature_flags.py` 用 `get_or_create` 把它们种成 True（反向迁移是 no-op）。
- `config/urls.py:23,34` 无条件挂 AI/QA 路由；`config/celery.py` 里有 3 个 AI beat 任务。
- `gaf_ai/apps.py:45` 无条件启动预热线程。
- worker 的 OCR 依赖 `rapidocr-onnxruntime` 必须**留在基础依赖**，它是 Worker 的 OCR 管线，不属于 AI 栈。

**改动**
1. `pyproject.toml` 加 `[project.optional-dependencies] ai = ["langchain...", "langgraph...", "chromadb...", "fastembed..."]`，基础依赖里删掉。
2. 新增 `GAF_AI_STACK_ENABLED`（默认 `False`），`ready()` / urls / beat 任务都用它守卫；现有两个 flag 的默认值改为随该开关。
3. 新增数据迁移 **`0010_ai_stack_flag_default_false`**（当前最新是 `0009_llm_config_custom_pricing`）：把 `ai_assistant_enabled` / `langgraph_agent_enabled` 从 True 改为 False。**反向迁移必须把两者重新设为 True** —— 照抄 `0006` 的 no-op 反向会让回滚后开关仍是 False，AI 入口静默消失。

**目的**：一个不用 AI 的部署不必装 ~数百 MB 的依赖、不必在每个进程加载 ONNX。

**影响**：所有调用 AI 功能的用户需要显式开启；docker 镜像需要 `pip install -e ".[ai]"`。升级后**现有部署的 AI 助手会默认关闭**，这是行为变化，需在发布说明里写明。

**风险**：中 —— 路由挂载与否会影响前端"AI 助手"入口是否 404。需前端同步按 flag 隐藏入口；`settings/base.py` 里若已有引用 `langchain` 的 import（如 schema 提示），要一并改成惰性。

**验证**
```powershell
python -m pytest backend/gaf_ai backend/tests/test_feature_flags* -q
python manage.py migrate settings 0010 && python manage.py migrate settings 0009   # 正反各跑一次，反向后再查两 flag 为 True
```

**回滚**：把 `ai` extra 的包加回基础依赖，`GAF_AI_STACK_ENABLED` 默认改回 True；数据层 `manage.py migrate settings 0009`（要求 `0010` 的反向迁移真的把两 flag 写回 True，见改动第 3 条）。

---

### P1-3 依赖清单单一来源

**核实**：`environment.yml`（conda）、`backend/requirements/{base,dev,prod}.txt`、`pyproject.toml`、`worker/requirements.txt` 四份并存，且有漂移（见 P1-4）。

**改动**：以 `pyproject.toml` 为唯一来源，加 `worker`、`ai`、`dev`、`prod` extras；`backend/requirements/*.txt` 改为从 pyproject 导出的锁文件（`uv export`）；删除 `environment.yml`，CI 用 `astral-sh/setup-uv`。

**目的**：不再出现"requirements 有、pyproject 无"的漂移（CI 注释 `ci.yml:66-69` 已经记录过 whitenoise / APScheduler 两次踩坑）。

**影响**：`environment.yml` 是 **6 个 CI job 的唯一依赖来源**（`ci.yml:38,55,78,116,133,214`）以及 `scripts/setup-dev-env.ps1:293` 的安装入口 —— 这 7 处必须同批改完，否则 CI 与开发环境直接断。另外，**worker 的依赖目前完全不在 CI 里**（CI 只装 `environment.yml`），单一来源之后 worker 的 job 会第一次真正装上 `worker` extra，可能出现新的失败。

**风险**：中 —— 7 处安装入口全改；conda 环境可能有 Windows 专属包处理差异（`pywin32`、`comtypes` 在 conda 与 pip 下版本解析不同）。

**验证**：`uv sync --all-extras` 后 `pytest` 全绿；本地跑一次 `scripts/setup-dev-env.ps1` 到干净目录；CI 全绿。

**回滚**：保留 `environment.yml` 至 CI 稳定后再删。

---

### P1-5 `execution_mode` 三阶段收敛

**核实**：worker 分发只看 `pipeline_json.get("module")`（`worker/src/core/orchestrator.py:610`），**不读 `execution_mode`**。但该字段仍被广泛引用：`rg -o 'execution_mode'` 统计 **262 处 / 58 个文件**（含 docs），去掉 docs 与 `*.md` 后仍有 **212 处 / 46 个文件**（②核实）。例如 backend `tasks/models.py:27,43,48`、`tasks/views.py:297-320,387-430`、`resources/import_utils.py:233`；前端 `Tasks/Editor.tsx:183,499,506,588`、`TaskDetailDrawer.tsx:45,57,58,90-91`。

**改动**
- 阶段 1（后端）：`tasks/views.py` 的校验改为"含 `module` 即按 state_machine 校验 states"，`import_utils.py:233` 改为按内容推断。`execution_mode` 降级为只读展示。
- 阶段 2（前端）：去掉编辑器模式 Tabs，按导入内容自动判定。
- 阶段 3：DB 字段标 deprecated → 停止写入 → 迁移删除。

**目的**：消除"字段说 A、实际按 B 执行"的分裂 —— 分发端只看 `module`，而校验端、导入端、编辑器都按 `execution_mode` 走，用户把模式填错时校验能过、运行时走另一条路。

**影响**：阶段 1 会改变校验结果：以前 `execution_mode=pipeline` 但 JSON 里带 `module` 的任务能保存，之后会按 state_machine 校验（缺 states 就报错）。存量数据里若有这种不一致，导入/保存会开始失败 —— 实施前先跑一次数据体检（`Task.objects.filter(execution_mode="pipeline")` 再检查 `task_definition` 是否含 `module`）。阶段 2 改变前端交互；阶段 3 删字段，旧客户端/旧 API 调用方会读到 null。

**风险**：阶段 1 只改校验来源，风险低（但见上面的存量数据体检）；阶段 2/3 需排期。

**验证**：`pytest backend/tests -k "execution_mode or state_machine or import"`；前端 `npm run typecheck`；阶段 3 前用 `rg -n 'execution_mode' backend frontend/src --glob '!*.md'` 确认无剩余读写。

**回滚**：阶段 1 = 还原 views 校验；阶段 2 = 还原编辑器 Tabs；阶段 3 的迁移保留反向（把字段加回并默认填 `pipeline`）。

> 与 P0-5（删 `orchestrator` 死代码）同源，建议同一周期做。

---

### P2-1 合并空壳 app `executions` → `tasks`

**核实**（②核实）：`backend/executions/` **没有 models.py，也没有 migrations 目录**，只有 `views.py`（1226 行）+ `urls.py` + `analytics_urls.py` + `apps.py` + `tests/`。也就是说它不是"另一个领域"，只是 tasks 的一批视图被放进了独立 app。

**`plugins` 与 `skills` 不合并**（此前的"插件即技能包"判断已撤销）：
- `backend/plugins/models.py`（153 行）有 3 个模型 `PluginHook` / `PluginPackage` / `PluginSandbox`，迁移 `0001_initial`、`0002_pluginpackage_pluginsandbox`；语义是**可执行代码包 + 事件钩子 + 子进程沙箱**（`PluginSandbox.plugin` 外键、`pid` 字段）。
- `backend/skills/models.py`（134 行）有 `SkillDefinition` / `SkillMarketItem` / `SkillMarketReview`，迁移 `0001`–`0004`；语义是 **LLM 的 YAML 技能定义 + 社区市场**。
- 两边没有任何外键或 import 互相引用（`rg 'PluginHook|PluginPackage|PluginSandbox' backend worker` 除 `settings/base.py` 的 schema 提示外无命中）。
- 二者是不同领域，合并只会把两套表塞进一个 app。**真正重复的是 `executions` 这种"只有 views、没有模型"的空壳。**

**改动**：`executions` 的视图并入 `tasks/views/execution.py`（或 `tasks/views_execution.py`），**两条 `include` 都保留**（`config/urls.py:29` 的 `executions.urls` 与 `:31` 的 `executions.analytics_urls`），只把文件挪进 `tasks`，`APP_ROUTES["executions"]` / `["analytics"]`（`config/app_info.py`）与 `GAF_ROUTE_EXECUTIONS` 一律不动；删除 `INSTALLED_APPS` 中的 `executions`。

**风险**：低 —— 已核实**不存在** `reverse("executions:...")`：`executions/urls.py` 未定义 `app_name`，全仓 `rg 'reverse\(\s*["\x27]executions:'` 零命中；前端直接硬编码 `/executions/...` 字面路径（`frontend/src` 中 `rg '/executions/'` 有命中），只要 URL 前缀不变就无需改前端。真正要注意的是迁移文件：`executions` 无 models 故无迁移，但 `tasks` 的迁移里有 `executions` 相关外键的情况需确认（若外键指向 `tasks.*` 则无影响）。

**验证**：`pytest backend/executions/tests backend/tests -q`；启动后逐条访问两组路由（`/api/v2/executions/...` 与 `/api/v2/analytics/...` 各取一条 GET）确认 200；`manage.py check` 无 `INSTALLED_APPS` 告警。

**回滚**：`INSTALLED_APPS` 与文件位置还原（URL 配置本就不改，无需回滚）。

---

### P2-2 定时任务收敛为单一 sweep

**核实**：`config/celery.py` 静态 `beat_schedule` 15 条；`tasks/services/monitor_service.py:141,201,271,312` 有 4 个 `TaskMonitorService` 超时任务，**没有任何生产调度**，但 `docs/architecture/cross-cutting/dispatch-flow.md:287-289` 声称它们在跑（文档与代码不一致）。

**改动**：把 4 个超时检查合并进一个每 60s 的 sweep 任务并真正挂上 `beat_schedule`；5s/10s 的两个心跳保持独立（它们的周期决定了卡死检测延迟）。

**风险**：中 —— 超时任务第一次真正启用，行为变化；先用 `beat_schedule` 的 `options={"expires": 50}` 防止堆积。**本条依赖 P0-4**：只有在 `celery-beat` 容器/进程确实以非 eager 模式运行时，挂上去的任务才会执行；在默认 `eager` 模式下 `beat_schedule` 根本不会被调度（见 P0-4 与 `settings/base.py:356`）。**先做 P0-4，再做 P2-2**，否则验证步骤会得出"任务注册了但从不触发"的假结论。

**验证**（必须在 **celery 模式**下做，不能在默认 eager 模式里做）
```powershell
$env:GAF_CELERY_MODE = "celery"
celery -A config inspect registered | Select-String monitor
celery -A config beat --loglevel=info
```
再构造一个卡死执行，观察是否在 60s 内被置 FAILED。

**回滚**：从 `beat_schedule` 移除该条。

---

## 3. Worker（P0-5、P1-4、P2-3、P2-4）

### P0-5 删除 `orchestrator` 死代码

**核实**：`worker/src/core/orchestrator.py:157` 的 `_execute_state_machine_dispatch` 与 `:196` 的 `_execute_state_machine` 全仓无调用点（只有定义本身和 `:74` 一行注释）。真实分发在 `:609-630`，走 `TaskExecutor.execute("state_machine", ...)`。死代码区间为 **`:157-266`**（`_execute_state_machine` 的 `return result` 在 `:266`），`cancel_task` 从 `:268` 开始，**不要删到它**。

**改动**
1. 删除 `orchestrator.py:157-266`（两个方法及夹在其中的 try/finally 块）与仅供它们使用的 import（若有）。
2. 修正 `:74` 与 `:562` 附近提到 state_machine 直连的注释。
3. 同步文档：`docs/business/tasks/execution-reality.md:38` 与 `:157` 仍在描述这条已不存在的执行路径，一并改写为"state_machine 统一走 `TaskExecutor.execute`"。

**目的**：删掉一条会让人误以为存在第二条 state_machine 执行路径的死代码；它和 `:609` 的真实路径签名不同、也没有取消支持，读到的人容易照着它改错地方。

**影响**：仅删代码，无运行时行为变化（零调用点）。文档两处措辞变化。

**风险**：接近零。唯一风险是删多/删少行 —— 用区间 `:157-266` 而不是"到 `cancel_task` 为止"，并保留 `:267` 的空行与 `:268` 的 `def cancel_task`。

**验证**
```powershell
rg -n "_execute_state_machine" worker/src worker/tests
python -m pytest worker/tests/test_orchestrator.py -q
```

**回滚**：`git checkout -- worker/src/core/orchestrator.py`（仅限本条改动尚未提交时；已提交则按治理规则由用户手动回退）。

---

### P1-4 Worker / backend 依赖声明修正

**核实**
- `worker/requirements.txt` 声明了 `pywin32>=305`、`comtypes>=1.2`，但 `worker/src` **完全不 import**；真正用 pywin32 的是 backend（`device_bridge/platforms/windows/discovery.py:38-101`、`ld_opengl.py:727-733`），而 backend 的 requirements 里**没有** pywin32/comtypes。
- `uiautomation` 被 `worker/src/engine/nodes/uia_control.py:48` 与 `platforms/windows/uia/uia_session.py:29` 使用，**两份清单都没声明**。
- `worker/src/gaf_agent.egg-info/requires.txt` 与 `worker/requirements.txt` 漂移；worker 目录**没有 pyproject.toml**。
- ~~`opencv-python>=4.8.0` 无上限~~ —— **`bf00efd` 已加上限**（`worker/requirements.txt:4` 现为 `opencv-python>=4.8.0,<5.0`，`pyproject.toml:26` 与 `backend/requirements/base.txt:18` 均为 `opencv-python-headless>=4.10,<5.0`）。**仍存在的问题有两个**：
  1. **本机环境混装**：`.venv/Lib/site-packages` 下同时有 `opencv_contrib_python-4.10.0.84`、`opencv_python-4.14.0.94`、`opencv_python_headless-4.14.0.94` 三个 dist-info，`cv2` 退化成一个 namespace 目录。实测 `import cv2` 拿到 4.14.0 且 `TM_SQDIFF` 存在（`hasattr` 为 True），因此**当前 worker 测试能正常 collect**（`pytest worker/tests --collect-only` → 2085/2318 collected、**0 error**，5.37s）。之前记录到的 42 个 `AttributeError: module 'cv2' has no attribute 'TM_SQDIFF'` 是**该混装状态下的历史现象**，本次复测已不复现；但只要三份还在，升级/卸载任一份都可能再次打破 import，属**环境级不确定性**。
  2. **代码层脆弱点仍在**：`worker/src/engine/nodes/template_match.py:28-35` 的 `MATCH_METHODS` 在 **import 时**就求值 `cv2.TM_SQDIFF` 等属性；一旦 `cv2` 再次退化为 namespace package，受影响的是**整个 worker 测试收集**，而不是只挂 feature_match。建议改成惰性取值（函数内 `getattr(cv2, name)`）或 try/except 后给出明确报错。

**改动**
1. `worker/requirements.txt`：删 `pywin32`（`:15`）、`comtypes`（`:12`）（已确认 `rg 'win32com|import comtypes' worker/src` 零命中）；加 `uiautomation>=2,<3`；opencv 上限已由 `bf00efd` 加上，无需再改。
2. backend 补 Windows 依赖。**已确认 `device_bridge` 在 backend 进程内加载**：`backend/workers/view_sets/input.py:12`（模块级 `from device_bridge.platforms.base import InputResult`）、`backend/workers/view_sets/scan_register.py:82,119,204,538,600`、`backend/workers/worker_runtime.py:90,123,134,327`；其中 `device_bridge/platforms/windows/discovery.py`、`ld_opengl.py` 直接 import pywin32 → 在 `pyproject.toml` 与 `backend/requirements/base.txt` 补 `pywin32>=305; sys_platform == "win32"`、`comtypes>=1.2; sys_platform == "win32"`。
3. 给 worker 建 `pyproject.toml`，删 `worker/src/gaf_agent.egg-info/`。
4. `template_match.py` 的 `MATCH_METHODS` 改为惰性取值，避免 cv2 异常时连带整包 collect 失败。
5. **本机环境修复**（非仓库改动）：卸载混装的 3 份 opencv，按锁定版本重装一份。

**目的**：让"谁用谁声明"成立 —— 现在 backend 实际依赖 pywin32 却没声明（干净环境装 backend 会 ImportError），worker 声明了却不用（多装两包），`uiautomation` 两边都没声明（靠偶然的传递依赖才能 import）。

**影响**：worker 镜像可少装 pywin32/comtypes；backend 镜像会多装这两个 Windows 包（Linux 镜像由 marker 跳过，不受影响）。建 worker 的 `pyproject.toml` 后，worker 的安装命令与 CI job 需同步改。

**风险**：中低 —— 删 pywin32 前必须再确认一遍 `worker/src` 无 `win32*` import（`rg -n 'win32api|win32con|win32gui|win32process|win32com' worker/src` 应零命中，本次已确认）；若某条惰性 import 藏在没跑到的分支里，会变成运行时才暴露。

**验证**
```powershell
python -m pip list | Select-String opencv
python -c "import cv2; print(cv2.__version__, cv2.TM_SQDIFF)"
python -m pytest worker/tests -q --collect-only
```

**回滚**：requirements 单行还原。

> Worker 基线口径：全量 `-n 4` 为 2064 passed / 18 failed / 3 skipped / 66.93s（§6.4）。本机环境修复（第 5 条）只影响"能否稳定 import cv2"，不改变上面的用例数。

---

### P2-3 删除空壳 action / 零使用节点

> **2026-12-22 落地复核**：本节核实内容部分已过时——monitor 的 `skip_story` / `screenshot_monitor` 已改为真实行为（真跳剧情、真截图落盘），`report_error` 已改为如实返回失败（无上报通道），不再返回假 success，因此**不删**这三个 action；`core/pipeline_nodes.py` 已删除（生产零引用、资源 JSON 零使用、三端无注册），其测试文件一并删除；uia_/multi_/wheel 在 worker 注册表与 backend 仍完整支持，仅资源 JSON 零使用，默认隐藏属 UI 偏好，本轮不做，避免扩大前端数据模型改动面。

**核实（原始评审记录，保留备查）**
- `worker/src/engine/nodes/monitor.py:80-98`：`skip_story` / `report_error` / `screenshot_monitor` 三个 action **只构造返回值、无任何副作用**，却返回 success（`:112-117` 写变量并 `success_result`）。`monitor` 节点在 `resources/` 中零使用。
- `worker/src/core/pipeline_nodes.py` 的 `yolo_detect` / `segment` / `advanced_input` 只在 `worker/tests/test_pipeline_nodes.py:12` 被 import，且不在 `ALL_NODE_TYPES` → 死节点。
- 另有约 20 个零使用类型（`goto`、`log_message`、`multi_scroll`、`multi_swipe`、`multi_touch`、`neural_network`、`roi_resolver`、`start_app`、`stop_app`、`text_input`、`wheel`、`uia_*`、`stop`、`jump_back`、`anchor`、`wait_freezes`、`color_detect`、`feature_match`、`random_delay`）。对照高频（②计数方式：`rg -o '"node_type": "<type>"' resources --glob '*.json'`，即只数 `resources/` 下真实任务 JSON 里的节点）：**wait 118、template_match 53、ocr 39、key_press 19、direct_hit 19、click 0**，上面这 19 个类型全部为 0。注意 `click` 在资源里是 0，但它以 **legacy 字段**出现在 backend 的能力映射里（`backend/tasks/worker_selector.py:54` 的 `"windows"` 映射表含 `click`），**不能按"零使用"删**。

**改动**：第一批删 monitor 三个假 action + `core/pipeline_nodes.py`；第二批把 `uia_*` / `multi_*` / `wheel` 标为 experimental 并从前端 `NODE_TYPE_LIBRARY` 默认隐藏；**不删** `feature_match` / `color_detect`（有测试，未来用途明确）。

**目的**：去掉"看起来做了事、实际只返回 success"的假节点，避免任务作者以为 `skip_story` 之类有实际语义；同时缩小节点库表面积，降低前端类型面板与后端校验的维护成本。

**影响**：已有资源 JSON 中若存在这些类型会执行失败（已核实 `resources/` 下计数为 0）；前端类型面板条目变少。

**风险**：低（零使用）。删类型需三端同步（worker 注册表 / backend 能力映射 / 前端 `NODE_TYPE_LIBRARY`），契约测试修好后会保护。

**验证**
```powershell
rg -n "skip_story|report_error|screenshot_monitor" backend worker frontend/src
python -m pytest worker/tests -q
```

**回滚**：单文件还原（`monitor.py`、`pipeline_nodes.py`、前端类型表）。

---

### P2-4 `pipeline_execution.py` 拆分

**核实**：`pipeline_execution.py:38 execute` 一路到文件末尾（663 行），是 7 个 mixin 里唯一没有再切的方法。`:85-96` 用 `hasattr(self, '_device')` 之类的"属性是否存在"来在 mixin 间通信；`:32-36` 反向 import `engine.pipeline_engine` 只为保住测试 patch 点（注释自述 "so the patch point survives the s35 split"）。`:200-202` 记录 `step_index` 已提升为实例属性，所以子方法里的 `getattr(self, "_current_step_index", 0)` 可以改成直接读。

**改动**：拆为 `_prepare`（上下文重注入）/ `_run_loop`（主循环）/ `_finalize`（收尾/超限）；`_get_structured_logger` 改为构造注入，删除反向 import。

**目的**：把 663 行单一方法拆成三段可独立阅读/测试的流程；去掉"靠 `hasattr` 猜 mixin 是否初始化过"的隐式耦合，以及只为保住测试 patch 点而存在的反向 import。

**影响**：仅结构变化，执行语义不变；测试里 patch `engine.pipeline_engine._get_structured_logger` 的位置需要跟着改。

**风险**：中（主执行路径），逐段对照测试。拆分过程中最容易漏的是 `_finalize` 在异常路径上的调用（try/finally 边界要在新结构里原样保留）。

**验证**：`pytest worker/tests/test_pipeline_engine*.py worker/tests/test_pipeline_execution*.py -q`，再跑一次全量。

**回滚**：单文件还原。

---

## 4. 前端 + 桌面（P1-6、P1-7）

### P1-6 首屏瘦身

**实测**（`frontend/dist/assets` 为 HEAD 工作树 `npm run build` 产物，gzip 为本会话重算）

| chunk | raw | gzip |
|---|---|---|
| `index-*.js` | 1,393,204 B | 676,006 B |
| `i18n-*.js` | 917,788 B | 206,146 B |
| `vendor-antd-*.js` | 1,552,920 B | 469,519 B |
| `PipelineEditorPage-*.js` | 141,410 B | 39,163 B |

- **zxcvbn 落在首屏入口 chunk**：`src/utils/passwordStrength.ts:12-13` 静态 import `@zxcvbn-ts/core` + `@zxcvbn-ts/language-en`，该模块被 `src/pages/Login/index.tsx:16` 引入，而 `LoginPage` 在 `src/App.tsx:27` 是**静态 import**（路由 `:144`）。整条链静态，英文大字典（`language-en`）因此进了 `index-*.js`。它只在注册/改密时用。（注：本会话曾试在产物里搜字典标记词验证，未命中——Rollup 会压缩/重排字符串，**该搜索不作为证据**，依据是上面的静态 import 链。）
- **i18n 全部语言静态加载**：`src/i18n/index.ts` 有 46 条 `import { … } from './locales/…'`（`:9-54`），`src/i18n/locales/` 46 个文件共 993,431 B；`useLocale` 又在 `src/App.tsx:24` 被引用，故整个 `i18n` chunk 在首屏加载。AntD 的 4 个 locale 同样是静态的（`App.tsx:15-18`）。
- **Monaco 是运行时 CDN 加载，不在 bundle 里**：唯一使用点是 `src/components/…/GafCodeEditor.tsx:5`（`import Editor from '@monaco-editor/react'`），只被 `PipelineEditorPage` 用（已 lazy）。`vite.config.ts:151-152` 为 `monaco-editor`/`@monaco-editor` 配了 `vendor-monaco` 分块规则，但**产物里没有 `vendor-monaco` chunk**；`PipelineEditorPage-*.js` 内联的是 loader 配置，指向 `cdn.jsdelivr.net/npm/monaco-editor@0.55.1/min/vs`。仓库里没有 `loader.config` 覆盖。含义：代码编辑器页**离线不可用**，且 `monaco-editor` 这个 0.55.1 依赖除了给 `EditorProps` 提供类型外没进产物。
- **未使用的依赖**：`react-intl`（`frontend/package.json:40`）在 `src` 下 **0 处 import**，只剩 `i18n/index.ts:4` 一句注释；它还在 `vite.config.ts:135-143` 的 `vendor-react` 规则里。`electron-store`（`desktop/package.json:13`）在 `desktop/src` 下 **0 处 import**（`updater.ts:5` 用的是 `electron-updater`，那个在用）。

**改动**
1. zxcvbn 改动态 `import()`：`passwordStrength.ts` 导出 async 函数，强度面板打开时再 `await import('@zxcvbn-ts/core')`。
2. `src/i18n/index.ts` 的 46 条静态 locale 改为按当前语言动态 `import()`，`useLocale` 首帧用内置的默认语言（zh-CN）兜底，加载完再切换；AntD locale 同步改。
3. 删 `react-intl`、`electron-store` 两个依赖，并删 `vite.config.ts` 里的 `react-intl` 分块规则与 `monaco-editor`/`@monaco-editor` 的 `vendor-monaco` 规则（后者没产出任何 chunk）。
4. Monaco：现状可用（CDN），本项只记录"离线不可用"这个事实；是否替换为 CodeMirror 6 单独评估，不阻塞前三项。

**目的**：首屏 `index + i18n` 的 gzip 从 **882 kB 降到约 700 kB**（zxcvbn 约 80–90 kB gzip、i18n 非当前语言约 150 kB gzip，均为估算，**以 `npm run build` 前后对比为准**）。

**影响**：登录页首屏少下载约 180 kB；切换语言多一次请求（本地 chunk，毫秒级）。

**风险**：低。i18n 懒加载需处理"首帧语言为空"——必须在默认语言可用后再渲染，否则文案闪烁；zxcvbn 改 async 后，调用点需处理 await（`Login/index.tsx` 的密码强度提示）。

**验证**：
```powershell
cd frontend
npm run build
# 对比 dist/assets 里 index-*.js / i18n-*.js 的 gzip 体积
```
再在登录页走一遍注册表单的密码强度提示，并依次切到 en-US / ja-JP / ko-KR，确认无空白首帧、无漏翻 key。

**回滚**：三项各自单文件还原（`passwordStrength.ts`、`i18n/index.ts`、`package.json` + `vite.config.ts`）。

---

### P1-7 状态双写收敛（结论与子代理相反：是"迁到一半停了"）

**核实**（本会话复核，推翻了子代理"至少 4 对重复、落地前需盘点"的说法）

- 子代理称"Zustand 与 TanStack Query 都在缓存服务端数据，至少 4 对重复"。**实测不成立**：
  - `main.tsx:7,55-57` 确实挂了 `QueryClientProvider`，但全仓 `src`（排除测试与 `hooks/*Query.ts` 自身）**没有任何组件调用 `useQuery` / `useQueryClient` / `queryClient.*`**。
  - 5 个 Query hook（`useDevicesQuery`、`useAgentsQuery`、`useTasksQuery`、`useGameAccountsQuery`、`useMonitorRulesQuery`）**0 个调用方**。
- 真实状态是：TanStack Query **只搭了架子、没有接线**；服务端数据实际全部走 Zustand（`useAuthStore` 10 处、`useDeviceStore` 19 处、`useTaskStore` 10 处、`useUnattendedStore` 12 处 fetch 调用）。
- 这 5 个 hook 的注释本身就写着 "Coexists with useDeviceStore.fetchAgents — …"、"Coexists with useAccountStore — …"、"Coexists with useMonitorStore — …"，即**原作者计划迁移，迁到写 hook 就停了**。所以并不存在"两处都存"的双写，而是**两套方案并存、一套空转**。

**改动**（按实际情况改为"二选一"，而不是"逐域迁移"）

1. **优先：完成迁移**。按 hook 已覆盖的 5 个域（devices / agents / tasks / game-accounts / monitor-rules）接线，让页面改用对应 Query hook，并删掉 store 里同名的 fetch 动作。一个域一个 PR。**这是 5 个域，不是 4 对重复。**
2. **次选：放弃迁移**。若短期内没有迁移计划，则删掉 `main.tsx` 的 `QueryClientProvider` 与 `hooks/*Query.ts` 五个文件，去掉 `@tanstack/react-query` 依赖，让代码库只保留一套状态方案。**代价小、收益确定**，但放弃了 Query 自带的缓存/失效能力。
3. 不建议维持现状：空转的 provider + 5 个无人调用的 hook 会让后来者误以为项目已经在用 TanStack Query。

**目的**：消除"两套状态方案并存"的认知负担；选方案 2 时首屏可去掉 `@tanstack/react-query` 的运行时。

**影响**：选方案 1 会改动 5 个域的页面与 store；选方案 2 只删文件，页面行为不变（因为本来没接线）。

**风险**：选方案 1 为**中**（缓存失效路径容易漏，例如设备上下线后列表不刷新）；选方案 2 为**极低**（无调用方即可删）。

**验证**：
```powershell
cd frontend
rg -n "useQuery|useQueryClient" src --glob '!hooks/*Query.ts'
npm run build; npx vitest run
```
选方案 1：每迁移一个域，跑该域页面手工回归 + 现有测试；选方案 2：确认上一条 `rg` 只剩 `main.tsx` 自身即可。

**回滚**：单文件还原（方案 2 的删除全部是文件级操作）。

---

## 5. 部署（P0-4 已列于 §2、P2-5、P2-6）

### P2-5 部署收敛

**核实**
- 两套部署路径并行：`deploy/`（裸机 systemd + nginx）与 `docker-compose.yml`（Docker，5 个服务：`:2` redis、`:12` backend、`:46` celery-worker、`:64` celery-beat、`:82` frontend）。
- **文档与实现脱节**：`deploy/README.md:15` "gaf-backend.service # gunicorn WSGI 服务"、`:51` "| backend | 8000 | gunicorn WSGI (内部) |"、`:190` "/api/ → 反代到 gunicorn"、`:196` "### gunicorn 配置"，但同一份 README `:207` 的 D1 条目又写着 daphne 已替换 gunicorn，`backend/Dockerfile:28-31` 的 `CMD` 也是 daphne。`deploy/nginx/gaf.conf:6` 注释同样写着 "gunicorn backend host:port"。**照 README 部署裸机会起不来。**
- **"前端 nginx 可删"是错的**（我上一版写错了，此处更正）：`frontend/nginx.conf` 服务的是 `root /usr/share/nginx/html` 下的 SPA 产物（gzip、`try_files`、`/api/` 与 `/ws/` 反代），而 `config/settings/prod.py:55-74` 的 WhiteNoise 只服务 Django 自身的 static（`CompressedManifestStaticFilesStorage`），**不服务 SPA**。前端 nginx 容器必须保留。
- 真正的重复是**两份 nginx 配置**：`frontend/nginx.conf`（Docker 内，上游名是 compose 服务名）与 `deploy/nginx/gaf.conf`（裸机，上游是 `127.0.0.1:8000`）。两份的 location/代理规则需要同步维护，容易只改一边。
- `backend/Dockerfile:1` `FROM python:3.11-slim`，`:17` `COPY . .`，`:31` daphne `CMD`，**全文无 `USER`**（以 root 运行）；`backend` 镜像 388M。本地 venv 是 **CPython 3.12.13**，与镜像 3.11 不一致 —— 本机测过的行为不保证等于生产行为。
- `scripts/setup-dev-env.ps1` 569 行，配置区硬编码 `D:\code\environment`（`:27`）与 `d:\code\GAF`（`:41`），docstring（`:6`）也写死 —— 违反"提交前确认没带上本机专用内容"。

**改动**
1. `deploy/README.md:15,51,190,196` 与 `deploy/nginx/gaf.conf:6`：gunicorn → daphne（含 `### gunicorn 配置` 小节标题与正文）。这是**纯文档纠错，无代码风险**，可单独先做。
2. `backend/Dockerfile` 在 `:23` collectstatic 之后加：
   ```dockerfile
   RUN useradd -m -u 1000 app && chown -R app:app /app
   USER app
   ```
   `EXPOSE`/`CMD` 不变。注意 SQLite 库文件若挂在 `/app` 下需一并 `chown`，否则容器启动写库失败。
3. 两份 nginx 配置收敛为一份模板 + 两处差异（upstream 地址、是否 `resolver`）：保留 `frontend/nginx.conf` 为 Docker 用，`deploy/nginx/gaf.conf` 只保留裸机特有段并注释指向前者；或抽出 `deploy/nginx/locations.inc` 供两者 `include`。
4. `setup-dev-env.ps1`：`$RootDir`、`$ProjectRoot` 改为 `param()` 默认值 `${env:GAF_ENV_ROOT:-D:\code\environment}` 形式，docstring 同步。**硬编码值保留为默认值**，避免打断现有用户的重跑。
5. 统一 Python 版本：Dockerfile 与本地 venv 都对齐到 3.12（或反之），并在 `deploy/README.md` 写明。

**目的**
- 消除"照文档部署起不来"的坑（gunicorn 条目）。
- 容器不以 root 运行，降低被利用后的影响面。
- 两份 nginx 配置不再靠人肉同步。
- 开发脚本可被他人直接运行。

**影响**
- 只动部署与文档，不动业务代码。开发脚本默认值不变，现有使用方式无感。
- Docker 镜像重建一次；`USER app` 后容器内对 `/app` 的写权限变化，需确认 SQLite 与上传目录可写。

**风险**
- 低。唯一有实际行为变化的是 `USER app`：若挂载卷属于 root，容器会启动失败（快速失败，不会静默降级）。
- Python 版本对齐若与 CI 冲突会暴露出来，属预期收益。

**验证**
- 文档：`rg -n "gunicorn" deploy/ backend/Dockerfile` 应只剩历史说明（D1 条目）的提及。
- Docker（本机不可用，需在有 docker 的机器上做）：`docker build -t gaf-backend backend/` → `docker run --rm gaf-backend id` 应输出 `uid=1000(app)`；`docker compose up` 后访问 `/api/v2/accounts/init/health/`（`backend/accounts/urls.py:88`，前缀 `api/v2` 来自 `backend/config/app_info.py:12`）与前端首页；`docker compose exec backend python manage.py migrate --check`。
- nginx 收敛：`nginx -t -c ...` 两份配置分别过；`docker compose up frontend` 后浏览器打开首页并点一次 API 调用，看 Network 无 404。
- 脚本：在非仓库根路径下用 `-RootDir` 参数跑一次 dry-run（脚本无 dry-run 则人工比对生成的路径）。

**回滚**
- 文档与 nginx：单文件还原。
- Dockerfile：删掉 `USER app` 两行即可回到原状态。
- 脚本：恢复配置区原常量。

---

### P2-6 仓库卫生：根目录测试收集报错与杂物

**核实**
- **从仓库根直接 `pytest` 会报 2 个收集错误**（`python -m pytest --collect-only -q -p no:cacheprovider`）：
  1. `scripts/test_get_email_real.py` —— 它是"真机冒烟脚本"（docstring 自称 Usage 是 `conda run -n gaf python scripts/test_get_email_real.py`），文件名叫 `test_` 于是被 pytest 当成测试收集；`:29` `from core.config import AgentConfig` 在根路径下 `core` 解析到 `worker/src/core/config.py` 但没有 `AgentConfig` → `ImportError`。
  2. `worker/tests` —— `ImportPathMismatchError: tests.conftest`，根路径下 `worker/tests` 与其它 `tests` 目录的模块名 `tests` 冲突。
  - 结果是 CI 那三条命令（`.github/workflows/ci.yml:61` `pytest backend/`、`:122` `pytest worker/tests/`、`:139` `pytest scripts/tests/`）各跑各的没问题，**但任何人按习惯在根目录敲 `pytest` 都会先看到 2 个红色 ERROR**，容易误判为"测试挂了"。
  - `pyproject.toml:166` 只有 `addopts = ["-m", "not e2e"]`，**没有 `testpaths` 也没有 `norecursedirs`**。
- **`cache_dir` 那条已撤销**：上一版报告称 `pyproject.toml:151` 的 `cache_dir` 会触发 "Unknown config option" 警告。该行确实存在（`cache_dir = ".cache/pytest"`），但本轮复跑 `--collect-only` **没有复现**该警告，不作为问题列出。
- **根目录杂物**（均已被 `.gitignore` 覆盖，属"测试/Redis 运行留下的残留"，不是仓库内容）：
  - `MagicMock/`（8 月 23 日）、`worker/MagicMock/`（8 月 27 日，里面是 `__import__().find_exec_dir_by_id()`、`mock.debug_dir` 这类畸形目录名 —— MagicMock 被当路径用了）。`.gitignore:124-125` 有 `MagicMock/` 规则并注明"tests 会创建 mock 目录"。
  - `dump.rdb`（8 月 2 日），`.gitignore:96` 已覆盖。
  - `.opencode/`（junction，`.gitignore:179-182`）。
- **`opencode.json` 的结论要更正**：上一版建议把它放进 `.git/info/exclude`，**这是错的**。它是被跟踪的（`git ls-files` 命中），内容是 `{"$schema": "...", "instructions": [".skills/rules/env-hardrules.md", ".skills/rules/project_rules.md"]}`，指向的是仓库相对路径 —— 它是**面向所有贡献者的项目级配置，不是本机专用内容**，应当继续跟踪。

**根因（本轮实测定位）**
- `worker/tests/__init__.py` 存在（0 B），`backend/tests/__init__.py` 也存在（619 B，内含关闭登录限流的 `CustomTokenObtainPairView.throttle_classes = []`）。**但 `worker/` 本身没有 `__init__.py`**，于是 `worker/tests` 被 pytest 按"顶层包"导入为 `tests`，与 `backend/tests` 的模块名 `tests` 正面冲突；`worker/conftest.py:15` 又往 `sys.path` 插了 `worker/src`，让冲突在加载 conftest 时就爆出来。
- 只加 `testpaths` **不解决问题**：实测 `-o "testpaths=backend worker/tests"` 仍报 `ImportError while loading conftest 'worker/tests/conftest.py'` / `ImportPathMismatchError: ('tests.conftest', ...)`。
- `--import-mode=importlib` **也不解决问题**：实测 `-o "addopts=-m 'not e2e' --import-mode=importlib" backend worker/tests` 抛 `ValueError: Plugin already registered under a different name: ...worker\tests\conftest.py=<module 'tests.conftest' from '...backend\tests\conftest.py'>`。
- 同名文件扫描（三个套件合计）：仅 `conftest.py` 与 `test_verify_handler.py` 两处 basename 重复；`worker/tests` 内部没有重复 basename，也没有任何 `from tests.` / `import tests` / 相对导入，仓库其他位置也没有 `import worker` / `from worker`（`workers` 应用是另一个名字）。所以让 `worker.tests` 成为真正的包不会打破任何现有导入。

**改动**
1. **新建空文件 `worker/__init__.py`**（0 B，让它成为包，`worker/tests` 随之变为 `worker.tests`，不再与 `backend/tests` 撞名），**再加** `pyproject.toml` 的 `testpaths`：
   ```toml
   testpaths = ["backend", "worker/tests", "scripts/tests"]
   ```
   两者缺一不可。CI 零影响：`.github/workflows/ci.yml:61` / `:122` / `:139` 分别显式传 `backend/`、`worker/tests/`、`scripts/tests/`，显式路径优先于 `testpaths`；仓库内也没有任何文档用裸 `pytest`（已 `rg` 核查）。
2. `scripts/test_get_email_real.py` 改名（如 `scripts/smoke_bd2_get_email.py`），并更新 docstring 里的 Usage 与任何引用它的文档/CI。它是第二个根错误来源，本来就该手动跑，不该进测试收集。
3. 根目录 `MagicMock/`、`worker/MagicMock/`、`dump.rdb`：确认无进程占用后移入 `.trash/`（治理规则要求删除走 `.trash/` 而非硬删），不要直接 `rm`。`.gitignore` 里的规则**保留** —— 它们防的是同类残留再次落盘。
4. 顺便定位 `MagicMock` 目录的产生点：`rg -n "MagicMock\(" worker/tests backend/*/tests | rg -i "dir|path|mkdir"`，若能在测试里 `tmp_path` 化就一并修，否则至少加注释说明为何忽略。

**目的**
- 裸 `pytest` 不再给出误导性的 2 个 ERROR。
- 根目录恢复干净，符合"临时产物事后清掉"。
- 避免未来有人照错误建议把项目共享配置挪进本地 exclude。

**影响**
- `worker/__init__.py` 让 `worker` 成为包：影响 `worker/tests` 的模块名（`tests` → `worker.tests`），**但已核实没有外部代码依赖旧模块名**；`pytest worker/tests` 单跑不受影响（实测收集数不变）。
- `testpaths` 只影响"不带路径参数"的调用；CI 与现有脚本零影响。
- 重命名脚本：任何引用旧文件名的文档/快捷方式需同步（`rg -n "test_get_email_real" .` 先查一遍，含 `.md`）。
- 删杂物：只是本机磁盘，不涉及 git 历史。

**风险**
- 低。唯一实质风险是 `worker/__init__.py` 改变 `worker` 下模块的导入语义（`worker/src/core/...` 仍是靠 `worker/conftest.py` 的 `sys.path.insert` 进入，与包结构无关）。本轮已在 `worker/__init__.py` 就位的情况下把 `worker/tests` 全量跑通，未出现导入失败。
- 第二个注意点：`testpaths` 若写错路径，裸 `pytest` 会收集 0 个测试并给出提示，属快速失败。

**验证（全部为本轮实测）**
- 修复后裸收集：`pytest --co -p no:cacheprovider -o "testpaths=backend worker/tests scripts/tests"` → **4999/5488 collected、489 deselected、14.05s、0 error**（修复前 2929/3185、2 error）。
- 单跑不变：`pytest worker/tests --co -x` → 2085/2318、5.78s；`pytest worker/tests/test_retry.py worker/tests/test_compression.py -q` → 124 passed / 3.57s。
- 分套件对照：`testpaths=backend` 单独 → 2275/2500、6.08s、0 error；`testpaths=worker/tests` 单独 → 2085/2318、6.38s、0 error。
- `worker/tests` 全量：`pytest worker/tests -n 4 -q` → **18 failed / 2064 passed / 3 skipped / 66.93s**。18 个失败全部集中在 `worker/tests/test_recording.py`（`TestRecordingEngineCapture` ×2、`TestWindowsEventCapture` ×8）与 `worker/tests/test_uia_control_nodes.py`（×8），均为本机 Windows pynput/uiautomation 环境问题，**与本改动无关**（口径依据：失败文件与测试类与改动前的基线一致；注：`.trash/` 里没有留下改动前的 worker 基线文件，此处是"同文件同类"比对，不是逐条 diff）。
- `scripts/tests` 无 `__init__.py`、无 `conftest.py`，与 `backend` 合并收集 → 2914/3170、7.32s、0 error，无撞名。
- `git status --short` 应仍只有本次改动的文件，杂物消失后不应出现在 status（本来就被 ignore）。

**回滚**
- 删掉新建的 `worker/__init__.py`（0 B，无内容）。
- `pyproject.toml`：删掉 `testpaths` 一行。
- 脚本重命名：`git mv` 反向还原。
- 杂物：在 `.trash/` 里，需要时移回。

---

## 6. 测试速度专项的详细实测数据

### 6.1 后端

```
命令：python -m pytest backend -n 4 --durations=30 -q -p no:cacheprovider
结果：2 failed, 2257 passed, 2 skipped in 214.47s (3:34)
```
两个失败是既有问题（非本报告引入）：
- `backend/tests/test_integration.py::ResourcePackFlowIntegrationTests::test_resource_pack_create_and_activate`
- `backend/tests/test_resource_pack.py::ResourcePackAPITest::test_resource_pack_create`（`AssertionError: 400 != 201`，类定义在 `backend/tests/test_resource_pack.py:77`，用例在 `:101`）

setup 阶段 4 个 ~23s 条目，分散在不相关的 app 里（说明是 **per-worker** 而非 per-test）：
- `executions/tests/test_execution_api.py::ExecutionInterveneViewTests::test_missing_action_returns_400` 23.12s
- `gaf_ai/tests/test_feature_flags.py::FeatureFlagHelperTest::test_langgraph_returns_true_when_enabled` 22.89s
- `accounts/tests/test_accounts.py::TestCreateDefaultUser::test_create_default_user` 22.82s
- `gaf_ai/tests/test_retrieval_quality.py::RetrievalQualityTest::test_retrieval_top10_hit_rate` 22.31s

### 6.2 进程启动成本

- `django.setup()`（`config.settings.test`）= **2.33s**，其中包含 RAG 预热线程加载 fastembed ONNX（日志 "RAG retriever warmed up (embedding model loaded)"）。
- `-X importtime` 大户：daphne.server 793ms、config.celery 411ms、celery.app 388ms、django.urls 374ms、twisted asyncioreactor 328ms、autobahn.twisted 418ms。
- 4 个平凡测试：`-n 1` 6.12s / `-n 4` 8.47s（≈每 worker 2s 基线）。

### 6.3 建库成本与 `--reuse-db`

- 空库跑全部迁移（209 个迁移文件）：**25.3s**。
- Django 在 SQLite 下默认测试库是**共享内存库**（`django/db/backends/sqlite3/creation.py:20-22`），进程结束即消失 → 默认 `--reuse-db` 没有可复用的东西。实测后端全量加 `--reuse-db`：27s → 41s，**无提速**。
- 把测试库改成文件型（探针：`.trash/arch-probe/probe_settings.py` 覆盖 `DATABASES["default"]["TEST"]["NAME"]`）。**这三次探针都是单进程（`-n 1`）跑的**，不要据此推断 `-n 4` 的行为，`-n 4` 见下方实测：
  - 第 1 次（建库）：22.18s
  - 第 2 次（`--reuse-db`，仍做了 migrate）：24.63s setup
  - 第 3 次（`--reuse-db`，库已在）：**1.89s setup**
- **但单 worker 探针的好结果在 `-n 4` 下完全不成立**，全量对比：

  | 方案 | 结果 | 耗时 |
  |---|---|---|
  | 内存共享库（基线） | 2 failed, 2257 passed | 214.47s |
  | 文件型库 + `--reuse-db` | **93 failed**, 2166 passed | 304.78s |

  - 探测到的库文件名是 `test_reuse.sqlite3_gw0..gw3`，即 **Django 给每个 xdist worker 各建一个文件库**，"建一次复用"并未发生，首次成本 ×4。
  - 93 个失败不是随机的：串行复跑 `backend/protocol/tests/test_step_execution.py`（`-n 0`）仍 9/10 失败，stderr 为 `消息帧日志写入失败 (agent.status/outbound): database is locked` → `TimeoutError`。
  - 根因（已实测排除 pragma 假设）：`backend/protocol/consumers.py:100-120` 的 `_create_frame_log()` 是同步 ORM 写入、经 `sync_to_async` 在**线程**里用**另一条连接**执行；pytest-django `TestCase` 的外层未提交事务在文件库上持有写锁，线程侧等锁超时。把 `OPTIONS` 清空（去掉 WAL/`busy_timeout`/`IMMEDIATE`）后**仍是 9 failed in 72.40s**，所以 pragma 不是原因。
- 结论：**P0-1 原方案否决，其改写中的 (a) 也一并否决**；只保留 (b) `--no-migrations` 与 (c) 显式 `-n`。详见 §1 P0-1′。

### 6.3.1 `--no-migrations` 与 `-n` 并发度（①全量实测 + ③子代理实测）

| 方案 | 结果 | 耗时 |
|---|---|---|
| 基线 `-n 4`（内存库 + 迁移） | 2 failed, 2257 passed | 214.47s |
| **`-n 4 --no-migrations`** | **7 failed, 2252 passed, 2 skipped** | **151.41s（-29%）** |

- 单 app 降幅更大：`backend/executions` 25.98s → 9.39s（-64%），`backend/gaf_ai/tests` 167.48s → 141.28s（-16%）——说明建库成本是**固定成本**，在总时长越小的子集里占比越高。
- 7 个失败中 5 个同根因：`backend/accounts/migrations/0002_create_default_user.py` 是 `RunPython` 数据迁移，`--no-migrations` 不执行它，默认 `user/user` 账号不存在。全仓 `RunPython` 共 20 处，其余多为数据搬迁，测试不依赖。另有 2 个 `resource_pack` 失败在基线里本就存在（主会话正在修）。
- `-n` 并发度（`backend/executions --nomigrations`，③实测）：串行 8.92s / `-n 2` 11.88s / `-n 4` 14.50s / `-n auto`（32 核）34.34s。`ci.yml:61,122,139` 现用 `-n auto`，在本机是**反优化**；但必须在目标 CI runner 上复测后再定值。
- 迁移冒烟：`pytest backend -m integration` 单独跑有 7 失败（含上面 5 个默认用户相关），说明 marker 子集**存在顺序/隔离依赖**，不能直接当门禁。`-m unit` 只覆盖 331/2485（13.3%），同样不能作为唯一 CI 门禁。

### 6.4 Worker

- `pytest worker/tests -q --collect-only` → **0 collection errors，2085/2318 collected，5.14–5.37s**（本机 cv2 三包混装问题修好后的复测；修环境前那次是 42 collection errors / 951 of 1142 / 8.81s，见 P1-4）。
- 全量 `-n 4`：**2064 passed, 18 failed, 3 skipped, 66.93s**。18 个失败全部集中在 `test_recording.py`（`TestRecordingEngineCapture` ×2、`TestWindowsEventCapture` ×8）与 `test_uia_control_nodes.py`（×8），由本机 Windows 的 pynput（`ValueError: I/O operation on closed file`）/ uiautomation 环境引起，**不是被测代码回归**。此前那次 187.73s 是在 cv2 混装状态下跑的，不能作为基线。
- **可再省的大头（③子代理）**：
  - `worker/tests/test_nemu_keepalive.py` 有 6 处 `time.sleep(MIN_KEEPALIVE_INTERVAL_SEC + 0.5)`（`:149,170,190,210,230,256`），累计 ≈33s，占 worker 全量时长的一半以上 —— 应把 `MIN_KEEPALIVE_INTERVAL_SEC` 与 sleep 一起 monkeypatch，而不是真等。
  - `worker/tests/test_qa_views.py`（27 个用例）每个用例重做一次登录，属可共享的 fixture。

### 6.5 CI 与本地不一致

- CI（`.github/workflows/ci.yml:61,122,139`）用 `-n auto`。项目自己已经记录过：`-n auto` 在 16 worker 的机器上 MemoryError，`-n 8` 给 4–4.5x。建议 CI 固定 `-n 8` 并在文档里写明原因。
- CI 里**没有** `pre-commit run`，治理钩子与 CI 检查项数量也不一致（11 vs 25 vs 17 vs 10）—— 意味着"本地钩子拦下的东西 CI 不拦，CI 拦的本地钩子不拦"。
- 前端 CI 钉 Node 22，本地 Node 26 → 见 P0-3。

---

## 7. 落地顺序（建议）

**第 1 批：零风险、立竿见影（1–2 天）**
P0-2（禁 RAG 预热）→ P0-3（前端测试）→ P0-1′(b)(c)（`--no-migrations` + 显式 `-n`）→ P0-5（删死代码，需协调）→ P0-6（python_call）→ P2-6（仓库卫生）

> P0-1′(b)（`--no-migrations` 或建库下沉）单独一批做，需要先跑通全量验证不引入假绿。

**第 2 批：依赖与环境（2–3 天）**
P1-4（worker 依赖 + 修本机 cv2）→ P1-3（依赖单一来源）

**第 3 批：架构收敛（1–2 周）**
P0-4 + P1-1（调度收敛）→ P1-2（AI 可选）→ P1-5（execution_mode）

**第 4 批：前端与代码结构（按迭代滚动）**
P1-6 → P1-7 → P2-1 → P2-2 → P2-3 → P2-4 → P2-5

**需要主会话协调的**：无。P0-5 / P2-4 曾担心与主会话在改的 `orchestrator.py`、`pipeline_node_execution.py` 冲突，相关 commit（`aaaf4a5`、`d1315c7`、`bf00efd`、`3c5f4fd`）已经落地，本报告据此复核过行号，可以按批直接做。

---

## 8. 本次评审的边界与未验证项

- **只读**：未修改任何被跟踪的仓库文件。探针与临时输出在 `.trash/arch-probe/`（含 `probe_settings.py`、`probe_settings2.py`、`nomig.txt`、`test_db_probe.py`、`test_dbprobe2.py`、`test_probe.py`、`test_txcase_probe.py`、`collect_importlib.txt`、`worker_with_pkg_init.txt`、`worker_fail_new.txt`、`worker_init_py_untracked.py`），外加 `.trash/mig_probe.sqlite3*`、`.trash/arch-baseline-*.txt`。探针跑出来的测试库（`test_reuse.sqlite3*` 等，单个 1.5 MB）与空输出 `worker_fail_old.txt` 已删；`.trash/` 本身在 `.gitignore:168`，不进仓库。临时目录外的 `系统临时目录下的 dbname_probe.py` 已清。
- **唯一一处写过仓库内文件**：为验证 P2-6 的根因，曾临时新建空的 `worker/__init__.py`，验证完已移回 `.trash/arch-probe/worker_init_py_untracked.py`，仓库恢复原状。该文件本身即 P2-6 建议的改动之一。
- **未实测**：
  - `docker` 在本机不可用 → 部署类条目（P0-4、P2-5）全部是静态阅读结论。
  - P1-6 的 bundle 体积改善（只实测了现状）。
  - Worker 在 CI Linux 环境下的失败面（本机 18 个失败是本机 Windows 环境问题，CI 是否同样失败未验证）。
- **已修正的子代理结论 / 自身结论**：
  - "`.env` 里写着 `GAF_CELERY_MODE=eager`" → `.env` 未跟踪，不能作为仓库事实；改为"默认值在 `base.py:356`"。
  - "加 `--reuse-db` 就能提速" → 不成立（见 §6.3）。
  - "文件型测试库 + `--reuse-db` 能把 214s 降到 60–90s" → **实测否决**：93 failed / 304.78s（见 §6.3），已改写为 P0-1′。
  - "加 `testpaths` 就能消除根目录收集错误" → **实测否决**，必须同时新建 `worker/__init__.py`（见 P2-6）。
- **未覆盖**：
  - `backend/device_bridge/` 的深层逻辑（仅做了依赖层面的排查，见下）。
  - `gamestate` 的协议兼容性、前端各业务页面的逐页可用性 —— 属于功能正确性评审，不在架构优化范围内。
- **依赖层面的已知遗留**：`backend/device_bridge/` 作为独立进程的桥接层，与 `worker/` 存在协议与依赖重复（msgpack/websockets/adbutils 两边都有），本次只确认了"存在重复"这一层，没有量化收敛收益。

---

## 9. 复核结论

报告初稿完成后，另起一个独立审核子代理（不共享撰写上下文，只读仓库 + 报告原文）逐条对照代码行号与实测口径复核，结论为**整体成立，无伪造行号，无与仓库不符的事实**；以下几处被指出并已在本版修正：

| 位置 | 初稿问题 | 本版处理 |
|---|---|---|
| P2-1 | 初稿判断"`plugins` 与 `skills` 是同一件事、应合并" | **撤销**：核实为两个不同领域（可执行代码包 + 事件钩子 + 子进程沙箱 vs LLM 的 YAML 技能定义 + 社区市场），无任何外键/import 互引。改为只合并 `executions` 这个"有视图无模型"的空壳 app |
| P1-2 | 迁移编号错误 | 更正为 `0010_ai_stack_flag_default_false`（核实 `backend/settings/migrations/` 当前最新为 `0009_llm_config_custom_pricing`） |
| P0-5 | 死代码的行号区间有偏移 | 逐条重新定位并核对，改为精确行号 |
| P1-6 | 原写"44 个 locale 文件 / 1.1 MB" | 实测为 **46 个文件 / 993,431 B** |
| P1-7 | 子代理原称"4 对重复的 query hook" | 该说法**为假**；改为实测事实：`QueryClientProvider` 零调用方、5 个 `*Query.ts` 零调用方 |
| P2-5 | 原称"前端 nginx 可删" | **错误**；WhiteNoise 只服务 Django static，前端容器必须保留，改为"合并两份 nginx 配置" |
| P2-6 | 原建议 `testpaths` 单行修复、并建议把 `opencode.json` 挪进 `.git/info/exclude` | 两处均**实测/核实否决**：必须加 `worker/__init__.py`；`opencode.json` 是面向所有贡献者的项目配置，应继续跟踪 |
| P2-6 | 原列 `cache_dir` "Unknown config option" 警告 | 无法复现，**已撤销**该条 |

此外本版还补齐了两项初稿遗漏：根目录测试收集错误的**真正根因**（`worker/` 缺 `__init__.py` 导致 `worker.tests` 与 `backend/tests` 撞名，`--import-mode=importlib` 亦不能解决），以及 worker 测试里 ≈33s 的 `time.sleep` 与 27 次重复登录这两个可回收的耗时。

**证据分级说明**：本报告中的实测数据按来源标注 —— ① 本会话亲自运行；② 读代码/配置核实；③ 子代理实测。凡标 ③ 的条目，撰写时已做抽样复跑，但未逐条复现；采用前请以 ① 口径重跑一次。
