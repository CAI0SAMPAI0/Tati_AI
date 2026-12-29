from drf_spectacular.utils import extend_schema
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.activities.exams.admin_review import AdminExamReviewService
from apps.authentication.authentication import JWTAuthentication
from apps.authentication.permissions import IsTeacherOrStaff
from apps.dashboard.serializers import (
    BulkApprovalSerializer,
    ExamGenerateSerializer,
    ExamResetSerializer,
    ExamSyncSerializer,
    ExamTeacherGradeSerializer,
    QuestionAIImproveSerializer,
    QuestionApprovalSerializer,
    QuestionManualUpdateSerializer,
)
from shared.exceptions import DomainHttpError as HttpError


class DashboardExamsOverviewView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Dashboard & Analytics"])
    def get(self, request):
        return Response(
            AdminExamReviewService.list_students_and_exams(
                level=request.query_params.get("level") or None,
                search=request.query_params.get("search") or None,
            )
        )


class DashboardStudentExamDetailView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Dashboard & Analytics"])
    def get(self, request, username: str):
        try:
            return Response(AdminExamReviewService.get_student_exam_detail(username))
        except ValueError as e:
            raise HttpError(404, str(e))


class DashboardStudentExamSyncActivitiesView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Dashboard & Analytics"], request=ExamSyncSerializer)
    def post(self, request, username: str):
        ser = ExamSyncSerializer(data=request.data or {})
        ser.is_valid(raise_exception=True)
        try:
            return Response(
                AdminExamReviewService.sync_student_activities(
                    username,
                    force_refresh=bool(ser.validated_data.get("force_refresh", False)),
                )
            )
        except ValueError as e:
            raise HttpError(404, str(e))


class DashboardStudentExamGenerateView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Dashboard & Analytics"], request=ExamGenerateSerializer)
    def post(self, request, username: str):
        ser = ExamGenerateSerializer(data=request.data or {})
        ser.is_valid(raise_exception=True)
        try:
            return Response(
                AdminExamReviewService.generate_student_exam(
                    username,
                    num_questions=int(ser.validated_data.get("num_questions") or 10),
                    phase_id=ser.validated_data.get("phase_id") or None,
                )
            )
        except ValueError as e:
            raise HttpError(404, str(e))


class DashboardStudentExamResetView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Dashboard & Analytics"], request=ExamResetSerializer)
    def post(self, request, username: str):
        ser = ExamResetSerializer(data=request.data or {})
        ser.is_valid(raise_exception=True)
        try:
            return Response(
                AdminExamReviewService.reset_student_exams(
                    username=username,
                    mode=ser.validated_data.get("mode") or "clear_all",
                    exam_id=ser.validated_data.get("exam_id") or None,
                    reviewer=request.user.username,
                )
            )
        except ValueError as e:
            raise HttpError(400, str(e))


class DashboardExamQuestionStatusView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Dashboard & Analytics"], request=QuestionApprovalSerializer)
    def patch(self, request, exam_id: str, question_id: str):
        ser = QuestionApprovalSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        try:
            return Response(
                AdminExamReviewService.set_question_approval(
                    exam_id=exam_id,
                    question_id=question_id,
                    approval_status=ser.validated_data["approval_status"],
                    admin_notes=ser.validated_data.get("admin_notes"),
                    reviewer=request.user.username,
                )
            )
        except ValueError as e:
            raise HttpError(400, str(e))


class DashboardExamApproveAllView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Dashboard & Analytics"], request=BulkApprovalSerializer)
    def post(self, request, exam_id: str):
        ser = BulkApprovalSerializer(data=request.data or {})
        ser.is_valid(raise_exception=True)
        try:
            return Response(
                AdminExamReviewService.approve_all_questions(
                    exam_id=exam_id,
                    approval_status=ser.validated_data.get("approval_status")
                    or "approved",
                    reviewer=request.user.username,
                )
            )
        except ValueError as e:
            raise HttpError(400, str(e))


class DashboardExamQuestionAIImproveView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Dashboard & Analytics"], request=QuestionAIImproveSerializer)
    def post(self, request, exam_id: str, question_id: str):
        ser = QuestionAIImproveSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        try:
            return Response(
                AdminExamReviewService.improve_question_realtime(
                    exam_id=exam_id,
                    question_id=question_id,
                    suggestion=ser.validated_data["suggestion"],
                    reviewer=request.user.username,
                )
            )
        except ValueError as e:
            raise HttpError(400, str(e))
        except RuntimeError as e:
            raise HttpError(502, str(e))


class DashboardExamQuestionEditView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(
        tags=["Dashboard & Analytics"], request=QuestionManualUpdateSerializer
    )
    def patch(self, request, exam_id: str, question_id: str):
        ser = QuestionManualUpdateSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        try:
            return Response(
                AdminExamReviewService.manual_update_question(
                    exam_id=exam_id,
                    question_id=question_id,
                    updates=ser.validated_data,
                    reviewer=request.user.username,
                )
            )
        except ValueError as e:
            raise HttpError(400, str(e))


class DashboardExamGradeView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Dashboard & Analytics"], request=ExamTeacherGradeSerializer)
    def post(self, request, exam_id: str):
        ser = ExamTeacherGradeSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        try:
            return Response(
                AdminExamReviewService.teacher_grade_exam(
                    exam_id=exam_id,
                    teacher_score=d.get("teacher_score"),
                    teacher_feedback=d.get("teacher_feedback"),
                    question_comments=d.get("question_comments"),
                    teacher_username=request.user.username,
                    passed=d.get("passed"),
                    clear_score=bool(d.get("clear_score", False)),
                )
            )
        except ValueError as e:
            raise HttpError(400, str(e))
