import os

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

from .permissions import IsCronTokenOrStaff
from .serializers import (
    BroadcastNotificationSerializer,
    SendEmailSerializer,
    SendWhatsAppSerializer,
    SubscribePushSerializer,
)
from .services import (
    BrevoEmailService,
    NotificationDispatcher,
    NotificationSchedulerService,
    NotificationService,
    WahaWhatsAppService,
    get_brevo_api_key,
    get_verified_sender_email,
)


def _parse_optional_int(val):
    if val in (None, ""):
        return None
    try:
        return int(val)
    except (TypeError, ValueError):
        raise HttpError(400, "Parâmetro numérico inválido.")


class NotificationsListView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(tags=["Notifications"])
    def get(self, request):
        return Response(NotificationService.list_notifications(request.user))


class NotificationsReadAllView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(tags=["Notifications"], request=None)
    def post(self, request):
        return Response(NotificationService.mark_all_as_read(request.user))


class NotificationMarkReadView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(tags=["Notifications"], request=None)
    def post(self, request, notification_id: str):
        return Response(
            NotificationService.mark_single_as_read(request.user, notification_id)
        )


class VapidPublicKeyView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(tags=["Notifications"])
    def get(self, request):
        vapid = NotificationDispatcher.get_vapid_keys()
        return Response(
            {"public_key": vapid["public_key"], "vapid_public_key": vapid["public_key"]}
        )


class PushSubscribeView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(tags=["Notifications"], request=SubscribePushSerializer)
    def post(self, request):
        ser = SubscribePushSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        return Response(
            NotificationService.register_push_subscription(
                request.user, dict(ser.validated_data)
            )
        )


class BroadcastNotificationView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Notifications"], request=BroadcastNotificationSerializer)
    def post(self, request):
        ser = BroadcastNotificationSerializer(data=request.data or {})
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        return Response(
            NotificationDispatcher.notify_students_for_activity(
                activity_type=d["activity_type"],
                title=d["title"],
                levels=d["levels"],
                is_published=d["is_published"],
                url=d["url"],
            )
        )


class SendEmailView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Notifications"], request=SendEmailSerializer)
    def post(self, request):
        ser = SendEmailSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        diag = BrevoEmailService.send_email_detailed(
            to_email=d["to_email"],
            subject=d["subject"],
            html_content=d["html_content"],
            recipient_name=d.get("recipient_name"),
        )
        return Response({"ok": diag.get("success", False), "details": diag})


class EmailStatusView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Notifications"])
    def get(self, request):
        brevo_key = get_brevo_api_key()
        resend_key = os.getenv("RESEND_API_KEY")
        smtp_host = os.getenv("SMTP_HOST")
        return Response(
            {
                "brevo_configured": bool(brevo_key),
                "verified_sender": get_verified_sender_email(),
                "resend_configured": bool(resend_key),
                "smtp_configured": bool(smtp_host and os.getenv("SMTP_USER")),
            }
        )


class TriggerStreakRemindersView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Notifications"], request=None)
    def post(self, request):
        return Response(
            NotificationSchedulerService.send_daily_streak_reminders_to_all_active_students()
        )


class TriggerWeeklyReportsView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Notifications"], request=None)
    def post(self, request):
        return Response(
            NotificationSchedulerService.send_weekly_reports_to_all_active_students()
        )


class TriggerInactivityNudgesView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Notifications"], request=None)
    def post(self, request):
        return Response(
            NotificationSchedulerService.send_inactivity_nudges_to_all_inactive_students()
        )


class CronDailyStreakView(APIView):
    authentication_classes = [OptionalJWTAuthentication]
    permission_classes = [IsCronTokenOrStaff]

    @extend_schema(tags=["Notifications"], request=None)
    def post(self, request):
        return Response(
            NotificationSchedulerService.send_daily_streak_reminders_to_all_active_students()
        )


class CronWeeklyReportsView(APIView):
    authentication_classes = [OptionalJWTAuthentication]
    permission_classes = [IsCronTokenOrStaff]

    @extend_schema(tags=["Notifications"], request=None)
    def post(self, request):
        return Response(
            NotificationSchedulerService.send_weekly_reports_to_all_active_students()
        )


class CronInactivityNudgesView(APIView):
    authentication_classes = [OptionalJWTAuthentication]
    permission_classes = [IsCronTokenOrStaff]

    @extend_schema(tags=["Notifications"], request=None)
    def post(self, request):
        return Response(
            NotificationSchedulerService.send_inactivity_nudges_to_all_inactive_students()
        )


class CronMonthlyCompetitionView(APIView):
    authentication_classes = [OptionalJWTAuthentication]
    permission_classes = [IsCronTokenOrStaff]

    @extend_schema(tags=["Notifications"], request=None)
    def post(self, request):
        from apps.activities.services import MonthlyCompetitionService

        year = _parse_optional_int(request.query_params.get("year"))
        month = _parse_optional_int(request.query_params.get("month"))
        return Response(
            MonthlyCompetitionService.close_and_notify_admin(year=year, month=month)
        )


class CompetitionMonthlyCloseView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Notifications"], request=None)
    def post(self, request):
        from apps.activities.services import MonthlyCompetitionService

        year = _parse_optional_int(request.query_params.get("year"))
        month = _parse_optional_int(request.query_params.get("month"))
        return Response(
            MonthlyCompetitionService.close_and_notify_admin(year=year, month=month)
        )


class CompetitionTop3View(APIView):
    authentication_classes = [OptionalJWTAuthentication]
    permission_classes = [AllowAny]

    @extend_schema(tags=["Notifications"])
    def get(self, request):
        from apps.activities.services import MonthlyCompetitionService

        year = _parse_optional_int(request.query_params.get("year"))
        month = _parse_optional_int(request.query_params.get("month"))
        if year is None or month is None:
            year, month = MonthlyCompetitionService.get_previous_month()
        top3 = MonthlyCompetitionService.get_top3(year=year, month=month)
        return Response({"year": year, "month": month, "top3": top3})


class SendWhatsAppView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Notifications"], request=SendWhatsAppSerializer)
    def post(self, request):
        ser = SendWhatsAppSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        success = WahaWhatsAppService.send_message(
            phone_number=d["phone_number"],
            message=d["message"],
            sender_user=request.user,
        )
        return Response({"ok": success})
