---
maintainer: derived-manual
source: desktop/electron-builder.yml, desktop/src/main/backend.ts, scripts/build-runtime.ps1
load_when: [安装, 换机, 发布]
priority: high
symptom:
- kb:ops:install
- 安装包
- 解压即用
- SmartScreen
solution: 单机安装包形态: 一个 exe 装完即用, 自带 backend 与 Worker, 不装 Python/Node/Redis, 不开公网
related_files:
- desktop/electron-builder.yml
- desktop/src/main/backend.ts
- scripts/build-runtime.ps1
- .github/workflows/release.yml
created_by: AI
generated: 2026-12-25
---

# GAF 安装说明（单机形态）

GAF 是**每台机器各装一套**的单机应用：没有服务器模式、不联公网、不需要安装
Redis / Python / Node。装完双击图标就能用。

## 1. 安装

1. 到 [Releases](https://github.com/HCX0426/GAF/releases) 下最新的
   `GAF-Setup-<版本>.exe`。
2. 双击运行。首次会被 SmartScreen 拦一下（**安装包未做代码签名**）：
   点「更多信息」→「仍要运行」。
3. 选安装目录（默认在用户目录下，不需要管理员权限）→ 一路下一步。
   安装完会建桌面和开始菜单快捷方式。

安装包里已经带好：Electron 壳、Django 后端工程、本地 Worker、前端构建产物、便携 Python
运行时（含 cv2 / onnxruntime 等依赖）。随包默认资源包在首次使用时只补缺复制到
用户数据根，后续升级不会覆盖用户修改。目标机器上不需要预装任何东西。

### 语义检索（RAG）是可选的

基础安装**不含** RAG 栈（chromadb + fastembed，约 74 MB）—— 它的嵌入模型本来就是
运行时从 HuggingFace 下载的（~240 MB，不随安装包走），没网的机器上 RAG 本来就不可用，
却要为它背 74 MB。

缺依赖时 GAF **降级而不是报错**：问答少一段「相关代码/文档」检索上下文，Agent 的
`search_similar_errors` 退回 JSONL 全文扫描，其余功能一律正常。QA 面板会显示一条
「语义检索未启用」提示。

需要时按需装（装进**正在运行的那个解释器**，装完重启 GAF 生效）：

```powershell
# 安装版：便携 Python 里直接跑
& "$env:LOCALAPPDATA\Programs\GAF\resources\runtime\python\python.exe" `
    "$env:LOCALAPPDATA\Programs\GAF\resources\app\backend\manage.py" install_rag

# 只想看状态不安装
# ... manage.py install_rag --check
```

开发态用 `uv sync --extra rag` 即可（走 `uv.lock`，版本与门禁验过的一致）。

## 2. 首次启动

双击桌面图标，Electron 会：

1. 建单实例锁（已经在跑就只把窗口提到前台，不会再起第二个后端）。
2. 首次启动跑一次数据库迁移，在 `%APPDATA%\GAF\` 下建 `db.sqlite3`。
3. 起 daphne（`127.0.0.1:8000`），它**同源托管** API 和前端页面；channel layer 与任务队列固定使用进程内实现。
4. 后端就绪后自动登记本机唯一的本地 Worker（`agent-local`），再由 Electron 拉起 `python -m src`；Worker 通过本机回环 WebSocket 上线并同步设备。
5. 等 `/api/v2/system/healthz/` 返回 `status=pass` 且 `checks.db=pass` 后完成启动；Worker 继续在后台完成设备发现并上报在线。

首次启动比之后慢十几秒（要跑迁移），之后是秒开。窗口一直不出来的话看
`%APPDATA%\GAF\debug\` 下的日志。

退出（托盘右键「退出」）时会把后端与 Worker 的整棵进程树一起回收，不留孤儿进程占端口。

## 2.1 自动更新

应用启动时会检查 GitHub Release 的新版本；有更新时先停后端、备份数据库、安装新版本，再自动重启桌面壳与后端。更新后数据仍留在 `%APPDATA%\GAF\`，不随安装目录覆盖而丢失。

## 3. 数据在哪

| 内容 | 位置 |
|------|------|
| 数据库 | `%APPDATA%\GAF\db.sqlite3` |
| 截图 / 媒体 | `%APPDATA%\GAF\media\` |
| 资源包 | `%APPDATA%\GAF\resources\`（随包默认包按缺补入，不覆盖用户文件） |
| 应用配置（服务器地址、托盘、自启） | `%APPDATA%\GAF\config.json` |
| 运行日志 / 调试产物 | `%APPDATA%\GAF\debug\` |

可写的东西**一律不落安装目录**：一是装到 `Program Files` 时那里只读，写不进去；
二是覆盖安装会整个换掉 `resources\`，卸载时 NSIS 会删安装目录——库和截图留在
那里就会连人一起没。安装目录下的 `resources\` 只有程序本体。

后端通过 `GAF_DATA_DIR` 拿到这个根（由 Electron 壳注入）；手工跑 daemon 时不设，
数据仍留在仓库根的 `backend/` 下。

备份就拷 `db.sqlite3` 加 `media\`；恢复时先退出应用再覆盖。

## 4. 升级

应用启动时会查一次新版本（GitHub Releases），有新版会在界面里提示下载。
也可以直接下新版 `GAF-Setup-<版本>.exe` 覆盖安装——安装目录不变，数据保留。

## 5. 调试模式

调试形态才有单独的前端 dev server（改前端代码即时生效）：

```powershell
# 终端一: 后端 (静态形态也行, 只是不热更新)
python scripts/gaf_daemon.py start

# 终端二: 前端 dev server
cd frontend; npm run dev

# 终端三: Electron 壳连 dev server, 不再自己拉后端
$env:GAF_EMBEDDED_BACKEND='0'; $env:GAF_DEV_SERVER_URL='http://127.0.0.1:5173'
cd desktop; npm run start
```

几个相关环境变量：

| 变量 | 作用 |
|------|------|
| `GAF_SERVE_MODE` | `static` = daphne 同源托管前端产物（发布形态）；`dev` = 只出 API，前端走 5173 |
| `GAF_DEV_SERVER_URL` | 给了就开这个地址并打开 DevTools，不再连 8000 |
| `GAF_EMBEDDED_BACKEND` | `0` = 壳不拉后端（开发机自己用 daemon 管）；`1` = 强制拉（开发机验证打包链路时用） |
| `GAF_PYTHON_EXE` | 覆盖后端子进程用的解释器路径 |

不想装 Electron 也能用：浏览器直接打开 `http://127.0.0.1:8000/` 就是完整界面；
此时由 `scripts/gaf_daemon.py` 管理 backend + Worker。Electron 壳另外提供托盘、自启与单实例锁。

## 6. 进程内基础设施

Channel Layer 固定使用线程安全进程内实现，Celery 固定使用 `memory://` /
`cache+memory://` 与 eager 模式；不需要安装或配置 Redis。

## 7. 自己打安装包

见 `scripts/build-runtime.ps1`（`uv pip sync` 直铺便携运行时并裁剪调试文件）和
`.github/workflows/release.yml`（打标签 `v*` 后自动出包并发布）。桌面打包默认使用
7z level 3（速度优先）；需要更小体积时可设 `ELECTRON_BUILDER_COMPRESSION_LEVEL=5`
或 `9` 覆盖。
