import json
from unittest.mock import patch

from django.test import TestCase

from apps.authentication.models import User, UserRole
from apps.authentication.security import create_access_token


class SystemHealthProgramadorOnlyTests(TestCase):
    def setUp(self):
        self.prog = User.objects.create(
            username="prog_dev_health",
            name="Dev Programador",
            email="prog_health@example.com",
            password="hashed_password",
            role=UserRole.PROGRAMADOR,
        )
        self.other_admin = User.objects.create(
            username="other_admin_health",
            name="Other Admin",
            email="other_admin@example.com",
            password="hashed_password",
            role="admin",
        )
        self.teacher = User.objects.create(
            username="tatiana_health",
            name="Teacher Tatiana",
            email="tati_health@example.com",
            password="hashed_password",
            role=UserRole.PROFESSOR,
        )
        self.student = User.objects.create(
            username="student_health",
            name="Student",
            email="student_health@example.com",
            password="hashed_password",
            role=UserRole.STUDENT,
        )

    def _headers_for(self, user: User) -> dict:
        token = create_access_token({"sub": user.username, "role": user.role})
        return {"HTTP_AUTHORIZATION": f"Bearer {token}"}

    @patch("apps.dashboard.api._inspect_celery_live", return_value={"status": "healthy", "workers": []})
    @patch("shared.colab_runner.ColabRunner.check_health", return_value={"enabled": False, "authenticated": False})
    @patch("apps.notifications.services.waha_client.WahaService.get_sessions", return_value=[])
    @patch("shared.backup_drive.read_backup_status", return_value={"status": "ok"})
    @patch("shared.ai_metrics.get_ai_metrics_summary", return_value={"total_calls": 0, "total_errors": 0, "total_tokens": 0, "avg_latency_ms": 0})
    def test_system_health_endpoints_strictly_programador_only(self, *_mocks):
        # Programador gets 200 on all 3 endpoints
        prog_headers = self._headers_for(self.prog)
        self.assertEqual(self.client.get("/api/dashboard/system/health", **prog_headers).status_code, 200)
        self.assertEqual(
            self.client.post(
                "/api/dashboard/system/colab-test",
                data=json.dumps({}),
                content_type="application/json",
                **prog_headers,
            ).status_code,
            200,
        )
        self.assertEqual(self.client.get("/api/dashboard/celery/health", **prog_headers).status_code, 200)

        # Other admin, teacher/professor, and student ALL get 403
        for blocked_user in (self.other_admin, self.teacher, self.student):
            headers = self._headers_for(blocked_user)
            self.assertEqual(
                self.client.get("/api/dashboard/system/health", **headers).status_code,
                403,
                f"Expected 403 on /system/health for {blocked_user.role}",
            )
            self.assertEqual(
                self.client.post(
                    "/api/dashboard/system/colab-test",
                    data=json.dumps({}),
                    content_type="application/json",
                    **headers,
                ).status_code,
                403,
                f"Expected 403 on /system/colab-test for {blocked_user.role}",
            )
            self.assertEqual(
                self.client.get("/api/dashboard/celery/health", **headers).status_code,
                403,
                f"Expected 403 on /celery/health for {blocked_user.role}",
            )
