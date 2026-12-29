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
    exclude_staff_users,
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


class MetricsDashboardMixin:
    @staticmethod
    def get_stats() -> dict:
        cache_key = "dashboard_global_stats"
        cached = cache.get(cache_key)
        if cached is not None:
            return cached

        now_sp = datetime.now(SP_TZ)
        today_start = now_sp.replace(hour=0, minute=0, second=0, microsecond=0)
        user_agg = exclude_staff_users(User.objects.all()).aggregate(
            total_students=Count("username", filter=~Q(role="buyer")),
            total_buyers=Count("username", filter=Q(role="buyer")),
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

        base_users = exclude_staff_users(User.objects.all()).exclude(role="buyer")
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
    def get_difficulties_stats() -> dict:
        cache_key = "dashboard_difficulties_stats"
        cached = cache.get(cache_key)
        if cached is not None:
            return cached

        users = exclude_staff_users(User.objects.all()).exclude(role="buyer")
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
    def get_weekly_activity(week_offset: int = 0) -> dict:
        week_offset = max(0, min(52, int(week_offset or 0)))
        ver = get_cache_version("dashboard_weekly_activity_ver")
        cache_key = f"dashboard_weekly_activity_v{ver}_{week_offset}"
        cached = sync_cache_get(cache_key)
        if cached is not None:
            return cached

        now_sp = datetime.now(SP_TZ)

        # 1. Usuários excluídos (staff por role, compradores e EXCLUDED_USERNAMES de ambiente)
        from shared.app_config import get_excluded_usernames, get_staff_roles

        staff_roles = list(get_staff_roles())
        env_excluded = get_excluded_usernames()
        excluded_filter = Q(role__iexact="buyer") | Q(role__in=staff_roles)
        if env_excluded:
            excluded_filter |= Q(username__in=list(env_excluded))
        excluded_staff_and_buyers = set(
            User.objects.filter(excluded_filter).values_list("username", flat=True)
        )
        excluded_set = {u.lower() for u in excluded_staff_and_buyers} | env_excluded

        # Busca as 2 semanas (atual + anterior) em UMA janela única de 14 dias (3 queries em vez de 6)
        days_map = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
        categories = [
            "grammar",
            "reading",
            "listening",
            "pronunciation",
            "speaking",
            "vocabulary",
            "flashcards",
            "games",
            "musics",
            "news",
            "exam",
            "other",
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
                "end": start_dt
                + timedelta(
                    days=6, hours=23, minutes=59, seconds=59, microseconds=999999
                ),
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
            if act in ("listening", "listenings", "podcast") or cat in (
                "listening",
                "listenings",
                "podcast",
            ):
                return "listening"
            if act in ("simulation", "simulations") or cat in (
                "simulation",
                "simulations",
            ):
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
            .only(
                "id", "username", "module_id", "activity_type", "metadata", "created_at"
            )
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
        diff_activities = (
            current_data["total_activities"] - prev_data["total_activities"]
        )

        diff_students_pct = None
        if prev_data["active_students"] > 0:
            diff_students_pct = round(
                (diff_students / prev_data["active_students"]) * 100, 1
            )

        diff_activities_pct = None
        if prev_data["total_activities"] > 0:
            diff_activities_pct = round(
                (diff_activities / prev_data["total_activities"]) * 100, 1
            )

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
    def get_buyers_list() -> list[dict]:
        """Lista todos os compradores (`role='buyer'`) de materiais do Hub."""
        from apps.payments.models import PremiumPurchase

        buyers = list(
            User.objects.filter(role="buyer")
            .only("username", "name", "email", "created_at")
            .order_by("-created_at")
        )
        counts: dict[str, int] = {}
        try:
            for row in (
                PremiumPurchase.objects.filter(status="confirmed")
                .values("username")
                .annotate(total=Count("id"))
            ):
                counts[row["username"]] = int(row["total"] or 0)
        except Exception:
            pass

        return [
            {
                "username": b.username,
                "name": b.name or b.username,
                "email": b.email or "",
                "role": "buyer",
                "purchases_count": counts.get(b.username, 0),
                "created_at": b.created_at.isoformat() if b.created_at else None,
            }
            for b in buyers
        ]
