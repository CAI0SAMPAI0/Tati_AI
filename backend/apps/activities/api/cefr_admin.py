import json
import logging
import os
import re
from typing import Any, Dict, List, Optional
from django.conf import settings
from django.http import HttpRequest
from ninja import File, UploadedFile
from ninja.errors import HttpError

from apps.authentication.security import auth_optional, auth_required, require_teacher
from ..schemas import (
    CEFRFlashcardGroupSaveSchema,
    CEFRReferenceUpdateSchema,
    CEFRScheduleSchema,
    CEFRSingleFlashcardUpdateSchema,
    ColabFlashcardImagesPayload,
    ColabReindexEmbeddingsPayload,
)
from .routers import cefr_admin_router, cefr_images_router

logger = logging.getLogger(__name__)


def _invalidate_cefr_admin_caches(reference_id: Optional[str] = None) -> None:
    from django.core.cache import cache
    from shared.cache import invalidate_dashboard_content_caches

    try:
        cache.delete("cefr_admin_references_v2")
        cache.delete("cefr_admin_all_v2")
        if reference_id:
            cache.delete(f"cefr_ref_topics_v3_{reference_id}")
        invalidate_dashboard_content_caches("cefr")
    except Exception:
        pass


def _broadcast_cefr_content_updated(action: str, detail: Optional[dict] = None) -> None:
    _invalidate_cefr_admin_caches()
    try:
        from apps.notifications.realtime.websocket import notify_teacher

        payload = {"action": action, "section": "cefr"}
        if detail:
            payload.update(detail)
        notify_teacher("dashboard_updated", payload)
    except Exception:
        pass


@cefr_admin_router.get("/all", auth=auth_required)
def get_cefr_all(request: HttpRequest):
    require_teacher(request.auth)
    from ..models import Flashcard
    from apps.chat.models import CEFRSimulation
    from django.core.cache import cache

    force = request.GET.get("force") in ("1", "true")
    if not force:
        try:
            cached = cache.get("cefr_admin_all_v2")
            if cached:
                return cached
        except Exception:
            pass

    fc = list(Flashcard.objects.all().order_by("level", "front"))
    sims = list(CEFRSimulation.objects.all().order_by("level", "topic"))
    result = {
        "success": True,
        "flashcards": [
            {
                "id": str(f.id),
                "level": f.level,
                "front": f.front,
                "back": f.back or "",
                "explanation": f.explanation or "",
                "options": f.options if isinstance(f.options, list) else [],
                "image_url": f.image_url or "",
                "topic": f.topic or "General",
                "is_published": f.is_published,
            }
            for f in fc
        ],
        "simulations": [
            {
                "id": str(s.id),
                "level": s.level,
                "topic": s.topic,
                "scenario": s.scenario,
                "roles": s.roles or {},
                "goal": s.goal or "",
                "is_published": s.is_published,
            }
            for s in sims
        ],
    }
    try:
        cache.set("cefr_admin_all_v2", result, timeout=180)
    except Exception:
        pass
    return result


@cefr_admin_router.get("/references", auth=auth_required)
def get_cefr_references(request: HttpRequest):
    require_teacher(request.auth)
    from ..models import CEFRReference
    from django.core.cache import cache
    from django.db import connection
    import json

    force = request.GET.get("force") in ("1", "true")
    if not force:
        try:
            cached = cache.get("cefr_admin_references_v2")
            if cached:
                return cached
        except Exception:
            pass

    refs = list(CEFRReference.objects.all())

    # Busca em uma única query todos os tópicos já extraídos e cacheados em cefr_documents
    cached_topics_by_ref: Dict[str, List[Dict[str, Any]]] = {}
    if refs:
        try:
            with connection.cursor() as cur:
                cur.execute(
                    """
                    SELECT metadata->>'reference_id', content
                    FROM cefr_documents
                    WHERE metadata->>'type' = 'extracted_topics_cache'
                    ORDER BY created_at ASC;
                    """
                )
                for ref_id_val, content_str in cur.fetchall():
                    if ref_id_val and content_str:
                        try:
                            parsed = json.loads(content_str)
                            if isinstance(parsed, list):
                                cached_topics_by_ref[str(ref_id_val)] = parsed
                        except Exception:
                            pass
        except Exception:
            pass

    ref_list = []
    for r in refs:
        rid = str(r.id)
        r_lvl = (r.cefr_level or "A1").strip().upper()
        raw_cached_topics = cached_topics_by_ref.get(rid, [])
        enriched_topics = []
        for t in raw_cached_topics:
            if not isinstance(t, dict):
                continue
            items_val = t.get("items") or t.get("subtopics") or []
            enriched_topics.append(
                {
                    "topic": str(t.get("topic", "General Topic")).strip(),
                    "items": items_val,
                    "subtopics": items_val,
                    "count": len(items_val),
                    "source_file": r.filename,
                    "reference_id": rid,
                    "level": r_lvl,
                }
            )
        is_processing = False
        try:
            is_processing = bool(cache.get(f"cefr:ref_processing:{rid}"))
        except Exception:
            pass
        ref_list.append(
            {
                "id": rid,
                "filename": r.filename,
                "storage_url": r.storage_url,
                "cefr_level": r.cefr_level,
                "file_type": r.file_type,
                "file_size": r.file_size,
                "chunks_indexed": r.chunks_indexed,
                "processing_status": "processing" if is_processing else "ready",
                "topics_cached": len(enriched_topics) > 0,
                "cached_topics_count": len(enriched_topics),
                "cached_topics": enriched_topics,
            }
        )

    result = {
        "success": True,
        "references": ref_list,
    }
    try:
        cache.set("cefr_admin_references_v2", result, timeout=600)
    except Exception:
        pass
    return result


@cefr_admin_router.get("/schedules", auth=auth_required)
def get_cefr_schedules(request: HttpRequest):
    require_teacher(request.auth)
    from ..models import CEFRSchedule
    from shared.cache import sync_cache_get, sync_cache_set

    cached = sync_cache_get("cefr_admin_schedules_v1")
    if cached is not None:
        return cached

    schedules = list(CEFRSchedule.objects.all())
    res = {
        "success": True,
        "schedules": [
            {
                "id": str(s.id),
                "active": s.active,
                "weekdays": s.weekdays if isinstance(s.weekdays, list) else ["wed"],
                "execution_time": str(s.execution_time),
                "weekly_frequency": s.weekly_frequency,
                "materials_per_execution": s.materials_per_execution,
                "selected_types": s.selected_types or ["flashcards", "simulations"],
                "reference_ids": s.reference_ids if isinstance(s.reference_ids, list) else [],
                "topic_plan": s.topic_plan if isinstance(s.topic_plan, list) else [],
            }
            for s in schedules
        ],
    }
    sync_cache_set("cefr_admin_schedules_v1", res, ttl=300)
    return res


@cefr_admin_router.post("/schedules", auth=auth_required)
def create_cefr_schedule(request: HttpRequest, payload: CEFRScheduleSchema):
    require_teacher(request.auth)
    from ..models import CEFRSchedule

    s = CEFRSchedule.objects.create(
        active=payload.active,
        weekdays=payload.weekdays,
        execution_time=payload.execution_time,
        weekly_frequency=payload.weekly_frequency,
        materials_per_execution=payload.materials_per_execution,
        selected_types=payload.selected_types,
        reference_ids=payload.reference_ids or [],
        topic_plan=payload.topic_plan or [],
    )
    _broadcast_cefr_content_updated("schedule_created", {"schedule_id": str(s.id)})
    return {"success": True, "data": {"id": str(s.id)}}


@cefr_admin_router.put("/schedules/{schedule_id}", auth=auth_required)
def update_cefr_schedule(
    request: HttpRequest, schedule_id: str, payload: CEFRScheduleSchema
):
    require_teacher(request.auth)
    from ..models import CEFRSchedule

    s = CEFRSchedule.objects.filter(id=schedule_id).first()
    if not s:
        raise HttpError(404, "Agendamento não encontrado.")
    s.active = payload.active
    s.weekdays = payload.weekdays
    s.execution_time = payload.execution_time
    s.weekly_frequency = payload.weekly_frequency
    s.materials_per_execution = payload.materials_per_execution
    s.selected_types = payload.selected_types
    s.reference_ids = payload.reference_ids or []
    if payload.topic_plan is not None:
        s.topic_plan = payload.topic_plan
    s.save()
    _broadcast_cefr_content_updated("schedule_updated", {"schedule_id": str(s.id)})
    return {"success": True, "data": {"id": str(s.id)}}


@cefr_admin_router.delete("/schedules/{schedule_id}", auth=auth_required)
def delete_cefr_schedule(request: HttpRequest, schedule_id: str):
    require_teacher(request.auth)
    from ..models import CEFRSchedule

    s = CEFRSchedule.objects.filter(id=schedule_id).first()
    if s:
        s.delete()
        _broadcast_cefr_content_updated("schedule_deleted", {"schedule_id": schedule_id})
        return {"success": True, "message": "Schedule deleted successfully."}
    raise HttpError(404, "Agendamento não encontrado.")


@cefr_admin_router.get("/extract-topics", auth=auth_required)
def extract_cefr_topics(request: HttpRequest, reference_ids: Optional[str] = None):
    """
    Extrai tópicos e subtemas pedagógicos reais dos materiais indexados usando IA e alinhados ao nível CEFR.
    """
    require_teacher(request.auth)
    from ..services.cefr_generator import CEFRGeneratorService
    from ..models import CEFRReference

    force_refresh = request.GET.get("force", "false").lower() in ("true", "1")

    # 1. Coleta IDs passados via múltiplos parâmetros (?reference_ids=A&reference_ids=B) ou string separada por vírgula
    raw_list = request.GET.getlist("reference_ids")
    all_ref_ids = []
    for item in raw_list:
        for part in str(item).split(","):
            if part.strip():
                all_ref_ids.append(part.strip())
    if not all_ref_ids and reference_ids:
        all_ref_ids = [r.strip() for r in reference_ids.split(",") if r.strip()]

    # Se require_selected=true ou referências vazias forem explicitamente passadas, não injeta tópicos padrão
    require_selected = request.GET.get("require_selected", "false").lower() in ("true", "1")
    if require_selected and not all_ref_ids:
        return {"success": True, "level": "", "topics": []}

    # 2. Se referências foram fornecidas, extrai tópicos diretamente dos arquivos usando IA / cache
    if all_ref_ids:
        res = CEFRGeneratorService.extract_topics_from_references(
            all_ref_ids, force_refresh=force_refresh
        )
        _invalidate_cefr_admin_caches()
        if res and isinstance(res.get("topics"), list):
            cleaned_set = set(all_ref_ids)
            filtered_topics = [
                t for t in res["topics"]
                if not t.get("reference_id") or str(t.get("reference_id")) in cleaned_set
            ]
            res["topics"] = filtered_topics
            return res
        return {"success": True, "level": "", "topics": []}

    # 3. Se não houver IDs específicos e require_selected não estiver ativo, busca os materiais mais recentes do nível solicitado
    level = request.GET.get("level") or "A1"
    refs = list(CEFRReference.objects.filter(cefr_level__iexact=level)[:3])
    if refs:
        res = CEFRGeneratorService.extract_topics_from_references(
            [str(r.id) for r in refs], force_refresh=force_refresh
        )
        _invalidate_cefr_admin_caches()
        if res and res.get("topics"):
            return res

    # 4. Fallback contextualizado se não houver referências
    return CEFRGeneratorService.extract_topics_from_references([], fallback_level=level)


@cefr_admin_router.get("/extract-topics/stream", auth=auth_required)
def extract_cefr_topics_stream(request: HttpRequest, reference_ids: Optional[str] = None):
    """
    Endpoint SSE (Server-Sent Events) que transmite o progresso e os tópicos extraídos arquivo por arquivo,
    evitando timeouts de requisição HTTP.
    """
    require_teacher(request.auth)
    from django.http import StreamingHttpResponse
    from ..services.cefr_generator import CEFRGeneratorService
    import json
    import queue
    import threading

    force_refresh = request.GET.get("force", "false").lower() in ("true", "1")
    raw_list = request.GET.getlist("reference_ids")
    all_ref_ids = []
    for item in raw_list:
        for part in str(item).split(","):
            if part.strip():
                all_ref_ids.append(part.strip())
    if not all_ref_ids and reference_ids:
        all_ref_ids = [r.strip() for r in reference_ids.split(",") if r.strip()]

    def event_stream():
        q: "queue.Queue[Optional[dict]]" = queue.Queue()

        def on_progress(ev: dict):
            q.put(ev)

        def worker():
            try:
                res = CEFRGeneratorService.extract_topics_from_references(
                    all_ref_ids,
                    force_refresh=force_refresh,
                    on_progress=on_progress,
                )
                _invalidate_cefr_admin_caches()
                topics = res.get("topics", []) if isinstance(res, dict) else []
                if all_ref_ids:
                    cleaned_set = set(all_ref_ids)
                    topics = [
                        t for t in topics
                        if not t.get("reference_id") or str(t.get("reference_id")) in cleaned_set
                    ]
                q.put(
                    {
                        "type": "done",
                        "success": True,
                        "level": res.get("level", "") if isinstance(res, dict) else "",
                        "topics": topics,
                    }
                )
            except Exception as exc:
                q.put({"type": "error", "message": str(exc)})
            finally:
                q.put(None)

        t = threading.Thread(target=worker, daemon=True)
        t.start()

        while True:
            try:
                item = q.get(timeout=2.5)
                if item is None:
                    break
                yield f"data: {json.dumps(item, ensure_ascii=False)}\n\n"
            except queue.Empty:
                # Heartbeat SSE para manter conexão viva em proxies (Nginx/Cloudflare)
                yield f"data: {json.dumps({'type': 'ping'})}\n\n"

    response = StreamingHttpResponse(event_stream(), content_type="text/event-stream")
    response["Cache-Control"] = "no-cache"
    response["X-Accel-Buffering"] = "no"
    return response


@cefr_admin_router.post("/schedules/{schedule_id}/run-now", auth=auth_required)
def run_cefr_schedule_now(request: HttpRequest, schedule_id: str):
    """
    Executa imediatamente um agendamento específico (disparo manual para testes e validação).
    """
    require_teacher(request.auth)
    from ..models import CEFRSchedule
    from ..services.cefr_generator import CEFRGeneratorService

    sched = CEFRSchedule.objects.filter(id=schedule_id).first()
    if not sched:
        raise HttpError(404, "Agendamento não encontrado.")

    res = CEFRGeneratorService.run_single_schedule(sched)
    _broadcast_cefr_content_updated("schedule_executed", {"schedule_id": schedule_id})
    return res


@cefr_admin_router.post("/generate-flashcards", auth=auth_required)
def generate_cefr_flashcards(
    request: HttpRequest,
    level: str = "A1",
    topic: str = "General",
    count: int = 5,
    title: Optional[str] = None,
    reference_ids: Optional[str] = None,
    items: Optional[str] = None,
):
    """
    Gera baralho de flashcards a partir do tópico e nível CEFR utilizando IA.
    """
    require_teacher(request.auth)
    from ..services.cefr_generator import CEFRGeneratorService
    import uuid, json

    body_data = {}
    if request.body:
        try:
            body_data = json.loads(request.body) or {}
        except Exception:
            body_data = {}

    level = str(body_data.get("level") or level or "A1").strip()
    topic = str(body_data.get("topic") or topic or "General").strip()
    count = int(body_data.get("count") or count or 5)
    title = body_data.get("title") or title

    raw_refs = body_data.get("reference_ids") or request.GET.getlist("reference_ids") or reference_ids
    if isinstance(raw_refs, list):
        reference_ids = ",".join(str(r).strip() for r in raw_refs if str(r).strip())
    elif isinstance(raw_refs, str):
        reference_ids = raw_refs.strip()

    raw_items = body_data.get("items") or items
    sub_items = []
    if isinstance(raw_items, list):
        sub_items = [str(i).strip() for i in raw_items if str(i).strip()]
    elif isinstance(raw_items, str) and raw_items.strip():
        sub_items = [i.strip() for i in raw_items.split(",") if i.strip()]

    topic_context = None
    if sub_items:
        topic_context = {"topic": topic, "items": sub_items}

    use_colab_raw = body_data.get("use_colab_images", True)
    use_colab_images = (
        use_colab_raw
        if isinstance(use_colab_raw, bool)
        else str(use_colab_raw).strip().lower() not in ("false", "0", "no")
    )

    cards = CEFRGeneratorService.generate_flashcards(
        level=level,
        topic=topic,
        count=count,
        title=title,
        reference_ids=reference_ids,
        topic_context=topic_context,
        use_colab_images=use_colab_images,
    )
    from shared.colab_runner import ColabRunner

    colab_queued = bool(cards and use_colab_images and ColabRunner.is_available())
    _broadcast_cefr_content_updated(
        "flashcards_generated",
        {
            "cards_generated": len(cards),
            "level": level,
            "topic": title or topic,
            "colab_images_queued": colab_queued,
        },
    )
    return {
        "success": True,
        "task_id": str(uuid.uuid4()),
        "cards_generated": len(cards),
        "colab_images_queued": colab_queued,
    }


@cefr_admin_router.post("/generate-simulations", auth=auth_required)
def generate_cefr_simulations(
    request: HttpRequest,
    level: str = "A1",
    topic: str = "General",
    count: int = 1,
    title: Optional[str] = None,
    reference_ids: Optional[str] = None,
    items: Optional[str] = None,
):
    """
    Gera cenários de simulação interativa baseados no nível CEFR utilizando IA.
    """
    require_teacher(request.auth)
    from ..services.cefr_generator import CEFRGeneratorService
    import uuid, json

    body_data = {}
    if request.body:
        try:
            body_data = json.loads(request.body) or {}
        except Exception:
            body_data = {}

    level = str(body_data.get("level") or level or "A1").strip()
    topic = str(body_data.get("topic") or topic or "General").strip()
    count = int(body_data.get("count") or count or 1)
    title = body_data.get("title") or title

    raw_items = body_data.get("items") or items
    sub_items = []
    if isinstance(raw_items, list):
        sub_items = [str(i).strip() for i in raw_items if str(i).strip()]
    elif isinstance(raw_items, str) and raw_items.strip():
        sub_items = [i.strip() for i in raw_items.split(",") if i.strip()]

    topic_context = None
    if sub_items:
        topic_context = {"topic": topic, "items": sub_items}

    sims = CEFRGeneratorService.generate_simulations(
        level=level,
        topic=topic,
        count=count,
        title=title,
        topic_context=topic_context,
    )
    sim_id = str(sims[0].id) if sims else str(uuid.uuid4())
    _broadcast_cefr_content_updated("simulations_generated", {"simulation_id": sim_id, "level": level, "topic": title or topic})
    return {"success": True, "task_id": str(uuid.uuid4()), "simulation_id": sim_id}


def extract_cefr_level_from_filename(filename: str, fallback_level: Optional[str] = None) -> str:
    match = re.search(r'(?:^|[\s_\-\.()[\]])([A-C][1-2])(?:$|[\s_\-\.()[\]])', filename, re.IGNORECASE)
    if match:
        return match.group(1).upper()
    if fallback_level and fallback_level.strip().upper() in ["A1", "A2", "B1", "B2", "C1", "C2"]:
        return fallback_level.strip().upper()
    return "A1"


@cefr_admin_router.post("/upload-material", auth=auth_required)
def upload_cefr_material(
    request: HttpRequest,
    files: List[UploadedFile] = File(...),
    level: Optional[str] = None,
    use_ocr: bool = False,
):
    """
    Faz upload e indexação de arquivos de referência didática (PDF, DOCX, TXT).
    PDFs pequenos com texto nativo são indexados imediatamente; PDFs grandes (> 30 págs) ou
    escaneados (< 120 chars/pág) são encaminhados de forma assíncrona ao Celery + Google Colab GPU (T4).
    """
    require_teacher(request.auth)
    from django.core.cache import cache
    from ..models import CEFRReference
    from ..services.assets import CloudinaryService
    from ..tasks import process_cefr_reference_task
    from shared.colab_runner import ColabRunner
    from django.db import connection
    from psycopg2.extras import Json
    import uuid, io, pypdf

    results = []
    sync_ref_ids: List[str] = []
    colab_ready = ColabRunner.is_available()

    for f in files:
        content = f.read()
        storage_url = CloudinaryService.upload_file(content, f.name)
        ref_level = extract_cefr_level_from_filename(f.name, fallback_level=level)

        full_text = ""
        page_count = 0
        is_pdf = f.name.lower().endswith(".pdf")
        if is_pdf:
            try:
                reader = pypdf.PdfReader(io.BytesIO(content))
                page_count = len(reader.pages)
                # Se for PDF muito grande e Colab disponível, evita extrair todas as páginas no request HTTP
                if not (colab_ready and (use_ocr or page_count > ColabRunner.cefr_min_pages())):
                    full_text = "\n".join(p.extract_text() or "" for p in reader.pages)
            except Exception as e:
                logger.warning(f"Erro ao extrair PDF {f.name}: {e}")
        else:
            try:
                full_text = content.decode("utf-8", errors="ignore")
            except Exception:
                pass

        avg_chars_per_page = (len(full_text.strip()) / page_count) if page_count > 0 else 0.0
        needs_colab_ocr = bool(
            is_pdf
            and colab_ready
            and (
                use_ocr
                or page_count > ColabRunner.cefr_min_pages()
                or (page_count > 0 and avg_chars_per_page < ColabRunner.cefr_min_chars_per_page())
            )
        )

        chunk_size = 1200
        chunks = (
            []
            if needs_colab_ocr
            else [
                full_text[i : i + chunk_size]
                for i in range(0, len(full_text), chunk_size)
                if full_text[i : i + chunk_size].strip()
            ]
        )

        ref_id = uuid.uuid4()
        ref = CEFRReference.objects.create(
            id=ref_id,
            filename=f.name,
            storage_url=storage_url,
            cefr_level=ref_level,
            file_type=f.name.split(".")[-1].lower(),
            file_size=len(content),
            chunks_indexed=len(chunks),
        )

        # Salva o arquivo original diretamente no volume persistente
        try:
            cefr_dir = os.path.join(settings.MEDIA_ROOT, "cefr_references")
            os.makedirs(cefr_dir, exist_ok=True)
            local_ref_path = os.path.join(cefr_dir, f"{ref_id}_{f.name}")
            with open(local_ref_path, "wb") as rf:
                rf.write(content)
        except Exception as write_err:
            logger.warning(f"Erro ao salvar arquivo CEFR no volume local: {write_err}")

        if needs_colab_ocr:
            try:
                cache.set(f"cefr:ref_processing:{ref.id}", "processing", timeout=1800)
            except Exception:
                pass
            try:
                process_cefr_reference_task.delay(str(ref.id), force_colab=True)
            except Exception as q_err:
                logger.warning(f"[CEFR Upload] Broker Celery indisponível ({q_err}); usando thread local.")
                import threading

                threading.Thread(
                    target=process_cefr_reference_task,
                    args=(str(ref.id), True),
                    daemon=True,
                ).start()
        elif chunks:
            try:
                with connection.cursor() as cur:
                    for idx, chunk in enumerate(chunks):
                        cur.execute(
                            """
                            INSERT INTO cefr_documents (id, level, source_file, content, metadata, created_at)
                            VALUES (%s, %s, %s, %s, %s, now());
                            """,
                            (
                                str(uuid.uuid4()),
                                ref.cefr_level,
                                ref.filename,
                                chunk,
                                Json(
                                    {
                                        "original_name": ref.filename,
                                        "reference_id": str(ref.id),
                                        "chunk_index": idx,
                                    }
                                ),
                            ),
                        )
            except Exception as e:
                logger.warning(f"Erro ao salvar chunks de {f.name} em cefr_documents: {e}")
            sync_ref_ids.append(str(ref.id))

        results.append(
            {
                "filename": f.name,
                "success": True,
                "id": str(ref.id),
                "url": storage_url,
                "cefr_level": ref.cefr_level,
                "chunks_indexed": len(chunks),
                "processing_status": "processing" if needs_colab_ocr else "ready",
            }
        )

    # Dispara extração e pré-aquecimento de cache em background para os itens já indexados sincronamente
    try:
        import threading
        from ..services.cefr_generator import CEFRGeneratorService

        def _prewarm_topics():
            try:
                CEFRGeneratorService.extract_topics_from_references(sync_ref_ids)
                _invalidate_cefr_admin_caches()
            except Exception as exc:
                logger.warning(f"[CEFR Upload] Erro ao pré-cachear tópicos em background: {exc}")

        if sync_ref_ids:
            threading.Thread(target=_prewarm_topics, daemon=True).start()
    except Exception:
        pass

    _broadcast_cefr_content_updated("references_uploaded", {"count": len(results)})
    return {"success": True, "results": results}


@cefr_admin_router.get("/embeddings-status", auth=auth_required)
def get_cefr_embeddings_status(request: HttpRequest):
    """Retorna cobertura de embeddings semânticos 384d em `cefr_documents` e status do Colab CLI."""
    require_teacher(request.auth)
    from django.db import connection
    from apps.chat.rag.embeddings import EmbeddingService
    from shared.colab_runner import ColabRunner

    target_model = os.getenv("COLAB_EMBED_MODEL", EmbeddingService.DEFAULT_MODEL)
    total_chunks = 0
    with_embedding = 0
    semantic_chunks = 0

    try:
        with connection.cursor() as cur:
            cur.execute(
                """
                SELECT
                    COUNT(*) AS total,
                    COUNT(embedding) AS with_emb,
                    COUNT(*) FILTER (WHERE COALESCE(metadata->>'embedding_model', '') = %s) AS semantic_cnt
                FROM cefr_documents
                WHERE COALESCE(metadata->>'type', '') <> 'extracted_topics_cache';
                """,
                [target_model],
            )
            row = cur.fetchone()
            if row:
                total_chunks = int(row[0] or 0)
                with_embedding = int(row[1] or 0)
                semantic_chunks = int(row[2] or 0)
    except Exception as exc:
        logger.debug(f"[CEFR Embeddings Status] Consulta indisponível: {exc}")

    return {
        "total_chunks": total_chunks,
        "with_embedding": with_embedding,
        "semantic_chunks": semantic_chunks,
        "missing_semantic": max(0, total_chunks - semantic_chunks),
        "model": target_model,
        "colab_enabled": ColabRunner.is_available(),
    }


@cefr_admin_router.post("/reindex-embeddings", auth=auth_required)
def trigger_cefr_reindex_embeddings(
    request: HttpRequest,
    payload: Optional[ColabReindexEmbeddingsPayload] = None,
):
    """Enfileira reindexação semântica (`BAAI/bge-small-en-v1.5`, 384d) via Celery + Google Colab GPU T4."""
    require_teacher(request.auth)
    from ..tasks import reindex_cefr_embeddings_task

    only_missing = bool(payload.only_missing) if payload else False
    reference_id = payload.reference_id if payload else None
    dispatched_via = "celery"

    try:
        reindex_cefr_embeddings_task.delay(
            only_missing=only_missing,
            reference_id=reference_id,
        )
    except Exception as q_err:
        logger.warning(f"[CEFR Embed] Broker Celery indisponível ({q_err}); usando thread local.")
        import threading

        dispatched_via = "thread"
        threading.Thread(
            target=reindex_cefr_embeddings_task,
            kwargs={"only_missing": only_missing, "reference_id": reference_id},
            daemon=True,
        ).start()

    return {
        "success": True,
        "dispatched_via": dispatched_via,
        "message": "Reindexação semântica iniciada em background (Colab GPU T4).",
    }


@cefr_admin_router.post("/flashcards/generate-images-colab", auth=auth_required)
def trigger_flashcard_images_colab(
    request: HttpRequest,
    payload: ColabFlashcardImagesPayload,
):
    """Enfileira geração em lote de imagens didáticas (SDXL-Turbo) no Google Colab GPU T4."""
    require_teacher(request.auth)
    from ..models import Flashcard
    from ..tasks import generate_flashcard_images_colab_task
    from shared.colab_runner import ColabRunner

    if not ColabRunner.is_available():
        raise HttpError(
            503,
            "Google Colab CLI não está ativo no servidor. Ative COLAB_CLI_ENABLED=true na VPS.",
        )

    target_ids: list[str] = []
    if payload.card_ids:
        target_ids.extend(str(cid) for cid in payload.card_ids if cid)

    if payload.groups:
        for grp in payload.groups:
            lvl = str(grp.get("level") or "").strip().upper()
            top = str(grp.get("topic") or "").strip()
            if lvl and top:
                qs = Flashcard.objects.filter(level__iexact=lvl, topic=top)
                target_ids.extend(str(cid) for cid in qs.values_list("id", flat=True))

    if payload.level and payload.topic:
        qs = Flashcard.objects.filter(
            level__iexact=payload.level.strip().upper(),
            topic=payload.topic.strip(),
        )
        target_ids.extend(str(cid) for cid in qs.values_list("id", flat=True))

    # Dedup preservando ordem
    dedup_ids = list(dict.fromkeys(target_ids))
    if not dedup_ids:
        raise HttpError(400, "Selecione ao menos 1 flashcard ou baralho para gerar imagens.")

    capped_ids = dedup_ids[:40]
    dispatched_via = "celery"
    try:
        generate_flashcard_images_colab_task.delay(
            card_ids=capped_ids,
            overwrite=bool(payload.overwrite),
        )
    except Exception as q_err:
        logger.warning(f"[Colab Flashcard Img] Broker Celery indisponível ({q_err}); usando thread local.")
        import threading

        dispatched_via = "thread"
        threading.Thread(
            target=generate_flashcard_images_colab_task,
            kwargs={"card_ids": capped_ids, "overwrite": bool(payload.overwrite)},
            daemon=True,
        ).start()

    return {
        "success": True,
        "queued_cards": len(capped_ids),
        "dispatched_via": dispatched_via,
        "message": f"Geração em lote de {len(capped_ids)} imagem(ns) iniciada no Colab GPU T4.",
    }


@cefr_admin_router.patch("/references/{reference_id}", auth=auth_required)
@cefr_admin_router.put("/references/{reference_id}", auth=auth_required)
def update_cefr_reference(
    request: HttpRequest, reference_id: str, body: CEFRReferenceUpdateSchema
):
    """
    Atualiza metadados (como cefr_level e filename) de um documento de referência didática.
    """
    require_teacher(request.auth)
    from ..models import CEFRReference

    ref = CEFRReference.objects.filter(id=reference_id).first()
    if not ref:
        raise HttpError(404, "Reference not found")

    if body.cefr_level:
        lvl = body.cefr_level.strip().upper()
        if lvl in ["A1", "A2", "B1", "B2", "C1", "C2"]:
            ref.cefr_level = lvl
    if body.filename:
        ref.filename = body.filename.strip()

    ref.save()
    _invalidate_cefr_admin_caches(str(ref.id))
    _broadcast_cefr_content_updated("reference_updated", {"id": str(ref.id)})
    return {
        "success": True,
        "reference": {
            "id": str(ref.id),
            "filename": ref.filename,
            "cefr_level": ref.cefr_level,
            "storage_url": ref.storage_url,
            "file_type": ref.file_type,
            "file_size": ref.file_size,
            "chunks_indexed": ref.chunks_indexed,
        },
    }


@cefr_admin_router.delete("/references/{reference_id}", auth=auth_required)
def delete_cefr_reference(request: HttpRequest, reference_id: str):
    """
    Exclui um documento de referência didática.
    """
    require_teacher(request.auth)
    from ..models import CEFRReference

    CEFRReference.objects.filter(id=reference_id).delete()
    _invalidate_cefr_admin_caches(reference_id)
    _broadcast_cefr_content_updated("reference_deleted", {"id": reference_id})
    return {"success": True, "message": "Reference deleted successfully."}


@cefr_admin_router.put("/flashcards/group", auth=auth_required)
@cefr_admin_router.patch("/flashcards/group", auth=auth_required)
@cefr_admin_router.post("/flashcards/group", auth=auth_required)
def toggle_publish_flashcard_group(
    request: HttpRequest,
    level: Optional[str] = None,
    topic: Optional[str] = None,
    is_published: Optional[bool] = None,
    current_is_published: Optional[bool] = None,
):
    """
    Aprova ou retorna para rascunho um baralho de flashcards do curador.
    """
    require_teacher(request.auth)
    from ..models import Flashcard
    from django.db.models import Q

    body_data = {}
    if request.body:
        try:
            body_data = json.loads(request.body.decode("utf-8")) or {}
        except Exception:
            body_data = {}

    eff_level = str(level if level is not None else body_data.get("level", "")).strip()
    eff_topic = str(topic if topic is not None else body_data.get("topic", "")).strip()
    eff_pub = is_published if is_published is not None else bool(body_data.get("is_published", False))
    eff_curr = (
        current_is_published
        if current_is_published is not None
        else body_data.get("current_is_published", None)
    )

    qs = Flashcard.objects.filter(level__iexact=eff_level)
    if eff_topic.lower() in ("general", "general practice", "general vocabulary"):
        qs = qs.filter(Q(topic__iexact=eff_topic) | Q(topic__isnull=True) | Q(topic=""))
    else:
        qs = qs.filter(topic__iexact=eff_topic)

    if eff_curr is not None:
        qs = qs.filter(is_published=bool(eff_curr))

    updated = qs.update(is_published=bool(eff_pub))
    _broadcast_cefr_content_updated("flashcard_group_updated", {"topic": eff_topic, "level": eff_level, "is_published": bool(eff_pub)})
    return {"success": True, "updated": updated}


@cefr_admin_router.delete("/flashcards/group", auth=auth_required)
def delete_flashcard_group(
    request: HttpRequest,
    level: Optional[str] = None,
    topic: Optional[str] = None,
    current_is_published: Optional[bool] = None,
):
    """
    Exclui um grupo inteiro de flashcards por nível e tópico (e opcionalmente por status de publicação).
    """
    require_teacher(request.auth)
    from ..models import Flashcard
    from django.db.models import Q

    body_data = {}
    if request.body:
        try:
            body_data = json.loads(request.body.decode("utf-8")) or {}
        except Exception:
            body_data = {}

    eff_level = str(level if level is not None else body_data.get("level", "")).strip()
    eff_topic = str(topic if topic is not None else body_data.get("topic", "")).strip()
    eff_curr = (
        current_is_published
        if current_is_published is not None
        else body_data.get("current_is_published", None)
    )

    qs = Flashcard.objects.filter(level__iexact=eff_level)
    if eff_topic.lower() in ("general", "general practice", "general vocabulary"):
        qs = qs.filter(Q(topic__iexact=eff_topic) | Q(topic__isnull=True) | Q(topic=""))
    else:
        qs = qs.filter(topic__iexact=eff_topic)

    if eff_curr is not None:
        qs = qs.filter(is_published=bool(eff_curr))

    deleted = qs.delete()
    _broadcast_cefr_content_updated("flashcard_group_deleted", {"topic": eff_topic, "level": eff_level})
    return {"success": True, "message": f"Deleted group {eff_topic}"}


@cefr_admin_router.post("/flashcards/group/save", auth=auth_required)
@cefr_admin_router.put("/flashcards/group/save", auth=auth_required)
def save_flashcard_group(request: HttpRequest, body: CEFRFlashcardGroupSaveSchema):
    """
    Salva as edições feitas em um grupo de flashcards pelo curador.
    """
    require_teacher(request.auth)
    from ..models import Flashcard
    from django.db.models import Q
    import uuid

    # Remove cards antigos deste grupo
    old_qs = Flashcard.objects.filter(level__iexact=body.old_level)
    if body.old_topic.strip().lower() in ("general", "general practice", "general vocabulary"):
        old_qs = old_qs.filter(Q(topic__iexact=body.old_topic) | Q(topic__isnull=True) | Q(topic=""))
    else:
        old_qs = old_qs.filter(topic__iexact=body.old_topic)

    if body.old_is_published is not None:
        old_qs = old_qs.filter(is_published=body.old_is_published)

    old_qs.delete()

    # Cria novos cards
    raw_cards = body.flashcards if body.flashcards is not None else (body.cards or [])
    default_pub = body.is_published if body.is_published is not None else False
    inserted = []
    has_published = False
    for card in raw_cards:
        is_pub = bool(card.get("is_published", default_pub))
        if is_pub:
            has_published = True
        card_front = str(card.get("front", "") or "").strip()
        if not card_front:
            continue

        fc = Flashcard.objects.create(
            id=uuid.uuid4(),
            level=body.new_level.upper(),
            topic=body.new_topic,
            front=card_front,
            back=str(card.get("back", "") or "").strip(),
            explanation=str(card.get("explanation", "") or "").strip(),
            image_url=str(card.get("image_url", "") or "").strip(),
            options=card.get("options") if isinstance(card.get("options"), list) else [],
            is_published=is_pub,
        )
        inserted.append(str(fc.id))

    if has_published:
        try:
            from apps.notifications.services import NotificationDispatcher

            NotificationDispatcher.notify_students_for_activity(
                activity_type="Flashcards CEFR",
                title=body.new_topic,
                levels=body.new_level.upper(),
                is_published=True,
                url="/activities",
            )
        except Exception as exc:
            logger.warning(
                f"[CEFR Admin] Erro ao notificar alunos de flashcards: {exc}"
            )

    # Marca o grupo e os cards como editados manualmente para que o Hermes autônomo nunca sobrescreva
    try:
        from shared.hermes_autonomous_reviewer import ManualEditTracker

        ManualEditTracker.mark_cefr_flashcard_group_manual(
            level=body.new_level.upper(),
            topic=body.new_topic,
            edited_by=getattr(request.auth, "username", "staff"),
            card_ids=inserted,
        )
    except Exception:
        pass

    _broadcast_cefr_content_updated("flashcard_group_saved", {"topic": body.new_topic, "level": body.new_level.upper()})
    return {"success": True, "inserted": len(inserted)}


@cefr_admin_router.put("/flashcards/{card_id}", auth=auth_required)
@cefr_admin_router.patch("/flashcards/{card_id}", auth=auth_required)
@cefr_admin_router.post("/flashcards/{card_id}", auth=auth_required)
def update_single_cefr_flashcard(
    request: HttpRequest,
    card_id: str,
    payload: Optional[CEFRSingleFlashcardUpdateSchema] = None,
):
    """
    Atualiza status de publicação ou conteúdo de um card CEFR individual.
    """
    require_teacher(request.auth)
    from ..models import Flashcard

    fc = Flashcard.objects.filter(id=card_id).first()
    if not fc:
        raise HttpError(404, "Flashcard não encontrado.")

    data = payload.dict(exclude_unset=True) if payload else {}
    if not data and request.body:
        try:
            data = json.loads(request.body.decode("utf-8")) or {}
        except Exception:
            data = {}

    content_edited = any(
        k in data and data[k] is not None
        for k in ("front", "back", "image_url", "topic", "level", "explanation", "options")
    )
    if "is_published" in data and data["is_published"] is not None:
        fc.is_published = bool(data["is_published"])
    if "front" in data and str(data["front"] or "").strip():
        fc.front = str(data["front"]).strip()
    if "back" in data and data["back"] is not None:
        fc.back = str(data["back"]).strip()
    if "image_url" in data and data["image_url"] is not None:
        fc.image_url = str(data["image_url"] or "").strip()
    if "topic" in data and str(data["topic"] or "").strip():
        fc.topic = str(data["topic"]).strip()
    if "level" in data and str(data["level"] or "").strip():
        fc.level = str(data["level"]).strip().upper()
    fc.save()
    if content_edited:
        try:
            from shared.hermes_autonomous_reviewer import ManualEditTracker

            ManualEditTracker.mark_manual_edit(
                "cefr_flashcard",
                str(fc.id),
                edited_by=getattr(request.auth, "username", "staff"),
                note="Manual card update in CEFR curator",
            )
        except Exception:
            pass
    _broadcast_cefr_content_updated("flashcard_updated", {"id": str(fc.id), "is_published": fc.is_published})
    return {"success": True, "id": str(fc.id), "is_published": fc.is_published}


@cefr_admin_router.delete("/flashcards/{card_id}", auth=auth_required)
def delete_single_cefr_flashcard(request: HttpRequest, card_id: str):
    """
    Exclui um card CEFR individual.
    """
    require_teacher(request.auth)
    from ..models import Flashcard

    Flashcard.objects.filter(id=card_id).delete()
    _broadcast_cefr_content_updated("flashcard_deleted", {"id": card_id})
    return {"success": True, "deleted": card_id}


@cefr_admin_router.put("/simulations/{sim_id}", auth=auth_required)
def update_cefr_simulation(request: HttpRequest, sim_id: str, payload: dict):
    """
    Atualiza status, nível ou conteúdo de uma simulação CEFR.
    """
    require_teacher(request.auth)
    from apps.chat.models import CEFRSimulation

    clean_id = sim_id.replace("cefr_sim_", "")
    cs = CEFRSimulation.objects.filter(id=clean_id).first()
    if not cs:
        raise HttpError(404, "Simulação não encontrada.")
    was_published = cs.is_published
    sim_content_edited = any(
        k in payload for k in ("level", "difficulty", "topic", "name", "scenario", "description", "goal", "roles")
    )
    if "level" in payload:
        cs.level = str(payload["level"]).strip().upper()
    if "difficulty" in payload:
        cs.level = str(payload["difficulty"]).strip().upper()
    if "topic" in payload or "name" in payload:
        cs.topic = payload.get("topic") or payload.get("name")
    if "scenario" in payload or "description" in payload:
        cs.scenario = payload.get("scenario") or payload.get("description")
    if "goal" in payload:
        cs.goal = payload["goal"]
    if "is_published" in payload:
        cs.is_published = payload["is_published"]
    if sim_content_edited:
        roles_dict = dict(cs.roles) if isinstance(cs.roles, dict) else {}
        roles_dict["_manual_edit"] = True
        cs.roles = roles_dict
    cs.save()
    if sim_content_edited:
        try:
            from shared.hermes_autonomous_reviewer import ManualEditTracker

            ManualEditTracker.mark_manual_edit(
                "cefr_simulation",
                str(cs.id),
                edited_by=getattr(request.auth, "username", "staff"),
                note="Manual simulation update in CEFR curator",
            )
        except Exception:
            pass

    if cs.is_published and not was_published:
        try:
            from apps.notifications.services import NotificationDispatcher

            NotificationDispatcher.notify_students_for_activity(
                activity_type="Simulação CEFR",
                title=cs.topic,
                levels=cs.level,
                is_published=True,
                url="/voice",
            )
        except Exception as exc:
            logger.warning(f"[CEFR Admin] Erro ao notificar alunos de simulação: {exc}")

    _broadcast_cefr_content_updated("simulation_updated", {"id": str(cs.id), "is_published": cs.is_published})
    return {"success": True, "data": {"id": str(cs.id), "level": cs.level}}


@cefr_admin_router.delete("/simulations/{sim_id}", auth=auth_required)
def delete_cefr_simulation(request: HttpRequest, sim_id: str):
    """
    Exclui uma simulação CEFR.
    """
    require_teacher(request.auth)
    from apps.chat.models import CEFRSimulation

    clean_id = sim_id.replace("cefr_sim_", "")
    CEFRSimulation.objects.filter(id=clean_id).delete()
    _broadcast_cefr_content_updated("simulation_deleted", {"id": clean_id})
    return {"success": True, "message": "Simulation deleted successfully."}


@cefr_images_router.get("/resolve", auth=auth_optional)
def resolve_cefr_image(request: HttpRequest, query: Optional[str] = "study"):
    """
    Resolve e retorna imagem ilustrativa real para palavras e tópicos CEFR via Unsplash/Pexels.
    """
    from ..services.image_resolver import ImageResolverService

    term = query or "study"
    url = ImageResolverService.resolve_image(term)
    return {
        "success": True,
        "query": term,
        "url": url,
        "image_url": url,
    }


@cefr_images_router.post("/resolve-batch", auth=auth_optional)
@cefr_images_router.get("/resolve-batch", auth=auth_optional)
def resolve_cefr_images_batch(request: HttpRequest, payload: Optional[dict] = None):
    """
    Resolve imagens em lote para flashcards via Unsplash/Pexels.
    """
    from ..services.image_resolver import ImageResolverService

    terms = (payload or {}).get("terms", [])
    results = ImageResolverService.resolve_batch(terms)
    return {"success": True, "results": results}

