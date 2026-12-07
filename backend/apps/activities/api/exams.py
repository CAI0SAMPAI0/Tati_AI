import logging
from typing import Optional
from django.http import HttpRequest
from ninja.errors import HttpError

from apps.authentication.security import auth_required, require_teacher
from ..schemas import (
    TrimestralExamResultOut,
    TrimestralExamStartInput,
    TrimestralExamStartOut,
    TrimestralExamStatusOut,
    TrimestralExamSubmitInput,
)
from .routers import exams_router

logger = logging.getLogger(__name__)


@exams_router.get("/trimestral/status", response=TrimestralExamStatusOut, auth=auth_required)
@exams_router.get("/exams/trimestral/status", response=TrimestralExamStatusOut, auth=auth_required)
def get_trimestral_status(request: HttpRequest):
    """
    Retorna a elegibilidade do aluno para realizar o teste trimestral.
    Disponível exatamente após 3 meses desde o último teste concluído.
    Acesso temporariamente restrito aos usuários autorizados (programadores e professores).
    """
    from ..exams import TrimestralExamService
    return TrimestralExamService.get_status(request.auth)


@exams_router.post("/trimestral/start", response=TrimestralExamStartOut, auth=auth_required)
@exams_router.post("/exams/trimestral/start", response=TrimestralExamStartOut, auth=auth_required)
def start_trimestral_exam(request: HttpRequest, payload: Optional[TrimestralExamStartInput] = None):
    """
    Inicia um novo exame trimestral com 8 a 15 questões balanceadas (reading, grammar, vocabulary).
    Se o aluno já tiver um exame em andamento, recupera o mesmo sem gerar novo.
    """
    from ..exams import TrimestralExamService, is_user_authorized

    if not is_user_authorized(request.auth):
        raise HttpError(403, "Os exames trimestrais estão em fase de testes e serão liberados em breve para todos os alunos.")

    data = payload or TrimestralExamStartInput()
    num_questions = int(getattr(data, "num_questions", 10) or 10)
    force = bool(getattr(data, "force", False)) and bool(getattr(request.auth, "is_teacher", False))

    try:
        return TrimestralExamService.start_or_get_exam(request.auth, num_questions=num_questions, force=force)
    except PermissionError as pe:
        raise HttpError(403, str(pe))
    except ValueError as ve:
        raise HttpError(400, str(ve))
    except Exception as e:
        logger.error(f"[ExamsAPI] Erro ao iniciar exame trimestral: {e}", exc_info=True)
        raise HttpError(500, f"Erro ao gerar exame trimestral: {e}")


@exams_router.get("/trimestral/current", response=TrimestralExamStartOut, auth=auth_required)
@exams_router.get("/exams/trimestral/current", response=TrimestralExamStartOut, auth=auth_required)
def get_current_trimestral_exam(request: HttpRequest):
    """
    Recupera o exame em andamento do aluno se ele atualizar a tela.
    """
    from ..exams import TrimestralExamService, is_user_authorized

    if not is_user_authorized(request.auth):
        raise HttpError(403, "Acesso restrito.")

    current = TrimestralExamService.get_current_active_exam(request.auth)
    if not current:
        raise HttpError(404, "Nenhum exame trimestral em andamento no momento.")
    return current


@exams_router.post("/trimestral/submit", response=TrimestralExamResultOut, auth=auth_required)
@exams_router.post("/exams/trimestral/submit", response=TrimestralExamResultOut, auth=auth_required)
def submit_trimestral_exam(request: HttpRequest, payload: TrimestralExamSubmitInput):
    """
    Submete as respostas do exame trimestral, efetua a correção, pontua e agenda o próximo para 3 meses.
    """
    from ..exams import TrimestralExamService, is_user_authorized

    if not is_user_authorized(request.auth):
        raise HttpError(403, "Acesso restrito.")

    try:
        answers_list = [a.dict() for a in payload.answers]
        return TrimestralExamService.submit_exam(request.auth, payload.exam_id, answers_list)
    except PermissionError as pe:
        raise HttpError(403, str(pe))
    except ValueError as ve:
        raise HttpError(400, str(ve))
    except Exception as e:
        logger.error(f"[ExamsAPI] Erro ao submeter exame trimestral: {e}", exc_info=True)
        raise HttpError(500, f"Erro ao processar submissão do exame: {e}")


@exams_router.get("/trimestral/history", auth=auth_required)
@exams_router.get("/exams/trimestral/history", auth=auth_required)
def get_trimestral_history(request: HttpRequest):
    """
    Retorna o histórico de exames trimestrais concluídos pelo aluno.
    """
    from ..exams import TrimestralExamService
    return TrimestralExamService.get_history(request.auth)


@exams_router.post("/trimestral/reset", auth=auth_required)
@exams_router.post("/exams/trimestral/reset", auth=auth_required)
def reset_trimestral_exam(request: HttpRequest):
    """
    Endpoint restrito à equipe: reseta os exames do usuário para testes.
    """
    require_teacher(request.auth)
    from ..exams import TrimestralExamService

    TrimestralExamService.reset_user_exams(request.auth)
    return {"success": True, "message": "Exames trimestrais resetados com sucesso para testes."}


@exams_router.get("/trimestral/{exam_id}", auth=auth_required)
@exams_router.get("/exams/trimestral/{exam_id}", auth=auth_required)
def get_trimestral_exam_detail(request: HttpRequest, exam_id: str):
    """
    Retorna os detalhes completos de um exame trimestral para revisão pedagógica.
    """
    from ..exams import TrimestralExamService
    detail = TrimestralExamService.get_exam_detail(request.auth, exam_id)
    if not detail:
        raise HttpError(404, "Exame não encontrado.")
    return detail

