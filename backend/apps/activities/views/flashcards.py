import logging
import uuid

from django.db.models import Q
from django.utils import timezone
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
from shared.activity_targeting import is_activity_visible_to_user
from shared.app_config import is_staff_user
from shared.exceptions import DomainHttpError as HttpError
from shared.text_utils import is_cefr_allowed_for_user

from ..models import (
    Flashcard,
    PronunciationHistory,
    UserFlashcardProgress,
    UserVocabulary,
)
from ..serializers import (
    ColabCustomImagePayloadSerializer,
    FlashcardProgressInputSerializer,
    FlashcardReviewInputSerializer,
    GenerateAiImagePayloadSerializer,
    UploadImageUrlPayloadSerializer,
)
from ..services import FlashcardService
from ..services.assets import MAX_VIDEO_BYTES
from ._utils import optional_user

logger = logging.getLogger(__name__)


class MyFlashcardsView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(tags=["Activities & Learning"])
    def get(self, request):
        level = request.query_params.get("level") or "all"
        decks = FlashcardService.get_my_decks(level)
        filtered = [
            d
            for d in decks
            if is_cefr_allowed_for_user(request.user, d.get("level"), d.get("levels"))
            and is_activity_visible_to_user(request.user, d.get("target_students"))
        ]
        return Response(filtered)


class FridayReviewView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(tags=["Activities & Learning"])
    def get(self, request):
        return Response(FlashcardService.get_friday_review(request.user.username))


class FlashcardProgressView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=["Activities & Learning"], request=FlashcardProgressInputSerializer
    )
    def post(self, request):
        ser = FlashcardProgressInputSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        return Response(
            FlashcardService.save_flashcard_progress(
                request.user.username, ser.validated_data
            )
        )


class FlashcardDeckDetailView(APIView):
    authentication_classes = [OptionalJWTAuthentication]
    permission_classes = [AllowAny]

    @extend_schema(tags=["Activities & Learning"])
    def get(self, request, deck_id: str):
        user = optional_user(request)
        allow_draft = bool(user and is_staff_user(user))
        deck = FlashcardService.get_deck_details(deck_id, allow_draft=allow_draft)
        if not is_cefr_allowed_for_user(user, deck.get("level"), deck.get("levels")):
            raise HttpError(
                403, "Este deck pertence a um nível acima do seu nível atual."
            )
        if not is_activity_visible_to_user(user, deck.get("target_students")):
            raise HttpError(
                403, "Este baralho personalizado é exclusivo para outro(s) aluno(s)."
            )
        return Response(deck)


class ModuleDeckDetailView(APIView):
    authentication_classes = [OptionalJWTAuthentication]
    permission_classes = [AllowAny]

    @extend_schema(tags=["Activities & Learning"])
    def get(self, request, module_id: str):
        user = optional_user(request)
        allow_draft = bool(user and is_staff_user(user))
        deck = FlashcardService.get_deck_details(module_id, allow_draft=allow_draft)
        if not is_cefr_allowed_for_user(user, deck.get("level"), deck.get("levels")):
            raise HttpError(
                403, "Este módulo pertence a um nível acima do seu nível atual."
            )
        if not is_activity_visible_to_user(user, deck.get("target_students")):
            raise HttpError(
                403, "Este módulo personalizado é exclusivo para outro(s) aluno(s)."
            )
        return Response(deck)


class ModulesListView(APIView):
    authentication_classes = [OptionalJWTAuthentication]
    permission_classes = [AllowAny]

    @extend_schema(tags=["Activities & Learning"])
    def get(self, request):
        level = request.query_params.get("level") or "all"
        user = optional_user(request)
        decks = FlashcardService.get_my_decks(level)
        filtered = [
            d
            for d in decks
            if is_cefr_allowed_for_user(user, d.get("level"), d.get("levels"))
            and is_activity_visible_to_user(user, d.get("target_students"))
        ]
        return Response(filtered)


class FlashcardReviewView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=["Activities & Learning"], request=FlashcardReviewInputSerializer
    )
    def post(self, request):
        ser = FlashcardReviewInputSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        return Response(
            {
                "success": True,
                "next_review_days": 1,
                "xp_earned": 10,
                "total_xp": int(getattr(request.user, "total_xp", 0) or 0),
            }
        )


class SmartDailyReviewView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(tags=["Activities & Learning"])
    def get(self, request):
        user = request.user
        username = user.username
        user_id_str = str(user.id)
        now = timezone.now()
        try:
            limit = int(request.query_params.get("limit", 10) or 10)
        except (TypeError, ValueError):
            limit = 10
        cap = max(3, min(20, limit))

        items: list[dict] = []
        counts = {"flashcards": 0, "pronunciation": 0, "vocabulary": 0}

        # 1. Flashcards vencidos ou difíceis (até 4 itens)
        try:
            due_prog = list(
                UserFlashcardProgress.objects.filter(
                    Q(user_id=user_id_str) | Q(user_id=username)
                )
                .filter(
                    Q(next_review_date__lte=now)
                    | Q(status__in=["wrong", "hard", "again", "review"])
                )
                .order_by("next_review_date", "-reviewed_at")[:4]
            )
            fc_ids = [p.flashcard_id for p in due_prog if p.flashcard_id]
            fc_map = {}
            if fc_ids:
                valid_uuids = []
                for fid in fc_ids:
                    try:
                        valid_uuids.append(uuid.UUID(str(fid)))
                    except (ValueError, TypeError):
                        pass
                if valid_uuids:
                    for fc in Flashcard.objects.filter(id__in=valid_uuids):
                        fc_map[str(fc.id)] = fc
            seen_fc_prompts: set[str] = set()
            for p in due_prog:
                if counts["flashcards"] >= 4:
                    break
                reason = (
                    "Due for spaced repetition"
                    if p.next_review_date and p.next_review_date <= now
                    else "Needs reinforcement"
                )
                fc = fc_map.get(str(p.flashcard_id))
                if fc:
                    p_key = (fc.front or "").strip().lower()
                    if p_key and p_key not in seen_fc_prompts:
                        seen_fc_prompts.add(p_key)
                        items.append(
                            {
                                "id": f"fc:{fc.id}",
                                "source": "flashcard",
                                "prompt": fc.front,
                                "answer": fc.back or fc.explanation or "",
                                "image_url": fc.image_url or "",
                                "level": fc.level,
                                "topic": fc.topic or "Vocabulary",
                                "reason": reason,
                            }
                        )
                        counts["flashcards"] += 1
                    continue

                try:
                    deck = FlashcardService.get_deck_details(str(p.flashcard_id))
                    for card in deck.get("flashcards") or []:
                        if counts["flashcards"] >= 4:
                            break
                        front_txt = str(card.get("front") or "").strip()
                        p_key = front_txt.lower()
                        if not front_txt or p_key in seen_fc_prompts:
                            continue
                        seen_fc_prompts.add(p_key)
                        items.append(
                            {
                                "id": f"fc:{card.get('id') or p.flashcard_id}",
                                "source": "flashcard",
                                "prompt": front_txt,
                                "answer": card.get("back")
                                or card.get("explanation")
                                or "",
                                "image_url": card.get("image_url") or "",
                                "level": deck.get("level") or "A1",
                                "topic": deck.get("title") or "Vocabulary",
                                "reason": reason,
                            }
                        )
                        counts["flashcards"] += 1
                except Exception:
                    continue
        except Exception as exc:
            logger.debug(f"[DailyReview] Falha ao buscar flashcards: {exc}")

        # 2. Pronúncias recentes abaixo de 80% (até 3 itens)
        try:
            seen_phrases: set[str] = set()
            low_pron = (
                PronunciationHistory.objects.filter(username=username, score__lt=80.0)
                .only(
                    "id", "target_phrase", "score", "feedback", "accent", "created_at"
                )
                .order_by("score", "-created_at")[:12]
            )
            for pr in low_pron:
                phrase = (pr.target_phrase or "").strip()
                key = phrase.lower()
                if not phrase or key in seen_phrases:
                    continue
                seen_phrases.add(key)
                items.append(
                    {
                        "id": f"pron:{pr.id}",
                        "source": "pronunciation",
                        "prompt": phrase,
                        "score": round(float(pr.score or 0.0), 1),
                        "accent": pr.accent or "en-US",
                        "tip": (pr.feedback or "")[:200],
                        "reason": f"Last pronunciation score: {round(float(pr.score or 0.0))}%",
                    }
                )
                counts["pronunciation"] += 1
                if counts["pronunciation"] >= 3:
                    break
        except Exception as exc:
            logger.debug(f"[DailyReview] Falha ao buscar pronúncias: {exc}")

        # 3. Vocabulário salvo pelo aluno (completa até cap)
        remaining = max(0, cap - len(items))
        if remaining > 0:
            try:
                vocab_qs = (
                    UserVocabulary.objects.filter(username=username)
                    .filter(
                        Q(next_review__isnull=True)
                        | Q(next_review__lte=now)
                        | Q(last_score__lt=4)
                    )
                    .order_by("last_score", "next_review", "-created_at")[:remaining]
                )
                for v in vocab_qs:
                    items.append(
                        {
                            "id": f"vocab:{v.id}",
                            "source": "vocabulary",
                            "prompt": v.word,
                            "answer": v.definition or "",
                            "example": v.example_sentence or "",
                            "last_score": int(v.last_score or 0),
                            "reason": "Saved vocabulary review",
                        }
                    )
                    counts["vocabulary"] += 1
            except Exception as exc:
                logger.debug(f"[DailyReview] Falha ao buscar vocabulário: {exc}")

        return Response(
            {
                "estimated_minutes": 5 if items else 0,
                "total_items": len(items),
                "counts_by_source": counts,
                "items": items[:cap],
            }
        )


class FlashcardAssetUploadView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]
    parser_classes = [MultiPartParser, FormParser]

    @extend_schema(tags=["Flashcard Assets"], request=None)
    def post(self, request):
        uploaded = request.FILES.get("file")
        if not uploaded:
            raise HttpError(400, "Arquivo não fornecido.")
        from ..services.assets import FlashcardMediaService

        # Leitura limitada ao teto máximo + 1 byte para evitar exaustão de memória
        content = uploaded.read(MAX_VIDEO_BYTES + 1)
        if len(content) > MAX_VIDEO_BYTES:
            raise HttpError(413, "Arquivo excede o limite máximo permitido (80 MB).")
        try:
            res = FlashcardMediaService.save_media(
                content,
                filename=uploaded.name or "media",
                content_type=getattr(uploaded, "content_type", "") or "",
                request=request,
            )
            return Response(res)
        except ValueError as err:
            raise HttpError(400, str(err))


class FlashcardAssetColabEnqueueView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Flashcard Assets"], request=ColabCustomImagePayloadSerializer)
    def post(self, request):
        ser = ColabCustomImagePayloadSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        payload = ser.validated_data

        from shared.colab_runner import ColabRunner
        from ..tasks import (
            _set_colab_fc_job_state,
            generate_custom_flashcard_images_colab_task,
        )

        if not ColabRunner.is_available():
            raise HttpError(
                503,
                "Google Colab CLI não está ativo no servidor. Ative COLAB_CLI_ENABLED=true na VPS.",
            )

        items_list: list[dict] = []
        raw_items = payload.get("items") or []
        if raw_items:
            for idx, it in enumerate(raw_items[:40]):
                if not (it.get("prompt") or it.get("front")):
                    continue
                items_list.append(
                    {
                        "key": str(it.get("key") if it.get("key") is not None else idx),
                        "prompt": (it.get("prompt") or "").strip(),
                        "front": (it.get("front") or "").strip(),
                        "back": (it.get("back") or "").strip(),
                        "topic": (it.get("topic") or "").strip(),
                        "card_id": (it.get("card_id") or "").strip(),
                    }
                )
        elif payload.get("prompt") or payload.get("front"):
            items_list.append(
                {
                    "key": "0",
                    "prompt": (payload.get("prompt") or "").strip(),
                    "front": (payload.get("front") or "").strip(),
                    "back": (payload.get("back") or "").strip(),
                    "topic": (payload.get("topic") or "").strip(),
                    "card_id": (payload.get("card_id") or "").strip(),
                }
            )

        if not items_list:
            raise HttpError(400, "Informe o prompt ou o texto da frente do card.")

        job_id = uuid.uuid4().hex
        _set_colab_fc_job_state(
            job_id,
            {"status": "processing", "total": len(items_list), "results": {}},
            timeout=1800,
        )

        module_id_clean = (payload.get("module_id") or "").strip() or None
        dispatched_via = "celery"
        try:
            generate_custom_flashcard_images_colab_task.delay(
                job_id=job_id, items=items_list, module_id=module_id_clean
            )
        except Exception as q_err:
            logger.warning(
                f"[Colab Manual Img] Broker Celery indisponível ({q_err}); usando thread local."
            )
            import threading

            dispatched_via = "thread"
            threading.Thread(
                target=generate_custom_flashcard_images_colab_task,
                kwargs={
                    "job_id": job_id,
                    "items": items_list,
                    "module_id": module_id_clean,
                },
                daemon=True,
            ).start()

        return Response(
            {
                "success": True,
                "job_id": job_id,
                "status": "processing",
                "total": len(items_list),
                "dispatched_via": dispatched_via,
            }
        )


class FlashcardAssetColabStatusView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Flashcard Assets"])
    def get(self, request, job_id: str):
        from ..tasks import _get_colab_fc_job_state

        data = _get_colab_fc_job_state(job_id)
        if not isinstance(data, dict):
            raise HttpError(404, "Job de geração de imagem não encontrado ou expirado.")
        return Response(data)


class FlashcardAssetUploadFromUrlView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Flashcard Assets"], request=UploadImageUrlPayloadSerializer)
    def post(self, request):
        ser = UploadImageUrlPayloadSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        image_url = (ser.validated_data.get("url") or "").strip()
        if not image_url:
            raise HttpError(400, "URL é obrigatória.")

        from ..services.assets import CloudinaryService

        try:
            url = CloudinaryService.upload_from_url(image_url)
            return Response({"url": url or image_url})
        except Exception as e:
            logger.warning(
                f"[Cloudinary] Falha ao persistir imagem externa '{image_url}': {e}. Usando URL original."
            )
            return Response({"url": image_url})


class FlashcardAssetAiImageView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Flashcard Assets"], request=GenerateAiImagePayloadSerializer)
    def post(self, request):
        ser = GenerateAiImagePayloadSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        payload = ser.validated_data

        from ..services.image_resolver import ImageResolverService

        prompt = (payload.get("prompt") or "").strip()
        front = (payload.get("front") or "").strip()
        back = (payload.get("back") or "").strip()
        topic = (payload.get("topic") or "").strip() or None
        explanation = (payload.get("explanation") or "").strip() or None

        term = front or prompt
        if not term:
            raise HttpError(400, "Termo ou prompt é obrigatório.")

        clean_lower = f"{term} {back} {topic or ''}".lower()
        is_diet_or_food = any(
            k in clean_lower
            for k in [
                "diet",
                "food",
                "nutrition",
                "salad",
                "meal",
                "eating",
                "fruit",
                "vegetable",
                "snack",
            ]
        )

        if is_diet_or_food:
            visual_prompt = (
                f"A realistic, appetizing, educational photograph of {term} with fresh healthy food, "
                f"salad, fruits and vegetables on a wooden kitchen table, bright natural sunlight, "
                f"clean background, strictly NO stethoscope, NO doctor, NO hospital, NO medicine, NO medical equipment, NO text"
            )
        elif back and len(back) > 5:
            visual_prompt = (
                f"A clear, realistic educational photography illustrating {term} ({back}), "
                f"bright natural lighting, highly pedagogical, clean background, strictly NO visible text, NO letters, NO words"
            )
        else:
            visual_prompt = (
                f"A clear, realistic educational photography illustrating {term}, "
                f"bright natural lighting, highly pedagogical, clean background, strictly NO visible text, NO letters, NO words"
            )

        url = ImageResolverService.generate_flux_image(
            term, topic=topic, visual_prompt=visual_prompt
        )
        if not url:
            url = ImageResolverService.resolve_image(
                term=term,
                topic=topic,
                search_query=term if is_diet_or_food else None,
                visual_prompt=visual_prompt,
                explanation=explanation or back,
            )
        return Response({"url": url})
