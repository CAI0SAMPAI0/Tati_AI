import base64
import json
import queue
import threading
from typing import Optional

from adrf.views import APIView as AsyncAPIView
from asgiref.sync import sync_to_async
from django.core.cache import cache
from django.db import close_old_connections
from django.http import StreamingHttpResponse
from drf_spectacular.utils import OpenApiTypes, extend_schema
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.authentication.authentication import (
    JWTAuthentication,
    OptionalJWTAuthentication,
)
from apps.chat.models import Conversation
from apps.chat.serializers import (
    CreateConversationSerializer,
    EditMessageSerializer,
    PublicLevelingStartSerializer,
    PublicLevelingStepSerializer,
    PublicLevelingSubmitSerializer,
    PublicLevelingTranscribeSerializer,
    SendMessageSerializer,
    TranscribeSerializer,
    TTSSerializer,
    WordLookupSerializer,
)
from apps.chat.services import AIService, ConversationService
from shared.exceptions import DomainHttpError


def _resolve_user_accent(request, requested_accent: Optional[str]) -> str:
    if requested_accent and str(requested_accent).lower() not in ("default", ""):
        return str(requested_accent)
    user = getattr(request, "user", None)
    if user and getattr(user, "is_authenticated", False):
        prof = getattr(user, "profile", None)
        if isinstance(prof, dict):
            pref = prof.get("preferred_accent") or prof.get("accent")
            if pref:
                return str(pref)
    return "en-US"


# ACCENTS & CONVERSATIONS


class ChatAccentsView(APIView):
    authentication_classes = [OptionalJWTAuthentication]
    permission_classes = [AllowAny]

    @extend_schema(tags=["Teacher Tati AI Chat"], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        from shared.omnivoice_service import OmniVoiceService

        teacher_taty_active = OmniVoiceService.is_teacher_taty_accent_available()
        prof = OmniVoiceService.get_profile_record() if teacher_taty_active else None
        return Response(
            {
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
        )


class ConversationsView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=["Teacher Tati AI Chat"],
        responses={200: OpenApiTypes.OBJECT},
    )
    def get(self, request):
        return Response(ConversationService.list_conversations(request.user))

    @extend_schema(
        tags=["Teacher Tati AI Chat"],
        request=CreateConversationSerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        serializer = CreateConversationSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        vd = serializer.validated_data
        payload = {
            "title": vd.get("title") or "New Conversation",
            "model": vd.get("model") or "groq/openai/gpt-oss-20b",
            "is_simulation": bool(vd.get("is_simulation", False)),
            "simulation_id": vd.get("simulation_id") or None,
        }
        return Response(ConversationService.create_conversation(request.user, payload))

    @extend_schema(
        tags=["Teacher Tati AI Chat"],
        responses={200: OpenApiTypes.OBJECT},
    )
    def delete(self, request):
        return Response(ConversationService.delete_all_conversations(request.user))


class ConversationDetailView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(tags=["Teacher Tati AI Chat"], responses={200: OpenApiTypes.OBJECT})
    def delete(self, request, conversation_id: str):
        return Response(
            ConversationService.delete_conversation(request.user, conversation_id)
        )


class ConversationMessagesView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(tags=["Teacher Tati AI Chat"], responses={200: OpenApiTypes.OBJECT})
    def get(self, request, conversation_id: str):
        return Response(ConversationService.get_messages(request.user, conversation_id))


class ConversationMessageEditView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=["Teacher Tati AI Chat"],
        request=EditMessageSerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    def patch(self, request, conversation_id: str, message_id: str):
        serializer = EditMessageSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        vd = serializer.validated_data
        return Response(
            ConversationService.edit_message(
                request.user,
                conversation_id,
                message_id,
                vd["content"],
                accent=vd.get("accent"),
            )
        )


class ConversationSummaryView(AsyncAPIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(tags=["Teacher Tati AI Chat"], responses={200: OpenApiTypes.OBJECT})
    async def get(self, request, conversation_id: str):
        lang = request.GET.get("lang") or "pt"
        res = await sync_to_async(ConversationService.get_summary)(
            request.user, conversation_id, lang=lang
        )
        return Response(res)


# LEVELING AUTENTICADO & PÚBLICO


class LevelingStartView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=["Teacher Tati AI Chat"],
        request=OpenApiTypes.OBJECT,
        responses={200: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        from apps.chat.leveling import LevelingService

        body = request.data if isinstance(request.data, dict) else {}
        return Response(
            LevelingService.start_leveling_session(
                user=request.user,
                total_questions=body.get("total_questions"),
                count_per_level=body.get("count_per_level"),
                accent=body.get("accent"),
            )
        )


class LevelingFinishView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=["Teacher Tati AI Chat"],
        request=OpenApiTypes.OBJECT,
        responses={200: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        from apps.chat.leveling import LevelingService

        body = request.data if isinstance(request.data, dict) else {}
        return Response(
            LevelingService.finish_leveling_early(
                request.user,
                conversation_id=body.get("conversation_id", ""),
                accent=body.get("accent"),
            )
        )


class LevelingStatusView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(tags=["Teacher Tati AI Chat"], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        user = request.user
        prof = user.profile if isinstance(getattr(user, "profile", None), dict) else {}
        active = prof.get("active_leveling")
        history = prof.get("leveling_history") or []
        has_completed = bool(
            (isinstance(history, list) and len(history) > 0)
            or prof.get("has_completed_leveling")
        )

        if not has_completed and not active:
            if (
                Conversation.objects.filter(
                    username=user.username, title__icontains="leveling"
                ).exists()
                or Conversation.objects.filter(
                    username=user.username, title__icontains="nivelamento"
                ).exists()
            ):
                has_completed = True

        if isinstance(active, dict) and not active.get("completed", False):
            return Response(
                {
                    "active": True,
                    "has_completed": has_completed,
                    "never_taken": False,
                    "conversation_id": active.get("conversation_id"),
                    "current_index": active.get("current_index", 0),
                    "total_questions": active.get("total_questions", 0),
                    "started_at": active.get("started_at"),
                }
            )
        return Response(
            {
                "active": False,
                "has_completed": has_completed,
                "never_taken": not (has_completed or bool(active)),
            }
        )


class PublicLevelingStartView(APIView):
    authentication_classes = [OptionalJWTAuthentication]
    permission_classes = [AllowAny]

    @extend_schema(
        tags=["Teacher Tati AI Chat"],
        request=PublicLevelingStartSerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        from apps.chat.leveling import LevelingService

        serializer = PublicLevelingStartSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        vd = serializer.validated_data
        return Response(
            LevelingService.start_public_leveling_session(
                total_questions=vd.get("total_questions") or 8,
                count_per_level=vd.get("count_per_level"),
                accent=vd.get("accent") or "en-US",
            )
        )


class PublicLevelingStepView(APIView):
    authentication_classes = [OptionalJWTAuthentication]
    permission_classes = [AllowAny]

    @extend_schema(
        tags=["Teacher Tati AI Chat"],
        request=PublicLevelingStepSerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        from apps.chat.leveling import LevelingService

        serializer = PublicLevelingStepSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        vd = serializer.validated_data
        answer_text = (vd.get("user_text") or vd.get("message") or "").strip()
        if not answer_text:
            raise DomainHttpError(400, "Answer text is required.")

        return Response(
            LevelingService.process_public_leveling_step(
                session_id=vd["session_id"],
                user_text=answer_text,
                accent=vd.get("accent") or "en-US",
            )
        )


class PublicLevelingTranscribeView(AsyncAPIView):
    authentication_classes = [OptionalJWTAuthentication]
    permission_classes = [AllowAny]

    @extend_schema(
        tags=["Teacher Tati AI Chat"],
        request=PublicLevelingTranscribeSerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    async def post(self, request):
        from apps.chat.services.audio import AudioService

        serializer = PublicLevelingTranscribeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        vd = serializer.validated_data

        session_id = (vd.get("session_id") or "").strip()
        if not session_id:
            raise DomainHttpError(400, "Session ID is required.")

        session = await cache.aget(f"public_cefr_session_{session_id}")
        if not session or not isinstance(session, dict):
            raise DomainHttpError(404, "Public CEFR session not found or expired.")

        quota_key = f"public_cefr_stt_count_{session_id}"
        used_count = int((await cache.aget(quota_key)) or 0)
        if used_count >= 40:
            raise DomainHttpError(
                429, "Transcription limit reached for this assessment session."
            )

        raw_audio = (vd.get("audio") or "").strip()
        if not raw_audio:
            raise DomainHttpError(400, "Audio payload is required.")

        pure_b64 = raw_audio.split(",")[-1].strip() if "," in raw_audio else raw_audio
        if len(pure_b64) > 7_000_000:
            raise DomainHttpError(413, "Audio recording exceeds the 5 MB limit.")

        try:
            decoded = base64.b64decode(pure_b64, validate=False)
        except Exception:
            raise DomainHttpError(400, "Invalid base64 audio payload.")

        if len(decoded) < 100:
            return Response({"ok": True, "text": "", "transcription": ""})
        if len(decoded) > 5 * 1024 * 1024:
            raise DomainHttpError(413, "Audio recording exceeds the 5 MB limit.")

        await cache.aset(quota_key, used_count + 1, timeout=86400)
        text = await AudioService.transcribe_audio_async(
            decoded,
            prompt="CEFR English level placement test spoken response in English.",
            language="en",
        )
        return Response({"ok": True, "text": text, "transcription": text})


class PublicLevelingSubmitView(APIView):
    authentication_classes = [OptionalJWTAuthentication]
    permission_classes = [AllowAny]

    @extend_schema(
        tags=["Teacher Tati AI Chat"],
        request=PublicLevelingSubmitSerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        from apps.chat.leveling import LevelingService

        serializer = PublicLevelingSubmitSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        vd = serializer.validated_data
        student_name = (vd.get("name") or vd.get("full_name") or "").strip()
        if not student_name:
            raise DomainHttpError(400, "Name is required.")

        return Response(
            LevelingService.submit_public_leveling(
                session_id=vd["session_id"],
                name=student_name,
                email=vd["email"],
                create_account=bool(vd.get("create_account", False)),
                username=vd.get("username"),
                password=vd.get("password"),
            )
        )


# ENVIO DE MENSAGEM, STREAMING SSE, TTS, STT & WORD LOOKUP


class SendChatMessageView(AsyncAPIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=["Teacher Tati AI Chat"],
        request=SendMessageSerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    async def post(self, request):
        serializer = SendMessageSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        vd = serializer.validated_data
        msg_text = vd.get("message") or vd.get("content") or ""

        res = await sync_to_async(AIService.generate_reply)(
            user=request.user,
            conversation_id=vd.get("conversation_id"),
            user_text=msg_text,
            difficulty=vd.get("current_difficulty"),
            accent=vd.get("accent"),
            user_audio_b64=vd.get("user_audio_b64"),
        )
        reply_text = res.get("reply") if isinstance(res, dict) else str(res)
        audio_b64 = res.get("audio_b64") if isinstance(res, dict) else ""
        return Response(
            {
                "ok": True,
                "reply": reply_text,
                "role": "assistant",
                "audio": audio_b64,
                "audio_b64": audio_b64,
                "id": res.get("id") if isinstance(res, dict) else None,
                "user_message_id": (
                    res.get("user_message_id") if isinstance(res, dict) else None
                ),
            }
        )


class SendChatMessageStreamView(APIView):
    """Streaming SSE token-a-token para o chat HTTP (`/chat/message/stream`)."""

    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=["Teacher Tati AI Chat"],
        request=SendMessageSerializer,
        responses={200: OpenApiTypes.STR},
    )
    def post(self, request):
        serializer = SendMessageSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        vd = serializer.validated_data
        msg_text = vd.get("message") or vd.get("content") or ""
        user = request.user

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
                        conversation_id=vd.get("conversation_id"),
                        user_text=msg_text,
                        difficulty=vd.get("current_difficulty"),
                        accent=vd.get("accent"),
                        user_audio_b64=vd.get("user_audio_b64"),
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
                                "user_message_id": (
                                    res.get("user_message_id")
                                    if isinstance(res, dict)
                                    else None
                                ),
                            }
                        )
                except Exception as exc:
                    if not cancelled.is_set():
                        q.put({"type": "error", "message": str(exc)})
                finally:
                    close_old_connections()
                    q.put(None)

            threading.Thread(target=worker, daemon=True).start()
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

        response = StreamingHttpResponse(
            event_stream(), content_type="text/event-stream"
        )
        response["Cache-Control"] = "no-cache"
        response["X-Accel-Buffering"] = "no"
        return response


class SynthesizeVoiceView(AsyncAPIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=["Teacher Tati AI Chat"],
        request=TTSSerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    async def post(self, request):
        from apps.chat.services.audio import AudioService

        serializer = TTSSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        vd = serializer.validated_data
        text = vd.get("text") or vd.get("message") or ""
        accent = _resolve_user_accent(request, vd.get("accent"))
        audio_b64 = await AudioService.text_to_speech_async(text, accent=accent)
        return Response(
            {
                "audio": audio_b64,
                "audio_b64": audio_b64,
                "accent": accent,
                "duration_seconds": 2.0,
            }
        )


class TranscribeVoiceView(AsyncAPIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=["Teacher Tati AI Chat"],
        request=TranscribeSerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    async def post(self, request):
        from apps.chat.services.audio import AudioService

        serializer = TranscribeSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        text = await AudioService.transcribe_audio_async(
            serializer.validated_data.get("audio") or ""
        )
        return Response({"text": text, "transcription": text})


class WordLookupView(AsyncAPIView):
    authentication_classes = [OptionalJWTAuthentication]
    permission_classes = [AllowAny]

    @extend_schema(tags=["Teacher Tati AI Chat"], responses={200: OpenApiTypes.OBJECT})
    async def get(self, request):
        from apps.chat.services.word_lookup import WordLookupService

        word = (request.GET.get("word") or "").strip()
        if not word:
            raise DomainHttpError(400, "Parâmetro 'word' é obrigatório.")
        accent = _resolve_user_accent(request, request.GET.get("accent"))
        return Response(
            await sync_to_async(WordLookupService.lookup)(word, accent=accent)
        )

    @extend_schema(
        tags=["Teacher Tati AI Chat"],
        request=WordLookupSerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    async def post(self, request):
        from apps.chat.services.word_lookup import WordLookupService

        serializer = WordLookupSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        vd = serializer.validated_data
        accent = _resolve_user_accent(request, vd.get("accent"))
        return Response(
            await sync_to_async(WordLookupService.lookup)(vd["word"], accent=accent)
        )
