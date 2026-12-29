import io
import json
import logging
import os
from pathlib import Path
import queue
import re
import threading
from typing import Any, Dict, List, Optional
import uuid

from django.conf import settings
from django.core.cache import cache
from django.db import connection
from django.db.models import Q
from django.http import StreamingHttpResponse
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
from apps.chat.models import CEFRSimulation
from shared.cache import (
    invalidate_dashboard_content_caches,
    sync_cache_get,
    sync_cache_set,
)
from shared.exceptions import DomainHttpError as HttpError

from ..models import CEFRReference, CEFRSchedule, Flashcard
from ..serializers import (
    CEFRFlashcardGroupSaveSerializer,
    CEFRReferenceUpdateSerializer,
    CEFRScheduleSerializer,
    CEFRSingleFlashcardUpdateSerializer,
    ColabFlashcardImagesPayloadSerializer,
    ColabReindexEmbeddingsPayloadSerializer,
)
from ._utils import parse_optional_bool

logger = logging.getLogger(__name__)

MAX_CEFR_MATERIAL_BYTES = 50 * 1024 * 1024  # 50 MB por arquivo didático
ALLOWED_CEFR_EXTENSIONS = {".pdf", ".docx", ".doc", ".txt", ".md"}


def _invalidate_cefr_admin_caches(reference_id: Optional[str] = None) -> None:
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


def extract_cefr_level_from_filename(
    filename: str, fallback_level: Optional[str] = None
) -> str:
    match = re.search(
        r"(?:^|[\s_\-\.()[\]])([A-C][1-2])(?:$|[\s_\-\.()[\]])",
        filename,
        re.IGNORECASE,
    )
    if match:
        return match.group(1).upper()
    if fallback_level and fallback_level.strip().upper() in [
        "A1",
        "A2",
        "B1",
        "B2",
        "C1",
        "C2",
    ]:
        return fallback_level.strip().upper()
    return "A1"


def _sanitize_cefr_filename(raw_name: str) -> str:
    """Remove segmentos de diretório e caracteres perigosos para prevenir path traversal."""
    base = os.path.basename((raw_name or "reference.pdf").replace("\\", "/")).strip()
    cleaned = re.sub(r"[^A-Za-z0-9._\-\s()]", "_", base).strip(". ")
    if not cleaned:
        cleaned = "reference.pdf"
    return cleaned[:180]


def _collect_reference_ids(request) -> list[str]:
    raw_list = request.query_params.getlist("reference_ids")
    all_ref_ids: list[str] = []
    for item in raw_list:
        for part in str(item).split(","):
            if part.strip():
                all_ref_ids.append(part.strip())
    return all_ref_ids


class CefrAllView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["CEFR & Scheduler Admin"])
    def get(self, request):
        force = request.query_params.get("force") in ("1", "true")
        if not force:
            try:
                cached = cache.get("cefr_admin_all_v2")
                if cached:
                    return Response(cached)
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
        return Response(result)


class CefrReferencesListView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["CEFR & Scheduler Admin"])
    def get(self, request):
        force = request.query_params.get("force") in ("1", "true")
        if not force:
            try:
                cached = cache.get("cefr_admin_references_v2")
                if cached:
                    return Response(cached)
            except Exception:
                pass

        refs = list(CEFRReference.objects.all())
        cached_topics_by_ref: Dict[str, List[Dict[str, Any]]] = {}
        if refs:
            try:
                with connection.cursor() as cur:
                    cur.execute("""
                        SELECT metadata->>'reference_id', content
                        FROM cefr_documents
                        WHERE metadata->>'type' = 'extracted_topics_cache'
                        ORDER BY created_at ASC;
                        """)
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

        result = {"success": True, "references": ref_list}
        try:
            cache.set("cefr_admin_references_v2", result, timeout=600)
        except Exception:
            pass
        return Response(result)


class CefrReferenceDetailView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    def _update(self, request, reference_id: str):
        ser = CEFRReferenceUpdateSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        body = ser.validated_data

        ref = CEFRReference.objects.filter(id=reference_id).first()
        if not ref:
            raise HttpError(404, "Reference not found")

        if body.get("cefr_level"):
            lvl = body["cefr_level"].strip().upper()
            if lvl in ["A1", "A2", "B1", "B2", "C1", "C2"]:
                ref.cefr_level = lvl
        if body.get("filename"):
            ref.filename = _sanitize_cefr_filename(body["filename"])

        ref.save()
        _invalidate_cefr_admin_caches(str(ref.id))
        _broadcast_cefr_content_updated("reference_updated", {"id": str(ref.id)})
        return Response(
            {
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
        )

    @extend_schema(
        tags=["CEFR & Scheduler Admin"], request=CEFRReferenceUpdateSerializer
    )
    def patch(self, request, reference_id: str):
        return self._update(request, reference_id)

    @extend_schema(
        tags=["CEFR & Scheduler Admin"], request=CEFRReferenceUpdateSerializer
    )
    def put(self, request, reference_id: str):
        return self._update(request, reference_id)

    @extend_schema(tags=["CEFR & Scheduler Admin"])
    def delete(self, request, reference_id: str):
        CEFRReference.objects.filter(id=reference_id).delete()
        _invalidate_cefr_admin_caches(reference_id)
        _broadcast_cefr_content_updated("reference_deleted", {"id": reference_id})
        return Response({"success": True, "message": "Reference deleted successfully."})


class CefrSchedulesListCreateView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["CEFR & Scheduler Admin"])
    def get(self, request):
        cached = sync_cache_get("cefr_admin_schedules_v1")
        if cached is not None:
            return Response(cached)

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
                    "reference_ids": (
                        s.reference_ids if isinstance(s.reference_ids, list) else []
                    ),
                    "topic_plan": (
                        s.topic_plan if isinstance(s.topic_plan, list) else []
                    ),
                }
                for s in schedules
            ],
        }
        sync_cache_set("cefr_admin_schedules_v1", res, ttl=300)
        return Response(res)

    @extend_schema(tags=["CEFR & Scheduler Admin"], request=CEFRScheduleSerializer)
    def post(self, request):
        ser = CEFRScheduleSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data

        s = CEFRSchedule.objects.create(
            active=d.get("active", True),
            weekdays=d.get("weekdays") or ["wed"],
            execution_time=d.get("execution_time") or "06:00",
            weekly_frequency=d.get("weekly_frequency", 1),
            materials_per_execution=d.get("materials_per_execution", 5),
            selected_types=d.get("selected_types") or ["flashcards", "simulations"],
            reference_ids=d.get("reference_ids") or [],
            topic_plan=d.get("topic_plan") or [],
        )
        _broadcast_cefr_content_updated("schedule_created", {"schedule_id": str(s.id)})
        return Response({"success": True, "data": {"id": str(s.id)}})


class CefrScheduleDetailView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["CEFR & Scheduler Admin"], request=CEFRScheduleSerializer)
    def put(self, request, schedule_id: str):
        ser = CEFRScheduleSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data

        s = CEFRSchedule.objects.filter(id=schedule_id).first()
        if not s:
            raise HttpError(404, "Agendamento não encontrado.")
        s.active = d.get("active", s.active)
        if "weekdays" in request.data and d.get("weekdays") is not None:
            s.weekdays = d["weekdays"]
        if "execution_time" in request.data:
            s.execution_time = d.get("execution_time") or s.execution_time
        if "weekly_frequency" in request.data:
            s.weekly_frequency = d.get("weekly_frequency", s.weekly_frequency)
        if "materials_per_execution" in request.data:
            s.materials_per_execution = d.get(
                "materials_per_execution", s.materials_per_execution
            )
        if "selected_types" in request.data and d.get("selected_types") is not None:
            s.selected_types = d["selected_types"]
        if "reference_ids" in request.data:
            s.reference_ids = d.get("reference_ids") or []
        if d.get("topic_plan") is not None:
            s.topic_plan = d["topic_plan"]
        s.save()
        _broadcast_cefr_content_updated("schedule_updated", {"schedule_id": str(s.id)})
        return Response({"success": True, "data": {"id": str(s.id)}})

    @extend_schema(tags=["CEFR & Scheduler Admin"])
    def delete(self, request, schedule_id: str):
        s = CEFRSchedule.objects.filter(id=schedule_id).first()
        if not s:
            raise HttpError(404, "Agendamento não encontrado.")
        s.delete()
        _broadcast_cefr_content_updated(
            "schedule_deleted", {"schedule_id": schedule_id}
        )
        return Response({"success": True, "message": "Schedule deleted successfully."})


class CefrScheduleRunNowView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["CEFR & Scheduler Admin"], request=None)
    def post(self, request, schedule_id: str):
        from ..services.cefr_generator import CEFRGeneratorService

        sched = CEFRSchedule.objects.filter(id=schedule_id).first()
        if not sched:
            raise HttpError(404, "Agendamento não encontrado.")
        res = CEFRGeneratorService.run_single_schedule(sched)
        _broadcast_cefr_content_updated(
            "schedule_executed", {"schedule_id": schedule_id}
        )
        return Response(res)


class CefrExtractTopicsView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["CEFR & Scheduler Admin"])
    def get(self, request):
        from ..services.cefr_generator import CEFRGeneratorService

        force_refresh = request.query_params.get("force", "false").lower() in (
            "true",
            "1",
        )
        all_ref_ids = _collect_reference_ids(request)
        require_selected = request.query_params.get(
            "require_selected", "false"
        ).lower() in (
            "true",
            "1",
        )
        if require_selected and not all_ref_ids:
            return Response({"success": True, "level": "", "topics": []})

        if all_ref_ids:
            res = CEFRGeneratorService.extract_topics_from_references(
                all_ref_ids, force_refresh=force_refresh
            )
            _invalidate_cefr_admin_caches()
            if res and isinstance(res.get("topics"), list):
                cleaned_set = set(all_ref_ids)
                res["topics"] = [
                    t
                    for t in res["topics"]
                    if not t.get("reference_id")
                    or str(t.get("reference_id")) in cleaned_set
                ]
                return Response(res)
            return Response({"success": True, "level": "", "topics": []})

        level = request.query_params.get("level") or "A1"
        refs = list(CEFRReference.objects.filter(cefr_level__iexact=level)[:3])
        if refs:
            res = CEFRGeneratorService.extract_topics_from_references(
                [str(r.id) for r in refs], force_refresh=force_refresh
            )
            _invalidate_cefr_admin_caches()
            if res and res.get("topics"):
                return Response(res)

        return Response(
            CEFRGeneratorService.extract_topics_from_references(
                [], fallback_level=level
            )
        )


class CefrExtractTopicsStreamView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["CEFR & Scheduler Admin"])
    def get(self, request):
        from ..services.cefr_generator import CEFRGeneratorService

        force_refresh = request.query_params.get("force", "false").lower() in (
            "true",
            "1",
        )
        all_ref_ids = _collect_reference_ids(request)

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
                            t
                            for t in topics
                            if not t.get("reference_id")
                            or str(t.get("reference_id")) in cleaned_set
                        ]
                    q.put(
                        {
                            "type": "done",
                            "success": True,
                            "level": (
                                res.get("level", "") if isinstance(res, dict) else ""
                            ),
                            "topics": topics,
                        }
                    )
                except Exception as exc:
                    q.put({"type": "error", "message": str(exc)})
                finally:
                    q.put(None)

            threading.Thread(target=worker, daemon=True).start()

            while True:
                try:
                    item = q.get(timeout=2.5)
                    if item is None:
                        break
                    yield f"data: {json.dumps(item, ensure_ascii=False)}\n\n"
                except queue.Empty:
                    yield f"data: {json.dumps({'type': 'ping'})}\n\n"

        response = StreamingHttpResponse(
            event_stream(), content_type="text/event-stream"
        )
        response["Cache-Control"] = "no-cache"
        response["X-Accel-Buffering"] = "no"
        return response


class CefrGenerateFlashcardsView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["CEFR & Scheduler Admin"], request=None)
    def post(self, request):
        from shared.colab_runner import ColabRunner
        from ..services.cefr_generator import CEFRGeneratorService

        body_data = request.data if isinstance(request.data, dict) else {}
        level = str(
            body_data.get("level") or request.query_params.get("level") or "A1"
        ).strip()
        topic = str(
            body_data.get("topic") or request.query_params.get("topic") or "General"
        ).strip()
        count = int(body_data.get("count") or request.query_params.get("count") or 5)
        title = body_data.get("title") or request.query_params.get("title")

        raw_refs = (
            body_data.get("reference_ids")
            or request.query_params.getlist("reference_ids")
            or request.query_params.get("reference_ids")
        )
        reference_ids = None
        if isinstance(raw_refs, list):
            reference_ids = (
                ",".join(str(r).strip() for r in raw_refs if str(r).strip()) or None
            )
        elif isinstance(raw_refs, str):
            reference_ids = raw_refs.strip() or None

        raw_items = body_data.get("items") or request.query_params.get("items")
        sub_items = []
        if isinstance(raw_items, list):
            sub_items = [str(i).strip() for i in raw_items if str(i).strip()]
        elif isinstance(raw_items, str) and raw_items.strip():
            sub_items = [i.strip() for i in raw_items.split(",") if i.strip()]

        topic_context = {"topic": topic, "items": sub_items} if sub_items else None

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
        return Response(
            {
                "success": True,
                "task_id": str(uuid.uuid4()),
                "cards_generated": len(cards),
                "colab_images_queued": colab_queued,
            }
        )


class CefrGenerateSimulationsView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["CEFR & Scheduler Admin"], request=None)
    def post(self, request):
        from ..services.cefr_generator import CEFRGeneratorService

        body_data = request.data if isinstance(request.data, dict) else {}
        level = str(
            body_data.get("level") or request.query_params.get("level") or "A1"
        ).strip()
        topic = str(
            body_data.get("topic") or request.query_params.get("topic") or "General"
        ).strip()
        count = int(body_data.get("count") or request.query_params.get("count") or 1)
        title = body_data.get("title") or request.query_params.get("title")

        raw_items = body_data.get("items") or request.query_params.get("items")
        sub_items = []
        if isinstance(raw_items, list):
            sub_items = [str(i).strip() for i in raw_items if str(i).strip()]
        elif isinstance(raw_items, str) and raw_items.strip():
            sub_items = [i.strip() for i in raw_items.split(",") if i.strip()]

        topic_context = {"topic": topic, "items": sub_items} if sub_items else None
        sims = CEFRGeneratorService.generate_simulations(
            level=level,
            topic=topic,
            count=count,
            title=title,
            topic_context=topic_context,
        )
        sim_id = str(sims[0].id) if sims else str(uuid.uuid4())
        _broadcast_cefr_content_updated(
            "simulations_generated",
            {"simulation_id": sim_id, "level": level, "topic": title or topic},
        )
        return Response(
            {"success": True, "task_id": str(uuid.uuid4()), "simulation_id": sim_id}
        )


class CefrUploadMaterialView(APIView):
    """
    Faz upload e indexação de referências didáticas (PDF, DOCX, TXT, MD).
    Endurecido contra path traversal (basename + verificação is_relative_to)
    e uploads ilimitados (teto de 50 MB por arquivo).
    """

    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]
    parser_classes = [MultiPartParser, FormParser]

    @extend_schema(tags=["CEFR & Scheduler Admin"], request=None)
    def post(self, request):
        import pypdf
        from psycopg2.extras import Json
        from shared.colab_runner import ColabRunner

        from ..services.assets import CloudinaryService
        from ..tasks import process_cefr_reference_task

        files = request.FILES.getlist("files") or request.FILES.getlist("file")
        if not files:
            raise HttpError(400, "Nenhum arquivo enviado.")

        level = request.query_params.get("level") or request.data.get("level") or None
        use_ocr = (
            parse_optional_bool(
                request.query_params.get("use_ocr")
                if "use_ocr" in request.query_params
                else request.data.get("use_ocr")
            )
            or False
        )

        results = []
        sync_ref_ids: List[str] = []
        colab_ready = ColabRunner.is_available()
        cefr_dir = (Path(settings.MEDIA_ROOT) / "cefr_references").resolve()

        for f in files:
            safe_name = _sanitize_cefr_filename(f.name)
            ext = os.path.splitext(safe_name)[1].lower()
            if ext not in ALLOWED_CEFR_EXTENSIONS:
                raise HttpError(
                    400,
                    f"Formato não permitido ({ext or 'sem extensão'}). Envie PDF, DOCX, DOC, TXT ou MD.",
                )

            content = f.read(MAX_CEFR_MATERIAL_BYTES + 1)
            if not content:
                raise HttpError(400, f"Arquivo '{safe_name}' está vazio.")
            if len(content) > MAX_CEFR_MATERIAL_BYTES:
                raise HttpError(
                    413,
                    f"Arquivo '{safe_name}' excede o limite de 50 MB.",
                )

            storage_url = CloudinaryService.upload_file(content, safe_name)
            ref_level = extract_cefr_level_from_filename(
                safe_name, fallback_level=level
            )

            full_text = ""
            page_count = 0
            is_pdf = ext == ".pdf"
            if is_pdf:
                try:
                    reader = pypdf.PdfReader(io.BytesIO(content))
                    page_count = len(reader.pages)
                    if not (
                        colab_ready
                        and (use_ocr or page_count > ColabRunner.cefr_min_pages())
                    ):
                        full_text = "\n".join(
                            p.extract_text() or "" for p in reader.pages
                        )
                except Exception as e:
                    logger.warning(f"Erro ao extrair PDF {safe_name}: {e}")
            else:
                try:
                    full_text = content.decode("utf-8", errors="ignore")
                except Exception:
                    pass

            avg_chars_per_page = (
                (len(full_text.strip()) / page_count) if page_count > 0 else 0.0
            )
            needs_colab_ocr = bool(
                is_pdf
                and colab_ready
                and (
                    use_ocr
                    or page_count > ColabRunner.cefr_min_pages()
                    or (
                        page_count > 0
                        and avg_chars_per_page < ColabRunner.cefr_min_chars_per_page()
                    )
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
                filename=safe_name,
                storage_url=storage_url,
                cefr_level=ref_level,
                file_type=ext.lstrip(".") or "pdf",
                file_size=len(content),
                chunks_indexed=len(chunks),
            )

            # Salva o arquivo original no volume persistente com checagem canônica anti path-traversal
            try:
                cefr_dir.mkdir(parents=True, exist_ok=True)
                local_ref_path = (cefr_dir / f"{ref_id}_{safe_name}").resolve()
                if not local_ref_path.is_relative_to(cefr_dir):
                    raise HttpError(400, "Nome de arquivo inválido.")
                local_ref_path.write_bytes(content)
            except HttpError:
                raise
            except Exception as write_err:
                logger.warning(
                    f"Erro ao salvar arquivo CEFR no volume local: {write_err}"
                )

            if needs_colab_ocr:
                try:
                    cache.set(
                        f"cefr:ref_processing:{ref.id}", "processing", timeout=1800
                    )
                except Exception:
                    pass
                try:
                    process_cefr_reference_task.delay(str(ref.id), force_colab=True)
                except Exception as q_err:
                    logger.warning(
                        f"[CEFR Upload] Broker Celery indisponível ({q_err}); usando thread local."
                    )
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
                    logger.warning(
                        f"Erro ao salvar chunks de {safe_name} em cefr_documents: {e}"
                    )
                sync_ref_ids.append(str(ref.id))

            results.append(
                {
                    "filename": safe_name,
                    "success": True,
                    "id": str(ref.id),
                    "url": storage_url,
                    "cefr_level": ref.cefr_level,
                    "chunks_indexed": len(chunks),
                    "processing_status": "processing" if needs_colab_ocr else "ready",
                }
            )

        try:
            from ..services.cefr_generator import CEFRGeneratorService

            def _prewarm_topics():
                try:
                    CEFRGeneratorService.extract_topics_from_references(sync_ref_ids)
                    _invalidate_cefr_admin_caches()
                except Exception as exc:
                    logger.warning(
                        f"[CEFR Upload] Erro ao pré-cachear tópicos em background: {exc}"
                    )

            if sync_ref_ids:
                threading.Thread(target=_prewarm_topics, daemon=True).start()
        except Exception:
            pass

        _broadcast_cefr_content_updated("references_uploaded", {"count": len(results)})
        return Response({"success": True, "results": results})


class CefrEmbeddingsStatusView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["CEFR & Scheduler Admin"])
    def get(self, request):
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

        return Response(
            {
                "total_chunks": total_chunks,
                "with_embedding": with_embedding,
                "semantic_chunks": semantic_chunks,
                "missing_semantic": max(0, total_chunks - semantic_chunks),
                "model": target_model,
                "colab_enabled": ColabRunner.is_available(),
            }
        )


class CefrReindexEmbeddingsView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(
        tags=["CEFR & Scheduler Admin"], request=ColabReindexEmbeddingsPayloadSerializer
    )
    def post(self, request):
        from ..tasks import reindex_cefr_embeddings_task

        ser = ColabReindexEmbeddingsPayloadSerializer(data=request.data or {})
        ser.is_valid(raise_exception=True)
        only_missing = bool(ser.validated_data.get("only_missing", False))
        reference_id = ser.validated_data.get("reference_id") or None
        dispatched_via = "celery"

        try:
            reindex_cefr_embeddings_task.delay(
                only_missing=only_missing, reference_id=reference_id
            )
        except Exception as q_err:
            logger.warning(
                f"[CEFR Embed] Broker Celery indisponível ({q_err}); usando thread local."
            )
            dispatched_via = "thread"
            threading.Thread(
                target=reindex_cefr_embeddings_task,
                kwargs={"only_missing": only_missing, "reference_id": reference_id},
                daemon=True,
            ).start()

        return Response(
            {
                "success": True,
                "dispatched_via": dispatched_via,
                "message": "Reindexação semântica iniciada em background (Colab GPU T4).",
            }
        )


class CefrGenerateFlashcardImagesColabView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(
        tags=["CEFR & Scheduler Admin"], request=ColabFlashcardImagesPayloadSerializer
    )
    def post(self, request):
        from shared.colab_runner import ColabRunner
        from ..tasks import generate_flashcard_images_colab_task

        ser = ColabFlashcardImagesPayloadSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        payload = ser.validated_data

        if not ColabRunner.is_available():
            raise HttpError(
                503,
                "Google Colab CLI não está ativo no servidor. Ative COLAB_CLI_ENABLED=true na VPS.",
            )

        target_ids: list[str] = []
        if payload.get("card_ids"):
            target_ids.extend(str(cid) for cid in payload["card_ids"] if cid)

        if payload.get("groups"):
            for grp in payload["groups"]:
                lvl = str(grp.get("level") or "").strip().upper()
                top = str(grp.get("topic") or "").strip()
                if lvl and top:
                    qs = Flashcard.objects.filter(level__iexact=lvl, topic=top)
                    target_ids.extend(
                        str(cid) for cid in qs.values_list("id", flat=True)
                    )

        if payload.get("level") and payload.get("topic"):
            qs = Flashcard.objects.filter(
                level__iexact=payload["level"].strip().upper(),
                topic=payload["topic"].strip(),
            )
            target_ids.extend(str(cid) for cid in qs.values_list("id", flat=True))

        dedup_ids = list(dict.fromkeys(target_ids))
        if not dedup_ids:
            raise HttpError(
                400, "Selecione ao menos 1 flashcard ou baralho para gerar imagens."
            )

        capped_ids = dedup_ids[:40]
        dispatched_via = "celery"
        try:
            generate_flashcard_images_colab_task.delay(
                card_ids=capped_ids,
                overwrite=bool(payload.get("overwrite", True)),
            )
        except Exception as q_err:
            logger.warning(
                f"[Colab Flashcard Img] Broker Celery indisponível ({q_err}); usando thread local."
            )
            dispatched_via = "thread"
            threading.Thread(
                target=generate_flashcard_images_colab_task,
                kwargs={
                    "card_ids": capped_ids,
                    "overwrite": bool(payload.get("overwrite", True)),
                },
                daemon=True,
            ).start()

        return Response(
            {
                "success": True,
                "queued_cards": len(capped_ids),
                "dispatched_via": dispatched_via,
                "message": f"Geração em lote de {len(capped_ids)} imagem(ns) iniciada no Colab GPU T4.",
            }
        )


class CefrFlashcardGroupView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    def _toggle_publish(self, request):
        body_data = request.data if isinstance(request.data, dict) else {}
        eff_level = str(
            request.query_params.get("level")
            if "level" in request.query_params
            else body_data.get("level", "")
        ).strip()
        eff_topic = str(
            request.query_params.get("topic")
            if "topic" in request.query_params
            else body_data.get("topic", "")
        ).strip()
        q_pub = parse_optional_bool(request.query_params.get("is_published"))
        eff_pub = (
            q_pub if q_pub is not None else bool(body_data.get("is_published", False))
        )

        q_curr = parse_optional_bool(request.query_params.get("current_is_published"))
        eff_curr = (
            q_curr
            if q_curr is not None
            else body_data.get("current_is_published", None)
        )

        qs = Flashcard.objects.filter(level__iexact=eff_level)
        if eff_topic.lower() in ("general", "general practice", "general vocabulary"):
            qs = qs.filter(
                Q(topic__iexact=eff_topic) | Q(topic__isnull=True) | Q(topic="")
            )
        else:
            qs = qs.filter(topic__iexact=eff_topic)

        if eff_curr is not None:
            qs = qs.filter(is_published=bool(eff_curr))

        updated = qs.update(is_published=bool(eff_pub))
        _broadcast_cefr_content_updated(
            "flashcard_group_updated",
            {"topic": eff_topic, "level": eff_level, "is_published": bool(eff_pub)},
        )
        return Response({"success": True, "updated": updated})

    @extend_schema(tags=["CEFR & Scheduler Admin"], request=None)
    def put(self, request):
        return self._toggle_publish(request)

    @extend_schema(tags=["CEFR & Scheduler Admin"], request=None)
    def patch(self, request):
        return self._toggle_publish(request)

    @extend_schema(tags=["CEFR & Scheduler Admin"], request=None)
    def post(self, request):
        return self._toggle_publish(request)

    @extend_schema(tags=["CEFR & Scheduler Admin"])
    def delete(self, request):
        body_data = request.data if isinstance(request.data, dict) else {}
        eff_level = str(
            request.query_params.get("level")
            if "level" in request.query_params
            else body_data.get("level", "")
        ).strip()
        eff_topic = str(
            request.query_params.get("topic")
            if "topic" in request.query_params
            else body_data.get("topic", "")
        ).strip()
        q_curr = parse_optional_bool(request.query_params.get("current_is_published"))
        eff_curr = (
            q_curr
            if q_curr is not None
            else body_data.get("current_is_published", None)
        )

        qs = Flashcard.objects.filter(level__iexact=eff_level)
        if eff_topic.lower() in ("general", "general practice", "general vocabulary"):
            qs = qs.filter(
                Q(topic__iexact=eff_topic) | Q(topic__isnull=True) | Q(topic="")
            )
        else:
            qs = qs.filter(topic__iexact=eff_topic)

        if eff_curr is not None:
            qs = qs.filter(is_published=bool(eff_curr))

        qs.delete()
        _broadcast_cefr_content_updated(
            "flashcard_group_deleted", {"topic": eff_topic, "level": eff_level}
        )
        return Response({"success": True, "message": f"Deleted group {eff_topic}"})


class CefrFlashcardGroupSaveView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    def _save(self, request):
        ser = CEFRFlashcardGroupSaveSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        body = ser.validated_data

        old_qs = Flashcard.objects.filter(level__iexact=body["old_level"])
        if body["old_topic"].strip().lower() in (
            "general",
            "general practice",
            "general vocabulary",
        ):
            old_qs = old_qs.filter(
                Q(topic__iexact=body["old_topic"]) | Q(topic__isnull=True) | Q(topic="")
            )
        else:
            old_qs = old_qs.filter(topic__iexact=body["old_topic"])

        if body.get("old_is_published") is not None:
            old_qs = old_qs.filter(is_published=body["old_is_published"])

        old_qs.delete()

        raw_cards = (
            body["flashcards"]
            if body.get("flashcards") is not None
            else (body.get("cards") or [])
        )
        default_pub = (
            body["is_published"] if body.get("is_published") is not None else False
        )
        inserted = []
        has_published = False
        new_level = body["new_level"].upper()
        new_topic = body["new_topic"]

        for card in raw_cards:
            is_pub = bool(card.get("is_published", default_pub))
            if is_pub:
                has_published = True
            card_front = str(card.get("front", "") or "").strip()
            if not card_front:
                continue

            fc = Flashcard.objects.create(
                id=uuid.uuid4(),
                level=new_level,
                topic=new_topic,
                front=card_front,
                back=str(card.get("back", "") or "").strip(),
                explanation=str(card.get("explanation", "") or "").strip(),
                image_url=str(card.get("image_url", "") or "").strip(),
                options=(
                    card.get("options") if isinstance(card.get("options"), list) else []
                ),
                is_published=is_pub,
            )
            inserted.append(str(fc.id))

        if has_published:
            try:
                from apps.notifications.services import NotificationDispatcher

                NotificationDispatcher.notify_students_for_activity(
                    activity_type="Flashcards CEFR",
                    title=new_topic,
                    levels=new_level,
                    is_published=True,
                    url="/activities",
                )
            except Exception as exc:
                logger.warning(
                    f"[CEFR Admin] Erro ao notificar alunos de flashcards: {exc}"
                )

        try:
            from shared.hermes_autonomous_reviewer import ManualEditTracker

            ManualEditTracker.mark_cefr_flashcard_group_manual(
                level=new_level,
                topic=new_topic,
                edited_by=getattr(request.user, "username", "staff"),
                card_ids=inserted,
            )
        except Exception:
            pass

        _broadcast_cefr_content_updated(
            "flashcard_group_saved", {"topic": new_topic, "level": new_level}
        )
        return Response({"success": True, "inserted": len(inserted)})

    @extend_schema(
        tags=["CEFR & Scheduler Admin"], request=CEFRFlashcardGroupSaveSerializer
    )
    def post(self, request):
        return self._save(request)

    @extend_schema(
        tags=["CEFR & Scheduler Admin"], request=CEFRFlashcardGroupSaveSerializer
    )
    def put(self, request):
        return self._save(request)


class CefrSingleFlashcardDetailView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    def _update(self, request, card_id: str):
        fc = Flashcard.objects.filter(id=card_id).first()
        if not fc:
            raise HttpError(404, "Flashcard não encontrado.")

        ser = CEFRSingleFlashcardUpdateSerializer(data=request.data or {})
        ser.is_valid(raise_exception=True)
        data = ser.validated_data

        content_edited = any(
            k in data and data[k] is not None
            for k in (
                "front",
                "back",
                "image_url",
                "topic",
                "level",
                "explanation",
                "options",
            )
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
        if "explanation" in data and data["explanation"] is not None:
            fc.explanation = str(data["explanation"]).strip()
        if "options" in data and isinstance(data["options"], list):
            fc.options = data["options"]
        fc.save()

        if content_edited:
            try:
                from shared.hermes_autonomous_reviewer import ManualEditTracker

                ManualEditTracker.mark_manual_edit(
                    "cefr_flashcard",
                    str(fc.id),
                    edited_by=getattr(request.user, "username", "staff"),
                    note="Manual card update in CEFR curator",
                )
            except Exception:
                pass

        _broadcast_cefr_content_updated(
            "flashcard_updated", {"id": str(fc.id), "is_published": fc.is_published}
        )
        return Response(
            {"success": True, "id": str(fc.id), "is_published": fc.is_published}
        )

    @extend_schema(
        tags=["CEFR & Scheduler Admin"], request=CEFRSingleFlashcardUpdateSerializer
    )
    def put(self, request, card_id: str):
        return self._update(request, card_id)

    @extend_schema(
        tags=["CEFR & Scheduler Admin"], request=CEFRSingleFlashcardUpdateSerializer
    )
    def patch(self, request, card_id: str):
        return self._update(request, card_id)

    @extend_schema(
        tags=["CEFR & Scheduler Admin"], request=CEFRSingleFlashcardUpdateSerializer
    )
    def post(self, request, card_id: str):
        return self._update(request, card_id)

    @extend_schema(tags=["CEFR & Scheduler Admin"])
    def delete(self, request, card_id: str):
        Flashcard.objects.filter(id=card_id).delete()
        _broadcast_cefr_content_updated("flashcard_deleted", {"id": card_id})
        return Response({"success": True, "deleted": card_id})


class CefrSimulationDetailView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["CEFR & Scheduler Admin"], request=None)
    def put(self, request, sim_id: str):
        payload = request.data if isinstance(request.data, dict) else {}
        clean_id = sim_id.replace("cefr_sim_", "")
        cs = CEFRSimulation.objects.filter(id=clean_id).first()
        if not cs:
            raise HttpError(404, "Simulação não encontrada.")
        was_published = cs.is_published
        sim_content_edited = any(
            k in payload
            for k in (
                "level",
                "difficulty",
                "topic",
                "name",
                "scenario",
                "description",
                "goal",
                "roles",
            )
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
                    edited_by=getattr(request.user, "username", "staff"),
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
                logger.warning(
                    f"[CEFR Admin] Erro ao notificar alunos de simulação: {exc}"
                )

        _broadcast_cefr_content_updated(
            "simulation_updated", {"id": str(cs.id), "is_published": cs.is_published}
        )
        return Response(
            {"success": True, "data": {"id": str(cs.id), "level": cs.level}}
        )

    @extend_schema(tags=["CEFR & Scheduler Admin"])
    def delete(self, request, sim_id: str):
        clean_id = sim_id.replace("cefr_sim_", "")
        CEFRSimulation.objects.filter(id=clean_id).delete()
        _broadcast_cefr_content_updated("simulation_deleted", {"id": clean_id})
        return Response(
            {"success": True, "message": "Simulation deleted successfully."}
        )


class CefrImageResolveView(APIView):
    authentication_classes = [OptionalJWTAuthentication]
    permission_classes = [AllowAny]

    @extend_schema(tags=["CEFR Images"])
    def get(self, request):
        from ..services.image_resolver import ImageResolverService

        term = request.query_params.get("query") or "study"
        url = ImageResolverService.resolve_image(term)
        return Response({"success": True, "query": term, "url": url, "image_url": url})


class CefrImageResolveBatchView(APIView):
    authentication_classes = [OptionalJWTAuthentication]
    permission_classes = [AllowAny]

    def _resolve(self, request):
        from ..services.image_resolver import ImageResolverService

        payload = request.data if isinstance(request.data, dict) else {}
        terms = payload.get("terms", [])
        results = ImageResolverService.resolve_batch(terms)
        return Response({"success": True, "results": results})

    @extend_schema(tags=["CEFR Images"])
    def get(self, request):
        return self._resolve(request)

    @extend_schema(tags=["CEFR Images"], request=None)
    def post(self, request):
        return self._resolve(request)
