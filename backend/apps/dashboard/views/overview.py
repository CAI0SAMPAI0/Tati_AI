import os
import time
from typing import Any, Dict, List

from django.core.cache import cache
from django.db import connection
from drf_spectacular.utils import extend_schema
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.authentication.authentication import JWTAuthentication
from apps.authentication.permissions import IsStrictProgrammer, IsTeacherOrStaff
from apps.dashboard.services import DashboardService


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


class DashboardStatsView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Dashboard & Analytics"])
    def get(self, request):
        return Response(DashboardService.get_stats())


class DashboardMyStatsView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(tags=["Dashboard & Analytics"])
    def get(self, request):
        return Response(DashboardService.get_my_stats(request.user.username))


class DashboardReportsOverviewView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Dashboard & Analytics"])
    def get(self, request):
        return Response(DashboardService.get_reports_overview())


class DashboardWeeklyActivityView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Dashboard & Analytics"])
    def get(self, request):
        try:
            week_offset = int(request.query_params.get("week_offset", 0) or 0)
        except (TypeError, ValueError):
            week_offset = 0
        return Response(DashboardService.get_weekly_activity(week_offset=week_offset))


class DashboardDifficultiesView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Dashboard & Analytics"])
    def get(self, request):
        return Response(DashboardService.get_difficulties_stats())


class DashboardBuyersView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Dashboard & Analytics"])
    def get(self, request):
        return Response(DashboardService.get_buyers_list())


class DashboardCeleryHealthView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsStrictProgrammer]

    @extend_schema(tags=["Dashboard & Analytics"])
    def get(self, request):
        return Response(_inspect_celery_live(timeout=1.5))


class DashboardSystemHealthView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsStrictProgrammer]

    @extend_schema(tags=["Dashboard & Analytics"])
    def get(self, request):
        from apps.notifications.services.waha_client import WahaService
        from shared.ai_metrics import get_ai_metrics_summary
        from shared.backup_drive import read_backup_status
        from shared.colab_runner import ColabRunner

        force_colab = str(request.query_params.get("force_colab", "false")).lower() in (
            "true",
            "1",
            "yes",
        )

        # 1. PostgreSQL + pgvector coverage
        db_info: Dict[str, Any] = {
            "status": "ok",
            "latency_ms": 0.0,
            "pgvector_chunks": 0,
            "pgvector_with_embedding": 0,
        }
        t0 = time.perf_counter()
        try:
            with connection.cursor() as cur:
                cur.execute("SELECT 1")
                db_info["latency_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)
                if connection.vendor == "postgresql":
                    try:
                        cur.execute("""
                            SELECT COUNT(*), COUNT(embedding)
                            FROM cefr_documents
                            WHERE COALESCE(metadata->>'type', '') <> 'extracted_topics_cache';
                            """)
                        r = cur.fetchone()
                        if r:
                            db_info["pgvector_chunks"] = int(r[0] or 0)
                            db_info["pgvector_with_embedding"] = int(r[1] or 0)
                    except Exception:
                        pass
        except Exception as exc:
            db_info["status"] = "error"
            db_info["error"] = str(exc)[:180]

        # 2. Redis / Cache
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

        # 5. WAHA / WhatsApp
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

        # 7. AI usage & latency telemetry
        ai_metrics = get_ai_metrics_summary()

        return Response(
            {
                "database": db_info,
                "redis": redis_info,
                "celery": celery_info,
                "colab": colab_info,
                "waha": waha_info,
                "backup": backup_info,
                "ai_metrics": ai_metrics,
            }
        )


class DashboardColabTestView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsStrictProgrammer]

    @extend_schema(tags=["Dashboard & Analytics"], request=None)
    def post(self, request):
        from shared.colab_runner import ColabRunner

        return Response(ColabRunner.check_health(force_refresh=True))
