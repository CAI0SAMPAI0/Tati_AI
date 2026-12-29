import logging
import uuid
from collections import defaultdict
from pathlib import Path
from typing import Optional
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import transaction
from shared.exceptions import DomainHttpError as HttpError

from ..models import UserOnboarding

from shared.streak_utils import compute_effective_streak, get_local_today

User = get_user_model()
logger = logging.getLogger(__name__)


def _get_local_today(tz_name: str = "America/Sao_Paulo") -> date:
    return get_local_today(tz_name)


class StreakService:
    compute_effective_streak = staticmethod(compute_effective_streak)

    @classmethod
    def sync_user_streak_if_expired(
        cls,
        user: User,
        tz_name: str = "America/Sao_Paulo",
        *,
        persist: bool = True,
    ) -> int:
        """
        Verifica se a ofensiva do aluno expirou (passou um dia calendário 00:00..23:59 sem uso)
        e, se `persist=True`, zera `current_streak` no banco atomicamente.
        """
        if not user or not isinstance(getattr(user, "streak_data", None), dict):
            return 0

        eff_tz = tz_name or getattr(user, "timezone", "America/Sao_Paulo")
        effective, is_expired = compute_effective_streak(user.streak_data, eff_tz)
        if is_expired and persist and getattr(user, "pk", None):
            try:
                with transaction.atomic():
                    locked_user = (
                        User.objects.select_for_update().filter(pk=user.pk).first()
                    )
                    target = locked_user or user
                    st = (
                        dict(target.streak_data)
                        if isinstance(target.streak_data, dict)
                        else {}
                    )
                    rechecked_eff, rechecked_expired = compute_effective_streak(
                        st, eff_tz
                    )
                    if rechecked_expired:
                        st["current_streak"] = 0
                        st["last_expired_at"] = datetime.now(timezone.utc).isoformat()
                        target.streak_data = st
                        target.save(update_fields=["streak_data"])
                        user.streak_data = st
                    effective = rechecked_eff
            except Exception as err:
                logger.warning(
                    f"[Streak] Erro ao zerar streak expirado de {getattr(user, 'username', '?')}: {err}"
                )
                st = dict(user.streak_data)
                st["current_streak"] = 0
                user.streak_data = st
                effective = 0
        elif is_expired:
            st = dict(user.streak_data)
            st["current_streak"] = 0
            user.streak_data = st

        return effective

    @classmethod
    def reset_expired_streaks(cls) -> dict:
        """
        Varredura diária (00:05 BRT) que zera no banco todas as ofensivas cujo dia
        anterior (00:00..23:59) passou sem atividade e sem proteção de freeze.
        """
        candidates = list(User.objects.only("username", "streak_data"))
        reset_usernames: list[str] = []

        for u in candidates:
            st = u.streak_data if isinstance(u.streak_data, dict) else {}
            if (st.get("current_streak", 0) or 0) <= 0:
                continue
            _, is_expired = compute_effective_streak(st, u.timezone)
            if is_expired:
                cls.sync_user_streak_if_expired(u, u.timezone, persist=True)
                reset_usernames.append(u.username)

        if reset_usernames:
            try:
                now_local = get_local_today("America/Sao_Paulo")
                cache.delete(f"ranking:students:{now_local.year}-{now_local.month:02d}")
                cache.delete("ranking:students:all")
                cache.delete("dashboard_reports_overview_v1")
                for uname in reset_usernames:
                    slug = str(uname or "").strip().lower()
                    cache.delete(f"dashboard_student_detail_{slug}")
                    cache.delete(f"dashboard_student_metrics_{slug}")
            except Exception:
                pass

        return {
            "success": True,
            "checked": len(candidates),
            "reset_count": len(reset_usernames),
            "reset_usernames": reset_usernames,
        }

    @staticmethod
    def get_streak_data(
        user: User, tz_name: str = "America/Sao_Paulo", *, include_trophies: bool = True
    ) -> dict:
        eff_tz = tz_name or (user.timezone if user else "America/Sao_Paulo")
        current_streak = StreakService.sync_user_streak_if_expired(
            user, eff_tz, persist=True
        )
        streak_data = user.streak_data if isinstance(user.streak_data, dict) else {}
        today = _get_local_today(eff_tz)

        last_date_str = streak_data.get("last_study_date")
        has_studied = last_date_str == today.isoformat()

        study_dates = streak_data.get("study_dates") or []

        f_count = streak_data.get("freeze_count", 0) or 0

        trophies_earned, total_trophies = 0, 50
        if include_trophies and user and isinstance(user, User):
            try:
                from apps.activities.services import TrophyService

                trophies_earned, total_trophies = (
                    TrophyService.get_unlocked_trophies_count(user)
                )
            except Exception as e:
                logger.warning(
                    f"Error computing trophies_earned in get_streak_data: {e}"
                )

        return {
            "current_streak": current_streak,
            "longest_streak": streak_data.get("longest_streak", 0) or 0,
            "freeze_count": f_count,
            "streak_freeze_count": f_count,
            "last_activity_date": last_date_str,
            "study_dates": study_dates[-30:] if isinstance(study_dates, list) else [],
            "has_studied_today": has_studied,
            "trophies_earned": trophies_earned,
            "total_trophies": total_trophies,
        }

    @classmethod
    def record_activity(cls, user: User, tz_name: str = "America/Sao_Paulo") -> dict:
        today = _get_local_today(tz_name or user.timezone)
        today_str = today.isoformat()
        yesterday_str = (today - timedelta(days=1)).isoformat()

        extended = False
        current_streak = 0
        longest_streak = 0
        early_message: Optional[str] = None

        with transaction.atomic():
            locked_user = (
                User.objects.select_for_update().filter(username=user.username).first()
            )
            target_user = locked_user or user
            streak_data = (
                dict(target_user.streak_data)
                if isinstance(target_user.streak_data, dict)
                else {}
            )

            study_dates = list(streak_data.get("study_dates") or [])
            if today_str not in study_dates:
                study_dates.append(today_str)
                streak_data["study_dates"] = study_dates

            last_date_str = streak_data.get("last_study_date")
            current_streak = streak_data.get("current_streak", 0) or 0
            longest_streak = streak_data.get("longest_streak", 0) or 0
            freeze_count = streak_data.get("freeze_count", 0) or 0

            if last_date_str == today_str:
                streak_data["last_study_at"] = datetime.now(timezone.utc).isoformat()
                target_user.streak_data = streak_data
                target_user.save(update_fields=["streak_data"])
                user.streak_data = streak_data
                early_message = (
                    "Atividade registrada! Você já manteve o streak de hoje."
                )
            elif last_date_str == yesterday_str:
                current_streak += 1
                extended = True
            elif not last_date_str:
                current_streak = 1
                extended = True
            else:
                try:
                    last_d = date.fromisoformat(last_date_str[:10])
                    diff = (today - last_d).days
                    if diff <= 0:
                        streak_data["last_study_at"] = datetime.now(
                            timezone.utc
                        ).isoformat()
                        target_user.streak_data = streak_data
                        target_user.save(update_fields=["streak_data"])
                        user.streak_data = streak_data
                        current_streak = max(1, current_streak)
                        early_message = (
                            "Atividade registrada! Seu streak foi preservado."
                        )
                    elif diff == 2 and freeze_count > 0 and current_streak > 0:
                        freeze_count -= 1
                        current_streak += 1
                        streak_data["freeze_count"] = freeze_count
                        logger.info(
                            f"[Streak] Freeze utilizado para {target_user.username}"
                        )
                        extended = True
                    else:
                        current_streak = 1
                        extended = True
                except Exception:
                    current_streak = 1
                    extended = True

            if extended:
                if current_streak > longest_streak:
                    longest_streak = current_streak

                streak_data["current_streak"] = current_streak
                streak_data["longest_streak"] = longest_streak
                streak_data["last_study_date"] = today_str
                streak_data["last_study_at"] = datetime.now(timezone.utc).isoformat()

                target_user.streak_data = streak_data
                target_user.save(update_fields=["streak_data"])
                user.streak_data = streak_data

        if early_message is not None:
            return {
                "success": True,
                "current_streak": current_streak,
                "streak_extended": False,
                "message": early_message,
            }

        try:
            from apps.notifications.realtime.websocket import (
                notify_all_users,
                notify_teacher,
                notify_user,
            )

            notify_user(
                user.username,
                "streak_updated",
                {
                    "username": user.username,
                    "current_streak": current_streak,
                    "longest_streak": longest_streak,
                },
            )
            notify_all_users(
                "competition_updated",
                {"username": user.username, "current_streak": current_streak},
            )
            notify_teacher(
                "dashboard_updated",
                {
                    "section": "overview",
                    "action": "student_activity",
                    "username": user.username,
                },
            )
        except Exception:
            pass

        return {
            "success": True,
            "current_streak": current_streak,
            "streak_extended": True,
            "message": f"🔥 Incrível! Você alcançou {current_streak} dias seguidos de estudo com a Teacher Tati!",
        }

    @classmethod
    def purchase_freeze(cls, user: User) -> dict:
        with transaction.atomic():
            locked_user = (
                User.objects.select_for_update().filter(username=user.username).first()
            )
            target_user = locked_user or user
            streak_data = (
                dict(target_user.streak_data)
                if isinstance(target_user.streak_data, dict)
                else {}
            )
            freeze_count = int(streak_data.get("freeze_count", 0) or 0)

            if freeze_count >= 3:
                raise HttpError(
                    400,
                    "Você já atingiu o limite máximo de 3 proteções de Streak Freeze.",
                )

            xp_data = (
                dict(target_user.xp_data)
                if isinstance(target_user.xp_data, dict)
                else {}
            )
            current_xp = int(xp_data.get("xp", 0) or 0)
            if current_xp < 150:
                raise HttpError(
                    400, "XP insuficiente para comprar Streak Freeze. Custo: 150 XP."
                )

            current_xp -= 150
            xp_data["xp"] = current_xp
            target_user.xp_data = xp_data

            streak_data["freeze_count"] = freeze_count + 1
            target_user.streak_data = streak_data
            target_user.save(update_fields=["xp_data", "streak_data"])

            user.xp_data = xp_data
            user.streak_data = streak_data

        return {
            "success": True,
            "freeze_count": streak_data["freeze_count"],
            "user_xp": current_xp,
        }


class XPService:
    @staticmethod
    def get_xp(user: User) -> dict:
        xp_data = user.xp_data if isinstance(user.xp_data, dict) else {}
        total = xp_data.get("xp", 0) or 0

        levels = ["A1", "A2", "B1", "B2", "C1", "C2"]
        current_idx = levels.index(user.level) if user.level in levels else 0
        next_threshold = (current_idx + 1) * 1000
        current_base = current_idx * 1000

        progress = (
            max(0.0, min(100.0, ((total - current_base) / 1000.0) * 100))
            if total >= current_base
            else 0.0
        )

        return {
            "total_xp": total,
            "level": user.level or "A1",
            "next_level_xp": next_threshold,
            "progress_percentage": round(progress, 1),
        }

    @classmethod
    def award_xp(
        cls, user: User, amount: int, reason: str = "Atividade concluída"
    ) -> dict:
        now_utc = datetime.now(timezone.utc)
        now_brt = now_utc.astimezone(ZoneInfo("America/Sao_Paulo"))
        current_month_key = f"{now_brt.year}-{now_brt.month:02d}"

        with transaction.atomic():
            locked_user = (
                User.objects.select_for_update().filter(username=user.username).first()
            )
            target_user = locked_user or user
            xp_data = (
                dict(target_user.xp_data)
                if isinstance(target_user.xp_data, dict)
                else {}
            )
            current = int(xp_data.get("xp", 0) or 0) + int(amount)
            xp_data["xp"] = current

            monthly_xp = (
                dict(xp_data.get("monthly_xp"))
                if isinstance(xp_data.get("monthly_xp"), dict)
                else {}
            )
            monthly_xp[current_month_key] = int(
                monthly_xp.get(current_month_key, 0) or 0
            ) + int(amount)
            xp_data["monthly_xp"] = monthly_xp
            xp_data["updated_at"] = now_utc.isoformat()

            target_user.xp_data = xp_data
            target_user.save(update_fields=["xp_data"])
            user.xp_data = xp_data

        try:
            cache.delete(f"ranking:students:{current_month_key}")
            cache.delete("ranking:students:all")
        except Exception:
            pass

        try:
            from apps.notifications.realtime.websocket import (
                notify_all_users,
                notify_teacher,
                notify_user,
            )

            notify_user(
                user.username,
                "user_stats_updated",
                {
                    "username": user.username,
                    "total_xp": current,
                    "xp_delta": amount,
                    "reason": reason,
                },
            )
            notify_all_users(
                "competition_updated",
                {"username": user.username, "total_xp": current},
            )
            notify_teacher(
                "dashboard_updated",
                {
                    "section": "reports",
                    "action": "xp_awarded",
                    "username": user.username,
                },
            )
        except Exception:
            pass

        return cls.get_xp(user)

    @classmethod
    def deduct_xp(
        cls, user: User, amount: int, reason: str = "Atividade revertida para pendente"
    ) -> dict:
        now_utc = datetime.now(timezone.utc)
        now_brt = now_utc.astimezone(ZoneInfo("America/Sao_Paulo"))
        current_month_key = f"{now_brt.year}-{now_brt.month:02d}"

        with transaction.atomic():
            locked_user = (
                User.objects.select_for_update().filter(username=user.username).first()
            )
            target_user = locked_user or user
            xp_data = (
                dict(target_user.xp_data)
                if isinstance(target_user.xp_data, dict)
                else {}
            )
            current = max(0, int(xp_data.get("xp", 0) or 0) - int(amount))
            xp_data["xp"] = current

            monthly_xp = (
                dict(xp_data.get("monthly_xp"))
                if isinstance(xp_data.get("monthly_xp"), dict)
                else None
            )
            if monthly_xp is not None:
                monthly_xp[current_month_key] = max(
                    0, int(monthly_xp.get(current_month_key, 0) or 0) - int(amount)
                )
                xp_data["monthly_xp"] = monthly_xp
            xp_data["updated_at"] = now_utc.isoformat()

            target_user.xp_data = xp_data
            target_user.save(update_fields=["xp_data"])
            user.xp_data = xp_data

        try:
            cache.delete(f"ranking:students:{current_month_key}")
            cache.delete("ranking:students:all")
        except Exception:
            pass

        try:
            from apps.notifications.realtime.websocket import (
                notify_all_users,
                notify_teacher,
                notify_user,
            )

            notify_user(
                user.username,
                "user_stats_updated",
                {
                    "username": user.username,
                    "total_xp": current,
                    "xp_delta": amount,
                    "reason": reason,
                },
            )
            notify_all_users(
                "competition_updated",
                {"username": user.username, "total_xp": current},
            )
            notify_teacher(
                "dashboard_updated",
                {
                    "section": "reports",
                    "action": "xp_awarded",
                    "username": user.username,
                },
            )
        except Exception:
            pass

        return cls.get_xp(user)


class GoalService:
    WEEKLY_CATEGORIES = [
        "grammar",
        "vocabulary",
        "listening",
        "reading",
        "music",
        "flashcards",
        "simulations",
        "games",
    ]

    @staticmethod
    def get_week_start(tz_name: str = "America/Sao_Paulo") -> datetime:
        """
        Retorna o início da semana atual (Domingo às 00:00:00).
        Domingo é o dia de reset semanal automático.
        """
        try:
            tz = ZoneInfo(tz_name)
        except Exception:
            tz = timezone.utc
        now = datetime.now(tz)
        today_start = datetime(now.year, now.month, now.day, 0, 0, 0, tzinfo=tz)
        # weekday() do Python: segunda-feira é 0, domingo é 6
        days_since_sunday = (now.weekday() + 1) % 7
        return today_start - timedelta(days=days_since_sunday)

    @classmethod
    def get_current_week_key(cls, tz_name: str = "America/Sao_Paulo") -> str:
        """
        Identificador único para a semana vigente (ex: '2026-W39').
        """
        week_start = cls.get_week_start(tz_name)
        return f"{week_start.year}-W{week_start.strftime('%U')}"

    @classmethod
    def get_weekly_category_counts(cls, user: User) -> dict[str, int]:
        """
        Contabiliza o progresso em cada uma das 8 categorias obrigatórias
        a partir do último domingo (reset semanal automático).
        A categoria News NÃO faz parte do Objetivo da Semana.
        """
        from apps.activities.models import ActivitySubmission

        cat_counts = defaultdict(int)
        week_start = cls.get_week_start(getattr(user, "timezone", "America/Sao_Paulo"))

        user_subs = (
            ActivitySubmission.objects.filter(
                username=user.username,
                created_at__gte=week_start,
            )
            .exclude(status="pending")
            .only("metadata", "activity_type")
        )

        for s in user_subs:
            meta = s.metadata if isinstance(s.metadata, dict) else {}
            cat = (meta.get("category") or "").lower().strip()
            act_type = (s.activity_type or "").lower().strip()

            # Estrita exclusão de 'news' do Objetivo da Semana
            if cat == "news" or "news" in act_type:
                continue

            if (
                cat in ("grammar", "grammars")
                or "grammar" in act_type
                or "grammar" in cat
            ):
                cat_counts["grammar"] += 1
            elif (
                cat in ("vocabulary", "vocab", "vocabularies")
                or "vocab" in act_type
                or "vocab" in cat
            ):
                cat_counts["vocabulary"] += 1
            elif (
                cat in ("listening", "listenings", "podcast", "podcasts")
                or "listen" in act_type
                or "podcast" in act_type
                or "listen" in cat
            ):
                cat_counts["listening"] += 1
            elif (
                cat in ("reading", "readings") or "read" in act_type or "reading" in cat
            ):
                cat_counts["reading"] += 1
            elif (
                cat in ("music", "musics", "lingoclip", "lyrics")
                or "music" in act_type
                or "lingoclip" in act_type
                or "lyrics" in act_type
                or "music" in cat
            ):
                cat_counts["music"] += 1
            elif (
                cat in ("flashcard", "flashcards")
                or "flashcard" in act_type
                or "flashcard" in cat
            ):
                cat_counts["flashcards"] += 1
            elif (
                cat
                in ("simulation", "simulations", "scenario", "roleplay", "interview")
                or "simul" in act_type
                or "scenario" in act_type
                or "roleplay" in act_type
                or "interview" in act_type
                or "simul" in cat
            ):
                cat_counts["simulations"] += 1
            elif (
                cat in ("game", "games", "wordwall")
                or "game" in act_type
                or "wordwall" in act_type
                or "game" in cat
            ):
                cat_counts["games"] += 1

        # Flashcards adicionais revisados na semana
        try:
            from apps.activities.models import UserFlashcardProgress

            fc_prog = UserFlashcardProgress.objects.filter(
                user_id=user.username,
                reviewed_at__gte=week_start,
            ).count()
            cat_counts["flashcards"] = max(cat_counts["flashcards"], fc_prog)
        except Exception:
            pass

        # Simulações praticadas em conversas (Voice Mode / Chat) na semana
        if cat_counts["simulations"] == 0:
            try:
                from apps.chat.models import Conversation, Message

                sim_msgs = Message.objects.filter(
                    username=user.username,
                    role="user",
                    created_at__gte=week_start,
                    session_id__startswith="sim_",
                ).count()
                if sim_msgs > 0:
                    cat_counts["simulations"] = max(cat_counts["simulations"], 1)
                else:
                    sim_conv_ids = list(
                        Conversation.objects.filter(
                            username=user.username,
                            is_simulation=True,
                        ).values_list("id", flat=True)[:20]
                    )
                    if (
                        sim_conv_ids
                        and Message.objects.filter(
                            username=user.username,
                            role="user",
                            created_at__gte=week_start,
                            session_id__in=sim_conv_ids,
                        ).exists()
                    ):
                        cat_counts["simulations"] = max(cat_counts["simulations"], 1)
            except Exception:
                pass

        return {cat: cat_counts.get(cat, 0) for cat in cls.WEEKLY_CATEGORIES}

    @classmethod
    def is_weekly_goal_completed(cls, user: User) -> bool:
        """
        Retorna True se o aluno completou pelo menos 1 atividade em todas as 8 categorias da semana.
        """
        counts = cls.get_weekly_category_counts(user)
        return all(counts.get(cat, 0) >= 1 for cat in cls.WEEKLY_CATEGORIES)

    @classmethod
    def get_weekly_goal_summary(cls, user: User) -> dict:
        """
        Sumário completo do Objetivo da Semana com categorias, progresso e bônus multiplicador.
        """
        week_start = cls.get_week_start(getattr(user, "timezone", "America/Sao_Paulo"))
        counts = cls.get_weekly_category_counts(user)
        completed_cats = [
            cat for cat in cls.WEEKLY_CATEGORIES if counts.get(cat, 0) >= 1
        ]
        is_completed = len(completed_cats) == len(cls.WEEKLY_CATEGORIES)

        categories_dict = {}
        category_labels = {
            "grammar": "Grammar",
            "vocabulary": "Vocabulary",
            "listening": "Listening",
            "reading": "Reading",
            "music": "Music",
            "flashcards": "Flashcards",
            "simulations": "Simulations",
            "games": "Games",
        }

        for cat in cls.WEEKLY_CATEGORIES:
            prog = counts.get(cat, 0)
            categories_dict[cat] = {
                "name": category_labels.get(cat, cat.capitalize()),
                "target": 1,
                "progress": prog,
                "is_completed": prog >= 1,
            }

        return {
            "week_start": week_start.isoformat(),
            "week_key": cls.get_current_week_key(
                getattr(user, "timezone", "America/Sao_Paulo")
            ),
            "total_categories": len(cls.WEEKLY_CATEGORIES),
            "completed_categories": len(completed_cats),
            "is_completed": is_completed,
            "multiplier": 2 if is_completed else 1,
            "bonus_applied": is_completed,
            "categories": categories_dict,
        }

    @classmethod
    def list_goals(cls, user: User) -> list[dict]:
        cache_key = f"user_goals_{user.username}"
        cached = cache.get(cache_key)
        if cached is not None and (not cached or isinstance(cached[0], dict)):
            return cached

        counts = cls.get_weekly_category_counts(user)

        system_goals = [
            {
                "type": "grammar",
                "title": "Grammar Practice",
                "description": "Complete at least 1 grammar activity this week",
                "target": 1,
                "progress": counts.get("grammar", 0),
                "period": "weekly",
            },
            {
                "type": "vocabulary",
                "title": "Vocabulary Expansion",
                "description": "Complete at least 1 vocabulary activity this week",
                "target": 1,
                "progress": counts.get("vocabulary", 0),
                "period": "weekly",
            },
            {
                "type": "listening",
                "title": "Listening & Podcasts",
                "description": "Complete at least 1 listening or podcast activity this week",
                "target": 1,
                "progress": counts.get("listening", 0),
                "period": "weekly",
            },
            {
                "type": "reading",
                "title": "Reading Comprehension",
                "description": "Complete at least 1 reading activity this week",
                "target": 1,
                "progress": counts.get("reading", 0),
                "period": "weekly",
            },
            {
                "type": "music",
                "title": "Music & Lyrics",
                "description": "Complete at least 1 music or lyrics challenge this week",
                "target": 1,
                "progress": counts.get("music", 0),
                "period": "weekly",
            },
            {
                "type": "flashcards",
                "title": "Flashcards Mastery",
                "description": "Review flashcards or complete a flashcard session this week",
                "target": 1,
                "progress": counts.get("flashcards", 0),
                "period": "weekly",
            },
            {
                "type": "simulations",
                "title": "Real-World Simulations",
                "description": "Complete at least 1 conversation simulation or interview this week",
                "target": 1,
                "progress": counts.get("simulations", 0),
                "period": "weekly",
            },
            {
                "type": "games",
                "title": "Learning Games",
                "description": "Play at least 1 interactive English learning game this week",
                "target": 1,
                "progress": counts.get("games", 0),
                "period": "weekly",
            },
        ]

        results = []
        for g in system_goals:
            goal_uuid = uuid.uuid5(uuid.NAMESPACE_DNS, f"weekly-goal-{g['type']}")
            prog = g["progress"]
            tgt = g["target"]
            results.append(
                {
                    "id": str(goal_uuid),
                    "type": g["type"],
                    "title": g["title"],
                    "description": g["description"],
                    "target": tgt,
                    "progress": prog,
                    "period": g["period"],
                    "is_completed": prog >= tgt,
                }
            )

        cache.set(cache_key, results, 3600)
        return results

    @classmethod
    def invalidate_user_goals(cls, username: str):
        cache.delete(f"user_goals_{username}")
        cache.delete(f"user_trail_{username}")

    @staticmethod
    def create_goal(user: User, data: dict) -> dict:
        # Criação de meta personalizada descontinuada; retorna a primeira meta de sistema correspondente
        goal_type = data.get("type", "study_time")
        target = int(data.get("target", 15))
        period = data.get("period", "daily")
        goals = GoalService.list_goals(user)
        for g in goals:
            if g["type"] == goal_type:
                return g
        return (
            goals[0]
            if goals
            else {
                "id": str(uuid.uuid4()),
                "type": goal_type,
                "title": None,
                "description": None,
                "target": target,
                "progress": 0,
                "period": period,
                "is_completed": False,
            }
        )

    @staticmethod
    def update_goal_progress(user: User, goal_id: str) -> dict:
        goals_data = (
            list(user.study_goals or []) if isinstance(user.study_goals, list) else []
        )
        target_item = None
        for g in goals_data:
            if isinstance(g, dict) and g.get("id") == goal_id:
                g["progress"] = (g.get("progress", 0) or 0) + 1
                if g["progress"] >= (g.get("target", 15) or 15):
                    g["is_completed"] = True
                target_item = g
                break

        if not target_item:
            raise HttpError(404, "Meta não encontrada.")

        user.study_goals = goals_data
        user.save(update_fields=["study_goals"])
        GoalService.invalidate_user_goals(user.username)

        return {
            "id": str(uuid.UUID(target_item["id"])),
            "type": target_item.get("type", "study_time"),
            "title": target_item.get("title"),
            "description": target_item.get("description"),
            "target": target_item.get("target", 15),
            "progress": target_item.get("progress", 0),
            "period": target_item.get("period", "daily"),
            "is_completed": target_item.get("is_completed", False),
        }

    @staticmethod
    def delete_goal(user: User, goal_id: str) -> dict:
        goals_data = (
            list(user.study_goals or []) if isinstance(user.study_goals, list) else []
        )
        filtered = [
            g for g in goals_data if isinstance(g, dict) and g.get("id") != goal_id
        ]
        user.study_goals = filtered
        user.save(update_fields=["study_goals"])
        GoalService.invalidate_user_goals(user.username)
        return {"ok": True, "message": "Meta removida com sucesso."}


class OnboardingService:
    @staticmethod
    def get_status(user: User) -> dict:
        onb = UserOnboarding.objects.filter(username=user.username).first()
        has_seen = onb.has_seen_onboarding if onb else False
        return {"has_seen_onboarding": bool(has_seen)}

    @staticmethod
    def mark_done(user: User, has_seen: bool = True, initial_level: str = "A1") -> dict:
        onb, _ = UserOnboarding.objects.get_or_create(username=user.username)
        onb.has_seen_onboarding = has_seen
        onb.save()

        if initial_level and initial_level.upper() in [
            "A1",
            "A2",
            "B1",
            "B2",
            "C1",
            "C2",
        ]:
            user.level = initial_level.upper()
            user.save(update_fields=["level"])
            from shared.cache import (
                invalidate_dashboard_reports_caches,
                invalidate_exam_caches,
                invalidate_whatsapp_students_caches,
            )

            invalidate_dashboard_reports_caches(user.username)
            invalidate_exam_caches(user.username)
            invalidate_whatsapp_students_caches()

        return {"ok": True, "has_seen_onboarding": has_seen}


class AccessControlService:
    @staticmethod
    def get_access(user: User) -> dict:
        can_dash = user.is_teacher or user.is_programmer
        is_special = user.is_special_access or can_dash
        return {
            "full_access": True,
            "full": True,
            "can_access_activities": True,
            "activities": True,
            "free_mode": True,
            "can_access_dashboard": can_dash,
            "is_special_access": is_special,
            "is_exempt": is_special,
            "free_messages_remaining": 999,
            "plan_type": "full",
            "role": user.role or "student",
            "status": "active",
        }


class ProgressReportService:
    @staticmethod
    def get_weekly_report(user: User) -> dict:
        from .progress_report import ProgressReportGenerator, SP_TZ, _to_sp_dt

        report_data = ProgressReportGenerator.collect_student_report_data(user.username)
        now_brt = report_data["now_brt"]
        seven_days_ago = report_data["seven_days_ago"]
        week_ago_date = now_brt.date() - timedelta(days=6)

        unified_7d = report_data["unified_7d"]
        msgs_7d = report_data["msgs_7d"]
        pron_30d = report_data["pron_30d"]
        pron_7d = [
            p
            for p in pron_30d
            if _to_sp_dt(getattr(p, "created_at", None))
            and _to_sp_dt(getattr(p, "created_at", None)) >= seven_days_ago
        ]

        days = [(now_brt - timedelta(days=i)).strftime("%a") for i in range(6, -1, -1)]
        msg_counts = [0] * 7
        session_ids = set()
        study_days = set()
        words_set = set()

        for m in msgs_7d:
            dt = _to_sp_dt(getattr(m, "created_at", None))
            if dt:
                d = dt.date()
                delta = (d - week_ago_date).days
                if 0 <= delta < 7:
                    msg_counts[delta] += 1
                elif delta < 0:
                    msg_counts[0] += 1
                study_days.add(d)
            sid = getattr(m, "session_id", None) or getattr(m, "id", None)
            if sid:
                session_ids.add(str(sid))
            content = getattr(m, "content", "") or ""
            for w in content.split():
                if len(w) > 2:
                    words_set.add(w.lower().strip(".,!?;:\"'()[]"))

        for act in unified_7d:
            dt = act.get("created_at")
            if dt:
                d = dt.date() if hasattr(dt, "date") else dt
                delta = (d - week_ago_date).days
                if 0 <= delta < 7:
                    msg_counts[delta] += 1
                elif delta < 0:
                    msg_counts[0] += 1
                study_days.add(d)
                session_ids.add(f"{act.get('category')}_{d}_{act.get('title')}")

        for p in pron_7d:
            phrase = (
                getattr(p, "spoken_phrase", "") or getattr(p, "target_phrase", "") or ""
            )
            for w in phrase.split():
                if len(w) > 2:
                    words_set.add(w.lower().strip(".,!?;:\"'()[]"))

        exercises_completed = report_data["total_weekly_activities"]
        total_messages = report_data["msgs_count_7d"]
        study_time_minutes = (
            (len(msgs_7d) * 2) + (len(pron_7d) * 3) + (exercises_completed * 5)
        )

        scores = [act["score"] for act in unified_7d if act.get("score") is not None]
        accuracy_rate = round(sum(scores) / len(scores), 1) if scores else 90.0

        streak = user.streak_count or 0

        return {
            "period": "weekly",
            "username": user.username,
            "total_conversations": len(session_ids),
            "total_messages": total_messages,
            "study_days": len(study_days) or (1 if streak > 0 else 0),
            "study_time_minutes": study_time_minutes,
            "exercises_completed": exercises_completed,
            "words_learned": len(words_set),
            "accuracy_rate": accuracy_rate,
            "unique_words_used": len(words_set),
            "current_streak": streak,
            "streak_count": streak,
            "total_xp": user.total_xp,
            "level": user.level or "A1",
            "messages_by_day": msg_counts,
            "days_of_week": days,
            "category_counts": report_data["category_counts_weekly"],
        }

    @staticmethod
    def get_monthly_report(user: Optional[User] = None) -> dict:
        from .progress_report import ProgressReportGenerator, _to_sp_dt

        username = user.username if user and isinstance(user, User) else "aluno"
        total_xp = user.total_xp if user and isinstance(user, User) else 0
        level = (user.level if user and isinstance(user, User) else "A1") or "A1"

        report_data = ProgressReportGenerator.collect_student_report_data(username)
        now_brt = report_data["now_brt"]
        unified_30d = report_data["unified_30d"]
        msgs = report_data["user_msgs_30d"]
        pron_30d = report_data["pron_30d"]

        # Eventos agrupados por semana do mês (Semana 1: dias 1-7, Semana 2: 8-14, Semana 3: 15-21, Semana 4: 22-28, Semana 5: 29+)
        messages_by_week = [0, 0, 0, 0]
        import calendar

        _, last_day = calendar.monthrange(now_brt.year, now_brt.month)
        if last_day > 28:
            messages_by_week.append(0)

        study_dates = set()
        words_set = set()

        for m in msgs:
            dt = _to_sp_dt(m.created_at)
            d = dt.day if dt else 1
            if d <= 7:
                messages_by_week[0] += 1
            elif d <= 14:
                messages_by_week[1] += 1
            elif d <= 21:
                messages_by_week[2] += 1
            elif d <= 28:
                messages_by_week[3] += 1
            else:
                if len(messages_by_week) >= 5:
                    messages_by_week[4] += 1

            if dt:
                study_dates.add(dt.date())

            if m.content:
                for w in m.content.split():
                    if len(w) > 2:
                        words_set.add(w.lower().strip(".,!?;:\"'()[]"))

        for act in unified_30d:
            dt = act.get("created_at")
            if dt:
                d = dt.day
                if d <= 7:
                    messages_by_week[0] += 1
                elif d <= 14:
                    messages_by_week[1] += 1
                elif d <= 21:
                    messages_by_week[2] += 1
                elif d <= 28:
                    messages_by_week[3] += 1
                else:
                    if len(messages_by_week) >= 5:
                        messages_by_week[4] += 1
                study_dates.add(dt.date())

        for p in pron_30d:
            phrase = (
                getattr(p, "spoken_phrase", "") or getattr(p, "target_phrase", "") or ""
            )
            for w in phrase.split():
                if len(w) > 2:
                    words_set.add(w.lower().strip(".,!?;:\"'()[]"))

        total_conversations = len(
            set(m.session_id for m in msgs if getattr(m, "session_id", None))
        ) + len(unified_30d)
        unique_words_count = len(words_set) or (len(msgs) * 4)
        total_msgs_and_prons = len(msgs) + len(pron_30d)

        return {
            "period": "monthly",
            "username": username,
            "total_xp": total_xp,
            "score": total_xp,
            "level": level,
            "total_messages": total_msgs_and_prons,
            "messages_by_week": messages_by_week,
            "study_days": len(study_dates),
            "unique_words_used": unique_words_count,
            "total_conversations": total_conversations,
            "study_time_hours": round(
                ((total_msgs_and_prons * 3) + (len(unified_30d) * 5)) / 60, 1
            ),
            "total_exercises": len(unified_30d),
            "fluency_score": 85,
            "category_counts": report_data["category_counts_monthly"],
        }

    @staticmethod
    def get_fluency_evolution(user: Optional[User] = None) -> dict:
        current_level = (
            user.level if user and isinstance(user, User) else "A1"
        ) or "A1"
        username = user.username if user and isinstance(user, User) else "aluno"

        from apps.activities.models import ActivitySubmission

        subs = list(
            ActivitySubmission.objects.filter(username=username).order_by("created_at")
        )

        pronunciation_history = []
        cefr_history = []

        for s in subs:
            meta = s.metadata if isinstance(s.metadata, dict) else {}
            date_str = (
                s.created_at.strftime("%Y-%m-%d")
                if s.created_at
                else datetime.now().strftime("%Y-%m-%d")
            )

            if s.activity_type in ["speech", "pronunciation", "drill"]:
                pronunciation_history.append(
                    {
                        "date": date_str,
                        "score": s.score,
                    }
                )
            else:
                cefr_history.append(
                    {
                        "date": date_str,
                        "level": meta.get("level") or current_level,
                        "score": s.score,
                        "type": s.activity_type,
                    }
                )

        if not pronunciation_history:
            start_date = datetime.now() - timedelta(days=10)
            for i in range(5):
                day = start_date + timedelta(days=i * 2)
                baseline_score = min(98, 65 + i * 5 + (i % 2) * 3)
                pronunciation_history.append(
                    {
                        "date": day.strftime("%Y-%m-%d"),
                        "score": baseline_score,
                    }
                )

        if not cefr_history:
            start_date = datetime.now() - timedelta(days=10)
            for i in range(5):
                day = start_date + timedelta(days=i * 2)
                cefr_history.append(
                    {
                        "date": day.strftime("%Y-%m-%d"),
                        "level": current_level,
                        "score": 75 + (i * 4) % 20,
                        "type": "exercise",
                    }
                )

        return {
            "pronunciation": pronunciation_history,
            "cefr": cefr_history,
            "current_level": current_level,
        }


class WeeklyPlanService:
    @staticmethod
    def get_weekly_plan(user: Optional[User] = None) -> dict:
        if (
            user
            and isinstance(user, User)
            and isinstance(user.weekly_plan, dict)
            and user.weekly_plan
        ):
            return user.weekly_plan
        level = (user.level if user and isinstance(user, User) else "A1") or "A1"
        return {
            "plan_id": "default-plan",
            "level": level,
            "days": [
                {
                    "day": 1,
                    "title": "Speaking & Daily Routine",
                    "status": "completed",
                    "xp": 20,
                },
                {
                    "day": 2,
                    "title": "Vocabulary Flashcards: Shopping & Clothes",
                    "status": "available",
                    "xp": 15,
                },
                {
                    "day": 3,
                    "title": "Grammar: Present Simple vs Continuous",
                    "status": "locked",
                    "xp": 25,
                },
                {
                    "day": 4,
                    "title": "Listening Podcast: British Accent Training",
                    "status": "locked",
                    "xp": 20,
                },
                {
                    "day": 5,
                    "title": "Pronunciation Drill with Teacher Tati",
                    "status": "locked",
                    "xp": 30,
                },
                {
                    "day": 6,
                    "title": "Interactive Wordwall Quiz",
                    "status": "locked",
                    "xp": 25,
                },
                {
                    "day": 7,
                    "title": "Weekly Evolution Review",
                    "status": "locked",
                    "xp": 40,
                },
            ],
        }


class AvatarService:
    _FRAME_FILES = {
        "normal": "avatar_tati_normal.webp",
        "meio": "avatar_tati_meio.webp",
        "aberta": "avatar_tati_aberta.webp",
        "bem_aberta": "avatar_tati_bem_aberta.webp",
        "ouvindo": "avatar_tati_ouvindo.webp",
        "piscando": "tati_piscando.webp",
        "frame_A": "frame_A.webp",
        "frame_B": "frame_B.webp",
        "frame_C": "frame_C.webp",
        "frame_D": "frame_D.webp",
        "frame_E": "frame_E.webp",
        "frame_F": "frame_F.webp",
    }

    _cached_frames = None

    @classmethod
    def _load_frame_b64(cls, filename: str) -> Optional[str]:
        import base64
        from django.conf import settings

        avatar_dir = Path(settings.BASE_DIR) / "assets" / "avatar"
        path = avatar_dir / filename
        if not path.exists():
            fallback_png = avatar_dir / filename.replace(".webp", ".png")
            if fallback_png.exists():
                path = fallback_png
            else:
                return None

        ext = path.suffix.lower()
        mime = "webp" if ext == ".webp" else ("png" if ext == ".png" else "jpeg")
        b64 = base64.b64encode(path.read_bytes()).decode()
        return f"data:image/{mime};base64,{b64}"

    @classmethod
    def get_frames(cls) -> dict:
        if cls._cached_frames:
            return cls._cached_frames

        frames = {
            key: (cls._load_frame_b64(fname) or "")
            for key, fname in cls._FRAME_FILES.items()
        }
        frames["has_frames"] = bool(frames.get("normal"))
        cls._cached_frames = frames
        return frames
