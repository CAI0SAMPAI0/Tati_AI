from channels.db import database_sync_to_async
from asgiref.sync import sync_to_async, async_to_sync
from django.contrib.auth import get_user_model


@database_sync_to_async
def aget_user_by_username(username: str):
    User = get_user_model()
    return User.objects.filter(username=username).first()


@database_sync_to_async
def aget_user_auth_by_username(username: str):
    """Lookup leve de autenticação para consumers WebSocket/SSE validando identidade, role e token_version."""
    User = get_user_model()
    return (
        User.objects.filter(username=username)
        .only("username", "role", "email", "name", "profile")
        .first()
    )


__all__ = [
    "database_sync_to_async",
    "sync_to_async",
    "async_to_sync",
    "aget_user_by_username",
    "aget_user_auth_by_username",
]
