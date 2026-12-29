import json

from django.http import StreamingHttpResponse
from drf_spectacular.utils import extend_schema
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.authentication.authentication import JWTAuthentication
from apps.authentication.permissions import IsTeacherOrStaff
from apps.dashboard.serializers import (
    FeedbackUpdateSerializer,
    StudentNudgeSerializer,
    StudentUpdateSerializer,
)
from apps.dashboard.services import DashboardService


class DashboardStudentsListView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Dashboard & Analytics"])
    def get(self, request):
        search = request.query_params.get("search") or None
        level = request.query_params.get("level") or None
        return Response(DashboardService.get_students_list(search, level))


class DashboardStudentDetailView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Dashboard & Analytics"])
    def get(self, request, username: str):
        return Response(DashboardService.get_student_detail(username))

    @extend_schema(tags=["Dashboard & Analytics"], request=StudentUpdateSerializer)
    def put(self, request, username: str):
        ser = StudentUpdateSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        return Response(DashboardService.update_student(username, ser.validated_data))

    @extend_schema(tags=["Dashboard & Analytics"])
    def delete(self, request, username: str):
        return Response(DashboardService.delete_student(username))


class DashboardStudentAnalyticsView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Dashboard & Analytics"])
    def get(self, request, username: str):
        return Response(DashboardService.get_student_detail_analytics(username))


class DashboardStudentActivityProgressView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Dashboard & Analytics"])
    def get(self, request, username: str):
        return Response(DashboardService.get_student_activity_progress(username))


class DashboardStudentInsightView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Dashboard & Analytics"])
    def get(self, request, username: str):
        lang = request.query_params.get("lang") or "en-US"
        force_refresh = str(
            request.query_params.get("force_refresh", "false")
        ).lower() in (
            "true",
            "1",
            "yes",
        )
        return Response(
            DashboardService.get_student_insight(
                username, lang, force_refresh=force_refresh
            )
        )


class DashboardStudentInsightStreamView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Dashboard & Analytics"])
    def get(self, request, username: str):
        lang = request.query_params.get("lang") or "en-US"
        force_refresh = str(
            request.query_params.get("force_refresh", "false")
        ).lower() in (
            "true",
            "1",
            "yes",
        )

        def event_generator():
            yield f"data: {json.dumps({'type': 'start', 'username': username})}\n\n"
            result = DashboardService.get_student_insight(
                username, lang, force_refresh=force_refresh
            )
            insight_text = str(result.get("insight") or "")
            chunk_size = 18
            for idx in range(0, len(insight_text), chunk_size):
                piece = insight_text[idx : idx + chunk_size]
                yield f"data: {json.dumps({'type': 'token', 'delta': piece})}\n\n"
            yield f"data: {json.dumps({'type': 'done', 'insight': insight_text})}\n\n"

        response = StreamingHttpResponse(
            event_generator(), content_type="text/event-stream"
        )
        response["Cache-Control"] = "no-cache"
        response["X-Accel-Buffering"] = "no"
        return response


class DashboardStudentGrammarErrorsView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Dashboard & Analytics"])
    def get(self, request, username: str):
        lang = request.query_params.get("lang") or "en-US"
        return Response(DashboardService.get_student_grammar_errors(username, lang))


class DashboardStudentRecommendationsView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Dashboard & Analytics"])
    def get(self, request, username: str):
        lang = request.query_params.get("lang") or "en-US"
        return Response(DashboardService.get_student_recommendations(username, lang))


class DashboardStudentPronunciationPracticeView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Dashboard & Analytics"])
    def get(self, request, username: str):
        return Response(DashboardService.get_student_pronunciation_practice(username))


class DashboardStudentNudgeView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Dashboard & Analytics"], request=StudentNudgeSerializer)
    def post(self, request, username: str):
        ser = StudentNudgeSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        return Response(
            DashboardService.nudge_student(
                username, ser.validated_data["message"], sender_user=request.user
            )
        )


class DashboardFeedbacksListView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Dashboard & Analytics"])
    def get(self, request):
        from apps.activities.services import StudentFeedbackService

        return Response(
            StudentFeedbackService.list_feedbacks(
                level=request.query_params.get("level") or None,
                area=request.query_params.get("area") or None,
                student=request.query_params.get("student") or None,
                status=request.query_params.get("status") or None,
            )
        )


class DashboardFeedbackDetailView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Dashboard & Analytics"], request=FeedbackUpdateSerializer)
    def patch(self, request, feedback_id: str):
        from apps.activities.services import StudentFeedbackService

        ser = FeedbackUpdateSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        return Response(
            StudentFeedbackService.update_feedback(feedback_id, ser.validated_data)
        )
