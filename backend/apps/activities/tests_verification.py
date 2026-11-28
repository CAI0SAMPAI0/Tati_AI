import io
import json
import tempfile
from datetime import timedelta
from unittest.mock import patch

from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.utils import timezone as django_timezone

from apps.activities.models import (
    ActivityAttempt,
    ActivitySubmission,
    ActivityVerificationProof,
    Podcast,
    ScrapedActivityContent,
)
from apps.activities.verification_service import ActivityVerificationService
from apps.authentication.models import User, UserRole
from apps.authentication.security import create_access_token
from apps.users.learning_trails import LearningTrailService
from apps.users.models import UserError


def _make_test_png(color=(30, 140, 220), stripe_color=(255, 255, 255), size=(320, 200)) -> bytes:
    from PIL import Image, ImageDraw

    img = Image.new("RGB", size, color)
    draw = ImageDraw.Draw(img)
    for x in range(0, size[0], 16):
        draw.line([(x, 0), (x, size[1])], fill=((color[0] + x) % 255, (color[1] + x * 2) % 255, color[2]), width=2)
    draw.rectangle([15, 20, size[0] - 15, 65], fill=stripe_color)
    draw.rectangle([30, 90, size[0] - 30, 150], fill=(20, 180, 90))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class ActivityVerificationSystemTestCase(TestCase):
    def setUp(self):
        cache.clear()
        self.teacher = User.objects.create_user(
            username="tatiana_ver_test",
            email="tatiana_ver@test.com",
            password="Password123!",
            name="Teacher Tatiana",
            role=UserRole.PROFESSOR,
        )
        self.student = User.objects.create_user(
            username="joao_ver_test",
            email="joao_ver@test.com",
            password="Password123!",
            name="João Pedro",
            role=UserRole.STUDENT,
            level="A2",
        )
        self.student_headers = {
            "HTTP_AUTHORIZATION": f"Bearer {create_access_token({'sub': self.student.username, 'role': self.student.role})}"
        }
        self.teacher_headers = {
            "HTTP_AUTHORIZATION": f"Bearer {create_access_token({'sub': self.teacher.username, 'role': self.teacher.role})}"
        }

        self.te_url = "https://test-english.com/grammar-points/a2/past-simple-form-use/"
        self.scraped = ScrapedActivityContent.objects.create(
            url=self.te_url,
            slug="past-simple-form-use",
            title="Past simple – form and use",
            category="grammar",
            level="A2",
            questions=[
                {
                    "id": "ex1_q1",
                    "number": 1,
                    "tab_index": 1,
                    "tab_label": "Exercise 1",
                    "question": "Yesterday I _______ to the cinema.",
                    "input_type": "mcq",
                    "options": ["go", "went", "gone"],
                    "correct_answer": "went",
                    "accepted_answers": ["went"],
                    "explanation": "Past simple of go is went.",
                },
                {
                    "id": "ex1_q2",
                    "number": 2,
                    "tab_index": 1,
                    "tab_label": "Exercise 1",
                    "question": "She _______ like the movie.",
                    "input_type": "fill_blank",
                    "options": [],
                    "correct_answer": "didn't",
                    "accepted_answers": ["didn't", "did not"],
                    "explanation": "Use didn't + base verb.",
                },
                {
                    "id": "ex2_q1",
                    "number": 1,
                    "tab_index": 2,
                    "tab_label": "Exercise 2",
                    "question": "They _______ happy yesterday.",
                    "input_type": "select",
                    "options": ["was", "were", "are"],
                    "correct_answer": "were",
                    "accepted_answers": ["were"],
                    "explanation": "Plural subject takes were.",
                },
            ],
            extra_data={
                "exercises": [
                    {
                        "tab_index": 1,
                        "tab_label": "Exercise 1",
                        "instructions": "Choose or type the past simple form.",
                        "questions": [
                            {
                                "id": "ex1_q1",
                                "number": 1,
                                "question": "Yesterday I _______ to the cinema.",
                                "input_type": "mcq",
                                "options": ["go", "went", "gone"],
                                "correct_answer": "went",
                                "accepted_answers": ["went"],
                                "explanation": "Past simple of go is went.",
                            },
                            {
                                "id": "ex1_q2",
                                "number": 2,
                                "question": "She _______ like the movie.",
                                "input_type": "fill_blank",
                                "options": [],
                                "correct_answer": "didn't",
                                "accepted_answers": ["didn't", "did not"],
                                "explanation": "Use didn't + base verb.",
                            },
                        ],
                    },
                    {
                        "tab_index": 2,
                        "tab_label": "Exercise 2",
                        "instructions": "Select the right form of to be.",
                        "questions": [
                            {
                                "id": "ex2_q1",
                                "number": 1,
                                "question": "They _______ happy yesterday.",
                                "input_type": "select",
                                "options": ["was", "were", "are"],
                                "correct_answer": "were",
                                "accepted_answers": ["were"],
                                "explanation": "Plural subject takes were.",
                            }
                        ],
                    },
                ],
                "explanation_text": "Past simple describes finished past actions.",
            },
        )

    def test_direct_submission_and_trail_toggle_blocked_without_verification(self):
        # 1. Direct POST /activities/submissions for external activity -> 403
        r_sub = self.client.post(
            "/activities/submissions",
            data=json.dumps({
                "activity_id": self.te_url,
                "activity_type": "grammar",
                "score": 100,
                "metadata": {"url": self.te_url, "title": "Past simple", "category": "grammar"},
            }),
            content_type="application/json",
            **self.student_headers,
        )
        self.assertEqual(r_sub.status_code, 403)

        # 2. Direct POST /users/trail/step/status for external trail step -> 403
        with patch("apps.users.learning_trails.notify_teacher"), patch("apps.users.learning_trails.notify_user"):
            LearningTrailService.save_student_trail(
                self.teacher,
                self.student.username,
                {
                    "title": "A2 Trail",
                    "level": "A2",
                    "is_unlocked_for_student": True,
                    "phases": [
                        {
                            "id": "ph-1",
                            "number": 1,
                            "title": "Phase 1",
                            "steps": [
                                {
                                    "id": "st-past",
                                    "category": "grammar",
                                    "title": "Past simple – form and use",
                                    "route": self.te_url,
                                }
                            ],
                        }
                    ],
                },
            )

        r_trail = self.client.post(
            "/users/trail/step/status",
            data=json.dumps({"phase_id": "ph-1", "step_id": "st-past", "is_completed": True, "status": "completed"}),
            content_type="application/json",
            **self.student_headers,
        )
        self.assertEqual(r_trail.status_code, 403)

        # 3. Direct POST /activities/podcasts/{id}/complete without listening check -> 403
        r_pod = self.client.post(
            "/activities/podcasts/pod_test_1/complete",
            data="{}",
            content_type="application/json",
            **self.student_headers,
        )
        self.assertEqual(r_pod.status_code, 403)

    def test_native_interactive_mode_strips_answers_grades_server_side_and_syncs_trail(self):
        with patch("apps.users.learning_trails.notify_teacher"), patch("apps.users.learning_trails.notify_user"):
            LearningTrailService.save_student_trail(
                self.teacher,
                self.student.username,
                {
                    "title": "A2 Trail",
                    "level": "A2",
                    "is_unlocked_for_student": True,
                    "phases": [
                        {
                            "id": "ph-1",
                            "number": 1,
                            "title": "Phase 1",
                            "steps": [
                                {
                                    "id": "st-past",
                                    "category": "grammar",
                                    "title": "Past simple – form and use",
                                    "route": self.te_url,
                                }
                            ],
                        }
                    ],
                },
            )

        # 1. Load native exercise -> must have 2 tabs, 3 questions, ZERO leaked answers
        r_load = self.client.post(
            "/activities/verify/native-content",
            data=json.dumps({
                "url": self.te_url,
                "category": "grammar",
                "level": "A2",
                "title": "Past simple – form and use",
                "trail_phase_id": "ph-1",
                "trail_step_id": "st-past",
            }),
            content_type="application/json",
            **self.student_headers,
        )
        self.assertEqual(r_load.status_code, 200)
        body = r_load.json()
        self.assertTrue(body["ok"])
        self.assertEqual(body["tabs_count"], 2)
        self.assertEqual(body["total_questions"], 3)
        self.assertNotIn("correct_answer", json.dumps(body["exercises"]))
        attempt_id = body["attempt_id"]

        # 2. Failing attempt (1/3 = 33% < 70%) -> no XP, not completed, logs real UserError
        r_fail = self.client.post(
            "/activities/verify/native-submit",
            data=json.dumps({
                "attempt_id": attempt_id,
                "answers": {"ex1_q1": "go", "ex1_q2": "don't", "ex2_q1": "were"},
            }),
            content_type="application/json",
            **self.student_headers,
        )
        self.assertEqual(r_fail.status_code, 200)
        fail_data = r_fail.json()
        self.assertFalse(fail_data["passed"])
        self.assertEqual(fail_data["xp_earned"], 0)
        self.assertEqual(ActivitySubmission.objects.filter(username=self.student.username, status="completed").count(), 0)
        self.assertGreaterEqual(UserError.objects.filter(username=self.student.username).count(), 1)

        # 3. Passing attempt using contraction equivalence ("do not" vs "didn't" fails, "did not" passes!)
        with patch("apps.notifications.websocket.notify_teacher"), \
             patch("apps.notifications.websocket.notify_user"), \
             patch("apps.notifications.websocket.notify_all_users"):
            r_pass = self.client.post(
                "/activities/verify/native-submit",
                data=json.dumps({
                    "attempt_id": attempt_id,
                    "answers": {"ex1_q1": "went", "ex1_q2": "did not", "ex2_q1": "were"},
                }),
                content_type="application/json",
                **self.student_headers,
            )
        self.assertEqual(r_pass.status_code, 200)
        pass_data = r_pass.json()
        self.assertTrue(pass_data["passed"])
        self.assertEqual(pass_data["score"], 100)
        self.assertEqual(pass_data["xp_earned"], 25)

        # Verify DB submission has verified metadata & trail step auto-completed!
        sub = ActivitySubmission.objects.filter(username=self.student.username, status="completed").first()
        self.assertIsNotNone(sub)
        self.assertEqual(sub.metadata.get("verification_status"), "verified")
        self.assertEqual(sub.metadata.get("verification_method"), "native_interactive")

        self.student.refresh_from_db()
        trail = LearningTrailService.get_student_trail(self.student)
        self.assertTrue(trail["phases"][0]["steps"][0]["is_completed"])

    def test_screenshot_proof_timer_duplicate_detection_ai_and_teacher_review(self):
        with tempfile.TemporaryDirectory() as tmp_media, override_settings(MEDIA_ROOT=tmp_media):
            wordwall_url = "https://wordwall.net/resource/123456/past-simple-game"
            img_bytes = _make_test_png(color=(40, 90, 200))

            # 1. Start attempt -> timer enforced (immediate upload rejected with 422)
            r_start = self.client.post(
                "/activities/verify/start",
                data=json.dumps({
                    "url": wordwall_url,
                    "activity_type": "games",
                    "title": "Past Simple WordWall",
                    "level": "A2",
                }),
                content_type="application/json",
                **self.student_headers,
            )
            self.assertEqual(r_start.status_code, 200)
            attempt_id = r_start.json()["attempt_id"]

            r_early = self.client.post(
                "/activities/verify/proof",
                data={
                    "attempt_id": attempt_id,
                    "url": wordwall_url,
                    "activity_type": "games",
                    "title": "Past Simple WordWall",
                    "file": SimpleUploadedFile("proof1.png", img_bytes, content_type="image/png"),
                },
                **self.student_headers,
            )
            self.assertEqual(r_early.status_code, 422)

            # Fast-forward attempt started_at by 90s
            ActivityAttempt.objects.filter(id=attempt_id).update(
                started_at=django_timezone.now() - timedelta(seconds=90)
            )

            # 2. Gemini Vision returns approved -> awards +25 XP with extracted score 85%
            with patch(
                "apps.activities.verification_service.ActivityVerificationService._analyze_proof_with_gemini_vision",
                return_value={
                    "verdict": "approved",
                    "confidence": 92,
                    "matches_site": True,
                    "matches_activity_title": True,
                    "appears_completed": True,
                    "extracted_score": 85,
                    "exercises_completed_hint": "Score 17/20",
                    "reason_pt": "Tela final do WordWall confirmada com 85%.",
                },
            ), patch("apps.activities.assets_service.CloudinaryService.configure"), \
               patch("apps.activities.assets_service.CloudinaryService._configured", False), \
               patch("apps.notifications.websocket.notify_teacher"), \
               patch("apps.notifications.websocket.notify_user"), \
               patch("apps.notifications.websocket.notify_all_users"):
                r_ok = self.client.post(
                    "/activities/verify/proof",
                    data={
                        "attempt_id": attempt_id,
                        "url": wordwall_url,
                        "activity_type": "games",
                        "title": "Past Simple WordWall",
                        "file": SimpleUploadedFile("proof1.png", img_bytes, content_type="image/png"),
                    },
                    **self.student_headers,
                )
            self.assertEqual(r_ok.status_code, 200)
            ok_data = r_ok.json()
            self.assertEqual(ok_data["verification_status"], "verified")
            self.assertEqual(ok_data["extracted_score"], 85)
            self.assertEqual(ok_data["xp_earned"], 25)

            # 3. Attempt to REUSE the same screenshot on a different activity -> blocked by SHA-256 / dHash!
            other_url = "https://lingoclip.app/lyrics/demo-song"
            att2 = ActivityAttempt.objects.create(
                username=self.student.username,
                activity_key=other_url,
                activity_type="musics",
                title="Bohemian Rhapsody",
                status="started",
            )
            ActivityAttempt.objects.filter(id=att2.id).update(
                started_at=django_timezone.now() - timedelta(seconds=120)
            )
            r_dup = self.client.post(
                "/activities/verify/proof",
                data={
                    "attempt_id": str(att2.id),
                    "url": other_url,
                    "activity_type": "musics",
                    "title": "Bohemian Rhapsody",
                    "file": SimpleUploadedFile("reused.png", img_bytes, content_type="image/png"),
                },
                **self.student_headers,
            )
            self.assertEqual(r_dup.status_code, 200)
            dup_data = r_dup.json()
            self.assertFalse(dup_data["ok"])
            self.assertTrue(dup_data["duplicate_detected"])

            # 4. Different screenshot returns needs_review -> 0 XP, visible to Teacher Tatiana -> Teacher approves -> +25 XP!
            img_bytes_2 = _make_test_png(color=(180, 50, 70), stripe_color=(20, 20, 20))
            with patch(
                "apps.activities.verification_service.ActivityVerificationService._analyze_proof_with_gemini_vision",
                return_value={
                    "verdict": "needs_review",
                    "confidence": 60,
                    "matches_site": True,
                    "matches_activity_title": False,
                    "appears_completed": True,
                    "extracted_score": 90,
                    "exercises_completed_hint": "Music score visible",
                    "reason_pt": "Print cortado no título; encaminhado para a Professora Tatiana.",
                },
            ), patch("apps.activities.assets_service.CloudinaryService.configure"), \
               patch("apps.activities.assets_service.CloudinaryService._configured", False), \
               patch("apps.notifications.websocket.notify_teacher"):
                r_rev = self.client.post(
                    "/activities/verify/proof",
                    data={
                        "attempt_id": str(att2.id),
                        "url": other_url,
                        "activity_type": "musics",
                        "title": "Bohemian Rhapsody",
                        "file": SimpleUploadedFile("proof2.png", img_bytes_2, content_type="image/png"),
                    },
                    **self.student_headers,
                )
            self.assertEqual(r_rev.status_code, 200)
            rev_data = r_rev.json()
            self.assertEqual(rev_data["verification_status"], "pending_review")
            self.assertEqual(rev_data["xp_earned"], 0)
            proof_id = rev_data["proof_id"]

            # Teacher sees pending proof in Dashboard queue
            r_queue = self.client.get("/dashboard/activity-verifications/pending", **self.teacher_headers)
            self.assertEqual(r_queue.status_code, 200)
            self.assertEqual(r_queue.json()["count"], 1)
            self.assertEqual(r_queue.json()["items"][0]["id"], proof_id)

            # Teacher approves proof -> unlocks +25 XP
            with patch("apps.notifications.websocket.notify_teacher"), \
                 patch("apps.notifications.websocket.notify_user"), \
                 patch("apps.notifications.websocket.notify_all_users"):
                r_app = self.client.post(
                    f"/dashboard/activity-verifications/{proof_id}/review",
                    data=json.dumps({"decision": "approve", "teacher_note": "Ótimo trabalho!"}),
                    content_type="application/json",
                    **self.teacher_headers,
                )
            self.assertEqual(r_app.status_code, 200)
            self.assertEqual(r_app.json()["review_status"], "teacher_approved")
            self.assertEqual(r_app.json()["xp_earned"], 25)

            # Policy endpoint updates mode cleanly
            r_pol = self.client.put(
                "/dashboard/config/activity-verification",
                data=json.dumps({"mode": "proof_only", "min_seconds_external": 20}),
                content_type="application/json",
                **self.teacher_headers,
            )
            self.assertEqual(r_pol.status_code, 200)
            self.assertEqual(r_pol.json()["mode"], "proof_only")
            self.assertEqual(r_pol.json()["min_seconds_external"], 20)
            # Restore default 'both'
            ActivityVerificationService.update_verification_config(self.teacher, {"mode": "both", "min_seconds_external": 45})
