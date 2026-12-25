"""测试配置：与单机唯一运行环境保持一致，仅补测试日志隔离。

继承 base.py 的全部运行配置；channel layer 与 Celery 本来就是内存实现，
这里不再重复声明。

**这不是第二个运行环境**：单机安装只有 `config.settings` 一套。
本文件只给 pytest 用，日常启动路径不该指到这里。

用法:
    pytest --ds=config.settings.test ...
    或在 pyproject.toml 中设置 DJANGO_SETTINGS_MODULE = "config.settings.test"
"""

from .base import *  # noqa: F401,F403

# spec 2026-08-29-logging-system-consolidation: 测试日志禁止写入生产 debug 目录.
# FileLogHandler 会把 pytest 的 mock 异常/测试期错误落盘到
# debug/YYYYMMDD/backend/system/, 被 daemon 报错扫描当成"服务报错"污染
# 服务管理页计数 (实测 2026-08-29: OSError disk full / heartbeat TMError 均来自测试).
# 测试环境下 database handler 替换为 NullHandler (console 输出保留).
LOGGING["handlers"]["database"] = {  # noqa: F405
    "class": "logging.NullHandler",
}
