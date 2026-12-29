import os
import urllib.parse

from django.core.cache import cache
from drf_spectacular.utils import extend_schema
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.authentication.authentication import JWTAuthentication
from apps.authentication.models import User
from apps.authentication.permissions import IsTeacherOrStaff
from apps.dashboard.serializers import (
    TrailAccessPolicySerializer,
    TrailAccessSerializer,
    TrailCloneSerializer,
    TrailGenerateExamSerializer,
    TrailSaveSerializer,
    TrailStepToggleSerializer,
    TrailTemplateSerializer,
    TrailUnlockBossSerializer,
    TrailVideoGenerateSerializer,
    TrailVideoSuggestScriptSerializer,
)
from shared.cache import (
    get_cache_version,
    make_cache_segment,
    sync_cache_get,
    sync_cache_set,
)
from shared.exceptions import DomainHttpError as HttpError

MAX_TRAIL_VIDEO_BYTES = 100 * 1024 * 1024  # 100 MB


class DashboardActivitiesCatalogView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Dashboard & Analytics"])
    def get(self, request):
        from apps.activities.models import Flashcard, Game
        from apps.activities.services import ExternalContentService
        from apps.chat.models import CEFRSimulation

        cat = (request.query_params.get("category") or "grammar").lower().strip()
        q = (request.query_params.get("query") or "").lower().strip()
        lvl = (request.query_params.get("level") or "all").strip().upper()

        ver = get_cache_version("dashboard_activities_catalog_ver")
        cache_key = (
            f"dashboard_activities_catalog_v{ver}_"
            f"{make_cache_segment(cat)}_"
            f"{make_cache_segment(lvl)}_"
            f"{make_cache_segment(q, 'empty')}"
        )
        cached = sync_cache_get(cache_key)
        if cached is not None:
            return Response(cached)

        results = []
        if cat in ("grammar", "vocabulary", "reading", "listening"):
            data = ExternalContentService.get_test_english_content(
                "all" if lvl == "ALL" else lvl, cat
            )
            items = data.get("items", []) if isinstance(data, dict) else []
            for it in items:
                raw_title = it.get("title", "")
                clean_title = (
                    raw_title.replace("\u2013", "-")
                    .replace("\u2014", "-")
                    .replace("\xa0", " ")
                    .strip()
                )
                if not q or q in clean_title.lower() or q in raw_title.lower():
                    direct_url = (
                        it.get("url")
                        or f"https://test-english.com/{cat}/{it.get('slug')}/"
                    )
                    results.append(
                        {
                            "id": it.get("slug") or clean_title,
                            "title": clean_title,
                            "level": it.get("level", lvl),
                            "category": cat,
                            "route": direct_url,
                        }
                    )
        elif cat in ("games", "game"):
            for g in Game.objects.all():
                if not q or q in g.title.lower():
                    results.append(
                        {
                            "id": str(g.id),
                            "title": g.title,
                            "level": getattr(g, "level", "All") or "All",
                            "category": "games",
                            "route": f"/activities?tab=games&search={urllib.parse.quote(g.title)}",
                        }
                    )
        elif cat in ("simulations", "simulation"):
            for s in CEFRSimulation.objects.all():
                topic = (
                    getattr(s, "topic", "")
                    or getattr(s, "scenario", "")
                    or "Simulation"
                )
                if not q or q in topic.lower():
                    results.append(
                        {
                            "id": str(s.id),
                            "title": topic,
                            "level": getattr(s, "level", "All") or "All",
                            "category": "simulations",
                            "route": "/voice",
                        }
                    )
        elif cat in ("flashcards", "flashcard"):
            decks = (
                Flashcard.objects.filter(is_published=True)
                .values("topic", "level")
                .distinct()
            )
            for d in decks:
                t = d.get("topic") or "General"
                if not q or q in t.lower():
                    results.append(
                        {
                            "id": f"fc_{t}",
                            "title": f"Flashcards: {t}",
                            "level": d.get("level", "All"),
                            "category": "flashcards",
                            "route": "/activities?tab=flashcards",
                        }
                    )
        elif cat in ("music", "musics"):
            data = ExternalContentService.get_test_english_content("all", "listening")
            items = data.get("items", []) if isinstance(data, dict) else []
            for it in items:
                raw_title = it.get("title", "")
                clean_title = (
                    raw_title.replace("\u2013", "-")
                    .replace("\u2014", "-")
                    .replace("\xa0", " ")
                    .strip()
                )
                if not q or q in clean_title.lower():
                    results.append(
                        {
                            "id": it.get("slug") or clean_title,
                            "title": clean_title,
                            "level": it.get("level", "All"),
                            "category": "music",
                            "route": it.get("url")
                            or f"/activities?tab=musics&search={urllib.parse.quote(clean_title)}",
                        }
                    )

        payload = {
            "success": True,
            "category": cat,
            "count": len(results),
            "items": results[:50],
        }
        sync_cache_set(cache_key, payload, ttl=600)
        return Response(payload)


class DashboardTrailTemplatesView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Dashboard & Analytics"])
    def get(self, request):
        from apps.users.services.learning_trails import TRAIL_TEMPLATES

        return Response({"success": True, "templates": TRAIL_TEMPLATES})


class DashboardStudentTrailView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Dashboard & Analytics"])
    def get(self, request, username: str):
        from apps.users.services.learning_trails import LearningTrailService

        cache_key = f"user_trail_{str(username).strip().lower()}"
        cached = cache.get(cache_key)
        if cached is not None:
            return Response(cached)

        student = User.objects.filter(username=username).first()
        if not student:
            raise HttpError(404, f"Aluno {username} não encontrado.")

        trail = LearningTrailService.get_student_trail(student)
        cache.set(cache_key, trail, timeout=300)
        return Response(trail)

    @extend_schema(tags=["Dashboard & Analytics"], request=TrailSaveSerializer)
    def post(self, request, username: str):
        from apps.users.services.learning_trails import LearningTrailService

        ser = TrailSaveSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        return Response(
            LearningTrailService.save_student_trail(
                teacher_user=request.user,
                student_username=username,
                trail_data=ser.validated_data["trail"],
                preserve_student_progress=True,
            )
        )


class DashboardStudentTrailAccessView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Dashboard & Analytics"], request=TrailAccessSerializer)
    def post(self, request, username: str):
        from apps.users.services.learning_trails import LearningTrailService

        ser = TrailAccessSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        try:
            return Response(
                LearningTrailService.set_trail_access(
                    teacher_user=request.user,
                    student_username=username,
                    is_unlocked=bool(ser.validated_data["is_unlocked"]),
                )
            )
        except ValueError as e:
            raise HttpError(404, str(e))


class DashboardStudentTrailTemplateView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Dashboard & Analytics"], request=TrailTemplateSerializer)
    def post(self, request, username: str):
        from apps.users.services.learning_trails import LearningTrailService

        ser = TrailTemplateSerializer(data=request.data or {})
        ser.is_valid(raise_exception=True)
        return Response(
            LearningTrailService.apply_template_to_student(
                teacher_user=request.user,
                student_username=username,
                template_level=ser.validated_data["level"],
            )
        )


class DashboardStudentTrailUnlockBossView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Dashboard & Analytics"], request=TrailUnlockBossSerializer)
    def post(self, request, username: str):
        from apps.users.services.learning_trails import LearningTrailService

        ser = TrailUnlockBossSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        try:
            return Response(
                LearningTrailService.unlock_boss(
                    teacher_user=request.user,
                    student_username=username,
                    phase_id=ser.validated_data["phase_id"],
                )
            )
        except ValueError as e:
            raise HttpError(400, str(e))


class DashboardStudentTrailGenerateExamView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Dashboard & Analytics"], request=TrailGenerateExamSerializer)
    def post(self, request, username: str):
        from apps.users.services.learning_trails import LearningTrailService

        ser = TrailGenerateExamSerializer(data=request.data or {})
        ser.is_valid(raise_exception=True)
        try:
            return Response(
                LearningTrailService.generate_phase_exam(
                    teacher_user=request.user,
                    student_username=username,
                    phase_id=ser.validated_data.get("phase_id"),
                    num_questions=int(ser.validated_data.get("num_questions") or 10),
                )
            )
        except ValueError as e:
            raise HttpError(400, str(e))


class DashboardStudentTrailCloneView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Dashboard & Analytics"], request=TrailCloneSerializer)
    def post(self, request, username: str):
        from apps.users.services.learning_trails import LearningTrailService

        ser = TrailCloneSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        try:
            return Response(
                LearningTrailService.clone_trail_to_students(
                    teacher_user=request.user,
                    source_username=username,
                    target_usernames=d["target_usernames"],
                    selected_phase_ids=d.get("selected_phase_ids"),
                    selected_step_ids=d.get("selected_step_ids"),
                    mode=d.get("mode") or "replace",
                    source_trail_data=d.get("source_trail"),
                )
            )
        except ValueError as e:
            raise HttpError(400, str(e))


class DashboardStudentTrailStepToggleView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Dashboard & Analytics"], request=TrailStepToggleSerializer)
    def post(self, request, username: str):
        ser = TrailStepToggleSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        raise HttpError(
            403,
            "Admins cannot manually mark student trail activities as completed. Status updates automatically via WebSocket.",
        )


class DashboardStudentTrailResetView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Dashboard & Analytics"], request=None)
    def post(self, request, username: str):
        from apps.users.services.learning_trails import LearningTrailService

        return Response(
            LearningTrailService.reset_student_trail(
                teacher_user=request.user,
                student_username=username,
            )
        )


class DashboardTrailAccessPolicyView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Dashboard & Analytics"])
    def get(self, request):
        from shared.integrations_service import StaffIntegrationsService

        policy = StaffIntegrationsService.get_learning_trail_access_policy()
        return Response({"ok": True, **policy})

    def _update(self, request):
        from apps.notifications.realtime.websocket import (
            notify_all_users,
            notify_teacher,
        )
        from shared.integrations_service import StaffIntegrationsService

        ser = TrailAccessPolicySerializer(data=request.data or {})
        ser.is_valid(raise_exception=True)
        require_payment = bool(ser.validated_data.get("require_payment", False))
        policy = StaffIntegrationsService.set_learning_trail_access_policy(
            request.user, require_payment=require_payment
        )
        try:
            notify_teacher(
                "dashboard_updated",
                {
                    "section": "learning_trails",
                    "action": "trail_policy_updated",
                    **policy,
                },
            )
            notify_all_users(
                "learning_trail_updated",
                {"require_payment_policy": require_payment},
            )
        except Exception:
            pass
        return Response({"ok": True, **policy})

    @extend_schema(tags=["Dashboard & Analytics"], request=TrailAccessPolicySerializer)
    def put(self, request):
        return self._update(request)

    @extend_schema(tags=["Dashboard & Analytics"], request=TrailAccessPolicySerializer)
    def post(self, request):
        return self._update(request)


class DashboardTrailVideoStatusView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Dashboard & Analytics"])
    def get(self, request):
        from shared.taty_video_service import TatyVideoService

        return Response({"ok": True, **TatyVideoService.get_status(user=request.user)})


class DashboardTrailVideoSuggestScriptView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(
        tags=["Dashboard & Analytics"], request=TrailVideoSuggestScriptSerializer
    )
    def post(self, request):
        from shared.taty_video_service import TatyVideoService

        ser = TrailVideoSuggestScriptSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        script = TatyVideoService.suggest_tip_script(
            activity_title=d["activity_title"],
            category=d["category"],
            level=d["level"],
            student_name=d["student_name"],
            teacher_notes=d["teacher_notes"],
            language=d["language"],
        )
        return Response({"ok": True, "script_text": script})


class DashboardTrailVideoGenerateView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Dashboard & Analytics"], request=TrailVideoGenerateSerializer)
    def post(self, request):
        from shared.taty_video_service import TatyVideoService

        ser = TrailVideoGenerateSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        res = TatyVideoService.generate_heygen_step_video(
            user=request.user,
            script_text=d["script_text"],
            speed=d["speed"],
            request=request,
        )
        if not res.get("ok"):
            raise HttpError(
                400, res.get("error") or "Não foi possível gerar o vídeo no HeyGen."
            )
        return Response(res)


class DashboardTrailVideoUploadManualView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]
    parser_classes = [MultiPartParser, FormParser]

    @extend_schema(tags=["Dashboard & Analytics"], request=None)
    def post(self, request):
        from shared.taty_video_service import TatyVideoService

        video = request.FILES.get("video") or request.FILES.get("file")
        if not video:
            raise HttpError(400, "Arquivo de vídeo não fornecido.")

        raw_bytes = video.read(MAX_TRAIL_VIDEO_BYTES + 1)
        if not raw_bytes:
            raise HttpError(400, "Arquivo de vídeo vazio.")
        if len(raw_bytes) > MAX_TRAIL_VIDEO_BYTES:
            raise HttpError(413, "O vídeo excede o limite máximo permitido de 100 MB.")

        safe_name = os.path.basename(
            (getattr(video, "name", "taty_tip.mp4") or "taty_tip.mp4").replace(
                "\\", "/"
            )
        )
        res = TatyVideoService.upload_manual_step_video(
            file_bytes=raw_bytes,
            filename=safe_name,
            request=request,
        )
        if not res.get("ok"):
            raise HttpError(400, res.get("error") or "Não foi possível enviar o vídeo.")
        return Response(res)
