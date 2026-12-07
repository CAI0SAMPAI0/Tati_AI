import logging
from typing import Optional
from django.contrib.auth import get_user_model
from django.http import HttpRequest, HttpResponse
from ninja import File, UploadedFile
from ninja.errors import HttpError

from apps.authentication.security import auth_optional, auth_required, require_teacher
from ..schemas import PronunciationVerifyInput, PronunciationVerifyOut
from ..services import SpeechService
from .routers import activities_router, grammar_router, speech_router

logger = logging.getLogger(__name__)
User = get_user_model()


@grammar_router.get("", auth=auth_optional)
@activities_router.get("/grammar", auth=auth_optional)
def get_grammar_topics(
    request: HttpRequest, topic: Optional[str] = None, level: Optional[str] = None
):
    """
    Tópicos gramaticais e guias de referência por nível CEFR (até o nível do aluno; admins veem todos).
    """
    from shared.text_utils import is_cefr_allowed_for_user
    from ..services.grammar import GrammarService

    auth_user = getattr(request, "auth", None)
    effective_level = level or "ALL"
    res = GrammarService.get_grammar(topic, effective_level)
    if isinstance(res, dict) and isinstance(res.get("topics"), list):
        return {
            **res,
            "topics": [
                t
                for t in res["topics"]
                if is_cefr_allowed_for_user(auth_user, t.get("level"))
            ],
        }
    if isinstance(res, dict) and res.get("level"):
        if not is_cefr_allowed_for_user(auth_user, res.get("level")):
            raise HttpError(403, "Este conteúdo pertence a um nível acima do seu nível atual.")
    return res


@grammar_router.post("/cache-clear", auth=auth_required)
def clear_grammar_cache(request: HttpRequest):
    """
    Limpa cache de gramática (restrito à equipe).
    """
    require_teacher(request.auth)
    return {"ok": True, "message": "Grammar cache cleared"}


@speech_router.post(
    "/verify-pronunciation", response=PronunciationVerifyOut, auth=auth_required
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


@speech_router.post("/transcribe", auth=auth_required)
async def speech_transcribe(request: HttpRequest, payload: dict):
    """
    Transcreve áudio enviado pelo aluno autenticado.
    """
    from apps.chat.services.audio import AudioService

    audio_data = payload.get("audio") or ""
    text = await AudioService.transcribe_audio_async(audio_data)
    return {"text": text, "transcription": text}


@speech_router.post("/tts", auth=auth_required)
async def speech_tts(request: HttpRequest, payload: dict):
    """
    Converte texto em áudio via Edge TTS para o aluno autenticado.
    """
    from apps.chat.services.audio import AudioService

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

    safe_limit = max(1, min(int(limit or 50), 100))
    from apps.activities.models import PronunciationHistory
    qs = PronunciationHistory.objects.filter(username=user.username).order_by("-created_at")[:safe_limit]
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

