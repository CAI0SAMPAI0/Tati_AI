import json
import logging
import os
import threading
import uuid

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import connection
from django.http import HttpResponse
from drf_spectacular.utils import extend_schema
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.authentication.authentication import (
    JWTAuthentication,
    OptionalJWTAuthentication,
)
from apps.authentication.permissions import IsTeacherOrStaff
from shared.app_config import is_staff_user
from shared.cache import sync_cache_get, sync_cache_set
from shared.exceptions import DomainHttpError as HttpError

from ..models import PremiumContent
from ..serializers import AdminPremiumInSerializer, CheckoutInputSerializer
from ..services import HubService
from ._utils import dump_output, optional_user

logger = logging.getLogger(__name__)
User = get_user_model()

MAX_PREMIUM_UPLOAD_BYTES = 100 * 1024 * 1024  # 100 MB


def _hub_page_unavailable(retry_after: int = 5) -> HttpResponse:
    return HttpResponse(
        status=503,
        headers={
            "Retry-After": str(retry_after),
            "Cache-Control": "no-store, no-cache, must-revalidate",
        },
    )


def _enqueue_hub_material_sync(content_id: str, force: bool = True) -> str:
    from ..tasks import sync_single_material_task

    try:
        with connection.cursor() as cursor:
            cursor.execute(
                "UPDATE premium_content SET processing_status = 'processing' WHERE id = %s",
                [str(content_id)],
            )
    except Exception:
        pass

    try:
        sync_single_material_task.delay(str(content_id), force=force)
        return "celery"
    except Exception as exc:
        logger.warning(
            f"[Admin] Broker Celery indisponível ao enfileirar sync de {content_id} ({exc}); usando thread local."
        )
        threading.Thread(
            target=sync_single_material_task,
            args=(str(content_id), force),
            daemon=True,
            name=f"hub-sync-{str(content_id)[:8]}",
        ).start()
        return "thread"


class HubMaterialsListView(APIView):
    authentication_classes = [OptionalJWTAuthentication]
    permission_classes = [AllowAny]

    @extend_schema(tags=["Activities & Learning"])
    def get(self, request):
        user = optional_user(request)
        category = request.query_params.get("category") or None
        return Response(dump_output(HubService.list_materials(user, category)))


class HubContentAccessView(APIView):
    authentication_classes = [OptionalJWTAuthentication]
    permission_classes = [AllowAny]

    @extend_schema(tags=["Activities & Learning"])
    def get(self, request, content_id: str):
        user = optional_user(request)
        return Response(dump_output(HubService.get_content_access(user, content_id)))


class HubPageView(APIView):
    authentication_classes = [OptionalJWTAuthentication]
    permission_classes = [AllowAny]

    @extend_schema(tags=["Activities & Learning"])
    def get(self, request, content_id: str, page_index: int):
        page_index = int(page_index)
        token = request.query_params.get("token") or None
        email = "Aluno Tati AI"
        user = None

        if token:
            from apps.authentication.security import decode_token

            payload = decode_token(token)
            if not payload:
                return HttpResponse(
                    json.dumps(
                        {"detail": "Token de visualização inválido ou expirado."}
                    ),
                    status=401,
                    content_type="application/json",
                )

            token_cid = str(payload.get("cid") or "")
            token_scope = str(payload.get("scope") or "")
            expected_scope = f"hub_read:{content_id}"

            if (token_cid and token_cid != str(content_id)) or (
                token_scope and token_scope != expected_scope
            ):
                return HttpResponse(
                    json.dumps(
                        {
                            "detail": "Acesso negado: este token não é válido para este material."
                        },
                        ensure_ascii=False,
                    ),
                    status=403,
                    content_type="application/json; charset=utf-8",
                )

            if not token_cid and not token_scope:
                return HttpResponse(
                    json.dumps(
                        {
                            "detail": "Acesso negado: token sem autorização para este material."
                        },
                        ensure_ascii=False,
                    ),
                    status=403,
                    content_type="application/json; charset=utf-8",
                )

            username = payload.get("sub")
            if username:
                user = User.objects.filter(username=username).first()
            if payload.get("email"):
                email = payload.get("email")

        if not user:
            user = optional_user(request)

        is_cover = page_index == 0
        if not is_cover:
            try:
                HubService.get_content_access(user, content_id)
            except HttpError as auth_err:
                return HttpResponse(
                    json.dumps(
                        {"detail": getattr(auth_err, "message", "Acesso bloqueado.")}
                    ),
                    status=getattr(auth_err, "status_code", 403),
                    content_type="application/json",
                )

        if user:
            email = getattr(user, "email", "") or getattr(user, "username", "Tati AI")
        elif is_cover:
            email = "Taty's Materials · Preview"

        try:
            from ..services.secure_documents import (
                _RAW_IMAGE_CACHE,
                apply_watermark_cached,
            )

            raw_pages = []
            content_source = None
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT secure_pages, title, preview_path, content_source FROM premium_content WHERE id = %s",
                    [content_id],
                )
                row = cursor.fetchone()
                if row:
                    if row[0]:
                        raw_pages = row[0]
                        if isinstance(raw_pages, str):
                            try:
                                raw_pages = json.loads(raw_pages)
                            except Exception:
                                raw_pages = []
                    if len(row) > 3 and row[3]:
                        content_source = str(row[3])

            if (
                raw_pages
                and isinstance(raw_pages[-1], str)
                and raw_pages[-1].startswith('{"')
            ):
                raw_pages = raw_pages[:-1]

            storage_path = (
                raw_pages[page_index]
                if 0 <= page_index < len(raw_pages)
                else f"{content_id}/page_{page_index + 1}.webp"
            )

            file_data = _RAW_IMAGE_CACHE.get(storage_path)
            media_root = getattr(settings, "MEDIA_ROOT", "/app/media")
            local_dir = os.path.join(media_root, "hub_pages", str(content_id))
            local_file = os.path.join(local_dir, f"page_{page_index + 1}.webp")

            if not file_data and str(storage_path).startswith("http"):
                try:
                    import httpx

                    with httpx.Client(timeout=15.0) as client:
                        resp = client.get(storage_path)
                        if resp.status_code == 200:
                            file_data = resp.content
                            _RAW_IMAGE_CACHE[storage_path] = file_data
                            try:
                                os.makedirs(local_dir, exist_ok=True)
                                with open(local_file, "wb") as f:
                                    f.write(file_data)
                            except Exception:
                                pass
                except Exception as net_err:
                    logger.warning(
                        f"[Hub] Erro ao baixar página remota {storage_path}: {net_err}"
                    )

            if not file_data and os.path.exists(local_file):
                try:
                    with open(local_file, "rb") as f:
                        file_data = f.read()
                        _RAW_IMAGE_CACHE[storage_path] = file_data
                except Exception:
                    pass

            if not file_data and content_source:
                try:
                    from ..tasks import sync_material_pages

                    m = PremiumContent.objects.filter(id=content_id).first()
                    if m and sync_material_pages(m, wait_timeout=100.0):
                        file_data = _RAW_IMAGE_CACHE.get(
                            f"{content_id}/page_{page_index + 1}.webp"
                        ) or _RAW_IMAGE_CACHE.get(storage_path)
                        if not file_data and os.path.exists(local_file):
                            with open(local_file, "rb") as f:
                                file_data = f.read()
                            _RAW_IMAGE_CACHE[storage_path] = file_data
                except Exception as sync_err:
                    logger.warning(
                        f"[Hub] Erro no auto-sync sob demanda para {content_id}: {sync_err}"
                    )

            if not file_data:
                return _hub_page_unavailable()

            cache_header = (
                "public, max-age=86400" if is_cover else "private, max-age=3600"
            )
            try:
                watermarked = apply_watermark_cached(
                    file_data,
                    email,
                    content_id=content_id,
                    page_index=page_index,
                )
                return HttpResponse(
                    watermarked,
                    content_type="image/webp",
                    headers={"Cache-Control": cache_header},
                )
            except Exception as e:
                logger.warning(f"[Hub] Erro ao aplicar watermark: {e}")
                return HttpResponse(
                    file_data,
                    content_type="image/webp",
                    headers={"Cache-Control": cache_header},
                )
        except Exception as fatal_err:
            logger.error(
                f"[Hub] Erro inesperado em get_hub_page para {content_id} pág {page_index}: {fatal_err}"
            )
            return _hub_page_unavailable()


class PublicCatalogView(APIView):
    authentication_classes = [OptionalJWTAuthentication]
    permission_classes = [AllowAny]

    @extend_schema(tags=["Public Catalog"])
    def get(self, request):
        user = optional_user(request)
        category = request.query_params.get("category") or None
        resp = Response(dump_output(HubService.list_materials(user, category)))
        if user:
            resp["Cache-Control"] = "private, max-age=30, stale-while-revalidate=60"
        else:
            resp["Cache-Control"] = "public, max-age=60, stale-while-revalidate=300"
        return resp


class CatalogCheckoutView(APIView):
    authentication_classes = [OptionalJWTAuthentication]
    permission_classes = [AllowAny]

    @extend_schema(tags=["Public Catalog"], request=CheckoutInputSerializer)
    def post(self, request):
        ser = CheckoutInputSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        user = optional_user(request)
        return Response(
            dump_output(HubService.process_checkout(user, ser.validated_data))
        )


class CatalogCheckoutCancelView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(tags=["Public Catalog"], request=None)
    def post(self, request, payment_id: str):
        return Response(HubService.cancel_checkout(request.user, payment_id))


class CatalogCheckoutStatusView(APIView):
    """
    Consulta status atualizado do pagamento no Mercado Pago.
    Endurecido contra IDOR:
    - Requer que exista um pedido correspondente em `orders` (impede probing de IDs arbitrários do MP).
    - Quando o caller está autenticado e não é staff, exige que o pedido pertença ao próprio usuário (403).
    - Mantém compatibilidade com o fluxo guest `requires_login=true` do Hub Site (retorna apenas status/is_approved/paymentId sem PII).
    """

    authentication_classes = [OptionalJWTAuthentication]
    permission_classes = [AllowAny]

    @extend_schema(tags=["Public Catalog"])
    def get(self, request, payment_id: str):
        clean_pid = str(payment_id or "").strip()
        if not clean_pid:
            raise HttpError(400, "Identificador de pagamento inválido.")

        from apps.payments.models import Order

        order = (
            Order.objects.filter(asaas_id=clean_pid).only("username", "status").first()
        )
        if not order:
            raise HttpError(404, "Pedido não encontrado.")

        user = optional_user(request)
        if user and not is_staff_user(user) and order.username != user.username:
            raise HttpError(403, "Acesso não autorizado para consultar este pedido.")

        return Response(HubService.get_checkout_status(clean_pid))


class CatalogOrdersView(APIView):
    authentication_classes = [OptionalJWTAuthentication]
    permission_classes = [AllowAny]

    @extend_schema(tags=["Public Catalog"])
    def get(self, request):
        return Response(HubService.get_user_orders(optional_user(request)))


class AdminPremiumListCreateView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Admin Premium Materials"])
    def get(self, request):
        cached = sync_cache_get("admin_premium_list_v1")
        if cached is not None:
            return Response(cached)

        materials = PremiumContent.objects.all().order_by("-created_at")
        res = [
            {
                "id": str(m.id),
                "title": m.title,
                "description": m.description or "",
                "price": float(m.price or 0.0),
                "price_students": float(m.price_students or m.price or 0.0),
                "price_buyers": float(m.price_buyers or m.price or 0.0),
                "type": m.type or "pdf",
                "category": m.category or "other",
                "content_source": m.content_source or m.preview_path or "",
                "thumbnail_url": m.thumbnail_url or "",
                "emoji": m.emoji or "✨",
                "is_active": m.is_active,
                "processing_status": getattr(m, "processing_status", "ready")
                or "ready",
                "created_at": m.created_at.isoformat() if m.created_at else "",
            }
            for m in materials
        ]
        sync_cache_set("admin_premium_list_v1", res, ttl=300)
        return Response(res)

    @extend_schema(tags=["Admin Premium Materials"], request=AdminPremiumInSerializer)
    def post(self, request):
        ser = AdminPremiumInSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        payload = ser.validated_data

        title = (payload.get("title") or "").strip()
        if not title:
            raise HttpError(400, "Title is required")

        content_source = payload.get("content_source") or ""
        has_source = bool(content_source.startswith("http"))
        m = PremiumContent.objects.create(
            id=str(uuid.uuid4()),
            title=title,
            description=payload.get("description") or "",
            price=payload.get("price") or 0.0,
            price_students=payload.get("price_students") or 0.0,
            price_buyers=payload.get("price_buyers") or 0.0,
            type=payload.get("type") or "pdf",
            category=payload.get("category") or "other",
            content_source=content_source,
            thumbnail_url=payload.get("thumbnail_url"),
            emoji=payload.get("emoji") or "✨",
            is_active=(
                payload.get("is_active")
                if payload.get("is_active") is not None
                else True
            ),
            processing_status="processing" if has_source else "ready",
        )
        if has_source:
            _enqueue_hub_material_sync(str(m.id), force=True)

        from apps.dashboard.services import _notify_dashboard_section

        _notify_dashboard_section("premium", "created", {"id": str(m.id)})
        return Response(
            {
                "success": True,
                "id": str(m.id),
                "title": m.title,
                "processing_status": m.processing_status,
            }
        )


class AdminPremiumUploadView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]
    parser_classes = [MultiPartParser, FormParser]

    @extend_schema(tags=["Admin Premium Materials"], request=None)
    def post(self, request):
        uploaded = request.FILES.get("file")
        if not uploaded:
            raise HttpError(400, "Arquivo não fornecido.")
        content = uploaded.read(MAX_PREMIUM_UPLOAD_BYTES + 1)
        if not content:
            raise HttpError(400, "Arquivo vazio.")
        if len(content) > MAX_PREMIUM_UPLOAD_BYTES:
            raise HttpError(413, "O arquivo excede o limite máximo de 100 MB.")

        from ..services.assets import CloudinaryService

        safe_name = os.path.basename(
            (uploaded.name or "material.pdf").replace("\\", "/")
        )
        url = CloudinaryService.upload_file(content, safe_name)
        return Response({"file_path": url, "url": url})


class AdminPremiumSyncAllView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Admin Premium Materials"], request=None)
    def post(self, request):
        from ..tasks import sync_hub_materials_task

        try:
            async_res = sync_hub_materials_task.delay()
            return Response(
                {
                    "success": True,
                    "queued": True,
                    "backend": "celery",
                    "task_id": str(getattr(async_res, "id", "") or ""),
                }
            )
        except Exception as exc:
            logger.warning(
                f"[Admin] Broker Celery indisponível ao enfileirar sync global do Hub ({exc}); executando inline."
            )
            result = sync_hub_materials_task()
            return Response(
                {
                    "success": True,
                    "queued": False,
                    "backend": "inline",
                    "result": result,
                }
            )


class AdminPremiumSyncSingleView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Admin Premium Materials"], request=None)
    def post(self, request, content_id: str):
        m = PremiumContent.objects.filter(id=content_id).first()
        if not m:
            raise HttpError(404, "Material não encontrado.")
        mode = _enqueue_hub_material_sync(str(m.id), force=True)
        return Response(
            {
                "success": True,
                "id": str(m.id),
                "title": m.title,
                "processing_status": "processing",
                "dispatch_mode": mode,
            }
        )


class AdminPremiumDetailView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Admin Premium Materials"], request=AdminPremiumInSerializer)
    def put(self, request, content_id: str):
        ser = AdminPremiumInSerializer(data=request.data)
        ser.is_valid(raise_exception=True)

        m = PremiumContent.objects.filter(id=content_id).first()
        if not m:
            raise HttpError(404, "Material não encontrado.")
        previous_source = m.content_source or ""
        for k, v in ser.validated_data.items():
            if v is not None and hasattr(m, k):
                setattr(m, k, v)
        m.save()

        if (
            m.content_source
            and m.content_source.startswith("http")
            and m.content_source != previous_source
        ):
            _enqueue_hub_material_sync(str(m.id), force=True)

        from apps.dashboard.services import _notify_dashboard_section

        _notify_dashboard_section("premium", "updated", {"id": str(m.id)})
        return Response(
            {
                "success": True,
                "id": str(m.id),
                "title": m.title,
                "processing_status": getattr(m, "processing_status", "ready"),
            }
        )

    @extend_schema(tags=["Admin Premium Materials"])
    def delete(self, request, content_id: str):
        m = PremiumContent.objects.filter(id=content_id).first()
        if not m:
            raise HttpError(404, "Material não encontrado.")
        m.delete()
        from apps.dashboard.services import _notify_dashboard_section

        _notify_dashboard_section("premium", "deleted", {"id": content_id})
        return Response({"success": True, "deleted": content_id})
