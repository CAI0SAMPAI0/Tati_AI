import copy
import logging
import re
import uuid
from typing import Any, Dict, List, Optional

from django.db import transaction
from django.utils import timezone as django_timezone

from apps.authentication.models import User
from apps.notifications.realtime.websocket import notify_teacher, notify_user

logger = logging.getLogger(__name__)

# Hardcoded templates were removed so the teacher can create and clone custom trails per student.
TRAIL_TEMPLATES: Dict[str, Dict[str, Any]] = {}

LEGACY_TEMPLATE_IDS = {
    "a1_beginner_quest",
    "a2_waystage_quest",
    "b1_threshold_quest",
    "b2_vantage_quest",
    "c1_proficiency_quest",
}

VALID_STEP_STATUSES = ("pending", "doing", "completed")


class LearningTrailService:
    """
    Central controller for custom phase-based Learning Trails managed by the teacher.
    - Supports custom creation per student & selective cloning across students.
    - Per-student trail access unlock controlled by Teacher Tatiana (`is_unlocked_for_student`).
    - Real-time student progress tracking (`pending`, `doing`, `completed`) via WebSockets.
    - Phase exam generation prior to unlocking.
    """

    @classmethod
    def create_empty_trail(cls, user: User) -> Dict[str, Any]:
        username = getattr(user, "username", "")
        level = (getattr(user, "level", "A1") or "A1").upper().strip()
        student_name = getattr(user, "name", "") or username
        return {
            "trail_id": f"trail-{username}-{uuid.uuid4().hex[:6]}",
            "username": username,
            "level": level,
            "title": f"{student_name}'s Learning Trail ({level})",
            "teacher_notes": "",
            "is_teacher_custom": False,
            "is_unlocked_for_student": False,
            "phases": [],
            "created_at": django_timezone.now().isoformat(),
        }

    @classmethod
    def get_template_for_level(cls, level: str) -> Dict[str, Any]:
        lvl = (level or "A1").upper().strip()
        return {
            "trail_id": f"trail-{lvl.lower()}-{uuid.uuid4().hex[:6]}",
            "level": lvl,
            "title": f"Custom Learning Trail ({lvl})",
            "teacher_notes": "",
            "is_teacher_custom": True,
            "is_unlocked_for_student": False,
            "phases": [],
            "created_at": django_timezone.now().isoformat(),
        }

    @classmethod
    def is_trail_unlocked_for_student(cls, user: User) -> bool:
        """Checks whether Teacher Tatiana has unlocked the Learning Trail page for this student."""
        if not user:
            return False
        if (
            getattr(user, "is_teacher", False)
            or getattr(user, "is_programmer", False)
            or getattr(user, "is_staff", False)
            or getattr(user, "is_superuser", False)
            or str(getattr(user, "role", "") or "").lower()
            in (
                "admin",
                "teacher",
                "professor",
                "professora",
                "programador",
                "programmer",
            )
        ):
            return True

        trail_data = None
        if isinstance(user.weekly_plan, dict) and "learning_trail" in user.weekly_plan:
            trail_data = user.weekly_plan.get("learning_trail")
        elif (
            isinstance(user.study_goals, dict) and "learning_trail" in user.study_goals
        ):
            trail_data = user.study_goals.get("learning_trail")

        if isinstance(trail_data, dict):
            return bool(trail_data.get("is_unlocked_for_student", False))
        return False

    @classmethod
    def get_student_trail(cls, user: User) -> Dict[str, Any]:
        """
        Returns the student's current custom learning trail, synchronizing step
        and exam progress with live database records.
        """
        username = getattr(user, "username", "")
        level = (getattr(user, "level", "A1") or "A1").upper()

        trail_data = None
        if isinstance(user.weekly_plan, dict) and "learning_trail" in user.weekly_plan:
            trail_data = user.weekly_plan.get("learning_trail")
        elif (
            isinstance(user.study_goals, dict) and "learning_trail" in user.study_goals
        ):
            trail_data = user.study_goals.get("learning_trail")

        # Strip legacy auto-generated hardcoded templates that were not customized by the teacher
        is_legacy_hardcoded = False
        if isinstance(trail_data, dict):
            tpl_id = str(trail_data.get("template_id") or "").strip()
            if tpl_id in LEGACY_TEMPLATE_IDS and not trail_data.get(
                "is_teacher_custom"
            ):
                is_legacy_hardcoded = True

        if not trail_data or not isinstance(trail_data, dict) or is_legacy_hardcoded:
            trail_data = cls.create_empty_trail(user)
            if not isinstance(user.weekly_plan, dict):
                user.weekly_plan = {}
            user.weekly_plan["learning_trail"] = trail_data
            user.save(update_fields=["weekly_plan"])
            logger.info(
                f"[LearningTrail] Initialized clean custom trail for {username} ({level})."
            )

        if "is_unlocked_for_student" not in trail_data:
            trail_data["is_unlocked_for_student"] = False

        trail_data = cls._sync_live_progress(user, trail_data)
        return trail_data

    @classmethod
    def _normalize_step_status(cls, step: Dict[str, Any]) -> str:
        raw_status = str(step.get("status") or "").strip().lower()
        if raw_status == "completed" or step.get("is_completed"):
            return "completed"
        if raw_status == "doing":
            return "doing"
        return "pending"

    @classmethod
    def _sync_live_progress(cls, user: User, trail: Dict[str, Any]) -> Dict[str, Any]:
        """
        Synchronizes step status (pending / doing / completed) and Phase Exam status with DB records.
        """
        username = getattr(user, "username", "")
        level = (getattr(user, "level", "A1") or "A1").upper()
        trail["level"] = trail.get("level") or level
        trail["is_unlocked_for_student"] = bool(
            trail.get("is_unlocked_for_student", False)
        )
        phases = trail.get("phases", [])
        if not phases:
            trail["phases"] = []
            return trail

        from apps.activities.models import ActivitySubmission, TrimestralExam

        # Note: ActivitySubmission stores activity_id inside metadata JSONB (not as a separate column)
        subs = list(
            ActivitySubmission.objects.filter(
                username__iexact=username, status="completed"
            ).values("activity_type", "metadata", "created_at")[:200]
        )

        completed_step_ids = set()
        completed_urls = set()
        completed_titles = set()

        for s in subs:
            meta = s.get("metadata") if isinstance(s.get("metadata"), dict) else {}
            m_id = str(meta.get("id") or meta.get("activity_id") or "").strip()
            if m_id:
                completed_step_ids.add(m_id.lower())
            m_url = str(meta.get("url") or meta.get("route") or "").strip().rstrip("/")
            if m_url:
                completed_urls.add(m_url.lower())
            m_title = str(meta.get("title") or "").strip()
            if m_title:
                completed_titles.add(m_title.lower())

        active_exam = (
            TrimestralExam.objects.filter(
                username__iexact=username,
                status__in=["ready", "in_progress"],
            )
            .order_by("-created_at")
            .first()
        )

        completed_exams = list(
            TrimestralExam.objects.filter(
                username__iexact=username, status="completed"
            ).order_by("-completed_at")[:20]
        )

        def _match_completed_exam_for_phase(
            phase_id_val: str, boss_exam_id: Optional[str]
        ):
            if boss_exam_id:
                for ex in completed_exams:
                    if str(ex.id) == str(boss_exam_id):
                        return ex
            if phase_id_val:
                for ex in completed_exams:
                    fb_m = (
                        (ex.feedback or {}).get("review_meta", {})
                        if isinstance(ex.feedback, dict)
                        else {}
                    )
                    if fb_m.get("phase_id") and str(fb_m.get("phase_id")) == str(
                        phase_id_val
                    ):
                        return ex
            return None

        all_prior_phases_done = True

        for idx, phase in enumerate(phases):
            p_num = idx + 1
            phase["number"] = p_num

            raw_p_title = str(phase.get("title", "") or f"Learning Module {p_num}")
            cleaned_p_title = re.sub(
                r"^(Phase|Fase)\s*\d+\s*:\s*", "", raw_p_title, flags=re.IGNORECASE
            ).strip()
            phase["title"] = (
                cleaned_p_title.replace("👑", "")
                .replace("⚔️", "")
                .replace("🏆", "")
                .replace("🔒", "")
                .replace("👩‍🏫", "")
                .strip()
                or f"Learning Module {p_num}"
            )

            raw_p_desc = str(phase.get("description", ""))
            phase["description"] = (
                raw_p_desc.replace("👑", "")
                .replace("⚔️", "")
                .replace("🏆", "")
                .replace("🔒", "")
                .replace("👩‍🏫", "")
                .strip()
            )

            steps = phase.get("steps", [])
            phase_steps_done = 0

            for step in steps:
                cat = (step.get("category") or "grammar").lower().strip()
                step["category"] = cat
                step["title"] = (
                    str(step.get("title", ""))
                    .replace("👑", "")
                    .replace("⚔️", "")
                    .replace("🏆", "")
                    .replace("🔒", "")
                    .replace("👩‍🏫", "")
                    .strip()
                )
                step["description"] = (
                    str(step.get("description", ""))
                    .replace("👑", "")
                    .replace("⚔️", "")
                    .replace("🏆", "")
                    .replace("🔒", "")
                    .replace("👩‍🏫", "")
                    .strip()
                )

                s_route = (step.get("route") or "").strip()
                if not s_route.startswith("http") and not s_route.startswith("/voice"):
                    if cat in ("grammar", "vocabulary", "reading", "listening"):
                        from apps.activities.services import ExternalContentService

                        te_data = ExternalContentService.get_test_english_content(
                            "all", cat
                        )
                        items = (
                            te_data.get("items", [])
                            if isinstance(te_data, dict)
                            else []
                        )
                        s_title_lower = step.get("title", "").lower()
                        match = next(
                            (
                                it
                                for it in items
                                if it.get("title", "").lower() in s_title_lower
                                or s_title_lower in it.get("title", "").lower()
                            ),
                            None,
                        )
                        if match and match.get("url"):
                            step["route"] = match["url"]

                current_status = cls._normalize_step_status(step)
                if current_status == "completed":
                    step["status"] = "completed"
                    step["is_completed"] = True
                    step["progress"] = step.get("target_count", 1)
                    phase_steps_done += 1
                    continue

                st_id_low = str(step.get("id") or "").strip().lower()
                st_url_low = str(step.get("route") or "").strip().rstrip("/").lower()
                st_title_low = str(step.get("title") or "").strip().lower()

                if (
                    (st_id_low and st_id_low in completed_step_ids)
                    or (
                        st_url_low
                        and st_url_low.startswith("http")
                        and st_url_low in completed_urls
                    )
                    or (st_title_low and st_title_low in completed_titles)
                ):
                    step["status"] = "completed"
                    step["is_completed"] = True
                    step["progress"] = step.get("target_count", 1)
                    phase_steps_done += 1
                else:
                    step["status"] = current_status  # "doing" or "pending"
                    step["is_completed"] = False

            total_steps = len(steps)
            all_steps_completed = total_steps > 0 and phase_steps_done >= total_steps

            boss = phase.get("boss_fight") or {}
            b_title = str(boss.get("title", "") or f"Phase {p_num} Exam")
            if "Boss Fight" in b_title or "Transição" in b_title:
                b_title = f"Phase {p_num} Exam"
            boss["title"] = (
                b_title.replace("👑", "")
                .replace("⚔️", "")
                .replace("🏆", "")
                .replace("🔒", "")
                .replace("Boss Fight: ", "")
                .strip()
            )
            boss["description"] = (
                str(
                    boss.get("description", "")
                    or "Custom evaluation based on this student's Learning Trail and level activities."
                )
                .replace("👑", "")
                .replace("⚔️", "")
                .replace("🏆", "")
                .replace("🔒", "")
                .replace("Boss Fight", "Exam")
                .strip()
            )
            boss["route"] = "/exams"

            phase_completed_exam = _match_completed_exam_for_phase(
                str(phase.get("id") or ""),
                boss.get("exam_id"),
            )
            has_generated_exam = bool(boss.get("exam_generated"))
            if active_exam:
                fb_meta = (
                    (active_exam.feedback or {}).get("review_meta", {})
                    if isinstance(active_exam.feedback, dict)
                    else {}
                )
                exam_phase_id = fb_meta.get("phase_id")
                if not exam_phase_id or exam_phase_id == phase.get("id"):
                    has_generated_exam = True
                    boss["exam_id"] = str(active_exam.id)
            elif not active_exam and not phase_completed_exam:
                if boss.get("exam_id"):
                    still_exists = (
                        TrimestralExam.objects.filter(id=boss["exam_id"])
                        .exclude(status="expired")
                        .exists()
                    )
                    if not still_exists:
                        has_generated_exam = False
                        boss["exam_id"] = None
                        boss["is_unlocked"] = False

            boss["exam_generated"] = has_generated_exam

            min_score = float(boss.get("min_score", 7.0))
            min_score_percent = min_score * 10 if min_score <= 10 else min_score

            if (
                all_steps_completed
                and boss.get("exam_generated")
                and boss.get("auto_unlock_on_complete")
            ):
                boss["is_unlocked"] = True

            exam_score = phase_completed_exam.score if phase_completed_exam else None
            exam_passed = bool(
                phase_completed_exam
                and (
                    phase_completed_exam.passed
                    or (exam_score is not None and exam_score >= min_score_percent)
                )
            )
            exam_date = (
                phase_completed_exam.completed_at.isoformat()
                if phase_completed_exam and phase_completed_exam.completed_at
                else None
            )

            if exam_passed and (
                exam_score is not None and exam_score >= min_score_percent
            ):
                boss["exam_generated"] = True
                boss["is_unlocked"] = True
                boss["is_completed"] = True
                boss["score"] = round(
                    exam_score / 10.0 if exam_score > 10 else exam_score, 1
                )
                boss["completed_at"] = exam_date
                phase["status"] = "completed"
            elif phase.get("status") != "completed":
                if all_prior_phases_done:
                    phase["status"] = "active"
                else:
                    phase["status"] = "locked"

            if phase.get("status") == "locked":
                boss["is_unlocked"] = False

            if phase.get("status") == "completed":
                all_prior_phases_done = True
            else:
                all_prior_phases_done = False

            phase["steps_completed_count"] = phase_steps_done
            phase["total_steps_count"] = total_steps
            phase["boss_fight"] = boss

        trail["phases"] = phases
        return trail

    @classmethod
    def _broadcast_full_trail(
        cls, student: User, updated_trail: Dict[str, Any], action: str = "saved"
    ) -> None:
        is_unlocked = bool(updated_trail.get("is_unlocked_for_student", False))
        base_event = {
            "student_id": str(getattr(student, "id", "") or ""),
            "student_username": student.username,
            "student_name": getattr(student, "name", student.username),
            "is_unlocked_for_student": is_unlocked,
            "action": action,
        }
        teacher_event_data = {**base_event, "trail": updated_trail}
        student_event_data = {
            **base_event,
            "trail": updated_trail if is_unlocked else None,
        }

        def _send():
            try:
                notify_teacher(
                    event_type="learning_trail_updated", data=teacher_event_data
                )
                notify_user(
                    user_id=student.username,
                    event_type="learning_trail_updated",
                    data=student_event_data,
                )
                stu_id = getattr(student, "id", None)
                if (
                    stu_id
                    and str(stu_id).strip().lower()
                    != str(student.username).strip().lower()
                ):
                    notify_user(
                        user_id=str(stu_id),
                        event_type="learning_trail_updated",
                        data=student_event_data,
                    )
                notify_teacher(
                    event_type="dashboard_updated",
                    data={
                        "section": "learning_trails",
                        "action": action,
                        "student_username": student.username,
                        "is_unlocked_for_student": is_unlocked,
                    },
                )
            except Exception as err:
                logger.warning(
                    f"[LearningTrail] Error broadcasting learning_trail_updated: {err}"
                )

        try:
            if transaction.get_connection().in_atomic_block:
                transaction.on_commit(_send)
            else:
                _send()
        except Exception:
            _send()

    @classmethod
    def save_student_trail(
        cls,
        teacher_user: User,
        student_username: str,
        trail_data: Dict[str, Any],
        preserve_student_progress: bool = False,
        broadcast_action: str = "saved",
    ) -> Dict[str, Any]:
        """
        Saves a custom learning trail for a specific student and broadcasts live via WebSocket.
        When `preserve_student_progress=True` (teacher editing structure), existing student
        step statuses (`doing`, `completed`) are preserved so the teacher cannot accidentally
        override or complete activities manually.
        """
        student = User.objects.filter(username=student_username).first()
        if not student:
            raise ValueError(f"Student '{student_username}' not found.")

        if not isinstance(trail_data, dict):
            raise ValueError("Trail data must be a valid JSON object.")

        existing_trail = None
        if isinstance(student.weekly_plan, dict):
            existing_trail = student.weekly_plan.get("learning_trail")

        if preserve_student_progress and isinstance(existing_trail, dict):
            existing_step_state: Dict[str, Dict[str, Any]] = {}
            for old_ph in existing_trail.get("phases") or []:
                for old_st in old_ph.get("steps") or []:
                    st_id = str(old_st.get("id") or "")
                    if st_id:
                        existing_step_state[st_id] = {
                            "status": cls._normalize_step_status(old_st),
                            "is_completed": bool(old_st.get("is_completed", False)),
                            "progress": old_st.get("progress", 0),
                            "completed_at": old_st.get("completed_at"),
                            "started_at": old_st.get("started_at"),
                        }
            for ph in trail_data.get("phases") or []:
                for st in ph.get("steps") or []:
                    st_id = str(st.get("id") or "")
                    if st_id in existing_step_state:
                        st.update(existing_step_state[st_id])
                    else:
                        st["status"] = "pending"
                        st["is_completed"] = False
                        st["progress"] = 0
                        st["completed_at"] = None

        if "is_unlocked_for_student" not in trail_data:
            prev_unlocked = (
                bool(existing_trail.get("is_unlocked_for_student", False))
                if isinstance(existing_trail, dict)
                else False
            )
            trail_data["is_unlocked_for_student"] = prev_unlocked

        trail_data.pop("template_id", None)
        trail_data["username"] = student.username
        trail_data["level"] = (getattr(student, "level", "A1") or "A1").upper()
        trail_data["is_teacher_custom"] = True
        trail_data["updated_at"] = django_timezone.now().isoformat()
        trail_data["updated_by"] = getattr(teacher_user, "username", "teacher")

        if not isinstance(student.weekly_plan, dict):
            student.weekly_plan = {}

        if (
            isinstance(existing_trail, dict)
            and existing_trail.get("phases")
            and existing_trail.get("phases") != trail_data.get("phases")
        ):
            import copy

            prev_history = student.weekly_plan.get("learning_trail_history")
            history_list = list(prev_history) if isinstance(prev_history, list) else []
            old_phases = existing_trail.get("phases") or []
            history_list.insert(
                0,
                {
                    "saved_at": existing_trail.get("updated_at") or django_timezone.now().isoformat(),
                    "archived_at": django_timezone.now().isoformat(),
                    "saved_by": existing_trail.get("updated_by") or "teacher",
                    "title": existing_trail.get("title") or "",
                    "phase_count": len(old_phases),
                    "step_count": sum(len(p.get("steps") or []) for p in old_phases if isinstance(p, dict)),
                    "trail": copy.deepcopy(existing_trail),
                },
            )
            student.weekly_plan["learning_trail_history"] = history_list[:5]

        student.weekly_plan["learning_trail"] = trail_data
        student.save(update_fields=["weekly_plan"])

        from django.core.cache import cache
        from shared.cache import bump_cache_version, invalidate_exam_caches

        cache.delete(f"user_trail_{student.username}")
        cache.delete(f"user_trail_{str(student.username).strip().lower()}")
        cache.delete(f"user_goals_{student.username}")
        bump_cache_version("dashboard_students_list_ver")
        invalidate_exam_caches(student.username)

        logger.info(
            f"[LearningTrail] Student trail for {student.username} saved by {teacher_user.username} (action={broadcast_action})."
        )
        updated_trail = cls.get_student_trail(student)
        cls._broadcast_full_trail(student, updated_trail, action=broadcast_action)
        return updated_trail

    @classmethod
    def list_trail_history(cls, student_username: str) -> List[Dict[str, Any]]:
        student = User.objects.filter(username__iexact=student_username).first()
        if not student or not isinstance(student.weekly_plan, dict):
            return []
        raw_hist = student.weekly_plan.get("learning_trail_history")
        if not isinstance(raw_hist, list):
            return []
        summaries: List[Dict[str, Any]] = []
        for idx, entry in enumerate(raw_hist[:5]):
            if not isinstance(entry, dict) or not isinstance(entry.get("trail"), dict):
                continue
            tr = entry["trail"]
            phases = tr.get("phases") or []
            summaries.append(
                {
                    "version_index": idx,
                    "saved_at": entry.get("saved_at"),
                    "archived_at": entry.get("archived_at"),
                    "saved_by": entry.get("saved_by"),
                    "title": entry.get("title") or tr.get("title") or "",
                    "phase_count": len(phases),
                    "step_count": sum(len(p.get("steps") or []) for p in phases if isinstance(p, dict)),
                    "step_titles": [
                        str(s.get("title") or "")
                        for p in phases
                        if isinstance(p, dict)
                        for s in (p.get("steps") or [])
                        if isinstance(s, dict)
                    ][:12],
                }
            )
        return summaries

    @classmethod
    def restore_student_trail(
        cls,
        teacher_user: User,
        student_username: str,
        version_index: int = 0,
    ) -> Dict[str, Any]:
        import copy

        student = User.objects.filter(username__iexact=student_username).first()
        if not student:
            raise ValueError(f"Student '{student_username}' not found.")
        wp = student.weekly_plan if isinstance(student.weekly_plan, dict) else {}
        raw_hist = wp.get("learning_trail_history")
        if not isinstance(raw_hist, list) or not raw_hist:
            raise ValueError("No previous Learning Trail snapshot available to restore.")
        idx = int(version_index or 0)
        if idx < 0 or idx >= len(raw_hist):
            raise ValueError(f"Invalid version_index {idx}. Available snapshots: 0..{len(raw_hist) - 1}.")
        snap = raw_hist[idx]
        if not isinstance(snap, dict) or not isinstance(snap.get("trail"), dict):
            raise ValueError("Selected Learning Trail snapshot is invalid.")
        restored_payload = copy.deepcopy(snap["trail"])
        return cls.save_student_trail(
            teacher_user=teacher_user,
            student_username=student.username,
            trail_data=restored_payload,
            preserve_student_progress=True,
            broadcast_action="restored",
        )

    @classmethod
    def set_trail_access(
        cls, teacher_user: User, student_username: str, is_unlocked: bool
    ) -> Dict[str, Any]:
        """
        Unlocks or locks the Learning Trail page for a specific student.
        Broadcasts immediately via WebSocket so the student's page updates in real time.
        """
        student = User.objects.filter(username=student_username).first()
        if not student:
            raise ValueError(f"Student '{student_username}' not found.")

        trail = cls.get_student_trail(student)
        trail["is_unlocked_for_student"] = bool(is_unlocked)
        updated = cls.save_student_trail(
            teacher_user,
            student.username,
            trail,
            preserve_student_progress=True,
            broadcast_action="access_updated",
        )
        return updated

    @classmethod
    def clone_trail_to_students(
        cls,
        teacher_user: User,
        source_username: str,
        target_usernames: List[str],
        selected_phase_ids: Optional[List[str]] = None,
        selected_step_ids: Optional[List[str]] = None,
        mode: str = "replace",
        source_trail_data: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Clones selected phases and steps from one student's trail to one or more target students.
        """
        if not target_usernames:
            raise ValueError(
                "Please select at least one target student to clone the trail to."
            )

        if source_trail_data and isinstance(source_trail_data, dict):
            base_trail = copy.deepcopy(source_trail_data)
        else:
            source_student = User.objects.filter(username=source_username).first()
            if not source_student:
                raise ValueError(f"Source student '{source_username}' not found.")
            base_trail = copy.deepcopy(cls.get_student_trail(source_student))

        raw_phases = base_trail.get("phases") or []
        if not raw_phases:
            raise ValueError("The source trail has no phases or activities to clone.")

        phase_id_set = (
            set(selected_phase_ids) if selected_phase_ids is not None else None
        )
        step_id_set = set(selected_step_ids) if selected_step_ids is not None else None

        filtered_phases: List[Dict[str, Any]] = []
        for ph in raw_phases:
            ph_id = str(ph.get("id") or "")
            if phase_id_set is not None and ph_id not in phase_id_set:
                continue

            ph_copy = copy.deepcopy(ph)
            raw_steps = ph_copy.get("steps") or []
            if step_id_set is not None:
                kept_steps = [
                    st for st in raw_steps if str(st.get("id") or "") in step_id_set
                ]
            else:
                kept_steps = raw_steps

            if step_id_set is not None and len(raw_steps) > 0 and len(kept_steps) == 0:
                continue

            ph_copy["steps"] = kept_steps
            filtered_phases.append(ph_copy)

        if not filtered_phases:
            raise ValueError("No phases or activities were selected to clone.")

        clean_mode = (mode or "replace").strip().lower()
        cloned_usernames: List[str] = []
        last_saved_trail: Optional[Dict[str, Any]] = None

        target_users_map = {
            u.username: u for u in User.objects.filter(username__in=target_usernames)
        }

        for target_uname in target_usernames:
            target_student = target_users_map.get(target_uname)
            if not target_student:
                continue

            target_level = (getattr(target_student, "level", "A1") or "A1").upper()
            target_name = getattr(target_student, "name", "") or target_student.username
            existing_full = copy.deepcopy(cls.get_student_trail(target_student))
            preserve_unlocked = bool(
                existing_full.get("is_unlocked_for_student", False)
            )

            if clean_mode == "append":
                target_phases = list(existing_full.get("phases") or [])
            else:
                target_phases = []

            for ph_template in filtered_phases:
                new_p_num = len(target_phases) + 1
                new_phase_id = f"phase-{new_p_num}-{uuid.uuid4().hex[:6]}"
                new_steps: List[Dict[str, Any]] = []

                for st_idx, st in enumerate(ph_template.get("steps") or [], start=1):
                    new_steps.append(
                        {
                            "id": f"step-{new_p_num}-{st_idx}-{uuid.uuid4().hex[:5]}",
                            "category": st.get("category") or "grammar",
                            "title": st.get("title") or "Activity",
                            "description": st.get("description") or "",
                            "route": st.get("route") or "/activities?tab=grammar",
                            "target_count": int(st.get("target_count") or 1),
                            "progress": 0,
                            "status": "pending",
                            "is_completed": False,
                            "completed_at": None,
                        }
                    )

                orig_boss = ph_template.get("boss_fight") or {}
                target_phases.append(
                    {
                        "id": new_phase_id,
                        "number": new_p_num,
                        "title": ph_template.get("title")
                        or f"Learning Module {new_p_num}",
                        "description": ph_template.get("description") or "",
                        "duration_days": int(ph_template.get("duration_days") or 30),
                        "status": "active" if new_p_num == 1 else "locked",
                        "steps": new_steps,
                        "boss_fight": {
                            "id": f"boss-p{new_p_num}-{uuid.uuid4().hex[:4]}",
                            "title": f"Phase {new_p_num} Exam",
                            "description": orig_boss.get("description")
                            or "Custom evaluation based on this student's Learning Trail and level activities.",
                            "min_score": float(orig_boss.get("min_score") or 7.0),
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

            new_trail_payload = {
                "trail_id": existing_full.get("trail_id")
                or f"trail-{target_student.username}-{uuid.uuid4().hex[:6]}",
                "username": target_student.username,
                "level": target_level,
                "title": (
                    base_trail.get("title")
                    if clean_mode == "replace"
                    and base_trail.get("title")
                    and source_username not in str(base_trail.get("title"))
                    else f"{target_name}'s Learning Trail ({target_level})"
                ),
                "teacher_notes": base_trail.get("teacher_notes")
                or existing_full.get("teacher_notes")
                or "",
                "is_teacher_custom": True,
                "is_unlocked_for_student": preserve_unlocked,
                "cloned_from": source_username,
                "phases": target_phases,
            }

            last_saved_trail = cls.save_student_trail(
                teacher_user, target_student.username, new_trail_payload
            )
            cloned_usernames.append(target_student.username)

        return {
            "success": True,
            "source_username": source_username,
            "cloned_to": cloned_usernames,
            "cloned_count": len(cloned_usernames),
            "last_trail": last_saved_trail,
        }

    @classmethod
    def generate_phase_exam(
        cls,
        teacher_user: User,
        student_username: str,
        phase_id: Optional[str] = None,
        num_questions: int = 10,
    ) -> Dict[str, Any]:
        """
        Generates the student's exam based on the Learning Trail + completed level activities.
        """
        student = User.objects.filter(username=student_username).first()
        if not student:
            raise ValueError(f"Student '{student_username}' not found.")

        trail = cls.get_student_trail(student)
        phases = trail.get("phases") or []
        if not phases:
            raise ValueError(
                "Please add at least one phase with activities before generating the exam."
            )

        target_phase = None
        if phase_id:
            target_phase = next((p for p in phases if p.get("id") == phase_id), None)
        if not target_phase:
            target_phase = next(
                (p for p in phases if p.get("status") == "active"), phases[0]
            )

        if not (target_phase.get("steps") or []):
            raise ValueError(
                "Please add activities to this phase before generating the exam."
            )

        from apps.activities.exams.admin_review import AdminExamReviewService

        exam_detail = AdminExamReviewService.generate_student_exam(
            username=student.username,
            num_questions=num_questions,
            phase_id=target_phase.get("id"),
        )
        active_exam = exam_detail.get("active_exam") or {}

        boss = target_phase.get("boss_fight") or {}
        boss["exam_generated"] = True
        boss["exam_id"] = active_exam.get("id")
        boss["generated_at"] = django_timezone.now().isoformat()
        target_phase["boss_fight"] = boss

        updated_trail = cls.save_student_trail(teacher_user, student.username, trail)
        return {
            "success": True,
            "trail": updated_trail,
            "exam": active_exam,
            "student_detail": exam_detail,
        }

    @classmethod
    def apply_template_to_student(
        cls, teacher_user: User, student_username: str, template_level: str
    ) -> Dict[str, Any]:
        student = User.objects.filter(username=student_username).first()
        if not student:
            raise ValueError(f"Student '{student_username}' not found.")
        empty_trail = cls.create_empty_trail(student)
        empty_trail["level"] = (template_level or student.level or "A1").upper()
        return cls.save_student_trail(teacher_user, student_username, empty_trail)

    @classmethod
    def set_step_status(
        cls,
        student: User,
        phase_id: str,
        step_id: str,
        status: str,
        *,
        skip_submission_sync: bool = False,
    ) -> Dict[str, Any]:
        """
        Student-only live progress update (`pending`, `doing`, or `completed`).
        Updates trail progress, awards XP/Streak upon completion, and broadcasts
        real-time status changes via WebSocket to the teacher dashboard and student.
        """
        clean_status = str(status or "pending").strip().lower()
        if clean_status not in VALID_STEP_STATUSES:
            raise ValueError(
                "Invalid step status. Must be 'pending', 'doing', or 'completed'."
            )

        trail = cls.get_student_trail(student)
        phases = trail.get("phases", [])

        target_found = False
        target_step: Optional[Dict[str, Any]] = None
        target_phase: Optional[Dict[str, Any]] = None
        previous_status = "pending"

        for phase in phases:
            if phase.get("id") == phase_id or not phase_id:
                for step in phase.get("steps", []):
                    if step.get("id") == step_id:
                        previous_status = cls._normalize_step_status(step)
                        step["status"] = clean_status
                        step["is_completed"] = clean_status == "completed"
                        step["progress"] = (
                            step.get("target_count", 1)
                            if clean_status == "completed"
                            else 0
                        )
                        if clean_status == "doing":
                            step["started_at"] = django_timezone.now().isoformat()
                        elif clean_status == "completed":
                            step["completed_at"] = django_timezone.now().isoformat()
                        else:
                            step["completed_at"] = None

                        target_found = True
                        target_step = step
                        target_phase = phase
                        break
            if target_found:
                break

        if not target_found or not target_step:
            raise ValueError(f"Step '{step_id}' not found in the learning trail.")

        if (
            clean_status == "completed"
            and previous_status != "completed"
            and not skip_submission_sync
        ):
            try:
                from apps.activities.services import SubmissionService

                SubmissionService.submit_activity(
                    student,
                    {
                        "activity_id": target_step.get("id"),
                        "activity_type": target_step.get("category", "exercise"),
                        "score": 100,
                        "metadata": {
                            "id": target_step.get("id"),
                            "activity_id": target_step.get("id"),
                            "title": target_step.get("title"),
                            "category": target_step.get("category"),
                            "url": target_step.get("route"),
                            "route": target_step.get("route"),
                            "points_awarded": 25,
                            "from_learning_trail": True,
                        },
                    },
                )
            except Exception as e:
                logger.warning(
                    f"[LearningTrail] Warning syncing submission via set_step_status: {e}"
                )

        saved_trail = cls.save_student_trail(student, student.username, trail)

        try:
            student.refresh_from_db(fields=["streak_data", "xp_data"])
        except Exception:
            pass
        streak_count = getattr(student, "streak_count", 0) or 0
        total_xp = getattr(student, "total_xp", 0) or 0

        phase_steps = target_phase.get("steps", []) if target_phase else []
        completed_count = sum(
            1 for s in phase_steps if cls._normalize_step_status(s) == "completed"
        )
        doing_count = sum(
            1 for s in phase_steps if cls._normalize_step_status(s) == "doing"
        )
        total_steps = len(phase_steps)
        boss = target_phase.get("boss_fight", {}) if target_phase else {}

        event_data = {
            "student_id": str(getattr(student, "id", "") or ""),
            "student_username": student.username,
            "student_name": getattr(student, "name", student.username),
            "phase_id": phase_id or (target_phase.get("id") if target_phase else ""),
            "step_id": step_id,
            "step_title": target_step.get("title", ""),
            "status": clean_status,
            "is_completed": clean_status == "completed",
            "progress": target_step.get(
                "progress", 1 if clean_status == "completed" else 0
            ),
            "completed_count": completed_count,
            "doing_count": doing_count,
            "total_steps": total_steps,
            "boss_unlocked": bool(boss.get("is_unlocked")),
            "current_streak": streak_count,
            "total_xp": total_xp,
        }

        def broadcast_step_update():
            try:
                notify_teacher(
                    event_type="learning_trail_step_updated", data=event_data
                )
                notify_user(
                    user_id=student.username,
                    event_type="learning_trail_step_updated",
                    data=event_data,
                )
            except Exception as err:
                logger.warning(
                    f"[LearningTrail] Error broadcasting step status WS event: {err}"
                )

        try:
            if transaction.get_connection().in_atomic_block:
                transaction.on_commit(broadcast_step_update)
            else:
                broadcast_step_update()
        except Exception:
            broadcast_step_update()

        return saved_trail

    @classmethod
    def toggle_step(
        cls,
        user: User,
        student_username: str,
        phase_id: str,
        step_id: str,
        is_completed: Optional[bool] = None,
        status: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Updates a step's status on behalf of the student themselves.
        """
        student = User.objects.filter(username=student_username).first()
        if not student:
            raise ValueError("Student not found.")

        from shared.app_config import is_staff_user

        if not is_staff_user(user) and not cls.is_trail_unlocked_for_student(student):
            raise ValueError("Learning Trail is not unlocked yet.")

        if status:
            target_status = status
        elif is_completed is not None:
            target_status = "completed" if is_completed else "pending"
        else:
            trail = cls.get_student_trail(student)
            curr = "pending"
            for ph in trail.get("phases") or []:
                for st in ph.get("steps") or []:
                    if st.get("id") == step_id:
                        curr = cls._normalize_step_status(st)
                        break
            target_status = "pending" if curr == "completed" else "completed"

        return cls.set_step_status(
            student=student,
            phase_id=phase_id,
            step_id=step_id,
            status=target_status,
        )

    @classmethod
    def sync_activity_completion_to_trail(
        cls, student: User, activity_meta: Dict[str, Any]
    ) -> None:
        """
        Called when a student completes any activity in the platform.
        If that activity matches a step in the student's Learning Trail, marks that step
        as 'completed' and broadcasts a live WebSocket update to the teacher dashboard.
        """
        if not student or not isinstance(student.weekly_plan, dict):
            return
        trail = student.weekly_plan.get("learning_trail")
        if not isinstance(trail, dict) or not trail.get("phases"):
            return

        meta = activity_meta or {}
        if meta.get("from_learning_trail"):
            return

        m_id = str(meta.get("id") or meta.get("activity_id") or "").strip().lower()
        m_url = (
            str(meta.get("url") or meta.get("route") or "").strip().rstrip("/").lower()
        )
        m_title = str(meta.get("title") or "").strip().lower()

        if not (m_id or m_url or m_title):
            return

        for ph in trail.get("phases") or []:
            for st in ph.get("steps") or []:
                if cls._normalize_step_status(st) == "completed":
                    continue
                st_id = str(st.get("id") or "").strip().lower()
                st_url = str(st.get("route") or "").strip().rstrip("/").lower()
                st_title = str(st.get("title") or "").strip().lower()

                matched = (
                    (m_id and m_id == st_id)
                    or (m_url and m_url.startswith("http") and m_url == st_url)
                    or (m_title and m_title == st_title)
                )
                if matched:
                    try:
                        cls.set_step_status(
                            student=student,
                            phase_id=str(ph.get("id") or ""),
                            step_id=str(st.get("id") or ""),
                            status="completed",
                            skip_submission_sync=True,
                        )
                    except Exception as err:
                        logger.debug(f"[LearningTrail] Auto-sync step failed: {err}")
                    return

    @classmethod
    def unlock_boss(
        cls, teacher_user: User, student_username: str, phase_id: str
    ) -> Dict[str, Any]:
        """
        Unlocks the Phase Exam for the student.
        If the exam has not been generated yet, generates it automatically first.
        """
        student = User.objects.filter(username=student_username).first()
        if not student:
            raise ValueError("Student not found.")

        trail = cls.get_student_trail(student)
        phases = trail.get("phases", [])

        target_phase = next((p for p in phases if p.get("id") == phase_id), None)
        if not target_phase and phases:
            target_phase = phases[0]

        if target_phase:
            boss = target_phase.get("boss_fight") or {}
            if not boss.get("exam_generated"):
                from apps.activities.exams.admin_review import AdminExamReviewService

                exam_detail = AdminExamReviewService.generate_student_exam(
                    username=student.username,
                    num_questions=10,
                    phase_id=target_phase.get("id"),
                )
                active_exam = exam_detail.get("active_exam") or {}
                boss["exam_generated"] = True
                boss["exam_id"] = active_exam.get("id")
                boss["generated_at"] = django_timezone.now().isoformat()

            boss["is_unlocked"] = True
            target_phase["boss_fight"] = boss

        updated = cls.save_student_trail(
            teacher_user, student_username, trail, preserve_student_progress=True
        )
        try:
            notify_user(
                user_id=student.username,
                event_type="exam_updated",
                data={
                    "action": "exam_unlocked",
                    "student_username": student.username,
                    "phase_id": phase_id,
                },
            )
            notify_teacher(
                event_type="exam_updated",
                data={
                    "action": "exam_unlocked",
                    "student_username": student.username,
                    "phase_id": phase_id,
                },
            )
        except Exception:
            pass
        return updated

    @classmethod
    def reset_student_trail(
        cls, teacher_user: User, student_username: str
    ) -> Dict[str, Any]:
        """
        Clears the student's trail phases while preserving their unlock access preference.
        """
        student = User.objects.filter(username=student_username).first()
        if not student:
            raise ValueError("Student not found.")

        prev_unlocked = cls.is_trail_unlocked_for_student(student)
        empty_trail = cls.create_empty_trail(student)
        empty_trail["is_unlocked_for_student"] = prev_unlocked
        return cls.save_student_trail(
            teacher_user,
            student_username,
            empty_trail,
            broadcast_action="reset",
        )
