"""Точка входу ASGI: HTTP — звичайний Django, WebSocket `/ws/live/` — Django Channels (apps/core/consumers.py).

Сервер: gunicorn з воркером uvicorn (entrypoint.sh); у розробці — `uvicorn config.asgi:application --reload`.
"""

import os

from django.core.asgi import get_asgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
# Django is set up before the consumers are imported: they use models
django_app = get_asgi_application()

from channels.routing import ProtocolTypeRouter, URLRouter  # noqa: E402
from channels.security.websocket import AllowedHostsOriginValidator  # noqa: E402
from django.urls import path  # noqa: E402

from apps.core.consumers import LiveConsumer  # noqa: E402

websocket_urls = [path("ws/live/", LiveConsumer.as_asgi())]

application = ProtocolTypeRouter(
    {
        "http": django_app,
        # the Origin header must name an allowed host (DJANGO_ALLOWED_HOSTS): another site cannot connect
        # with a stolen token from a visitor's browser
        "websocket": AllowedHostsOriginValidator(URLRouter(websocket_urls)),
    }
)
