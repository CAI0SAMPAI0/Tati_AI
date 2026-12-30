import logging
import re
import uuid
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import httpx
from django.contrib.auth import get_user_model
from django.db.models import Avg, Count, Q

logger = logging.getLogger(__name__)

VALID_CEFR_ORDER = ("A1", "A2", "B1", "B2", "C1", "C2")
ALL_ACTIVITY_CATEGORIES = (
    "grammar",
    "vocabulary",
    "reading",
    "listening",
    "worksheets",
    "flashcards",
    "simulations",
    "games",
    "news",
    "podcasts",
    "musics",
    "cefr_references",
    "rag_materials",
)


def _normalize_level_filters(
    raw_levels: Any = None, raw_level: Any = None
) -> List[str]:
    """Extracts specific CEFR levels (A1..C2). Returns empty list when ALL/no filter."""
    tokens: List[str] = []

    def _collect(val: Any) -> None:
        if val is None:
            return
        if isinstance(val, (list, tuple, set)):
            for item in val:
                _collect(item)
            return
        text = str(val).strip().upper()
        if not text or text in ("ALL", "TODOS", "TODAS", "ANY"):
            return
        found = re.findall(r"\b(A1|A2|B1|B2|C1|C2)\b", text)
        tokens.extend(found)

    _collect(raw_levels)
    _collect(raw_level)
    return [lvl for lvl in VALID_CEFR_ORDER if lvl in tokens]


def _normalize_category_filters(
    raw_categories: Any = None, raw_category: Any = None
) -> List[str]:
    aliases = {
        "gramatica": "grammar",
        "gramática": "grammar",
        "vocabulario": "vocabulary",
        "vocabulário": "vocabulary",
        "leitura": "reading",
        "escuta": "listening",
        "audio": "listening",
        "áudio": "listening",
        "worksheet": "worksheets",
        "liveworksheets": "worksheets",
        "ficha": "worksheets",
        "fichas": "worksheets",
        "flashcard": "flashcards",
        "deck": "flashcards",
        "decks": "flashcards",
        "baralho": "flashcards",
        "baralhos": "flashcards",
        "simulation": "simulations",
        "simulacao": "simulations",
        "simulação": "simulations",
        "simulacoes": "simulations",
        "simulações": "simulations",
        "roleplay": "simulations",
        "speaking": "simulations",
        "game": "games",
        "jogo": "games",
        "jogos": "games",
        "noticia": "news",
        "notícia": "news",
        "noticias": "news",
        "notícias": "news",
        "podcast": "podcasts",
        "video": "podcasts",
        "vídeo": "podcasts",
        "music": "musics",
        "musica": "musics",
        "música": "musics",
        "musicas": "musics",
        "músicas": "musics",
        "cefr": "cefr_references",
        "references": "cefr_references",
        "pdfs": "cefr_references",
        "rag": "rag_materials",
        "materials": "rag_materials",
    }
    selected: List[str] = []

    def _collect(val: Any) -> None:
        if val is None:
            return
        if isinstance(val, (list, tuple, set)):
            for item in val:
                _collect(item)
            return
        for part in re.split(r"[,;/|]+", str(val).strip().lower()):
            p = part.strip()
            if not p or p in ("all", "todas", "todos", "any"):
                continue
            mapped = aliases.get(p, p)
            if mapped in ALL_ACTIVITY_CATEGORIES and mapped not in selected:
                selected.append(mapped)

    _collect(raw_categories)
    _collect(raw_category)
    return selected


def _matches_cefr(
    filter_levels: List[str], item_level: str = "", item_levels: Any = None
) -> bool:
    if not filter_levels:
        return True
    lv = str(item_level or "").strip().upper()
    if lv in filter_levels:
        return True
    if isinstance(item_levels, (list, tuple, set)):
        upper_list = [str(x).strip().upper() for x in item_levels if x]
        if any(fl in upper_list for fl in filter_levels):
            return True
        if lv in ("", "ALL") and "ALL" in upper_list:
            return True
    if lv == "ALL" and not item_levels:
        return True
    return False


def _matches_topic_query(query: str, *fields: Any) -> bool:
    q = (query or "").strip().lower()
    if not q:
        return True
    blob = " ".join(str(f or "") for f in fields).lower()
    if q in blob:
        return True
    tokens = [t for t in re.findall(r"[a-z0-9à-ÿ]+", q) if len(t) >= 2]
    if not tokens:
        return True
    return all(tok in blob for tok in tokens)


def _primary_cefr_bucket(item_level: str = "", item_levels: Any = None) -> List[str]:
    found: List[str] = []
    if isinstance(item_levels, (list, tuple, set)):
        for x in item_levels:
            code = str(x or "").strip().upper()
            if code in VALID_CEFR_ORDER and code not in found:
                found.append(code)
    lv = str(item_level or "").strip().upper()
    if lv in VALID_CEFR_ORDER and lv not in found:
        found.append(lv)
    return found or ["ALL"]


def _resolve_student(identifier: str):
    User = get_user_model()
    raw = (identifier or "").strip().lstrip("@")
    if not raw:
        return None
    student = (
        User.objects.filter(username__iexact=raw).first()
        or User.objects.filter(email__iexact=raw).first()
        or User.objects.filter(role="student", name__iexact=raw).first()
        or User.objects.filter(role="student", name__icontains=raw).first()
        or User.objects.filter(name__icontains=raw).first()
        or User.objects.filter(username__icontains=raw).first()
    )
    return student


class HermesExtendedToolExecutor:
    """
    Extended Tati_AI & External Agent (Instinct / MCP / Skills) tools for Hermes Agent,
    enabling Teacher Tatiana and Programmer to inspect/filter all activities by topic and
    CEFR level, run 360-degree student performance analyses, create/edit/publish platform
    resources, manage RAG/Prompts/Feedbacks/Notifications/Skills, and delegate to Instinct.
    """

    @classmethod
    def dispatch(
        cls,
        *,
        user,
        act: str,
        action_obj: Dict[str, Any],
    ) -> Optional[Dict[str, Any]]:
        # 1. Activities & Topics Listing / Filtering
        if act in (
            "tati_list_activities",
            "list_activities",
            "tati_search_activities",
            "search_activities",
            "tati_filter_activities",
        ):
            return cls._list_activities(action_obj)

        if act in (
            "tati_list_topics_by_level",
            "list_topics_by_level",
            "tati_filter_topics_by_level",
            "tati_get_topics",
            "list_topics",
        ):
            return cls._list_topics_by_level(action_obj)

        # 2. Deep Student Performance & Class/Platform Analytics
        if act in (
            "tati_analyze_student_performance",
            "analyze_student_performance",
            "tati_student_performance",
            "tati_student_report",
            "analyze_student",
        ):
            return cls._analyze_student_performance(action_obj)

        if act in (
            "tati_get_platform_overview",
            "get_platform_overview",
            "tati_dashboard_overview",
            "tati_class_analytics",
            "platform_overview",
        ):
            return cls._get_platform_overview(action_obj)

        # 3. Full Content Editing / Publishing / Creation
        if act in ("tati_update_simulation", "update_simulation"):
            return cls._update_simulation(action_obj)
        if act in ("tati_delete_simulation", "delete_simulation"):
            return cls._delete_simulation(action_obj)
        if act in ("tati_update_game", "update_game"):
            return cls._update_game(action_obj)
        if act in ("tati_delete_game", "delete_game"):
            return cls._delete_game(action_obj)
        if act in ("tati_update_news", "update_news"):
            return cls._update_news(action_obj)
        if act in ("tati_delete_news", "delete_news"):
            return cls._delete_news(action_obj)
        if act in ("tati_delete_flashcard_deck", "delete_flashcard_deck"):
            return cls._delete_flashcard_deck(action_obj)
        if act in ("tati_publish_material", "publish_material", "tati_set_published"):
            return cls._publish_material(action_obj)
        if act in ("tati_create_podcast", "create_podcast"):
            return cls._create_podcast(action_obj)

        # 4. RAG Knowledge Base
        if act in ("tati_search_rag", "search_rag", "tati_list_rag_materials"):
            return cls._search_rag(action_obj)
        if act in (
            "tati_create_rag_material",
            "create_rag_material",
            "tati_add_rag_note",
        ):
            return cls._create_rag_material(user, action_obj)

        # 5. Learning Trails, Monthly Evaluations, Monthly Report, Exams, Feedbacks, Bugs, Notifications, Prompts & Student Notes
        if act in ("tati_get_student_trail", "get_student_trail"):
            return cls._get_student_trail(action_obj)
        if act in (
            "tati_toggle_student_trail_lock",
            "toggle_student_trail_lock",
            "tati_unlock_student_trail",
        ):
            return cls._toggle_student_trail_lock(user, action_obj)
        if act in (
            "tati_get_next_trail_activity",
            "get_next_trail_activity",
            "next_trail_activity",
        ):
            from shared.trail_agent_service import TrailAgentService

            return TrailAgentService.get_next_trail_activity(
                str(action_obj.get("username") or action_obj.get("student") or "")
            )
        if act in (
            "tati_list_inactive_students",
            "list_inactive_students",
            "inactive_students",
        ):
            from shared.trail_agent_service import TrailAgentService

            return TrailAgentService.list_inactive_students(
                days=int(
                    action_obj.get("days") or action_obj.get("inactivity_days") or 5
                ),
                levels=_normalize_level_filters(
                    action_obj.get("levels"), action_obj.get("level")
                )
                or None,
            )
        if act in (
            "tati_record_monthly_evaluation",
            "record_monthly_evaluation",
            "create_monthly_evaluation",
        ):
            from shared.trail_agent_service import TrailAgentService

            return TrailAgentService.record_monthly_evaluation(
                teacher_user=user,
                username=str(
                    action_obj.get("username") or action_obj.get("student") or ""
                ),
                month=action_obj.get("month"),
                score=action_obj.get("score"),
                summary=str(action_obj.get("summary") or ""),
                strengths=(
                    action_obj.get("strengths")
                    if isinstance(action_obj.get("strengths"), list)
                    else None
                ),
                blockers=(
                    action_obj.get("blockers")
                    if isinstance(action_obj.get("blockers"), list)
                    else None
                ),
                friendly_feedback=str(
                    action_obj.get("friendly_feedback")
                    or action_obj.get("feedback")
                    or ""
                ),
                recommend_level_review=bool(
                    action_obj.get("recommend_level_review", False)
                ),
                recommended_target_level=action_obj.get("recommended_target_level"),
                adjust_trail_steps=(
                    action_obj.get("adjust_trail_steps")
                    if isinstance(action_obj.get("adjust_trail_steps"), list)
                    else None
                ),
            )
        if act in ("tati_list_monthly_evaluations", "list_monthly_evaluations"):
            from shared.trail_agent_service import TrailAgentService

            return TrailAgentService.list_monthly_evaluations(
                username=action_obj.get("username") or action_obj.get("student"),
                month=action_obj.get("month"),
            )
        if act in (
            "tati_generate_monthly_teacher_report",
            "generate_monthly_teacher_report",
            "monthly_teacher_report",
        ):
            from shared.trail_agent_service import TrailAgentService

            return TrailAgentService.generate_monthly_teacher_report(
                month=action_obj.get("month"),
                levels=_normalize_level_filters(
                    action_obj.get("levels"), action_obj.get("level")
                )
                or None,
                inactivity_days=int(
                    action_obj.get("inactivity_days") or action_obj.get("days") or 5
                ),
            )
        if act in ("tati_list_feedbacks", "list_feedbacks"):
            return cls._list_feedbacks(action_obj)
        if act in ("tati_reply_feedback", "reply_feedback"):
            return cls._reply_feedback(action_obj)
        if act in ("tati_list_bug_reports", "list_bug_reports"):
            return cls._list_bug_reports(action_obj)
        if act in ("tati_update_bug_report", "update_bug_report"):
            return cls._update_bug_report(action_obj)
        if act in ("tati_list_exams", "list_exams"):
            return cls._list_exams(action_obj)
        if act in (
            "tati_send_notification",
            "send_notification",
            "tati_notify_student",
            "tati_send_email",
            "send_email",
            "tati_email_student",
            "tati_send_student_message",
            "send_student_message",
        ):
            if act in ("tati_send_email", "send_email", "tati_email_student"):
                default_channels = ["email"]
            elif act in ("tati_send_student_message", "send_student_message"):
                default_channels = ["email", "in_app"]
            else:
                default_channels = ["in_app"]
            return cls._send_notification(
                user, action_obj, default_channels=default_channels, action_name=act
            )
        if act in ("tati_list_prompts", "list_prompts"):
            return cls._list_prompts(action_obj)
        if act in ("tati_get_prompt", "get_prompt"):
            return cls._get_prompt(action_obj)
        if act in ("tati_update_prompt", "update_prompt"):
            return cls._update_prompt(user, action_obj)
        if act in (
            "tati_update_student_notes",
            "update_student_notes",
            "tati_update_student_goals",
        ):
            return cls._update_student_notes(action_obj)

        # 6. MCP Servers, Custom Skills, Plugins & Instinct External Agent Delegation
        if act in ("tati_list_mcps", "list_mcps", "hermes_list_mcps"):
            return cls._list_mcps(user)
        if act in (
            "tati_manage_mcp",
            "manage_mcp",
            "hermes_manage_mcp",
            "tati_add_mcp",
        ):
            return cls._manage_mcp(user, action_obj)
        if act in (
            "tati_manage_skill",
            "manage_skill",
            "hermes_manage_skill",
            "tati_create_skill",
        ):
            return cls._manage_skill(user, action_obj)
        if act in (
            "tati_manage_plugin",
            "manage_plugin",
            "hermes_manage_plugin",
            "tati_create_plugin",
            "tati_list_plugins",
        ):
            if act == "tati_list_plugins":
                action_obj = {**action_obj, "operation": "list"}
            return cls._manage_plugin(user, action_obj)
        if act in ("tati_run_plugin", "run_plugin", "call_plugin", "execute_plugin"):
            return cls._run_plugin(user, action_obj)
        if act in (
            "instinct_delegate",
            "delegate_to_instinct",
            "ask_instinct",
            "call_instinct",
        ):
            return cls._delegate_to_instinct(user, action_obj)

        return None


    @classmethod
    def _collect_all_activities(
        cls,
        *,
        categories: List[str],
        filter_levels: List[str],
        topic_query: str = "",
        status_filter: str = "all",
    ) -> List[Dict[str, Any]]:
        from apps.activities.services.grammar import CATALOG as GRAMMAR_CATALOG
        from apps.activities.models import (
            CEFRReference,
            Flashcard,
            Game,
            Module,
            NewsItem,
            Podcast,
            ScrapedActivityContent,
        )
        from apps.activities.services import ExternalContentService
        from apps.chat.models import CEFRSimulation, SimulationScenario

        cats = categories or list(ALL_ACTIVITY_CATEGORIES)
        items: List[Dict[str, Any]] = []
        seen_keys: set[str] = set()

        def _status_ok(is_pub: bool) -> bool:
            if status_filter == "published":
                return bool(is_pub)
            if status_filter == "draft":
                return not bool(is_pub)
            return True

        def _push(entry: Dict[str, Any], dedupe_key: str = "") -> None:
            if dedupe_key:
                if dedupe_key in seen_keys:
                    return
                seen_keys.add(dedupe_key)
            items.append(entry)

        # A. Grammar curated catalog + Test-English (grammar/vocabulary/reading/listening) + ScrapedActivityContent
        for te_cat in ("grammar", "vocabulary", "reading", "listening"):
            if te_cat not in cats:
                continue

            if te_cat == "grammar":
                for g in GRAMMAR_CATALOG:
                    if not _matches_cefr(filter_levels, g.level):
                        continue
                    if not _matches_topic_query(
                        topic_query, g.topic, g.title, g.rule_summary
                    ):
                        continue
                    if not _status_ok(True):
                        continue
                    _push(
                        {
                            "id": f"grammar_{g.level.lower()}_{g.topic}",
                            "category": "grammar",
                            "title": g.title,
                            "topic": g.topic.replace("_", " ").title(),
                            "level": g.level.upper(),
                            "levels": [g.level.upper()],
                            "is_published": True,
                            "source": g.source_name or "grammar_catalog",
                            "url": g.source_url,
                            "route": f"/activities?tab=grammar&level={g.level.upper()}",
                        },
                        dedupe_key=f"grammar:{g.level.upper()}:{g.title.lower()}",
                    )

            try:
                target_lvls = filter_levels if filter_levels else ["ALL"]
                for req_lvl in target_lvls:
                    te_res = ExternalContentService.get_test_english_content(
                        req_lvl, te_cat
                    )
                    for it in te_res.get("items") or []:
                        lvl = str(it.get("level") or req_lvl or "A1").upper()
                        title = str(it.get("title") or it.get("slug") or "").strip()
                        slug = str(it.get("slug") or "").strip()
                        if not title:
                            continue
                        if not _matches_cefr(filter_levels, lvl):
                            continue
                        if not _matches_topic_query(
                            topic_query,
                            title,
                            slug,
                            it.get("topic"),
                            it.get("description"),
                        ):
                            continue
                        if not _status_ok(True):
                            continue
                        _push(
                            {
                                "id": f"te_{te_cat}_{lvl.lower()}_{slug or title[:24]}",
                                "category": te_cat,
                                "title": title,
                                "topic": str(it.get("topic") or title),
                                "level": lvl,
                                "levels": [lvl],
                                "is_published": True,
                                "source": "test-english.com",
                                "url": str(it.get("url") or ""),
                                "route": f"/activities?tab={te_cat}&level={lvl}",
                            },
                            dedupe_key=f"{te_cat}:{lvl}:{title.lower()}",
                        )
            except Exception as exc:
                logger.debug(
                    f"[HermesTools] ExternalContentService {te_cat} skipped: {exc}"
                )

            try:
                sq = ScrapedActivityContent.objects.filter(category__iexact=te_cat)
                if filter_levels:
                    lv_q = Q()
                    for fl in filter_levels:
                        lv_q |= Q(level__iexact=fl)
                    sq = sq.filter(lv_q)
                for sc in sq.order_by("level", "title")[:200]:
                    lvl = (sc.level or "A1").upper()
                    title = (sc.title or sc.slug or sc.url).strip()
                    if not _matches_topic_query(topic_query, title, sc.slug, sc.url):
                        continue
                    if not _status_ok(True):
                        continue
                    _push(
                        {
                            "id": str(sc.id),
                            "category": te_cat,
                            "title": title,
                            "topic": title,
                            "level": lvl,
                            "levels": [lvl],
                            "is_published": True,
                            "source": "scraped_db",
                            "url": sc.url,
                            "route": f"/activities?tab={te_cat}&level={lvl}",
                        },
                        dedupe_key=f"{te_cat}:{lvl}:{title.lower()}",
                    )
            except Exception:
                pass

        # B. Worksheets (Liveworksheets)
        if "worksheets" in cats:
            try:
                req_lvls = filter_levels if filter_levels else ["ALL"]
                for req_lvl in req_lvls:
                    for lw_cat in ("grammar", "vocabulary", "reading", "listening"):
                        lw_res = ExternalContentService.get_liveworksheets_content(
                            req_lvl, lw_cat
                        )
                        for it in (lw_res.get("items") or [])[:80]:
                            lvl = str(it.get("level") or req_lvl or "A1").upper()
                            title = str(it.get("title") or it.get("slug") or "").strip()
                            if not title:
                                continue
                            if not _matches_cefr(filter_levels, lvl):
                                continue
                            if not _matches_topic_query(
                                topic_query, title, lw_cat, it.get("topic")
                            ):
                                continue
                            if not _status_ok(True):
                                continue
                            _push(
                                {
                                    "id": f"lw_{lw_cat}_{it.get('id') or title[:20]}",
                                    "category": "worksheets",
                                    "subcategory": lw_cat,
                                    "title": title,
                                    "topic": str(it.get("topic") or title),
                                    "level": lvl,
                                    "levels": [lvl],
                                    "is_published": True,
                                    "source": "liveworksheets.com",
                                    "url": str(it.get("url") or ""),
                                    "route": "/activities?tab=worksheets",
                                },
                                dedupe_key=f"lw:{lvl}:{title.lower()}",
                            )
            except Exception as exc:
                logger.debug(f"[HermesTools] Liveworksheets skipped: {exc}")

        # C. Flashcards (Modules + CEFR Flashcards grouped by topic)
        if "flashcards" in cats:
            try:
                for m in Module.objects.all().order_by("-created_at")[:150]:
                    if not _matches_cefr(filter_levels, m.level, m.levels):
                        continue
                    if not _status_ok(bool(m.is_published)):
                        continue
                    if not _matches_topic_query(topic_query, m.title, m.description):
                        continue
                    lvls = _primary_cefr_bucket(m.level, m.levels)
                    _push(
                        {
                            "id": str(m.id),
                            "category": "flashcards",
                            "title": m.title,
                            "topic": m.title,
                            "level": (m.level or lvls[0]).upper(),
                            "levels": lvls,
                            "card_count": len(m.flashcards or []),
                            "is_published": bool(m.is_published),
                            "source": "module_deck",
                            "route": f"/flashcards/{m.id}",
                        },
                        dedupe_key=f"mod:{m.id}",
                    )
            except Exception:
                pass

            try:
                fc_qs = Flashcard.objects.all().order_by("level", "topic")
                if filter_levels:
                    lv_q = Q()
                    for fl in filter_levels:
                        lv_q |= Q(level__iexact=fl)
                    fc_qs = fc_qs.filter(lv_q)
                grouped_fc: Dict[Tuple[str, str, bool], int] = defaultdict(int)
                for fc in fc_qs[:600]:
                    topic_txt = (fc.topic or "General Vocabulary").strip()
                    lvl = (fc.level or "A1").upper()
                    pub = bool(fc.is_published)
                    if not _status_ok(pub):
                        continue
                    if not _matches_topic_query(topic_query, topic_txt, fc.front):
                        continue
                    grouped_fc[(lvl, topic_txt, pub)] += 1
                for (lvl, topic_txt, pub), cnt in grouped_fc.items():
                    slug = re.sub(
                        r"_+", "_", re.sub(r"[^a-zA-Z0-9]", "_", topic_txt.lower())
                    ).strip("_")
                    _push(
                        {
                            "id": f"cefr_fc_{lvl}_{slug}{'_pub' if pub else '_draft'}",
                            "category": "flashcards",
                            "title": topic_txt,
                            "topic": topic_txt,
                            "level": lvl,
                            "levels": [lvl],
                            "card_count": cnt,
                            "is_published": pub,
                            "source": "cefr_flashcards",
                            "route": "/dashboard?tab=flashcards",
                        },
                        dedupe_key=f"cefr_fc:{lvl}:{topic_txt.lower()}:{pub}",
                    )
            except Exception:
                pass

        # D. Simulations (SimulationScenario + CEFRSimulation)
        if "simulations" in cats:
            try:
                for s in SimulationScenario.objects.all().order_by("-created_at")[:120]:
                    if not _matches_cefr(filter_levels, s.difficulty, s.levels):
                        continue
                    if not _status_ok(bool(s.is_active)):
                        continue
                    if not _matches_topic_query(
                        topic_query, s.name, s.name_en, s.description, s.description_en
                    ):
                        continue
                    lvls = _primary_cefr_bucket(s.difficulty, s.levels)
                    _push(
                        {
                            "id": str(s.id),
                            "category": "simulations",
                            "title": s.name,
                            "topic": s.name,
                            "level": (s.difficulty or lvls[0]).upper(),
                            "levels": lvls,
                            "is_published": bool(s.is_active),
                            "source": "simulation_scenario",
                            "route": "/voice",
                        },
                        dedupe_key=f"sim:{s.id}",
                    )
            except Exception:
                pass
            try:
                cs_qs = CEFRSimulation.objects.all().order_by("-created_at")
                if filter_levels:
                    lv_q = Q()
                    for fl in filter_levels:
                        lv_q |= Q(level__iexact=fl)
                    cs_qs = cs_qs.filter(lv_q)
                for cs in cs_qs[:120]:
                    if not _status_ok(bool(cs.is_published)):
                        continue
                    if not _matches_topic_query(
                        topic_query, cs.topic, cs.scenario, cs.goal
                    ):
                        continue
                    lvl = (cs.level or "A1").upper()
                    _push(
                        {
                            "id": f"cefr_sim_{cs.id}",
                            "category": "simulations",
                            "title": cs.topic,
                            "topic": cs.topic,
                            "level": lvl,
                            "levels": [lvl],
                            "is_published": bool(cs.is_published),
                            "source": "cefr_simulation",
                            "route": "/voice",
                        },
                        dedupe_key=f"cefr_sim:{cs.id}",
                    )
            except Exception:
                pass

        # E. Games
        if "games" in cats:
            try:
                for g in Game.objects.all().order_by("-created_at")[:100]:
                    if not _matches_cefr(filter_levels, "ALL", g.levels):
                        continue
                    if not _status_ok(bool(g.is_published)):
                        continue
                    if not _matches_topic_query(topic_query, g.title, g.description):
                        continue
                    lvls = _primary_cefr_bucket("", g.levels)
                    _push(
                        {
                            "id": str(g.id),
                            "category": "games",
                            "title": g.title,
                            "topic": g.title,
                            "level": lvls[0],
                            "levels": lvls,
                            "is_published": bool(g.is_published),
                            "source": "wordwall_game",
                            "url": g.wordwall_url,
                            "route": "/activities?tab=games",
                        },
                        dedupe_key=f"game:{g.id}",
                    )
            except Exception:
                pass

        # F. News
        if "news" in cats:
            try:
                for n in NewsItem.objects.all().order_by("-created_at")[:100]:
                    if not _matches_cefr(filter_levels, "ALL", n.levels):
                        continue
                    if not _status_ok(bool(n.is_published)):
                        continue
                    if not _matches_topic_query(topic_query, n.title, n.description):
                        continue
                    lvls = _primary_cefr_bucket("", n.levels)
                    _push(
                        {
                            "id": str(n.id),
                            "category": "news",
                            "title": n.title,
                            "topic": n.title,
                            "level": lvls[0],
                            "levels": lvls,
                            "is_published": bool(n.is_published),
                            "source": "news_item",
                            "url": n.url,
                            "route": "/activities?tab=news",
                        },
                        dedupe_key=f"news:{n.id}",
                    )
            except Exception:
                pass

        # G. Podcasts
        if "podcasts" in cats:
            try:
                for p in Podcast.objects.all().order_by("-created_at")[:100]:
                    if not _matches_cefr(filter_levels, p.level):
                        continue
                    if not _status_ok(True):
                        continue
                    if not _matches_topic_query(
                        topic_query, p.title, p.description, p.category, p.theme_tags
                    ):
                        continue
                    lvls = _primary_cefr_bucket(p.level)
                    _push(
                        {
                            "id": str(p.id),
                            "category": "podcasts",
                            "title": p.title,
                            "topic": p.category or p.title,
                            "level": (p.level or "ALL").upper(),
                            "levels": lvls,
                            "is_published": True,
                            "source": p.source_name or "podcast",
                            "url": p.external_url or p.embed_url or "",
                            "route": "/activities?tab=podcasts",
                        },
                        dedupe_key=f"pod:{p.id}",
                    )
            except Exception:
                pass

        # H. Musics
        if "musics" in cats:
            try:
                for idx, mu in enumerate(
                    ExternalContentService.get_musics_content()[:100]
                ):
                    if not isinstance(mu, dict):
                        continue
                    lvl = str(mu.get("level") or "ALL").upper()
                    title = str(mu.get("title") or mu.get("song") or "").strip()
                    artist = str(mu.get("artist") or "").strip()
                    if not title:
                        continue
                    if not _matches_cefr(filter_levels, lvl):
                        continue
                    if not _status_ok(True):
                        continue
                    if not _matches_topic_query(
                        topic_query, title, artist, mu.get("genre")
                    ):
                        continue
                    _push(
                        {
                            "id": str(mu.get("id") or f"music_{idx}"),
                            "category": "musics",
                            "title": f"{title} — {artist}" if artist else title,
                            "topic": title,
                            "level": lvl,
                            "levels": _primary_cefr_bucket(lvl),
                            "is_published": True,
                            "source": "lingoclip",
                            "url": str(mu.get("url") or ""),
                            "route": "/activities?tab=musics",
                        },
                        dedupe_key=f"music:{title.lower()}:{artist.lower()}",
                    )
            except Exception:
                pass

        # I. CEFR References
        if "cefr_references" in cats:
            try:
                rq = CEFRReference.objects.all().order_by("cefr_level", "filename")
                if filter_levels:
                    lv_q = Q()
                    for fl in filter_levels:
                        lv_q |= Q(cefr_level__iexact=fl)
                    rq = rq.filter(lv_q)
                for r in rq[:100]:
                    if not _status_ok(True):
                        continue
                    if not _matches_topic_query(topic_query, r.filename, r.cefr_level):
                        continue
                    lvl = (r.cefr_level or "A1").upper()
                    _push(
                        {
                            "id": str(r.id),
                            "category": "cefr_references",
                            "title": r.filename,
                            "topic": r.filename,
                            "level": lvl,
                            "levels": [lvl],
                            "is_published": True,
                            "source": "cefr_reference_pdf",
                            "route": "/dashboard?tab=cefr",
                        },
                        dedupe_key=f"ref:{r.id}",
                    )
            except Exception:
                pass

        # J. RAG Materials
        if "rag_materials" in cats:
            try:
                from apps.dashboard.models import RagMaterial

                for rm in RagMaterial.objects.all().order_by("-created_at")[:100]:
                    meta = (
                        rm.metadata_info if isinstance(rm.metadata_info, dict) else {}
                    )
                    lvl = str(
                        meta.get("cefr_level") or meta.get("level") or "ALL"
                    ).upper()
                    if not _matches_cefr(filter_levels, lvl):
                        continue
                    if not _status_ok(bool(rm.is_active)):
                        continue
                    if not _matches_topic_query(
                        topic_query, rm.title, meta.get("notes"), rm.source
                    ):
                        continue
                    _push(
                        {
                            "id": str(rm.id),
                            "category": "rag_materials",
                            "title": rm.title,
                            "topic": rm.title,
                            "level": lvl,
                            "levels": _primary_cefr_bucket(lvl),
                            "chunk_count": int(rm.chunk_count or 0),
                            "is_published": bool(rm.is_active),
                            "source": f"rag:{rm.source}",
                            "route": "/dashboard?tab=rag",
                        },
                        dedupe_key=f"rag:{rm.id}",
                    )
            except Exception:
                pass

        return items

    @classmethod
    def _list_activities(cls, payload: Dict[str, Any]) -> Dict[str, Any]:
        filter_levels = _normalize_level_filters(
            payload.get("levels"), payload.get("level")
        )
        categories = _normalize_category_filters(
            payload.get("categories"), payload.get("category")
        )
        topic_query = str(
            payload.get("topic") or payload.get("search") or payload.get("query") or ""
        ).strip()
        status_filter = str(payload.get("status") or "all").strip().lower()
        if status_filter not in ("all", "published", "draft"):
            status_filter = "all"
        limit = max(1, min(int(payload.get("limit") or 60), 150))

        all_items = cls._collect_all_activities(
            categories=categories,
            filter_levels=filter_levels,
            topic_query=topic_query,
            status_filter=status_filter,
        )

        counts_by_category: Dict[str, int] = defaultdict(int)
        counts_by_level: Dict[str, int] = defaultdict(int)
        for it in all_items:
            counts_by_category[it["category"]] += 1
            for lv in it.get("levels") or [it.get("level") or "ALL"]:
                counts_by_level[lv] += 1

        return {
            "ok": True,
            "action": "tati_list_activities",
            "needs_followup": True,
            "filters": {
                "levels": filter_levels or ["ALL"],
                "categories": categories or ["ALL"],
                "topic": topic_query,
                "status": status_filter,
            },
            "total_matched": len(all_items),
            "returned_count": min(len(all_items), limit),
            "counts_by_category": dict(counts_by_category),
            "counts_by_level": dict(counts_by_level),
            "activities": all_items[:limit],
        }

    @classmethod
    def _list_topics_by_level(cls, payload: Dict[str, Any]) -> Dict[str, Any]:
        filter_levels = _normalize_level_filters(
            payload.get("levels"), payload.get("level")
        )
        categories = _normalize_category_filters(
            payload.get("categories"), payload.get("category")
        )
        topic_query = str(
            payload.get("topic") or payload.get("search") or payload.get("query") or ""
        ).strip()
        status_filter = str(payload.get("status") or "all").strip().lower()
        if status_filter not in ("all", "published", "draft"):
            status_filter = "all"
        limit_per_level = max(5, min(int(payload.get("limit_per_level") or 30), 80))

        all_items = cls._collect_all_activities(
            categories=categories,
            filter_levels=filter_levels,
            topic_query=topic_query,
            status_filter=status_filter,
        )

        by_level: Dict[str, Dict[str, Any]] = {}
        buckets = (
            list(filter_levels) if filter_levels else list(VALID_CEFR_ORDER) + ["ALL"]
        )
        for lvl in buckets:
            by_level[lvl] = {"count": 0, "by_category": defaultdict(int), "topics": []}

        seen_per_level: Dict[str, set[str]] = defaultdict(set)
        for it in all_items:
            item_lvls = it.get("levels") or [it.get("level") or "ALL"]
            for lv in item_lvls:
                if lv not in by_level:
                    continue
                t_label = str(it.get("topic") or it.get("title") or "").strip()
                dedup = f"{it['category']}:{t_label.lower()}"
                if dedup in seen_per_level[lv]:
                    continue
                seen_per_level[lv].add(dedup)
                by_level[lv]["count"] += 1
                by_level[lv]["by_category"][it["category"]] += 1
                if len(by_level[lv]["topics"]) < limit_per_level:
                    by_level[lv]["topics"].append(
                        {
                            "topic": t_label,
                            "title": it["title"],
                            "category": it["category"],
                            "id": it["id"],
                            "is_published": it.get("is_published", True),
                            "route": it.get("route", ""),
                        }
                    )

        clean_by_level = {}
        for lv, data in by_level.items():
            if data["count"] > 0 or lv in filter_levels:
                clean_by_level[lv] = {
                    "count": data["count"],
                    "by_category": dict(data["by_category"]),
                    "topics": data["topics"],
                }

        return {
            "ok": True,
            "action": "tati_list_topics_by_level",
            "needs_followup": True,
            "filters": {
                "levels": filter_levels or ["ALL"],
                "categories": categories or ["ALL"],
                "topic": topic_query,
            },
            "total_topics": sum(v["count"] for v in clean_by_level.values()),
            "by_level": clean_by_level,
        }


    @classmethod
    def _analyze_student_performance(cls, payload: Dict[str, Any]) -> Dict[str, Any]:
        from apps.activities.models import (
            ActivitySubmission,
            PronunciationHistory,
            StudentFeedback,
            TrimestralExam,
            UserVocabulary,
        )
        from apps.chat.services.memory import StudentMemoryService
        from apps.chat.models import Message
        from apps.dashboard.services import DashboardService
        from apps.users.services.learning_trails import LearningTrailService
        from apps.users.models import UserError

        raw_id = str(
            payload.get("username")
            or payload.get("student")
            or payload.get("student_username")
            or payload.get("name")
            or payload.get("search")
            or ""
        ).strip()
        student = _resolve_student(raw_id)
        if not student:
            return {
                "ok": False,
                "action": "tati_analyze_student_performance",
                "error": f"Student '{raw_id}' not found. Call tati_list_students first to find the exact username.",
            }

        uname = student.username
        # 1. Analytics summary (7-day chart + totals)
        analytics_summary: Dict[str, Any] = {}
        weekly_chart: List[Dict[str, Any]] = []
        try:
            ana = DashboardService.get_student_detail_analytics(uname)
            analytics_summary = ana.get("summary") or {}
            weekly_chart = ana.get("study_time_chart") or []
        except Exception as exc:
            logger.debug(f"[HermesTools] Student analytics fallback for {uname}: {exc}")

        # 2. Submissions by activity_type
        subs = list(
            ActivitySubmission.objects.filter(username__iexact=uname).order_by(
                "-created_at"
            )[:150]
        )
        by_type: Dict[str, Dict[str, Any]] = {}
        for sub in subs:
            atype = (sub.activity_type or "general").lower()
            entry = by_type.setdefault(
                atype,
                {"count": 0, "scores": [], "recent": []},
            )
            entry["count"] += 1
            if sub.score is not None:
                entry["scores"].append(float(sub.score))
            if len(entry["recent"]) < 5:
                meta = sub.metadata if isinstance(sub.metadata, dict) else {}
                entry["recent"].append(
                    {
                        "title": str(meta.get("title") or meta.get("slug") or atype),
                        "score": sub.score,
                        "status": sub.status,
                        "date": (
                            sub.created_at.isoformat()[:10] if sub.created_at else ""
                        ),
                    }
                )

        submissions_summary: Dict[str, Any] = {}
        scored_areas: List[Tuple[float, str]] = []
        for atype, info in by_type.items():
            scores = info["scores"]
            avg_sc = round(sum(scores) / len(scores), 1) if scores else None
            submissions_summary[atype] = {
                "count": info["count"],
                "avg_score": avg_sc,
                "min_score": min(scores) if scores else None,
                "max_score": max(scores) if scores else None,
                "recent": info["recent"],
            }
            if avg_sc is not None:
                scored_areas.append((avg_sc, atype))
        scored_areas.sort()
        weakest_areas = [a for _, a in scored_areas[:3]]
        strongest_areas = [a for _, a in scored_areas[-3:][::-1]]

        # 3. Real UserError breakdown
        errors_qs = UserError.objects.filter(username__iexact=uname).order_by(
            "-created_at"
        )
        errors_by_cat = list(
            errors_qs.values("category")
            .annotate(count=Count("id"))
            .order_by("-count")[:10]
        )
        recent_errors = [
            {
                "category": e.category or "grammar",
                "incorrect": e.incorrect_text,
                "correct": e.correct_text,
                "explanation": (e.explanation or "")[:160],
            }
            for e in errors_qs[:10]
        ]

        # 4. Pronunciation stats
        pron_qs = PronunciationHistory.objects.filter(username__iexact=uname).defer(
            "user_audio_b64"
        )
        pron_total = pron_qs.count()
        pron_agg = pron_qs.aggregate(
            avg_score=Avg("score"),
            avg_accuracy=Avg("accuracy_score"),
            avg_fluency=Avg("fluency_score"),
        )
        weak_pronunciations = [
            {
                "target": p.target_phrase[:100],
                "spoken": (p.spoken_phrase or "")[:100],
                "score": round(float(p.score or 0), 1),
                "feedback": (p.feedback or "")[:140],
            }
            for p in pron_qs.order_by("score")[:5]
        ]

        # 5. Vocabulary mastery
        vocab_qs = UserVocabulary.objects.filter(username__iexact=uname)
        vocab_total = vocab_qs.count()
        struggling_vocab = [
            {
                "word": v.word,
                "definition": (v.definition or "")[:80],
                "last_score": v.last_score,
                "repetitions": v.repetitions,
            }
            for v in vocab_qs.order_by("last_score", "easiness_factor")[:8]
        ]

        # 6. Trimestral Exams
        exams = [
            {
                "id": str(ex.id),
                "level": ex.level,
                "status": ex.status,
                "score": ex.score,
                "passed": bool(ex.passed),
                "completed_at": (
                    ex.completed_at.isoformat()[:10] if ex.completed_at else None
                ),
            }
            for ex in TrimestralExam.objects.filter(username__iexact=uname).order_by(
                "-created_at"
            )[:5]
        ]

        # 7. Learning Trail progress
        trail_summary: Dict[str, Any] = {}
        try:
            trail = LearningTrailService.get_student_trail(student)
            phases = trail.get("phases") or []
            total_steps = sum(
                len(p.get("steps") or []) for p in phases if isinstance(p, dict)
            )
            done_steps = sum(
                1
                for p in phases
                if isinstance(p, dict)
                for st in (p.get("steps") or [])
                if isinstance(st, dict)
                and (st.get("is_completed") or st.get("status") == "completed")
            )
            trail_summary = {
                "title": trail.get("title", ""),
                "is_unlocked_for_student": bool(
                    trail.get("is_unlocked_for_student", False)
                ),
                "phase_count": len(phases),
                "completed_steps": done_steps,
                "total_steps": total_steps,
                "completion_pct": (
                    round((done_steps / total_steps) * 100, 1) if total_steps else 0.0
                ),
            }
        except Exception:
            pass

        # 8. Recent Feedbacks & Memory Dossier
        feedbacks = [
            {
                "area": fb.area,
                "rating": fb.rating,
                "comment": fb.comment[:160],
                "status": fb.status,
            }
            for fb in StudentFeedback.objects.filter(
                student_username__iexact=uname
            ).order_by("-created_at")[:5]
        ]
        dossier = ""
        try:
            dossier = (
                StudentMemoryService.build_student_memory_dossier(
                    student, max_chars=3000
                )
                or ""
            )
        except Exception:
            pass

        msgs_count = Message.objects.filter(username__iexact=uname, role="user").count()
        prof = student.profile if isinstance(student.profile, dict) else {}

        return {
            "ok": True,
            "action": "tati_analyze_student_performance",
            "needs_followup": True,
            "student": {
                "username": uname,
                "name": student.name or uname,
                "level": student.level or "A1",
                "focus": student.focus or "General Conversation",
                "streak_count": student.streak_count,
                "total_xp": student.total_xp,
                "messages_count": msgs_count,
                "study_goals": student.study_goals or [],
                "custom_prompt": str(prof.get("custom_prompt") or "")[:400],
            },
            "weekly_study_summary": analytics_summary,
            "weekly_chart": weekly_chart,
            "submissions_total": len(subs),
            "submissions_by_category": submissions_summary,
            "strongest_areas": strongest_areas,
            "weakest_areas": weakest_areas,
            "errors_by_category": errors_by_cat,
            "recent_errors": recent_errors,
            "pronunciation": {
                "total_practices": pron_total,
                "avg_score": (
                    round(float(pron_agg["avg_score"] or 0), 1) if pron_total else None
                ),
                "avg_accuracy": (
                    round(float(pron_agg["avg_accuracy"] or 0), 1)
                    if pron_total
                    else None
                ),
                "avg_fluency": (
                    round(float(pron_agg["avg_fluency"] or 0), 1)
                    if pron_total
                    else None
                ),
                "lowest_scoring": weak_pronunciations,
            },
            "vocabulary": {
                "total_words": vocab_total,
                "struggling_words": struggling_vocab,
            },
            "exams": exams,
            "learning_trail": trail_summary,
            "recent_feedbacks": feedbacks,
            "memory_dossier": dossier,
            "dashboard_url": f"/dashboard?tab=students&student={uname}",
            "dashboard_label": f"Open @{uname} in Dashboard",
        }

    @classmethod
    def _get_platform_overview(cls, payload: Dict[str, Any]) -> Dict[str, Any]:
        from apps.activities.models import (
            DeveloperBugReport,
            Game,
            Module,
            NewsItem,
            StudentFeedback,
            TrimestralExam,
        )
        from apps.chat.models import CEFRSimulation, SimulationScenario
        from apps.dashboard.services import DashboardService

        User = get_user_model()
        overview = {}
        difficulties = {}
        try:
            overview = DashboardService.get_reports_overview()
        except Exception:
            pass
        try:
            difficulties = DashboardService.get_difficulties_stats()
        except Exception:
            pass

        students = list(
            User.objects.filter(role="student").only(
                "username", "name", "level", "streak_data", "xp_data"
            )[:200]
        )
        top_students = sorted(students, key=lambda u: u.total_xp, reverse=True)[:8]
        inactive_students = [u for u in students if u.streak_count == 0][:15]

        def _safe_count(qs) -> int:
            try:
                return int(qs.count())
            except Exception:
                return 0

        return {
            "ok": True,
            "action": "tati_get_platform_overview",
            "needs_followup": True,
            "reports_overview": overview,
            "difficulties": difficulties,
            "content_counts": {
                "flashcard_decks_published": _safe_count(
                    Module.objects.filter(is_published=True)
                ),
                "flashcard_decks_draft": _safe_count(
                    Module.objects.filter(is_published=False)
                ),
                "simulations_active": _safe_count(
                    SimulationScenario.objects.filter(is_active=True)
                )
                + _safe_count(CEFRSimulation.objects.filter(is_published=True)),
                "simulations_draft": _safe_count(
                    SimulationScenario.objects.filter(is_active=False)
                )
                + _safe_count(CEFRSimulation.objects.filter(is_published=False)),
                "games_total": _safe_count(Game.objects.all()),
                "news_total": _safe_count(NewsItem.objects.all()),
                "pending_feedbacks": _safe_count(
                    StudentFeedback.objects.filter(status="pending")
                ),
                "open_bug_reports": _safe_count(
                    DeveloperBugReport.objects.filter(
                        status__in=["open", "in_progress"]
                    )
                ),
                "exams_total": _safe_count(TrimestralExam.objects.all()),
            },
            "top_students": [
                {
                    "username": u.username,
                    "name": u.name or u.username,
                    "level": u.level or "A1",
                    "xp": u.total_xp,
                    "streak": u.streak_count,
                }
                for u in top_students
            ],
            "inactive_students_zero_streak": [
                {
                    "username": u.username,
                    "name": u.name or u.username,
                    "level": u.level or "A1",
                    "xp": u.total_xp,
                }
                for u in inactive_students
            ],
            "dashboard_url": "/dashboard?tab=overview",
            "dashboard_label": "Open Overview",
        }


    @classmethod
    def _update_simulation(cls, payload: Dict[str, Any]) -> Dict[str, Any]:
        from apps.chat.models import CEFRSimulation, SimulationScenario
        from apps.dashboard.services import DashboardService

        sim_id = str(payload.get("id") or payload.get("simulation_id") or "").strip()
        title = str(payload.get("title") or payload.get("name") or "").strip()
        if not sim_id and title:
            hit = (
                SimulationScenario.objects.filter(name__iexact=title).first()
                or SimulationScenario.objects.filter(name__icontains=title).first()
            )
            if hit:
                sim_id = str(hit.id)
            else:
                cs = (
                    CEFRSimulation.objects.filter(topic__iexact=title).first()
                    or CEFRSimulation.objects.filter(topic__icontains=title).first()
                )
                if cs:
                    sim_id = f"cefr_sim_{cs.id}"
        if not sim_id:
            return {
                "ok": False,
                "action": "tati_update_simulation",
                "error": "Simulation not found. Provide 'id' or 'title'.",
            }

        update_data: Dict[str, Any] = {}
        for k in (
            "name",
            "description",
            "difficulty",
            "levels",
            "system_prompt",
            "initial_message",
            "emoji",
            "is_published",
            "is_active",
            "scenario",
            "goal",
            "topic",
            "level",
            "target_students",
        ):
            if k in payload and payload[k] is not None:
                update_data[k] = payload[k]
        if "target_students" not in update_data and (
            payload.get("student") or payload.get("username")
        ):
            update_data["target_students"] = [
                str(payload.get("student") or payload.get("username"))
            ]
        if "new_title" in payload and payload["new_title"]:
            update_data["name"] = payload["new_title"]
            update_data["topic"] = payload["new_title"]

        res = DashboardService.update_simulation(sim_id, update_data)
        return {
            "ok": True,
            "action": "tati_update_simulation",
            "id": sim_id,
            "title": res.get("name") or res.get("topic") or title or sim_id,
            "status_label": "Updated",
            "dashboard_url": "/dashboard?tab=simulations",
            "dashboard_label": "Open in Simulations",
        }

    @classmethod
    def _delete_simulation(cls, payload: Dict[str, Any]) -> Dict[str, Any]:
        from apps.chat.models import CEFRSimulation, SimulationScenario
        from apps.dashboard.services import DashboardService

        sim_id = str(payload.get("id") or payload.get("simulation_id") or "").strip()
        title = str(payload.get("title") or payload.get("name") or "").strip()
        if not sim_id and title:
            hit = SimulationScenario.objects.filter(name__iexact=title).first()
            if hit:
                sim_id = str(hit.id)
            else:
                cs = CEFRSimulation.objects.filter(topic__iexact=title).first()
                if cs:
                    sim_id = f"cefr_sim_{cs.id}"
        if not sim_id:
            return {
                "ok": False,
                "action": "tati_delete_simulation",
                "error": "Provide exact 'id' or 'title' of the simulation to delete.",
            }
        DashboardService.delete_simulation(sim_id)
        return {
            "ok": True,
            "action": "tati_delete_simulation",
            "id": sim_id,
            "title": title or sim_id,
            "status_label": "Deleted",
            "dashboard_url": "/dashboard?tab=simulations",
            "dashboard_label": "Open in Simulations",
        }

    @classmethod
    def _update_game(cls, payload: Dict[str, Any]) -> Dict[str, Any]:
        from apps.activities.models import Game
        from apps.dashboard.services import DashboardService

        gid = str(payload.get("id") or payload.get("game_id") or "").strip()
        title = str(payload.get("title") or "").strip()
        if not gid and title:
            hit = (
                Game.objects.filter(title__iexact=title).first()
                or Game.objects.filter(title__icontains=title).first()
            )
            if hit:
                gid = str(hit.id)
        if not gid:
            return {
                "ok": False,
                "action": "tati_update_game",
                "error": "Game not found. Provide 'id' or 'title'.",
            }
        update_data = {
            k: payload[k]
            for k in ("title", "description", "wordwall_url", "levels", "is_published")
            if k in payload and payload[k] is not None
        }
        if payload.get("new_title"):
            update_data["title"] = payload["new_title"]
        res = DashboardService.update_game(gid, update_data)
        return {
            "ok": True,
            "action": "tati_update_game",
            "id": gid,
            "title": res.get("title") or title or gid,
            "status_label": "Updated",
            "dashboard_url": "/dashboard?tab=games",
            "dashboard_label": "Open in Games",
        }

    @classmethod
    def _delete_game(cls, payload: Dict[str, Any]) -> Dict[str, Any]:
        from apps.activities.models import Game
        from apps.dashboard.services import DashboardService

        gid = str(payload.get("id") or payload.get("game_id") or "").strip()
        title = str(payload.get("title") or "").strip()
        if not gid and title:
            hit = Game.objects.filter(title__iexact=title).first()
            if hit:
                gid = str(hit.id)
        if not gid:
            return {
                "ok": False,
                "action": "tati_delete_game",
                "error": "Game not found.",
            }
        DashboardService.delete_game(gid)
        return {
            "ok": True,
            "action": "tati_delete_game",
            "id": gid,
            "title": title or gid,
            "status_label": "Deleted",
        }

    @classmethod
    def _update_news(cls, payload: Dict[str, Any]) -> Dict[str, Any]:
        from apps.activities.models import NewsItem
        from apps.dashboard.services import DashboardService

        nid = str(payload.get("id") or payload.get("news_id") or "").strip()
        title = str(payload.get("title") or "").strip()
        if not nid and title:
            hit = (
                NewsItem.objects.filter(title__iexact=title).first()
                or NewsItem.objects.filter(title__icontains=title).first()
            )
            if hit:
                nid = str(hit.id)
        if not nid:
            return {
                "ok": False,
                "action": "tati_update_news",
                "error": "News item not found.",
            }
        update_data = {
            k: payload[k]
            for k in ("title", "url", "description", "levels", "is_published")
            if k in payload and payload[k] is not None
        }
        if payload.get("new_title"):
            update_data["title"] = payload["new_title"]
        res = DashboardService.update_news(nid, update_data)
        return {
            "ok": True,
            "action": "tati_update_news",
            "id": nid,
            "title": res.get("title") or title or nid,
            "status_label": "Updated",
            "dashboard_url": "/dashboard?tab=news",
            "dashboard_label": "Open in News",
        }

    @classmethod
    def _delete_news(cls, payload: Dict[str, Any]) -> Dict[str, Any]:
        from apps.activities.models import NewsItem
        from apps.dashboard.services import DashboardService

        nid = str(payload.get("id") or payload.get("news_id") or "").strip()
        title = str(payload.get("title") or "").strip()
        if not nid and title:
            hit = NewsItem.objects.filter(title__iexact=title).first()
            if hit:
                nid = str(hit.id)
        if not nid:
            return {
                "ok": False,
                "action": "tati_delete_news",
                "error": "News item not found.",
            }
        DashboardService.delete_news(nid)
        return {
            "ok": True,
            "action": "tati_delete_news",
            "id": nid,
            "title": title or nid,
            "status_label": "Deleted",
        }

    @classmethod
    def _delete_flashcard_deck(cls, payload: Dict[str, Any]) -> Dict[str, Any]:
        from apps.dashboard.services import DashboardService
        from shared.hermes_tati_tools import HermesTatiToolExecutor

        kind, _, deck_id, meta = HermesTatiToolExecutor._find_module_or_cefr_deck(
            payload
        )
        if not kind:
            return {
                "ok": False,
                "action": "tati_delete_flashcard_deck",
                "error": "Flashcard deck not found.",
            }
        DashboardService.delete_flashcard_deck(deck_id)
        return {
            "ok": True,
            "action": "tati_delete_flashcard_deck",
            "id": deck_id,
            "title": meta.get("title", deck_id),
            "status_label": "Deleted",
            "dashboard_url": "/dashboard?tab=flashcards",
            "dashboard_label": "Open in Flashcards",
        }

    @classmethod
    def _publish_material(cls, payload: Dict[str, Any]) -> Dict[str, Any]:
        mtype = (
            str(payload.get("type") or payload.get("material_type") or "")
            .strip()
            .lower()
        )
        is_pub = bool(payload.get("is_published", True))
        if mtype in ("flashcard", "flashcards", "flashcard_deck", "deck", "module"):
            from shared.hermes_tati_tools import HermesTatiToolExecutor

            res = HermesTatiToolExecutor._update_flashcard_deck(
                {**payload, "is_published": is_pub, "regenerate_images": False}
            )
            res["action"] = "tati_publish_material"
            res["status_label"] = "Published" if is_pub else "Moved to Draft"
            return res
        if mtype in ("simulation", "simulations"):
            res = cls._update_simulation(
                {**payload, "is_published": is_pub, "is_active": is_pub}
            )
            res["action"] = "tati_publish_material"
            res["status_label"] = "Published" if is_pub else "Moved to Draft"
            return res
        if mtype in ("game", "games"):
            res = cls._update_game({**payload, "is_published": is_pub})
            res["action"] = "tati_publish_material"
            res["status_label"] = "Published" if is_pub else "Moved to Draft"
            return res
        if mtype in ("news", "news_item"):
            res = cls._update_news({**payload, "is_published": is_pub})
            res["action"] = "tati_publish_material"
            res["status_label"] = "Published" if is_pub else "Moved to Draft"
            return res
        return {
            "ok": False,
            "action": "tati_publish_material",
            "error": "Provide 'type' as one of: flashcard_deck, simulation, game, news.",
        }

    @classmethod
    def _create_podcast(cls, payload: Dict[str, Any]) -> Dict[str, Any]:
        from apps.activities.models import Podcast

        title = str(payload.get("title") or "").strip()[:240]
        url = str(
            payload.get("url")
            or payload.get("external_url")
            or payload.get("embed_url")
            or ""
        ).strip()
        if not title or not url:
            return {
                "ok": False,
                "action": "tati_create_podcast",
                "error": "Both 'title' and 'url' are required.",
            }
        level = str(payload.get("level") or "B1").strip().upper()
        pod_id = f"pod_{uuid.uuid4().hex[:10]}"
        embed_url = str(payload.get("embed_url") or url).strip()
        yt_m = re.search(
            r"(?:youtube\.com/watch\?v=|youtu\.be/)([A-Za-z0-9_-]{11})", url
        )
        if yt_m and "embed" not in embed_url:
            embed_url = f"https://www.youtube.com/embed/{yt_m.group(1)}"

        pod = Podcast.objects.create(
            id=pod_id,
            title=title,
            description=str(payload.get("description") or "").strip()[:1000],
            level=level,
            embed_url=embed_url,
            external_url=url,
            duration=str(payload.get("duration") or "").strip()[:40],
            category=str(payload.get("category") or "Listening").strip()[:90],
            source_name=(
                "YouTube" if yt_m else str(payload.get("source_name") or "Podcast")[:90]
            ),
            source_type="youtube" if yt_m else "podcast",
            media_type="video" if yt_m else "audio",
            theme_tags=(
                payload.get("theme_tags")
                if isinstance(payload.get("theme_tags"), list)
                else []
            ),
        )
        return {
            "ok": True,
            "action": "tati_create_podcast",
            "id": str(pod.id),
            "title": pod.title,
            "level": pod.level,
            "status_label": "Created",
            "dashboard_url": "/activities?tab=podcasts",
            "dashboard_label": "Open in Podcasts",
        }


    @classmethod
    def _search_rag(cls, payload: Dict[str, Any]) -> Dict[str, Any]:
        from apps.dashboard.rag import RagMaterialsService

        query = str(payload.get("query") or payload.get("search") or "").strip()
        top_k = max(1, min(int(payload.get("top_k") or 6), 15))
        if query:
            try:
                qres = RagMaterialsService.test_query(query, top_k=top_k)
                return {
                    "ok": True,
                    "action": "tati_search_rag",
                    "needs_followup": True,
                    "query": query,
                    "results": qres.get("results") or qres.get("matches") or qres,
                }
            except Exception as exc:
                logger.debug(
                    f"[HermesTools] RAG vector query fallback to listing: {exc}"
                )

        listed = RagMaterialsService.list_materials(search=query or None, limit=30)
        return {
            "ok": True,
            "action": "tati_search_rag",
            "needs_followup": True,
            "query": query,
            "materials": [
                {
                    "id": m.get("id"),
                    "title": m.get("title"),
                    "source": m.get("source"),
                    "cefr_level": m.get("cefr_level"),
                    "chunk_count": m.get("chunk_count"),
                    "is_active": m.get("is_active"),
                }
                for m in (listed.get("items") or listed.get("materials") or [])[:30]
            ],
        }

    @classmethod
    def _create_rag_material(
        cls, staff_user, payload: Dict[str, Any]
    ) -> Dict[str, Any]:
        from apps.dashboard.rag import RagMaterialsService

        title = str(payload.get("title") or "").strip()
        content = str(
            payload.get("content")
            or payload.get("text_content")
            or payload.get("markdown")
            or ""
        ).strip()
        if not title or not content:
            return {
                "ok": False,
                "action": "tati_create_rag_material",
                "error": "Both 'title' and 'content' are required.",
            }
        try:
            created = RagMaterialsService.create_material(
                title=title,
                text_content=content,
                cefr_level=str(payload.get("level") or payload.get("cefr_level") or "")
                .strip()
                .upper()
                or None,
                notes=str(payload.get("notes") or "Created via Hermes Agent").strip()[
                    :300
                ],
                created_by=getattr(staff_user, "username", "hermes"),
            )
            return {
                "ok": True,
                "action": "tati_create_rag_material",
                "id": created.get("id"),
                "title": created.get("title") or title,
                "chunk_count": created.get("chunk_count", 0),
                "status_label": "Indexed in RAG",
                "dashboard_url": "/dashboard?tab=rag",
                "dashboard_label": "Open in RAG Materials",
            }
        except Exception as exc:
            return {
                "ok": False,
                "action": "tati_create_rag_material",
                "error": str(exc),
            }


    @classmethod
    def _get_student_trail(cls, payload: Dict[str, Any]) -> Dict[str, Any]:
        from apps.users.services.learning_trails import LearningTrailService

        student = _resolve_student(
            str(payload.get("username") or payload.get("student") or "")
        )
        if not student:
            return {
                "ok": False,
                "action": "tati_get_student_trail",
                "error": "Student not found.",
            }
        trail = LearningTrailService.get_student_trail(student)
        return {
            "ok": True,
            "action": "tati_get_student_trail",
            "needs_followup": True,
            "username": student.username,
            "level": student.level or "A1",
            "trail": trail,
        }

    @classmethod
    def _toggle_student_trail_lock(
        cls, staff_user, payload: Dict[str, Any]
    ) -> Dict[str, Any]:
        from apps.users.services.learning_trails import LearningTrailService

        student = _resolve_student(
            str(payload.get("username") or payload.get("student") or "")
        )
        if not student:
            return {
                "ok": False,
                "action": "tati_toggle_student_trail_lock",
                "error": "Student not found.",
            }
        unlocked = bool(
            payload.get("is_unlocked_for_student", payload.get("unlocked", True))
        )
        trail = LearningTrailService.get_student_trail(student)
        trail["is_unlocked_for_student"] = unlocked
        LearningTrailService.save_student_trail(
            teacher_user=staff_user,
            student_username=student.username,
            trail_data=trail,
            preserve_student_progress=True,
        )
        return {
            "ok": True,
            "action": "tati_toggle_student_trail_lock",
            "username": student.username,
            "title": f"Trail for @{student.username}",
            "is_unlocked_for_student": unlocked,
            "status_label": "Unlocked" if unlocked else "Locked",
            "dashboard_url": "/dashboard?tab=learning_trails",
            "dashboard_label": "Open Learning Trails",
        }

    @classmethod
    def _list_feedbacks(cls, payload: Dict[str, Any]) -> Dict[str, Any]:
        from apps.activities.services import StudentFeedbackService

        items = StudentFeedbackService.list_feedbacks(
            level=payload.get("level") or None,
            area=payload.get("area") or None,
            student=payload.get("username") or payload.get("student") or None,
            status=payload.get("status") or None,
        )
        return {
            "ok": True,
            "action": "tati_list_feedbacks",
            "needs_followup": True,
            "count": len(items),
            "feedbacks": items[:25],
        }

    @classmethod
    def _reply_feedback(cls, payload: Dict[str, Any]) -> Dict[str, Any]:
        from apps.activities.services import StudentFeedbackService

        fb_id = str(payload.get("feedback_id") or payload.get("id") or "").strip()
        reply = str(payload.get("teacher_reply") or payload.get("reply") or "").strip()
        status = str(payload.get("status") or "resolved").strip().lower()
        if not fb_id or not reply:
            return {
                "ok": False,
                "action": "tati_reply_feedback",
                "error": "Both 'feedback_id' and 'reply' are required.",
            }
        res = StudentFeedbackService.update_feedback(
            fb_id, {"teacher_reply": reply, "status": status}
        )
        return {
            "ok": True,
            "action": "tati_reply_feedback",
            "id": fb_id,
            "title": f"Replied feedback {fb_id[:8]}",
            "status_label": res.get("status", status),
            "dashboard_url": "/dashboard?tab=feedbacks",
            "dashboard_label": "Open Feedbacks",
        }

    @classmethod
    def _list_bug_reports(cls, payload: Dict[str, Any]) -> Dict[str, Any]:
        from apps.activities.models import DeveloperBugReport

        qs = DeveloperBugReport.objects.all().order_by("-created_at")
        status_f = str(payload.get("status") or "").strip().lower()
        if status_f and status_f != "all":
            qs = qs.filter(status__iexact=status_f)
        bugs = [
            {
                "id": str(b.id),
                "title": b.title,
                "description": (b.description or "")[:300],
                "student_username": b.student_username,
                "page_url": b.page_url,
                "status": b.status,
                "created_at": b.created_at.isoformat()[:16] if b.created_at else "",
            }
            for b in qs[:25]
        ]
        return {
            "ok": True,
            "action": "tati_list_bug_reports",
            "needs_followup": True,
            "count": len(bugs),
            "bug_reports": bugs,
        }

    @classmethod
    def _update_bug_report(cls, payload: Dict[str, Any]) -> Dict[str, Any]:
        from apps.activities.models import DeveloperBugReport

        bid = str(payload.get("bug_id") or payload.get("id") or "").strip()
        new_status = str(payload.get("status") or "resolved").strip().lower()
        if new_status not in ("open", "in_progress", "resolved"):
            return {
                "ok": False,
                "action": "tati_update_bug_report",
                "error": "Invalid status (open|in_progress|resolved).",
            }
        bug = DeveloperBugReport.objects.filter(id=bid).first()
        if not bug:
            return {
                "ok": False,
                "action": "tati_update_bug_report",
                "error": "Bug report not found.",
            }
        bug.status = new_status
        bug.save(update_fields=["status"])
        return {
            "ok": True,
            "action": "tati_update_bug_report",
            "id": str(bug.id),
            "title": bug.title,
            "status_label": new_status,
        }

    @classmethod
    def _list_exams(cls, payload: Dict[str, Any]) -> Dict[str, Any]:
        from apps.activities.models import TrimestralExam

        qs = TrimestralExam.objects.all().order_by("-created_at")
        if payload.get("username"):
            qs = qs.filter(username__iexact=str(payload["username"]).strip())
        if payload.get("level") and str(payload["level"]).upper() != "ALL":
            qs = qs.filter(level__iexact=str(payload["level"]).strip())
        if payload.get("status") and str(payload["status"]).lower() != "all":
            qs = qs.filter(status__iexact=str(payload["status"]).strip())
        exams = [
            {
                "id": str(ex.id),
                "username": ex.username,
                "level": ex.level,
                "status": ex.status,
                "score": ex.score,
                "passed": bool(ex.passed),
                "total_questions": ex.total_questions,
                "completed_at": (
                    ex.completed_at.isoformat()[:16] if ex.completed_at else None
                ),
            }
            for ex in qs[:30]
        ]
        return {
            "ok": True,
            "action": "tati_list_exams",
            "needs_followup": True,
            "count": len(exams),
            "exams": exams,
        }

    @classmethod
    def _send_notification(
        cls,
        staff_user,
        payload: Dict[str, Any],
        *,
        default_channels: Optional[List[str]] = None,
        action_name: str = "tati_send_notification",
    ) -> Dict[str, Any]:
        import html as _html
        from apps.notifications.services import (
            BrevoEmailService,
            NotificationDispatcher,
        )
        from apps.notifications.services.eligibility import (
            is_notifications_globally_disabled,
        )
        from apps.notifications.services.email_templates import (
            build_standard_email_html,
        )
        from shared.integrations_service import StaffIntegrationsService

        title = str(payload.get("subject") or payload.get("title") or "").strip()[:160]
        raw_body = str(payload.get("body") or payload.get("message") or "").strip()[
            :4000
        ]
        category = str(payload.get("category") or "general").strip()[:50]
        url = str(
            payload.get("action_url") or payload.get("url") or "/activities"
        ).strip()[:300]
        action_label = str(
            payload.get("action_label") or "Acessar Taty's English Class"
        ).strip()[:80]
        send_push = bool(payload.get("send_push", True))
        respect_opt_out = bool(payload.get("respect_opt_out", True))

        if not title or not raw_body:
            return {
                "ok": False,
                "action": action_name,
                "error": "Both 'title' (or 'subject') and 'body' (or 'message') are required.",
            }

        # Determine requested delivery channels (email and/or in_app — NEVER conversational WhatsApp)
        raw_channels = payload.get("channels") or payload.get("channel")
        parsed_channels: set[str] = set()
        if isinstance(raw_channels, str) and raw_channels.strip():
            low = raw_channels.strip().lower()
            if low in ("both", "all", "ambos", "email+app", "email_and_app"):
                parsed_channels.update(("email", "in_app"))
            else:
                for tok in re.split(r"[,;+|/\s]+", low):
                    if tok in ("email", "e-mail", "mail"):
                        parsed_channels.add("email")
                    elif tok in (
                        "in_app",
                        "app",
                        "system",
                        "sistema",
                        "notification",
                        "push",
                    ):
                        parsed_channels.add("in_app")
        elif isinstance(raw_channels, (list, tuple, set)):
            for item in raw_channels:
                tok = str(item or "").strip().lower()
                if tok in ("email", "e-mail", "mail"):
                    parsed_channels.add("email")
                elif tok in (
                    "in_app",
                    "app",
                    "system",
                    "sistema",
                    "notification",
                    "push",
                ):
                    parsed_channels.add("in_app")

        if not parsed_channels:
            parsed_channels = set(default_channels or ["in_app"])

        if "send_email" in payload and payload.get("send_email") is not None:
            if bool(payload.get("send_email")):
                parsed_channels.add("email")
            else:
                parsed_channels.discard("email")
        if "send_in_app" in payload and payload.get("send_in_app") is not None:
            if bool(payload.get("send_in_app")):
                parsed_channels.add("in_app")
            else:
                parsed_channels.discard("in_app")

        want_email = "email" in parsed_channels
        want_in_app = "in_app" in parsed_channels
        if not want_email and not want_in_app:
            return {
                "ok": False,
                "action": action_name,
                "error": "Selecione ao menos um canal: 'email' e/ou 'in_app'.",
            }

        # Brand metadata from Teacher Tatiana / staff config
        brand_name = "Taty's English Class"
        try:
            if staff_user is not None:
                cfg = StaffIntegrationsService.get_public_config(staff_user)
                ta = (cfg.get("hermes") or {}).get("trail_agent") or {}
                if ta.get("brand_name"):
                    brand_name = str(ta["brand_name"]).strip()[:100]
        except Exception:
            pass

        User = get_user_model()
        target_users: List[Any] = []
        if payload.get("username") or payload.get("student") or payload.get("email"):
            ident = str(
                payload.get("username")
                or payload.get("student")
                or payload.get("email")
                or ""
            ).strip()
            st = _resolve_student(ident)
            if not st:
                return {
                    "ok": False,
                    "action": action_name,
                    "error": f"Aluno '{ident}' não encontrado.",
                }
            target_users = [st]
        elif payload.get("level") or payload.get("levels"):
            lvls = _normalize_level_filters(payload.get("levels"), payload.get("level"))
            qs = User.objects.filter(role="student")
            if lvls:
                q = Q()
                for lv in lvls:
                    q |= Q(level__iexact=lv)
                qs = qs.filter(q)
            target_users = list(qs[:100])
        else:
            return {
                "ok": False,
                "action": action_name,
                "error": "Informe 'username' (aluno) ou 'level'/'levels'.",
            }

        def _md_to_email_paragraphs(text: str) -> List[str]:
            blocks = [
                b.strip()
                for b in re.split(r"\n{2,}", text.replace("\r\n", "\n"))
                if b.strip()
            ]
            out_paras: List[str] = []
            for blk in blocks:
                esc = _html.escape(blk)
                esc = re.sub(r"\*\*([^*\n]+?)\*\*", r"<strong>\1</strong>", esc)
                esc = re.sub(
                    r"(^|[\s(])\*([^*\n]+?)\*(?=[\s.,!?;:)]|$)", r"\1<em>\2</em>", esc
                )
                esc = esc.replace("\n", "<br>")
                out_paras.append(esc)
            return out_paras or [_html.escape(text)]

        def _strip_md_for_notification(text: str) -> str:
            plain = re.sub(r"\*\*([^*\n]+?)\*\*", r"\1", text)
            plain = re.sub(r"(^|[\s(])\*([^*\n]+?)\*(?=[\s.,!?;:)]|$)", r"\1\2", plain)
            plain = re.sub(r"^\s*[-*•]\s+", "• ", plain, flags=re.MULTILINE)
            return plain.strip()[:600]

        in_app_body = _strip_md_for_notification(raw_body)
        email_paragraphs = _md_to_email_paragraphs(raw_body)

        in_app_sent: List[str] = []
        email_sent: List[str] = []
        email_failures: List[Dict[str, str]] = []
        in_app_failures: List[Dict[str, str]] = []
        skipped_opt_out: List[Dict[str, str]] = []

        for stu in target_users:
            uname = stu.username
            prof = (
                stu.profile if isinstance(getattr(stu, "profile", None), dict) else {}
            )
            custom_prefs = (
                prof.get("notification_preferences")
                if isinstance(prof.get("notification_preferences"), dict)
                else {}
            )

            if respect_opt_out and is_notifications_globally_disabled(stu):
                skipped_opt_out.append(
                    {
                        "username": uname,
                        "reason": "Aluno desativou notificações do sistema.",
                    }
                )
                continue

            if want_in_app:
                try:
                    NotificationDispatcher.dispatch_to_user(
                        username=uname,
                        title=title,
                        body=in_app_body,
                        category=category,
                        url=url,
                        send_push=send_push,
                        send_whatsapp=False,
                        from_agent=True,
                    )
                    in_app_sent.append(uname)
                except Exception as exc:
                    logger.warning(
                        f"[HermesTools] In-app notification to {uname} failed: {exc}"
                    )
                    in_app_failures.append({"username": uname, "error": str(exc)})

            if want_email:
                if respect_opt_out and custom_prefs.get("email_enabled") is False:
                    skipped_opt_out.append(
                        {
                            "username": uname,
                            "reason": "Aluno desativou e-mails nas preferências.",
                        }
                    )
                    continue

                student_email = str(getattr(stu, "email", "") or "").strip()
                if not student_email or "@" not in student_email:
                    email_failures.append(
                        {"username": uname, "error": "Aluno sem e-mail cadastrado."}
                    )
                    continue

                first_name = (
                    (getattr(stu, "name", "") or uname).strip().split()[0].capitalize()
                )
                custom_greeting = payload.get("greeting")
                greeting_val = (
                    str(custom_greeting).strip()
                    if custom_greeting is not None
                    else f"Olá, <strong>{_html.escape(first_name)}</strong>!"
                )
                html_body = build_standard_email_html(
                    recipient_name=first_name,
                    body_paragraphs=email_paragraphs,
                    action_url=url,
                    action_label=action_label,
                    title_header=title,
                    subtitle_header=brand_name,
                    greeting=greeting_val,
                    accent_color="#825e8a",
                    footer_note="Você recebeu esta mensagem da equipe pedagógica da Taty's English Class.",
                )
                try:
                    mail_res = BrevoEmailService.send_email_detailed(
                        to_email=student_email,
                        subject=title,
                        html_content=html_body,
                        recipient_name=getattr(stu, "name", None) or uname,
                    )
                    if mail_res.get("success"):
                        email_sent.append(f"{uname} ({student_email})")
                    else:
                        err_detail = str(
                            mail_res.get("error")
                            or mail_res.get("message")
                            or "Falha no provedor de e-mail (SMTP/Brevo)."
                        )
                        email_failures.append(
                            {
                                "username": uname,
                                "email": student_email,
                                "error": err_detail[:300],
                            }
                        )
                except Exception as exc:
                    logger.warning(
                        f"[HermesTools] Email to {uname} ({student_email}) failed: {exc}"
                    )
                    email_failures.append(
                        {
                            "username": uname,
                            "email": student_email,
                            "error": str(exc)[:300],
                        }
                    )

        any_delivered = len(email_sent) > 0 or len(in_app_sent) > 0
        parts: List[str] = []
        if email_sent:
            parts.append(f"E-mail enviado ({len(email_sent)})")
        if in_app_sent:
            parts.append(f"Notificação no app enviada ({len(in_app_sent)})")
        if not parts:
            if skipped_opt_out:
                parts.append("Bloqueado: aluno desativou notificações")
            elif email_failures:
                parts.append(
                    f"Falha ao enviar e-mail: {email_failures[0].get('error')}"
                )
            else:
                parts.append("Nenhuma mensagem entregue")

        return {
            "ok": any_delivered,
            "action": action_name,
            "needs_followup": True,
            "title": title,
            "channels_requested": sorted(parsed_channels),
            "email_sent_count": len(email_sent),
            "email_recipients": email_sent[:20],
            "email_failures": email_failures[:10],
            "in_app_sent_count": len(in_app_sent),
            "in_app_recipients": in_app_sent[:20],
            "in_app_failures": in_app_failures[:10],
            "skipped_opt_out": skipped_opt_out[:10],
            "sent_count": len(set(in_app_sent) | {e.split(" ")[0] for e in email_sent}),
            "status_label": " · ".join(parts),
            "dashboard_url": "/dashboard?tab=students",
            "dashboard_label": "Ver Alunos no Painel",
        }

    @classmethod
    def _list_prompts(cls, payload: Dict[str, Any]) -> Dict[str, Any]:
        from shared.prompt_manager import PromptManager

        items = PromptManager.list_prompts()
        search = str(payload.get("search") or "").strip().lower()
        out = []
        for p in items:
            if (
                search
                and search not in p.get("name", "").lower()
                and search not in p.get("title", "").lower()
            ):
                continue
            out.append(
                {
                    "name": p.get("name"),
                    "filename": p.get("filename"),
                    "title": p.get("title"),
                    "category": p.get("category"),
                    "required_variables": p.get("required_variables") or [],
                    "is_customized": bool(p.get("is_customized")),
                }
            )
        return {
            "ok": True,
            "action": "tati_list_prompts",
            "needs_followup": True,
            "count": len(out),
            "prompts": out,
        }

    @classmethod
    def _get_prompt(cls, payload: Dict[str, Any]) -> Dict[str, Any]:
        from shared.prompt_manager import PromptManager

        name = str(payload.get("name") or "").strip()
        for p in PromptManager.list_prompts():
            if p.get("name") == name or p.get("filename") == name:
                return {
                    "ok": True,
                    "action": "tati_get_prompt",
                    "needs_followup": True,
                    "prompt": p,
                }
        return {
            "ok": False,
            "action": "tati_get_prompt",
            "error": f"Prompt '{name}' not found.",
        }

    @classmethod
    def _update_prompt(cls, staff_user, payload: Dict[str, Any]) -> Dict[str, Any]:
        from shared.prompt_manager import PromptManager

        name = str(payload.get("name") or "").strip()
        content = str(payload.get("content") or "")
        if not name or not content.strip():
            return {
                "ok": False,
                "action": "tati_update_prompt",
                "error": "Both 'name' and 'content' are required.",
            }
        try:
            saved = PromptManager.save_prompt(
                name,
                content,
                updated_by=getattr(staff_user, "username", "hermes"),
            )
            return {
                "ok": True,
                "action": "tati_update_prompt",
                "title": saved.get("filename") or name,
                "status_label": "Prompt Updated",
                "dashboard_url": "/dashboard?tab=config",
                "dashboard_label": "Open AI Prompts",
            }
        except Exception as exc:
            return {"ok": False, "action": "tati_update_prompt", "error": str(exc)}

    @classmethod
    def _update_student_notes(cls, payload: Dict[str, Any]) -> Dict[str, Any]:
        student = _resolve_student(
            str(payload.get("username") or payload.get("student") or "")
        )
        if not student:
            return {
                "ok": False,
                "action": "tati_update_student_notes",
                "error": "Student not found.",
            }

        updated_fields: List[str] = []
        if payload.get("custom_prompt") is not None:
            prof = dict(student.profile) if isinstance(student.profile, dict) else {}
            prof["custom_prompt"] = str(payload.get("custom_prompt") or "").strip()[
                :1500
            ]
            student.profile = prof
            updated_fields.append("profile")
        if payload.get("study_goals") is not None and isinstance(
            payload.get("study_goals"), list
        ):
            student.study_goals = [
                str(x).strip()[:200]
                for x in payload["study_goals"][:15]
                if str(x).strip()
            ]
            updated_fields.append("study_goals")
        if not updated_fields:
            return {
                "ok": False,
                "action": "tati_update_student_notes",
                "error": "Provide 'custom_prompt' and/or 'study_goals' (student CEFR level and billing are protected).",
            }
        student.save(update_fields=updated_fields)
        return {
            "ok": True,
            "action": "tati_update_student_notes",
            "username": student.username,
            "title": f"Updated notes for @{student.username}",
            "status_label": "Saved",
            "dashboard_url": f"/dashboard?tab=students&student={student.username}",
            "dashboard_label": "Open Student Profile",
        }


    @classmethod
    def _list_mcps(cls, user) -> Dict[str, Any]:
        import os
        from shared.hermes_service import HermesAgentService
        from shared.integrations_service import StaffIntegrationsService

        cfg = StaffIntegrationsService.get_public_config(user)
        h_cfg = cfg.get("hermes") or {}
        mcp_servers = h_cfg.get("mcp_servers") or []
        instinct_cfg = h_cfg.get("instinct") or {}
        api_url = (os.getenv("API_URL") or "http://backend:8000").rstrip("/")
        profile = HermesAgentService._resolve_profile_name(user)
        return {
            "ok": True,
            "action": "tati_list_mcps",
            "needs_followup": True,
            "profile": profile,
            "tati_mcp_endpoint": f"{api_url}/dashboard/config/hermes/mcp",
            "tati_mcp_headers": {
                "Authorization": "Bearer <HERMES_API_KEY>",
                "X-Hermes-Profile": profile,
            },
            "mcp_servers": mcp_servers,
            "instinct": {
                "enabled": bool(instinct_cfg.get("enabled")),
                "name": instinct_cfg.get("name") or "Instinct",
                "api_url": instinct_cfg.get("api_url") or "",
                "protocol": instinct_cfg.get("protocol") or "auto",
                "api_key_configured": bool(instinct_cfg.get("api_key_configured")),
            },
        }

    @classmethod
    def _manage_skill(cls, user, payload: Dict[str, Any]) -> Dict[str, Any]:
        from shared.hermes_service import HermesAgentService
        from shared.integrations_service import StaffIntegrationsService

        op = (
            str(payload.get("operation") or payload.get("op") or "upsert")
            .strip()
            .lower()
        )
        cfg = StaffIntegrationsService.get_public_config(user)
        current_skills = list((cfg.get("hermes") or {}).get("custom_skills") or [])

        if op == "list":
            return {
                "ok": True,
                "action": "tati_manage_skill",
                "needs_followup": True,
                "skills": current_skills,
                "count": len(current_skills),
            }

        raw_name = str(payload.get("name") or payload.get("skill_name") or "").strip()
        slug = re.sub(r"[^a-z0-9\-_]", "-", raw_name.lower()).strip("-")[:60]
        if not slug:
            return {
                "ok": False,
                "action": "tati_manage_skill",
                "error": "Skill 'name' is required.",
            }

        if op == "delete":
            updated = [
                s for s in current_skills if str(s.get("name") or "").lower() != slug
            ]
            StaffIntegrationsService.update_config(
                user, {"hermes": {"custom_skills": updated}}
            )
            HermesAgentService.sync_profile_to_hermes(user)
            return {
                "ok": True,
                "action": "tati_manage_skill",
                "title": f"Deleted skill '{slug}'",
                "status_label": "Skill Deleted",
            }

        description = str(payload.get("description") or "").strip()[:300]
        content = str(
            payload.get("content") or payload.get("instructions") or ""
        ).strip()
        if not content:
            return {
                "ok": False,
                "action": "tati_manage_skill",
                "error": "Skill 'content' (SKILL.md body) is required.",
            }

        target_agents = StaffIntegrationsService._normalize_target_agents(
            payload.get("target_agents") or payload.get("agents"),
            default=["hermes"],
        )
        new_entry = {
            "id": f"sk_{uuid.uuid4().hex[:8]}",
            "name": slug,
            "description": description or f"Custom Hermes skill: {slug}",
            "content": content[:12000],
            "target_agents": target_agents,
            "enabled": bool(payload.get("enabled", True)),
        }
        updated = [
            s for s in current_skills if str(s.get("name") or "").lower() != slug
        ]
        updated.append(new_entry)
        StaffIntegrationsService.update_config(
            user, {"hermes": {"custom_skills": updated}}
        )
        sync_res = HermesAgentService.sync_profile_to_hermes(user)
        return {
            "ok": True,
            "action": "tati_manage_skill",
            "title": f"Skill '{slug}' saved ({', '.join(target_agents)})",
            "target_agents": target_agents,
            "synced_to_disk": bool(sync_res.get("synced_to_disk")),
            "status_label": "Skill Synced",
            "dashboard_url": "/dashboard?tab=config",
            "dashboard_label": "Open Hermes Setup",
        }

    @classmethod
    def _manage_mcp(cls, user, payload: Dict[str, Any]) -> Dict[str, Any]:
        from shared.hermes_service import HermesAgentService
        from shared.integrations_service import StaffIntegrationsService

        op = (
            str(payload.get("operation") or payload.get("op") or "upsert")
            .strip()
            .lower()
        )
        cfg = StaffIntegrationsService.get_public_config(user)
        current_mcps = list((cfg.get("hermes") or {}).get("mcp_servers") or [])

        if op == "list":
            return {
                "ok": True,
                "action": "tati_manage_mcp",
                "needs_followup": True,
                "mcp_servers": current_mcps,
                "count": len(current_mcps),
            }

        raw_name = str(payload.get("name") or "").strip()
        clean_name = re.sub(r"[^a-zA-Z0-9_\-]", "_", raw_name).strip("_")[:50]
        if not clean_name:
            return {
                "ok": False,
                "action": "tati_manage_mcp",
                "error": "MCP server 'name' is required.",
            }

        if op == "delete":
            updated = [
                m
                for m in current_mcps
                if str(m.get("name") or "").lower() != clean_name.lower()
            ]
            StaffIntegrationsService.update_config(
                user, {"hermes": {"mcp_servers": updated}}
            )
            HermesAgentService.sync_profile_to_hermes(user)
            return {
                "ok": True,
                "action": "tati_manage_mcp",
                "title": f"Deleted MCP '{clean_name}'",
                "status_label": "MCP Deleted",
            }

        transport = (
            str(
                payload.get("transport")
                or ("stdio" if payload.get("command") else "http")
            )
            .strip()
            .lower()
        )
        if transport in ("http", "sse") and not str(payload.get("url") or "").strip():
            return {
                "ok": False,
                "action": "tati_manage_mcp",
                "error": "MCP 'url' is required for http/sse transport.",
            }
        if transport == "stdio":
            cmd_str = str(payload.get("command") or "").strip()
            raw_args = payload.get("args") or []
            args_list = (
                raw_args if isinstance(raw_args, list) else str(raw_args).split()
            )
            if not cmd_str:
                return {
                    "ok": False,
                    "action": "tati_manage_mcp",
                    "error": "MCP 'command' is required for stdio transport.",
                }
            if not StaffIntegrationsService.is_safe_stdio_command(cmd_str, args_list):
                return {
                    "ok": False,
                    "action": "tati_manage_mcp",
                    "error": "Blocked stdio command/args: only allowlisted MCP runners (npx, uvx) without shell/eval flags are permitted.",
                }

        target_agents = StaffIntegrationsService._normalize_target_agents(
            payload.get("target_agents") or payload.get("agents"),
            default=["hermes", "instinct"],
        )
        new_entry = {
            "id": f"mcp_{uuid.uuid4().hex[:8]}",
            "name": clean_name,
            "transport": transport,
            "url": str(payload.get("url") or "").strip(),
            "command": str(payload.get("command") or "").strip(),
            "args": payload.get("args") or [],
            "headers": payload.get("headers") or {},
            "env": payload.get("env") or {},
            "target_agents": target_agents,
            "notes": str(payload.get("notes") or "").strip(),
            "enabled": bool(payload.get("enabled", True)),
        }
        updated = [
            m
            for m in current_mcps
            if str(m.get("name") or "").lower() != clean_name.lower()
        ]
        updated.append(new_entry)
        StaffIntegrationsService.update_config(
            user, {"hermes": {"mcp_servers": updated}}
        )
        sync_res = HermesAgentService.sync_profile_to_hermes(user)
        return {
            "ok": True,
            "action": "tati_manage_mcp",
            "title": f"MCP '{clean_name}' saved ({', '.join(target_agents)})",
            "target_agents": target_agents,
            "synced_to_disk": bool(sync_res.get("synced_to_disk")),
            "status_label": "MCP Synced",
            "dashboard_url": "/dashboard?tab=config",
            "dashboard_label": "Open MCP Settings",
        }

    @classmethod
    def _manage_plugin(cls, user, payload: Dict[str, Any]) -> Dict[str, Any]:
        from shared.hermes_service import HermesAgentService
        from shared.integrations_service import StaffIntegrationsService

        op = (
            str(payload.get("operation") or payload.get("op") or "upsert")
            .strip()
            .lower()
        )
        cfg = StaffIntegrationsService.get_public_config(user)
        current_plugins = list((cfg.get("hermes") or {}).get("plugins") or [])

        if op == "list":
            return {
                "ok": True,
                "action": "tati_manage_plugin",
                "needs_followup": True,
                "plugins": current_plugins,
                "count": len(current_plugins),
            }

        raw_name = str(payload.get("name") or payload.get("plugin_name") or "").strip()
        slug = re.sub(r"[^a-z0-9\-_]", "-", raw_name.lower()).strip("-")[:60]
        if not slug:
            return {
                "ok": False,
                "action": "tati_manage_plugin",
                "error": "Plugin 'name' is required.",
            }

        if op == "delete":
            updated = [
                p for p in current_plugins if str(p.get("name") or "").lower() != slug
            ]
            StaffIntegrationsService.update_config(
                user, {"hermes": {"plugins": updated}}
            )
            HermesAgentService.sync_profile_to_hermes(user)
            return {
                "ok": True,
                "action": "tati_manage_plugin",
                "title": f"Deleted plugin '{slug}'",
                "status_label": "Plugin Deleted",
            }

        ptype = (
            str(
                payload.get("plugin_type")
                or (
                    "http_tool"
                    if (payload.get("endpoint_url") or payload.get("url"))
                    else "prompt_extension"
                )
            )
            .strip()
            .lower()
        )
        target_agents = StaffIntegrationsService._normalize_target_agents(
            payload.get("target_agents") or payload.get("agents"),
            default=["hermes"],
        )
        new_entry = {
            "id": f"plg_{uuid.uuid4().hex[:8]}",
            "name": slug,
            "plugin_type": ptype,
            "description": str(
                payload.get("description") or f"Custom plugin: {slug}"
            ).strip()[:300],
            "endpoint_url": str(
                payload.get("endpoint_url") or payload.get("url") or ""
            ).strip(),
            "method": str(payload.get("method") or "POST").strip().upper(),
            "headers": payload.get("headers") or {},
            "package_ref": str(payload.get("package_ref") or "").strip(),
            "config_json": payload.get("config_json") or {},
            "instructions": str(
                payload.get("instructions") or payload.get("content") or ""
            ).strip(),
            "target_agents": target_agents,
            "enabled": bool(payload.get("enabled", True)),
        }
        normalized_check = StaffIntegrationsService._normalize_plugins([new_entry])
        if not normalized_check:
            return {
                "ok": False,
                "action": "tati_manage_plugin",
                "error": "Invalid plugin definition (http_tool/webhook needs endpoint_url, prompt_extension needs instructions, hermes_package needs package_ref).",
            }
        updated = [
            p for p in current_plugins if str(p.get("name") or "").lower() != slug
        ]
        updated.append(normalized_check[0])
        StaffIntegrationsService.update_config(user, {"hermes": {"plugins": updated}})
        sync_res = HermesAgentService.sync_profile_to_hermes(user)
        return {
            "ok": True,
            "action": "tati_manage_plugin",
            "title": f"Plugin '{slug}' saved ({ptype} → {', '.join(target_agents)})",
            "target_agents": target_agents,
            "synced_to_disk": bool(sync_res.get("synced_to_disk")),
            "status_label": "Plugin Synced",
            "dashboard_url": "/dashboard?tab=config",
            "dashboard_label": "Open Agent Plugins",
        }

    @classmethod
    def _run_plugin(cls, user, payload: Dict[str, Any]) -> Dict[str, Any]:
        from shared.integrations_service import StaffIntegrationsService

        raw_name = (
            str(payload.get("name") or payload.get("plugin_name") or "").strip().lower()
        )
        if not raw_name:
            return {
                "ok": False,
                "action": "tati_run_plugin",
                "error": "Provide plugin 'name'.",
            }

        cfg = StaffIntegrationsService.get_public_config(user)
        plugins = list((cfg.get("hermes") or {}).get("plugins") or [])
        plugin = next(
            (p for p in plugins if str(p.get("name") or "").lower() == raw_name), None
        )
        if not plugin:
            return {
                "ok": False,
                "action": "tati_run_plugin",
                "error": f"Plugin '{raw_name}' not found.",
            }
        if not plugin.get("enabled", True):
            return {
                "ok": False,
                "action": "tati_run_plugin",
                "error": f"Plugin '{raw_name}' is currently disabled.",
            }

        ptype = plugin.get("plugin_type")
        if ptype not in ("http_tool", "webhook"):
            return {
                "ok": True,
                "action": "tati_run_plugin",
                "needs_followup": True,
                "name": plugin["name"],
                "plugin_type": ptype,
                "instructions": plugin.get("instructions") or "",
                "package_ref": plugin.get("package_ref") or "",
            }

        url = str(plugin.get("endpoint_url") or "").strip()
        from shared.url_safety import validate_outbound_url

        is_safe, reason_or_url = validate_outbound_url(url)
        if not is_safe:
            return {
                "ok": False,
                "action": "tati_run_plugin",
                "error": f"Blocked unsafe plugin endpoint_url: {reason_or_url}",
            }

        method = str(plugin.get("method") or "POST").upper()
        headers = {"Accept": "application/json", "Content-Type": "application/json"}
        if isinstance(plugin.get("headers"), dict):
            headers.update({str(k): str(v) for k, v in plugin["headers"].items()})

        body_data = (
            payload.get("payload")
            if isinstance(payload.get("payload"), dict)
            else payload.get("data")
        )
        query_params = (
            payload.get("query_params")
            if isinstance(payload.get("query_params"), dict)
            else None
        )

        try:
            with httpx.Client(timeout=30.0, follow_redirects=False) as client:
                req_kwargs: Dict[str, Any] = {"headers": headers}
                if query_params:
                    req_kwargs["params"] = query_params
                if method != "GET" and body_data is not None:
                    req_kwargs["json"] = body_data
                elif method == "POST" and body_data is None:
                    req_kwargs["json"] = {
                        "source": "tati_ai_plugin",
                        "plugin": plugin["name"],
                        "user": getattr(user, "username", ""),
                    }
                resp = client.request(method, url, **req_kwargs)
                ct = (resp.headers.get("content-type") or "").lower()
                out_data = resp.json() if "application/json" in ct else resp.text[:4000]
                return {
                    "ok": resp.status_code < 400,
                    "action": "tati_run_plugin",
                    "needs_followup": True,
                    "name": plugin["name"],
                    "status_code": resp.status_code,
                    "response": out_data,
                }
        except Exception as exc:
            return {
                "ok": False,
                "action": "tati_run_plugin",
                "error": f"Plugin '{plugin['name']}' call failed: {exc}",
            }

    @classmethod
    def test_instinct_connection(
        cls,
        user,
        *,
        override_url: Optional[str] = None,
        override_key: Optional[str] = None,
        override_protocol: Optional[str] = None,
    ) -> Dict[str, Any]:
        from shared.integrations_service import StaffIntegrationsService

        cfg = StaffIntegrationsService.get_public_config(user)
        inst = (cfg.get("hermes") or {}).get("instinct") or {}
        base_url = str(override_url or inst.get("api_url") or "").strip().rstrip("/")
        protocol = (
            str(override_protocol or inst.get("protocol") or "auto").strip().lower()
        )
        api_key = str(override_key or "").strip()
        if not api_key or "••••" in api_key:
            api_key = StaffIntegrationsService.get_decrypted_secret(
                user, "instinct_api_key"
            )

        if not base_url:
            return {
                "ok": False,
                "error": "Instinct API / MCP URL is not configured yet.",
            }

        from shared.url_safety import validate_outbound_url

        is_safe, reason_or_url = validate_outbound_url(base_url)
        if not is_safe:
            return {
                "ok": False,
                "error": f"Blocked unsafe Instinct URL: {reason_or_url}",
            }

        headers = {"Accept": "application/json", "Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

        try:
            with httpx.Client(timeout=10.0, follow_redirects=False) as client:
                if protocol == "mcp_http" or base_url.endswith("/mcp"):
                    res = client.post(
                        base_url,
                        headers=headers,
                        json={
                            "jsonrpc": "2.0",
                            "id": 1,
                            "method": "initialize",
                            "params": {
                                "protocolVersion": "2024-11-05",
                                "capabilities": {},
                                "clientInfo": {
                                    "name": "tati-ai-hermes",
                                    "version": "1.0.0",
                                },
                            },
                        },
                    )
                    if res.status_code == 200:
                        return {
                            "ok": True,
                            "protocol": "mcp_http",
                            "status_code": 200,
                            "detail": "Connected to Instinct via MCP JSON-RPC.",
                            "response": res.json() if res.text else {},
                        }
                    return {
                        "ok": False,
                        "status_code": res.status_code,
                        "error": res.text[:300],
                    }

                for path in ("/health", "/v1/models", ""):
                    try:
                        res = client.get(f"{base_url}{path}", headers=headers)
                        if res.status_code < 400:
                            return {
                                "ok": True,
                                "protocol": protocol,
                                "endpoint_checked": f"{base_url}{path}",
                                "status_code": res.status_code,
                                "detail": f"Connected to {inst.get('name') or 'Instinct'} ({res.status_code}).",
                            }
                    except Exception:
                        continue
                return {
                    "ok": False,
                    "error": f"Could not verify health endpoint at {base_url}. Check URL, protocol, and token.",
                }
        except Exception as exc:
            return {
                "ok": False,
                "error": f"Connection error contacting Instinct: {exc}",
            }

    @classmethod
    def _delegate_to_instinct(cls, user, payload: Dict[str, Any]) -> Dict[str, Any]:
        from shared.integrations_service import StaffIntegrationsService

        cfg = StaffIntegrationsService.get_public_config(user)
        inst = (cfg.get("hermes") or {}).get("instinct") or {}
        agent_name = str(inst.get("name") or "Instinct").strip()
        base_url = str(inst.get("api_url") or "").strip().rstrip("/")
        protocol = str(inst.get("protocol") or "auto").strip().lower()
        api_key = StaffIntegrationsService.get_decrypted_secret(
            user, "instinct_api_key"
        )

        task_prompt = str(
            payload.get("task") or payload.get("prompt") or payload.get("message") or ""
        ).strip()
        tool_name = str(payload.get("tool") or "").strip()
        tool_args = (
            payload.get("arguments")
            if isinstance(payload.get("arguments"), dict)
            else {}
        )

        # Prepend any custom skills & prompt_extension plugins targeted at 'instinct'
        inst_context_blocks: List[str] = []
        for sk in (cfg.get("hermes") or {}).get("custom_skills") or []:
            if sk.get("enabled", True) and "instinct" in (
                sk.get("target_agents") or []
            ):
                inst_context_blocks.append(
                    f"[Skill: {sk['name']}] {str(sk.get('content') or '')[:1000]}"
                )
        for plg in (cfg.get("hermes") or {}).get("plugins") or []:
            if (
                plg.get("enabled", True)
                and plg.get("plugin_type") == "prompt_extension"
                and "instinct" in (plg.get("target_agents") or [])
            ):
                inst_context_blocks.append(
                    f"[Plugin: {plg['name']}] {str(plg.get('instructions') or '')[:1000]}"
                )
        if inst_context_blocks and task_prompt:
            task_prompt = (
                "Active Tati_AI Agent Skills/Plugins:\n"
                + "\n".join(inst_context_blocks)
                + "\n\nTask:\n"
                + task_prompt
            )

        if not inst.get("enabled") or not base_url:
            return {
                "ok": False,
                "action": "instinct_delegate",
                "error": (
                    f"{agent_name} agent is not connected yet. Configure the {agent_name} API/MCP URL "
                    "in Config -> Notion & Hermes Setup -> External Agent (Instinct) & MCP."
                ),
            }
        if not task_prompt and not tool_name:
            return {
                "ok": False,
                "action": "instinct_delegate",
                "error": "Provide 'task' (or 'tool') for Instinct.",
            }

        from shared.url_safety import validate_outbound_url

        is_safe, reason_or_url = validate_outbound_url(base_url)
        if not is_safe:
            return {
                "ok": False,
                "action": "instinct_delegate",
                "error": f"Blocked unsafe Instinct URL: {reason_or_url}",
            }

        headers = {"Accept": "application/json", "Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

        try:
            with httpx.Client(timeout=90.0, follow_redirects=False) as client:
                # 1. MCP HTTP JSON-RPC mode
                if protocol == "mcp_http" or base_url.endswith("/mcp"):
                    rpc_body = (
                        {
                            "jsonrpc": "2.0",
                            "id": 1,
                            "method": "tools/call",
                            "params": {"name": tool_name, "arguments": tool_args},
                        }
                        if tool_name
                        else {
                            "jsonrpc": "2.0",
                            "id": 1,
                            "method": "tools/call",
                            "params": {
                                "name": "chat",
                                "arguments": {"message": task_prompt},
                            },
                        }
                    )
                    res = client.post(base_url, headers=headers, json=rpc_body)
                    if res.status_code == 200:
                        return {
                            "ok": True,
                            "action": "instinct_delegate",
                            "needs_followup": True,
                            "agent": agent_name,
                            "protocol": "mcp_http",
                            "result": res.json(),
                        }
                    return {
                        "ok": False,
                        "action": "instinct_delegate",
                        "error": f"{agent_name} MCP returned {res.status_code}: {res.text[:300]}",
                    }

                # 2. OpenAI-compatible (/v1/chat/completions)
                if protocol == "openai_compatible" or base_url.endswith(
                    "/v1/chat/completions"
                ):
                    target = (
                        base_url
                        if base_url.endswith("/v1/chat/completions")
                        else f"{base_url}/v1/chat/completions"
                    )
                    res = client.post(
                        target,
                        headers=headers,
                        json={
                            "model": str(inst.get("model") or "instinct"),
                            "messages": [{"role": "user", "content": task_prompt}],
                            "stream": False,
                        },
                    )
                    if res.status_code == 200:
                        data = res.json()
                        reply = ""
                        choices = data.get("choices") or []
                        if choices and isinstance(choices[0], dict):
                            reply = str(
                                (choices[0].get("message") or {}).get("content") or ""
                            )
                        return {
                            "ok": True,
                            "action": "instinct_delegate",
                            "needs_followup": True,
                            "agent": agent_name,
                            "protocol": "openai_compatible",
                            "reply": reply or str(data)[:4000],
                        }
                    return {
                        "ok": False,
                        "action": "instinct_delegate",
                        "error": f"{agent_name} returned {res.status_code}: {res.text[:300]}",
                    }

                # 3. Webhook mode (direct POST to exact URL)
                if protocol == "webhook":
                    res = client.post(
                        base_url,
                        headers=headers,
                        json={
                            "source": "tati_ai_hermes",
                            "user": getattr(user, "username", ""),
                            "task": task_prompt,
                            "message": task_prompt,
                            "timestamp": datetime.now(timezone.utc).isoformat(),
                        },
                    )
                    if res.status_code < 400:
                        body_out = (
                            res.json()
                            if "application/json"
                            in (res.headers.get("content-type") or "")
                            else res.text[:4000]
                        )
                        return {
                            "ok": True,
                            "action": "instinct_delegate",
                            "needs_followup": True,
                            "agent": agent_name,
                            "protocol": "webhook",
                            "reply": body_out,
                        }
                    return {
                        "ok": False,
                        "action": "instinct_delegate",
                        "error": f"{agent_name} webhook returned {res.status_code}: {res.text[:300]}",
                    }

                # 4. Auto / Open-Instinct (/chat -> fallback /v1/chat/completions)
                chat_target = (
                    base_url if base_url.endswith("/chat") else f"{base_url}/chat"
                )
                res = client.post(
                    chat_target,
                    headers=headers,
                    json={
                        "message": task_prompt,
                        "prompt": task_prompt,
                        "user": getattr(user, "username", ""),
                    },
                )
                if res.status_code == 404 and protocol == "auto":
                    res = client.post(
                        f"{base_url}/v1/chat/completions",
                        headers=headers,
                        json={
                            "model": str(inst.get("model") or "instinct"),
                            "messages": [{"role": "user", "content": task_prompt}],
                            "stream": False,
                        },
                    )
                if res.status_code < 400:
                    data = (
                        res.json()
                        if "application/json" in (res.headers.get("content-type") or "")
                        else {"reply": res.text[:4000]}
                    )
                    reply = ""
                    if isinstance(data, dict):
                        reply = str(
                            data.get("reply")
                            or data.get("response")
                            or data.get("output")
                            or (
                                (data.get("choices") or [{}])[0]
                                .get("message", {})
                                .get("content")
                                if data.get("choices")
                                else ""
                            )
                            or ""
                        )
                    return {
                        "ok": True,
                        "action": "instinct_delegate",
                        "needs_followup": True,
                        "agent": agent_name,
                        "protocol": protocol,
                        "reply": reply or str(data)[:4000],
                    }
                return {
                    "ok": False,
                    "action": "instinct_delegate",
                    "error": f"{agent_name} returned HTTP {res.status_code}: {res.text[:300]}",
                }
        except Exception as exc:
            return {
                "ok": False,
                "action": "instinct_delegate",
                "error": f"Failed contacting {agent_name}: {exc}",
            }
