import logging

from adrf.views import APIView as AsyncAPIView
from asgiref.sync import sync_to_async
from drf_spectacular.utils import extend_schema
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.authentication.authentication import (
    JWTAuthentication,
    OptionalJWTAuthentication,
)
from apps.authentication.permissions import IsTeacherOrStaff
from shared.exceptions import DomainHttpError as HttpError
from shared.text_utils import is_cefr_allowed_for_user

from ..models import PronunciationHistory
from ..serializers import (
    PronunciationVerifyInputSerializer,
    SpeechTranscribeInputSerializer,
    SpeechTtsInputSerializer,
    TrimestralExamStartInputSerializer,
    TrimestralExamSubmitInputSerializer,
)
from ..services import SpeechService
from ..services.grammar import GrammarService
from ._utils import dump_output, optional_user

logger = logging.getLogger(__name__)


class GrammarTopicsView(APIView):
    authentication_classes = [OptionalJWTAuthentication]
    permission_classes = [AllowAny]

    @extend_schema(tags=["Grammar"])
    def get(self, request):
        auth_user = optional_user(request)
        topic = request.query_params.get("topic") or None
        level = request.query_params.get("level") or "ALL"
        res = GrammarService.get_grammar(topic, level)
        if isinstance(res, dict) and isinstance(res.get("topics"), list):
            return Response(
                {
                    **res,
                    "topics": [
                        t
                        for t in res["topics"]
                        if is_cefr_allowed_for_user(auth_user, t.get("level"))
                    ],
                }
            )
        if isinstance(res, dict) and res.get("level"):
            if not is_cefr_allowed_for_user(auth_user, res.get("level")):
                raise HttpError(
                    403, "Este conteúdo pertence a um nível acima do seu nível atual."
                )
        return Response(res)


class GrammarCacheClearView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Grammar"], request=None)
    def post(self, request):
        return Response({"ok": True, "message": "Grammar cache cleared"})


class VerifyPronunciationView(AsyncAPIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=["Speech & Pronunciation"], request=PronunciationVerifyInputSerializer
    )
    async def post(self, request):
        ser = PronunciationVerifyInputSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        data = ser.validated_data

        try:
            user = getattr(request, "user", None)
            streak_info = None
            if user and hasattr(user, "username"):
                try:
                    from apps.users.services import StreakService

                    rec = await sync_to_async(StreakService.record_activity)(user)
                    streak_info = {
                        "current_streak": rec["current_streak"],
                        "streak_extended": rec["streak_extended"],
                    }
                except Exception as streak_err:
                    logger.debug(
                        f"[SpeechAPI] Erro ao registrar ofensiva/streak: {streak_err}"
                    )

            user_accent = data.get("accent")
            if not user_accent and user and hasattr(user, "profile"):
                prof = user.profile if isinstance(user.profile, dict) else {}
                user_accent = prof.get("preferred_accent") or prof.get("accent")
            user_accent = user_accent or "en-US"

            effective_target = (
                data.get("target_phrase")
                or data.get("target_text")
                or data.get("reference_text")
            )
            effective_audio = data.get("audio") or data.get("audio_b64")

            res = await SpeechService.verify_pronunciation_async(
                target=effective_target,
                spoken=data.get("spoken_phrase"),
                threshold=data.get("accuracy_threshold") or 70.0,
                audio_b64=effective_audio,
                reference_text=data.get("reference_text") or data.get("target_text"),
                accent=user_accent,
                mode=data.get("mode"),
            )

            res_metadata = res.get("metadata")
            if streak_info and isinstance(res_metadata, dict):
                res_metadata["streak"] = streak_info

            if user and hasattr(user, "username"):
                try:
                    target = effective_target or ""
                    spoken = res.get("transcription") or data.get("spoken_phrase") or ""
                    resolved_mode = data.get("mode") or ("preset" if target else "free")
                    display_target = target or spoken
                    if not display_target:
                        display_target = (
                            "Áudio sem fala detectada"
                            if resolved_mode == "preset"
                            else (
                                "Frase Escrita"
                                if resolved_mode == "write"
                                else "Fala Livre"
                            )
                        )
                    words_serialized = [
                        dump_output(w) for w in (res.get("words") or [])
                    ]
                    score_val = res.get("score", 0.0)
                    await sync_to_async(PronunciationHistory.objects.create)(
                        username=user.username,
                        target_phrase=display_target,
                        spoken_phrase=spoken,
                        score=score_val,
                        accuracy_score=(
                            res_metadata.get("accuracy_score", score_val)
                            if isinstance(res_metadata, dict)
                            else score_val
                        ),
                        fluency_score=(
                            res_metadata.get("fluency_score", 0.0)
                            if isinstance(res_metadata, dict)
                            else 0.0
                        ),
                        words_result=words_serialized,
                        feedback=res.get("feedback") or "",
                        accent=user_accent,
                        mode=resolved_mode,
                        user_audio_b64=effective_audio or "",
                    )
                    from shared.cache import invalidate_dashboard_reports_caches

                    await sync_to_async(invalidate_dashboard_reports_caches)(
                        user.username
                    )
                except Exception as save_err:
                    logger.warning(f"Erro ao salvar historico de pronuncia: {save_err}")

            return Response(dump_output(res))
        except Exception as e:
            logger.error(f"[SpeechAPI] Erro ao verificar pronúncia: {e}", exc_info=True)
            target = data.get("target_phrase") or data.get("reference_text") or ""
            return Response(
                {
                    "score": 0.0,
                    "transcription": data.get("spoken_phrase") or "",
                    "words": [],
                    "feedback": "Could not process pronunciation at this moment. Please try again.",
                    "pedagogical_tip": "",
                    "suggested_sentence": "",
                    "correct_audio": "",
                    "target": target,
                    "recognized": data.get("spoken_phrase") or "",
                    "is_correct": False,
                    "metadata": {"accuracy_score": 0.0, "fluency_score": 0.0},
                }
            )


class SpeechTranscribeView(AsyncAPIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=["Speech & Pronunciation"], request=SpeechTranscribeInputSerializer
    )
    async def post(self, request):
        from apps.chat.services.audio import AudioService

        audio_data = (request.data or {}).get("audio") or ""
        text = await AudioService.transcribe_audio_async(audio_data)
        return Response({"text": text, "transcription": text})


class SpeechTtsView(AsyncAPIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(tags=["Speech & Pronunciation"], request=SpeechTtsInputSerializer)
    async def post(self, request):
        from apps.chat.services.audio import AudioService

        payload = request.data if isinstance(request.data, dict) else {}
        text = payload.get("text") or ""
        accent = payload.get("accent") or "en-US"
        audio_b64 = await AudioService.text_to_speech_async(text, accent=accent)
        return Response({"audio": audio_b64, "audio_b64": audio_b64})


class PronunciationHistoryView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(tags=["Speech & Pronunciation"])
    def get(self, request):
        user = getattr(request, "user", None)
        if not user or not hasattr(user, "username"):
            return Response([])
        try:
            limit = int(request.query_params.get("limit", 50) or 50)
        except (TypeError, ValueError):
            limit = 50
        safe_limit = max(1, min(limit, 100))
        qs = PronunciationHistory.objects.filter(username=user.username).order_by(
            "-created_at"
        )[:safe_limit]
        return Response(
            [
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
        )


class TrimestralExamStatusView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(tags=["Exams"])
    def get(self, request):
        from ..exams import TrimestralExamService

        return Response(dump_output(TrimestralExamService.get_status(request.user)))


class TrimestralExamStartView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(tags=["Exams"], request=TrimestralExamStartInputSerializer)
    def post(self, request):
        from ..exams import TrimestralExamService, is_user_authorized

        if not is_user_authorized(request.user):
            raise HttpError(
                403,
                "Os exames trimestrais estão em fase de testes e serão liberados em breve para todos os alunos.",
            )

        ser = TrimestralExamStartInputSerializer(data=request.data or {})
        ser.is_valid(raise_exception=True)
        num_questions = int(ser.validated_data.get("num_questions") or 10)
        force = bool(ser.validated_data.get("force", False)) and bool(
            getattr(request.user, "is_teacher", False)
        )

        try:
            res = TrimestralExamService.start_or_get_exam(
                request.user, num_questions=num_questions, force=force
            )
            return Response(dump_output(res))
        except PermissionError as pe:
            raise HttpError(403, str(pe))
        except ValueError as ve:
            raise HttpError(400, str(ve))
        except Exception as e:
            logger.error(
                f"[ExamsAPI] Erro ao iniciar exame trimestral: {e}", exc_info=True
            )
            raise HttpError(500, f"Erro ao gerar exame trimestral: {e}")


class TrimestralExamCurrentView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(tags=["Exams"])
    def get(self, request):
        from ..exams import TrimestralExamService, is_user_authorized

        if not is_user_authorized(request.user):
            raise HttpError(403, "Acesso restrito.")

        current = TrimestralExamService.get_current_active_exam(request.user)
        if not current:
            raise HttpError(404, "Nenhum exame trimestral em andamento no momento.")
        return Response(dump_output(current))


class TrimestralExamSubmitView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(tags=["Exams"], request=TrimestralExamSubmitInputSerializer)
    def post(self, request):
        from ..exams import TrimestralExamService, is_user_authorized

        if not is_user_authorized(request.user):
            raise HttpError(403, "Acesso restrito.")

        ser = TrimestralExamSubmitInputSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        try:
            res = TrimestralExamService.submit_exam(
                request.user,
                ser.validated_data["exam_id"],
                ser.validated_data["answers"],
            )
            return Response(dump_output(res))
        except PermissionError as pe:
            raise HttpError(403, str(pe))
        except ValueError as ve:
            raise HttpError(400, str(ve))
        except Exception as e:
            logger.error(
                f"[ExamsAPI] Erro ao submeter exame trimestral: {e}", exc_info=True
            )
            raise HttpError(500, f"Erro ao processar submissão do exame: {e}")


class TrimestralExamHistoryView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(tags=["Exams"])
    def get(self, request):
        from ..exams import TrimestralExamService

        return Response(dump_output(TrimestralExamService.get_history(request.user)))


class TrimestralExamResetView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Exams"], request=None)
    def post(self, request):
        from ..exams import TrimestralExamService

        TrimestralExamService.reset_user_exams(request.user)
        return Response(
            {
                "success": True,
                "message": "Exames trimestrais resetados com sucesso para testes.",
            }
        )


class TrimestralExamDetailView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(tags=["Exams"])
    def get(self, request, exam_id: str):
        from ..exams import TrimestralExamService

        detail = TrimestralExamService.get_exam_detail(request.user, exam_id)
        if not detail:
            raise HttpError(404, "Exame não encontrado.")
        return Response(dump_output(detail))
