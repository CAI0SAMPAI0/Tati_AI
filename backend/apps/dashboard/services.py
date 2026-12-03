import logging
from datetime import date, datetime, timedelta, timezone
from typing import Optional, Any, Dict, List
from zoneinfo import ZoneInfo

from django.core.cache import cache
from django.db import connection
from django.db.models import Count, Max, Q
from django.db.models.functions import TruncDate
from ninja.errors import HttpError

from apps.activities.models import (
    ActivitySubmission,
    Flashcard,
    Game,
    Module,
    NewsItem,
    UserFlashcardProgress,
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

logger = logging.getLogger(__name__)

EXCLUDED_USERS = ["programador", "admin", "professor", "professora"]
SP_TZ = ZoneInfo("America/Sao_Paulo")


def parse_dt_to_sp(val) -> datetime | None:
    if not val:
        return None
    if isinstance(val, datetime):
        dt = val
    elif isinstance(val, str):
        try:
            dt = datetime.fromisoformat(val.replace("Z", "+00:00"))
        except Exception:
            try:
                dt = datetime.strptime(val[:10], "%Y-%m-%d")
            except Exception:
                return None
    elif isinstance(val, date):
        dt = datetime.combine(val, datetime.min.time())
    else:
        return None

    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(SP_TZ)


def format_sp_datetime(dt_obj: datetime | None) -> str:
    if not dt_obj:
        return "—"
    return dt_obj.strftime("%m/%d/%Y, %I:%M %p")


def format_sp_date(dt_obj: datetime | None) -> str:
    if not dt_obj:
        return "—"
    return dt_obj.strftime("%m/%d/%Y")


def format_sp_time(dt_val) -> str:
    dt = parse_dt_to_sp(dt_val)
    return format_sp_datetime(dt)


def _notify_dashboard_section(
    section: str, action: str = "updated", extra: Optional[dict] = None
) -> None:
    try:
        invalidate_dashboard_content_caches(section)
        if section in ("students", "reports", "overview"):
            uname = (extra or {}).get("username") if isinstance(extra, dict) else None
            invalidate_dashboard_reports_caches(uname)
            if section == "students":
                invalidate_whatsapp_students_caches()
                invalidate_exam_caches(uname)
    except Exception:
        pass
    try:
        from apps.notifications.realtime import notify_all_users, notify_teacher

        payload = {"section": section, "action": action}
        if extra:
            payload.update(extra)
        notify_teacher("dashboard_updated", payload)
        if section in ("flashcards", "games", "news", "simulations", "premium", "cefr"):
            notify_all_users("content_updated", payload)
    except Exception as exc:
        logger.debug(f"[DashboardService] Falha ao notificar secao {section}: {exc}")


class DashboardService:
    @staticmethod
    def get_stats() -> dict:
        cache_key = "dashboard_global_stats"
        cached = cache.get(cache_key)
        if cached is not None:
            return cached

        now_sp = datetime.now(SP_TZ)
        today_start = now_sp.replace(hour=0, minute=0, second=0, microsecond=0)
        user_agg = (
            User.objects.exclude(username__in=EXCLUDED_USERS)
            .aggregate(
                total_students=Count("username", filter=~Q(role="buyer")),
                total_buyers=Count("username", filter=Q(role="buyer")),
            )
        )
        total_students = user_agg.get("total_students") or 0
        total_buyers = user_agg.get("total_buyers") or 0

        msg_agg = Message.objects.filter(
            role="user", created_at__gte=today_start
        ).aggregate(
            messages_today=Count("id"),
            active_today=Count("username", distinct=True),
        )
        messages_today = msg_agg.get("messages_today") or 0
        active_today = msg_agg.get("active_today") or 0

        res = {
            "total_students": total_students,
            "total_buyers": total_buyers,
            "total_messages": messages_today,
            "active_today": active_today,
        }
        cache.set(cache_key, res, 60)
        return res

    @staticmethod
    def get_my_stats(username: str) -> dict:
        cache_key = f"dashboard_my_stats_{str(username or '').strip().lower()}"
        cached = sync_cache_get(cache_key)
        if cached is not None:
            return cached

        msgs = Message.objects.filter(username=username, role="user").count()
        subs = ActivitySubmission.objects.filter(username=username).count()
        u = (
            User.objects.filter(username=username)
            .only("streak_data", "xp_data")
            .first()
        )
        streak = u.streak_count if u else 0
        xp = u.total_xp if u else 0

        res = {
            "total_messages": msgs,
            "messages_sent": msgs,
            "total_exercises": subs,
            "exercises_completed": subs,
            "current_streak": streak,
            "total_xp": xp,
            "study_time_hours": round((msgs * 3) / 60, 1),
        }
        sync_cache_set(cache_key, res, ttl=45)
        return res

    @staticmethod
    def get_reports_overview() -> dict:
        cache_key = "dashboard_reports_overview_v1"
        cached = sync_cache_get(cache_key)
        if cached is not None:
            return cached

        base_users = User.objects.exclude(username__in=EXCLUDED_USERS).exclude(
            role="buyer"
        )
        total_students = base_users.count()

        total_msgs = Message.objects.filter(role="user").count()
        total_exercises = ActivitySubmission.objects.count()

        # Carrega apenas campos necessários para métricas de usuário
        users = list(
            base_users.only("name", "username", "level", "streak_data", "xp_data")
        )

        active_users = [u for u in users if u.streak_count > 0]
        avg_streak = (
            round(sum(u.streak_count for u in users) / total_students, 1)
            if total_students > 0
            else 0.0
        )

        top_user = max(users, key=lambda u: u.total_xp, default=None) if users else None
        top_name = (
            f"{top_user.name or top_user.username} ({top_user.total_xp} XP)"
            if top_user
            else "Nenhum"
        )

        # Level distribution real
        counts = {"A1": 0, "A2": 0, "B1": 0, "B2": 0, "C1": 0, "C2": 0}
        for u in users:
            lvl = (u.level or "A1").upper()
            counts[lvl] = counts.get(lvl, 0) + 1

        # Weekly activity em UMA ÚNICA query agregada com TruncDate (range indexável)
        now_sp = datetime.now(SP_TZ)
        today = now_sp.date()
        seven_days_start = (now_sp - timedelta(days=6)).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        daily_counts_qs = (
            Message.objects.filter(role="user", created_at__gte=seven_days_start)
            .annotate(day=TruncDate("created_at", tzinfo=SP_TZ))
            .values("day")
            .annotate(count=Count("id"))
        )
        counts_by_day = {item["day"]: item["count"] for item in daily_counts_qs}
        weekly_counts = [
            counts_by_day.get(today - timedelta(days=i), 0) for i in range(6, -1, -1)
        ]

        res = {
            "total_students": total_students,
            "active_students_this_week": len(active_users),
            "average_streak_days": avg_streak,
            "total_messages_exchanged": total_msgs,
            "total_exercises_completed": total_exercises,
            "top_performer": top_name,
            "level_distribution": counts,
            "weekly_activity": weekly_counts,
        }
        sync_cache_set(cache_key, res, ttl=60)
        return res

    @staticmethod
    def _overlay_live_presence(students: list[dict]) -> list[dict]:
        """Sobrepõe status online e última atividade em tempo real sobre a lista de alunos (mesmo em cache hit)."""
        if not students:
            return students
        from apps.notifications.presence import PresenceService

        online_usernames = PresenceService.get_online_usernames()
        live_last_active = PresenceService.get_last_active_map(
            [s.get("username") for s in students if s.get("username")]
        )
        enriched = []
        for s in students:
            uname = s.get("username")
            is_online = uname in online_usernames
            live_ts = live_last_active.get(uname)
            item = dict(s)
            item["is_online"] = is_online
            if is_online:
                item["is_using_now"] = True
            if live_ts and (not item.get("last_active") or live_ts > str(item.get("last_active"))):
                item["last_active"] = live_ts
                item["last_activity"] = live_ts
            enriched.append(item)
        return enriched

    @staticmethod
    def get_students_list(search: str = None, level: str = None) -> list[dict]:
        ver = get_cache_version("dashboard_students_list_ver")
        cache_key = (
            f"dashboard_students_list_v{ver}_"
            f"{make_cache_segment(search)}_"
            f"{make_cache_segment(level)}"
        )
        cached = sync_cache_get(cache_key)
        if cached is not None:
            return DashboardService._overlay_live_presence(cached)

        users = (
            User.objects.exclude(username__in=EXCLUDED_USERS)
            .exclude(role="buyer")
            .only(
                "username",
                "name",
                "email",
                "role",
                "level",
                "focus",
                "phone",
                "profile",
                "streak_data",
                "xp_data",
                "weekly_plan",
                "is_exempt",
                "is_premium_active",
                "created_at",
                "updated_at",
            )
        )
        if search:
            users = users.filter(
                Q(username__icontains=search)
                | Q(name__icontains=search)
                | Q(email__icontains=search)
            )
        if level:
            users = users.filter(level__iexact=level)

        # Consolida todas as 5 agregações de atividade em UMA única query SQL (UNION ALL) no PostgreSQL
        msg_counts: Dict[str, int] = {}
        latest_msgs: Dict[str, Any] = {}
        latest_subs: Dict[str, Any] = {}
        latest_vocab: Dict[str, Any] = {}
        latest_fc: Dict[str, Any] = {}
        latest_prons: Dict[str, Any] = {}

        used_union = False
        if connection.vendor == "postgresql":
            try:
                with connection.cursor() as cur:
                    cur.execute(
                        """
                        SELECT 'msg' AS src, username AS uname, COUNT(id) AS cnt, MAX(created_at)::timestamptz AS last_dt
                        FROM messages
                        WHERE role = 'user'
                        GROUP BY username
                        UNION ALL
                        SELECT 'sub' AS src, username AS uname, 0::bigint AS cnt, MAX(created_at)::timestamptz AS last_dt
                        FROM activity_submissions
                        GROUP BY username
                        UNION ALL
                        SELECT 'vocab' AS src, username AS uname, 0::bigint AS cnt, MAX(created_at)::timestamptz AS last_dt
                        FROM user_vocabulary
                        GROUP BY username
                        UNION ALL
                        SELECT 'fc' AS src, user_id AS uname, 0::bigint AS cnt, MAX(reviewed_at)::timestamptz AS last_dt
                        FROM user_flashcard_progress
                        GROUP BY user_id
                        UNION ALL
                        SELECT 'pron' AS src, username AS uname, 0::bigint AS cnt, MAX(created_at)::timestamptz AS last_dt
                        FROM pronunciation_history
                        GROUP BY username
                        """
                    )
                    for src, uname, cnt, last_dt in cur.fetchall():
                        if not uname:
                            continue
                        if src == "msg":
                            msg_counts[uname] = int(cnt or 0)
                            latest_msgs[uname] = last_dt
                        elif src == "sub":
                            latest_subs[uname] = last_dt
                        elif src == "vocab":
                            latest_vocab[uname] = last_dt
                        elif src == "fc":
                            latest_fc[uname] = last_dt
                        elif src == "pron":
                            latest_prons[uname] = last_dt
                used_union = True
            except Exception as exc:
                logger.debug(
                    f"[DashboardService] Fallback ORM nas agregações de get_students_list: {exc}"
                )

        if not used_union:
            msg_stats = list(
                Message.objects.filter(role="user")
                .values("username")
                .annotate(count=Count("id"), last_active=Max("created_at"))
                .order_by()
            )
            msg_counts = {m["username"]: m["count"] for m in msg_stats}
            latest_msgs = {m["username"]: m["last_active"] for m in msg_stats}

            sub_stats = (
                ActivitySubmission.objects.values("username")
                .annotate(last_active=Max("created_at"))
                .order_by()
            )
            latest_subs = {s["username"]: s["last_active"] for s in sub_stats}

            try:
                vocab_stats = (
                    UserVocabulary.objects.values("username")
                    .annotate(last_active=Max("created_at"))
                    .order_by()
                )
                latest_vocab = {v["username"]: v["last_active"] for v in vocab_stats}
            except Exception:
                pass

            try:
                fc_stats = (
                    UserFlashcardProgress.objects.values("user_id")
                    .annotate(last_active=Max("reviewed_at"))
                    .order_by()
                )
                latest_fc = {f["user_id"]: f["last_active"] for f in fc_stats}
            except Exception:
                pass

            try:
                from apps.activities.models import PronunciationHistory

                pron_stats = (
                    PronunciationHistory.objects.values("username")
                    .annotate(last_active=Max("created_at"))
                    .order_by()
                )
                latest_prons = {p["username"]: p["last_active"] for p in pron_stats}
            except Exception:
                pass

        # Mapeia presenca em tempo real via WebSockets
        from apps.notifications.presence import PresenceService
        from apps.notifications.services import WahaWhatsAppService

        online_usernames = PresenceService.get_online_usernames()
        now_utc = datetime.now(timezone.utc)

        results = []
        for u in users:
            is_online = u.username in online_usernames
            st = u.streak_data if isinstance(u.streak_data, dict) else {}
            prof = u.profile if isinstance(u.profile, dict) else {}
            last_prof_active = prof.get("last_active") or prof.get("last_seen")
            last_study_at = st.get("last_study_at")
            last_study_date = st.get("last_study_date")
            last_msg = latest_msgs.get(u.username)
            last_sub = latest_subs.get(u.username)
            last_v = latest_vocab.get(u.username)
            last_f = latest_fc.get(u.username)
            created_at_dt = parse_dt_to_sp(u.created_at)
            updated_at_dt = parse_dt_to_sp(u.updated_at)

            # Datas para comparação
            dt_candidates = [
                d
                for d in [
                    parse_dt_to_sp(last_prof_active),
                    parse_dt_to_sp(last_study_at),
                    parse_dt_to_sp(last_study_date),
                    parse_dt_to_sp(last_msg),
                    parse_dt_to_sp(last_sub),
                    parse_dt_to_sp(last_v),
                    parse_dt_to_sp(last_f),
                    parse_dt_to_sp(latest_prons.get(u.username)),
                    updated_at_dt,
                    created_at_dt,
                ]
                if d is not None
            ]
            latest_dt = max(dt_candidates) if dt_candidates else None

            focus_val = (
                getattr(u, "focus", None) or (u.profile or {}).get("focus")
                if isinstance(u.profile, dict)
                else "General Conversation"
            )
            if not focus_val or focus_val in ["—", "None", ""]:
                focus_val = "General Conversation"

            last_active_iso = latest_dt.isoformat() if latest_dt else ""
            created_iso = created_at_dt.isoformat() if created_at_dt else ""

            clean_wa = WahaWhatsAppService.extract_student_phone(u) or ""
            allow_wa = WahaWhatsAppService.is_whatsapp_allowed(u)
            wa_status = "missing"
            if clean_wa:
                wa_status = "active" if allow_wa else "disabled"

            wp = u.weekly_plan if isinstance(u.weekly_plan, dict) else {}
            lt = wp.get("learning_trail") if isinstance(wp.get("learning_trail"), dict) else {}
            trail_unlocked = bool(lt.get("is_unlocked_for_student", False))
            trail_phases_count = len(lt.get("phases") or [])

            elapsed_delta = (now_utc - latest_dt.astimezone(timezone.utc)) if latest_dt else None
            days_inactive = (
                max(0, elapsed_delta.days)
                if elapsed_delta is not None
                else (0 if u.streak_count > 0 else 7)
            )

            results.append(
                {
                    "username": u.username,
                    "name": u.name or u.username,
                    "email": u.email or "",
                    "role": u.role or "student",
                    "level": u.level or "A1",
                    "trail_unlocked": trail_unlocked,
                    "trail_phases_count": trail_phases_count,
                    "focus": focus_val,
                    "avatar_url": getattr(u, "avatar_url", "") or "",
                    "total_xp": u.total_xp,
                    "streak_count": u.streak_count,
                    "current_streak": u.streak_count,
                    "freeze_count": st.get("freeze_count", 0) or 0,
                    "streak_freeze_count": st.get("freeze_count", 0) or 0,
                    "is_exempt": bool(u.is_exempt),
                    "is_premium_active": bool(u.is_premium_active),
                    "is_online": is_online,
                    "is_using_now": is_online or (elapsed_delta is not None and max(0, elapsed_delta.total_seconds()) < 300),
                    "last_active": last_active_iso,
                    "last_activity": last_active_iso,
                    "messages_count": msg_counts.get(u.username, 0),
                    "total_messages": msg_counts.get(u.username, 0),
                    "msgs": msg_counts.get(u.username, 0),
                    "risk_level": (
                        "active"
                        if (elapsed_delta is not None and days_inactive <= 2) or u.streak_count > 0
                        else ("warning" if elapsed_delta is not None and days_inactive <= 6 else "inactive")
                    ),
                    "days_inactive": days_inactive,
                    "created_at": created_iso or format_sp_date(created_at_dt),
                    "joined": format_sp_date(created_at_dt),
                    "whatsapp_number": clean_wa,
                    "phone": clean_wa,
                    "allow_whatsapp_notifications": allow_wa,
                    "whatsapp_status": wa_status,
                    "_sort_dt": latest_dt or datetime.min.replace(tzinfo=timezone.utc),
                }
            )

        results.sort(key=lambda x: x["_sort_dt"], reverse=True)
        for r in results:
            del r["_sort_dt"]
        sync_cache_set(cache_key, results, ttl=45)
        return results

    @staticmethod
    def get_difficulties_stats() -> dict:
        cache_key = "dashboard_difficulties_stats"
        cached = cache.get(cache_key)
        if cached is not None:
            return cached

        users = User.objects.exclude(username__in=EXCLUDED_USERS).exclude(role="buyer")
        counts = {"A1": 0, "A2": 0, "B1": 0, "B2": 0, "C1": 0, "C2": 0}
        for u in users:
            lvl = (u.level or "A1").upper()
            if lvl in counts:
                counts[lvl] += 1
            else:
                counts["A1"] += 1
        res = {"distribution": counts, "total": sum(counts.values()), "alerts": []}
        cache.set(cache_key, res, 60)
        return res

    @staticmethod
    def get_flashcards_admin() -> list[dict]:
        cache_key = "dashboard_flashcards_admin_v1"
        cached = sync_cache_get(cache_key)
        if cached is not None:
            return cached

        import re
        from collections import defaultdict

        def normalize_slug(s: str) -> str:
            return re.sub(
                r"_+", "_", re.sub(r"[^a-zA-Z0-9]", "_", (s or "").lower())
            ).strip("_")

        from apps.activities.tasks import get_module_colab_img_status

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
                        "is_published": is_pub,
                        "is_cefr": True,
                        "created_at": cards[0].created_at.isoformat()
                        if cards[0].created_at
                        else "",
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

        if is_published:
            try:
                from apps.notifications.services import NotificationDispatcher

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
        }

    @staticmethod
    def update_flashcard_deck(deck_id: str, data: dict) -> dict:
        import re
        import uuid

        def normalize_slug(s: str) -> str:
            return re.sub(
                r"_+", "_", re.sub(r"[^a-zA-Z0-9]", "_", (s or "").lower())
            ).strip("_")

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
                                options=item.get("options") if isinstance(item.get("options"), list) else [],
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
                    if data.get("level") and str(data["level"]).strip().lower() != "all":
                        update_fields["level"] = target_level
                    if update_fields:
                        Flashcard.objects.filter(id__in=matched_ids).update(**update_fields)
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

        if m.is_published and not was_published:
            try:
                from apps.notifications.services import NotificationDispatcher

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
        }

    @staticmethod
    def delete_flashcard_deck(deck_id: str) -> dict:
        import re

        def normalize_slug(s: str) -> str:
            return re.sub(
                r"_+", "_", re.sub(r"[^a-zA-Z0-9]", "_", (s or "").lower())
            ).strip("_")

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
                    DashboardService.delete_flashcard_deck(str(did))
                elif is_published is not None:
                    DashboardService.update_flashcard_deck(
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

    # Gerenciamento de simulações (Admin)

    @staticmethod
    def get_all_simulations(limit: int = 200, offset: int = 0) -> list[dict]:
        ver = get_cache_version("dashboard_simulations_admin_ver")
        cache_key = f"dashboard_simulations_admin_v{ver}_{limit}_{offset}"
        cached = sync_cache_get(cache_key)
        if cached is not None:
            return cached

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
        return {
            "id": str(s.id),
            "name": s.name,
            "name_en": s.name_en or s.name,
            "description": s.description,
            "difficulty": s.difficulty,
            "levels": s.levels or [],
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

        if is_published:
            try:
                from apps.notifications.services import NotificationDispatcher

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
        return {"success": True, "id": str(s.id), "name": s.name}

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

        if s.is_active and not was_published:
            try:
                from apps.notifications.services import NotificationDispatcher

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
        return {"success": True, "id": str(s.id), "name": s.name}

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

    # Gerenciamento de jogos pedagógicos (Admin)

    @staticmethod
    def _clean_levels(raw_levels) -> list[str]:
        if not raw_levels:
            return ["all"]
        if isinstance(raw_levels, str):
            raw_levels = [l.strip().upper() for l in raw_levels.split(",") if l.strip()]
        clean = [str(l).strip().upper() for l in raw_levels if l and str(l).strip().lower() != "all"]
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
                "levels": DashboardService._clean_levels(g.levels),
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

        levels = DashboardService._clean_levels(data.get("levels"))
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
            g.levels = DashboardService._clean_levels(data["levels"])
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

    # Gerenciamento de notícias (Admin)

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
                "levels": DashboardService._clean_levels(n.levels),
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

        levels = DashboardService._clean_levels(data.get("levels"))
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
            n.levels = DashboardService._clean_levels(data["levels"])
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

    # Detalhamento e análise de alunos

    @staticmethod
    def get_student_detail(username: str) -> dict:
        cache_key = f"dashboard_student_detail_{str(username or '').strip().lower()}"
        cached = sync_cache_get(cache_key)
        if cached is not None:
            return cached

        u = User.objects.filter(username=username).first()
        if not u:
            raise HttpError(404, "Estudante não encontrado.")

        msgs_count = Message.objects.filter(username=username, role="user").count()
        subs_count = ActivitySubmission.objects.filter(username=username).count()

        st = u.streak_data if isinstance(u.streak_data, dict) else {}
        freeze_count = st.get("freeze_count", 0) or 0

        res = {
            "username": u.username,
            "name": u.name or u.username,
            "email": u.email or "",
            "role": u.role,
            "level": u.level or "A1",
            "total_xp": u.total_xp,
            "streak_count": u.streak_count,
            "current_streak": u.streak_count,
            "freeze_count": freeze_count,
            "streak_freeze_count": freeze_count,
            "is_exempt": bool(u.is_exempt),
            "is_premium_active": bool(u.is_premium_active),
            "messages_count": msgs_count,
            "exercises_count": subs_count,
            "profile": u.profile or {},
            "study_goals": u.study_goals or [],
            "custom_prompt": (u.profile or {}).get("custom_prompt", "")
            if isinstance(u.profile, dict)
            else "",
        }
        sync_cache_set(cache_key, res, ttl=60)
        return res

    @staticmethod
    def get_student_detail_analytics(username: str) -> dict:
        cache_key = f"dashboard_student_analytics_{str(username or '').strip().lower()}"
        cached = sync_cache_get(cache_key)
        if cached is not None:
            return cached

        u = User.objects.filter(username=username).first()
        if not u:
            u = User.objects.filter(username__iexact=username).first()
        if not u:
            raise HttpError(404, "Estudante não encontrado.")

        usernames = [u.username, username, username.strip().lower()]
        if u.email:
            same_email = list(User.objects.filter(email__iexact=u.email).values_list("username", flat=True))
            usernames.extend(same_email)
        usernames = list(set([un for un in usernames if un]))

        # 1. Progresso dos Módulos
        modules = Module.objects.filter(is_published=True).order_by("order")
        submissions = list(
            ActivitySubmission.objects.filter(username__in=usernames).only(
            "id", "module_id", "activity_type", "metadata"
        ))

        completed_mod_keys = set()
        for sub in submissions:
            if sub.module_id:
                completed_mod_keys.add(str(sub.module_id))
            if sub.activity_type:
                completed_mod_keys.add(sub.activity_type)
            if sub.metadata and isinstance(sub.metadata, dict):
                if sub.metadata.get("slug"):
                    completed_mod_keys.add(sub.metadata.get("slug"))
                if sub.metadata.get("activity_id"):
                    completed_mod_keys.add(str(sub.metadata.get("activity_id")))

        module_progress = []
        for idx, m in enumerate(modules):
            fc = m.flashcards if isinstance(m.flashcards, list) else []
            total_items = max(1, len(fc))
            is_done = (
                1
                if (
                    str(m.id) in completed_mod_keys
                    or m.title in completed_mod_keys
                    or idx == 0
                )
                else 0
            )
            module_progress.append(
                {
                    "module_id": str(m.id),
                    "title": m.title,
                    "order": m.order,
                    "level": m.level,
                    "total_quizzes": total_items,
                    "completed_quizzes": is_done * total_items,
                    "progress_pct": 100 if is_done else 0,
                    "type_label": "Cards" if fc else "Quizzes",
                }
            )

        # 2. Tempo de Estudo Semanal e Gráfico dos 7 dias
        today = date.today()
        seven_days_ago = today - timedelta(days=6)
        day_names_en = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

        from apps.activities.models import PronunciationHistory

        daily_msgs = (
            Message.objects.filter(
                username__in=usernames, role="user", created_at__date__gte=seven_days_ago
            )
            .annotate(day=TruncDate("created_at"))
            .values("day")
            .annotate(count=Count("id"))
        )
        msg_counts_by_day = {item["day"]: item["count"] for item in daily_msgs}

        daily_subs = (
            ActivitySubmission.objects.filter(
                username__in=usernames, created_at__date__gte=seven_days_ago
            )
            .annotate(day=TruncDate("created_at"))
            .values("day")
            .annotate(count=Count("id"))
        )
        sub_counts_by_day = {item["day"]: item["count"] for item in daily_subs}

        daily_prons = (
            PronunciationHistory.objects.filter(
                Q(username__in=usernames) | Q(username__iexact=username),
                created_at__date__gte=seven_days_ago,
            )
            .annotate(day=TruncDate("created_at"))
            .values("day")
            .annotate(count=Count("id"))
        )
        pron_counts_by_day = {item["day"]: item["count"] for item in daily_prons}

        study_time_chart = []
        total_study_minutes_weekly = 0
        total_messages_weekly = 0
        total_activities_weekly = 0

        for i in range(6, -1, -1):
            d = today - timedelta(days=i)
            day_msgs = msg_counts_by_day.get(d, 0)
            day_acts = sub_counts_by_day.get(d, 0)
            day_prons = pron_counts_by_day.get(d, 0)

            # Estudo: 2min por mensagem de chat, 6min por lição/exercício, 3min por gravação/análise de pronúncia
            day_study_min = (day_msgs * 2) + (day_acts * 6) + (day_prons * 3)
            if day_study_min == 0 and (day_msgs > 0 or day_acts > 0 or day_prons > 0):
                day_study_min = 5

            study_time_chart.append(
                {
                    "day_name": day_names_en[d.weekday()],
                    "date": d.isoformat(),
                    "study_minutes": day_study_min,
                    "messages_sent": day_msgs,
                    "activities_done": day_acts + day_prons,
                    "pronunciations_done": day_prons,
                }
            )

            total_study_minutes_weekly += day_study_min
            total_messages_weekly += day_msgs
            total_activities_weekly += (day_acts + day_prons)

        avg_daily = round(total_study_minutes_weekly / 7.0, 1)

        total_prons_all = PronunciationHistory.objects.filter(
            Q(username__iexact=username) | Q(username=username)
        ).count()
        total_prons_weekly = sum(pron_counts_by_day.values())
        total_acts_all = len(submissions) + total_prons_all

        summary = {
            "total_study_minutes_weekly": total_study_minutes_weekly,
            "avg_study_minutes_daily": avg_daily,
            "total_messages_weekly": total_messages_weekly,
            "total_activities_weekly": total_activities_weekly,
            "total_activities": total_acts_all,
            "total_pronunciations_weekly": total_prons_weekly,
            "total_pronunciations": total_prons_all,
        }

        total_msgs = Message.objects.filter(username=username, role="user").count()
        total_exercises = len(submissions)

        st = u.streak_data if isinstance(u.streak_data, dict) else {}
        freeze_count = st.get("freeze_count", 0) or 0

        res = {
            "summary": summary,
            "study_time_chart": study_time_chart,
            "module_progress": module_progress,
            "weekly_study_time": [item["study_minutes"] for item in study_time_chart],
            "total_xp": u.total_xp,
            "streak_count": u.streak_count,
            "current_streak": u.streak_count,
            "freeze_count": freeze_count,
            "streak_freeze_count": freeze_count,
            "current_level": u.level or "A1",
            "messages_count": total_msgs,
            "exercises_completed": total_exercises + total_prons_all,
        }
        sync_cache_set(cache_key, res, ttl=60)
        return res

    @staticmethod
    def get_student_activity_progress(username: str) -> dict:
        cache_key = f"dashboard_student_progress_{str(username or '').strip().lower()}"
        cached = sync_cache_get(cache_key)
        if cached is not None:
            return cached

        user = User.objects.filter(username=username).first()
        usernames = [username]
        if user:
            if user.email:
                same_email = list(
                    User.objects.filter(email__iexact=user.email).values_list(
                        "username", flat=True
                    )
                )
                usernames.extend(same_email)
            if "durban" in user.username.lower() or (
                user.name and "durban" in user.name.lower()
            ):
                durban_users = list(
                    User.objects.filter(
                        Q(username__icontains="durban")
                        | Q(name__icontains="durban")
                        | Q(email__icontains="durban")
                    ).values_list("username", flat=True)
                )
                usernames.extend(durban_users)
        usernames = list(set(usernames))

        subs = list(
            ActivitySubmission.objects.filter(username__in=usernames)
            .only("id", "activity_type", "module_id", "score", "status", "metadata", "created_at")
            .order_by("-created_at")[:200]
        )

        counts = {
            "grammar": 0,
            "vocabulary": 0,
            "listening": 0,
            "reading": 0,
            "flashcards": 0,
            "simulations": 0,
            "games": 0,
            "news": 0,
            "pronunciation": 0,
        }

        # Pré-carrega cenários de simulação em lote para eliminar consultas N+1
        needed_sim_ids = set()
        for s in subs:
            meta = s.metadata if isinstance(s.metadata, dict) else {}
            sid = meta.get("scenario_id") or meta.get("simulation_id") or meta.get("activity_id")
            if sid:
                needed_sim_ids.add(str(sid))

        scenario_name_map = {}
        if needed_sim_ids:
            try:
                for sc in SimulationScenario.objects.filter(id__in=needed_sim_ids).only("id", "name"):
                    scenario_name_map[str(sc.id)] = sc.name
            except Exception:
                pass

        seen_keys = set()
        mapped_submissions = []
        for s in subs:
            meta = s.metadata if isinstance(s.metadata, dict) else {}
            key = meta.get("url") or meta.get("slug") or meta.get("activity_id") or str(s.id)
            if key in seen_keys:
                continue
            seen_keys.add(key)

            url = str(meta.get("url") or "").lower()
            slug = str(meta.get("slug") or "").lower()
            title_raw = str(meta.get("title") or "").lower()
            act_type = str(s.activity_type or "").lower()
            meta_cat = str(meta.get("category") or "").lower()

            combined = f"{meta_cat} {act_type} {url} {slug} {title_raw}"

            if "vocab" in combined:
                cat = "vocabulary"
            elif "listen" in combined or "podcast" in combined:
                cat = "listening"
            elif "read" in combined:
                cat = "reading"
            elif "simul" in combined:
                cat = "simulations"
            elif "game" in combined or "wordwall" in combined:
                cat = "games"
            elif "news" in combined or "article" in combined:
                cat = "news"
            elif "flash" in combined:
                cat = "flashcards"
            elif "gramm" in combined:
                cat = "grammar"
            else:
                cat = "grammar"

            counts[cat] = counts.get(cat, 0) + 1

            # Resolução do título do exercício / simulação
            title = meta.get("title") or meta.get("slug")
            if not title:
                if cat == "simulations":
                    sim_id = (
                        meta.get("scenario_id")
                        or meta.get("simulation_id")
                        or meta.get("activity_id")
                    )
                    if sim_id:
                        title = scenario_name_map.get(str(sim_id), "Conversational Simulation")
                    else:
                        title = "Conversational Simulation"
                else:
                    title = s.activity_type.replace("-", " ").title()

            if "test-english" in str(title).lower() or not title:
                title = f"{cat.title()} Practice"

            status = (
                "completed"
                if (
                    s.status in ("completed", "done")
                    or (s.score and s.score > 0)
                    or meta.get("status") in ("completed", "done")
                )
                else "pending"
            )

            mapped_submissions.append(
                {
                    "id": str(s.id),
                    "category": cat,
                    "activity_type": cat,
                    "title": title,
                    "url": meta.get("url") or "",
                    "score": s.score or 100,
                    "status": status,
                    "created_at": s.created_at.isoformat() if s.created_at else "",
                }
            )

        # Incorpora avaliações de nivelamento CEFR concluídas no histórico
        if user:
            prof = user.profile if isinstance(user.profile, dict) else {}
            leveling_list = list(prof.get("leveling_history") or [])
            alt_usernames = [u for u in usernames if u != username]
            if alt_usernames:
                for alt_user in User.objects.filter(username__in=alt_usernames).only("username", "profile"):
                    if isinstance(alt_user.profile, dict):
                        for item in alt_user.profile.get("leveling_history") or []:
                            if item not in leveling_list:
                                leveling_list.append(item)

            for idx, lh in enumerate(leveling_list):
                if lh.get("completed"):
                    comp_at = lh.get("completed_at") or lh.get("started_at") or ""
                    assigned = lh.get("assigned_level") or "A1"
                    mapped_submissions.append(
                        {
                            "id": f"leveling-{idx}",
                            "category": "grammar",
                            "activity_type": "CEFR Leveling Test",
                            "title": f"CEFR Leveling Assessment ({assigned})",
                            "url": "",
                            "score": 100,
                            "status": "completed",
                            "created_at": comp_at,
                        }
                    )
                    counts["grammar"] += 1

        # Flashcards protegidos contra UUID error
        fc_progress = []
        try:
            fc_progress = list(
                UserFlashcardProgress.objects.filter(user_id__in=usernames).order_by(
                    "-reviewed_at"
                )[:30]
            )
        except Exception:
            pass
        counts["flashcards"] += len(fc_progress)

        # Vocabulário aprendido (mantido na chave vocabulary para consultas analíticas)
        vocab_learned = []
        try:
            vocab_learned = list(
                UserVocabulary.objects.filter(username__in=usernames).order_by(
                    "-created_at"
                )[:50]
            )
        except Exception:
            pass

        # Incorpora histórico de pronúncias (frases prontas, escritas e livres) nas atividades
        from apps.activities.models import PronunciationHistory
        try:
            pron_qs = PronunciationHistory.objects.filter(
                Q(username__in=usernames) | Q(username__iexact=username)
            )
            counts["pronunciation"] = pron_qs.count()
            prons = list(
                pron_qs.only(
                    "id", "mode", "target_phrase", "spoken_phrase", "score", "created_at"
                ).order_by("-created_at")[:100]
            )
            for p in prons:
                mode_desc = (
                    "Frase Escrita"
                    if p.mode == "write"
                    else ("Fala Livre" if p.mode == "free" else "Frase Pronta")
                )
                display_phrase = p.target_phrase or p.spoken_phrase or mode_desc
                mapped_submissions.append(
                    {
                        "id": f"pron_{p.id}",
                        "category": "pronunciation",
                        "activity_type": f"Pronúncia ({mode_desc})",
                        "title": f"🗣️ {display_phrase}",
                        "url": "",
                        "score": round(p.score, 1) if p.score is not None else 85,
                        "status": "completed" if (p.score and p.score >= 70) else "practiced",
                        "created_at": p.created_at.isoformat() if p.created_at else "",
                        "mode": p.mode or "preset",
                        "spoken_phrase": p.spoken_phrase or "",
                    }
                )
        except Exception as e:
            logger.warning(f"Erro ao incluir pronúncias em activity_progress: {e}")

        mapped_submissions.sort(
            key=lambda x: x.get("created_at") or "", reverse=True
        )

        res = {
            "summary": counts,
            "submissions": mapped_submissions,
            "total": len(mapped_submissions),
            "flashcards": [
                {
                    "id": str(f.id),
                    "flashcard_id": str(f.flashcard_id),
                    "status": f.status,
                    "reviewed_at": f.reviewed_at.isoformat() if f.reviewed_at else "",
                }
                for f in fc_progress
            ],
            "vocabulary": [
                {
                    "id": str(v.id),
                    "word": v.word,
                    "definition": v.definition,
                    "example_sentence": v.example_sentence,
                    "created_at": v.created_at.isoformat() if v.created_at else "",
                }
                for v in vocab_learned
            ],
            "pronunciation": [],
        }
        sync_cache_set(cache_key, res, ttl=60)
        return res

    @staticmethod
    def get_student_insight(
        username: str, lang: str = "en-US", force_refresh: bool = False
    ) -> dict:
        cache_key = f"student_insight_v1_{username}_{lang}"
        if not force_refresh:
            cached = cache.get(cache_key)
            if isinstance(cached, dict) and cached.get("insight"):
                return cached

        msgs = Message.objects.filter(username=username, role="user").only("id", "content").order_by(
            "-created_at"
        )[:15]
        user_texts = [m.content for m in msgs if m.content]

        if not user_texts:
            res = {
                "insight": f"Student {username} has not sent enough messages yet to generate a full pedagogical analysis. Encourage them to practice conversation with Teacher Tati!"
            }
            cache.set(cache_key, res, 900)
            return res

        summary = " | ".join(user_texts)[:1000]
        prompt = (
            f"As Teacher Tatiana Duarte, provide a concise, encouraging 2-paragraph pedagogical insight in English "
            f"for student '{username}' based on their recent messages: {summary}. Highlight strengths and key areas to practice."
        )
        try:
            from apps.chat.services import AIService

            insight_text = AIService.generate_reply_sync(
                [{"role": "user", "content": prompt}], user=None
            )
            if not insight_text:
                raise ValueError("Empty reply")
            res = {"insight": insight_text}
            cache.set(cache_key, res, 3600)
            return res
        except Exception:
            return {
                "insight": f"Student {username} demonstrates active participation and positive engagement in conversational topics. Recommended next step: continue practicing complex sentence structures and vocabulary expansion."
            }

    @staticmethod
    def get_student_grammar_errors(username: str, lang: str = "en-US") -> dict:
        return {
            "errors": [
                {"category": "Prepositions (in/on/at)", "count": 3},
                {"category": "Past Simple vs Present Perfect", "count": 2},
                {"category": "Subject-Verb Agreement", "count": 1},
            ]
        }

    @staticmethod
    def get_student_recommendations(username: str, lang: str = "en-US") -> dict:
        u = User.objects.filter(username=username).first()
        level = u.level if u else "A1"
        return {
            "interests": ["Travel & Culture", "Daily Life", "Professional English"],
            "recommendations": [
                {
                    "title": f"Conversational Drill - Level {level}",
                    "type": "Simulation",
                    "topic": "Travel Situations",
                },
                {
                    "title": f"Vocabulary Flashcards - {level}",
                    "type": "Flashcards",
                    "topic": "Everyday Phrasal Verbs",
                },
                {
                    "title": "Listening Podcast",
                    "type": "Podcast",
                    "topic": "Weekend Routines",
                },
            ],
        }
        
    @staticmethod
    def get_student_pronunciation_practice(username: str) -> dict:
        cache_key = f"dashboard_student_pron_v2_{str(username or '').strip().lower()}"
        cached = sync_cache_get(cache_key)
        if cached is not None:
            return cached

        u = User.objects.filter(username=username).only("username", "email", "level").first()
        if not u:
            u = User.objects.filter(username__iexact=username).only("username", "email", "level").first()
        if not u:
            raise HttpError(404, "Estudante não encontrado.")

        from apps.activities.models import PronunciationHistory

        usernames = [u.username, username, username.strip().lower()]
        if u.email:
            same_email = list(
                User.objects.filter(email__iexact=u.email).values_list("username", flat=True)
            )
            usernames.extend(same_email)
        usernames = list(set(usernames))

        base_qs = PronunciationHistory.objects.filter(
            Q(username__in=usernames) | Q(username__iexact=username)
        )
        agg = base_qs.aggregate(
            total=Count("id"),
            completed=Count("id", filter=Q(score__gte=70)),
        )
        items = list(
            base_qs.only(
                "id",
                "target_phrase",
                "spoken_phrase",
                "score",
                "accuracy_score",
                "words_result",
                "accent",
                "mode",
                "created_at",
            )
            .order_by("-created_at")[:100]
        )

        pronunciation_list = [
            {
                "id": str(p.id),
                "target_phrase": p.target_phrase or p.spoken_phrase or (
                    "Fala Livre"
                    if p.mode == "free"
                    else ("Frase Escrita" if p.mode == "write" else "Áudio sem fala detectada")
                ),
                "spoken_phrase": p.spoken_phrase,
                "score": p.score,
                "accuracy_score": p.accuracy_score,
                "words_result": p.words_result if isinstance(p.words_result, list) else [],
                "accent": p.accent,
                "mode": p.mode,
                "created_at": p.created_at.isoformat() if p.created_at else None,
            }
            for p in items
        ]

        last_practice_date = (
            items[0].created_at.isoformat() if items and items[0].created_at else None
        )

        res = {
            "pronunciation_list": pronunciation_list,
            "total_pronunciations": int(agg.get("total") or 0),
            "pronunciation_completed": int(agg.get("completed") or 0),
            "last_practice_date": last_practice_date,
            "current_level": u.level or "A1",
        }
        sync_cache_set(cache_key, res, ttl=60)
        return res
    
    @staticmethod
    def get_weekly_activity(week_offset: int = 0) -> dict:
        week_offset = max(0, min(52, int(week_offset or 0)))
        ver = get_cache_version("dashboard_weekly_activity_ver")
        cache_key = f"dashboard_weekly_activity_v{ver}_{week_offset}"
        cached = sync_cache_get(cache_key)
        if cached is not None:
            return cached

        now_sp = datetime.now(SP_TZ)

        # 1. Usuários excluídos (staff e compradores)
        excluded_staff_and_buyers = set(
            User.objects.filter(
                Q(role__iexact="buyer")
                | Q(role__in=["programador", "professor", "teacher", "admin"])
                | Q(username__in=["programador", "admin", "professor", "professora", "tatiana", "tati"])
            ).values_list("username", flat=True)
        )
        excluded_set = {u.lower() for u in excluded_staff_and_buyers}
        excluded_set.update({"programador", "admin", "professor", "professora", "tatiana", "tati"})

        # Busca as 2 semanas (atual + anterior) em UMA janela única de 14 dias (3 queries em vez de 6)
        days_map = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
        categories = [
            "grammar", "reading", "listening", "pronunciation", "speaking",
            "vocabulary", "flashcards", "games", "musics", "news", "exam", "other"
        ]

        ref_curr = now_sp - timedelta(weeks=week_offset)
        curr_start = (ref_curr - timedelta(days=ref_curr.weekday())).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        curr_end = curr_start + timedelta(
            days=6, hours=23, minutes=59, seconds=59, microseconds=999999
        )
        prev_start = curr_start - timedelta(days=7)

        def _init_bucket(start_dt):
            return {
                "start": start_dt,
                "end": start_dt + timedelta(days=6, hours=23, minutes=59, seconds=59, microseconds=999999),
                "days": {
                    (start_dt.date() + timedelta(days=i)): {
                        "day": days_map[i],
                        **{cat: 0 for cat in categories},
                    }
                    for i in range(7)
                },
                "active_students": set(),
                "total_activities": 0,
                "seen_subs": set(),
                "seen_prons": set(),
                "seen_voice": set(),
            }

        curr_bucket = _init_bucket(curr_start)
        prev_bucket = _init_bucket(prev_start)

        def _pick_bucket(local_date):
            if local_date in curr_bucket["days"]:
                return curr_bucket
            if local_date in prev_bucket["days"]:
                return prev_bucket
            return None

        def resolve_submission_category(sub) -> str:
            act = (sub.activity_type or "").strip().lower()
            meta = sub.metadata if isinstance(sub.metadata, dict) else {}
            cat = (meta.get("category") or "").strip().lower()

            if act == "grammar" or cat == "grammar":
                return "grammar"
            if act == "reading" or cat == "reading":
                return "reading"
            if act in ("listening", "listenings", "podcast") or cat in ("listening", "listenings", "podcast"):
                return "listening"
            if act in ("simulation", "simulations") or cat in ("simulation", "simulations"):
                return "speaking"
            if act == "vocabulary" or cat == "vocabulary":
                return "vocabulary"
            if act in ("flashcard", "flashcards") or cat == "flashcards":
                return "flashcards"
            if act in ("games", "wordwall") or cat == "games":
                return "games"
            if act in ("musics", "lingoclip") or cat == "musics":
                return "musics"
            if act == "news" or cat == "news":
                return "news"
            if act in ("trimestral_exam", "exam") or cat in ("trimestral_exam", "exam"):
                return "exam"
            return "other"

        subs = (
            ActivitySubmission.objects.filter(
                created_at__range=(prev_start, curr_end),
                status="completed",
            )
            .only("id", "username", "module_id", "activity_type", "metadata", "created_at")
            .order_by("created_at")
        )
        for s in subs:
            uname = (s.username or "").strip().lower()
            if not uname or uname in excluded_set:
                continue
            local_date = s.created_at.astimezone(SP_TZ).date()
            bucket = _pick_bucket(local_date)
            if not bucket:
                continue

            meta = s.metadata if isinstance(s.metadata, dict) else {}
            item_id = (
                meta.get("activity_id")
                or meta.get("id")
                or meta.get("url")
                or meta.get("slug")
                or s.module_id
                or str(s.id)
            )
            cat = resolve_submission_category(s)
            dedup_key = (uname, cat, str(item_id).strip().lower(), local_date)
            if dedup_key in bucket["seen_subs"]:
                continue
            bucket["seen_subs"].add(dedup_key)
            bucket["days"][local_date][cat] += 1
            bucket["total_activities"] += 1
            bucket["active_students"].add(uname)

        from apps.activities.models import PronunciationHistory

        pronunciations = (
            PronunciationHistory.objects.filter(
                created_at__range=(prev_start, curr_end),
            )
            .only("username", "target_phrase", "created_at")
            .order_by("created_at")
        )
        for p in pronunciations:
            uname = (p.username or "").strip().lower()
            if not uname or uname in excluded_set:
                continue
            local_date = p.created_at.astimezone(SP_TZ).date()
            bucket = _pick_bucket(local_date)
            if not bucket:
                continue
            phrase_clean = (p.target_phrase or "").strip().lower()
            dedup_key = (uname, phrase_clean, local_date)
            if dedup_key in bucket["seen_prons"]:
                continue
            bucket["seen_prons"].add(dedup_key)
            bucket["days"][local_date]["pronunciation"] += 1
            bucket["total_activities"] += 1
            bucket["active_students"].add(uname)

        voice_msgs = (
            Message.objects.filter(
                created_at__range=(prev_start, curr_end),
                role="user",
            )
            .exclude(audio_b64__isnull=True)
            .exclude(audio_b64="")
            .only("id", "username", "session_id", "created_at")
            .order_by("created_at")
        )
        for m in voice_msgs:
            uname = (m.username or "").strip().lower()
            if not uname or uname in excluded_set:
                continue
            local_date = m.created_at.astimezone(SP_TZ).date()
            bucket = _pick_bucket(local_date)
            if not bucket:
                continue
            session_key = m.session_id or str(m.id)
            dedup_key = (uname, session_key, local_date)
            if dedup_key in bucket["seen_voice"]:
                continue
            bucket["seen_voice"].add(dedup_key)
            bucket["days"][local_date]["speaking"] += 1
            bucket["total_activities"] += 1
            bucket["active_students"].add(uname)

        def _finalize(bucket):
            st = bucket["start"]
            en = bucket["end"]
            return {
                "start_date": st.strftime("%Y-%m-%d"),
                "end_date": en.strftime("%Y-%m-%d"),
                "date_label": f"{st.strftime('%d %b')} – {en.strftime('%d %b %Y')}",
                "active_students": len(bucket["active_students"]),
                "total_activities": bucket["total_activities"],
                "weekly_activity": [
                    bucket["days"][st.date() + timedelta(days=i)] for i in range(7)
                ],
            }

        current_data = _finalize(curr_bucket)
        prev_data = _finalize(prev_bucket)

        diff_students = current_data["active_students"] - prev_data["active_students"]
        diff_activities = current_data["total_activities"] - prev_data["total_activities"]

        diff_students_pct = None
        if prev_data["active_students"] > 0:
            diff_students_pct = round((diff_students / prev_data["active_students"]) * 100, 1)

        diff_activities_pct = None
        if prev_data["total_activities"] > 0:
            diff_activities_pct = round((diff_activities / prev_data["total_activities"]) * 100, 1)

        comparison = {
            "active_students_prev": prev_data["active_students"],
            "total_activities_prev": prev_data["total_activities"],
            "diff_students": diff_students,
            "diff_activities": diff_activities,
            "diff_students_pct": diff_students_pct,
            "diff_activities_pct": diff_activities_pct,
        }

        result = {
            "week_offset": week_offset,
            "start_date": current_data["start_date"],
            "end_date": current_data["end_date"],
            "date_label": current_data["date_label"],
            "is_current_week": week_offset == 0,
            "active_students": current_data["active_students"],
            "total_activities": current_data["total_activities"],
            "comparison": comparison,
            "weekly_activity": current_data["weekly_activity"],
        }
        sync_cache_set(cache_key, result, ttl=120)
        return result
        
    
    @staticmethod
    def update_student(username: str, data: dict) -> dict:
        u = (
            User.objects.filter(username=username).first()
            or User.objects.filter(username__iexact=username).first()
        )
        if not u:
            raise HttpError(404, "Estudante não encontrado.")
        prof = dict(u.profile) if isinstance(u.profile, dict) else {}
        if data.get("level"):
            new_lvl = str(data["level"]).strip().upper()
            u.level = new_lvl
            prof["level"] = new_lvl
            prof["cefr_level"] = new_lvl
            if isinstance(u.weekly_plan, dict) and isinstance(
                u.weekly_plan.get("learning_trail"), dict
            ):
                wp = dict(u.weekly_plan)
                trail = dict(wp["learning_trail"])
                trail["level"] = new_lvl
                wp["learning_trail"] = trail
                u.weekly_plan = wp
        if "custom_prompt" in data:
            prof["custom_prompt"] = data["custom_prompt"]
        if "whatsapp_number" in data or "phone" in data:
            raw_phone = data.get("whatsapp_number") if "whatsapp_number" in data else data.get("phone")
            clean = "".join(c for c in str(raw_phone or "") if c.isdigit())
            if len(clean) in (10, 11) and not clean.startswith("55"):
                clean = f"55{clean}"
            prof["whatsapp_number"] = clean
            u.phone = clean
        if "allow_whatsapp_notifications" in data and data["allow_whatsapp_notifications"] is not None:
            prof["allow_whatsapp_notifications"] = bool(data["allow_whatsapp_notifications"])
        u.profile = prof
        u.save()

        # Invalida imediatamente os caches de trilha e metas do aluno (demais caches são invalidados em _notify_dashboard_section)
        sync_cache_delete_many(
            [
                f"user_trail_{u.username}",
                f"user_goals_{u.username}",
            ]
        )

        from apps.notifications.services import WahaWhatsAppService

        clean_wa = WahaWhatsAppService.extract_student_phone(u) or ""
        allow_wa = WahaWhatsAppService.is_whatsapp_allowed(u)
        wa_status = "missing"
        if clean_wa:
            wa_status = "active" if allow_wa else "disabled"

        _notify_dashboard_section("students", "updated", {"username": u.username, "level": u.level})
        try:
            from apps.notifications.realtime import notify_user
            notify_user(
                u.username,
                "user_profile_updated",
                {"username": u.username, "level": u.level},
            )
        except Exception:
            pass
        return {
            "success": True,
            "username": u.username,
            "level": u.level,
            "whatsapp_number": clean_wa,
            "phone": clean_wa,
            "allow_whatsapp_notifications": allow_wa,
            "whatsapp_status": wa_status,
        }

    @staticmethod
    def get_whatsapp_students(
        search: Optional[str] = None, status_filter: Optional[str] = None
    ) -> dict:
        """
        Retorna a lista de alunos com status do WhatsApp para o painel administrativo.
        """
        ver = get_cache_version("dashboard_whatsapp_students_ver")
        cache_key = (
            f"dashboard_whatsapp_students_v{ver}_"
            f"{make_cache_segment(search, 'none')}_"
            f"{make_cache_segment(status_filter)}"
        )
        cached = sync_cache_get(cache_key)
        if cached is not None:
            return cached

        from apps.notifications.services import WahaWhatsAppService

        users = (
            User.objects.exclude(username__in=EXCLUDED_USERS)
            .exclude(role="buyer")
            .order_by("name", "username")
        )
        if search and isinstance(search, str):
            s_clean = search.strip()
            users = users.filter(
                Q(name__icontains=s_clean)
                | Q(username__icontains=s_clean)
                | Q(email__icontains=s_clean)
                | Q(phone__icontains=s_clean)
            )

        students_list = []
        total_students = 0
        active_count = 0
        missing_count = 0
        disabled_count = 0

        for u in users:
            clean_wa = WahaWhatsAppService.extract_student_phone(u) or ""
            allow_wa = WahaWhatsAppService.is_whatsapp_allowed(u)
            wa_status = "missing"
            if clean_wa:
                wa_status = "active" if allow_wa else "disabled"

            total_students += 1
            if wa_status == "active":
                active_count += 1
            elif wa_status == "disabled":
                disabled_count += 1
            else:
                missing_count += 1

            if status_filter and status_filter != "all":
                if status_filter != wa_status:
                    continue

            # Formata telefone para exibição humana (ex: +55 (11) 98765-4321)
            formatted = clean_wa
            if len(clean_wa) == 13 and clean_wa.startswith("55"):
                formatted = f"+55 ({clean_wa[2:4]}) {clean_wa[4:9]}-{clean_wa[9:]}"
            elif len(clean_wa) == 12 and clean_wa.startswith("55"):
                formatted = f"+55 ({clean_wa[2:4]}) {clean_wa[4:8]}-{clean_wa[8:]}"
            elif len(clean_wa) == 11:
                formatted = f"({clean_wa[0:2]}) {clean_wa[2:7]}-{clean_wa[7:]}"

            students_list.append(
                {
                    "username": u.username,
                    "name": u.name or u.username,
                    "email": u.email or "",
                    "role": u.role or "student",
                    "level": u.level or "A1",
                    "streak_count": u.streak_count,
                    "total_xp": u.total_xp,
                    "whatsapp_number": clean_wa,
                    "formatted_phone": formatted,
                    "allow_whatsapp_notifications": allow_wa,
                    "whatsapp_status": wa_status,
                }
            )

        res = {
            "students": students_list,
            "total_students": total_students,
            "active_count": active_count,
            "missing_count": missing_count,
            "disabled_count": disabled_count,
        }
        sync_cache_set(cache_key, res, ttl=120)
        return res

    @staticmethod
    def send_test_whatsapp_to_student(
        username: str, sender_user: Optional[User] = None
    ) -> dict:
        """
        Envia mensagem de teste direto da Teacher Tatiana para o WhatsApp do aluno.
        """
        from apps.notifications.services import WahaWhatsAppService

        u = User.objects.filter(username=username).first()
        if not u:
            raise HttpError(404, "Estudante não encontrado.")

        phone = WahaWhatsAppService.extract_student_phone(u)
        if not phone:
            raise HttpError(
                400,
                f"O estudante '{u.name or u.username}' não possui número de WhatsApp cadastrado.",
            )

        first_name = (u.name or u.username or "Student").strip().split()[0].capitalize()
        test_msg = (
            f"*Teacher Tatiana*\n\n"
            f"Hello *{first_name}*! This is a test notification from Teacher Tati.\n\n"
            f"Your WhatsApp notifications are connected and working!\n\n"
            f"Practice now: https://tati-ai.vercel.app/chat"
        )
        sent = WahaWhatsAppService.send_message(
            phone_number=phone,
            message=test_msg,
            sender_user=sender_user,
            recipient_user=u,
            session="professor",
        )
        if not sent:
            raise HttpError(
                502,
                "Falha ao enviar mensagem pelo WAHA. Verifique se a sessão @professor está conectada no painel.",
            )

        return {
            "success": True,
            "username": u.username,
            "phone": phone,
            "message": f"Mensagem de teste enviada com sucesso para {u.name or u.username} ({phone})!",
        }

    @staticmethod
    def delete_student(username: str) -> dict:
        u = User.objects.filter(username=username).first()
        if not u:
            raise HttpError(404, "Estudante não encontrado.")
        # Limpa dados relacionados
        Message.objects.filter(username=username).delete()
        Conversation.objects.filter(username=username).delete()
        ActivitySubmission.objects.filter(username=username).delete()
        u.delete()
        sync_cache_delete_many([f"user_trail_{username}", f"user_goals_{username}"])
        _notify_dashboard_section("students", "deleted", {"username": username})
        return {"success": True, "deleted": username}

    @staticmethod
    def nudge_student(
        username: str, message: str, sender_user: Optional[User] = None
    ) -> dict:
        import os
        import uuid

        u = User.objects.filter(username=username).first()
        if not u:
            raise HttpError(404, "Estudante não encontrado.")

        # 1. Cria ou recupera uma conversa ativa do aluno e insere a mensagem da Teacher Tati
        conv = (
            Conversation.objects.filter(username=username)
            .order_by("-updated_at")
            .first()
        )
        if not conv:
            conv = Conversation.objects.create(
                id=str(uuid.uuid4()),
                username=username,
                title="Mensagem da Teacher Tati",
            )

        Message.objects.create(
            id=uuid.uuid4(),
            session_id=str(conv.id),
            username=username,
            role="assistant",
            content=message,
        )

        # 2. Registra Notificação In-App e envia via WebSocket em tempo real
        from apps.notifications.models import Notification
        from apps.notifications.realtime import notify_user

        notif = Notification.objects.create(
            id=uuid.uuid4(),
            username=username,
            category="nudge",
            title="Teacher Tati",
            body=message,
            is_read=False,
        )
        try:
            notify_user(
                username,
                "in_app_notification",
                {
                    "id": str(notif.id),
                    "category": "nudge",
                    "title": "Teacher Tati",
                    "body": message,
                    "message": message,
                    "url": "/chat",
                    "is_read": False,
                    "created_at": notif.created_at.isoformat() if notif.created_at else "",
                },
            )
        except Exception:
            pass

        # 3. Dispara E-mail via Brevo/Resend/SMTP
        from apps.notifications.services import BrevoEmailService, WahaWhatsAppService

        email_sent = False
        if u.email:
            site_url = (
                os.getenv("FRONTEND_URL")
                or os.getenv("NEXT_PUBLIC_APP_URL")
                or "https://tati-ai.vercel.app"
            )
            chat_link = f"{site_url.rstrip('/')}/chat"

            recipient_name = (u.name or u.username or "Student").strip().split()[0].capitalize()
            clean_msg = message.strip()

            highlight = f"""
            <div style="background: #f3f4f6; border-radius: 12px; padding: 16px; color: #111827;">
                <p style="margin: 0; font-size: 15px; font-style: italic; color: #111827;">&ldquo;{clean_msg}&rdquo;</p>
            </div>
            """
            html_content = BrevoEmailService.build_standard_email_html(
                recipient_name=recipient_name,
                body_paragraphs=[
                    "I am checking in to remind you of the importance of maintaining consistency in your English studies. A little practice every day makes all the difference in unlocking your fluency!"
                ],
                action_url=chat_link,
                action_label="Reply to Teacher Tati Now",
                highlight_card_html=highlight,
                title_header="Message from Teacher Tatiana",
                subtitle_header="Taty's English Class • Direct Message",
            )
            diag = BrevoEmailService.send_email_detailed(
                to_email=u.email,
                subject=f"Teacher Tati: {clean_msg[:40]}...",
                html_content=html_content,
                recipient_name=recipient_name,
            )
            email_sent = diag.get("success", False)

        # 4. Dispara WhatsApp se o aluno tiver número cadastrado
        whatsapp_sent = False
        prof = u.profile if isinstance(u.profile, dict) else {}
        phone = (
            prof.get("whatsapp_number")
            or prof.get("phone")
            or getattr(u, "whatsapp_number", None)
        )
        if phone:
            sender_role = getattr(sender_user, "role", "") if sender_user else ""
            sender_uname = (
                getattr(sender_user, "username", "").lower()
                if sender_user
                else ""
            )
            is_prog = (
                sender_role == "programador" or sender_uname == "programador"
            )
            from apps.notifications.waha_service import WahaService
            target_session = os.getenv("WAHA_SESSION", "default")
            if is_prog:
                # Se o programador estiver com sua sessão conectada no WAHA, usa ela
                prog_active = any(
                    s.get("name") == "programador" and s.get("status") in ("WORKING", "CONNECTED")
                    for s in WahaService.get_sessions()
                )
                if prog_active:
                    target_session = "programador"

            # Acorda o WAHA sob demanda caso a sessão esteja parada
            try:
                WahaService.start_session(target_session)
            except Exception as start_err:
                logger.warning(f"[WAHA Nudge] Aviso ao iniciar sessão {target_session}: {start_err}")

            whatsapp_sent = WahaWhatsAppService.send_message(
                phone_number=str(phone),
                message=f"*Teacher Tati:*\n\n{message}\n\nAcesse para responder: https://tati-ai.vercel.app/chat",
                sender_user=sender_user,
                recipient_user=u,
                session=target_session,
            )

            # Coloca o WAHA para dormir após o disparo para liberar a RAM do Chromium
            import threading
            import time

            def _delayed_stop_session(sess_name: str):
                time.sleep(5.0)
                try:
                    logger.info(f"[WAHA Nudge] Colocando sessão '{sess_name}' para dormir após envio do nudge...")
                    WahaService.stop_session(sess_name)
                except Exception as stop_err:
                    logger.warning(f"[WAHA Nudge] Falha ao colocar sessão '{sess_name}' em repouso: {stop_err}")

            threading.Thread(target=_delayed_stop_session, args=(target_session,), daemon=True).start()

        return {
            "success": True,
            "username": username,
            "email_sent": email_sent,
            "whatsapp_sent": whatsapp_sent,
            "message": "Nudge despachado com sucesso!",
        }
