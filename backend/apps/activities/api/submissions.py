import logging
from django.contrib.auth import get_user_model
from django.http import HttpRequest
from ninja import File, UploadedFile
from ninja.errors import HttpError

from apps.authentication.security import auth_optional, auth_required
from ..schemas import DeveloperBugReportInput, StudentFeedbackInput, SubmissionInput
from ..services import SubmissionService
from .routers import activities_router

logger = logging.getLogger(__name__)
User = get_user_model()


@activities_router.get("/submissions/my", auth=auth_required)
def list_my_submissions(request: HttpRequest):
    """
    Lista histórico de submissões e atividades concluídas pelo usuário autenticado.
    """
    return SubmissionService.get_user_submissions(request.auth.username)


@activities_router.get("/submissions", auth=auth_required)
def list_submissions(request: HttpRequest):
    """
    Lista submissões do usuário autenticado.
    """
    return SubmissionService.get_user_submissions(request.auth.username)


@activities_router.post("/submissions", auth=auth_required)
def submit_activity(request: HttpRequest, payload: SubmissionInput):
    """
    Registra a conclusão de qualquer atividade ou quiz, concedendo XP e streak.
    """
    return SubmissionService.submit_activity(request.auth, payload.dict())


@activities_router.post("/student-feedback", auth=auth_required)
def submit_student_feedback(request: HttpRequest, payload: StudentFeedbackInput):
    """
    Permite que o aluno autenticado envie feedback sobre qualquer atividade.
    """
    from ..services import StudentFeedbackService

    username = getattr(request.auth, "username", "")
    student_name = payload.student_name or getattr(request.auth, "name", "") or username

    return StudentFeedbackService.create_feedback(
        student_username=username,
        data={
            **payload.dict(),
            "student_name": student_name,
        },
    )


@activities_router.get("/my-feedbacks", auth=auth_required)
def get_my_feedbacks(request: HttpRequest):
    """
    Retorna todos os feedbacks enviados pelo aluno autenticado e as respostas da Professora Tatiana.
    """
    from ..services import StudentFeedbackService

    username = getattr(request.auth, "username", "")
    return StudentFeedbackService.list_student_feedbacks(username)


@activities_router.post("/developer-bug-report", auth=auth_required)
def submit_developer_bug_report(request: HttpRequest, payload: DeveloperBugReportInput):
    """
    Permite que o aluno autenticado reporte um bug ou problema técnico diretamente para a equipe.
    """
    from ..services import DeveloperBugService

    user_info = {
        "username": getattr(request.auth, "username", ""),
        "name": getattr(request.auth, "name", "") or getattr(request.auth, "username", ""),
        "email": getattr(request.auth, "email", "") or "",
    }

    return DeveloperBugService.create_bug_report(user_info, payload.dict())


@activities_router.post("/upload-bug-screenshot", auth=auth_required)
def upload_bug_screenshot(request: HttpRequest, file: UploadedFile = File(...)):
    """
    Permite upload autenticado de captura de tela (imagens raster até 5 MB) para relatório de bug.
    """
    from ..services.assets import CloudinaryService

    allowed_mimes = {"image/jpeg", "image/png", "image/webp", "image/gif"}
    mime = (file.content_type or "").lower().split(";")[0].strip()
    if mime not in allowed_mimes:
        raise HttpError(400, "Formato inválido. Envie apenas JPG, PNG, WEBP ou GIF.")

    max_bytes = 5 * 1024 * 1024
    content = file.read(max_bytes + 1)
    if not content:
        raise HttpError(400, "Arquivo vazio.")
    if len(content) > max_bytes:
        raise HttpError(413, "A imagem deve ter no máximo 5 MB.")

    url = CloudinaryService.upload_file(content, file.name)
    return {"url": url}

