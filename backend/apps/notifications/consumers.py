import logging
import urllib.parse
from django.utils import timezone
from channels.generic.websocket import AsyncJsonWebsocketConsumer
from apps.authentication.security import decode_token
from apps.notifications.presence import PresenceService
from apps.notifications.websocket import get_user_group
from shared.async_db import aget_user_by_username

logger = logging.getLogger(__name__)


class NotificationConsumer(AsyncJsonWebsocketConsumer):
    async def connect(self):
        headers = dict(self.scope.get("headers", []))
        query_string = self.scope.get("query_string", b"").decode("utf-8")
        query_params = urllib.parse.parse_qs(query_string)
        token = query_params.get("token", [None])[0]
        subprotocol = None

        subprotocols = self.scope.get("subprotocols", [])
        if subprotocols:
            if "access_token" in subprotocols:
                subprotocol = "access_token"
            elif len(subprotocols) > 0:
                subprotocol = subprotocols[0]

        if not token and subprotocols:
            for p in subprotocols:
                if p != "access_token":
                    token = p
                    break

        if not token:
            raw_proto = headers.get(b"sec-websocket-protocol", b"").decode("utf-8")
            if raw_proto:
                parts = [x.strip() for x in raw_proto.split(",")]
                for p in parts:
                    if p != "access_token":
                        token = p
                        if not subprotocol:
                            subprotocol = "access_token"
                        break

        payload = decode_token(token) if token else None

        if not payload or not payload.get("sub"):
            await self.accept(subprotocol=subprotocol)
            await self.close(code=4001)
            return

        # tokens de escopo restrito não podem se conectar a este WebSocket
        if payload.get("token_type") == "hub_page_view":
            await self.accept(subprotocol=subprotocol)
            await self.close(code=4003)
            return

        self.username = payload["sub"]
        self.user = await aget_user_by_username(self.username)

        if not self.user:
            await self.accept(subprotocol=subprotocol)
            await self.close(code=4001)
            return

        await self.accept(subprotocol=subprotocol)

        self.user_group = get_user_group(self.user.id)

        await self.channel_layer.group_add(
            self.user_group,
            self.channel_name
        )

        is_teacher = bool(
            getattr(self.user, "is_teacher", False)
            or getattr(self.user, "is_staff", False)
            or getattr(self.user, "is_programmer", False)
        )

        if is_teacher:
            await self.channel_layer.group_add(
                "teachers",
                self.channel_name
            )

        logger.info(
            "[NotificationsWS] Conexão aceita para %s (is_teacher=%s)",
            self.username,
            is_teacher,
        )

        # Registra presença online e notifica o dashboard da Tatiana em tempo real
        await PresenceService.amark_online(self.channel_name, self.username)

        # Se for professora/admin, envia a lista inicial completa de quem está online agora
        if is_teacher:
            online_users = await PresenceService.aget_online_usernames()
            await self.send_json(
                {
                    "type": "presence_sync",
                    "data": {
                        "online_users": list(online_users),
                    },
                }
            )

    async def disconnect(self, close_code):
        if hasattr(self, "username") and getattr(self, "user", None):
            await PresenceService.amark_offline(self.channel_name, self.username)

        if hasattr(self, "user_group"):
            await self.channel_layer.group_discard(
                self.user_group,
                self.channel_name,
            )

        if getattr(self, "user", None):
            is_teacher = bool(
                getattr(self.user, "is_teacher", False)
                or getattr(self.user, "is_staff", False)
                or getattr(self.user, "is_programmer", False)
            )
            if is_teacher:
                await self.channel_layer.group_discard(
                    "teachers",
                    self.channel_name,
                )

    async def receive_json(self, content, **kwargs):
        """Recebe heartbeats leves e pings do cliente sem bater no banco relacional."""
        msg_type = content.get("type")
        if msg_type in ("heartbeat", "ping"):
            if hasattr(self, "username"):
                await PresenceService.arecord_activity(self.username)
            await self.send_json(
                {
                    "type": "pong",
                    "timestamp": timezone.now().isoformat(),
                }
            )

    async def send_notification(self, event):
        await self.send_json(
            {
                "type": event.get("event_type"),
                "data": event.get("data", {}),
            }
        )
