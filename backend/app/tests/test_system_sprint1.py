import asyncio
import os
import tempfile
from pathlib import Path
from unittest.mock import patch

from asgiref.sync import async_to_sync
from django.apps import apps as django_apps
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import Client, SimpleTestCase, TestCase
from rest_framework.exceptions import ValidationError
from rest_framework.test import APIClient

from app.asgi import lifespan_handler
from app.exceptions import custom_exception_handler
from app.views import _health_cache_state
from apps.authentication.authentication import (
    create_access_token,
    create_hub_page_token,
    create_refresh_token,
)
from shared.exceptions import DomainHttpError

User = get_user_model()


class Sprint1SystemEndpointsTestCase(TestCase):
    def setUp(self):
        cache.clear()
        _health_cache_state["checked_at"] = 0.0
        _health_cache_state["db_status"] = "ok"
        self.client = Client()
        self.api_client = APIClient()

    def test_root_endpoint_triple_mount_and_head(self):
        for url in ("/", "/api/", "/api/v1/"):
            resp = self.client.get(url)
            self.assertEqual(resp.status_code, 200, url)
            data = resp.json()
            self.assertEqual(data["status"], "online")
            self.assertEqual(data["version"], "2.2.0")
            self.assertEqual(data["docs"], "/docs")

        head_resp = self.client.head("/")
        self.assertEqual(head_resp.status_code, 200)

    def test_health_endpoint_all_prefixes_and_trailing_slash(self):
        for url in ("/health", "/health/", "/api/health", "/api/v1/health"):
            resp = self.client.get(url)
            self.assertEqual(resp.status_code, 200, url)
            data = resp.json()
            self.assertEqual(data["status"], "ok")
            self.assertEqual(data["database"], "ok")
            self.assertIn("db_check", data)

    def test_health_returns_503_when_database_fails(self):
        _health_cache_state["checked_at"] = 0.0
        with patch("app.views._run_db_ping_sync", side_effect=RuntimeError("db down")):
            resp = self.client.get("/api/v1/health")
        self.assertEqual(resp.status_code, 503)
        data = resp.json()
        self.assertEqual(data["status"], "error")
        self.assertEqual(data["database"], "error")

    def test_health_async_concurrent_coalescing(self):
        from django.test import AsyncClient

        _health_cache_state["checked_at"] = 0.0
        call_count = {"n": 0}

        def fake_ping():
            call_count["n"] += 1

        async def run_burst():
            ac = AsyncClient()
            with patch("app.views._run_db_ping_sync", side_effect=fake_ping):
                responses = await asyncio.gather(*(ac.get("/api/health") for _ in range(12)))
            return responses

        responses = async_to_sync(run_burst)()
        self.assertTrue(all(r.status_code == 200 for r in responses))
        self.assertEqual(call_count["n"], 1)

    def test_metrics_and_prometheus_auth(self):
        resp = self.client.get("/metrics")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["status"], "healthy")

        with patch.dict(os.environ, {"METRICS_TOKEN": "super-secret-metrics-token"}):
            unauth = self.client.get("/metrics/prometheus")
            self.assertEqual(unauth.status_code, 401)

            wrong = self.client.get(
                "/metrics/prometheus", HTTP_AUTHORIZATION="Bearer wrong-token"
            )
            self.assertEqual(wrong.status_code, 401)

            ok = self.client.get(
                "/metrics/prometheus",
                HTTP_AUTHORIZATION="Bearer super-secret-metrics-token",
            )
            self.assertEqual(ok.status_code, 200)
            self.assertIn("text/plain", ok["Content-Type"])

    def test_app_version_and_cors_test_and_normalize_path(self):
        v = self.client.get("/app/version")
        self.assertEqual(v.status_code, 200)
        self.assertIn("android", v.json())
        self.assertIn("download_url", v.json())

        c = self.client.get("/cors-test")
        self.assertEqual(c.status_code, 200)
        self.assertEqual(c.json()["status"], "ok")
        self.assertIn("X-Request-ID", c)

        # NormalizePathMiddleware
        norm = self.client.get("//health")
        self.assertEqual(norm.status_code, 200)

    def test_openapi_schema_and_swagger_docs(self):
        schema_resp = self.client.get("/openapi.json")
        self.assertEqual(schema_resp.status_code, 200)
        docs_resp = self.client.get("/docs")
        self.assertEqual(docs_resp.status_code, 200)

    def test_tasks_endpoint_requires_valid_access_jwt(self):
        user = User.objects.create(
            username="sprint1_student",
            email="sprint1@example.com",
            name="Sprint One",
            role="student",
            profile={"token_version": 2},
        )
        # Sem token -> 401
        r_no_auth = self.api_client.get("/tasks/status/abc-123")
        self.assertEqual(r_no_auth.status_code, 401)

        # Refresh token rejeitado -> 401
        refresh_tok = create_refresh_token({"sub": user.username, "tv": 2})
        r_refresh = self.api_client.get(
            "/tasks/abc-123", HTTP_AUTHORIZATION=f"Bearer {refresh_tok}"
        )
        self.assertEqual(r_refresh.status_code, 401)

        # Hub page token rejeitado -> 401
        hub_tok = create_hub_page_token(user.username, "content-1")
        r_hub = self.api_client.get(
            "/tasks/abc-123", HTTP_AUTHORIZATION=f"Bearer {hub_tok}"
        )
        self.assertEqual(r_hub.status_code, 401)

        # Token revogado (tv antigo) -> 401
        stale_tok = create_access_token({"sub": user.username, "tv": 1})
        r_stale = self.api_client.get(
            "/tasks/abc-123", HTTP_AUTHORIZATION=f"Bearer {stale_tok}"
        )
        self.assertEqual(r_stale.status_code, 401)

        # Access token válido -> 200 em ambos os aliases e prefixos
        valid_tok = create_access_token({"sub": user.username, "tv": 2})
        for url in ("/tasks/abc-123", "/tasks/status/abc-123", "/api/v1/tasks/status/abc-123"):
            r_ok = self.api_client.get(url, HTTP_AUTHORIZATION=f"Bearer {valid_tok}")
            self.assertEqual(r_ok.status_code, 200, url)
            self.assertEqual(
                r_ok.json(), {"status": "success", "success": True, "task_id": "abc-123"}
            )


class Sprint1SecurityAndMiddlewareTestCase(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.client = Client()

    def test_protected_media_blocks_sensitive_dirs_and_traversal_and_sandboxes_svg(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            base = Path(tmpdir)
            for subdir in ("hub_pages", "secure_docs", "agent_uploads", "cefr_references", "ai_prompts"):
                d = base / subdir
                d.mkdir(parents=True, exist_ok=True)
                (d / "secret.txt").write_text("confidential", encoding="utf-8")

            fc_dir = base / "flashcard_media"
            fc_dir.mkdir(parents=True, exist_ok=True)
            (fc_dir / "sample.bin").write_bytes(b"0123456789")
            (fc_dir / "icon.svg").write_text("<svg><script>alert(1)</script></svg>", encoding="utf-8")

            with self.settings(MEDIA_ROOT=str(base)):
                from app.urls import protected_media_serve
                from django.test import RequestFactory

                rf = RequestFactory()
                for subdir in ("hub_pages", "secure_docs", "agent_uploads", "cefr_references", "ai_prompts"):
                    req = rf.get(f"/media/{subdir}/secret.txt")
                    resp = protected_media_serve(req, f"{subdir}/secret.txt", document_root=str(base))
                    self.assertEqual(resp.status_code, 403, subdir)

                # Path traversal bloqueado
                req_trav = rf.get("/media/../outside.txt")
                resp_trav = protected_media_serve(req_trav, "../outside.txt", document_root=str(base))
                self.assertEqual(resp_trav.status_code, 403)

                # Range 206 em flashcard_media
                req_range = rf.get("/media/flashcard_media/sample.bin", HTTP_RANGE="bytes=0-3")
                resp_range = protected_media_serve(
                    req_range, "flashcard_media/sample.bin", document_root=str(base)
                )
                self.assertEqual(resp_range.status_code, 206)
                self.assertEqual(resp_range["Content-Range"], "bytes 0-3/10")

                # SVG recebe CSP sandbox + attachment (anti-XSS)
                req_svg = rf.get("/media/flashcard_media/icon.svg")
                resp_svg = protected_media_serve(
                    req_svg, "flashcard_media/icon.svg", document_root=str(base)
                )
                self.assertEqual(resp_svg.status_code, 200)
                self.assertIn("sandbox", resp_svg["Content-Security-Policy"])
                self.assertIn("attachment", resp_svg["Content-Disposition"])
                self.assertEqual(resp_svg["X-Content-Type-Options"], "nosniff")
                if hasattr(resp_svg, "close"):
                    resp_svg.close()

    def test_rate_limit_middleware_blocks_and_exempts_health(self):
        with patch.dict(
            os.environ,
            {"ENABLE_RATE_LIMIT": "true", "RATE_LIMIT_DEFAULT_PER_MIN": "2"},
        ):
            r1 = self.client.get("/cors-test")
            r2 = self.client.get("/cors-test")
            r3 = self.client.get("/cors-test")
            self.assertEqual(r1.status_code, 200)
            self.assertEqual(r2.status_code, 200)
            self.assertEqual(r3.status_code, 429)
            self.assertEqual(r3.json()["error"], "rate_limit_exceeded")

            # Health permanece isento
            rh = self.client.get("/metrics")
            self.assertEqual(rh.status_code, 200)

    def test_custom_exception_handler_contract(self):
        class DummyReq:
            path = "/dummy"

        # DomainHttpError -> {"detail": ...} + status exato
        r_dom = custom_exception_handler(
            DomainHttpError(409, "Conflito de e-mail"), {"request": DummyReq()}
        )
        self.assertEqual(r_dom.status_code, 409)
        self.assertEqual(r_dom.data["detail"], "Conflito de e-mail")

        # DRF ValidationError -> sempre inclui detail string (compatível com hub-core)
        r_val = custom_exception_handler(
            ValidationError({"email": ["E-mail inválido."]}), {"request": DummyReq()}
        )
        self.assertEqual(r_val.status_code, 400)
        self.assertIsInstance(r_val.data["detail"], str)
        self.assertIn("E-mail inválido", r_val.data["detail"])
        self.assertIn("errors", r_val.data)

        # Exceção não tratada -> 500 JSON padronizado
        r_err = custom_exception_handler(RuntimeError("boom"), {"request": DummyReq()})
        self.assertEqual(r_err.status_code, 500)
        self.assertEqual(r_err.data["detail"], "Internal Server Error")
        self.assertEqual(r_err.data["path"], "/dummy")

    def test_asgi_lifespan_startup_and_shutdown(self):
        sent = []
        incoming = iter([{"type": "lifespan.startup"}, {"type": "lifespan.shutdown"}])

        async def receive():
            return next(incoming)

        async def send(msg):
            sent.append(msg)

        async_to_sync(lifespan_handler)({"type": "lifespan"}, receive, send)
        self.assertEqual(
            [m["type"] for m in sent],
            ["lifespan.startup.complete", "lifespan.shutdown.complete"],
        )


class Sprint1ModelsIntegrityTestCase(TestCase):
    def test_all_39_domain_models_registered_and_tables_created_in_test_db(self):
        local_apps = {
            "authentication",
            "users",
            "activities",
            "chat",
            "dashboard",
            "notifications",
            "payments",
        }
        domain_models = [
            m for m in django_apps.get_models() if m._meta.app_label in local_apps
        ]
        self.assertEqual(len(domain_models), 39)

        from django.contrib.postgres.fields import ArrayField
        from django.db import connection

        tables = set(connection.introspection.table_names())
        is_sqlite = connection.vendor == "sqlite"
        expected_models = [
            m
            for m in domain_models
            if not (
                is_sqlite
                and any(isinstance(f, ArrayField) for f in m._meta.concrete_fields)
            )
        ]
        missing = [m._meta.db_table for m in expected_models if m._meta.db_table not in tables]
        self.assertEqual(missing, [], f"Tabelas ausentes no banco de teste: {missing}")
