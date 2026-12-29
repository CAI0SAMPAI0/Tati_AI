import logging
import urllib.parse

from channels.generic.websocket import AsyncJsonWebsocketConsumer
from django.utils import timezone

from apps.authentication.security import _is_token_version_valid, decode_token
from apps.notifications.realtime.presence import PresenceService
from apps.notifications.realtime.websocket import (
    ALL_USERS_GROUP,
    TEACHERS_GROUP,
    get_user_group,
    register_main_event_loop,
)
from shared.async_db import aget_user_auth_by_username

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

        # Rejeita token inválido, ausente ou refresh token
        if not payload or not payload.get("sub") or payload.get("type") == "refresh":
            await self.accept(subprotocol=subprotocol)
            await self.close(code=4001)
            return

        # Tokens de escopo restrito não podem conectar ao canal de notificações
        if payload.get("token_type") == "hub_page_view":
            await self.accept(subprotocol=subprotocol)
            await self.close(code=4003)
            return

        self.username = payload["sub"]
        self.user = await aget_user_auth_by_username(self.username)

        # Valida existência do usuário e token_version (revogação pós-logout / troca de senha)
        if not self.user or not _is_token_version_valid(self.user, payload):
            await self.accept(subprotocol=subprotocol)
            await self.close(code=4001)
            return

        await self.accept(subprotocol=subprotocol)
        register_main_event_loop()

        self.user_group = get_user_group(self.user.id)
        self.username_group = get_user_group(self.username)
        self._joined_groups = [self.user_group, ALL_USERS_GROUP]
        if self.username_group != self.user_group:
            self._joined_groups.append(self.username_group)

        self.is_teacher = bool(
            getattr(self.user, "is_teacher", False)
            or getattr(self.user, "is_staff", False)
            or getattr(self.user, "is_programmer", False)
            or str(getattr(self.user, "role", "") or "").lower()
            in (
                "admin",
                "teacher",
                "professor",
                "professora",
                "programador",
                "programmer",
            )
        )

        if self.is_teacher:
            self._joined_groups.append(TEACHERS_GROUP)

        for grp in self._joined_groups:
            await self.channel_layer.group_add(grp, self.channel_name)

        logger.info(
            "[NotificationsWS] Connection accepted for %s (is_teacher=%s, groups=%s)",
            self.username,
            self.is_teacher,
            self._joined_groups,
        )

        try:
            await PresenceService.amark_online(self.channel_name, self.username)
            if self.is_teacher:
                online_users = await PresenceService.aget_online_usernames()
                await self.send_json(
                    {
                        "type": "presence_sync",
                        "data": {"online_users": list(online_users)},
                    }
                )
        except Exception as exc:
            logger.warning(
                "[NotificationsWS] Presence sync warning for %s: %s", self.username, exc
            )

    async def disconnect(self, close_code):
        if hasattr(self, "username") and getattr(self, "user", None):
            await PresenceService.amark_offline(self.channel_name, self.username)

        for grp in getattr(self, "_joined_groups", []):
            try:
                await self.channel_layer.group_discard(grp, self.channel_name)
            except Exception:
                pass

    async def receive_json(self, content, **kwargs):
        msg_type = content.get("type")
        if msg_type in ("heartbeat", "ping"):
            if hasattr(self, "username"):
                await PresenceService.arecord_activity(self.username, self.channel_name)
            await self.send_json(
                {
                    "type": "pong",
                    "timestamp": timezone.now().isoformat(),
                }
            )
        elif msg_type == "request_presence_sync":
            if getattr(self, "is_teacher", False):
                online_users = await PresenceService.aget_online_usernames()
                await self.send_json(
                    {
                        "type": "presence_sync",
                        "data": {"online_users": list(online_users)},
                    }
                )

    async def send_notification(self, event):
        await self.send_json(
            {
                "type": event.get("event_type"),
                "data": event.get("data", {}),
            }
        )
