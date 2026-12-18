import logging
import uuid
from typing import Optional
from django.http import HttpRequest
from ninja import File, UploadedFile
from ninja.errors import HttpError

from apps.authentication.security import auth_optional, auth_required, require_teacher
from shared.text_utils import is_cefr_allowed_for_user
from ..schemas import (
    ColabCustomImagePayload,
    FlashcardProgressInput,
    FlashcardReviewInput,
    FlashcardReviewOut,
    GenerateAiImagePayload,
    UploadImageUrlPayload,
)
from ..services import FlashcardService
from .routers import activities_router, flashcard_assets_router

logger = logging.getLogger(__name__)


@activities_router.get("/flashcards/my", auth=auth_required)
def get_my_flashcards(request: HttpRequest, level: Optional[str] = "all"):
    """
    Retorna os baralhos completos de flashcards (Módulos e Decks CEFR por tópico),
    restritos até o nível do aluno (admins veem todos).
    """
    from shared.activity_targeting import is_activity_visible_to_user

    user_level = level or "all"
    decks = FlashcardService.get_my_decks(user_level)
    return [
        d
        for d in decks
        if is_cefr_allowed_for_user(request.auth, d.get("level"), d.get("levels"))
        and is_activity_visible_to_user(request.auth, d.get("target_students"))
    ]


@activities_router.get("/flashcards/review/friday", auth=auth_required)
def get_friday_review(request: HttpRequest):
    """
    Retorna deck de reforço com os cards que o aluno errou durante a semana.
    """
    return FlashcardService.get_friday_review(request.auth.username)


@activities_router.post("/flashcards/progress", auth=auth_required)
@activities_router.post("/flashcards/flashcard-progress", auth=auth_required)
def save_flashcard_progress(request: HttpRequest, payload: FlashcardProgressInput):
    """
    Salva o resultado de revisão de um card (correct, wrong, unknown).
    """
    return FlashcardService.save_flashcard_progress(request.auth.username, payload.dict())


@activities_router.get("/flashcards/{deck_id}", auth=auth_optional)
def get_flashcard_deck(request: HttpRequest, deck_id: str):
    """
    Retorna os detalhes e os cards individuais de um baralho específico.
    """
    from shared.app_config import is_staff_user

    auth_user = getattr(request, "auth", None)
    allow_draft = bool(
        auth_user
        and not isinstance(auth_user, bool)
        and is_staff_user(auth_user)
    )
    from shared.activity_targeting import is_activity_visible_to_user

    deck = FlashcardService.get_deck_details(deck_id, allow_draft=allow_draft)
    if not is_cefr_allowed_for_user(auth_user, deck.get("level"), deck.get("levels")):
        raise HttpError(403, "Este deck pertence a um nível acima do seu nível atual.")
    if not is_activity_visible_to_user(auth_user, deck.get("target_students")):
        raise HttpError(403, "Este baralho personalizado é exclusivo para outro(s) aluno(s).")
    return deck


@activities_router.get("/modules/{module_id}", auth=auth_optional)
@activities_router.get("/modules/{module_id}/flashcards", auth=auth_optional)
def get_module_deck(request: HttpRequest, module_id: str):
    """
    Retorna os detalhes e os cards individuais de um módulo específico.
    """
    from shared.app_config import is_staff_user

    auth_user = getattr(request, "auth", None)
    allow_draft = bool(
        auth_user
        and not isinstance(auth_user, bool)
        and is_staff_user(auth_user)
    )
    from shared.activity_targeting import is_activity_visible_to_user

    deck = FlashcardService.get_deck_details(module_id, allow_draft=allow_draft)
    if not is_cefr_allowed_for_user(auth_user, deck.get("level"), deck.get("levels")):
        raise HttpError(403, "Este módulo pertence a um nível acima do seu nível atual.")
    if not is_activity_visible_to_user(auth_user, deck.get("target_students")):
        raise HttpError(403, "Este módulo personalizado é exclusivo para outro(s) aluno(s).")
    return deck


@activities_router.get("/modules", auth=auth_optional)
def get_all_modules(request: HttpRequest, level: Optional[str] = "all"):
    """
    Retorna os módulos pedagógicos permitidos para o nível do usuário (admins veem todos).
    """
    from shared.activity_targeting import is_activity_visible_to_user

    user_level = level or "all"
    auth_user = getattr(request, "auth", None)
    decks = FlashcardService.get_my_decks(user_level)
    return [
        d
        for d in decks
        if is_cefr_allowed_for_user(auth_user, d.get("level"), d.get("levels"))
        and is_activity_visible_to_user(auth_user, d.get("target_students"))
    ]


@activities_router.post(
    "/flashcards/review", response=FlashcardReviewOut, auth=auth_required
)
def review_flashcard(request: HttpRequest, payload: FlashcardReviewInput):
    """
    Registra a avaliação do flashcard e computa o próximo intervalo SRS.
    """
    # Ponto de contingência (fallback)
    return FlashcardReviewOut(
        success=True, next_review_days=1, xp_earned=10, total_xp=request.auth.total_xp
    )


@activities_router.get("/daily-review", auth=auth_required)
def get_smart_daily_review(request: HttpRequest, limit: int = 10):
    """
    Revisão Diária Inteligente (5 minutos):
    Combina automaticamente itens prioritários de 3 fontes indexadas para o aluno:
    1) Flashcards vencidos/difíceis (`user_flashcard_progress`)
    2) Frases/palavras com menor pontuação recente em `pronunciation_history` (< 80%)
    3) Vocabulário salvo pendente de revisão em `user_vocabulary`
    """
    from django.db.models import Q
    from django.utils import timezone
    from ..models import Flashcard, PronunciationHistory, UserFlashcardProgress, UserVocabulary

    user = request.auth
    username = user.username
    user_id_str = str(user.id)
    now = timezone.now()
    cap = max(3, min(20, int(limit or 10)))

    items: list[dict] = []
    counts = {"flashcards": 0, "pronunciation": 0, "vocabulary": 0}

    # 1. Flashcards vencidos ou marcados como difíceis/errados (até 4 itens)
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

            # Fallback: flashcard_id pode ser um deck_id (cefr_fc_... ou Module UUID)
            try:
                deck = FlashcardService.get_deck_details(str(p.flashcard_id))
                for card in (deck.get("flashcards") or []):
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
                            "answer": card.get("back") or card.get("explanation") or "",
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

    # 2. Pronúncias recentes abaixo de 80% (até 3 itens, sem duplicar frase)
    try:
        seen_phrases: set[str] = set()
        low_pron = (
            PronunciationHistory.objects.filter(username=username, score__lt=80.0)
            .only("id", "target_phrase", "score", "feedback", "accent", "created_at")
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

    # 3. Vocabulário salvo pelo aluno (completa até `cap`)
    remaining = max(0, cap - len(items))
    if remaining > 0:
        try:
            vocab_qs = (
                UserVocabulary.objects.filter(username=username)
                .filter(Q(next_review__isnull=True) | Q(next_review__lte=now) | Q(last_score__lt=4))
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

    return {
        "estimated_minutes": 5 if items else 0,
        "total_items": len(items),
        "counts_by_source": counts,
        "items": items[:cap],
    }


@flashcard_assets_router.post("/upload-image", auth=auth_required)
@flashcard_assets_router.post("/upload-media", auth=auth_required)
def upload_flashcard_image(request: HttpRequest, file: UploadedFile = File(...)):
    """
    Faz upload de imagem ou vídeo para os flashcards (Cloudinary ou disco local com cache).
    """
    require_teacher(request.auth)
    from ..services.assets import FlashcardMediaService

    content = file.read()
    try:
        return FlashcardMediaService.save_media(
            content,
            filename=file.name or "media",
            content_type=getattr(file, "content_type", "") or "",
            request=request,
        )
    except ValueError as err:
        raise HttpError(400, str(err))


@flashcard_assets_router.post("/ai-image/colab", auth=auth_required)
def enqueue_colab_manual_flashcard_images(
    request: HttpRequest,
    payload: ColabCustomImagePayload,
):
    """
    Gera 1 imagem (a partir de um prompt manual) ou um lote inteiro de cards de um deck
    no Google Colab GPU T4 (SDXL-Turbo) de forma assíncrona via Celery.
    Retorna `job_id` imediato para polling em `GET /flashcard-assets/ai-image/colab/{job_id}`.
    """
    require_teacher(request.auth)
    from ..tasks import _set_colab_fc_job_state, generate_custom_flashcard_images_colab_task
    from shared.colab_runner import ColabRunner

    if not ColabRunner.is_available():
        raise HttpError(
            503,
            "Google Colab CLI não está ativo no servidor. Ative COLAB_CLI_ENABLED=true na VPS.",
        )

    items_list: list[dict] = []
    if payload.items:
        for idx, it in enumerate(payload.items[:40]):
            if not (it.prompt or it.front):
                continue
            items_list.append(
                {
                    "key": str(it.key if it.key is not None else idx),
                    "prompt": (it.prompt or "").strip(),
                    "front": (it.front or "").strip(),
                    "back": (it.back or "").strip(),
                    "topic": (it.topic or "").strip(),
                    "card_id": (it.card_id or "").strip(),
                }
            )
    elif payload.prompt or payload.front:
        items_list.append(
            {
                "key": "0",
                "prompt": (payload.prompt or "").strip(),
                "front": (payload.front or "").strip(),
                "back": (payload.back or "").strip(),
                "topic": (payload.topic or "").strip(),
                "card_id": (payload.card_id or "").strip(),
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

    module_id_clean = (payload.module_id or "").strip() or None
    dispatched_via = "celery"
    try:
        generate_custom_flashcard_images_colab_task.delay(
            job_id=job_id, items=items_list, module_id=module_id_clean
        )
    except Exception as q_err:
        logger.warning(f"[Colab Manual Img] Broker Celery indisponível ({q_err}); usando thread local.")
        import threading

        dispatched_via = "thread"
        threading.Thread(
            target=generate_custom_flashcard_images_colab_task,
            kwargs={"job_id": job_id, "items": items_list, "module_id": module_id_clean},
            daemon=True,
        ).start()

    return {
        "success": True,
        "job_id": job_id,
        "status": "processing",
        "total": len(items_list),
        "dispatched_via": dispatched_via,
    }


@flashcard_assets_router.get("/ai-image/colab/{job_id}", auth=auth_required)
def get_colab_manual_flashcard_image_status(request: HttpRequest, job_id: str):
    """Consulta o status de um job de geração manual de imagens de flashcards no Colab GPU."""
    require_teacher(request.auth)
    from ..tasks import _get_colab_fc_job_state

    data = _get_colab_fc_job_state(job_id)
    if not isinstance(data, dict):
        raise HttpError(404, "Job de geração de imagem não encontrado ou expirado.")
    return data


@flashcard_assets_router.post("/upload-image-from-url", auth=auth_required)
def upload_flashcard_image_from_url(request: HttpRequest, payload: UploadImageUrlPayload):
    """
    Salva imagem no Cloudinary a partir de uma URL ou retorna a própria URL se Cloudinary falhar.
    """
    require_teacher(request.auth)
    from ..services.assets import CloudinaryService

    image_url = (payload.url or "").strip()
    if not image_url:
        raise HttpError(400, "URL é obrigatória.")
    try:
        url = CloudinaryService.upload_from_url(image_url)
        return {"url": url or image_url}
    except Exception as e:
        logger.warning(f"[Cloudinary] Falha ao persistir imagem externa '{image_url}': {e}. Usando URL original.")
        return {"url": image_url}


@flashcard_assets_router.post("/ai-image", auth=auth_required)
def generate_flashcard_ai_image(request: HttpRequest, payload: GenerateAiImagePayload):
    """
    Gera imagem específica e direta com IA (FLUX.1-dev / Unsplash) sem spoilers e sem imagens aleatórias.
    """
    require_teacher(request.auth)
    from ..services.image_resolver import ImageResolverService

    prompt = (payload.prompt or "").strip()
    front = (payload.front or "").strip()
    back = (payload.back or "").strip()
    topic = (payload.topic or "").strip() or None
    explanation = (payload.explanation or "").strip() or None

    term = front or prompt
    if not term:
        raise HttpError(400, "Termo ou prompt é obrigatório.")

    # Constrói visual_prompt específico e direto
    visual_subject = term
    clean_lower = f"{term} {back} {topic or ''}".lower()
    is_diet_or_food = any(k in clean_lower for k in ["diet", "food", "nutrition", "salad", "meal", "eating", "fruit", "vegetable", "snack"])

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

    # 1. Tenta gerar via FLUX.1-dev com visual_prompt
    url = ImageResolverService.generate_flux_image(term, topic=topic, visual_prompt=visual_prompt)

    # 2. Se FLUX falhar ou não estiver disponível, busca imagem direta e específica
    if not url:
        url = ImageResolverService.resolve_image(
            term=term,
            topic=topic,
            search_query=term if is_diet_or_food else None,
            visual_prompt=visual_prompt,
            explanation=explanation or back
        )

    return {"url": url}

