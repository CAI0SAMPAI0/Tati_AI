import base64
import logging
import mimetypes
import os
import re
import sys
from html import unescape
from typing import List, Optional

import httpx

from .email_templates import build_standard_email_html

logger = logging.getLogger(__name__)

_CACHED_BREVO_VERIFIED_SENDER: Optional[str] = None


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


def get_verified_sender_email() -> str | None:
    # Brevo exige que o remetente seja um e-mail verificado e ativo na conta Brevo
    global _CACHED_BREVO_VERIFIED_SENDER
    if _CACHED_BREVO_VERIFIED_SENDER:
        return _CACHED_BREVO_VERIFIED_SENDER

    brevo_key = _resolve_pkg_hook(
        "get_brevo_api_key", _ORIG_GET_BREVO_API_KEY, get_brevo_api_key
    )()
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

    candidates = [
        os.getenv("SMTP_FROM"),
        os.getenv("SMTP_USER"),
        os.getenv("BREVO_SENDER_EMAIL"),
        os.getenv("RESEND_FROM"),
        os.getenv("login_smtp"),
        getattr(settings, "DEFAULT_FROM_EMAIL", None),
    ]
    unverified_domains = ("@smtp-brevo.com", "@example.com")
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
    return (getattr(settings, "DEFAULT_FROM_EMAIL", "") or "").strip()


_ORIG_GET_BREVO_API_KEY = get_brevo_api_key
_ORIG_GET_VERIFIED_SENDER_EMAIL = get_verified_sender_email


def _resolve_pkg_hook(attr_name: str, orig_fn, current_fn):
    """
    Preserva compatibilidade tanto para mocks em `apps.notifications.services.<fn>`
    quanto em `apps.notifications.services.email_service.<fn>`.
    """
    pkg = sys.modules.get("apps.notifications.services")
    if pkg is not None:
        pkg_fn = getattr(pkg, attr_name, None)
        if pkg_fn is not None and pkg_fn is not orig_fn:
            return pkg_fn
    return current_fn


def _normalize_smtp_host(raw: str) -> str:
    host = (raw or "").strip().strip('"').strip("'")
    if not host:
        return ""
    if host.startswith("://"):
        host = host[3:]
    for prefix in ("smtp://", "smtps://", "http://", "https://"):
        if host.lower().startswith(prefix):
            host = host[len(prefix) :]
    host = host.strip().strip("/")
    if host.lower() == "gmail.com":
        return "smtp.gmail.com"
    return host


def _resolve_smtp_from_header(
    default_from: str, smtp_user: str, fallback_name: str = "Taty Hub"
) -> str:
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
        return build_standard_email_html(
            recipient_name=recipient_name,
            body_paragraphs=body_paragraphs,
            action_url=action_url,
            action_label=action_label,
            highlight_card_html=highlight_card_html,
            title_header=title_header,
            subtitle_header=subtitle_header,
            greeting=greeting,
            alert_html=alert_html,
            metadata_lines=metadata_lines,
            footer_note=footer_note,
            max_width=max_width,
            accent_color=accent_color,
        )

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
        from apps.chat.services.audio import strip_emojis

        clean_subject = strip_emojis(subject) if subject else ""
        clean_html = strip_emojis(html_content) if html_content else ""
        plain_text = _html_to_plain_text(clean_html) or clean_subject

        raw_backend = getattr(settings, "EMAIL_BACKEND", None)
        email_backend = (
            (
                raw_backend
                if raw_backend is not None
                else os.getenv(
                    "EMAIL_BACKEND", "django.core.mail.backends.smtp.EmailBackend"
                )
            )
            .strip()
            .strip('"')
            .strip("'")
        )

        raw_host = getattr(settings, "EMAIL_HOST", None)
        smtp_host = _normalize_smtp_host(
            raw_host
            if raw_host is not None
            else (os.getenv("EMAIL_HOST") or os.getenv("SMTP_HOST", ""))
        )

        raw_user = getattr(settings, "EMAIL_HOST_USER", None)
        smtp_user = (
            (
                raw_user
                if raw_user is not None
                else (os.getenv("EMAIL_HOST_USER") or os.getenv("SMTP_USER", ""))
            )
            .strip()
            .strip('"')
            .strip("'")
        )

        raw_pass = getattr(settings, "EMAIL_HOST_PASSWORD", None)
        smtp_pass = (
            (
                raw_pass
                if raw_pass is not None
                else (
                    os.getenv("EMAIL_HOST_PASSWORD") or os.getenv("SMTP_PASSWORD", "")
                )
            )
            .strip()
            .strip('"')
            .strip("'")
        )

        smtp_port = int(
            getattr(settings, "EMAIL_PORT", None)
            or os.getenv("EMAIL_PORT")
            or os.getenv("SMTP_PORT")
            or 587
        )
        use_ssl = bool(getattr(settings, "EMAIL_USE_SSL", smtp_port == 465))
        use_tls = bool(
            getattr(settings, "EMAIL_USE_TLS", smtp_port == 587 and not use_ssl)
        )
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
        smtp_from_header = _resolve_smtp_from_header(
            default_from, smtp_user, fallback_name=sender_name
        )

        brevo_key = _resolve_pkg_hook(
            "get_brevo_api_key", _ORIG_GET_BREVO_API_KEY, get_brevo_api_key
        )()

        diagnostics = {
            "to_email": to_email,
            "subject": clean_subject,
            "sender_email": smtp_from_header if smtp_user else "",
            "smtp_configured": bool(smtp_host and smtp_user and smtp_pass),
            "brevo_key_configured": bool(brevo_key),
            "attempts": [],
        }

        # 1. GMAIL / DJANGO SMTP PRIMÁRIO
        is_non_smtp_backend = any(
            token in email_backend.lower()
            for token in ("locmem", "console", "dummy", "filebased")
        )
        if (smtp_host and smtp_user and smtp_pass) or (
            is_non_smtp_backend and smtp_host
        ):
            try:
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
                            msg.attach(
                                att_name,
                                raw_bytes,
                                mime_type or "application/octet-stream",
                            )
                        except Exception as att_err:
                            logger.warning(
                                f"[SMTP] Error attaching file {att_name}: {att_err}"
                            )

                sent_count = msg.send(fail_silently=False)
                if sent_count and sent_count > 0:
                    provider_label = (
                        "Gmail SMTP"
                        if "gmail" in smtp_host.lower()
                        else f"SMTP ({smtp_host})"
                    )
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
                logger.error(
                    f"[SMTP] Falha no envio primário SMTP ({smtp_host}): {e}. Acionando fallback Brevo..."
                )
                diagnostics["attempts"].append(
                    {
                        "provider": (
                            "Gmail SMTP" if "gmail" in smtp_host.lower() else "SMTP"
                        ),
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

        # 2. BREVO HTTP API FALLBACK (Porta 443)
        if brevo_key:
            brevo_sender_email = _resolve_pkg_hook(
                "get_verified_sender_email",
                _ORIG_GET_VERIFIED_SENDER_EMAIL,
                get_verified_sender_email,
            )()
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
                    {
                        "content": att.get("content", ""),
                        "name": att.get("name", "attachment.pdf"),
                    }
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

        # 3. RESEND HTTP API FALLBACK SECUNDÁRIO (Porta 443)
        resend_key = os.getenv("RESEND_API_KEY")
        if resend_key and not resend_key.startswith("xkeysib-"):
            try:
                resend_sender = (
                    os.getenv("RESEND_FROM")
                    or os.getenv("SMTP_FROM")
                    or os.getenv("DEFAULT_FROM_EMAIL")
                    or ""
                ).strip()
                if not resend_sender:
                    raise ValueError(
                        "RESEND_FROM não configurado nas variáveis de ambiente."
                    )
                resend_payload = {
                    "from": resend_sender,
                    "to": [to_email],
                    "subject": clean_subject,
                    "html": clean_html,
                }
                if attachments:
                    resend_payload["attachments"] = [
                        {
                            "content": att.get("content", ""),
                            "filename": att.get("name", "attachment.pdf"),
                        }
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

        diagnostics["success"] = False
        logger.warning(
            f"[EmailService] Nenhum provedor de e-mail conseguiu entregar a mensagem para {to_email}."
        )
        return diagnostics


EmailService = BrevoEmailService
