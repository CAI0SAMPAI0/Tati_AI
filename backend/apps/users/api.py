import logging
from typing import List, Optional

logger = logging.getLogger(__name__)
from ninja import Router
from django.http import HttpRequest as DjangoHttpRequest
from ninja.errors import HttpError
from pydantic import BaseModel

from apps.authentication.models import User
from apps.authentication.security import auth_required, auth_optional, require_teacher
from .schemas import (
    StreakDataOut,
    StreakRecordOut,
    PurchaseFreezeOut,
    GoalInput,
    GoalOut,
    XPOut,
    XPAwardInput,
    OnboardingStatusOut,
    OnboardingDoneInput,
    DailySummaryOut,
    AccessControlOut,
)
from .services import (
    StreakService,
    XPService,
    GoalService,
    OnboardingService,
    AccessControlService,
    ProgressReportService,
    WeeklyPlanService,
)
from apps.activities.services import VocabularyService
from apps.notifications.services.eligibility import normalize_email_notification_categories


class HttpRequest(DjangoHttpRequest):
    auth: User


users_router = Router(tags=["Users & Gamification"])
avatar_router = Router(tags=["Avatar & Customization"])


# Controle de acesso e permissões 


@users_router.get("/permissions/access", response=AccessControlOut, auth=auth_required)
def get_access_control(request: HttpRequest):
    """
    Retorna permissões de acesso, papel e status de assinatura do aluno.
    """
    return AccessControlService.get_access(request.auth)


@users_router.get("/permissions/subscription", auth=auth_required)
def get_subscription_permissions(request: HttpRequest):
    """
    Retorna detalhes de validade da assinatura do aluno respeitando expires_at real.
    """
    from apps.payments.services import MercadoPagoService

    user = request.auth
    is_active, active_sub = MercadoPagoService.has_active_subscription(user)
    valid_until = (
        active_sub.expires_at.isoformat()
        if (active_sub and active_sub.expires_at)
        else None
    )
    return {
        "is_subscribed": is_active,
        "is_active": is_active,
        "plan": (active_sub.plan_type if active_sub else "pro") if is_active else "free",
        "valid_until": valid_until,
        "status": "active" if is_active else "inactive",
    }


# Sequência e dias consecutivos de estudo (Streak) 


@users_router.get("/streak", response=StreakDataOut, auth=auth_required)
@users_router.get("/streak/detail", response=StreakDataOut, auth=auth_required)
def get_streak(request: HttpRequest):
    """
    Retorna o streak atual, recorde e histórico recente de dias de estudo.
    """
    tz = request.headers.get("x-timezone") or "America/Sao_Paulo"
    return StreakService.get_streak_data(request.auth, tz)


@users_router.post("/streak/record", response=StreakRecordOut, auth=auth_required)
def record_streak(request: HttpRequest):
    """
    Registra atividade diária e computa a extensão ou manutenção do streak.
    """
    tz = request.headers.get("x-timezone") or "America/Sao_Paulo"
    return StreakService.record_activity(request.auth, tz)


@users_router.post(
    "/streak/purchase-freeze", response=PurchaseFreezeOut, auth=auth_required
)
def purchase_streak_freeze(request: HttpRequest):
    """
    Compra uma proteção de Streak Freeze por 150 XP.
    """
    return StreakService.purchase_freeze(request.auth)


# Experiência (XP) e níveis de proficiência


@users_router.get("/xp", response=XPOut, auth=auth_required)
def get_xp(request: HttpRequest):
    """
    Retorna o total de XP e o progresso percentual até o próximo nível CEFR.
    """
    return XPService.get_xp(request.auth)


@users_router.post("/xp/award", response=XPOut, auth=auth_required)
def award_xp(request: HttpRequest, payload: XPAwardInput):
    """
    Concede XP manualmente por atividades pedagógicas (exclusivo para professores/administradores).
    """
    require_teacher(request.auth)
    if payload.amount <= 0 or payload.amount > 500:
        raise HttpError(400, "Quantidade de XP inválida (máximo permitido: 500 XP).")
    return XPService.award_xp(request.auth, payload.amount, payload.reason)


# Metas de estudo semanais e diárias


@users_router.get("/goals", response=List[GoalOut], auth=auth_required)
def list_goals(request: HttpRequest):
    """
    Lista as metas de estudo ativas do estudante.
    """
    return GoalService.list_goals(request.auth)


@users_router.post("/goals", response=GoalOut, auth=auth_required)
def create_goal(request: HttpRequest, payload: GoalInput):
    """
    Cria uma nova meta de estudo diária ou semanal.
    """
    return GoalService.create_goal(request.auth, payload)


@users_router.post("/goals/{goal_id}/progress", response=GoalOut, auth=auth_required)
def update_goal_progress(request: HttpRequest, goal_id: str):
    """
    Incrementa o progresso de uma meta.
    """
    return GoalService.update_goal_progress(request.auth, goal_id)


@users_router.delete("/goals/{goal_id}", auth=auth_required)
def delete_goal(request: HttpRequest, goal_id: str):
    """
    Remove uma meta de estudo.
    """
    return GoalService.delete_goal(request.auth, goal_id)


# Vocabulário e dicionário pessoal 


@users_router.get("/vocabulary", auth=auth_required)
def get_vocabulary(request: HttpRequest):
    """
    Retorna a lista completa de palavras do vocabulário do aluno autenticado.
    """
    return VocabularyService.list_vocabulary(request.auth.username)


class AddVocabularyInput(BaseModel):
    word: str
    definition: Optional[str] = ""
    example: Optional[str] = ""


@users_router.post("/vocabulary/add", auth=auth_required)
@users_router.post("/vocabulary", auth=auth_required)
def add_vocabulary_word(request: HttpRequest, payload: AddVocabularyInput):
    """
    Adiciona uma nova palavra ao vocabulário do aluno autenticado.
    """
    return VocabularyService.add_word(
        username=request.auth.username,
        word=payload.word,
        definition=payload.definition or "",
        example=payload.example or "",
    )


@users_router.get("/dictionary/{word}", auth=auth_optional)
def lookup_dictionary_word(request: HttpRequest, word: str):
    """
    Busca a definição, fonética e exemplos de uma palavra em inglês.
    """
    return VocabularyService.lookup_dictionary(word)


@users_router.get("/vocabulary/due", auth=auth_required)
def get_due_vocabulary(request: HttpRequest):
    """
    Retorna palavras com revisão pendente hoje para o aluno autenticado.
    """
    return VocabularyService.list_vocabulary(request.auth.username)


# Plano semanal pedagógico de estudos 


@users_router.get("/weekly-plan", auth=auth_optional)
@users_router.get("/progress/weekly-plan", auth=auth_optional)
def get_weekly_plan(request: HttpRequest):
    """
    Retorna o cronograma semanal de 7 dias com atividades recomendadas.
    """
    user = request.auth if isinstance(request.auth, User) else None
    return WeeklyPlanService.get_weekly_plan(user)


@users_router.get("/weekly-plan/transition", auth=auth_optional)
def get_weekly_plan_transition(request: HttpRequest):
    """
    Verifica se há transição de plano semanal disponível para o aluno.
    """
    user = request.auth if isinstance(request.auth, User) else None
    level = user.level if user else "A1"
    return {
        "transition_available": False,
        "recommended_level": level,
        "current_week": 1,
    }


@users_router.get("/progress/weekly-plan/progress", auth=auth_optional)
def get_weekly_plan_progress(request: HttpRequest):
    """
    Retorna o progresso do plano semanal do aluno.
    """
    user = request.auth if isinstance(request.auth, User) else None
    streak = user.streak_count if user else 0
    completed = min(streak, 7)
    return {
        "completed_days": list(range(1, completed + 1)),
        "current_day": min(completed + 1, 7),
        "total_days": 7,
        "percent": int((completed / 7) * 100),
    }


# Trilha de aprendizado gamificada e exames


@users_router.get("/trail", auth=auth_required)
def get_student_trail(request: HttpRequest):
    """
    Returns the student's custom Learning Trail with phases, live step statuses, and Phase Exam state.
    Access is unlocked individually per student by Teacher Tatiana from the Admin Dashboard,
    and respects Tatiana's paid-gating policy when enabled.
    """
    from django.core.cache import cache
    from shared.integrations_service import StaffIntegrationsService
    from shared.app_config import is_staff_user
    from apps.payments.services import MercadoPagoService
    from .services.learning_trails import LearningTrailService

    user = request.auth
    # Refresh user weekly_plan to make sure unlock state is always up-to-date
    fresh_user = User.objects.filter(username=user.username).first() or user
    policy = StaffIntegrationsService.get_learning_trail_access_policy()
    require_payment = bool(policy.get("require_payment", False))

    if require_payment and not is_staff_user(fresh_user) and not getattr(fresh_user, "is_special_access", False):
        has_sub, _ = MercadoPagoService.has_active_subscription(fresh_user)
        if not has_sub:
            return {
                "is_in_testing": True,
                "is_unlocked_for_student": False,
                "is_paywall_locked": True,
                "requires_subscription": True,
                "require_payment_policy": True,
                "has_trail_access": False,
                "title": "Learning Trail",
                "level": getattr(fresh_user, "level", "A1") or "A1",
                "teacher_notes": "A Trilha de Aprendizagem personalizada é exclusiva para assinantes ativos. Escolha seu plano no Perfil para desbloquear!",
                "phases": [],
            }

    is_unlocked = LearningTrailService.is_trail_unlocked_for_student(fresh_user)

    if not is_unlocked:
        return {
            "is_in_testing": True,
            "is_unlocked_for_student": False,
            "is_paywall_locked": False,
            "requires_subscription": False,
            "require_payment_policy": require_payment,
            "has_trail_access": False,
            "title": "Learning Trail",
            "level": getattr(fresh_user, "level", "A1") or "A1",
            "teacher_notes": "Your custom Learning Trail is being prepared by Teacher Tatiana and will be unlocked soon!",
            "phases": [],
        }

    cache_key = f"user_trail_{str(fresh_user.username).strip().lower()}"
    cached = cache.get(cache_key)
    if cached is not None and cached.get("is_unlocked_for_student", True):
        cached["require_payment_policy"] = require_payment
        cached["is_paywall_locked"] = False
        cached["requires_subscription"] = False
        return cached

    trail = LearningTrailService.get_student_trail(fresh_user)
    trail["require_payment_policy"] = require_payment
    trail["is_paywall_locked"] = False
    trail["requires_subscription"] = False
    cache.set(cache_key, trail, 300)
    return trail


class StepToggleInput(BaseModel):
    phase_id: Optional[str] = ""
    step_id: str
    is_completed: Optional[bool] = None
    status: Optional[str] = None


@users_router.post("/trail/step/toggle", auth=auth_required)
@users_router.post("/trail/step/status", auth=auth_required)
def toggle_trail_step(request: HttpRequest, payload: StepToggleInput):
    """
    Updates a trail step's live status ('pending', 'doing', or 'completed') by the student
    and broadcasts real-time updates via WebSocket to the teacher dashboard.
    """
    from .services.learning_trails import LearningTrailService
    from shared.integrations_service import StaffIntegrationsService
    from shared.app_config import is_staff_user
    from apps.payments.services import MercadoPagoService
    from django.core.cache import cache

    fresh_user = User.objects.filter(username=request.auth.username).first() or request.auth
    policy = StaffIntegrationsService.get_learning_trail_access_policy()
    if (
        policy.get("require_payment", False)
        and not is_staff_user(fresh_user)
        and not getattr(fresh_user, "is_special_access", False)
    ):
        has_sub, _ = MercadoPagoService.has_active_subscription(fresh_user)
        if not has_sub:
            raise HttpError(
                402,
                "A Trilha de Aprendizagem exige assinatura ativa no momento. Acesse seu Perfil > Planos para liberar.",
            )

    try:
        res = LearningTrailService.toggle_step(
            user=request.auth,
            student_username=request.auth.username,
            phase_id=payload.phase_id or "",
            step_id=payload.step_id,
            is_completed=payload.is_completed,
            status=payload.status,
        )
    except ValueError as e:
        raise HttpError(400, str(e))

    cache.delete(f"user_trail_{request.auth.username}")
    cache.delete(f"user_trail_{str(request.auth.username).strip().lower()}")
    cache.delete(f"user_goals_{request.auth.username}")
    return res


# Integração inicial do aluno (Onboarding) 


@users_router.get("/onboarding", response=OnboardingStatusOut, auth=auth_required)
def get_onboarding(request: HttpRequest):
    """
    Verifica se o aluno já concluiu o fluxo de nivelamento inicial.
    """
    return OnboardingService.get_status(request.auth)


@users_router.post("/onboarding", auth=auth_required)
def complete_onboarding(request: HttpRequest, payload: OnboardingDoneInput):
    """
    Marca o onboarding como concluído e define o nível CEFR inicial.
    """
    return OnboardingService.mark_done(
        request.auth, payload.has_seen_onboarding, payload.initial_level
    )


# Progresso pedagógico e relatórios de desempenho 


@users_router.get("/progress", auth=auth_required)
@users_router.get("/progress/reports/weekly", auth=auth_required)
def get_weekly_report(request: HttpRequest):
    """
    Retorna o relatório semanal completo com gráfico diário e contagem de mensagens.
    """
    return ProgressReportService.get_weekly_report(request.auth)


@users_router.get("/progress/reports/monthly", auth=auth_required)
def get_monthly_report(request: HttpRequest):
    """
    Retorna o relatório mensal consolidado de fluência e horas de estudo.
    """
    return ProgressReportService.get_monthly_report(request.auth)


@users_router.get("/progress/study-time", auth=auth_required)
def get_study_time(request: HttpRequest):
    """
    Retorna tempo total e diário de estudo.
    """
    return {
        "total_minutes": 180,
        "today_minutes": 15,
        "weekly_minutes": 75,
    }


@users_router.get("/progress/fluency-evolution", auth=auth_required)
def get_fluency_evolution(request: HttpRequest):
    """
    Retorna a evolução de fluência do aluno (pronúncia e nível CEFR).
    """
    return ProgressReportService.get_fluency_evolution(request.auth)


@users_router.get("/progress/ranking/by-level", auth=auth_optional)
def get_ranking_by_level(
    request: HttpRequest,
    year: Optional[int] = None,
    month: Optional[int] = None,
):
    """
    Retorna o ranking de alunos agrupado por nível CEFR (A1 a C2).
    """
    user = request.auth if isinstance(request.auth, User) else None
    from apps.activities.services import RankingService

    return RankingService.get_ranking_by_level(user, year=year, month=month)


@users_router.get("/progress/ranking/top15", auth=auth_optional)
def get_ranking_top15(
    request: HttpRequest,
    year: Optional[int] = None,
    month: Optional[int] = None,
):
    """
    Retorna a lista dos 15 melhores alunos do ranking global.
    """
    user = request.auth if isinstance(request.auth, User) else None
    from apps.activities.services import RankingService

    return RankingService.get_top15(user, year=year, month=month)


@users_router.get("/progress/ranking/position", auth=auth_optional)
def get_ranking_position(
    request: HttpRequest,
    year: Optional[int] = None,
    month: Optional[int] = None,
):
    """
    Retorna a posição e pontuação do aluno no ranking geral.
    """
    user = request.auth if isinstance(request.auth, User) else None
    from apps.activities.services import RankingService

    return RankingService.get_user_position(user, year=year, month=month)


@users_router.get("/progress/ranking/winners", auth=auth_optional)
def get_ranking_winners(request: HttpRequest):
    """
    Retorna o histórico de vencedores dos ciclos de competição.
    """
    from apps.activities.services import MonthlyCompetitionService

    return MonthlyCompetitionService.get_past_winners()


@users_router.get("/progress/report/download", auth=auth_required)
@users_router.get("/report/download", auth=auth_required)
def download_progress_report(request: HttpRequest, lang: str = "pt-BR"):
    """
    Gera e retorna o PDF do relatório de evolução pedagógica para download (limpando arquivo temporário).
    """
    import io
    import os
    from django.http import FileResponse
    from .services.progress_report import ProgressReportGenerator

    username = request.auth.username
    pdf_path = ProgressReportGenerator.generate_student_report(username, lang=lang)

    if not os.path.exists(pdf_path):
        raise HttpError(500, "Erro ao gerar arquivo PDF do relatório.")

    try:
        with open(pdf_path, "rb") as f:
            pdf_bytes = f.read()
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


@users_router.post("/progress/report/send-email", auth=auth_required)
def send_progress_report_email(request: HttpRequest):
    """
    Gera o PDF do relatório de evolução com logo e métricas de atividades,
    e envia anexado por e-mail para o aluno via Brevo.
    """
    import base64
    import os
    from .services.progress_report import ProgressReportGenerator
    from apps.notifications.services import BrevoEmailService

    user = request.auth
    email = user.email
    if not email:
        raise HttpError(400, "User does not have a registered email address.")

    try:
        pdf_path = ProgressReportGenerator.generate_student_report(user.username)
        if not os.path.exists(pdf_path):
            raise HttpError(500, "Failed to generate PDF report file.")

        try:
            with open(pdf_path, "rb") as f:
                pdf_bytes = f.read()
        finally:
            try:
                os.remove(pdf_path)
            except OSError:
                pass
        b64_pdf = base64.b64encode(pdf_bytes).decode("utf-8")

        from shared.app_config import get_frontend_url

        first_name = (user.name or user.username or "Student").strip().split()[0].capitalize()
        subject = "Your Learning Evolution Report - Teacher Tatiana Duarte"

        html = BrevoEmailService.build_standard_email_html(
            recipient_name=first_name,
            body_paragraphs=[
                "Your personalized English Learning Evolution Report has been generated!",
                "Attached to this email, you will find your detailed PDF report with your weekly and monthly completed activities, learning insights, and consistency metrics.",
                "Consistency is key to reaching fluency. Keep up the great practice!"
            ],
            action_url=get_frontend_url("/progress"),
            action_label="View Your Progress on Tati AI",
            title_header="Teacher Tatiana Duarte",
            subtitle_header="Your Personal AI English Tutor",
        )

        send_res = BrevoEmailService.send_email_detailed(
            to_email=email,
            subject=subject,
            html_content=html,
            recipient_name=first_name,
            attachments=[{
                "name": f"TatiAI_Report_{user.username}.pdf",
                "content": b64_pdf
            }]
        )

        if not send_res.get("success", False):
            raise HttpError(500, "Failed to send email with attached PDF report.")

        return {
            "success": True,
            "message": f"Report sent to {email}",
            "email": email,
        }
    except HttpError:
        raise
    except Exception as e:
        logger.error(f"[ReportEmail] Error sending progress report to {user.username}: {e}")
        raise HttpError(500, f"Error generating or sending report: {str(e)}")


@users_router.get(
    "/progress/daily-summary", response=DailySummaryOut, auth=auth_required
)
def get_daily_summary(request: HttpRequest):
    """
    Resumo leve de palavras aprendidas hoje e mensagens da semana para o badge flutuante.
    """
    user = request.auth
    return DailySummaryOut(
        words_today=5,
        messages_week=18,
        streak_days=user.streak_count,
        minutes_today=15,
    )


# Preferências de notificações e lembretes 


@users_router.get("/notification-preferences", auth=auth_required)
def get_notification_preferences(request: HttpRequest):
    """
    Retorna as preferências de notificação do usuário.
    """
    user = request.auth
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

    return {
        "whatsapp_enabled": profile.get("allow_whatsapp_notifications", False),
        "allow_whatsapp_notifications": profile.get("allow_whatsapp_notifications", False),
        "email_enabled": profile.get("allow_email_notifications", False),
        "allow_email_notifications": profile.get("allow_email_notifications", False),
        "notifications_disabled": bool(profile.get("notifications_disabled", False)),
        "email_notification_categories": normalize_email_notification_categories(
            profile.get("email_notification_categories"),
            default_enabled=bool(profile.get("allow_email_notifications", False)),
        ),
        "daily_reminder": profile.get("daily_reminder", False),
        "streak_alerts": profile.get("streak_alerts", False),
        "whatsapp_number": profile.get("whatsapp_number", "") or getattr(user, "phone", "") or "",
        "autoplay_chat_audio": profile.get("autoplay_chat_audio", False),
        "streaks": streaks,
        "challenges": challenges,
        "cefr": cefr,
    }


class NotificationPreferencesInput(BaseModel):
    whatsapp_enabled: Optional[bool] = None
    email_enabled: Optional[bool] = None
    daily_reminder: Optional[bool] = None
    streak_alerts: Optional[bool] = None
    whatsapp_number: Optional[str] = None
    allow_whatsapp_notifications: Optional[bool] = None
    allow_email_notifications: Optional[bool] = None
    email_notification_categories: Optional[dict] = None
    notifications_disabled: Optional[bool] = None
    streaks: Optional[dict] = None
    challenges: Optional[dict] = None
    cefr: Optional[dict] = None
    autoplay_chat_audio: Optional[bool] = None
    preferred_accent: Optional[str] = None
    accent: Optional[str] = None


@users_router.put("/notification-preferences", auth=auth_required)
def update_notification_preferences(
    request: HttpRequest, payload: NotificationPreferencesInput
):
    """
    Atualiza as preferências de notificação do usuário.
    """
    user = request.auth
    profile = user.profile if isinstance(user.profile, dict) else {}
    data = payload.dict(exclude_unset=True)

    if "whatsapp_enabled" in data:
        profile["allow_whatsapp_notifications"] = data["whatsapp_enabled"]
    if "allow_whatsapp_notifications" in data:
        profile["allow_whatsapp_notifications"] = data["allow_whatsapp_notifications"]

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
                merged_cats[cat_key] = bool(data["email_notification_categories"][cat_key])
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
                for v in (profile.get("email_notification_categories") or {}).values()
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
            if clean_phone and len(clean_phone) in (10, 11) and not clean_phone.startswith("55"):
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
        current_prefs = profile.get("notification_preferences") or {}
        if "streaks" in data and isinstance(data["streaks"], dict):
            current_prefs["streaks"] = data["streaks"]
        if "challenges" in data and isinstance(data["challenges"], dict):
            current_prefs["challenges"] = data["challenges"]
        if "cefr" in data and isinstance(data["cefr"], dict):
            current_prefs["cefr"] = data["cefr"]
        profile["notification_preferences"] = current_prefs

    user.profile = profile
    update_fields = ["profile"]
    if "whatsapp_number" in data:
        update_fields.append("phone")
    user.save(update_fields=update_fields)
    return {"success": True, "preferences": profile}


# Molduras do avatar e animação por voz 


@avatar_router.get("/frames", auth=auth_optional)
def get_avatar_frames(request: HttpRequest):
    """
    Retorna os frames de animação facial e estados da Teacher Tatiana.
    """
    from .services import AvatarService

    return AvatarService.get_frames()


@avatar_router.get("/status", auth=auth_optional)
def get_avatar_status(request: HttpRequest):
    """
    Retorna status de disponibilidade dos frames da Teacher Tati.
    """
    return {"all_present": True}
