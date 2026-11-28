import json
import os
from typing import List, Optional, Any, Dict
from ninja import Router, File, Form, UploadedFile
from django.http import HttpRequest as DjangoHttpRequest
from ninja.errors import HttpError
from pydantic import BaseModel, Field

from apps.authentication.models import User
from apps.authentication.security import auth_required
from .schemas import WeeklyActivityReportOut
from .services import DashboardService


class HttpRequest(DjangoHttpRequest):
    auth: User


dashboard_router = Router(tags=["Teacher Tati Dashboard & Administration"])


def require_staff_user(request: HttpRequest):
    user = request.auth
    if not user or not (user.is_teacher or user.is_programmer):
        raise HttpError(403, "Acesso restrito à Professora Tatiana e Administrador.")
    return user


def require_programmer_user(request: HttpRequest):
    user = request.auth
    if not user or not user.is_programmer:
        raise HttpError(403, "Acesso restrito ao Programador / Administrador.")
    return user


def require_strict_programador_user(request: HttpRequest):
    """
    Restringe acesso EXCLUSIVAMENTE ao usuário programador (bloqueia professores e outros admins).
    """
    user = request.auth
    role_clean = str(getattr(user, "role", "") or "").lower().strip()
    username_clean = str(getattr(user, "username", "") or "").lower().strip()
    if not user or not (role_clean == "programador" or username_clean == "programador"):
        raise HttpError(403, "Acesso restrito exclusivamente ao Programador.")
    return user


#    ESTATÍSTICAS RÁPIDAS & OVERVIEW                                    


@dashboard_router.get("/stats", auth=auth_required)
def get_stats(request: HttpRequest):
    """
    Estatísticas rápidas para o overview do dashboard.
    """
    require_staff_user(request)
    return DashboardService.get_stats()


@dashboard_router.get("/stats/my", auth=auth_required)
def get_my_stats(request: HttpRequest):
    """
    Estatísticas do aluno/professor logado.
    """
    return DashboardService.get_my_stats(request.auth.username)


@dashboard_router.get("/reports/overview", auth=auth_required)
@dashboard_router.get("/metrics", auth=auth_required)
def get_reports_overview(request: HttpRequest):
    """
    Visão geral de relatórios pedagógicos e engajamento com dados reais do banco.
    """
    require_staff_user(request)
    return DashboardService.get_reports_overview()


@dashboard_router.get("/weekly-activity", response=WeeklyActivityReportOut, auth=auth_required)
def get_weekly_activity(request: HttpRequest, week_offset: int = 0):
    """
    Relatório semanal de engajamento agrupado por modalidade detalhada
    (Grammar, Reading, Listening, Pronunciation, Speaking, Vocabulary, Flashcards, Games, Musics, News, Exams, Other)
    respeitando o fuso horário de Brasília (America/Sao_Paulo) e incluindo comparativo com a semana anterior.
    """
    require_staff_user(request)
    return DashboardService.get_weekly_activity(week_offset=week_offset)


@dashboard_router.get("/difficulties", auth=auth_required)
def get_difficulties(request: HttpRequest):
    """
    Distribuição de alunos por nível CEFR (A1 a C2).
    """
    require_staff_user(request)
    return DashboardService.get_difficulties_stats()


@dashboard_router.get("/buyers", auth=auth_required)
def get_buyers(request: HttpRequest):
    """
    Lista todos os compradores de materiais do Hub.
    """
    require_staff_user(request)
    return DashboardService.get_buyers_list()


def _inspect_celery_live(timeout: float = 1.5) -> Dict[str, Any]:
    """Consulta real aos workers Celery ativos (com fallback seguro se o broker estiver offline)."""
    use_celery = os.getenv("USE_CELERY", "true").lower() in ("true", "1")
    workers_out: List[Dict[str, Any]] = []
    if not use_celery:
        return {
            "status": "disabled",
            "use_celery": False,
            "celery": "disabled",
            "worker": "disabled",
            "workers": [],
        }

    try:
        from app.celery import app as celery_app

        insp = celery_app.control.inspect(timeout=timeout)
        pong = insp.ping() or {}
        active_map = insp.active() or {} if pong else {}
        for w_name in pong.keys():
            tasks = active_map.get(w_name) or []
            workers_out.append(
                {
                    "worker": w_name,
                    "active_tasks": len(tasks),
                    "status": "online",
                }
            )
        if workers_out:
            return {
                "status": "healthy",
                "use_celery": True,
                "celery": "running",
                "worker": "active",
                "workers": workers_out,
            }
        return {
            "status": "degraded",
            "use_celery": True,
            "celery": "no_workers",
            "worker": "offline",
            "workers": [],
        }
    except Exception as exc:
        return {
            "status": "degraded",
            "use_celery": True,
            "celery": "error",
            "worker": "unreachable",
            "error": str(exc)[:180],
            "workers": [],
        }


@dashboard_router.get("/celery/health", auth=auth_required)
def get_celery_health(request: HttpRequest):
    """
    Verifica a saúde real do worker Celery e filas em segundo plano (exclusivo Programador).
    """
    require_strict_programador_user(request)
    return _inspect_celery_live(timeout=1.5)


@dashboard_router.get("/system/health", auth=auth_required)
def get_system_health(request: HttpRequest, force_colab: bool = False):
    """
    Painel unificado de infraestrutura (exclusivo Programador):
    PostgreSQL + pgvector, Redis, Celery Worker, Google Colab Pro, WAHA WhatsApp,
    Backup diário offsite (Google Drive) e Telemetria de IA.
    """
    import time
    from django.core.cache import cache
    from django.db import connection
    from apps.notifications.waha_service import WahaService
    from shared.ai_metrics import get_ai_metrics_summary
    from shared.backup_drive import read_backup_status
    from shared.colab_runner import ColabRunner

    require_strict_programador_user(request)

    # 1. PostgreSQL + pgvector coverage
    db_info: Dict[str, Any] = {"status": "ok", "latency_ms": 0.0, "pgvector_chunks": 0, "pgvector_with_embedding": 0}
    t0 = time.perf_counter()
    try:
        with connection.cursor() as cur:
            cur.execute("SELECT 1")
            db_info["latency_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)
            if connection.vendor == "postgresql":
                try:
                    cur.execute(
                        """
                        SELECT COUNT(*), COUNT(embedding)
                        FROM cefr_documents
                        WHERE COALESCE(metadata->>'type', '') <> 'extracted_topics_cache';
                        """
                    )
                    r = cur.fetchone()
                    if r:
                        db_info["pgvector_chunks"] = int(r[0] or 0)
                        db_info["pgvector_with_embedding"] = int(r[1] or 0)
                except Exception:
                    pass
    except Exception as exc:
        db_info["status"] = "error"
        db_info["error"] = str(exc)[:180]

    # 2. Redis
    redis_info: Dict[str, Any] = {"status": "ok", "latency_ms": 0.0}
    t1 = time.perf_counter()
    try:
        cache.set("tati:health:ping", "1", timeout=15)
        ok_val = cache.get("tati:health:ping")
        redis_info["latency_ms"] = round((time.perf_counter() - t1) * 1000.0, 2)
        if ok_val != "1":
            redis_info["status"] = "degraded"
    except Exception as exc:
        redis_info["status"] = "error"
        redis_info["error"] = str(exc)[:180]

    # 3. Celery
    celery_info = _inspect_celery_live(timeout=1.2)

    # 4. Google Colab Pro CLI
    colab_info = ColabRunner.check_health(force_refresh=force_colab)

    # 5. WAHA WhatsApp
    waha_info: Dict[str, Any] = {"status": "STOPPED", "sessions": []}
    try:
        sessions = WahaService.get_sessions() or []
        waha_info["sessions"] = [
            {"name": s.get("name", "default"), "status": s.get("status", "UNKNOWN")}
            for s in sessions
            if isinstance(s, dict)
        ]
        if waha_info["sessions"]:
            waha_info["status"] = waha_info["sessions"][0]["status"]
    except Exception as exc:
        waha_info["status"] = "ERROR"
        waha_info["error"] = str(exc)[:180]

    # 6. Backup offsite (Google Drive + local)
    backup_info = read_backup_status()

    # 7. AI usage & latency telemetry (rolling 48h window)
    ai_metrics = get_ai_metrics_summary()

    return {
        "database": db_info,
        "redis": redis_info,
        "celery": celery_info,
        "colab": colab_info,
        "waha": waha_info,
        "backup": backup_info,
        "ai_metrics": ai_metrics,
    }


@dashboard_router.post("/system/colab-test", auth=auth_required)
def test_colab_connection(request: HttpRequest):
    """Testa autenticação do Google Colab CLI em tempo real (exclusivo Programador)."""
    from shared.colab_runner import ColabRunner

    require_strict_programador_user(request)
    return ColabRunner.check_health(force_refresh=True)


#    GERENCIAMENTO DE ALUNOS                                            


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


class StudentUpdateInput(BaseModel):
    level: Optional[str] = None
    custom_prompt: Optional[str] = None
    whatsapp_number: Optional[str] = None
    phone: Optional[str] = None
    allow_whatsapp_notifications: Optional[bool] = None


class StudentNudgeInput(BaseModel):
    message: str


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



# Trilhas de aprendizado e exame da fase



class TrailSaveInput(BaseModel):
    trail: Dict[str, Any]


class TrailTemplateInput(BaseModel):
    level: str = "B1"


class TrailUnlockBossInput(BaseModel):
    phase_id: str


class TrailGenerateExamInput(BaseModel):
    phase_id: Optional[str] = None
    num_questions: Optional[int] = 10


class TrailCloneInput(BaseModel):
    target_usernames: List[str]
    selected_phase_ids: Optional[List[str]] = None
    selected_step_ids: Optional[List[str]] = None
    mode: Optional[str] = "replace"
    source_trail: Optional[Dict[str, Any]] = None


class TrailStepToggleInput(BaseModel):
    phase_id: Optional[str] = ""
    step_id: str
    is_completed: Optional[bool] = None


class TrailAccessInput(BaseModel):
    is_unlocked: bool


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
    from apps.users.learning_trails import TRAIL_TEMPLATES
    return {"success": True, "templates": TRAIL_TEMPLATES}


@dashboard_router.get("/students/{username}/trail", auth=auth_required)
def get_student_trail_admin(request: HttpRequest, username: str):
    """
    Retorna a trilha de aprendizagem do aluno para visualização e edição da professora.
    """
    require_staff_user(request)
    from django.core.cache import cache
    from apps.users.learning_trails import LearningTrailService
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
    from apps.users.learning_trails import LearningTrailService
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
    from apps.users.learning_trails import LearningTrailService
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
    from apps.users.learning_trails import LearningTrailService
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
    from apps.users.learning_trails import LearningTrailService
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
    from apps.users.learning_trails import LearningTrailService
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
    from apps.users.learning_trails import LearningTrailService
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
    from apps.users.learning_trails import LearningTrailService
    return LearningTrailService.reset_student_trail(
        teacher_user=request.auth,
        student_username=username,
    )



from pydantic import BaseModel


class FlashcardDeckInput(BaseModel):
    title: Optional[str] = None
    level: Optional[str] = None
    levels: Optional[Any] = None
    description: Optional[str] = None
    flashcards: Optional[List[Dict[str, Any]]] = None
    cards: Optional[List[Dict[str, Any]]] = None
    is_published: Optional[bool] = None


class FlashcardBulkActionInput(BaseModel):
    deck_ids: List[str] = []
    action: Optional[str] = None
    is_published: Optional[bool] = None


#    FLASHCARDS ADMIN                                                   


@dashboard_router.get("/flashcards", auth=auth_required)
def get_admin_flashcards(request: HttpRequest):
    """
    Lista todos os baralhos de flashcards (Módulos e Decks CEFR) para o painel.
    """
    require_staff_user(request)
    return DashboardService.get_flashcards_admin()


@dashboard_router.post("/flashcards", auth=auth_required)
def create_flashcard_deck(request: HttpRequest, payload: FlashcardDeckInput):
    """
    Cria um novo baralho de flashcards na plataforma.
    """
    require_staff_user(request)
    return DashboardService.create_flashcard_deck(payload.dict())


class FlashcardAIGenerateInput(BaseModel):
    theme: str
    level: Optional[str] = "B1"
    levels: Optional[List[str]] = []
    count: Optional[int] = 10
    with_images: Optional[bool] = True


@dashboard_router.post("/flashcards/upload-image", auth=auth_required)
def upload_dashboard_flashcard_image(request: HttpRequest, file: UploadedFile = File(...)):
    """
    Faz upload de imagem de flashcard para o Cloudinary a partir do painel administrativo.
    """
    require_staff_user(request)
    from apps.activities.assets_service import CloudinaryService

    content = file.read()
    url = CloudinaryService.upload_file(content, file.name)
    return {"url": url}


@dashboard_router.post("/flashcards/generate-ai", auth=auth_required)
def generate_dashboard_flashcards_ai(request: HttpRequest, payload: FlashcardAIGenerateInput):
    """
    Gera prévia de flashcards visuais (frente = palavra/frase; verso = imagem real) para o editor do Dashboard.
    """
    require_staff_user(request)
    from django.conf import settings
    from shared.prompt_manager import PromptManager
    from apps.activities.generator import CEFRGeneratorService, validate_flashcard_data
    from apps.activities.image_service import ImageResolverService

    theme = (payload.theme or "").strip()
    if not theme:
        raise HttpError(400, "Theme is required.")

    lvl = ((payload.levels[0] if payload.levels else payload.level) or "B1").strip().upper()
    count = max(1, min(int(payload.count or 10), 50))

    client = CEFRGeneratorService._get_groq_client()
    raw_items: List[Dict[str, Any]] = []
    if client:
        prompt = PromptManager.get_prompt(
            "cefr_activity_generator",
            section="Flashcards Generator",
            count=count,
            lvl=lvl,
            topic=theme,
            ref_context="",
        )
        configured_model = getattr(settings, "GROQ_MODEL", "openai/gpt-oss-120b")
        for m_candidate in [configured_model, "openai/gpt-oss-120b", "openai/gpt-oss-20b"]:
            try:
                res = client.chat.completions.create(
                    model=m_candidate,
                    messages=[{"role": "user", "content": prompt}],
                    response_format={"type": "json_object"},
                    temperature=0.3,
                )
                parsed = json.loads(res.choices[0].message.content)
                items = parsed.get("flashcards", [])
                if items:
                    raw_items = items
                    break
            except Exception:
                continue

    results = []
    seen = set()
    fallback_pool = [
        "Airport", "Restaurant", "Kitchen", "Doctor", "Passport",
        "Luggage", "Sunny", "Schedule", "Breakfast", "Coffee",
        "Mountain", "Computer", "Guitar", "Living room", "Jacket",
    ]
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        clean_candidate = {
            "front": item.get("front"),
            "image_search_query": item.get("image_search_query"),
            "image_prompt": item.get("image_prompt"),
        }
        ok, _ = validate_flashcard_data(clean_candidate)
        if not ok:
            continue
        front = str(clean_candidate["front"]).strip()
        if front.lower() in seen:
            continue
        seen.add(front.lower())
        raw_distractors = item.get("distractors") or item.get("options") or []
        distractors = [
            str(d).strip()
            for d in (raw_distractors if isinstance(raw_distractors, list) else [])
            if str(d).strip() and str(d).strip().lower() != front.lower()
        ][:3]
        for cand in fallback_pool:
            if len(distractors) >= 3:
                break
            if cand.lower() != front.lower() and all(cand.lower() != d.lower() for d in distractors):
                distractors.append(cand)
        options = [front] + distractors[:3]
        img_url = ImageResolverService.resolve_image(
            term=front,
            topic=theme,
            search_query=(clean_candidate.get("image_search_query") or "").strip() or None,
            visual_prompt=(clean_candidate.get("image_prompt") or "").strip() or None,
        )
        results.append({
            "front": front,
            "image_url": img_url,
            "image_prompt": (clean_candidate.get("image_prompt") or "").strip(),
            "options": options,
            "distractors": distractors[:3],
        })
        if len(results) >= count:
            break

    return {"success": True, "flashcards": results}


@dashboard_router.post("/flashcards/bulk", auth=auth_required)
@dashboard_router.put("/flashcards/bulk", auth=auth_required)
@dashboard_router.patch("/flashcards/bulk", auth=auth_required)
def bulk_flashcard_decks(request: HttpRequest, payload: FlashcardBulkActionInput):
    """
    Atualiza status (publicado/rascunho) ou exclui múltiplos baralhos de flashcards em lote.
    """
    require_staff_user(request)
    is_del = (payload.action or "").lower() == "delete"
    is_pub = (
        payload.is_published
        if payload.is_published is not None
        else ((payload.action or "").lower() == "publish")
    )
    return DashboardService.bulk_flashcard_decks(
        deck_ids=payload.deck_ids,
        is_published=None if is_del else bool(is_pub),
        delete=is_del,
    )


@dashboard_router.put("/flashcards/{deck_id}", auth=auth_required)
@dashboard_router.patch("/flashcards/{deck_id}", auth=auth_required)
@dashboard_router.post("/flashcards/{deck_id}", auth=auth_required)
def update_flashcard_deck(
    request: HttpRequest, deck_id: str, payload: FlashcardDeckInput
):
    """
    Atualiza um baralho de flashcards existente.
    """
    require_staff_user(request)
    return DashboardService.update_flashcard_deck(
        deck_id, payload.dict(exclude_unset=True)
    )


@dashboard_router.delete("/flashcards/{deck_id}", auth=auth_required)
def delete_flashcard_deck(request: HttpRequest, deck_id: str):
    """
    Remove um baralho de flashcards da plataforma.
    """
    require_staff_user(request)
    return DashboardService.delete_flashcard_deck(deck_id)


#    SIMULAÇÕES ADMIN                                                   


class SimulationInput(BaseModel):
    name: Optional[str] = "Nova Simulação"
    description: Optional[str] = ""
    difficulty: Optional[str] = "all"
    levels: Optional[List[str]] = []
    system_prompt: Optional[str] = ""
    emoji: Optional[str] = "🎭"
    is_published: Optional[bool] = True
    is_active: Optional[bool] = True
    initial_message: Optional[str] = ""


@dashboard_router.get("/simulations", auth=auth_required)
def get_admin_simulations(request: HttpRequest, limit: int = 200, offset: int = 0):
    """
    Lista todos os cenários de simulação para o painel de controle.
    """
    require_staff_user(request)
    return DashboardService.get_all_simulations(limit=limit, offset=offset)


@dashboard_router.get("/simulations/{simulation_id}", auth=auth_required)
def get_simulation_detail(request: HttpRequest, simulation_id: str):
    """
    Retorna os detalhes de um cenário de simulação específico.
    """
    require_staff_user(request)
    return DashboardService.get_simulation_detail(simulation_id)


@dashboard_router.post("/simulations", auth=auth_required)
def create_simulation(request: HttpRequest, payload: SimulationInput):
    """
    Cria um novo cenário de simulação no sistema.
    """
    require_staff_user(request)
    return DashboardService.create_simulation(payload.dict())


@dashboard_router.put("/simulations/{simulation_id}", auth=auth_required)
def update_simulation(
    request: HttpRequest, simulation_id: str, payload: SimulationInput
):
    """
    Atualiza um cenário de simulação existente.
    """
    require_staff_user(request)
    return DashboardService.update_simulation(simulation_id, payload.dict())


@dashboard_router.delete("/simulations/{simulation_id}", auth=auth_required)
def delete_simulation(request: HttpRequest, simulation_id: str):
    """
    Exclui um cenário de simulação do sistema.
    """
    require_staff_user(request)
    return DashboardService.delete_simulation(simulation_id)


#    GAMES ADMIN (WORDWALL)                                             


class GameInput(BaseModel):
    title: Optional[str] = ""
    description: Optional[str] = ""
    wordwall_url: Optional[str] = ""
    levels: Optional[Any] = ["ALL"]
    is_published: Optional[bool] = True


@dashboard_router.get("/games", auth=auth_required)
def get_admin_games(request: HttpRequest):
    """
    Lista todos os jogos interativos (Wordwall) cadastrados no painel.
    """
    require_staff_user(request)
    return DashboardService.get_games_admin()


@dashboard_router.post("/games", auth=auth_required)
def create_game(request: HttpRequest, payload: GameInput):
    """
    Cadastra um novo jogo interativo do Wordwall.
    """
    require_staff_user(request)
    return DashboardService.create_game(payload.dict())


@dashboard_router.put("/games/{game_id}", auth=auth_required)
def update_game(request: HttpRequest, game_id: str, payload: GameInput):
    """
    Atualiza dados de um jogo interativo do Wordwall.
    """
    require_staff_user(request)
    return DashboardService.update_game(game_id, payload.dict())


@dashboard_router.delete("/games/{game_id}", auth=auth_required)
def delete_game(request: HttpRequest, game_id: str):
    """
    Remove um jogo interativo do sistema.
    """
    require_staff_user(request)
    return DashboardService.delete_game(game_id)


#    NEWS ADMIN (NOTÍCIAS EM INGLÊS)                                    


class NewsInput(BaseModel):
    title: Optional[str] = ""
    url: Optional[str] = ""
    description: Optional[str] = ""
    levels: Optional[Any] = ["ALL"]
    thumbnail_url: Optional[str] = None
    is_published: Optional[bool] = True


@dashboard_router.get("/news", auth=auth_required)
def get_admin_news(request: HttpRequest):
    """
    Lista todas as notícias em inglês cadastradas para o painel.
    """
    require_staff_user(request)
    return DashboardService.get_news_admin()


@dashboard_router.post("/news", auth=auth_required)
def create_news(request: HttpRequest, payload: NewsInput):
    """
    Cadastra uma nova notícia ou reel em inglês.
    """
    require_staff_user(request)
    return DashboardService.create_news(payload.dict())


@dashboard_router.put("/news/{news_id}", auth=auth_required)
def update_news(request: HttpRequest, news_id: str, payload: NewsInput):
    """
    Atualiza os dados de uma notícia existente.
    """
    require_staff_user(request)
    return DashboardService.update_news(news_id, payload.dict())


@dashboard_router.delete("/news/{news_id}", auth=auth_required)
def delete_news(request: HttpRequest, news_id: str):
    """
    Remove uma notícia do sistema.
    """
    require_staff_user(request)
    return DashboardService.delete_news(news_id)


#    WAHA (WHATSAPP SESSIONS)                                           


@dashboard_router.get("/waha/sessions", auth=auth_required)
def get_waha_sessions(request: HttpRequest):
    """
    Retorna as sessões ativas do WhatsApp no WAHA.
    """
    require_staff_user(request)
    from apps.notifications.waha_service import WahaService

    return WahaService.get_sessions()


@dashboard_router.post("/waha/session/start", auth=auth_required)
def start_waha_session(request: HttpRequest):
    """
    Inicia uma sessão do WhatsApp no WAHA.
    """
    require_staff_user(request)
    from apps.notifications.waha_service import WahaService
    body = {}
    if request.body:
        try:
            body = json.loads(request.body.decode("utf-8"))
        except Exception:
            pass

    user = request.auth
    session_name = body.get("session") or (
        getattr(user, "username", "default") if user else "default"
    )
    res = WahaService.start_session(session_name)
    try:
        from apps.notifications.realtime import notify_teacher
        notify_teacher("waha_session_updated", {"session": session_name, "action": "start"})
    except Exception:
        pass
    return res


@dashboard_router.post("/waha/session/restart", auth=auth_required)
def restart_waha_session(request: HttpRequest):
    """
    Reinicia forçadamente uma sessão do WhatsApp no WAHA para gerar novo QR Code limpo.
    """
    require_staff_user(request)
    from apps.notifications.waha_service import WahaService
    body = {}
    if request.body:
        try:
            body = json.loads(request.body.decode("utf-8"))
        except Exception:
            pass

    user = request.auth
    session_name = body.get("session") or (
        getattr(user, "username", "default") if user else "default"
    )
    res = WahaService.restart_session(session_name)
    try:
        from apps.notifications.realtime import notify_teacher
        notify_teacher("waha_session_updated", {"session": session_name, "action": "restart"})
    except Exception:
        pass
    return res


@dashboard_router.post("/waha/session/stop", auth=auth_required)
def stop_waha_session(request: HttpRequest):
    """
    Para uma sessão do WhatsApp no WAHA.
    """
    require_staff_user(request)
    from apps.notifications.waha_service import WahaService
    body = {}
    if request.body:
        try:
            body = json.loads(request.body.decode("utf-8"))
        except Exception:
            pass

    user = request.auth
    session_name = body.get("session") or (
        getattr(user, "username", "default") if user else "default"
    )
    res = WahaService.stop_session(session_name)
    try:
        from apps.notifications.realtime import notify_teacher
        notify_teacher("waha_session_updated", {"session": session_name, "action": "stop"})
    except Exception:
        pass
    return res


@dashboard_router.get("/waha/session/qr")
def get_waha_session_qr(request: HttpRequest, session: Optional[str] = None, token: Optional[str] = None):
    """
    Obtém a imagem do QRCode para autenticação no WhatsApp sem cache.
    Permite autenticação via Bearer token no cabeçalho ou parâmetro de consulta 'token'.
    """
    from apps.notifications.waha_service import WahaService
    from apps.authentication.security import decode_token, User
    from django.http import HttpResponse

    user = getattr(request, "auth", None)
    if not user:
        raw_token = token
        if not raw_token:
            auth_hdr = request.headers.get("Authorization", "")
            if auth_hdr.startswith("Bearer "):
                raw_token = auth_hdr.split(" ", 1)[1].strip()
        if raw_token:
            try:
                payload = decode_token(raw_token)
                if payload and payload.get("sub"):
                    user = User.objects.filter(username=payload.get("sub")).first()
            except Exception:
                user = None

    is_authorized_staff = bool(
        user and (
            getattr(user, "is_staff", False)
            or getattr(user, "role", "") in ("staff", "admin", "teacher", "professora", "professor", "programador")
            or str(getattr(user, "username", "")).lower() in ("tatiana", "professor", "professora", "programador", "admin", "caio")
        )
    )
    if not is_authorized_staff:
        return HttpResponse(b"Unauthorized", content_type="text/plain", status=401)

    session_name = session or getattr(user, "username", "default") or "default"
    qr_bytes = WahaService.get_qr_image(session_name)
    if qr_bytes:
        resp = HttpResponse(qr_bytes, content_type="image/png")
        resp["Cache-Control"] = "no-cache, no-store, must-revalidate, max-age=0"
        resp["Pragma"] = "no-cache"
        resp["Expires"] = "0"
        return resp
    return HttpResponse(b"", content_type="image/png", status=404)


#    GERENCIAMENTO DE WHATSAPP DE ALUNOS                               


class StudentWhatsAppUpdateInput(BaseModel):
    whatsapp_number: Optional[str] = ""
    allow_whatsapp_notifications: Optional[bool] = True


@dashboard_router.get("/whatsapp/students", auth=auth_required)
def get_whatsapp_students(
    request: HttpRequest,
    search: Optional[str] = None,
    status: Optional[str] = None,
):
    """
    Lista estudantes com seus números de WhatsApp e status de notificações.
    """
    require_staff_user(request)
    return DashboardService.get_whatsapp_students(search=search, status_filter=status)


@dashboard_router.put("/whatsapp/students/{username}", auth=auth_required)
def update_student_whatsapp(
    request: HttpRequest, username: str, payload: StudentWhatsAppUpdateInput
):
    """
    Atualiza número de WhatsApp e preferência de notificações do estudante.
    """
    require_staff_user(request)
    return DashboardService.update_student(username, payload.dict())


@dashboard_router.post("/whatsapp/students/{username}/test", auth=auth_required)
def test_student_whatsapp(request: HttpRequest, username: str):
    """
    Dispara mensagem de teste para o WhatsApp do estudante via sessão @professor.
    """
    require_staff_user(request)
    return DashboardService.send_test_whatsapp_to_student(
        username, sender_user=request.auth
    )


#    FEEDBACKS DOS ALUNOS                                              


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


class FeedbackUpdateInput(BaseModel):
    status: Optional[str] = None
    teacher_reply: Optional[str] = None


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


#    EXAMES TRIMESTRAIS: VERIFICAÇÃO, IA EM TEMPO REAL & RESPOSTAS      


class ExamSyncInput(BaseModel):
    force_refresh: Optional[bool] = False


class ExamGenerateInput(BaseModel):
    num_questions: Optional[int] = 10
    phase_id: Optional[str] = None


class ExamResetInput(BaseModel):
    mode: Optional[str] = "clear_all"
    exam_id: Optional[str] = None


class QuestionApprovalInput(BaseModel):
    approval_status: str
    admin_notes: Optional[str] = None


class BulkApprovalInput(BaseModel):
    approval_status: Optional[str] = "approved"


class QuestionAIImproveInput(BaseModel):
    suggestion: str


class QuestionManualUpdateInput(BaseModel):
    question: Optional[str] = None
    reading_text: Optional[str] = None
    audio_text: Optional[str] = None
    options: Optional[List[str]] = None
    correct_answer: Optional[str] = None
    explanation: Optional[str] = None


class ExamTeacherGradeInput(BaseModel):
    teacher_score: Optional[float] = Field(default=None, ge=0, le=100)
    teacher_feedback: Optional[str] = None
    question_comments: Optional[Dict[str, Optional[str]]] = None
    passed: Optional[bool] = None
    clear_score: Optional[bool] = False
    approval_status: Optional[str] = None
    admin_notes: Optional[str] = None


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
    from apps.activities.admin_exam_review import AdminExamReviewService
    return AdminExamReviewService.list_students_and_exams(level=level, search=search)


@dashboard_router.get("/exams/students/{username}", auth=auth_required)
def get_dashboard_student_exam_detail(request: HttpRequest, username: str):
    """
    Retorna detalhes completos de exames, questões para aprovação, atividades extraídas pelo Playwright
    e respostas completas de um aluno específico.
    """
    require_staff_user(request)
    from apps.activities.admin_exam_review import AdminExamReviewService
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
    from apps.activities.admin_exam_review import AdminExamReviewService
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
    from apps.activities.admin_exam_review import AdminExamReviewService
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
    from apps.activities.admin_exam_review import AdminExamReviewService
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
    from apps.activities.admin_exam_review import AdminExamReviewService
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
    from apps.activities.admin_exam_review import AdminExamReviewService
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
    from apps.activities.admin_exam_review import AdminExamReviewService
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
    from apps.activities.admin_exam_review import AdminExamReviewService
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
    from apps.activities.admin_exam_review import AdminExamReviewService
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


#    DASHBOARD CONFIG: PER-ACCOUNT NOTION + HERMES AGENT + LIVE PROMPTS


class IntegrationsUpdateInput(BaseModel):
    notion: Optional[Dict[str, Any]] = None
    hermes: Optional[Dict[str, Any]] = None
    secrets: Optional[Dict[str, Optional[str]]] = None
    clear_secrets: Optional[List[str]] = None


class NotionTestInput(BaseModel):
    api_key: Optional[str] = None


class SetupVideoUpdateInput(BaseModel):
    title: Optional[str] = ""
    description: Optional[str] = ""
    video_url: str
    enabled: Optional[bool] = True


class HermesChatInput(BaseModel):
    message: str
    session_id: Optional[str] = None


class HermesSessionCreateInput(BaseModel):
    title: Optional[str] = ""


class HermesInstinctTestInput(BaseModel):
    api_url: Optional[str] = None
    api_key: Optional[str] = None
    protocol: Optional[str] = None


class PromptUpdateInput(BaseModel):
    content: str


@dashboard_router.get("/config/integrations", auth=auth_required)
def get_config_integrations(request: HttpRequest):
    """
    Returns the authenticated staff user's own isolated Notion + Hermes Agent config
    (Tatiana's workspace vs Programmer's sandbox — strictly per-account, cached in Redis).
    """
    staff = require_staff_user(request)
    from shared.integrations_service import StaffIntegrationsService

    return StaffIntegrationsService.get_public_config(staff)


@dashboard_router.put("/config/integrations", auth=auth_required)
def update_config_integrations(request: HttpRequest, payload: IntegrationsUpdateInput):
    """
    Updates ONLY the authenticated staff user's own Notion pages/keys and
    Hermes Agent model/provider/channel configuration and notifies open tabs via WebSocket.
    """
    staff = require_staff_user(request)
    from shared.integrations_service import StaffIntegrationsService

    res = StaffIntegrationsService.update_config(staff, payload.dict(exclude_unset=True))
    try:
        from apps.notifications.websocket import notify_user

        notify_user(
            staff.username,
            "dashboard_updated",
            {"section": "config", "action": "integrations_updated"},
        )
    except Exception:
        pass
    return res


@dashboard_router.post("/config/integrations/notion/test", auth=auth_required)
def test_config_notion(request: HttpRequest, payload: Optional[NotionTestInput] = None):
    """
    Tests the authenticated staff user's Notion API token live and returns
    accessible Notion pages/databases (with hierarchy & automatic subpage counts) for selection.
    """
    staff = require_staff_user(request)
    from shared.integrations_service import StaffIntegrationsService

    override_token = payload.api_key if payload else None
    return StaffIntegrationsService.test_notion_connection(staff, override_token=override_token)


@dashboard_router.get("/config/integrations/notion/pages", auth=auth_required)
def list_config_notion_pages(request: HttpRequest, refresh: bool = False):
    """
    Automatically fetches Notion pages/databases accessible with the user's saved Notion API key
    so Teacher Tatiana (or Programmer) can pick which pages Hermes can use (subpages automatic).
    """
    staff = require_staff_user(request)
    from shared.integrations_service import StaffIntegrationsService

    return StaffIntegrationsService.list_notion_pages(staff, refresh=bool(refresh))


@dashboard_router.get("/config/setup-video", auth=auth_required)
def get_config_setup_video(request: HttpRequest):
    """Returns the shared setup tutorial video pinned at the top of Config."""
    require_staff_user(request)
    from shared.integrations_service import StaffIntegrationsService

    return {"ok": True, "setup_video": StaffIntegrationsService.get_setup_tutorial_video()}


@dashboard_router.put("/config/setup-video", auth=auth_required)
def update_config_setup_video(request: HttpRequest, payload: SetupVideoUpdateInput):
    """Sets or updates the shared Config tutorial video URL/embed (Programmer/Admin only)."""
    prog = require_programmer_user(request)
    from shared.integrations_service import StaffIntegrationsService

    try:
        saved = StaffIntegrationsService.save_setup_tutorial_video(
            prog,
            video_url=payload.video_url,
            title=payload.title or "",
            description=payload.description or "",
            enabled=True if payload.enabled is None else bool(payload.enabled),
            source_type="link",
        )
    except ValueError as e:
        raise HttpError(400, str(e))
    try:
        from apps.notifications.websocket import notify_teacher

        notify_teacher("dashboard_updated", {"section": "config", "action": "setup_video_updated"})
    except Exception:
        pass
    return {"ok": True, "setup_video": saved}


@dashboard_router.get("/config/setup-video/upload-signature", auth=auth_required)
def get_config_setup_video_upload_signature(request: HttpRequest):
    """Returns signed Cloudinary direct-upload parameters for fast, zero-VPS-RAM tutorial video uploads (Programmer only)."""
    require_programmer_user(request)
    from shared.integrations_service import StaffIntegrationsService

    return StaffIntegrationsService.get_setup_video_upload_signature()


@dashboard_router.post("/config/setup-video/upload", auth=auth_required)
def upload_config_setup_video(
    request: HttpRequest,
    file: UploadedFile = File(...),
    title: str = Form(""),
    description: str = Form(""),
):
    """Streams a recorded setup tutorial video (.mp4/.webm/.mov) to disk and offloads CDN sync to Celery (Programmer only)."""
    prog = require_programmer_user(request)
    from shared.integrations_service import StaffIntegrationsService

    try:
        saved = StaffIntegrationsService.upload_setup_tutorial_video_streaming(
            prog,
            uploaded_file=file,
            title=title or "",
            description=description or "",
        )
    except ValueError as e:
        raise HttpError(400, str(e))
    try:
        from apps.notifications.websocket import notify_teacher

        notify_teacher("dashboard_updated", {"section": "config", "action": "setup_video_updated"})
    except Exception:
        pass
    return {"ok": True, "setup_video": saved}


@dashboard_router.delete("/config/setup-video", auth=auth_required)
def delete_config_setup_video(request: HttpRequest):
    """Removes the shared Config setup tutorial video (Programmer/Admin only)."""
    prog = require_programmer_user(request)
    from shared.integrations_service import StaffIntegrationsService

    res = StaffIntegrationsService.delete_setup_tutorial_video(prog)
    try:
        from apps.notifications.websocket import notify_teacher

        notify_teacher("dashboard_updated", {"section": "config", "action": "setup_video_updated"})
    except Exception:
        pass
    return res


@dashboard_router.get("/config/hermes/status", auth=auth_required)
def get_config_hermes_status(request: HttpRequest, refresh: bool = False):
    """
    Returns live Hermes Agent status, active profile, sessions, commands, and scheduled jobs
    for the authenticated staff user's isolated profile (cached 45s unless refresh=true).
    """
    staff = require_staff_user(request)
    from shared.hermes_service import HermesAgentService

    return HermesAgentService.get_status(staff, force_refresh=bool(refresh))


@dashboard_router.get("/config/hermes/commands", auth=auth_required)
def list_config_hermes_commands(request: HttpRequest):
    """Returns Telegram-style slash commands available in Hermes Manager chat."""
    require_staff_user(request)
    from shared.hermes_service import HermesAgentService

    return {"commands": HermesAgentService.get_slash_commands()}


@dashboard_router.get("/config/hermes/sessions", auth=auth_required)
def list_config_hermes_sessions(request: HttpRequest, refresh: bool = False):
    """Lists recent Hermes sessions for the authenticated user's profile."""
    staff = require_staff_user(request)
    from shared.hermes_service import HermesAgentService

    st = HermesAgentService.get_status(staff, force_refresh=bool(refresh))
    return {"ok": True, "sessions": st.get("sessions") or [], "gateway_online": bool(st.get("gateway_online"))}


@dashboard_router.post("/config/hermes/sessions", auth=auth_required)
def create_config_hermes_session(request: HttpRequest, payload: Optional[HermesSessionCreateInput] = None):
    """Starts a new clean Hermes session."""
    staff = require_staff_user(request)
    from shared.hermes_service import HermesAgentService

    title = payload.title if payload and payload.title else ""
    return HermesAgentService.create_session(staff, title=title)


@dashboard_router.get("/config/hermes/sessions/{session_id}", auth=auth_required)
def get_config_hermes_session_detail(request: HttpRequest, session_id: str):
    """Fetches full message transcript for a persisted Hermes session so the user can enter & continue it."""
    staff = require_staff_user(request)
    from shared.hermes_service import HermesAgentService

    try:
        return HermesAgentService.get_session_detail(staff, session_id)
    except ValueError as e:
        raise HttpError(400, str(e))


@dashboard_router.delete("/config/hermes/sessions/{session_id}", auth=auth_required)
def delete_config_hermes_session(request: HttpRequest, session_id: str):
    """Deletes a persisted Hermes session."""
    staff = require_staff_user(request)
    from shared.hermes_service import HermesAgentService

    try:
        return HermesAgentService.delete_session(staff, session_id)
    except ValueError as e:
        raise HttpError(400, str(e))


@dashboard_router.post("/config/hermes/sync", auth=auth_required)
def sync_config_hermes(request: HttpRequest):
    """
    Syncs the authenticated staff user's saved Notion pages, AI provider/model,
    API key, Telegram settings, and Tati_AI Telegram Bridge skill into Hermes.
    """
    staff = require_staff_user(request)
    from shared.hermes_service import HermesAgentService

    res = HermesAgentService.sync_profile_to_hermes(staff)
    try:
        from apps.notifications.websocket import notify_user

        notify_user(staff.username, "dashboard_updated", {"section": "config", "action": "hermes_synced"})
    except Exception:
        pass
    return res


@dashboard_router.post("/config/hermes/tool-bridge", auth=None)
def hermes_telegram_tool_bridge(request: HttpRequest):
    """
    Authenticated internal tool bridge called by Hermes Agent from Telegram (via tati_bridge.py skill)
    so Telegram conversations can directly list, inspect, create, edit Tati_AI flashcard decks,
    regenerate Colab GPU SDXL images, create Learning Trails/Simulations, and read selected Notion pages
    using the exact same per-account isolation & guardrails as Dashboard Chat.
    """
    import hmac
    from shared.hermes_service import HermesAgentService
    from shared.hermes_tati_tools import HermesTatiToolExecutor
    from shared.integrations_service import StaffIntegrationsService

    expected_key = HermesAgentService._get_api_key()
    if not expected_key:
        raise HttpError(503, "HERMES_API_KEY is not configured on the server.")

    auth_hdr = (request.headers.get("Authorization") or "").strip()
    provided_key = ""
    if auth_hdr.lower().startswith("bearer "):
        provided_key = auth_hdr[7:].strip()
    if not provided_key:
        provided_key = (request.headers.get("X-Hermes-Key") or "").strip()

    if not provided_key or not hmac.compare_digest(provided_key, expected_key):
        raise HttpError(401, "Invalid Hermes bridge API key.")

    try:
        raw_body = json.loads((request.body or b"{}").decode("utf-8"))
        action_obj = dict(raw_body) if isinstance(raw_body, dict) else {}
    except Exception:
        raise HttpError(400, "Invalid JSON payload.")
    profile_req = str(action_obj.pop("profile", "") or request.headers.get("X-Hermes-Profile") or "programador").strip().lower()

    # Resolve isolated staff account matching requested profile
    staff_user = None
    candidates = list(User.objects.filter(role__in=["programador", "professor", "teacher", "admin"]))
    for u in candidates:
        try:
            if HermesAgentService._resolve_profile_name(u) == profile_req:
                staff_user = u
                break
        except Exception:
            continue
    if not staff_user:
        if profile_req in ("tatiana", "professor", "teacher"):
            staff_user = User.objects.filter(role__in=["professor", "teacher"]).first()
        else:
            staff_user = User.objects.filter(role__in=["programador", "admin"]).first() or User.objects.filter(is_superuser=True).first()
    if not staff_user:
        raise HttpError(404, f"No Tati_AI staff account found for profile '{profile_req}'.")

    cfg = StaffIntegrationsService.get_public_config(staff_user)
    notion_cfg = cfg.get("notion") or {}
    notion_token = StaffIntegrationsService.get_decrypted_secret(staff_user, "notion_api_key")
    live_items = []
    if notion_token and str(action_obj.get("action") or "").lower().startswith("notion_"):
        try:
            from shared.notion_client import NotionClient

            all_items = NotionClient.list_all_accessible_items(
                token=notion_token, max_items=200, cache_key_user=staff_user.username
            )
            sel_ids = StaffIntegrationsService.get_selected_notion_page_ids(notion_cfg)
            live_items = (
                NotionClient.filter_items_by_selected_roots(all_items, sel_ids)
                if sel_ids
                else all_items
            )
        except Exception:
            live_items = []

    res = HermesTatiToolExecutor.execute(
        user=staff_user,
        action_obj=action_obj,
        notion_token=notion_token,
        notion_cfg=notion_cfg,
        live_items=live_items,
    )
    res["profile"] = HermesAgentService._resolve_profile_name(staff_user)
    return res


@dashboard_router.post("/config/hermes/mcp", auth=None)
def hermes_mcp_jsonrpc_server(request: HttpRequest):
    """
    Native Streamable HTTP JSON-RPC 2.0 MCP Server exposing all Tati_AI & scoped Notion tools
    to NousResearch Hermes Agent, Instinct / Open-Instinct, Claude Desktop, Cursor, or any MCP client.
    Authenticated via Bearer HERMES_API_KEY + X-Hermes-Profile header.
    """
    import hmac
    from shared.hermes_mcp_server import TatiMcpJsonRpcHandler
    from shared.hermes_service import HermesAgentService
    from shared.integrations_service import StaffIntegrationsService

    expected_key = HermesAgentService._get_api_key()
    if not expected_key:
        raise HttpError(503, "HERMES_API_KEY is not configured on the server.")

    auth_hdr = (request.headers.get("Authorization") or "").strip()
    provided_key = auth_hdr[7:].strip() if auth_hdr.lower().startswith("bearer ") else ""
    if not provided_key:
        provided_key = (request.headers.get("X-Hermes-Key") or "").strip()
    if not provided_key or not hmac.compare_digest(provided_key, expected_key):
        raise HttpError(401, "Invalid MCP Bearer API key.")

    try:
        rpc_body = json.loads((request.body or b"{}").decode("utf-8"))
        if not isinstance(rpc_body, dict):
            raise ValueError("JSON-RPC body must be an object.")
    except Exception:
        raise HttpError(400, "Invalid JSON-RPC payload.")

    profile_req = str(
        request.headers.get("X-Hermes-Profile")
        or request.GET.get("profile")
        or "programador"
    ).strip().lower()

    staff_user = None
    candidates = list(User.objects.filter(role__in=["programador", "professor", "teacher", "admin"]))
    for u in candidates:
        try:
            if HermesAgentService._resolve_profile_name(u) == profile_req:
                staff_user = u
                break
        except Exception:
            continue
    if not staff_user:
        if profile_req in ("tatiana", "professor", "teacher"):
            staff_user = User.objects.filter(role__in=["professor", "teacher"]).first()
        else:
            staff_user = User.objects.filter(role__in=["programador", "admin"]).first() or User.objects.filter(is_superuser=True).first()
    if not staff_user:
        raise HttpError(404, f"No Tati_AI staff account found for profile '{profile_req}'.")

    cfg = StaffIntegrationsService.get_public_config(staff_user)
    notion_cfg = cfg.get("notion") or {}
    notion_token = StaffIntegrationsService.get_decrypted_secret(staff_user, "notion_api_key")
    live_items = []
    tool_called = str(((rpc_body.get("params") or {}) if isinstance(rpc_body.get("params"), dict) else {}).get("name") or "").lower()
    if notion_token and tool_called.startswith("notion_"):
        try:
            from shared.notion_client import NotionClient

            all_items = NotionClient.list_all_accessible_items(
                token=notion_token, max_items=200, cache_key_user=staff_user.username
            )
            sel_ids = StaffIntegrationsService.get_selected_notion_page_ids(notion_cfg)
            live_items = (
                NotionClient.filter_items_by_selected_roots(all_items, sel_ids)
                if sel_ids
                else all_items
            )
        except Exception:
            live_items = []

    return TatiMcpJsonRpcHandler.handle_rpc(
        user=staff_user,
        rpc_body=rpc_body,
        notion_token=notion_token,
        notion_cfg=notion_cfg,
        live_items=live_items,
    )


@dashboard_router.get("/config/hermes/mcp/info", auth=auth_required)
def get_hermes_mcp_connection_info(request: HttpRequest):
    """
    Returns Tati_AI's MCP server endpoint, available tools list, and ready-to-paste JSON snippet
    (including any custom MCP servers assigned to Instinct/Hermes) for connecting Instinct, Hermes, Claude, or Cursor.
    """
    staff = require_staff_user(request)
    from shared.hermes_mcp_server import TATI_MCP_TOOLS
    from shared.hermes_service import HermesAgentService
    from shared.integrations_service import StaffIntegrationsService

    profile = HermesAgentService._resolve_profile_name(staff)
    cfg = StaffIntegrationsService.get_public_config(staff)
    h_cfg = cfg.get("hermes") or {}
    api_url = (os.getenv("API_URL") or request.build_absolute_uri("/").rstrip("/")).rstrip("/")
    mcp_url = f"{api_url}/dashboard/config/hermes/mcp"

    mcp_servers_json: Dict[str, Any] = {
        "tati-ai": {
            "url": mcp_url,
            "headers": {
                "Authorization": "Bearer <YOUR_HERMES_API_KEY>",
                "X-Hermes-Profile": profile,
            },
        }
    }
    for srv in (h_cfg.get("mcp_servers") or []):
        if not isinstance(srv, dict) or not srv.get("enabled", True):
            continue
        if srv.get("transport") in ("http", "sse") and srv.get("url"):
            entry: Dict[str, Any] = {"url": srv["url"]}
            if srv.get("headers"):
                entry["headers"] = srv["headers"]
            mcp_servers_json[srv["name"]] = entry
        elif srv.get("transport") == "stdio" and srv.get("command"):
            entry = {"command": srv["command"], "args": srv.get("args") or []}
            if srv.get("env"):
                entry["env"] = srv["env"]
            mcp_servers_json[srv["name"]] = entry

    return {
        "ok": True,
        "profile": profile,
        "mcp_url": mcp_url,
        "tools_count": len(TATI_MCP_TOOLS),
        "tool_names": [t["name"] for t in TATI_MCP_TOOLS],
        "plugins_count": len([p for p in (h_cfg.get("plugins") or []) if p.get("enabled", True)]),
        "skills_count": 5 + len([s for s in (h_cfg.get("custom_skills") or []) if s.get("enabled", True)]),
        "client_config_example": {"mcpServers": mcp_servers_json},
    }


@dashboard_router.post("/config/hermes/instinct/test", auth=auth_required)
def test_config_instinct_connection(request: HttpRequest, payload: Optional[HermesInstinctTestInput] = None):
    """Tests live connectivity from Tati_AI / Hermes to the user's configured Instinct external agent."""
    staff = require_staff_user(request)
    from shared.hermes_extended_tools import HermesExtendedToolExecutor

    return HermesExtendedToolExecutor.test_instinct_connection(
        staff,
        override_url=payload.api_url if payload else None,
        override_key=payload.api_key if payload else None,
        override_protocol=payload.protocol if payload else None,
    )


@dashboard_router.post("/config/hermes/chat", auth=auth_required)
def chat_with_hermes(request: HttpRequest, payload: HermesChatInput):
    """
    Sends a direct command/message (including Telegram-style /commands) from the Dashboard
    to the authenticated user's Hermes Agent profile, optionally continuing a selected session_id.
    """
    staff = require_staff_user(request)
    from shared.hermes_service import HermesAgentService

    try:
        return HermesAgentService.send_chat_message(
            staff,
            payload.message,
            session_id=payload.session_id,
        )
    except ValueError as e:
        raise HttpError(400, str(e))


@dashboard_router.delete("/config/hermes/chat", auth=auth_required)
def clear_hermes_chat(request: HttpRequest):
    """
    Clears the saved Dashboard Hermes chat transcript for the authenticated user.
    """
    staff = require_staff_user(request)
    from shared.integrations_service import StaffIntegrationsService

    return {"ok": True, "history": StaffIntegrationsService.clear_hermes_chat_history(staff)}


@dashboard_router.get("/config/prompts", auth=auth_required)
def list_config_prompts(request: HttpRequest):
    """
    Lists all editable AI prompt Markdown files from backend/ai/prompts/
    along with their protected {variables} metadata (cached in Redis).
    """
    require_staff_user(request)
    from shared.cache import sync_cache_get, sync_cache_set
    from shared.prompt_manager import PromptManager

    cached = sync_cache_get("dashboard_config_prompts_v1")
    if isinstance(cached, dict):
        return cached

    prompts = PromptManager.list_prompts()
    res = {
        "prompts_dir": PromptManager._get_prompts_dir(),
        "count": len(prompts),
        "prompts": prompts,
    }
    sync_cache_set("dashboard_config_prompts_v1", res, ttl=600)
    return res


@dashboard_router.put("/config/prompts/{prompt_name}", auth=auth_required)
def update_config_prompt(request: HttpRequest, prompt_name: str, payload: PromptUpdateInput):
    """
    Validates protected {variables} and saves changes to backend/ai/prompts/<name>.md
    (plus shared MEDIA_ROOT/ai_prompts/<name>.md for multi-replica sync).
    """
    staff = require_staff_user(request)
    from shared.cache import invalidate_prompts_cache
    from shared.prompt_manager import PromptManager

    try:
        updated = PromptManager.save_prompt(
            prompt_name=prompt_name,
            new_content=payload.content,
            updated_by=staff.username,
        )
        invalidate_prompts_cache()
        try:
            from apps.notifications.websocket import notify_teacher

            notify_teacher(
                "dashboard_updated",
                {"section": "prompts", "action": "updated", "name": prompt_name},
            )
        except Exception:
            pass
        return {"success": True, "prompt": updated}
    except FileNotFoundError as e:
        raise HttpError(404, str(e))
    except ValueError as e:
        raise HttpError(400, str(e))
    except RuntimeError as e:
        raise HttpError(500, str(e))


@dashboard_router.post("/config/prompts/{prompt_name}/reset", auth=auth_required)
def reset_config_prompt(request: HttpRequest, prompt_name: str):
    """
    Restores a prompt Markdown file back to its original default content.
    """
    staff = require_staff_user(request)
    from shared.cache import invalidate_prompts_cache
    from shared.prompt_manager import PromptManager

    try:
        restored = PromptManager.reset_prompt(prompt_name=prompt_name, updated_by=staff.username)
        invalidate_prompts_cache()
        try:
            from apps.notifications.websocket import notify_teacher

            notify_teacher(
                "dashboard_updated",
                {"section": "prompts", "action": "reset", "name": prompt_name},
            )
        except Exception:
            pass
        return {"success": True, "prompt": restored}
    except FileNotFoundError as e:
        raise HttpError(404, str(e))
    except ValueError as e:
        raise HttpError(400, str(e))


#    RAG MATERIALS & KNOWLEDGE MANAGEMENT (TEACHER TATIANA)

class RagMaterialUpdateIn(BaseModel):
    title: Optional[str] = None
    source: Optional[str] = None
    is_active: Optional[bool] = None
    cefr_level: Optional[str] = None
    notes: Optional[str] = None
    text_content: Optional[str] = None
    file_url: Optional[str] = None
    reindex: bool = False


class RagMaterialSyncIn(BaseModel):
    include_notion: bool = True
    include_drive: bool = True


class RagTestQueryIn(BaseModel):
    query: str
    top_k: int = 5


class RagDriveFoldersIn(BaseModel):
    folder_url: Optional[str] = None
    selected_folder_ids: Optional[List[str]] = None


class RagDriveSyncIn(BaseModel):
    folder_url: Optional[str] = None
    selected_folder_ids: Optional[List[str]] = None
    max_files: int = 120
    force_reindex: bool = False


@dashboard_router.get("/rag-materials", auth=auth_required)
def list_rag_materials(
    request: HttpRequest,
    source: Optional[str] = None,
    search: Optional[str] = None,
    active_only: bool = False,
):
    """
    Lista todos os materiais de RAG & Conhecimento cadastrados (CEFR, Drive, Notion, Uploads)
    com estatísticas agregadas e cache invalidado automaticamente.
    """
    staff = require_staff_user(request)
    from apps.dashboard.rag_materials_service import RagMaterialsService

    return RagMaterialsService.list_materials(
        source=source,
        search=search,
        active_only=active_only,
        user=staff,
    )


@dashboard_router.post("/rag-materials", auth=auth_required)
def create_rag_material(
    request: HttpRequest,
    title: str = Form(""),
    source: str = Form("LOCAL_UPLOAD"),
    text_content: Optional[str] = Form(None),
    file_url: Optional[str] = Form(None),
    cefr_level: Optional[str] = Form(None),
    notes: Optional[str] = Form(None),
    file: Optional[UploadedFile] = File(None),
):
    """
    Adiciona um novo material ao RAG (upload de PDF/TXT/MD/PPTX/DOCX ou nota textual)
    e vetoriza imediatamente seus chunks no VectorStore.
    """
    staff = require_staff_user(request)
    from apps.dashboard.rag_materials_service import RagMaterialsService

    try:
        material = RagMaterialsService.create_material(
            title=title,
            source=source,
            uploaded_file=file,
            text_content=text_content,
            file_url=file_url,
            cefr_level=cefr_level,
            notes=notes,
            created_by=staff.username,
        )
        return {"success": True, "material": material}
    except ValueError as exc:
        raise HttpError(400, str(exc))


@dashboard_router.post("/rag-materials/sync", auth=auth_required)
@dashboard_router.post("/rag-materials/sync-sources", auth=auth_required)
def sync_rag_materials(
    request: HttpRequest,
    payload: Optional[RagMaterialSyncIn] = None,
):
    """
    Sincroniza materiais existentes (VectorStore, CEFR References & Modules, Google Drive mirror
    e páginas selecionadas do Notion) para a base de gestão RAG.
    """
    staff = require_staff_user(request)
    from apps.dashboard.rag_materials_service import RagMaterialsService

    include_notion = payload.include_notion if payload is not None else True
    include_drive = payload.include_drive if payload is not None else True
    result = RagMaterialsService.sync_all(
        user=staff,
        include_notion=include_notion,
        include_drive=include_drive,
    )
    return {"success": True, **result}


@dashboard_router.post("/rag-materials/test-query", auth=auth_required)
def test_rag_query(request: HttpRequest, payload: RagTestQueryIn):
    """
    Testa uma pergunta de aluno diretamente no índice vetorial RAG e retorna
    os chunks recuperados com scores de similaridade e citações.
    """
    require_staff_user(request)
    from apps.dashboard.rag_materials_service import RagMaterialsService

    return RagMaterialsService.test_query(query=payload.query, top_k=payload.top_k)


@dashboard_router.get("/rag-materials/drive/config", auth=auth_required)
def get_rag_drive_config(request: HttpRequest):
    """
    Retorna a configuração persistida da pasta Google Drive do RAG, subpastas em cache e status do job.
    """
    require_staff_user(request)
    from apps.dashboard.rag_materials_service import RagMaterialsService

    return RagMaterialsService.get_drive_config()


@dashboard_router.post("/rag-materials/drive/folders", auth=auth_required)
def load_rag_drive_folders(request: HttpRequest, payload: RagDriveFoldersIn):
    """
    Lista ao vivo as subpastas de uma pasta pública do Google Drive (bloqueando PESSOAIS automaticamente)
    e persiste a seleção escolhida para indexação streaming.
    """
    require_staff_user(request)
    from apps.dashboard.rag_materials_service import RagMaterialsService

    try:
        return RagMaterialsService.list_drive_subfolders(
            folder_url_or_id=payload.folder_url,
            save_selection=payload.selected_folder_ids,
        )
    except PermissionError as exc:
        raise HttpError(403, str(exc))
    except Exception as exc:
        raise HttpError(400, f"Não foi possível listar a pasta do Google Drive: {exc}")


@dashboard_router.post("/rag-materials/drive/sync", auth=auth_required)
def start_rag_drive_sync(request: HttpRequest, payload: RagDriveSyncIn):
    """
    Inicia em segundo plano a indexação streaming das subpastas selecionadas do Google Drive
    para o PostgreSQL pgvector (rag_chunks), preservando citações por página do PDF.
    """
    require_staff_user(request)
    from apps.dashboard.rag_materials_service import RagMaterialsService

    return RagMaterialsService.start_drive_sync_job(
        folder_url_or_id=payload.folder_url,
        selected_folder_ids=payload.selected_folder_ids,
        max_files=payload.max_files,
        force_reindex=payload.force_reindex,
    )


@dashboard_router.get("/rag-materials/drive/sync-status", auth=auth_required)
def get_rag_drive_sync_status(request: HttpRequest):
    """
    Retorna o progresso ao vivo da sincronização streaming do Google Drive.
    """
    require_staff_user(request)
    from apps.dashboard.rag_materials_service import RagMaterialsService

    return {"job": RagMaterialsService.get_drive_sync_status()}


@dashboard_router.put("/rag-materials/{material_id}", auth=auth_required)
def update_rag_material(
    request: HttpRequest,
    material_id: str,
    payload: RagMaterialUpdateIn,
):
    """
    Edita título, origem, metadados, conteúdo textual ou ativa/pausa um material no índice RAG.
    """
    staff = require_staff_user(request)
    from apps.dashboard.rag_materials_service import RagMaterialsService

    try:
        updated = RagMaterialsService.update_material(
            material_id=material_id,
            title=payload.title,
            source=payload.source,
            is_active=payload.is_active,
            cefr_level=payload.cefr_level,
            notes=payload.notes,
            text_content=payload.text_content,
            file_url=payload.file_url,
            reindex=payload.reindex,
            user=staff,
        )
        return {"success": True, "material": updated}
    except LookupError as exc:
        raise HttpError(404, str(exc))
    except ValueError as exc:
        raise HttpError(400, str(exc))


@dashboard_router.post("/rag-materials/{material_id}/reindex", auth=auth_required)
def reindex_rag_material(request: HttpRequest, material_id: str):
    """
    Remove chunks antigos e re-indexa os vetores de um material específico no RAG.
    """
    staff = require_staff_user(request)
    from apps.dashboard.rag_materials_service import RagMaterialsService

    try:
        updated = RagMaterialsService.reindex_material(material_id=material_id, user=staff)
        return {"success": True, "material": updated}
    except LookupError as exc:
        raise HttpError(404, str(exc))


@dashboard_router.delete("/rag-materials/{material_id}", auth=auth_required)
def delete_rag_material(request: HttpRequest, material_id: str):
    """
    Remove um material RAG da base de gestão e expulsa seus vetores correspondentes do VectorStore.
    """
    require_staff_user(request)
    from apps.dashboard.rag_materials_service import RagMaterialsService

    try:
        return RagMaterialsService.delete_material(material_id=material_id)
    except LookupError as exc:
        raise HttpError(404, str(exc))


# ==============================================================================
# VERIFICAÇÃO DE ATIVIDADES — REVISÃO DE PRINTS E POLÍTICA (PROFESSORA / DEV)
# ==============================================================================


class ProofReviewInput(BaseModel):
    decision: str  # approve | reject
    teacher_note: Optional[str] = ""
    override_score: Optional[int] = None


class ActivityVerificationPolicyInput(BaseModel):
    mode: Optional[str] = None  # both | native_first | proof_only
    min_seconds_external: Optional[int] = None
    min_seconds_listening: Optional[int] = None
    min_passing_score: Optional[int] = None
    require_verification: Optional[bool] = None
    allow_proof_fallback_on_native_error: Optional[bool] = None
    anti_spam_max_per_10min: Optional[int] = None


@dashboard_router.get("/activity-verifications/pending", auth=auth_required)
def list_pending_activity_verifications(
    request: HttpRequest,
    username: Optional[str] = None,
    include_all: bool = False,
):
    """
    Lista comprovantes (prints) de atividades aguardando revisão humana da Professora Tatiana.
    """
    require_staff_user(request)
    from apps.activities.verification_service import ActivityVerificationService

    items = ActivityVerificationService.list_pending_proofs(username=username, include_all=include_all)
    return {"items": items, "count": len(items)}


@dashboard_router.post("/activity-verifications/{proof_id}/review", auth=auth_required)
def review_activity_verification_proof(
    request: HttpRequest,
    proof_id: str,
    payload: ProofReviewInput,
):
    """
    Aprova (liberando +25 XP e concluindo etapa na trilha) ou rejeita um comprovante enviado por aluno.
    """
    staff = require_staff_user(request)
    from apps.activities.verification_service import ActivityVerificationService

    return ActivityVerificationService.review_proof_by_teacher(
        teacher_user=staff,
        proof_id=proof_id,
        decision=payload.decision,
        teacher_note=payload.teacher_note or "",
        override_score=payload.override_score,
    )


@dashboard_router.get("/config/activity-verification", auth=auth_required)
def get_dashboard_activity_verification_policy(request: HttpRequest):
    """
    Retorna a política global de verificação de atividades (Nativo / Print IA / Ambos).
    """
    require_staff_user(request)
    from apps.activities.verification_service import ActivityVerificationService

    return ActivityVerificationService.get_verification_config()


@dashboard_router.put("/config/activity-verification", auth=auth_required)
def update_dashboard_activity_verification_policy(
    request: HttpRequest,
    payload: ActivityVerificationPolicyInput,
):
    """
    Atualiza a política global de verificação de atividades (permite alternar entre Ambos, Nativo Primeiro e Somente Print).
    """
    staff = require_staff_user(request)
    from apps.activities.verification_service import ActivityVerificationService

    return ActivityVerificationService.update_verification_config(
        staff_user=staff,
        payload=payload.dict(exclude_none=True),
    )
