from ninja import NinjaAPI, Router
from django.http import JsonResponse, HttpRequest
import asyncio
import os
import time
import logging
import weakref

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
    from django.db import connection

    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")


class AppNinjaAPI(NinjaAPI):
    """
    Subclasse da NinjaAPI com geração determinística e única de operation_id
    evitando colisões de nomes quando a mesma view atende a múltiplos paths/métodos
    (ex: com/sem barra, aliases e rotas secundárias).
    """

    def get_openapi_operation_id(self, operation) -> str:
        name = operation.view_func.__name__
        module = operation.view_func.__module__
        base = (module + "_" + name).replace(".", "_")
        methods = "_".join(m.lower() for m in operation.methods) if operation.methods else "op"
        raw_path = operation.path
        if raw_path == "/":
            path_slug = "root"
        elif raw_path == "":
            path_slug = "empty"
        else:
            path_slug = (
                raw_path.strip("/")
                .replace("/", "_")
                .replace("-", "_")
                .replace("{", "")
                .replace("}", "")
            )
            if raw_path.endswith("/"):
                path_slug += "_slash"

        return f"{base}_{methods}_{path_slug}"


api = AppNinjaAPI(
    title="Teacher Tati AI API",
    version="2.2.0",
    description="API RESTful de Alta Performance (Django-Ninja) para Teacher Tati AI",
    docs_url="/docs",
)


@api.exception_handler(Exception)
def global_exception_handler(request, exc):
    logger.exception(f"Erro não tratado: {exc}")
    return JsonResponse(
        {
            "detail": "Internal Server Error",
            "error": str(exc)
            if os.getenv("DEBUG", "False").lower() in ("true", "1")
            else "Erro interno no servidor.",
            "path": request.path,
        },
        status=500,
    )


@api.api_operation(["GET", "HEAD"], "/", tags=["System"])
async def root_status(request):
    """
    Status raiz da API para balanceadores de carga e health checks (suporta GET e HEAD).
    """
    return {
        "service": "Teacher Tati AI API",
        "status": "online",
        "version": "2.2.0",
        "docs": "/docs",
    }


@api.get("/gradio_api/info", tags=["System"])
async def gradio_api_info(request):
    """
    Responde à sondagem do iframe da Hugging Face Spaces evitando erros 404 nos logs.
    """
    return {"named_endpoints": {}, "unnamed_endpoints": {}}


@api.api_operation(["GET", "POST"], "/api/predict", tags=["System"])
async def gradio_predict_stub(request):
    """
    Responde à sondagem de inferência do Hugging Face Spaces/Gradio evitando erros 404 nos logs.
    """
    return {"data": []}


@api.get("/health", tags=["System"])
async def health_check(request):
    """
    Health check assíncrono de alta concorrência da API e do banco de dados (Django ORM).
    Coalesce sondagens simultâneas e aplica cache curto de 5s no ping SELECT 1 para aguentar
    picos de 1.000+ req/s no Uvicorn sem saturar o pool de conexões do PostgreSQL.
    """
    now = time.monotonic()

    if (now - _health_cache_state["checked_at"]) >= _HEALTH_CACHE_TTL_SEC:
        async with _get_health_lock():
            now_inner = time.monotonic()
            if (now_inner - _health_cache_state["checked_at"]) >= _HEALTH_CACHE_TTL_SEC:
                from asgiref.sync import sync_to_async

                try:
                    await sync_to_async(_run_db_ping_sync, thread_sensitive=False)()
                    _health_cache_state["db_status"] = "ok"
                    _health_cache_state["db_msg"] = "Database connection verified successfully"
                except Exception as e:
                    _health_cache_state["db_status"] = "error"
                    _health_cache_state["db_msg"] = f"TEST_FAILED: {e}"
                _health_cache_state["checked_at"] = time.monotonic()

    return {
        "status": "ok",
        "database": _health_cache_state["db_status"],
        "service": "Teacher Tati API (Django-Ninja)",
        "version": "2.2.0",
        "db_check": _health_cache_state["db_msg"],
    }


@api.get("/metrics", tags=["System"])
async def metrics(request):
    """
    Endpoint de métricas de uptime e integridade para HuggingFace/Railway.
    """
    return {"status": "healthy", "service": "tati-ai-django", "uptime": "ok"}


@api.get("/metrics/prometheus", tags=["System"])
def metrics_prometheus(request):
    """
    Endpoint Prometheus text exposition (latência/tokens de IA, Colab CLI e último backup).
    Consumido pelo Prometheus interno da VPS para painéis no Grafana.
    """
    from django.http import HttpResponse
    from shared.ai_metrics import render_prometheus_metrics

    return HttpResponse(
        render_prometheus_metrics(),
        content_type="text/plain; version=0.0.4; charset=utf-8",
    )


@api.get("/app/version", tags=["System"])
async def app_version(request):
    """
    Retorna a versão mínima do app móvel e URL de download do APK.
    """
    download_url = os.getenv(
        "APP_DOWNLOAD_URL", "https://tati-ai.vercel.app/downloads/tati-ai.apk"
    )
    return {
        "android": os.getenv("APP_VERSION_ANDROID", "1.0.0"),
        "download_url": download_url,
    }


from apps.authentication.security import auth_optional
from apps.authentication.api import auth_router, profile_router
from apps.users.api import users_router, avatar_router
from apps.activities.api import (
    activities_router,
    catalog_router,
    grammar_router,
    speech_router,
    flashcard_assets_router,
    admin_premium_router,
    cefr_admin_router,
    cefr_images_router,
    exams_router,
)
from apps.chat.api import chat_router
from apps.chat.simulation_api import simulation_router
from apps.payments.api import payments_router
from apps.notifications.api import notifications_router
from apps.dashboard.api import dashboard_router

api.add_router("/auth", auth_router)
api.add_router("/profile", profile_router)
api.add_router("/users", users_router)
api.add_router("/avatar", avatar_router)
api.add_router("/activities", activities_router)
api.add_router("/catalog", catalog_router)
api.add_router("/grammar", grammar_router)
api.add_router("/speech", speech_router)
api.add_router("/exams", exams_router)
api.add_router("/chat", chat_router)
api.add_router("/simulation", simulation_router)
api.add_router("/payments", payments_router)
api.add_router("/notifications", notifications_router)
api.add_router("/dashboard", dashboard_router)
api.add_router("/flashcard-assets", flashcard_assets_router)
api.add_router("/admin/premium", admin_premium_router)
api.add_router("/cefr/admin", cefr_admin_router)
api.add_router("/cefr/images", cefr_images_router)

tasks_router = Router(tags=["Async Tasks"])


@tasks_router.get("/status/{task_id}", auth=auth_optional)
@tasks_router.get("/{task_id}", auth=auth_optional)
def get_task_status(request: HttpRequest, task_id: str):
    return {"status": "success", "success": True, "task_id": task_id}


api.add_router("/tasks", tasks_router)


@api.get("/cors-test", auth=auth_optional)
def cors_test(request: HttpRequest):
    """
    Endpoint de teste de conectividade e CORS para o frontend.
    """
    return {"status": "ok", "message": "CORS is working properly!"}
