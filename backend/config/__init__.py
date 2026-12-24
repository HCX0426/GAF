"""Django 项目包。

**这里刻意不做任何 import**。Celery 官方模板习惯在 ``config/__init__.py`` 里写
``from .celery import app as celery_app``，但那会让**每一个** ``config.*`` 子模块
的导入（包括 ``config.asgi``）都先拉起整个 celery（约 450ms，其中
``celery.app`` + ``celery._state`` + ``celery.utils.threads`` 占绝大部分）。

启动路径上真正需要 celery 的只有 ``gaf_core.inproc_scheduler``，它自己
``from config.celery import app``，不依赖本包导出的名字。所以这里改成 PEP 562
惰性属性：``from config import celery_app`` 仍然可用，但只在第一次取值时才构造。
"""

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover - 只给类型检查器
    from celery import Celery as _Celery

    celery_app: "_Celery"

__all__ = ("celery_app",)


def __getattr__(name: str) -> Any:
    if name == "celery_app":
        from config.celery import app as _app

        return _app
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted(__all__)
