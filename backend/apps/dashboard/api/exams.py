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


@dashboard_router.get("/exams/overview", auth=auth_required)
def get_dashboard_exams_overview(
    request: HttpRequest,
    level: Optional[str] = None,
    search: Optional[str] = None,
):
    """
    Lista alunos filtrados por nível CEFR (A1..C2) com contagem de atividades Grammar..Reading
    verificadas via Playwright, exames pendentes de aprovação e histórico de respostas.
    """
    require_staff_user(request)
    from apps.activities.exams.admin_review import AdminExamReviewService
    return AdminExamReviewService.list_students_and_exams(level=level, search=search)


@dashboard_router.get("/exams/students/{username}", auth=auth_required)
def get_dashboard_student_exam_detail(request: HttpRequest, username: str):
    """
    Retorna detalhes completos de exames, questões para aprovação, atividades extraídas pelo Playwright
    e respostas completas de um aluno específico.
    """
    require_staff_user(request)
    from apps.activities.exams.admin_review import AdminExamReviewService
    try:
        return AdminExamReviewService.get_student_exam_detail(username)
    except ValueError as e:
        raise HttpError(404, str(e))


@dashboard_router.post("/exams/students/{username}/sync-activities", auth=auth_required)
def sync_dashboard_student_activities(
    request: HttpRequest,
    username: str,
    payload: Optional[ExamSyncInput] = None,
):
    """
    Aciona o Playwright para verificar e salvar no banco as questões, respostas corretas e textos
    das atividades concluídas pelo aluno no nível atual (Grammar até Reading).
    """
    require_staff_user(request)
    from apps.activities.exams.admin_review import AdminExamReviewService
    try:
        force = bool(payload.force_refresh) if payload else False
        return AdminExamReviewService.sync_student_activities(username, force_refresh=force)
    except ValueError as e:
        raise HttpError(404, str(e))


@dashboard_router.post("/exams/students/{username}/generate", auth=auth_required)
def generate_dashboard_student_exam(
    request: HttpRequest,
    username: str,
    payload: Optional[ExamGenerateInput] = None,
):
    """
    Synchronizes student trail and completed level activities and generates/regenerates the personalized exam.
    """
    require_staff_user(request)
    from apps.activities.exams.admin_review import AdminExamReviewService
    try:
        count = int(payload.num_questions or 10) if payload else 10
        phase_id = payload.phase_id if payload else None
        return AdminExamReviewService.generate_student_exam(
            username,
            num_questions=count,
            phase_id=phase_id,
        )
    except ValueError as e:
        raise HttpError(404, str(e))


@dashboard_router.post("/exams/students/{username}/reset", auth=auth_required)
def reset_dashboard_student_exam(
    request: HttpRequest,
    username: str,
    payload: Optional[ExamResetInput] = None,
):
    """
    Reseta o exame de um aluno caso a professora deseje liberar nova tentativa
    (mode='reopen' mantém questões aprovadas e libera refazer; mode='clear_all' zera ciclo; mode='delete_one' remove tentativa).
    """
    staff = require_staff_user(request)
    from apps.activities.exams.admin_review import AdminExamReviewService
    try:
        mode = (payload.mode or "clear_all") if payload else "clear_all"
        ex_id = payload.exam_id if payload else None
        return AdminExamReviewService.reset_student_exams(
            username=username,
            mode=mode,
            exam_id=ex_id,
            reviewer=staff.username,
        )
    except ValueError as e:
        raise HttpError(400, str(e))


@dashboard_router.patch("/exams/{exam_id}/questions/{question_id}/status", auth=auth_required)
def update_exam_question_status(
    request: HttpRequest,
    exam_id: str,
    question_id: str,
    payload: QuestionApprovalInput,
):
    """
    Aprova ou reprova uma questão específica de um exame no Dashboard.
    """
    staff = require_staff_user(request)
    from apps.activities.exams.admin_review import AdminExamReviewService
    try:
        return AdminExamReviewService.set_question_approval(
            exam_id=exam_id,
            question_id=question_id,
            approval_status=payload.approval_status,
            admin_notes=payload.admin_notes,
            reviewer=staff.username,
        )
    except ValueError as e:
        raise HttpError(400, str(e))


@dashboard_router.post("/exams/{exam_id}/approve-all", auth=auth_required)
def approve_all_exam_questions(
    request: HttpRequest,
    exam_id: str,
    payload: Optional[BulkApprovalInput] = None,
):
    """
    Aprova todas as questões de um exame em lote.
    """
    staff = require_staff_user(request)
    from apps.activities.exams.admin_review import AdminExamReviewService
    try:
        st = (payload.approval_status or "approved") if payload else "approved"
        return AdminExamReviewService.approve_all_questions(
            exam_id=exam_id,
            approval_status=st,
            reviewer=staff.username,
        )
    except ValueError as e:
        raise HttpError(400, str(e))


@dashboard_router.post("/exams/{exam_id}/questions/{question_id}/ai-improve", auth=auth_required)
def ai_improve_exam_question(
    request: HttpRequest,
    exam_id: str,
    question_id: str,
    payload: QuestionAIImproveInput,
):
    """
    Recebe o que alterar/melhorar sugerido pela admin, pede para a IA atualizar a questão na hora,
    persiste no banco e retorna imediatamente a questão atualizada.
    """
    staff = require_staff_user(request)
    from apps.activities.exams.admin_review import AdminExamReviewService
    try:
        return AdminExamReviewService.improve_question_realtime(
            exam_id=exam_id,
            question_id=question_id,
            suggestion=payload.suggestion,
            reviewer=staff.username,
        )
    except ValueError as e:
        raise HttpError(400, str(e))
    except RuntimeError as e:
        raise HttpError(502, str(e))


@dashboard_router.patch("/exams/{exam_id}/questions/{question_id}", auth=auth_required)
def manual_edit_exam_question(
    request: HttpRequest,
    exam_id: str,
    question_id: str,
    payload: QuestionManualUpdateInput,
):
    """
    Permite edição manual direta da questão pela admin caso deseje ajustar texto/opções manualmente.
    """
    staff = require_staff_user(request)
    from apps.activities.exams.admin_review import AdminExamReviewService
    try:
        return AdminExamReviewService.manual_update_question(
            exam_id=exam_id,
            question_id=question_id,
            updates=payload.dict(exclude_unset=True),
            reviewer=staff.username,
        )
    except ValueError as e:
        raise HttpError(400, str(e))


@dashboard_router.post("/exams/{exam_id}/grade", auth=auth_required)
def grade_exam_by_teacher(
    request: HttpRequest,
    exam_id: str,
    payload: ExamTeacherGradeInput,
):
    """
    Permite à professora Tatiana lançar ou alterar a nota manual e o feedback do exame,
    mantendo a nota original calculada pela IA para comparação e transparência pedagógica.
    """
    staff = require_staff_user(request)
    from apps.activities.exams.admin_review import AdminExamReviewService
    try:
        return AdminExamReviewService.teacher_grade_exam(
            exam_id=exam_id,
            teacher_score=payload.teacher_score,
            teacher_feedback=payload.teacher_feedback,
            question_comments=payload.question_comments,
            teacher_username=staff.username,
            passed=payload.passed,
            clear_score=bool(payload.clear_score),
        )
    except ValueError as e:
        raise HttpError(400, str(e))

