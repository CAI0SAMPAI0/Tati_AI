import logging

from django.contrib.auth import get_user_model
from drf_spectacular.utils import extend_schema
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.authentication.authentication import (
    JWTAuthentication,
    OptionalJWTAuthentication,
)
from shared.exceptions import DomainHttpError as HttpError

from ..serializers import (
    DeveloperBugReportInputSerializer,
    StudentFeedbackInputSerializer,
    SubmissionInputSerializer,
)
from ..services import (
    DeveloperBugService,
    RankingService,
    StudentFeedbackService,
    SubmissionService,
    TrophyService,
)
from ._utils import dump_output, optional_user

logger = logging.getLogger(__name__)
User = get_user_model()


class RankingView(APIView):
    authentication_classes = [OptionalJWTAuthentication]
    permission_classes = [AllowAny]

    @extend_schema(tags=["Activities & Learning"])
    def get(self, request):
        user = optional_user(request) or User(username="aluno", role="student")
        year_raw = request.query_params.get("year")
        month_raw = request.query_params.get("month")
        try:
            year = int(year_raw) if year_raw not in (None, "") else None
            month = int(month_raw) if month_raw not in (None, "") else None
        except (TypeError, ValueError):
            raise HttpError(400, "Parâmetros year/month inválidos.")
        res = RankingService.get_ranking(user, year=year, month=month)
        return Response(dump_output(res))


class TrophiesView(APIView):
    authentication_classes = [OptionalJWTAuthentication]
    permission_classes = [AllowAny]

    @extend_schema(tags=["Activities & Learning"])
    def get(self, request):
        user = optional_user(request) or User(username="aluno", role="student")
        res = TrophyService.get_trophies(user)
        return Response(dump_output(res))


class WeeklyGoalView(APIView):
    authentication_classes = [OptionalJWTAuthentication]
    permission_classes = [AllowAny]

    @extend_schema(tags=["Activities & Learning"])
    def get(self, request):
        from apps.users.services import GoalService

        user = optional_user(request)
        if not user:
            return Response(
                {
                    "week_start": None,
                    "total_categories": 8,
                    "completed_categories": 0,
                    "is_completed": False,
                    "multiplier": 1,
                    "categories": {
                        c: {
                            "name": c.capitalize(),
                            "target": 1,
                            "progress": 0,
                            "is_completed": False,
                        }
                        for c in [
                            "grammar",
                            "vocabulary",
                            "listening",
                            "reading",
                            "music",
                            "flashcards",
                            "simulations",
                            "games",
                        ]
                    },
                }
            )
        return Response(dump_output(GoalService.get_weekly_goal_summary(user)))


class MySubmissionsView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(tags=["Activities & Learning"])
    def get(self, request):
        return Response(
            dump_output(SubmissionService.get_user_submissions(request.user.username))
        )


class SubmissionsView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(tags=["Activities & Learning"])
    def get(self, request):
        return Response(
            dump_output(SubmissionService.get_user_submissions(request.user.username))
        )

    @extend_schema(tags=["Activities & Learning"], request=SubmissionInputSerializer)
    def post(self, request):
        ser = SubmissionInputSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        res = SubmissionService.submit_activity(request.user, ser.validated_data)
        return Response(dump_output(res))


class StudentFeedbackCreateView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=["Activities & Learning"], request=StudentFeedbackInputSerializer
    )
    def post(self, request):
        ser = StudentFeedbackInputSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        data = dict(ser.validated_data)
        username = getattr(request.user, "username", "")
        student_name = (
            data.get("student_name") or getattr(request.user, "name", "") or username
        )
        res = StudentFeedbackService.create_feedback(
            student_username=username,
            data={**data, "student_name": student_name},
        )
        return Response(dump_output(res))


class MyFeedbacksView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(tags=["Activities & Learning"])
    def get(self, request):
        username = getattr(request.user, "username", "")
        return Response(
            dump_output(StudentFeedbackService.list_student_feedbacks(username))
        )


class DeveloperBugReportView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=["Activities & Learning"], request=DeveloperBugReportInputSerializer
    )
    def post(self, request):
        ser = DeveloperBugReportInputSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        user_info = {
            "username": getattr(request.user, "username", ""),
            "name": getattr(request.user, "name", "")
            or getattr(request.user, "username", ""),
            "email": getattr(request.user, "email", "") or "",
        }
        res = DeveloperBugService.create_bug_report(user_info, ser.validated_data)
        return Response(dump_output(res))


class UploadBugScreenshotView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser]

    @extend_schema(tags=["Activities & Learning"], request=None)
    def post(self, request):
        uploaded = request.FILES.get("file")
        if not uploaded:
            raise HttpError(400, "Arquivo não fornecido.")

        from ..services.assets import CloudinaryService

        allowed_mimes = {"image/jpeg", "image/png", "image/webp", "image/gif"}
        mime = (uploaded.content_type or "").lower().split(";")[0].strip()
        if mime not in allowed_mimes:
            raise HttpError(
                400, "Formato inválido. Envie apenas JPG, PNG, WEBP ou GIF."
            )

        max_bytes = 5 * 1024 * 1024
        content = uploaded.read(max_bytes + 1)
        if not content:
            raise HttpError(400, "Arquivo vazio.")
        if len(content) > max_bytes:
            raise HttpError(413, "A imagem deve ter no máximo 5 MB.")

        url = CloudinaryService.upload_file(content, uploaded.name)
        return Response({"url": url})
