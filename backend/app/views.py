import asyncio
import hmac
import ipaddress
import logging
import os
import time
import weakref

from asgiref.sync import sync_to_async
from django.http import HttpResponse, JsonResponse
from django.views.decorators.http import require_http_methods
from drf_spectacular.utils import OpenApiTypes, extend_schema
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.authentication.authentication import (
    JWTAuthentication,
    OptionalJWTAuthentication,
)

logger = logging.getLogger(__name__)

_HEALTH_CACHE_TTL_SEC = 5.0
_health_cache_state = {
    "checked_at": 0.0,
    "db_status": "ok",
    "db_msg": "Database connection verified successfully",
}
_health_locks: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock]" = (
    weakref.WeakKeyDictionary()
)


def _get_health_lock() -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    lock = _health_locks.get(loop)
    if lock is None:
        lock = asyncio.Lock()
        _health_locks[loop] = lock
    return lock


def _run_db_ping_sync():
    from django.db import close_old_connections, connection

    try:
        if not connection.in_atomic_block:
            close_old_connections()
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
    finally:
        if not connection.in_atomic_block:
            close_old_connections()


@require_http_methods(["GET", "HEAD"])
async def root_status_view(request):
    """Status raiz da API para balanceadores de carga e health checks (GET e HEAD)."""
    payload = {
        "service": "Teacher Tati AI API",
        "status": "online",
        "version": "2.2.0",
        "docs": "/docs",
    }
    if request.method == "HEAD":
        return HttpResponse(status=200, content_type="application/json")
    return JsonResponse(payload, status=200)


@require_http_methods(["GET", "HEAD"])
async def health_check_view(request):
    """
    Health check assíncrono de alta concorrência da API e do banco de dados (Django ORM).
    Coalesce sondagens simultâneas e aplica cache curto de 5s no ping SELECT 1.
    """
    now = time.monotonic()

    if (now - _health_cache_state["checked_at"]) >= _HEALTH_CACHE_TTL_SEC:
        async with _get_health_lock():
            now_inner = time.monotonic()
            if (now_inner - _health_cache_state["checked_at"]) >= _HEALTH_CACHE_TTL_SEC:
                try:
                    await sync_to_async(_run_db_ping_sync, thread_sensitive=True)()
                    _health_cache_state["db_status"] = "ok"
                    _health_cache_state["db_msg"] = (
                        "Database connection verified successfully"
                    )
                except Exception as exc:
                    logger.error(f"[Health] Database ping failed: {exc}")
                    _health_cache_state["db_status"] = "error"
                    _health_cache_state["db_msg"] = "Database connection check failed"
                _health_cache_state["checked_at"] = time.monotonic()

    is_ok = _health_cache_state["db_status"] == "ok"
    payload = {
        "status": "ok" if is_ok else "error",
        "database": _health_cache_state["db_status"],
        "service": "Teacher Tati API (DRF)",
        "version": "2.2.0",
        "db_check": _health_cache_state["db_msg"],
    }
    return JsonResponse(payload, status=200 if is_ok else 503)


@require_http_methods(["GET"])
async def metrics_view(request):
    """Endpoint leve de uptime e integridade."""
    return JsonResponse(
        {"status": "healthy", "service": "tati-ai-django", "uptime": "ok"}
    )


@require_http_methods(["GET"])
def metrics_prometheus_view(request):
    """
    Endpoint Prometheus text exposition (latência/tokens de IA, Colab CLI e último backup).
    Protegido por token Bearer/header METRICS_TOKEN ou acesso restrito a loopback/rede interna.
    """
    from shared.ai_metrics import render_prometheus_metrics

    expected_token = (os.getenv("METRICS_TOKEN") or "").strip()
    if expected_token:
        auth_header = (request.headers.get("Authorization") or "").strip()
        provided = (
            auth_header[7:].strip()
            if auth_header.lower().startswith("bearer ")
            else (request.headers.get("X-Metrics-Token") or "").strip()
        )
        if not provided or not hmac.compare_digest(provided, expected_token):
            return HttpResponse("Unauthorized", status=401)
    else:
        remote_ip = (request.META.get("REMOTE_ADDR") or "").strip()
        try:
            ip_obj = ipaddress.ip_address(remote_ip)
            if not (ip_obj.is_loopback or ip_obj.is_private):
                return HttpResponse("Forbidden", status=403)
        except ValueError:
            return HttpResponse("Forbidden", status=403)

    return HttpResponse(
        render_prometheus_metrics(),
        content_type="text/plain; version=0.0.4; charset=utf-8",
    )


@require_http_methods(["GET"])
async def app_version_view(request):
    """Retorna a versão mínima do app móvel e URL de download do APK."""
    from shared.app_config import get_app_download_url

    return JsonResponse(
        {
            "android": os.getenv("APP_VERSION_ANDROID", "1.0.0"),
            "download_url": get_app_download_url(),
        }
    )


class CorsTestView(APIView):
    """Endpoint de teste de conectividade e CORS para o frontend."""

    authentication_classes = [OptionalJWTAuthentication]
    permission_classes = [AllowAny]

    @extend_schema(tags=["System"], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        return Response({"status": "ok", "message": "CORS is working properly!"})


class TaskStatusView(APIView):
    """Compatibilidade com consulta de status de tarefas assíncronas (/tasks/{task_id})."""

    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(tags=["Async Tasks"], responses={200: OpenApiTypes.OBJECT})
    def get(self, request, task_id: str):
        return Response({"status": "success", "success": True, "task_id": task_id})
