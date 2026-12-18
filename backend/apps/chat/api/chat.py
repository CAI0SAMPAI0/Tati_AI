import json
from typing import Optional

from django.contrib.auth import get_user_model
from django.http import HttpRequest
from ninja import Router

from apps.authentication.security import auth_optional, auth_required

from ..schemas import (
    ConversationOut,
    CreateConversationInput,
    MessageOut,
    EditMessageInput,
    SendMessageInput,
    PublicLevelingStartInput,
    PublicLevelingStepInput,
    PublicLevelingTranscribeInput,
    PublicLevelingSubmitInput,
)
from ..services import AIService, ConversationService

User = get_user_model()
chat_router = Router(tags=["Teacher Tati AI Chat"])


#    CONVERSAS & HISTÓRICO                                              


@chat_router.get("/accents", auth=auth_optional)
def get_available_accents(request: HttpRequest):
    """
    Retorna disponibilidade de accents clonados (ex.: 'teacher_taty' via VoiceStudio/OmniVoice).
    Em produção permanece desativado até a Tatiana gravar e ativar sua voz no painel do agente.
    """
    from shared.omnivoice_service import OmniVoiceService

    teacher_taty_active = OmniVoiceService.is_teacher_taty_accent_available()
    prof = OmniVoiceService.get_profile_record() if teacher_taty_active else None
    return {
        "teacher_taty_enabled": teacher_taty_active,
        "custom_accents": (
            [
                {
                    "id": "teacher_taty",
                    "label": (prof or {}).get("display_name") or "Teacher Taty",
                    "shortLabel": "Taty",
                    "desc": "Cloned Voice (Teacher Taty)",
                    "flag": "💜",
                }
            ]
            if teacher_taty_active
            else []
        ),
    }


@chat_router.get("/conversations", response=list[ConversationOut], auth=auth_required)
def list_conversations(request: HttpRequest):
    """
    Lista todas as conversas do aluno com a Teacher Tati.
    """
    return ConversationService.list_conversations(request.auth)


@chat_router.post("/conversations", response=ConversationOut, auth=auth_required)
def create_conversation(request: HttpRequest, payload: CreateConversationInput):
    """
    Inicia uma nova sessão de conversação com a Teacher Tati.
    """
    return ConversationService.create_conversation(request.auth, payload)


#    TESTE DE NIVELAMENTO CEFR (DIAGNÓSTICO)                           


@chat_router.post("/leveling/start", auth=auth_required)
def start_leveling_assessment(request: HttpRequest):
    """
    Inicia o Teste de Nivelamento CEFR oficial da Teacher Tati com base nos questionários diagnósticos.
    Permite definir quantas perguntas o aluno deseja responder (total_questions).
    """
    from ..leveling import LevelingService
    body = {}
    if request.body:
        try:
            body = json.loads(request.body.decode("utf-8"))
        except Exception:
            pass

    total_questions = body.get("total_questions")
    count_per_level = body.get("count_per_level")
    accent = body.get("accent")

    return LevelingService.start_leveling_session(
        user=request.auth,
        total_questions=total_questions,
        count_per_level=count_per_level,
        accent=accent,
    )


@chat_router.post("/leveling/finish", auth=auth_required)
def finish_leveling_assessment(request: HttpRequest):
    """
    Encerra antecipadamente o teste de nivelamento ativo (equivalente ao comando /finish).
    """
    from ..leveling import LevelingService
    body = {}
    if request.body:
        try:
            body = json.loads(request.body.decode("utf-8"))
        except Exception:
            pass

    conversation_id = body.get("conversation_id", "")
    accent = body.get("accent")
    return LevelingService.finish_leveling_early(request.auth, conversation_id=conversation_id, accent=accent)


@chat_router.get("/leveling/status", auth=auth_required)
def get_leveling_status(request: HttpRequest):
    """
    Retorna o status atual da sessão de nivelamento do aluno, se houver.
    """
    user = request.auth
    prof = (
        getattr(user, "profile", {})
        if isinstance(getattr(user, "profile", None), dict)
        else {}
    )
    active = prof.get("active_leveling")
    history = prof.get("leveling_history") or []
    has_completed = bool(
        (isinstance(history, list) and len(history) > 0)
        or prof.get("has_completed_leveling")
    )

    if not has_completed and not active:
        from ..models import Conversation

        if (
            Conversation.objects.filter(username=user.username, title__icontains="leveling").exists()
            or Conversation.objects.filter(username=user.username, title__icontains="nivelamento").exists()
        ):
            has_completed = True

    if isinstance(active, dict) and not active.get("completed", False):
        return {
            "active": True,
            "has_completed": has_completed,
            "never_taken": False,
            "conversation_id": active.get("conversation_id"),
            "current_index": active.get("current_index", 0),
            "total_questions": active.get("total_questions", 0),
            "started_at": active.get("started_at"),
        }
    return {
        "active": False,
        "has_completed": has_completed,
        "never_taken": not (has_completed or bool(active)),
    }


#    TESTE CEFR PÚBLICO (PARA VISITANTES SEM LOGIN)                    


@chat_router.post("/leveling/public/start", auth=auth_optional)
def start_public_leveling(request: HttpRequest, payload: Optional[PublicLevelingStartInput] = None):
    """
    Inicia o Teste CEFR para visitante externo sem exigir autenticação.
    """
    from ..leveling import LevelingService

    total_q = payload.total_questions if payload else 8
    count_per_level = payload.count_per_level if payload else None
    accent = payload.accent if payload else "en-US"

    return LevelingService.start_public_leveling_session(
        total_questions=total_q,
        count_per_level=count_per_level,
        accent=accent,
    )


@chat_router.post("/leveling/public/step", auth=auth_optional)
def step_public_leveling(request: HttpRequest, payload: PublicLevelingStepInput):
    """
    Processa resposta de visitante no teste de nivelamento público.
    """
    from ninja.errors import HttpError
    from ..leveling import LevelingService

    answer_text = (payload.user_text or payload.message or "").strip()
    if not answer_text:
        raise HttpError(400, "Answer text is required.")

    return LevelingService.process_public_leveling_step(
        session_id=payload.session_id,
        user_text=answer_text,
        accent=payload.accent,
    )


@chat_router.post("/leveling/public/transcribe", auth=auth_optional)
async def transcribe_public_leveling_voice(request: HttpRequest, payload: PublicLevelingTranscribeInput):
    """
    Transcreve áudio de visitante durante uma sessão ativa do Teste CEFR público
    usando Whisper Large V3 / Gemini STT assíncrono (fallback universal para qualquer navegador).
    """
    import base64
    from django.core.cache import cache
    from ninja.errors import HttpError
    from ..services.audio import AudioService

    session_id = (payload.session_id or "").strip()
    if not session_id:
        raise HttpError(400, "Session ID is required.")

    session = await cache.aget(f"public_cefr_session_{session_id}")
    if not session or not isinstance(session, dict):
        raise HttpError(404, "Public CEFR session not found or expired.")

    # Limite de uso por sessão para evitar abuso de STT público (até 40 transcrições por teste)
    quota_key = f"public_cefr_stt_count_{session_id}"
    used_count = int((await cache.aget(quota_key)) or 0)
    if used_count >= 40:
        raise HttpError(429, "Transcription limit reached for this assessment session.")

    raw_audio = (payload.audio or "").strip()
    if not raw_audio:
        raise HttpError(400, "Audio payload is required.")

    pure_b64 = raw_audio.split(",")[-1].strip() if "," in raw_audio else raw_audio
    # 5 MB decoded ~= 6.7 MB base64
    if len(pure_b64) > 7_000_000:
        raise HttpError(413, "Audio recording exceeds the 5 MB limit.")

    try:
        decoded = base64.b64decode(pure_b64, validate=False)
    except Exception:
        raise HttpError(400, "Invalid base64 audio payload.")

    if len(decoded) < 100:
        return {"ok": True, "text": "", "transcription": ""}
    if len(decoded) > 5 * 1024 * 1024:
        raise HttpError(413, "Audio recording exceeds the 5 MB limit.")

    await cache.aset(quota_key, used_count + 1, timeout=86400)

    text = await AudioService.transcribe_audio_async(
        decoded,
        prompt="CEFR English level placement test spoken response in English.",
        language="en",
    )
    return {"ok": True, "text": text, "transcription": text}


@chat_router.post("/leveling/public/submit", auth=auth_optional)
def submit_public_leveling(request: HttpRequest, payload: PublicLevelingSubmitInput):
    """
    Finaliza o teste CEFR do visitante, envia PDF por e-mail e cria conta como Lead se solicitado.
    """
    from ninja.errors import HttpError
    from ..leveling import LevelingService

    student_name = (payload.name or payload.full_name or "").strip()
    if not student_name:
        raise HttpError(400, "Name is required.")

    return LevelingService.submit_public_leveling(
        session_id=payload.session_id,
        name=student_name,
        email=payload.email,
        create_account=payload.create_account,
        username=payload.username,
        password=payload.password,
    )


@chat_router.get(
    "/conversations/{conversation_id}/messages",
    response=list[MessageOut],
    auth=auth_required,
)
def get_messages(request: HttpRequest, conversation_id: str):
    """
    Retorna o histórico completo de mensagens trocadas na conversa.
    """
    return ConversationService.get_messages(request.auth, conversation_id)


@chat_router.patch(
    "/conversations/{conversation_id}/messages/{message_id}",
    auth=auth_required,
)
def edit_message(
    request: HttpRequest,
    conversation_id: str,
    message_id: str,
    payload: EditMessageInput,
):
    """
    Edita o conteúdo de uma mensagem enviada pelo usuário, apaga a resposta anterior e gera uma nova resposta da IA.
    """
    return ConversationService.edit_message(
        request.auth,
        conversation_id,
        message_id,
        payload.content,
        accent=payload.accent,
    )


@chat_router.delete("/conversations", auth=auth_required)
def delete_all_conversations(request: HttpRequest):
    """
    Remove todas as conversas do aluno logado de forma atômica e rápida.
    """
    return ConversationService.delete_all_conversations(request.auth)


@chat_router.delete("/conversations/{conversation_id}", auth=auth_required)
def delete_conversation(request: HttpRequest, conversation_id: str):
    """
    Remove uma sessão de conversa e seu histórico associado.
    """
    return ConversationService.delete_conversation(request.auth, conversation_id)


@chat_router.get("/conversations/{conversation_id}/summary", auth=auth_required)
async def get_conversation_summary(
    request: HttpRequest, conversation_id: str, lang: str | None = "pt"
):
    """
    Gera um resumo pedagógico detalhado da sessão de conversa em inglês de forma assíncrona.
    """
    from asgiref.sync import sync_to_async

    return await sync_to_async(ConversationService.get_summary)(
        request.auth, conversation_id, lang=lang or "pt"
    )


#    ENVIO DE MENSAGEM & RESPOSTA DA IA                                 


@chat_router.post("", auth=auth_required)
@chat_router.post("/", auth=auth_required)
@chat_router.post("/message", auth=auth_required)
async def send_chat_message(request: HttpRequest, payload: SendMessageInput):
    """
    Envia uma mensagem do aluno e gera a resposta contextual da Teacher Tati acompanhada do áudio falado.
    """
    from asgiref.sync import sync_to_async

    res = await sync_to_async(AIService.generate_reply)(
        user=request.auth,
        conversation_id=payload.conversation_id,
        user_text=payload.message,
        difficulty=payload.current_difficulty,
        accent=getattr(payload, "accent", None),
        user_audio_b64=getattr(payload, "user_audio_b64", None),
    )
    reply_text = res.get("reply") if isinstance(res, dict) else str(res)
    audio_b64 = res.get("audio_b64") if isinstance(res, dict) else ""
    return {
        "ok": True,
        "reply": reply_text,
        "role": "assistant",
        "audio": audio_b64,
        "audio_b64": audio_b64,
        "id": res.get("id") if isinstance(res, dict) else None,
        "user_message_id": res.get("user_message_id") if isinstance(res, dict) else None,
    }


@chat_router.post("/message/stream", auth=auth_required)
def send_chat_message_stream(request: HttpRequest, payload: SendMessageInput):
    """
    Endpoint SSE (Server-Sent Events) que transmite a resposta da Teacher Tati token por token
    em tempo real, seguido pelo áudio sintetizado (TTS) e os IDs definitivos do banco,
    eliminando esperas bloqueantes e recarregamentos extras do histórico.
    """
    from django.db import close_old_connections
    from django.http import StreamingHttpResponse
    import queue
    import threading

    user = request.auth

    def event_stream():
        q: "queue.Queue[Optional[dict]]" = queue.Queue()
        cancelled = threading.Event()

        def on_token(tok: str):
            if tok and not cancelled.is_set():
                q.put({"type": "token", "token": tok})

        def worker():
            close_old_connections()
            try:
                res = AIService.generate_reply(
                    user=user,
                    conversation_id=payload.conversation_id,
                    user_text=payload.message,
                    difficulty=payload.current_difficulty,
                    accent=getattr(payload, "accent", None),
                    user_audio_b64=getattr(payload, "user_audio_b64", None),
                    on_token=on_token,
                )
                reply_text = res.get("reply") if isinstance(res, dict) else str(res)
                audio_b64 = res.get("audio_b64") if isinstance(res, dict) else ""
                if not cancelled.is_set():
                    q.put(
                        {
                            "type": "done",
                            "ok": True,
                            "reply": reply_text,
                            "role": "assistant",
                            "audio": audio_b64,
                            "audio_b64": audio_b64,
                            "id": res.get("id") if isinstance(res, dict) else None,
                            "user_message_id": res.get("user_message_id") if isinstance(res, dict) else None,
                        }
                    )
            except Exception as exc:
                if not cancelled.is_set():
                    q.put({"type": "error", "message": str(exc)})
            finally:
                close_old_connections()
                q.put(None)

        t = threading.Thread(target=worker, daemon=True)
        t.start()

        try:
            while True:
                try:
                    item = q.get(timeout=2.5)
                    if item is None:
                        break
                    yield f"data: {json.dumps(item, ensure_ascii=False)}\n\n"
                except queue.Empty:
                    yield f"data: {json.dumps({'type': 'ping'})}\n\n"
        finally:
            cancelled.set()

    response = StreamingHttpResponse(event_stream(), content_type="text/event-stream")
    response["Cache-Control"] = "no-cache"
    response["X-Accel-Buffering"] = "no"
    return response


from pydantic import BaseModel


class TTSInput(BaseModel):
    text: str | None = ""
    message: str | None = ""
    accent: str | None = "en-US"


class TranscribeInput(BaseModel):
    audio: str | None = ""


#    SÍNTESE DE VOZ & TTS                                               


@chat_router.post("/synthesize-voice", auth=auth_required)
@chat_router.post("/tts", auth=auth_required)
async def synthesize_voice(request: HttpRequest, payload: TTSInput):
    """
    Sintetiza áudio falado com a voz da Teacher Tati via Edge TTS assíncrono respeitando o sotaque preferido do usuário.
    """
    from ..services.audio import AudioService

    text = payload.text or payload.message or ""
    accent = payload.accent
    if not accent or str(accent).lower() in ["default", ""]:
        if (
            hasattr(request, "auth")
            and request.auth
            and hasattr(request.auth, "profile")
            and isinstance(request.auth.profile, dict)
        ):
            accent = request.auth.profile.get("preferred_accent") or request.auth.profile.get("accent")
    accent = accent or "en-US"
    audio_b64 = await AudioService.text_to_speech_async(text, accent=accent)
    return {
        "audio": audio_b64,
        "audio_b64": audio_b64,
        "accent": accent,
        "duration_seconds": 2.0,
    }


#    TRANSCRIÇÃO DE VOZ (STT)                                           


@chat_router.post("/transcribe", auth=auth_required)
async def transcribe_chat_voice(request: HttpRequest, payload: TranscribeInput):
    """
    Transcreve áudio do aluno usando Whisper Large V3 assíncrono.
    """
    from ..services.audio import AudioService

    text = await AudioService.transcribe_audio_async(payload.audio or "")
    return {"text": text, "transcription": text}


class WordLookupInput(BaseModel):
    word: str
    context: str | None = None
    accent: str | None = None


#    DICIONÁRIO & TRADUÇÃO BILÍNGUE                                     


@chat_router.get("/word-lookup", auth=auth_optional)
async def get_word_lookup(request: HttpRequest, word: str, accent: Optional[str] = None):
    """
    Busca tradução em português, definição pedagógica em inglês,
    fonética e áudio da Teacher Tati para qualquer palavra ou expressão.
    """
    from asgiref.sync import sync_to_async
    from ..services.word_lookup import WordLookupService

    resolved_accent = accent
    if not resolved_accent and hasattr(request, "auth") and request.auth and hasattr(request.auth, "profile") and isinstance(request.auth.profile, dict):
        resolved_accent = request.auth.profile.get("preferred_accent") or request.auth.profile.get("accent")

    return await sync_to_async(WordLookupService.lookup)(word, accent=resolved_accent or "en-US")


@chat_router.post("/word-lookup", auth=auth_optional)
async def post_word_lookup(request: HttpRequest, payload: WordLookupInput):
    """
    Busca tradução em português, definição pedagógica em inglês,
    fonética e áudio da Teacher Tati via POST.
    """
    from asgiref.sync import sync_to_async
    from ..services.word_lookup import WordLookupService

    resolved_accent = payload.accent
    if not resolved_accent and hasattr(request, "auth") and request.auth and hasattr(request.auth, "profile") and isinstance(request.auth.profile, dict):
        resolved_accent = request.auth.profile.get("preferred_accent") or request.auth.profile.get("accent")

    return await sync_to_async(WordLookupService.lookup)(payload.word, accent=resolved_accent or "en-US")
