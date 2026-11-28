import os
from asgiref.sync import sync_to_async
from django.core.asgi import get_asgi_application
from django.db import connections

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "app.settings.development")

# Inicializa o Django ASGI antes de carregar routing de WebSockets (requisito do Django Channels)
django_asgi_app = get_asgi_application()

from channels.routing import ProtocolTypeRouter, URLRouter
from channels.security.websocket import AllowedHostsOriginValidator
from channels.auth import AuthMiddlewareStack
from apps.chat.routing import websocket_urlpatterns as chat_ws_patterns
from apps.notifications.routing import (
    websocket_urlpatterns as notifications_ws_patterns,
)

# Fecha eventual conexão aberta na MainThread durante o boot síncrono antes do event loop iniciar
for _conn in connections.all(initialized_only=True):
    if _conn.connection is not None and not _conn.in_atomic_block:
        _conn.close()

websocket_urlpatterns = [
    *chat_ws_patterns,
    *notifications_ws_patterns,
]

async def lifespan_handler(scope, receive, send):
    """
    Tratador de eventos lifespan do ASGI para garantir compatibilidade
    plena com UvicornWorker / Gunicorn e evitar erros de scope 'lifespan'.
    """
    while True:
        message = await receive()
        if message["type"] == "lifespan.startup":
            try:
                await send({"type": "lifespan.startup.complete"})
            except Exception as exc:
                await send({"type": "lifespan.startup.failed", "message": str(exc)})
                return
        elif message["type"] == "lifespan.shutdown":
            try:
                await sync_to_async(connections.close_all, thread_sensitive=True)()
                await send({"type": "lifespan.shutdown.complete"})
            except Exception as exc:
                await send({"type": "lifespan.shutdown.failed", "message": str(exc)})
            return


application = ProtocolTypeRouter(
    {
        "http": django_asgi_app,
        "websocket": AllowedHostsOriginValidator(
            AuthMiddlewareStack(URLRouter(websocket_urlpatterns))
        ),
        "lifespan": lifespan_handler,
    }
)
