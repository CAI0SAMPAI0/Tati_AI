import json
import os
from typing import Any, Dict, List, Optional
from ninja import File, Form, UploadedFile
from ninja.errors import HttpError
from pydantic import BaseModel

from apps.authentication.models import User
from apps.authentication.security import auth_required
from ..permissions import (
    HttpRequest,
    require_programmer_user,
    require_staff_user,
    require_strict_programador_user,
)
from ..schemas import *  # noqa: F401,F403
from ..services import DashboardService
from .routers import dashboard_router


@dashboard_router.get("/activities/catalog", auth=auth_required)
def search_activities_catalog(request: HttpRequest, category: str = "grammar", query: str = "", level: str = "all"):
    """
    Busca atividades de uma categoria no catálogo pedagógico para seleção da professora.
    """
    require_staff_user(request)
    from apps.activities.services import ExternalContentService
    from apps.activities.models import Game
    from apps.chat.models import CEFRSimulation
    from shared.cache import get_cache_version, make_cache_segment, sync_cache_get, sync_cache_set
    import urllib.parse

    cat = (category or "grammar").lower().strip()
    q = (query or "").lower().strip()
    lvl = (level or "all").strip().upper()

    ver = get_cache_version("dashboard_activities_catalog_ver")
    cache_key = (
        f"dashboard_activities_catalog_v{ver}_"
        f"{make_cache_segment(cat)}_"
        f"{make_cache_segment(lvl)}_"
        f"{make_cache_segment(q, 'empty')}"
    )
    cached = sync_cache_get(cache_key)
    if cached is not None:
        return cached

    results = []

    if cat in ("grammar", "vocabulary", "reading", "listening"):
        data = ExternalContentService.get_test_english_content("all" if lvl == "ALL" else lvl, cat)
        items = data.get("items", []) if isinstance(data, dict) else []
        for it in items:
            raw_title = it.get("title", "")
            clean_title = raw_title.replace("\u2013", "-").replace("\u2014", "-").replace("\xa0", " ").strip()
            if not q or q in clean_title.lower() or q in raw_title.lower():
                direct_url = it.get("url") or f"https://test-english.com/{cat}/{it.get('slug')}/"
                results.append({
                    "id": it.get("slug") or clean_title,
                    "title": clean_title,
                    "level": it.get("level", lvl),
                    "category": cat,
                    "route": direct_url,
                })
    elif cat in ("games", "game"):
        games = Game.objects.all()
        for g in games:
            if not q or q in g.title.lower():
                results.append({
                    "id": str(g.id),
                    "title": g.title,
                    "level": getattr(g, "level", "All") or "All",
                    "category": "games",
                    "route": f"/activities?tab=games&search={urllib.parse.quote(g.title)}",
                })
    elif cat in ("simulations", "simulation"):
        sims = CEFRSimulation.objects.all()
        for s in sims:
            topic = getattr(s, "topic", "") or getattr(s, "scenario", "") or "Simulation"
            if not q or q in topic.lower():
                results.append({
                    "id": str(s.id),
                    "title": topic,
                    "level": getattr(s, "level", "All") or "All",
                    "category": "simulations",
                    "route": "/voice",
                })
    elif cat in ("flashcards", "flashcard"):
        from apps.activities.models import Flashcard
        decks = Flashcard.objects.filter(is_published=True).values("topic", "level").distinct()
        for d in decks:
            t = d.get("topic") or "General"
            if not q or q in t.lower():
                results.append({
                    "id": f"fc_{t}",
                    "title": f"Flashcards: {t}",
                    "level": d.get("level", "All"),
                    "category": "flashcards",
                    "route": "/activities?tab=flashcards",
                })
    elif cat in ("music", "musics"):
        data = ExternalContentService.get_test_english_content("all", "listening")
        items = data.get("items", []) if isinstance(data, dict) else []
        for it in items:
            raw_title = it.get("title", "")
            clean_title = raw_title.replace("\u2013", "-").replace("\u2014", "-").replace("\xa0", " ").strip()
            if not q or q in clean_title.lower():
                results.append({
                    "id": it.get("slug") or clean_title,
                    "title": clean_title,
                    "level": it.get("level", "All"),
                    "category": "music",
                    "route": it.get("url") or f"/activities?tab=musics&search={urllib.parse.quote(clean_title)}",
                })

    payload = {"success": True, "category": cat, "count": len(results), "items": results[:50]}
    sync_cache_set(cache_key, payload, ttl=600)
    return payload


@dashboard_router.get("/trails/templates", auth=auth_required)
def list_trail_templates(request: HttpRequest):
    """
    Retorna os templates prontos de trilha para cada nível CEFR.
    """
    require_staff_user(request)
    from apps.users.services.learning_trails import TRAIL_TEMPLATES
    return {"success": True, "templates": TRAIL_TEMPLATES}


@dashboard_router.get("/students/{username}/trail", auth=auth_required)
def get_student_trail_admin(request: HttpRequest, username: str):
    """
    Retorna a trilha de aprendizagem do aluno para visualização e edição da professora.
    """
    require_staff_user(request)
    from django.core.cache import cache
    from apps.users.services.learning_trails import LearningTrailService
    from apps.authentication.models import User
    
    cache_key = f"user_trail_{str(username).strip().lower()}"
    cached = cache.get(cache_key)
    if cached is not None:
        return cached

    student = User.objects.filter(username=username).first()
    if not student:
        raise HttpError(404, f"Aluno {username} não encontrado.")

    trail = LearningTrailService.get_student_trail(student)
    cache.set(cache_key, trail, timeout=300)
    return trail


@dashboard_router.post("/students/{username}/trail", auth=auth_required)
def save_student_trail_admin(request: HttpRequest, username: str, payload: TrailSaveInput):
    """
    Saves or updates the student's custom Learning Trail while preserving student activity statuses.
    """
    require_staff_user(request)
    from apps.users.services.learning_trails import LearningTrailService
    return LearningTrailService.save_student_trail(
        teacher_user=request.auth,
        student_username=username,
        trail_data=payload.trail,
        preserve_student_progress=True,
    )


@dashboard_router.post("/students/{username}/trail/access", auth=auth_required)
def set_student_trail_access_admin(request: HttpRequest, username: str, payload: TrailAccessInput):
    """
    Unlocks or locks the Learning Trail page for an individual student, pushing live updates via WebSocket.
    """
    require_staff_user(request)
    from apps.users.services.learning_trails import LearningTrailService
    try:
        return LearningTrailService.set_trail_access(
            teacher_user=request.auth,
            student_username=username,
            is_unlocked=bool(payload.is_unlocked),
        )
    except ValueError as e:
        raise HttpError(404, str(e))


@dashboard_router.post("/students/{username}/trail/template", auth=auth_required)
def apply_trail_template_admin(request: HttpRequest, username: str, payload: TrailTemplateInput):
    """
    Aplica um template padrão de nível CEFR (A1, A2, B1, B2, C1) na trilha do aluno.
    """
    require_staff_user(request)
    from apps.users.services.learning_trails import LearningTrailService
    return LearningTrailService.apply_template_to_student(
        teacher_user=request.auth,
        student_username=username,
        template_level=payload.level,
    )


@dashboard_router.post("/students/{username}/trail/unlock-boss", auth=auth_required)
def unlock_trail_boss_admin(request: HttpRequest, username: str, payload: TrailUnlockBossInput):
    """
    Unlocks the Phase Exam for a specific phase in the student's Learning Trail.
    """
    require_staff_user(request)
    from apps.users.services.learning_trails import LearningTrailService
    try:
        return LearningTrailService.unlock_boss(
            teacher_user=request.auth,
            student_username=username,
            phase_id=payload.phase_id,
        )
    except ValueError as e:
        raise HttpError(400, str(e))


@dashboard_router.post("/students/{username}/trail/generate-exam", auth=auth_required)
def generate_trail_phase_exam_admin(request: HttpRequest, username: str, payload: TrailGenerateExamInput):
    """
    Generates the personalized exam for a student based on their Learning Trail activities
    and completed level activities, making it available for teacher review in the Exams tab
    before unlocking.
    """
    require_staff_user(request)
    from apps.users.services.learning_trails import LearningTrailService
    try:
        return LearningTrailService.generate_phase_exam(
            teacher_user=request.auth,
            student_username=username,
            phase_id=payload.phase_id,
            num_questions=int(payload.num_questions or 10),
        )
    except ValueError as e:
        raise HttpError(400, str(e))


@dashboard_router.post("/students/{username}/trail/clone", auth=auth_required)
def clone_student_trail_admin(request: HttpRequest, username: str, payload: TrailCloneInput):
    """
    Clones selected phases and steps from one student's trail to one or more target students.
    """
    require_staff_user(request)
    from apps.users.services.learning_trails import LearningTrailService
    try:
        return LearningTrailService.clone_trail_to_students(
            teacher_user=request.auth,
            source_username=username,
            target_usernames=payload.target_usernames,
            selected_phase_ids=payload.selected_phase_ids,
            selected_step_ids=payload.selected_step_ids,
            mode=payload.mode or "replace",
            source_trail_data=payload.source_trail,
        )
    except ValueError as e:
        raise HttpError(400, str(e))


@dashboard_router.post("/students/{username}/trail/step-toggle", auth=auth_required)
def toggle_trail_step_admin(request: HttpRequest, username: str, payload: TrailStepToggleInput):
    """
    Disabled for admins: activity completion is tracked strictly from student actions via WebSocket.
    """
    require_staff_user(request)
    raise HttpError(
        403,
        "Admins cannot manually mark student trail activities as completed. Status updates automatically via WebSocket.",
    )


@dashboard_router.post("/students/{username}/trail/reset", auth=auth_required)
def reset_student_trail_admin(request: HttpRequest, username: str):
    """
    Restaura a trilha do aluno para o padrão do nível dele.
    """
    require_staff_user(request)
    from apps.users.services.learning_trails import LearningTrailService
    return LearningTrailService.reset_student_trail(
        teacher_user=request.auth,
        student_username=username,
    )


@dashboard_router.get("/trails/access-policy", auth=auth_required)
def get_learning_trail_access_policy_admin(request: HttpRequest):
    """
    Retorna se a Trilha de Aprendizagem exige assinatura paga ou está gratuita no momento.
    """
    require_staff_user(request)
    from shared.integrations_service import StaffIntegrationsService

    policy = StaffIntegrationsService.get_learning_trail_access_policy()
    return {"ok": True, **policy}


class TrailAccessPolicyInput(BaseModel):
    require_payment: bool = False


@dashboard_router.put("/trails/access-policy", auth=auth_required)
@dashboard_router.post("/trails/access-policy", auth=auth_required)
def update_learning_trail_access_policy_admin(request: HttpRequest, payload: TrailAccessPolicyInput):
    """
    Permite à Professora Tatiana / Admin ligar ou desligar a obrigatoriedade de assinatura paga para a Trilha.
    """
    require_staff_user(request)
    from shared.integrations_service import StaffIntegrationsService
    from apps.notifications.realtime.websocket import notify_teacher, notify_all_users

    require_payment = bool(payload.require_payment)
    policy = StaffIntegrationsService.set_learning_trail_access_policy(
        request.auth, require_payment=require_payment
    )
    try:
        notify_teacher(
            "dashboard_updated",
            {"section": "learning_trails", "action": "trail_policy_updated", **policy},
        )
        notify_all_users(
            "learning_trail_updated",
            {"require_payment_policy": require_payment},
        )
    except Exception:
        pass
    return {"ok": True, **policy}

