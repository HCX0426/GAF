# config

Django 配置包（不是 app，不在 `INSTALLED_APPS`）。`backend/config` 被当作 Python 包根使用，
`pythonpath = ["backend"]` 所以导入路径是 `config.settings`、`config.urls`。

## 入口

- `settings/__init__.py`：`from .base import *`，唯一运行配置就是 `base.py`。
- `urls.py`：所有 `/api/v2/...` 前缀在这里汇总，app 自己的 `urls.py` 只被 include。
- `asgi.py`：Daphne/Channels 入口，WS routing 也在这里拼。
- `celery.py`：`beat_schedule` 的权威定义；单机由 `gaf_core.inproc_scheduler` 读同一张表在进程内跑。
- `app_info.py`：`APP_VERSION`、`API_PREFIX`、`APP_ROUTES` 这类常量，被 `settings/base.py` 引用。

## 职责

- `settings/base.py`：`SECRET_KEY`、`DEBUG`、`ALLOWED_HOSTS`、`INSTALLED_APPS`、数据库、缓存、
  Channels layer、日志 handler、LLM 网关地址与 key。
- 单机安装形态：只有「本机是否开着调试」一个开关（`.env` 的 `DEBUG` / `GAF_DEBUG`），
  没有 dev/prod 两套环境；`test.py` 只给 pytest 用，不是运行环境。
- `urls.py`：按 app 挂 `/api/v2/<app>/`，前缀与各 app 的 `urls.py` 一一对应。
- `asgi.py`：`ProtocolTypeRouter`（http → Django，websocket → channels routing）。
- `celery.py`：任务注册 + `beat_schedule` 条目；改周期任务的唯一位置。

## 依赖

依赖：`channels`、`django`、`celery`（单机模式下仅作任务签名容器）、`python-dotenv`。
被依赖：所有 app（通过 `django.conf.settings`），无反向 import 关系。

## 接口

没有 HTTP 入口，只提供 settings 与路由表。改端口/主机绑定的位置在启动脚本与 `.env`，
不在本目录。

## 不管什么

- app 的业务配置项（用户可改的设置存在 `settings` app 的模型里，不是这里的 `.env`）。
- 前端构建与静态资源打包（`frontend/` 与 `package.json`）。
- 部署编排（单机安装，无容器/服务器形态；见 `docs/` 的安装说明）。

## 测试

`backend/config/` 下没有独立测试；settings 的取值由各 app 的测试间接覆盖。
跨 app 集成测试在 `backend/tests/`。

    uv run --no-sync pytest backend/tests -q
