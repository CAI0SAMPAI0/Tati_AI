import html
import logging
from typing import Iterable

from shared.app_config import get_frontend_url

logger = logging.getLogger(__name__)


def _safe_http_url(raw_url: str) -> str:
    url = (raw_url or "").strip()
    if url.lower().startswith(("https://", "http://")):
        return html.escape(url, quote=True)
    if url.startswith("/") and not url.startswith("//"):
        resolved = get_frontend_url(url)
        return html.escape(resolved, quote=True) if resolved else ""
    return ""


def _format_podium_card(
    item: dict | None,
    title: str,
    border_color: str,
    bg_color: str,
) -> str:
    safe_title = html.escape(str(title or ""))
    if not item:
        return f"""
        <div style="background-color: #f8fafc; border: 1px dashed #cbd5e1; border-radius: 12px; padding: 16px; text-align: center; margin-bottom: 12px;">
            <div style="font-weight: bold; color: #94a3b8; font-size: 13px;">{safe_title}</div>
            <div style="color: #64748b; font-size: 13px; margin-top: 4px;">No student registered</div>
        </div>
        """
    safe_name = html.escape(str(item.get("name") or ""))
    safe_user = html.escape(str(item.get("username") or ""))
    safe_level = html.escape(str(item.get("level") or ""))
    safe_score = html.escape(str(item.get("score") or 0))
    return f"""
    <div style="background-color: {bg_color}; border: 1px solid {border_color}; border-radius: 12px; padding: 16px; text-align: center; margin-bottom: 12px;">
        <div style="font-size: 11px; font-weight: 800; text-transform: uppercase; color: {border_color}; letter-spacing: 1px;">{safe_title}</div>
        <div style="font-size: 17px; font-weight: 800; color: #0f172a; margin-top: 4px;">{safe_name}</div>
        <div style="font-size: 13px; color: #64748b; margin-top: 2px;">@{safe_user} • Level <strong>{safe_level}</strong></div>
        <div style="display: inline-block; background-color: #ffffff; border: 1px solid {border_color}; border-radius: 16px; padding: 4px 14px; font-size: 13px; font-weight: 800; color: #0f172a; margin-top: 8px;">
            {safe_score} XP Earned
        </div>
    </div>
    """


def send_monthly_competition_admin_email(
    month_label: str,
    top3: list[dict],
    total_participants: int,
    recipients: Iterable[str],
) -> dict:
    from apps.notifications.services import BrevoEmailService

    recipient_list = list(recipients)
    top1 = top3[0] if len(top3) > 0 else None
    top2 = top3[1] if len(top3) > 1 else None
    top3_item = top3[2] if len(top3) > 2 else None

    safe_month = html.escape(str(month_label or ""))
    highlight_content = f"""
    <div style="margin: 0 0 14px 0;">
        {_format_podium_card(top1, "1st Place — Champion", "#eab308", "#fefce8")}
        {_format_podium_card(top2, "2nd Place — Runner-Up", "#94a3b8", "#f3f4f6")}
        {_format_podium_card(top3_item, "3rd Place — 3rd Position", "#f97316", "#fff7ed")}
    </div>
    <div style="background-color: #f3f4f6; border-radius: 14px; padding: 16px; margin-top: 14px;">
        <div style="font-size: 11px; font-weight: 700; text-transform: uppercase; color: #6b7280; letter-spacing: 0.06em; margin-bottom: 8px;">Cycle Statistics</div>
        <p style="margin: 4px 0; font-size: 14px; color: #374151;"><strong>Total active participants:</strong> {int(total_participants)} students</p>
        <p style="margin: 4px 0; font-size: 14px; color: #374151;"><strong>New Cycle:</strong> Leaderboard has been reset for the current month.</p>
    </div>
    """

    html_content = BrevoEmailService.build_standard_email_html(
        recipient_name="Teacher Tatiana & Team",
        title_header=f"Monthly Competition — {month_label}",
        subtitle_header="Monthly Competition • Final Results",
        body_paragraphs=[
            f"The monthly English learning competition for <strong>{safe_month}</strong> has officially concluded. Here are the 3 highest scoring students for the cycle:"
        ],
        action_url=get_frontend_url("/competitions?cycle=previous"),
        action_label="View Full Leaderboard in App",
        highlight_card_html=highlight_content,
        max_width=560,
    )

    results = {}
    subject = f"Monthly Competition Top 3 - Teacher Tati ({month_label})"
    for email in recipient_list:
        try:
            res = BrevoEmailService.send_email(
                to_email=email,
                subject=subject,
                html_content=html_content,
                recipient_name="Teacher Tatiana & Team",
            )
            results[email] = bool(res)
            logger.info(
                f"[MonthlyCompetition] E-mail de Top 3 enviado para {email}: {res}"
            )
        except Exception as e:
            results[email] = False
            logger.error(
                f"[MonthlyCompetition] Erro ao enviar e-mail para {email}: {e}"
            )

    return {"sent_to": recipient_list, "results": results}


def send_feedback_reply_email(
    to_email: str,
    student_first_name: str,
    activity_name: str,
    comment: str,
    teacher_reply: str,
    subject: str,
) -> None:
    from apps.notifications.services import BrevoEmailService

    safe_first_name = html.escape(str(student_first_name or ""))
    safe_activity = html.escape(str(activity_name or ""))
    safe_comment = html.escape(str(comment or ""))
    safe_reply = html.escape(str(teacher_reply or ""))

    highlight_html = f"""
    <div style="background: #f3f4f6; border-radius: 12px; padding: 16px; color: #111827;">
        <div style="font-size: 11px; font-weight: 700; color: #6b7280; text-transform: uppercase; letter-spacing: 0.06em;">Sua Mensagem</div>
        <div style="font-size: 14px; color: #4b5563; margin: 4px 0 14px 0; font-style: italic;">&ldquo;{safe_comment}&rdquo;</div>
        <div style="font-size: 11px; font-weight: 700; color: #16a34a; text-transform: uppercase; letter-spacing: 0.06em;">Resposta da Teacher Tatiana</div>
        <div style="font-size: 15px; color: #111827; margin-top: 4px; font-weight: 600;">{safe_reply}</div>
    </div>
    """
    email_html = BrevoEmailService.build_standard_email_html(
        recipient_name=student_first_name,
        greeting=f"Olá, <strong>{safe_first_name}</strong>!",
        body_paragraphs=[
            f"A Teacher Tatiana acabou de responder à mensagem que você enviou sobre <strong>{safe_activity}</strong>.",
            "Confira abaixo o resumo e acesse seu perfil no aplicativo para ver o histórico de feedbacks.",
        ],
        action_url=get_frontend_url("/profile?tab=feedbacks"),
        action_label="Ver no App",
        highlight_card_html=highlight_html,
        title_header="Resposta da Teacher Tatiana",
        subtitle_header="Taty's English Class • Feedback",
    )
    BrevoEmailService.send_email_detailed(
        to_email=to_email,
        subject=subject,
        html_content=email_html,
        recipient_name=student_first_name,
    )


def send_developer_bug_report_email(
    to_email: str,
    report_id: str,
    username: str,
    name: str,
    student_email: str,
    title: str,
    description: str,
    image_urls: list[str],
    page_url: str,
    user_agent: str,
) -> None:
    from apps.notifications.services import BrevoEmailService

    safe_name = html.escape(str(name or ""))
    safe_username = html.escape(str(username or ""))
    safe_email = html.escape(str(student_email or "")) or "Não informado"
    safe_title = html.escape(str(title or ""))
    safe_description = html.escape(str(description or ""))
    safe_ua = html.escape(str(user_agent or "")) or "Não informado"
    safe_report_id = html.escape(str(report_id or ""))
    safe_page_href = _safe_http_url(page_url)
    safe_page_label = html.escape(str(page_url or "")) or "Não informada"

    images_html = ""
    safe_imgs = [_safe_http_url(img) for img in (image_urls or [])]
    safe_imgs = [img for img in safe_imgs if img]
    if safe_imgs:
        images_html = (
            '<div style="margin-top: 16px;">'
            '<div style="font-size: 11px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.05em; color: #6b7280; margin-bottom: 8px;">Screenshots / Anexos</div>'
        )
        for img in safe_imgs:
            images_html += (
                f'<div style="margin-bottom: 10px;">'
                f'<a href="{img}" target="_blank" rel="noopener noreferrer"><img src="{img}" style="max-width: 100%; border-radius: 10px; border: 1px solid #e5e7eb;" alt="Bug Screenshot" /></a>'
                f"</div>"
            )
        images_html += "</div>"

    bug_card_html = (
        f'<div style="background: #f3f4f6; border-radius: 12px; padding: 16px; color: #111827;">'
        f'<div style="font-size: 11px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.05em; color: #6b7280; margin-bottom: 6px;">Descrição do Problema</div>'
        f'<p style="white-space: pre-wrap; margin: 0; font-size: 14px; line-height: 1.6; color: #111827;">{safe_description}</p>'
        f"</div>"
        f"{images_html}"
    )

    page_line = (
        f'<strong>Página / URL:</strong> <a href="{safe_page_href}" style="color: #6366f1;">{safe_page_label}</a>'
        if safe_page_href
        else f"<strong>Página / URL:</strong> {safe_page_label}"
    )

    html_body = BrevoEmailService.build_standard_email_html(
        recipient_name="Desenvolvedor",
        greeting="Olá, <strong>Desenvolvedor</strong>!",
        body_paragraphs=[
            f"Um novo reporte de problema foi enviado por <strong>{safe_name}</strong> (<code>@{safe_username}</code>).",
            f"<strong>Título:</strong> {safe_title}",
        ],
        highlight_card_html=bug_card_html,
        title_header="Novo Bug Report",
        subtitle_header="Taty's English Class • Suporte Técnico",
        metadata_lines=[
            f"<strong>Aluno:</strong> {safe_name} (@{safe_username})",
            f"<strong>Email:</strong> {safe_email}",
            page_line,
            f"<strong>User Agent:</strong> {safe_ua}",
            f"<strong>ID do Registro:</strong> {safe_report_id}",
        ],
        footer_note="Reporte enviado automaticamente pelo formulário de suporte da plataforma.",
        max_width=560,
        accent_color="#dc2626",
    )

    BrevoEmailService.send_email_detailed(
        to_email=to_email,
        subject=f"[Tati AI Bug] {title} (@{username})",
        html_content=html_body,
        recipient_name="Desenvolvedor",
    )
