from django.conf import settings
from django.contrib import admin
from django.http import HttpResponse
from django.urls import include, path, re_path
from django.views.static import serve

from app.api import api
from apps.notifications.realtime.sse import (
    realtime_presence_sync_view,
    realtime_sse_stream_view,
)


import json
import mimetypes
import os
import re
from pathlib import Path
from django.http import FileResponse, Http404, StreamingHttpResponse
from django.utils.http import http_date


def favicon_view(request):
    """Retorna 204 No Content para requisições de favicon.ico dos navegadores."""
    return HttpResponse(status=204)


def robots_txt_view(request):
    """Bloqueia indexação do subdomínio da API para concentrar autoridade SEO nos frontends oficiais."""
    return HttpResponse(
        "User-agent: *\nDisallow: /\n",
        content_type="text/plain; charset=utf-8",
    )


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

        def _file_iterator(path_obj: Path, offset: int, remaining: int, chunk_size: int = 65536):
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
        return resp

    resp = FileResponse(open(full_path, "rb"), content_type=content_type)
    resp["Content-Length"] = str(file_size)
    for k, v in cache_headers.items():
        resp[k] = v
    return resp


def protected_media_serve(request, path, document_root=None, show_indexes=False):
    """
    Protege arquivos sensíveis da pasta media contra acesso direto e path traversal.
    Resolve o caminho canônico ANTES de validar prefixos protegidos ('hub_pages/', 'secure_docs/').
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
    if (
        rel_path == "hub_pages"
        or rel_path.startswith("hub_pages/")
        or rel_path == "secure_docs"
        or rel_path.startswith("secure_docs/")
    ):
        return HttpResponse(
            json.dumps({"detail": "Acesso direto bloqueado. Utilize o visualizador seguro do Hub."}, ensure_ascii=False),
            status=403,
            content_type="application/json; charset=utf-8",
        )

    if rel_path.startswith(("flashcard_media/", "flashcard_images/")):
        return _serve_cached_media_with_range(request, candidate)

    return serve(request, rel_path, document_root=str(base_dir), show_indexes=show_indexes)


urlpatterns = [
    # Favicon rápido para evitar 404 em logs
    path("favicon.ico", favicon_view),
    # Robots.txt rápido para indexadores
    path("robots.txt", robots_txt_view),
    # Painel Administrativo Nativo do Django
    path("django-admin/", admin.site.urls),
    # Django Debug Toolbar (apenas se habilitado nas settings)
    *(
        [path("__debug__/", include("debug_toolbar.urls"))]
        if "debug_toolbar" in settings.INSTALLED_APPS
        else []
    ),
    # Servir arquivos estáticos (CSS, JS, Imagens do Admin) e de Mídia
    re_path(r"^static/(?P<path>.*)$", serve, {"document_root": settings.STATIC_ROOT}),
    re_path(r"^media/(?P<path>.*)$", protected_media_serve, {"document_root": settings.MEDIA_ROOT}),
    # Stream de eventos em tempo real via HTTP/2 SSE (Authorization: Bearer, sem token na URL e imune a bloqueio de WS)
    path("api/v1/realtime/stream", realtime_sse_stream_view),
    path("api/realtime/stream", realtime_sse_stream_view),
    path("realtime/stream", realtime_sse_stream_view),
    path("api/v1/realtime/presence-sync", realtime_presence_sync_view),
    path("api/realtime/presence-sync", realtime_presence_sync_view),
    path("realtime/presence-sync", realtime_presence_sync_view),
    # NinjaAPI Router montado tanto em /api/v1/, /api/ e na raiz para compatibilidade total com todos os apps e frontends
    path("api/v1/", api.urls),
    path("api/", api.urls),
    path("", api.urls),
]
