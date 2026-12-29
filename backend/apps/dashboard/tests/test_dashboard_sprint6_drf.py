from unittest.mock import patch
import uuid

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APITestCase

from apps.activities.models import Flashcard, StudentFeedback, TrimestralExam
from apps.authentication.security import create_access_token, hash_password
from apps.chat.models import CEFRSimulation

User = get_user_model()


def _auth(user):
    return {"HTTP_AUTHORIZATION": f"Bearer {create_access_token({'sub': user.username, 'tv': 1})}"}


class DashboardSprint6DRFTests(APITestCase):
    def setUp(self):
        self.student = User.objects.create(
            username="dash6_student",
            email="d6s@example.com",
            name="Dash6 Student",
            password=hash_password("secret123"),
            role="student",
            level="A2",
            profile={"token_version": 1},
        )
        self.teacher = User.objects.create(
            username="dash6_teacher",
            email="d6t@example.com",
            name="Dash6 Teacher",
            password=hash_password("secret123"),
            role="professor",
            level="C2",
            profile={"token_version": 1},
        )
        self.programmer = User.objects.create(
            username="dash6_prog",
            email="d6p@example.com",
            name="Dash6 Programmer",
            password=hash_password("secret123"),
            role="programador",
            level="C2",
            profile={"token_version": 1},
        )

    def test_overview_rbac_and_strict_programmer_system_health(self):
        # Student can access /dashboard/stats/my, but NOT staff overview
        self.assertEqual(
            self.client.get("/dashboard/stats/my", **_auth(self.student)).status_code, 200
        )
        self.assertEqual(
            self.client.get("/dashboard/stats", **_auth(self.student)).status_code, 403
        )

        # Teacher can access overview/reports/metrics/weekly-activity/difficulties/buyers
        for path in (
            "/dashboard/stats",
            "/dashboard/reports/overview",
            "/dashboard/metrics",
            "/dashboard/weekly-activity?week_offset=0",
            "/dashboard/difficulties",
            "/dashboard/buyers",
        ):
            r = self.client.get(path, **_auth(self.teacher))
            self.assertEqual(r.status_code, 200, f"Failed on {path}")

        # Strict programador RBAC: professor MUST get 403 on celery/health, system/health, colab-test
        self.assertEqual(
            self.client.get("/dashboard/celery/health", **_auth(self.teacher)).status_code, 403
        )
        self.assertEqual(
            self.client.get("/dashboard/system/health", **_auth(self.teacher)).status_code, 403
        )
        self.assertEqual(
            self.client.post("/dashboard/system/colab-test", **_auth(self.teacher)).status_code, 403
        )

        # Programador gets 200
        with patch(
            "apps.dashboard.views.overview._inspect_celery_live",
            return_value={"status": "healthy", "workers": []},
        ), patch(
            "apps.notifications.services.waha_client.WahaService.get_sessions",
            return_value=[],
        ):
            r_cel = self.client.get("/dashboard/celery/health", **_auth(self.programmer))
            self.assertEqual(r_cel.status_code, 200)
            r_sys = self.client.get("/dashboard/system/health", **_auth(self.programmer))
            self.assertEqual(r_sys.status_code, 200)
            self.assertIn("database", r_sys.json())
            self.assertIn("redis", r_sys.json())
            r_colab = self.client.post("/dashboard/system/colab-test", **_auth(self.programmer))
            self.assertEqual(r_colab.status_code, 200)

    def test_students_analytics_sse_insight_and_feedbacks(self):
        self.assertEqual(
            self.client.get("/dashboard/students", **_auth(self.student)).status_code, 403
        )
        r_list = self.client.get("/dashboard/students?search=dash6", **_auth(self.teacher))
        self.assertEqual(r_list.status_code, 200)

        r_det = self.client.get(
            f"/dashboard/students/{self.student.username}", **_auth(self.teacher)
        )
        self.assertEqual(r_det.status_code, 200)

        self.assertEqual(
            self.client.get(
                f"/dashboard/students/{self.student.username}/analytics", **_auth(self.teacher)
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.get(
                f"/dashboard/students/{self.student.username}/activity-progress",
                **_auth(self.teacher),
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.get(
                f"/dashboard/students/{self.student.username}/pronunciation-practice",
                **_auth(self.teacher),
            ).status_code,
            200,
        )

        # SSE /students/<username>/insight/stream
        with patch(
            "apps.dashboard.services.DashboardService.get_student_insight",
            return_value={"insight": "Great steady progress in A2 grammar."},
        ):
            r_sse = self.client.get(
                f"/dashboard/students/{self.student.username}/insight/stream",
                **_auth(self.teacher),
            )
            self.assertEqual(r_sse.status_code, 200)
            self.assertIn("text/event-stream", r_sse["Content-Type"])
            body = b"".join(r_sse.streaming_content).decode("utf-8")
            self.assertIn('"type": "start"', body)
            self.assertIn('"type": "token"', body)
            self.assertIn('"type": "done"', body)

        # Update student level
        r_upd = self.client.put(
            f"/dashboard/students/{self.student.username}",
            {"level": "B1"},
            format="json",
            **_auth(self.teacher),
        )
        self.assertEqual(r_upd.status_code, 200)

        # Feedbacks list & teacher reply
        fb = StudentFeedback.objects.create(
            id=uuid.uuid4(),
            student_username=self.student.username,
            student_name=self.student.name,
            area="flashcards",
            rating=5,
            comment="Adorei!",
            cefr_level="A2",
            status="new",
        )
        self.assertEqual(
            self.client.get("/dashboard/feedbacks", **_auth(self.teacher)).status_code, 200
        )
        r_fb_upd = self.client.patch(
            f"/dashboard/feedbacks/{fb.id}",
            {"status": "reviewed", "teacher_reply": "Obrigada!"},
            format="json",
            **_auth(self.teacher),
        )
        self.assertEqual(r_fb_upd.status_code, 200)

    def test_exams_admin_review_and_grading(self):
        exam = TrimestralExam.objects.create(
            id=uuid.uuid4(),
            username=self.student.username,
            level="A2",
            status="completed",
            score=75,
            questions=[
                {
                    "id": "q1",
                    "type": "grammar",
                    "question": "She ___ to school.",
                    "options": ["go", "goes"],
                    "correct_answer": "goes",
                    "points": 10,
                    "approval_status": "pending",
                }
            ],
            answers={"q1": "goes"},
            feedback={"summary": "Good"},
        )
        self.assertEqual(
            self.client.get("/dashboard/exams/overview", **_auth(self.student)).status_code, 403
        )
        self.assertEqual(
            self.client.get("/dashboard/exams/overview", **_auth(self.teacher)).status_code, 200
        )
        self.assertEqual(
            self.client.get(
                f"/dashboard/exams/students/{self.student.username}", **_auth(self.teacher)
            ).status_code,
            200,
        )
        r_q = self.client.patch(
            f"/dashboard/exams/{exam.id}/questions/q1/status",
            {"approval_status": "approved", "admin_notes": "Ok"},
            format="json",
            **_auth(self.teacher),
        )
        self.assertEqual(r_q.status_code, 200)

        r_all = self.client.post(
            f"/dashboard/exams/{exam.id}/approve-all",
            {"approval_status": "approved"},
            format="json",
            **_auth(self.teacher),
        )
        self.assertEqual(r_all.status_code, 200)

        r_grade = self.client.post(
            f"/dashboard/exams/{exam.id}/grade",
            {"teacher_score": 88.0, "teacher_feedback": "Ótima evolução!"},
            format="json",
            **_auth(self.teacher),
        )
        self.assertEqual(r_grade.status_code, 200)

    def test_content_viewsets_and_flashcards_admin(self):
        # Simulations ViewSet (optional trailing slash!)
        sim = CEFRSimulation.objects.create(
            id=uuid.uuid4(),
            level="A2",
            topic="Hotel Check-in",
            scenario="Checking into a hotel",
            roles={"student": "Guest", "ai": "Receptionist"},
            goal="Get room key",
            is_published=True,
        )
        with patch(
            "apps.dashboard.services.DashboardService.get_all_simulations",
            return_value=[{"id": f"cefr_sim_{sim.id}", "name": "Hotel Check-in"}],
        ):
            self.assertEqual(
                self.client.get("/dashboard/simulations", **_auth(self.teacher)).status_code, 200
            )
            self.assertEqual(
                self.client.get("/dashboard/simulations/", **_auth(self.teacher)).status_code, 200
            )
        r_sim_det = self.client.get(
            f"/dashboard/simulations/cefr_sim_{sim.id}", **_auth(self.teacher)
        )
        self.assertEqual(r_sim_det.status_code, 200)

        # Games & News ViewSets (mocking service to stay SQLite-compatible without PG ArrayField)
        with patch(
            "apps.dashboard.services.DashboardService.get_games_admin",
            return_value=[{"id": "g1", "title": "Animals"}],
        ), patch(
            "apps.dashboard.services.DashboardService.create_game",
            return_value={"id": "g2", "title": "Colors"},
        ):
            self.assertEqual(
                self.client.get("/dashboard/games", **_auth(self.teacher)).status_code, 200
            )
            self.assertEqual(
                self.client.post(
                    "/dashboard/games",
                    {"title": "Colors", "wordwall_url": "https://wordwall.net/1"},
                    format="json",
                    **_auth(self.teacher),
                ).status_code,
                200,
            )

        with patch(
            "apps.dashboard.services.DashboardService.get_news_admin",
            return_value=[{"id": "n1", "title": "English News"}],
        ):
            self.assertEqual(
                self.client.get("/dashboard/news", **_auth(self.teacher)).status_code, 200
            )

        # Flashcards admin + SVG XSS upload blocked
        Flashcard.objects.create(
            id=uuid.uuid4(), level="A1", topic="Colors", front="Blue", back="Azul", is_published=True
        )
        self.assertEqual(
            self.client.get("/dashboard/flashcards", **_auth(self.teacher)).status_code, 200
        )
        svg = SimpleUploadedFile("bad.svg", b"<svg></svg>", content_type="image/svg+xml")
        self.assertEqual(
            self.client.post(
                "/dashboard/flashcards/upload-image",
                {"file": svg},
                format="multipart",
                **_auth(self.teacher),
            ).status_code,
            400,
        )

    def test_trails_catalog_policy_and_video_endpoints(self):
        self.assertEqual(
            self.client.get(
                "/dashboard/activities/catalog?category=flashcards", **_auth(self.teacher)
            ).status_code,
            200,
        )
        r_tpl = self.client.get("/dashboard/trails/templates", **_auth(self.teacher))
        self.assertEqual(r_tpl.status_code, 200)
        self.assertIn("templates", r_tpl.json())

        # Student trail get + step-toggle forbidden for admins (preserves contract!)
        r_tr = self.client.get(
            f"/dashboard/students/{self.student.username}/trail", **_auth(self.teacher)
        )
        self.assertEqual(r_tr.status_code, 200)
        r_tog = self.client.post(
            f"/dashboard/students/{self.student.username}/trail/step-toggle",
            {"phase_id": "p1", "step_id": "s1"},
            format="json",
            **_auth(self.teacher),
        )
        self.assertEqual(r_tog.status_code, 403)

        # Access policy GET + PUT
        self.assertEqual(
            self.client.get("/dashboard/trails/access-policy", **_auth(self.teacher)).status_code,
            200,
        )
        r_pol = self.client.put(
            "/dashboard/trails/access-policy",
            {"require_payment": True},
            format="json",
            **_auth(self.teacher),
        )
        self.assertEqual(r_pol.status_code, 200)
        self.assertTrue(r_pol.json()["require_payment"])

        # Trail video status
        self.assertEqual(
            self.client.get("/dashboard/trails/video/status", **_auth(self.teacher)).status_code,
            200,
        )
