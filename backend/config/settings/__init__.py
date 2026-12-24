"""单机安装的唯一运行配置。`base.py` 就是它，没有 dev/prod 两套环境。

历史：曾有 `dev.py`（DEBUG=True）与 `prod.py`（Redis 缓存）两档。GAF 转成
单机安装后不再有服务器形态，两档都删了——本机调试与否只由 `.env` 的
`DEBUG` / `GAF_DEBUG` 两个开关决定。

`test.py` 只给 pytest 用（内存 Channel Layer），不是运行环境。
"""

from .base import *  # noqa: F401,F403
