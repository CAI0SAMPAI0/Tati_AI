import hashlib
import hmac
from typing import Any

import bcrypt
from django.contrib.auth import get_user_model

from apps.authentication.authentication import (
    ACCESS_TOKEN_EXPIRE_MINUTES,
    JWT_ALGORITHM,
    _AUTH_DEFER_FIELDS,
    _get_jwt_secret_key,
    authenticate_access_token,
    create_access_token,
    create_hub_page_token,
    create_refresh_token,
    decode_jwt_token,
    decode_token,
    is_token_version_valid,
)
from shared.exceptions import DomainHttpError


class _LazyUserModel:
    def __getattr__(self, name: str):
        return getattr(get_user_model(), name)

    def __call__(self, *args, **kwargs):
        return get_user_model()(*args, **kwargs)


User = _LazyUserModel()
JWT_SECRET_KEY = _get_jwt_secret_key()

# Alias de retrocompatibilidade para serviços e consumers
_is_token_version_valid = is_token_version_valid


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """
    Verifica a senha suportando bcrypt, hashers nativos do Django (PBKDF2/Argon2)
    e fallback SHA256 legado em tempo constante.
    """
    if not hashed_password or not plain_password:
        return False

    if hashed_password == "google_authenticated":
        return False

    # 1. bcrypt nativo ($2b$, $2a$, $2y$, $2)
    if hashed_password.startswith(("$2b$", "$2a$", "$2y$", "$2")):
        try:
            if bcrypt.checkpw(
                plain_password.encode("utf-8"), hashed_password.encode("utf-8")
            ):
                return True
        except Exception:
            pass

    # 2. Hashers do Django (pbkdf2_sha256, argon2, etc.)
    try:
        from django.contrib.auth.hashers import check_password

        if check_password(plain_password, hashed_password):
            return True
    except Exception:
        pass

    # 3. Fallback SHA256 legado (comparação em tempo constante)
    try:
        digest = hashlib.sha256(plain_password.encode("utf-8")).hexdigest()
        if hmac.compare_digest(digest, str(hashed_password)):
            return True
    except Exception:
        pass

    return False


def hash_password(password: str) -> str:
    """Gera hash seguro com bcrypt compatível com o histórico de usuários."""
    salt = bcrypt.gensalt()
    return bcrypt.hashpw(password.encode("utf-8"), salt).decode("utf-8")


def require_programmer(user: Any):
    if not user or isinstance(user, bool) or not getattr(user, "is_programmer", False):
        raise DomainHttpError(
            403, "Acesso restrito apenas ao programador / superadmin."
        )


def require_teacher(user: Any):
    if not user or isinstance(user, bool) or not getattr(user, "is_teacher", False):
        raise DomainHttpError(
            403, "Acesso restrito apenas à professora ou equipe administrativa."
        )


__all__ = [
    "ACCESS_TOKEN_EXPIRE_MINUTES",
    "JWT_ALGORITHM",
    "JWT_SECRET_KEY",
    "User",
    "_AUTH_DEFER_FIELDS",
    "_get_jwt_secret_key",
    "_is_token_version_valid",
    "authenticate_access_token",
    "create_access_token",
    "create_hub_page_token",
    "create_refresh_token",
    "decode_jwt_token",
    "decode_token",
    "hash_password",
    "is_token_version_valid",
    "require_programmer",
    "require_teacher",
    "verify_password",
]
