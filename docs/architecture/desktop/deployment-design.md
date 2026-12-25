---
summary: GAF 单机安装与自启（安装 / 启动 / 备份 / 端口）
applies_to: ['architecture', 'design', 'deployment']
key_decisions:
  - 单机工具定位：一机一套安装，不提供服务器/容器/公网部署
  - 数据备份策略（SQLite 快照 + 定时任务）
  - 运行形态 × 服务必要性矩阵（§6，与 overview §十五 同步）
last_updated: 2026-12-23
---

# GAF 单机安装与自启

> 版本：2.1 | 2026-12-26 补「一份配置 + 一个调试开关」的运行语义（§0.1）。
>
> 历史：2.0（2026-12-23）从「三种部署模式」改为单机叙事，删掉 Docker Compose / Nginx /
> 远程多机 / systemd 部署——这些形态对本产品不成立，**不是待实现项**。

## 0. 定位：GAF 是单机工具

GAF 管控**这台机器上**连着（或在本机跑着）的安卓设备与模拟器。所以：

| 不做 | 为什么 |
|------|--------|
| 服务器部署、容器镜像 | 产品只跑在用户自己的桌面机上，没有「服务端」这个角色 |
| 反向代理（Nginx 等） | 前端与后端都在 localhost，同源直连，不需要网关 |
| 公网暴露 / TLS 强制 | 不出机器，没有公网入口；`wss://` 只在 Agent 需要加密时可选 |
| 多机协同 / 远程纳管 | 有 3 台机器就装 3 份，各管各自连的设备 |
| 集群 / 高可用 / PG 迁移 | 单机 SQLite + WAL 就够，数据量级到不了要换库 |

一句话：**装 → 启动 → 浏览器开 localhost**。换机器 = 重装一套 + 拷数据目录。

### 0.1 一份配置 + 一个调试开关

没有「开发环境 / 生产环境」两轨：`DJANGO_SETTINGS_MODULE` 只有一个值
`config.settings`（`backend/config/settings/__init__.py` 转出 `base.py`）。
本机调试与否只由 `.env` 的两个布尔开关决定，功能集合完全相同：

| 开关 | 作用 | 默认 |
|------|------|------|
| `DEBUG=1` | Django `DEBUG`：热重载、详细报错页、traceback 透出 | `False` |
| `GAF_DEBUG=1` | 业务调试档：按次落 `<DEBUG_DIR>/` 执行目录、`screenshots` 入库 | `0` |

两者相互独立——想只看报错页不开业务调试档，或反过来，都行。`test.py` 只给 pytest 用
（内存 Channel Layer），不是第三个运行环境。所以本机装完只需要决定这两个开关，
不存在「切到 prod 配置」这一步。

监听地址固定 `127.0.0.1`（`ALLOWED_HOSTS` 缺省 `localhost,127.0.0.1`），
不出机器即无公网暴露面。

---

## 1. 安装

### 1.1 系统要求

| 组件 | 最低要求 | 推荐配置 |
|------|---------|---------|
| 操作系统 | Windows 10 64-bit | Windows 11 64-bit |
| Python | 3.11 | 3.11 |
| Node.js | 20 LTS | 20 LTS |
| Redis | 可选 | 可选（缺则自动降级为进程内 channel layer，见 §2.1.1） |
| 内存 | 4 GB | 8 GB |
| 磁盘 | 2 GB | 10 GB |

### 1.2 一键装环境（Windows，推荐）

以管理员身份打开 PowerShell，进入项目根目录：

```powershell
cd <项目根>
powershell -ExecutionPolicy Bypass -File scripts\setup-dev-env.ps1
```

脚本会：
- 把 Git、Miniconda、Node.js 装到环境根（默认 `%LOCALAPPDATA%\GAF-env`，
  `-RootDir` 或 `GAF_ENV_ROOT` 可改），装到用户目录下，不需要管理员写系统目录
- 用 Miniconda 提供基础 Python 3.11（不创建 conda env）
- `uv sync` 把依赖同步到仓库内 `.venv`（dev + worker extras）
- 默认不装 Redis（单机形态不需要，见 §2.1.1）；需要时加 `-IncludeRedis`

> **环境隔离口径**：运行环境只有仓库 `.venv` 一个。历史上的 `venv gaf-agent`
> 双环境与 conda env `gaf` 都已废弃 —— opencv 差异实测不存在（worker 没用 GUI 函数），
> 双环境只会带来启动入口不统一。

### 1.3 手动装环境（Windows）

一键脚本跑不通（无网、策略限制）时按顺序手动来：

```powershell
# 1. 克隆项目
git clone https://github.com/xxx/GAF.git
cd GAF

# 2. Python 环境（uv 单一来源）
uv sync --locked --extra dev --extra worker

# 3. 初始化后端
cd backend
..\.venv\Scripts\python.exe manage.py migrate
..\.venv\Scripts\python.exe manage.py create_default_user
cd ..

# 4. 初始化前端
cd frontend; npm install; cd ..
```

Redis 不在清单里 —— 单机形态用进程内 channel layer（见 §2.1.1）。
Linux / macOS 不在支持范围内：设备控制层虽有 `backend/device_bridge/platforms/`
下的实现，但安装与启动只支持 Windows（见 §0 定位）。

---

## 2. 启动与停止

### 2.1 一键启动（权威入口）

服务编排唯一入口是 **GafDaemon**（`scripts/gaf_daemon.py`，原 `scripts/gaf_services.ps1`
兼容层已删除）。它确保唯一实例 —— 多实例会让 WS 消息路由错乱。

| 平台 | 启动 | 停止 | 说明 |
|------|------|------|------|
| Windows | `python scripts/gaf_daemon.py start` | `python scripts/gaf_daemon.py stop` | 自动杀已有实例，保证唯一；看门狗 + 重启 + 健康探针 |

启动后拉起 4 个进程（Redis 只在找到 `redis-server` 时才算一个）：

| 进程 | 端口 | 说明 |
|------|------|------|
| Redis | `:6379` | **可选**。Channels WS layer；daemon 找到 `redis-server` 才拉起，找不到就跳过 |
| backend | `:8000` | daphne；**定时任务在同一进程内跑**（见 §2.3） |
| worker | — | `python -m src`，执行设备控制与 Pipeline |
| frontend | `:5173` | Vite dev server |

#### 2.1.1 Redis 缺失时的自动降级

单机安装的机器上不一定有 Redis，所以 backend 默认 `GAF_CHANNEL_LAYER=auto`：
启动时用标准库 socket 探一次 `6379`（超时 0.2s），通则用 `channels_redis`，
不通则换成 `channels.layers.InMemoryChannelLayer`。Celery 已 eager（broker
不发消息），`gaf_core.inproc_scheduler` 也在 backend 进程内跑定时任务，daphne
单进程 —— 进程内 channel layer 完全够用。

三档语义：

| `GAF_CHANNEL_LAYER` | 行为 |
|---|---|
| `auto`（默认） | 探测；通则 Redis，不通降级 + WARN 日志 |
| `redis` | 强制 Redis；连不上**直接启动失败**（显式选择要显式失败） |
| `memory` | 强制进程内，不探测 |

降级是可见的，不静默：启动日志写一行 WARN，`SystemHealthView` 的 `redis`
字段给 `warning` 并说明「进程内 channel layer，无跨进程推送」，daemon 的
健康探针在没装 `redis-cli` 时判 healthy 并标注「未安装 Redis」而不是 fail
（否则看门狗会去重启一个不存在的服务）。

判定逻辑的单一实现在 `backend/config/settings/runtime_defaults.py`，测试在
`backend/tests/test_runtime_defaults.py` 与 `test_settings_wiring.py`。

backend 的 `INSTALLED_APPS` 注册的是 `config.apps.LazyDaphneConfig` 而不是裸 `"daphne"`：
上游 `daphne/apps.py` 在导入时就会 `import daphne.server`，把 twisted 拖进每个进程
（migrate、pytest、worker 都吃这份开销）。这个 config 保留 app label 与 `daphne.E001`
检查，`runserver` 仍是 daphne 命令、WS 路由不变，只是把 server 导入推迟到真正起服务时。

### 2.2 进程内定时调度（不需要 celery worker / beat）

`backend/gaf_core/inproc_scheduler.py` 在 backend 进程内按 `backend/config/celery.py`
的 `beat_schedule` 跑全部定时任务，取代 Celery Beat。daemon 启动 backend 时注入：

```
GAF_SERVE_PROCESS=1      # 标记这是服务进程（而非管理命令）
GAF_INPROC_SCHEDULER=1   # 启用进程内调度
```

于是：
- **不需要 celery worker 进程，也不需要 celery beat 进程**，两个都不用装、不用起。
- `GAF_CELERY_MODE` 默认 `eager`（`CELERY_TASK_ALWAYS_EAGER=True`）：任务在请求线程内
  同步执行。单机没有 worker 池，这个语义保持不变。
- `django_celery_beat` 仍在用（`backend/tasks/beat.py` 的 `BeatSchedulerService` 写
  `PeriodicTask`，用户自定义定时任务依赖它），只是不再需要独立的 beat 进程。

### 2.3 手动启动（逐进程调试）

平时用 §2.1 就够了；只有要单独调某个进程时才逐个起：

```powershell
# 1. 后端（新终端）
cd <项目根>
.\.venv\Scripts\python.exe backend\manage.py migrate
.\.venv\Scripts\python.exe backend\manage.py runserver

# 2. Worker（新终端，需先拿 token）
cd <项目根>\worker
& ..\.venv\Scripts\python.exe -m src --agent-token <WORKER_TOKEN>

# 3. 前端（新终端）
cd <项目根>\frontend; npm run dev
```

Redis 不在这份清单里 —— 单机形态默认用进程内 channel layer；真要单独起，
按 §1.2 用 `-IncludeRedis` 装到环境根后从那里启动。

### 2.4 Worker 单例保护

- daemon 启动 worker 前先杀已有实例，并清理 `%TEMP%\gaf_worker_lock\standalone.pid` 残留锁
- worker `__main__.py` 自带 PID 文件锁，检测到已有实例存活则 exit(1)
- 手动启动同样受单例锁保护；调试可用 `--skip-singleton-check` 绕过（不推荐）

---

## 3. 端口与访问

| 服务 | 默认端口 | 可改的环境变量 |
|------|---------|---------------|
| 后端 HTTP | 8000 | `BACKEND_PORT` |
| 前端 dev（调试形态才起） | 5173 | `FRONTEND_PORT` |
| Redis（可选） | 6379 | `REDIS_URL` / `CHANNEL_LAYERS_PORT` |

日常访问：**只有一个端口 `http://127.0.0.1:8000`**。发布形态下前端产物由 daphne
同源托管，不需要第二个进程，也不需要 Node 运行时。桌面客户端（Electron）装好后
直接开，等价。`5173` 只在调试形态下出现——那时 `GAF_SERVE_MODE=dev`，
daemon 会额外拉起 vite dev server，改前端代码热更新。

---

## 4. 自启（开机就跑）

单机工具最常见的用法是「开机就有人守着」。三种方式，按侵入度排：

### 4.1 计划任务（Windows，推荐）

```powershell
# 登录时触发，后台起 daemon
schtasks /Create /TN "GAF" /TR "python <项目根>\scripts\gaf_daemon.py start" /SC ONLOGON /RL HIGHEST
```

卸载：`schtasks /Delete /TN "GAF" /F`。

### 4.2 启动文件夹

把 `python scripts/gaf_daemon.py start` 的快捷方式丢进 `shell:startup`。简单，但会在前台闪一下窗口。

### 4.3 手动

不做自启，需要时自己跑 `python scripts/gaf_daemon.py start`。开发期多数时候用这个。

> Linux/macOS 想开机自启就自己写 systemd user unit 或 launchd plist —— 这是操作系统的
> 事，不在本仓提供配置。

---

## 5. 数据备份与迁移

### 5.1 备份对象

| 对象 | 路径 | 频率 | 保留 |
|------|------|------|------|
| SQLite 数据库 | `<数据根>/db.sqlite3`（含 `-wal` / `-shm`） | 每日（内置定时任务） | 7 份 |
| 截图 / 媒体 | `<数据根>/media/` | 随库 | — |
| 资源包 | `resources/`（代码仓的一部分，随版本走） | 手动/每周 | 4 周 |
| 调试产物 | `debug/` | 按需 | 90 天（`DEBUG_ARCHIVE_RETENTION_DAYS`） |
| 配置 | `.env` | 手动 | — |

**数据根**：打包态由 Electron 壳注入 `GAF_DATA_DIR` = `%APPDATA%\GAF`，开发态
不设、退化成仓库根（即 `backend/`）。库、截图刻意不落安装目录：覆盖安装会整个
换掉 `resources/`，卸载时 NSIS 会删安装目录。`resources/` 本身是可写的用户
资产（资源包），不属于安装产物。

**内置定时备份**：`beat_schedule` 里有 `scheduled-backup`（每天 02:30 全量快照存到
`MEDIA_ROOT/backups/`，保留 7 份），由 §2.2 的进程内调度器执行，不需要额外配置。

### 5.2 手动备份（SQLite 在线快照）

```python
import sqlite3
from datetime import datetime
from pathlib import Path

def backup_sqlite(db_path: str, backup_dir: str) -> str:
    backup_dir = Path(backup_dir); backup_dir.mkdir(parents=True, exist_ok=True)
    out = backup_dir / f"gaf_backup_{datetime.now():%Y%m%d_%H%M%S}.sqlite3"
    src = sqlite3.connect(db_path)
    dst = sqlite3.connect(str(out))
    with dst:
        src.backup(dst)          # 在线快照，自带 WAL checkpoint
    dst.close(); src.close()
    return str(out)
```

`sqlite3.Connection.backup` 是官方在线备份接口，比 `cp db.sqlite3` 安全 ——
后者在 WAL 有未落盘页时会拷到不一致状态。

### 5.3 换机器（迁移）

```
1. python scripts/gaf_daemon.py stop
2. 新机器跑 setup-dev-env.ps1（装环境）
3. 拷 `<数据根>/db.sqlite3` + `<数据根>/media/` + resources/ + .env 过去
4. 跑一次 manage.py migrate（新版本可能有新迁移）
5. python scripts/gaf_daemon.py start
```

不用拷 `.venv`（重装更快）、不用拷 `debug/`（历史产物，非必需）。

### 5.4 灾难恢复

```
1. 停全部服务
2. 用最近一次备份覆盖 `<数据根>/db.sqlite3`（-wal / -shm 一并删掉，让 SQLite 重建）
3. 恢复 resources/
4. 启动 → 验证设备列表与任务历史
```

---

## 6. 运行形态 × 服务必要性矩阵（与 overview §十五 同步）

> **核心结论**：发布形态是**单机安装包**（Electron 壳 + 便携 Python 运行时），
> 只起 **backend 一个进程**，由它同源托管前端产物；redis 缺失时自动降级内存
> channel layer。可缩减的是 redis、AI/LLM、GafDaemon 这几类。
> 代码事实：`scripts/gaf_daemon.py build_services()`（`GAF_SERVE_MODE=static`
> 时不起 frontend 服务；进程内调度器取代了原来的 celery 双进程）。

### 6.1 设备形态（设备 ≠ 进程）

| 形态 | 进程拓扑 | 适用 |
|------|---------|------|
| **单机单设备** | 1 台机器 + 1 Worker 进程 + 1 Device | 个人使用 / 单窗口 |
| **单机多设备（多开）** | 1 台机器 + **1 个 Worker 进程**内多 Device 并发 | 多开模拟器各跑不同账户（不增加进程数，靠线程池并行） |

> 单机无论设备多少都只跑 **1 个 Worker 进程**（"一台机器一个 Worker" + PID 单例锁 §2.4）。
> 多机不在本产品范围内 —— 每台机器各装一套。

### 6.2 服务清单与必要性

| 服务 | 进程 | 纯手动 | 多设备 | 无人值守 / 定时 | 可缩减性 |
|------|------|:------:|:------:|:---------------:|----------|
| **redis** | `redis-server :6379` | 可选 | 可选 | 可选 | 没装自动降级进程内 channel layer + 缓存；装了就多一份跨进程广播 |
| **backend** | daphne `:8000` | 必需 | 必需 | 必需 | 不可省（含进程内调度器） |
| **worker** | `python -m src` | 无独立进程 | 无独立进程 | 无独立进程 | `GAF_CELERY_MODE` 默认 `eager`，任务在 backend 进程内同步执行；仅当显式切到 celery 模式才需要 |
| **frontend** | 静态产物经 daphne `:8000` 同源托管 | 无独立进程 | 无独立进程 | 无独立进程 | 发布形态默认；调试形态才起 vite dev `:5173` |
| **AI/LLM + RAG** | gaf_ai app（进程内） | 可选 | 可选 | 可选 | 关 FeatureFlag / 不配 LLM key 即省 |
| **GafDaemon** | `scripts/gaf_daemon.py` | 可选（推荐） | 可选（推荐） | 推荐 | 手动起服务可省 |
| **Desktop Electron** | `desktop/` | 推荐 | 推荐 | 推荐 | 发布形态：负责拉起后端并回收；也可浏览器直接访问 `:8000` |

### 6.3 缩减建议

1. **纯手动线性任务**：只留 **backend 1 个进程**（前端同源托管，任务 eager 执行）。
2. **要定时/无人值守**：什么都不用加 —— 进程内调度器已按 `beat_schedule` 跑全部定时任务。
3. **可放心裁掉的**：AI/LLM+RAG（关 FeatureFlag）、redis（自动降级内存层，代价是
   进程重启丢 WS 广播与缓存）、worker（eager 模式下不需要）、GafDaemon（装 Electron 后由壳代管）。
4. **不可裁的骨架**：backend —— 其余都能由它代管或自动降级，与设备数量无关。

## 7. 更新与发版

两条路等价，**同一个安装包**：没装的机器从 Releases 下 `GAF-Setup-<版本>.exe` 装一次；
已装的机器点「检查更新」走 electron-updater，读的是同一次上传的 `latest.yml`。
不存在「只发后端」或「运行时热替换某个文件」的第二条路 —— 换的永远是整个安装包。

### 7.1 发版（唯一触发是打标签）

推 `v*` 标签即发布（`.github/workflows/release.yml`），也可 `workflow_dispatch` 指定已存在的
标签重跑。**标签必须等于 `backend/config/app_info.py` 的 `APP_VERSION`**，不一致直接停 ——
包内版本号与发布说明对不上，自动更新会跟着乱。

同一次构建产出三样资产：

| 资产 | 用途 |
|---|---|
| `GAF-Setup-<版本>.exe` | 用户下载的那个安装包 |
| `latest.yml` | electron-updater 的更新源，靠它比版本 |
| `SHA256SUMS` | 回答「下下来的文件就是那次构建的那个字节」 |

不签名：证书要年费 + 企业主体，收益只是消掉首次运行的 SmartScreen 提示。安装说明里
写了怎么点「仍要运行」。校验和补上了不签名缺的那一半 —— 用户手里拿着哪个文件就能验哪个。

### 7.2 应用内更新

设置 → 系统 → 更新（`frontend/src/components/Settings/UpdateSettings.tsx`）改偏好，
托盘「检查更新」手动触发，两边读写**同一份**配置（`config.updates`）。

| 偏好 | 默认 | 说明 |
|---|---|---|
| 启动时检查 | 开 | 只在启动那一刻查一次 |
| 自动下载 | 关 | 开了也是 **24 小时最多一次**，时间戳落 `update-fetched.json` |
| 退出时安装 | 开 | 用户本来就在关应用，不额外打扰 |
| 定时检查间隔 | 360 分钟 | 白名单 `30 / 60 / 360 / 1440`，不开放任意值 |
| 更新通道 | `stable` | `stable` / `daily` / `every`，只决定读 `latest.yml` / `daily.yml` / `every.yml`，**不是发版频率**；后两档置 `allowPrerelease`，没有对应 yml 时由 electron-updater 自己回退 `latest.yml` |
| 下载镜像 | 空 | 只收 `http/https` 前缀（可以带路径，尾斜杠归一），其余回空串。非空时换 **GenericProvider**：清单读 `<前缀>/<channel>.yml`、安装包读 `<前缀>/` + 清单里的 `path`，所以镜像只要把 Release 资产原样铺在那个目录下即可，**自动更新也走镜像**。代价是没有 Release Notes（GenericProvider 不填 `releaseName` / `releaseNotes`）。空值不调 `setFeedURL`（保留 `app-update.yml` 的默认 feed），切回直连需重启一次 |

「下完立刻装」不做：那会在用户正用着的时候把进程连根拔掉。

三条硬约束写在 `desktop/src/main/updater.ts` 头部，改之前必读：

1. **装之前先停后端并等端口空出来**（`stopBackend()` + `waitForPortFree`，10 秒）。
   后端还占着 8000 就是文件占用，安装器装到一半失败。
2. **`app.relaunch()` 排在 `quitAndInstall` 之前**。它把重启登记给下一次进程，进程真退了
   才执行得到；顺序反了要么被打断、要么根本到不了。
3. **`autoUpdater.autoDownload` 与 `autoInstallOnQuit` 恒关**。自动装走 `onQuitAttempt`
   那条路，绕过上面两条约束就会被静默破坏。

打包态没有控制台，更新过程全落 `%APPDATA%\GAF\logs\main.log`（超 1 MB 滚动）。用户报
「更新没反应」时先看这份日志，不要凭猜测改代码。

### 7.3 默认值不能假设别人机器有

安装包要在没装过任何东西的机器上装完即用，所以默认值里不许出现：写死的绝对路径、
假定已装的 Python / Node / Redis、假定端口空闲、本机用户名或主机名。数据根由壳注入
`GAF_DATA_DIR`（= `%APPDATA%\GAF`），首装时后端自己建；落安装目录的话，覆盖安装整目录
替换 `resources/`、卸载时 NSIS 删安装目录，历史记录会跟着一起没。
