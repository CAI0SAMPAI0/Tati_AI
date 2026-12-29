from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from rest_framework.test import APIClient

from apps.authentication.authentication import create_access_token
from apps.authentication.security import hash_password

User = get_user_model()


class UsersAndAvatarDRFTestCase(TestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()
        self.student = User.objects.create(
            username="student_u1",
            email="u1@example.com",
            name="Student One",
            password=hash_password("secret123"),
            role="student",
            level="A2",
            xp_data={"xp": 200},
            streak_data={"current_streak": 2, "longest_streak": 4, "freeze_count": 0},
            profile={},
        )
        self.teacher = User.objects.create(
            username="teacher_tati",
            email="tati@example.com",
            name="Teacher Tatiana",
            password=hash_password("secret123"),
            role="professor",
            level="C2",
            profile={},
        )
        self.student_hdr = {
            "HTTP_AUTHORIZATION": f"Bearer {create_access_token({'sub': self.student.username, 'tv': 0})}"
        }
        self.teacher_hdr = {
            "HTTP_AUTHORIZATION": f"Bearer {create_access_token({'sub': self.teacher.username, 'tv': 0})}"
        }

    def test_permissions_access_and_subscription(self):
        r_acc = self.client.get("/users/permissions/access", **self.student_hdr)
        self.assertEqual(r_acc.status_code, 200)
        self.assertEqual(r_acc.json()["role"], "student")
        self.assertFalse(r_acc.json()["can_access_dashboard"])

        r_sub = self.client.get("/users/permissions/subscription", **self.student_hdr)
        self.assertEqual(r_sub.status_code, 200)
        self.assertIn("is_subscribed", r_sub.json())

    def test_streak_record_and_purchase_freeze(self):
        r_get = self.client.get(
            "/users/streak/detail", HTTP_X_TIMEZONE="America/Sao_Paulo", **self.student_hdr
        )
        self.assertEqual(r_get.status_code, 200)
        self.assertIn("current_streak", r_get.json())

        r_rec = self.client.post(
            "/users/streak/record", HTTP_X_TIMEZONE="America/Sao_Paulo", **self.student_hdr
        )
        self.assertEqual(r_rec.status_code, 200)
        self.assertTrue(r_rec.json()["success"])

        r_frz = self.client.post("/users/streak/purchase-freeze", **self.student_hdr)
        self.assertEqual(r_frz.status_code, 200)
        self.assertEqual(r_frz.json()["freeze_count"], 1)
        self.assertEqual(r_frz.json()["user_xp"], 50)

    def test_xp_and_teacher_only_award(self):
        r_xp = self.client.get("/users/xp", **self.student_hdr)
        self.assertEqual(r_xp.status_code, 200)
        self.assertEqual(r_xp.json()["total_xp"], 200)

        # Student forbidden -> 403
        r_forb = self.client.post(
            "/users/xp/award", {"amount": 50, "reason": "Test"}, format="json", **self.student_hdr
        )
        self.assertEqual(r_forb.status_code, 403)

        # Teacher invalid amount (>500) -> 400
        r_bad = self.client.post(
            "/users/xp/award", {"amount": 999, "reason": "Too much"}, format="json", **self.teacher_hdr
        )
        self.assertEqual(r_bad.status_code, 400)

        # Teacher valid award -> 200
        r_ok = self.client.post(
            "/users/xp/award", {"amount": 50, "reason": "Bonus"}, format="json", **self.teacher_hdr
        )
        self.assertEqual(r_ok.status_code, 200)

    def test_goals_crud_and_progress(self):
        import uuid as _uuid

        custom_goal_id = str(_uuid.uuid4())
        self.student.study_goals = [
            {
                "id": custom_goal_id,
                "type": "study_time",
                "target": 3,
                "progress": 0,
                "period": "daily",
                "is_completed": False,
            }
        ]
        self.student.save(update_fields=["study_goals"])

        r_create = self.client.post(
            "/users/goals",
            {"type": "grammar", "target": 1, "period": "weekly"},
            format="json",
            **self.student_hdr,
        )
        self.assertEqual(r_create.status_code, 200)
        sys_goal_id = r_create.json()["id"]

        r_list = self.client.get("/users/goals", **self.student_hdr)
        self.assertEqual(r_list.status_code, 200)
        self.assertIsInstance(r_list.json(), list)
        self.assertTrue(any(g["id"] == sys_goal_id for g in r_list.json()))

        r_prog = self.client.post(f"/users/goals/{custom_goal_id}/progress", **self.student_hdr)
        self.assertEqual(r_prog.status_code, 200)
        self.assertEqual(r_prog.json()["progress"], 1)

        r_404 = self.client.post(f"/users/goals/{_uuid.uuid4()}/progress", **self.student_hdr)
        self.assertEqual(r_404.status_code, 404)

        r_del = self.client.delete(f"/users/goals/{custom_goal_id}", **self.student_hdr)
        self.assertEqual(r_del.status_code, 200)

    def test_vocabulary_weekly_plan_onboarding_and_reports(self):
        r_add = self.client.post(
            "/users/vocabulary/add",
            {"word": "resilient", "definition": "able to recover quickly", "example": "She is resilient."},
            format="json",
            **self.student_hdr,
        )
        self.assertEqual(r_add.status_code, 200)

        r_vocab = self.client.get("/users/vocabulary", **self.student_hdr)
        self.assertEqual(r_vocab.status_code, 200)

        # Anonymous weekly plan endpoints must work without 401
        for url in (
            "/users/weekly-plan",
            "/users/progress/weekly-plan",
            "/users/weekly-plan/transition",
            "/users/progress/weekly-plan/progress",
        ):
            r = self.client.get(url)
            self.assertEqual(r.status_code, 200, url)

        # Onboarding
        r_onb_get = self.client.get("/users/onboarding", **self.student_hdr)
        self.assertEqual(r_onb_get.status_code, 200)
        r_onb_post = self.client.post(
            "/users/onboarding",
            {"has_seen_onboarding": True, "initial_level": "B1"},
            format="json",
            **self.student_hdr,
        )
        self.assertEqual(r_onb_post.status_code, 200)

        # Progress & reports
        for url in (
            "/users/progress",
            "/users/progress/reports/weekly",
            "/users/progress/reports/monthly",
            "/users/progress/study-time",
            "/users/progress/fluency-evolution",
            "/users/progress/daily-summary",
        ):
            r = self.client.get(url, **self.student_hdr)
            self.assertEqual(r.status_code, 200, url)

    def test_trail_and_paywall_402_enforcement(self):
        # Default policy: unlocked check without paywall
        r_trail = self.client.get("/users/trail", **self.student_hdr)
        self.assertEqual(r_trail.status_code, 200)
        self.assertFalse(r_trail.json()["is_paywall_locked"])

        # Paywall active without subscription -> GET locked, POST toggle returns 402
        with patch(
            "shared.integrations_service.StaffIntegrationsService.get_learning_trail_access_policy",
            return_value={"require_payment": True},
        ):
            r_locked = self.client.get("/users/trail", **self.student_hdr)
            self.assertEqual(r_locked.status_code, 200)
            self.assertTrue(r_locked.json()["is_paywall_locked"])

            r_402 = self.client.post(
                "/users/trail/step/toggle",
                {"phase_id": "p1", "step_id": "s1", "is_completed": True},
                format="json",
                **self.student_hdr,
            )
            self.assertEqual(r_402.status_code, 402)

    def test_pdf_download_notification_preferences_and_avatar(self):
        r_pdf = self.client.get("/users/progress/report/download?lang=pt-BR", **self.student_hdr)
        self.assertEqual(r_pdf.status_code, 200)
        self.assertEqual(r_pdf["Content-Type"], "application/pdf")
        pdf_bytes = b"".join(r_pdf.streaming_content)
        self.assertTrue(pdf_bytes.startswith(b"%PDF"))

        r_pref_put = self.client.put(
            "/users/notification-preferences",
            {"whatsapp_enabled": True, "whatsapp_number": "(11) 98888-7777", "email_enabled": True},
            format="json",
            **self.student_hdr,
        )
        self.assertEqual(r_pref_put.status_code, 200)
        self.assertEqual(r_pref_put.json()["preferences"]["whatsapp_number"], "5511988887777")

        r_pref_get = self.client.get("/users/notification-preferences", **self.student_hdr)
        self.assertEqual(r_pref_get.status_code, 200)
        self.assertTrue(r_pref_get.json()["whatsapp_enabled"])

        # Avatar public routes
        self.assertEqual(self.client.get("/avatar/frames").status_code, 200)
        self.assertEqual(self.client.get("/avatar/status").status_code, 200)
        self.assertTrue(self.client.get("/avatar/status").json()["all_present"])
