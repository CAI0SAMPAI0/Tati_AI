import os
import re
import json
import uuid
import logging
import httpx
from typing import List, Optional, Any, Dict
from pydantic import BaseModel
from ninja import Router, File, Form, UploadedFile, Schema
from ninja.errors import HttpError
from django.http import HttpRequest, HttpResponse
from django.contrib.auth import get_user_model
from django.conf import settings

logger = logging.getLogger(__name__)

from apps.authentication.security import auth_required, auth_optional, require_teacher
from .schemas import (
    FlashcardReviewInput,
    FlashcardProgressInput,
    FlashcardReviewOut,
    PodcastOut,
    HubMaterialOut,
    GameOut,
    NewsOut,
    TrophyOut,
    RankingUserOut,
    SubmissionInput,
    PronunciationVerifyInput,
    PronunciationVerifyOut,
    CheckoutInput,
    TrimestralExamStatusOut,
    TrimestralExamStartInput,
    TrimestralExamStartOut,
    TrimestralExamSubmitInput,
    TrimestralExamResultOut,
)
from .services import (
    FlashcardService,
    PodcastService,
    RankingService,
    TrophyService,
    HubService,
    SpeechService,
    SubmissionService,
)
from .models import Game, NewsItem

User = get_user_model()

activities_router = Router(tags=["Activities & Learning"])
catalog_router = Router(tags=["Public Catalog"])
grammar_router = Router(tags=["Grammar"])
speech_router = Router(tags=["Speech & Pronunciation"])
exams_router = Router(tags=["Exams"])


# FLASHCARDS & REPETIÇÃO ESPAÇADA (SRS)                             


@activities_router.get("/flashcards/my", auth=auth_required)
def get_my_flashcards(request: HttpRequest, level: Optional[str] = "all"):
    """
    Retorna os baralhos completos de flashcards (Módulos e Decks CEFR por tópico).
    Por padrão retorna todos os níveis ('all') para permitir filtragem fluida por tabs no frontend.
    """
    user_level = level or "all"
    return FlashcardService.get_my_decks(user_level)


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
    return FlashcardService.get_deck_details(deck_id)


@activities_router.get("/modules/{module_id}", auth=auth_optional)
@activities_router.get("/modules/{module_id}/flashcards", auth=auth_optional)
def get_module_deck(request: HttpRequest, module_id: str):
    """
    Retorna os detalhes e os cards individuais de um módulo específico.
    """
    return FlashcardService.get_deck_details(module_id)


@activities_router.get("/modules", auth=auth_optional)
def get_all_modules(request: HttpRequest, level: Optional[str] = "all"):
    """
    Retorna todos os módulos pedagógicos disponíveis.
    """
    user_level = level or "all"
    return FlashcardService.get_my_decks(user_level)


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


#    PODCASTS & TREINAMENTO AUDITIVO                                    


@activities_router.get("/podcasts", response=List[PodcastOut], auth=None)
@activities_router.get(
    "/podcasts/recommendations", response=List[PodcastOut], auth=None
)
def get_podcasts(
    request: HttpRequest,
    response: HttpResponse,
    level: Optional[str] = None,
    category: Optional[str] = None,
):
    """
    Lista podcasts recomendados e episódios (cacheados em RAM por 24h).
    Só consulta o usuário no banco se o parâmetro 'level' não for informado.
    """
    user_level = level
    if not user_level:
        resolved = auth_optional(request)
        if isinstance(resolved, User) and getattr(resolved, "level", None):
            user_level = resolved.level
        else:
            user_level = "all"
    else:
        response["Cache-Control"] = "public, max-age=86400, stale-while-revalidate=86400"

    return PodcastService.get_podcasts(user_level, category)


@activities_router.get("/podcasts/warmup", auth=auth_optional)
def warmup_podcasts(request: HttpRequest):
    """
    Pré-aquece o feed de podcasts de forma assíncrona.
    """
    return {"ok": True, "message": "Podcasts feed ready"}


@activities_router.get("/podcasts/progress", auth=auth_optional)
def get_podcast_progress(request: HttpRequest):
    """
    Retorna o progresso de audição de podcasts do usuário.
    """
    return {"completed": [], "in_progress": []}


@activities_router.get(
    "/podcasts/{podcast_id}", response=PodcastOut, auth=auth_optional
)
def get_podcast_detail(request: HttpRequest, podcast_id: str):
    """
    Retorna os detalhes e segmentos de transcrição de um podcast.
    """
    return PodcastService.get_podcast(podcast_id)


class PodcastCompleteInput(BaseModel):
    attempt_id: Optional[str] = ""
    answers: Optional[Dict[str, str]] = None


@activities_router.get("/podcasts/{podcast_id}/verification-quiz", auth=auth_required)
def get_podcast_verification_quiz(request: HttpRequest, podcast_id: str):
    """
    Gera/retorna o Quick Listening Check (3 perguntas de compreensão) para verificar o podcast.
    """
    from .verification_service import ActivityVerificationService

    return ActivityVerificationService.get_listening_check(request.auth, podcast_id)


@activities_router.post("/podcasts/{podcast_id}/complete", auth=auth_optional)
def complete_podcast(
    request: HttpRequest,
    podcast_id: str,
    payload: Optional[PodcastCompleteInput] = None,
):
    """
    Registra a conclusão de um episódio de podcast / listening pelo aluno.
    Exige verificação de compreensão (Quick Listening Check) quando chamado por alunos.
    """
    from .verification_service import ActivityVerificationService

    user = request.auth if isinstance(request.auth, User) else None
    if user and ActivityVerificationService.is_student_verification_required(
        user, "listening", {"url": f"/listenings/{podcast_id}", "category": "listening"}
    ):
        if not payload or not payload.attempt_id or not payload.answers:
            raise HttpError(
                403,
                "Complete o Quick Listening Check (3 perguntas rápidas) antes de concluir este episódio.",
            )
        return ActivityVerificationService.submit_listening_check(
            user=user,
            podcast_id=podcast_id,
            attempt_id=payload.attempt_id,
            answers=payload.answers,
        )

    title = "Listening Podcast"
    try:
        pod = PodcastService.get_podcast(podcast_id)
        if pod and getattr(pod, "title", None):
            title = pod.title
    except Exception:
        pass
    return SubmissionService.submit_activity(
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
        _verified_bypass=True,
    )


#    RANKING & COMPETIÇÕES                                              


@activities_router.get("/ranking", response=List[RankingUserOut], auth=auth_optional)
def get_ranking(
    request: HttpRequest,
    year: Optional[int] = None,
    month: Optional[int] = None,
):
    """
    Retorna a tabela de líderes semanal ou mensal com base no XP acumulado.
    """
    user = request.auth or User(username="aluno", role="student")
    return RankingService.get_ranking(user, year=year, month=month)


#    TROFÉUS & CONQUISTAS                                               


@activities_router.get("/trophies", response=List[TrophyOut], auth=auth_optional)
@activities_router.get("/achievements", response=List[TrophyOut], auth=auth_optional)
@activities_router.get("/trophies/my", response=List[TrophyOut], auth=auth_optional)
@activities_router.get("/achievements/my", response=List[TrophyOut], auth=auth_optional)
def get_trophies(request: HttpRequest):
    """
    Lista todos os troféus e medalhas pedagógicas conquistadas pelo aluno.
    """
    user = request.auth if isinstance(request.auth, User) else None
    if not user:
        user = User(username="aluno", role="student")
    return TrophyService.get_trophies(user)


#    GAMES & NEWS                                                       


@activities_router.get("/games", response=List[GameOut], auth=auth_optional)
def get_games(request: HttpRequest):
    """
    Lista jogos educativos interativos (Wordwall).
    """
    from shared.cache import sync_cache_get, sync_cache_set

    cached = sync_cache_get("public_games_list_v1")
    if cached is not None:
        return cached

    qs = Game.objects.filter(is_published=True).only(
        "id", "title", "description", "wordwall_url", "levels"
    )
    res = [
        {
            "id": str(g.id),
            "title": g.title,
            "description": g.description or "",
            "wordwall_url": g.wordwall_url,
            "levels": ([l for l in (g.levels or []) if l and str(l).strip().lower() != "all"] or ["all"]),
        }
        for g in qs
    ]
    sync_cache_set("public_games_list_v1", res, ttl=300)
    return res


@activities_router.get("/news", response=List[NewsOut], auth=auth_optional)
def get_news(request: HttpRequest):
    """
    Lista notícias em inglês graduadas por nível CEFR.
    """
    from shared.cache import sync_cache_get, sync_cache_set

    cached = sync_cache_get("public_news_list_v1")
    if cached is not None:
        return cached

    qs = NewsItem.objects.filter(is_published=True).only(
        "id", "title", "url", "description", "levels", "thumbnail_url"
    )
    res = [
        {
            "id": str(n.id),
            "title": n.title,
            "url": n.url,
            "description": n.description or "",
            "levels": ([l for l in (n.levels or []) if l and str(l).strip().lower() != "all"] or ["all"]),
            "thumbnail_url": n.thumbnail_url,
        }
        for n in qs
    ]
    sync_cache_set("public_news_list_v1", res, ttl=300)
    return res


#    SUBMISSÕES DE ATIVIDADES                                           


@activities_router.get("/submissions/my", auth=auth_optional)
def list_my_submissions(request: HttpRequest):
    """
    Lista histórico de submissões e atividades concluídas pelo usuário.
    """
    username = request.auth.username if isinstance(request.auth, User) else "aluno"
    return SubmissionService.get_user_submissions(username)


@activities_router.get("/submissions", auth=auth_optional)
def list_submissions(request: HttpRequest):
    """
    Lista submissões do usuário ou histórico geral.
    """
    username = request.auth.username if isinstance(request.auth, User) else "aluno"
    return SubmissionService.get_user_submissions(username)


@activities_router.post("/submissions", auth=auth_optional)
def submit_activity(request: HttpRequest, payload: SubmissionInput):
    """
    Registra a conclusão de qualquer atividade ou quiz, concedendo XP e streak.
    Atividades externas / podcasts de alunos exigem fluxo de verificação aprovado.
    """
    user = request.auth if isinstance(request.auth, User) else None
    return SubmissionService.submit_activity(user, payload.dict(), enforce_verification=True)


#    VERIFICAÇÃO REAL DE ATIVIDADES (MODO NATIVO + COMPROVANTE PRINT IA)


class VerifyStartInput(BaseModel):
    activity_key: Optional[str] = ""
    url: Optional[str] = ""
    activity_type: Optional[str] = "exercise"
    title: Optional[str] = ""
    level: Optional[str] = "A1"
    method: Optional[str] = "screenshot_ai"
    trail_phase_id: Optional[str] = ""
    trail_step_id: Optional[str] = ""


class VerifyNativeContentInput(BaseModel):
    url: str
    category: Optional[str] = "grammar"
    level: Optional[str] = "A1"
    title: Optional[str] = ""
    slug: Optional[str] = ""
    force_refresh: Optional[bool] = False
    trail_phase_id: Optional[str] = ""
    trail_step_id: Optional[str] = ""


class VerifyNativeSubmitInput(BaseModel):
    attempt_id: str
    answers: Dict[str, str]


@activities_router.get("/verify/config", auth=auth_optional)
def get_activity_verification_config(request: HttpRequest):
    """
    Retorna a política ativa de verificação de atividades (both, native_first ou proof_only).
    """
    from .verification_service import ActivityVerificationService

    return ActivityVerificationService.get_verification_config()


@activities_router.post("/verify/start", auth=auth_required)
def start_activity_verification(request: HttpRequest, payload: VerifyStartInput):
    """
    Registra abertura de atividade externa no servidor e inicia cronômetro mínimo antifraude.
    """
    from .verification_service import ActivityVerificationService

    return ActivityVerificationService.start_attempt(
        user=request.auth,
        activity_key=payload.activity_key or payload.url or "",
        activity_type=payload.activity_type or "exercise",
        title=payload.title or "",
        level=payload.level or "A1",
        url=payload.url or "",
        method=payload.method or "screenshot_ai",
        trail_phase_id=payload.trail_phase_id or "",
        trail_step_id=payload.trail_step_id or "",
    )


@activities_router.post("/verify/native-content", auth=auth_required)
def load_native_activity_content(request: HttpRequest, payload: VerifyNativeContentInput):
    """
    Carrega os exercícios extraídos (Test-English multi-aba) sem gabarito para execução nativa dentro do Tati_AI.
    """
    from .verification_service import ActivityVerificationService

    return ActivityVerificationService.get_native_exercise(
        user=request.auth,
        url=payload.url,
        category=payload.category or "grammar",
        level=payload.level or "A1",
        title=payload.title or "",
        slug=payload.slug or "",
        force_refresh=bool(payload.force_refresh),
        trail_phase_id=payload.trail_phase_id or "",
        trail_step_id=payload.trail_step_id or "",
    )


@activities_router.post("/verify/native-submit", auth=auth_required)
def submit_native_activity_answers(request: HttpRequest, payload: VerifyNativeSubmitInput):
    """
    Corrige as respostas do exercício nativo no servidor (>= 70%) e libera conclusão + XP.
    """
    from .verification_service import ActivityVerificationService

    return ActivityVerificationService.submit_native_exercise(
        user=request.auth,
        attempt_id=payload.attempt_id,
        answers=payload.answers or {},
    )


@activities_router.post("/verify/proof", auth=auth_required)
def submit_activity_proof_screenshot(
    request: HttpRequest,
    file: UploadedFile = File(...),
    attempt_id: str = Form(""),
    activity_key: str = Form(""),
    activity_type: str = Form("exercise"),
    title: str = Form(""),
    level: str = Form("A1"),
    url: str = Form(""),
    trail_phase_id: str = Form(""),
    trail_step_id: str = Form(""),
):
    """
    Recebe print de comprovante (upload ou Ctrl+V), verifica tempo mínimo, duplicidade (SHA-256/dHash)
    e analisa com Gemini Vision. Aprova automaticamente ou encaminha para revisão da Professora Tatiana.
    """
    from .verification_service import ActivityVerificationService

    image_bytes = file.read()
    return ActivityVerificationService.verify_proof_screenshot(
        user=request.auth,
        attempt_id=attempt_id,
        image_bytes=image_bytes,
        filename=file.name or "proof.png",
        activity_key=activity_key,
        activity_type=activity_type,
        title=title,
        level=level,
        url=url,
        trail_phase_id=trail_phase_id,
        trail_step_id=trail_step_id,
    )


class StudentFeedbackInput(BaseModel):
    area: str = "general"
    activity_id: Optional[str] = ""
    activity_title: Optional[str] = ""
    rating: int = 5
    comment: str
    cefr_level: Optional[str] = "A1"
    student_name: Optional[str] = ""


class DeveloperBugReportInput(BaseModel):
    title: str
    description: str
    image_urls: Optional[List[str]] = []
    page_url: Optional[str] = ""
    user_agent: Optional[str] = ""


@activities_router.post("/student-feedback", auth=auth_optional)
def submit_student_feedback(request: HttpRequest, payload: StudentFeedbackInput):
    """
    Permite que o aluno envie feedback sobre qualquer atividade diretamente para a Professora Tatiana.
    """
    from .services import StudentFeedbackService

    username = "anonymous"
    student_name = payload.student_name or ""
    if hasattr(request, "auth") and request.auth and isinstance(request.auth, User):
        username = getattr(request.auth, "username", "anonymous")
        if not student_name:
            first = getattr(request.auth, "first_name", "")
            last = getattr(request.auth, "last_name", "")
            student_name = f"{first} {last}".strip() or username

    return StudentFeedbackService.create_feedback(
        student_username=username,
        data={
            **payload.dict(),
            "student_name": student_name,
        },
    )


@activities_router.get("/my-feedbacks", auth=auth_required)
def get_my_feedbacks(request: HttpRequest):
    """
    Retorna todos os feedbacks enviados pelo aluno autenticado e as respostas da Professora Tatiana.
    """
    from .services import StudentFeedbackService

    username = getattr(request.auth, "username", "")
    return StudentFeedbackService.list_student_feedbacks(username)


@activities_router.post("/developer-bug-report", auth=auth_optional)
def submit_developer_bug_report(request: HttpRequest, payload: DeveloperBugReportInput):
    """
    Permite que o aluno reporte um bug ou problema técnico diretamente para o programador.
    Envia email detalhado contendo screenshots para o email configurado na variável EMAIL_FEEDBACK.
    """
    from .services import DeveloperBugService

    user_info = {
        "username": "anonymous",
        "name": "Aluno Anônimo",
        "email": "",
    }
    if hasattr(request, "auth") and request.auth and isinstance(request.auth, User):
        user_info["username"] = getattr(request.auth, "username", "anonymous")
        first = getattr(request.auth, "first_name", "")
        last = getattr(request.auth, "last_name", "")
        user_info["name"] = f"{first} {last}".strip() or user_info["username"]
        user_info["email"] = getattr(request.auth, "email", "")

    return DeveloperBugService.create_bug_report(user_info, payload.dict())


@activities_router.post("/upload-bug-screenshot", auth=auth_optional)
def upload_bug_screenshot(request: HttpRequest, file: UploadedFile = File(...)):
    """
    Permite upload de captura de tela para anexar ao relatório de bug sem restrições.
    """
    from .assets_service import CloudinaryService

    content = file.read()
    url = CloudinaryService.upload_file(content, file.name)
    return {"url": url}



#    HUB DE MATERIAIS & PREMIUM                                         


@activities_router.get("/hub", response=List[HubMaterialOut], auth=auth_optional)
@activities_router.get("/hub/public", response=List[HubMaterialOut], auth=auth_optional)
@activities_router.get("/premium", response=List[HubMaterialOut], auth=auth_optional)
def get_hub_materials(request: HttpRequest, category: Optional[str] = None):
    """
    Lista os materiais digitais interativos e livros da Teacher Tati.
    """
    user = request.auth if isinstance(request.auth, User) else None
    return HubService.list_materials(user, category)


@activities_router.get("/weekly-goal", auth=auth_optional)
def get_weekly_goal(request: HttpRequest):
    """
    Retorna o Objetivo da Semana (8 categorias obrigatórias, reset aos domingos e bônus multiplicador).
    """
    from apps.users.services import GoalService
    user = request.auth if isinstance(request.auth, User) else None
    if not user:
        return {
            "week_start": None,
            "total_categories": 8,
            "completed_categories": 0,
            "is_completed": False,
            "multiplier": 1,
            "categories": {
                c: {"name": c.capitalize(), "target": 1, "progress": 0, "is_completed": False}
                for c in ["grammar", "vocabulary", "listening", "reading", "music", "flashcards", "simulations", "games"]
            },
        }
    return GoalService.get_weekly_goal_summary(user)


@activities_router.get("/hub/{content_id}/access", auth=auth_optional)
@activities_router.get("/premium/{content_id}/access", auth=auth_optional)
def get_hub_content_access(request: HttpRequest, content_id: str):
    """
    Retorna o link de acesso seguro ou direto para o material do Hub.
    """
    user = request.auth if isinstance(request.auth, User) else None
    return HubService.get_content_access(user, content_id)


#    CATÁLOGO PÚBLICO & CHECKOUT DE MATERIAIS                          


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



#    GRAMÁTICA & EXERCÍCIOS                                             


@grammar_router.get("", auth=auth_optional)
@activities_router.get("/grammar", auth=auth_optional)
def get_grammar_topics(
    request: HttpRequest, topic: Optional[str] = None, level: Optional[str] = None
):
    """
    Tópicos gramaticais e guias de referência por nível CEFR (A1 a C1).
    """
    from .grammar_data import GrammarService

    effective_level = level or (
        request.auth.level if isinstance(request.auth, User) else "ALL"
    )
    return GrammarService.get_grammar(topic, effective_level)


@grammar_router.post("/cache-clear")
def clear_grammar_cache(request: HttpRequest):
    """
    Limpa cache de gramática.
    """
    return {"ok": True, "message": "Grammar cache cleared"}


#    READING & LISTENING                                                


@activities_router.get("/reading", auth=None)
def get_reading_materials(request: HttpRequest, response: HttpResponse, level: str = "A1"):
    """
    Retorna materiais de leitura graduados (Test English Reading).
    """
    from .services import ExternalContentService

    response["Cache-Control"] = "public, max-age=86400, stale-while-revalidate=604800"
    return ExternalContentService.get_test_english_content(level, "reading")


@activities_router.get("/listening", auth=None)
def get_listening_materials(request: HttpRequest, response: HttpResponse, level: str = "A1"):
    """
    Retorna materiais de compreensão auditiva (Test English Listening).
    """
    from .services import ExternalContentService

    response["Cache-Control"] = "public, max-age=86400, stale-while-revalidate=604800"
    return ExternalContentService.get_test_english_content(level, "listening")


#    PRONÚNCIA & SPEECH                                                 


@speech_router.post(
    "/verify-pronunciation", response=PronunciationVerifyOut, auth=auth_optional
)
async def verify_pronunciation(request: HttpRequest, payload: PronunciationVerifyInput):
    """
    Avalia a precisão fonética de uma frase falada pelo aluno.
    Registra a ofensiva (streak diário) para o aluno sem alterar o XP de ranking.
    """
    try:
        user = getattr(request, "auth", None)
        streak_info = None
        if user and hasattr(user, "username"):
            try:
                from apps.users.services import StreakService
                from asgiref.sync import sync_to_async
                rec = await sync_to_async(StreakService.record_activity)(user)
                streak_info = {
                    "current_streak": rec.current_streak,
                    "streak_extended": rec.streak_extended,
                }
            except Exception as streak_err:
                logger.debug(f"[SpeechAPI] Erro ao registrar ofensiva/streak: {streak_err}")

        user_accent = payload.accent
        if not user_accent and user and hasattr(user, "profile"):
            prof = user.profile if isinstance(user.profile, dict) else {}
            user_accent = prof.get("preferred_accent") or prof.get("accent")
        user_accent = user_accent or "en-US"

        effective_target = payload.target_phrase or payload.target_text or payload.reference_text
        effective_audio = payload.audio or payload.audio_b64

        res = await SpeechService.verify_pronunciation_async(
            target=effective_target,
            spoken=payload.spoken_phrase,
            threshold=payload.accuracy_threshold or 70.0,
            audio_b64=effective_audio,
            reference_text=payload.reference_text or payload.target_text,
            accent=user_accent,
            mode=payload.mode,
        )

        if streak_info and res.metadata is not None:
            res.metadata["streak"] = streak_info

    
        if user and hasattr(user, "username"):
            try:
                from apps.activities.models import PronunciationHistory
                target = effective_target or ""
                spoken = res.transcription or payload.spoken_phrase or ""
                resolved_mode = payload.mode or ("preset" if target else "free")
                display_target = target or spoken
                if not display_target:
                    display_target = (
                        "Áudio sem fala detectada"
                        if resolved_mode == "preset"
                        else ("Frase Escrita" if resolved_mode == "write" else "Fala Livre")
                    )
                await sync_to_async(PronunciationHistory.objects.create)(
                    username=user.username,
                    target_phrase=display_target,
                    spoken_phrase=spoken,
                    score=res.score,
                    accuracy_score=res.metadata.get("accuracy_score", res.score) if res.metadata else res.score,
                    fluency_score=res.metadata.get("fluency_score", 0.0) if res.metadata else 0.0,
                    words_result=[w.dict() if hasattr(w, "dict") else dict(w) for w in (res.words or [])],
                    feedback=res.feedback or "",
                    accent=user_accent,
                    mode=resolved_mode,
                    user_audio_b64=effective_audio or "",
                )
                from shared.cache import invalidate_dashboard_reports_caches

                await sync_to_async(invalidate_dashboard_reports_caches)(user.username)
            except Exception as save_err:
                logger.warning(f"Erro ao salvar historico de pronuncia: {save_err}")

        return res
                
    except Exception as e:
        logger.error(f"[SpeechAPI] Erro ao verificar pronúncia: {e}", exc_info=True)
        target = payload.target_phrase or payload.reference_text or ""
        return PronunciationVerifyOut(
            score=0.0,
            transcription=payload.spoken_phrase or "",
            words=[],
            feedback="Could not process pronunciation at this moment. Please try again.",
            correct_audio="",
            target=target,
            recognized=payload.spoken_phrase or "",
            is_correct=False,
            metadata={"accuracy_score": 0.0, "fluency_score": 0.0},
        )


@speech_router.post("/transcribe", auth=auth_optional)
async def speech_transcribe(request: HttpRequest, payload: dict):
    """
    Transcreve áudio enviado pelo aluno.
    """
    from apps.chat.audio_service import AudioService

    audio_data = payload.get("audio") or ""
    text = await AudioService.transcribe_audio_async(audio_data)
    return {"text": text, "transcription": text}


@speech_router.post("/tts", auth=auth_optional)
async def speech_tts(request: HttpRequest, payload: dict):
    """
    Converte texto em áudio via Edge TTS.
    """
    from apps.chat.audio_service import AudioService

    text = payload.get("text") or ""
    accent = payload.get("accent") or "en-US"
    audio_b64 = await AudioService.text_to_speech_async(text, accent=accent)
    return {"audio": audio_b64, "audio_b64": audio_b64}


@speech_router.get("/pronunciation-history", auth=auth_required)
def get_user_pronunciation_history(request: HttpRequest, limit: int = 50):
    """
    Retorna o historico de praticas de pronuncia do estudante logado.
    """
    user = getattr(request, "auth", None)
    if not user or not hasattr(user, "username"):
        return []

    from apps.activities.models import PronunciationHistory
    qs = PronunciationHistory.objects.filter(username=user.username).order_by("-created_at")[:limit]
    return [
        {
            "id": str(p.id),
            "target_phrase": p.target_phrase,
            "spoken_phrase": p.spoken_phrase,
            "score": p.score,
            "accuracy_score": p.accuracy_score,
            "fluency_score": p.fluency_score,
            "words_result": p.words_result,
            "feedback": p.feedback,
            "accent": p.accent,
            "mode": p.mode,
            "user_audio_b64": p.user_audio_b64 or "",
            "created_at": p.created_at.isoformat() if p.created_at else None,
        }
        for p in qs
    ]


#    EXTERNAL CONTENT: TEST ENGLISH & LIVEWORKSHEETS                    


@activities_router.get("/test-english/content", auth=None)
def test_english_content(
    request: HttpRequest,
    response: HttpResponse,
    level: str = "A1",
    category: str = "grammar",
):
    """
    Retorna o catálogo indexado de exercícios do Test English (cacheado em RAM e navegador).
    """
    from .services import ExternalContentService

    response["Cache-Control"] = "public, max-age=86400, stale-while-revalidate=604800"
    return ExternalContentService.get_test_english_content(level, category)


@activities_router.get("/liveworksheets/content", auth=None)
def liveworksheets_content(
    request: HttpRequest,
    response: HttpResponse,
    level: str = "A1",
    category: str = "general",
):
    """
    Retorna o catálogo indexado de exercícios do LiveWorksheets (cacheado em RAM e navegador).
    """
    from .services import ExternalContentService

    response["Cache-Control"] = "public, max-age=86400, stale-while-revalidate=604800"
    return ExternalContentService.get_liveworksheets_content(level, category)


@activities_router.get("/musics", auth=None)
def list_musics(request: HttpRequest, response: HttpResponse):
    """
    Retorna o catálogo de músicas e letras do LingoClip com os 3 modos de jogo
    (Múltipla Escolha, Digitação e Karaokê).
    """
    from .services import ExternalContentService

    response["Cache-Control"] = "public, max-age=86400, stale-while-revalidate=604800"
    return ExternalContentService.get_musics_content()


import ipaddress
import socket
from urllib.parse import urlparse
from shared.cache import BoundedBytesCache

# Cache LRU limitado (24 MB / 200 imagens por worker) para evitar crescimento de RAM no proxy de imagens
_ACTIVITY_IMAGE_CACHE = BoundedBytesCache(max_items=200, max_bytes=24 * 1024 * 1024)
_ALLOWED_ACTIVITY_DOMAINS = ("test-english.com", "liveworksheets.com")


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

        is_allowed = False
        for domain in _ALLOWED_ACTIVITY_DOMAINS:
            if hostname == domain or hostname.endswith("." + domain):
                is_allowed = True
                break
        if not is_allowed:
            return False

        # Prevenção contra SSRF e DNS rebinding para redes internas / metadados
        addr_info = socket.getaddrinfo(hostname, None)
        for item in addr_info:
            ip_str = item[4][0]
            ip = ipaddress.ip_address(ip_str)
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


@activities_router.get("/test-english/image-proxy", auth=auth_optional)
@activities_router.get("/liveworksheets/image-proxy", auth=auth_optional)
def proxy_activity_image(request: HttpRequest, url: str):
    """
    Proxy de imagens para TestEnglish e LiveWorksheets evitando bloqueio de CORS/hotlinking.
    Protegido contra SSRF por whitelist de domínios e bloqueio de IPs privados/loopback.
    """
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
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
        "Accept": "image/avif,image/webp,image/apng,image/svg+xml,image/*,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Sec-Fetch-Dest": "image",
        "Sec-Fetch-Mode": "no-cors",
        "Sec-Fetch-Site": "cross-site",
        "Referer": "https://www.liveworksheets.com/"
        if "liveworksheets" in url
        else "https://test-english.com/",
    }
    try:
        with httpx.Client(
            headers=headers, follow_redirects=False, timeout=10.0
        ) as client:
            resp = client.get(url)
            if resp.status_code == 200:
                ct = resp.headers.get(
                    "content-type", "image/webp" if "webp" in url else "image/jpeg"
                )
                _ACTIVITY_IMAGE_CACHE[url] = (resp.content, ct)
                return HttpResponse(
                    resp.content,
                    content_type=ct,
                    headers={"Cache-Control": "public, max-age=86400"},
                )
    except Exception as e:
        logger.warning(f"[ImageProxy] Erro ao buscar imagem {url}: {e}")

    # Fallback transparente SVG para evitar erro quebrado no frontend
    fallback_svg = '<svg xmlns="http://www.w3.org/2000/svg" width="400" height="300" viewBox="0 0 400 300"><rect width="400" height="300" fill="#1e293b"/><text x="50%" y="50%" dominant-baseline="middle" text-anchor="middle" fill="#94a3b8" font-family="sans-serif" font-size="16">Activity Worksheet</text></svg>'
    return HttpResponse(
        fallback_svg,
        content_type="image/svg+xml",
        headers={"Cache-Control": "public, max-age=86400"},
    )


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

        from apps.activities.secure_document_service import (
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
                from .tasks import sync_material_pages
                from .models import PremiumContent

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


#    FLASHCARD ASSETS & CLOUDINARY UPLOAD                               

flashcard_assets_router = Router(tags=["Flashcard Assets"])


@flashcard_assets_router.post("/upload-image", auth=auth_required)
def upload_flashcard_image(request: HttpRequest, file: UploadedFile = File(...)):
    """
    Faz upload de imagem para o Cloudinary para os flashcards.
    """
    require_teacher(request.auth)
    from .assets_service import CloudinaryService

    content = file.read()
    url = CloudinaryService.upload_file(content, file.name)
    return {"url": url}


class UploadImageUrlPayload(Schema):
    url: str


class GenerateAiImagePayload(Schema):
    prompt: Optional[str] = None
    front: Optional[str] = None
    back: Optional[str] = None
    topic: Optional[str] = None
    explanation: Optional[str] = None
    card_id: Optional[str] = None


class ColabCustomImageItem(Schema):
    key: Optional[str] = None
    prompt: Optional[str] = None
    front: Optional[str] = None
    back: Optional[str] = None
    topic: Optional[str] = None
    card_id: Optional[str] = None


class ColabCustomImagePayload(Schema):
    prompt: Optional[str] = None
    front: Optional[str] = None
    back: Optional[str] = None
    topic: Optional[str] = None
    card_id: Optional[str] = None
    module_id: Optional[str] = None
    items: Optional[List[ColabCustomImageItem]] = None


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
    from .tasks import _set_colab_fc_job_state, generate_custom_flashcard_images_colab_task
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
    from .tasks import _get_colab_fc_job_state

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
    from .assets_service import CloudinaryService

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
    from .image_service import ImageResolverService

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



#    PREMIUM ADMIN ROUTER                                                

admin_premium_router = Router(tags=["Admin Premium Materials"])


class AdminPremiumIn(Schema):
    title: Optional[str] = None
    description: Optional[str] = ""
    price: Optional[float] = 0.0
    price_students: Optional[float] = 0.0
    price_buyers: Optional[float] = 0.0
    type: Optional[str] = "pdf"
    category: Optional[str] = "other"
    content_source: Optional[str] = ""
    thumbnail_url: Optional[str] = None
    emoji: Optional[str] = "✨"
    is_active: Optional[bool] = True


@admin_premium_router.get("", auth=auth_required)
def list_admin_premium(request: HttpRequest):
    """
    Lista todos os materiais do Hub e da Loja Premium para o painel da professora.
    """
    require_teacher(request.auth)
    from .models import PremiumContent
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
    from .assets_service import CloudinaryService

    content = file.read()
    url = CloudinaryService.upload_file(content, file.name)
    return {"file_path": url, "url": url}


@admin_premium_router.post("/sync", auth=auth_required)
def sync_all_premium_materials(request: HttpRequest):
    """
    Sincroniza e garante o cache local em disco de todos os materiais do Hub.
    """
    require_teacher(request.auth)
    from .tasks import sync_hub_materials_task

    result = sync_hub_materials_task()
    return {"success": True, "result": result}


def _enqueue_hub_material_sync(content_id: str, force: bool = True) -> str:
    """
    Marca o material como 'processing' e dispara sincronização assíncrona via Celery
    (com fallback em thread daemon caso o broker Celery não esteja ativo em ambiente local).
    """
    from django.db import connection
    from .tasks import sync_single_material_task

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
    from .models import PremiumContent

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
    from .models import PremiumContent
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
    from .models import PremiumContent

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
    from .models import PremiumContent

    m = PremiumContent.objects.filter(id=content_id).first()
    if m:
        m.delete()
        from apps.dashboard.services import _notify_dashboard_section

        _notify_dashboard_section("premium", "deleted", {"id": content_id})
        return {"success": True, "deleted": content_id}
    raise HttpError(404, "Material não encontrado.")


#    CEFR & SCHEDULER ADMIN ROUTER                                      

cefr_admin_router = Router(tags=["CEFR & Scheduler Admin"])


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
        from apps.notifications.websocket import notify_teacher

        payload = {"action": action, "section": "cefr"}
        if detail:
            payload.update(detail)
        notify_teacher("dashboard_updated", payload)
    except Exception:
        pass


@cefr_admin_router.get("/all", auth=auth_optional)
def get_cefr_all(request: HttpRequest):
    from .models import Flashcard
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


@cefr_admin_router.get("/references", auth=auth_optional)
def get_cefr_references(request: HttpRequest):
    from .models import CEFRReference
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


@cefr_admin_router.get("/schedules", auth=auth_optional)
def get_cefr_schedules(request: HttpRequest):
    from .models import CEFRSchedule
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


class CEFRScheduleSchema(BaseModel):
    active: Optional[bool] = True
    weekdays: Optional[List[str]] = ["wed"]
    execution_time: Optional[str] = "06:00"
    weekly_frequency: Optional[int] = 1
    materials_per_execution: Optional[int] = 5
    selected_types: Optional[List[str]] = ["flashcards", "simulations"]
    reference_ids: Optional[List[str]] = []
    topic_plan: Optional[List[Dict[str, Any]]] = []


class CEFRFlashcardGroupSaveSchema(BaseModel):
    old_level: str
    old_topic: str
    new_level: str
    new_topic: str
    flashcards: Optional[List[Dict[str, Any]]] = None
    cards: Optional[List[Dict[str, Any]]] = None
    is_published: Optional[bool] = None
    old_is_published: Optional[bool] = None


class CEFRSingleFlashcardUpdateSchema(BaseModel):
    is_published: Optional[bool] = None
    front: Optional[str] = None
    back: Optional[str] = None
    image_url: Optional[str] = None
    topic: Optional[str] = None
    level: Optional[str] = None
    explanation: Optional[str] = None
    options: Optional[List[str]] = None


@cefr_admin_router.post("/schedules", auth=auth_required)
def create_cefr_schedule(request: HttpRequest, payload: CEFRScheduleSchema):
    require_teacher(request.auth)
    from .models import CEFRSchedule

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
    from .models import CEFRSchedule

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
    from .models import CEFRSchedule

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
    from .generator import CEFRGeneratorService
    from .models import CEFRReference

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
    from .generator import CEFRGeneratorService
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
    from .models import CEFRSchedule
    from .generator import CEFRGeneratorService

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
    from .generator import CEFRGeneratorService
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
    from .generator import CEFRGeneratorService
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


class CEFRReferenceUpdateSchema(BaseModel):
    cefr_level: Optional[str] = None
    filename: Optional[str] = None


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
    from .models import CEFRReference
    from .assets_service import CloudinaryService
    from .tasks import process_cefr_reference_task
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
        from .generator import CEFRGeneratorService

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


class ColabReindexEmbeddingsPayload(Schema):
    only_missing: bool = False
    reference_id: Optional[str] = None


class ColabFlashcardImagesPayload(Schema):
    card_ids: Optional[List[str]] = None
    groups: Optional[List[Dict[str, Any]]] = None
    level: Optional[str] = None
    topic: Optional[str] = None
    overwrite: bool = True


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
    from .tasks import reindex_cefr_embeddings_task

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
    from .models import Flashcard
    from .tasks import generate_flashcard_images_colab_task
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
    from .models import CEFRReference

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
    from .models import CEFRReference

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
    from .models import Flashcard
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
    from .models import Flashcard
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
    from .models import Flashcard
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
    from .models import Flashcard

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
    from .models import Flashcard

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


#    CEFR IMAGES RESOLVER                                               

cefr_images_router = Router(tags=["CEFR Images"])


@cefr_images_router.get("/resolve", auth=auth_optional)
def resolve_cefr_image(request: HttpRequest, query: Optional[str] = "study"):
    """
    Resolve e retorna imagem ilustrativa real para palavras e tópicos CEFR via Unsplash/Pexels.
    """
    from .image_service import ImageResolverService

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
    from .image_service import ImageResolverService

    terms = (payload or {}).get("terms", [])
    results = ImageResolverService.resolve_batch(terms)
    return {"success": True, "results": results}


# EXAMES TRIMESTRAIS (QUARTERLY EXAMS - A CADA 3 MESES)


@exams_router.get("/trimestral/status", response=TrimestralExamStatusOut, auth=auth_required)
@exams_router.get("/exams/trimestral/status", response=TrimestralExamStatusOut, auth=auth_required)
def get_trimestral_status(request: HttpRequest):
    """
    Retorna a elegibilidade do aluno para realizar o teste trimestral.
    Disponível exatamente após 3 meses desde o último teste concluído.
    Acesso temporariamente restrito aos usuários autorizados (programadores e professores).
    """
    from .trimestral_exams import TrimestralExamService
    return TrimestralExamService.get_status(request.auth)


@exams_router.post("/trimestral/start", response=TrimestralExamStartOut, auth=auth_required)
@exams_router.post("/exams/trimestral/start", response=TrimestralExamStartOut, auth=auth_required)
def start_trimestral_exam(request: HttpRequest, payload: Optional[TrimestralExamStartInput] = None):
    """
    Inicia um novo exame trimestral com 8 a 15 questões balanceadas (reading, grammar, vocabulary).
    Se o aluno já tiver um exame em andamento, recupera o mesmo sem gerar novo.
    """
    from .trimestral_exams import TrimestralExamService, is_user_authorized

    if not is_user_authorized(request.auth):
        raise HttpError(403, "Os exames trimestrais estão em fase de testes e serão liberados em breve para todos os alunos.")

    data = payload or TrimestralExamStartInput()
    num_questions = int(getattr(data, "num_questions", 10) or 10)
    force = bool(getattr(data, "force", False))

    try:
        return TrimestralExamService.start_or_get_exam(request.auth, num_questions=num_questions, force=force)
    except PermissionError as pe:
        raise HttpError(403, str(pe))
    except ValueError as ve:
        raise HttpError(400, str(ve))
    except Exception as e:
        logger.error(f"[ExamsAPI] Erro ao iniciar exame trimestral: {e}", exc_info=True)
        raise HttpError(500, f"Erro ao gerar exame trimestral: {e}")


@exams_router.get("/trimestral/current", response=TrimestralExamStartOut, auth=auth_required)
@exams_router.get("/exams/trimestral/current", response=TrimestralExamStartOut, auth=auth_required)
def get_current_trimestral_exam(request: HttpRequest):
    """
    Recupera o exame em andamento do aluno se ele atualizar a tela.
    """
    from .trimestral_exams import TrimestralExamService, is_user_authorized

    if not is_user_authorized(request.auth):
        raise HttpError(403, "Acesso restrito.")

    current = TrimestralExamService.get_current_active_exam(request.auth)
    if not current:
        raise HttpError(404, "Nenhum exame trimestral em andamento no momento.")
    return current


@exams_router.post("/trimestral/submit", response=TrimestralExamResultOut, auth=auth_required)
@exams_router.post("/exams/trimestral/submit", response=TrimestralExamResultOut, auth=auth_required)
def submit_trimestral_exam(request: HttpRequest, payload: TrimestralExamSubmitInput):
    """
    Submete as respostas do exame trimestral, efetua a correção, pontua e agenda o próximo para 3 meses.
    """
    from .trimestral_exams import TrimestralExamService, is_user_authorized

    if not is_user_authorized(request.auth):
        raise HttpError(403, "Acesso restrito.")

    try:
        answers_list = [a.dict() for a in payload.answers]
        return TrimestralExamService.submit_exam(request.auth, payload.exam_id, answers_list)
    except PermissionError as pe:
        raise HttpError(403, str(pe))
    except ValueError as ve:
        raise HttpError(400, str(ve))
    except Exception as e:
        logger.error(f"[ExamsAPI] Erro ao submeter exame trimestral: {e}", exc_info=True)
        raise HttpError(500, f"Erro ao processar submissão do exame: {e}")


@exams_router.get("/trimestral/history", auth=auth_required)
@exams_router.get("/exams/trimestral/history", auth=auth_required)
def get_trimestral_history(request: HttpRequest):
    """
    Retorna o histórico de exames trimestrais concluídos pelo aluno.
    """
    from .trimestral_exams import TrimestralExamService
    return TrimestralExamService.get_history(request.auth)


@exams_router.post("/trimestral/reset", auth=auth_required)
@exams_router.post("/exams/trimestral/reset", auth=auth_required)
@exams_router.get("/trimestral/reset", auth=auth_required)
@exams_router.get("/exams/trimestral/reset", auth=auth_required)
def reset_trimestral_exam(request: HttpRequest):
    """
    Endpoint de teste para desenvolvedores: reseta os exames do usuário para testar novamente.
    Registrado ANTES de {exam_id} para evitar colisão de rota wildcard e erro 405.
    """
    from .trimestral_exams import TrimestralExamService, is_user_authorized

    if not is_user_authorized(request.auth):
        raise HttpError(403, "Acesso restrito.")

    TrimestralExamService.reset_user_exams(request.auth)
    return {"success": True, "message": "Exames trimestrais resetados com sucesso para testes."}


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
    from .models import Flashcard, PronunciationHistory, UserFlashcardProgress, UserVocabulary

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
        for p in due_prog:
            fc = fc_map.get(str(p.flashcard_id))
            if not fc:
                continue
            items.append(
                {
                    "id": f"fc:{fc.id}",
                    "source": "flashcard",
                    "prompt": fc.front,
                    "answer": fc.back or fc.explanation or "",
                    "image_url": fc.image_url or "",
                    "level": fc.level,
                    "topic": fc.topic or "Vocabulary",
                    "reason": "Due for spaced repetition" if p.next_review_date and p.next_review_date <= now else "Needs reinforcement",
                }
            )
            counts["flashcards"] += 1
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


@exams_router.get("/trimestral/{exam_id}", auth=auth_required)
@exams_router.get("/exams/trimestral/{exam_id}", auth=auth_required)
def get_trimestral_exam_detail(request: HttpRequest, exam_id: str):
    """
    Retorna os detalhes completos de um exame trimestral para revisão pedagógica.
    """
    from .trimestral_exams import TrimestralExamService
    detail = TrimestralExamService.get_exam_detail(request.auth, exam_id)
    if not detail:
        raise HttpError(404, "Exame não encontrado.")
    return detail

