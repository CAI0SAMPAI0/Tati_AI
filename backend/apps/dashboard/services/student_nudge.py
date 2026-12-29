import logging
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional
from django.core.cache import cache
from django.db import connection
from django.db.models import Count, Max, Q
from django.db.models.functions import TruncDate
from shared.exceptions import DomainHttpError as HttpError

from apps.activities.models import (
    ActivitySubmission,
    Flashcard,
    Game,
    Module,
    NewsItem,
    Podcast,
    PremiumContent,
    UserVocabulary,
)
from apps.authentication.models import User
from apps.chat.models import CEFRSimulation, Conversation, Message, SimulationScenario
from shared.cache import (
    get_cache_version,
    invalidate_dashboard_content_caches,
    invalidate_dashboard_reports_caches,
    invalidate_exam_caches,
    invalidate_whatsapp_students_caches,
    make_cache_segment,
    sync_cache_delete_many,
    sync_cache_get,
    sync_cache_set,
)
from shared.text_utils import normalize_slug
from .datetime_utils import (
    EXCLUDED_USERS,
    SP_TZ,
    format_sp_date,
    format_sp_datetime,
    format_sp_time,
    parse_dt_to_sp,
)

logger = logging.getLogger(__name__)


def _notify_dashboard_section(*args, **kwargs) -> None:
    import apps.dashboard.services as _pkg

    _pkg._notify_dashboard_section(*args, **kwargs)


class StudentNudgeDashboardMixin:
    @staticmethod
    def nudge_student(
        username: str, message: str, sender_user: Optional[User] = None
    ) -> dict:
        import os
        import uuid

        u = User.objects.filter(username=username).first()
        if not u:
            raise HttpError(404, "Estudante não encontrado.")

        # 1. Cria ou recupera uma conversa ativa do aluno e insere a mensagem da Teacher Tati
        conv = (
            Conversation.objects.filter(username=username)
            .order_by("-updated_at")
            .first()
        )
        if not conv:
            conv = Conversation.objects.create(
                id=str(uuid.uuid4()),
                username=username,
                title="Mensagem da Teacher Tati",
            )

        Message.objects.create(
            id=uuid.uuid4(),
            session_id=str(conv.id),
            username=username,
            role="assistant",
            content=message,
        )

        # 2. Registra Notificação In-App e envia via WebSocket em tempo real
        from apps.notifications.models import Notification
        from apps.notifications.realtime import notify_user

        notif = Notification.objects.create(
            id=uuid.uuid4(),
            username=username,
            category="nudge",
            title="Teacher Tati",
            body=message,
            is_read=False,
        )
        try:
            notify_user(
                username,
                "in_app_notification",
                {
                    "id": str(notif.id),
                    "category": "nudge",
                    "title": "Teacher Tati",
                    "body": message,
                    "message": message,
                    "url": "/chat",
                    "is_read": False,
                    "created_at": (
                        notif.created_at.isoformat() if notif.created_at else ""
                    ),
                },
            )
        except Exception:
            pass

        # 3. Dispara E-mail via Brevo/Resend/SMTP
        import html
        from apps.notifications.services import (
            BrevoEmailService,
            WahaWhatsAppService,
            can_receive_system_notification,
        )
        from shared.app_config import get_frontend_url, is_programmer_user

        chat_link = get_frontend_url("/chat")
        email_sent = False
        if u.email and can_receive_system_notification(
            u, channel="email", category="inactivity_nudges"
        ):
            recipient_name = (
                (u.name or u.username or "Student").strip().split()[0].capitalize()
            )
            clean_msg = message.strip()
            safe_clean_msg = html.escape(clean_msg)

            highlight = f"""
            <div style="background: #f3f4f6; border-radius: 12px; padding: 16px; color: #111827;">
                <p style="margin: 0; font-size: 15px; font-style: italic; color: #111827;">&ldquo;{safe_clean_msg}&rdquo;</p>
            </div>
            """
            html_content = BrevoEmailService.build_standard_email_html(
                recipient_name=recipient_name,
                body_paragraphs=[
                    "I am checking in to remind you of the importance of maintaining consistency in your English studies. A little practice every day makes all the difference in unlocking your fluency!"
                ],
                action_url=chat_link,
                action_label="Reply to Teacher Tati Now",
                highlight_card_html=highlight,
                title_header="Message from Teacher Tatiana",
                subtitle_header="Taty's English Class • Direct Message",
            )
            diag = BrevoEmailService.send_email_detailed(
                to_email=u.email,
                subject=f"Teacher Tati: {clean_msg[:40]}...",
                html_content=html_content,
                recipient_name=recipient_name,
            )
            email_sent = diag.get("success", False)

        # 4. Dispara WhatsApp se o aluno tiver número cadastrado
        whatsapp_sent = False
        prof = u.profile if isinstance(u.profile, dict) else {}
        phone = (
            prof.get("whatsapp_number")
            or prof.get("phone")
            or getattr(u, "whatsapp_number", None)
        )
        if phone and can_receive_system_notification(
            u, channel="whatsapp", category="inactivity_nudges"
        ):
            is_prog = bool(sender_user and is_programmer_user(sender_user))
            from apps.notifications.services.waha_client import WahaService

            target_session = os.getenv("WAHA_SESSION", "default")
            if is_prog:
                # Se o programador estiver com sua sessão conectada no WAHA, usa ela
                prog_active = any(
                    s.get("name") == "programador"
                    and s.get("status") in ("WORKING", "CONNECTED")
                    for s in WahaService.get_sessions()
                )
                if prog_active:
                    target_session = "programador"

            # Acorda o WAHA sob demanda caso a sessão esteja parada
            try:
                WahaService.start_session(target_session)
            except Exception as start_err:
                logger.warning(
                    f"[WAHA Nudge] Aviso ao iniciar sessão {target_session}: {start_err}"
                )

            reply_suffix = (
                f"\n\nAcesse para responder: {chat_link}" if chat_link else ""
            )
            whatsapp_sent = WahaWhatsAppService.send_message(
                phone_number=str(phone),
                message=f"*Teacher Tati:*\n\n{message}{reply_suffix}",
                sender_user=sender_user,
                recipient_user=u,
                session=target_session,
            )

            # Coloca o WAHA para dormir após o disparo para liberar a RAM do Chromium
            import threading
            import time

            def _delayed_stop_session(sess_name: str):
                time.sleep(5.0)
                try:
                    logger.info(
                        f"[WAHA Nudge] Colocando sessão '{sess_name}' para dormir após envio do nudge..."
                    )
                    WahaService.stop_session(sess_name)
                except Exception as stop_err:
                    logger.warning(
                        f"[WAHA Nudge] Falha ao colocar sessão '{sess_name}' em repouso: {stop_err}"
                    )

            threading.Thread(
                target=_delayed_stop_session, args=(target_session,), daemon=True
            ).start()

        return {
            "success": True,
            "username": username,
            "email_sent": email_sent,
            "whatsapp_sent": whatsapp_sent,
            "message": "Nudge despachado com sucesso!",
        }
