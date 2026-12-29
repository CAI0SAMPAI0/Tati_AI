import html
from typing import Optional

from shared.app_config import get_frontend_url


def _sanitize_email_action_url(raw_url: str) -> str:
    url = (raw_url or "").strip()
    if not url:
        return ""
    if url.startswith("/") and not url.startswith("//"):
        return get_frontend_url(url)
    lowered = url.lower()
    if lowered.startswith(("https://", "http://")):
        return url
    return ""


def build_standard_email_html(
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
    safe_recipient = html.escape(str(recipient_name or ""))
    safe_title = html.escape(str(title_header or ""))
    safe_subtitle = html.escape(str(subtitle_header or ""))
    safe_action_label = html.escape(str(action_label or ""))
    safe_action_url = html.escape(_sanitize_email_action_url(action_url), quote=True)

    greeting_html = ""
    if greeting is not None:
        if greeting.strip():
            greeting_html = f'<p style="margin: 0 0 12px 0; font-size: 15px; color: #111827;">{greeting}</p>'
    elif safe_recipient:
        greeting_html = (
            f'<p style="margin: 0 0 12px 0; font-size: 15px; color: #111827;">'
            f"Hello, <strong>{safe_recipient}</strong>!</p>"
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
    if safe_action_url and safe_action_label:
        action_section = (
            f'<div style="margin: 22px 0 6px 0; text-align: center;">'
            f'<a href="{safe_action_url}" style="background-color: {accent_color}; color: #ffffff; '
            f"padding: 13px 24px; text-decoration: none; border-radius: 12px; font-weight: 700; "
            f'font-size: 14.5px; display: inline-block;">{safe_action_label}</a>'
            f"</div>"
        )

    alert_section = ""
    if (alert_html or "").strip():
        alert_section = (
            f'<div style="background: #fef2f2; border: 1px solid #fecaca; border-radius: 14px; '
            f'padding: 16px; margin-top: 22px;">'
            f'<p style="margin: 0; font-size: 13px; line-height: 1.5; color: #991b1b;">{alert_html}</p>'
            f"</div>"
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
        f'text-transform: uppercase; color: #6b7280;">{safe_subtitle}</p>'
        if safe_subtitle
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
        <h2 style="color: {accent_color}; margin: 0 0 16px 0; font-size: 21px; font-weight: 700; line-height: 1.25;">{safe_title}</h2>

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


def build_new_activity_email_html(
    first_name: str,
    activity_type: str,
    activity_title: str,
    level_desc: str,
    act_url: str,
    is_all: bool = False,
) -> str:
    """Template 1: Alerta de nova atividade publicada para alunos."""
    safe_type = html.escape(str(activity_type or ""))
    safe_title = html.escape(str(activity_title or ""))
    safe_level = html.escape(str(level_desc or ""))
    clean_path = (
        act_url
        if (
            isinstance(act_url, str)
            and act_url.startswith("/")
            and not act_url.startswith("//")
        )
        else "/activities"
    )
    body_paras = [
        (
            f'A new <strong>{safe_type}</strong> activity ("{safe_title}") is now available for your level (<strong>{safe_level}</strong>).'
            if not is_all
            else f'A new <strong>{safe_type}</strong> activity ("{safe_title}") is now available for you to practice.'
        ),
        "Consistent daily practice is key to developing fluency. Tap the button below to start practicing now with Teacher Tatiana!",
    ]
    return build_standard_email_html(
        recipient_name=first_name,
        body_paragraphs=body_paras,
        action_url=get_frontend_url(clean_path),
        action_label="Practice Now",
        title_header="Teacher Tatiana Duarte",
        subtitle_header="New Activity Alert",
    )


def build_daily_streak_reminder_email_html(first_name: str, streak_val: int) -> str:
    """Template 2: Lembrete diário de ofensiva (Streak)."""
    highlight_html = f"""
        <div style="background: #f3f4f6; border-radius: 12px; padding: 18px; text-align: center;">
            <div style="font-size: 11px; font-weight: 700; color: #6b7280; text-transform: uppercase; letter-spacing: 0.08em;">Current Streak</div>
            <div style="font-size: 32px; font-weight: 800; color: #111827; margin: 6px 0;">{streak_val} Days</div>
            <div style="font-size: 13px; color: #6b7280;">Practice 5 minutes today to keep your streak alive</div>
        </div>
        """
    return build_standard_email_html(
        recipient_name=first_name,
        body_paragraphs=[
            f"You have worked hard to build a study streak of <strong>{streak_val} days</strong>. Don't let your progress slip away!",
            "Just 5 minutes of practice with Teacher Tati keeps your momentum strong and your English sharp.",
        ],
        action_url=get_frontend_url("/activities"),
        action_label="Practice with Tati Now",
        highlight_card_html=highlight_html,
        title_header="Keep Your Study Streak Alive",
        subtitle_header="Taty's English Class • Daily Streak",
    )


def build_weekly_report_email_html(
    first_name: str, mins_studied: int, acts_done: int
) -> str:
    """Template 3: Relatório semanal de evolução."""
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
    return build_standard_email_html(
        recipient_name=first_name,
        body_paragraphs=[
            "Here is your weekly summary of your English learning journey.",
            "Your personalized Learning Evolution Report (PDF) with your completed activities, category summary, and pedagogical insights is attached to this email!",
            "Consistency is the key to fluency, and every session brings you closer to your goals. Keep up the great work!",
        ],
        action_url=get_frontend_url("/progress"),
        action_label="View Your Progress on Tati AI",
        highlight_card_html=stats_card_html,
    )


def build_inactivity_nudge_email_html(first_name: str) -> str:
    """Template 4: Incentivo de retorno para alunos inativos."""
    highlight_html = """
        <div style="background: #f3f4f6; border-radius: 12px; padding: 16px;">
            <p style="margin: 0; font-size: 14.5px; font-style: italic; color: #111827;">&ldquo;A quick 3-minute conversation today will keep your English fluent and natural.&rdquo;</p>
        </div>
        """
    return build_standard_email_html(
        recipient_name=first_name,
        body_paragraphs=[
            "It has been a few days since your last practice session. Your vocabulary and confidence grow when you practice regularly.",
            "Teacher Tati is ready whenever you are. Let's do a quick session today!",
        ],
        action_url=get_frontend_url("/chat"),
        action_label="Start Quick Practice",
        highlight_card_html=highlight_html,
        title_header="Let's Practice English Today",
        subtitle_header="Taty's English Class • Study Reminder",
    )


def build_streak_broken_email_html(first_name: str) -> str:
    """Template 5: Comeback após quebra de ofensiva."""
    highlight_html = """
        <div style="background: #f3f4f6; border-radius: 12px; padding: 18px; text-align: center;">
            <div style="font-size: 11px; font-weight: 700; color: #6b7280; text-transform: uppercase; letter-spacing: 0.08em;">Time for a Comeback</div>
            <div style="font-size: 20px; font-weight: 800; color: #111827; margin: 6px 0 0 0;">Today is Day 1 of Your Next Streak</div>
        </div>
        """
    return build_standard_email_html(
        recipient_name=first_name,
        body_paragraphs=[
            "Your previous study streak ended, but consistency isn't about never missing a day — it's about bouncing right back.",
            "Teacher Tati is ready for your next session. Start Day 1 today!",
        ],
        action_url=get_frontend_url("/chat"),
        action_label="Start Day 1 Now",
        highlight_card_html=highlight_html,
        title_header="A Fresh Start Awaits You",
        subtitle_header="Taty's English Class • Comeback",
    )


def build_streak_milestone_email_html(first_name: str, milestone: int) -> str:
    """Template 6: Marco de ofensiva atingido (7, 14, 30 dias)."""
    highlight_html = f"""
        <div style="background: #f3f4f6; border-radius: 12px; padding: 18px; text-align: center;">
            <div style="font-size: 11px; font-weight: 700; color: #16a34a; text-transform: uppercase; letter-spacing: 0.08em;">Milestone Achieved</div>
            <div style="font-size: 32px; font-weight: 800; color: #111827; margin: 6px 0;">{milestone} Days in a Row</div>
            <div style="font-size: 13px; color: #6b7280;">Outstanding dedication to your English learning</div>
        </div>
        """
    return build_standard_email_html(
        recipient_name=first_name,
        body_paragraphs=[
            f"Congratulations! You have reached an incredible milestone of <strong>{milestone} consecutive days</strong> of studying English with Teacher Tati.",
            "Consistency pays off. You are now among our most dedicated English students. Keep up the great work!",
        ],
        action_url=get_frontend_url("/achievements"),
        action_label="View Achievements",
        highlight_card_html=highlight_html,
        title_header=f"Milestone: {milestone} Days in a Row",
        subtitle_header="Taty's English Class • Achievements",
    )


def build_test_new_activity_email_html(first_name: str) -> str:
    """Template 7: E-mail de teste controlado para nova atividade."""
    highlight_html = """
            <div style="background: #f3f4f6; border-radius: 12px; padding: 16px;">
                <div style="font-size: 11px; font-weight: 700; color: #6b7280; text-transform: uppercase; letter-spacing: 0.08em;">New Activity</div>
                <div style="font-size: 18px; font-weight: 800; color: #111827; margin: 4px 0;">Mastering Everyday English</div>
                <div style="font-size: 13px; color: #6b7280;">Interactive exercise designed for your current level</div>
            </div>
            """
    return build_standard_email_html(
        recipient_name=first_name,
        body_paragraphs=[
            "Teacher Tatiana just published a brand-new interactive exercise tailored for your English level.",
            "Practice now to expand your vocabulary, improve your listening skills, and gain more confidence speaking English!",
        ],
        action_url=get_frontend_url("/activities"),
        action_label="Start Activity Now",
        highlight_card_html=highlight_html,
        title_header="New Activity Available",
        subtitle_header="Taty's English Class • Activities",
    )
