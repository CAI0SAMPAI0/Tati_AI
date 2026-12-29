import logging
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Optional
from zoneinfo import ZoneInfo
from django.contrib.auth import get_user_model

from apps.authentication.models import DEFAULT_AVATAR_URL
from shared.app_config import get_excluded_usernames, get_staff_roles
from ..models import ActivitySubmission

User = get_user_model()
COMPETITION_TZ = ZoneInfo("America/Sao_Paulo")
logger = logging.getLogger(__name__)


class RankingService:
    # Lista opcional vinda exclusivamente de EXCLUDED_USERNAMES (sem hardcode de contas)
    EXCLUDED_ROLES = set(get_staff_roles()) | {"buyer"}

    @classmethod
    def _is_excluded_user(cls, username: str, role: str) -> bool:
        return (role or "").strip().lower() in cls.EXCLUDED_ROLES or (
            username or ""
        ).strip().lower() in get_excluded_usernames()

    ACTIVITY_POINTS = {
        "grammar": 25,
        "vocabulary": 25,
        "listening": 25,
        "listenings": 25,
        "reading": 25,
        "flashcards": 25,
        "simulations": 25,
        "games": 25,
        "news": 25,
        "quiz": 25,
        "flashcard": 25,
        "simulation": 25,
        "exercise": 25,
        "external": 25,
    }

    @classmethod
    def _activity_scores(
        cls,
        year: Optional[int] = None,
        month: Optional[int] = None,
        all_time: bool = False,
    ) -> dict[str, int]:
        now = datetime.now(COMPETITION_TZ)
        target_year = year if year is not None else now.year
        target_month = month if month is not None else now.month
        month_key = f"{target_year}-{target_month:02d}"

        scores = {}

        # 1. Base consolidada: pontuação do usuário (já agrega chat, voz, CEFR e atividades)
        for u in User.objects.only("username", "xp_data"):
            xp_data = u.xp_data if isinstance(u.xp_data, dict) else {}
            total = int(getattr(u, "total_xp", 0) or xp_data.get("xp", 0) or 0)
            legacy = int(xp_data.get("legacy_competition_points", 0) or 0)
            user_total = max(total, legacy)
            if all_time:
                scores[u.username] = user_total
            else:
                monthly_xp_map = xp_data.get("monthly_xp")
                pts = 0
                if isinstance(monthly_xp_map, dict):
                    pts = int(monthly_xp_map.get(month_key, 0) or 0)
                scores[u.username] = pts

        # 2. Para alunos legados ou registros sem bucket monthly_xp, computa a partir de ActivitySubmission
        users_with_bucket = {uname for uname, pts in scores.items() if pts > 0}

        qs = ActivitySubmission.objects.filter(score__gt=0)
        if not all_time:
            month_start_brt = datetime(
                target_year, target_month, 1, 0, 0, 0, tzinfo=COMPETITION_TZ
            )
            if target_month == 12:
                next_month_start_brt = datetime(
                    target_year + 1, 1, 1, 0, 0, 0, tzinfo=COMPETITION_TZ
                )
            else:
                next_month_start_brt = datetime(
                    target_year, target_month + 1, 1, 0, 0, 0, tzinfo=COMPETITION_TZ
                )
            qs = qs.filter(
                created_at__gte=month_start_brt.astimezone(timezone.utc),
                created_at__lt=next_month_start_brt.astimezone(timezone.utc),
            )
        rows = list(
            qs.only("username", "score", "metadata", "created_at", "activity_type")
        )
        for r in rows:
            if r.username in users_with_bucket:
                # Evita dupla contagem: pontuação do usuário já está consolidada no bucket mensal
                continue

            meta = r.metadata if isinstance(r.metadata, dict) else {}
            if r.score <= 0 or str(meta.get("status") or "").lower() == "pending":
                continue

            # Filtra por mês e ano no fuso America/Sao_Paulo se não for all_time
            if not all_time:
                created_at = r.created_at
                if created_at is not None:
                    if hasattr(created_at, "year") and hasattr(created_at, "month"):
                        local_dt = (
                            created_at.astimezone(COMPETITION_TZ)
                            if getattr(created_at, "tzinfo", None) is not None
                            else created_at
                        )
                        if (
                            local_dt.year != target_year
                            or local_dt.month != target_month
                        ):
                            continue
                    elif isinstance(created_at, str):
                        try:
                            dt = datetime.fromisoformat(
                                created_at.replace("Z", "+00:00")
                            )
                            if dt.tzinfo is not None:
                                dt = dt.astimezone(COMPETITION_TZ)
                            if dt.year != target_year or dt.month != target_month:
                                continue
                        except Exception:
                            pass

            pts = meta.get("points_awarded")
            if pts is None:
                cat = str(meta.get("category") or r.activity_type or "").lower().strip()
                pts = cls.ACTIVITY_POINTS.get(cat, 25)
            pts = int(pts or 0)
            if pts:
                scores[r.username] = scores.get(r.username, 0) + pts

        return scores

    @classmethod
    def _get_students(
        cls,
        year: Optional[int] = None,
        month: Optional[int] = None,
        all_time: bool = False,
    ) -> list[dict]:
        from django.core.cache import cache

        now_brt = datetime.now(COMPETITION_TZ)
        eff_year = year if year is not None else now_brt.year
        eff_month = month if month is not None else now_brt.month
        cache_key = (
            "ranking:students:all"
            if all_time
            else f"ranking:students:{eff_year}-{eff_month:02d}"
        )
        try:
            cached = cache.get(cache_key)
            if cached is not None:
                return cached
        except Exception:
            pass

        scores = cls._activity_scores(year=eff_year, month=eff_month, all_time=all_time)
        all_users = User.objects.only(
            "username",
            "name",
            "role",
            "level",
            "profile",
            "streak_data",
            "email",
            "phone",
        )
        user_map = {u.username: u for u in all_users}

        students = []
        for username, user in user_map.items():
            if cls._is_excluded_user(username, user.role or ""):
                continue
            score = scores.get(username, 0)
            if score > 0:
                raw_avatar = user.avatar_url
                # Permite fotos de perfil em base64 ou URLs válidas, descartando apenas se exceder 500KB para proteger o payload
                if (
                    raw_avatar
                    and isinstance(raw_avatar, str)
                    and raw_avatar.startswith("data:image/")
                    and len(raw_avatar) > 500_000
                ):
                    clean_avatar = DEFAULT_AVATAR_URL
                else:
                    clean_avatar = (
                        raw_avatar
                        if (raw_avatar and str(raw_avatar).strip())
                        else DEFAULT_AVATAR_URL
                    )

                students.append(
                    {
                        "username": username,
                        "name": user.name or username,
                        "score": score,
                        "total_xp": score,
                        "level": (user.level or "A1").upper(),
                        "avatar_url": clean_avatar,
                        "streak_count": user.streak_count,
                        "email": user.email or "",
                        "phone": getattr(user, "phone", "") or "",
                    }
                )

        result = sorted(students, key=lambda x: x["score"], reverse=True)
        try:
            cache.set(cache_key, result, timeout=60)
        except Exception:
            pass
        return result

    @classmethod
    def get_ranking(
        cls,
        current_user: User,
        year: Optional[int] = None,
        month: Optional[int] = None,
    ) -> list[dict]:
        students = cls._get_students(year=year, month=month)
        results = []
        for rank, u in enumerate(students[:50], start=1):
            results.append(
                {
                    "position": rank,
                    "username": u["username"],
                    "name": u["name"],
                    "total_xp": u["score"],
                    "level": u["level"],
                    "avatar_url": u["avatar_url"],
                    "streak_count": u["streak_count"],
                    "is_current_user": (
                        u["username"] == getattr(current_user, "username", "")
                    ),
                }
            )
        return results

    @classmethod
    def get_top15(
        cls,
        current_user: Optional[User] = None,
        year: Optional[int] = None,
        month: Optional[int] = None,
    ) -> list[dict]:
        students = cls._get_students(year=year, month=month)
        return [
            {
                "position": i + 1,
                "username": u["username"],
                "name": u["name"],
                "score": u["score"],
                "total_xp": u["score"],
                "level": u["level"],
                "avatar_url": u["avatar_url"],
                "streak_count": u["streak_count"],
                "is_current_user": (
                    u["username"] == getattr(current_user, "username", "")
                ),
            }
            for i, u in enumerate(students[:15])
        ]

    @classmethod
    def get_ranking_by_level(
        cls,
        current_user: Optional[User] = None,
        year: Optional[int] = None,
        month: Optional[int] = None,
    ) -> dict:
        students = cls._get_students(year=year, month=month)
        cefr_levels = ["A1", "A2", "B1", "B2", "C1", "C2"]
        result = {lvl: [] for lvl in cefr_levels}

        for u in students:
            lvl = u["level"]
            if lvl not in result:
                lvl = "A1"
            pos = len(result[lvl]) + 1
            result[lvl].append(
                {
                    "position": pos,
                    "username": u["username"],
                    "name": u["name"],
                    "score": u["score"],
                    "total_xp": u["score"],
                    "level": lvl,
                    "avatar_url": u["avatar_url"],
                    "streak_count": u["streak_count"],
                    "is_current_user": (
                        u["username"] == getattr(current_user, "username", "")
                    ),
                }
            )

        user_level = (getattr(current_user, "level", "A1") or "A1").upper()
        level_list = result.get(user_level, [])
        my_pos = next(
            (
                x["position"]
                for x in level_list
                if x["username"] == getattr(current_user, "username", "")
            ),
            1,
        )

        return {
            **result,
            "user_level": user_level,
            "my_position": my_pos,
            "top15": cls.get_top15(current_user, year=year, month=month),
        }

    @classmethod
    def get_user_position(
        cls,
        current_user: User,
        year: Optional[int] = None,
        month: Optional[int] = None,
    ) -> dict:
        username = getattr(current_user, "username", "")
        role = (getattr(current_user, "role", "") or "").lower()
        is_staff = cls._is_excluded_user(username, role)

        if is_staff:
            return {
                "position": 0,
                "score": int(getattr(current_user, "total_xp", 0) or 0),
                "total_students": 0,
                "is_staff": True,
            }

        students = cls._get_students(year=year, month=month)
        my_pos = next(
            (i + 1 for i, x in enumerate(students) if x["username"] == username),
            0,
        )
        user_score = next(
            (x["score"] for x in students if x["username"] == username),
            0,
        )

        # Se não pontuou no ciclo mensal vigente, resgata XP acumulado e posição no ranking geral
        if user_score == 0 and current_user:
            xp_data = getattr(current_user, "xp_data", {})
            if not isinstance(xp_data, dict):
                xp_data = {}
            user_score = int(
                getattr(current_user, "total_xp", 0) or xp_data.get("xp", 0) or 0
            )

        if my_pos == 0 and current_user and user_score > 0:
            all_time_students = cls._get_students(all_time=True)
            my_pos = next(
                (
                    i + 1
                    for i, x in enumerate(all_time_students)
                    if x["username"] == username
                ),
                0,
            )

        return {
            "position": my_pos,
            "score": user_score,
            "total_students": len(students),
            "is_staff": False,
        }
