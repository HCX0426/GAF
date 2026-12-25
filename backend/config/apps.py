"""App config that keeps ``daphne`` registered without its eager server import.

``daphne/apps.py`` runs ``import daphne.server`` at module import time so the
Twisted reactor is installed as early as possible (its comment names ``raven``
as the package that used to import ``twisted.internet.reactor`` first). This
project installs neither ``raven`` nor anything else that touches the reactor
while starting up, so that import is pure cost: it drags ``twisted``,
``autobahn`` and ``daphne.protocol`` (~0.6s of cumulative import time, measured
with ``-X importtime``) into every process -- ``manage.py migrate``, ``pytest``,
the Celery worker -- although only ``runserver`` ever needs a server.

Registering this config instead of the plain ``"daphne"`` entry keeps everything
that depends on the app name working:

* ``runserver`` is still served by ``daphne/management/commands/runserver.py``:
  Django discovers command overrides by app *label*, not by config class, and
  that command imports ``daphne.server`` itself when it actually runs -- so
  WebSocket routing is unchanged. The label is pinned below for that reason.
* The "daphne must be listed before staticfiles" system check is re-registered
  with the same id (``daphne.E001``) and semantics. Upstream's version of that
  check recognises only ``DaphneConfig`` instances, which we deliberately do not
  subclass -- importing ``daphne.apps`` would perform the very server import this
  module exists to avoid.
"""

from django.apps import AppConfig
from django.core import checks


class LazyDaphneConfig(AppConfig):
    """``daphne`` app entry that defers ``daphne.server`` to ``runserver``."""

    name = "daphne"
    label = "daphne"
    verbose_name = "Daphne"

    def ready(self) -> None:
        checks.register(check_daphne_before_staticfiles, checks.Tags.staticfiles)
        log_runtime_defaults()


def log_runtime_defaults() -> None:
    """把自动降级的事实打到启动日志里 —— 降级必须可见, 不许静默。

    只在真服务进程打(``scripts/gaf_daemon.py`` 注入 ``GAF_SERVE_PROCESS=1``);
    ``manage.py migrate`` / pytest / 一次性脚本不进日志, 免得刷屏。
    """
    import logging
    import os

    if os.getenv("GAF_SERVE_PROCESS") != "1":
        return

    from django.conf import settings

    logger = logging.getLogger("config.runtime")
    decision = getattr(settings, "CHANNEL_LAYER_DECISION", None)
    if decision is None:
        return
    if decision.degraded:
        logger.warning(
            "channel layer 降级为进程内模式 (%s): 单机单进程可用, 但没有跨进程推送",
            decision.reason,
        )
    else:
        logger.info("channel layer 后端 = Redis (%s)", decision.reason)


def check_daphne_before_staticfiles(app_configs, **kwargs):
    """Mirror of ``daphne.checks.check_daphne_installed`` for this app config."""
    from django.apps import apps
    from django.contrib.staticfiles.apps import StaticFilesConfig

    for app in apps.get_app_configs():
        if isinstance(app, LazyDaphneConfig):
            return []
        if isinstance(app, StaticFilesConfig):
            return [
                checks.Error(
                    "Daphne must be listed before django.contrib.staticfiles in INSTALLED_APPS.",
                    id="daphne.E001",
                )
            ]
    return []
