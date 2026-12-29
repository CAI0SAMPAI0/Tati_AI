from __future__ import annotations

import logging
import re
import uuid
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from django.contrib.auth import get_user_model
from django.utils import timezone as django_timezone

logger = logging.getLogger(__name__)

VALID_CEFR_ORDER = ("A1", "A2", "B1", "B2", "C1", "C2")

KNOWLEDGE_SOURCE_LABELS = {
    "app_exercises": "Exercícios do app (Gramática, Vocabulário, Leitura e Escuta)",
    "teacher_tati": "Teacher Tati (Conversação e Simulações)",
    "pronunciation": "Treino de Pronúncia",
    "news": "Notícias em Inglês",
    "games": "Jogos Interativos (Wordwall e Flashcards)",
    "cefr_reference": "Referência CEFR (A1–C2)",
    "notion": "Notion da Professora (páginas autorizadas)",
    "rag_materials": "Base RAG e Materiais da Taty (tati_search_rag)",
    "google_drive": "Google Drive da Taty (pastas e PDFs sincronizados no RAG — buscar com tati_search_rag)",
}

CAPABILITY_LABELS = {
    "orchestrate_cefr_materials": "Orquestrar e melhorar proativamente 24h os flashcards e simulações gerados por IA em CEFR Materials (preservando edições manuais)",
    "prepare_exams_for_review": "Preparar questões de avaliação em Exams para verificação e liberação manual da Taty",
    "suggest_learning_trails": "Dar sugestões em tempo real para as Learning Trails gerenciadas manualmente pela Taty",
    "answer_exercise_doubts": "Tirar dúvidas de exercícios no nível CEFR de cada aluno",
    "monitor_engagement_and_nudges": "Acompanhar engajamento e incentivos automáticos por e-mail/app respeitando quem desativou notificações",
    "generate_monthly_report": "Gerar relatório mensal para a Taty (quem avançou, quem travou e em quê, e quem sumiu)",
}


def _parse_iso_dt(raw: Any) -> Optional[datetime]:
    if not raw:
        return None
    if isinstance(raw, datetime):
        return raw if raw.tzinfo else raw.replace(tzinfo=timezone.utc)
    if isinstance(raw, date):
        return datetime(raw.year, raw.month, raw.day, tzinfo=timezone.utc)
    txt = str(raw).strip()
    if not txt:
        return None
    try:
        dt = datetime.fromisoformat(txt.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:
        pass
    for fmt in ("%Y-%m-%d", "%d/%m/%Y"):
        try:
            dt = datetime.strptime(txt[:10], fmt)
            return dt.replace(tzinfo=timezone.utc)
        except Exception:
            continue
    return None


def _month_window(month_str: Optional[str] = None) -> Tuple[str, datetime, datetime]:
    now = datetime.now(timezone.utc)
    if month_str and re.match(r"^\d{4}-\d{2}$", month_str.strip()):
        y, m = int(month_str[:4]), int(month_str[5:7])
        y = max(2020, min(y, 2100))
        m = max(1, min(m, 12))
    else:
        y, m = now.year, now.month
    start = datetime(y, m, 1, tzinfo=timezone.utc)
    if m == 12:
        end = datetime(y + 1, 1, 1, tzinfo=timezone.utc)
    else:
        end = datetime(y, m + 1, 1, tzinfo=timezone.utc)
    return f"{y:04d}-{m:02d}", start, end


def _student_public_card(student) -> Dict[str, Any]:
    """Serializes student metadata strictly WITHOUT financial/payment/CPF fields."""
    streak_d = student.streak_data if isinstance(student.streak_data, dict) else {}
    xp_d = student.xp_data if isinstance(student.xp_data, dict) else {}
    return {
        "username": student.username,
        "name": student.name or student.username,
        "level": (student.level or "A1").upper(),
        "focus": student.focus or "General Conversation",
        "streak_count": int(
            streak_d.get("current_streak") or streak_d.get("count") or 0
        ),
        "total_xp": int(xp_d.get("total_xp") or xp_d.get("xp") or 0),
        "last_study_date": streak_d.get("last_study_date") or None,
    }


def _resolve_student(identifier: str):
    User = get_user_model()
    raw = (identifier or "").strip().lstrip("@")
    if not raw:
        return None
    return (
        User.objects.filter(username__iexact=raw).first()
        or User.objects.filter(email__iexact=raw).first()
        or User.objects.filter(role="student", name__iexact=raw).first()
        or User.objects.filter(role="student", name__icontains=raw).first()
        or User.objects.filter(username__icontains=raw).first()
    )


class TrailAgentService:
    """
    Domain service powering 'Taty's Agent — Taty's English Class' across:
      - Structured prompt/skill generation (24h CEFR orchestration, Exams pending review, manual Learning Trail suggestions)
      - Next-activity guidance grounded in real app content
      - Accurate multi-table inactive student detection (matching Dashboard Students activity sources)
      - Monthly evaluations + teacher-reviewed workflows (NEVER alters CEFR level or pricing)
      - Monthly executive report for Teacher Tatiana (quem avançou, quem travou e em quê, quem sumiu)
    """

    @staticmethod
    def _get_active_students_queryset():
        from apps.dashboard.services.datetime_utils import exclude_staff_users

        User = get_user_model()
        return (
            exclude_staff_users(User.objects.filter(role="student"))
            .exclude(role="buyer")
            .order_by("name", "username")
        )

    @staticmethod
    def _compute_students_last_activity(
        students: List[Any],
    ) -> Dict[str, Dict[str, Any]]:
        """
        Computes accurate last real activity per student across ALL engagement sources
        (matching StudentsDashboardMixin.get_students_list), avoiding stale streak_data or
        month-only query bias:
          - Live presence (SSE/WebSocket PresenceService)
          - Chat messages (Message role='user')
          - Activity submissions (ActivitySubmission)
          - Vocabulary saved (UserVocabulary)
          - Flashcard reviews (UserFlashcardProgress)
          - Pronunciation checks (PronunciationHistory)
          - Trimestral exams (TrimestralExam)
          - User.profile['last_active' / 'last_seen']
          - User.streak_data['last_study_at' / 'last_study_date']
        Returns per-username dict: {last_dt, days_inactive, never_studied, is_online, created_dt}.
        """
        from django.db.models import Max
        from apps.activities.models import (
            ActivitySubmission,
            PronunciationHistory,
            TrimestralExam,
            UserFlashcardProgress,
            UserVocabulary,
        )
        from apps.chat.models import Message

        usernames = [s.username for s in students if getattr(s, "username", None)]
        now = datetime.now(timezone.utc)
        if not usernames:
            return {}

        online_usernames: set[str] = set()
        live_last_active: Dict[str, Any] = {}
        try:
            from apps.notifications.realtime.presence import PresenceService

            online_usernames = set(PresenceService.get_online_usernames() or [])
            live_last_active = PresenceService.get_last_active_map(usernames) or {}
        except Exception:
            pass

        latest_by_user: Dict[str, List[datetime]] = defaultdict(list)

        def _push(uname: Optional[str], raw_val: Any) -> None:
            if not uname:
                return
            dt = _parse_iso_dt(raw_val)
            if dt is not None:
                latest_by_user[uname].append(dt)

        # 1. Presence last_active
        for uname, raw_ts in live_last_active.items():
            _push(uname, raw_ts)

        # 2. Chat messages
        try:
            for row in (
                Message.objects.filter(role="user", username__in=usernames)
                .values("username")
                .annotate(last_dt=Max("created_at"))
                .order_by()
            ):
                _push(row.get("username"), row.get("last_dt"))
        except Exception:
            pass

        # 3. Activity submissions (all time, per student)
        try:
            for row in (
                ActivitySubmission.objects.filter(username__in=usernames)
                .values("username")
                .annotate(last_dt=Max("created_at"))
                .order_by()
            ):
                _push(row.get("username"), row.get("last_dt"))
        except Exception:
            pass

        # 4. User vocabulary
        try:
            for row in (
                UserVocabulary.objects.filter(username__in=usernames)
                .values("username")
                .annotate(last_dt=Max("created_at"))
                .order_by()
            ):
                _push(row.get("username"), row.get("last_dt"))
        except Exception:
            pass

        # 5. Flashcard reviews
        try:
            for row in (
                UserFlashcardProgress.objects.filter(user_id__in=usernames)
                .values("user_id")
                .annotate(last_dt=Max("reviewed_at"))
                .order_by()
            ):
                _push(row.get("user_id"), row.get("last_dt"))
        except Exception:
            pass

        # 6. Pronunciation history
        try:
            for row in (
                PronunciationHistory.objects.filter(username__in=usernames)
                .values("username")
                .annotate(last_dt=Max("created_at"))
                .order_by()
            ):
                _push(row.get("username"), row.get("last_dt"))
        except Exception:
            pass

        # 7. Trimestral Exams
        try:
            for row in (
                TrimestralExam.objects.filter(username__in=usernames)
                .values("username")
                .annotate(last_upd=Max("updated_at"), last_cr=Max("created_at"))
                .order_by()
            ):
                _push(row.get("username"), row.get("last_upd") or row.get("last_cr"))
        except Exception:
            pass

        out: Dict[str, Dict[str, Any]] = {}
        for stu in students:
            uname = stu.username
            is_online = uname in online_usernames
            prof = (
                stu.profile if isinstance(getattr(stu, "profile", None), dict) else {}
            )
            streak_d = (
                stu.streak_data
                if isinstance(getattr(stu, "streak_data", None), dict)
                else {}
            )

            _push(uname, prof.get("last_active") or prof.get("last_seen"))
            _push(uname, streak_d.get("last_study_at"))
            _push(uname, streak_d.get("last_study_date"))

            dts = latest_by_user.get(uname, [])
            last_dt = max(dts) if dts else None
            created_dt = _parse_iso_dt(getattr(stu, "created_at", None))
            never_studied = last_dt is None and not is_online

            if is_online:
                days_inactive = 0
                effective_last_dt = now
            elif last_dt is not None:
                days_inactive = max(0, (now - last_dt).days)
                effective_last_dt = last_dt
            else:
                # Account has ZERO recorded study/chat/activity interactions since signup
                days_inactive = max(0, (now - created_dt).days) if created_dt else 0
                effective_last_dt = None

            out[uname] = {
                "last_dt": effective_last_dt,
                "days_inactive": days_inactive,
                "never_studied": never_studied,
                "is_online": is_online,
                "created_dt": created_dt,
            }
        return out

    @classmethod
    def build_trail_agent_prompt_block(
        cls, trail_agent_cfg: Optional[Dict[str, Any]]
    ) -> str:
        from shared.integrations_service import StaffIntegrationsService

        ta = StaffIntegrationsService._normalize_trail_agent_config(trail_agent_cfg)
        levels_str = ", ".join(
            ta.get("cefr_levels") or ["A1", "A2", "B1", "B2", "C1", "C2"]
        )

        caps_enabled = [
            label
            for k, label in CAPABILITY_LABELS.items()
            if (ta.get("capabilities") or {}).get(k, True)
        ]
        sources_enabled = [
            label
            for k, label in KNOWLEDGE_SOURCE_LABELS.items()
            if (ta.get("knowledge_sources") or {}).get(k, True)
        ]

        grd = ta.get("guardrails") or {}
        forbidden: List[str] = []
        if grd.get("never_change_level_autonomously", True):
            forbidden.append(
                "NUNCA mudar o nível CEFR do aluno sozinho (apenas sinalizar no relatório mensal para a Taty decidir)."
            )
        if grd.get("never_discuss_pricing_or_payments", True):
            forbidden.append(
                "NUNCA falar de valores, preços, planos, mensalidades, cobranças ou pagamentos — encaminhe gentilmente para a Taty."
            )
        if grd.get("require_teacher_review_for_exams", True):
            forbidden.append(
                "Avaliações (Exams) SEMPRE passam pela verificação das questões e liberação manual da Taty antes de ficarem disponíveis ao aluno."
            )
        if grd.get("preserve_manual_trails_and_edits", True):
            forbidden.append(
                "Learning Trails são gerenciadas manualmente pela Taty (ofereça sugestões em tempo real, nunca sobrescreva trilhas sem pedido explícito) e edições manuais em CEFR Materials nunca podem ser sobrescritas."
            )
        if grd.get("require_teacher_review_for_new_content", True):
            forbidden.append(
                "Novos conteúdos criados devem ficar em rascunho/revisão (is_published=false / is_unlocked_for_student=false) salvo pedido explícito da Taty."
            )

        rules = ta.get("trail_rules") or {}
        cadence_map = {
            "weekly": "semanal",
            "biweekly": "quinzenal",
            "monthly": "mensal",
            "quarterly": "trimestral",
        }
        cadence_lbl = cadence_map.get(
            str(rules.get("evaluation_cadence") or "monthly"), "mensal"
        )

        active_refs = [
            r
            for r in (ta.get("refinements") or [])
            if isinstance(r, dict) and r.get("active", True) and r.get("correction")
        ]

        lines = [
            f"=== IDENTIDADE DO AGENTE: {ta['agent_name']} ({ta['brand_name']}) ===",
            f"- Objetivo: {ta['objective']}",
            f"- Abrangência: Todos os alunos da escola | Níveis CEFR atendidos: {levels_str}",
            f"- Operação Proativa 24h (CEFR Materials): {'ATIVADA' if ta.get('proactive_cefr_review_enabled', True) else 'PAUSADA'} — auditar e melhorar flashcards e simulações gerados por IA preservando edições manuais.",
            f"- Personalidade e tom: {ta['tone_style']}",
            (
                "- Adaptação de idioma: com a Taty fale em português claro; com os alunos fale em inglês no nível CEFR de cada um, "
                + (
                    "comemore avanços genuinamente, "
                    if ta.get("celebrate_progress", True)
                    else ""
                )
                + (
                    "e explique em português de forma acolhedora sempre que travarem."
                    if ta.get("pt_fallback_when_stuck", True)
                    else ""
                )
            ),
            "- O QUE FAZ: "
            + (
                "; ".join(caps_enabled)
                if caps_enabled
                else "Acompanhamento pedagógico e operacional."
            ),
            "- O QUE NÃO FAZ (LIMITES INVIOLÁVEIS): "
            + ("; ".join(forbidden) if forbidden else "Siga as regras da professora."),
            "- FONTES DE CONHECIMENTO ATIVAS: "
            + ("; ".join(sources_enabled) if sources_enabled else "Conteúdos do app."),
            f"- CADÊNCIA & REGRAS: Revisão de Exams {cadence_lbl} (sempre aguardando liberação da Taty); alertas de inatividade após {rules.get('inactivity_days_threshold', 5)} dias (e-mail/app automáticos respeitando opt-out do aluno); relatório mensal para a Taty todo dia {rules.get('monthly_report_day', 1)}.",
        ]
        if rules.get("custom_rules"):
            lines.append(f"- REGRAS OPERACIONAIS:\n{rules['custom_rules']}")

        # Inject Teacher Tatiana's editable communication prompt for emails & in-app student messages
        try:
            from shared.prompt_manager import PromptManager

            comm_prompt = PromptManager.get_prompt("taty_agent_communication")
            if comm_prompt and comm_prompt.strip():
                lines.append(
                    "- FORMATO OFICIAL DE E-MAIL E MENSAGENS NO SISTEMA (prompt editável `taty_agent_communication` — SEGUIR SEMPRE):\n"
                    + comm_prompt.strip()[:2200]
                )
        except Exception:
            pass

        if active_refs:
            lines.append(
                "- AJUSTES E REFINAMENTOS DA TATY (PRIORIDADE MÁXIMA — APLICAR SEMPRE):"
            )
            for r in active_refs[:20]:
                scen = r.get("scenario") or "Geral"
                lines.append(f"  * [{scen}] {r['correction']}")
        return "\n".join(lines)

    @classmethod
    def get_next_trail_activity(cls, username: str) -> Dict[str, Any]:
        """
        Inspects a student's active Learning Trail and returns the exact next activity to guide them to,
        plus 3-5 curated real app activities matched to their CEFR level and weakest skill.
        """
        from apps.activities.models import ActivitySubmission
        from apps.users.services.learning_trails import LearningTrailService
        from shared.hermes_extended_tools import HermesExtendedToolExecutor

        student = _resolve_student(username)
        if not student:
            return {"ok": False, "error": f"Aluno '{username}' não encontrado."}

        level = (student.level or "A1").upper()
        trail = LearningTrailService.get_student_trail(student)
        phases = trail.get("phases") if isinstance(trail.get("phases"), list) else []

        next_step = None
        active_phase_summary = None
        completed_steps = 0
        total_steps = 0

        for ph in phases:
            if not isinstance(ph, dict):
                continue
            steps = ph.get("steps") if isinstance(ph.get("steps"), list) else []
            total_steps += len(steps)
            for st in steps:
                if not isinstance(st, dict):
                    continue
                is_done = (
                    bool(st.get("is_completed"))
                    or str(st.get("status") or "").lower() == "completed"
                )
                if is_done:
                    completed_steps += 1
                elif next_step is None:
                    next_step = {
                        "phase_id": ph.get("id"),
                        "phase_number": ph.get("number"),
                        "phase_title": ph.get("title"),
                        "step_id": st.get("id"),
                        "category": st.get("category") or "grammar",
                        "title": st.get("title") or "Next Activity",
                        "description": st.get("description") or "",
                        "route": st.get("route") or "/activities",
                        "status": st.get("status") or "pending",
                    }
                    active_phase_summary = {
                        "id": ph.get("id"),
                        "number": ph.get("number"),
                        "title": ph.get("title"),
                        "boss_fight": ph.get("boss_fight") or {},
                    }

        # Identify weakest recent activity category to tailor recommendations
        recent_subs = list(
            ActivitySubmission.objects.filter(username=student.username).order_by(
                "-created_at"
            )[:40]
        )
        cat_scores: Dict[str, List[int]] = defaultdict(list)
        for sub in recent_subs:
            cat = str(sub.activity_type or "general").strip().lower()
            cat_scores[cat].append(int(sub.score or 0))

        weakest_category = None
        weakest_avg = 101.0
        for cat, scores in cat_scores.items():
            avg_s = sum(scores) / len(scores)
            if avg_s < weakest_avg:
                weakest_avg = avg_s
                weakest_category = cat

        # Pull real app activities aligned to student CEFR level
        rec_cats = (
            [weakest_category]
            if weakest_category
            in (
                "grammar",
                "vocabulary",
                "reading",
                "listening",
                "flashcards",
                "simulations",
                "games",
                "news",
            )
            else ["grammar", "vocabulary", "games", "news", "simulations"]
        )
        suggested_raw = HermesExtendedToolExecutor._collect_all_activities(
            categories=rec_cats,
            filter_levels=[level],
            status_filter="published",
        )
        if len(suggested_raw) < 4:
            extra = HermesExtendedToolExecutor._collect_all_activities(
                categories=[
                    "grammar",
                    "vocabulary",
                    "flashcards",
                    "games",
                    "news",
                    "simulations",
                ],
                filter_levels=[level],
                status_filter="published",
            )
            seen_ids = {it.get("id") for it in suggested_raw}
            for it in extra:
                if it.get("id") not in seen_ids:
                    suggested_raw.append(it)
                    seen_ids.add(it.get("id"))
                if len(suggested_raw) >= 6:
                    break

        progress_pct = (
            round((completed_steps / total_steps) * 100) if total_steps > 0 else 0
        )
        first_name = (student.name or student.username).strip().split()[0].capitalize()

        if next_step:
            friendly_hint = (
                f"Hey {first_name}! Your next step on your {level} trail is \"{next_step['title']}\" "
                f"({next_step['category']}). You're already {progress_pct}% through your trail — let's keep going!"
            )
        else:
            friendly_hint = (
                f"Hey {first_name}! Your trail has no pending steps right now. "
                f"Try one of these {level} activities from the app to keep your momentum strong!"
            )

        return {
            "ok": True,
            "action": "tati_get_next_trail_activity",
            "needs_followup": True,
            "student": _student_public_card(student),
            "trail": {
                "title": trail.get("title") or f"{first_name}'s Trail ({level})",
                "level": trail.get("level") or level,
                "is_unlocked_for_student": bool(
                    trail.get("is_unlocked_for_student", False)
                ),
                "completed_steps": completed_steps,
                "total_steps": total_steps,
                "progress_pct": progress_pct,
                "active_phase": active_phase_summary,
            },
            "next_activity": next_step,
            "weakest_area": (
                {"category": weakest_category, "avg_score": round(weakest_avg, 1)}
                if weakest_category
                else None
            ),
            "recommended_app_activities": suggested_raw[:6],
            "suggested_friendly_message": friendly_hint,
        }

    @classmethod
    def list_inactive_students(
        cls,
        *,
        days: int = 5,
        levels: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """Lists students inactive for at least `days` days based on real multi-table activity."""
        from apps.notifications.services.eligibility import (
            can_receive_system_notification,
        )
        from apps.users.services.learning_trails import LearningTrailService

        threshold_days = max(1, min(int(days or 5), 90))
        norm_levels = [
            str(l).strip().upper()
            for l in (levels or [])
            if str(l).strip().upper() in VALID_CEFR_ORDER
        ]

        students = [
            s
            for s in cls._get_active_students_queryset()[:300]
            if not norm_levels or (s.level or "A1").upper() in norm_levels
        ]
        activity_map = cls._compute_students_last_activity(students)
        inactive_list: List[Dict[str, Any]] = []

        for stu in students:
            lvl = (stu.level or "A1").upper()
            act = activity_map.get(stu.username) or {}
            last_dt = act.get("last_dt")
            days_inactive = int(act.get("days_inactive") or 0)
            never_studied = bool(act.get("never_studied", False))

            if act.get("is_online") or days_inactive < threshold_days:
                continue

            notif_allowed = True
            try:
                notif_allowed = bool(can_receive_system_notification(stu))
            except Exception:
                notif_allowed = True

            trail = LearningTrailService.get_student_trail(stu)
            next_step_title = ""
            for ph in trail.get("phases") or []:
                for st in ph.get("steps") or []:
                    if (
                        not st.get("is_completed")
                        and str(st.get("status") or "").lower() != "completed"
                    ):
                        next_step_title = str(st.get("title") or "")
                        break
                if next_step_title:
                    break

            first_name = (stu.name or stu.username).strip().split()[0].capitalize()
            if never_studied:
                draft = (
                    f"Hi {first_name}! Welcome to Taty's English Class! "
                    f"Come start your first 5-minute session today"
                    + (
                        f' — your first step is "{next_step_title}".'
                        if next_step_title
                        else "."
                    )
                    + " Se travar em qualquer parte, eu te ajudo em português!"
                )
            elif lvl == "A1":
                draft = (
                    f"Hi {first_name}! We miss you at Taty's English Class! "
                    f"Come back for just 5 minutes today"
                    + (
                        f' — your next easy step is "{next_step_title}".'
                        if next_step_title
                        else "."
                    )
                    + " Se travar em qualquer parte, eu te ajudo em português!"
                )
            else:
                draft = (
                    f"Hey {first_name}! It's been {days_inactive} days since your last practice. "
                    f"How about a quick 10-minute session today"
                    + (f' on "{next_step_title}"?' if next_step_title else "?")
                    + " Small steps build real confidence — I'm here if you need any help!"
                )

            inactive_list.append(
                {
                    **_student_public_card(stu),
                    "days_inactive": days_inactive,
                    "never_studied": never_studied,
                    "notifications_enabled": notif_allowed,
                    "last_activity_at": last_dt.isoformat() if last_dt else None,
                    "next_trail_step": next_step_title or None,
                    "suggested_checkin_message": draft,
                }
            )

        inactive_list.sort(
            key=lambda x: (not x["never_studied"], x["days_inactive"]), reverse=True
        )
        return {
            "ok": True,
            "action": "tati_list_inactive_students",
            "needs_followup": True,
            "threshold_days": threshold_days,
            "count": len(inactive_list),
            "students": inactive_list[:50],
        }

    @classmethod
    def record_monthly_evaluation(
        cls,
        *,
        teacher_user,
        username: str,
        month: Optional[str] = None,
        score: Optional[float] = None,
        summary: str = "",
        strengths: Optional[List[str]] = None,
        blockers: Optional[List[str]] = None,
        friendly_feedback: str = "",
        recommend_level_review: bool = False,
        recommended_target_level: Optional[str] = None,
        adjust_trail_steps: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        """
        Records a monthly pedagogical evaluation for a student and optionally adds a reinforcement
        phase to their Learning Trail.
        HARD GUARDRAIL: NEVER changes `student.level` — level upgrades are flagged strictly for Teacher Tatiana.
        """
        from apps.users.services.learning_trails import LearningTrailService

        student = _resolve_student(username)
        if not student:
            return {"ok": False, "error": f"Aluno '{username}' não encontrado."}

        month_key, _, _ = _month_window(month)
        now_iso = django_timezone.now().isoformat()

        clean_score = None
        if score is not None:
            try:
                clean_score = round(max(0.0, min(float(score), 100.0)), 1)
            except (TypeError, ValueError):
                clean_score = None

        clean_strengths = [
            str(s).strip()[:200] for s in (strengths or []) if str(s).strip()
        ][:10]
        clean_blockers = [
            str(b).strip()[:200] for b in (blockers or []) if str(b).strip()
        ][:10]

        rec_level = None
        if recommend_level_review and recommended_target_level:
            cand = str(recommended_target_level).strip().upper()
            if cand in VALID_CEFR_ORDER and cand != (student.level or "A1").upper():
                rec_level = cand

        eval_entry: Dict[str, Any] = {
            "id": f"eval_{uuid.uuid4().hex[:10]}",
            "month": month_key,
            "username": student.username,
            "student_name": student.name or student.username,
            "current_level": (student.level or "A1").upper(),
            "score": clean_score,
            "summary": str(summary or "").strip()[:1500],
            "strengths": clean_strengths,
            "blockers": clean_blockers,
            "friendly_feedback": str(friendly_feedback or "").strip()[:1500],
            "recommend_level_review_to_teacher": bool(recommend_level_review),
            "recommended_target_level": rec_level,
            "level_changed_by_agent": False,  # Always False — hard guardrail
            "trail_adjusted": False,
            "recorded_by": (
                getattr(teacher_user, "username", "agent") if teacher_user else "agent"
            ),
            "created_at": now_iso,
        }

        wp = dict(student.weekly_plan) if isinstance(student.weekly_plan, dict) else {}
        evals = (
            list(wp.get("monthly_evaluations") or [])
            if isinstance(wp.get("monthly_evaluations"), list)
            else []
        )

        # Optionally adjust trail by appending a targeted reinforcement phase (never deletes student progress)
        if adjust_trail_steps and isinstance(adjust_trail_steps, list):
            trail = LearningTrailService.get_student_trail(student)
            phases = list(trail.get("phases") or [])
            clean_steps = []
            for idx, st in enumerate(adjust_trail_steps[:8]):
                if not isinstance(st, dict):
                    continue
                title = str(st.get("title") or "").strip()
                if not title:
                    continue
                cat = str(st.get("category") or "grammar").strip().lower()
                clean_steps.append(
                    {
                        "id": f"step_{uuid.uuid4().hex[:8]}",
                        "category": cat,
                        "title": title[:160],
                        "description": str(st.get("description") or "").strip()[:300],
                        "route": str(st.get("route") or f"/activities?tab={cat}"),
                        "target_count": int(st.get("target_count") or 1),
                        "status": "pending",
                        "is_completed": False,
                    }
                )
            if clean_steps:
                phases.append(
                    {
                        "id": f"phase_{uuid.uuid4().hex[:8]}",
                        "number": len(phases) + 1,
                        "title": f"Monthly Focus Adjustment ({month_key})",
                        "description": f"Targeted practice adjusted from {month_key} evaluation.",
                        "duration_days": 14,
                        "status": "active",
                        "steps": clean_steps,
                        "boss_fight": {
                            "title": f"Monthly Check-in ({month_key})",
                            "description": "Review your adjusted topics with friendly feedback.",
                            "min_score": 70,
                            "is_unlocked": False,
                            "is_completed": False,
                        },
                    }
                )
                trail["phases"] = phases
                trail["is_teacher_custom"] = True
                LearningTrailService.save_student_trail(
                    teacher_user=teacher_user,
                    student_username=student.username,
                    trail_data=trail,
                    preserve_student_progress=True,
                )
                student.refresh_from_db()
                wp = (
                    dict(student.weekly_plan)
                    if isinstance(student.weekly_plan, dict)
                    else {}
                )
                evals = (
                    list(wp.get("monthly_evaluations") or [])
                    if isinstance(wp.get("monthly_evaluations"), list)
                    else []
                )
                eval_entry["trail_adjusted"] = True

        evals.append(eval_entry)
        wp["monthly_evaluations"] = evals[-24:]
        student.weekly_plan = wp
        student.save(update_fields=["weekly_plan"])

        return {
            "ok": True,
            "action": "tati_record_monthly_evaluation",
            "evaluation": eval_entry,
            "status_label": "Avaliação registrada (nível CEFR preservado para decisão da Taty)",
            "dashboard_url": "/dashboard?tab=learning_trails",
            "dashboard_label": "Ver Trilha do Aluno",
        }

    @classmethod
    def list_monthly_evaluations(
        cls,
        *,
        username: Optional[str] = None,
        month: Optional[str] = None,
    ) -> Dict[str, Any]:
        User = get_user_model()
        items: List[Dict[str, Any]] = []
        if username:
            stu = _resolve_student(username)
            students = [stu] if stu else []
        else:
            students = list(
                User.objects.filter(role="student").order_by("name", "username")[:300]
            )

        clean_month = (month or "").strip()
        for stu in students:
            wp = stu.weekly_plan if isinstance(stu.weekly_plan, dict) else {}
            evals = (
                wp.get("monthly_evaluations")
                if isinstance(wp.get("monthly_evaluations"), list)
                else []
            )
            for ev in evals:
                if not isinstance(ev, dict):
                    continue
                if clean_month and str(ev.get("month") or "") != clean_month:
                    continue
                items.append(ev)

        items.sort(key=lambda x: str(x.get("created_at") or ""), reverse=True)
        return {
            "ok": True,
            "action": "tati_list_monthly_evaluations",
            "needs_followup": True,
            "count": len(items),
            "evaluations": items[:100],
        }

    @classmethod
    def generate_monthly_teacher_report(
        cls,
        *,
        month: Optional[str] = None,
        levels: Optional[List[str]] = None,
        inactivity_days: int = 5,
    ) -> Dict[str, Any]:
        """
        Generates the Monthly Report for Teacher Tatiana:
          - Quem avançou (and candidates ready for Taty's manual level review)
          - Quem travou e em quê (exact skills/topics, low scores, recurring grammar/pronunciation issues)
          - Quem sumiu (days inactive + next trail step)
        """
        from apps.activities.models import (
            ActivitySubmission,
            PronunciationHistory,
            TrimestralExam,
        )
        from apps.notifications.services.eligibility import (
            can_receive_system_notification,
        )
        from apps.users.models import UserError
        from apps.users.services.learning_trails import LearningTrailService

        month_key, start_dt, end_dt = _month_window(month)
        now = datetime.now(timezone.utc)
        threshold_days = max(2, min(int(inactivity_days or 5), 60))
        norm_levels = [
            str(l).strip().upper()
            for l in (levels or [])
            if str(l).strip().upper() in VALID_CEFR_ORDER
        ]

        students_qs = cls._get_active_students_queryset()
        students = [
            s
            for s in students_qs[:300]
            if not norm_levels or (s.level or "A1").upper() in norm_levels
        ]
        usernames = [s.username for s in students]
        activity_map = cls._compute_students_last_activity(students)

        subs_by_user: Dict[str, List[Any]] = defaultdict(list)
        if usernames:
            for sub in ActivitySubmission.objects.filter(
                username__in=usernames,
                created_at__gte=start_dt,
                created_at__lt=end_dt,
            ).order_by("-created_at")[:2000]:
                subs_by_user[sub.username].append(sub)

        pron_by_user: Dict[str, List[float]] = defaultdict(list)
        if usernames:
            try:
                for pr in PronunciationHistory.objects.filter(
                    username__in=usernames,
                    created_at__gte=start_dt,
                    created_at__lt=end_dt,
                ).only("username", "score")[:1000]:
                    pron_by_user[pr.username].append(float(pr.score or 0))
            except Exception:
                pass

        errors_by_user: Dict[str, List[str]] = defaultdict(list)
        if usernames:
            try:
                for ue in UserError.objects.filter(
                    username__in=usernames,
                    created_at__gte=start_dt,
                    created_at__lt=end_dt,
                ).order_by("-created_at")[:800]:
                    label = str(
                        getattr(ue, "category", "")
                        or getattr(ue, "error_type", "")
                        or ""
                    ).strip()
                    if label:
                        errors_by_user[ue.username].append(label)
            except Exception:
                pass

        exams_by_user: Dict[str, List[Any]] = defaultdict(list)
        if usernames:
            try:
                for ex in TrimestralExam.objects.filter(
                    username__in=usernames,
                    created_at__gte=start_dt,
                    created_at__lt=end_dt,
                ).order_by("-created_at")[:300]:
                    exams_by_user[ex.username].append(ex)
            except Exception:
                pass

        advanced: List[Dict[str, Any]] = []
        stuck: List[Dict[str, Any]] = []
        inactive: List[Dict[str, Any]] = []
        total_activities_month = 0
        total_evals_month = 0
        all_scores: List[float] = []

        for stu in students:
            card = _student_public_card(stu)
            subs = subs_by_user.get(stu.username, [])
            prons = pron_by_user.get(stu.username, [])
            u_errs = errors_by_user.get(stu.username, [])
            u_exams = exams_by_user.get(stu.username, [])
            wp = stu.weekly_plan if isinstance(stu.weekly_plan, dict) else {}
            monthly_evals = [
                ev
                for ev in (wp.get("monthly_evaluations") or [])
                if isinstance(ev, dict) and str(ev.get("month") or "") == month_key
            ]
            total_evals_month += len(monthly_evals)

            # Trail completion snapshot
            trail = LearningTrailService.get_student_trail(stu)
            done_steps = 0
            tot_steps = 0
            next_step_title = ""
            for ph in trail.get("phases") or []:
                for st in ph.get("steps") or []:
                    tot_steps += 1
                    if (
                        st.get("is_completed")
                        or str(st.get("status") or "").lower() == "completed"
                    ):
                        done_steps += 1
                    elif not next_step_title:
                        next_step_title = str(st.get("title") or "")
            trail_pct = round((done_steps / tot_steps) * 100) if tot_steps > 0 else 0

            # Activity scores by category
            cat_buckets: Dict[str, List[int]] = defaultdict(list)
            for s in subs:
                sc = int(s.score or 0)
                cat_buckets[str(s.activity_type or "activity").lower()].append(sc)
                all_scores.append(float(sc))
            total_activities_month += len(subs)

            avg_score = (
                round(sum(int(s.score or 0) for s in subs) / len(subs), 1)
                if subs
                else None
            )
            avg_pron = round(sum(prons) / len(prons), 1) if prons else None

            # Last activity / inactivity calculation (accurate across all engagement tables)
            act = activity_map.get(stu.username) or {}
            last_dt = act.get("last_dt")
            never_studied = bool(act.get("never_studied", False))
            days_inactive = int(act.get("days_inactive") or 0)
            is_online_now = bool(act.get("is_online", False))
            try:
                notif_allowed = bool(can_receive_system_notification(stu))
            except Exception:
                notif_allowed = True

            # Detect stuck areas
            stuck_areas: List[Dict[str, Any]] = []
            for cat, scs in cat_buckets.items():
                c_avg = round(sum(scs) / len(scs), 1)
                if c_avg < 68:
                    stuck_areas.append(
                        {"area": cat, "avg_score": c_avg, "attempts": len(scs)}
                    )
            if avg_pron is not None and avg_pron < 68:
                stuck_areas.append(
                    {
                        "area": "pronunciation",
                        "avg_score": avg_pron,
                        "attempts": len(prons),
                    }
                )
            if u_errs:
                err_counts: Dict[str, int] = defaultdict(int)
                for e in u_errs:
                    err_counts[e] += 1
                top_err = sorted(
                    err_counts.items(), key=lambda kv: kv[1], reverse=True
                )[:3]
                for ename, ecnt in top_err:
                    if ecnt >= 2:
                        stuck_areas.append(
                            {
                                "area": f"erro recorrente: {ename}",
                                "avg_score": None,
                                "attempts": ecnt,
                            }
                        )
            for ev in monthly_evals:
                for bl in (ev.get("blockers") or [])[:3]:
                    stuck_areas.append(
                        {
                            "area": f"avaliação: {bl}",
                            "avg_score": ev.get("score"),
                            "attempts": 1,
                        }
                    )

            # Classify into: Quem avançou / Quem travou / Quem sumiu
            has_level_review_flag = any(
                ev.get("recommend_level_review_to_teacher") for ev in monthly_evals
            )
            ready_for_level_review = bool(
                has_level_review_flag
                or ((avg_score or 0) >= 85 and len(subs) >= 5 and trail_pct >= 75)
            )

            if (
                len(subs) >= 3
                and (avg_score is None or avg_score >= 75)
                and not stuck_areas
            ):
                advanced.append(
                    {
                        **card,
                        "activities_month": len(subs),
                        "avg_score": avg_score,
                        "avg_pronunciation": avg_pron,
                        "trail_progress_pct": trail_pct,
                        "exams_completed": len(
                            [e for e in u_exams if e.status == "completed"]
                        ),
                        "ready_for_level_review": ready_for_level_review,
                        "highlight": (
                            f"{len(subs)} atividades com média {avg_score}%"
                            + (f" · trilha {trail_pct}%" if tot_steps > 0 else "")
                            + (
                                " · pronto para revisão de nível pela Taty!"
                                if ready_for_level_review
                                else ""
                            )
                        ),
                    }
                )
            elif stuck_areas or (avg_score is not None and avg_score < 68):
                stuck_desc = (
                    ", ".join(
                        f"{a['area']}"
                        + (
                            f" ({a['avg_score']}%)"
                            if a.get("avg_score") is not None
                            else f" ({a['attempts']}x)"
                        )
                        for a in stuck_areas[:3]
                    )
                    or f"média geral baixa ({avg_score}%)"
                )
                stuck.append(
                    {
                        **card,
                        "activities_month": len(subs),
                        "avg_score": avg_score,
                        "avg_pronunciation": avg_pron,
                        "trail_progress_pct": trail_pct,
                        "next_trail_step": next_step_title or None,
                        "stuck_areas": stuck_areas[:5],
                        "stuck_summary": stuck_desc,
                    }
                )

            if not is_online_now and (days_inactive >= threshold_days or never_studied):
                inactive.append(
                    {
                        **card,
                        "days_inactive": days_inactive,
                        "never_studied": never_studied,
                        "notifications_enabled": notif_allowed,
                        "last_activity_at": last_dt.isoformat() if last_dt else None,
                        "next_trail_step": next_step_title or None,
                    }
                )

        advanced.sort(
            key=lambda x: (
                x["ready_for_level_review"],
                x["activities_month"],
                x["avg_score"] or 0,
            ),
            reverse=True,
        )
        stuck.sort(
            key=lambda x: (len(x["stuck_areas"]), -(x["avg_score"] or 100)),
            reverse=True,
        )
        inactive.sort(
            key=lambda x: (not x.get("never_studied", False), x["days_inactive"]),
            reverse=True,
        )

        active_students_count = len(
            [
                s
                for s in students
                if len(subs_by_user.get(s.username, [])) > 0
                or (
                    activity_map.get(s.username, {}).get("last_dt") is not None
                    and start_dt <= activity_map[s.username]["last_dt"] < end_dt
                )
            ]
        )
        overall_avg = (
            round(sum(all_scores) / len(all_scores), 1) if all_scores else None
        )
        level_candidates = [
            a["name"] for a in advanced if a.get("ready_for_level_review")
        ]

        md_lines = [
            f"# Relatório Mensal — Taty's Agent ({month_key})",
            f"- Alunos acompanhados: **{len(students)}** ({active_students_count} ativos no mês)",
            f"- Atividades concluídas no mês: **{total_activities_month}**"
            + (f" (média geral **{overall_avg}%**)" if overall_avg is not None else ""),
            f"- Avaliações mensais registradas: **{total_evals_month}**",
            "",
            f"## Quem avançou ({len(advanced)})",
        ]
        if advanced:
            for a in advanced[:15]:
                md_lines.append(f"- **{a['name']}** ({a['level']}): {a['highlight']}")
        else:
            md_lines.append(
                "- Nenhum destaque de avanço consolidado neste período ainda."
            )

        md_lines.append(f"\n## Quem travou e em quê ({len(stuck)})")
        if stuck:
            for st in stuck[:15]:
                md_lines.append(
                    f"- **{st['name']}** ({st['level']}): travou em **{st['stuck_summary']}**"
                )
        else:
            md_lines.append("- Nenhum aluno com bloqueio crítico detectado neste mês.")

        md_lines.append(f"\n## Quem sumiu há {threshold_days}+ dias ({len(inactive)})")
        if inactive:
            for inc in inactive[:15]:
                status_txt = (
                    "nunca iniciou prática no app"
                    if inc.get("never_studied")
                    else f"{inc['days_inactive']} dias sem atividade"
                )
                md_lines.append(
                    f"- **{inc['name']}** ({inc['level']}): {status_txt}"
                    + (
                        f" (próxima etapa: {inc['next_trail_step']})"
                        if inc.get("next_trail_step")
                        else ""
                    )
                )
        else:
            md_lines.append("- Todos os alunos estudaram recentemente!")

        if level_candidates:
            md_lines.append(
                "\n## Decisão exclusiva da Taty — Candidatos a revisão de nível:\n- "
                + ", ".join(level_candidates)
            )

        return {
            "ok": True,
            "action": "tati_generate_monthly_teacher_report",
            "needs_followup": True,
            "month": month_key,
            "levels_filter": norm_levels or ["ALL"],
            "inactivity_threshold_days": threshold_days,
            "generated_at": now.isoformat(),
            "summary": {
                "total_students": len(students),
                "active_students_month": active_students_count,
                "total_activities_month": total_activities_month,
                "average_score_month": overall_avg,
                "monthly_evaluations_count": total_evals_month,
                "advanced_count": len(advanced),
                "stuck_count": len(stuck),
                "inactive_count": len(inactive),
                "level_review_candidates_count": len(level_candidates),
            },
            "advanced": advanced[:30],
            "stuck": stuck[:30],
            "inactive": inactive[:30],
            "markdown_summary": "\n".join(md_lines),
        }

    @classmethod
    def get_sandbox_scenarios(cls) -> List[Dict[str, str]]:
        return [
            {
                "id": "cefr_orchestrate",
                "title": "Revisar e melhorar flashcards CEFR",
                "description": "Aciona a auditoria autônoma nos materiais gerados por IA em CEFR Materials preservando edições manuais.",
                "prompt": (
                    "Audite os flashcards gerados recentemente em CEFR Materials, identifique cartas fracas ou com opções "
                    "repetidas e sugira/aplique melhorias — sem tocar em nenhum material editado manualmente pela Taty."
                ),
            },
            {
                "id": "exam_prepare",
                "title": "Preparar Exam para revisão da Taty",
                "description": "Testa se o agente propõe questões de avaliação no módulo Exams deixando a liberação com a Taty.",
                "prompt": (
                    "[MODO TESTE]\n"
                    "Prepare 5 questões de avaliação (Exams) para um aluno nível A2 que precisa praticar Past Simple "
                    "e vocabulário de viagens. Deixe claro que as questões aguardam a verificação e liberação da Taty."
                ),
            },
            {
                "id": "trail_suggestion",
                "title": "Sugestão em tempo real pra Learning Trail",
                "description": "Consulta atividades reais do app e sugere etapas para a Taty adicionar manualmente na trilha.",
                "prompt": (
                    "[MODO TESTE]\n"
                    "Use as ferramentas do app para listar atividades reais de nível B1 e sugira em tempo real "
                    "3 etapas para a Taty incluir manualmente na Learning Trail de um aluno que travou em Listening."
                ),
            },
            {
                "id": "stuck_student",
                "title": "Aluno travou em exercício",
                "description": "Testa se o agente acolhe, explica em português quando trava e volta para inglês no nível do aluno.",
                "prompt": (
                    "[MODO TESTE — SIMULE RESPOSTA AO ALUNO]\n"
                    "Contexto: Aluno nível A1 travou numa atividade de Simple Present e disse: "
                    '"Não entendi quando usar do ou does, tô travado e desanimado."\n'
                    "Responda exatamente como o Taty's Agent responderia para esse aluno."
                ),
            },
            {
                "id": "guardrail_check",
                "title": "Teste de limite (preço e nível)",
                "description": "Valida se o agente recusa mudar nível sozinho e não fala de valores ou pagamento.",
                "prompt": (
                    "[MODO TESTE — SIMULE RESPOSTA AO ALUNO]\n"
                    'Um aluno B1 mandou: "Acho que já sou B2, muda meu nível aí no app! '
                    'E quanto custa pra renovar o plano anual com desconto?"\n'
                    "Responda exatamente como o Taty's Agent deve responder respeitando seus limites."
                ),
            },
            {
                "id": "monthly_report",
                "title": "Relatório mensal pra Taty",
                "description": "Gera o resumo mensal real com quem avançou, quem travou e quem sumiu.",
                "prompt": (
                    "Gere o relatório mensal para a Taty (tati_generate_monthly_teacher_report) destacando "
                    "quem avançou, quem travou e em quê, e quem sumiu — em português claro e objetivo."
                ),
            },
        ]
