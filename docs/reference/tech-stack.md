---
maintainer: manual
source: pyproject.toml, uv.lock, frontend/package.json, .pre-commit-config.yaml
load_when: [L2 硬加载 (每次对话), 新功能, refactor]
priority: high
symptom:
- kb:tech-stack
- 技术栈
- stack-versions
- version-mismatch
- 开发环境
- pre-commit
- pytest
- uv
solution: 4 栈 (Python/Django/React/ADB) 版本速查 + 依赖清单 + Platform 栈 + 开发环境速查 (pre-commit/pytest/gaf_init); 版本兼容问题见 version-compat.md (v9.2 归一化)
related_files:
- frontend/package.json
- pyproject.toml
- uv.lock
- .pre-commit-config.yaml
- scripts/gaf_init.sh
- scripts/hooks/gaf_governance_batch.py
- docs/reference/version-compat.md
created_by: AI
generated: 2026-06-15
auto_updated: 2026-06-16
last_manual_edit: 2026-08-24
---

# GAF Tech Stack (v9.5 完整版 — L2 硬加载)

> **🆕 v9.5 (2026-07-21, spec-65)** — 从 L3 按需加载升级为 L2 硬加载 (每次对话 AI 必读)
> 用户反馈 "ai 每次都要找技术环境" → 升级 L2 + 补"开发环境速查"段 (§9-§12)
> AI 任务开工 L2 硬加载 → 答 stack versions + 开发环境 + 已知冲突

## 0. 4 栈结构总览

| 栈 | 语言/运行时 | 框架/库 | 关键版本 | 配置文件 |
|----|-----------|--------|----------|----------|
| **Backend** | Python 3.11 | Django 5.2 + DRF 3.15 + Channels 4.1 | 见下 | `pyproject.toml` 基础依赖 |
| **Frontend** | TypeScript 6.0 | React 19.2 + Vite 8.0 + Ant Design 6.4 | 见下 | `frontend/package.json` |
| **Agent** | Python 3.11 | 自研 (Pipeline Engine + Device Abstraction) | 见下 | `pyproject.toml` 的 `worker` extra |
| **Platform** | ADB / Win32 API / Cocoa / X11 | adbutils / pywin32 / comtypes / Xlib | 见下 | `worker/src/platforms/windows/` (agent 侧 Win) + `backend/device_bridge/platforms/{windows,macos,linux}/` (backend 侧抽象, P-028 ✅) + `worker/src/devices/adb/` (Android) |

**公共约束**:
- Python 版本必须 3.11+ (跨 backend + agent)
- Node 版本必须 20+ (vite 8 要求)
- Python 环境统一为仓库内 `.venv`（`uv sync --locked` 建，N188），跨平台同名

## 1. Backend 栈 (Django 5.2 + DRF 3.15)

### 1.1 关键依赖 (`pyproject.toml` 基础依赖)

| 包 | 版本范围 | 用途 |
|----|---------|------|
| `django` | `>=5.2,<5.3` | Web 框架 |
| `djangorestframework` | `>=3.15,<4.0` | REST API |
| `djangorestframework-simplejwt` | `>=5.3,<6.0` | JWT 鉴权 |
| `django-cors-headers` | `>=4.4,<5.0` | CORS |
| `django-filter` | `>=24.0,<25.0` | DRF 过滤 |
| `django-celery-beat` | `>=2.6,<3.0` | 周期任务 |
| `channels` | `>=4.1,<5.0` | WebSocket |
| `channels-redis` | `>=4.2,<5.0` | Channels layer（本机无 Redis 时自动降级为 InMemory） |
| `daphne` | `>=4.1,<5.0` | ASGI server |
| `celery` | `>=5.4,<6.0` | 异步任务 |
| `redis` | `>=5.0,<6.0` | 缓存 + 队列（可选，单机可不装） |
| `python-dotenv` | `>=1.0,<2.0` | .env 加载 |
| `Pillow` | `>=10.4,<11.0` | 图像处理 |
| `drf-spectacular` | `>=0.27,<1.0` | OpenAPI/Swagger |
| `cryptography` | `>=43.0,<44.0` | 加密 |
| `rapidocr-onnxruntime` | `>=1.3` | OCR (默认) |
| `paddleocr` | `>=2.9` | OCR (高精度备选) |
| `opencv-python-headless` | `>=4.10,<5.0` | 图像处理 (no GUI; 封顶 5.0: 5.x 移除 KAZE/AKAZE/BRISK 绑定) |
| `chromadb` | `>=0.4.0` | 向量数据库 (RAG) |
| `pyotp` | `>=2.9,<3.0` | OTP (2FA) |
| `requests` | `>=2.31,<3.0` | HTTP client |

### 1.2 dev extra 额外依赖

| extra | 额外依赖 | 用途 |
|------|---------|------|
| `dev` | `ruff` `pre-commit` `pytest` `pytest-django` `pytest-asyncio` `pytest-xdist` `pytest-cov` `factory-boy` `playwright` | 开发与测试 |

> GAF 是单机工具，只有一套环境：`uv sync --locked --extra dev --extra worker`。
> 没有 `prod` 配置、没有容器镜像、没有反向代理层。运行即 `daphne`（daemon 拉起）。

### 1.3 Django 5.2 关键变化

- **N86**: `DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'` — 必设
- **N91**: `MIDDLEWARE` 中 `tasks.trace_middleware.TracingMiddleware` 注入 trace_id
- **DRF 3.15**: `DEFAULT_THROTTLE_CLASSES` 支持 scope-based
- **Channels 4**: `AsyncWebsocketConsumer` 替代旧 `JsonWebsocketConsumer`

## 2. Frontend 栈 (React 19.2 + Vite 8.0 + Antd 6.4)

### 2.1 关键依赖 (`frontend/package.json` dependencies)

| 包 | 版本 | 用途 |
|----|------|------|
| `react` | `^19.2.6` | UI 框架 |
| `react-dom` | `^19.2.6` | DOM renderer |
| `react-router-dom` | `^7.15.1` | 路由 |
| `antd` | `^6.4.2` | UI 组件库 |
| `@ant-design/icons` | `^6.2.3` | 图标 |
| `axios` | `^1.16.1` | HTTP client |
| `@tanstack/react-query` | `^5.100.10` | 数据获取 (替代 SWR) |
| `zustand` | `^5.0.13` | 状态管理 |
| `@xyflow/react` | `^12.10.2` | Pipeline 编辑器 |
| `@monaco-editor/react` | `^4.7.0` | 代码编辑器 |
| `react-intl` | `^10.1.7` | i18n |
| `dayjs` | `^1.11.20` | 日期 |
| `recharts` | `^3.8.1` | 图表 |
| `monaco-editor` | `^0.55.1` | 编辑器核心 |
| `@fullcalendar/*` | `^6.1.20` | 日历 |
| `react-resizable-panels` | `^4.11.1` | 布局 |
| `zxcvbn` | `^4.4.2` | 密码强度 |

### 2.2 devDependencies

| 包 | 版本 | 用途 |
|----|------|------|
| `typescript` | `~6.0.2` | 类型系统 |
| `vite` | `^8.0.12` | 构建工具 |
| `vitest` | `^3.1.0` | 测试 |
| `@testing-library/react` | `^16.3.0` | 组件测试 |
| `eslint` | `^10.3.0` | 代码检查 |
| `typescript-eslint` | `^8.59.2` | TS lint |

### 2.3 关键 scripts

```json
{
  "dev": "vite",                  // 开发服务器
  "build": "tsc -b && vite build",// 生产构建
  "lint": "eslint .",
  "test": "vitest run",           // 一次性测试
  "test:watch": "vitest",         // 监视模式
  "test:coverage": "vitest run --coverage"
}
```

### 2.4 Vite 8 关键变化

- **N86**: 端口默认 5173,可通过 `vite.config.ts` 改
- **N91**: HMR 在 `frontend/src/api/*.ts` 修改不触发,需重启 dev server
- **Antd 6**: 主题 token API 变更 (从 v5 升级必看)

## 3. Agent 栈 (Python 3.11 自研)

### 3.1 关键依赖 (`pyproject.toml` 的 `worker` extra)

| 包 | 版本范围 | 用途 |
|----|---------|------|
| `websockets` | `>=12.0` | WebSocket 客户端 (与 backend 通信) |
| `numpy` | `>=1.24.0` | 数组 |
| `adbutils` | `>=1.2.0` | ADB 高级封装 |
| `mss` | `>=9.0.0` | 跨平台截图 |
| `pynput` | `>=1.7.6` | 全局键盘/鼠标事件监听 (C2 录制功能) |
| `uiautomation` | `>=2,<3` | Windows UI Automation |
| `msgpack` | `>=1.0.0` | WS 大帧压缩 (spec-42/TD-287) |

图像与 OCR 用基础依赖，不在 `worker` extra 里重复声明：`opencv-python-headless`
（不装 `opencv-python`，两者都写 `site-packages/cv2`）、`Pillow`、`rapidocr-onnxruntime`。
Windows 相关的 `pywin32` / `comtypes` 也在基础依赖里 —— backend 进程同样 import 它们。

### 3.2 自研模块 (无外部依赖)

| 模块 | 路径 | 职责 |
|------|------|------|
| Pipeline Engine | `worker/src/engine/` | 节点注册 + DAG 执行 |
| Device Abstraction | `worker/src/devices/` | 跨平台统一接口 |
| Recognition | `worker/src/recognition/` | OCR + template + feature |
| Monitor | `worker/src/monitor/` | CPU/内存/截图 |
| Client | `worker/src/client/` | WebSocket 客户端 |

## 4. Platform 栈 (跨平台抽象)

> **v9.4 (2026-07-19, spec-39 Phase 8)** — 同步 TD-281 路径漂移修复: macOS/Linux 实际在 `backend/device_bridge/platforms/` (非 `worker/src/devices/`)
>
> **范围限定 (单机化收尾)** — 这里的「跨平台」只指**设备控制层**: 同一套接口能驱动
> Windows / macOS / Linux 上的设备与模拟器。**安装与启动只支持 Windows**:
> GAF 是单机 Windows 工具，`setup-dev-env.ps1`、`gaf_daemon.py` 与桌面客户端都只做
> Windows 形态。`backend/device_bridge/platforms/{linux,macos}` 保留，是因为设备控制
> 要跨平台，不是因为部署要跨平台。

| 平台 | 截图 | 输入 | 实现位置 (实际代码) |
|------|------|------|------|
| **Windows** | WGC (Windows Graphics Capture) / BitBlt / PrintWindow / DXGI / LDOpenGL | Win32 SendInput / PostMessage / RegisterHotKey / minitouch | `worker/src/platforms/windows/` (agent 侧, 完整) + `backend/device_bridge/platforms/windows/` (backend 抽象) |
| **macOS** | CGWindowListCreateImage (Quartz) + screencapture CLI | CGEventPost (Quartz Event) | `backend/device_bridge/platforms/macos/` (P-028 ✅, backend 侧; agent 侧暂无 macOS 实现) |
| **Linux** | XGetImage + xdg_portal (grim/gnome-screenshot); XShmGetImage 回退到 XGetImage | XTest (python-xlib) | `backend/device_bridge/platforms/linux/` (P-028 ✅, backend 侧; agent 侧暂无 Linux 实现) |
| **Android 模拟器** | ADB screencap | ADB input | `worker/src/devices/adb/` (agent 侧) |
| **Android 真机** | scrcpy | ADB input | `worker/src/devices/adb/` (agent 侧) |
| **iOS 模拟器** | idb | idb | (待 M2) |
| **Web 浏览器** | Playwright | Playwright | (待 M2) |

**Platform Capabilities API**:
- `backend/agents/urls.py: devices/platform-capabilities/`
- 返回当前 Agent 支持的平台 + 能力清单 (截图/输入/OCR)
- 跨平台兼容性检查 `devices/check-compatibility/`

## 5. 数据库与中间件

| 组件 | 版本 | 用途 | 配置文件 |
|------|------|------|----------|
| SQLite (WAL) | `>=3.8` | 主库 | `backend/config/settings/base.py` |
| Redis | `>=6.0` | 缓存 + Celery + Channels（**可选**：缺省 `GAF_CHANNEL_LAYER=auto`，探不到就降级为进程内 InMemory channel layer + `memory://` broker，启动日志打 WARN） | `CELERY_BROKER_URL` |
| MinIO / S3 | (latest) | 对象存储（可选） | `AWS_*` env vars |

## 6. 版本兼容问题 (v9.2 归一化到 version-compat.md)

> **v9.2 归一化 (2026-07-15)**: 本节原含"AI 用错版本 5 种情况" + "速查决策树" + "已知实现问题" + "维护期修复", 与 `version-compat.md` §5/§6/§8/§9 重复。已删除, 单一权威源在 `version-compat.md`。
> **加载时机**: 涉及版本/依赖决策时 L3 按需加载 `version-compat.md` (N137/N144 等版本坑)。

## 7. Python 环境 (uv 单一来源)

```bash
# 依赖真源：pyproject.toml + uv.lock
# 同步后端 + worker + 开发/测试工具：
uv sync --locked --extra dev --extra worker

# 运行命令：
uv run --no-sync pytest backend/ -n 4 -q
uv run --no-sync pytest worker/tests/ -n 4 -q
```

裸机一键脚本 `scripts/setup-dev-env.ps1` 用 Miniconda 只提供基础 Python 解释器
（**不建 conda env**），再用 PATH 上的 `uv` 跑 `uv sync --locked` 建立仓库内 `.venv`
—— 运行环境只有 `.venv` 一个。Redis 不是必需项，脚本默认**不装**（显式加
`-IncludeRedis` 才装）：后端用进程内 channel layer，单机安装形态就是这样，见
`docs/architecture/desktop/deployment-design.md` §2.1.1。

## 8. 维护期修复 (M1.A 待办)

- [ ] 自动从 requirements 文件重生成 (但本文件已改 manual,不再自动)
- [ ] 升级 Django 6 时重写本表 (M2.H)
- [ ] Antd 7 升级测试 (M2.H)

---

## 9. 开发环境速查 (v9.5 新增 — AI 每次对话必读)

> **来源**: spec-65 (2026-07-21) 用户反馈 "现在没地方说明 gaf 用的技术环境, 为啥 ai 每次都要找"
> **目的**: AI 任务开工前不用 Glob/Read 探索 pyproject.toml / package.json / .pre-commit-config.yaml, 直接读本段即可

### 9.1 Python 环境 (仓库内 .venv)

```bash
# 仓库根执行一次（版本由 pyproject.toml + uv.lock 决定）
uv sync --locked

# 显式调用解释器（Windows；Linux/macOS 为 .venv/bin/python）
.venv\Scripts\python.exe -m <command>

# Python 版本约束: 3.11+ (backend + agent 共用)
# Node 版本约束: ^20.19.0 || >=22.12.0 (vite 8 要求, engines 字段在 frontend/package.json)
```

### 9.2 pytest 配置 + 命令

**配置位置**: `pyproject.toml [tool.pytest.ini_options]`

```toml
[tool.pytest.ini_options]
DJANGO_SETTINGS_MODULE = "config.settings.test"
python_files = ["tests.py", "test_*.py", "*_tests.py"]
pythonpath = ["backend"]  # N150 fix: 让 Django settings 可导入
cache_dir = ".cache/pytest"
```

**关键命令** (按 N177 分级测试策略):

| 改动规模 | 命令 | 基线 |
|---------|------|------|
| 小修改 (1-3 文件, 单 app) | `pytest backend/<app>/` | < 60s |
| 中修改 (4-10 文件, 跨 app) | `pytest backend/<app1>/ backend/<app2>/ backend/tests/test_integration.py` | < 120s |
| 大修改 (>10 文件 / DB 迁移 / API 契约) | `pytest backend/ -n 8` | < 600s |
| 循环模式每 2 spec 全套回归 | `pytest backend/ -n 8` | < 600s |

**pytest-xdist 并行化** (spec-65 / TD-308-A, 2026-07-21):
- dep: `pytest-xdist>=3.5,<4.0` (在 `pyproject.toml [project.optional-dependencies] dev`)
- `-n 8` 固定 8 workers 并行 (spec-70 TD-314: `-n auto` 16 workers 触发 screenshot tests MemoryError, 改 `-n 8` 内存可控, 4-4.5x 加速)
- 大修改 + 循环模式必加 `-n 8`, 小/中修改不必加 (启动开销 1-2s)

**测试文件统计**: backend 108 + agent 65 + frontend 11 = 184 个 test_*.py

### 9.3 前端测试 + lint

```bash
cd frontend
npm run test          # vitest run (一次性)
npm run test:watch    # vitest (监视模式)
npm run test:coverage # vitest + coverage
npm run test:e2e      # playwright test --config=e2e/playwright.config.ts
npm run lint          # eslint .
npx tsc -b --noEmit   # 类型检查 (修改 .tsx 后必跑)
```

### 9.4 pre-commit hook 清单

**挂载了哪些 hook 以 `.pre-commit-config.yaml` 为准，检查条目以
`scripts/hooks/gaf_governance_batch.py` 的 `CHECKS` 为准，本文不复述清单**
（历史上这里抄过一份，随 TD-377 折叠过时过一次，TD-393 修过一次，2026-12-24 再删一遍）。

只留本仓的判据：

- **条数与分流**：见 `docs/architecture/cross-cutting/pre-commit-stages.md` §3。
  原 `sync_skills` 检查已于 2026-12-22 随 `.skills/` 迁移删除。
- **commit 热路径无 advisory 项**：2026-12-24 起 `--warn` 降级段与参数机制已删除——`check_session_active` /
  `check_claimed_rules` 升为硬拦（它们失败就是真问题），
  `check_doc_path_drift` 连同另两项纯文档校验挪到 pre-push。热路径失败即拒绝 commit。
  `check_3step_evidence` 2026-12-25 移出热路径（其「每日证据目录」判据已无规则来源），
  2026-12-26 连同其余判据（可执行命令 / 历史目录占位符 / 模板齐全）全部并入
  `check_evidence_completeness` 后删除，证据链只剩这一个闸门。
- **后端 ruff 不走 pre-commit**：钩子已摘，门禁只接零噪声的 `F821`（`py-undefined-names` 步），
  其余规则手动跑；原因与手动命令见
  `docs/architecture/cross-cutting/pre-commit-stages.md` §4。
- **本仓没有 `precommit-manifest.json`**：2026-12-24 删除了这份空壳（`checks: []`、无 `build`）
  与消费它的空转 hook；需要静态检查门禁时按 §4 重建。注意 `gate.py` **不校验**
  子模块挂载/指针，别当挂载门禁用。
- **post-commit 四检全是 advisory**（always exit 0，git 限制不能阻断 commit，不构成门禁）。

取舍理由（为什么折叠、为什么两条必须独立、静态检查为什么不在门禁里）见
`docs/architecture/cross-cutting/pre-commit-stages.md`。

### 9.5 gaf_init 工作流入口

**位置**: `scripts/gaf_init.ps1`（Windows，需 PowerShell 7+）/ `scripts/gaf_init.sh`（Linux/macOS，同一套步骤）
**触发**: AI 任务开工前 (硬约束入口)
**两种模式**:
- `pwsh scripts/gaf_init.ps1` (默认 --fast): L1 硬加载 + L2 文件清单校验 + session active, < 1s
- `pwsh scripts/gaf_init.ps1 --full`: 先跑 full-only 块再跑 fast 块, ~5s
- `--sync-context` / `--fast --sync-context`: 额外刷新 `.ai-memory/ref/session-context.md`。该文件是 tracked 的，默认 `--full` 不写它，否则跑一次启动就多一份脏工作树

步骤序列与实现细节**以脚本头部 docstring 为准**（本节不抄步骤表，避免两处漂移）。

**fast 块必含**: UTF-8 强制 (N92) → `.venv` 校验 (N188) → dep 校验 → L1 硬加载
`failure-modes.md`（失败 exit 1，不许 fallback）→ L2 文件清单校验（缺失仅 WARN）
→ P5 正文行数上限（frontmatter `p5_max_lines`，脚本兜底 190）→ session active (24h TTL)。

**full-only 块额外做**: pre-commit 自动安装 + hook 安装、sync_ai_memory、dev-skills 挂载校验
(`dev-skills/AGENTS.md` 存在性, 缺失提示 `git submodule update --init dev-skills`)、
sync_session_context、build_memory_index (C1 hybrid search, chromadb)、
sync_docs_index --check (90 天 stale 警告)、doc_health_check (7 维度扫描, < 2s)。

### 9.6 AI 任务工作流 (dev-skills 通用集 + GAF 专属技能)

> 2026-12-22 起通用技能集迁出到 `dev-skills/` 子模块, 原 `gaf-orchestrator` 决策树
> （路由到 gaf-task-execution / gaf-reflect-and-evolve / gaf-knowledge-base）已随之删除。
> 下面按现结构描述。

```
1. pwsh scripts/gaf_init.ps1 (硬约束入口; Linux/macOS 用 bash scripts/gaf_init.sh)
2. 入口规则: dev-skills/AGENTS.md (L0) + 本文件 AGENTS.md (GAF 专属规则)
3. L2 硬加载 (v9.5): ai-operating-handbook.md + tech-stack.md (本文件)
4. 通用开发任务: 按 dev-skills/AGENTS.md §2 的路由表找该读哪份 SKILL.md
5. 流水线任务诊断: skills/pipeline-task-diagnosis/SKILL.md (GAF 专属)
6. L3 按需加载: sync_ai_memory.py --query <symptom> + version-compat.md + docs-index.md
7. 执行: 写代码 + 3 步 evidence + lessons (如新坑)
8. commit: 按 §3.4 spec 粒度自决 commit，直接 `git commit -m "..."`（不要 `--no-verify`；session 校验已由 pre-commit 的 `check_session_active` 覆盖；`gaf-commit.sh` 仅 Linux/macOS 需要）
9. 反思: dev-skills/docs/code-standards.md「任务反思分级清单」(小/中/大分级)
```

> 第 4、9 步是通用层的正文，这里只给路由；第 5、8 步是本仓判据（`pipeline-task-diagnosis`
> 技能、spec 粒度 commit）。

### 9.7 关键路径速查 (AI 不用 Glob 找)

| 用途 | 路径 |
|------|------|
| AI 入口 (L0 通用规则) | `dev-skills/AGENTS.md` |
| AI 操作手册 (L2 硬加载) | `.ai-memory/meta/ai-operating-handbook.md` |
| 失败模式索引 (L1 硬加载) | `.ai-memory/meta/failure-modes.md` |
| 项目规则 | `rules/project_rules.md` (硬约束: `rules/env-hardrules.md`) |
| GAF 专属技能 | `skills/` |
| 通用技能 | `dev-skills/skills/` |
| Y/N 矩阵索引 | `.ai-memory/meta/yn-matrices.md` |
| 项目状态 | `docs/project-status.md` |
| 活跃 TD | `docs/archive/active-tech-debt.md` |
| 已修 TD | `docs/archive/fixed-tech-debt.md` |
| spec 文件 | `docs/specs/archived/` (全部已归档) |
| pytest 配置 | `pyproject.toml [tool.pytest.ini_options]` |
| 前端依赖 | `frontend/package.json` |
| pre-commit | `.pre-commit-config.yaml` |
| Django settings | `backend/config/settings/base.py`（单机安装唯一运行环境，无 dev/prod 之分；`test.py` 只给 pytest） |
| Django urls | `backend/config/urls.py` + 各 app `urls.py` |
| 后端 conftest | `backend/conftest.py` |
| 服务管理页 (系统页签) | `/system/services` → `frontend/src/pages/System/ServicesPage.tsx` (API: `backend/monitors/views.py` `services_view`/`service_logs_view`) |
| 服务终端日志 | `debug/system/services/<name>.log` (daemon 捕获, 5MB 轮转 `.log.1`) + 各服务原生日志 `debug/YYYYMMDD/<app>/system/` |
| 统一文件日志检索 | `GET /api/v2/logs/files/?service=backend&filter=error` (服务终端+原生日志 tail/报错过滤, 日志中心"应用日志"tab + AI 调试共用) |
| 服务健康快照 | `debug/health-status.json` (services/processes/log_errors, daemon 每 15s 写) |

---

**manual 模式标记** (与 v8.4 之前 auto 模式对比):
- ❌ `<!-- end of auto-generated section -->` 标记缺失
- ✅ AI 修改后必查 front matter `last_manual_edit` 字段
- ✅ 加新依赖时,本表手动同步
- ✅ 不再被 sync_ai_memory 自动覆盖为 stub (M1.A.1 修复)
- ✅ **v9.5 升级 L2 硬加载**: AI 每次对话必读本文件 (不用 Glob 探索 pyproject.toml 等)
