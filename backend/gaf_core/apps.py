from django.apps import AppConfig


class GafCoreConfig(AppConfig):
    """Core shared utilities for the GAF Django backend.

    Renamed from ``core`` to ``gaf_core`` (TD-116) to eliminate the
    top-level package name collision with ``worker/src/core/``. The
    ``db_table`` of ``LogEntry`` is preserved as ``core_log_entry`` so no
    DB schema migration is needed — only the ``app_label`` changes.
    """

    default_auto_field = "django.db.models.BigAutoField"
    name = "gaf_core"
    label = "gaf_core"
    verbose_name = "GAF Core"

    def ready(self) -> None:
        """Register signal handlers for performance monitoring.

        Installed on app startup:
        - Database query timing (via cursor wrapper patching)
        - Celery task timing (via task_prerun / task_postrun signals)
        - In-process periodic scheduler (single-machine replacement for Beat)
        """
        from .signals import install_celery_task_timing, install_db_query_timing

        install_db_query_timing()
        install_celery_task_timing()

        # Celery 的 current app 必须在这里就位，且早于任何 ``@shared_task``
        # 模块被导入。``config/__init__.py`` 已不再导入 ``config.celery``
        # （那会让每个 ``config.*`` 导入都背上整个 celery），若没人先把
        # ``gaf`` app 设为 current，celery 在第一个 ``shared_task`` 注册时
        # 会 fallback 到自带的默认 app —— broker 变回 amqp ``localhost:5672``，
        # ``.delay()`` 全部连不上。``django_celery_beat`` 已经加载了
        # ``celery.app``，这里补上只多十几毫秒（实测约 15ms）。
        import config.celery  # noqa: F401  # 副作用: 设为 current app

        # Single-machine deployments run no Celery Beat; the in-process
        # scheduler runs the same beat_schedule table instead. It is gated
        # internally (off in tests / management commands / reload parent).
        from . import inproc_scheduler

        inproc_scheduler.start()
