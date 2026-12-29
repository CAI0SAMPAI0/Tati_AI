from io import BytesIO
from xml.sax.saxutils import escape as xml_escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.platypus import (
    HRFlowable,
    KeepTogether,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)


def generate_pdf_report(
    student_name: str,
    date_str: str,
    old_level: str,
    new_level: str,
    scores_by_level: dict,
    qa_list: list,
) -> bytes:
    """
    Gera um arquivo PDF oficial de diagnóstico com ReportLab todo em inglês.
    """
    buffer = BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=letter,
        rightMargin=40,
        leftMargin=40,
        topMargin=40,
        bottomMargin=40,
    )

    styles = getSampleStyleSheet()
    primary_color = colors.HexColor("#7c3aed")
    primary_dark = colors.HexColor("#5b21b6")
    bg_light = colors.HexColor("#f8fafc")
    text_dark = colors.HexColor("#1e293b")
    text_muted = colors.HexColor("#64748b")

    title_style = ParagraphStyle(
        "ReportTitle",
        parent=styles["Heading1"],
        fontName="Helvetica-Bold",
        fontSize=22,
        leading=26,
        textColor=primary_color,
        alignment=TA_CENTER,
    )
    subtitle_style = ParagraphStyle(
        "ReportSubtitle",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=10,
        leading=14,
        textColor=text_muted,
        alignment=TA_CENTER,
    )
    section_title = ParagraphStyle(
        "SectionTitle",
        parent=styles["Heading2"],
        fontName="Helvetica-Bold",
        fontSize=13,
        leading=17,
        textColor=primary_dark,
        spaceBefore=14,
        spaceAfter=6,
    )
    normal_style = ParagraphStyle(
        "Body",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=9.5,
        leading=13.5,
        textColor=text_dark,
    )
    bold_style = ParagraphStyle(
        "BodyBold",
        parent=normal_style,
        fontName="Helvetica-Bold",
    )

    safe_student_name = xml_escape(str(student_name or ""))
    safe_date_str = xml_escape(str(date_str or ""))
    safe_old_level = xml_escape(str(old_level or ""))
    safe_new_level = xml_escape(str(new_level or ""))

    story = []

    # 1. Header Banner
    story.append(Paragraph("Teacher Tati AI • ENGLISH ACADEMY", subtitle_style))
    story.append(Spacer(1, 4))
    story.append(Paragraph("CEFR English Diagnostic Assessment Report", title_style))
    story.append(
        Paragraph(f"Official Diagnostic Evaluation — {safe_date_str}", subtitle_style)
    )
    story.append(Spacer(1, 14))

    # 2. Student Info & Level Card
    level_card_data = [
        [
            Paragraph(
                f"<b>Student:</b> {safe_student_name}<br/>"
                f"<b>Date:</b> {safe_date_str}<br/>"
                f"<b>Previous Level:</b> {safe_old_level}",
                normal_style,
            ),
            Paragraph(
                f"<b>Assigned Level</b><br/><br/>"
                f"<font size=28 color='#7c3aed'><b>{safe_new_level}</b></font><br/><br/>"
                f"<font size=8.5 color='#64748b'>CEFR Standard</font>",
                ParagraphStyle(
                    "CenterLevel", parent=normal_style, alignment=TA_CENTER, leading=16
                ),
            ),
        ]
    ]
    level_table = Table(level_card_data, colWidths=[350, 180])
    level_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), bg_light),
                ("BOX", (0, 0), (-1, -1), 1.5, primary_color),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("PADDING", (0, 0), (-1, -1), 12),
                ("LINEAFTER", (0, 0), (0, 0), 1, colors.HexColor("#e2e8f0")),
            ]
        )
    )
    story.append(level_table)
    story.append(Spacer(1, 16))

    # 3. Score Breakdown by Level
    story.append(Paragraph("1. Level Performance Breakdown", section_title))
    table_data = [
        [
            "CEFR Level",
            "Questions Answered",
            "Correct Answers",
            "Proficiency Score",
            "Status",
        ]
    ]

    total_q = 0
    total_c = 0
    for lvl in ["A1", "A2", "B1", "B2"]:
        s = scores_by_level.get(lvl, {"correct": 0, "total": 0})
        corr = s.get("correct", 0)
        tot = s.get("total", 0)
        total_q += tot
        total_c += corr
        pct = (corr / tot * 100) if tot > 0 else 0
        status = (
            "Mastered" if pct >= 80 else ("Competent" if pct >= 50 else "Developing")
        )
        table_data.append(
            [
                lvl,
                str(tot),
                str(corr),
                f"{pct:.0f}%",
                status,
            ]
        )

    overall_pct = (total_c / total_q * 100) if total_q > 0 else 0
    table_data.append(
        [
            "Overall Total",
            str(total_q),
            str(total_c),
            f"{overall_pct:.0f}%",
            f"Assigned: {new_level}",
        ]
    )

    score_table = Table(table_data, colWidths=[90, 110, 110, 110, 110])
    score_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), primary_color),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, 0), 9),
                ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                ("ALIGN", (0, 1), (0, -1), "LEFT"),
                ("BACKGROUND", (0, 1), (-1, -2), colors.white),
                ("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#f1f5f9")),
                ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#cbd5e1")),
                ("PADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )
    story.append(score_table)
    story.append(Spacer(1, 16))

    # 4. Detailed Questions, Mistakes & Corrections
    story.append(
        Paragraph(
            "2. Detailed Answers, Mistakes & Pedagogical Corrections", section_title
        )
    )
    story.append(
        Paragraph(
            "Below is the complete transcript of questions answered during the diagnostic assessment, "
            "identifying points of friction and Teacher Tati's recommended corrections:",
            normal_style,
        )
    )
    story.append(Spacer(1, 8))

    for idx, item in enumerate(qa_list, 1):
        q_text = xml_escape(str(item.get("question", "") or ""))
        u_ans = xml_escape(str(item.get("user_answer", "") or ""))
        lvl = xml_escape(str(item.get("level", "") or ""))
        is_corr = item.get("is_correct", False)
        mistakes = item.get("mistakes", [])
        corrections = item.get("corrections", [])
        feedback = xml_escape(str(item.get("feedback", "") or ""))

        status_tag = (
            "<font color='#16a34a'><b>[CORRECT / PASS]</b></font>"
            if is_corr
            else "<font color='#dc2626'><b>[NEEDS IMPROVEMENT]</b></font>"
        )

        detail_flowables = [
            Paragraph(
                f"<b>Question {idx} ({lvl})</b>: {q_text} — {status_tag}", bold_style
            ),
            Spacer(1, 2),
            Paragraph(f'<b>Your Answer:</b> <i>"{u_ans}"</i>', normal_style),
        ]

        if mistakes:
            m_str = xml_escape(
                "; ".join(str(x) for x in mistakes)
                if isinstance(mistakes, list)
                else str(mistakes)
            )
            detail_flowables.append(
                Paragraph(
                    f"<font color='#dc2626'><b>Mistake identified:</b></font> {m_str}",
                    normal_style,
                )
            )

        if corrections:
            c_str = xml_escape(
                "; ".join(str(x) for x in corrections)
                if isinstance(corrections, list)
                else str(corrections)
            )
            detail_flowables.append(
                Paragraph(
                    f"<font color='#16a34a'><b>Teacher Tati's Correction:</b></font> {c_str}",
                    normal_style,
                )
            )

        if feedback:
            detail_flowables.append(
                Paragraph(f"<b>Feedback &amp; Tip:</b> {feedback}", normal_style)
            )

        detail_flowables.append(Spacer(1, 6))
        detail_flowables.append(
            HRFlowable(
                width="100%",
                thickness=0.5,
                color=colors.HexColor("#e2e8f0"),
                spaceAfter=6,
            )
        )

        story.append(KeepTogether(detail_flowables))

    # 5. Teacher Tati's Recommendations & Next Steps
    story.append(Spacer(1, 10))
    story.append(Paragraph("3. Recommendations &amp; Next Steps", section_title))
    rec_text = (
        f"Congratulations on completing your Diagnostic Assessment, {safe_student_name}! "
        f"Your placed level in Teacher Tati AI has been updated to <b>{safe_new_level}</b>. "
        f"To accelerate your journey to higher CEFR levels, practice speaking and conversation daily in the Chat, "
        f"review grammar topics in Activities, and practice your personalized Flashcards."
    )
    story.append(Paragraph(rec_text, normal_style))
    story.append(Spacer(1, 14))
    story.append(
        Paragraph(
            "Teacher Tatiana Duarte • Teacher Tati AI",
            ParagraphStyle(
                "Sign",
                parent=normal_style,
                fontName="Helvetica-Bold",
                textColor=primary_color,
            ),
        )
    )

    doc.build(story)
    return buffer.getvalue()
