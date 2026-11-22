import logging
import os
import re
import threading
import uuid
from typing import Any, Dict, List

logger = logging.getLogger(__name__)

_MD_IMAGE_RE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_HTML_IMG_RE = re.compile(r"<img\b[^>]*>", re.IGNORECASE)
_RAW_URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)

_STEP_ROUTE_DEFAULTS = {
    "grammar": "/activities?tab=grammar",
    "vocabulary": "/activities?tab=vocabulary",
    "reading": "/activities?tab=reading",
    "listening": "/activities?tab=listening",
    "flashcards": "/activities?tab=flashcards",
    "games": "/activities?tab=games",
    "news": "/activities?tab=news",
    "simulations": "/voice",
    "speaking": "/voice",
    "voice": "/voice",
    "pronunciation": "/pronunciation",
    "chat": "/chat",
    "writing": "/chat",
}


def _clean_flashcard_text(text: Any) -> str:
    """
    Removes any Markdown images (![alt](url)), HTML <img> tags, or raw URLs
    that an LLM might accidentally embed inside flashcard text/explanations.
    """
    raw = str(text or "")
    cleaned = _MD_IMAGE_RE.sub("", raw)
    cleaned = _HTML_IMG_RE.sub("", cleaned)
    cleaned = _RAW_URL_RE.sub("", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def _is_owned_media_url(url: str) -> bool:
    u = (url or "").strip().lower()
    if not u:
        return False
    return (
        "/media/flashcard_images/" in u
        or "res.cloudinary.com/" in u
    )


def _normalize_flashcard_items(
    raw_cards: Any,
    topic: str,
    use_colab_images: bool = True,
) -> List[Dict[str, Any]]:
    """
    Normalizes AI-generated cards into the exact format used by Tati_AI's
    FlashcardsSection and FlashcardsPlayerView:
      - front: English target word/phrase (clean text, never contains markdown images/URLs)
      - explanation / back: clean English explanation (NEVER contains ![...](...) or URLs)
      - options: [front, d1, d2, d3] (always 4 distinct options containing `front`)
      - distractors: [d1, d2, d3]
      - image_url: empty until background Google Colab GPU generates & attaches the WebP
        (unless an already-persisted owned media URL was explicitly provided)
      - image_prompt: clean English photorealistic visual prompt (no text in image) for Colab SDXL-Turbo
    """
    if not isinstance(raw_cards, list):
        return []

    normalized: List[Dict[str, Any]] = []
    seen_fronts: set[str] = set()

    for item in raw_cards[:20]:
        if not isinstance(item, dict):
            continue
        front = _clean_flashcard_text(item.get("front") or item.get("term") or item.get("word") or "")
        if not front or front.lower() in seen_fronts:
            continue
        seen_fronts.add(front.lower())

        explanation = _clean_flashcard_text(
            item.get("explanation") or item.get("back") or item.get("definition") or ""
        )

        raw_distractors = item.get("distractors") if isinstance(item.get("distractors"), list) else []
        raw_options = item.get("options") if isinstance(item.get("options"), list) else []

        distractors: List[str] = []
        seen_d: set[str] = {front.lower()}
        for cand in (raw_distractors + raw_options):
            clean_c = _clean_flashcard_text(cand)
            if not clean_c or clean_c.lower() in seen_d:
                continue
            seen_d.add(clean_c.lower())
            distractors.append(clean_c)
            if len(distractors) >= 3:
                break

        raw_img_url = str(item.get("image_url") or "").strip()
        if use_colab_images:
            # Never keep random Unsplash/external placeholder URLs — Colab GPU generates clean WebPs
            img_url = raw_img_url if _is_owned_media_url(raw_img_url) else ""
        else:
            img_url = raw_img_url if raw_img_url.startswith(("http://", "https://", "/media/")) else ""

        image_prompt = _clean_flashcard_text(item.get("image_prompt") or item.get("visual_prompt") or "")
        if not image_prompt:
            topic_hint = f" in the context of {topic}" if topic else ""
            image_prompt = (
                f"Clean bright realistic educational photograph illustrating '{front}'{topic_hint}, "
                "centered clear subject, natural daylight, uncluttered background, no text, no letters, no watermark"
            )

        normalized.append(
            {
                "front": front,
                "back": explanation,
                "explanation": explanation,
                "options": [front] + distractors[:3],
                "distractors": distractors[:3],
                "image_url": img_url,
                "image_prompt": image_prompt,
            }
        )

    # Guarantee every card has 3 distinct distractors by borrowing from sibling cards in the same deck if needed
    all_fronts = [c["front"] for c in normalized]
    for card in normalized:
        if len(card["distractors"]) < 3:
            existing_lower = {card["front"].lower()} | {d.lower() for d in card["distractors"]}
            for cand in all_fronts:
                if len(card["distractors"]) >= 3:
                    break
                if cand.lower() not in existing_lower:
                    card["distractors"].append(cand)
                    existing_lower.add(cand.lower())
            card["options"] = [card["front"]] + card["distractors"][:3]

    return normalized


def _dispatch_module_colab_images_background(module_id: str) -> Dict[str, Any]:
    """
    Queues background Google Colab GPU image generation for a newly created Module deck.
    Never blocks the HTTP response: uses Celery when enabled, or a background thread fallback.
    """
    from shared.colab_runner import ColabRunner
    from apps.activities.tasks import generate_module_flashcard_images_colab_task

    use_celery = str(os.getenv("USE_CELERY", "false")).strip().lower() in ("1", "true", "yes", "on")
    colab_enabled = ColabRunner.is_enabled()

    if not colab_enabled and not ColabRunner.is_available():
        return {
            "status": "colab_disabled_in_env",
            "queued": False,
            "message": (
                "Clean English image_prompt saved on every card. Google Colab CLI is disabled in this environment "
                "(enable COLAB_CLI_ENABLED=true on the worker to auto-generate GPU images in background)."
            ),
        }

    if use_celery:
        try:
            task = generate_module_flashcard_images_colab_task.delay(str(module_id), overwrite=False)
            return {
                "status": "queued",
                "queued": True,
                "task_id": str(getattr(task, "id", "")),
                "message": "Google Colab GPU background image generation queued (~40-60s). Images will update automatically.",
            }
        except Exception as exc:
            logger.warning(f"[Hermes] Celery dispatch for Colab module images failed ({exc}); using thread fallback.")

    def _run_bg():
        try:
            generate_module_flashcard_images_colab_task(str(module_id), overwrite=False)
        except Exception as exc:
            logger.warning(f"[Hermes] Background Colab module images thread failed: {exc}")

    t = threading.Thread(target=_run_bg, name=f"colab-mod-{str(module_id)[:8]}", daemon=True)
    t.start()
    return {
        "status": "queued",
        "queued": True,
        "message": "Google Colab GPU background image generation started (~40-60s). Images will update automatically.",
    }


class HermesTatiToolExecutor:
    """
    Executes real Tati_AI system API/service actions & per-account Notion actions
    on behalf of an authenticated staff user (Teacher Tatiana or Programmer).
    Strictly honors Teacher Tatiana's safety guardrails:
      - Never exposes financial/payment data
      - Never alters student CEFR levels autonomously
      - Never marks student activities as completed (preserve_student_progress=True)
      - Defaults creations to draft/locked (is_published=False / is_unlocked_for_student=False)
      - Uses strictly the authenticated user's own Notion token
    """

    @classmethod
    def execute(
        cls,
        user,
        action_obj: Dict[str, Any],
        notion_token: str = "",
        notion_cfg: Dict[str, Any] | None = None,
        live_items: List[Dict[str, Any]] | None = None,
    ) -> Dict[str, Any]:
        act = str(action_obj.get("action") or "").strip().lower()
        notion_cfg = notion_cfg or {}
        live_items = live_items or []

        # === 1. TATI_AI SYSTEM CREATION & MANAGEMENT TOOLS ===

        if act in ("tati_create_flashcard_deck", "create_flashcard_deck", "create_flashcards"):
            return cls._create_flashcard_deck(action_obj)

        if act in ("tati_create_simulation", "create_simulation"):
            return cls._create_simulation(action_obj)

        if act in ("tati_create_game", "create_game"):
            return cls._create_game(action_obj)

        if act in ("tati_create_news", "create_news"):
            return cls._create_news(action_obj)

        if act in ("tati_get_catalog", "get_catalog", "tati_list_materials"):
            return cls._get_catalog(action_obj)

        if act in (
            "tati_propose_learning_trail",
            "tati_create_learning_trail",
            "create_learning_trail",
            "propose_learning_trail",
        ):
            return cls._propose_learning_trail(user, action_obj)

        if act in ("tati_list_students", "list_students"):
            return cls._list_students(action_obj)

        if act in ("tati_get_student_context", "get_student_context"):
            return cls._get_student_context(action_obj)

        if act in ("tati_generate_student_exam", "generate_student_exam"):
            return cls._generate_student_exam(user, action_obj)

        # === 2. NOTION READ / SEARCH (CONTENT SOURCE) ===

        if act in ("notion_read_page", "read_page"):
            if not notion_token:
                return {"ok": False, "action": act, "error": "Notion API key is not configured for this account."}
            from shared.notion_client import NotionClient

            page_id = str(action_obj.get("page_id") or "").strip()
            if not page_id and action_obj.get("title"):
                q = str(action_obj["title"]).strip().lower()
                for it in live_items:
                    if q in (it.get("title") or "").lower():
                        page_id = it.get("page_id", "")
                        break
            res = NotionClient.read_page_content(token=notion_token, page_id=page_id)
            res["action"] = "notion_read_page"
            res["needs_followup"] = True
            return res

        if act in ("notion_search", "search_pages"):
            if not notion_token:
                return {"ok": False, "action": act, "error": "Notion API key is not configured for this account."}
            from shared.notion_client import NotionClient

            q = str(action_obj.get("query") or "").strip()
            found = NotionClient.list_all_accessible_items(token=notion_token, max_items=50, query=q)
            return {
                "ok": True,
                "action": "notion_search",
                "needs_followup": True,
                "query": q,
                "count": len(found),
                "results": [
                    {
                        "page_id": it["page_id"],
                        "title": it["title"],
                        "parent_title": it.get("parent_title", ""),
                        "resource_type": it.get("resource_type", "page"),
                        "is_wiki": it.get("is_wiki", False),
                        "url": it.get("url", ""),
                    }
                    for it in found[:15]
                ],
            }

        # === 3. EXPLICIT NOTION WRITE (ONLY WHEN USER EXPLICITLY ASKS TO CREATE IN NOTION) ===

        if act in ("notion_create_page", "create_page"):
            if not notion_token:
                return {"ok": False, "action": act, "error": "Notion API key is not configured for this account."}
            from shared.notion_client import NotionClient

            parent_id = str(action_obj.get("parent_page_id") or "").strip()
            parent_type = str(action_obj.get("parent_type") or "page_id").strip()
            if not parent_id:
                parent_id = str(notion_cfg.get("default_parent_page_id") or "").strip()
            if not parent_id:
                mapped = [p for p in (notion_cfg.get("pages") or []) if isinstance(p, dict) and p.get("page_id")]
                if mapped:
                    parent_id = str(mapped[0]["page_id"])
                    parent_type = "database_id" if mapped[0].get("resource_type") == "database" else "page_id"
                elif live_items:
                    parent_id = str(live_items[0]["page_id"])
                    parent_type = "database_id" if live_items[0].get("resource_type") == "database" else "page_id"
            res = NotionClient.create_page(
                token=notion_token,
                parent_page_id=parent_id,
                title=str(action_obj.get("title") or "Untitled from Hermes"),
                markdown_content=str(action_obj.get("markdown") or action_obj.get("content") or ""),
                parent_type=parent_type,
                cache_key_user=getattr(user, "username", None),
            )
            res["action"] = "notion_create_page"
            return res

        if act in ("notion_append_blocks", "append_blocks"):
            if not notion_token:
                return {"ok": False, "action": act, "error": "Notion API key is not configured for this account."}
            from shared.notion_client import NotionClient

            res = NotionClient.append_blocks(
                token=notion_token,
                page_id=str(action_obj.get("page_id") or ""),
                markdown_content=str(action_obj.get("markdown") or action_obj.get("content") or ""),
            )
            res["action"] = "notion_append_blocks"
            return res

        return {"ok": False, "action": act, "error": f"Unknown tool action: '{act}'"}

    @classmethod
    def _create_flashcard_deck(cls, payload: Dict[str, Any]) -> Dict[str, Any]:
        from apps.dashboard.services import DashboardService

        title = _clean_flashcard_text(payload.get("title") or "Vocabulary Flashcards")[:180]
        level = str(payload.get("level") or "A2").strip().upper()
        if level not in ("A1", "A2", "B1", "B2", "C1", "C2", "ALL"):
            level = "A2"
        description = _clean_flashcard_text(payload.get("description") or "")[:500]
        # Default to draft (is_published=False) for teacher review unless explicitly published
        is_published = bool(payload.get("is_published", False))
        # Always generate didactic flashcard images via Google Colab GPU in background unless explicitly disabled
        generate_images = bool(payload.get("generate_images", payload.get("with_images", True)))
        raw_cards = payload.get("cards") or payload.get("flashcards") or []
        cards = _normalize_flashcard_items(
            raw_cards,
            topic=title,
            use_colab_images=generate_images,
        )

        if not cards:
            return {
                "ok": False,
                "action": "tati_create_flashcard_deck",
                "error": "No valid flashcards provided in 'cards' array.",
            }

        created = DashboardService.create_flashcard_deck(
            {
                "title": title,
                "level": level,
                "levels": [level],
                "description": description,
                "flashcards": cards,
                "cards": cards,
                "is_published": is_published,
            }
        )
        module_id = str(created.get("id") or "")
        colab_info: Dict[str, Any] = {"status": "skipped", "queued": False, "message": ""}
        if generate_images and module_id:
            colab_info = _dispatch_module_colab_images_background(module_id)

        return {
            "ok": True,
            "action": "tati_create_flashcard_deck",
            "id": module_id,
            "title": created.get("title") or title,
            "level": level,
            "card_count": created.get("card_count", len(cards)),
            "is_published": is_published,
            "status_label": "Published" if is_published else "Draft",
            "colab_images_status": colab_info.get("status"),
            "colab_images_queued": bool(colab_info.get("queued")),
            "colab_images_message": colab_info.get("message", ""),
            "dashboard_url": "/dashboard?tab=flashcards",
            "dashboard_label": "Open in Flashcards",
        }

    @classmethod
    def _create_simulation(cls, payload: Dict[str, Any]) -> Dict[str, Any]:
        from apps.dashboard.services import DashboardService

        name = str(payload.get("name") or payload.get("title") or "English Roleplay Simulation").strip()[:180]
        level = str(payload.get("level") or payload.get("difficulty") or "B1").strip().upper()
        levels = payload.get("levels") if isinstance(payload.get("levels"), list) and payload.get("levels") else [level]
        is_published = bool(payload.get("is_published", False))

        created = DashboardService.create_simulation(
            {
                "name": name,
                "description": str(payload.get("description") or "").strip()[:600],
                "difficulty": level,
                "levels": levels,
                "system_prompt": str(payload.get("system_prompt") or f"You are roleplaying in English: {name}.").strip(),
                "initial_message": str(payload.get("initial_message") or "").strip(),
                "emoji": str(payload.get("emoji") or "🎭").strip()[:8],
                "is_published": is_published,
            }
        )
        return {
            "ok": True,
            "action": "tati_create_simulation",
            "id": created.get("id"),
            "title": created.get("name") or name,
            "level": level,
            "is_published": is_published,
            "status_label": "Published" if is_published else "Draft",
            "dashboard_url": "/dashboard?tab=simulations",
            "dashboard_label": "Open in Simulations",
        }

    @classmethod
    def _create_game(cls, payload: Dict[str, Any]) -> Dict[str, Any]:
        from apps.dashboard.services import DashboardService

        title = str(payload.get("title") or "").strip()
        url = str(payload.get("wordwall_url") or payload.get("url") or "").strip()
        if not title or not url:
            return {
                "ok": False,
                "action": "tati_create_game",
                "error": "Both 'title' and 'wordwall_url' are required to create a game.",
            }
        is_published = bool(payload.get("is_published", False))
        created = DashboardService.create_game(
            {
                "title": title,
                "description": str(payload.get("description") or "").strip(),
                "wordwall_url": url,
                "levels": payload.get("levels") or [payload.get("level") or "ALL"],
                "is_published": is_published,
            }
        )
        return {
            "ok": True,
            "action": "tati_create_game",
            "id": created.get("id"),
            "title": created.get("title") or title,
            "is_published": is_published,
            "status_label": "Published" if is_published else "Draft",
            "dashboard_url": "/dashboard?tab=games",
            "dashboard_label": "Open in Games",
        }

    @classmethod
    def _create_news(cls, payload: Dict[str, Any]) -> Dict[str, Any]:
        from apps.dashboard.services import DashboardService

        title = str(payload.get("title") or "").strip()
        url = str(payload.get("url") or "").strip()
        if not title or not url:
            return {
                "ok": False,
                "action": "tati_create_news",
                "error": "Both 'title' and 'url' are required to create a news item.",
            }
        is_published = bool(payload.get("is_published", False))
        created = DashboardService.create_news(
            {
                "title": title,
                "url": url,
                "description": str(payload.get("description") or "").strip(),
                "levels": payload.get("levels") or [payload.get("level") or "ALL"],
                "is_published": is_published,
            }
        )
        return {
            "ok": True,
            "action": "tati_create_news",
            "id": created.get("id"),
            "title": created.get("title") or title,
            "is_published": is_published,
            "status_label": "Published" if is_published else "Draft",
            "dashboard_url": "/dashboard?tab=news",
            "dashboard_label": "Open in News",
        }

    @classmethod
    def _get_catalog(cls, payload: Dict[str, Any]) -> Dict[str, Any]:
        """
        Returns a compact catalog of existing platform activities & reference materials
        for the given CEFR level so Hermes can assemble realistic Learning Trails,
        Simulations, and Flashcard decks grounded in Tati_AI's actual content.
        """
        from apps.activities.models import CEFRReference, Game, Module, NewsItem, ScrapedActivityContent
        from apps.chat.models import CEFRSimulation, SimulationScenario

        level = str(payload.get("level") or "ALL").strip().upper()
        filter_by_level = level in ("A1", "A2", "B1", "B2", "C1", "C2")

        def _matches_level(obj_level: str, obj_levels: Any = None) -> bool:
            if not filter_by_level:
                return True
            lv = (obj_level or "").strip().upper()
            if lv in (level, "ALL", ""):
                return True
            if isinstance(obj_levels, list):
                upper_list = [str(x).strip().upper() for x in obj_levels]
                return level in upper_list or "ALL" in upper_list
            return False

        flashcard_decks: List[Dict[str, Any]] = []
        for m in Module.objects.all().order_by("-created_at")[:40]:
            if _matches_level(m.level, m.levels):
                flashcard_decks.append(
                    {
                        "id": str(m.id),
                        "title": m.title,
                        "level": m.level,
                        "card_count": len(m.flashcards or []),
                        "is_published": bool(m.is_published),
                        "route": f"/flashcards/{m.id}",
                    }
                )
            if len(flashcard_decks) >= 10:
                break

        simulations: List[Dict[str, Any]] = []
        try:
            for s in SimulationScenario.objects.all().order_by("-created_at")[:30]:
                if _matches_level(s.difficulty, s.levels):
                    simulations.append(
                        {
                            "id": str(s.id),
                            "name": s.name,
                            "level": s.difficulty or "ALL",
                            "is_published": bool(s.is_active),
                            "route": "/voice",
                        }
                    )
                if len(simulations) >= 8:
                    break
        except Exception:
            pass
        if len(simulations) < 8:
            try:
                qs_cs = CEFRSimulation.objects.all().order_by("-created_at")
                if filter_by_level:
                    qs_cs = qs_cs.filter(level__iexact=level)
                for cs in qs_cs[: 8 - len(simulations)]:
                    simulations.append(
                        {
                            "id": f"cefr_sim_{cs.id}",
                            "name": cs.topic,
                            "level": cs.level,
                            "is_published": bool(cs.is_published),
                            "route": "/voice",
                        }
                    )
            except Exception:
                pass

        scraped_by_cat: Dict[str, List[Dict[str, str]]] = {}
        try:
            sq = ScrapedActivityContent.objects.all()
            if filter_by_level:
                sq = sq.filter(level__iexact=level)
            for cat in ("grammar", "vocabulary", "reading", "listening"):
                items = list(sq.filter(category__iexact=cat).order_by("-scraped_at")[:5])
                if items:
                    scraped_by_cat[cat] = [
                        {"title": it.title or it.slug, "url": it.url}
                        for it in items
                    ]
        except Exception:
            pass

        games: List[Dict[str, Any]] = []
        try:
            for g in Game.objects.all().order_by("-created_at")[:15]:
                if _matches_level("ALL", g.levels):
                    games.append({"title": g.title, "is_published": bool(g.is_published), "route": "/activities?tab=games"})
                if len(games) >= 5:
                    break
        except Exception:
            pass

        news: List[Dict[str, Any]] = []
        try:
            for n in NewsItem.objects.all().order_by("-created_at")[:15]:
                if _matches_level("ALL", n.levels):
                    news.append({"title": n.title, "is_published": bool(n.is_published), "route": "/activities?tab=news"})
                if len(news) >= 5:
                    break
        except Exception:
            pass

        references: List[Dict[str, str]] = []
        try:
            rq = CEFRReference.objects.all()
            if filter_by_level:
                rq = rq.filter(cefr_level__iexact=level)
            for r in rq[:10]:
                references.append({"filename": r.filename, "level": r.cefr_level})
        except Exception:
            pass

        return {
            "ok": True,
            "action": "tati_get_catalog",
            "needs_followup": True,
            "level": level,
            "flashcard_decks": flashcard_decks,
            "simulations": simulations,
            "activities_by_category": scraped_by_cat,
            "games": games,
            "news": news,
            "cefr_references": references,
        }

    @classmethod
    def _propose_learning_trail(cls, staff_user, payload: Dict[str, Any]) -> Dict[str, Any]:
        """
        Creates/updates a structured English Learning Trail for a specific student OR
        for all students of a target CEFR level (e.g., A1, A2, B1, B2, C1).
        Safety guarantees:
          - Preserves existing student progress (preserve_student_progress=True)
          - Never alters any student's CEFR level
          - Saves locked/draft (is_unlocked_for_student=False) by default for teacher review
        """
        from django.contrib.auth import get_user_model
        from apps.users.learning_trails import LearningTrailService

        User = get_user_model()

        target_username = str(payload.get("username") or payload.get("student_username") or "").strip()
        target_level = str(payload.get("level") or "").strip().upper()
        raw_phases = payload.get("phases") if isinstance(payload.get("phases"), list) else []

        if not raw_phases:
            return {
                "ok": False,
                "action": "tati_propose_learning_trail",
                "error": "At least one phase with steps is required in 'phases'.",
            }

        students = []
        if target_username:
            st = User.objects.filter(username__iexact=target_username).first()
            if not st:
                return {
                    "ok": False,
                    "action": "tati_propose_learning_trail",
                    "error": f"Student '{target_username}' not found.",
                }
            students = [st]
            target_level = target_level or (st.level or "A2").upper()
        elif target_level in ("A1", "A2", "B1", "B2", "C1", "C2"):
            students = list(User.objects.filter(role="student", level__iexact=target_level).order_by("name")[:50])
            if not students:
                return {
                    "ok": False,
                    "action": "tati_propose_learning_trail",
                    "error": f"No active students found at CEFR level {target_level}. Specify a student 'username' or check available students with tati_list_students.",
                }
        else:
            return {
                "ok": False,
                "action": "tati_propose_learning_trail",
                "error": "Provide either a student 'username' or a valid CEFR 'level' (A1, A2, B1, B2, C1, C2).",
            }

        trail_title = str(payload.get("title") or f"{target_level} English Learning Trail").strip()[:180]
        teacher_notes = str(payload.get("teacher_notes") or payload.get("description") or "").strip()[:1000]
        # Default LOCKED (draft) for Teacher Tatiana's review unless explicitly unlocked
        is_unlocked = bool(payload.get("is_unlocked_for_student", False))

        normalized_phases: List[Dict[str, Any]] = []
        total_steps = 0

        for p_idx, raw_ph in enumerate(raw_phases[:8], start=1):
            if not isinstance(raw_ph, dict):
                continue
            ph_title = str(raw_ph.get("title") or f"Learning Module {p_idx}").strip()[:150]
            ph_desc = str(raw_ph.get("description") or "").strip()[:400]
            duration_days = int(raw_ph.get("duration_days") or 14)

            raw_steps = raw_ph.get("steps") if isinstance(raw_ph.get("steps"), list) else []
            norm_steps: List[Dict[str, Any]] = []
            for s_idx, raw_st in enumerate(raw_steps[:12], start=1):
                if not isinstance(raw_st, dict):
                    continue
                cat = str(raw_st.get("category") or "grammar").strip().lower()
                if cat not in _STEP_ROUTE_DEFAULTS:
                    cat = "grammar"
                st_title = str(raw_st.get("title") or f"Activity {s_idx}").strip()[:160]
                st_desc = str(raw_st.get("description") or "").strip()[:400]
                st_route = str(raw_st.get("route") or "").strip() or _STEP_ROUTE_DEFAULTS.get(cat, "/activities?tab=grammar")
                st_id = str(raw_st.get("id") or f"step-{p_idx}-{s_idx}-{uuid.uuid4().hex[:5]}").strip()
                norm_steps.append(
                    {
                        "id": st_id,
                        "category": cat,
                        "title": st_title,
                        "description": st_desc,
                        "route": st_route,
                        "target_count": max(1, int(raw_st.get("target_count") or 1)),
                        "progress": 0,
                        "status": "pending",
                        "is_completed": False,
                        "completed_at": None,
                    }
                )
            total_steps += len(norm_steps)
            raw_boss = raw_ph.get("boss_fight") if isinstance(raw_ph.get("boss_fight"), dict) else {}
            normalized_phases.append(
                {
                    "id": str(raw_ph.get("id") or f"phase-{p_idx}-{uuid.uuid4().hex[:6]}").strip(),
                    "number": p_idx,
                    "title": ph_title,
                    "description": ph_desc,
                    "duration_days": max(1, min(duration_days, 90)),
                    "status": "active" if p_idx == 1 else "locked",
                    "steps": norm_steps,
                    "boss_fight": {
                        "id": f"boss-p{p_idx}-{uuid.uuid4().hex[:4]}",
                        "title": str(raw_boss.get("title") or f"Phase {p_idx} Exam").strip()[:120],
                        "description": str(
                            raw_boss.get("description")
                            or "Custom evaluation based on this student's Learning Trail and level activities."
                        ).strip()[:400],
                        "min_score": float(raw_boss.get("min_score") or 7.0),
                        "exam_generated": False,
                        "exam_id": None,
                        "is_unlocked": False,
                        "is_completed": False,
                        "score": None,
                        "completed_at": None,
                        "teacher_feedback": None,
                        "route": "/exams",
                    },
                }
            )

        if not normalized_phases or total_steps == 0:
            return {
                "ok": False,
                "action": "tati_propose_learning_trail",
                "error": "No valid phases/steps found inside 'phases'.",
            }

        updated_students: List[str] = []
        for student in students:
            import copy

            trail_payload = {
                "trail_id": f"trail-{student.username}-{uuid.uuid4().hex[:6]}",
                "username": student.username,
                "level": (student.level or target_level or "A1").upper(),
                "title": trail_title,
                "teacher_notes": teacher_notes,
                "is_teacher_custom": True,
                "is_unlocked_for_student": is_unlocked,
                "phases": copy.deepcopy(normalized_phases),
            }
            LearningTrailService.save_student_trail(
                teacher_user=staff_user,
                student_username=student.username,
                trail_data=trail_payload,
                preserve_student_progress=True,
            )
            updated_students.append(student.username)

        return {
            "ok": True,
            "action": "tati_propose_learning_trail",
            "title": trail_title,
            "level": target_level,
            "phase_count": len(normalized_phases),
            "step_count": total_steps,
            "updated_students": updated_students,
            "updated_count": len(updated_students),
            "is_unlocked_for_student": is_unlocked,
            "status_label": "Unlocked" if is_unlocked else "Draft (Locked for Review)",
            "dashboard_url": "/dashboard?tab=learning_trails",
            "dashboard_label": "Open in Learning Trails",
        }

    @classmethod
    def _list_students(cls, payload: Dict[str, Any]) -> Dict[str, Any]:
        from django.contrib.auth import get_user_model
        from django.db.models import Q

        User = get_user_model()
        qs = User.objects.filter(role="student")
        level = str(payload.get("level") or "").strip().upper()
        if level and level != "ALL":
            qs = qs.filter(level__iexact=level)
        search = str(payload.get("search") or "").strip()
        if search:
            qs = qs.filter(Q(username__icontains=search) | Q(name__icontains=search))

        students = []
        for u in qs.order_by("name")[:25]:
            students.append(
                {
                    "username": u.username,
                    "name": u.name or u.username,
                    "level": u.level or "A1",
                    "focus": u.focus or "General Conversation",
                    "streak_count": u.streak_count,
                    "total_xp": u.total_xp,
                }
            )
        return {
            "ok": True,
            "action": "tati_list_students",
            "needs_followup": True,
            "count": len(students),
            "students": students,
        }

    @classmethod
    def _get_student_context(cls, payload: Dict[str, Any]) -> Dict[str, Any]:
        from django.contrib.auth import get_user_model
        from apps.chat.memory_service import StudentMemoryService

        User = get_user_model()
        username = str(payload.get("username") or "").strip()
        student = User.objects.filter(username__iexact=username).first()
        if not student:
            return {"ok": False, "action": "tati_get_student_context", "error": f"Student '{username}' not found."}

        dossier = StudentMemoryService.build_student_memory_dossier(student, max_chars=1600)
        return {
            "ok": True,
            "action": "tati_get_student_context",
            "needs_followup": True,
            "username": student.username,
            "name": student.name or student.username,
            "level": student.level or "A1",
            "streak_count": student.streak_count,
            "dossier": dossier or "No activity history recorded yet.",
        }

    @classmethod
    def _generate_student_exam(cls, staff_user, payload: Dict[str, Any]) -> Dict[str, Any]:
        from apps.activities.admin_exam_review import AdminExamReviewService

        username = str(payload.get("username") or "").strip()
        if not username:
            return {"ok": False, "action": "tati_generate_student_exam", "error": "Student 'username' is required."}
        try:
            res = AdminExamReviewService.generate_student_exam(
                username=username,
                reviewer=getattr(staff_user, "username", "hermes"),
            )
            return {
                "ok": True,
                "action": "tati_generate_student_exam",
                "username": username,
                "title": f"Trimestral Exam for @{username}",
                "status_label": "Pending Teacher Review",
                "dashboard_url": f"/dashboard?tab=exams&student={username}",
                "dashboard_label": "Review in Exams",
                "details": str(res.get("message") or "Exam generated")[:200] if isinstance(res, dict) else "Exam generated",
            }
        except Exception as e:
            return {"ok": False, "action": "tati_generate_student_exam", "error": str(e)}
