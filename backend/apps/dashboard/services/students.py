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


class StudentsDashboardMixin:
    @staticmethod
    def _overlay_live_presence(students: list[dict]) -> list[dict]:
        """Sobrepõe status online e última atividade em tempo real sobre a lista de alunos (mesmo em cache hit)."""
        if not students:
            return students
        from apps.notifications.realtime.presence import PresenceService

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
            if live_ts and (
                not item.get("last_active") or live_ts > str(item.get("last_active"))
            ):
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
            return StudentsDashboardMixin._overlay_live_presence(cached)

        users = (
            exclude_staff_users(User.objects.all())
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
                    cur.execute("""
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
                        """)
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
        from apps.notifications.realtime.presence import PresenceService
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
            lt = (
                wp.get("learning_trail")
                if isinstance(wp.get("learning_trail"), dict)
                else {}
            )
            trail_unlocked = bool(lt.get("is_unlocked_for_student", False))
            trail_phases_count = len(lt.get("phases") or [])

            elapsed_delta = (
                (now_utc - latest_dt.astimezone(timezone.utc)) if latest_dt else None
            )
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
                    "is_using_now": is_online
                    or (
                        elapsed_delta is not None
                        and max(0, elapsed_delta.total_seconds()) < 300
                    ),
                    "last_active": last_active_iso,
                    "last_activity": last_active_iso,
                    "messages_count": msg_counts.get(u.username, 0),
                    "total_messages": msg_counts.get(u.username, 0),
                    "msgs": msg_counts.get(u.username, 0),
                    "risk_level": (
                        "active"
                        if (elapsed_delta is not None and days_inactive <= 2)
                        or u.streak_count > 0
                        else (
                            "warning"
                            if elapsed_delta is not None and days_inactive <= 6
                            else "inactive"
                        )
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
            "custom_prompt": (
                (u.profile or {}).get("custom_prompt", "")
                if isinstance(u.profile, dict)
                else ""
            ),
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
            same_email = list(
                User.objects.filter(email__iexact=u.email).values_list(
                    "username", flat=True
                )
            )
            usernames.extend(same_email)
        usernames = list(set([un for un in usernames if un]))

        # 1. Progresso dos Módulos
        modules = Module.objects.filter(is_published=True).order_by("order")
        submissions = list(
            ActivitySubmission.objects.filter(username__in=usernames).only(
                "id", "module_id", "activity_type", "metadata"
            )
        )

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
                if (str(m.id) in completed_mod_keys or m.title in completed_mod_keys)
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
                username__in=usernames,
                role="user",
                created_at__date__gte=seven_days_ago,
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
            total_activities_weekly += day_acts + day_prons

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
        if user and user.email:
            same_email = list(
                User.objects.filter(email__iexact=user.email).values_list(
                    "username", flat=True
                )
            )
            usernames.extend(same_email)
        usernames = list(set(usernames))

        subs = list(
            ActivitySubmission.objects.filter(username__in=usernames)
            .only(
                "id",
                "activity_type",
                "module_id",
                "score",
                "status",
                "metadata",
                "created_at",
            )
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
            sid = (
                meta.get("scenario_id")
                or meta.get("simulation_id")
                or meta.get("activity_id")
            )
            if sid:
                needed_sim_ids.add(str(sid))

        scenario_name_map = {}
        if needed_sim_ids:
            try:
                for sc in SimulationScenario.objects.filter(id__in=needed_sim_ids).only(
                    "id", "name"
                ):
                    scenario_name_map[str(sc.id)] = sc.name
            except Exception:
                pass

        seen_keys = set()
        mapped_submissions = []
        for s in subs:
            meta = s.metadata if isinstance(s.metadata, dict) else {}
            key = (
                meta.get("url")
                or meta.get("slug")
                or meta.get("activity_id")
                or str(s.id)
            )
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
                        title = scenario_name_map.get(
                            str(sim_id), "Conversational Simulation"
                        )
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
                for alt_user in User.objects.filter(username__in=alt_usernames).only(
                    "username", "profile"
                ):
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
                    "id",
                    "mode",
                    "target_phrase",
                    "spoken_phrase",
                    "score",
                    "created_at",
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
                        "status": (
                            "completed" if (p.score and p.score >= 70) else "practiced"
                        ),
                        "created_at": p.created_at.isoformat() if p.created_at else "",
                        "mode": p.mode or "preset",
                        "spoken_phrase": p.spoken_phrase or "",
                    }
                )
        except Exception as e:
            logger.warning(f"Erro ao incluir pronúncias em activity_progress: {e}")

        mapped_submissions.sort(key=lambda x: x.get("created_at") or "", reverse=True)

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
            raw_phone = (
                data.get("whatsapp_number")
                if "whatsapp_number" in data
                else data.get("phone")
            )
            clean = "".join(c for c in str(raw_phone or "") if c.isdigit())
            if len(clean) in (10, 11) and not clean.startswith("55"):
                clean = f"55{clean}"
            prof["whatsapp_number"] = clean
            u.phone = clean
        if (
            "allow_whatsapp_notifications" in data
            and data["allow_whatsapp_notifications"] is not None
        ):
            prof["allow_whatsapp_notifications"] = bool(
                data["allow_whatsapp_notifications"]
            )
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

        _notify_dashboard_section(
            "students", "updated", {"username": u.username, "level": u.level}
        )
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
            exclude_staff_users(User.objects.all())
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

        from shared.app_config import get_frontend_url

        first_name = (u.name or u.username or "Student").strip().split()[0].capitalize()
        chat_url = get_frontend_url("/chat")
        practice_line = (
            f"Practice now: {chat_url}" if chat_url else "Practice now on the platform!"
        )
        test_msg = (
            f"*Teacher Tatiana*\n\n"
            f"Hello *{first_name}*! This is a test notification from Teacher Tati.\n\n"
            f"Your WhatsApp notifications are connected and working!\n\n"
            f"{practice_line}"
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
