import asyncio
import logging
import re
from typing import Any, Dict
from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer

logger = logging.getLogger(__name__)

ALL_USERS_GROUP = "all_users"
TEACHERS_GROUP = "teachers"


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
    Works transparently from both synchronous (Django views, Celery) and asynchronous contexts.
    """
    channel_layer = get_channel_layer()
    if channel_layer is None:
        logger.warning(f"[WS] No channel_layer available to send '{event_type}' to group '{group_name}'")
        return

    payload = {
        "type": "send_notification",
        "event_type": event_type,
        "data": data or {},
    }

    try:
        loop = None
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None

        if loop and loop.is_running():
            loop.create_task(channel_layer.group_send(group_name, payload))
        else:
            async_to_sync(channel_layer.group_send)(group_name, payload)
    except Exception as exc:
        logger.warning(f"[WS] Failed sending '{event_type}' to group '{group_name}': {exc}")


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


def notify_user_and_teachers(user_identifier: Any, event_type: str, data: Dict[str, Any]) -> None:
    """Sends a WebSocket event to both a specific user and all teachers/admins."""
    if user_identifier:
        notify_user(user_identifier, event_type, data)
    notify_teacher(event_type, data)
