import ipaddress
import logging
import socket
from urllib.parse import urlparse

import httpx
from django.http import HttpResponse
from drf_spectacular.utils import extend_schema
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.authentication.authentication import OptionalJWTAuthentication
from shared.cache import BoundedBytesCache, sync_cache_get, sync_cache_set
from shared.exceptions import DomainHttpError as HttpError
from shared.text_utils import is_cefr_allowed_for_user

from ..models import Game, NewsItem
from ..services import ExternalContentService, PodcastService, SubmissionService
from ._utils import dump_output, optional_user

logger = logging.getLogger(__name__)

_ACTIVITY_IMAGE_CACHE = BoundedBytesCache(max_items=200, max_bytes=24 * 1024 * 1024)
_ALLOWED_ACTIVITY_DOMAINS = ("test-english.com", "liveworksheets.com")


def _filter_catalog_by_user(user, catalog: dict) -> dict:
    if not isinstance(catalog, dict):
        return catalog
    raw_items = catalog.get("items") or []
    filtered_items = [
        it
        for it in raw_items
        if is_cefr_allowed_for_user(
            user,
            it.get("level") if isinstance(it, dict) else getattr(it, "level", None),
            it.get("levels") if isinstance(it, dict) else getattr(it, "levels", None),
        )
    ]
    res = {**catalog, "items": filtered_items}
    if "worksheets" in res:
        res["worksheets"] = filtered_items
    return res


def _is_safe_activity_image_url(url: str) -> bool:
    """
    Valida rigorosamente a URL de imagem para evitar SSRF:
    1. Esquema estritamente http ou https.
    2. Hostname restrito a domínios de worksheets educacionais autorizados.
    3. Bloqueia resolução para IPs privados, loopback, link-local e metadados de nuvem.
    """
    if not url:
        return False
    try:
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https"):
            return False
        hostname = (parsed.hostname or "").lower()
        if not hostname:
            return False

        is_allowed = any(
            hostname == domain or hostname.endswith("." + domain)
            for domain in _ALLOWED_ACTIVITY_DOMAINS
        )
        if not is_allowed:
            return False

        addr_info = socket.getaddrinfo(hostname, None)
        for item in addr_info:
            ip = ipaddress.ip_address(item[4][0])
            if (
                ip.is_private
                or ip.is_loopback
                or ip.is_link_local
                or ip.is_reserved
                or ip.is_multicast
            ):
                return False
        return True
    except Exception:
        return False


class PodcastsListView(APIView):
    authentication_classes = [OptionalJWTAuthentication]
    permission_classes = [AllowAny]

    @extend_schema(tags=["Activities & Learning"])
    def get(self, request):
        user = optional_user(request)
        level = (request.query_params.get("level") or "").strip() or "all"
        category = request.query_params.get("category") or None
        podcasts = PodcastService.get_podcasts(level, category)
        filtered = [
            dump_output(p)
            for p in podcasts
            if is_cefr_allowed_for_user(user, p.get("level"))
        ]
        resp = Response(filtered)
        resp["Cache-Control"] = "private, no-store"
        return resp


class PodcastsWarmupView(APIView):
    authentication_classes = [OptionalJWTAuthentication]
    permission_classes = [AllowAny]

    @extend_schema(tags=["Activities & Learning"])
    def get(self, request):
        return Response({"ok": True, "message": "Podcasts feed ready"})


class PodcastsProgressView(APIView):
    authentication_classes = [OptionalJWTAuthentication]
    permission_classes = [AllowAny]

    @extend_schema(tags=["Activities & Learning"])
    def get(self, request):
        return Response({"completed": [], "in_progress": []})


class PodcastDetailView(APIView):
    authentication_classes = [OptionalJWTAuthentication]
    permission_classes = [AllowAny]

    @extend_schema(tags=["Activities & Learning"])
    def get(self, request, podcast_id: str):
        user = optional_user(request)
        pod = PodcastService.get_podcast(podcast_id)
        if not is_cefr_allowed_for_user(user, pod.get("level")):
            raise HttpError(
                403, "Esta atividade pertence a um nível acima do seu nível atual."
            )
        return Response(dump_output(pod))


class PodcastCompleteView(APIView):
    authentication_classes = [OptionalJWTAuthentication]
    permission_classes = [AllowAny]

    @extend_schema(tags=["Activities & Learning"], request=None)
    def post(self, request, podcast_id: str):
        user = optional_user(request)
        title = "Listening Podcast"
        try:
            pod = PodcastService.get_podcast(podcast_id)
            if pod and not is_cefr_allowed_for_user(user, pod.get("level")):
                raise HttpError(
                    403, "Esta atividade pertence a um nível acima do seu nível atual."
                )
            if pod and pod.get("title"):
                title = pod["title"]
        except HttpError:
            raise
        except Exception:
            pass
        res = SubmissionService.submit_activity(
            user,
            {
                "activity_id": podcast_id,
                "activity_type": "listening",
                "score": 100,
                "status": "completed",
                "metadata": {
                    "id": podcast_id,
                    "activity_id": podcast_id,
                    "title": title,
                    "category": "listening",
                    "status": "completed",
                    "url": f"/listenings/{podcast_id}",
                },
            },
        )
        return Response(dump_output(res))


class GamesListView(APIView):
    authentication_classes = [OptionalJWTAuthentication]
    permission_classes = [AllowAny]

    @extend_schema(tags=["Activities & Learning"])
    def get(self, request):
        user = optional_user(request)
        cached = sync_cache_get("public_games_list_v1")
        if cached is not None:
            return Response(
                [
                    g
                    for g in cached
                    if is_cefr_allowed_for_user(user, target_levels=g.get("levels"))
                ]
            )

        qs = Game.objects.filter(is_published=True).only(
            "id", "title", "description", "wordwall_url", "levels"
        )
        res = [
            {
                "id": str(g.id),
                "title": g.title,
                "description": g.description or "",
                "wordwall_url": g.wordwall_url,
                "levels": (
                    [
                        lv
                        for lv in (g.levels or [])
                        if lv and str(lv).strip().lower() != "all"
                    ]
                    or ["all"]
                ),
            }
            for g in qs
        ]
        sync_cache_set("public_games_list_v1", res, ttl=300)
        return Response(
            [
                g
                for g in res
                if is_cefr_allowed_for_user(user, target_levels=g.get("levels"))
            ]
        )


class NewsListView(APIView):
    authentication_classes = [OptionalJWTAuthentication]
    permission_classes = [AllowAny]

    @extend_schema(tags=["Activities & Learning"])
    def get(self, request):
        user = optional_user(request)
        cached = sync_cache_get("public_news_list_v1")
        if cached is not None:
            return Response(
                [
                    n
                    for n in cached
                    if is_cefr_allowed_for_user(user, target_levels=n.get("levels"))
                ]
            )

        qs = NewsItem.objects.filter(is_published=True).only(
            "id", "title", "url", "description", "levels", "thumbnail_url"
        )
        res = [
            {
                "id": str(n.id),
                "title": n.title,
                "url": n.url,
                "description": n.description or "",
                "levels": (
                    [
                        lv
                        for lv in (n.levels or [])
                        if lv and str(lv).strip().lower() != "all"
                    ]
                    or ["all"]
                ),
                "thumbnail_url": n.thumbnail_url,
            }
            for n in qs
        ]
        sync_cache_set("public_news_list_v1", res, ttl=300)
        return Response(
            [
                n
                for n in res
                if is_cefr_allowed_for_user(user, target_levels=n.get("levels"))
            ]
        )


class ReadingMaterialsView(APIView):
    authentication_classes = [OptionalJWTAuthentication]
    permission_classes = [AllowAny]

    @extend_schema(tags=["Activities & Learning"])
    def get(self, request):
        user = optional_user(request)
        level = request.query_params.get("level") or "A1"
        data = _filter_catalog_by_user(
            user, ExternalContentService.get_test_english_content(level, "reading")
        )
        resp = Response(data)
        resp["Cache-Control"] = "private, no-store"
        return resp


class ListeningMaterialsView(APIView):
    authentication_classes = [OptionalJWTAuthentication]
    permission_classes = [AllowAny]

    @extend_schema(tags=["Activities & Learning"])
    def get(self, request):
        user = optional_user(request)
        level = request.query_params.get("level") or "A1"
        data = _filter_catalog_by_user(
            user, ExternalContentService.get_test_english_content(level, "listening")
        )
        resp = Response(data)
        resp["Cache-Control"] = "private, no-store"
        return resp


class TestEnglishContentView(APIView):
    authentication_classes = [OptionalJWTAuthentication]
    permission_classes = [AllowAny]

    @extend_schema(tags=["Activities & Learning"])
    def get(self, request):
        user = optional_user(request)
        level = request.query_params.get("level") or "A1"
        category = request.query_params.get("category") or "grammar"
        data = _filter_catalog_by_user(
            user, ExternalContentService.get_test_english_content(level, category)
        )
        resp = Response(data)
        resp["Cache-Control"] = "private, no-store"
        return resp


class LiveWorksheetsContentView(APIView):
    authentication_classes = [OptionalJWTAuthentication]
    permission_classes = [AllowAny]

    @extend_schema(tags=["Activities & Learning"])
    def get(self, request):
        user = optional_user(request)
        level = request.query_params.get("level") or "A1"
        category = request.query_params.get("category") or "general"
        data = _filter_catalog_by_user(
            user, ExternalContentService.get_liveworksheets_content(level, category)
        )
        resp = Response(data)
        resp["Cache-Control"] = "private, no-store"
        return resp


class MusicsListView(APIView):
    authentication_classes = [OptionalJWTAuthentication]
    permission_classes = [AllowAny]

    @extend_schema(tags=["Activities & Learning"])
    def get(self, request):
        user = optional_user(request)
        items = ExternalContentService.get_musics_content()
        filtered = [
            m
            for m in items
            if is_cefr_allowed_for_user(
                user,
                m.get("level") if isinstance(m, dict) else None,
                m.get("levels") if isinstance(m, dict) else None,
            )
        ]
        resp = Response(filtered)
        resp["Cache-Control"] = "private, no-store"
        return resp


class ActivityImageProxyView(APIView):
    authentication_classes = [OptionalJWTAuthentication]
    permission_classes = [AllowAny]

    @extend_schema(tags=["Activities & Learning"])
    def get(self, request):
        url = (request.query_params.get("url") or "").strip()
        if not url or not _is_safe_activity_image_url(url):
            return HttpResponse("URL inválida ou não permitida.", status=400)

        if url in _ACTIVITY_IMAGE_CACHE:
            body, content_type = _ACTIVITY_IMAGE_CACHE[url]
            return HttpResponse(
                body,
                content_type=content_type,
                headers={"Cache-Control": "public, max-age=86400"},
            )

        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
            ),
            "Accept": "image/avif,image/webp,image/apng,image/svg+xml,image/*,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
            "Sec-Fetch-Dest": "image",
            "Sec-Fetch-Mode": "no-cors",
            "Sec-Fetch-Site": "cross-site",
            "Referer": (
                "https://www.liveworksheets.com/"
                if "liveworksheets" in url
                else "https://test-english.com/"
            ),
        }
        try:
            with httpx.Client(
                headers=headers, follow_redirects=False, timeout=10.0
            ) as client:
                resp = client.get(url)
                if resp.status_code == 200:
                    raw_ct = (
                        (resp.headers.get("content-type") or "")
                        .split(";")[0]
                        .strip()
                        .lower()
                    )
                    allowed_raster_cts = {
                        "image/png",
                        "image/jpeg",
                        "image/jpg",
                        "image/webp",
                        "image/gif",
                        "image/avif",
                    }
                    if (
                        raw_ct in allowed_raster_cts
                        and len(resp.content) <= 5 * 1024 * 1024
                    ):
                        ct = "image/jpeg" if raw_ct == "image/jpg" else raw_ct
                        _ACTIVITY_IMAGE_CACHE[url] = (resp.content, ct)
                        return HttpResponse(
                            resp.content,
                            content_type=ct,
                            headers={
                                "Cache-Control": "public, max-age=86400",
                                "X-Content-Type-Options": "nosniff",
                            },
                        )
        except Exception as e:
            logger.warning(f"[ImageProxy] Erro ao buscar imagem {url}: {e}")

        fallback_svg = (
            '<svg xmlns="http://www.w3.org/2000/svg" width="400" height="300" viewBox="0 0 400 300">'
            '<rect width="400" height="300" fill="#1e293b"/>'
            '<text x="50%" y="50%" dominant-baseline="middle" text-anchor="middle" '
            'fill="#94a3b8" font-family="sans-serif" font-size="16">Activity Worksheet</text></svg>'
        )
        return HttpResponse(
            fallback_svg,
            content_type="image/svg+xml",
            headers={"Cache-Control": "public, max-age=86400"},
        )
