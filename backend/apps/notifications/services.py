import os
import json
import logging
import httpx
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from typing import List, Optional, Any
from django.contrib.auth import get_user_model

from .models import Notification, PushSubscription
from .schemas import NotificationOut, SubscribePushInput

User = get_user_model()
logger = logging.getLogger(__name__)

WAHA_API_URL = os.getenv("WAHA_API_URL", "")
WAHA_API_KEY = os.getenv("WAHA_API_KEY", "")


def get_brevo_api_key() -> Optional[str]:
    # Checa possíveis variáveis de ambiente para a chave do Brevo
    for key_name in [
        "BREVO_API_KEY",
        "BREVO_API_KEY_TATY",
        "brevo_api_key",
        "BREVO_KEY",
        "brevo_smtp_key",
        "SMTP_PASSWORD",
        "smtp_password",
    ]:
        val = os.getenv(key_name)
        if val and ("xkeysib-" in val or "xsmtpsib-" in val or len(val) > 20):
            return val.strip()
    return None


_CACHED_BREVO_VERIFIED_SENDER: Optional[str] = None


def get_verified_sender_email() -> str | None:
    # Brevo exige que o remetente seja um e-mail verificado e ativo na conta Brevo
    global _CACHED_BREVO_VERIFIED_SENDER
    if _CACHED_BREVO_VERIFIED_SENDER:
        return _CACHED_BREVO_VERIFIED_SENDER

    brevo_key = get_brevo_api_key()
    if brevo_key:
        try:
            with httpx.Client(timeout=5.0) as client:
                r = client.get(
                    "https://api.brevo.com/v3/senders",
                    headers={"api-key": brevo_key, "Accept": "application/json"},
                )
                if r.status_code == 200:
                    senders = r.json().get("senders") or []
                    active_emails = [
                        s.get("email", "").strip()
                        for s in senders
                        if s.get("active") and s.get("email")
                    ]
                    if active_emails:
                        _CACHED_BREVO_VERIFIED_SENDER = active_emails[0]
                        return _CACHED_BREVO_VERIFIED_SENDER
        except Exception:
            pass

    from django.conf import settings

    fallback_email = "caio.matos@aedb.br"
    candidates = [
        os.getenv("SMTP_FROM"),
        os.getenv("SMTP_USER"),
        os.getenv("BREVO_SENDER_EMAIL"),
        os.getenv("RESEND_FROM"),
        os.getenv("login_smtp"),
        getattr(settings, "DEFAULT_FROM_EMAIL", None),
        fallback_email,
    ]
    unverified_domains = ("@smtp-brevo.com", "@tati.ai", "@tati-ai.com", "@example.com")
    for email in candidates:
        if email and isinstance(email, str):
            email_clean = email.strip()
            if (
                email_clean
                and "@" in email_clean
                and not any(email_clean.lower().endswith(d) for d in unverified_domains)
                and "smtp-brevo" not in email_clean.lower()
            ):
                return email_clean
    return fallback_email


def _normalize_smtp_host(raw: str) -> str:
    host = (raw or "").strip().strip('"').strip("'")
    if not host:
        return ""
    if host.startswith("://"):
        host = host[3:]
    for prefix in ("smtp://", "smtps://", "http://", "https://"):
        if host.lower().startswith(prefix):
            host = host[len(prefix):]
    host = host.strip().strip("/")
    if host.lower() == "gmail.com":
        return "smtp.gmail.com"
    return host


def _resolve_smtp_from_header(default_from: str, smtp_user: str, fallback_name: str = "Taty Hub") -> str:
    raw = (default_from or "").strip().strip('"').strip("'")
    user_clean = (smtp_user or "").strip().strip('"').strip("'")
    if raw and "<" in raw and "@" in raw and ">" in raw:
        return raw
    if raw and "@" in raw:
        return f"{fallback_name} <{raw}>"
    display_name = raw or fallback_name
    if user_clean and "@" in user_clean:
        return f"{display_name} <{user_clean}>"
    return display_name


def _html_to_plain_text(html: str) -> str:
    import re
    from html import unescape

    if not html:
        return ""
    text = re.sub(r"(?is)<(script|style).*?>.*?</\1>", "", html)
    text = re.sub(r"(?i)<br\s*/?>", "\n", text)
    text = re.sub(r"(?i)</(p|div|h[1-6]|li|tr|hr)>", "\n", text)
    text = re.sub(r"<[^>]+>", "", text)
    text = unescape(text)
    lines = [ln.strip() for ln in text.splitlines()]
    return "\n".join(ln for ln in lines if ln).strip()


class BrevoEmailService:
    @classmethod
    def build_standard_email_html(
            cls,
            recipient_name: str,
            body_paragraphs: list[str],
            action_url: str = "",
            action_label: str = "",
            highlight_card_html: str = "",
            title_header: str = "Teacher Tatiana Duarte",
            subtitle_header: str = "Taty's English Class",
            *,
            greeting: Optional[str] = None,
            alert_html: str = "",
            metadata_lines: Optional[list[str]] = None,
            footer_note: str = "",
            max_width: int = 520,
            accent_color: str = "#6366f1",
    ) -> str:
        """
        Gera HTML de e-mail unificado seguindo o padrão visual limpo do 2FA:
        card branco arredondado (#ffffff, border #e5e7eb, radius 16px), título em destaque,
        blocos suaves em #f3f4f6, caixa de alerta opcional, metadados e rodapé discreto.
        """
        greeting_html = ""
        if greeting is not None:
            if greeting.strip():
                greeting_html = f'<p style="margin: 0 0 12px 0; font-size: 15px; color: #111827;">{greeting}</p>'
        elif recipient_name:
            greeting_html = (
                f'<p style="margin: 0 0 12px 0; font-size: 15px; color: #111827;">'
                f'Hello, <strong>{recipient_name}</strong>!</p>'
            )

        body_paragraphs_html = "".join(
            f'<p style="margin: 0 0 12px 0; font-size: 14.5px; color: #374151; line-height: 1.6;">{p}</p>'
            for p in (body_paragraphs or [])
            if p and str(p).strip()
        )

        highlight_section = (
            f'<div style="margin: 20px 0;">{highlight_card_html}</div>'
            if (highlight_card_html or "").strip()
            else ""
        )

        action_section = ""
        if (action_url or "").strip() and (action_label or "").strip():
            action_section = (
                f'<div style="margin: 22px 0 6px 0; text-align: center;">'
                f'<a href="{action_url}" style="background-color: {accent_color}; color: #ffffff; '
                f'padding: 13px 24px; text-decoration: none; border-radius: 12px; font-weight: 700; '
                f'font-size: 14.5px; display: inline-block;">{action_label}</a>'
                f'</div>'
            )

        alert_section = ""
        if (alert_html or "").strip():
            alert_section = (
                f'<div style="background: #fef2f2; border: 1px solid #fecaca; border-radius: 14px; '
                f'padding: 16px; margin-top: 22px;">'
                f'<p style="margin: 0; font-size: 13px; line-height: 1.5; color: #991b1b;">{alert_html}</p>'
                f'</div>'
            )

        metadata_section = ""
        if metadata_lines:
            meta_items = "".join(
                f'<p style="margin: 0;">{line}</p>'
                for line in metadata_lines
                if line and str(line).strip()
            )
            if meta_items:
                metadata_section = (
                    f'<div style="border-top: 1px solid #e5e7eb; margin-top: 22px; padding-top: 16px; '
                    f'font-size: 13px; line-height: 1.6; color: #4b5563;">{meta_items}</div>'
                )

        eyebrow_html = (
            f'<p style="margin: 0 0 6px 0; font-size: 11px; font-weight: 700; letter-spacing: 0.06em; '
            f'text-transform: uppercase; color: #6b7280;">{subtitle_header}</p>'
            if (subtitle_header or "").strip()
            else ""
        )

        footer_parts = []
        if (footer_note or "").strip():
            footer_parts.append(f'<p style="margin: 0 0 6px 0;">{footer_note}</p>')
        footer_parts.append(
            '<p style="margin: 0;">Taty\'s English Class — Teacher Tati AI. Todos os direitos reservados.</p>'
        )
        footer_html = "".join(footer_parts)

        return f"""<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
</head>
<body style="font-family: Arial, Helvetica, sans-serif; background-color: #f9fafb; margin: 0; padding: 24px 12px; color: #111827; line-height: 1.55;">
    <div style="font-family: Arial, Helvetica, sans-serif; max-width: {max_width}px; margin: 0 auto; padding: 24px; border: 1px solid #e5e7eb; border-radius: 16px; background-color: #ffffff; color: #111827;">
        {eyebrow_html}
        <h2 style="color: {accent_color}; margin: 0 0 16px 0; font-size: 21px; font-weight: 700; line-height: 1.25;">{title_header}</h2>

        {greeting_html}
        {body_paragraphs_html}
        {highlight_section}
        {action_section}
        {alert_section}
        {metadata_section}

        <div style="border-top: 1px solid #e5e7eb; margin-top: 16px; padding-top: 16px; font-size: 12px; color: #6b7280;">
            {footer_html}
        </div>
    </div>
</body>
</html>"""

    @staticmethod
    def send_email(
            to_email: str,
            subject: str,
            html_content: str,
            recipient_name: str = None,
            attachments: Optional[List[dict]] = None,
    ) -> bool:
        res = BrevoEmailService.send_email_detailed(
            to_email, subject, html_content, recipient_name, attachments=attachments
        )
        return res.get("success", False)

    @staticmethod
    def send_email_detailed(
            to_email: str,
            subject: str,
            html_content: str,
            recipient_name: str = None,
            attachments: Optional[List[dict]] = None,
    ) -> dict:
        from django.conf import settings
        from apps.chat.audio_service import strip_emojis

        clean_subject = strip_emojis(subject) if subject else ""
        clean_html = strip_emojis(html_content) if html_content else ""
        plain_text = _html_to_plain_text(clean_html) or clean_subject

        raw_backend = getattr(settings, "EMAIL_BACKEND", None)
        email_backend = (
            raw_backend
            if raw_backend is not None
            else os.getenv("EMAIL_BACKEND", "django.core.mail.backends.smtp.EmailBackend")
        ).strip().strip('"').strip("'")

        raw_host = getattr(settings, "EMAIL_HOST", None)
        smtp_host = _normalize_smtp_host(
            raw_host
            if raw_host is not None
            else (os.getenv("EMAIL_HOST") or os.getenv("SMTP_HOST", ""))
        )

        raw_user = getattr(settings, "EMAIL_HOST_USER", None)
        smtp_user = (
            raw_user
            if raw_user is not None
            else (os.getenv("EMAIL_HOST_USER") or os.getenv("SMTP_USER", ""))
        ).strip().strip('"').strip("'")

        raw_pass = getattr(settings, "EMAIL_HOST_PASSWORD", None)
        smtp_pass = (
            raw_pass
            if raw_pass is not None
            else (os.getenv("EMAIL_HOST_PASSWORD") or os.getenv("SMTP_PASSWORD", ""))
        ).strip().strip('"').strip("'")

        smtp_port = int(
            getattr(settings, "EMAIL_PORT", None)
            or os.getenv("EMAIL_PORT")
            or os.getenv("SMTP_PORT")
            or 587
        )
        use_ssl = bool(getattr(settings, "EMAIL_USE_SSL", smtp_port == 465))
        use_tls = bool(getattr(settings, "EMAIL_USE_TLS", smtp_port == 587 and not use_ssl))
        if use_ssl and use_tls:
            use_tls = False
        smtp_timeout = int(getattr(settings, "EMAIL_TIMEOUT", 12))

        raw_default_from = getattr(settings, "DEFAULT_FROM_EMAIL", None)
        default_from = (
            raw_default_from
            if raw_default_from is not None
            else os.getenv("DEFAULT_FROM_EMAIL", "")
        )
        sender_name = os.getenv("SMTP_FROM_NAME", "Taty Hub")
        smtp_from_header = _resolve_smtp_from_header(default_from, smtp_user, fallback_name=sender_name)

        brevo_key = get_brevo_api_key()

        diagnostics = {
            "to_email": to_email,
            "subject": clean_subject,
            "sender_email": smtp_from_header if smtp_user else "",
            "smtp_configured": bool(smtp_host and smtp_user and smtp_pass),
            "brevo_key_configured": bool(brevo_key),
            "attempts": [],
        }

        #    1. GMAIL / DJANGO SMTP PRIMÁRIO                                  
        is_non_smtp_backend = any(
            token in email_backend.lower()
            for token in ("locmem", "console", "dummy", "filebased")
        )
        if (smtp_host and smtp_user and smtp_pass) or (is_non_smtp_backend and smtp_host):
            try:
                import base64
                import mimetypes
                from django.core.mail import EmailMultiAlternatives, get_connection

                connection = get_connection(
                    backend=email_backend,
                    host=smtp_host,
                    port=smtp_port,
                    username=smtp_user,
                    password=smtp_pass,
                    use_tls=use_tls,
                    use_ssl=use_ssl,
                    timeout=smtp_timeout,
                    fail_silently=False,
                )
                msg = EmailMultiAlternatives(
                    subject=clean_subject,
                    body=plain_text,
                    from_email=smtp_from_header,
                    to=[to_email],
                    connection=connection,
                )
                msg.attach_alternative(clean_html, "text/html")

                if attachments:
                    for att in attachments:
                        content_b64 = att.get("content", "")
                        att_name = att.get("name", "attachment.pdf")
                        try:
                            raw_bytes = base64.b64decode(content_b64)
                            mime_type, _ = mimetypes.guess_type(att_name)
                            msg.attach(att_name, raw_bytes, mime_type or "application/octet-stream")
                        except Exception as att_err:
                            logger.warning(f"[SMTP] Error attaching file {att_name}: {att_err}")

                sent_count = msg.send(fail_silently=False)
                if sent_count and sent_count > 0:
                    provider_label = "Gmail SMTP" if "gmail" in smtp_host.lower() else f"SMTP ({smtp_host})"
                    logger.info(
                        f"[{provider_label}] E-mail enviado com sucesso para {to_email} (from={smtp_from_header})"
                    )
                    diagnostics["success"] = True
                    diagnostics["provider"] = provider_label
                    diagnostics["sender_email"] = smtp_from_header
                    diagnostics["attempts"].append(
                        {
                            "provider": provider_label,
                            "host": smtp_host,
                            "port": smtp_port,
                            "status": "sent",
                        }
                    )
                    return diagnostics
                raise RuntimeError("Django mail backend returned 0 sent messages.")
            except Exception as e:
                logger.error(f"[SMTP] Falha no envio primário SMTP ({smtp_host}): {e}. Acionando fallback Brevo...")
                diagnostics["attempts"].append(
                    {
                        "provider": "Gmail SMTP" if "gmail" in smtp_host.lower() else "SMTP",
                        "host": smtp_host,
                        "error": str(e),
                    }
                )
        else:
            diagnostics["attempts"].append(
                {
                    "provider": "Gmail SMTP",
                    "skipped": "Variáveis SMTP (EMAIL_HOST/EMAIL_HOST_USER/EMAIL_HOST_PASSWORD) não configuradas.",
                }
            )

        #    2. BREVO HTTP API FALLBACK (Porta 443)                           
        if brevo_key:
            brevo_sender_email = get_verified_sender_email()
            if not diagnostics.get("sender_email"):
                diagnostics["sender_email"] = brevo_sender_email
            url = "https://api.brevo.com/v3/smtp/email"
            headers = {
                "api-key": brevo_key,
                "Content-Type": "application/json",
                "Accept": "application/json",
            }
            payload = {
                "sender": {"name": sender_name, "email": brevo_sender_email},
                "to": [{"email": to_email, "name": recipient_name or to_email}],
                "subject": clean_subject,
                "htmlContent": clean_html,
            }
            if attachments:
                payload["attachment"] = [
                    {"content": att.get("content", ""), "name": att.get("name", "attachment.pdf")}
                    for att in attachments
                ]

            try:
                with httpx.Client(timeout=12.0) as client:
                    res = client.post(url, headers=headers, json=payload)
                    diagnostics["attempts"].append(
                        {
                            "provider": "Brevo HTTP API (Fallback)",
                            "status_code": res.status_code,
                            "response": res.text,
                        }
                    )

                    if res.status_code in (200, 201, 202):
                        logger.info(
                            f"[Brevo Fallback] E-mail enviado com sucesso para {to_email}"
                        )
                        diagnostics["success"] = True
                        diagnostics["provider"] = "Brevo"
                        diagnostics["sender_email"] = brevo_sender_email
                        return diagnostics
                    else:
                        logger.error(
                            f"[Brevo Fallback] Erro status {res.status_code}: {res.text}. Tentando provedor secundário..."
                        )
            except Exception as e:
                logger.error(f"[Brevo Fallback] Falha de conexão: {e}")
                diagnostics["attempts"].append(
                    {
                        "provider": "Brevo HTTP API (Fallback)",
                        "error": str(e),
                    }
                )
        else:
            diagnostics["attempts"].append(
                {
                    "provider": "Brevo HTTP API (Fallback)",
                    "skipped": "Chave do Brevo não encontrada nas variáveis de ambiente.",
                }
            )

        #    3. RESEND HTTP API FALLBACK SECUNDÁRIO (Porta 443)               
        resend_key = os.getenv("RESEND_API_KEY")
        if resend_key and not resend_key.startswith("xkeysib-"):
            try:
                resend_sender = os.getenv(
                    "RESEND_FROM", "Teacher Tati <onboarding@resend.dev>"
                )
                resend_payload = {
                    "from": resend_sender,
                    "to": [to_email],
                    "subject": clean_subject,
                    "html": clean_html,
                }
                if attachments:
                    resend_payload["attachments"] = [
                        {"content": att.get("content", ""), "filename": att.get("name", "attachment.pdf")}
                        for att in attachments
                    ]
                resend_headers = {
                    "Authorization": f"Bearer {resend_key}",
                    "Content-Type": "application/json",
                }
                with httpx.Client(timeout=12.0) as client:
                    res = client.post(
                        "https://api.resend.com/emails",
                        headers=resend_headers,
                        json=resend_payload,
                    )
                    diagnostics["attempts"].append(
                        {
                            "provider": "Resend HTTP API",
                            "status_code": res.status_code,
                            "response": res.text,
                        }
                    )
                    if res.status_code in (200, 201, 202):
                        logger.info(
                            f"[Resend] E-mail enviado com sucesso para {to_email}"
                        )
                        diagnostics["success"] = True
                        diagnostics["provider"] = "Resend"
                        return diagnostics
            except Exception as e:
                logger.error(f"[Resend] Falha de envio: {e}")
                diagnostics["attempts"].append(
                    {
                        "provider": "Resend HTTP API",
                        "error": str(e),
                    }
                )

        # Se nenhum provedor conseguiu enviar
        diagnostics["success"] = False
        logger.warning(
            f"[EmailService] Nenhum provedor de e-mail conseguiu entregar a mensagem para {to_email}."
        )
        return diagnostics


EmailService = BrevoEmailService


class WahaWhatsAppService:
    @staticmethod
    def extract_student_phone(user: Any) -> Optional[str]:
        """
        Extrai e sanitiza o número de WhatsApp do usuário a partir do model ou do JSON de perfil.
        Garante que números brasileiros possuam o DDI 55.
        """
        if not user:
            return None
        prof = getattr(user, "profile", None)
        if not isinstance(prof, dict):
            prof = {}
        phone = (
                prof.get("whatsapp_number")
                or getattr(user, "phone", None)
                or getattr(user, "whatsapp_number", None)
                or prof.get("phone")
        )
        if not phone:
            return None
        clean = "".join(c for c in str(phone) if c.isdigit())
        if len(clean) in (10, 11) and not clean.startswith("55"):
            clean = f"55{clean}"
        return clean if clean else None

    @staticmethod
    def is_whatsapp_allowed(user: Any) -> bool:
        """
        Verifica se o aluno permite o recebimento de notificações no WhatsApp.
        """
        if not user:
            return False
        prof = getattr(user, "profile", None)
        if not isinstance(prof, dict):
            prof = {}
        return bool(prof.get("allow_whatsapp_notifications", True))

    @staticmethod
    def send_message(
            phone_number: str,
            message: str,
            sender_user: Optional[Any] = None,
            recipient_user: Optional[Any] = None,
            session: Optional[str] = None,
    ) -> bool:
        """
        Envia mensagem via WhatsApp usando o serviço WAHA no Render.
        Utiliza a sessão ativa da Teacher Tatiana ('professor') para notificações e comunicações com alunos.
        """
        from apps.notifications.waha_service import WahaService

        api_url = os.getenv("WAHA_API_URL", "").rstrip("/")
        if not api_url:
            logger.warning(
                f"[WAHA] WAHA_API_URL não configurada no ambiente. Mensagem para {phone_number}: {message}"
            )
            return False

        # Escolhe a sessão correta (padrão 'professor' - Teacher Tatiana)
        if session:
            target_session = session
        else:
            preferred = os.getenv("WAHA_SESSION", "professor")
            target_session = WahaService.get_active_session_name(preferred)

        clean_number = "".join(c for c in phone_number if c.isdigit())
        if not clean_number:
            logger.warning(f"[WAHA] Número inválido: '{phone_number}'")
            return False

        # Se número brasileiro sem código do país (DDI 55)
        if len(clean_number) in (10, 11) and not clean_number.startswith("55"):
            clean_number = f"55{clean_number}"

        chat_id = f"{clean_number}@c.us" if not clean_number.endswith("@c.us") else clean_number

        url = f"{api_url}/api/sendText"
        headers = {"Content-Type": "application/json"}
        api_key = os.getenv("WAHA_API_KEY", "").strip()
        if api_key:
            headers["X-Api-Key"] = api_key

        payload = {
            "session": target_session,
            "chatId": chat_id,
            "text": message,
        }

        try:
            with httpx.Client(timeout=15.0) as client:
                res = client.post(url, headers=headers, json=payload)
                if res.status_code in (200, 201):
                    logger.info(
                        f"[WAHA] WhatsApp enviado com sucesso para {clean_number} (Sessão: {target_session})"
                    )
                    return True
                else:
                    logger.warning(
                        f"[WAHA] Falha ao enviar para {clean_number} (Sessão: {target_session}, Status: {res.status_code}): {res.text}"
                    )
                    return False
        except Exception as e:
            logger.error(f"[WAHA] Erro de comunicação com o WhatsApp ({api_url}): {e}")
            return False


STREAK_CATEGORIES = {
    "streak",
    "streaks",
    "streak_reminder",
    "streak_broken",
    "streak_milestone",
}


def is_streak_notification(category: str, title: str = "", body: str = "") -> bool:
    """
    Identifica notificações de ofensiva/streak que NÃO devem redirecionar ao clicar.
    """
    cat = (category or "").strip().lower()
    if cat in STREAK_CATEGORIES:
        return True
    title_l = (title or "").lower()
    body_l = (body or "").lower()
    # Troféus normais (category="trophy") redirecionam para /achievements;
    # alertas e lembretes de ofensiva/streak ficam sem redirecionamento.
    if cat != "trophy":
        if "streak" in title_l or "ofensiva" in title_l:
            return True
        if cat == "achievements" and ("days in a row" in title_l or "study streak" in body_l):
            return True
    return False


def resolve_notification_target_url(
    category: str,
    title: str = "",
    body: str = "",
    is_staff: bool = False,
) -> Optional[str]:
    """
    Determina a rota de destino no frontend para cada notificação in-app.
    Retorna None para notificações de streak (regra: clique apenas marca como lida, sem redirecionar).
    """
    if is_streak_notification(category, title, body):
        return None

    cat = (category or "").strip().lower()
    text = f"{title or ''} {body or ''}".lower()

    if cat in ("student_feedback", "feedback", "bug_report"):
        return "/dashboard?tab=feedbacks" if is_staff else "/profile?tab=feedbacks"

    if cat == "feedback_reply":
        return "/profile?tab=feedbacks"

    if cat in ("exam", "exams", "trimestral_exam"):
        return "/dashboard?tab=exams" if is_staff else "/exams"

    if cat in ("trophy", "achievements"):
        return "/achievements"

    if cat in ("ranking", "competition", "monthly_competition_close"):
        return "/competitions"

    if cat in ("weekly_report", "report"):
        return "/dashboard?tab=reports" if is_staff else "/progress"

    if cat in ("learning_trail", "trail", "goals"):
        return "/dashboard?tab=learning_trails" if is_staff else "/goals"

    if cat in ("pronunciation",):
        return "/pronunciation"

    if cat in ("vocabulary", "vocab"):
        return "/vocab"

    if cat in ("payment", "purchase", "hub", "material", "premium"):
        return "/dashboard?tab=premium" if is_staff else "/activities/hub/meus-materiais"

    if cat in ("new_activity", "activity", "correction", "ai_generation"):
        if any(k in text for k in ("exam", "prova", "simulado")):
            return "/dashboard?tab=exams" if is_staff else "/exams"
        if any(k in text for k in ("pronunciation", "pronúncia", "pronuncia")):
            return "/pronunciation"
        if any(k in text for k in ("podcast", "listening")):
            return "/listenings"
        if "vocab" in text:
            return "/vocab"
        return "/activities"

    if cat in ("nudge", "retention", "inactivity_nudge", "chat", "welcome"):
        return "/chat"

    # Fallback inteligente baseado em palavras-chave para categoria 'general' ou desconhecidas
    if "feedback" in text:
        return "/dashboard?tab=feedbacks" if is_staff else "/profile?tab=feedbacks"
    if any(k in text for k in ("competition", "competi", "ranking", "leaderboard")):
        return "/competitions"
    if any(k in text for k in ("trophy", "troféu", "trofeu", "achievement", "conquista")):
        return "/achievements"
    if any(k in text for k in ("exam", "prova", "trimestral")):
        return "/dashboard?tab=exams" if is_staff else "/exams"
    if any(k in text for k in ("report", "relatório", "relatorio")):
        return "/dashboard?tab=reports" if is_staff else "/progress"
    if any(k in text for k in ("activity", "atividade", "flashcard", "grammar", "quiz", "lição", "licao")):
        return "/activities"
    if any(k in text for k in ("pronunciation", "pronúncia", "pronuncia")):
        return "/pronunciation"
    if any(k in text for k in ("material", "compra", "purchase", "hub")):
        return "/dashboard?tab=premium" if is_staff else "/activities/hub/meus-materiais"

    return "/dashboard" if is_staff else "/chat"


class NotificationService:
    @staticmethod
    def list_notifications(user: User) -> List[NotificationOut]:
        is_staff = bool(getattr(user, "is_teacher", False) or getattr(user, "is_programmer", False))
        notes = Notification.objects.filter(username=user.username)[:30]
        return [
            NotificationOut(
                id=n.id,
                category=n.category,
                title=n.title,
                body=n.body,
                is_read=n.is_read,
                created_at=n.created_at.isoformat() if n.created_at else None,
                target_url=resolve_notification_target_url(
                    n.category, n.title, n.body, is_staff=is_staff
                ),
            )
            for n in notes
        ]

    @staticmethod
    def mark_all_as_read(user: User) -> dict:
        Notification.objects.filter(username=user.username, is_read=False).update(
            is_read=True
        )
        return {
            "ok": True,
            "message": "Todas as notificações foram marcadas como lidas.",
        }

    @staticmethod
    def mark_single_as_read(user: User, notif_id: str) -> dict:
        try:
            Notification.objects.filter(id=notif_id, username=user.username).update(
                is_read=True
            )
        except Exception:
            pass
        return {"ok": True, "message": "Notificação marcada como lida."}

    @staticmethod
    def register_push_subscription(user: User, data: SubscribePushInput) -> dict:
        p256dh = data.p256dh or ""
        auth = data.auth or ""
        if data.keys and isinstance(data.keys, dict):
            p256dh = data.keys.get("p256dh", p256dh)
            auth = data.keys.get("auth", auth)

        PushSubscription.objects.update_or_create(
            username=user.username,
            endpoint=data.endpoint,
            defaults={
                "p256dh": p256dh,
                "auth": auth,
                "user_agent": data.user_agent or "",
                "is_active": True,
            },
        )
        return {
            "ok": True,
            "message": "Dispositivo cadastrado para notificações WebPush.",
        }


def _send_fcm_v1_admin_sdk(
        fcm_token: str, title: str, body: str, url: str
) -> Optional[bool]:
    """
    Tenta enviar via Firebase Admin SDK (HTTP v1) usando o arquivo de credenciais JSON.
    Retorna True se enviou com sucesso, false se o token do dispositivo expirou, ou None se o JSON não foi encontrado.
    """
    try:
        import firebase_admin
        from firebase_admin import credentials, messaging
    except Exception as e:
        logger.warning(
            f"[FCM Admin SDK] Pacote firebase_admin não pôde ser importado: {e}"
        )
        return None

    try:
        if not firebase_admin._apps:
            json_str = os.getenv("FIREBASE_CREDENTIALS_JSON")
            if json_str and json_str.strip().startswith("{"):
                try:
                    cred_dict = json.loads(json_str.strip())
                    cred = credentials.Certificate(cred_dict)
                    firebase_admin.initialize_app(cred)
                except Exception as err:
                    logger.error(
                        f"[FCM Admin SDK] Erro ao carregar FIREBASE_CREDENTIALS_JSON: {err}"
                    )

            if not firebase_admin._apps:
                root_dir = os.path.dirname(
                    os.path.dirname(os.path.dirname(os.path.dirname(__file__)))
                )
                json_candidates = [
                    os.getenv("FIREBASE_CREDENTIALS_PATH"),
                    os.getenv("GOOGLE_APPLICATION_CREDENTIALS"),
                    "device-streaming-fc45919f-firebase-adminsdk-fbsvc-1e7b2ed04e.json",
                    os.path.join(
                        root_dir,
                        "device-streaming-fc45919f-firebase-adminsdk-fbsvc-1e7b2ed04e.json",
                    ),
                ]
                cred_path = None
                for p in json_candidates:
                    if p and os.path.exists(p):
                        cred_path = p
                        break

                if cred_path:
                    cred = credentials.Certificate(cred_path)
                    firebase_admin.initialize_app(cred)

            if not firebase_admin._apps:
                return None

        message = messaging.Message(
            notification=messaging.Notification(title=title, body=body),
            data={"url": url, "title": title, "body": body},
            token=fcm_token,
            android=messaging.AndroidConfig(priority="high"),
        )
        response = messaging.send(message)
        logger.info(
            f"[FCM Admin SDK] Notificação enviada com sucesso via HTTP v1 API: {response}"
        )
        return True
    except Exception as exc:
        logger.warning(f"[FCM Admin SDK] Erro ao enviar via Admin SDK: {exc}")
        exc_str = str(exc).lower()
        if "notregistered" in exc_str or "unregistered" in exc_str:
            return False
        return True


class NotificationDispatcher:
    """
    Despachador central de notificações in-app e WebPush/FCM para o sistema operacional.
    """

    @staticmethod
    def get_vapid_keys() -> dict:
        public_key = os.getenv("VAPID_PUBLIC_KEY", "")
        private_key = os.getenv("VAPID_PRIVATE_KEY", "")
        contact = os.getenv("VAPID_CONTACT", "")
        return {
            "public_key": public_key,
            "private_key": private_key,
            "contact": contact,
        }

    @staticmethod
    def send_fcm_native_push(fcm_token: str, title: str, body: str, url: str) -> bool:
        """
        Envia notificação push para o app Android nativo (Flutter APK) via Firebase Cloud Messaging.
        Suporta Firebase Admin SDK (HTTP v1 JSON) e fallback para FCM Legacy Key.
        """
        # 1. Tenta enviar via Firebase Admin SDK (Chave JSON Service Account)
        v1_result = _send_fcm_v1_admin_sdk(fcm_token, title, body, url)
        if v1_result is not None:
            return v1_result

        # 2. Fallback via Legacy HTTP API
        fcm_server_key = os.getenv("FCM_SERVER_KEY") or os.getenv("FIREBASE_SERVER_KEY")
        if not fcm_server_key:
            logger.info(
                f"[FCM Native] Token detectado ({fcm_token[:15]}...). (Para envio em produção, configure FCM_SERVER_KEY no .env)."
            )
            return True

        if fcm_server_key.startswith("BBOj") or len(fcm_server_key) < 50:
            logger.warning(
                f"[FCM Native] FCM_SERVER_KEY no .env parece inválida (detectada chave VAPID/curta de {len(fcm_server_key)} chars). Requer FCM Legacy Server Key (AAAA...)."
            )
            # Retorna True para não desativar o dispositivo por erro de configuração de chave no servidor
            return True

        url_endpoint = "https://fcm.googleapis.com/fcm/send"
        headers = {
            "Authorization": f"key={fcm_server_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "to": fcm_token,
            "notification": {
                "title": title,
                "body": body,
                "sound": "default",
                "click_action": "FLUTTER_NOTIFICATION_CLICK",
            },
            "data": {
                "url": url,
                "title": title,
                "body": body,
            },
            "priority": "high",
        }
        try:
            with httpx.Client(timeout=8.0) as client:
                res = client.post(url_endpoint, headers=headers, json=payload)
                if res.status_code == 200:
                    logger.info(
                        f"[FCM Native] Notificação entregue com sucesso para token {fcm_token[:15]}..."
                    )
                    return True
                else:
                    logger.warning(
                        f"[FCM Native] Resposta FCM {res.status_code}: {res.text}"
                    )
                    # Apenas desativa token se o Firebase disser explicitamente que o token no aparelho expirou
                    if "NotRegistered" in res.text or "InvalidRegistration" in res.text:
                        return False
                    return True
        except Exception as exc:
            logger.error(f"[FCM Native] Erro de envio: {exc}")
            return True

    @staticmethod
    def send_push_to_user(
            username: str,
            title: str,
            body: str,
            url: str = "/dashboard",
            tag: str = "tati-notif",
    ) -> dict:
        """
        Envia push notification para todos os dispositivos ativos cadastrados do usuário (PWA, Celular, PC, APK).
        """
        try:
            from pywebpush import webpush, WebPushException
        except Exception:
            webpush = None
            WebPushException = Exception

        subs = list(PushSubscription.objects.filter(username=username, is_active=True))
        if not subs:
            return {"sent": 0, "failed": 0, "reason": "no_active_subscriptions"}

        vapid = NotificationDispatcher.get_vapid_keys()
        sent_count = 0
        failed_count = 0

        data_payload = json.dumps(
            {
                "title": title,
                "body": body,
                "url": url,
                "tag": tag,
                "icon": "/icons/icon-192x192.png",
            }
        )

        for sub in subs:
            endpoint = (sub.endpoint or "").strip()
            # 1. Dispositivo com token FCM nativo (Flutter / Android APK)
            if endpoint.startswith("fcm:") or sub.p256dh == "fcm":
                token = endpoint.replace("fcm:", "")
                success = NotificationDispatcher.send_fcm_native_push(
                    token, title, body, url
                )
                if success:
                    sent_count += 1
                else:
                    failed_count += 1
                    # Inativa token FCM inválido/obsoleto
                    PushSubscription.objects.filter(id=sub.id).update(is_active=False)
                continue

            # 2. Navegador Web / PWA (WebPush padrão via VAPID)
            if not webpush or not vapid["private_key"]:
                failed_count += 1
                continue

            subscription_info = {
                "endpoint": endpoint,
                "keys": {
                    "p256dh": sub.p256dh,
                    "auth": sub.auth,
                },
            }

            try:
                webpush(
                    subscription_info=subscription_info,
                    data=data_payload,
                    vapid_private_key=vapid["private_key"],
                    vapid_claims={"sub": vapid["contact"]},
                    ttl=60 * 60 * 24,  # 24 horas
                )
                sent_count += 1
            except WebPushException as exc:
                failed_count += 1
                status_code = getattr(
                    getattr(exc, "response", None), "status_code", None
                )
                if status_code in (404, 410):
                    # Subscription expirada ou cancelada no navegador
                    PushSubscription.objects.filter(id=sub.id).update(is_active=False)
                    logger.info(
                        f"[Push] Inscrição expirada removida para {username} (status {status_code})"
                    )
            except Exception as e:
                failed_count += 1
                logger.warning(f"[Push] Falha ao enviar WebPush para {username}: {e}")

        return {"sent": sent_count, "failed": failed_count}

    @classmethod
    def dispatch_to_user(
            cls,
            username: str,
            title: str,
            body: str,
            category: str = "general",
            url: str = "/notifications",
            send_push: bool = True,
            send_whatsapp: bool = False,
    ) -> dict:
        """
        Despacha notificação in-app (Notification), push notification (FCM / WebPush)
        e opcionalmente WhatsApp (WahaWhatsAppService) para um usuário específico.
        """
        results = {"in_app": False, "push": None, "whatsapp": None}

        # 1. In-app notification
        try:
            notif = Notification.objects.create(
                username=username,
                category=category,
                title=title,
                body=body,
            )
            results["in_app"] = True
            results["notification_id"] = str(notif.id)

            # Push real-time via WebSocket (/notifications/ws/) para evitar polling no banco
            try:
                from .websocket import notify_user
                recipient_user = User.objects.filter(username=username).only("role").first()
                recipient_is_staff = bool(
                    recipient_user and (recipient_user.is_teacher or recipient_user.is_programmer)
                )
                resolved_url = (
                    None
                    if is_streak_notification(notif.category, notif.title, notif.body)
                    else (
                        url
                        if (url and url != "/notifications")
                        else resolve_notification_target_url(
                            notif.category, notif.title, notif.body, is_staff=recipient_is_staff
                        )
                    )
                )
                notify_user(
                    username,
                    "in_app_notification",
                    {
                        "id": str(notif.id),
                        "category": notif.category,
                        "title": notif.title,
                        "body": notif.body,
                        "created_at": notif.created_at.isoformat() if notif.created_at else datetime.now(timezone.utc).isoformat(),
                        "is_read": False,
                        "target_url": resolved_url,
                    },
                )
            except Exception:
                pass
        except Exception as e:
            logger.warning(
                f"[NotificationDispatcher] Erro ao criar in-app notification para {username}: {e}"
            )

        # 2. Push notification (FCM / WebPush)
        if send_push:
            try:
                push_res = cls.send_push_to_user(
                    username=username,
                    title=title,
                    body=body,
                    url=url,
                    tag=f"tati-{category}",
                )
                results["push"] = push_res
            except Exception as e:
                logger.warning(
                    f"[NotificationDispatcher] Erro ao disparar push para {username}: {e}"
                )

        # 3. WhatsApp (opcional)
        if send_whatsapp:
            try:
                target_user = User.objects.filter(username=username).first()
                if target_user and getattr(target_user, "phone", None):
                    clean_phone = "".join(c for c in str(target_user.phone) if c.isdigit())
                    if len(clean_phone) >= 10:
                        wa_msg = f"*{title}*\n\n{body}"
                        wa_res = WahaWhatsAppService.send_message(clean_phone, wa_msg)
                        results["whatsapp"] = wa_res
            except Exception as e:
                logger.warning(
                    f"[NotificationDispatcher] Erro ao enviar WhatsApp para {username}: {e}"
                )

        return results

    @staticmethod
    def notify_students_for_activity(
            activity_type: str,
            title: str,
            levels: Any,
            is_published: bool = True,
            url: str = "/activities",
            send_whatsapp: bool = True,
    ) -> dict:
        """
        Dispara notificações para alunos estritamente pertencentes ao nível da atividade lançada.
        Regras:
        - Somente se is_published == True.
        - Se levels contiver 'ALL' ou for vazio, todos os alunos ativos serão notificados.
        - Se levels for específico (ex: ['B1']), apenas alunos com level 'B1' serão notificados.
        - Salva in-app (Notification) com o primeiro nome do aluno + envia Push Notification.
        - Envia WhatsApp quando habilitado e houver número configurado.
        """
        if not is_published:
            logger.info(
                f"[NotificationDispatcher] Atividade '{title}' está em rascunho. Notificações ignoradas."
            )
            return {"sent": 0, "reason": "draft_ignored"}

        # Normalização dos níveis alvo
        raw_levels = levels or ["ALL"]
        if isinstance(raw_levels, str):
            raw_levels = [l.strip().upper() for l in raw_levels.split(",") if l.strip()]
        elif isinstance(raw_levels, (list, tuple)):
            raw_levels = [str(l).strip().upper() for l in raw_levels if l]
        else:
            raw_levels = ["ALL"]

        is_all_levels = (
                any(lvl in ["ALL", "ALL LEVELS", "*"] for lvl in raw_levels)
                or len(raw_levels) == 0
        )

        # Filtra alunos do nível alvo estritamente
        if is_all_levels:
            students_qs = User.objects.filter(role="student")
        else:
            from django.db.models import Q
            level_q = Q()
            for lvl in raw_levels:
                level_q |= Q(level__iexact=lvl)
            students_qs = User.objects.filter(role="student").filter(level_q)

        students = list(students_qs)

        if not students:
            logger.info(
                f"[NotificationDispatcher] Nenhum aluno elegível encontrado para os níveis {raw_levels}."
            )
            return {"sent": 0, "count": 0}

        sent_total = 0
        whatsapp_sent = 0
        level_tag = "all levels" if is_all_levels else ", ".join(raw_levels)

        # 2 horas de janela para evitar duplicatas acidentais
        two_hours_ago = datetime.now(timezone.utc) - timedelta(hours=2)
        notif_title = "New Activity from Teacher Tatiana!"

        existing_usernames = set(
            Notification.objects.filter(
                title=notif_title,
                created_at__gte=two_hours_ago,
            ).values_list("username", flat=True)
        )

        notifications_to_create = []

        for s in students:
            first_name = (
                (s.name or s.username or "Student").strip().split()[0].capitalize()
            )
            target_level_str = "practice" if is_all_levels else f"your level ({level_tag})"
            notif_body = f'Hello {first_name}! A new {activity_type} activity ("{title}") is now available for {target_level_str}. Come practice!'

            try:
                if s.username not in existing_usernames:
                    notifications_to_create.append(
                        Notification(
                            username=s.username,
                            category="new_activity",
                            title=notif_title,
                            body=notif_body,
                            is_read=False,
                        )
                    )
                    existing_usernames.add(s.username)

                # Envia Push em segundo plano (tela de bloqueio / navegador)
                NotificationDispatcher.send_push_to_user(
                    username=s.username,
                    title=notif_title,
                    body=notif_body,
                    url=url,
                    tag=f"new-act-{activity_type}",
                )
                sent_total += 1
            except Exception as e:
                logger.error(f"[Notify Activity] Falha ao despachar push para {s.username}: {e}")

        if notifications_to_create:
            try:
                created_notifs = Notification.objects.bulk_create(notifications_to_create, batch_size=200)
                from .websocket import notify_user
                for cn in created_notifs:
                    try:
                        notify_user(
                            cn.username,
                            "in_app_notification",
                            {
                                "id": str(cn.id),
                                "category": cn.category,
                                "title": cn.title,
                                "body": cn.body,
                                "created_at": cn.created_at.isoformat() if cn.created_at else datetime.now(timezone.utc).isoformat(),
                                "is_read": False,
                                "target_url": url or "/activities",
                            },
                        )
                    except Exception:
                        pass
            except Exception as e:
                logger.error(f"[Notify Activity] Erro no bulk_create de notificações: {e}")

                # 3. WhatsApp desativado para novas atividades conforme diretriz
                # (WhatsApp reservado apenas para: não perder ofensivas, nudge manual e relatório semanal)

            except Exception as e:
                logger.error(
                    f"[NotificationDispatcher] Erro ao notificar {s.username}: {e}"
                )

        # 4. Envio de E-mails em segundo plano (Brevo / Resend / SMTP)
        def _send_activity_emails(recipients_list, act_type, act_title, target_lvl, act_url, is_all):
            for rec in recipients_list:
                rec_email = getattr(rec, "email", None)
                if not rec_email or "@" not in rec_email:
                    continue
                first_n = (
                    (rec.name or rec.username or "Student").strip().split()[0].capitalize()
                )
                try:
                    level_desc = "all levels" if is_all else target_lvl
                    body_paras = [
                        f'A new <strong>{act_type}</strong> activity ("{act_title}") is now available for your level (<strong>{level_desc}</strong>).'
                        if not is_all else
                        f'A new <strong>{act_type}</strong> activity ("{act_title}") is now available for you to practice.',
                        "Consistent daily practice is key to developing fluency. Tap the button below to start practicing now with Teacher Tatiana!",
                    ]
                    html = BrevoEmailService.build_standard_email_html(
                        recipient_name=first_n,
                        body_paragraphs=body_paras,
                        action_url=f"https://tati-ai.vercel.app{act_url}",
                        action_label="Practice Now",
                        title_header="Teacher Tatiana Duarte",
                        subtitle_header="New Activity Alert",
                    )
                    email_subj = f"New {act_type}: {act_title} ({level_desc})" if not is_all else f"New {act_type}: {act_title}"
                    BrevoEmailService.send_email_detailed(
                        to_email=rec_email,
                        subject=email_subj,
                        html_content=html,
                        recipient_name=first_n,
                    )
                    logger.info(
                        f"[NotificationDispatcher] E-mail de nova atividade ({act_title}) enviado para {rec_email}"
                    )
                except Exception as mail_err:
                    logger.warning(
                        f"[NotificationDispatcher] Erro ao enviar e-mail de nova atividade para {rec_email}: {mail_err}"
                    )

        import threading
        threading.Thread(
            target=_send_activity_emails,
            args=(students, activity_type, title, level_tag, url, is_all_levels),
            daemon=True,
        ).start()

        logger.info(
            f"[NotificationDispatcher] Notificações enviadas para {sent_total} alunos (Push/In-App) e {whatsapp_sent} (WhatsApp) no nível {raw_levels}."
        )
        return {
            "success": True,
            "sent": sent_total,
            "whatsapp_sent": whatsapp_sent,
            "levels": raw_levels,
        }

    @staticmethod
    def notify_streak_risk(
            user: User, streak_count: int, send_whatsapp: bool = False
    ) -> dict:
        """
        Dispara alerta de ofensiva em risco para alunos que ainda não praticaram hoje (em inglês).
        """
        first_name = (
            (user.name or user.username or "Student").strip().split()[0].capitalize()
        )
        title = f"Your streak is at risk, {first_name}!"
        body = f"You have a {streak_count}-day streak! Complete 1 quick exercise today to keep your streak alive."

        two_hours_ago = datetime.now(timezone.utc) - timedelta(hours=2)
        already_exists = Notification.objects.filter(
            username=user.username,
            title=title,
            created_at__gte=two_hours_ago,
        ).exists()

        if not already_exists:
            Notification.objects.create(
                username=user.username,
                category="nudge",
                title=title,
                body=body,
                is_read=False,
            )

        push_res = NotificationDispatcher.send_push_to_user(
            username=user.username,
            title=title,
            body=body,
            url="/activities",
            tag="streak-risk",
        )

        student_phone = WahaWhatsAppService.extract_student_phone(user)
        allow_wa = WahaWhatsAppService.is_whatsapp_allowed(user)
        if send_whatsapp and student_phone and allow_wa:
            wa_msg = f"*Teacher Tatiana — Streak Alert*\n\nHello *{first_name}*! Your *{streak_count}-day study streak* is at risk today!\n\nDo a quick 3-minute exercise now to keep your streak: https://tati-ai.vercel.app/activities"
            WahaWhatsAppService.send_message(student_phone, wa_msg, recipient_user=user)

        return {"success": True, "push": push_res}


class NotificationSchedulerService:
    """
    Agendador inteligente e individual de notificações (Streak, Relatório Semanal, Inatividade, Marcos).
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

    #    1. LEMBRETE DIÁRIO DE OFENSIVA (STREAK) — 20:00 BRT              
    @staticmethod
    def send_daily_streak_reminder_to_user(
            user: User, force: bool = False
    ) -> dict:
        """
        Dispara lembrete de streak para um aluno específico se ele NÃO tiver estudado hoje (Horário de Brasília)
        e ainda não tiver recebido notificação hoje.
        """
        from apps.users.services import StreakService

        first_name = (
            (user.name or user.username or "Student").strip().split()[0].capitalize()
        )
        email = user.email

        # 1. Verifica se o aluno já estudou hoje no Horário de Brasília
        streak_data = StreakService.get_streak_data(user, "America/Sao_Paulo")
        if streak_data.has_studied_today and not force:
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

        # 2. Verifica se já recebeu notificação de streak hoje (janela do dia em Brasília)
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

        # 3. Dispara a notificação de streak
        streak_val = user.streak_count or 1
        title = "Keep Your Study Streak Alive - Teacher Tati"
        body = f"Hello {first_name}! You are on a {streak_val}-day streak. Practice 5 minutes today with Teacher Tati to keep your progress on track."

        highlight_html = f"""
        <div style="background: #f3f4f6; border-radius: 12px; padding: 18px; text-align: center;">
            <div style="font-size: 11px; font-weight: 700; color: #6b7280; text-transform: uppercase; letter-spacing: 0.08em;">Current Streak</div>
            <div style="font-size: 32px; font-weight: 800; color: #111827; margin: 6px 0;">{streak_val} Days</div>
            <div style="font-size: 13px; color: #6b7280;">Practice 5 minutes today to keep your streak alive</div>
        </div>
        """
        html = BrevoEmailService.build_standard_email_html(
            recipient_name=first_name,
            body_paragraphs=[
                f"You have worked hard to build a study streak of <strong>{streak_val} days</strong>. Don't let your progress slip away!",
                "Just 5 minutes of practice with Teacher Tati keeps your momentum strong and your English sharp."
            ],
            action_url="https://tati-ai.vercel.app/activities",
            action_label="Practice with Tati Now",
            highlight_card_html=highlight_html,
            title_header="Keep Your Study Streak Alive",
            subtitle_header="Taty's English Class • Daily Streak",
        )

        email_diag = (
            BrevoEmailService.send_email_detailed(email, title, html, first_name)
            if email
            else {}
        )
        push_diag = NotificationDispatcher.send_push_to_user(
            user.username, title, body, url="/activities", tag="streak-reminder"
        )
        Notification.objects.create(
            username=user.username, category="streaks", title=title, body=body
        )

        # WhatsApp Dispatch
        student_phone = WahaWhatsAppService.extract_student_phone(user)
        allow_wa = WahaWhatsAppService.is_whatsapp_allowed(user)
        wa_sent = False
        if student_phone and allow_wa:
            wa_msg = (
                f"Hi, {first_name},\n\n"
                f"I noticed you haven't practiced yet today. Is everything okay?\n\n"
                f"You are currently on a *{streak_val}-day study streak* on Taty's Hub. "
                f"Practice for just 5 minutes today to keep your streak alive!\n\n"
                f"Practice now: https://tati-ai.vercel.app/"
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
        Executa às 20:00 (Horário de Brasília).
        Dispara lembrete diário de streak APENAS para os alunos ativos que ainda NÃO estudaram hoje.
        """
        User = get_user_model()
        students = list(User.objects.filter(role="student"))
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
        body = f"Hello {first_name}! Your weekly report is ready: {mins_studied} min practiced and {acts_done} activities completed."

        stats_card_html = f"""
        <div style="background: #f3f4f6; border-radius: 12px; padding: 16px;">
            <table style="width: 100%; border-collapse: collapse; text-align: center;">
                <tr>
                    <td style="padding: 8px; width: 50%;">
                        <div style="font-size: 26px; font-weight: 800; color: #6366f1;">{mins_studied} min</div>
                        <div style="font-size: 12px; color: #6b7280; margin-top: 4px;">Study Time</div>
                    </td>
                    <td style="padding: 8px; width: 50%; border-left: 1px solid #e5e7eb;">
                        <div style="font-size: 26px; font-weight: 800; color: #16a34a;">{acts_done}</div>
                        <div style="font-size: 12px; color: #6b7280; margin-top: 4px;">Activities Completed</div>
                    </td>
                </tr>
            </table>
        </div>
        """

        # Gerando e enviando o pdf no email
        attachments = None
        try:
            import base64
            from apps.users.progress_report import ProgressReportGenerator
            pdf_path = ProgressReportGenerator.generate_student_report(user.username)
            if os.path.exists(pdf_path):
                with open(pdf_path, "rb") as f:
                    b64_pdf = base64.b64encode(f.read()).decode("utf-8")
                attachments = [{
                    "name": f"TatiAI_Weekly_Report_{user.username}.pdf",
                    "content": b64_pdf
                }]
        except Exception as e:
            logger.error(f"[WeeklyReport] Failed to attach PDF to email for {user.username}: {e}")

        html = BrevoEmailService.build_standard_email_html(
            recipient_name=first_name,
            body_paragraphs=[
                "Here is your weekly summary of your English learning journey.",
                "Your personalized Learning Evolution Report (PDF) with your completed activities, category summary, and pedagogical insights is attached to this email!",
                "Consistency is the key to fluency, and every session brings you closer to your goals. Keep up the great work!"
            ],
            action_url="https://tati-ai.vercel.app/progress",
            action_label="View Your Progress on Tati AI",
            highlight_card_html=stats_card_html,
        )

        email_diag = (
            BrevoEmailService.send_email_detailed(
                email, title, html, first_name, attachments=attachments
            )
            if email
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

        # WhatsApp Desativado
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
        User = get_user_model()
        students = list(User.objects.filter(role="student"))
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
        Dispara incentivo de retorno para alunos inativos há 3+ dias.
        """
        first_name = (
            (user.name or user.username or "Student").strip().split()[0].capitalize()
        )
        email = user.email

        # Verifica se já recebeu incentivo de inatividade nos últimos 5 dias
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
        body = f"Hello {first_name}, it has been a few days since your last practice. A quick 3-minute conversation keeps your English skills sharp."

        highlight_html = f"""
        <div style="background: #f3f4f6; border-radius: 12px; padding: 16px;">
            <p style="margin: 0; font-size: 14.5px; font-style: italic; color: #111827;">&ldquo;A quick 3-minute conversation today will keep your English fluent and natural.&rdquo;</p>
        </div>
        """
        html = BrevoEmailService.build_standard_email_html(
            recipient_name=first_name,
            body_paragraphs=[
                "It has been a few days since your last practice session. Your vocabulary and confidence grow when you practice regularly.",
                "Teacher Tati is ready whenever you are. Let's do a quick session today!"
            ],
            action_url="https://tati-ai.vercel.app/chat",
            action_label="Start Quick Practice",
            highlight_card_html=highlight_html,
            title_header="Let's Practice English Today",
            subtitle_header="Taty's English Class • Study Reminder",
        )

        email_diag = (
            BrevoEmailService.send_email_detailed(email, title, html, first_name)
            if email
            else {}
        )
        push_diag = NotificationDispatcher.send_push_to_user(
            user.username, title, body, url="/chat", tag="inactivity-nudge"
        )
        Notification.objects.create(
            username=user.username, category="retention", title=title, body=body
        )

        # WhatsApp automático de inatividade desativado conforme diretriz
        # (WhatsApp reservado apenas para: não perder ofensivas, nudge manual e relatório semanal)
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
        User = get_user_model()
        students = list(User.objects.filter(role="student"))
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
            else:
                # Aluno sem registro de estudo
                is_inactive = True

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
        body = f"Hello {first_name}, your streak ended, but consistency is about bouncing right back. Today is Day 1 of your next streak!"

        highlight_html = f"""
        <div style="background: #f3f4f6; border-radius: 12px; padding: 18px; text-align: center;">
            <div style="font-size: 11px; font-weight: 700; color: #6b7280; text-transform: uppercase; letter-spacing: 0.08em;">Time for a Comeback</div>
            <div style="font-size: 20px; font-weight: 800; color: #111827; margin: 6px 0 0 0;">Today is Day 1 of Your Next Streak</div>
        </div>
        """
        html = BrevoEmailService.build_standard_email_html(
            recipient_name=first_name,
            body_paragraphs=[
                "Your previous study streak ended, but consistency isn't about never missing a day — it's about bouncing right back.",
                "Teacher Tati is ready for your next session. Start Day 1 today!"
            ],
            action_url="https://tati-ai.vercel.app/chat",
            action_label="Start Day 1 Now",
            highlight_card_html=highlight_html,
            title_header="A Fresh Start Awaits You",
            subtitle_header="Taty's English Class • Comeback",
        )

        email_diag = (
            BrevoEmailService.send_email_detailed(email, title, html, first_name)
            if email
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

        body = f"Congratulations {first_name}! You have reached a {milestone}-day study streak. You are building a powerful English habit."

        highlight_html = f"""
        <div style="background: #f3f4f6; border-radius: 12px; padding: 18px; text-align: center;">
            <div style="font-size: 11px; font-weight: 700; color: #16a34a; text-transform: uppercase; letter-spacing: 0.08em;">Milestone Achieved</div>
            <div style="font-size: 32px; font-weight: 800; color: #111827; margin: 6px 0;">{milestone} Days in a Row</div>
            <div style="font-size: 13px; color: #6b7280;">Outstanding dedication to your English learning</div>
        </div>
        """
        html = BrevoEmailService.build_standard_email_html(
            recipient_name=first_name,
            body_paragraphs=[
                f"Congratulations! You have reached an incredible milestone of <strong>{milestone} consecutive days</strong> of studying English with Teacher Tati.",
                "Consistency pays off. You are now among our most dedicated English students. Keep up the great work!"
            ],
            action_url="https://tati-ai.vercel.app/achievements",
            action_label="View Achievements",
            highlight_card_html=highlight_html,
            title_header=f"Milestone: {milestone} Days in a Row",
            subtitle_header="Taty's English Class • Achievements",
        )

        email_diag = (
            BrevoEmailService.send_email_detailed(email, title, html, first_name)
            if email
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
        elif notification_type == "weekly_report":
            return NotificationSchedulerService.send_weekly_report_to_user(
                user, force=force
            )
        elif notification_type == "inactivity_nudge":
            return NotificationSchedulerService.send_inactivity_nudge_to_user(
                user, force=force
            )
        elif notification_type == "streak_broken":
            return NotificationSchedulerService.send_streak_broken_to_user(
                user, force=force
            )
        elif notification_type == "streak_milestone":
            return NotificationSchedulerService.send_streak_milestone_to_user(
                user, milestone=7, force=force
            )
        elif notification_type == "new_activity":
            first_name = (
                (user.name or user.username or "Student")
                .strip()
                .split()[0]
                .capitalize()
            )
            title = "New Activity Available: Everyday English Practice"
            body = f"Hello {first_name}! Teacher Tatiana just published a new activity designed for your level. Check it out!"
            highlight_html = f"""
            <div style="background: #f3f4f6; border-radius: 12px; padding: 16px;">
                <div style="font-size: 11px; font-weight: 700; color: #6b7280; text-transform: uppercase; letter-spacing: 0.08em;">New Activity</div>
                <div style="font-size: 18px; font-weight: 800; color: #111827; margin: 4px 0;">Mastering Everyday English</div>
                <div style="font-size: 13px; color: #6b7280;">Interactive exercise designed for your current level</div>
            </div>
            """
            html = BrevoEmailService.build_standard_email_html(
                recipient_name=first_name,
                body_paragraphs=[
                    "Teacher Tatiana just published a brand-new interactive exercise tailored for your English level.",
                    "Practice now to expand your vocabulary, improve your listening skills, and gain more confidence speaking English!"
                ],
                action_url="https://tati-ai.vercel.app/activities",
                action_label="Start Activity Now",
                highlight_card_html=highlight_html,
                title_header="New Activity Available",
                subtitle_header="Taty's English Class • Activities",
            )
            email = user.email
            email_diag = (
                BrevoEmailService.send_email_detailed(
                    email,
                    title,
                    html,
                    first_name,
                )
                if email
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
        elif notification_type == "all":
            # Dispara os 6 modelos apenas quando explicitamente requisitado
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
        else:
            return {
                "success": False,
                "error": f"Tipo de notificação desconhecido: '{notification_type}'. Tipos válidos: streak_reminder, weekly_report, inactivity_nudge, streak_broken, streak_milestone, new_activity, all.",
            }

    @staticmethod
    def send_all_test_notifications_to_user(user: User) -> dict:
        """
        Compatibilidade retroativa: dispara todos os testes explicitamente requisitados.
        """
        return NotificationSchedulerService.send_test_notification_to_user(
            user, notification_type="all", force=True
        )
