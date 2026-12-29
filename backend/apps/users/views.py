import base64
import io
import logging
import os

from django.core.cache import cache
from django.http import FileResponse
from drf_spectacular.utils import OpenApiTypes, extend_schema
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.activities.services import VocabularyService
from apps.authentication.authentication import (
    JWTAuthentication,
    OptionalJWTAuthentication,
)
from apps.authentication.models import User
from apps.authentication.permissions import IsTeacherOrStaff
from apps.notifications.services.eligibility import (
    normalize_email_notification_categories,
)
from apps.users.serializers import (
    AddVocabularySerializer,
    GoalCreateSerializer,
    NotificationPreferencesSerializer,
    OnboardingDoneSerializer,
    StepToggleSerializer,
    XPAwardSerializer,
)
from apps.users.services import (
    AccessControlService,
    AvatarService,
    GoalService,
    OnboardingService,
    ProgressReportService,
    StreakService,
    WeeklyPlanService,
    XPService,
)
from shared.app_config import get_frontend_url, is_staff_user
from shared.exceptions import DomainHttpError

logger = logging.getLogger(__name__)


def _authenticated_user_or_none(request) -> User | None:
    user = getattr(request, "user", None)
    if user is not None and getattr(user, "is_authenticated", False):
        return user
    return None


def _parse_optional_int(value) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


class AccessControlView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(tags=["Users & Gamification"], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        return Response(AccessControlService.get_access(request.user))


class SubscriptionPermissionsView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(tags=["Users & Gamification"], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        from apps.payments.services import MercadoPagoService

        is_active, active_sub = MercadoPagoService.has_active_subscription(request.user)
        valid_until = (
            active_sub.expires_at.isoformat()
            if (active_sub and active_sub.expires_at)
            else None
        )
        return Response(
            {
                "is_subscribed": is_active,
                "is_active": is_active,
                "plan": (
                    (active_sub.plan_type if active_sub else "pro")
                    if is_active
                    else "free"
                ),
                "valid_until": valid_until,
                "status": "active" if is_active else "inactive",
            }
        )


class StreakDetailView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(tags=["Users & Gamification"], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        tz = request.headers.get("x-timezone") or "America/Sao_Paulo"
        return Response(StreakService.get_streak_data(request.user, tz))


class StreakRecordView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=["Users & Gamification"],
        request=None,
        responses={200: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        tz = request.headers.get("x-timezone") or "America/Sao_Paulo"
        return Response(StreakService.record_activity(request.user, tz))


class StreakPurchaseFreezeView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=["Users & Gamification"],
        request=None,
        responses={200: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        return Response(StreakService.purchase_freeze(request.user))


class XPView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(tags=["Users & Gamification"], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        return Response(XPService.get_xp(request.user))


class XPAwardView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(
        tags=["Users & Gamification"],
        request=XPAwardSerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        serializer = XPAwardSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        amount = serializer.validated_data["amount"]
        reason = serializer.validated_data.get("reason") or "Atividade concluída"
        if amount <= 0 or amount > 500:
            raise DomainHttpError(
                400, "Quantidade de XP inválida (máximo permitido: 500 XP)."
            )
        return Response(XPService.award_xp(request.user, amount, reason))


class GoalListCreateView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(tags=["Users & Gamification"], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        return Response(GoalService.list_goals(request.user))

    @extend_schema(
        tags=["Users & Gamification"],
        request=GoalCreateSerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        serializer = GoalCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        return Response(
            GoalService.create_goal(request.user, dict(serializer.validated_data))
        )


class GoalProgressView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=["Users & Gamification"],
        request=None,
        responses={200: OpenApiTypes.OBJECT},
    )
    def post(self, request, goal_id: str):
        return Response(GoalService.update_goal_progress(request.user, goal_id))


class GoalDeleteView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(tags=["Users & Gamification"], responses={200: OpenApiTypes.OBJECT})
    def delete(self, request, goal_id: str):
        return Response(GoalService.delete_goal(request.user, goal_id))


class VocabularyListCreateView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(tags=["Users & Gamification"], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        return Response(VocabularyService.list_vocabulary(request.user.username))

    @extend_schema(
        tags=["Users & Gamification"],
        request=AddVocabularySerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        serializer = AddVocabularySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        vd = serializer.validated_data
        return Response(
            VocabularyService.add_word(
                username=request.user.username,
                word=vd["word"],
                definition=vd.get("definition") or "",
                example=vd.get("example") or "",
            )
        )


class VocabularyDueView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(tags=["Users & Gamification"], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        return Response(VocabularyService.list_vocabulary(request.user.username))


class DictionaryLookupView(APIView):
    authentication_classes = [OptionalJWTAuthentication]
    permission_classes = [AllowAny]

    @extend_schema(tags=["Users & Gamification"], responses={200: OpenApiTypes.OBJECT})
    def get(self, request, word: str):
        return Response(VocabularyService.lookup_dictionary(word))


class WeeklyPlanView(APIView):
    authentication_classes = [OptionalJWTAuthentication]
    permission_classes = [AllowAny]

    @extend_schema(tags=["Users & Gamification"], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        return Response(
            WeeklyPlanService.get_weekly_plan(_authenticated_user_or_none(request))
        )


class WeeklyPlanTransitionView(APIView):
    authentication_classes = [OptionalJWTAuthentication]
    permission_classes = [AllowAny]

    @extend_schema(tags=["Users & Gamification"], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        user = _authenticated_user_or_none(request)
        return Response(
            {
                "transition_available": False,
                "recommended_level": user.level if user else "A1",
                "current_week": 1,
            }
        )


class WeeklyPlanProgressView(APIView):
    authentication_classes = [OptionalJWTAuthentication]
    permission_classes = [AllowAny]

    @extend_schema(tags=["Users & Gamification"], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        user = _authenticated_user_or_none(request)
        streak = user.streak_count if user else 0
        completed = min(streak, 7)
        return Response(
            {
                "completed_days": list(range(1, completed + 1)),
                "current_day": min(completed + 1, 7),
                "total_days": 7,
                "percent": int((completed / 7) * 100),
            }
        )


class StudentTrailView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(tags=["Users & Gamification"], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        from apps.payments.services import MercadoPagoService
        from apps.users.services.learning_trails import LearningTrailService
        from shared.integrations_service import StaffIntegrationsService

        user = request.user
        fresh_user = User.objects.filter(username=user.username).first() or user
        policy = StaffIntegrationsService.get_learning_trail_access_policy()
        require_payment = bool(policy.get("require_payment", False))

        if (
            require_payment
            and not is_staff_user(fresh_user)
            and not getattr(fresh_user, "is_special_access", False)
        ):
            has_sub, _ = MercadoPagoService.has_active_subscription(fresh_user)
            if not has_sub:
                return Response(
                    {
                        "is_in_testing": True,
                        "is_unlocked_for_student": False,
                        "is_paywall_locked": True,
                        "requires_subscription": True,
                        "require_payment_policy": True,
                        "has_trail_access": False,
                        "title": "Learning Trail",
                        "level": getattr(fresh_user, "level", "A1") or "A1",
                        "teacher_notes": (
                            "A Trilha de Aprendizagem personalizada é exclusiva para assinantes ativos. "
                            "Escolha seu plano no Perfil para desbloquear!"
                        ),
                        "phases": [],
                    }
                )

        if not LearningTrailService.is_trail_unlocked_for_student(fresh_user):
            return Response(
                {
                    "is_in_testing": True,
                    "is_unlocked_for_student": False,
                    "is_paywall_locked": False,
                    "requires_subscription": False,
                    "require_payment_policy": require_payment,
                    "has_trail_access": False,
                    "title": "Learning Trail",
                    "level": getattr(fresh_user, "level", "A1") or "A1",
                    "teacher_notes": (
                        "Your custom Learning Trail is being prepared by Teacher Tatiana "
                        "and will be unlocked soon!"
                    ),
                    "phases": [],
                }
            )

        cache_key = f"user_trail_{str(fresh_user.username).strip().lower()}"
        cached = cache.get(cache_key)
        if cached is not None and cached.get("is_unlocked_for_student", True):
            cached["require_payment_policy"] = require_payment
            cached["is_paywall_locked"] = False
            cached["requires_subscription"] = False
            return Response(cached)

        trail = LearningTrailService.get_student_trail(fresh_user)
        trail["require_payment_policy"] = require_payment
        trail["is_paywall_locked"] = False
        trail["requires_subscription"] = False
        cache.set(cache_key, trail, 300)
        return Response(trail)


class TrailStepToggleView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=["Users & Gamification"],
        request=StepToggleSerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        from apps.payments.services import MercadoPagoService
        from apps.users.services.learning_trails import LearningTrailService
        from shared.integrations_service import StaffIntegrationsService

        serializer = StepToggleSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        vd = serializer.validated_data

        fresh_user = (
            User.objects.filter(username=request.user.username).first() or request.user
        )
        policy = StaffIntegrationsService.get_learning_trail_access_policy()
        if (
            policy.get("require_payment", False)
            and not is_staff_user(fresh_user)
            and not getattr(fresh_user, "is_special_access", False)
        ):
            has_sub, _ = MercadoPagoService.has_active_subscription(fresh_user)
            if not has_sub:
                raise DomainHttpError(
                    402,
                    "A Trilha de Aprendizagem exige assinatura ativa no momento. "
                    "Acesse seu Perfil > Planos para liberar.",
                )

        try:
            res = LearningTrailService.toggle_step(
                user=request.user,
                student_username=request.user.username,
                phase_id=vd.get("phase_id") or "",
                step_id=vd["step_id"],
                is_completed=vd.get("is_completed"),
                status=vd.get("status"),
            )
        except ValueError as exc:
            raise DomainHttpError(400, str(exc))

        cache.delete(f"user_trail_{request.user.username}")
        cache.delete(f"user_trail_{str(request.user.username).strip().lower()}")
        cache.delete(f"user_goals_{request.user.username}")
        return Response(res)


class OnboardingView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(tags=["Users & Gamification"], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        return Response(OnboardingService.get_status(request.user))

    @extend_schema(
        tags=["Users & Gamification"],
        request=OnboardingDoneSerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        serializer = OnboardingDoneSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        vd = serializer.validated_data
        return Response(
            OnboardingService.mark_done(
                request.user,
                vd.get("has_seen_onboarding", True),
                vd.get("initial_level", "A1"),
            )
        )


class WeeklyProgressReportView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(tags=["Users & Gamification"], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        return Response(ProgressReportService.get_weekly_report(request.user))


class MonthlyProgressReportView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(tags=["Users & Gamification"], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        return Response(ProgressReportService.get_monthly_report(request.user))


class StudyTimeView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(tags=["Users & Gamification"], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        return Response(
            {"total_minutes": 180, "today_minutes": 15, "weekly_minutes": 75}
        )


class FluencyEvolutionView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(tags=["Users & Gamification"], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        return Response(ProgressReportService.get_fluency_evolution(request.user))


class RankingByLevelView(APIView):
    authentication_classes = [OptionalJWTAuthentication]
    permission_classes = [AllowAny]

    @extend_schema(tags=["Users & Gamification"], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        from apps.activities.services import RankingService

        return Response(
            RankingService.get_ranking_by_level(
                _authenticated_user_or_none(request),
                year=_parse_optional_int(request.GET.get("year")),
                month=_parse_optional_int(request.GET.get("month")),
            )
        )


class RankingTop15View(APIView):
    authentication_classes = [OptionalJWTAuthentication]
    permission_classes = [AllowAny]

    @extend_schema(tags=["Users & Gamification"], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        from apps.activities.services import RankingService

        return Response(
            RankingService.get_top15(
                _authenticated_user_or_none(request),
                year=_parse_optional_int(request.GET.get("year")),
                month=_parse_optional_int(request.GET.get("month")),
            )
        )


class RankingPositionView(APIView):
    authentication_classes = [OptionalJWTAuthentication]
    permission_classes = [AllowAny]

    @extend_schema(tags=["Users & Gamification"], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        from apps.activities.services import RankingService

        return Response(
            RankingService.get_user_position(
                _authenticated_user_or_none(request),
                year=_parse_optional_int(request.GET.get("year")),
                month=_parse_optional_int(request.GET.get("month")),
            )
        )


class RankingWinnersView(APIView):
    authentication_classes = [OptionalJWTAuthentication]
    permission_classes = [AllowAny]

    @extend_schema(tags=["Users & Gamification"], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        from apps.activities.services import MonthlyCompetitionService

        return Response(MonthlyCompetitionService.get_past_winners())


class ProgressReportDownloadView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(tags=["Users & Gamification"], responses={200: OpenApiTypes.BINARY})
    def get(self, request):
        from apps.users.services.progress_report import ProgressReportGenerator

        lang = (request.GET.get("lang") or "pt-BR").strip()
        username = request.user.username
        pdf_path = ProgressReportGenerator.generate_student_report(username, lang=lang)
        if not os.path.exists(pdf_path):
            raise DomainHttpError(500, "Erro ao gerar arquivo PDF do relatório.")

        try:
            with open(pdf_path, "rb") as fh:
                pdf_bytes = fh.read()
        finally:
            try:
                os.remove(pdf_path)
            except OSError:
                pass

        return FileResponse(
            io.BytesIO(pdf_bytes),
            content_type="application/pdf",
            filename=f"TatiAI_Report_{username}.pdf",
        )


class ProgressReportSendEmailView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=["Users & Gamification"],
        request=None,
        responses={200: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        from apps.notifications.services import BrevoEmailService
        from apps.users.services.progress_report import ProgressReportGenerator

        user = request.user
        email = user.email
        if not email:
            raise DomainHttpError(400, "User does not have a registered email address.")

        try:
            pdf_path = ProgressReportGenerator.generate_student_report(user.username)
            if not os.path.exists(pdf_path):
                raise DomainHttpError(500, "Failed to generate PDF report file.")

            try:
                with open(pdf_path, "rb") as fh:
                    pdf_bytes = fh.read()
            finally:
                try:
                    os.remove(pdf_path)
                except OSError:
                    pass

            b64_pdf = base64.b64encode(pdf_bytes).decode("utf-8")
            first_name = (
                (user.name or user.username or "Student")
                .strip()
                .split()[0]
                .capitalize()
            )
            html = BrevoEmailService.build_standard_email_html(
                recipient_name=first_name,
                body_paragraphs=[
                    "Your personalized English Learning Evolution Report has been generated!",
                    "Attached to this email, you will find your detailed PDF report with your weekly and monthly completed activities, learning insights, and consistency metrics.",
                    "Consistency is key to reaching fluency. Keep up the great practice!",
                ],
                action_url=get_frontend_url("/progress"),
                action_label="View Your Progress on Tati AI",
                title_header="Teacher Tatiana Duarte",
                subtitle_header="Your Personal AI English Tutor",
            )
            send_res = BrevoEmailService.send_email_detailed(
                to_email=email,
                subject="Your Learning Evolution Report - Teacher Tatiana Duarte",
                html_content=html,
                recipient_name=first_name,
                attachments=[
                    {"name": f"TatiAI_Report_{user.username}.pdf", "content": b64_pdf}
                ],
            )
            if not send_res.get("success", False):
                raise DomainHttpError(
                    500, "Failed to send email with attached PDF report."
                )
            return Response(
                {"success": True, "message": f"Report sent to {email}", "email": email}
            )
        except DomainHttpError:
            raise
        except Exception as exc:
            logger.error(
                f"[ReportEmail] Error sending progress report to {user.username}: {exc}"
            )
            raise DomainHttpError(500, f"Error generating or sending report: {exc}")


class DailySummaryView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(tags=["Users & Gamification"], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        return Response(
            {
                "words_today": 5,
                "messages_week": 18,
                "streak_days": request.user.streak_count,
                "minutes_today": 15,
            }
        )


class NotificationPreferencesView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(tags=["Users & Gamification"], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        user = request.user
        profile = user.profile if isinstance(user.profile, dict) else {}
        custom_prefs = profile.get("notification_preferences") or {}

        streaks = custom_prefs.get("streaks") or {
            "email": profile.get("allow_email_notifications", False),
            "push": profile.get("streak_alerts", False),
        }
        challenges = custom_prefs.get("challenges") or {
            "email": profile.get("allow_email_notifications", False),
            "push": False,
        }
        cefr = custom_prefs.get("cefr") or {
            "email": profile.get("allow_email_notifications", False),
            "push": False,
        }
        return Response(
            {
                "whatsapp_enabled": profile.get("allow_whatsapp_notifications", False),
                "allow_whatsapp_notifications": profile.get(
                    "allow_whatsapp_notifications", False
                ),
                "email_enabled": profile.get("allow_email_notifications", False),
                "allow_email_notifications": profile.get(
                    "allow_email_notifications", False
                ),
                "notifications_disabled": bool(
                    profile.get("notifications_disabled", False)
                ),
                "email_notification_categories": normalize_email_notification_categories(
                    profile.get("email_notification_categories"),
                    default_enabled=bool(
                        profile.get("allow_email_notifications", False)
                    ),
                ),
                "daily_reminder": profile.get("daily_reminder", False),
                "streak_alerts": profile.get("streak_alerts", False),
                "whatsapp_number": profile.get("whatsapp_number", "")
                or getattr(user, "phone", "")
                or "",
                "autoplay_chat_audio": profile.get("autoplay_chat_audio", False),
                "streaks": streaks,
                "challenges": challenges,
                "cefr": cefr,
            }
        )

    @extend_schema(
        tags=["Users & Gamification"],
        request=NotificationPreferencesSerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    def put(self, request):
        serializer = NotificationPreferencesSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        data = dict(serializer.validated_data)

        user = request.user
        profile = dict(user.profile) if isinstance(user.profile, dict) else {}

        if "whatsapp_enabled" in data:
            profile["allow_whatsapp_notifications"] = data["whatsapp_enabled"]
        if "allow_whatsapp_notifications" in data:
            profile["allow_whatsapp_notifications"] = data[
                "allow_whatsapp_notifications"
            ]

        if "email_enabled" in data:
            profile["allow_email_notifications"] = data["email_enabled"]
        if "allow_email_notifications" in data:
            profile["allow_email_notifications"] = data["allow_email_notifications"]

        if "email_notification_categories" in data and isinstance(
            data["email_notification_categories"], dict
        ):
            merged_cats = normalize_email_notification_categories(
                profile.get("email_notification_categories"),
                default_enabled=bool(profile.get("allow_email_notifications", False)),
            )
            for cat_key in merged_cats:
                if cat_key in data["email_notification_categories"]:
                    merged_cats[cat_key] = bool(
                        data["email_notification_categories"][cat_key]
                    )
            profile["email_notification_categories"] = merged_cats

        if "notifications_disabled" in data:
            profile["notifications_disabled"] = bool(data["notifications_disabled"])
        elif any(
            [
                bool(profile.get("allow_email_notifications", False)),
                bool(profile.get("allow_whatsapp_notifications", False)),
                bool(profile.get("daily_reminder", False)),
                bool(profile.get("streak_alerts", False)),
                any(
                    bool(v)
                    for v in (
                        profile.get("email_notification_categories") or {}
                    ).values()
                ),
            ]
        ):
            profile["notifications_disabled"] = False

        if "daily_reminder" in data:
            profile["daily_reminder"] = data["daily_reminder"]
        if "streak_alerts" in data:
            profile["streak_alerts"] = data["streak_alerts"]

        if "whatsapp_number" in data:
            val = data["whatsapp_number"]
            if val:
                clean_phone = "".join(c for c in str(val) if c.isdigit())
                if (
                    clean_phone
                    and len(clean_phone) in (10, 11)
                    and not clean_phone.startswith("55")
                ):
                    clean_phone = f"55{clean_phone}"
                profile["whatsapp_number"] = clean_phone
                user.phone = clean_phone
            elif val == "" and len(data) == 1:
                profile["whatsapp_number"] = ""
                user.phone = None

        if user.phone and not profile.get("whatsapp_number"):
            profile["whatsapp_number"] = user.phone
        elif profile.get("whatsapp_number") and not user.phone:
            user.phone = profile["whatsapp_number"]

        if "preferred_accent" in data:
            profile["preferred_accent"] = data["preferred_accent"]
        if "accent" in data:
            profile["preferred_accent"] = data["accent"]
        if "autoplay_chat_audio" in data:
            profile["autoplay_chat_audio"] = data["autoplay_chat_audio"]

        if "streaks" in data or "challenges" in data or "cefr" in data:
            current_prefs = dict(profile.get("notification_preferences") or {})
            for pref_key in ("streaks", "challenges", "cefr"):
                if pref_key in data and isinstance(data[pref_key], dict):
                    current_prefs[pref_key] = data[pref_key]
            profile["notification_preferences"] = current_prefs

        user.profile = profile
        update_fields = ["profile"]
        if "whatsapp_number" in data:
            update_fields.append("phone")
        user.save(update_fields=update_fields)
        return Response({"success": True, "preferences": profile})


class AvatarFramesView(APIView):
    authentication_classes = [OptionalJWTAuthentication]
    permission_classes = [AllowAny]

    @extend_schema(
        tags=["Avatar & Customization"], responses={200: OpenApiTypes.OBJECT}
    )
    def get(self, request):
        return Response(AvatarService.get_frames())


class AvatarStatusView(APIView):
    authentication_classes = [OptionalJWTAuthentication]
    permission_classes = [AllowAny]

    @extend_schema(
        tags=["Avatar & Customization"], responses={200: OpenApiTypes.OBJECT}
    )
    def get(self, request):
        return Response({"all_present": True})
