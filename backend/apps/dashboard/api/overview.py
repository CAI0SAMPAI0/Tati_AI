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
    return __import__("apps.dashboard.api", fromlist=["_inspect_celery_live"])._inspect_celery_live(timeout=1.5)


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
    from apps.notifications.services.waha_client import WahaService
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
    celery_info = __import__("apps.dashboard.api", fromlist=["_inspect_celery_live"])._inspect_celery_live(timeout=1.2)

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

