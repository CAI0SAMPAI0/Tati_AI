import json
import mimetypes
import re
from pathlib import Path

from django.conf import settings
from django.contrib import admin
from django.http import FileResponse, Http404, HttpResponse, StreamingHttpResponse
from django.urls import include, path, re_path
from django.utils.http import http_date
from django.views.static import serve
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView

from app.routing_utils import compat_path
from app.views import (
    CorsTestView,
    TaskStatusView,
    app_version_view,
    health_check_view,
    metrics_prometheus_view,
    metrics_view,
    root_status_view,
)
from apps.activities.urls import (
    activities_urlpatterns,
    admin_premium_urlpatterns,
    catalog_urlpatterns,
    cefr_admin_urlpatterns,
    cefr_images_urlpatterns,
    exams_urlpatterns,
    flashcard_assets_urlpatterns,
    grammar_urlpatterns,
    speech_urlpatterns,
)
from apps.activities.views.grammar_speech_exams import GrammarTopicsView
from apps.activities.views.hub_catalog_premium import (
    AdminPremiumListCreateView,
    PublicCatalogView,
)
from apps.authentication.urls import auth_urlpatterns, profile_urlpatterns
from apps.authentication.views import ProfileView
from apps.chat.urls import chat_urlpatterns, simulation_urlpatterns
from apps.chat.views.chat import SendChatMessageView
from apps.dashboard.urls import agent_urlpatterns, dashboard_urlpatterns
from apps.notifications.realtime.sse import (
    realtime_presence_sync_view,
    realtime_sse_stream_view,
)
from apps.notifications.urls import notifications_urlpatterns
from apps.notifications.views import NotificationsListView
from apps.payments.urls import payments_urlpatterns
from apps.users.urls import avatar_urlpatterns, users_urlpatterns

# Diretórios sob MEDIA_ROOT estritamente bloqueados para acesso público direto via /media/
_PROTECTED_MEDIA_PREFIXES = (
    "hub_pages",
    "secure_docs",
    "agent_uploads",
    "cefr_references",
    "ai_prompts",
)


def favicon_view(request):
    """Retorna 204 No Content para requisições de favicon.ico dos navegadores."""
    return HttpResponse(status=204)


def robots_txt_view(request):
    """Bloqueia indexação do subdomínio da API para concentrar autoridade SEO nos frontends oficiais."""
    return HttpResponse(
        "User-agent: *\nDisallow: /\n",
        content_type="text/plain; charset=utf-8",
    )


def _apply_safe_media_headers(response: HttpResponse, file_path: Path):
    response["X-Content-Type-Options"] = "nosniff"
    if file_path.suffix.lower() == ".svg":
        # Mitiga Stored XSS em SVGs servidos na origem da API
        response["Content-Security-Policy"] = "sandbox; default-src 'none'"
        response["Content-Disposition"] = f'attachment; filename="{file_path.name}"'


def _serve_cached_media_with_range(request, full_path: Path):
    """Serve imagens e vídeos de flashcards com suporte a HTTP Range (206) e cache imutável."""
    if not full_path.is_file():
        raise Http404("Arquivo de mídia não encontrado.")

    stat_res = full_path.stat()
    file_size = stat_res.st_size
    etag = f'"{int(stat_res.st_mtime)}-{file_size}"'
    content_type, _ = mimetypes.guess_type(str(full_path))
    content_type = content_type or "application/octet-stream"

    cache_headers = {
        "Cache-Control": "public, max-age=31536000, immutable",
        "ETag": etag,
        "Last-Modified": http_date(stat_res.st_mtime),
        "Accept-Ranges": "bytes",
        "Access-Control-Allow-Origin": "*",
    }

    if request.META.get("HTTP_IF_NONE_MATCH") == etag:
        resp = HttpResponse(status=304)
        for k, v in cache_headers.items():
            resp[k] = v
        _apply_safe_media_headers(resp, full_path)
        return resp

    range_header = (request.META.get("HTTP_RANGE") or "").strip()
    range_match = re.match(r"^bytes=(\d+)-(\d*)$", range_header)
    if range_match:
        start = int(range_match.group(1))
        end = int(range_match.group(2)) if range_match.group(2) else file_size - 1
        end = min(end, file_size - 1)
        if start >= file_size or start > end:
            resp = HttpResponse(status=416)
            resp["Content-Range"] = f"bytes */{file_size}"
            return resp

        length = end - start + 1

        def _file_iterator(
            path_obj: Path, offset: int, remaining: int, chunk_size: int = 65536
        ):
            with open(path_obj, "rb") as fh:
                fh.seek(offset)
                left = remaining
                while left > 0:
                    chunk = fh.read(min(chunk_size, left))
                    if not chunk:
                        break
                    left -= len(chunk)
                    yield chunk

        resp = StreamingHttpResponse(
            _file_iterator(full_path, start, length),
            status=206,
            content_type=content_type,
        )
        resp["Content-Length"] = str(length)
        resp["Content-Range"] = f"bytes {start}-{end}/{file_size}"
        for k, v in cache_headers.items():
            resp[k] = v
        _apply_safe_media_headers(resp, full_path)
        return resp

    resp = FileResponse(open(full_path, "rb"), content_type=content_type)
    resp["Content-Length"] = str(file_size)
    for k, v in cache_headers.items():
        resp[k] = v
    _apply_safe_media_headers(resp, full_path)
    return resp


def protected_media_serve(request, path, document_root=None, show_indexes=False):
    """
    Protege arquivos sensíveis da pasta media contra acesso direto e path traversal.
    Resolve o caminho canônico ANTES de validar prefixos protegidos.
    """
    normalized_path = (path or "").replace("\\", "/").lstrip("/")
    if not document_root:
        return HttpResponse(
            json.dumps({"detail": "Acesso direto bloqueado."}, ensure_ascii=False),
            status=403,
            content_type="application/json; charset=utf-8",
        )

    base_dir = Path(document_root).resolve()
    try:
        candidate = (base_dir / normalized_path).resolve()
    except Exception:
        return HttpResponse(
            json.dumps({"detail": "Caminho de mídia inválido."}, ensure_ascii=False),
            status=400,
            content_type="application/json; charset=utf-8",
        )

    if not candidate.is_relative_to(base_dir):
        return HttpResponse(
            json.dumps({"detail": "Acesso direto bloqueado."}, ensure_ascii=False),
            status=403,
            content_type="application/json; charset=utf-8",
        )

    rel_path = candidate.relative_to(base_dir).as_posix()
    for prefix in _PROTECTED_MEDIA_PREFIXES:
        if rel_path == prefix or rel_path.startswith(f"{prefix}/"):
            return HttpResponse(
                json.dumps(
                    {
                        "detail": "Acesso direto bloqueado. Utilize o endpoint autorizado correspondente."
                    },
                    ensure_ascii=False,
                ),
                status=403,
                content_type="application/json; charset=utf-8",
            )

    if rel_path.startswith(("flashcard_media/", "flashcard_images/")):
        return _serve_cached_media_with_range(request, candidate)

    resp = serve(
        request, rel_path, document_root=str(base_dir), show_indexes=show_indexes
    )
    _apply_safe_media_headers(resp, candidate)
    return resp


# Rotas da API montadas sob /api/v1/, /api/ e / (compatibilidade total com frontend, hub-site, mobile e Hermes)
api_urlpatterns = [
    compat_path("", root_status_view, name="api-root"),
    compat_path("health", health_check_view, name="api-health"),
    compat_path("metrics", metrics_view, name="api-metrics"),
    compat_path(
        "metrics/prometheus", metrics_prometheus_view, name="api-metrics-prometheus"
    ),
    compat_path("app/version", app_version_view, name="api-app-version"),
    compat_path("cors-test", CorsTestView.as_view(), name="api-cors-test"),
    compat_path(
        "tasks/status/<str:task_id>", TaskStatusView.as_view(), name="api-task-status"
    ),
    compat_path(
        "tasks/<str:task_id>", TaskStatusView.as_view(), name="api-task-detail"
    ),
    # Sprint 2 — Autenticação, Perfil, Usuários e Avatar
    path("auth/", include(auth_urlpatterns)),
    compat_path("profile", ProfileView.as_view(), name="profile-root"),
    path("profile/", include(profile_urlpatterns)),
    path("users/", include(users_urlpatterns)),
    path("avatar/", include(avatar_urlpatterns)),
    # Sprint 3 — Contratos do Hermes, MCP Server, /agent/* e Dashboard Config/Phase 2/Voice Clone
    path("agent/", include(agent_urlpatterns)),
    path("dashboard/", include(dashboard_urlpatterns)),
    # Sprint 4 — Chat, IA, Áudio, Simulações CEFR & RAG
    compat_path("chat", SendChatMessageView.as_view(), name="chat-root-alias"),
    path("chat/", include(chat_urlpatterns)),
    path("simulation/", include(simulation_urlpatterns)),
    # Sprint 5 — Atividades, Flashcards/SRS, Catálogo, Gramática, Pronúncia, Exames, Premium & CEFR Admin
    path("activities/", include(activities_urlpatterns)),
    compat_path("catalog", PublicCatalogView.as_view(), name="catalog-root-alias"),
    path("catalog/", include(catalog_urlpatterns)),
    compat_path("grammar", GrammarTopicsView.as_view(), name="grammar-root-alias"),
    path("grammar/", include(grammar_urlpatterns)),
    path("speech/", include(speech_urlpatterns)),
    path("exams/", include(exams_urlpatterns)),
    path("flashcard-assets/", include(flashcard_assets_urlpatterns)),
    compat_path(
        "admin/premium",
        AdminPremiumListCreateView.as_view(),
        name="admin-premium-root-alias",
    ),
    path("admin/premium/", include(admin_premium_urlpatterns)),
    path("cefr/admin/", include(cefr_admin_urlpatterns)),
    path("cefr/images/", include(cefr_images_urlpatterns)),
    # Sprint 7 — Notificações & Pagamentos (Mercado Pago)
    compat_path(
        "notifications",
        NotificationsListView.as_view(),
        name="notifications-root-alias",
    ),
    path("notifications/", include(notifications_urlpatterns)),
    path("payments/", include(payments_urlpatterns)),
    # Documentação OpenAPI 3 / Swagger UI (preserva /docs, /api/docs e /api/v1/docs)
    compat_path("openapi.json", SpectacularAPIView.as_view(), name="openapi-schema"),
    compat_path(
        "docs",
        SpectacularSwaggerView.as_view(url_name="openapi-schema"),
        name="swagger-ui",
    ),
]

urlpatterns = [
    path("favicon.ico", favicon_view),
    path("robots.txt", robots_txt_view),
    path("django-admin/", admin.site.urls),
    *(
        [path("__debug__/", include("debug_toolbar.urls"))]
        if "debug_toolbar" in settings.INSTALLED_APPS
        else []
    ),
    re_path(r"^static/(?P<path>.*)$", serve, {"document_root": settings.STATIC_ROOT}),
    re_path(
        r"^media/(?P<path>.*)$",
        protected_media_serve,
        {"document_root": settings.MEDIA_ROOT},
    ),
    # Stream de eventos em tempo real via HTTP/2 SSE (endurecido com token_version + rejeição de refresh)
    path("api/v1/realtime/stream", realtime_sse_stream_view),
    path("api/realtime/stream", realtime_sse_stream_view),
    path("realtime/stream", realtime_sse_stream_view),
    path("api/v1/realtime/presence-sync", realtime_presence_sync_view),
    path("api/realtime/presence-sync", realtime_presence_sync_view),
    path("realtime/presence-sync", realtime_presence_sync_view),
    # Montagem tripla preservada para 100% de compatibilidade com todos os clientes
    path("api/v1/", include(api_urlpatterns)),
    path("api/", include(api_urlpatterns)),
    path("", include(api_urlpatterns)),
]
