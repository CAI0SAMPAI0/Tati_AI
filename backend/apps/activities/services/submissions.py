from typing import Optional
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import transaction
from django.db.models import Q

from apps.users.services import StreakService, XPService
from ..models import ActivitySubmission
from .gamification import TrophyService

User = get_user_model()


class SubmissionService:
    @staticmethod
    def _get_matching_submissions_qs(
        username: str,
        activity_id: str,
        target_id: str,
        target_url: str,
        target_slug: str,
    ):
        cond = Q()
        has_filter = False
        for key, val in (
            ("metadata__activity_id", str(activity_id or "").strip()),
            ("metadata__id", str(target_id or "").strip()),
            ("metadata__url", str(target_url or "").strip()),
            ("metadata__slug", str(target_slug or "").strip()),
        ):
            if val:
                cond |= Q(**{key: val})
                has_filter = True
        if not has_filter:
            return ActivitySubmission.objects.none()
        return ActivitySubmission.objects.filter(Q(username=username) & cond)

    @staticmethod
    def _invalidate_submission_caches(username: str) -> None:
        from shared.cache import (
            invalidate_dashboard_reports_caches,
            invalidate_exam_caches,
            invalidate_user_submissions_cache,
        )

        cache.delete(f"user_goals_{username}")
        cache.delete(f"user_trail_{username}")
        cache.delete(f"user_trail_{str(username).strip().lower()}")
        invalidate_user_submissions_cache(username)
        invalidate_dashboard_reports_caches(username)
        invalidate_exam_caches(username)

    @staticmethod
    def get_user_submissions(username: str) -> list[dict]:
        from django.db.models import Q
        from django.contrib.auth import get_user_model
        from shared.cache import sync_cache_get, sync_cache_set

        uname_low = str(username or "").strip().lower()
        cache_key = f"user_submissions_{uname_low}" if uname_low else ""
        if cache_key:
            cached = sync_cache_get(cache_key)
            if isinstance(cached, list):
                return cached

        User = get_user_model()
        user_obj = (
            User.objects.filter(Q(username=username) | Q(email=username))
            .only("username", "email")
            .first()
        )
        query = Q(username=username)
        if user_obj:
            query = query | Q(username=user_obj.username)
            if user_obj.email:
                query = query | Q(username=user_obj.email)

        subs = list(
            ActivitySubmission.objects.filter(query)
            .only(
                "id",
                "module_id",
                "activity_type",
                "score",
                "status",
                "metadata",
                "created_at",
            )
            .order_by("-created_at")
        )
        res = [
            {
                "id": str(s.id),
                "activity_id": (
                    s.metadata.get("activity_id")
                    if isinstance(s.metadata, dict)
                    else (str(s.module_id) if s.module_id else str(s.id))
                ),
                "module_id": str(s.module_id) if s.module_id else None,
                "activity_type": s.activity_type,
                "score": s.score,
                "status": s.status,
                "metadata": s.metadata or {},
                "created_at": s.created_at.isoformat() if s.created_at else None,
            }
            for s in subs
        ]
        if cache_key:
            sync_cache_set(cache_key, res, ttl=120)
        return res

    @staticmethod
    def submit_activity(user: Optional[User], data: dict) -> dict:
        username = user.username if user and isinstance(user, User) else "aluno"
        activity_id = data.get("activity_id") or data.get("module_id") or ""
        activity_type = data.get("activity_type", "exercise")
        score = int(data.get("score", 100))
        metadata = data.get("metadata") or data.get("details") or {}
        if activity_id and "activity_id" not in metadata:
            metadata["activity_id"] = str(activity_id)

        target_url = metadata.get("url") or str(activity_id)
        target_slug = metadata.get("slug") or str(activity_id)
        target_id = metadata.get("id") or str(activity_id)
        if target_id and "id" not in metadata:
            metadata["id"] = str(target_id)

        status_req = (
            metadata.get("status")
            or data.get("status")
            or ("completed" if score > 0 else "pending")
        )

        if not user or not isinstance(user, User):
            from django.contrib.auth import get_user_model

            U = get_user_model()
            user = U.objects.filter(username=username).first()

        activity_cap_key = (
            str(activity_id or target_id or target_slug or target_url or "")
            .strip()
            .lower()
        )

        with transaction.atomic():
            if user and isinstance(user, User):
                user = (
                    User.objects.select_for_update()
                    .filter(username=user.username)
                    .first()
                    or user
                )

            # 1. Se for marcar como PENDENTE (Reverter)
            if status_req == "pending" or score <= 0:
                matching_qs = SubmissionService._get_matching_submissions_qs(
                    username, activity_id, target_id, target_url, target_slug
                )
                matching_subs = list(matching_qs.order_by("-created_at"))

                deduct_amount = 0
                completed_subs = [s for s in matching_subs if s.status != "pending"]
                for sub in completed_subs:
                    meta = sub.metadata if isinstance(sub.metadata, dict) else {}
                    pts = meta.get("points_awarded")
                    if pts is None and sub.score > 0:
                        pts = 25
                    if pts:
                        deduct_amount += int(pts)

                if not deduct_amount and completed_subs:
                    deduct_amount = 25

                if deduct_amount > 0 and user and isinstance(user, User):
                    XPService.deduct_xp(
                        user, deduct_amount, f"Reversão da atividade {activity_type}"
                    )
                    if activity_cap_key:
                        xp_data = (
                            dict(user.xp_data) if isinstance(user.xp_data, dict) else {}
                        )
                        caps = dict(xp_data.get("activity_xp_caps") or {})
                        prev_cap = caps.get(activity_cap_key)
                        caps[activity_cap_key] = (
                            min(int(prev_cap), deduct_amount)
                            if prev_cap is not None
                            else deduct_amount
                        )
                        xp_data["activity_xp_caps"] = caps
                        user.xp_data = xp_data
                        user.save(update_fields=["xp_data"])

                matching_qs.delete()
                SubmissionService._invalidate_submission_caches(username)

                total_xp = user.total_xp if user and isinstance(user, User) else 0
                streak_count = (
                    user.streak_count if user and isinstance(user, User) else 0
                )

                return {
                    "success": True,
                    "status": "pending",
                    "message": "Atividade revertida para pendente e pontuação subtraída.",
                    "xp_earned": -deduct_amount,
                    "new_total_xp": total_xp,
                    "streak_count": streak_count,
                }

            # 2. Se for marcar como CONCLUÍDO
            matching_qs = SubmissionService._get_matching_submissions_qs(
                username, activity_id, target_id, target_url, target_slug
            )
            matching_subs = list(matching_qs.order_by("-created_at"))

            existing_completed = [s for s in matching_subs if s.status == "completed"]
            already_completed = len(existing_completed) > 0
            previous_points = None
            original_cap_points = None
            if (
                user
                and isinstance(user, User)
                and activity_cap_key
                and isinstance(user.xp_data, dict)
            ):
                caps_map = user.xp_data.get("activity_xp_caps") or {}
                if activity_cap_key in caps_map:
                    original_cap_points = int(caps_map[activity_cap_key])
            if already_completed:
                prev_meta = (
                    existing_completed[0].metadata
                    if isinstance(existing_completed[0].metadata, dict)
                    else {}
                )
                if prev_meta.get("points_awarded") is not None:
                    previous_points = int(prev_meta["points_awarded"])

            from apps.users.services import GoalService

            is_weekly_completed = (
                GoalService.is_weekly_goal_completed(user)
                if user and isinstance(user, User)
                else False
            )
            multiplier = 2 if is_weekly_completed else 1

            base_xp = 25 if score >= 70 else 5
            calculated_xp = base_xp * multiplier
            if not already_completed and original_cap_points is not None:
                calculated_xp = min(calculated_xp, original_cap_points)

            final_points = (
                previous_points
                if (already_completed and previous_points is not None)
                else calculated_xp
            )
            metadata["points_awarded"] = final_points
            metadata["original_points_awarded"] = (
                original_cap_points if original_cap_points is not None else final_points
            )
            metadata["multiplier_applied"] = multiplier
            metadata["status"] = "completed"

            actual_xp_earned = 0
            if user and isinstance(user, User):
                if not already_completed:
                    XPService.award_xp(
                        user, calculated_xp, f"Atividade {activity_type}"
                    )
                    actual_xp_earned = calculated_xp
                StreakService.record_activity(user)

            if matching_subs:
                submission = matching_subs[0]
                if len(matching_subs) > 1:
                    ActivitySubmission.objects.filter(
                        id__in=[s.id for s in matching_subs[1:]]
                    ).delete()
                submission.activity_type = activity_type
                submission.score = score
                submission.status = "completed"
                submission.metadata = metadata
                submission.save(
                    update_fields=["activity_type", "score", "status", "metadata"]
                )
            else:
                submission = ActivitySubmission.objects.create(
                    username=username,
                    activity_type=activity_type,
                    score=score,
                    status="completed",
                    metadata=metadata,
                )

            cache.delete(f"user_goals_{username}")
            cache.delete(f"user_trail_{username}")

            weekly_bonus_awarded = False
            if user and isinstance(user, User) and not is_weekly_completed:
                if GoalService.is_weekly_goal_completed(user):
                    week_key = GoalService.get_current_week_key()
                    xp_data = (
                        dict(user.xp_data) if isinstance(user.xp_data, dict) else {}
                    )
                    bonuses = list(xp_data.get("weekly_goal_bonuses") or [])
                    if week_key not in bonuses:
                        bonuses.append(week_key)
                        xp_data["weekly_goal_bonuses"] = bonuses
                        user.xp_data = xp_data
                        user.save(update_fields=["xp_data"])
                        XPService.award_xp(
                            user,
                            100,
                            f"Bônus de conclusão do Objetivo da Semana ({week_key})",
                        )
                        weekly_bonus_awarded = True

        total_xp = user.total_xp if user and isinstance(user, User) else 25
        streak_count = user.streak_count if user and isinstance(user, User) else 1

        trophies_earned, total_trophies = 0, 50
        if user and isinstance(user, User):
            try:
                trophies_earned, total_trophies = (
                    TrophyService.get_unlocked_trophies_count(user)
                )
            except Exception:
                pass

        SubmissionService._invalidate_submission_caches(username)

        # Auto-sync matching Learning Trail step + broadcast live WebSocket updates across the platform
        try:
            from apps.notifications.realtime.websocket import (
                notify_all_users,
                notify_teacher,
                notify_user,
            )

            if user and isinstance(user, User):
                from apps.users.services.learning_trails import LearningTrailService

                LearningTrailService.sync_activity_completion_to_trail(user, metadata)

            notify_user(
                username,
                "user_stats_updated",
                {
                    "username": username,
                    "total_xp": total_xp,
                    "current_streak": streak_count,
                    "xp_earned": actual_xp_earned,
                    "trophies_earned": trophies_earned,
                },
            )
            notify_all_users(
                "competition_updated",
                {
                    "username": username,
                    "total_xp": total_xp,
                    "current_streak": streak_count,
                },
            )
            notify_teacher(
                "dashboard_updated",
                {
                    "section": "reports",
                    "action": "activity_submitted",
                    "username": username,
                    "activity_type": activity_type,
                },
            )
        except Exception:
            pass

        return {
            "success": True,
            "id": str(submission.id),
            "xp_earned": actual_xp_earned,
            "multiplier": multiplier,
            "weekly_bonus_awarded": weekly_bonus_awarded,
            "new_total_xp": total_xp,
            "streak_count": streak_count,
            "current_streak": streak_count,
            "trophies_earned": trophies_earned,
            "total_trophies": total_trophies,
            "status": "completed",
        }
