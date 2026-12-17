from __future__ import annotations

import hmac
import os
from typing import Any, Dict, List, Optional

from django.http import HttpRequest
from ninja import Router
from ninja.errors import HttpError
from pydantic import BaseModel, Field

from apps.authentication.models import User

agent_router = Router(tags=["Taty's Agent — External & Hermes REST API"])


def _resolve_profile_staff(profile_req: str) -> Optional[User]:
    from shared.hermes_service import HermesAgentService

    req = (profile_req or "tatiana").strip().lower()
    candidates = list(User.objects.filter(role__in=["professor", "teacher", "programador", "admin"]))
    for u in candidates:
        try:
            if HermesAgentService._resolve_profile_name(u) == req:
                return u
        except Exception:
            continue
    if req in ("programador", "programmer", "admin"):
        return (
            User.objects.filter(role__in=["programador", "admin"]).order_by("username").first()
            or User.objects.filter(role__in=["professor", "teacher"]).order_by("username").first()
        )
    return (
        User.objects.filter(role__in=["professor", "teacher"]).order_by("username").first()
        or User.objects.filter(role__in=["programador", "admin"]).order_by("username").first()
    )


def _authenticate_agent(request: HttpRequest) -> User:
    """
    Authenticates requests to /agent/* using Bearer HERMES_API_KEY (or X-Hermes-Key)
    with optional X-Hermes-Profile header. Also accepts valid staff JWT tokens.
    """
    from shared.hermes_service import HermesAgentService

    expected_key = HermesAgentService._get_api_key()
    auth_hdr = (request.headers.get("Authorization") or "").strip()
    provided_key = auth_hdr[7:].strip() if auth_hdr.lower().startswith("bearer ") else ""
    if not provided_key:
        provided_key = (request.headers.get("X-Hermes-Key") or "").strip()

    if expected_key and provided_key and hmac.compare_digest(provided_key, expected_key):
        profile_req = str(
            request.headers.get("X-Hermes-Profile")
            or request.GET.get("profile")
            or "tatiana"
        ).strip().lower()
        staff = _resolve_profile_staff(profile_req)
        if not staff:
            raise HttpError(404, f"Nenhuma conta staff encontrada para o perfil '{profile_req}'.")
        return staff

    # Fallback: allow authenticated staff JWT from Dashboard
    if auth_hdr.lower().startswith("bearer "):
        try:
            from apps.authentication.security import auth_required

            user_obj = auth_required(request)
            if user_obj and str(getattr(user_obj, "role", "")).lower() in (
                "professor",
                "teacher",
                "programador",
                "admin",
            ):
                return user_obj
        except Exception:
            pass

    raise HttpError(401, "Chave de API inválida. Envie Authorization: Bearer <HERMES_API_KEY>.")


class AgentTrailUpdateInput(BaseModel):
    title: Optional[str] = None
    teacher_notes: Optional[str] = None
    is_unlocked_for_student: Optional[bool] = False
    phases: List[Dict[str, Any]] = Field(default_factory=list)


class AgentEvaluationCreateInput(BaseModel):
    username: str
    month: Optional[str] = None
    score: Optional[float] = Field(default=None, ge=0, le=100)
    summary: str = ""
    strengths: List[str] = Field(default_factory=list)
    blockers: List[str] = Field(default_factory=list)
    friendly_feedback: str = ""
    recommend_level_review: bool = False
    recommended_target_level: Optional[str] = None
    adjust_trail_steps: Optional[List[Dict[str, Any]]] = None


class AgentEncourageInput(BaseModel):
    title: str = "Taty's English Class"
    message: str
    url: str = "/activities"
    action_label: str = "Acessar Taty's English Class"
    send_email: bool = False
    send_in_app: bool = True
    send_push: bool = True


@agent_router.get("/health", auth=None)
def agent_health(request: HttpRequest):
    """Health check and capabilities manifest for the Agente de Trilhas REST API."""
    staff = _authenticate_agent(request)
    from shared.integrations_service import StaffIntegrationsService
    from shared.hermes_service import HermesAgentService

    cfg = StaffIntegrationsService.get_public_config(staff)
    ta = (cfg.get("hermes") or {}).get("trail_agent") or {}
    return {
        "ok": True,
        "service": "Tati_AI — Taty's Agent API",
        "profile": HermesAgentService._resolve_profile_name(staff),
        "agent_name": ta.get("agent_name", "Taty's Agent"),
        "brand_name": ta.get("brand_name", "Taty's English Class"),
        "cefr_levels": ta.get("cefr_levels", ["A1", "A2", "B1", "B2", "C1", "C2"]),
        "guardrails": ta.get("guardrails", {}),
        "endpoints": [
            "GET /agent/config",
            "GET /agent/students",
            "GET /agent/students/{username}",
            "GET /agent/students/{username}/next-activity",
            "GET /agent/students/{username}/trail",
            "POST /agent/students/{username}/trail",
            "GET /agent/activities",
            "GET /agent/evaluations",
            "POST /agent/evaluations",
            "GET /agent/reports/monthly",
            "POST /agent/students/{username}/encourage",
        ],
    }


@agent_router.get("/config", auth=None)
def agent_get_config(request: HttpRequest):
    """Returns the 5-pillar configuration and compiled prompt rules for the Agente de Trilhas."""
    staff = _authenticate_agent(request)
    from shared.integrations_service import StaffIntegrationsService
    from shared.trail_agent_service import TrailAgentService

    cfg = StaffIntegrationsService.get_public_config(staff)
    ta = (cfg.get("hermes") or {}).get("trail_agent") or {}
    return {
        "ok": True,
        "trail_agent": ta,
        "compiled_instructions": TrailAgentService.build_trail_agent_prompt_block(ta),
    }


@agent_router.get("/students", auth=None)
def agent_list_students(
    request: HttpRequest,
    level: Optional[str] = None,
    search: Optional[str] = None,
    inactive_days: Optional[int] = None,
):
    """Lists active students (or inactive students when inactive_days is provided). Never returns payment data."""
    staff = _authenticate_agent(request)
    if inactive_days is not None and int(inactive_days) > 0:
        from shared.trail_agent_service import TrailAgentService

        lvls = [level.strip().upper()] if level and level.strip().upper() != "ALL" else None
        return TrailAgentService.list_inactive_students(days=int(inactive_days), levels=lvls)

    from shared.hermes_tati_tools import HermesTatiToolExecutor

    return HermesTatiToolExecutor.execute(
        user=staff,
        action_obj={
            "action": "tati_list_students",
            "level": level or "ALL",
            "search": search or "",
        },
    )


@agent_router.get("/students/{username}", auth=None)
def agent_get_student(request: HttpRequest, username: str):
    """Returns 360-degree pedagogical performance, current trail, and monthly evaluations (zero financial data)."""
    staff = _authenticate_agent(request)
    from shared.hermes_tati_tools import HermesTatiToolExecutor
    from shared.trail_agent_service import TrailAgentService

    perf = HermesTatiToolExecutor.execute(
        user=staff,
        action_obj={"action": "tati_analyze_student_performance", "username": username},
    )
    if not perf.get("ok"):
        raise HttpError(404, perf.get("error") or f"Aluno '{username}' não encontrado.")
    next_act = TrailAgentService.get_next_trail_activity(username)
    evals = TrailAgentService.list_monthly_evaluations(username=username)
    return {
        "ok": True,
        "performance": perf,
        "next_activity": next_act.get("next_activity"),
        "trail_progress": next_act.get("trail"),
        "monthly_evaluations": evals.get("evaluations", []),
    }


@agent_router.get("/students/{username}/next-activity", auth=None)
def agent_get_student_next_activity(request: HttpRequest, username: str):
    """Returns the student's exact next pending trail activity plus matching real app exercises."""
    _authenticate_agent(request)
    from shared.trail_agent_service import TrailAgentService

    res = TrailAgentService.get_next_trail_activity(username)
    if not res.get("ok"):
        raise HttpError(404, res.get("error") or "Aluno não encontrado.")
    return res


@agent_router.get("/students/{username}/trail", auth=None)
def agent_get_student_trail(request: HttpRequest, username: str):
    """Reads a student's Learning Trail and step completion progress."""
    staff = _authenticate_agent(request)
    from shared.hermes_tati_tools import HermesTatiToolExecutor

    res = HermesTatiToolExecutor.execute(
        user=staff,
        action_obj={"action": "tati_get_student_trail", "username": username},
    )
    if not res.get("ok"):
        raise HttpError(404, res.get("error") or "Aluno não encontrado.")
    return res


@agent_router.post("/students/{username}/trail", auth=None)
def agent_update_student_trail(request: HttpRequest, username: str, payload: AgentTrailUpdateInput):
    """
    Creates or updates a student's Learning Trail while preserving student completion progress.
    NEVER changes the student's CEFR level.
    """
    staff = _authenticate_agent(request)
    from shared.hermes_tati_tools import HermesTatiToolExecutor

    res = HermesTatiToolExecutor.execute(
        user=staff,
        action_obj={
            "action": "tati_propose_learning_trail",
            "username": username,
            "title": payload.title,
            "teacher_notes": payload.teacher_notes,
            "is_unlocked_for_student": bool(payload.is_unlocked_for_student),
            "phases": payload.phases,
        },
    )
    if not res.get("ok"):
        raise HttpError(400, res.get("error") or "Erro ao atualizar trilha.")
    return res


@agent_router.get("/activities", auth=None)
def agent_list_activities(
    request: HttpRequest,
    level: Optional[str] = None,
    category: Optional[str] = None,
    topic: Optional[str] = None,
    status: str = "published",
    limit: int = 60,
):
    """Lists and filters real app activities across exercises, simulations, flashcards, games, news, podcasts & CEFR."""
    staff = _authenticate_agent(request)
    from shared.hermes_tati_tools import HermesTatiToolExecutor

    return HermesTatiToolExecutor.execute(
        user=staff,
        action_obj={
            "action": "tati_list_activities",
            "level": level or "ALL",
            "category": category or "all",
            "topic": topic or "",
            "status": status or "published",
            "limit": max(1, min(int(limit or 60), 150)),
        },
    )


@agent_router.get("/evaluations", auth=None)
def agent_list_evaluations(
    request: HttpRequest,
    username: Optional[str] = None,
    month: Optional[str] = None,
):
    """Lists recorded monthly student evaluations."""
    _authenticate_agent(request)
    from shared.trail_agent_service import TrailAgentService

    return TrailAgentService.list_monthly_evaluations(username=username, month=month)


@agent_router.post("/evaluations", auth=None)
def agent_create_evaluation(request: HttpRequest, payload: AgentEvaluationCreateInput):
    """
    Records a monthly student evaluation with friendly feedback and optional trail adjustments.
    HARD GUARDRAIL: Never modifies the student's CEFR level autonomously.
    """
    staff = _authenticate_agent(request)
    from shared.trail_agent_service import TrailAgentService

    res = TrailAgentService.record_monthly_evaluation(
        teacher_user=staff,
        username=payload.username,
        month=payload.month,
        score=payload.score,
        summary=payload.summary,
        strengths=payload.strengths,
        blockers=payload.blockers,
        friendly_feedback=payload.friendly_feedback,
        recommend_level_review=payload.recommend_level_review,
        recommended_target_level=payload.recommended_target_level,
        adjust_trail_steps=payload.adjust_trail_steps,
    )
    if not res.get("ok"):
        raise HttpError(400, res.get("error") or "Erro ao registrar avaliação.")
    return res


@agent_router.get("/reports/monthly", auth=None)
def agent_monthly_report(
    request: HttpRequest,
    month: Optional[str] = None,
    levels: Optional[str] = None,
    inactivity_days: int = 5,
):
    """Generates Teacher Tatiana's Monthly Report: quem avançou, quem travou e em quê, e quem sumiu."""
    _authenticate_agent(request)
    from shared.trail_agent_service import TrailAgentService

    lvl_list = [x.strip().upper() for x in (levels or "").split(",") if x.strip()] or None
    return TrailAgentService.generate_monthly_teacher_report(
        month=month,
        levels=lvl_list,
        inactivity_days=int(inactivity_days or 5),
    )


@agent_router.post("/students/{username}/encourage", auth=None)
def agent_encourage_student(request: HttpRequest, username: str, payload: AgentEncourageInput):
    """
    Sends a friendly in-app notification (and optional web push) to encourage an inactive student.
    Respects Teacher Tatiana's policy: does NOT send conversational WhatsApp messages via WAHA.
    """
    staff = _authenticate_agent(request)
    from shared.hermes_tati_tools import HermesTatiToolExecutor

    res = HermesTatiToolExecutor.execute(
        user=staff,
        action_obj={
            "action": "tati_send_student_message",
            "username": username,
            "title": payload.title,
            "body": payload.message,
            "category": "nudge",
            "url": payload.url or "/activities",
            "action_label": payload.action_label or "Acessar Taty's English Class",
            "send_email": bool(payload.send_email),
            "send_in_app": bool(payload.send_in_app),
            "send_push": bool(payload.send_push),
        },
    )
    if not res.get("ok"):
        raise HttpError(400, res.get("error") or "Erro ao enviar incentivo.")
    return res
