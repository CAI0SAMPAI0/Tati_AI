from django.http import HttpRequest as DjangoHttpRequest
from ninja.errors import HttpError

from apps.authentication.models import User
from shared.app_config import is_programmer_user, is_staff_user


class HttpRequest(DjangoHttpRequest):
    auth: User


def require_staff_user(request: HttpRequest):
    user = request.auth
    if not user or not is_staff_user(user):
        raise HttpError(403, "Acesso restrito à equipe pedagógica e administradores.")
    return user


def require_programmer_user(request: HttpRequest):
    user = request.auth
    if not user or not is_programmer_user(user):
        raise HttpError(403, "Acesso restrito ao Programador / Administrador.")
    return user


def require_strict_programador_user(request: HttpRequest):
    """
    Restringe acesso EXCLUSIVAMENTE ao perfil/role de programador (sem hardcode de username).
    """
    user = request.auth
    role_clean = str(getattr(user, "role", "") or "").lower().strip()
    if not user or role_clean not in ("programador", "programmer"):
        raise HttpError(403, "Acesso restrito exclusivamente ao Programador.")
    return user
