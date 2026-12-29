import logging
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional
from django.core.cache import cache
from django.db import connection
from django.db.models import Count, Max, Q
from django.db.models.functions import TruncDate
from shared.exceptions import DomainHttpError as HttpError

from apps.activities.models import (
    ActivitySubmission,
    Flashcard,
    Game,
    Module,
    NewsItem,
    Podcast,
    PremiumContent,
    UserVocabulary,
)
from apps.authentication.models import User
from apps.chat.models import CEFRSimulation, Conversation, Message, SimulationScenario
from shared.cache import (
    get_cache_version,
    invalidate_dashboard_content_caches,
    invalidate_dashboard_reports_caches,
    invalidate_exam_caches,
    invalidate_whatsapp_students_caches,
    make_cache_segment,
    sync_cache_delete_many,
    sync_cache_get,
    sync_cache_set,
)
from shared.text_utils import normalize_slug
from .datetime_utils import (
    EXCLUDED_USERS,
    SP_TZ,
    format_sp_date,
    format_sp_datetime,
    format_sp_time,
    parse_dt_to_sp,
)

logger = logging.getLogger(__name__)


def _notify_dashboard_section(*args, **kwargs) -> None:
    import apps.dashboard.services as _pkg

    _pkg._notify_dashboard_section(*args, **kwargs)


class ContentAdminDashboardMixin:
    @staticmethod
    def get_flashcards_admin() -> list[dict]:
        cache_key = "dashboard_flashcards_admin_v1"
        cached = sync_cache_get(cache_key)
        if cached is not None:
            return cached

        import re
        from collections import defaultdict

        from apps.activities.tasks import get_module_colab_img_status
        from shared.activity_targeting import get_targets_map

        mod_targets = get_targets_map("flashcard_module")
        cefr_targets = get_targets_map("cefr_flashcard_deck")

        decks = []
        modules = Module.objects.all()
        for m in modules:
            fc = m.flashcards if isinstance(m.flashcards, list) else []
            colab_st = get_module_colab_img_status(str(m.id)) or {}
            decks.append(
                {
                    "id": str(m.id),
                    "title": m.title,
                    "description": m.description or "No description provided.",
                    "level": m.level,
                    "levels": m.levels or ([m.level] if m.level else []),
                    "target_students": mod_targets.get(str(m.id), []),
                    "card_count": len(fc),
                    "cards": fc,
                    "flashcards": fc,
                    "is_published": m.is_published,
                    "is_cefr": False,
                    "colab_images_status": colab_st.get("status") or "",
                    "created_at": "",
                }
            )

        # Agrupa flashcards CEFR por (level, topic)
        try:
            cf_cards = Flashcard.objects.all().order_by("-created_at")
            grouped_cf = defaultdict(list)
            for row in cf_cards:
                row_level = (row.level or "A1").upper()
                topic = (row.topic or "General Vocabulary").strip()
                grouped_cf[(row_level, topic)].append(row)

            for (lvl, topic), cards in grouped_cf.items():
                topic_slug = normalize_slug(topic)
                deck_id = f"cefr_fc_{lvl.lower()}_{topic_slug}"
                is_pub = all(c.is_published for c in cards)

                card_list = [
                    {
                        "front": c.front,
                        "back": c.back or "",
                        "explanation": c.explanation or "",
                        "options": c.options or [],
                        "image_url": c.image_url or "",
                    }
                    for c in cards
                ]

                decks.append(
                    {
                        "id": deck_id,
                        "title": topic,
                        "description": f"Vocabulary deck about {topic}.",
                        "card_count": len(cards),
                        "cards": card_list,
                        "flashcards": card_list,
                        "level": lvl,
                        "levels": [lvl],
                        "target_students": cefr_targets.get(deck_id, []),
                        "is_published": is_pub,
                        "is_cefr": True,
                        "created_at": (
                            cards[0].created_at.isoformat()
                            if cards[0].created_at
                            else ""
                        ),
                    }
                )
        except Exception as e:
            logger.warning(f"[DashboardService] Erro ao agrupar CEFR flashcards: {e}")

        decks.sort(key=lambda x: x.get("created_at") or "", reverse=True)
        sync_cache_set(cache_key, decks, ttl=300)
        return decks

    @staticmethod
    def create_flashcard_deck(data: dict) -> dict:
        title = data.get("title", "Novo Baralho")
        val = data.get("level")
        level = (
            "all"
            if val and str(val).lower().strip() in ["all", "todos", "any"]
            else (val or "A1").upper()
        )
        cards = data.get("flashcards") or data.get("cards") or []
        description = data.get("description", "")
        is_published = data.get("is_published", True)

        levels_val = data.get("levels") or ([level] if level else ["all"])
        m = Module.objects.create(
            title=title,
            level=level,
            levels=levels_val,
            description=description,
            flashcards=cards,
            is_published=is_published,
        )

        from shared.activity_targeting import set_targets

        resolved_targets = set_targets(
            "flashcard_module", str(m.id), data.get("target_students")
        )

        if is_published:
            try:
                from apps.notifications.services import NotificationDispatcher

                if resolved_targets:
                    for uname in resolved_targets:
                        NotificationDispatcher.dispatch_to_user(
                            username=uname,
                            title=f"Novo baralho para você: {m.title}",
                            body="A Professora Tatiana preparou flashcards personalizados para o seu estudo!",
                            category="new_activities",
                            url="/activities",
                            send_push=True,
                            send_whatsapp=False,
                        )
                else:
                    NotificationDispatcher.notify_students_for_activity(
                        activity_type="Flashcards",
                        title=m.title,
                        levels=m.levels or m.level,
                        is_published=True,
                        url="/activities",
                    )
            except Exception as exc:
                logger.warning(
                    f"[Dashboard] Erro ao notificar alunos de flashcards: {exc}"
                )

        _notify_dashboard_section("flashcards", "created", {"id": str(m.id)})
        return {
            "success": True,
            "id": str(m.id),
            "title": m.title,
            "card_count": len(cards),
            "target_students": resolved_targets,
        }

    @staticmethod
    def update_flashcard_deck(deck_id: str, data: dict) -> dict:
        import re
        import uuid

        if deck_id.startswith("cefr_fc_"):
            clean_deck_id = re.sub(r"(__draft|_draft|_pub)$", "", deck_id)
            parts = clean_deck_id.split("_")
            if len(parts) >= 4:
                level = parts[2].upper()
                topic_slug = normalize_slug("_".join(parts[3:]))
                cf_cards = list(Flashcard.objects.filter(level__iexact=level))
                matched_cards = [
                    c
                    for c in cf_cards
                    if normalize_slug(c.topic or "General Vocabulary") == topic_slug
                ]
                if not matched_cards:
                    raise HttpError(404, "Baralho CEFR não encontrado.")

                matched_ids = [c.id for c in matched_cards]
                current_topic = matched_cards[0].topic or "General Vocabulary"
                was_published = matched_cards[0].is_published
                now_published = (
                    bool(data["is_published"])
                    if "is_published" in data and data["is_published"] is not None
                    else was_published
                )
                target_level = (
                    str(data["level"]).strip().upper()
                    if data.get("level") and str(data["level"]).strip().lower() != "all"
                    else level
                )
                raw_title = (data.get("title") or "").strip()
                target_topic = (
                    re.sub(r"^CEFR\s+[A-Z0-9]+:\s*", "", raw_title).strip()
                    if raw_title and raw_title != "Novo Baralho"
                    else current_topic
                )

                incoming_cards = (
                    data.get("flashcards")
                    if data.get("flashcards") is not None
                    else data.get("cards")
                )
                if isinstance(incoming_cards, list) and len(incoming_cards) > 0:
                    Flashcard.objects.filter(id__in=matched_ids).delete()
                    new_cards = []
                    for item in incoming_cards:
                        front = str(item.get("front") or "").strip()
                        if not front:
                            continue
                        image_url_val = str(item.get("image_url") or "").strip()
                        video_url_val = str(item.get("video_url") or "").strip()
                        new_cards.append(
                            Flashcard(
                                id=uuid.uuid4(),
                                level=target_level,
                                topic=target_topic,
                                front=front,
                                back=str(item.get("back") or "").strip(),
                                explanation=str(item.get("explanation") or "").strip(),
                                image_url=image_url_val or video_url_val,
                                options=(
                                    item.get("options")
                                    if isinstance(item.get("options"), list)
                                    else []
                                ),
                                is_published=now_published,
                            )
                        )
                    if new_cards:
                        Flashcard.objects.bulk_create(new_cards)
                    card_total = len(new_cards)
                else:
                    update_fields = {}
                    if "is_published" in data and data["is_published"] is not None:
                        update_fields["is_published"] = now_published
                    if raw_title and raw_title != "Novo Baralho":
                        update_fields["topic"] = target_topic
                    if (
                        data.get("level")
                        and str(data["level"]).strip().lower() != "all"
                    ):
                        update_fields["level"] = target_level
                    if update_fields:
                        Flashcard.objects.filter(id__in=matched_ids).update(
                            **update_fields
                        )
                    card_total = len(matched_cards)

                if now_published and not was_published:
                    try:
                        from apps.notifications.services import NotificationDispatcher

                        NotificationDispatcher.notify_students_for_activity(
                            activity_type="Flashcards CEFR",
                            title=target_topic,
                            levels=target_level,
                            is_published=True,
                            url="/activities",
                        )
                    except Exception as exc:
                        logger.warning(f"[Dashboard] Erro ao notificar alunos: {exc}")

                if isinstance(incoming_cards, list) and len(incoming_cards) > 0:
                    try:
                        from shared.hermes_autonomous_reviewer import ManualEditTracker

                        ManualEditTracker.mark_cefr_flashcard_group_manual(
                            level=target_level,
                            topic=target_topic,
                            edited_by="dashboard_editor",
                            card_ids=[str(c.id) for c in new_cards],
                        )
                    except Exception:
                        pass

                _notify_dashboard_section("flashcards", "updated", {"id": deck_id})
                return {
                    "success": True,
                    "id": deck_id,
                    "title": target_topic,
                    "card_count": card_total,
                }
            raise HttpError(400, "ID do baralho CEFR inválido.")

        m = Module.objects.filter(id=deck_id).first()
        if not m:
            raise HttpError(404, "Baralho não encontrado.")
        was_published = m.is_published
        if data.get("title") and str(data["title"]).strip() != "Novo Baralho":
            m.title = str(data["title"]).strip()
        if data.get("level"):
            m.level = str(data["level"]).upper()
        if data.get("levels") is not None:
            m.levels = data["levels"]
        if data.get("description") is not None:
            m.description = data["description"]
        if data.get("flashcards") is not None or data.get("cards") is not None:
            m.flashcards = (
                data.get("flashcards")
                if data.get("flashcards") is not None
                else data.get("cards")
            )
        if "is_published" in data and data["is_published"] is not None:
            m.is_published = bool(data["is_published"])
        m.save()

        from shared.activity_targeting import get_targets, set_targets

        if "target_students" in data and data["target_students"] is not None:
            resolved_targets = set_targets(
                "flashcard_module", str(m.id), data["target_students"]
            )
        else:
            resolved_targets = get_targets("flashcard_module", str(m.id))

        if m.is_published and not was_published:
            try:
                from apps.notifications.services import NotificationDispatcher

                if resolved_targets:
                    for uname in resolved_targets:
                        NotificationDispatcher.dispatch_to_user(
                            username=uname,
                            title=f"Novo baralho para você: {m.title}",
                            body="A Professora Tatiana liberou flashcards personalizados para o seu estudo!",
                            category="new_activities",
                            url="/activities",
                            send_push=True,
                            send_whatsapp=False,
                        )
                else:
                    NotificationDispatcher.notify_students_for_activity(
                        activity_type="Flashcards",
                        title=m.title,
                        levels=m.levels or m.level,
                        is_published=True,
                        url="/activities",
                    )
            except Exception as exc:
                logger.warning(f"[Dashboard] Erro ao notificar alunos: {exc}")

        _notify_dashboard_section("flashcards", "updated", {"id": str(m.id)})
        return {
            "success": True,
            "id": str(m.id),
            "title": m.title,
            "card_count": len(m.flashcards or []),
            "target_students": resolved_targets,
        }

    @staticmethod
    def delete_flashcard_deck(deck_id: str) -> dict:
        import re

        if deck_id.startswith("cefr_fc_"):
            clean_deck_id = re.sub(r"(__draft|_draft|_pub)$", "", deck_id)
            parts = clean_deck_id.split("_")
            if len(parts) >= 4:
                level = parts[2].upper()
                topic_slug = normalize_slug("_".join(parts[3:]))
                cf_cards = list(Flashcard.objects.filter(level__iexact=level))
                matched_cards = [
                    c
                    for c in cf_cards
                    if normalize_slug(c.topic or "General Vocabulary") == topic_slug
                ]
                if matched_cards:
                    matched_ids = [c.id for c in matched_cards]
                    Flashcard.objects.filter(id__in=matched_ids).delete()
                    _notify_dashboard_section("flashcards", "deleted", {"id": deck_id})
                    return {"success": True, "deleted": deck_id}
            raise HttpError(404, "Baralho CEFR não encontrado.")

        m = Module.objects.filter(id=deck_id).first()
        if m:
            m.delete()
            _notify_dashboard_section("flashcards", "deleted", {"id": deck_id})
            return {"success": True, "deleted": deck_id}
        raise HttpError(404, "Baralho não encontrado.")

    @staticmethod
    def bulk_flashcard_decks(
        deck_ids: list[str],
        is_published: Optional[bool] = None,
        delete: bool = False,
    ) -> dict:
        processed = 0
        errors = []
        for did in deck_ids or []:
            if not did:
                continue
            try:
                if delete:
                    ContentAdminDashboardMixin.delete_flashcard_deck(str(did))
                elif is_published is not None:
                    ContentAdminDashboardMixin.update_flashcard_deck(
                        str(did), {"is_published": bool(is_published)}
                    )
                processed += 1
            except Exception as exc:
                errors.append({"id": did, "error": str(exc)})
        return {
            "success": True,
            "processed": processed,
            "errors": errors,
        }

    @staticmethod
    def get_all_simulations(limit: int = 200, offset: int = 0) -> list[dict]:
        ver = get_cache_version("dashboard_simulations_admin_ver")
        cache_key = f"dashboard_simulations_admin_v{ver}_{limit}_{offset}"
        cached = sync_cache_get(cache_key)
        if cached is not None:
            return cached

        from shared.activity_targeting import get_targets_map

        sim_targets = get_targets_map("simulation")
        cefr_sim_targets = get_targets_map("cefr_simulation")

        sims = []
        for s in SimulationScenario.objects.all():
            sims.append(
                {
                    "id": str(s.id),
                    "name": s.name,
                    "name_en": s.name_en or s.name,
                    "description": s.description,
                    "difficulty": s.difficulty or "all",
                    "levels": s.levels
                    or (
                        [s.difficulty]
                        if s.difficulty and s.difficulty != "all"
                        else ["all"]
                    ),
                    "target_students": sim_targets.get(str(s.id), []),
                    "system_prompt": s.system_prompt,
                    "emoji": s.emoji or "🎭",
                    "is_active": s.is_active,
                    "is_published": s.is_active,
                    "initial_message": s.initial_message
                    or s.greeting
                    or "Hello! Let's start our scenario.",
                    "created_at": s.created_at.isoformat() if s.created_at else "",
                }
            )

        for cs in CEFRSimulation.objects.all():
            roles = cs.roles if isinstance(cs.roles, dict) else {}
            student_role = roles.get("student", "Student")
            ai_role = roles.get("ai", "Assistant")
            sys_prompt = f"You are {ai_role}. The user is {student_role}. Goal: {cs.goal}. Scenario: {cs.scenario}"

            sims.append(
                {
                    "id": f"cefr_sim_{cs.id}",
                    "name": cs.topic,
                    "description": cs.scenario,
                    "difficulty": cs.level,
                    "levels": [cs.level],
                    "target_students": cefr_sim_targets.get(f"cefr_sim_{cs.id}", []),
                    "system_prompt": sys_prompt,
                    "emoji": "🎭",
                    "is_active": cs.is_published,
                    "is_published": cs.is_published,
                    "is_cefr": True,
                    "initial_message": f"Hello! We are starting the scenario: '{cs.topic}'.",
                    "created_at": cs.created_at.isoformat() if cs.created_at else "",
                }
            )

        sims.sort(key=lambda x: x.get("created_at") or "", reverse=True)
        sliced = sims[offset : offset + limit]
        sync_cache_set(cache_key, sliced, ttl=300)
        return sliced

    @staticmethod
    def get_simulation_detail(sim_id: str) -> dict:
        if sim_id.startswith("cefr_sim_"):
            clean_id = sim_id.replace("cefr_sim_", "")
            cs = CEFRSimulation.objects.filter(id=clean_id).first()
            if not cs:
                raise HttpError(404, "Simulação não encontrada.")
            return {
                "id": sim_id,
                "name": cs.topic,
                "description": cs.scenario,
                "difficulty": cs.level,
                "levels": [cs.level],
                "system_prompt": f"Goal: {cs.goal}",
                "is_published": cs.is_published,
                "emoji": "🎭",
            }
        s = SimulationScenario.objects.filter(id=sim_id).first()
        if not s:
            raise HttpError(404, "Simulação não encontrada.")
        from shared.activity_targeting import get_targets

        return {
            "id": str(s.id),
            "name": s.name,
            "name_en": s.name_en or s.name,
            "description": s.description,
            "difficulty": s.difficulty,
            "levels": s.levels or [],
            "target_students": get_targets("simulation", str(s.id)),
            "system_prompt": s.system_prompt,
            "emoji": s.emoji or "🎭",
            "is_active": s.is_active,
            "is_published": s.is_active,
            "initial_message": s.initial_message or "",
        }

    @staticmethod
    def create_simulation(data: dict) -> dict:
        name = data.get("name") or "Nova Simulação"
        desc = data.get("description", "")
        diff = data.get("difficulty") or "all"
        levels = data.get("levels") or [diff]
        sys_prompt = data.get("system_prompt", "")
        emoji = data.get("emoji", "🎭")
        is_published = data.get("is_published", True)
        initial_msg = data.get("initial_message") or ""

        s = SimulationScenario.objects.create(
            name=name,
            description=desc,
            difficulty=diff,
            levels=levels,
            system_prompt=sys_prompt,
            emoji=emoji,
            is_active=is_published,
            initial_message=initial_msg,
        )

        from shared.activity_targeting import set_targets

        resolved_targets = set_targets(
            "simulation", str(s.id), data.get("target_students")
        )

        if is_published:
            try:
                from apps.notifications.services import NotificationDispatcher

                if resolved_targets:
                    for uname in resolved_targets:
                        NotificationDispatcher.dispatch_to_user(
                            username=uname,
                            title=f"Nova simulação para você: {s.name}",
                            body="A Professora Tatiana preparou uma simulação personalizada para você praticar!",
                            category="new_activities",
                            url="/voice",
                            send_push=True,
                            send_whatsapp=False,
                        )
                else:
                    NotificationDispatcher.notify_students_for_activity(
                        activity_type="Simulação",
                        title=s.name,
                        levels=s.levels or [s.difficulty],
                        is_published=True,
                        url="/voice",
                    )
            except Exception as exc:
                logger.warning(
                    f"[Dashboard] Erro ao notificar alunos de simulação: {exc}"
                )

        _notify_dashboard_section("simulations", "created", {"id": str(s.id)})
        return {
            "success": True,
            "id": str(s.id),
            "name": s.name,
            "target_students": resolved_targets,
        }

    @staticmethod
    def update_simulation(sim_id: str, data: dict) -> dict:
        if sim_id.startswith("cefr_sim_"):
            clean_id = sim_id.replace("cefr_sim_", "")
            cs = CEFRSimulation.objects.filter(id=clean_id).first()
            if not cs:
                raise HttpError(404, "Simulação não encontrada.")
            was_published = cs.is_published
            if "name" in data:
                cs.topic = data["name"]
            if "description" in data:
                cs.scenario = data["description"]
            if "is_published" in data:
                cs.is_published = data["is_published"]
            cs.save()

            if cs.is_published and not was_published:
                try:
                    from apps.notifications.services import NotificationDispatcher

                    NotificationDispatcher.notify_students_for_activity(
                        activity_type="Simulação CEFR",
                        title=cs.topic,
                        levels=cs.level,
                        is_published=True,
                        url="/voice",
                    )
                except Exception as exc:
                    logger.warning(f"[Dashboard] Erro ao notificar alunos: {exc}")

            _notify_dashboard_section("simulations", "updated", {"id": sim_id})
            return {"success": True, "id": sim_id}

        s = SimulationScenario.objects.filter(id=sim_id).first()
        if not s:
            raise HttpError(404, "Simulação não encontrada.")
        was_published = s.is_active
        if "name" in data:
            s.name = data["name"]
        if "description" in data:
            s.description = data["description"]
        if "difficulty" in data:
            s.difficulty = data["difficulty"]
        if "levels" in data:
            s.levels = data["levels"]
        if "system_prompt" in data:
            s.system_prompt = data["system_prompt"]
        if "emoji" in data:
            s.emoji = data["emoji"]
        if "is_published" in data or "is_active" in data:
            s.is_active = data.get("is_published", data.get("is_active", True))
        if "initial_message" in data:
            s.initial_message = data["initial_message"]
        s.save()

        from shared.activity_targeting import get_targets, set_targets

        if "target_students" in data and data["target_students"] is not None:
            resolved_targets = set_targets(
                "simulation", str(s.id), data["target_students"]
            )
        else:
            resolved_targets = get_targets("simulation", str(s.id))

        if s.is_active and not was_published:
            try:
                from apps.notifications.services import NotificationDispatcher

                if resolved_targets:
                    for uname in resolved_targets:
                        NotificationDispatcher.dispatch_to_user(
                            username=uname,
                            title=f"Nova simulação para você: {s.name}",
                            body="A Professora Tatiana liberou uma simulação personalizada para você praticar!",
                            category="new_activities",
                            url="/voice",
                            send_push=True,
                            send_whatsapp=False,
                        )
                else:
                    NotificationDispatcher.notify_students_for_activity(
                        activity_type="Simulação",
                        title=s.name,
                        levels=s.levels or [s.difficulty],
                        is_published=True,
                        url="/voice",
                    )
            except Exception as exc:
                logger.warning(f"[Dashboard] Erro ao notificar alunos: {exc}")

        _notify_dashboard_section("simulations", "created", {"id": str(s.id)})
        return {
            "success": True,
            "id": str(s.id),
            "name": s.name,
            "target_students": resolved_targets,
        }

    @staticmethod
    def delete_simulation(sim_id: str) -> dict:
        if sim_id.startswith("cefr_sim_"):
            clean_id = sim_id.replace("cefr_sim_", "")
            CEFRSimulation.objects.filter(id=clean_id).delete()
            _notify_dashboard_section("simulations", "deleted", {"id": sim_id})
            return {"success": True, "deleted": sim_id}
        SimulationScenario.objects.filter(id=sim_id).delete()
        _notify_dashboard_section("simulations", "deleted", {"id": sim_id})
        return {"success": True, "deleted": sim_id}

    @staticmethod
    def _clean_levels(raw_levels) -> list[str]:
        if not raw_levels:
            return ["all"]
        if isinstance(raw_levels, str):
            raw_levels = [l.strip().upper() for l in raw_levels.split(",") if l.strip()]
        normalized = [
            str(l).strip().upper() for l in raw_levels if l and str(l).strip()
        ]
        if not normalized or any(l in ("ALL", "ANY", "TODOS") for l in normalized):
            return ["all"]
        clean = [l for l in normalized if l != "ALL"]
        return clean if clean else ["all"]

    @staticmethod
    def get_games_admin() -> list[dict]:
        cache_key = "dashboard_games_admin_v1"
        cached = sync_cache_get(cache_key)
        if cached is not None:
            return cached

        games = Game.objects.all().order_by("-created_at")
        res = [
            {
                "id": str(g.id),
                "title": g.title,
                "description": g.description or "",
                "wordwall_url": g.wordwall_url,
                "levels": ContentAdminDashboardMixin._clean_levels(g.levels),
                "is_published": g.is_published,
                "created_at": g.created_at.isoformat() if g.created_at else "",
            }
            for g in games
        ]
        sync_cache_set(cache_key, res, ttl=300)
        return res

    @staticmethod
    def create_game(data: dict) -> dict:
        title = (data.get("title") or "").strip()
        wordwall_url = (data.get("wordwall_url") or "").strip()
        if not title or not wordwall_url:
            raise HttpError(400, "Título e URL do Wordwall são obrigatórios.")

        levels = ContentAdminDashboardMixin._clean_levels(data.get("levels"))
        is_published = data.get("is_published", True)
        g = Game.objects.create(
            title=title,
            description=data.get("description", ""),
            wordwall_url=wordwall_url,
            levels=levels,
            is_published=is_published,
        )

        if is_published:
            try:
                from apps.notifications.services import NotificationDispatcher

                NotificationDispatcher.notify_students_for_activity(
                    activity_type="Game",
                    title=g.title,
                    levels=g.levels,
                    is_published=True,
                    url="/activities",
                )
            except Exception as exc:
                logger.warning(f"[Dashboard] Erro ao notificar alunos de game: {exc}")

        _notify_dashboard_section("games", "created", {"id": str(g.id)})
        return {"success": True, "id": str(g.id), "title": g.title}

    @staticmethod
    def update_game(game_id: str, data: dict) -> dict:
        g = Game.objects.filter(id=game_id).first()
        if not g:
            raise HttpError(404, "Game não encontrado.")
        was_published = g.is_published
        if "title" in data:
            g.title = data["title"]
        if "description" in data:
            g.description = data["description"]
        if "wordwall_url" in data:
            g.wordwall_url = data["wordwall_url"]
        if "levels" in data:
            g.levels = ContentAdminDashboardMixin._clean_levels(data["levels"])
        if "is_published" in data:
            g.is_published = data["is_published"]
        g.save()

        if g.is_published and not was_published:
            try:
                from apps.notifications.services import NotificationDispatcher

                NotificationDispatcher.notify_students_for_activity(
                    activity_type="Game",
                    title=g.title,
                    levels=g.levels,
                    is_published=True,
                    url="/activities",
                )
            except Exception as exc:
                logger.warning(f"[Dashboard] Erro ao notificar alunos de game: {exc}")

        _notify_dashboard_section("games", "created", {"id": str(g.id)})
        return {"success": True, "id": str(g.id), "title": g.title}

    @staticmethod
    def delete_game(game_id: str) -> dict:
        g = Game.objects.filter(id=game_id).first()
        if g:
            g.delete()
            _notify_dashboard_section("games", "deleted", {"id": game_id})
            return {"success": True, "deleted": game_id}
        raise HttpError(404, "Game não encontrado.")

    @staticmethod
    def get_news_admin() -> list[dict]:
        cache_key = "dashboard_news_admin_v1"
        cached = sync_cache_get(cache_key)
        if cached is not None:
            return cached

        news = NewsItem.objects.all().order_by("-created_at")
        res = [
            {
                "id": str(n.id),
                "title": n.title,
                "url": n.url,
                "description": n.description or "",
                "levels": ContentAdminDashboardMixin._clean_levels(n.levels),
                "thumbnail_url": n.thumbnail_url or "",
                "is_published": n.is_published,
                "created_at": n.created_at.isoformat() if n.created_at else "",
            }
            for n in news
        ]
        sync_cache_set(cache_key, res, ttl=300)
        return res

    @staticmethod
    def create_news(data: dict) -> dict:
        title = (data.get("title") or "").strip()
        url = (data.get("url") or "").strip()
        if not title or not url:
            raise HttpError(400, "Título e URL são obrigatórios.")

        levels = ContentAdminDashboardMixin._clean_levels(data.get("levels"))
        is_published = data.get("is_published", True)
        n = NewsItem.objects.create(
            title=title,
            url=url,
            description=data.get("description", ""),
            levels=levels,
            thumbnail_url=data.get("thumbnail_url") or None,
            is_published=is_published,
        )

        if is_published:
            try:
                from apps.notifications.services import NotificationDispatcher

                NotificationDispatcher.notify_students_for_activity(
                    activity_type="Artigo de Notícia",
                    title=n.title,
                    levels=n.levels,
                    is_published=True,
                    url="/activities",
                )
            except Exception as exc:
                logger.warning(
                    f"[Dashboard] Erro ao notificar alunos de notícia: {exc}"
                )

        _notify_dashboard_section("news", "created", {"id": str(n.id)})
        return {"success": True, "id": str(n.id), "title": n.title}

    @staticmethod
    def update_news(news_id: str, data: dict) -> dict:
        n = NewsItem.objects.filter(id=news_id).first()
        if not n:
            raise HttpError(404, "Notícia não encontrada.")
        was_published = n.is_published
        if "title" in data:
            n.title = data["title"]
        if "url" in data:
            n.url = data["url"]
        if "description" in data:
            n.description = data["description"]
        if "thumbnail_url" in data:
            n.thumbnail_url = data["thumbnail_url"]
        if "levels" in data:
            n.levels = ContentAdminDashboardMixin._clean_levels(data["levels"])
        if "is_published" in data:
            n.is_published = data["is_published"]
        n.save()

        if n.is_published and not was_published:
            try:
                from apps.notifications.services import NotificationDispatcher

                NotificationDispatcher.notify_students_for_activity(
                    activity_type="Artigo de Notícia",
                    title=n.title,
                    levels=n.levels,
                    is_published=True,
                    url="/activities",
                )
            except Exception as exc:
                logger.warning(
                    f"[Dashboard] Erro ao notificar alunos de notícia: {exc}"
                )

        _notify_dashboard_section("news", "created", {"id": str(n.id)})
        return {"success": True, "id": str(n.id), "title": n.title}

    @staticmethod
    def delete_news(news_id: str) -> dict:
        n = NewsItem.objects.filter(id=news_id).first()
        if n:
            n.delete()
            _notify_dashboard_section("news", "deleted", {"id": news_id})
            return {"success": True, "deleted": news_id}
        raise HttpError(404, "Notícia não encontrada.")
