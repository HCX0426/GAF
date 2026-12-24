# GAF - General Automation Framework

通用桌面自动化框架，支持 Windows 窗口控制和 Android 模拟器控制。

**GAF 是单机工具，不是服务端产品。** 一台机器装一套，管控这台机器上连着（或在本机
跑着）的安卓设备与模拟器。不提供服务器 / 容器 / 公网部署，也没有多机协同、跨机调度、
远程纳管这些形态 —— 有几台机器就装几份，各管各的。

## 项目结构

```
GAF/
├── backend/          # Django 后端（REST API + WebSocket, 17 个 app）
├── frontend/         # React 前端（Web, 44 页面）
├── worker/           # Worker 进程（设备控制、任务执行、录制）
├── desktop/          # Electron 桌面客户端
├── docs/             # 项目文档
│   ├── architecture/ #  架构总览/最优方案/业务×架构映射
│   ├── business/     #  业务 9 模块（任务/设备/资源/账户/运维/AI/系统等）
│   ├── standards/    #  开发规范（API 契约/前后端约定）
│   ├── specs/        #  spec 索引 + 归档（active/archived）
│   ├── archive/      #  技术债/已完成功能/健康报告/spec-context
│   ├── health/       #  月度健康检查
│   └── reference/    #  技术栈/数据流/CLI 速查
├── .ai-memory/       # AI 记忆库（lessons/ops/plan/meta/knowledge）
├── AGENTS.md         # AI 入口（L0 常驻唯一权威入口：项目规则 + 指针）
├── rules/            # AI 行为约束（project_rules / env-hardrules）
├── skills/           # GAF 专属技能（pipeline-task-diagnosis）
├── dev-skills/       # 通用开发技能集（git 子模块，入口 dev-skills/AGENTS.md）
├── scripts/          # 开发脚本（gaf_services.ps1 统一服务管理 / gaf_init / setup-dev-env 等）
├── resources/        # 资源包示例（Arknights/BrownDust-II）
└── .env.example      # 环境配置模板
```

### 目录命名：Device / Worker / Agent

GAF 术语已归一化（OQ-10）：**执行节点/进程改称 Worker**，"Agent" 一词保留给 AI 智能体（`backend/gaf_ai`）。三者清晰：**Device**（被控 PC/模拟器）/ **Worker**（执行节点/进程）/ **Agent**（AI 智能体）。

| 目录                           | 职责                                                                              | 是否 Django app | 典型文件                                                                   |
| ---------------------------- | ------------------------------------------------------------------------------- | ------------- | ---------------------------------------------------------------------- |
| `GAF/worker/`                | **独立的 Worker 进程**。实际执行设备控制（截图/输入）、Pipeline 任务、录制回放。通过 WebSocket 与 backend 通信。   | 否             | `worker/src/devices/`, `worker/src/engine/`                            |
| `GAF/backend/device_bridge/` | **后端设备桥接抽象层**。统一 Device/Window/Emulator 的发现、截图、输入、验证能力；"bridge" 仅为包名，不承载执行节点语义。 | 否（辅助包）        | `backend/device_bridge/platforms/`, `backend/device_bridge/discovery/` |
| `GAF/backend/workers/`       | **Django app**。管理 Worker/Device 数据模型、REST API、WebSocket consumers、迁移文件。         | 是             | `backend/workers/models.py`, `backend/workers/views.py`                |

> 历史路径说明：`workers` app 对外 REST 路由仍为 `/api/v2/agents/`、`/api/v2/devices/`，WebSocket 仍为 `ws/protocol/agents/`，Worker 进程 CLI 参数仍为 `--agent-token`（未随目录改名，保持兼容）。

## 快速开始

### 环境要求

- Windows 10/11

- PowerShell 5.1+

- 至少 20GB 可用空间（D 盘）
- Redis 由 `scripts/setup-dev-env.ps1` 装到 `D:\code\environment\redis`，daemon 启动时自动拉起，不用单独装

### 一键部署开发环境

```powershell
# 以管理员身份打开 PowerShell，进入项目目录
cd d:\code\GAF

# 运行部署脚本（自动安装 Git/Redis/Miniconda/Node.js，再用 uv sync 建仓库 .venv）
powershell -ExecutionPolicy Bypass -File scripts\setup-dev-env.ps1
```

部署完成后，所有软件都落在 `D:\code\environment`，不会污染 C 盘。

### 一键启动 (唯一实例, N194)

```powershell
# 启动 Redis + Backend + Worker + Frontend (启动前自动杀已有实例, 确保唯一)
powershell -ExecutionPolicy Bypass -File scripts\gaf_services.ps1 start

# 停止全部 (反向: Frontend → Worker → Backend → Redis)
powershell -ExecutionPolicy Bypass -File scripts\gaf_services.ps1 stop

# 重启全部
powershell -ExecutionPolicy Bypass -File scripts\gaf_services.ps1 restart

# 查看状态
powershell -ExecutionPolicy Bypass -File scripts\gaf_services.ps1 status

# 看日志
powershell -ExecutionPolicy Bypass -File scripts\gaf_services.ps1 logs
```

`gaf_services.ps1` 是兼容层，实际委托 `scripts/gaf_daemon.py`。也可以直接调 daemon：

```powershell
python scripts/gaf_daemon.py start     # 后台启动全部 + 看门狗，立即返回
python scripts/gaf_daemon.py status    # daemon + 各服务状态
python scripts/gaf_daemon.py stop      # 停全部
python scripts/gaf_daemon.py daemon    # 前台模式（调试用，Ctrl+C 退出）
```

daemon 会依次拉起 Redis、backend（daphne，定时任务在同一进程内按 `config/celery.py` 的
`beat_schedule` 跑，不需要单独的 worker / beat 进程）、Worker、前端。

Linux/macOS 用 `bash scripts/start_gaf_unix.sh`（不保证唯一实例）。

### AI 工作流入口 (gaf\_init)

AI 开始工作前必跑的硬约束入口（v9.0），用于 L1 硬加载 failure-modes.md + session active + KB 同步。

```powershell
# Windows PowerShell 7.x (推荐, 原生支持)
pwsh scripts/gaf_init.ps1 --fast   # < 1s, 仅 L1 + session
pwsh scripts/gaf_init.ps1 --full   # < 5s, 含 pre-commit / sync_ai_memory / dev-skills 挂载校验 / L2 校验

# Linux/macOS 或 Windows git bash
bash scripts/gaf_init.sh --fast
bash scripts/gaf_init.sh --full
```

`.ps1` 版本自动定位仓库 `.venv`；缺 `.venv` 时直接报错并提示先跑 `uv sync --locked`，不会静默退回系统 python。

### 质量门禁

分层口径（pre-commit / fast / full / CI）见 `dev-skills/skills/quality-gates/SKILL.md`；
GAF 的步骤命令只在 `gate-manifest.json`，跑法与分层口径见
`docs/reference/cli-cheatsheet.md` §1.2b，本文件不复述。

### 手动启动（逐进程调试用）

平时用上面的 daemon 一键启动即可；只有要单独调某个进程时才逐个起。

```powershell
# 1. Redis
cd D:\code\environment\redis
.\redis-server.exe

# 2. 后端（新终端）
cd d:\code\GAF
.\.venv\Scripts\python.exe backend\manage.py migrate
.\.venv\Scripts\python.exe backend\manage.py runserver

# 3. Worker（新终端）
cd d:\code\GAF\worker
& ..\.venv\Scripts\python.exe -m src --agent-token <AGENT_TOKEN>
# TD-338: 本地开发需先生成 worker token (GAF_ALLOW_LOCALHOST_BYPASS 默认禁用)
#   curl -X POST http://127.0.0.1:8000/api/v2/accounts/auth/login/ \
#     -H "Content-Type: application/json" \
#     -d '{"username":"admin","password":"admin123"}'  # 拿 JWT
#   curl -X POST http://127.0.0.1:8000/api/v2/agents/<id>/generate-token/ \
#     -H "Authorization: Bearer <JWT>"                  # 拿 worker token（REST 路由保持 /agents/ 历史路径）
# TD-339: worker 自带单例锁, 已有 worker 在跑会 exit(1), 调试用 --skip-singleton-check 绕过

# 4. 前端（新终端）
cd d:\code\GAF\frontend
npm run dev

# 5. 桌面客户端（新终端）
cd d:\code\GAF\desktop
npm run dev
```

## 技术栈

| 层      | 技术                                                                           |
| ------ | ---------------------------------------------------------------------------- |
| 后端     | Django 5.2 + DRF + Django Channels + Celery（eager 模式，无独立 worker）+ Redis |
| 前端     | React 19 + TypeScript + Vite + Ant Design + Zustand                          |
| 桌面客户端  | Electron                                                                     |
| 数据库    | SQLite + WAL（零配置，单机部署 < 100 并发）                                              |
| Worker | Python 3.11 + Win32 API + OpenCV + adbutils + RapidOCR + mss/pynput/comtypes |

## 单机边界

- 不提供服务器部署、容器镜像、反向代理配置、公网暴露方案 —— 这些形态对本产品没有意义。
- 数据（SQLite + `debug/` + `.trash/`）全在本机，不出机器；没有云同步、没有远程纳管。
- 换机器 = 重装一套 + 拷 `db.sqlite3` 与 `resources/`；不做集群、不做高可用。
- 需要多台机器一起管？每台各装一份，各自管各自连的设备。

## License

MIT
