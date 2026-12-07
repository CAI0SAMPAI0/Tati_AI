import json
import logging
import os
from typing import List, Optional
from django.conf import settings
from django.contrib.auth import get_user_model
from django.http import HttpRequest, HttpResponse
from ninja import File, UploadedFile
from ninja.errors import HttpError

from apps.authentication.security import auth_optional, auth_required, require_teacher
from ..schemas import AdminPremiumIn, CheckoutInput, HubMaterialOut
from ..services import HubService
from .routers import activities_router, admin_premium_router, catalog_router

logger = logging.getLogger(__name__)
User = get_user_model()


@activities_router.get("/hub", response=List[HubMaterialOut], auth=auth_optional)
@activities_router.get("/hub/public", response=List[HubMaterialOut], auth=auth_optional)
@activities_router.get("/premium", response=List[HubMaterialOut], auth=auth_optional)
def get_hub_materials(request: HttpRequest, category: Optional[str] = None):
    """
    Lista os materiais digitais interativos e livros da Teacher Tati.
    """
    user = request.auth if isinstance(request.auth, User) else None
    return HubService.list_materials(user, category)


@activities_router.get("/hub/{content_id}/access", auth=auth_optional)
@activities_router.get("/premium/{content_id}/access", auth=auth_optional)
def get_hub_content_access(request: HttpRequest, content_id: str):
    """
    Retorna o link de acesso seguro ou direto para o material do Hub.
    """
    user = request.auth if isinstance(request.auth, User) else None
    return HubService.get_content_access(user, content_id)


def _hub_page_unavailable(retry_after: int = 5) -> HttpResponse:
    """
    Página ainda não disponível (conversão em andamento ou falha temporária).
    Nunca devolve placeholder/imagem falsa: o visualizador mostra "carregando" e re-tenta.
    `no-store` impede que o navegador/CDN guarde a resposta de indisponibilidade.
    """
    return HttpResponse(
        status=503,
        headers={
            "Retry-After": str(retry_after),
            "Cache-Control": "no-store, no-cache, must-revalidate",
        },
    )


@activities_router.get("/hub/{content_id}/pages/{page_index}", auth=auth_optional)
def get_hub_page(
    request: HttpRequest, content_id: str, page_index: int, token: Optional[str] = None
):
    """
    Retorna a página de um documento seguro do Hub com marca d'água do email.
    Se a página real ainda não existir, regenera sob demanda; enquanto não houver imagem real
    responde 503 (re-tentável), nunca uma página placeholder.
    """
    email = "Aluno Tati AI"
    title = "Material Didático"
    user = None
    if token:
        from apps.authentication.security import decode_token

        payload = decode_token(token)
        if not payload:
            return HttpResponse(
                json.dumps({"detail": "Token de visualização inválido ou expirado."}),
                status=401,
                content_type="application/json",
            )

        # Validação estrita de isolamento: o token DEVE pertencer exatamente a este content_id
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
    if (
        not user
        and getattr(request, "auth", None)
        and isinstance(request.auth, User)
    ):
        user = request.auth
    if (
        not user
        and getattr(request, "user", None)
        and getattr(request.user, "is_authenticated", False)
    ):
        user = request.user

    is_cover = (page_index == 0)
    if not is_cover:
        # Validação obrigatória de autorização para páginas internas (1, 2, ...)
        try:
            HubService.get_content_access(user, content_id)
        except HttpError as auth_err:
            return HttpResponse(
                json.dumps({"detail": getattr(auth_err, "message", "Acesso bloqueado.")}),
                status=getattr(auth_err, "status_code", 403),
                content_type="application/json",
            )

    if user:
        email = getattr(user, "email", "") or getattr(user, "username", "Tati AI")
    elif is_cover:
        email = "Taty's Materials · Preview"

    try:

        from apps.activities.services.secure_documents import (
            get_client,
            apply_watermark_cached,
            _RAW_IMAGE_CACHE,
            safe_download_supabase_storage,
        )

        raw_pages = []
        preview_path = None
        content_source = None
        from django.db import connection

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
                if row[1]:
                    title = str(row[1])
                if row[2]:
                    preview_path = str(row[2])
                if len(row) > 3 and row[3]:
                    content_source = str(row[3])

        if (
            raw_pages
            and isinstance(raw_pages[-1], str)
            and raw_pages[-1].startswith('{"')
        ):
            raw_pages = raw_pages[:-1]

        file_data = None
        storage_path = (
            raw_pages[page_index]
            if 0 <= page_index < len(raw_pages)
            else f"{content_id}/page_{page_index + 1}.webp"
        )

        # 1. Verifica no cache em memória
        file_data = _RAW_IMAGE_CACHE.get(storage_path)

        media_root = getattr(settings, "MEDIA_ROOT", "/app/media")
        local_dir = os.path.join(media_root, "hub_pages", content_id)
        local_file = os.path.join(local_dir, f"page_{page_index + 1}.webp")

        # 2. Se for URL remota (Cloudinary/Supabase/CDN), baixa diretamente e armazena em cache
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
                logger.warning(f"[Hub] Erro ao baixar página remota {storage_path}: {net_err}")

        # 3. Verifica no disco local persistente (MEDIA_ROOT/hub_pages/{content_id}/page_{page_index+1}.webp)
        if not file_data and os.path.exists(local_file):
            try:
                with open(local_file, "rb") as f:
                    file_data = f.read()
                    _RAW_IMAGE_CACHE[storage_path] = file_data
            except Exception:
                pass

        # 4. Se não houver arquivo no disco do volume e existir content_source, sincroniza sob demanda.
        if not file_data and content_source:
            try:
                from ..tasks import sync_material_pages
                from ..models import PremiumContent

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

        # 5. Sem imagem real: nunca devolve placeholder. Responde 503 (sem cache) para o
        # visualizador exibir "carregando" e re-tentar até a página real ficar pronta.
        if not file_data:
            return _hub_page_unavailable()

        cache_header = "public, max-age=86400" if is_cover else "private, max-age=3600"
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


@catalog_router.get("", response=List[HubMaterialOut], auth=auth_optional)
def public_catalog(request: HttpRequest, response: HttpResponse, category: Optional[str] = None):
    """
    Catálogo público de materiais e livros para visitantes e alunos.
    """
    user = request.auth if isinstance(request.auth, User) else None
    if user:
        response["Cache-Control"] = "private, max-age=30, stale-while-revalidate=60"
    else:
        response["Cache-Control"] = "public, max-age=60, stale-while-revalidate=300"
    return HubService.list_materials(user, category)


@catalog_router.post("/checkout", auth=auth_optional)
def catalog_checkout(request: HttpRequest, payload: CheckoutInput):
    """
    Inicia o checkout de compra de material do Hub via Mercado Pago (PIX / Cartão).
    """
    user = request.auth if isinstance(request.auth, User) else None
    return HubService.process_checkout(user, payload.dict())


@catalog_router.post("/checkout/{payment_id}/cancel", auth=auth_required)
def catalog_checkout_cancel(request: HttpRequest, payment_id: str):
    """
    Cancela pedido/cobrança pendente do checkout pertencente ao usuário autenticado.
    """
    return HubService.cancel_checkout(request.auth, payment_id)


@catalog_router.get("/checkout/{payment_id}/status", auth=auth_optional)
@catalog_router.get("/checkout/{payment_id}", auth=auth_optional)
def catalog_checkout_status(request: HttpRequest, payment_id: str):
    """
    Consulta status atualizado do pagamento no Mercado Pago.
    """
    return HubService.get_checkout_status(payment_id)


@catalog_router.get("/orders", auth=auth_optional)
def get_catalog_orders(request: HttpRequest):
    """
    Retorna o histórico de pedidos do usuário autenticado no catálogo do Hub.
    """
    return HubService.get_user_orders(getattr(request, "auth", None))


@admin_premium_router.get("", auth=auth_required)
def list_admin_premium(request: HttpRequest):
    """
    Lista todos os materiais do Hub e da Loja Premium para o painel da professora.
    """
    require_teacher(request.auth)
    from ..models import PremiumContent
    from shared.cache import sync_cache_get, sync_cache_set

    cached = sync_cache_get("admin_premium_list_v1")
    if cached is not None:
        return cached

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
            "processing_status": getattr(m, "processing_status", "ready") or "ready",
            "created_at": m.created_at.isoformat() if m.created_at else "",
        }
        for m in materials
    ]
    sync_cache_set("admin_premium_list_v1", res, ttl=300)
    return res


@admin_premium_router.post("/upload", auth=auth_required)
def upload_premium_file(request: HttpRequest, file: UploadedFile = File(...)):
    """
    Upload de material digital (PDF/DOC/Vídeo) para o Cloudinary.
    """
    require_teacher(request.auth)
    from ..services.assets import CloudinaryService

    content = file.read()
    url = CloudinaryService.upload_file(content, file.name)
    return {"file_path": url, "url": url}


@admin_premium_router.post("/sync", auth=auth_required)
def sync_all_premium_materials(request: HttpRequest):
    """
    Enfileira a sincronização assíncrona do cache local de todos os materiais do Hub via Celery.
    """
    require_teacher(request.auth)
    from ..tasks import sync_hub_materials_task

    try:
        async_res = sync_hub_materials_task.delay()
        return {
            "success": True,
            "queued": True,
            "backend": "celery",
            "task_id": str(getattr(async_res, "id", "") or ""),
        }
    except Exception as exc:
        logger.warning(
            f"[Admin] Broker Celery indisponível ao enfileirar sync global do Hub ({exc}); executando inline."
        )
        result = sync_hub_materials_task()
        return {"success": True, "queued": False, "backend": "inline", "result": result}


def _enqueue_hub_material_sync(content_id: str, force: bool = True) -> str:
    """
    Marca o material como 'processing' e dispara sincronização assíncrona via Celery
    (com fallback em thread daemon caso o broker Celery não esteja ativo em ambiente local).
    """
    from django.db import connection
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
        import threading

        threading.Thread(
            target=sync_single_material_task,
            args=(str(content_id), force),
            daemon=True,
            name=f"hub-sync-{str(content_id)[:8]}",
        ).start()
        return "thread"


@admin_premium_router.post("/{content_id}/sync", auth=auth_required)
def sync_single_premium_material(request: HttpRequest, content_id: str):
    """
    Força a sincronização e extração de links de um material específico em background (Celery/Colab).
    """
    require_teacher(request.auth)
    from ..models import PremiumContent

    m = PremiumContent.objects.filter(id=content_id).first()
    if not m:
        raise HttpError(404, "Material não encontrado.")
    mode = _enqueue_hub_material_sync(str(m.id), force=True)
    return {
        "success": True,
        "id": str(m.id),
        "title": m.title,
        "processing_status": "processing",
        "dispatch_mode": mode,
    }


@admin_premium_router.post("", auth=auth_required)
def create_admin_premium(request: HttpRequest, payload: AdminPremiumIn):
    require_teacher(request.auth)
    from ..models import PremiumContent
    import uuid

    title = (payload.title or "").strip()
    if not title:
        raise HttpError(400, "Title is required")
    has_source = bool((payload.content_source or "").startswith("http"))
    m = PremiumContent.objects.create(
        id=str(uuid.uuid4()),
        title=title,
        description=payload.description or "",
        price=payload.price or 0.0,
        price_students=payload.price_students or 0.0,
        price_buyers=payload.price_buyers or 0.0,
        type=payload.type or "pdf",
        category=payload.category or "other",
        content_source=payload.content_source or "",
        thumbnail_url=payload.thumbnail_url,
        emoji=payload.emoji or "✨",
        is_active=payload.is_active if payload.is_active is not None else True,
        processing_status="processing" if has_source else "ready",
    )
    if has_source:
        _enqueue_hub_material_sync(str(m.id), force=True)

    from apps.dashboard.services import _notify_dashboard_section

    _notify_dashboard_section("premium", "created", {"id": str(m.id)})
    return {
        "success": True,
        "id": str(m.id),
        "title": m.title,
        "processing_status": m.processing_status,
    }


@admin_premium_router.put("/{content_id}", auth=auth_required)
def update_admin_premium(
    request: HttpRequest, content_id: str, payload: AdminPremiumIn
):
    require_teacher(request.auth)
    from ..models import PremiumContent

    m = PremiumContent.objects.filter(id=content_id).first()
    if not m:
        raise HttpError(404, "Material não encontrado.")
    previous_source = m.content_source or ""
    data = payload.dict(exclude_unset=True)
    for k, v in data.items():
        if v is not None and hasattr(m, k):
            setattr(m, k, v)
    m.save()

    if m.content_source and m.content_source.startswith("http") and m.content_source != previous_source:
        _enqueue_hub_material_sync(str(m.id), force=True)

    from apps.dashboard.services import _notify_dashboard_section

    _notify_dashboard_section("premium", "updated", {"id": str(m.id)})
    return {
        "success": True,
        "id": str(m.id),
        "title": m.title,
        "processing_status": getattr(m, "processing_status", "ready"),
    }


@admin_premium_router.delete("/{content_id}", auth=auth_required)
def delete_admin_premium(request: HttpRequest, content_id: str):
    require_teacher(request.auth)
    from ..models import PremiumContent

    m = PremiumContent.objects.filter(id=content_id).first()
    if m:
        m.delete()
        from apps.dashboard.services import _notify_dashboard_section

        _notify_dashboard_section("premium", "deleted", {"id": content_id})
        return {"success": True, "deleted": content_id}
    raise HttpError(404, "Material não encontrado.")

