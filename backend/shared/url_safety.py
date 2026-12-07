"""
Validador compartilhado anti-SSRF e sanitizador de identificadores para requisições outbound
(Hermes plugins/Instinct, Playwright scraper, proxies de mídia e integrações externas).
"""

from __future__ import annotations

import ipaddress
import re
import socket
from typing import Iterable, Optional
from urllib.parse import urlparse

BLOCKED_HOSTNAMES = frozenset(
    {
        "localhost",
        "localhost.localdomain",
        "ip6-localhost",
        "ip6-loopback",
        "metadata.google.internal",
        "metadata",
        "instance-data",
    }
)

BLOCKED_HOST_SUFFIXES = (
    ".local",
    ".internal",
    ".localhost",
    ".home.arpa",
    ".svc",
    ".cluster.local",
)

SAFE_IDENTIFIER_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")


def _is_forbidden_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return bool(
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    )


def validate_outbound_url(
    url: str,
    *,
    allowed_domains: Optional[Iterable[str]] = None,
    require_https: bool = False,
    resolve_dns: Optional[bool] = None,
) -> tuple[bool, str]:
    """
    Valida uma URL de destino antes de requisições HTTP / headless browser.
    Retorna `(True, normalized_url)` ou `(False, motivo)`.
    """
    if resolve_dns is None:
        try:
            from django.conf import settings

            resolve_dns = bool(getattr(settings, "SSRF_DNS_RESOLUTION_ENABLED", True))
        except Exception:
            resolve_dns = True
    raw = (url or "").strip()
    if not raw or len(raw) > 2048:
        return False, "URL vazia ou longa demais."

    if any(ch in raw for ch in ("\r", "\n", "\x00")):
        return False, "URL contém caracteres de controle inválidos."

    try:
        parsed = urlparse(raw)
    except Exception:
        return False, "URL malformada."

    allowed_schemes = ("https",) if require_https else ("http", "https")
    if parsed.scheme.lower() not in allowed_schemes:
        return False, f"Esquema '{parsed.scheme}' não permitido."

    if parsed.username or parsed.password:
        return False, "Credenciais embutidas na URL não são permitidas."

    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        return False, "Host ausente na URL."

    if host in BLOCKED_HOSTNAMES or any(host.endswith(suf) for suf in BLOCKED_HOST_SUFFIXES):
        return False, f"Host interno '{host}' bloqueado."

    # Se host for IP literal, valida diretamente
    try:
        literal_ip = ipaddress.ip_address(host)
        if _is_forbidden_ip(literal_ip):
            return False, f"Endereço IP privado/interno '{host}' bloqueado."
    except ValueError:
        literal_ip = None

    if allowed_domains is not None:
        normalized_domains = [d.strip().lower().lstrip(".") for d in allowed_domains if d and d.strip()]
        if not any(host == d or host.endswith(f".{d}") for d in normalized_domains):
            return False, f"Domínio '{host}' fora da lista de domínios permitidos."

    if resolve_dns and literal_ip is None:
        try:
            infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)
        except socket.gaierror:
            return False, f"Não foi possível resolver DNS para '{host}'."
        except Exception:
            return False, f"Falha ao validar DNS para '{host}'."

        if not infos:
            return False, f"DNS sem registros para '{host}'."

        for info in infos:
            ip_str = info[4][0]
            try:
                resolved_ip = ipaddress.ip_address(ip_str)
                if _is_forbidden_ip(resolved_ip):
                    return False, f"Host '{host}' resolve para IP interno/privado bloqueado."
            except ValueError:
                return False, f"Endereço IP inválido retornado pelo DNS para '{host}'."

    return True, raw


def is_safe_outbound_url(
    url: str,
    *,
    allowed_domains: Optional[Iterable[str]] = None,
    require_https: bool = False,
    resolve_dns: bool = True,
) -> bool:
    ok, _ = validate_outbound_url(
        url,
        allowed_domains=allowed_domains,
        require_https=require_https,
        resolve_dns=resolve_dns,
    )
    return ok


def sanitize_safe_identifier(value: str, fallback: str = "") -> str:
    """Valida identificadores usados em paths/URLs (ex.: sessão WAHA) impedindo path traversal."""
    cleaned = (value or "").strip()
    if SAFE_IDENTIFIER_RE.match(cleaned):
        return cleaned
    return fallback
