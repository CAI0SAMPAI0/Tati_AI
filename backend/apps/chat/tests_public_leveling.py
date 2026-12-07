import asyncio
import base64
import json
from unittest.mock import AsyncMock, patch

from django.core.cache import cache
from django.test import TestCase

from apps.authentication.models import User


class PublicCefrLevelingApiTests(TestCase):
    def setUp(self):
        cache.clear()

    def tearDown(self):
        cache.clear()

    @patch("apps.chat.services.audio.AudioService.text_to_speech", return_value="ZmFrZS1tcDM=")
    @patch(
        "apps.chat.leveling.service.LevelingService._evaluate_answer",
        return_value={
            "is_correct": True,
            "mistakes": [],
            "corrections": [],
            "pedagogical_feedback": "Great answer!",
        },
    )
    @patch(
        "apps.notifications.services.BrevoEmailService.send_email_detailed",
        return_value={"success": True},
    )
    def test_public_leveling_full_flow_and_transcribe(self, _mock_email, _mock_eval, _mock_tts):
        # 1. Start public test (unauthenticated)
        start_resp = self.client.post(
            "/api/chat/leveling/public/start",
            data=json.dumps({"total_questions": 4, "accent": "en-GB"}),
            content_type="application/json",
        )
        self.assertEqual(start_resp.status_code, 200)
        start_data = start_resp.json()
        self.assertIn("session_id", start_data)
        self.assertEqual(start_data["current_question"], 1)
        self.assertEqual(start_data["total_questions"], 4)
        self.assertEqual(start_data["accent"], "en-GB")
        self.assertEqual(start_data["audio_b64"], "ZmFrZS1tcDM=")
        session_id = start_data["session_id"]

        # 2. Public transcribe with active session
        fake_webm = b"\x1a\x45\xdf\xa3" + b"\x00" * 200
        fake_b64 = base64.b64encode(fake_webm).decode("ascii")
        with patch(
            "apps.chat.services.audio.AudioService.transcribe_audio_async",
            new=AsyncMock(return_value="My name is Maria and I live in Brazil."),
        ):
            stt_resp = self.client.post(
                "/api/chat/leveling/public/transcribe",
                data=json.dumps({"session_id": session_id, "audio": fake_b64, "accent": "en-GB"}),
                content_type="application/json",
            )
        self.assertEqual(stt_resp.status_code, 200)
        stt_data = stt_resp.json()
        self.assertTrue(stt_data["ok"])
        self.assertEqual(stt_data["text"], "My name is Maria and I live in Brazil.")

        # 3. Public transcribe rejects unknown session
        bad_stt = self.client.post(
            "/api/chat/leveling/public/transcribe",
            data=json.dumps({"session_id": "non-existent-session", "audio": fake_b64}),
            content_type="application/json",
        )
        self.assertEqual(bad_stt.status_code, 404)

        # 4. Step through all 4 questions (also verify alias 'message' works)
        for i in range(4):
            payload = (
                {"session_id": session_id, "user_text": f"Answer number {i + 1} in English.", "accent": "en-GB"}
                if i < 3
                else {"session_id": session_id, "message": "Final answer using alias field.", "accent": "en-GB"}
            )
            step_resp = self.client.post(
                "/api/chat/leveling/public/step",
                data=json.dumps(payload),
                content_type="application/json",
            )
            self.assertEqual(step_resp.status_code, 200)
            step_data = step_resp.json()
            self.assertTrue(step_data["ok"])
            if i < 3:
                self.assertFalse(step_data["completed"])
                self.assertEqual(step_data["current_question"], i + 2)
            else:
                self.assertTrue(step_data["completed"])
                self.assertIn(step_data["new_level"], ["A1", "A2", "B1", "B2"])
                self.assertIn("scores", step_data)

        # 5. Submit results & create lead account
        submit_resp = self.client.post(
            "/api/chat/leveling/public/submit",
            data=json.dumps(
                {
                    "session_id": session_id,
                    "name": "Maria Silva",
                    "email": "maria.cefr@example.com",
                    "create_account": True,
                    "username": "mariacefr",
                    "password": "StrongPassword123",
                }
            ),
            content_type="application/json",
        )
        self.assertEqual(submit_resp.status_code, 200)
        submit_data = submit_resp.json()
        self.assertTrue(submit_data["success"])
        self.assertTrue(submit_data["account_created"])
        self.assertTrue(submit_data["pdf_b64"])
        self.assertIsNotNone(submit_data["token_response"])
        self.assertTrue(submit_data["token_response"]["access_token"])
        self.assertTrue(User.objects.filter(email="maria.cefr@example.com").exists())
