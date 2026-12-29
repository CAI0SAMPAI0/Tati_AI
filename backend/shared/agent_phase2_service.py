from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

import httpx
from django.contrib.auth import get_user_model
from django.db.models import Q
from django.utils import timezone as dj_timezone

logger = logging.getLogger(__name__)

SAO_PAULO_TZ = ZoneInfo("America/Sao_Paulo")


def _resolve_owner_profile(user) -> str:
    try:
        from shared.hermes_service import HermesAgentService

        return HermesAgentService._resolve_profile_name(user)
    except Exception:
        role = str(getattr(user, "role", "") or "").lower().strip()
        if role in ("programador", "programmer", "admin") or bool(
            getattr(user, "is_programmer", False)
        ):
            return "programador"
        return "tatiana"


def _find_student(identifier: str):
    User = get_user_model()
    raw = (identifier or "").strip()
    if not raw:
        return None
    clean = raw.lstrip("@").strip()
    user = (
        User.objects.filter(username__iexact=clean).first()
        or User.objects.filter(email__iexact=clean).first()
        or User.objects.filter(name__iexact=clean).first()
        or User.objects.filter(name__icontains=clean).order_by("username").first()
        or User.objects.filter(username__icontains=clean).order_by("username").first()
    )
    return user


def _notify_staff_realtime(
    user, action: str, extra: Optional[Dict[str, Any]] = None
) -> None:
    try:
        from apps.notifications.realtime.websocket import notify_user

        payload = {"section": "agent", "action": action}
        if extra:
            payload.update(extra)
        notify_user(getattr(user, "username", ""), "dashboard_updated", payload)
    except Exception:
        pass


class AgentApprovalInboxService:
    @classmethod
    def serialize(cls, item) -> Dict[str, Any]:
        return {
            "id": str(item.id),
            "owner_profile": item.owner_profile,
            "item_type": item.item_type,
            "item_type_label": item.get_item_type_display(),
            "status": item.status,
            "status_label": item.get_status_display(),
            "student_username": item.student_username or "",
            "title": item.title,
            "summary": item.summary or "",
            "payload": item.payload if isinstance(item.payload, dict) else {},
            "result_info": (
                item.result_info if isinstance(item.result_info, dict) else {}
            ),
            "dashboard_url": item.dashboard_url or "",
            "created_by_source": item.created_by_source or "agent_chat",
            "reviewed_by": item.reviewed_by or "",
            "reviewed_at": item.reviewed_at.isoformat() if item.reviewed_at else None,
            "created_at": item.created_at.isoformat() if item.created_at else None,
            "updated_at": item.updated_at.isoformat() if item.updated_at else None,
        }

    @classmethod
    def queue_item(
        cls,
        staff_user,
        *,
        item_type: str,
        title: str,
        summary: str = "",
        student_username: str = "",
        payload: Optional[Dict[str, Any]] = None,
        dashboard_url: str = "",
        created_by_source: str = "agent_chat",
    ) -> Dict[str, Any]:
        from apps.dashboard.models import (
            AgentApprovalItem,
            AgentApprovalItemType,
            AgentApprovalStatus,
        )

        valid_types = {c[0] for c in AgentApprovalItemType.choices}
        norm_type = (
            item_type
            if item_type in valid_types
            else AgentApprovalItemType.LEARNING_TRAIL
        )
        owner_profile = _resolve_owner_profile(staff_user)

        item = AgentApprovalItem.objects.create(
            owner_profile=owner_profile,
            item_type=norm_type,
            status=AgentApprovalStatus.PENDING,
            student_username=(student_username or "").strip(),
            title=(title or "Item para revisão").strip()[:255],
            summary=(summary or "").strip(),
            payload=dict(payload) if isinstance(payload, dict) else {},
            dashboard_url=(dashboard_url or "").strip()[:500],
            created_by_source=(created_by_source or "agent_chat").strip()[:64],
        )
        _notify_staff_realtime(
            staff_user,
            "approval_queued",
            {"item_id": str(item.id), "item_type": norm_type},
        )
        return {"ok": True, "item": cls.serialize(item)}

    @classmethod
    def list_items(
        cls,
        staff_user,
        *,
        status: Optional[str] = None,
        item_type: Optional[str] = None,
        student_username: Optional[str] = None,
        limit: int = 50,
    ) -> Dict[str, Any]:
        from apps.dashboard.models import AgentApprovalItem, AgentApprovalStatus

        owner_profile = _resolve_owner_profile(staff_user)
        qs = AgentApprovalItem.objects.filter(owner_profile=owner_profile)
        pending_count = qs.filter(status=AgentApprovalStatus.PENDING).count()

        if status and status != "all":
            qs = qs.filter(status=status)
        if item_type and item_type != "all":
            qs = qs.filter(item_type=item_type)
        if student_username:
            qs = qs.filter(student_username__icontains=student_username.strip())

        safe_limit = max(1, min(int(limit or 50), 150))
        items = [cls.serialize(i) for i in qs.order_by("-created_at")[:safe_limit]]
        return {
            "ok": True,
            "owner_profile": owner_profile,
            "pending_count": pending_count,
            "count": len(items),
            "items": items,
        }

    @classmethod
    def update_item(
        cls,
        staff_user,
        item_id: str,
        *,
        title: Optional[str] = None,
        summary: Optional[str] = None,
        payload: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        from apps.dashboard.models import AgentApprovalItem

        owner_profile = _resolve_owner_profile(staff_user)
        item = AgentApprovalItem.objects.filter(
            id=item_id, owner_profile=owner_profile
        ).first()
        if not item:
            raise LookupError("Item de aprovação não encontrado.")

        fields = ["updated_at"]
        if title is not None and title.strip():
            item.title = title.strip()[:255]
            fields.append("title")
        if summary is not None:
            item.summary = summary.strip()
            fields.append("summary")
        if isinstance(payload, dict):
            merged = dict(item.payload or {})
            merged.update(payload)
            item.payload = merged
            fields.append("payload")
        item.save(update_fields=fields)
        _notify_staff_realtime(
            staff_user, "approval_updated", {"item_id": str(item.id)}
        )
        return {"ok": True, "item": cls.serialize(item)}

    @classmethod
    def reject_item(cls, staff_user, item_id: str, reason: str = "") -> Dict[str, Any]:
        from apps.dashboard.models import AgentApprovalItem, AgentApprovalStatus

        owner_profile = _resolve_owner_profile(staff_user)
        item = AgentApprovalItem.objects.filter(
            id=item_id, owner_profile=owner_profile
        ).first()
        if not item:
            raise LookupError("Item de aprovação não encontrado.")

        item.status = AgentApprovalStatus.REJECTED
        item.reviewed_by = getattr(staff_user, "username", "")
        item.reviewed_at = dj_timezone.now()
        result_info = dict(item.result_info or {})
        if reason:
            result_info["rejection_reason"] = reason.strip()
        item.result_info = result_info
        item.save(
            update_fields=[
                "status",
                "reviewed_by",
                "reviewed_at",
                "result_info",
                "updated_at",
            ]
        )
        _notify_staff_realtime(
            staff_user, "approval_rejected", {"item_id": str(item.id)}
        )
        return {"ok": True, "item": cls.serialize(item)}

    @classmethod
    def approve_item(
        cls,
        staff_user,
        item_id: str,
        overrides: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        from apps.dashboard.models import (
            AgentApprovalItem,
            AgentApprovalItemType,
            AgentApprovalStatus,
        )
        from shared.hermes_tati_tools import HermesTatiToolExecutor

        owner_profile = _resolve_owner_profile(staff_user)
        item = AgentApprovalItem.objects.filter(
            id=item_id, owner_profile=owner_profile
        ).first()
        if not item:
            raise LookupError("Item de aprovação não encontrado.")

        payload = dict(item.payload or {})
        if isinstance(overrides, dict):
            payload.update(overrides)
            item.payload = payload

        exec_result: Dict[str, Any] = {"ok": True, "note": "Aprovado."}

        try:
            if item.item_type == AgentApprovalItemType.LEARNING_TRAIL:
                username = (
                    payload.get("username") or item.student_username or ""
                ).strip()
                unlock_on_approve = bool(payload.get("unlock_on_approve", True))
                if payload.get("phases"):
                    exec_result = HermesTatiToolExecutor.execute(
                        user=staff_user,
                        action_obj={
                            "action": "tati_propose_learning_trail",
                            "username": username or None,
                            "level": payload.get("level"),
                            "levels": payload.get("levels"),
                            "title": payload.get("title") or item.title,
                            "teacher_notes": payload.get("teacher_notes")
                            or item.summary,
                            "phases": payload.get("phases"),
                            "is_unlocked_for_student": unlock_on_approve,
                        },
                    )
                elif username:
                    exec_result = HermesTatiToolExecutor.execute(
                        user=staff_user,
                        action_obj={
                            "action": "tati_toggle_student_trail_lock",
                            "username": username,
                            "is_unlocked_for_student": unlock_on_approve,
                        },
                    )

            elif item.item_type == AgentApprovalItemType.STUDENT_GOALS:
                username = (
                    payload.get("username") or item.student_username or ""
                ).strip()
                exec_result = StudentGoalsService.set_student_goals(
                    staff_user=staff_user,
                    username=username,
                    macro_objective=payload.get("macro_objective"),
                    target_date=payload.get("target_date"),
                    weekly_sessions_target=payload.get("weekly_sessions_target"),
                    weekly_minutes_target=payload.get("weekly_minutes_target"),
                    focus_skills=payload.get("focus_skills"),
                    study_goals=payload.get("study_goals"),
                    custom_prompt=payload.get("custom_prompt"),
                    teacher_notes=payload.get("teacher_notes"),
                )

            elif item.item_type == AgentApprovalItemType.FLASHCARD_DECK:
                deck_id = payload.get("deck_id")
                title = payload.get("title") or item.title
                if deck_id:
                    exec_result = HermesTatiToolExecutor.execute(
                        user=staff_user,
                        action_obj={
                            "action": "tati_publish_material",
                            "type": "flashcard_deck",
                            "deck_id": str(deck_id),
                            "title": title,
                            "is_published": True,
                        },
                    )
                else:
                    exec_result = HermesTatiToolExecutor.execute(
                        user=staff_user,
                        action_obj={
                            "action": "create_flashcard_deck",
                            "title": title,
                            "levels": payload.get("levels")
                            or ([payload["level"]] if payload.get("level") else ["B1"]),
                            "description": payload.get("description") or item.summary,
                            "cards": payload.get("cards") or [],
                            "is_published": True,
                            "generate_images": bool(
                                payload.get("generate_images", True)
                            ),
                        },
                    )

            elif item.item_type == AgentApprovalItemType.SIMULATION:
                sim_id = payload.get("simulation_id") or payload.get("id")
                title = payload.get("name") or payload.get("title") or item.title
                if sim_id:
                    exec_result = HermesTatiToolExecutor.execute(
                        user=staff_user,
                        action_obj={
                            "action": "tati_publish_material",
                            "type": "simulation",
                            "id": str(sim_id),
                            "title": title,
                            "is_published": True,
                        },
                    )
                else:
                    exec_result = HermesTatiToolExecutor.execute(
                        user=staff_user,
                        action_obj={
                            "action": "tati_create_simulation",
                            "name": title,
                            "description": payload.get("description") or item.summary,
                            "level": payload.get("level"),
                            "levels": payload.get("levels"),
                            "system_prompt": payload.get("system_prompt") or "",
                            "initial_message": payload.get("initial_message") or "",
                            "emoji": payload.get("emoji") or "💬",
                            "is_published": True,
                        },
                    )

            elif item.item_type == AgentApprovalItemType.STUDENT_MESSAGE:
                username = (
                    payload.get("username") or item.student_username or ""
                ).strip()
                channels = payload.get("channels") or ["email", "in_app"]
                exec_result = HermesTatiToolExecutor.execute(
                    user=staff_user,
                    action_obj={
                        "action": "tati_send_student_message",
                        "username": username,
                        "title": payload.get("subject")
                        or payload.get("title")
                        or item.title,
                        "body": payload.get("body") or item.summary,
                        "channels": channels,
                        "url": payload.get("url") or "/activities",
                        "action_label": payload.get("action_label")
                        or "Acessar Taty's English Class",
                        "category": payload.get("category") or "nudge",
                    },
                )

            elif item.item_type == AgentApprovalItemType.FEEDBACK_REPLY:
                exec_result = HermesTatiToolExecutor.execute(
                    user=staff_user,
                    action_obj={
                        "action": "tati_reply_feedback",
                        "feedback_id": str(payload.get("feedback_id") or ""),
                        "reply": payload.get("reply") or item.summary,
                        "status": payload.get("status") or "resolved",
                    },
                )

            elif item.item_type == AgentApprovalItemType.POST_CLASS_BUNDLE:
                exec_result = cls._execute_post_class_bundle(staff_user, item, payload)

            elif item.item_type in (
                AgentApprovalItemType.EXAM,
                AgentApprovalItemType.CEFR_REVIEW,
            ):
                exec_result = {
                    "ok": True,
                    "note": "Marcado como aprovado na Inbox. Revise/libere na aba correspondente se necessário.",
                }

        except Exception as exc:
            logger.exception("[ApprovalInbox] Failed approving item %s", item.id)
            exec_result = {"ok": False, "error": str(exc)}

        if exec_result.get("ok"):
            item.status = AgentApprovalStatus.APPROVED
        else:
            item.status = AgentApprovalStatus.FAILED

        item.reviewed_by = getattr(staff_user, "username", "")
        item.reviewed_at = dj_timezone.now()
        item.result_info = exec_result
        item.save(
            update_fields=[
                "status",
                "payload",
                "result_info",
                "reviewed_by",
                "reviewed_at",
                "updated_at",
            ]
        )
        _notify_staff_realtime(
            staff_user,
            "approval_approved",
            {"item_id": str(item.id), "ok": bool(exec_result.get("ok"))},
        )
        return {
            "ok": bool(exec_result.get("ok")),
            "item": cls.serialize(item),
            "execution": exec_result,
        }

    @classmethod
    def _execute_post_class_bundle(
        cls, staff_user, item, payload: Dict[str, Any]
    ) -> Dict[str, Any]:
        from shared.hermes_tati_tools import HermesTatiToolExecutor

        username = (payload.get("username") or item.student_username or "").strip()
        steps_result: Dict[str, Any] = {}
        any_error = False

        # 1) Apply updated notes / goals if requested
        goals_block = payload.get("goals_update")
        if (
            isinstance(goals_block, dict)
            and goals_block.get("enabled", True)
            and username
        ):
            res = StudentGoalsService.set_student_goals(
                staff_user=staff_user,
                username=username,
                macro_objective=goals_block.get("macro_objective"),
                target_date=goals_block.get("target_date"),
                weekly_sessions_target=goals_block.get("weekly_sessions_target"),
                weekly_minutes_target=goals_block.get("weekly_minutes_target"),
                focus_skills=goals_block.get("focus_skills"),
                study_goals=goals_block.get("study_goals"),
                custom_prompt=goals_block.get("custom_prompt"),
                teacher_notes=goals_block.get("teacher_notes"),
            )
            steps_result["goals_update"] = res
            if not res.get("ok"):
                any_error = True

        # 2) Publish pre-created draft flashcard deck if present
        deck_block = payload.get("flashcard_deck")
        if isinstance(deck_block, dict) and deck_block.get("enabled", True):
            deck_id = deck_block.get("deck_id")
            if deck_id:
                res = HermesTatiToolExecutor.execute(
                    user=staff_user,
                    action_obj={
                        "action": "tati_publish_material",
                        "type": "flashcard_deck",
                        "deck_id": str(deck_id),
                        "title": deck_block.get("title"),
                        "is_published": True,
                    },
                )
                steps_result["flashcard_deck"] = res
                if not res.get("ok"):
                    any_error = True

        # 3) Publish pre-created draft simulation if present
        sim_block = payload.get("simulation")
        if isinstance(sim_block, dict) and sim_block.get("enabled", True):
            sim_id = sim_block.get("simulation_id") or sim_block.get("id")
            if sim_id:
                res = HermesTatiToolExecutor.execute(
                    user=staff_user,
                    action_obj={
                        "action": "tati_publish_material",
                        "type": "simulation",
                        "id": str(sim_id),
                        "title": sim_block.get("title"),
                        "is_published": True,
                    },
                )
                steps_result["simulation"] = res
                if not res.get("ok"):
                    any_error = True

        # 4) Send drafted follow-up student message if enabled
        msg_block = payload.get("student_message")
        if isinstance(msg_block, dict) and msg_block.get("enabled", True) and username:
            body = (msg_block.get("body") or "").strip()
            if body:
                res = HermesTatiToolExecutor.execute(
                    user=staff_user,
                    action_obj={
                        "action": "tati_send_student_message",
                        "username": username,
                        "title": (
                            msg_block.get("subject")
                            or msg_block.get("title")
                            or "Resumo da nossa aula ✨"
                        ).strip(),
                        "body": body,
                        "channels": msg_block.get("channels") or ["email", "in_app"],
                        "url": msg_block.get("url") or "/activities",
                        "action_label": msg_block.get("action_label")
                        or "Praticar no Taty's English Class",
                        "category": "post_class",
                    },
                )
                steps_result["student_message"] = res
                if not res.get("ok"):
                    any_error = True

        return {
            "ok": not any_error,
            "username": username,
            "steps": steps_result,
        }


class StudentGoalsService:
    @classmethod
    def get_student_goals(cls, username: str) -> Dict[str, Any]:
        student = _find_student(username)
        if not student:
            return {"ok": False, "error": f"Aluno '{username}' não encontrado."}

        prof = (
            student.profile
            if isinstance(getattr(student, "profile", None), dict)
            else {}
        )
        sg = (
            prof.get("structured_goals")
            if isinstance(prof.get("structured_goals"), dict)
            else {}
        )
        study_goals = (
            prof.get("study_goals") if isinstance(prof.get("study_goals"), list) else []
        )

        return {
            "ok": True,
            "username": student.username,
            "name": student.name or student.username,
            "level": getattr(student, "level", "A1") or "A1",
            "goals": {
                "macro_objective": sg.get("macro_objective")
                or getattr(student, "focus", "")
                or "",
                "target_date": sg.get("target_date") or "",
                "weekly_sessions_target": int(sg.get("weekly_sessions_target") or 3),
                "weekly_minutes_target": int(sg.get("weekly_minutes_target") or 60),
                "focus_skills": (
                    sg.get("focus_skills")
                    if isinstance(sg.get("focus_skills"), list)
                    else []
                ),
                "study_goals": study_goals,
                "custom_prompt": prof.get("custom_prompt") or "",
                "teacher_notes": sg.get("teacher_notes") or "",
                "updated_at": sg.get("updated_at"),
                "updated_by": sg.get("updated_by") or "",
            },
        }

    @classmethod
    def set_student_goals(
        cls,
        *,
        staff_user=None,
        username: str,
        macro_objective: Optional[str] = None,
        target_date: Optional[str] = None,
        weekly_sessions_target: Optional[int] = None,
        weekly_minutes_target: Optional[int] = None,
        focus_skills: Optional[List[str]] = None,
        study_goals: Optional[List[str]] = None,
        custom_prompt: Optional[str] = None,
        teacher_notes: Optional[str] = None,
    ) -> Dict[str, Any]:
        student = _find_student(username)
        if not student:
            return {"ok": False, "error": f"Aluno '{username}' não encontrado."}

        prof = (
            dict(student.profile)
            if isinstance(getattr(student, "profile", None), dict)
            else {}
        )
        sg = (
            dict(prof.get("structured_goals") or {})
            if isinstance(prof.get("structured_goals"), dict)
            else {}
        )

        if macro_objective is not None:
            sg["macro_objective"] = str(macro_objective).strip()[:300]
        if target_date is not None:
            sg["target_date"] = str(target_date).strip()[:32]
        if weekly_sessions_target is not None:
            sg["weekly_sessions_target"] = max(1, min(int(weekly_sessions_target), 14))
        if weekly_minutes_target is not None:
            sg["weekly_minutes_target"] = max(10, min(int(weekly_minutes_target), 1200))
        if focus_skills is not None:
            sg["focus_skills"] = [
                str(s).strip() for s in focus_skills if str(s).strip()
            ][:10]
        if teacher_notes is not None:
            sg["teacher_notes"] = str(teacher_notes).strip()[:2000]

        sg["updated_at"] = datetime.now(timezone.utc).isoformat()
        sg["updated_by"] = (
            getattr(staff_user, "username", "agent") if staff_user else "agent"
        )
        prof["structured_goals"] = sg

        # Keep study_goals and custom_prompt synced so Teacher Tati IA immediately uses the macro objective
        merged_goals = (
            list(study_goals)
            if isinstance(study_goals, list)
            else list(prof.get("study_goals") or [])
        )
        if sg.get("macro_objective"):
            macro_line = f"Objetivo principal: {sg['macro_objective']}"
            if sg.get("target_date"):
                macro_line += f" (prazo: {sg['target_date']})"
            merged_goals = [
                g for g in merged_goals if not str(g).startswith("Objetivo principal:")
            ]
            merged_goals.insert(0, macro_line)
        if sg.get("weekly_sessions_target") or sg.get("weekly_minutes_target"):
            wk_line = (
                f"Meta semanal: {sg.get('weekly_sessions_target', 3)} sessões / "
                f"{sg.get('weekly_minutes_target', 60)} min"
            )
            if sg.get("focus_skills"):
                wk_line += f" (foco: {', '.join(sg['focus_skills'][:4])})"
            merged_goals = [
                g for g in merged_goals if not str(g).startswith("Meta semanal:")
            ]
            merged_goals.insert(1 if sg.get("macro_objective") else 0, wk_line)

        prof["study_goals"] = [str(g).strip() for g in merged_goals if str(g).strip()][
            :15
        ]

        if custom_prompt is not None:
            prof["custom_prompt"] = str(custom_prompt).strip()[:4000]

        student.profile = prof
        student.save(update_fields=["profile"])
        return cls.get_student_goals(student.username)


class TrailCoCreationService:
    @classmethod
    def co_create_trail(
        cls,
        staff_user,
        *,
        username: str,
        teacher_brief: str,
        weeks: int = 4,
        focus_topics: Optional[List[str]] = None,
        use_drive_rag: bool = True,
        include_games: bool = True,
        queue_for_approval: bool = True,
    ) -> Dict[str, Any]:
        from shared.hermes_tati_tools import HermesTatiToolExecutor

        student = _find_student(username)
        if not student:
            return {"ok": False, "error": f"Aluno '{username}' não encontrado."}

        level = (getattr(student, "level", "A1") or "A1").upper()
        safe_weeks = max(1, min(int(weeks or 4), 12))
        brief = (teacher_brief or "").strip()
        topics = [str(t).strip() for t in (focus_topics or []) if str(t).strip()]

        # 1. Inspect student weaknesses & performance
        perf = HermesTatiToolExecutor.execute(
            user=staff_user,
            action_obj={
                "action": "tati_analyze_student_performance",
                "username": student.username,
            },
        )
        weak_areas = perf.get("weakest_areas") or perf.get("weak_areas") or []

        # 2. Fetch real published app activities matching student's CEFR level
        acts_res = HermesTatiToolExecutor.execute(
            user=staff_user,
            action_obj={
                "action": "tati_list_activities",
                "level": level,
                "status": "published",
                "limit": 80,
            },
        )
        raw_activities = acts_res.get("activities") or []

        # 3. Search RAG / Google Drive for teacher's own materials matching brief
        rag_hits: List[Dict[str, Any]] = []
        if use_drive_rag and (brief or topics):
            query = " ".join([brief, *topics, level]).strip()
            try:
                rag_res = HermesTatiToolExecutor.execute(
                    user=staff_user,
                    action_obj={
                        "action": "tati_search_rag",
                        "query": query[:300],
                        "top_k": 6,
                    },
                )
                rag_hits = rag_res.get("results") or rag_res.get("chunks") or []
            except Exception as exc:
                logger.warning("[TrailCoCreation] RAG search skipped: %s", exc)

        # Prioritize matching activities by keywords from brief/topics
        keywords = [
            w.lower()
            for w in re.findall(r"[a-zA-ZÀ-ÿ0-9]{3,}", f"{brief} {' '.join(topics)}")
            if w.lower()
            not in {
                "para",
                "com",
                "sobre",
                "foco",
                "trilha",
                "aluno",
                "aluna",
                "semanas",
                "semana",
                "nivel",
                "nível",
            }
        ]

        def _score_activity(a: Dict[str, Any]) -> int:
            text = f"{a.get('title', '')} {a.get('category', '')} {a.get('description', '')}".lower()
            score = sum(3 for kw in keywords if kw in text)
            cat = str(a.get("category") or "").lower()
            if cat in (
                "flashcards",
                "simulations",
                "grammar",
                "vocabulary",
                "reading",
                "listening",
            ):
                score += 2
            if include_games and cat == "games":
                score += 2
            return score

        ranked = sorted(raw_activities, key=_score_activity, reverse=True)
        if not include_games:
            ranked = [
                a for a in ranked if str(a.get("category") or "").lower() != "games"
            ]

        # Distribute activities into structured phases (1 phase per week)
        phases: List[Dict[str, Any]] = []
        per_phase = 3
        used_titles = set()
        for w_idx in range(safe_weeks):
            phase_topic = (
                topics[w_idx % len(topics)]
                if topics
                else (
                    f"Foco {w_idx + 1}: {brief[:48]}"
                    if brief
                    else f"Consolidação {level} — Semana {w_idx + 1}"
                )
            )
            steps: List[Dict[str, Any]] = []
            for act in ranked:
                t = str(act.get("title") or "").strip()
                if not t or t in used_titles:
                    continue
                used_titles.add(t)
                steps.append(
                    {
                        "title": t,
                        "activity_type": act.get("category") or "activity",
                        "activity_id": str(act.get("id") or ""),
                        "description": (
                            act.get("description")
                            or f"Atividade recomendada ({act.get('category')}) — nível {level}"
                        )[:220],
                    }
                )
                if len(steps) >= per_phase:
                    break

            # Add RAG/Drive material suggestion if found
            if w_idx < len(rag_hits):
                hit = rag_hits[w_idx]
                src_title = str(
                    hit.get("title") or hit.get("source") or "Material do Google Drive"
                ).strip()
                steps.append(
                    {
                        "title": f"Revisão guiada (Drive/RAG): {src_title[:90]}",
                        "activity_type": "teacher_material",
                        "description": str(
                            hit.get("text")
                            or hit.get("snippet")
                            or "Usar material de apoio do Google Drive."
                        )[:220],
                    }
                )

            if not steps:
                steps.append(
                    {
                        "title": f"Prática guiada com Teacher Tati — {phase_topic}",
                        "activity_type": "chat",
                        "description": f"Sessão prática de conversação e revisão voltada para {phase_topic} (nível {level}).",
                    }
                )

            phases.append(
                {
                    "phase_number": w_idx + 1,
                    "title": f"Semana {w_idx + 1} — {phase_topic}",
                    "description": f"Etapa sugerida a partir da orientação da Taty ({level}).",
                    "steps": steps,
                }
            )

        trail_title = (
            f"Trilha Personalizada {level} — {student.name or student.username}"
        )
        if topics:
            trail_title += f" ({', '.join(topics[:2])})"

        teacher_notes = (
            f"Rascunho co-criado pelo Taty's Agent com base na orientação da Tatiana.\n"
            f"Briefing: {brief or 'Plano progressivo personalizado'}\n"
            f"Áreas de atenção detectadas: {', '.join(str(x) for x in weak_areas[:4]) if weak_areas else 'acompanhamento geral'}\n"
            f"Materiais do Google Drive/RAG consultados: {len(rag_hits)} referência(s)."
        )

        # Always create/update as LOCKED draft so Tatiana reviews and unlocks!
        draft_res = HermesTatiToolExecutor.execute(
            user=staff_user,
            action_obj={
                "action": "tati_propose_learning_trail",
                "username": student.username,
                "level": level,
                "title": trail_title[:180],
                "teacher_notes": teacher_notes,
                "phases": phases,
                "is_unlocked_for_student": False,
            },
        )

        approval_res = None
        if queue_for_approval:
            approval_res = AgentApprovalInboxService.queue_item(
                staff_user,
                item_type="learning_trail",
                title=trail_title[:240],
                summary=(
                    f"Rascunho de {safe_weeks} semana(s) ({sum(len(p['steps']) for p in phases)} etapas) "
                    f"para {student.name or student.username} ({level}) baseado na sua instrução. "
                    f"Salvo bloqueado — aprove para liberar ao aluno ou edite antes em Learning Trails."
                ),
                student_username=student.username,
                payload={
                    "username": student.username,
                    "level": level,
                    "title": trail_title[:180],
                    "teacher_notes": teacher_notes,
                    "phases": phases,
                    "unlock_on_approve": True,
                    "rag_references_count": len(rag_hits),
                    "brief": brief,
                },
                dashboard_url="/dashboard?tab=learning_trails",
                created_by_source="co_creation",
            )

        return {
            "ok": bool(draft_res.get("ok", True)),
            "username": student.username,
            "level": level,
            "title": trail_title,
            "phases_count": len(phases),
            "steps_count": sum(len(p["steps"]) for p in phases),
            "rag_references": [
                {"title": r.get("title") or r.get("source"), "page": r.get("page")}
                for r in rag_hits[:5]
            ],
            "trail_result": draft_res,
            "approval_item": (
                approval_res.get("item") if isinstance(approval_res, dict) else None
            ),
            "dashboard_url": "/dashboard?tab=learning_trails",
        }


class PostClassWorkflowService:
    @classmethod
    def _build_default_cards(
        cls,
        *,
        level: str,
        class_notes: str,
        difficulties: List[str],
        vocabulary_points: List[str],
        grammar_points: List[str],
    ) -> List[Dict[str, Any]]:
        seeds = [*vocabulary_points, *grammar_points, *difficulties]
        if not seeds:
            seeds = [
                s.strip()
                for s in re.split(r"[.;\n]+", class_notes)
                if len(s.strip()) >= 4
            ][:6]
        if not seeds:
            seeds = [f"Key expression from class ({level})"]

        cards: List[Dict[str, Any]] = []
        for idx, topic in enumerate(seeds[:8], start=1):
            clean = str(topic).strip()[:120]
            cards.append(
                {
                    "front": clean,
                    "back": f"Ponto revisado em aula ({level}): {clean}",
                    "example": f"Practice using '{clean}' in a natural sentence about your routine.",
                    "explanation": f"Revisão personalizada após a aula ao vivo com Teacher Tati ({level}).",
                    "image_prompt": f"Clean editorial educational illustration representing '{clean}', friendly bright modern classroom style, no text",
                }
            )
        return cards

    @classmethod
    def run_post_class(
        cls,
        staff_user,
        *,
        username: str,
        class_notes: str,
        difficulties: Optional[List[str]] = None,
        vocabulary_points: Optional[List[str]] = None,
        grammar_points: Optional[List[str]] = None,
        cards: Optional[List[Dict[str, Any]]] = None,
        create_flashcards: bool = True,
        generate_images: bool = True,
        create_simulation: bool = True,
        simulation_title: Optional[str] = None,
        simulation_prompt: Optional[str] = None,
        draft_student_message: bool = True,
        message_subject: Optional[str] = None,
        message_body: Optional[str] = None,
        message_channels: Optional[List[str]] = None,
        update_notes_and_goals: bool = True,
        next_step_suggestion: Optional[str] = None,
    ) -> Dict[str, Any]:
        from shared.hermes_tati_tools import HermesTatiToolExecutor

        student = _find_student(username)
        if not student:
            return {"ok": False, "error": f"Aluno '{username}' não encontrado."}

        level = (getattr(student, "level", "A1") or "A1").upper()
        student_name = (student.name or student.username).strip()
        first_name = student_name.split()[0] if student_name else student.username
        notes_clean = (class_notes or "").strip()
        diffs = [str(x).strip() for x in (difficulties or []) if str(x).strip()]
        vocab = [str(x).strip() for x in (vocabulary_points or []) if str(x).strip()]
        grammar = [str(x).strip() for x in (grammar_points or []) if str(x).strip()]
        date_tag = datetime.now(SAO_PAULO_TZ).strftime("%d/%m")

        bundle_payload: Dict[str, Any] = {
            "username": student.username,
            "student_name": student_name,
            "level": level,
            "class_notes": notes_clean,
            "difficulties": diffs,
            "vocabulary_points": vocab,
            "grammar_points": grammar,
        }
        created_summary_parts: List[str] = []

        # 1. Draft notes & goals update
        if update_notes_and_goals:
            existing = (
                StudentGoalsService.get_student_goals(student.username).get("goals")
                or {}
            )
            prev_prompt = (existing.get("custom_prompt") or "").strip()
            focus_summary = (
                ", ".join((diffs + grammar + vocab)[:4]) or notes_clean[:120]
            )
            appended_note = f"[Pós-aula {date_tag}] {notes_clean[:400]}"
            new_prompt = (
                f"{prev_prompt}\n{appended_note}".strip()
                if prev_prompt
                else appended_note
            )
            bundle_payload["goals_update"] = {
                "enabled": True,
                "focus_skills": list(
                    dict.fromkeys(
                        [
                            *(existing.get("focus_skills") or []),
                            *(grammar[:2] + vocab[:2]),
                        ]
                    )
                )[:8],
                "teacher_notes": appended_note,
                "custom_prompt": new_prompt[-3500:],
            }
            created_summary_parts.append("Atualização de notas/foco do aluno")

        # 2. Draft Flashcard Deck (always saved unpublished first!)
        if create_flashcards:
            deck_title = f"Revisão Pós-aula ({date_tag}) — {first_name} [{level}]"
            deck_cards = (
                cards
                if isinstance(cards, list) and len(cards) > 0
                else cls._build_default_cards(
                    level=level,
                    class_notes=notes_clean,
                    difficulties=diffs,
                    vocabulary_points=vocab,
                    grammar_points=grammar,
                )
            )
            deck_res = HermesTatiToolExecutor.execute(
                user=staff_user,
                action_obj={
                    "action": "create_flashcard_deck",
                    "title": deck_title,
                    "levels": [level],
                    "target_students": [student.username],
                    "description": f"Baralho gerado no fluxo pós-aula para {student_name}: {notes_clean[:200]}",
                    "cards": deck_cards,
                    "is_published": False,
                    "generate_images": bool(generate_images),
                },
            )
            bundle_payload["flashcard_deck"] = {
                "enabled": bool(deck_res.get("ok")),
                "deck_id": deck_res.get("deck_id") or deck_res.get("id") or "",
                "title": deck_title,
                "card_count": len(deck_cards),
                "images_queued": bool(generate_images),
                "ok": bool(deck_res.get("ok")),
                "error": deck_res.get("error"),
            }
            if deck_res.get("ok"):
                created_summary_parts.append(
                    f"Flashcard deck rascunho ({len(deck_cards)} cards)"
                )

        # 3. Draft Roleplay Simulation (always saved unpublished first!)
        if create_simulation:
            topic_label = (
                ", ".join((diffs + vocab + grammar)[:2])
                or notes_clean[:60]
                or "Prática da Aula"
            )
            sim_name = (
                simulation_title
                or f"Roleplay Pós-aula ({date_tag}): {topic_label[:65]}"
            ).strip()
            sim_sys_prompt = (
                simulation_prompt
                or (
                    f"You are Teacher Tati running a friendly, encouraging {level} roleplay practice "
                    f"focused on the student's latest live class notes: {notes_clean[:500]}. "
                    f"Target difficulties: {', '.join(diffs) if diffs else 'natural fluency'}. "
                    f"Adapt English to {level}, celebrate wins, and explain briefly in Portuguese if the student gets stuck."
                )
            ).strip()
            sim_res = HermesTatiToolExecutor.execute(
                user=staff_user,
                action_obj={
                    "action": "tati_create_simulation",
                    "name": sim_name,
                    "description": f"Simulação prática pós-aula ({level}) baseada nos pontos trabalhados com {student_name}.",
                    "level": level,
                    "target_students": [student.username],
                    "system_prompt": sim_sys_prompt,
                    "initial_message": f"Hi {first_name}! Ready to practice what we worked on in class today? Let's start step by step!",
                    "emoji": "🎯",
                    "is_published": False,
                },
            )
            bundle_payload["simulation"] = {
                "enabled": bool(sim_res.get("ok")),
                "simulation_id": sim_res.get("id")
                or sim_res.get("simulation_id")
                or "",
                "title": sim_name,
                "ok": bool(sim_res.get("ok")),
                "error": sim_res.get("error"),
            }
            if sim_res.get("ok"):
                created_summary_parts.append("Simulação rascunho")

        # 4. Suggested next trail step (read-only suggestion for Tatiana)
        bundle_payload["next_step_suggestion"] = (
            next_step_suggestion
            or f"Reforçar {', '.join((diffs + grammar + vocab)[:3]) or 'os pontos da aula'} na próxima etapa da Learning Trail ({level})."
        )

        # 5. Draft warm follow-up message (NOT sent until approved!)
        if draft_student_message:
            highlights = (
                ", ".join((grammar + vocab + diffs)[:3])
                or "os temas da nossa aula de hoje"
            )
            default_body = (
                f"Oi, {first_name}! Adorei a nossa aula de hoje.\n\n"
                f"Deixei separado pra você um reforço bem leve focado em {highlights}, "
                f"pra você praticar no seu ritmo aqui no app antes da nossa próxima aula.\n\n"
                f"Se travar em qualquer ponto, pode me chamar ou treinar com a Teacher Tati. Você está mandando muito bem!"
            )
            bundle_payload["student_message"] = {
                "enabled": True,
                "subject": (
                    message_subject
                    or f"Resumo e prática da nossa aula de hoje ({date_tag})"
                ).strip(),
                "body": (message_body or default_body).strip(),
                "channels": message_channels or ["email", "in_app"],
                "url": "/activities",
            }
            created_summary_parts.append(
                "Rascunho de mensagem pós-aula (aguardando aprovação)"
            )

        approval = AgentApprovalInboxService.queue_item(
            staff_user,
            item_type="post_class_bundle",
            title=f"Pós-aula ({date_tag}) — {student_name} [{level}]",
            summary=" • ".join(created_summary_parts)
            or "Pacote pós-aula pronto para revisão.",
            student_username=student.username,
            payload=bundle_payload,
            dashboard_url="/dashboard?tab=agent&agent_tab=approvals",
            created_by_source="post_class",
        )

        return {
            "ok": True,
            "username": student.username,
            "student_name": student_name,
            "level": level,
            "created_parts": created_summary_parts,
            "bundle": bundle_payload,
            "approval_item": approval.get("item"),
        }


class PreClassBriefingService:
    @classmethod
    def generate_briefing(cls, staff_user, username: str) -> Dict[str, Any]:
        from shared.hermes_tati_tools import HermesTatiToolExecutor

        student = _find_student(username)
        if not student:
            return {"ok": False, "error": f"Aluno '{username}' não encontrado."}

        level = (getattr(student, "level", "A1") or "A1").upper()
        student_name = student.name or student.username
        perf = HermesTatiToolExecutor.execute(
            user=staff_user,
            action_obj={
                "action": "tati_analyze_student_performance",
                "username": student.username,
            },
        )
        goals_data = (
            StudentGoalsService.get_student_goals(student.username).get("goals") or {}
        )
        trail_data = HermesTatiToolExecutor.execute(
            user=staff_user,
            action_obj={
                "action": "tati_get_student_trail",
                "username": student.username,
            },
        )

        # Pull recent grammar errors & pronunciation samples safely
        recent_grammar_errors: List[str] = []
        try:
            from apps.chat.models import UserError

            errs = list(
                UserError.objects.filter(user=student).order_by("-created_at")[:6]
            )
            for e in errs:
                orig = getattr(e, "original_text", "") or getattr(e, "error_text", "")
                corr = getattr(e, "corrected_text", "") or getattr(e, "correction", "")
                cat = getattr(e, "error_type", "") or getattr(e, "category", "")
                if orig or corr:
                    recent_grammar_errors.append(
                        f"[{cat or 'Grammar'}] {orig} → {corr}".strip()
                    )
        except Exception:
            pass

        pronunciation_notes: Dict[str, Any] = {}
        try:
            from apps.activities.models import PronunciationHistory

            prons = list(
                PronunciationHistory.objects.filter(user=student).order_by(
                    "-created_at"
                )[:5]
            )
            if prons:
                scores = [
                    float(
                        getattr(p, "accuracy_score", 0) or getattr(p, "score", 0) or 0
                    )
                    for p in prons
                ]
                avg_score = round(sum(scores) / len(scores), 1) if scores else None
                phrases = [
                    str(
                        getattr(p, "target_text", "") or getattr(p, "phrase", "")
                    ).strip()[:80]
                    for p in prons[:3]
                ]
                pronunciation_notes = {
                    "recent_sessions": len(prons),
                    "avg_accuracy": avg_score,
                    "recent_phrases": [p for p in phrases if p],
                }
        except Exception:
            pass

        # Pull warm-up material ideas from RAG / Google Drive
        weak_topics = perf.get("weakest_areas") or perf.get("weak_areas") or []
        rag_query = " ".join(
            [
                level,
                goals_data.get("macro_objective") or "",
                " ".join(str(w) for w in weak_topics[:3]),
                "warm up conversation speaking",
            ]
        ).strip()
        warmups: List[Dict[str, Any]] = []
        try:
            rag_res = HermesTatiToolExecutor.execute(
                user=staff_user,
                action_obj={
                    "action": "tati_search_rag",
                    "query": rag_query[:260],
                    "top_k": 3,
                },
            )
            for hit in (rag_res.get("results") or rag_res.get("chunks") or [])[:3]:
                warmups.append(
                    {
                        "title": hit.get("title")
                        or hit.get("source")
                        or "Material do Drive/RAG",
                        "snippet": str(hit.get("text") or hit.get("snippet") or "")[
                            :180
                        ],
                        "page": hit.get("page"),
                    }
                )
        except Exception:
            pass

        if not warmups:
            warmups = [
                {
                    "title": f"Warm-up rápido ({level})",
                    "snippet": f"Pergunte sobre o ponto alto da semana em inglês e conecte com o objetivo: {goals_data.get('macro_objective') or 'conversação natural'}.",
                    "page": None,
                }
            ]

        next_trail_step = None
        if isinstance(trail_data, dict):
            next_trail_step = trail_data.get("next_step") or trail_data.get(
                "current_step"
            )

        briefing = {
            "username": student.username,
            "name": student_name,
            "level": level,
            "generated_at": datetime.now(SAO_PAULO_TZ).isoformat(),
            "macro_objective": goals_data.get("macro_objective") or "",
            "target_date": goals_data.get("target_date") or "",
            "weekly_plan": {
                "sessions_target": goals_data.get("weekly_sessions_target", 3),
                "minutes_target": goals_data.get("weekly_minutes_target", 60),
                "focus_skills": goals_data.get("focus_skills") or [],
            },
            "teacher_notes": goals_data.get("teacher_notes")
            or goals_data.get("custom_prompt")
            or "",
            "recent_performance": {
                "weekly_study_minutes": perf.get("weekly_study_minutes")
                or perf.get("study_minutes_7d")
                or 0,
                "strongest_areas": perf.get("strongest_areas") or [],
                "weakest_areas": weak_topics,
                "struggling_vocabulary": (perf.get("struggling_vocabulary") or [])[:6],
            },
            "recent_grammar_errors": recent_grammar_errors,
            "pronunciation": pronunciation_notes,
            "next_trail_step": next_trail_step,
            "warmup_suggestions": warmups,
        }

        md_lines = [
            f"### Briefing Pré-aula — {student_name} ({level})",
            f"- **Objetivo macro:** {briefing['macro_objective'] or 'Não definido ainda'}"
            + (
                f" *(prazo: {briefing['target_date']})*"
                if briefing["target_date"]
                else ""
            ),
            f"- **Meta semanal:** {briefing['weekly_plan']['sessions_target']} sessões · {briefing['weekly_plan']['minutes_target']} min",
            f"- **Pontos fortes:** {', '.join(str(x) for x in briefing['recent_performance']['strongest_areas'][:3]) or '—'}",
            f"- **Pontos de atenção:** {', '.join(str(x) for x in weak_topics[:4]) or '—'}",
        ]
        if recent_grammar_errors:
            md_lines.append("\n**Erros recentes de gramática:**")
            for err in recent_grammar_errors[:4]:
                md_lines.append(f"- {err}")
        if pronunciation_notes:
            md_lines.append(
                f"\n**Pronúncia recente:** média {pronunciation_notes.get('avg_accuracy')}% "
                f"({pronunciation_notes.get('recent_sessions')} prática(s))"
            )
        if briefing["teacher_notes"]:
            md_lines.append(
                f"\n**Suas últimas anotações:** {briefing['teacher_notes'][:320]}"
            )
        md_lines.append("\n**Sugestões de aquecimento (Drive/RAG):**")
        for w in warmups[:3]:
            md_lines.append(f"- **{w['title']}**: {w['snippet']}")

        return {
            "ok": True,
            "briefing": briefing,
            "markdown": "\n".join(md_lines),
        }


class GoogleCalendarIcsService:
    @staticmethod
    def _unfold_ics(raw_text: str) -> List[str]:
        normalized = (raw_text or "").replace("\r\n", "\n").replace("\r", "\n")
        unfolded: List[str] = []
        for line in normalized.split("\n"):
            if line.startswith((" ", "\t")) and unfolded:
                unfolded[-1] += line[1:]
            else:
                unfolded.append(line)
        return unfolded

    @staticmethod
    def _unescape_ics_text(val: str) -> str:
        return (
            (val or "")
            .replace("\\n", "\n")
            .replace("\\N", "\n")
            .replace("\\,", ",")
            .replace("\\;", ";")
            .replace("\\\\", "\\")
            .strip()
        )

    @staticmethod
    def _parse_ics_dt(raw_val: str, params: str) -> Optional[datetime]:
        val = (raw_val or "").strip()
        if not val:
            return None
        tz_match = re.search(r"TZID=([^;:]+)", params or "", re.IGNORECASE)
        tz_obj = SAO_PAULO_TZ
        if tz_match:
            try:
                tz_obj = ZoneInfo(tz_match.group(1).strip())
            except Exception:
                tz_obj = SAO_PAULO_TZ
        try:
            if val.endswith("Z") and len(val) >= 16:
                dt = datetime.strptime(val[:15], "%Y%m%dT%H%M%S").replace(
                    tzinfo=timezone.utc
                )
                return dt.astimezone(SAO_PAULO_TZ)
            if "T" in val and len(val) >= 15:
                dt = datetime.strptime(val[:15], "%Y%m%dT%H%M%S")
                return dt.replace(tzinfo=tz_obj).astimezone(SAO_PAULO_TZ)
            if len(val) == 8 and val.isdigit():
                dt = datetime.strptime(val, "%Y%m%d")
                return dt.replace(tzinfo=tz_obj).astimezone(SAO_PAULO_TZ)
        except Exception:
            return None
        return None

    @classmethod
    def parse_ics_events(
        cls,
        raw_ics: str,
        *,
        days_ahead: int = 7,
        now_dt: Optional[datetime] = None,
    ) -> Tuple[str, List[Dict[str, Any]]]:
        now = (now_dt or datetime.now(SAO_PAULO_TZ)).astimezone(SAO_PAULO_TZ)
        window_start = now - timedelta(hours=1)
        window_end = now + timedelta(days=max(1, min(int(days_ahead or 7), 30)))

        lines = cls._unfold_ics(raw_ics)
        cal_name = ""
        events: List[Dict[str, Any]] = []
        current: Optional[Dict[str, Any]] = None

        for line in lines:
            if line.startswith("X-WR-CALNAME:"):
                cal_name = cls._unescape_ics_text(line.split(":", 1)[1])
            elif line == "BEGIN:VEVENT":
                current = {}
            elif line == "END:VEVENT" and current is not None:
                start_dt = current.get("start_dt")
                if isinstance(start_dt, datetime):
                    end_dt = current.get("end_dt") or (start_dt + timedelta(hours=1))
                    duration = end_dt - start_dt
                    rrule = str(current.get("rrule") or "")
                    occurrences: List[datetime] = []

                    if window_start <= start_dt <= window_end:
                        occurrences.append(start_dt)
                    elif "FREQ=WEEKLY" in rrule and start_dt < window_end:
                        # Project weekly recurring lessons into the upcoming window
                        interval_m = re.search(r"INTERVAL=(\d+)", rrule)
                        step_weeks = (
                            max(1, int(interval_m.group(1))) if interval_m else 1
                        )
                        until_m = re.search(r"UNTIL=([0-9TZ]+)", rrule)
                        until_dt = (
                            cls._parse_ics_dt(until_m.group(1), "") if until_m else None
                        )
                        days_diff = (window_start.date() - start_dt.date()).days
                        jumps = max(0, days_diff // (7 * step_weeks))
                        cand = start_dt + timedelta(weeks=jumps * step_weeks)
                        while cand <= window_end:
                            if until_dt and cand > until_dt:
                                break
                            if cand >= window_start:
                                occurrences.append(cand)
                            cand += timedelta(weeks=step_weeks)

                    for occ in occurrences:
                        events.append(
                            {
                                "uid": current.get("uid") or f"ev-{len(events)}",
                                "summary": current.get("summary") or "Aula agendada",
                                "description": current.get("description") or "",
                                "location": current.get("location") or "",
                                "start": occ.isoformat(),
                                "end": (occ + duration).isoformat(),
                                "start_label": occ.strftime("%d/%m %H:%M"),
                                "minutes_until": int((occ - now).total_seconds() // 60),
                            }
                        )
                current = None
            elif current is not None and ":" in line:
                key_part, val = line.split(":", 1)
                prop_name = key_part.split(";", 1)[0].upper()
                params = key_part.split(";", 1)[1] if ";" in key_part else ""
                if prop_name == "UID":
                    current["uid"] = val.strip()
                elif prop_name == "SUMMARY":
                    current["summary"] = cls._unescape_ics_text(val)
                elif prop_name == "DESCRIPTION":
                    current["description"] = cls._unescape_ics_text(val)[:500]
                elif prop_name == "LOCATION":
                    current["location"] = cls._unescape_ics_text(val)[:250]
                elif prop_name == "DTSTART":
                    current["start_dt"] = cls._parse_ics_dt(val, params)
                elif prop_name == "DTEND":
                    current["end_dt"] = cls._parse_ics_dt(val, params)
                elif prop_name == "RRULE":
                    current["rrule"] = val.strip().upper()

        events.sort(key=lambda e: e["start"])
        return cal_name, events

    @classmethod
    def _match_students(cls, events: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        User = get_user_model()
        students = list(
            User.objects.exclude(
                role__in=["teacher", "professor", "admin", "programador", "programmer"]
            ).values("username", "name", "email", "level")[:300]
        )
        for ev in events:
            haystack = f"{ev.get('summary', '')} {ev.get('description', '')}".lower()
            matched = None
            for st in students:
                uname = (st.get("username") or "").lower()
                name = (st.get("name") or "").strip().lower()
                email = (st.get("email") or "").strip().lower()
                first = name.split()[0] if name else ""
                if (
                    (uname and len(uname) >= 3 and uname in haystack)
                    or (email and email in haystack)
                    or (name and len(name) >= 4 and name in haystack)
                    or (
                        first
                        and len(first) >= 4
                        and re.search(rf"\b{re.escape(first)}\b", haystack)
                    )
                ):
                    matched = {
                        "username": st["username"],
                        "name": st.get("name") or st["username"],
                        "level": st.get("level") or "A1",
                    }
                    break
            ev["matched_student"] = matched
        return events

    @classmethod
    def fetch_upcoming_classes(
        cls,
        ical_url: str,
        *,
        days_ahead: int = 7,
    ) -> Dict[str, Any]:
        from shared.url_safety import validate_outbound_url

        ok_url, clean_or_reason = validate_outbound_url(ical_url, require_https=True)
        if not ok_url:
            return {
                "ok": False,
                "error": f"URL do calendário inválida: {clean_or_reason}",
            }

        try:
            with httpx.Client(timeout=12.0, follow_redirects=False) as client:
                resp = client.get(
                    clean_or_reason, headers={"User-Agent": "TatiAI-CalendarSync/1.0"}
                )
            if resp.status_code != 200:
                return {
                    "ok": False,
                    "error": f"Google Calendar retornou HTTP {resp.status_code}.",
                }
            raw_ics = resp.text
            if "BEGIN:VCALENDAR" not in raw_ics:
                return {
                    "ok": False,
                    "error": "O link informado não retornou um arquivo iCal (.ics) válido.",
                }
            cal_name, events = cls.parse_ics_events(raw_ics, days_ahead=days_ahead)
            matched_events = cls._match_students(events)
            return {
                "ok": True,
                "calendar_name": cal_name or "Google Calendar",
                "count": len(matched_events),
                "events": matched_events[:40],
            }
        except Exception as exc:
            return {"ok": False, "error": f"Falha ao ler Google Calendar (.ics): {exc}"}


def build_connections_manual() -> List[Dict[str, Any]]:
    return [
        {
            "id": "google_calendar",
            "title": "Google Calendar (Agenda de Aulas)",
            "status_hint": "Pronto para conectar — Somente leitura (sem OAuth complexo)",
            "why": "Permite que o Taty's Agent veja suas próximas aulas e gere o Briefing Pré-aula de 1 minuto de cada aluno com 1 clique.",
            "steps": [
                "Abra o Google Calendar no computador (calendar.google.com).",
                "No menu lateral esquerdo, passe o mouse na agenda onde ficam suas aulas e clique nos 3 pontinhos → 'Configurações e compartilhamento'.",
                "Role até a seção 'Integrar agenda' e copie o link em 'Endereço secreto no formato iCal' (termina com .ics).",
                "Volte aqui na aba Conexões do Taty's Agent, cole o link no card 'Google Calendar', clique em 'Testar agenda' e depois em 'Salvar tudo'.",
                "Dica: coloque o nome do aluno no título do evento (ex.: 'Aula Caio' ou 'Maria - B1') para o agente vincular automaticamente.",
            ],
            "security_note": "O link secreto é salvo criptografado no banco e usado apenas para leitura. O agente nunca apaga nem altera compromissos.",
        },
        {
            "id": "notion",
            "title": "Notion (Planos de Aula & Materiais)",
            "status_hint": "Conectado por conta isolada",
            "why": "O agente lê seus planos de aula, notas de alunos e wikis do Notion (incluindo subpáginas automáticas) para montar trilhas, briefings e flashcards.",
            "steps": [
                "Acesse notion.so/my-integrations e crie uma integração interna (ex.: 'Taty's Agent').",
                "Copie o 'Internal Integration Secret' (começa com ntn_ ou secret_).",
                "No Notion, abra a página raiz dos seus materiais, clique em '...' (canto superior direito) → 'Conectar a' → selecione sua integração.",
                "Aqui no Taty's Agent, vá na aba 'Conhecimento', cole a chave do Notion, clique em 'Testar e listar páginas' e marque quais páginas o agente pode consultar.",
            ],
            "security_note": "O agente só enxerga as páginas que você autorizar explicitamente.",
        },
        {
            "id": "google_drive",
            "title": "Google Drive (Apostilas & PDFs via RAG)",
            "status_hint": "Conectado à base RAG (gestão técnica pelo Programador)",
            "why": "Todas as apostilas, exercícios e materiais CEFR sincronizados do Drive alimentam o agente para co-criação de trilhas, briefings e flashcards.",
            "steps": [
                "Organize seus materiais didáticos na pasta compartilhada de aulas no Google Drive (pastas pessoais são bloqueadas automaticamente).",
                "Mantenha a opção 'Usar no agente' ativada no card Google Drive aqui em Conexões.",
                "Sempre que subir novos PDFs importantes no Drive, clique em 'Sync' no card do Google Drive (ou avise o Caio caso queira incluir uma pasta nova).",
            ],
            "security_note": "A pasta 'PESSOAIS' é ignorada automaticamente por segurança.",
        },
        {
            "id": "email_in_app",
            "title": "E-mail & Notificações no App",
            "status_hint": "Ativo e pronto para uso",
            "why": "Permite que o agente envie incentivos, resumos pós-aula e avisos por e-mail oficial da Taty's English Class e/ou notificação interna no sistema.",
            "steps": [
                "Não precisa configurar senha nova: o envio usa automaticamente o servidor de e-mail oficial do sistema.",
                "Para ajustar o jeito que o agente escreve os e-mails e mensagens, vá em 'Objetivo e Tom' (campo Tom de Voz) ou na aba 'Prompts' → edite 'Comunicação com Alunos (E-mail e App)'.",
                "Nos fluxos de Pós-aula e Inbox de Aprovações, as mensagens ficam em rascunho esperando sua aprovação antes de disparar.",
            ],
            "security_note": "Respeita automaticamente alunos que desativaram notificações por e-mail no perfil.",
        },
        {
            "id": "telegram",
            "title": "Telegram (Bot Privado no Celular — Em Preparo)",
            "status_hint": "Estrutura pronta, porém BLOQUEADO até sua liberação",
            "why": "Quando você decidir liberar, poderá mandar texto ou áudio de 20s do celular fora de casa para o Taty's Agent montar flashcards, trilhas e resumos em segundo plano.",
            "steps": [
                "No Telegram, converse com o @BotFather, envie /newbot e escolha um nome (ex.: 'Taty Agent Bot').",
                "Copie o Bot Token gerado pelo @BotFather.",
                "Para descobrir seu ID numérico (para travar o bot só para você), envie /start para o @userinfobot e copie seu Id.",
                "Quando quiser ativar, peça ao Caio para liberar o toggle do Telegram aqui em Conexões, cole o Bot Token + seu Chat ID e clique em 'Salvar tudo'.",
            ],
            "security_note": "Atualmente mantido bloqueado por segurança até alinharmos o fluxo ideal com você.",
        },
        {
            "id": "whatsapp",
            "title": "WhatsApp (WAHA / Futura Evolution API)",
            "status_hint": "Apenas notificações automáticas configuradas",
            "why": "Mantido exclusivamente para as notificações já configuradas no sistema. Caso futuramente seja feita a migração de WAHA para Evolution API, o painel centraliza a configuração.",
            "steps": [
                "O agente NÃO conversa automaticamente com alunos no WhatsApp sem sua autorização.",
                "Para verificar a conexão atual de notificações, abra 'WhatsApp Config' no menu lateral do Dashboard.",
            ],
            "security_note": "Nenhuma mensagem conversacional é disparada via WhatsApp pelo agente.",
        },
    ]
