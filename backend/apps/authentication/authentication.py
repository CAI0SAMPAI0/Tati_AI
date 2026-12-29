import os
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

from django.conf import settings
from django.contrib.auth import get_user_model
from jose import JWTError, jwt
from rest_framework import authentication, exceptions

JWT_ALGORITHM = getattr(settings, "JWT_ALGORITHM", "HS256")
ACCESS_TOKEN_EXPIRE_MINUTES = int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", 60))

# Campos pesados/sensíveis que não precisam ser transferidos no lookup de autenticação
_AUTH_DEFER_FIELDS = (
    "vocabulary",
    "study_goals",
    "weekly_plan",
    "password",
    "reset_token",
    "temp_password",
)


def _get_jwt_secret_key() -> str:
    return str(getattr(settings, "SECRET_KEY", "") or os.getenv("JWT_SECRET_KEY", ""))


def create_access_token(
    data: Dict[str, Any], expires_delta: Optional[timedelta] = None
) -> str:
    to_encode = data.copy()
    expire = (
        datetime.now(timezone.utc) + expires_delta
        if expires_delta
        else datetime.now(timezone.utc) + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    )
    to_encode.update(
        {"exp": expire, "iat": datetime.now(timezone.utc), "type": "access"}
    )
    return jwt.encode(to_encode, _get_jwt_secret_key(), algorithm=JWT_ALGORITHM)


def create_refresh_token(data: Dict[str, Any]) -> str:
    expire = datetime.now(timezone.utc) + timedelta(days=90)
    to_encode = data.copy()
    to_encode.update(
        {"exp": expire, "iat": datetime.now(timezone.utc), "type": "refresh"}
    )
    return jwt.encode(to_encode, _get_jwt_secret_key(), algorithm=JWT_ALGORITHM)


def create_hub_page_token(
    username: str,
    content_id: str,
    email: Optional[str] = None,
    expires_minutes: int = 120,
) -> str:
    expire = datetime.now(timezone.utc) + timedelta(minutes=expires_minutes)
    payload = {
        "sub": username,
        "token_type": "hub_page_view",
        "cid": str(content_id),
        "scope": f"hub_read:{content_id}",
        "email": email or "",
        "exp": expire,
        "iat": datetime.now(timezone.utc),
    }
    return jwt.encode(payload, _get_jwt_secret_key(), algorithm=JWT_ALGORITHM)


def decode_token(token: str) -> Optional[Dict[str, Any]]:
    try:
        return jwt.decode(token, _get_jwt_secret_key(), algorithms=[JWT_ALGORITHM])
    except JWTError:
        return None


decode_jwt_token = decode_token


def is_token_version_valid(user: Any, payload: Dict[str, Any]) -> bool:
    prof = getattr(user, "profile", None)
    if not isinstance(prof, dict):
        return True
    current_tv = int(prof.get("token_version") or 0)
    if current_tv <= 0:
        return True
    token_tv = payload.get("tv")
    try:
        return token_tv is not None and int(token_tv) == current_tv
    except (TypeError, ValueError):
        return False


def authenticate_access_token(token: str) -> Optional[Any]:
    """
    Valida um access token JWT e retorna o `User` correspondente ou `None`.
    Rejeita tokens `hub_page_view`, `refresh` e tokens revogados via `token_version`.
    Função central reutilizável por DRF, SSE e Channels WebSocket Consumers.
    """
    payload = decode_token(token)
    if not payload:
        return None
    if payload.get("token_type") == "hub_page_view":
        return None
    if payload.get("type") == "refresh":
        return None
    username = payload.get("sub")
    if not username:
        return None
    try:
        UserModel = get_user_model()
        user = (
            UserModel.objects.filter(username=username)
            .defer(*_AUTH_DEFER_FIELDS)
            .first()
        )
        if not user or not is_token_version_valid(user, payload):
            return None
        return user
    except Exception:
        return None


def _extract_bearer_token(request) -> Optional[str]:
    auth_header = (
        request.headers.get("authorization")
        or request.headers.get("Authorization")
        or request.META.get("HTTP_AUTHORIZATION")
        or ""
    ).strip()
    if not auth_header:
        return None
    parts = auth_header.split()
    if len(parts) == 2 and parts[0].lower() == "bearer":
        return parts[1].strip()
    return None


class JWTAuthentication(authentication.BaseAuthentication):
    """
    Autenticação Bearer JWT padrão para endpoints autenticados DRF.
    Retorna `None` quando não há header Authorization (delegando a `permission_classes`),
    e lança `AuthenticationFailed` (401) quando um token Bearer inválido/revogado é enviado.
    """

    keyword = "Bearer"

    def authenticate_header(self, request) -> str:
        return self.keyword

    def authenticate(self, request):
        token = _extract_bearer_token(request)
        if not token:
            return None
        user = authenticate_access_token(token)
        if not user:
            raise exceptions.AuthenticationFailed("Unauthorized")
        return (user, token)


class OptionalJWTAuthentication(authentication.BaseAuthentication):
    """
    Autenticação JWT opcional compatível com `OptionalAuthBearer` legado:
    - Nunca rejeita a requisição (retorna `None` -> `AnonymousUser` se token ausente/inválido).
    - Aceita `Authorization: Bearer <token>` e fallback `?token=` quando necessário.
    """

    keyword = "Bearer"

    def authenticate_header(self, request) -> str:
        return self.keyword

    def authenticate(self, request):
        token = _extract_bearer_token(request)
        if token:
            user = authenticate_access_token(token)
            if user:
                return (user, token)

        query_token = (request.GET.get("token") or "").strip()
        if query_token:
            user = authenticate_access_token(query_token)
            if user:
                return (user, query_token)

        return None


try:
    from drf_spectacular.extensions import OpenApiAuthenticationExtension

    class JWTAuthenticationScheme(OpenApiAuthenticationExtension):
        target_class = "apps.authentication.authentication.JWTAuthentication"
        name = "BearerAuth"

        def get_security_definition(self, auto_schema):
            return {
                "type": "http",
                "scheme": "bearer",
                "bearerFormat": "JWT",
            }

    class OptionalJWTAuthenticationScheme(OpenApiAuthenticationExtension):
        target_class = "apps.authentication.authentication.OptionalJWTAuthentication"
        name = "OptionalBearerAuth"

        def get_security_definition(self, auto_schema):
            return {
                "type": "http",
                "scheme": "bearer",
                "bearerFormat": "JWT",
            }

except Exception:
    pass
