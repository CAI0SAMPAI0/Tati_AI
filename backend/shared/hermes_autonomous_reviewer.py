"""
Autonomous Hermes CEFR Quality Reviewer & Manual Edit Governance.

Purpose:
  - Runs automatically in the background (after scheduled CEFR generation AND periodically via Celery Beat)
    without needing the teacher or programmer to send a manual command.
  - Audits scheduled/draft CEFR Flashcards and CEFR Simulations for pedagogical quality:
      * Strict English-only student content aligned to the target CEFR level
      * No placeholders ("Option A", "N/A"), no embedded Markdown images or URLs in text
      * Valid 4-option multiple-choice sets containing the exact `front` term
      * Real, concrete, text-free Colab GPU images queued automatically for cards lacking clean photos
      * Complete, engaging CEFR Simulation scenarios, roles, and communicative goals
  - STRICT MANUAL-EDIT PROTECTION:
      * Any CEFR Flashcard, Flashcard Group (level + topic), CEFR Simulation, or Module Deck
        manually edited by a teacher/programmer is permanently protected by `ManualEditTracker`
        and MUST NEVER be overwritten by autonomous Hermes review runs.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from django.conf import settings
from django.core.cache import cache

logger = logging.getLogger(__name__)

_STATE_LOCK = threading.RLock()
_REDIS_STATE_KEY = "tati:hermes:cefr_governance:v1"

_PLACEHOLDER_RE = re.compile(
    r"^(alternative\s*\d*|option\s*[a-d\d]*|choice\s*[a-d\d]*|item\s*\d*|n/?a|-+|tbd|todo)$",
    re.IGNORECASE,
)
_MD_OR_URL_RE = re.compile(r"!\[[^\]]*\]\([^)]*\)|<img\b[^>]*>|https?://\S+", re.IGNORECASE)
_PT_MARKERS_RE = re.compile(
    r"\b(você|voce|aluno|professora|exemplo|tradução|traducao|significado|conversa\s+sobre|praticar\s+inglês)\b",
    re.IGNORECASE,
)


def _normalize_group_slug(level: str, topic: str) -> str:
    lvl = str(level or "A1").strip().upper()
    slug = re.sub(r"[^a-z0-9]+", "_", str(topic or "general").strip().lower()).strip("_") or "general"
    return f"{lvl}:{slug}"


def _governance_file_path() -> str:
    media_root = getattr(settings, "MEDIA_ROOT", "/app/media") or "/app/media"
    return os.path.join(str(media_root), "hermes_cefr_governance.json")


def _load_governance_state() -> Dict[str, Any]:
    with _STATE_LOCK:
        # 1. Try disk first (authoritative persistent store across container restarts)
        path = _governance_file_path()
        if os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    data.setdefault("manual_edits", {})
                    data.setdefault("reviewed_items", {})
                    data.setdefault("review_runs", [])
                    return data
            except Exception as exc:
                logger.debug(f"[Hermes Governance] Could not read {path}: {exc}")

        # 2. Fallback to cache
        try:
            cached = cache.get(_REDIS_STATE_KEY)
            if isinstance(cached, dict):
                cached.setdefault("manual_edits", {})
                cached.setdefault("reviewed_items", {})
                cached.setdefault("review_runs", [])
                return cached
        except Exception:
            pass

        return {"manual_edits": {}, "reviewed_items": {}, "review_runs": []}


def _save_governance_state(state: Dict[str, Any]) -> None:
    with _STATE_LOCK:
        # Cap history sizes so file stays compact
        runs = state.get("review_runs") or []
        if len(runs) > 30:
            state["review_runs"] = runs[-30:]

        path = _governance_file_path()
        tmp = f"{path}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(state, f, ensure_ascii=False, indent=2)
            os.replace(tmp, path)
        except Exception as exc:
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except OSError:
                pass
            logger.debug(f"[Hermes Governance] Disk write skipped: {exc}")

        try:
            cache.set(_REDIS_STATE_KEY, state, timeout=86400 * 30)
        except Exception:
            pass


class ManualEditTracker:
    """
    Tracks manual human edits across CEFR Flashcards, Flashcard Groups, CEFR Simulations,
    and Module Decks so autonomous Hermes background reviews NEVER overwrite human edits.
    """

    @staticmethod
    def _key(entity_type: str, entity_id: str) -> str:
        return f"{str(entity_type).strip().lower()}:{str(entity_id).strip()}"

    @classmethod
    def mark_manual_edit(
        cls,
        entity_type: str,
        entity_id: str,
        edited_by: str = "staff",
        note: str = "",
    ) -> None:
        if not entity_type or not entity_id:
            return
        state = _load_governance_state()
        state["manual_edits"][cls._key(entity_type, entity_id)] = {
            "edited_by": str(edited_by or "staff"),
            "edited_at": datetime.now(timezone.utc).isoformat(),
            "note": str(note or "")[:160],
        }
        _save_governance_state(state)

    @classmethod
    def mark_cefr_flashcard_group_manual(
        cls,
        level: str,
        topic: str,
        edited_by: str = "staff",
        card_ids: Optional[List[str]] = None,
    ) -> None:
        state = _load_governance_state()
        now_iso = datetime.now(timezone.utc).isoformat()
        group_key = cls._key("cefr_flashcard_group", _normalize_group_slug(level, topic))
        state["manual_edits"][group_key] = {
            "edited_by": str(edited_by or "staff"),
            "edited_at": now_iso,
            "note": f"Manual group save ({level} / {topic})",
        }
        for cid in card_ids or []:
            if cid:
                state["manual_edits"][cls._key("cefr_flashcard", str(cid))] = {
                    "edited_by": str(edited_by or "staff"),
                    "edited_at": now_iso,
                    "note": "Manual card edit",
                }
        _save_governance_state(state)

    @classmethod
    def is_manually_edited(cls, entity_type: str, entity_id: str) -> bool:
        if not entity_type or not entity_id:
            return False
        state = _load_governance_state()
        return cls._key(entity_type, entity_id) in (state.get("manual_edits") or {})

    @classmethod
    def is_cefr_flashcard_group_manual(cls, level: str, topic: str) -> bool:
        return cls.is_manually_edited("cefr_flashcard_group", _normalize_group_slug(level, topic))

    @classmethod
    def get_recent_review_runs(cls, limit: int = 10) -> List[Dict[str, Any]]:
        state = _load_governance_state()
        runs = state.get("review_runs") or []
        return list(reversed(runs[-limit:]))


class HermesAutonomousCEFRReviewer:
    """
    Autonomous background pedagogical reviewer for CEFR Materials generated by schedules.
    Detects low-quality/incomplete drafts, improves them automatically via LLM (or deterministic rules),
    queues Colab GPU image generation for missing/broken photos, and ALWAYS leaves manual human edits untouched.
    """

    @staticmethod
    def _clean_text(val: Any) -> str:
        raw = str(val or "")
        cleaned = _MD_OR_URL_RE.sub("", raw)
        return re.sub(r"\s+", " ", cleaned).strip()

    @classmethod
    def _audit_flashcard_deterministic(cls, fc) -> Tuple[List[str], Dict[str, Any]]:
        """
        Inspects a CEFR Flashcard and returns (issues_list, deterministic_fixes).
        """
        issues: List[str] = []
        fixes: Dict[str, Any] = {}

        front = str(fc.front or "").strip()
        clean_front = cls._clean_text(front)
        if not clean_front or len(clean_front) < 2 or _PLACEHOLDER_RE.match(clean_front):
            issues.append("invalid_or_placeholder_front")
        elif clean_front != front:
            issues.append("dirty_front_url_or_markdown")
            fixes["front"] = clean_front

        if _PT_MARKERS_RE.search(clean_front):
            issues.append("portuguese_text_in_front")

        # Back/explanation must never contain broken markdown images or raw URLs
        back = str(fc.back or "").strip()
        if back and _MD_OR_URL_RE.search(back):
            issues.append("markdown_or_url_in_back")
            fixes["back"] = cls._clean_text(back)

        # Options validation: must contain 4 distinct entries with `front` first and no placeholders
        opts = fc.options if isinstance(fc.options, list) else []
        clean_opts: List[str] = []
        seen_low: set[str] = set()
        effective_front = fixes.get("front") or clean_front or front
        if effective_front:
            clean_opts.append(effective_front)
            seen_low.add(effective_front.lower())
        for o in opts:
            co = cls._clean_text(o)
            if not co or _PLACEHOLDER_RE.match(co) or co.lower() in seen_low:
                continue
            seen_low.add(co.lower())
            clean_opts.append(co)
            if len(clean_opts) >= 4:
                break

        if len(clean_opts) < 4 or opts != clean_opts:
            issues.append("weak_or_incomplete_options")
            fixes["options"] = clean_opts

        # Image validation: needs a real owned/Cloudinary/Colab WebP image
        img_url = str(fc.image_url or "").strip()
        img_low = img_url.lower()
        needs_colab_photo = (
            not img_url
            or any(bad in img_low for bad in ("placeholder", "example.com", "dummyimage", "loremflickr", "unsplash.com/photo-1518717758536"))
            or ("flashcard_images/" not in img_low and "res.cloudinary.com/" not in img_low)
        )
        if needs_colab_photo:
            issues.append("missing_or_external_image")

        return issues, fixes

    @classmethod
    def _audit_simulation_deterministic(cls, sim) -> List[str]:
        issues: List[str] = []
        topic = str(sim.topic or "").strip()
        scenario = str(sim.scenario or "").strip()
        goal = str(sim.goal or "").strip()
        roles = sim.roles if isinstance(sim.roles, dict) else {}

        if not topic or len(topic) < 3 or _PT_MARKERS_RE.search(topic):
            issues.append("weak_or_non_english_topic")
        if not scenario or len(scenario) < 30 or _PT_MARKERS_RE.search(scenario):
            issues.append("weak_or_non_english_scenario")
        if not goal or len(goal) < 15 or _PT_MARKERS_RE.search(goal):
            issues.append("weak_or_non_english_goal")
        if not roles.get("student") or not roles.get("ai"):
            issues.append("missing_roles")
        return issues

    @classmethod
    def _llm_improve_flashcards(
        cls,
        level: str,
        topic: str,
        cards_payload: List[Dict[str, Any]],
    ) -> Optional[Dict[str, Dict[str, Any]]]:
        """
        Uses Groq/Gemini LLM to fix weak flashcards (English-only CEFR terms, 3 strong distractors,
        and concrete text-free visual prompts for Colab SDXL). Returns map by card id.
        """
        api_key = (os.getenv("GROQ_API_KEY") or os.getenv("GROQ_API_KEY_1") or "").strip()
        if not api_key or not cards_payload:
            return None
        try:
            from groq import Groq

            client = Groq(api_key=api_key, max_retries=0)
            model = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")
            prompt = (
                f"You are Hermes, autonomous ESL Quality Reviewer for Teacher Tatiana's CEFR {level} curriculum.\n"
                f"Review these scheduled flashcards for topic \"{topic}\" (CEFR {level}).\n"
                "For each card that has issues, fix it following STRICT RULES:\n"
                "1. 'front': natural English word or short phrase (1-4 words) strictly appropriate for CEFR "
                f"{level}. NEVER Portuguese, NEVER placeholders.\n"
                "2. 'distractors': array of EXACTLY 3 plausible, distinct English wrong answers at the same CEFR level.\n"
                "3. 'image_prompt': concrete visual description in English for SDXL image generation depicting 'front' "
                "(clean editorial photography for concrete objects/actions, or clean isometric 3D editorial studio metaphor "
                "for abstract concepts). NEVER request scoreboards, tables, lists, text, letters, numbers, or screens with code.\n"
                f"Cards to review:\n{json.dumps(cards_payload, ensure_ascii=False)}\n\n"
                'Return ONLY valid JSON: {"cards": [{"id": "...", "front": "...", "distractors": ["...","...","..."], "image_prompt": "..."}]}'
            )
            res = client.chat.completions.create(
                model=model,
                messages=[{"role": "user", "content": prompt}],
                response_format={"type": "json_object"},
                temperature=0.2,
            )
            parsed = json.loads(res.choices[0].message.content)
            out: Dict[str, Dict[str, Any]] = {}
            for item in parsed.get("cards") or []:
                if isinstance(item, dict) and item.get("id"):
                    out[str(item["id"])] = item
            return out
        except Exception as exc:
            logger.debug(f"[Hermes Auto-Review] LLM flashcard polish skipped: {exc}")
            return None

    @classmethod
    def _llm_improve_simulation(cls, sim, issues: List[str]) -> Optional[Dict[str, Any]]:
        api_key = (os.getenv("GROQ_API_KEY") or os.getenv("GROQ_API_KEY_1") or "").strip()
        if not api_key:
            return None
        try:
            from groq import Groq

            client = Groq(api_key=api_key, max_retries=0)
            model = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")
            prompt = (
                f"You are Hermes, autonomous ESL Quality Reviewer for Teacher Tatiana's CEFR {sim.level} simulations.\n"
                f"This scheduled roleplay simulation has issues: {issues}.\n"
                f"Current data: topic={sim.topic!r}, scenario={sim.scenario!r}, goal={sim.goal!r}, roles={sim.roles!r}.\n"
                "Rewrite it in crisp, natural, engaging ENGLISH strictly aligned to CEFR "
                f"{sim.level} with concrete real-world context, clear student/ai roles, and an actionable speaking goal.\n"
                'Return ONLY JSON: {"topic": "...", "scenario": "...", "goal": "...", "roles": {"student": "...", "ai": "..."}}'
            )
            res = client.chat.completions.create(
                model=model,
                messages=[{"role": "user", "content": prompt}],
                response_format={"type": "json_object"},
                temperature=0.25,
            )
            parsed = json.loads(res.choices[0].message.content)
            if isinstance(parsed, dict) and parsed.get("scenario"):
                return parsed
        except Exception as exc:
            logger.debug(f"[Hermes Auto-Review] LLM simulation polish skipped: {exc}")
        return None

    @classmethod
    def review_recent_cefr_materials(
        cls,
        *,
        trigger: str = "periodic",
        schedule_id: Optional[str] = None,
        max_groups: int = 5,
        max_simulations: int = 5,
    ) -> Dict[str, Any]:
        """
        Audits draft CEFR Flashcards & CEFR Simulations in background, automatically fixes
        quality defects, queues Colab GPU image generation when needed, and STRICTLY skips
        any item edited manually by a teacher or programmer.
        """
        from collections import defaultdict
        from apps.activities.models import Flashcard
        from apps.chat.models import CEFRSimulation
        from shared.colab_runner import ColabRunner

        state = _load_governance_state()
        reviewed_map = state.get("reviewed_items") or {}

        summary: Dict[str, Any] = {
            "success": True,
            "trigger": trigger,
            "schedule_id": schedule_id,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "flashcards_checked": 0,
            "flashcards_fixed": 0,
            "flashcards_skipped_manual": 0,
            "flashcard_images_queued": 0,
            "simulations_checked": 0,
            "simulations_fixed": 0,
            "simulations_skipped_manual": 0,
            "details": [],
        }

        # ------------------------------------------------------------------
        # 1. Audit draft CEFR Flashcards (grouped by level + topic)
        # ------------------------------------------------------------------
        draft_cards = list(
            Flashcard.objects.filter(is_published=False).order_by("-created_at")[:120]
        )
        groups: Dict[Tuple[str, str], List[Any]] = defaultdict(list)
        for fc in draft_cards:
            groups[(str(fc.level or "A1").upper(), str(fc.topic or "General").strip())].append(fc)

        colab_card_ids: List[str] = []
        colab_prompts_by_id: Dict[str, str] = {}
        changed_any_cefr = False

        for (lvl, topic), cards in list(groups.items())[:max_groups]:
            group_slug = _normalize_group_slug(lvl, topic)
            if ManualEditTracker.is_cefr_flashcard_group_manual(lvl, topic):
                summary["flashcards_skipped_manual"] += len(cards)
                continue

            # Filter out individually manually-edited cards & already-clean recently reviewed cards
            cards_to_inspect = []
            for fc in cards:
                cid = str(fc.id)
                if ManualEditTracker.is_manually_edited("cefr_flashcard", cid):
                    summary["flashcards_skipped_manual"] += 1
                    continue
                cards_to_inspect.append(fc)

            if not cards_to_inspect:
                continue

            needs_llm: List[Dict[str, Any]] = []
            det_fixes_by_id: Dict[str, Tuple[List[str], Dict[str, Any]]] = {}
            sibling_fronts = [cls._clean_text(c.front) for c in cards_to_inspect if cls._clean_text(c.front)]

            for fc in cards_to_inspect:
                cid = str(fc.id)
                summary["flashcards_checked"] += 1
                issues, det_fixes = cls._audit_flashcard_deterministic(fc)
                det_fixes_by_id[cid] = (issues, det_fixes)

                needs_polish = any(
                    iss in issues
                    for iss in (
                        "invalid_or_placeholder_front",
                        "portuguese_text_in_front",
                        "weak_or_incomplete_options",
                        "missing_or_external_image",
                    )
                )
                if needs_polish and cid not in reviewed_map:
                    needs_llm.append(
                        {
                            "id": cid,
                            "front": fc.front,
                            "options": fc.options or [],
                            "issues": issues,
                        }
                    )

            llm_fixes = (
                cls._llm_improve_flashcards(lvl, topic, needs_llm[:15])
                if needs_llm
                else None
            )

            group_fixed_count = 0
            for fc in cards_to_inspect:
                cid = str(fc.id)
                issues, det_fixes = det_fixes_by_id.get(cid, ([], {}))
                if not issues:
                    reviewed_map[cid] = summary["timestamp"]
                    continue

                # Double-check manual edit lock right before saving
                if ManualEditTracker.is_manually_edited("cefr_flashcard", cid):
                    summary["flashcards_skipped_manual"] += 1
                    continue

                llm_item = (llm_fixes or {}).get(cid) if isinstance(llm_fixes, dict) else None
                dirty_fields: List[str] = []

                if llm_item:
                    new_front = cls._clean_text(llm_item.get("front") or "")
                    if new_front and len(new_front) >= 2 and not _PLACEHOLDER_RE.match(new_front):
                        if new_front != fc.front:
                            fc.front = new_front
                            dirty_fields.append("front")
                    raw_d = llm_item.get("distractors") or []
                    if isinstance(raw_d, list):
                        clean_d = [
                            cls._clean_text(d)
                            for d in raw_d
                            if cls._clean_text(d)
                            and cls._clean_text(d).lower() != fc.front.lower()
                            and not _PLACEHOLDER_RE.match(cls._clean_text(d))
                        ][:3]
                        if len(clean_d) >= 3:
                            new_opts = [fc.front] + clean_d
                            if fc.options != new_opts:
                                fc.options = new_opts
                                dirty_fields.append("options")
                    img_p = cls._clean_text(llm_item.get("image_prompt") or "")
                    if img_p and "missing_or_external_image" in issues:
                        colab_prompts_by_id[cid] = img_p

                # Apply deterministic cleanups if still needed
                if "front" in det_fixes and "front" not in dirty_fields:
                    fc.front = det_fixes["front"]
                    dirty_fields.append("front")
                if "back" in det_fixes:
                    fc.back = det_fixes["back"]
                    dirty_fields.append("back")
                if "options" in det_fixes and "options" not in dirty_fields:
                    opts = list(det_fixes["options"])
                    seen_o = {o.lower() for o in opts}
                    for sib in sibling_fronts:
                        if len(opts) >= 4:
                            break
                        if sib.lower() not in seen_o:
                            opts.append(sib)
                            seen_o.add(sib.lower())
                    if opts and fc.options != opts:
                        fc.options = opts
                        dirty_fields.append("options")

                if dirty_fields:
                    fc.save(update_fields=list(dict.fromkeys(dirty_fields)))
                    group_fixed_count += 1
                    summary["flashcards_fixed"] += 1
                    changed_any_cefr = True

                if "missing_or_external_image" in issues and cid not in colab_card_ids:
                    colab_card_ids.append(cid)

                reviewed_map[cid] = summary["timestamp"]

            if group_fixed_count > 0:
                summary["details"].append(
                    f"CEFR Flashcards [{lvl}] '{topic}': fixed {group_fixed_count} card(s)."
                )

        # Queue Colab GPU images for any draft CEFR cards lacking real Colab/Cloudinary images
        if colab_card_ids and ColabRunner.is_available():
            try:
                from apps.activities.tasks import generate_flashcard_images_colab_task

                capped = colab_card_ids[:25]
                generate_flashcard_images_colab_task.delay(
                    card_ids=capped,
                    overwrite=True,
                    prompts_by_id=colab_prompts_by_id,
                )
                summary["flashcard_images_queued"] = len(capped)
                summary["details"].append(
                    f"Queued Google Colab GPU photos for {len(capped)} CEFR flashcard(s)."
                )
            except Exception as colab_err:
                logger.warning(f"[Hermes Auto-Review] Could not queue Colab images: {colab_err}")

        # ------------------------------------------------------------------
        # 2. Audit draft CEFR Simulations
        # ------------------------------------------------------------------
        draft_sims = list(
            CEFRSimulation.objects.filter(is_published=False).order_by("-created_at")[:max_simulations]
        )
        for sim in draft_sims:
            sid = str(sim.id)
            roles = sim.roles if isinstance(sim.roles, dict) else {}
            if roles.get("_manual_edit") or ManualEditTracker.is_manually_edited("cefr_simulation", sid):
                summary["simulations_skipped_manual"] += 1
                continue

            summary["simulations_checked"] += 1
            issues = cls._audit_simulation_deterministic(sim)
            if not issues:
                reviewed_map[f"sim:{sid}"] = summary["timestamp"]
                continue

            # Ensure basic role defaults even if LLM is unavailable
            improved = cls._llm_improve_simulation(sim, issues)
            dirty: List[str] = []
            if improved:
                if improved.get("topic") and str(improved["topic"]).strip() != sim.topic:
                    sim.topic = str(improved["topic"]).strip()[:255]
                    dirty.append("topic")
                if improved.get("scenario") and str(improved["scenario"]).strip() != sim.scenario:
                    sim.scenario = str(improved["scenario"]).strip()
                    dirty.append("scenario")
                if improved.get("goal") and str(improved["goal"]).strip() != sim.goal:
                    sim.goal = str(improved["goal"]).strip()
                    dirty.append("goal")
                if isinstance(improved.get("roles"), dict) and improved["roles"].get("student") and improved["roles"].get("ai"):
                    sim.roles = {
                        "student": str(improved["roles"]["student"]).strip(),
                        "ai": str(improved["roles"]["ai"]).strip(),
                    }
                    dirty.append("roles")
            else:
                if "missing_roles" in issues:
                    sim.roles = {
                        "student": roles.get("student") or "Student",
                        "ai": roles.get("ai") or "Teacher Tatiana",
                    }
                    dirty.append("roles")
                if "weak_or_non_english_goal" in issues and not (sim.goal or "").strip():
                    sim.goal = f"Practice natural English communication about {sim.topic} at CEFR level {sim.level}."
                    dirty.append("goal")

            if dirty:
                sim.save(update_fields=list(dict.fromkeys(dirty)))
                summary["simulations_fixed"] += 1
                changed_any_cefr = True
                summary["details"].append(
                    f"CEFR Simulation [{sim.level}] '{sim.topic}': improved ({', '.join(dirty)})."
                )
            reviewed_map[f"sim:{sid}"] = summary["timestamp"]

        state["reviewed_items"] = reviewed_map
        runs = state.get("review_runs") or []
        runs.append(summary)
        state["review_runs"] = runs
        _save_governance_state(state)

        if changed_any_cefr:
            try:
                from apps.activities.api import _broadcast_cefr_content_updated

                _broadcast_cefr_content_updated(
                    "hermes_autonomous_review",
                    {
                        "flashcards_fixed": summary["flashcards_fixed"],
                        "simulations_fixed": summary["simulations_fixed"],
                        "flashcard_images_queued": summary["flashcard_images_queued"],
                    },
                )
            except Exception:
                pass
            try:
                from apps.authentication.models import User
                from apps.notifications.models import Notification
                from apps.notifications.realtime.websocket import notify_user

                body_parts = []
                if summary["flashcards_fixed"]:
                    body_parts.append(f"{summary['flashcards_fixed']} flashcard(s) melhorado(s)")
                if summary["flashcard_images_queued"]:
                    body_parts.append(f"{summary['flashcard_images_queued']} imagem(ns) enviada(s) para geração")
                if summary["simulations_fixed"]:
                    body_parts.append(f"{summary['simulations_fixed']} simulação(ões) ajustada(s)")
                notif_body = (
                    "Taty's Agent revisou CEFR Materials automaticamente: "
                    + ", ".join(body_parts)
                    + ". Edições manuais foram preservadas — abra CEFR Materials para verificar."
                )
                for staff in User.objects.filter(role__in=["professor", "teacher", "programador", "admin"]).only("username")[:10]:
                    notif = Notification.objects.create(
                        username=staff.username,
                        category="agent",
                        title="Taty's Agent aprimorou CEFR Materials",
                        body=notif_body,
                    )
                    notify_user(
                        staff.username,
                        "in_app_notification",
                        {
                            "id": str(notif.id),
                            "title": notif.title,
                            "body": notif.body,
                            "category": "agent",
                            "url": "/dashboard?tab=cefr",
                            "created_at": summary["timestamp"],
                        },
                    )
            except Exception as notif_exc:
                logger.debug(f"[Hermes Auto-Review] Staff notification skipped: {notif_exc}")

        logger.info(
            "[Hermes Auto-Review] Completed (%s): fc_checked=%d fc_fixed=%d fc_manual_skipped=%d "
            "imgs_queued=%d sim_checked=%d sim_fixed=%d sim_manual_skipped=%d",
            trigger,
            summary["flashcards_checked"],
            summary["flashcards_fixed"],
            summary["flashcards_skipped_manual"],
            summary["flashcard_images_queued"],
            summary["simulations_checked"],
            summary["simulations_fixed"],
            summary["simulations_skipped_manual"],
        )
        return summary

    @classmethod
    def is_proactive_enabled_globally(cls) -> bool:
        """Checks whether staff enabled 24h proactive CEFR orchestration (defaults to True)."""
        try:
            from django.contrib.auth import get_user_model
            from shared.integrations_service import StaffIntegrationsService

            User = get_user_model()
            staff_users = list(
                User.objects.filter(role__in=["professor", "teacher", "programador", "admin"]).only("profile")[:10]
            )
            if not staff_users:
                return True
            flags = []
            for st in staff_users:
                prof = st.profile if isinstance(st.profile, dict) else {}
                store = prof.get(StaffIntegrationsService.PROFILE_KEY)
                if isinstance(store, dict):
                    ta = ((store.get("hermes") or {}).get("trail_agent") or {})
                    if isinstance(ta, dict) and "proactive_cefr_review_enabled" in ta:
                        flags.append(bool(ta["proactive_cefr_review_enabled"]))
            return any(flags) if flags else True
        except Exception:
            return True

    @classmethod
    def get_status_summary(cls, limit: int = 8) -> Dict[str, Any]:
        """Returns live 24h autonomous CEFR reviewer governance & run history for Taty's Agent UI."""
        state = _load_governance_state()
        runs = list(reversed((state.get("review_runs") or [])[-limit:]))
        manual_edits = state.get("manual_edits") or {}
        reviewed_items = state.get("reviewed_items") or {}
        return {
            "ok": True,
            "enabled": cls.is_proactive_enabled_globally(),
            "schedule_label": "Automático 24h (a cada 30 min + pós-geração CEFR)",
            "protected_manual_edits_count": len(manual_edits),
            "reviewed_items_count": len(reviewed_items),
            "last_run_at": runs[0].get("timestamp") if runs else None,
            "recent_runs": runs,
        }
