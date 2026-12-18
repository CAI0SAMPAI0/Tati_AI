import asyncio
import base64
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from ninja.errors import HttpError

from apps.activities.api.flashcards import get_flashcard_deck, get_my_flashcards
from apps.activities.models import Module
from apps.activities.services.flashcards import FlashcardService
from apps.activities.tasks.colab_images import (
    _build_custom_colab_prompt,
    _needs_visual_scene_rewrite,
    _sanitize_visual_topic,
)
from apps.chat.models import CEFRSimulation
from apps.chat.services.audio import AudioService
from apps.chat.services.simulations import SimulationService
from apps.dashboard.models import ActivityStudentTarget, ClonedVoiceProfile
from shared.activity_targeting import (
    get_targets,
    is_activity_visible_to_user,
    resolve_target_usernames,
    set_targets,
)
from shared.hermes_mcp_server import TATI_MCP_TOOLS
from shared.omnivoice_service import OmniVoiceService, TEACHER_TATY_ACCENT_ID


class ActivityTargetingTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.teacher = User.objects.create_user(
            username="tatiana_t",
            email="tatiana_t@test.local",
            password="pass123456",
            name="Tatiana",
            role="teacher",
        )
        self.caio = User.objects.create_user(
            username="caio.sampaio",
            email="caio@test.local",
            password="pass123456",
            name="Caio Sampaio",
            role="student",
            level="B1",
        )
        self.maria = User.objects.create_user(
            username="maria.silva",
            email="maria@test.local",
            password="pass123456",
            name="Maria Silva",
            role="student",
            level="B1",
        )

    def test_resolve_target_usernames_accepts_username_name_email(self):
        resolved = resolve_target_usernames(["@caio.sampaio", "Maria Silva", "caio@test.local"])
        self.assertEqual(resolved, ["caio.sampaio", "maria.silva"])

    def test_targeted_flashcard_deck_visibility_and_403(self):
        deck = Module.objects.create(
            title="Grammar Review: Caio's Common Errors",
            description="Targeted errors for Caio",
            level="B1",
            levels=["B1"],
            flashcards=[{"front": "I have been working here since 2022.", "explanation": "Present perfect continuous"}],
            is_published=True,
        )
        public_deck = Module.objects.create(
            title="Everyday Travel Phrases",
            description="Open to all B1 students",
            level="B1",
            levels=["B1"],
            flashcards=[{"front": "Boarding pass", "explanation": "Document to board a plane"}],
            is_published=True,
        )
        deck_id = str(deck.id)
        public_id = str(public_deck.id)
        set_targets("flashcard_module", deck_id, ["caio.sampaio"])

        caio_ids = {str(d["id"]) for d in get_my_flashcards(SimpleNamespace(auth=self.caio))}
        maria_ids = {str(d["id"]) for d in get_my_flashcards(SimpleNamespace(auth=self.maria))}
        teacher_ids = {str(d["id"]) for d in get_my_flashcards(SimpleNamespace(auth=self.teacher))}

        self.assertIn(deck_id, caio_ids)
        self.assertIn(public_id, caio_ids)
        self.assertNotIn(deck_id, maria_ids)
        self.assertIn(public_id, maria_ids)
        self.assertIn(deck_id, teacher_ids)

        # Acesso direto bloqueado (403) para aluna fora da lista
        with self.assertRaises(HttpError) as ctx:
            get_flashcard_deck(SimpleNamespace(auth=self.maria), deck_id)
        self.assertEqual(ctx.exception.status_code, 403)

        # Permitido para Caio e Teacher
        caio_deck = get_flashcard_deck(SimpleNamespace(auth=self.caio), deck_id)
        self.assertEqual(caio_deck["target_students"], ["caio.sampaio"])
        teacher_deck = get_flashcard_deck(SimpleNamespace(auth=self.teacher), deck_id)
        self.assertEqual(str(teacher_deck["id"]), deck_id)

        # Limpar target_students torna público novamente
        set_targets("flashcard_module", deck_id, [])
        self.assertEqual(get_targets("flashcard_module", deck_id), [])
        self.assertFalse(
            ActivityStudentTarget.objects.filter(activity_type="flashcard_module", activity_id=deck_id).exists()
        )
        self.assertTrue(is_activity_visible_to_user(self.maria, []))

    def test_targeted_simulation_visibility_and_403(self):
        cefr_sim = CEFRSimulation.objects.create(
            level="B1",
            topic="Tech Interview Prep for Caio",
            scenario="Targeted roleplay interview",
            roles={"assistant": "Recruiter", "student": "Candidate"},
            goal="Practice answering technical questions",
            is_published=True,
        )
        sim_id = f"cefr_sim_{cefr_sim.id}"
        set_targets("cefr_simulation", sim_id, ["caio.sampaio"])

        from apps.chat.services.simulations import _get_scenario_details

        with patch("apps.chat.services.simulations.SimulationScenario.objects.filter", return_value=[]):
            caio_sims = {str(s["id"]) for s in SimulationService.list_scenarios_sync(self.caio)}
            maria_sims = {str(s["id"]) for s in SimulationService.list_scenarios_sync(self.maria)}
            teacher_sims = {str(s["id"]) for s in SimulationService.list_scenarios_sync(self.teacher)}

            self.assertIn(sim_id, caio_sims)
            self.assertNotIn(sim_id, maria_sims)
            self.assertIn(sim_id, teacher_sims)

            # Carrega detalhes reais (incluindo target_students do banco) na thread principal do SQLite TestCase
            sc_details = _get_scenario_details(sim_id)
            self.assertEqual(sc_details["target_students"], ["caio.sampaio"])

            with patch("apps.chat.services.simulations._get_scenario_details", return_value=sc_details):
                with self.assertRaises(HttpError) as ctx:
                    asyncio.run(SimulationService.get_scenario(sim_id, user=self.maria))
                self.assertEqual(ctx.exception.status_code, 403)

                caio_sim = asyncio.run(SimulationService.get_scenario(sim_id, user=self.caio))
                self.assertEqual(caio_sim["target_students"], ["caio.sampaio"])

    def test_mcp_tools_expose_target_students(self):
        by_name = {t["name"]: t for t in TATI_MCP_TOOLS}
        self.assertIn("target_students", by_name["tati_create_flashcard_deck"]["inputSchema"]["properties"])
        self.assertIn("target_students", by_name["tati_update_flashcard_deck"]["inputSchema"]["properties"])
        self.assertIn("target_students", by_name["tati_create_simulation"]["inputSchema"]["properties"])
        self.assertIn("target_students", by_name["tati_update_simulation"]["inputSchema"]["properties"])


class FlashcardImagePromptSanitizationTests(TestCase):
    def test_sanitize_visual_topic_strips_grammar_and_student_possessive(self):
        self.assertEqual(_sanitize_visual_topic("Grammar Review: Caio's Common Errors"), "")
        self.assertEqual(_sanitize_visual_topic("CEFR B1 Revision - Maria's Mistakes (17/12)"), "")
        self.assertEqual(_sanitize_visual_topic("Airport Check-in"), "Airport Check in")

    def test_needs_visual_scene_rewrite_detects_grammar_and_legacy_templates(self):
        self.assertTrue(
            _needs_visual_scene_rewrite(
                custom_prompt="",
                front="I have been studying since 2022",
                back="Present perfect continuous",
                topic="Grammar Review: Caio's Common Errors",
            )
        )
        self.assertTrue(
            _needs_visual_scene_rewrite(
                custom_prompt="Clean photo illustrating 'I did not went' in the context of Grammar Review: Caio's Common Errors",
                front="I did not go",
                back="Past simple negative uses base verb",
                topic="Grammar Review: Caio's Common Errors",
            )
        )
        self.assertFalse(
            _needs_visual_scene_rewrite(
                custom_prompt="A smiling barista handing a steaming cappuccino cup over a wooden cafe counter in morning sunlight",
                front="Could I have a cappuccino, please?",
                back="Polite coffee order",
                topic="Coffee Shop",
            )
        )

    def test_build_custom_colab_prompt_never_leaks_grammar_review_or_student_name(self):
        prompt = _build_custom_colab_prompt(
            front="I didn't go to the gym yesterday.",
            back="Use base verb after didn't",
            topic="Grammar Review: Caio's Common Errors",
            custom_prompt="",
        )
        low = prompt.lower()
        self.assertNotIn("grammar review", low)
        self.assertNotIn("caio", low)
        self.assertNotIn("common errors", low)
        self.assertIn("no text", low)


class OmniVoiceServiceTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.teacher = User.objects.create_user(
            username="tatiana_voice_t",
            email="tatiana_voice_t@test.local",
            password="pass123456",
            name="Tatiana",
            role="teacher",
        )
        ClonedVoiceProfile.objects.all().delete()
        OmniVoiceService.invalidate_cache()

    def test_teacher_taty_disabled_by_default(self):
        self.assertFalse(OmniVoiceService.is_teacher_taty_accent_available())

    @patch.dict("os.environ", {"OMNIVOICE_API_URL": "http://127.0.0.1:3900"})
    @patch("shared.omnivoice_service.httpx.Client")
    def test_register_toggle_and_synthesize_with_fallback(self, mock_client_cls):
        mock_client = MagicMock()
        mock_client.__enter__.return_value = mock_client
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {"id": "prof_taty_001", "name": "Teacher Taty"}
        mock_client.post.return_value = mock_resp
        mock_client_cls.return_value = mock_client

        # Simula áudio gravado (>= 1KB)
        fake_wav = b"RIFF" + b"\x00" * 2048
        res = OmniVoiceService.register_and_clone_voice(
            staff_user=self.teacher,
            audio_bytes=fake_wav,
            filename="taty_sample.webm",
            reference_transcript="Hello! I am Teacher Taty.",
            language="Auto",
            activate=False,
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["profile"]["remote_profile_id"], "prof_taty_001")
        self.assertFalse(res["profile"]["is_active"])
        self.assertFalse(OmniVoiceService.is_teacher_taty_accent_available())

        # Ativa o accent Teacher Taty
        toggled = OmniVoiceService.toggle_active(is_active=True)
        self.assertTrue(toggled["ok"])
        self.assertTrue(toggled["profile"]["is_active"])
        self.assertTrue(OmniVoiceService.is_teacher_taty_accent_available())

        # Síntese assíncrona bem-sucedida (retorna base64 de MP3)
        fake_mp3 = b"ID3" + b"\x11" * 1024
        with patch("shared.omnivoice_service.httpx.AsyncClient") as mock_async_cls:
            mock_ac = MagicMock()

            async def _aenter(*args, **kwargs):
                return mock_ac

            async def _aexit(*args, **kwargs):
                return False

            async def _post(*args, **kwargs):
                r = MagicMock()
                r.status_code = 200
                r.content = fake_mp3
                return r

            mock_ac.__aenter__ = _aenter
            mock_ac.__aexit__ = _aexit
            mock_ac.post = _post
            mock_async_cls.return_value = mock_ac

            out_b64 = asyncio.run(OmniVoiceService.synthesize_speech_async("Hello class!"))
            self.assertEqual(base64.b64decode(out_b64), fake_mp3)

        # Quando OmniVoice falha, AudioService cai no fallback Edge-TTS sem erro
        with patch("shared.omnivoice_service.OmniVoiceService.synthesize_speech_async", return_value=""), patch(
            "apps.chat.services.audio.edge_tts.Communicate"
        ) as mock_edge:
            async def _fake_stream():
                yield {"type": "audio", "data": b"EDGE_MP3_BYTES"}

            mock_edge.return_value.stream = _fake_stream
            result_b64 = asyncio.run(
                AudioService.text_to_speech_async("Hello class!", accent=TEACHER_TATY_ACCENT_ID)
            )
            self.assertEqual(base64.b64decode(result_b64), b"EDGE_MP3_BYTES")

    @patch.dict("os.environ", {"OMNIVOICE_API_URL": "https://caio007-audio.hf.space/gradio_api", "HF_TOKEN": "hf_test_tok"})
    def test_hf_space_gradio_queue_sse_synthesis(self):
        ClonedVoiceProfile.objects.create(
            accent_id=TEACHER_TATY_ACCENT_ID,
            display_name="Teacher Taty",
            provider="omnivoice",
            remote_profile_id="prof_hf_001",
            speech_speed=1.0,
            is_active=True,
        )
        OmniVoiceService.invalidate_cache()
        self.assertIsNotNone(OmniVoiceService.get_profile_record(TEACHER_TATY_ACCENT_ID, use_cache=True))
        fake_b64 = base64.b64encode(b"ID3" + b"\x22" * 512).decode("ascii")

        class _FakeStreamCtx:
            status_code = 200

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def aiter_lines(self):
                yield "event: generating"
                yield "data: null"
                yield "event: complete"
                yield f'data: ["{fake_b64}"]'

        class _FakeAsyncClient:
            def __init__(self, *args, **kwargs):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def post(self, url, **kwargs):
                r = MagicMock()
                r.status_code = 200
                r.content = b'{"event_id": "evt_123"}'
                r.json.return_value = {"event_id": "evt_123"}
                return r

            def stream(self, method, url, **kwargs):
                return _FakeStreamCtx()

        with patch("shared.omnivoice_service.httpx.AsyncClient", _FakeAsyncClient):
            out = asyncio.run(OmniVoiceService.synthesize_speech_async("Hello!"))
            self.assertEqual(out, fake_b64)
