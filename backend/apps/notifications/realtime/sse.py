import asyncio
import json
import logging
import time
from typing import AsyncGenerator

from channels.layers import get_channel_layer
from django.http import HttpRequest, HttpResponse, JsonResponse, StreamingHttpResponse

from apps.authentication.security import _is_token_version_valid, decode_token
from .presence import PresenceService
from .websocket import (
    ALL_USERS_GROUP,
    TEACHERS_GROUP,
    get_user_group,
    register_main_event_loop,
)
from shared.async_db import aget_user_auth_by_username

logger = logging.getLogger(__name__)

SSE_KEEPALIVE_SECONDS = 20.0


def _extract_bearer_token(request: HttpRequest) -> str | None:
    auth_header = (
        request.headers.get("Authorization")
        or request.META.get("HTTP_AUTHORIZATION")
        or ""
    )
    if auth_header.lower().startswith("bearer "):
        tok = auth_header[7:].strip()
        if tok:
            return tok
    return None


def _is_teacher_user(user) -> bool:
    return bool(
        getattr(user, "is_teacher", False)
        or getattr(user, "is_staff", False)
        or getattr(user, "is_programmer", False)
        or str(getattr(user, "role", "") or "").lower()
        in ("admin", "teacher", "professor", "professora", "programador", "programmer")
    )


async def realtime_presence_sync_view(request: HttpRequest) -> HttpResponse:
    """Retorna a lista de usuários online em tempo real via header Authorization (sem token na URL)."""
    if request.method == "OPTIONS":
        return HttpResponse(status=204)

    token = _extract_bearer_token(request)
    payload = decode_token(token) if token else None
    if (
        not payload
        or not payload.get("sub")
        or payload.get("token_type") == "hub_page_view"
        or payload.get("type") == "refresh"
    ):
        return JsonResponse({"detail": "Unauthorized"}, status=401)

    user = await aget_user_auth_by_username(payload["sub"])
    if not user or not _is_token_version_valid(user, payload):
        return JsonResponse({"detail": "Unauthorized"}, status=401)

    if not _is_teacher_user(user):
        return JsonResponse({"online_users": []})

    online_users = await PresenceService.aget_online_usernames()
    return JsonResponse({"online_users": list(online_users)})


async def realtime_sse_stream_view(request: HttpRequest) -> HttpResponse:
    """
    Stream HTTP/2 Server-Sent Events (SSE) autenticado via header Authorization: Bearer <token>.
    - Zero token exposto na URL ou em logs de acesso;
    - Imune a bloqueadores (Brave Shields / uBlock / firewalls corporativos) que barram $websocket em DNS dinâmico;
    - Conectado diretamente aos grupos do Django Channels / Redis em tempo real.
    """
    if request.method == "OPTIONS":
        return HttpResponse(status=204)

    token = _extract_bearer_token(request)
    payload = decode_token(token) if token else None
    if not payload or not payload.get("sub") or payload.get("type") == "refresh":
        return JsonResponse({"detail": "Unauthorized"}, status=401)

    if payload.get("token_type") == "hub_page_view":
        return JsonResponse({"detail": "Forbidden token scope"}, status=403)

    username = str(payload["sub"])
    user = await aget_user_auth_by_username(username)
    if not user or not _is_token_version_valid(user, payload):
        return JsonResponse({"detail": "Unauthorized"}, status=401)

    register_main_event_loop()
    channel_layer = get_channel_layer()
    is_teacher = _is_teacher_user(user)

    async def event_generator() -> AsyncGenerator[bytes, None]:
        channel_name = None
        effective_channel = None
        joined_groups: list[str] = []
        try:
            if channel_layer is not None:
                channel_name = await channel_layer.new_channel("sse.")
                user_group = get_user_group(user.id)
                username_group = get_user_group(username)
                joined_groups = [user_group, ALL_USERS_GROUP]
                if username_group != user_group:
                    joined_groups.append(username_group)
                if is_teacher:
                    joined_groups.append(TEACHERS_GROUP)

                for grp in joined_groups:
                    await channel_layer.group_add(grp, channel_name)

            effective_channel = (
                channel_name or f"sse_local_{username}_{int(time.time() * 1000)}"
            )

            try:
                await PresenceService.amark_online(effective_channel, username)
            except Exception as exc:
                logger.warning(
                    "[RealtimeSSE] Presence mark_online warning for %s: %s",
                    username,
                    exc,
                )

            yield b": connected\n\n"

            if is_teacher:
                try:
                    online_users = await PresenceService.aget_online_usernames()
                    init_msg = json.dumps(
                        {
                            "type": "presence_sync",
                            "data": {"online_users": list(online_users)},
                        },
                        ensure_ascii=False,
                    )
                    yield f"data: {init_msg}\n\n".encode("utf-8")
                except Exception:
                    pass

            while True:
                if channel_layer is not None and channel_name is not None:
                    try:
                        event = await asyncio.wait_for(
                            channel_layer.receive(channel_name),
                            timeout=SSE_KEEPALIVE_SECONDS,
                        )
                        msg_out = {
                            "type": event.get("event_type")
                            or event.get("type")
                            or "message",
                            "data": event.get("data", {}),
                        }
                        yield f"data: {json.dumps(msg_out, ensure_ascii=False)}\n\n".encode(
                            "utf-8"
                        )
                        continue
                    except asyncio.TimeoutError:
                        pass
                else:
                    await asyncio.sleep(SSE_KEEPALIVE_SECONDS)

                try:
                    await PresenceService.arecord_activity(username, effective_channel)
                except Exception:
                    pass
                yield f": keepalive {int(time.time())}\n\n".encode("utf-8")

        except (asyncio.CancelledError, GeneratorExit):
            pass
        except Exception as exc:
            logger.debug("[RealtimeSSE] Stream ended for %s: %s", username, exc)
        finally:
            cleanup_channel = (
                effective_channel or channel_name or f"sse_local_{username}"
            )
            try:
                await PresenceService.amark_offline(cleanup_channel, username)
            except Exception:
                pass
            if channel_layer is not None and channel_name is not None:
                for grp in joined_groups:
                    try:
                        await channel_layer.group_discard(grp, channel_name)
                    except Exception:
                        pass

    response = StreamingHttpResponse(
        event_generator(),
        content_type="text/event-stream; charset=utf-8",
    )
    response["Cache-Control"] = "no-cache, no-store, no-transform"
    response["X-Accel-Buffering"] = "no"
    return response
