from datetime import date, datetime
from typing import Any, Optional
import uuid

from django.contrib.auth import get_user_model

User = get_user_model()


def dump_output(obj: Any) -> Any:
    """Converte UUID e datetime em estruturas JSON-safe."""
    if isinstance(obj, list):
        return [dump_output(item) for item in obj]
    if isinstance(obj, tuple):
        return [dump_output(item) for item in obj]
    if isinstance(obj, dict):
        return {k: dump_output(v) for k, v in obj.items()}
    if isinstance(obj, uuid.UUID):
        return str(obj)
    if isinstance(obj, (datetime, date)):
        return obj.isoformat()
    return obj


def optional_user(request) -> Optional[User]:
    """Retorna o usuário autenticado se for instância de `User`, senão `None`."""
    user = getattr(request, "user", None)
    if isinstance(user, User) and getattr(user, "is_authenticated", False):
        return user
    return None


def parse_optional_bool(raw: Any) -> Optional[bool]:
    if raw is None or raw == "":
        return None
    if isinstance(raw, bool):
        return raw
    s = str(raw).strip().lower()
    if s in ("true", "1", "yes", "t"):
        return True
    if s in ("false", "0", "no", "f"):
        return False
    return None
