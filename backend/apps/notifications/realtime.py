"""
Compatibility & convenience facade for real-time WebSocket event publishing.
Re-exports all WebSocket helpers from apps.notifications.websocket.
"""

from apps.notifications.websocket import (
    ALL_USERS_GROUP,
    TEACHERS_GROUP,
    get_user_group,
    notify_all_users,
    notify_teacher,
    notify_user,
    notify_user_and_teachers,
    send_to_group,
)

__all__ = [
    "ALL_USERS_GROUP",
    "TEACHERS_GROUP",
    "get_user_group",
    "notify_all_users",
    "notify_teacher",
    "notify_user",
    "notify_user_and_teachers",
    "send_to_group",
]
