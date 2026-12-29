import base64
import logging
import os
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model

from ..models import Notification
from .email_service import BrevoEmailService
from .eligibility import can_receive_system_notification
from .email_templates import (
    build_daily_streak_reminder_email_html,
    build_inactivity_nudge_email_html,
    build_streak_broken_email_html,
    build_streak_milestone_email_html,
    build_test_new_activity_email_html,
    build_weekly_report_email_html,
)
from .push_dispatcher import NotificationDispatcher
from .whatsapp import WahaWhatsAppService

User = get_user_model()
logger = logging.getLogger(__name__)


class NotificationSchedulerService:
    """
    Agendador inteligente e individual de notificações (Streak, Relatório Semanal, Inatividade, Marcos).
    Fonte única de verdade consumida tanto pelas tasks Celery Beat (`apps/notifications/tasks.py`)
    quanto pelo runner legado em thread (`apps/notifications/scheduler.py`).
    Garante execução pontual no Horário de Brasília (America/Sao_Paulo) e evita envios indevidos/duplicados.
    """

    @staticmethod
    def _get_brasilia_now() -> datetime:
        return datetime.now(ZoneInfo("America/Sao_Paulo"))

    @staticmethod
    def _get_today_range_utc() -> tuple[datetime, datetime]:
        """
        Retorna o início (00:00:00) e fim (23:59:59) do dia corrente de Brasília, convertidos para UTC.
        """
        today_brt = datetime.now(ZoneInfo("America/Sao_Paulo")).date()
        start_brt = datetime(
            today_brt.year,
            today_brt.month,
            today_brt.day,
            0,
            0,
            0,
            tzinfo=ZoneInfo("America/Sao_Paulo"),
        )
        end_brt = datetime(
            today_brt.year,
            today_brt.month,
            today_brt.day,
            23,
            59,
            59,
            999999,
            tzinfo=ZoneInfo("America/Sao_Paulo"),
        )
        return start_brt.astimezone(timezone.utc), end_brt.astimezone(timezone.utc)

    @staticmethod
    def _ineligible_result(
        user: User, reason: str = "notifications_disabled_or_inactive_30d"
    ) -> dict:
        return {
            "success": True,
            "sent": False,
            "skipped": True,
            "reason": reason,
            "username": getattr(user, "username", ""),
        }

    #    1. LEMBRETE DIÁRIO DE OFENSIVA (STREAK) — 18:00/20:00 BRT
    @staticmethod
    def send_daily_streak_reminder_to_user(user: User, force: bool = False) -> dict:
        """
        Dispara lembrete de streak para um aluno específico se ele NÃO tiver estudado hoje (Horário de Brasília)
        e ainda não tiver recebido notificação hoje.
        """
        from apps.users.services import StreakService

        if not can_receive_system_notification(
            user, channel="in_app", category="streaks"
        ):
            return NotificationSchedulerService._ineligible_result(user)

        first_name = (
            (user.name or user.username or "Student").strip().split()[0].capitalize()
        )
        email = user.email

        streak_data = StreakService.get_streak_data(
            user, "America/Sao_Paulo", include_trophies=False
        )
        if streak_data["has_studied_today"] and not force:
            logger.info(
                f"[StreakReminder] Aluno {user.username} já praticou hoje. Lembrete ignorado."
            )
            return {
                "success": True,
                "sent": False,
                "skipped": True,
                "reason": "already_studied_today",
                "username": user.username,
            }

        streak_val = int(streak_data.get("current_streak") or 0)
        if streak_val <= 0 and not force:
            logger.info(
                f"[StreakReminder] Aluno {user.username} sem ofensiva ativa (current_streak=0). Lembrete ignorado."
            )
            return {
                "success": True,
                "sent": False,
                "skipped": True,
                "reason": "no_active_streak",
                "username": user.username,
            }
        if streak_val <= 0:
            streak_val = 1

        start_today_utc, _ = NotificationSchedulerService._get_today_range_utc()
        already_notified = Notification.objects.filter(
            username=user.username,
            category="streaks",
            title__icontains="streak",
            created_at__gte=start_today_utc,
        ).exists()

        if already_notified and not force:
            logger.info(
                f"[StreakReminder] Aluno {user.username} já foi notificado hoje. Lembrete ignorado."
            )
            return {
                "success": True,
                "sent": False,
                "skipped": True,
                "reason": "already_notified_today",
                "username": user.username,
            }

        title = "Keep Your Study Streak Alive - Teacher Tati"
        body = (
            f"Hello {first_name}! You are on a {streak_val}-day streak. "
            "Practice 5 minutes today with Teacher Tati to keep your progress on track."
        )

        html = build_daily_streak_reminder_email_html(first_name, streak_val)

        email_allowed = bool(email) and can_receive_system_notification(
            user, channel="email", category="streaks"
        )
        email_diag = (
            BrevoEmailService.send_email_detailed(email, title, html, first_name)
            if email_allowed
            else {}
        )
        push_diag = NotificationDispatcher.send_push_to_user(
            user.username, title, body, url="/activities", tag="streak-reminder"
        )
        Notification.objects.create(
            username=user.username, category="streaks", title=title, body=body
        )

        student_phone = WahaWhatsAppService.extract_student_phone(user)
        allow_wa = WahaWhatsAppService.is_whatsapp_allowed(user)
        wa_sent = False
        if student_phone and allow_wa:
            from shared.app_config import get_frontend_url

            home_url = get_frontend_url("/")
            practice_line = (
                f"Practice now: {home_url}"
                if home_url
                else "Practice now on the platform!"
            )
            wa_msg = (
                f"Hi, {first_name},\n\n"
                f"I noticed you haven't practiced yet today. Is everything okay?\n\n"
                f"You are currently on a *{streak_val}-day study streak* on Taty's Hub. "
                f"Practice for just 5 minutes today to keep your streak alive!\n\n"
                f"{practice_line}"
            )
            wa_sent = WahaWhatsAppService.send_message(
                phone_number=student_phone,
                message=wa_msg,
                recipient_user=user,
            )

        return {
            "success": True,
            "sent": True,
            "username": user.username,
            "type": "streak_reminder",
            "email_sent": email_diag.get("success", False),
            "whatsapp_sent": wa_sent,
            "push": push_diag,
        }

    @staticmethod
    def send_daily_streak_reminders_to_all_active_students(
        force: bool = False,
    ) -> dict:
        """
        Dispara lembrete diário de streak APENAS para os alunos ativos que ainda NÃO estudaram hoje.
        """
        UserModel = get_user_model()
        students = list(UserModel.objects.filter(role="student"))
        if not students:
            logger.info("[StreakReminder] Nenhum aluno ativo encontrado.")
            return {"sent": 0, "total_students": 0, "skipped_already_studied": 0}

        sent_count = 0
        skipped_studied = 0
        skipped_notified = 0

        for s in students:
            res = NotificationSchedulerService.send_daily_streak_reminder_to_user(
                s, force=force
            )
            if res.get("sent"):
                sent_count += 1
            elif res.get("reason") == "already_studied_today":
                skipped_studied += 1
            elif res.get("reason") == "already_notified_today":
                skipped_notified += 1

        logger.info(
            f"[StreakReminder] Concluído às {NotificationSchedulerService._get_brasilia_now().strftime('%H:%M:%S')} BRT: "
            f"{sent_count} enviados, {skipped_studied} já estudaram hoje, {skipped_notified} já notificados (Total: {len(students)})."
        )
        return {
            "success": True,
            "sent": sent_count,
            "skipped_already_studied": skipped_studied,
            "skipped_already_notified": skipped_notified,
            "total_students": len(students),
        }

    #    2. RELATÓRIO SEMANAL DE EVOLUÇÃO — DOMINGOS 19:00 BRT
    @staticmethod
    def send_weekly_report_to_user(user: User, force: bool = False) -> dict:
        """
        Dispara o Relatório Semanal de Evolução com métricas reais para um usuário.
        """
        from apps.users.services import ProgressReportService

        if not can_receive_system_notification(
            user, channel="in_app", category="weekly_reports"
        ):
            return NotificationSchedulerService._ineligible_result(user)

        first_name = (
            (user.name or user.username or "Student").strip().split()[0].capitalize()
        )
        email = user.email

        five_days_ago = datetime.now(timezone.utc) - timedelta(days=5)
        already_sent = Notification.objects.filter(
            username=user.username,
            category="weekly_report",
            created_at__gte=five_days_ago,
        ).exists()

        if already_sent and not force:
            logger.info(
                f"[WeeklyReport] Aluno {user.username} já recebeu relatório semanal nos últimos 5 dias."
            )
            return {
                "success": True,
                "sent": False,
                "skipped": True,
                "reason": "already_sent_this_week",
                "username": user.username,
            }

        report_data = (
            ProgressReportService.get_weekly_report(user)
            if hasattr(ProgressReportService, "get_weekly_report")
            else {}
        )
        mins_studied = report_data.get("study_time_minutes", 0)
        acts_done = report_data.get("exercises_completed", 0)

        title = "Your Weekly English Progress Report - Teacher Tati"
        body = (
            f"Hello {first_name}! Your weekly report is ready: "
            f"{mins_studied} min practiced and {acts_done} activities completed."
        )

        attachments = None
        pdf_path = None
        try:
            from apps.users.services.progress_report import ProgressReportGenerator

            pdf_path = ProgressReportGenerator.generate_student_report(user.username)
            if pdf_path and os.path.exists(pdf_path):
                with open(pdf_path, "rb") as f:
                    b64_pdf = base64.b64encode(f.read()).decode("utf-8")
                attachments = [
                    {
                        "name": f"TatiAI_Weekly_Report_{user.username}.pdf",
                        "content": b64_pdf,
                    }
                ]
        except Exception as e:
            logger.error(
                f"[WeeklyReport] Failed to attach PDF to email for {user.username}: {e}"
            )
        finally:
            if pdf_path:
                try:
                    os.remove(pdf_path)
                except OSError:
                    pass

        html = build_weekly_report_email_html(first_name, mins_studied, acts_done)

        email_allowed = bool(email) and can_receive_system_notification(
            user, channel="email", category="weekly_reports"
        )
        email_diag = (
            BrevoEmailService.send_email_detailed(
                email, title, html, first_name, attachments=attachments
            )
            if email_allowed
            else {}
        )
        push_diag = NotificationDispatcher.send_push_to_user(
            user.username, title, body, url="/progress", tag="weekly-report"
        )
        Notification.objects.create(
            username=user.username,
            category="weekly_report",
            title=title,
            body=body,
        )

        wa_sent = False

        return {
            "success": True,
            "sent": True,
            "username": user.username,
            "type": "weekly_report",
            "email_sent": email_diag.get("success", False),
            "whatsapp_sent": wa_sent,
            "push": push_diag,
        }

    @staticmethod
    def send_weekly_reports_to_all_active_students(force: bool = False) -> dict:
        """
        Executa aos domingos às 19:00 (Horário de Brasília).
        Dispara o relatório semanal de evolução para todos os alunos ativos.
        """
        UserModel = get_user_model()
        students = list(UserModel.objects.filter(role="student"))
        if not students:
            logger.info("[WeeklyReport] Nenhum aluno ativo encontrado.")
            return {"sent": 0, "total_students": 0, "skipped": 0}

        sent_count = 0
        skipped_count = 0

        for s in students:
            res = NotificationSchedulerService.send_weekly_report_to_user(
                s, force=force
            )
            if res.get("sent"):
                sent_count += 1
            else:
                skipped_count += 1

        logger.info(
            f"[WeeklyReport] Concluído: {sent_count} relatórios enviados, {skipped_count} ignorados por duplicata."
        )
        return {
            "success": True,
            "sent": sent_count,
            "skipped": skipped_count,
            "total_students": len(students),
        }

    #    3. INCENTIVO DE INATIVIDADE (NUDGE) — 14:00 BRT
    @staticmethod
    def send_inactivity_nudge_to_user(user: User, force: bool = False) -> dict:
        """
        Dispara incentivo de retorno para alunos inativos há 3+ dias (até 30 dias sem uso).
        """
        if not can_receive_system_notification(
            user, channel="in_app", category="inactivity_nudges"
        ):
            return NotificationSchedulerService._ineligible_result(user)
        first_name = (
            (user.name or user.username or "Student").strip().split()[0].capitalize()
        )
        email = user.email

        five_days_ago = datetime.now(timezone.utc) - timedelta(days=5)
        already_nudged = Notification.objects.filter(
            username=user.username,
            category="retention",
            created_at__gte=five_days_ago,
        ).exists()

        if already_nudged and not force:
            return {
                "success": True,
                "sent": False,
                "skipped": True,
                "reason": "already_nudged_recently",
                "username": user.username,
            }

        title = "Teacher Tatiana is Waiting for You - Let's Practice"
        body = (
            f"Hello {first_name}, it has been a few days since your last practice. "
            "A quick 3-minute conversation keeps your English skills sharp."
        )

        html = build_inactivity_nudge_email_html(first_name)

        email_allowed = bool(email) and can_receive_system_notification(
            user, channel="email", category="inactivity_nudges"
        )
        email_diag = (
            BrevoEmailService.send_email_detailed(email, title, html, first_name)
            if email_allowed
            else {}
        )
        push_diag = NotificationDispatcher.send_push_to_user(
            user.username, title, body, url="/chat", tag="inactivity-nudge"
        )
        Notification.objects.create(
            username=user.username, category="retention", title=title, body=body
        )

        wa_sent = False

        return {
            "success": True,
            "sent": True,
            "username": user.username,
            "type": "inactivity_nudge",
            "email_sent": email_diag.get("success", False),
            "whatsapp_sent": wa_sent,
            "push": push_diag,
        }

    @staticmethod
    def send_inactivity_nudges_to_all_inactive_students(
        force: bool = False,
    ) -> dict:
        """
        Executa às 14:00 (Horário de Brasília).
        Verifica alunos que não praticam há entre 3 e 14 dias e envia incentivo.
        """
        UserModel = get_user_model()
        students = list(UserModel.objects.filter(role="student"))
        if not students:
            return {"sent": 0, "total_students": 0}

        today_brt = datetime.now(ZoneInfo("America/Sao_Paulo")).date()
        sent_count = 0
        skipped_count = 0

        for s in students:
            streak_data = s.streak_data if isinstance(s.streak_data, dict) else {}
            last_date_str = streak_data.get("last_study_date")
            is_inactive = False

            if last_date_str:
                try:
                    last_d = datetime.fromisoformat(last_date_str[:10]).date()
                    diff = (today_brt - last_d).days
                    if 3 <= diff <= 14:
                        is_inactive = True
                except Exception:
                    pass
            elif getattr(s, "created_at", None):
                try:
                    created_dt = s.created_at
                    if (
                        hasattr(created_dt, "astimezone")
                        and created_dt.tzinfo is not None
                    ):
                        created_d = created_dt.astimezone(
                            ZoneInfo("America/Sao_Paulo")
                        ).date()
                    elif hasattr(created_dt, "date"):
                        created_d = created_dt.date()
                    else:
                        created_d = datetime.fromisoformat(str(created_dt)[:10]).date()
                    account_age = (today_brt - created_d).days
                    if 3 <= account_age <= 14:
                        is_inactive = True
                except Exception:
                    pass

            if is_inactive:
                res = NotificationSchedulerService.send_inactivity_nudge_to_user(
                    s, force=force
                )
                if res.get("sent"):
                    sent_count += 1
                else:
                    skipped_count += 1

        return {
            "success": True,
            "sent": sent_count,
            "skipped": skipped_count,
            "total_students": len(students),
        }

    #    4. STREAK BROKEN (COMEBACK)
    @staticmethod
    def send_streak_broken_to_user(user: User, force: bool = False) -> dict:
        if not can_receive_system_notification(
            user, channel="in_app", category="streaks"
        ):
            return NotificationSchedulerService._ineligible_result(user)
        first_name = (
            (user.name or user.username or "Student").strip().split()[0].capitalize()
        )
        email = user.email

        seven_days_ago = datetime.now(timezone.utc) - timedelta(days=7)
        already_notified = Notification.objects.filter(
            username=user.username,
            category="streaks",
            title__icontains="fresh start",
            created_at__gte=seven_days_ago,
        ).exists()

        if already_notified and not force:
            return {
                "success": True,
                "sent": False,
                "skipped": True,
                "reason": "already_sent_recently",
                "username": user.username,
            }

        title = "A Fresh Start Awaits You - Teacher Tati"
        body = (
            f"Hello {first_name}, your streak ended, but consistency is about bouncing right back. "
            "Today is Day 1 of your next streak!"
        )

        html = build_streak_broken_email_html(first_name)

        email_allowed = bool(email) and can_receive_system_notification(
            user, channel="email", category="streaks"
        )
        email_diag = (
            BrevoEmailService.send_email_detailed(email, title, html, first_name)
            if email_allowed
            else {}
        )
        push_diag = NotificationDispatcher.send_push_to_user(
            user.username, title, body, url="/chat", tag="streak-broken"
        )
        Notification.objects.create(
            username=user.username, category="streaks", title=title, body=body
        )

        return {
            "success": True,
            "sent": True,
            "username": user.username,
            "type": "streak_broken",
            "email_sent": email_diag.get("success", False),
            "push": push_diag,
        }

    #    5. STREAK MILESTONE (7, 14, 30 DIAS)
    @staticmethod
    def send_streak_milestone_to_user(
        user: User, milestone: int = 7, force: bool = False
    ) -> dict:
        if not can_receive_system_notification(
            user, channel="in_app", category="achievements"
        ):
            return NotificationSchedulerService._ineligible_result(user)
        first_name = (
            (user.name or user.username or "Student").strip().split()[0].capitalize()
        )
        email = user.email

        title = f"Milestone Achieved: {milestone} Days in a Row - Teacher Tati"
        already_notified = Notification.objects.filter(
            username=user.username,
            category="achievements",
            title=title,
        ).exists()

        if already_notified and not force:
            return {
                "success": True,
                "sent": False,
                "skipped": True,
                "reason": "already_awarded",
                "username": user.username,
            }

        body = (
            f"Congratulations {first_name}! You have reached a {milestone}-day study streak. "
            "You are building a powerful English habit."
        )

        html = build_streak_milestone_email_html(first_name, milestone)

        email_allowed = bool(email) and can_receive_system_notification(
            user, channel="email", category="achievements"
        )
        email_diag = (
            BrevoEmailService.send_email_detailed(email, title, html, first_name)
            if email_allowed
            else {}
        )
        push_diag = NotificationDispatcher.send_push_to_user(
            user.username, title, body, url="/achievements", tag="streak-milestone"
        )
        Notification.objects.create(
            username=user.username, category="achievements", title=title, body=body
        )

        return {
            "success": True,
            "sent": True,
            "username": user.username,
            "type": "streak_milestone",
            "email_sent": email_diag.get("success", False),
            "push": push_diag,
        }

    #    6. DISPARO DE TESTE CONTROLADO (INDIVIDUAL OU GERAL)
    @staticmethod
    def send_test_notification_to_user(
        user: User, notification_type: str = "streak_reminder", force: bool = True
    ) -> dict:
        """
        Dispara APENAS a notificação solicitada para validação técnica individual,
        ou todas se explicitamente solicitado com notification_type='all'.
        """
        if notification_type == "streak_reminder":
            return NotificationSchedulerService.send_daily_streak_reminder_to_user(
                user, force=force
            )
        if notification_type == "weekly_report":
            return NotificationSchedulerService.send_weekly_report_to_user(
                user, force=force
            )
        if notification_type == "inactivity_nudge":
            return NotificationSchedulerService.send_inactivity_nudge_to_user(
                user, force=force
            )
        if notification_type == "streak_broken":
            return NotificationSchedulerService.send_streak_broken_to_user(
                user, force=force
            )
        if notification_type == "streak_milestone":
            return NotificationSchedulerService.send_streak_milestone_to_user(
                user, milestone=7, force=force
            )
        if notification_type == "new_activity":
            if not can_receive_system_notification(
                user, channel="in_app", category="new_activities"
            ):
                return NotificationSchedulerService._ineligible_result(user)
            first_name = (
                (user.name or user.username or "Student")
                .strip()
                .split()[0]
                .capitalize()
            )
            title = "New Activity Available: Everyday English Practice"
            body = f"Hello {first_name}! Teacher Tatiana just published a new activity designed for your level. Check it out!"
            html = build_test_new_activity_email_html(first_name)
            email = user.email
            email_allowed = bool(email) and can_receive_system_notification(
                user, channel="email", category="new_activities"
            )
            email_diag = (
                BrevoEmailService.send_email_detailed(email, title, html, first_name)
                if email_allowed
                else {}
            )
            push_diag = NotificationDispatcher.send_push_to_user(
                user.username, title, body, url="/activities", tag="new-activity"
            )
            Notification.objects.create(
                username=user.username,
                category="new_activity",
                title=title,
                body=body,
            )
            return {
                "success": True,
                "sent": True,
                "type": "new_activity",
                "email_sent": email_diag.get("success", False),
                "push": push_diag,
            }
        if notification_type == "all":
            results = [
                NotificationSchedulerService.send_daily_streak_reminder_to_user(
                    user, force=True
                ),
                NotificationSchedulerService.send_weekly_report_to_user(
                    user, force=True
                ),
                NotificationSchedulerService.send_streak_broken_to_user(
                    user, force=True
                ),
                NotificationSchedulerService.send_streak_milestone_to_user(
                    user, milestone=7, force=True
                ),
                NotificationSchedulerService.send_inactivity_nudge_to_user(
                    user, force=True
                ),
            ]
            return {
                "success": True,
                "username": user.username,
                "dispatched_count": len(results),
                "details": results,
            }
        return {
            "success": False,
            "error": (
                f"Tipo de notificação desconhecido: '{notification_type}'. "
                "Tipos válidos: streak_reminder, weekly_report, inactivity_nudge, streak_broken, streak_milestone, new_activity, all."
            ),
        }

    @staticmethod
    def send_all_test_notifications_to_user(user: User) -> dict:
        """
        Compatibilidade retroativa: dispara todos os testes explicitamente requisitados.
        """
        return NotificationSchedulerService.send_test_notification_to_user(
            user, notification_type="all", force=True
        )

    #    7. FONTE ÚNICA DE EXECUÇÃO AGENDADA (CELERY BEAT + RUNNER LEGADO)
    @classmethod
    def run_midnight_streak_reset_job(cls) -> dict:
        """
        Zera no banco todas as ofensivas expiradas assim que vira o dia (00:00..23:59 sem uso).
        """
        from apps.users.services import StreakService

        res = StreakService.reset_expired_streaks()
        logger.info(
            f"[Scheduler] Reset de ofensivas à meia-noite concluído: {res.get('reset_count', 0)} zeradas."
        )
        return res

    @classmethod
    def run_daily_streak_job(cls, *, stop_waha_after: bool = False) -> dict:
        """
        Executa o job diário de lembretes de streak com idempotência por aluno.
        Não aborta o lote global se apenas 1 aluno recebeu anteriormente; só sinaliza
        `skipped=True` quando nenhum aluno restante precisou ser notificado e já houve disparos hoje.
        """
        start_today_utc, _ = cls._get_today_range_utc()
        had_prior_today = Notification.objects.filter(
            category="streaks",
            title__icontains="streak",
            created_at__gte=start_today_utc,
        ).exists()

        res = cls.send_daily_streak_reminders_to_all_active_students()

        if stop_waha_after and res.get("sent", 0) > 0:
            try:
                from apps.notifications.services.waha_client import WahaService

                sess_name = os.getenv("WAHA_SESSION", "default")
                logger.info(
                    f"[Scheduler] Finalizando sessão WAHA '{sess_name}' para liberar memória RAM do Chromium..."
                )
                stop_res = WahaService.stop_session(sess_name)
                logger.info(f"[Scheduler] Sessão WAHA parada: {stop_res}")
            except Exception as waha_err:
                logger.warning(
                    f"[Scheduler] Falha ao parar sessão WAHA pós-streak: {waha_err}"
                )

        if res.get("sent", 0) == 0 and had_prior_today:
            logger.info(
                "[Scheduler] Todos os lembretes de streak elegíveis já foram processados hoje."
            )
            return {
                **res,
                "success": True,
                "skipped": True,
                "reason": "already_processed_today",
            }

        return res

    @classmethod
    def run_inactivity_nudges_job(cls) -> dict:
        """
        Executa o job diário de incentivo de inatividade com idempotência por aluno.
        """
        start_today_utc, _ = cls._get_today_range_utc()
        had_prior_today = Notification.objects.filter(
            category="retention",
            created_at__gte=start_today_utc,
        ).exists()

        res = cls.send_inactivity_nudges_to_all_inactive_students()
        if res.get("sent", 0) == 0 and had_prior_today:
            logger.info(
                "[Scheduler] Todos os lembretes de inatividade elegíveis já foram processados hoje."
            )
            return {
                **res,
                "success": True,
                "skipped": True,
                "reason": "already_processed_today",
            }
        return res

    @classmethod
    def run_weekly_reports_job(cls) -> dict:
        """
        Executa o job semanal de relatórios de evolução com idempotência por aluno.
        """
        start_today_utc, _ = cls._get_today_range_utc()
        had_prior_today = Notification.objects.filter(
            category="weekly_report",
            created_at__gte=start_today_utc,
        ).exists()

        res = cls.send_weekly_reports_to_all_active_students()
        if res.get("sent", 0) == 0 and had_prior_today:
            logger.info(
                "[Scheduler] Todos os relatórios semanais elegíveis já foram processados hoje."
            )
            return {
                **res,
                "success": True,
                "skipped": True,
                "reason": "already_processed_today",
            }
        return res

    @classmethod
    def run_monthly_competition_close_job(cls) -> dict:
        """
        Executa o fechamento do ciclo da competição mensal (Dia 1).
        """
        from apps.activities.services import MonthlyCompetitionService

        return MonthlyCompetitionService.close_and_notify_admin()
