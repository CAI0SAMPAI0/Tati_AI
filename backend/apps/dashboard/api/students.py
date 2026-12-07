import json
import os
from typing import Any, Dict, List, Optional
from ninja import File, Form, UploadedFile
from ninja.errors import HttpError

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


@dashboard_router.get("/students", auth=auth_required)
def get_students(
    request: HttpRequest, search: Optional[str] = None, level: Optional[str] = None
):
    """
    Lista todos os estudantes matriculados com metadados pedagógicos.
    """
    require_staff_user(request)
    return DashboardService.get_students_list(search, level)


@dashboard_router.get("/students/{username}", auth=auth_required)
def get_student_detail(request: HttpRequest, username: str):
    """
    Retorna os detalhes pedagógicos completos de um estudante específico.
    """
    require_staff_user(request)
    return DashboardService.get_student_detail(username)


@dashboard_router.get("/students/{username}/analytics", auth=auth_required)
def get_student_analytics(request: HttpRequest, username: str):
    """
    Retorna analíticos detalhados de progresso e engajamento do aluno.
    """
    require_staff_user(request)
    return DashboardService.get_student_detail_analytics(username)


@dashboard_router.get("/students/{username}/activity-progress", auth=auth_required)
def get_student_activity_progress(request: HttpRequest, username: str):
    """
    Retorna histórico de submissões e atividades do aluno.
    """
    require_staff_user(request)
    return DashboardService.get_student_activity_progress(username)


@dashboard_router.get("/students/{username}/insight", auth=auth_required)
def get_student_insight(
    request: HttpRequest,
    username: str,
    lang: str = "en-US",
    force_refresh: bool = False,
):
    """
    Gera parecer pedagógico com IA sobre a performance recente do aluno.
    """
    require_staff_user(request)
    return DashboardService.get_student_insight(
        username, lang, force_refresh=force_refresh
    )


@dashboard_router.get("/students/{username}/insight/stream", auth=auth_required)
def stream_student_insight(
    request: HttpRequest,
    username: str,
    lang: str = "en-US",
    force_refresh: bool = False,
):
    """
    Transmite parecer pedagógico em tempo real via Server-Sent Events (SSE)
    ou retorna instantaneamente do cache Redis.
    """
    require_staff_user(request)
    from django.http import StreamingHttpResponse

    def event_generator():
        yield f"data: {json.dumps({'type': 'start', 'username': username})}\n\n"
        result = DashboardService.get_student_insight(
            username, lang, force_refresh=force_refresh
        )
        insight_text = str(result.get("insight") or "")
        chunk_size = 18
        for idx in range(0, len(insight_text), chunk_size):
            piece = insight_text[idx : idx + chunk_size]
            yield f"data: {json.dumps({'type': 'token', 'delta': piece})}\n\n"
        yield f"data: {json.dumps({'type': 'done', 'insight': insight_text})}\n\n"

    response = StreamingHttpResponse(
        event_generator(), content_type="text/event-stream"
    )
    response["Cache-Control"] = "no-cache"
    response["X-Accel-Buffering"] = "no"
    return response


@dashboard_router.get("/students/{username}/grammar-errors", auth=auth_required)
def get_student_grammar_errors(
    request: HttpRequest, username: str, lang: str = "en-US"
):
    """
    Retorna análise de pontos de melhoria gramaticais do aluno.
    """
    require_staff_user(request)
    return DashboardService.get_student_grammar_errors(username, lang)


@dashboard_router.get("/students/{username}/recommendations", auth=auth_required)
def get_student_recommendations(
    request: HttpRequest, username: str, lang: str = "en-US"
):
    """
    Retorna tópicos e módulos recomendados para o perfil do estudante.
    """
    require_staff_user(request)
    return DashboardService.get_student_recommendations(username, lang)


@dashboard_router.get("/students/{username}/pronunciation-practice", auth=auth_required)
def get_student_pronunciation_practice(
    request: HttpRequest, username: str
):
    """
    Retorna se o estudante praticou pelo Pronunciation Practice no dia.
    """
    require_staff_user(request)
    return DashboardService.get_student_pronunciation_practice(username)


@dashboard_router.put("/students/{username}", auth=auth_required)
def update_student(request: HttpRequest, username: str, payload: StudentUpdateInput):
    """
    Atualiza nível ou prompt pedagógico do estudante.
    """
    require_staff_user(request)
    return DashboardService.update_student(username, payload.dict())


@dashboard_router.post("/students/{username}/nudge", auth=auth_required)
def nudge_student(request: HttpRequest, username: str, payload: StudentNudgeInput):
    """
    Envia aviso de engajamento para o estudante (chat, email, WhatsApp e in-app).
    """
    require_staff_user(request)
    return DashboardService.nudge_student(username, payload.message, sender_user=request.auth)


@dashboard_router.delete("/students/{username}", auth=auth_required)
def delete_student(request: HttpRequest, username: str):
    """
    Remove o estudante e seus dados pedagógicos.
    """
    require_staff_user(request)
    return DashboardService.delete_student(username)


@dashboard_router.get("/feedbacks", auth=auth_required)
def get_student_feedbacks(
    request: HttpRequest,
    level: Optional[str] = None,
    area: Optional[str] = None,
    student: Optional[str] = None,
    status: Optional[str] = None,
):
    """
    Retorna feedbacks recebidos dos alunos filtrados por nível CEFR, área/categoria e aluno.
    """
    require_staff_user(request)
    from apps.activities.services import StudentFeedbackService
    return StudentFeedbackService.list_feedbacks(
        level=level,
        area=area,
        student=student,
        status=status,
    )


@dashboard_router.patch("/feedbacks/{feedback_id}", auth=auth_required)
def update_student_feedback(
    request: HttpRequest,
    feedback_id: str,
    payload: FeedbackUpdateInput,
):
    """
    Atualiza status (ex: reviewed, resolved) ou adiciona resposta da professora Tatiana.
    """
    require_staff_user(request)
    from apps.activities.services import StudentFeedbackService
    return StudentFeedbackService.update_feedback(feedback_id, payload.dict(exclude_unset=True))

