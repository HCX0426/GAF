import os

import django

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

django.setup()

# P1-1 (2026-12-22): APScheduler 已移除。单机安装下定时任务跑在
# gaf_core.inproc_scheduler 的进程内线程里，beat_schedule 取自 config/celery.py，
# 由 gaf_daemon 在启动 backend 时注入 GAF_INPROC_SCHEDULER=1 自动打开。
# 不再需要独立的 `celery -A config beat` 进程 —— GAF 没有服务器/分布式形态。

from channels.auth import AuthMiddlewareStack  # noqa: E402
from channels.routing import ProtocolTypeRouter, URLRouter  # noqa: E402
from django.core.asgi import get_asgi_application  # noqa: E402
from gaf_core.tracing.channels_middleware import TracingChannelsMiddleware  # noqa: E402
from workers.routing import websocket_urlpatterns as agents_ws_urlpatterns  # noqa: E402

from notifications.routing import websocket_urlpatterns as notifications_ws_urlpatterns  # noqa: E402
from protocol.middleware import TokenAuthMiddleware  # noqa: E402
from protocol.routing import websocket_urlpatterns as protocol_ws_urlpatterns  # noqa: E402

# spec-35 Phase 4.1 (2026-07-19): executions_ws_urlpatterns removed —
# /ws/executions/{id}/ was dead code (frontend uses /ws/dashboard for
# execution_step_update and does not subscribe to execution_update).
# executions/routing.py and executions/consumers.py deleted.
websocket_urlpatterns = (
    agents_ws_urlpatterns
    + notifications_ws_urlpatterns
    + protocol_ws_urlpatterns
)

django_asgi_app = get_asgi_application()

application = ProtocolTypeRouter(
    {
        "http": django_asgi_app,
        "websocket": TracingChannelsMiddleware(
            TokenAuthMiddleware(
                AuthMiddlewareStack(URLRouter(websocket_urlpatterns))
            ),
        ),
    }
)
