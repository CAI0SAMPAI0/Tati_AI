import base64
import html
import logging
from typing import Callable, Optional

from apps.notifications.services import BrevoEmailService
from shared.app_config import get_frontend_url

logger = logging.getLogger(__name__)


def build_email_html(
    student_name: str,
    new_level: str,
    old_level: str,
    scores: dict,
    qa_list: list,
) -> str:
    """
    Gera o corpo HTML do e-mail de nivelamento totalmente em inglês (com escape HTML seguro).
    """
    safe_new_level = html.escape(str(new_level or ""))
    safe_old_level = html.escape(str(old_level or ""))
    rows_html = ""
    for lvl in ["A1", "A2", "B1", "B2"]:
        s = scores.get(lvl, {"correct": 0, "total": 0})
        corr = s.get("correct", 0)
        tot = s.get("total", 0)
        pct = (corr / tot * 100) if tot > 0 else 0
        rows_html += f"""
            <tr style="border-bottom: 1px solid #e2e8f0;">
                <td style="padding: 10px 14px; font-weight: bold; color: #1e293b;">Level {lvl}</td>
                <td style="padding: 10px 14px; text-align: center; color: #475569;">{corr} / {tot}</td>
                <td style="padding: 10px 14px; text-align: center; font-weight: bold; color: {'#16a34a' if pct>=70 else '#7c3aed'};">{pct:.0f}%</td>
            </tr>
            """

    qa_html = ""
    for i, qa in enumerate(qa_list, 1):
        is_corr = qa.get("is_correct", False)
        badge = (
            "<span style='color: #16a34a; font-weight: bold;'>[CORRECT]</span>"
            if is_corr
            else "<span style='color: #dc2626; font-weight: bold;'>[NEEDS IMPROVEMENT]</span>"
        )
        mistake_html = ""
        if qa.get("mistakes"):
            m_str = (
                "; ".join(str(x) for x in qa["mistakes"])
                if isinstance(qa["mistakes"], list)
                else str(qa["mistakes"])
            )
            mistake_html = f"<p style='margin: 4px 0; color: #dc2626; font-size: 13px;'><b>Mistake:</b> {html.escape(m_str)}</p>"

        corr_html = ""
        if qa.get("corrections"):
            c_str = (
                "; ".join(str(x) for x in qa["corrections"])
                if isinstance(qa["corrections"], list)
                else str(qa["corrections"])
            )
            corr_html = f"<p style='margin: 4px 0; color: #16a34a; font-size: 13px;'><b>Correction:</b> {html.escape(c_str)}</p>"

        safe_lvl = html.escape(str(qa.get("level") or ""))
        safe_q = html.escape(str(qa.get("question") or ""))
        safe_ans = html.escape(str(qa.get("user_answer") or ""))
        safe_fb = html.escape(str(qa.get("feedback") or ""))

        qa_html += f"""
            <div style="margin-bottom: 16px; padding: 12px; background: #f8fafc; border-radius: 8px; border-left: 4px solid {'#16a34a' if is_corr else '#dc2626'};">
                <div style="font-size: 13px; font-weight: bold; color: #334155; margin-bottom: 4px;">
                    Question {i} ({safe_lvl}): {safe_q} {badge}
                </div>
                <div style="font-size: 13px; color: #475569; margin-bottom: 6px;">
                    <b>Your answer:</b> <i>"{safe_ans}"</i>
                </div>
                {mistake_html}
                {corr_html}
                <div style="font-size: 12.5px; color: #64748b; margin-top: 4px;">
                    <b>Feedback:</b> {safe_fb}
                </div>
            </div>
            """

    report_card_html = f"""
        <div style="background: #f3f4f6; border-radius: 12px; padding: 20px; text-align: center; margin-bottom: 20px;">
            <div style="font-size: 11px; font-weight: 700; color: #6b7280; text-transform: uppercase; letter-spacing: 0.08em;">Your Placed CEFR Level</div>
            <div style="font-size: 40px; font-weight: 800; color: #111827; letter-spacing: 2px; margin: 6px 0;">{safe_new_level}</div>
            <div style="font-size: 13px; color: #6b7280;">Previous level: <strong>{safe_old_level}</strong></div>
        </div>

        <h3 style="color: #111827; font-size: 15px; margin: 20px 0 10px 0;">Score Breakdown by Level</h3>
        <table style="width: 100%; border-collapse: collapse; margin-bottom: 20px; font-size: 13.5px; border: 1px solid #e5e7eb; border-radius: 10px; overflow: hidden;">
            <thead>
                <tr style="background: #f3f4f6; border-bottom: 1px solid #e5e7eb; text-align: left;">
                    <th style="padding: 10px 12px; color: #4b5563;">Level</th>
                    <th style="padding: 10px 12px; text-align: center; color: #4b5563;">Correct</th>
                    <th style="padding: 10px 12px; text-align: center; color: #4b5563;">Accuracy</th>
                </tr>
            </thead>
            <tbody>
                {rows_html}
            </tbody>
        </table>

        <h3 style="color: #111827; font-size: 15px; margin: 20px 0 10px 0;">Detailed Questions, Mistakes &amp; Corrections</h3>
        {qa_html}

        <div style="background: #f3f4f6; border-radius: 12px; padding: 14px 16px; margin-top: 16px; font-size: 13px; color: #4b5563;">
            <strong>Official PDF Report Attached:</strong> We have attached your complete diagnostic report as a PDF to this email for your records.
        </div>
        """

    return BrevoEmailService.build_standard_email_html(
        recipient_name=student_name,
        body_paragraphs=[
            "You have successfully completed your diagnostic leveling assessment with Teacher Tati.",
            "Based on your performance across all CEFR levels, here is your personalized diagnostic summary:",
        ],
        action_url=get_frontend_url("/chat"),
        action_label="Continue Practicing in Chat",
        highlight_card_html=report_card_html,
        title_header="CEFR English Diagnostic Results",
        subtitle_header="Taty's English Class • Level Assessment",
        footer_note="Keep practicing daily with Teacher Tati AI to reach your next CEFR milestone.",
        max_width=580,
    )


def send_leveling_report_email(
    student_email: Optional[str],
    student_name: str,
    new_level: str,
    old_level: str,
    scores: dict,
    qa_list: list,
    pdf_bytes: bytes,
    filename_slug: str,
    html_builder: Optional[Callable[..., str]] = None,
    log_prefix: str = "[Leveling]",
) -> bool:
    """Envia o relatório de nivelamento com PDF em anexo via Brevo."""
    if not student_email or "@" not in student_email:
        return False
    try:
        builder = html_builder or build_email_html
        email_html = builder(
            student_name=student_name,
            new_level=new_level,
            old_level=old_level,
            scores=scores,
            qa_list=qa_list,
        )
        pdf_b64 = base64.b64encode(pdf_bytes).decode("utf-8")
        attachments = [
            {
                "name": f"Level_Assessment_Report_{filename_slug}.pdf",
                "content": pdf_b64,
            }
        ]
        res = BrevoEmailService.send_email_detailed(
            to_email=student_email,
            subject="Your English Level Assessment Results - Teacher Tati",
            html_content=email_html,
            recipient_name=student_name,
            attachments=attachments,
        )
        return bool(res.get("success", False))
    except Exception as mail_err:
        logger.error(f"{log_prefix} Failed sending report email: {mail_err}")
        return False
