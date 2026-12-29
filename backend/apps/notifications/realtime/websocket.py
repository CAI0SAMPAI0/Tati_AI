import asyncio
import logging
import re
import threading
from typing import Any, Dict, Optional
from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer

logger = logging.getLogger(__name__)

ALL_USERS_GROUP = "all_users"
TEACHERS_GROUP = "teachers"

# Captures the ASGI server's main event loop (e.g. Uvicorn) when consumers connect,
# guaranteeing thread-safe WebSocket delivery from synchronous Django views/threads.
_MAIN_EVENT_LOOP: Optional[asyncio.AbstractEventLoop] = None


def register_main_event_loop(loop: Optional[asyncio.AbstractEventLoop] = None) -> None:
    global _MAIN_EVENT_LOOP
    try:
        active = loop or asyncio.get_running_loop()
        if active and active.is_running():
            _MAIN_EVENT_LOOP = active
    except RuntimeError:
        pass


def get_user_group(user_identifier: Any) -> str:
    """
    Sanitizes a user identifier (UUID or username) to create a valid Django Channels group name
    (ASCII alphanumerics, '-', '_', '.' only). Always lowercased for consistent matching.
    """
    clean = re.sub(r"[^a-zA-Z0-9_\-\.]", "_", str(user_identifier).strip().lower())[:90]
    return f"user_{clean}"


def send_to_group(group_name: str, event_type: str, data: Dict[str, Any]) -> None:
    """
    Publishes a real-time WebSocket event to all clients subscribed to a Channels group.
    Works reliably from async consumers, sync Django Ninja views (Uvicorn threads), and Celery workers.
    """
    channel_layer = get_channel_layer()
    if channel_layer is None:
        logger.warning(
            f"[WS] No channel_layer available to send '{event_type}' to group '{group_name}'"
        )
        return

    payload = {
        "type": "send_notification",
        "event_type": event_type,
        "data": data or {},
    }

    try:
        # 1. If already inside an active async event loop (e.g. async consumer / async view)
        running_loop = None
        try:
            running_loop = asyncio.get_running_loop()
        except RuntimeError:
            running_loop = None

        if running_loop and running_loop.is_running():
            running_loop.create_task(channel_layer.group_send(group_name, payload))
            return

        # 2. If running in a sync thread inside Uvicorn ASGI, dispatch non-blocking onto Uvicorn's main event loop
        if _MAIN_EVENT_LOOP and _MAIN_EVENT_LOOP.is_running():
            fut = asyncio.run_coroutine_threadsafe(
                channel_layer.group_send(group_name, payload),
                _MAIN_EVENT_LOOP,
            )

            def _log_future_error(done_fut):
                try:
                    exc = done_fut.exception()
                    if exc:
                        logger.warning(
                            f"[WS] Failed sending '{event_type}' to group '{group_name}': {exc}"
                        )
                except Exception:
                    pass

            fut.add_done_callback(_log_future_error)
            return

        # 3. Fallback for standalone sync processes without blocking caller HTTP threads
        def _dispatch_sync():
            try:
                async_to_sync(channel_layer.group_send)(group_name, payload)
            except Exception as exc:
                logger.warning(
                    f"[WS] Failed sending '{event_type}' to group '{group_name}': {exc}"
                )

        threading.Thread(target=_dispatch_sync, daemon=True).start()
    except Exception as exc:
        logger.warning(
            f"[WS] Failed sending '{event_type}' to group '{group_name}': {exc}"
        )


async def asend_to_group(
    group_name: str, event_type: str, data: Dict[str, Any]
) -> None:
    """
    Async-native publisher for consumers already running inside the ASGI event loop.
    Avoids thread-hopping deadlocks when publishing from NotificationConsumer.
    """
    channel_layer = get_channel_layer()
    if channel_layer is None:
        return
    payload = {
        "type": "send_notification",
        "event_type": event_type,
        "data": data or {},
    }
    try:
        await channel_layer.group_send(group_name, payload)
    except Exception as exc:
        logger.warning(
            f"[WS] Async failed sending '{event_type}' to group '{group_name}': {exc}"
        )


async def anotify_teacher(event_type: str, data: Dict[str, Any]) -> None:
    """Async version of notify_teacher for WebSocket consumers."""
    await asend_to_group(TEACHERS_GROUP, event_type, data)


def notify_user(user_id: Any, event_type: str, data: Dict[str, Any]) -> None:
    """Sends a WebSocket event to a specific user (accepts either user UUID or username)."""
    if not user_id:
        return
    send_to_group(get_user_group(user_id), event_type, data)


def notify_teacher(event_type: str, data: Dict[str, Any]) -> None:
    """Sends a WebSocket event to the 'teachers' group (all teachers and admins)."""
    send_to_group(TEACHERS_GROUP, event_type, data)


def notify_all_users(event_type: str, data: Dict[str, Any]) -> None:
    """Broadcasts a WebSocket event to every connected user across the platform."""
    send_to_group(ALL_USERS_GROUP, event_type, data)


def notify_user_and_teachers(
    user_identifier: Any, event_type: str, data: Dict[str, Any]
) -> None:
    """Sends a WebSocket event to both a specific user and all teachers/admins."""
    if user_identifier:
        notify_user(user_identifier, event_type, data)
    notify_teacher(event_type, data)
