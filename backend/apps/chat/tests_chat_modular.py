import base64
import json
import os
import tempfile
import uuid
from unittest.mock import AsyncMock, patch

from django.test import TestCase, override_settings

from apps.authentication.models import User
from apps.authentication.security import create_access_token
from apps.chat.models import CEFRSimulation, Conversation, Message


class ChatPhase2ModularTests(TestCase):
    def setUp(self):
        self.user = User.objects.create(
            username="chat_phase2_student",
            email="chat_phase2@example.com",
            name="Maria Silva",
            password="hashed_password",
            level="A2",
            profile={},
        )
        self.token = create_access_token({"sub": self.user.username})
        self.auth_headers = {"HTTP_AUTHORIZATION": f"Bearer {self.token}"}

    def test_backwards_compatible_imports_and_shared_groq_keys(self):
        from shared.ai_keys import get_groq_keys as shared_get_groq_keys
        from apps.chat.services.audio import get_groq_keys as audio_get_groq_keys
        from apps.chat.services import (
            AIService,
            ConversationService,
            SimulationService,
            build_conversation_context,
            call_meta_llama,
            get_groq_keys as services_get_groq_keys,
            get_tati_system_prompt,
            strip_repeated_greeting,
        )
        from apps.chat.leveling import LevelingService as PkgLevelingService
        from apps.chat.leveling import (
            LevelingService as ShimLevelingService,
            load_leveling_questions,
        )
        from apps.chat.documents import DocumentService as PkgDocumentService
        from apps.chat.documents import (
            DocumentService as ShimDocumentService,
            get_media_docs_dir,
        )
        from apps.chat.api.simulations import (
            _clean_complete_reply,
            _fix_time_greeting,
            _get_level_prompt_rules,
            _get_scenario_details,
            _get_time_greeting_context,
            simulation_router,
        )
        from apps.chat.services.word_lookup import WordLookupService
        from apps.chat.routing import websocket_urlpatterns
        from apps.chat.consumers import ChatConsumer

        self.assertIs(audio_get_groq_keys, shared_get_groq_keys)
        self.assertIs(services_get_groq_keys, shared_get_groq_keys)
        self.assertIs(PkgLevelingService, ShimLevelingService)
        self.assertIs(PkgDocumentService, ShimDocumentService)
        self.assertFalse(hasattr(WordLookupService, "_get_groq_keys"))
        self.assertTrue(callable(load_leveling_questions))
        self.assertTrue(callable(get_media_docs_dir))
        self.assertTrue(callable(call_meta_llama))
        self.assertTrue(callable(get_tati_system_prompt))
        self.assertTrue(callable(build_conversation_context))
        self.assertTrue(callable(strip_repeated_greeting))
        self.assertTrue(callable(_get_time_greeting_context))
        self.assertTrue(callable(_fix_time_greeting))
        self.assertTrue(callable(_clean_complete_reply))
        self.assertTrue(callable(_get_level_prompt_rules))
        self.assertTrue(callable(_get_scenario_details))
        self.assertIsNotNone(simulation_router)
        self.assertIsNotNone(AIService)
        self.assertIsNotNone(ConversationService)
        self.assertIsNotNone(SimulationService)
        self.assertTrue(len(websocket_urlpatterns) >= 1)
        self.assertIsNotNone(ChatConsumer)

        questions = load_leveling_questions()
        self.assertIsInstance(questions, dict)
        self.assertIn("A1", questions)

    def test_prompts_and_greeting_helpers(self):
        from apps.chat.services import (
            _clean_complete_reply,
            _fix_time_greeting,
            get_tati_system_prompt,
            strip_repeated_greeting,
        )

        prompt = get_tati_system_prompt(self.user, difficulty="B1", has_prior_turns=True)
        self.assertTrue(len(prompt) > 20)

        stripped = strip_repeated_greeting(
            "Good evening, Maria! Let's practice past tense verbs today.",
            has_prior_turns=True,
            user_text="I went to the park yesterday.",
        )
        self.assertTrue(stripped.startswith("Let's practice"))

        self.assertEqual(
            _fix_time_greeting("Good morning! How are you?", "evening"),
            "Good evening! How are you?",
        )
        self.assertEqual(
            _clean_complete_reply("Hello there. How are you doing today? And also"),
            "Hello there. How are you doing today?",
        )

    @patch("apps.chat.services.audio.AudioService.text_to_speech", return_value="ZmFrZS1hdWRpbw==")
    @patch("apps.chat.services.ai_reply.call_groq_chat", return_value=("Great job practicing today!", "groq/test-model"))
    def test_conversation_crud_and_chat_streaming_smoke(self, mock_groq, mock_tts):
        from apps.chat.schemas import CreateConversationInput
        from apps.chat.services import AIService, ConversationService

        conv = ConversationService.create_conversation(
            self.user, CreateConversationInput(title="Modular Chat Test")
        )
        convs = ConversationService.list_conversations(self.user)
        self.assertTrue(any(c["id"] == conv.id for c in convs))

        streamed_tokens = []

        def fake_groq_stream(*args, **kwargs):
            on_token = kwargs.get("on_token")
            if on_token:
                on_token("Hello ")
                on_token("Maria!")
            return "Hello Maria!", "groq/test-stream"

        mock_groq.side_effect = fake_groq_stream
        reply = AIService.generate_reply(
            user=self.user,
            conversation_id=conv.id,
            user_text="I want to practice travel English.",
            on_token=streamed_tokens.append,
        )
        self.assertEqual(reply["reply"], "Hello Maria!")
        self.assertEqual("".join(streamed_tokens), "Hello Maria!")
        self.assertEqual(reply["audio_b64"], "ZmFrZS1hdWRpbw==")

        msgs = ConversationService.get_messages(self.user, conv.id)
        self.assertEqual(len(msgs), 2)

        # HTTP streaming endpoint smoke test
        stream_res = self.client.post(
            "/api/chat/message/stream",
            data=json.dumps({"conversation_id": conv.id, "message": "How do I check in?"}),
            content_type="application/json",
            **self.auth_headers,
        )
        self.assertEqual(stream_res.status_code, 200)
        body = b"".join(stream_res.streaming_content).decode("utf-8")
        self.assertIn("data:", body)

        del_res = ConversationService.delete_conversation(self.user, conv.id)
        self.assertTrue(del_res["ok"])

    @patch("apps.chat.services.audio.AudioService.text_to_speech_async", new_callable=AsyncMock, return_value="ZmFrZS10dHM=")
    @patch("apps.chat.services.audio.AudioService.transcribe_audio_async", new_callable=AsyncMock, return_value="hello teacher")
    def test_voice_tts_and_stt_smoke(self, mock_stt, mock_tts):
        tts_res = self.client.post(
            "/api/chat/tts",
            data=json.dumps({"text": "Hello student", "accent": "en-US"}),
            content_type="application/json",
            **self.auth_headers,
        )
        self.assertEqual(tts_res.status_code, 200)
        self.assertEqual(tts_res.json().get("audio_b64"), "ZmFrZS10dHM=")

        stt_res = self.client.post(
            "/api/chat/transcribe",
            data=json.dumps({"audio": "ZmFrZS1hdWRpbw=="}),
            content_type="application/json",
            **self.auth_headers,
        )
        self.assertEqual(stt_res.status_code, 200)
        self.assertEqual(stt_res.json().get("text"), "hello teacher")

    @patch("apps.chat.services.simulations.SimulationScenario.objects.filter", return_value=[])
    @patch("apps.chat.services.audio.AudioService.text_to_speech_async", new_callable=AsyncMock, return_value="ZmFrZS1zaW0=")
    @patch("apps.chat.services.simulations.get_groq_keys", return_value=[])
    def test_simulation_api_smoke(self, mock_keys, mock_tts, mock_sim_qs):
        cefr_sim = CEFRSimulation.objects.create(
            id=uuid.uuid4(),
            level="A2",
            topic="Airport Check-in",
            scenario="Practice checking in at an airport.",
            roles={"student": "Traveler", "ai": "Check-in Agent"},
            goal="Check in luggage and get boarding pass",
            is_published=True,
        )
        scenario_id = f"cefr_sim_{cefr_sim.id}"

        list_res = self.client.get("/api/simulation/scenarios?level=A2")
        self.assertEqual(list_res.status_code, 200)
        self.assertTrue(any(s["id"] == scenario_id for s in list_res.json()))

        detail_res = self.client.get(f"/api/simulation/scenarios/{scenario_id}")
        self.assertEqual(detail_res.status_code, 200)
        self.assertEqual(detail_res.json()["name"], "Airport Check-in")

        start_res = self.client.post(
            "/api/simulation/start",
            data=json.dumps({"scenario_id": scenario_id, "accent": "en-US"}),
            content_type="application/json",
            **self.auth_headers,
        )
        self.assertEqual(start_res.status_code, 200)
        conv_id = start_res.json()["conversation_id"]
        self.assertTrue(conv_id.startswith("sim_"))

        msg_res = self.client.post(
            "/api/simulation/message",
            data=json.dumps(
                {
                    "conversation_id": conv_id,
                    "scenario_id": scenario_id,
                    "content": "Here is my passport.",
                }
            ),
            content_type="application/json",
            **self.auth_headers,
        )
        self.assertEqual(msg_res.status_code, 200)
        self.assertIn("reply", msg_res.json())

        eval_res = self.client.post(
            "/api/simulation/evaluate",
            data=json.dumps({"scenario_id": scenario_id, "messages": []}),
            content_type="application/json",
            **self.auth_headers,
        )
        self.assertEqual(eval_res.status_code, 200)
        self.assertTrue(eval_res.json()["success"])

        prog_res = self.client.get("/api/simulation/progress", **self.auth_headers)
        self.assertEqual(prog_res.status_code, 200)
        self.assertIn(scenario_id, prog_res.json()["completed"])

    @patch("apps.chat.services.audio.AudioService.text_to_speech", return_value="ZmFrZS1sdmw=")
    @patch("apps.chat.leveling.emails.BrevoEmailService.send_email_detailed", return_value={"success": True})
    @patch(
        "apps.chat.leveling.service.LevelingService._evaluate_answer",
        return_value={
            "is_correct": True,
            "mistakes": [],
            "corrections": [],
            "pedagogical_feedback": "Well done!",
        },
    )
    def test_authenticated_leveling_flow_and_early_finish(self, mock_eval, mock_email, mock_tts):
        from apps.chat.leveling import LevelingService

        started = LevelingService.start_leveling_session(self.user, total_questions=4)
        conv_id = started["conversation_id"]
        self.assertTrue(LevelingService.is_leveling_conversation(self.user, conv_id))

        step1 = LevelingService.process_leveling_step(
            self.user, conv_id, "My name is Maria and I am from Brazil."
        )
        self.assertTrue(step1["ok"])
        self.assertFalse(step1["completed"])

        finished = LevelingService.finish_leveling_early(self.user, conv_id)
        self.assertTrue(finished["ok"])
        self.assertTrue(finished["completed"])
        self.assertTrue(finished["email_sent"])
        self.assertFalse(LevelingService.is_leveling_conversation(self.user, conv_id))

    @patch("apps.chat.documents.generator.get_groq_keys", return_value=[])
    def test_document_service_reader_and_generator(self, mock_keys):
        from apps.chat.documents import DocumentService

        sample_b64 = base64.b64encode(b"Hello English learners!").decode("utf-8")
        extracted = DocumentService.read_uploaded_files(
            [{"filename": "notes.txt", "base64": sample_b64}]
        )
        self.assertIn("Hello English learners!", extracted)
        self.assertEqual(DocumentService.detect_target_format("Gere slides pptx"), "pptx")
        self.assertEqual(DocumentService.detect_target_format("Crie documento word"), "docx")
        self.assertEqual(DocumentService.detect_target_format("Faça um resumo"), "pdf")
        should_gen, fmt = DocumentService.should_generate_document("Crie um resumo em pdf")
        self.assertTrue(should_gen)
        self.assertEqual(fmt, "pdf")

        with tempfile.TemporaryDirectory() as tmpdir:
            with override_settings(MEDIA_ROOT=tmpdir):
                for fmt in ("pdf", "docx", "pptx"):
                    doc = DocumentService.generate_document_from_instruction(
                        user_text=f"Create a study guide in {fmt}",
                        files_extracted_text=extracted,
                        student_name="Maria",
                        target_format=fmt,
                    )
                    self.assertEqual(doc["format"], fmt)
                    generated_path = os.path.join(tmpdir, "generated_docs", doc["filename"])
                    self.assertTrue(os.path.exists(generated_path))
                    self.assertGreater(os.path.getsize(generated_path), 0)

    def test_openapi_schema_preserves_chat_and_simulation_routes(self):
        from app.api import api

        schema = api.get_openapi_schema()
        paths = schema.get("paths", {})
        expected_paths = [
            "/api/v1/chat/conversations",
            "/api/v1/chat/message",
            "/api/v1/chat/message/stream",
            "/api/v1/chat/tts",
            "/api/v1/chat/transcribe",
            "/api/v1/chat/leveling/start",
            "/api/v1/chat/leveling/public/start",
            "/api/v1/chat/leveling/public/step",
            "/api/v1/chat/leveling/public/submit",
            "/api/v1/simulation/scenarios",
            "/api/v1/simulation/scenarios/{scenario_id}",
            "/api/v1/simulation/start",
            "/api/v1/simulation/transcribe",
            "/api/v1/simulation/message",
            "/api/v1/simulation/evaluate",
            "/api/v1/simulation/progress",
            "/api/v1/simulation/complete/{scenario_id}",
        ]
        for expected in expected_paths:
            self.assertIn(expected, paths, f"Missing OpenAPI route: {expected}")

    def test_cross_user_conversation_isolation_strict(self):
        from ninja.errors import HttpError
        from apps.authentication.models import User
        from apps.chat.schemas import CreateConversationInput
        from apps.chat.services import ConversationService

        prog = User.objects.create(
            username="prog_owner",
            email="prog_owner@example.com",
            name="Programador",
            password="hashed_password",
            role="programador",
        )
        other_student = User.objects.create(
            username="new_test_student",
            email="new_test_student@example.com",
            name="New Test",
            password="hashed_password",
            role="student",
        )
        prog_conv = ConversationService.create_conversation(
            prog, CreateConversationInput(title="Private Prog Chat")
        )
        self.assertEqual(len(ConversationService.list_conversations(other_student)), 0)

        with self.assertRaises(HttpError) as ctx_msgs:
            ConversationService.get_messages(other_student, prog_conv.id)
        self.assertEqual(ctx_msgs.exception.status_code, 403)

        # Mesmo outra conta staff/student não deve acessar conversa privada de outro usuário
        teacher = User.objects.create(
            username="other_staff",
            email="other_staff@example.com",
            name="Other Staff",
            password="hashed_password",
            role="teacher",
        )
        with self.assertRaises(HttpError) as ctx_staff:
            ConversationService.get_messages(teacher, prog_conv.id)
        self.assertEqual(ctx_staff.exception.status_code, 403)
