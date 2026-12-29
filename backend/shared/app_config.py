from __future__ import annotations

import os
from typing import Iterable, Optional
from urllib.parse import urlparse

from django.conf import settings

STAFF_ROLES: frozenset[str] = frozenset(
    {
        "programador",
        "programmer",
        "professor",
        "professora",
        "teacher",
        "admin",
        "staff",
    }
)
PROGRAMMER_ROLES: frozenset[str] = frozenset({"programador", "programmer"})
TEACHER_ROLES: frozenset[str] = frozenset({"professor", "professora", "teacher"})


def parse_csv_env(env_var: str, default: str = "") -> list[str]:
    raw = os.getenv(env_var, default) or ""
    return [item.strip() for item in raw.split(",") if item.strip()]


def parse_csv_setting(setting_name: str, env_var: Optional[str] = None) -> list[str]:
    val = getattr(settings, setting_name, None)
    if isinstance(val, (list, tuple, set, frozenset)):
        return [str(item).strip() for item in val if str(item).strip()]
    if isinstance(val, str) and val.strip():
        return [item.strip() for item in val.split(",") if item.strip()]
    if env_var:
        return parse_csv_env(env_var)
    return []


def _extract_origin(raw_url: str) -> str:
    raw = (raw_url or "").strip().rstrip("/")
    if not raw:
        return ""
    if not raw.startswith(("http://", "https://")):
        raw = f"https://{raw}"
    parsed = urlparse(raw)
    if parsed.scheme in ("http", "https") and parsed.netloc:
        return f"{parsed.scheme}://{parsed.netloc}"
    return ""


def get_frontend_url(path: str = "") -> str:
    """
    Retorna a URL base do frontend (configurada via settings.FRONTEND_URL / env FRONTEND_URL)
    concatenada opcionalmente com um path relativo seguro.
    """
    base = (
        (getattr(settings, "FRONTEND_URL", "") or os.getenv("FRONTEND_URL", "") or "")
        .strip()
        .rstrip("/")
    )
    if not base:
        origins = get_allowed_frontend_origins()
        base = origins[0] if origins else ""
    if not base:
        return ""

    if not path:
        return base

    clean_path = str(path).strip()
    if not clean_path.startswith("/") or clean_path.startswith("//"):
        return base
    return f"{base}{clean_path}"


def get_frontend_host() -> str:
    base = get_frontend_url()
    if not base:
        return ""
    parsed = urlparse(
        base if base.startswith(("http://", "https://")) else f"https://{base}"
    )
    return parsed.netloc or ""


def get_hub_url(path: str = "") -> str:
    """Retorna a URL do frontend do Hub (HUB_FRONTEND_URL), com fallback para FRONTEND_URL."""
    base = (
        (
            getattr(settings, "HUB_FRONTEND_URL", "")
            or os.getenv("HUB_FRONTEND_URL", "")
            or ""
        )
        .strip()
        .rstrip("/")
    )
    if not base:
        return get_frontend_url(path)
    if not path:
        return base
    clean_path = str(path).strip()
    if not clean_path.startswith("/") or clean_path.startswith("//"):
        return base
    return f"{base}{clean_path}"


def get_allowed_frontend_origins() -> list[str]:
    """Coleta todas as origens de frontend permitidas a partir de settings/env (sem hardcode)."""
    origins: list[str] = []
    candidates: list[str] = []

    for key in ("FRONTEND_URL", "HUB_FRONTEND_URL"):
        val = getattr(settings, key, "") or os.getenv(key, "")
        if val:
            candidates.append(str(val))

    candidates.extend(
        parse_csv_setting("ALLOWED_FRONTEND_ORIGINS", "ALLOWED_FRONTEND_ORIGINS")
    )
    candidates.extend(parse_csv_setting("CORS_ALLOWED_ORIGINS", "CORS_ALLOWED_ORIGINS"))

    for cand in candidates:
        origin = _extract_origin(cand)
        if origin and origin not in origins:
            origins.append(origin)
    return origins


def get_app_download_url() -> str:
    explicit = (os.getenv("APP_DOWNLOAD_URL") or "").strip()
    if explicit:
        return explicit
    return get_frontend_url("/downloads/tati-ai.apk")


def get_admin_notification_email() -> str:
    """Retorna o e-mail de notificação administrativa/dev configurado via settings/env."""
    for candidate in (
        os.getenv("EMAIL_FEEDBACK"),
        getattr(settings, "DEV_NOTIFICATION_EMAIL", None),
        os.getenv("DEV_NOTIFICATION_EMAIL"),
        getattr(settings, "DEFAULT_FROM_EMAIL", None),
        getattr(settings, "EMAIL_HOST_USER", None),
    ):
        if candidate and isinstance(candidate, str) and "@" in candidate:
            return candidate.strip()
    return ""


def get_excluded_usernames(*extra_env_vars: str) -> set[str]:
    """
    Retorna usernames explicitamente excluídos via variáveis de ambiente (nunca hardcoded).
    Para filtrar equipe/staff, combine sempre com `STAFF_ROLES` via campo `role`.
    """
    excluded: set[str] = set()
    for env_name in ("EXCLUDED_USERNAMES", *extra_env_vars):
        for item in parse_csv_env(env_name):
            excluded.add(item.lower())
    return excluded


def get_staff_roles() -> set[str]:
    return set(STAFF_ROLES)


def is_staff_role(role: Optional[str]) -> bool:
    return str(role or "").strip().lower() in STAFF_ROLES


def is_programmer_role(role: Optional[str]) -> bool:
    return str(role or "").strip().lower() in PROGRAMMER_ROLES


def is_staff_user(user) -> bool:
    if not user:
        return False
    role = str(getattr(user, "role", "") or "").strip().lower()
    if role in STAFF_ROLES:
        return True
    if (
        getattr(user, "is_superuser", False)
        or getattr(user, "is_teacher", False)
        or getattr(user, "is_programmer", False)
    ):
        return True
    return False


def is_programmer_user(user) -> bool:
    if not user:
        return False
    role = str(getattr(user, "role", "") or "").strip().lower()
    if role in PROGRAMMER_ROLES:
        return True
    configured = {
        u.lower()
        for u in parse_csv_setting("PROGRAMMER_USERNAMES", "PROGRAMMER_USERNAMES")
    }
    uname = str(getattr(user, "username", "") or "").strip().lower()
    return bool(configured and uname in configured)


def is_plans_beta_user(user) -> bool:
    """Retorna True apenas para desenvolvedores (`programador`) e usuários liberados em `PLANS_BETA_USERNAMES`."""
    if not user:
        return False
    if is_programmer_user(user):
        return True
    configured = {
        u.lower()
        for u in parse_csv_setting("PLANS_BETA_USERNAMES", "PLANS_BETA_USERNAMES")
    }
    uname = str(getattr(user, "username", "") or "").strip().lower()
    return bool(configured and uname in configured)


def get_trusted_client_ip(request) -> str:
    """
    Extrai o IP do cliente de forma resistente a spoofing de X-Forwarded-For.
    Por padrão assume 1 proxy reverso confiável (ex.: Traefik/Nginx) quando
    TRUSTED_PROXY_COUNT >= 1: pega o hop imediatamente anterior aos proxies confiáveis
    (da direita para a esquerda), ou REMOTE_ADDR quando TRUSTED_PROXY_COUNT == 0.
    """
    meta = getattr(request, "META", {}) or {}
    remote_addr = (meta.get("REMOTE_ADDR") or "127.0.0.1").strip()

    try:
        proxy_count = int(os.getenv("TRUSTED_PROXY_COUNT", "1"))
    except ValueError:
        proxy_count = 1

    if proxy_count <= 0:
        return remote_addr

    x_real_ip = (meta.get("HTTP_X_REAL_IP") or "").strip()
    x_forwarded = (meta.get("HTTP_X_FORWARDED_FOR") or "").strip()

    if x_forwarded:
        hops = [h.strip() for h in x_forwarded.split(",") if h.strip()]
        if hops:
            idx = max(0, len(hops) - proxy_count)
            return hops[idx]

    if x_real_ip:
        return x_real_ip

    return remote_addr


def build_host_list_from_urls(urls: Iterable[str]) -> list[str]:
    hosts: list[str] = []
    for raw in urls:
        val = (raw or "").strip()
        if not val:
            continue
        parsed = urlparse(val if "://" in val else f"https://{val}")
        host = (parsed.hostname or "").strip().lower()
        if host and host != "*" and host not in hosts:
            hosts.append(host)
    return hosts
