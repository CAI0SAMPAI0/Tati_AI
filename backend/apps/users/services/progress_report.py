import os
import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
from xml.sax.saxutils import escape as xml_escape
from zoneinfo import ZoneInfo

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db.models import Q
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.platypus import (
    Image as RLImage,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from apps.activities.models import ActivitySubmission
from apps.chat.models import Conversation, Message

User = get_user_model()
SP_TZ = ZoneInfo("America/Sao_Paulo")

CORE_REPORT_CATEGORIES = [
    "Chat",
    "Flashcards",
    "Games",
    "Grammar",
    "Listening",
    "Music",
    "News",
    "Pronunciation",
    "Reading",
    "Simulations",
    "Vocabulary",
    "Voice Mode",
]

PLACEHOLDER_CONV_TITLES = {
    "",
    "nova conversa com a teacher tati",
    "conversa com a teacher tati",
    "conversa de áudio com a teacher tati",
    "conversa de audio com a teacher tati",
    "voice conversation",
    "simulation voice session",
    "vocal message...",
    "taty's hub",
}


def _strip_non_latin1(text: str) -> str:
    """
    Remove emojis e caracteres fora do intervalo suportado pela fonte Helvetica do ReportLab.
    """
    if not text:
        return ""
    cleaned = re.sub(
        r"[\U00010000-\U0010ffff\u2600-\u27bf\ufe00-\ufe0f\u200d]", "", str(text)
    )
    return re.sub(r"\s+", " ", cleaned).strip()


def _to_sp_dt(dt_val: Any) -> Optional[datetime]:
    if not dt_val:
        return None
    if isinstance(dt_val, datetime):
        dt = dt_val
    elif isinstance(dt_val, str):
        try:
            dt = datetime.fromisoformat(dt_val.replace("Z", "+00:00"))
        except Exception:
            try:
                dt = datetime.strptime(dt_val[:19], "%Y-%m-%d %H:%M:%S")
            except Exception:
                try:
                    dt = datetime.strptime(dt_val[:10], "%Y-%m-%d")
                except Exception:
                    return None
    else:
        return None

    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(SP_TZ)


def _resolve_submission_category(sub: ActivitySubmission) -> str:
    meta = sub.metadata if isinstance(sub.metadata, dict) else {}
    act_type = str(sub.activity_type or "").strip().lower()
    meta_cat = str(meta.get("category") or "").strip().lower()
    url = str(meta.get("url") or "").strip().lower()
    slug = str(meta.get("slug") or "").strip().lower()
    title = str(meta.get("title") or "").strip().lower()
    combined = f"{meta_cat} {act_type} {url} {slug} {title}"

    if act_type in ("chat", "conversation") or meta_cat in ("chat", "conversation"):
        return "Chat"
    if act_type in ("voice", "voice_mode", "speaking") or meta_cat in (
        "voice",
        "voice_mode",
        "speaking",
    ):
        return "Voice Mode"
    if (
        act_type in ("simulation", "simulations", "scenario", "roleplay", "interview")
        or meta_cat
        in ("simulation", "simulations", "scenario", "roleplay", "interview")
        or "simul" in combined
        or "scenario" in combined
        or "roleplay" in combined
    ):
        return "Simulations"
    if (
        act_type in ("pronunciation", "speech", "drill")
        or meta_cat in ("pronunciation", "speech", "drill")
        or "pronunc" in combined
    ):
        return "Pronunciation"
    if (
        act_type in ("flashcard", "flashcards")
        or meta_cat in ("flashcard", "flashcards")
        or "flashcard" in combined
        or "cefr_fc_" in combined
    ):
        return "Flashcards"
    if (
        act_type in ("game", "games", "wordwall")
        or meta_cat in ("game", "games", "wordwall")
        or "wordwall" in combined
        or "game" in act_type
        or "game" in meta_cat
    ):
        return "Games"
    if (
        act_type in ("music", "musics", "lingoclip", "lyrics")
        or meta_cat in ("music", "musics", "lingoclip", "lyrics")
        or "lingoclip" in combined
        or "music" in combined
    ):
        return "Music"
    if (
        act_type in ("listening", "listenings", "podcast", "podcasts")
        or meta_cat in ("listening", "listenings", "podcast", "podcasts")
        or "listen" in combined
        or "podcast" in combined
    ):
        return "Listening"
    if (
        act_type in ("reading", "readings")
        or meta_cat in ("reading", "readings")
        or "reading" in combined
    ):
        return "Reading"
    if (
        act_type in ("vocabulary", "vocab", "vocabularies")
        or meta_cat in ("vocabulary", "vocab", "vocabularies")
        or "vocab" in combined
    ):
        return "Vocabulary"
    if (
        act_type in ("grammar", "grammars")
        or meta_cat in ("grammar", "grammars")
        or "grammar" in combined
    ):
        return "Grammar"
    if (
        act_type in ("news", "article")
        or meta_cat in ("news", "article")
        or "news" in combined
    ):
        return "News"
    if (
        act_type in ("trimestral_exam", "exam", "exams", "leveling")
        or meta_cat in ("trimestral_exam", "exam", "exams", "leveling")
        or "exam" in combined
    ):
        return "Exams"

    clean_fallback = (
        _strip_non_latin1(sub.activity_type or "General").replace("_", " ").strip()
    )
    return clean_fallback.title() if clean_fallback else "General"


def _format_deck_title(deck_id: str) -> str:
    raw = str(deck_id or "").strip()
    if raw.startswith("cefr_fc_"):
        parts = raw.split("_")
        if len(parts) >= 4:
            lvl = parts[2].upper()
            topic = " ".join(parts[3:]).replace("-", " ").strip().capitalize()
            return f"CEFR {lvl}: {topic}"
    return "Flashcards Practice"


class ProgressReportGenerator:
    @classmethod
    def collect_student_report_data(cls, username: str) -> Dict[str, Any]:
        """
        Coleta e unifica todas as atividades realizadas pelo aluno nos últimos 7 e 30 dias:
        - Exercícios concluídos (Grammar, Vocabulary, Listening, Reading, Music, News, Games, Flashcards, Simulations)
        - Práticas de pronúncia (PronunciationHistory)
        - Sessões de conversação no Chat e no Voice Mode (Message / Conversation)
        - Simulações interativas realizadas por voz ou texto (Conversation / ActivitySubmission)
        - Revisões de Flashcards (UserFlashcardProgress)
        - Exames concluídos (TrimestralExam)
        """
        user = (
            User.objects.filter(username=username).first()
            or User.objects.filter(username__iexact=username).first()
        )
        if not user:
            user = User(username=username, name=username, level="A1")

        usernames = {username, username.strip(), username.strip().lower()}
        if getattr(user, "username", None):
            usernames.add(user.username)
            usernames.add(user.username.strip().lower())
        if getattr(user, "email", None):
            same_email_users = list(
                User.objects.filter(email__iexact=user.email).values_list(
                    "username", flat=True
                )
            )
            for u_name in same_email_users:
                if u_name:
                    usernames.add(u_name)
        usernames_list = [u for u in usernames if u]

        now_brt = datetime.now(SP_TZ)
        seven_days_ago = (now_brt - timedelta(days=7)).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        thirty_days_ago = (now_brt - timedelta(days=30)).replace(
            hour=0, minute=0, second=0, microsecond=0
        )

        user_q = Q(username__in=usernames_list) | Q(username__iexact=username)

        # Mapa auxiliar de cenários de simulação para resolver títulos amigáveis
        scenario_title_map: Dict[str, str] = {}
        try:
            from apps.chat.models import CEFRSimulation, SimulationScenario

            for sc in SimulationScenario.objects.all().only("id", "name"):
                scenario_title_map[str(sc.id)] = sc.name
            for cs in CEFRSimulation.objects.all().only("id", "topic"):
                scenario_title_map[str(cs.id)] = cs.topic
                scenario_title_map[f"cefr_sim_{cs.id}"] = cs.topic
        except Exception:
            pass

        unified_30d: List[Dict[str, Any]] = []
        seen_submission_keys = set()
        sim_dates_seen = set()
        fc_dates_seen = set()
        exam_dates_seen = set()

        # 1. Submissões de atividades (ActivitySubmission)
        try:
            subs_30d = list(
                ActivitySubmission.objects.filter(
                    user_q,
                    created_at__gte=thirty_days_ago,
                )
                .exclude(status="pending")
                .defer("student_answer", "teacher_feedback", "ai_feedback")
                .order_by("-created_at")
            )
        except Exception:
            subs_30d = []

        for s in subs_30d:
            dt_brt = _to_sp_dt(s.created_at)
            if not dt_brt or dt_brt < thirty_days_ago:
                continue

            meta = s.metadata if isinstance(s.metadata, dict) else {}
            if str(meta.get("status") or "").lower() == "pending" or (
                s.score is not None and s.score <= 0 and s.status == "pending"
            ):
                continue

            cat = _resolve_submission_category(s)
            item_id = (
                str(
                    meta.get("activity_id")
                    or meta.get("id")
                    or meta.get("url")
                    or meta.get("slug")
                    or meta.get("scenario_id")
                    or meta.get("simulation_id")
                    or s.module_id
                    or s.id
                )
                .strip()
                .lower()
            )

            dedup_key = (dt_brt.date(), cat, item_id)
            if dedup_key in seen_submission_keys:
                continue
            seen_submission_keys.add(dedup_key)

            raw_title = meta.get("title") or meta.get("name") or meta.get("topic") or ""
            if not raw_title and cat == "Simulations":
                sid = str(
                    meta.get("scenario_id")
                    or meta.get("simulation_id")
                    or meta.get("activity_id")
                    or ""
                )
                raw_title = scenario_title_map.get(
                    sid,
                    scenario_title_map.get(
                        sid.replace("cefr_sim_", ""), "Interactive Simulation"
                    ),
                )
            elif not raw_title and cat == "Flashcards":
                raw_title = _format_deck_title(
                    meta.get("deck_id") or meta.get("activity_id") or ""
                )
            elif not raw_title and cat == "Exams":
                raw_title = f"Trimestral Exam ({meta.get('level') or getattr(user, 'level', 'B1') or 'B1'})"
            elif not raw_title:
                slug_str = str(meta.get("slug") or "").replace("-", " ").strip()
                raw_title = slug_str.capitalize() if slug_str else f"{cat} Practice"

            clean_title = _strip_non_latin1(raw_title) or f"{cat} Practice"
            score_val = s.score if s.score is not None else 100
            score_str = f"{round(score_val)}%" if score_val is not None else "Done"

            if cat == "Simulations":
                sim_dates_seen.add(dt_brt.date())
            elif cat == "Flashcards":
                fc_dates_seen.add((dt_brt.date(), item_id))
                fc_dates_seen.add((dt_brt.date(), "*"))
            elif cat == "Exams":
                exam_dates_seen.add(dt_brt.date())

            unified_30d.append(
                {
                    "created_at": dt_brt,
                    "category": cat,
                    "title": clean_title,
                    "score": score_val,
                    "score_str": score_str,
                }
            )

        # 2. Práticas de pronúncia (PronunciationHistory)
        pron_7d_count = 0
        try:
            from apps.activities.models import PronunciationHistory

            pron_30d = list(
                PronunciationHistory.objects.filter(
                    user_q,
                    created_at__gte=thirty_days_ago,
                )
                .defer("user_audio_b64")
                .order_by("-created_at")
            )
            for p in pron_30d:
                dt_brt = _to_sp_dt(p.created_at)
                if not dt_brt or dt_brt < thirty_days_ago:
                    continue
                if dt_brt >= seven_days_ago:
                    pron_7d_count += 1

                mode_label = (
                    "Written Phrase"
                    if p.mode == "write"
                    else (
                        "Free Speech" if p.mode == "free" else "Pronunciation Practice"
                    )
                )
                phrase = _strip_non_latin1(p.target_phrase or p.spoken_phrase or "")
                if not phrase or "sem fala detectada" in phrase.lower():
                    phrase = mode_label

                p_score = round(p.score) if p.score is not None else 100
                unified_30d.append(
                    {
                        "created_at": dt_brt,
                        "category": "Pronunciation",
                        "title": phrase,
                        "score": p_score,
                        "score_str": f"{p_score}%",
                    }
                )
        except Exception:
            pron_30d = []

        # 3. Conversas de Chat, Voice Mode e Simulações (Message & Conversation)
        conv_map: Dict[str, Conversation] = {}
        try:
            user_convs = list(
                Conversation.objects.filter(user_q).only(
                    "id",
                    "title",
                    "is_simulation",
                    "simulation_id",
                    "created_at",
                    "updated_at",
                )
            )
            for c in user_convs:
                conv_map[str(c.id)] = c
        except Exception:
            user_convs = []

        try:
            user_msgs_30d = list(
                Message.objects.filter(
                    user_q,
                    role="user",
                    created_at__gte=thirty_days_ago,
                )
                .only("id", "session_id", "content", "audio_b64", "created_at")
                .order_by("-created_at")
            )
        except Exception:
            user_msgs_30d = []

        msgs_7d = [
            m
            for m in user_msgs_30d
            if _to_sp_dt(m.created_at) and _to_sp_dt(m.created_at) >= seven_days_ago
        ]
        msgs_count_7d = len(msgs_7d) + pron_7d_count

        # Agrupa mensagens por (session_id, data_local, categoria) para contabilizar sessões de Chat, Voice Mode e Simulations
        session_groups: Dict[tuple, Dict[str, Any]] = {}
        for m in user_msgs_30d:
            dt_brt = _to_sp_dt(m.created_at)
            if not dt_brt or dt_brt < thirty_days_ago:
                continue

            sid = str(m.session_id or m.id)
            conv = conv_map.get(sid)
            conv_title = _strip_non_latin1(conv.title if conv else "")
            conv_title_lower = conv_title.lower()

            is_sim = bool(
                sid.startswith("sim_")
                or (conv and (conv.is_simulation or conv.simulation_id))
                or conv_title_lower.startswith("simulation:")
            )
            is_leveling = bool(
                "leveling" in conv_title_lower or "nivelamento" in conv_title_lower
            )
            has_audio = bool(m.audio_b64 and str(m.audio_b64).strip())
            is_voice_conv = bool(
                "voice" in conv_title_lower
                or "áudio" in conv_title_lower
                or "audio" in conv_title_lower
            )

            if is_sim:
                cat = "Simulations"
                sim_ref = (
                    str(conv.simulation_id) if (conv and conv.simulation_id) else ""
                )
                if conv_title and conv_title_lower not in PLACEHOLDER_CONV_TITLES:
                    title = (
                        re.sub(
                            r"^simulation:\s*", "", conv_title, flags=re.IGNORECASE
                        ).strip()
                        or conv_title
                    )
                elif sim_ref and sim_ref in scenario_title_map:
                    title = scenario_title_map[sim_ref]
                else:
                    title = "Interactive Simulation"
            elif is_leveling:
                cat = "Exams"
                title = "CEFR Leveling Assessment"
            elif has_audio or is_voice_conv:
                cat = "Voice Mode"
                if conv_title and conv_title_lower not in PLACEHOLDER_CONV_TITLES:
                    title = conv_title
                else:
                    title = "Voice Practice with Teacher Tati"
            else:
                cat = "Chat"
                if conv_title and conv_title_lower not in PLACEHOLDER_CONV_TITLES:
                    title = conv_title
                else:
                    title = "Chat Practice with Teacher Tati"

            group_key = (sid, dt_brt.date(), cat)
            if group_key not in session_groups:
                session_groups[group_key] = {
                    "created_at": dt_brt,
                    "category": cat,
                    "title": title,
                    "score": 100,
                    "score_str": "100%",
                    "msg_count": 1,
                }
            else:
                session_groups[group_key]["msg_count"] += 1
                if dt_brt > session_groups[group_key]["created_at"]:
                    session_groups[group_key]["created_at"] = dt_brt

        for (_, local_date, cat), grp in session_groups.items():
            if cat == "Simulations" and local_date in sim_dates_seen:
                continue
            if cat == "Exams" and local_date in exam_dates_seen:
                continue
            if cat == "Simulations":
                sim_dates_seen.add(local_date)
            elif cat == "Exams":
                exam_dates_seen.add(local_date)
            unified_30d.append(grp)

        # Também inclui conversas de simulação iniciadas nos últimos 30 dias caso não tenham entrado via Message
        for c in user_convs:
            c_title = _strip_non_latin1(c.title or "")
            is_sim = bool(
                str(c.id).startswith("sim_")
                or c.is_simulation
                or c.simulation_id
                or c_title.lower().startswith("simulation:")
            )
            if not is_sim:
                continue
            dt_brt = _to_sp_dt(c.updated_at) or _to_sp_dt(c.created_at)
            if not dt_brt or dt_brt < thirty_days_ago:
                continue
            if dt_brt.date() in sim_dates_seen:
                continue
            sim_dates_seen.add(dt_brt.date())
            clean_sim_title = (
                re.sub(r"^simulation:\s*", "", c_title, flags=re.IGNORECASE).strip()
                or "Interactive Simulation"
            )
            unified_30d.append(
                {
                    "created_at": dt_brt,
                    "category": "Simulations",
                    "title": clean_sim_title,
                    "score": 100,
                    "score_str": "100%",
                }
            )

        # 4. Progresso de Flashcards (UserFlashcardProgress) caso o aluno tenha revisado cards sem submissão duplicada no dia
        try:
            from apps.activities.models import UserFlashcardProgress

            fc_q = Q(user_id__in=usernames_list) | Q(user_id__iexact=username)
            fc_rows = list(
                UserFlashcardProgress.objects.filter(
                    fc_q,
                    reviewed_at__gte=thirty_days_ago,
                ).order_by("-reviewed_at")
            )
            for f in fc_rows:
                dt_brt = _to_sp_dt(f.reviewed_at)
                if not dt_brt or dt_brt < thirty_days_ago:
                    continue
                deck_key = str(f.flashcard_id or "").strip().lower()
                if (dt_brt.date(), deck_key) in fc_dates_seen or (
                    dt_brt.date(),
                    "*",
                ) in fc_dates_seen:
                    continue
                fc_dates_seen.add((dt_brt.date(), deck_key))
                unified_30d.append(
                    {
                        "created_at": dt_brt,
                        "category": "Flashcards",
                        "title": _format_deck_title(f.flashcard_id),
                        "score": 100,
                        "score_str": "100%",
                    }
                )
        except Exception:
            pass

        # 5. Exames Trimestrais concluídos (TrimestralExam)
        try:
            from apps.activities.models import TrimestralExam

            exams_30d = list(
                TrimestralExam.objects.filter(
                    user_q,
                    status="completed",
                ).order_by(
                    "-completed_at"
                )[:20]
            )
            for ex in exams_30d:
                dt_brt = _to_sp_dt(ex.completed_at or ex.updated_at or ex.created_at)
                if not dt_brt or dt_brt < thirty_days_ago:
                    continue
                if dt_brt.date() in exam_dates_seen:
                    continue
                exam_dates_seen.add(dt_brt.date())
                ex_score = ex.score if ex.score is not None else 100
                unified_30d.append(
                    {
                        "created_at": dt_brt,
                        "category": "Exams",
                        "title": f"Trimestral Exam (Level {ex.level or getattr(user, 'level', 'B1')})",
                        "score": ex_score,
                        "score_str": f"{round(ex_score)}%",
                    }
                )
        except Exception:
            pass

        unified_30d.sort(key=lambda x: x["created_at"], reverse=True)
        unified_7d = [
            item for item in unified_30d if item["created_at"] >= seven_days_ago
        ]

        category_counts_weekly = dict(Counter(item["category"] for item in unified_7d))
        category_counts_monthly = dict(
            Counter(item["category"] for item in unified_30d)
        )

        return {
            "user": user,
            "now_brt": now_brt,
            "seven_days_ago": seven_days_ago,
            "thirty_days_ago": thirty_days_ago,
            "msgs_count_7d": msgs_count_7d,
            "user_msgs_30d": user_msgs_30d,
            "msgs_7d": msgs_7d,
            "pron_30d": pron_30d,
            "unified_7d": unified_7d,
            "unified_30d": unified_30d,
            "total_weekly_activities": len(unified_7d),
            "total_monthly_activities": len(unified_30d),
            "category_counts_weekly": category_counts_weekly,
            "category_counts_monthly": category_counts_monthly,
        }

    @classmethod
    def generate_student_report(cls, username: str, lang: str = "en-US") -> str:
        """
        Gera um PDF elegante com logo da Tatiana e métricas semanais e mensais completas
        (incluindo Chat, Voice Mode, Simulations, Games, Flashcards, Pronunciation, Grammar,
        Reading, Listening, Vocabulary, Music e News), sem exibir Total Experience (XP).
        """
        data = cls.collect_student_report_data(username)
        user = data["user"]
        now_brt: datetime = data["now_brt"]
        msgs_count = data["msgs_count_7d"]
        unified_30d = data["unified_30d"]
        total_weekly_activities = data["total_weekly_activities"]
        total_monthly_activities = data["total_monthly_activities"]
        category_counts_weekly = data["category_counts_weekly"]
        category_counts_monthly = data["category_counts_monthly"]

        report_dir = Path(settings.BASE_DIR) / "assets" / "reports"
        os.makedirs(report_dir, exist_ok=True)
        pdf_path = str(
            report_dir / f"report_{username}_{now_brt.strftime('%Y%m%d_%H%M%S')}.pdf"
        )

        doc = SimpleDocTemplate(
            pdf_path,
            pagesize=A4,
            rightMargin=36,
            leftMargin=36,
            topMargin=24,
            bottomMargin=24,
        )
        styles = getSampleStyleSheet()
        story = []

        BRAND_PURPLE = colors.HexColor("#6C63FF")
        BRAND_BG = colors.HexColor("#F8F7FF")
        TEXT_DARK = colors.HexColor("#1A1A2E")
        TEXT_MUTED = colors.HexColor("#6B7280")
        BORDER_LIGHT = colors.HexColor("#E2E8F0")

        title_style = ParagraphStyle(
            "TitleStyle",
            parent=styles["Heading1"],
            textColor=BRAND_PURPLE,
            fontSize=20,
            fontName="Helvetica-Bold",
            spaceAfter=2,
            leading=24,
        )
        period_style = ParagraphStyle(
            "PeriodStyle",
            parent=styles["Normal"],
            textColor=TEXT_MUTED,
            fontSize=8.5,
            spaceAfter=6,
            leading=11,
        )
        section_style = ParagraphStyle(
            "SectionStyle",
            parent=styles["Heading2"],
            textColor=TEXT_DARK,
            fontSize=11.5,
            fontName="Helvetica-Bold",
            spaceBefore=6,
            spaceAfter=4,
            leading=14,
        )
        card_style = ParagraphStyle(
            "CardStyle", parent=styles["Normal"], fontSize=8, leading=10.5
        )
        center_card_style = ParagraphStyle(
            "CenterCardStyle",
            parent=styles["Normal"],
            fontSize=8,
            leading=10.5,
            alignment=1,
        )
        header_table_text = ParagraphStyle(
            "HeaderTableText",
            parent=styles["Normal"],
            fontSize=8.5,
            leading=12,
            textColor=TEXT_DARK,
        )

        # 1. Cabeçalho com o logotipo da Teacher Tatiana no canto superior direito
        logo_path = Path(settings.BASE_DIR) / "assets" / "images" / "tati_logo.jpg"
        if not logo_path.exists():
            logo_path = (
                Path(settings.BASE_DIR).parent
                / "frontend"
                / "public"
                / "images"
                / "tati_logo.jpg"
            )

        logo_element = Paragraph("", card_style)
        if logo_path.exists():
            try:
                logo_element = RLImage(str(logo_path), width=54, height=54)
            except Exception:
                pass

        student_display_name = xml_escape(
            _strip_non_latin1(user.name or username) or username
        )
        student_level = xml_escape(str(user.level or "A1").upper())

        header_info = [
            Paragraph("Learning Evolution Report", title_style),
            Paragraph(
                f"Student: <b>{student_display_name}</b> &nbsp;|&nbsp; Level: <b>{student_level}</b>",
                header_table_text,
            ),
            Paragraph(
                f"Generated on {now_brt.strftime('%b %d, %Y')} &nbsp;|&nbsp; Teacher Tatiana Duarte",
                period_style,
            ),
        ]

        header_table = Table([[header_info, logo_element]], colWidths=[430, 90])
        header_table.setStyle(
            TableStyle(
                [
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("ALIGN", (1, 0), (1, 0), "RIGHT"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 0),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                    ("TOPPADDING", (0, 0), (-1, -1), 0),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ]
            )
        )
        story.append(header_table)
        story.append(Spacer(1, 4))

        # 2. Main KPI Stats Table (Weekly Activities, Monthly Activities, Messages 7d — sem Total Experience XP)
        stats_data = [
            [
                Paragraph(
                    f"<font size='15' color='#6C63FF'><b>{total_weekly_activities}</b></font><br/><font color='#6B7280' size='8'>Weekly Activities</font>",
                    center_card_style,
                ),
                Paragraph(
                    f"<font size='15' color='#16A34A'><b>{total_monthly_activities}</b></font><br/><font color='#6B7280' size='8'>Monthly Activities</font>",
                    center_card_style,
                ),
                Paragraph(
                    f"<font size='15' color='#EAB308'><b>{msgs_count}</b></font><br/><font color='#6B7280' size='8'>Messages (7d)</font>",
                    center_card_style,
                ),
            ]
        ]
        st = Table(stats_data, colWidths=[173, 173, 174])
        st.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, -1), BRAND_BG),
                    ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                    ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
                    ("TOPPADDING", (0, 0), (-1, -1), 7),
                    ("LINEBEFORE", (1, 0), (-1, 0), 1, BORDER_LIGHT),
                ]
            )
        )
        story.append(st)
        story.append(Spacer(1, 6))

        # 3. Category Breakdown (Filter/Distribution of activities)
        story.append(Paragraph("Activities Summary by Category", section_style))
        all_categories = sorted(
            set(CORE_REPORT_CATEGORIES)
            | set(category_counts_weekly.keys())
            | set(category_counts_monthly.keys())
        )

        breakdown_data = [
            [
                Paragraph("<b>Category</b>", card_style),
                Paragraph("<b>Weekly Done</b>", center_card_style),
                Paragraph("<b>Monthly Done</b>", center_card_style),
            ]
        ]
        for cat in all_categories:
            w_count = category_counts_weekly.get(cat, 0)
            m_count = category_counts_monthly.get(cat, 0)
            cat_escaped = xml_escape(_strip_non_latin1(cat))
            breakdown_data.append(
                [
                    Paragraph(f"<b>{cat_escaped}</b>", card_style),
                    Paragraph(f"{w_count}", center_card_style),
                    Paragraph(f"{m_count}", center_card_style),
                ]
            )

        # Add Total row
        breakdown_data.append(
            [
                Paragraph("<b>Total Completed</b>", card_style),
                Paragraph(f"<b>{total_weekly_activities}</b>", center_card_style),
                Paragraph(f"<b>{total_monthly_activities}</b>", center_card_style),
            ]
        )

        bt = Table(breakdown_data, colWidths=[220, 150, 150])
        bt.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), BRAND_BG),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5),
                    ("TOPPADDING", (0, 0), (-1, -1), 2.5),
                    ("LINEBELOW", (0, 0), (-1, 0), 1, BORDER_LIGHT),
                    ("LINEBELOW", (0, -1), (-1, -1), 1.5, BRAND_PURPLE),
                    ("GRID", (0, 0), (-1, -1), 0.5, BORDER_LIGHT),
                ]
            )
        )
        story.append(bt)
        story.append(Spacer(1, 6))

        # 4. Completed Activities List (Quais foram as atividades concluídas, incluindo Chat, Voice Mode, Simulations, Games, Pronunciation, etc.)
        story.append(Paragraph("Recent Completed Activities", section_style))
        if unified_30d:
            act_list_data = [
                [
                    Paragraph("<b>Date</b>", card_style),
                    Paragraph("<b>Category</b>", card_style),
                    Paragraph("<b>Activity Title</b>", card_style),
                    Paragraph("<b>Score</b>", center_card_style),
                ]
            ]
            for act in unified_30d[:12]:
                dt_obj = act.get("created_at")
                date_str = dt_obj.strftime("%b %d") if dt_obj else "-"
                cat_str = xml_escape(
                    _strip_non_latin1(act.get("category") or "General")
                )
                title = _strip_non_latin1(act.get("title") or "Exercise")
                if len(title) > 42:
                    title = title[:39] + "..."
                title_escaped = xml_escape(title)
                score_str = xml_escape(str(act.get("score_str") or "Done"))

                act_list_data.append(
                    [
                        Paragraph(
                            f"<font size='8' color='#6B7280'>{date_str}</font>",
                            card_style,
                        ),
                        Paragraph(
                            f"<font size='8' color='#6C63FF'><b>{cat_str}</b></font>",
                            card_style,
                        ),
                        Paragraph(f"<font size='8'>{title_escaped}</font>", card_style),
                        Paragraph(
                            f"<font size='8' color='#16A34A'><b>{score_str}</b></font>",
                            center_card_style,
                        ),
                    ]
                )

            act_table = Table(act_list_data, colWidths=[65, 105, 290, 60])
            act_table.setStyle(
                TableStyle(
                    [
                        ("BACKGROUND", (0, 0), (-1, 0), BRAND_BG),
                        ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5),
                        ("TOPPADDING", (0, 0), (-1, -1), 2.5),
                        ("GRID", (0, 0), (-1, -1), 0.5, BORDER_LIGHT),
                    ]
                )
            )
            story.append(act_table)
        else:
            story.append(
                Paragraph(
                    "<i>Practice vocabulary, grammar, and simulations to log your learning milestones.</i>",
                    card_style,
                )
            )

        story.append(Spacer(1, 6))

        # 5. Teacher Tatiana's Pedagogical Guidance (Encouraging feedback, NO errors captured)
        story.append(Paragraph("Teacher Tatiana's Pedagogical Guidance", section_style))
        story.append(
            Paragraph(
                "• <b>Consistent Practice:</b> Daily practice with Teacher Tati reinforces memory connections and phonetic fluency.",
                card_style,
            )
        )
        story.append(
            Paragraph(
                "• <b>Active Recall:</b> Review your weekly flashcards and review exercises to solidify newly acquired vocabulary.",
                card_style,
            )
        )
        story.append(
            Paragraph(
                "• <b>Interactive Simulations:</b> Engage in real-world scenarios to build conversational confidence.",
                card_style,
            )
        )

        doc.build(story)
        return pdf_path
