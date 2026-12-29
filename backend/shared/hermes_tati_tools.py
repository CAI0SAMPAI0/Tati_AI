import logging
import os
import re
import threading
import uuid
from typing import Any, Dict, List, Optional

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


_VALID_CEFR_ORDER = ("A1", "A2", "B1", "B2", "C1", "C2")


def _parse_cefr_levels(
    raw_levels: Any = None,
    raw_level: Any = None,
    default: str = "A2",
) -> tuple[str, List[str]]:
    """
    Parses one or multiple CEFR levels from either a list (`["A1", "A2", "B1"]`)
    or a string (`"A1, A2 e B1"`, `"A1/A2/B1"`, `"ALL"`).
    Returns `(primary_level, levels_list)` preserving CEFR order without duplicates.
    """
    tokens: List[str] = []

    def _collect(val: Any) -> None:
        if val is None:
            return
        if isinstance(val, (list, tuple, set)):
            for item in val:
                _collect(item)
            return
        text = str(val).strip().upper()
        if not text:
            return
        # Extract explicit CEFR codes (A1..C2) anywhere in the string
        found_codes = re.findall(r"\b(A1|A2|B1|B2|C1|C2)\b", text)
        if found_codes:
            tokens.extend(found_codes)
        elif any(w in text for w in ("ALL", "TODOS", "TODAS", "ANY")):
            tokens.append("ALL")

    _collect(raw_levels)
    _collect(raw_level)

    specific = [lvl for lvl in _VALID_CEFR_ORDER if lvl in tokens]
    if specific:
        return specific[0], specific
    if "ALL" in tokens:
        return "ALL", ["ALL"]
    clean_default = str(default or "A2").strip().upper()
    if clean_default not in (*_VALID_CEFR_ORDER, "ALL"):
        clean_default = "A2"
    return clean_default, [clean_default]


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
    return "/media/flashcard_images/" in u or "res.cloudinary.com/" in u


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
        front = _clean_flashcard_text(
            item.get("front") or item.get("term") or item.get("word") or ""
        )
        if not front or front.lower() in seen_fronts:
            continue
        seen_fronts.add(front.lower())

        explanation = _clean_flashcard_text(
            item.get("explanation") or item.get("back") or item.get("definition") or ""
        )

        raw_distractors = (
            item.get("distractors") if isinstance(item.get("distractors"), list) else []
        )
        raw_options = (
            item.get("options") if isinstance(item.get("options"), list) else []
        )

        distractors: List[str] = []
        seen_d: set[str] = {front.lower()}
        for cand in raw_distractors + raw_options:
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
            img_url = (
                raw_img_url
                if raw_img_url.startswith(("http://", "https://", "/media/"))
                else ""
            )

        image_prompt = _clean_flashcard_text(
            item.get("image_prompt") or item.get("visual_prompt") or ""
        )
        # Se não vier prompt visual concreto, deixamos vazio para o rewriter semântico de `colab_images.py`
        # traduzir regras de gramática / frases abstratas em cenas fotográficas literais sem texto!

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
            existing_lower = {card["front"].lower()} | {
                d.lower() for d in card["distractors"]
            }
            for cand in all_fronts:
                if len(card["distractors"]) >= 3:
                    break
                if cand.lower() not in existing_lower:
                    card["distractors"].append(cand)
                    existing_lower.add(cand.lower())
            card["options"] = [card["front"]] + card["distractors"][:3]

    return normalized


def _dispatch_module_colab_images_background(
    module_id: str, overwrite: bool = False
) -> Dict[str, Any]:
    """
    Queues background Google Colab GPU image generation for a Module deck.
    Persists immediate `queued` status in Redis + emits WebSocket so FlashcardsSection displays
    a live progress badge instead of looking empty while the Colab GPU boots (~60-120s).
    """
    import time as _time
    from shared.colab_runner import ColabRunner
    from apps.activities.tasks import (
        generate_module_flashcard_images_colab_task,
        set_module_colab_img_status,
    )

    use_celery = str(os.getenv("USE_CELERY", "false")).strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    )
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

    set_module_colab_img_status(
        str(module_id),
        {
            "status": "queued",
            "overwrite": bool(overwrite),
            "started_at": int(_time.time()),
        },
        timeout=1800,
    )
    try:
        from apps.dashboard.services import _notify_dashboard_section

        _notify_dashboard_section(
            "flashcards",
            "colab_images_queued",
            {"id": str(module_id), "colab_images_status": "queued"},
        )
    except Exception:
        pass

    if use_celery:
        try:
            task = generate_module_flashcard_images_colab_task.delay(
                str(module_id), overwrite=bool(overwrite)
            )
            return {
                "status": "queued",
                "queued": True,
                "task_id": str(getattr(task, "id", "")),
                "message": "Google Colab GPU background image generation queued automatically. Photos will appear live when ready.",
            }
        except Exception as exc:
            logger.warning(
                f"[Hermes] Celery dispatch for Colab module images failed ({exc}); using thread fallback."
            )

    def _run_bg():
        try:
            generate_module_flashcard_images_colab_task(
                str(module_id), overwrite=bool(overwrite)
            )
        except Exception as exc:
            logger.warning(
                f"[Hermes] Background Colab module images thread failed: {exc}"
            )

    t = threading.Thread(
        target=_run_bg, name=f"colab-mod-{str(module_id)[:8]}", daemon=True
    )
    t.start()
    return {
        "status": "queued",
        "queued": True,
        "message": "Google Colab GPU background image generation started automatically. Photos will appear live when ready.",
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

        if act in (
            "tati_list_whatsapp_allowed_groups",
            "list_whatsapp_allowed_groups",
            "whatsapp_list_groups",
        ):
            return cls._list_whatsapp_allowed_groups(user)

        if act in (
            "tati_list_whatsapp_templates_and_schedules",
            "list_whatsapp_templates_and_schedules",
            "whatsapp_list_templates",
        ):
            return cls._list_whatsapp_templates_and_schedules(user)

        if act in (
            "tati_send_whatsapp_message",
            "send_whatsapp_message",
            "whatsapp_send",
        ):
            return cls._send_whatsapp_message(user, action_obj)

        if act in (
            "tati_manage_whatsapp_schedule",
            "manage_whatsapp_schedule",
            "whatsapp_create_schedule",
        ):
            return cls._manage_whatsapp_schedule(user, action_obj)

        if act in ("tati_read_uploaded_file", "read_uploaded_file"):
            from apps.notifications.services.pdf_document_builder import (
                read_uploaded_file_text,
            )

            res = read_uploaded_file_text(str(action_obj.get("file_path") or ""))
            return {**res, "action": "tati_read_uploaded_file", "needs_followup": True}

        if act in (
            "tati_generate_pdf_document",
            "generate_pdf_document",
            "create_pdf_document",
        ):
            from apps.notifications.services.pdf_document_builder import (
                generate_pdf_document,
            )

            res = generate_pdf_document(
                title=str(
                    action_obj.get("title") or "Activities – Taty's English Class"
                ),
                filename=str(action_obj.get("filename") or "Activities_Complete.pdf"),
                sections=(
                    action_obj.get("sections")
                    if isinstance(action_obj.get("sections"), list)
                    else None
                ),
                markdown_content=str(
                    action_obj.get("markdown_content")
                    or action_obj.get("content")
                    or ""
                ),
            )
            return {
                **res,
                "action": "tati_generate_pdf_document",
                "needs_followup": True,
            }

        if act in (
            "tati_export_activities_catalog_pdf",
            "export_activities_catalog_pdf",
        ):
            from apps.notifications.services.pdf_document_builder import (
                build_activities_catalog_pdf_and_text,
            )

            cats = (
                action_obj.get("categories")
                if isinstance(action_obj.get("categories"), list)
                else None
            )
            lvls = (
                action_obj.get("levels")
                if isinstance(action_obj.get("levels"), list)
                else None
            )
            res = build_activities_catalog_pdf_and_text(
                categories=cats,
                levels=lvls,
                title=str(action_obj.get("title") or "All Activities – Test English"),
                filename=str(
                    action_obj.get("filename") or "All_Activities_Test_English.pdf"
                ),
            )
            if not res.get("ok"):
                return {**res, "action": "tati_export_activities_catalog_pdf"}

            if bool(action_obj.get("send_whatsapp", False)) or any(
                action_obj.get(k)
                for k in (
                    "phone",
                    "number",
                    "group_name",
                    "group",
                    "student_username",
                    "student",
                )
            ):
                wa_payload = dict(action_obj)
                wa_payload["message"] = res.get("whatsapp_text") or ""
                wa_payload["file_path"] = res.get("file_path") or ""
                wa_payload["file_name"] = (
                    res.get("file_name") or "All_Activities_Test_English.pdf"
                )
                wa_res = cls._send_whatsapp_message(user, wa_payload)
                return {
                    **wa_res,
                    "action": "tati_export_activities_catalog_pdf",
                    "total_items": res.get("total_items"),
                    "file_name": res.get("file_name"),
                    "message": (
                        f"Catálogo completo gerado ({res.get('total_items')} atividades em {res.get('levels_count')} níveis) "
                        f"e enviado no WhatsApp com o PDF '{res.get('file_name')}'!"
                        if wa_res.get("ok")
                        else str(
                            wa_res.get("error")
                            or "Erro ao enviar catálogo no WhatsApp."
                        )
                    ),
                }
            return {
                "ok": True,
                "action": "tati_export_activities_catalog_pdf",
                "file_path": res.get("file_path"),
                "file_name": res.get("file_name"),
                "total_items": res.get("total_items"),
                "levels_count": res.get("levels_count"),
                "message": (
                    f"PDF completo '{res.get('file_name')}' gerado com {res.get('total_items')} atividades "
                    f"(file_path='{res.get('file_path')}')."
                ),
                "needs_followup": True,
            }

        if act in (
            "tati_list_flashcard_decks",
            "list_flashcard_decks",
            "tati_list_decks",
            "list_decks",
        ):
            return cls._list_flashcard_decks(action_obj)

        if act in (
            "tati_get_flashcard_deck",
            "get_flashcard_deck",
            "tati_inspect_flashcard_deck",
            "inspect_flashcard_deck",
            "get_deck",
        ):
            return cls._get_flashcard_deck(action_obj)

        if act in (
            "tati_create_flashcard_deck",
            "create_flashcard_deck",
            "create_flashcards",
        ):
            return cls._create_flashcard_deck(action_obj)

        if act in (
            "tati_update_flashcard_deck",
            "update_flashcard_deck",
            "tati_edit_flashcard_deck",
            "edit_flashcard_deck",
            "update_flashcards",
        ):
            return cls._update_flashcard_deck(action_obj)

        if act in (
            "tati_regenerate_deck_images",
            "regenerate_deck_images",
            "tati_regenerate_flashcard_images",
            "regenerate_flashcard_images",
        ):
            return cls._regenerate_deck_images(action_obj)

        if act in ("tati_create_simulation", "create_simulation"):
            return cls._create_simulation(action_obj)

        if act in ("tati_create_game", "create_game"):
            return cls._create_game(action_obj)

        if act in ("tati_create_news", "create_news"):
            return cls._create_news(action_obj)

        if act in ("tati_get_catalog", "get_catalog", "tati_list_materials"):
            return cls._get_catalog(action_obj)

        if act in (
            "tati_restore_student_trail",
            "tati_undo_student_trail",
            "restore_student_trail",
        ):
            return cls._restore_student_trail(user, action_obj)

        if act in (
            "tati_add_trail_activities",
            "tati_append_trail_activities",
            "add_trail_activities",
            "append_trail_activities",
        ):
            return cls._add_trail_activities(user, action_obj)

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

        # === 1B. EXTENDED TATI_AI ACTIVITIES, ANALYTICS, CRUD, RAG, MCP, SKILLS & INSTINCT ===
        from shared.hermes_extended_tools import HermesExtendedToolExecutor

        extended_res = HermesExtendedToolExecutor.dispatch(
            user=user,
            act=act,
            action_obj=action_obj,
        )
        if extended_res is not None:
            return extended_res

        # === 2. NOTION READ / SEARCH (CONTENT SOURCE — STRICTLY SCOPED TO SELECTED PAGES + AUTOMATIC SUBPAGES) ===

        if act in ("notion_read_page", "read_page"):
            if not notion_token:
                return {
                    "ok": False,
                    "action": act,
                    "error": "Notion API key is not configured for this account.",
                }
            from shared.integrations_service import StaffIntegrationsService
            from shared.notion_client import NotionClient

            selected_ids = StaffIntegrationsService.get_selected_notion_page_ids(
                notion_cfg
            )
            page_id = str(action_obj.get("page_id") or "").strip()
            if not page_id and action_obj.get("title"):
                q = str(action_obj["title"]).strip().lower()
                for it in live_items:
                    if q in (it.get("title") or "").lower():
                        page_id = it.get("page_id", "")
                        break
            if (
                selected_ids
                and page_id
                and not NotionClient.is_page_in_allowed_scope(
                    notion_token, page_id, selected_ids, live_items=live_items
                )
            ):
                return {
                    "ok": False,
                    "action": "notion_read_page",
                    "error": (
                        "This Notion page is outside the pages selected in Config -> Notion Integration. "
                        "Select its parent page there to grant Hermes automatic access to it and all its subpages."
                    ),
                }
            include_subpages = bool(action_obj.get("include_subpages", True))
            res = NotionClient.read_page_content(
                token=notion_token,
                page_id=page_id,
                include_subpages=include_subpages,
                max_subpages=int(action_obj.get("max_subpages") or 5),
            )
            res["action"] = "notion_read_page"
            res["needs_followup"] = True
            return res

        if act in ("notion_list_subpages", "list_subpages"):
            if not notion_token:
                return {
                    "ok": False,
                    "action": act,
                    "error": "Notion API key is not configured for this account.",
                }
            from shared.integrations_service import StaffIntegrationsService
            from shared.notion_client import NotionClient

            selected_ids = StaffIntegrationsService.get_selected_notion_page_ids(
                notion_cfg
            )
            page_id = str(action_obj.get("page_id") or "").strip()
            if not page_id and action_obj.get("title"):
                q = str(action_obj["title"]).strip().lower()
                for it in live_items:
                    if q in (it.get("title") or "").lower():
                        page_id = it.get("page_id", "")
                        break
            if (
                selected_ids
                and page_id
                and not NotionClient.is_page_in_allowed_scope(
                    notion_token, page_id, selected_ids, live_items=live_items
                )
            ):
                return {
                    "ok": False,
                    "action": "notion_list_subpages",
                    "error": "This Notion page is not enabled in Config -> Notion Integration.",
                }
            res = NotionClient.list_subpages(
                token=notion_token,
                page_id=page_id,
                max_depth=int(action_obj.get("max_depth") or 2),
                max_pages=int(action_obj.get("max_pages") or 25),
            )
            res["action"] = "notion_list_subpages"
            res["needs_followup"] = True
            return res

        if act in ("notion_search", "search_pages"):
            if not notion_token:
                return {
                    "ok": False,
                    "action": act,
                    "error": "Notion API key is not configured for this account.",
                }
            from shared.integrations_service import StaffIntegrationsService
            from shared.notion_client import NotionClient

            selected_ids = StaffIntegrationsService.get_selected_notion_page_ids(
                notion_cfg
            )
            q = str(action_obj.get("query") or "").strip()
            found_all = NotionClient.list_all_accessible_items(
                token=notion_token, max_items=150, query=q or None
            )
            if selected_ids:
                # Merge live_items so ancestor hierarchy resolves cleanly even on narrow search queries
                merged_for_hierarchy = {
                    NotionClient.normalize_id(it.get("page_id", "")): it
                    for it in live_items
                    if isinstance(it, dict)
                }
                for it in found_all:
                    nid = NotionClient.normalize_id(it.get("page_id", ""))
                    if nid and nid not in merged_for_hierarchy:
                        merged_for_hierarchy[nid] = it
                allowed_ids = {
                    NotionClient.normalize_id(it.get("page_id", ""))
                    for it in NotionClient.filter_items_by_selected_roots(
                        list(merged_for_hierarchy.values()), selected_ids
                    )
                }
                found = [
                    it
                    for it in found_all
                    if NotionClient.normalize_id(it.get("page_id", "")) in allowed_ids
                ]
            else:
                found = found_all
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
                return {
                    "ok": False,
                    "action": act,
                    "error": "Notion API key is not configured for this account.",
                }
            from shared.notion_client import NotionClient

            parent_id = str(action_obj.get("parent_page_id") or "").strip()
            parent_type = str(action_obj.get("parent_type") or "page_id").strip()
            if not parent_id:
                parent_id = str(notion_cfg.get("default_parent_page_id") or "").strip()
            if not parent_id:
                mapped = [
                    p
                    for p in (notion_cfg.get("pages") or [])
                    if isinstance(p, dict) and p.get("page_id")
                ]
                if mapped:
                    parent_id = str(mapped[0]["page_id"])
                    parent_type = (
                        "database_id"
                        if mapped[0].get("resource_type") == "database"
                        else "page_id"
                    )
                elif live_items:
                    parent_id = str(live_items[0]["page_id"])
                    parent_type = (
                        "database_id"
                        if live_items[0].get("resource_type") == "database"
                        else "page_id"
                    )
            res = NotionClient.create_page(
                token=notion_token,
                parent_page_id=parent_id,
                title=str(action_obj.get("title") or "Untitled from Hermes"),
                markdown_content=str(
                    action_obj.get("markdown") or action_obj.get("content") or ""
                ),
                parent_type=parent_type,
                cache_key_user=getattr(user, "username", None),
            )
            res["action"] = "notion_create_page"
            return res

        if act in ("notion_append_blocks", "append_blocks"):
            if not notion_token:
                return {
                    "ok": False,
                    "action": act,
                    "error": "Notion API key is not configured for this account.",
                }
            from shared.notion_client import NotionClient

            res = NotionClient.append_blocks(
                token=notion_token,
                page_id=str(action_obj.get("page_id") or ""),
                markdown_content=str(
                    action_obj.get("markdown") or action_obj.get("content") or ""
                ),
            )
            res["action"] = "notion_append_blocks"
            return res

        # === PHASE 2 TOOLS (GOALS, CO-CREATE TRAIL, POST-CLASS 30S, PRE-CLASS BRIEFING, CALENDAR, INBOX) ===

        if act in ("tati_manage_student_goals", "manage_student_goals"):
            from shared.agent_phase2_service import StudentGoalsService

            uname = str(action_obj.get("username") or "").strip()
            mode = str(action_obj.get("mode") or "").strip().lower()
            has_write_fields = any(
                action_obj.get(k) is not None
                for k in (
                    "macro_objective",
                    "target_date",
                    "weekly_sessions_target",
                    "weekly_minutes_target",
                    "focus_skills",
                    "study_goals",
                    "teacher_notes",
                    "custom_prompt",
                )
            )
            if mode == "set" or (mode != "get" and has_write_fields):
                res = StudentGoalsService.set_student_goals(
                    staff_user=user,
                    username=uname,
                    macro_objective=action_obj.get("macro_objective"),
                    target_date=action_obj.get("target_date"),
                    weekly_sessions_target=action_obj.get("weekly_sessions_target"),
                    weekly_minutes_target=action_obj.get("weekly_minutes_target"),
                    focus_skills=action_obj.get("focus_skills"),
                    study_goals=action_obj.get("study_goals"),
                    teacher_notes=action_obj.get("teacher_notes"),
                    custom_prompt=action_obj.get("custom_prompt"),
                )
            else:
                res = StudentGoalsService.get_student_goals(uname)
            res["action"] = "tati_manage_student_goals"
            return res

        if act in ("tati_co_create_learning_trail", "co_create_learning_trail"):
            from shared.agent_phase2_service import TrailCoCreationService

            res = TrailCoCreationService.co_create_trail(
                user,
                username=str(action_obj.get("username") or ""),
                teacher_brief=str(
                    action_obj.get("teacher_brief") or action_obj.get("brief") or ""
                ),
                weeks=int(action_obj.get("weeks") or 4),
                focus_topics=action_obj.get("focus_topics"),
                use_drive_rag=bool(action_obj.get("use_drive_rag", True)),
                include_games=bool(action_obj.get("include_games", True)),
                queue_for_approval=bool(action_obj.get("queue_for_approval", True)),
            )
            res["action"] = "tati_co_create_learning_trail"
            return res

        if act in ("tati_post_class_workflow", "post_class_workflow"):
            from shared.agent_phase2_service import PostClassWorkflowService

            res = PostClassWorkflowService.run_post_class(
                user,
                username=str(action_obj.get("username") or ""),
                class_notes=str(
                    action_obj.get("class_notes") or action_obj.get("notes") or ""
                ),
                difficulties=action_obj.get("difficulties"),
                vocabulary_points=action_obj.get("vocabulary_points"),
                grammar_points=action_obj.get("grammar_points"),
                cards=action_obj.get("cards"),
                create_flashcards=bool(action_obj.get("create_flashcards", True)),
                generate_images=bool(action_obj.get("generate_images", True)),
                create_simulation=bool(action_obj.get("create_simulation", True)),
                simulation_title=action_obj.get("simulation_title"),
                simulation_prompt=action_obj.get("simulation_prompt"),
                draft_student_message=bool(
                    action_obj.get("draft_student_message", True)
                ),
                message_subject=action_obj.get("message_subject"),
                message_body=action_obj.get("message_body"),
                message_channels=action_obj.get("message_channels"),
                update_notes_and_goals=bool(
                    action_obj.get("update_notes_and_goals", True)
                ),
                next_step_suggestion=action_obj.get("next_step_suggestion"),
            )
            res["action"] = "tati_post_class_workflow"
            return res

        if act in (
            "tati_generate_pre_class_briefing",
            "generate_pre_class_briefing",
            "pre_class_briefing",
        ):
            from shared.agent_phase2_service import PreClassBriefingService

            res = PreClassBriefingService.generate_briefing(
                user, str(action_obj.get("username") or "")
            )
            res["action"] = "tati_generate_pre_class_briefing"
            return res

        if act in ("tati_list_upcoming_classes", "list_upcoming_classes"):
            from shared.integrations_service import StaffIntegrationsService

            res = StaffIntegrationsService.get_upcoming_calendar_classes(
                user,
                days_ahead=int(action_obj.get("days_ahead") or 7),
            )
            res["action"] = "tati_list_upcoming_classes"
            return res

        if act in ("tati_queue_approval_item", "queue_approval_item"):
            from shared.agent_phase2_service import AgentApprovalInboxService

            res = AgentApprovalInboxService.queue_item(
                user,
                item_type=str(action_obj.get("item_type") or "learning_trail"),
                title=str(action_obj.get("title") or "Item para revisão"),
                summary=str(action_obj.get("summary") or ""),
                student_username=str(action_obj.get("student_username") or ""),
                payload=(
                    action_obj.get("payload")
                    if isinstance(action_obj.get("payload"), dict)
                    else {}
                ),
                dashboard_url=str(action_obj.get("dashboard_url") or ""),
                created_by_source="agent_chat",
            )
            res["action"] = "tati_queue_approval_item"
            return res

        if act in ("tati_list_approval_items", "list_approval_items"):
            from shared.agent_phase2_service import AgentApprovalInboxService

            res = AgentApprovalInboxService.list_items(
                user,
                status=action_obj.get("status") or "pending",
                item_type=action_obj.get("item_type"),
                student_username=action_obj.get("student_username"),
                limit=int(action_obj.get("limit") or 30),
            )
            res["action"] = "tati_list_approval_items"
            return res

        return {"ok": False, "action": act, "error": f"Unknown tool action: '{act}'"}

    @classmethod
    def _find_module_or_cefr_deck(cls, payload: Dict[str, Any]):
        """
        Resolves an existing flashcard deck by `deck_id`/`id`/`module_id` OR case-insensitive `title`.
        Returns tuple (kind, obj_or_cards, deck_id, meta_dict) where kind is 'module', 'cefr', or None.
        """
        from apps.activities.models import Flashcard, Module

        raw_id = str(
            payload.get("deck_id")
            or payload.get("id")
            or payload.get("module_id")
            or ""
        ).strip()
        raw_title = str(
            payload.get("title")
            or payload.get("deck_title")
            or payload.get("name")
            or ""
        ).strip()

        def _slug(s: str) -> str:
            return re.sub(
                r"_+", "_", re.sub(r"[^a-zA-Z0-9]", "_", (s or "").lower())
            ).strip("_")

        # 1. Exact ID lookup (CEFR group)
        if raw_id.startswith("cefr_fc_"):
            clean_id = re.sub(r"(__draft|_draft|_pub)$", "", raw_id)
            parts = clean_id.split("_")
            if len(parts) >= 4:
                lvl = parts[2].upper()
                t_slug = _slug("_".join(parts[3:]))
                matched = [
                    c
                    for c in Flashcard.objects.filter(level__iexact=lvl).order_by(
                        "created_at"
                    )
                    if _slug(c.topic or "General Vocabulary") == t_slug
                ]
                if matched:
                    return (
                        "cefr",
                        matched,
                        raw_id,
                        {
                            "title": matched[0].topic or "General Vocabulary",
                            "level": lvl,
                            "is_published": bool(matched[0].is_published),
                        },
                    )

        # 2. Exact UUID lookup (Module)
        if raw_id:
            try:
                m = Module.objects.filter(id=raw_id).first()
                if m:
                    return (
                        "module",
                        m,
                        str(m.id),
                        {
                            "title": m.title,
                            "level": m.level or "ALL",
                            "description": m.description or "",
                            "is_published": bool(m.is_published),
                        },
                    )
            except Exception:
                pass

        # 3. Title lookup (exact then substring on Module, then CEFR Flashcards)
        if raw_title:
            m = (
                Module.objects.filter(title__iexact=raw_title).first()
                or Module.objects.filter(title__icontains=raw_title)
                .order_by("-created_at")
                .first()
            )
            if not m:
                # Word-overlap fallback (e.g. "RAG System Fundamentals" vs "RAG System Fundamentals: Technical English")
                q_tokens = [
                    w for w in re.findall(r"[a-zA-Z0-9]{3,}", raw_title.lower())
                ]
                if q_tokens:
                    best_m = None
                    best_score = 0
                    for cand in Module.objects.all().order_by("-created_at")[:60]:
                        t_low = (cand.title or "").lower()
                        score = sum(1 for tok in q_tokens if tok in t_low)
                        if score > best_score:
                            best_score = score
                            best_m = cand
                    if best_m and best_score >= max(1, len(q_tokens) // 2):
                        m = best_m
            if m:
                return (
                    "module",
                    m,
                    str(m.id),
                    {
                        "title": m.title,
                        "level": m.level or "ALL",
                        "description": m.description or "",
                        "is_published": bool(m.is_published),
                    },
                )

            # Fallback: CEFR Flashcard topic match
            clean_t = re.sub(
                r"^CEFR\s+[A-Z0-9]+:\s*", "", raw_title, flags=re.IGNORECASE
            ).strip()
            fc_hit = (
                Flashcard.objects.filter(topic__iexact=clean_t).first()
                or Flashcard.objects.filter(topic__icontains=clean_t)
                .order_by("-created_at")
                .first()
            )
            if fc_hit:
                lvl = (fc_hit.level or "A1").upper()
                t_slug = _slug(fc_hit.topic or "General Vocabulary")
                matched = [
                    c
                    for c in Flashcard.objects.filter(level__iexact=lvl).order_by(
                        "created_at"
                    )
                    if _slug(c.topic or "General Vocabulary") == t_slug
                ]
                if matched:
                    suffix = "_pub" if matched[0].is_published else "_draft"
                    cefr_id = f"cefr_fc_{lvl}_{t_slug}{suffix}"
                    return (
                        "cefr",
                        matched,
                        cefr_id,
                        {
                            "title": matched[0].topic or "General Vocabulary",
                            "level": lvl,
                            "is_published": bool(matched[0].is_published),
                        },
                    )

        return (None, None, "", {})

    @classmethod
    def _list_flashcard_decks(cls, payload: Dict[str, Any]) -> Dict[str, Any]:
        from apps.activities.models import Flashcard, Module

        level = str(payload.get("level") or "ALL").strip().upper()
        search = (
            str(payload.get("search") or payload.get("query") or "").strip().lower()
        )
        filter_level = level in ("A1", "A2", "B1", "B2", "C1", "C2")

        decks: List[Dict[str, Any]] = []
        for m in Module.objects.all().order_by("-created_at")[:60]:
            m_lvl = (m.level or "ALL").upper()
            if (
                filter_level
                and m_lvl != level
                and level not in [str(x).upper() for x in (m.levels or [])]
            ):
                continue
            if (
                search
                and search not in (m.title or "").lower()
                and search not in (m.description or "").lower()
            ):
                continue
            fcs = m.flashcards if isinstance(m.flashcards, list) else []
            with_imgs = sum(
                1
                for c in fcs
                if isinstance(c, dict) and str(c.get("image_url") or "").strip()
            )
            decks.append(
                {
                    "id": str(m.id),
                    "title": m.title,
                    "level": m_lvl,
                    "card_count": len(fcs),
                    "with_images": with_imgs,
                    "is_published": bool(m.is_published),
                    "is_cefr": False,
                }
            )

        # Also list grouped CEFR Flashcard decks
        def _slug(s: str) -> str:
            return re.sub(
                r"_+", "_", re.sub(r"[^a-zA-Z0-9]", "_", (s or "").lower())
            ).strip("_")

        cefr_qs = Flashcard.objects.all().order_by("-created_at")
        if filter_level:
            cefr_qs = cefr_qs.filter(level__iexact=level)
        grouped: Dict[str, Dict[str, Any]] = {}
        for c in cefr_qs[:300]:
            topic = (c.topic or "General Vocabulary").strip()
            if search and search not in topic.lower():
                continue
            lvl = (c.level or "A1").upper()
            key = (
                f"cefr_fc_{lvl}_{_slug(topic)}{'_pub' if c.is_published else '_draft'}"
            )
            entry = grouped.setdefault(
                key,
                {
                    "id": key,
                    "title": topic,
                    "level": lvl,
                    "card_count": 0,
                    "with_images": 0,
                    "is_published": bool(c.is_published),
                    "is_cefr": True,
                },
            )
            entry["card_count"] += 1
            if (c.image_url or "").strip():
                entry["with_images"] += 1

        decks.extend(list(grouped.values())[:20])
        return {
            "ok": True,
            "action": "tati_list_flashcard_decks",
            "needs_followup": True,
            "count": len(decks),
            "decks": decks[:30],
        }

    @classmethod
    def _get_flashcard_deck(cls, payload: Dict[str, Any]) -> Dict[str, Any]:
        kind, obj, deck_id, meta = cls._find_module_or_cefr_deck(payload)
        if not kind:
            return {
                "ok": False,
                "action": "tati_get_flashcard_deck",
                "error": "Flashcard deck not found. Call tati_list_flashcard_decks to see available decks and IDs.",
            }

        cards_out: List[Dict[str, Any]] = []
        if kind == "module":
            for idx, c in enumerate(obj.flashcards or []):
                if not isinstance(c, dict):
                    continue
                cards_out.append(
                    {
                        "index": idx,
                        "front": str(c.get("front") or ""),
                        "explanation": str(c.get("explanation") or c.get("back") or ""),
                        "distractors": list(c.get("distractors") or [])[:3],
                        "image_prompt": str(c.get("image_prompt") or ""),
                        "has_image": bool(str(c.get("image_url") or "").strip()),
                    }
                )
        else:
            for idx, c in enumerate(obj):
                opts = c.options if isinstance(c.options, list) else []
                distractors = [
                    o
                    for o in opts
                    if str(o).strip().lower() != (c.front or "").strip().lower()
                ][:3]
                cards_out.append(
                    {
                        "index": idx,
                        "card_id": str(c.id),
                        "front": str(c.front or ""),
                        "explanation": str(c.explanation or c.back or ""),
                        "distractors": distractors,
                        "image_prompt": "",
                        "has_image": bool(str(c.image_url or "").strip()),
                    }
                )

        return {
            "ok": True,
            "action": "tati_get_flashcard_deck",
            "needs_followup": True,
            "id": deck_id,
            "title": meta.get("title", ""),
            "level": meta.get("level", "ALL"),
            "description": meta.get("description", ""),
            "is_published": bool(meta.get("is_published", False)),
            "is_cefr": kind == "cefr",
            "card_count": len(cards_out),
            "cards": cards_out,
        }

    @classmethod
    def _update_flashcard_deck(cls, payload: Dict[str, Any]) -> Dict[str, Any]:
        from apps.dashboard.services import DashboardService

        kind, obj, deck_id, meta = cls._find_module_or_cefr_deck(payload)
        if not kind:
            return {
                "ok": False,
                "action": "tati_update_flashcard_deck",
                "error": "Flashcard deck not found. Pass a valid 'deck_id' or exact 'title'.",
            }

        new_title = _clean_flashcard_text(payload.get("new_title") or "")[:180]
        parsed_new_level = ""
        parsed_new_levels: List[str] | None = None
        if payload.get("levels") is not None or payload.get("level") is not None:
            primary_lvl, lvl_list = _parse_cefr_levels(
                raw_levels=payload.get("levels"),
                raw_level=payload.get("level"),
                default=meta.get("level") or "A2",
            )
            parsed_new_level = primary_lvl
            parsed_new_levels = lvl_list
        new_level = parsed_new_level
        new_description = (
            _clean_flashcard_text(payload.get("description"))[:500]
            if payload.get("description") is not None
            else None
        )
        is_published = payload.get("is_published")

        raw_full_cards = (
            payload.get("cards")
            if payload.get("cards") is not None
            else payload.get("flashcards")
        )
        raw_card_updates = (
            payload.get("card_updates")
            if isinstance(payload.get("card_updates"), list)
            else (
                payload.get("updates")
                if isinstance(payload.get("updates"), list)
                else None
            )
        )

        prompt_changed = False
        cards_modified = 0
        final_cards: List[Dict[str, Any]] | None = None
        topic_for_norm = new_title or meta.get("title") or "Flashcards"

        if kind == "module":
            existing_cards = [
                dict(c) for c in (obj.flashcards or []) if isinstance(c, dict)
            ]
        else:
            existing_cards = []
            for c in obj:
                opts = c.options if isinstance(c.options, list) else []
                distractors = [
                    o
                    for o in opts
                    if str(o).strip().lower() != (c.front or "").strip().lower()
                ][:3]
                existing_cards.append(
                    {
                        "front": str(c.front or ""),
                        "back": str(c.back or c.explanation or ""),
                        "explanation": str(c.explanation or c.back or ""),
                        "options": [str(c.front or "")] + distractors,
                        "distractors": distractors,
                        "image_url": str(c.image_url or ""),
                        "image_prompt": "",
                    }
                )

        if isinstance(raw_full_cards, list) and len(raw_full_cards) > 0:
            # Preserve existing owned image_url per front when replacing full list (unless overwrite_images clears/rebuilds)
            old_img_by_front = {
                str(c.get("front") or "")
                .strip()
                .lower(): str(c.get("image_url") or "")
                .strip()
                for c in existing_cards
            }
            merged_raw = []
            for raw_c in raw_full_cards:
                if not isinstance(raw_c, dict):
                    continue
                item = dict(raw_c)
                f_key = _clean_flashcard_text(
                    item.get("front") or item.get("term") or ""
                ).lower()
                if not item.get("image_url") and f_key in old_img_by_front:
                    item["image_url"] = old_img_by_front[f_key]
                merged_raw.append(item)
            final_cards = _normalize_flashcard_items(
                merged_raw,
                topic=topic_for_norm,
                use_colab_images=True,
            )
            cards_modified = len(final_cards)
            prompt_changed = any(
                bool(str(c.get("image_prompt") or "").strip()) for c in final_cards
            )
        elif raw_card_updates:
            updated_list = [dict(c) for c in existing_cards]
            front_to_idx = {
                str(c.get("front") or "").strip().lower(): i
                for i, c in enumerate(updated_list)
            }
            for patch_item in raw_card_updates:
                if not isinstance(patch_item, dict):
                    continue
                target_idx = None
                if "index" in patch_item and patch_item["index"] is not None:
                    try:
                        cand_idx = int(patch_item["index"])
                        if 0 <= cand_idx < len(updated_list):
                            target_idx = cand_idx
                    except (TypeError, ValueError):
                        pass
                if target_idx is None:
                    match_f = _clean_flashcard_text(
                        patch_item.get("match_front")
                        or patch_item.get("front")
                        or patch_item.get("term")
                        or ""
                    ).lower()
                    if match_f in front_to_idx:
                        target_idx = front_to_idx[match_f]
                if target_idx is None:
                    continue

                card = dict(updated_list[target_idx])
                if patch_item.get("new_front") or (
                    patch_item.get("front") and "index" in patch_item
                ):
                    nf = _clean_flashcard_text(
                        patch_item.get("new_front") or patch_item.get("front")
                    )
                    if nf:
                        card["front"] = nf
                if (
                    patch_item.get("explanation") is not None
                    or patch_item.get("back") is not None
                ):
                    ne = _clean_flashcard_text(
                        patch_item.get("explanation")
                        if patch_item.get("explanation") is not None
                        else patch_item.get("back")
                    )
                    if ne:
                        card["explanation"] = ne
                        card["back"] = ne
                if (
                    isinstance(patch_item.get("distractors"), list)
                    and patch_item["distractors"]
                ):
                    clean_d = [
                        _clean_flashcard_text(x)
                        for x in patch_item["distractors"]
                        if _clean_flashcard_text(x)
                        and _clean_flashcard_text(x).lower()
                        != str(card.get("front") or "").lower()
                    ][:3]
                    if clean_d:
                        card["distractors"] = clean_d
                        card["options"] = [card["front"]] + clean_d
                new_p = _clean_flashcard_text(
                    patch_item.get("image_prompt")
                    or patch_item.get("visual_prompt")
                    or ""
                )
                if new_p:
                    card["image_prompt"] = new_p
                    prompt_changed = True
                updated_list[target_idx] = card
                cards_modified += 1
            final_cards = updated_list

        update_payload: Dict[str, Any] = {}
        if new_title:
            update_payload["title"] = new_title
        if new_level:
            update_payload["level"] = new_level
            update_payload["levels"] = parsed_new_levels or [new_level]
        if new_description is not None:
            update_payload["description"] = new_description
        if is_published is not None:
            update_payload["is_published"] = bool(is_published)
        if "target_students" in payload and payload.get("target_students") is not None:
            update_payload["target_students"] = payload.get("target_students")
        elif payload.get("student") or payload.get("username"):
            update_payload["target_students"] = [
                str(payload.get("student") or payload.get("username"))
            ]
        if final_cards is not None:
            update_payload["flashcards"] = final_cards
            update_payload["cards"] = final_cards

        if not update_payload:
            return {
                "ok": False,
                "action": "tati_update_flashcard_deck",
                "error": "No valid changes provided (supply 'card_updates', 'cards', 'new_title', 'description', or 'level').",
            }

        saved = DashboardService.update_flashcard_deck(deck_id, update_payload)

        # Trigger automatic Colab GPU image regeneration if prompts changed or explicitly requested
        explicit_regen = payload.get(
            "regenerate_images", payload.get("generate_images")
        )
        should_regen = (
            bool(explicit_regen) if explicit_regen is not None else prompt_changed
        )
        overwrite_imgs = bool(payload.get("overwrite_images", True))

        colab_info: Dict[str, Any] = {
            "status": "skipped",
            "queued": False,
            "message": "",
        }
        if should_regen:
            if kind == "module":
                colab_info = _dispatch_module_colab_images_background(
                    deck_id, overwrite=overwrite_imgs
                )
            else:
                colab_info = cls._dispatch_cefr_deck_colab_images(
                    level=new_level or meta.get("level") or "A1",
                    topic=new_title or meta.get("title") or "",
                    overwrite=overwrite_imgs,
                )

        return {
            "ok": True,
            "action": "tati_update_flashcard_deck",
            "id": deck_id,
            "title": saved.get("title") or new_title or meta.get("title"),
            "level": new_level or meta.get("level"),
            "card_count": saved.get("card_count", len(final_cards or existing_cards)),
            "cards_modified": cards_modified,
            "is_published": (
                bool(is_published)
                if is_published is not None
                else bool(meta.get("is_published", False))
            ),
            "status_label": "Updated",
            "colab_images_status": colab_info.get("status"),
            "colab_images_queued": bool(colab_info.get("queued")),
            "colab_images_message": colab_info.get("message", ""),
            "dashboard_url": "/dashboard?tab=flashcards",
            "dashboard_label": "Open in Flashcards",
        }

    @classmethod
    def _dispatch_cefr_deck_colab_images(
        cls, level: str, topic: str, overwrite: bool = True
    ) -> Dict[str, Any]:
        from apps.activities.models import Flashcard
        from apps.activities.tasks import generate_flashcard_images_colab_task
        from shared.colab_runner import ColabRunner

        if not ColabRunner.is_enabled() and not ColabRunner.is_available():
            return {
                "status": "colab_disabled_in_env",
                "queued": False,
                "message": "Google Colab CLI is disabled in this environment.",
            }
        card_ids = [
            str(cid)
            for cid in Flashcard.objects.filter(
                level__iexact=level, topic__iexact=topic
            ).values_list("id", flat=True)[:40]
        ]
        if not card_ids:
            return {
                "status": "skipped",
                "queued": False,
                "message": "No CEFR cards matched for regeneration.",
            }
        use_celery = str(os.getenv("USE_CELERY", "false")).strip().lower() in (
            "1",
            "true",
            "yes",
            "on",
        )
        if use_celery:
            try:
                task = generate_flashcard_images_colab_task.delay(
                    card_ids=card_ids, overwrite=bool(overwrite)
                )
                return {
                    "status": "queued",
                    "queued": True,
                    "task_id": str(getattr(task, "id", "")),
                    "message": f"Google Colab GPU image regeneration queued for {len(card_ids)} CEFR card(s).",
                }
            except Exception as exc:
                logger.warning(
                    f"[Hermes] Celery dispatch for CEFR images failed ({exc}); using thread fallback."
                )

        def _run_bg():
            try:
                generate_flashcard_images_colab_task(
                    card_ids=card_ids, overwrite=bool(overwrite)
                )
            except Exception as exc:
                logger.warning(f"[Hermes] Background CEFR images thread failed: {exc}")

        threading.Thread(target=_run_bg, name="colab-cefr-regen", daemon=True).start()
        return {
            "status": "queued",
            "queued": True,
            "message": f"Google Colab GPU image regeneration started for {len(card_ids)} CEFR card(s).",
        }

    @classmethod
    def _regenerate_deck_images(cls, payload: Dict[str, Any]) -> Dict[str, Any]:
        kind, obj, deck_id, meta = cls._find_module_or_cefr_deck(payload)
        if not kind:
            return {
                "ok": False,
                "action": "tati_regenerate_deck_images",
                "error": "Flashcard deck not found. Pass a valid 'deck_id' or exact 'title'.",
            }
        overwrite = bool(
            payload.get("overwrite", payload.get("overwrite_images", True))
        )
        if kind == "module":
            colab_info = _dispatch_module_colab_images_background(
                deck_id, overwrite=overwrite
            )
            card_count = len(obj.flashcards or [])
        else:
            colab_info = cls._dispatch_cefr_deck_colab_images(
                level=meta.get("level") or "A1",
                topic=meta.get("title") or "",
                overwrite=overwrite,
            )
            card_count = len(obj)

        return {
            "ok": True,
            "action": "tati_regenerate_deck_images",
            "id": deck_id,
            "title": meta.get("title", ""),
            "level": meta.get("level", "ALL"),
            "card_count": card_count,
            "status_label": (
                "GPU Images Queued" if colab_info.get("queued") else "Colab Unavailable"
            ),
            "colab_images_status": colab_info.get("status"),
            "colab_images_queued": bool(colab_info.get("queued")),
            "colab_images_message": colab_info.get("message", ""),
            "dashboard_url": "/dashboard?tab=flashcards",
            "dashboard_label": "Open in Flashcards",
        }

    @classmethod
    def _create_flashcard_deck(cls, payload: Dict[str, Any]) -> Dict[str, Any]:
        from apps.dashboard.services import DashboardService

        title = _clean_flashcard_text(payload.get("title") or "Vocabulary Flashcards")[
            :180
        ]
        level, levels_list = _parse_cefr_levels(
            raw_levels=payload.get("levels"),
            raw_level=payload.get("level"),
            default="A2",
        )
        description = _clean_flashcard_text(payload.get("description") or "")[:500]
        # Default to draft (is_published=False) for teacher review unless explicitly published
        is_published = bool(payload.get("is_published", False))
        # Always generate didactic flashcard images via Google Colab GPU in background unless explicitly disabled
        generate_images = bool(
            payload.get("generate_images", payload.get("with_images", True))
        )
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

        raw_targets = payload.get("target_students")
        if raw_targets is None and (payload.get("student") or payload.get("username")):
            raw_targets = [str(payload.get("student") or payload.get("username"))]

        created = DashboardService.create_flashcard_deck(
            {
                "title": title,
                "level": level,
                "levels": levels_list,
                "description": description,
                "flashcards": cards,
                "cards": cards,
                "is_published": is_published,
                "target_students": raw_targets,
            }
        )
        module_id = str(created.get("id") or "")
        colab_info: Dict[str, Any] = {
            "status": "skipped",
            "queued": False,
            "message": "",
        }
        if generate_images and module_id:
            colab_info = _dispatch_module_colab_images_background(module_id)

        levels_label = ", ".join(levels_list)
        return {
            "ok": True,
            "action": "tati_create_flashcard_deck",
            "id": module_id,
            "title": created.get("title") or title,
            "level": levels_label,
            "levels": levels_list,
            "target_students": created.get("target_students") or [],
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

        name = str(
            payload.get("name") or payload.get("title") or "English Roleplay Simulation"
        ).strip()[:180]
        level, levels = _parse_cefr_levels(
            raw_levels=payload.get("levels"),
            raw_level=payload.get("level") or payload.get("difficulty"),
            default="B1",
        )
        is_published = bool(payload.get("is_published", False))

        raw_targets = payload.get("target_students")
        if raw_targets is None and (payload.get("student") or payload.get("username")):
            raw_targets = [str(payload.get("student") or payload.get("username"))]

        created = DashboardService.create_simulation(
            {
                "name": name,
                "description": str(payload.get("description") or "").strip()[:600],
                "difficulty": level,
                "levels": levels,
                "system_prompt": str(
                    payload.get("system_prompt")
                    or f"You are roleplaying in English: {name}."
                ).strip(),
                "initial_message": str(payload.get("initial_message") or "").strip(),
                "emoji": str(payload.get("emoji") or "🎭").strip()[:8],
                "is_published": is_published,
                "target_students": raw_targets,
            }
        )
        return {
            "ok": True,
            "action": "tati_create_simulation",
            "id": created.get("id"),
            "title": created.get("name") or name,
            "level": ", ".join(levels),
            "levels": levels,
            "target_students": created.get("target_students") or [],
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
        _, levels = _parse_cefr_levels(
            raw_levels=payload.get("levels"),
            raw_level=payload.get("level"),
            default="ALL",
        )
        is_published = bool(payload.get("is_published", False))
        created = DashboardService.create_game(
            {
                "title": title,
                "description": str(payload.get("description") or "").strip(),
                "wordwall_url": url,
                "levels": levels,
                "is_published": is_published,
            }
        )
        return {
            "ok": True,
            "action": "tati_create_game",
            "id": created.get("id"),
            "title": created.get("title") or title,
            "levels": levels,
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
        _, levels = _parse_cefr_levels(
            raw_levels=payload.get("levels"),
            raw_level=payload.get("level"),
            default="ALL",
        )
        is_published = bool(payload.get("is_published", False))
        created = DashboardService.create_news(
            {
                "title": title,
                "url": url,
                "description": str(payload.get("description") or "").strip(),
                "levels": levels,
                "is_published": is_published,
            }
        )
        return {
            "ok": True,
            "action": "tati_create_news",
            "id": created.get("id"),
            "title": created.get("title") or title,
            "levels": levels,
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
        from apps.activities.models import (
            CEFRReference,
            Game,
            Module,
            NewsItem,
            ScrapedActivityContent,
        )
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
                items = list(
                    sq.filter(category__iexact=cat).order_by("-scraped_at")[:5]
                )
                if items:
                    scraped_by_cat[cat] = [
                        {"title": it.title or it.slug, "url": it.url} for it in items
                    ]
        except Exception:
            pass

        games: List[Dict[str, Any]] = []
        try:
            for g in Game.objects.all().order_by("-created_at")[:15]:
                if _matches_level("ALL", g.levels):
                    games.append(
                        {
                            "title": g.title,
                            "is_published": bool(g.is_published),
                            "route": "/activities?tab=games",
                        }
                    )
                if len(games) >= 5:
                    break
        except Exception:
            pass

        news: List[Dict[str, Any]] = []
        try:
            for n in NewsItem.objects.all().order_by("-created_at")[:15]:
                if _matches_level("ALL", n.levels):
                    news.append(
                        {
                            "title": n.title,
                            "is_published": bool(n.is_published),
                            "route": "/activities?tab=news",
                        }
                    )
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

    @staticmethod
    def _normalize_trail_step(raw_st: Dict[str, Any], p_idx: int, s_idx: int) -> Dict[str, Any]:
        st_title = str(
            raw_st.get("title") or raw_st.get("name") or f"Activity {s_idx}"
        ).strip()[:160]
        st_desc = str(raw_st.get("description") or "").strip()[:400]
        raw_route = str(
            raw_st.get("route") or raw_st.get("url") or raw_st.get("link") or ""
        ).strip()
        raw_cat = str(
            raw_st.get("category")
            or raw_st.get("type")
            or raw_st.get("activity_type")
            or raw_st.get("skill")
            or ""
        ).strip().lower()
        cat_aliases = {
            "vocab": "vocabulary",
            "listen": "listening",
            "podcast": "listening",
            "podcasts": "listening",
            "read": "reading",
            "flashcard": "flashcards",
            "game": "games",
            "wordwall": "games",
            "simulation": "simulations",
            "roleplay": "simulations",
        }
        cat = cat_aliases.get(raw_cat, raw_cat)
        if cat not in _STEP_ROUTE_DEFAULTS:
            probe = f"{st_title} {raw_route}".lower()
            if "listening" in probe or "podcast" in probe:
                cat = "listening"
            elif "reading" in probe:
                cat = "reading"
            elif "flashcard" in probe:
                cat = "flashcards"
            elif "vocab" in probe:
                cat = "vocabulary"
            elif "game" in probe or "wordwall" in probe:
                cat = "games"
            elif "simul" in probe or "/voice" in probe:
                cat = "simulations"
            elif "pronun" in probe:
                cat = "pronunciation"
            elif "news" in probe:
                cat = "news"
            else:
                cat = "grammar"
        st_route = raw_route or _STEP_ROUTE_DEFAULTS.get(cat, "/activities?tab=grammar")
        st_id = str(
            raw_st.get("id") or f"step-{p_idx}-{s_idx}-{uuid.uuid4().hex[:5]}"
        ).strip()
        return {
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

    @staticmethod
    def _merge_steps_no_duplicates(
        existing_steps: List[Dict[str, Any]], incoming_steps: List[Dict[str, Any]]
    ) -> tuple[List[Dict[str, Any]], int]:
        merged = list(existing_steps or [])
        seen_keys = {
            (
                str(s.get("category") or "").strip().lower(),
                str(s.get("title") or "").strip().lower(),
            )
            for s in merged
            if isinstance(s, dict)
        }
        added = 0
        for st in incoming_steps:
            key = (
                str(st.get("category") or "").strip().lower(),
                str(st.get("title") or "").strip().lower(),
            )
            if key in seen_keys:
                continue
            seen_keys.add(key)
            merged.append(st)
            added += 1
        return merged, added

    @staticmethod
    def _pick_target_phase_index(
        existing_phases: List[Dict[str, Any]],
        *,
        phase_id: str = "",
        phase_number: Optional[int] = None,
    ) -> int:
        if not existing_phases:
            return -1
        if phase_id:
            for idx, ph in enumerate(existing_phases):
                if str(ph.get("id") or "").strip() == phase_id:
                    return idx
        if phase_number is not None:
            for idx, ph in enumerate(existing_phases):
                if int(ph.get("number") or (idx + 1)) == int(phase_number):
                    return idx
        for idx, ph in enumerate(existing_phases):
            if str(ph.get("status") or "").strip().lower() == "active":
                return idx
        return len(existing_phases) - 1

    @classmethod
    def _restore_student_trail(
        cls, staff_user, payload: Dict[str, Any]
    ) -> Dict[str, Any]:
        from apps.users.services.learning_trails import LearningTrailService

        target_username = str(
            payload.get("username") or payload.get("student_username") or ""
        ).strip()
        if not target_username:
            return {
                "ok": False,
                "action": "tati_restore_student_trail",
                "error": "Student 'username' is required.",
            }
        history = LearningTrailService.list_trail_history(target_username)
        if bool(payload.get("list_only", False)):
            return {
                "ok": True,
                "action": "tati_restore_student_trail",
                "username": target_username,
                "available_snapshots": history,
                "count": len(history),
            }
        if not history:
            return {
                "ok": False,
                "action": "tati_restore_student_trail",
                "username": target_username,
                "error": "No previous Learning Trail snapshot found for this student.",
            }
        try:
            version_index = int(payload.get("version_index") or 0)
            restored = LearningTrailService.restore_student_trail(
                teacher_user=staff_user,
                student_username=target_username,
                version_index=version_index,
            )
            phases = restored.get("phases") or []
            return {
                "ok": True,
                "action": "tati_restore_student_trail",
                "username": target_username,
                "restored_version_index": version_index,
                "title": restored.get("title") or "",
                "phase_count": len(phases),
                "step_count": sum(len(p.get("steps") or []) for p in phases if isinstance(p, dict)),
                "is_unlocked_for_student": bool(restored.get("is_unlocked_for_student", False)),
                "dashboard_url": "/dashboard?tab=learning_trails",
                "dashboard_label": "Open in Learning Trails",
            }
        except Exception as exc:
            return {
                "ok": False,
                "action": "tati_restore_student_trail",
                "username": target_username,
                "error": str(exc),
            }

    @classmethod
    def _add_trail_activities(
        cls, staff_user, payload: Dict[str, Any]
    ) -> Dict[str, Any]:
        """
        Appends one or more activities/steps to a student's EXISTING Learning Trail
        (into the active/last phase by default), NEVER erasing existing phases or steps.
        """
        import copy
        from django.contrib.auth import get_user_model
        from apps.users.services.learning_trails import LearningTrailService

        User = get_user_model()
        target_username = str(
            payload.get("username") or payload.get("student_username") or ""
        ).strip()
        if not target_username:
            return {
                "ok": False,
                "action": "tati_add_trail_activities",
                "error": "Student 'username' is required.",
            }
        student = User.objects.filter(username__iexact=target_username).first()
        if not student:
            return {
                "ok": False,
                "action": "tati_add_trail_activities",
                "error": f"Student '{target_username}' not found.",
            }

        raw_steps = payload.get("steps") or payload.get("activities") or []
        if not isinstance(raw_steps, list) or not raw_steps:
            return {
                "ok": False,
                "action": "tati_add_trail_activities",
                "error": "At least one step/activity is required in 'steps'.",
            }

        existing = copy.deepcopy(LearningTrailService.get_student_trail(student) or {})
        existing_phases = (
            list(existing.get("phases")) if isinstance(existing.get("phases"), list) else []
        )
        create_new_phase = bool(payload.get("create_new_phase", False))
        phase_id = str(payload.get("phase_id") or "").strip()
        phase_number_raw = payload.get("phase_number")
        phase_number = int(phase_number_raw) if phase_number_raw not in (None, "") else None

        target_idx = (
            -1
            if (create_new_phase or not existing_phases)
            else cls._pick_target_phase_index(
                existing_phases, phase_id=phase_id, phase_number=phase_number
            )
        )
        effective_p_num = (
            len(existing_phases) + 1
            if target_idx < 0
            else int(existing_phases[target_idx].get("number") or (target_idx + 1))
        )
        norm_steps = [
            cls._normalize_trail_step(st, effective_p_num, s_idx)
            for s_idx, st in enumerate(raw_steps[:12], start=1)
            if isinstance(st, dict)
        ]
        if not norm_steps:
            return {
                "ok": False,
                "action": "tati_add_trail_activities",
                "error": "No valid activity dicts found inside 'steps'.",
            }

        if target_idx < 0:
            new_p_num = len(existing_phases) + 1
            new_phase_title = str(
                payload.get("new_phase_title")
                or payload.get("phase_title")
                or f"Phase {new_p_num}: Extra Practice"
            ).strip()[:150]
            existing_phases.append(
                {
                    "id": f"phase-{new_p_num}-{uuid.uuid4().hex[:6]}",
                    "number": new_p_num,
                    "title": new_phase_title,
                    "description": str(payload.get("phase_description") or "").strip()[:400],
                    "duration_days": 14,
                    "status": "active" if new_p_num == 1 else "locked",
                    "steps": norm_steps,
                    "boss_fight": {
                        "id": f"boss-p{new_p_num}-{uuid.uuid4().hex[:4]}",
                        "title": f"Phase {new_p_num} Exam",
                        "description": "Custom evaluation based on this student's Learning Trail and level activities.",
                        "min_score": 7.0,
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
            added_count = len(norm_steps)
            target_phase_title = new_phase_title
        else:
            target_ph = existing_phases[target_idx]
            merged_steps, added_count = cls._merge_steps_no_duplicates(
                target_ph.get("steps") or [], norm_steps
            )
            target_ph["steps"] = merged_steps
            target_phase_title = str(target_ph.get("title") or f"Phase {target_idx + 1}")

        for idx, ph in enumerate(existing_phases, start=1):
            ph["number"] = idx

        if "is_unlocked_for_student" in payload and payload.get("is_unlocked_for_student") is not None:
            is_unlocked = bool(payload.get("is_unlocked_for_student"))
        else:
            is_unlocked = bool(existing.get("is_unlocked_for_student", False))

        trail_payload = {
            **existing,
            "trail_id": existing.get("trail_id") or f"trail-{student.username}-{uuid.uuid4().hex[:6]}",
            "username": student.username,
            "level": (student.level or existing.get("level") or "A1").upper(),
            "title": existing.get("title") or f"{(student.level or 'A1').upper()} English Learning Trail",
            "is_teacher_custom": True,
            "is_unlocked_for_student": is_unlocked,
            "phases": existing_phases,
        }
        LearningTrailService.save_student_trail(
            teacher_user=staff_user,
            student_username=student.username,
            trail_data=trail_payload,
            preserve_student_progress=True,
        )
        total_steps = sum(len(ph.get("steps") or []) for ph in existing_phases)
        return {
            "ok": True,
            "action": "tati_add_trail_activities",
            "username": student.username,
            "target_phase": target_phase_title,
            "added_steps_count": added_count,
            "phase_count": len(existing_phases),
            "total_steps": total_steps,
            "is_unlocked_for_student": is_unlocked,
            "dashboard_url": "/dashboard?tab=learning_trails",
            "dashboard_label": "Open in Learning Trails",
        }

    @classmethod
    def _propose_learning_trail(
        cls, staff_user, payload: Dict[str, Any]
    ) -> Dict[str, Any]:
        """
        Creates or safely merges/updates a structured English Learning Trail for a specific student OR
        for all students of a target CEFR level (e.g., A1, A2, B1, B2, C1).
        Safety guarantees:
          - By default (`mode="merge"`), NEVER wipes existing phases/steps of a student's trail!
            Only overwrites all phases when explicitly called with `mode="replace"`.
          - Preserves existing student progress (preserve_student_progress=True)
          - Never alters any student's CEFR level
          - Preserves existing unlock state on merge unless `is_unlocked_for_student` is explicitly passed
        """
        from django.contrib.auth import get_user_model
        from apps.users.services.learning_trails import LearningTrailService

        User = get_user_model()

        target_username = str(
            payload.get("username") or payload.get("student_username") or ""
        ).strip()
        target_level = ""
        target_levels: List[str] = []
        if payload.get("levels") is not None or payload.get("level") is not None:
            t_primary, t_list = _parse_cefr_levels(
                raw_levels=payload.get("levels"),
                raw_level=payload.get("level"),
                default="A2",
            )
            target_level = ", ".join(t_list)
            target_levels = [lvl for lvl in t_list if lvl in _VALID_CEFR_ORDER]
        raw_phases = (
            payload.get("phases") if isinstance(payload.get("phases"), list) else []
        )
        mode = str(payload.get("mode") or "merge").strip().lower()
        if mode not in ("merge", "append", "append_steps", "append_phase", "replace"):
            mode = "merge"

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
        elif target_levels:
            from django.db.models import Q

            lvl_q = Q()
            for lvl in target_levels:
                lvl_q |= Q(level__iexact=lvl)
            students = list(
                User.objects.filter(role="student").filter(lvl_q).order_by("name")[:100]
            )
            if not students:
                return {
                    "ok": False,
                    "action": "tati_propose_learning_trail",
                    "error": f"No active students found at CEFR level(s) {', '.join(target_levels)}. Specify a student 'username' or check available students with tati_list_students.",
                }
        else:
            return {
                "ok": False,
                "action": "tati_propose_learning_trail",
                "error": "Provide either a student 'username' or valid CEFR 'level'/'levels' (A1, A2, B1, B2, C1, C2).",
            }

        explicit_title = str(payload.get("title") or "").strip()[:180]
        trail_title = explicit_title or f"{target_level} English Learning Trail"
        explicit_notes = payload.get("teacher_notes") if "teacher_notes" in payload else payload.get("description")
        teacher_notes = str(explicit_notes or "").strip()[:1000]
        has_explicit_unlock = (
            "is_unlocked_for_student" in payload
            and payload.get("is_unlocked_for_student") is not None
        )
        is_unlocked = bool(payload.get("is_unlocked_for_student", False))

        normalized_phases: List[Dict[str, Any]] = []
        total_steps = 0

        for p_idx, raw_ph in enumerate(raw_phases[:8], start=1):
            if not isinstance(raw_ph, dict):
                continue
            ph_title = str(raw_ph.get("title") or f"Learning Module {p_idx}").strip()[
                :150
            ]
            ph_desc = str(raw_ph.get("description") or "").strip()[:400]
            duration_days = int(raw_ph.get("duration_days") or 14)

            raw_steps = (
                raw_ph.get("steps") if isinstance(raw_ph.get("steps"), list) else []
            )
            norm_steps: List[Dict[str, Any]] = [
                cls._normalize_trail_step(raw_st, p_idx, s_idx)
                for s_idx, raw_st in enumerate(raw_steps[:12], start=1)
                if isinstance(raw_st, dict)
            ]
            total_steps += len(norm_steps)
            raw_boss = (
                raw_ph.get("boss_fight")
                if isinstance(raw_ph.get("boss_fight"), dict)
                else {}
            )
            normalized_phases.append(
                {
                    "id": str(
                        raw_ph.get("id") or f"phase-{p_idx}-{uuid.uuid4().hex[:6]}"
                    ).strip(),
                    "number": p_idx,
                    "title": ph_title,
                    "description": ph_desc,
                    "duration_days": max(1, min(duration_days, 90)),
                    "status": "active" if p_idx == 1 else "locked",
                    "steps": norm_steps,
                    "boss_fight": {
                        "id": f"boss-p{p_idx}-{uuid.uuid4().hex[:4]}",
                        "title": str(
                            raw_boss.get("title") or f"Phase {p_idx} Exam"
                        ).strip()[:120],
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
        final_phase_count = len(normalized_phases)
        final_step_count = total_steps
        final_unlocked = is_unlocked

        for student in students:
            import copy

            existing = copy.deepcopy(LearningTrailService.get_student_trail(student) or {})
            existing_phases = (
                list(existing.get("phases"))
                if isinstance(existing.get("phases"), list)
                else []
            )
            has_existing_trail = bool(existing_phases)

            if mode == "replace" or not has_existing_trail:
                merged_phases = copy.deepcopy(normalized_phases)
                eff_title = trail_title
                eff_notes = teacher_notes
                eff_unlocked = is_unlocked
                eff_trail_id = (
                    existing.get("trail_id")
                    or f"trail-{student.username}-{uuid.uuid4().hex[:6]}"
                )
            else:
                merged_phases = copy.deepcopy(existing_phases)
                if mode == "append_steps":
                    target_idx = cls._pick_target_phase_index(merged_phases)
                    all_new_steps = [
                        st
                        for ph in normalized_phases
                        for st in (ph.get("steps") or [])
                    ]
                    merged_phases[target_idx]["steps"], _ = cls._merge_steps_no_duplicates(
                        merged_phases[target_idx].get("steps") or [], all_new_steps
                    )
                elif mode == "append_phase":
                    for new_ph in copy.deepcopy(normalized_phases):
                        new_ph["status"] = "locked" if merged_phases else "active"
                        merged_phases.append(new_ph)
                else:
                    # Safe default ("merge" / "append"): preserve every existing phase & step.
                    # Match by phase id/title when possible; otherwise append steps into active/last phase
                    # when adding a small set of steps, or append new phases without wiping existing ones.
                    existing_by_id = {
                        str(ph.get("id") or "").strip(): idx
                        for idx, ph in enumerate(merged_phases)
                        if ph.get("id")
                    }
                    existing_by_title = {
                        str(ph.get("title") or "").strip().lower(): idx
                        for idx, ph in enumerate(merged_phases)
                        if ph.get("title")
                    }
                    unmatched_phases: List[Dict[str, Any]] = []
                    for new_ph in copy.deepcopy(normalized_phases):
                        nid = str(new_ph.get("id") or "").strip()
                        ntitle = str(new_ph.get("title") or "").strip().lower()
                        match_idx = existing_by_id.get(nid)
                        if match_idx is None:
                            match_idx = existing_by_title.get(ntitle)
                        if match_idx is not None:
                            merged_phases[match_idx]["steps"], _ = cls._merge_steps_no_duplicates(
                                merged_phases[match_idx].get("steps") or [],
                                new_ph.get("steps") or [],
                            )
                        else:
                            unmatched_phases.append(new_ph)

                    if unmatched_phases:
                        total_unmatched_steps = sum(
                            len(p.get("steps") or []) for p in unmatched_phases
                        )
                        if len(unmatched_phases) == 1 and total_unmatched_steps <= 4:
                            target_idx = cls._pick_target_phase_index(merged_phases)
                            merged_phases[target_idx]["steps"], _ = (
                                cls._merge_steps_no_duplicates(
                                    merged_phases[target_idx].get("steps") or [],
                                    unmatched_phases[0].get("steps") or [],
                                )
                            )
                        else:
                            for new_ph in unmatched_phases:
                                new_ph["status"] = "locked" if merged_phases else "active"
                                merged_phases.append(new_ph)

                for idx, ph in enumerate(merged_phases, start=1):
                    ph["number"] = idx

                eff_title = explicit_title or existing.get("title") or trail_title
                eff_notes = (
                    teacher_notes
                    if explicit_notes is not None
                    else (existing.get("teacher_notes") or "")
                )
                eff_unlocked = (
                    is_unlocked
                    if has_explicit_unlock
                    else bool(existing.get("is_unlocked_for_student", False))
                )
                eff_trail_id = (
                    existing.get("trail_id")
                    or f"trail-{student.username}-{uuid.uuid4().hex[:6]}"
                )

            trail_payload = {
                **existing,
                "trail_id": eff_trail_id,
                "username": student.username,
                "level": (student.level or target_level or "A1").upper(),
                "title": eff_title,
                "teacher_notes": eff_notes,
                "is_teacher_custom": True,
                "is_unlocked_for_student": eff_unlocked,
                "phases": merged_phases,
            }
            LearningTrailService.save_student_trail(
                teacher_user=staff_user,
                student_username=student.username,
                trail_data=trail_payload,
                preserve_student_progress=True,
            )
            updated_students.append(student.username)
            final_phase_count = len(merged_phases)
            final_step_count = sum(len(ph.get("steps") or []) for ph in merged_phases)
            final_unlocked = eff_unlocked

        return {
            "ok": True,
            "action": "tati_propose_learning_trail",
            "mode": mode,
            "title": trail_title,
            "level": target_level,
            "phase_count": final_phase_count,
            "step_count": final_step_count,
            "updated_students": updated_students,
            "updated_count": len(updated_students),
            "is_unlocked_for_student": final_unlocked,
            "status_label": "Unlocked" if final_unlocked else "Draft (Locked for Review)",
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
        from apps.chat.services.memory import StudentMemoryService

        User = get_user_model()
        username = str(payload.get("username") or "").strip()
        student = User.objects.filter(username__iexact=username).first()
        if not student:
            return {
                "ok": False,
                "action": "tati_get_student_context",
                "error": f"Student '{username}' not found.",
            }

        dossier = StudentMemoryService.build_student_memory_dossier(
            student, max_chars=1600
        )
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
    def _generate_student_exam(
        cls, staff_user, payload: Dict[str, Any]
    ) -> Dict[str, Any]:
        from apps.activities.exams.admin_review import AdminExamReviewService

        username = str(payload.get("username") or "").strip()
        if not username:
            return {
                "ok": False,
                "action": "tati_generate_student_exam",
                "error": "Student 'username' is required.",
            }
        try:
            res = AdminExamReviewService.generate_student_exam(
                username=username,
            )
            return {
                "ok": True,
                "action": "tati_generate_student_exam",
                "username": username,
                "title": f"Trimestral Exam for @{username}",
                "status_label": "Pending Teacher Review",
                "dashboard_url": f"/dashboard?tab=exams&student={username}",
                "dashboard_label": "Review in Exams",
                "details": (
                    str(res.get("message") or "Exam generated")[:200]
                    if isinstance(res, dict)
                    else "Exam generated"
                ),
            }
        except Exception as e:
            return {
                "ok": False,
                "action": "tati_generate_student_exam",
                "error": str(e),
            }

    @classmethod
    def _list_whatsapp_allowed_groups(cls, staff_user) -> Dict[str, Any]:
        from apps.notifications.services.whatsapp_agent_service import (
            WhatsAppAgentService,
            resolve_owner_scope,
        )

        scope = resolve_owner_scope(staff_user)
        groups = [
            g for g in WhatsAppAgentService.list_groups(scope) if g.get("is_allowed")
        ]
        return {
            "ok": True,
            "action": "tati_list_whatsapp_allowed_groups",
            "needs_followup": True,
            "owner_scope": scope,
            "count": len(groups),
            "groups": groups,
            "dashboard_url": "/dashboard?tab=whatsapp",
            "dashboard_label": "Abrir WhatsApp Config",
        }

    @classmethod
    def _list_whatsapp_templates_and_schedules(cls, staff_user) -> Dict[str, Any]:
        from apps.notifications.services.whatsapp_agent_service import (
            WhatsAppAgentService,
            resolve_owner_scope,
        )

        scope = resolve_owner_scope(staff_user)
        return {
            "ok": True,
            "action": "tati_list_whatsapp_templates_and_schedules",
            "needs_followup": True,
            "owner_scope": scope,
            "templates": WhatsAppAgentService.list_templates(scope),
            "schedules": WhatsAppAgentService.list_schedules(scope),
            "dashboard_url": "/dashboard?tab=whatsapp",
            "dashboard_label": "Abrir Formatos e Agendamentos",
        }

    @classmethod
    def _send_whatsapp_message(
        cls, staff_user, payload: Dict[str, Any]
    ) -> Dict[str, Any]:
        from apps.notifications.services.whatsapp_agent_service import (
            WhatsAppAgentService,
            resolve_owner_scope,
        )

        scope = resolve_owner_scope(staff_user)
        raw_target_type = str(payload.get("target_type") or "").strip().lower()
        raw_group = str(
            payload.get("group_name")
            or payload.get("group")
            or payload.get("group_jid")
            or ""
        ).strip()
        raw_student = str(
            payload.get("student_username")
            or payload.get("student")
            or payload.get("username")
            or ""
        ).strip()
        raw_phone = str(
            payload.get("phone")
            or payload.get("number")
            or payload.get("phone_number")
            or payload.get("whatsapp")
            or ""
        ).strip()
        raw_to = str(
            payload.get("to") or payload.get("recipient") or payload.get("target") or ""
        ).strip()

        target_type = raw_target_type
        if not target_type:
            if raw_group or "@g.us" in raw_to:
                target_type = "group"
                raw_group = raw_group or raw_to
            elif raw_phone or len("".join(c for c in raw_to if c.isdigit())) >= 8:
                target_type = "phone"
                raw_phone = raw_phone or raw_to
            elif raw_student or raw_to:
                target_type = "student"
                raw_student = raw_student or raw_to
            elif scope == "programmer":
                # No Sandbox Programador, "envie no meu whatsapp" sem especificar número cai direto no número do Caio
                target_type = "phone"
                raw_phone = "5524999139693"

        common_kwargs = {
            "owner_scope": scope,
            "message": str(
                payload.get("message")
                or payload.get("text")
                or payload.get("caption")
                or ""
            ),
            "image_path": str(
                payload.get("file_path") or payload.get("image_path") or ""
            ),
            "image_base64": str(
                payload.get("file_base64") or payload.get("image_base64") or ""
            ),
            "file_name": str(payload.get("file_name") or payload.get("filename") or ""),
            "attach_activity_card": bool(payload.get("attach_activity_card", False)),
            "activity_type": str(payload.get("activity_type") or ""),
            "activity_title": str(payload.get("activity_title") or ""),
        }

        if target_type == "group":
            res = WhatsAppAgentService.send_to_group(
                group_name_or_jid=raw_group,
                template_slug=str(payload.get("template_slug") or ""),
                variables=(
                    payload.get("variables")
                    if isinstance(payload.get("variables"), dict)
                    else None
                ),
                **common_kwargs,
            )
        elif target_type == "student":
            res = WhatsAppAgentService.send_to_student(
                student_query=raw_student,
                template_slug=str(payload.get("template_slug") or ""),
                variables=(
                    payload.get("variables")
                    if isinstance(payload.get("variables"), dict)
                    else None
                ),
                **common_kwargs,
            )
        elif target_type == "phone":
            res = WhatsAppAgentService.send_direct_phone(
                phone=raw_phone or ("5524999139693" if scope == "programmer" else ""),
                **common_kwargs,
            )
        else:
            res = {
                "ok": False,
                "error": "Informe o destinatário (group_name, student_username ou phone).",
            }

        return {
            **res,
            "action": "tati_send_whatsapp_message",
            "dashboard_url": "/dashboard?tab=whatsapp",
            "dashboard_label": "Abrir WhatsApp Config",
        }

    @classmethod
    def _manage_whatsapp_schedule(
        cls, staff_user, payload: Dict[str, Any]
    ) -> Dict[str, Any]:
        from apps.notifications.services.whatsapp_agent_service import (
            WhatsAppAgentService,
            resolve_owner_scope,
        )

        scope = resolve_owner_scope(staff_user)
        res = WhatsAppAgentService.upsert_schedule(owner_scope=scope, data=payload)
        return {
            **res,
            "action": "tati_manage_whatsapp_schedule",
            "dashboard_url": "/dashboard?tab=whatsapp",
            "dashboard_label": "Ver Agendamentos Mensais",
        }
