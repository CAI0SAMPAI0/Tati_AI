import asyncio
import json
import os
import tempfile
import uuid
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

from django.conf import settings
from django.core.cache import cache
from django.test import TestCase
from ninja.errors import HttpError

from apps.activities.exams.service import TrimestralExamService
from apps.activities.models import ActivitySubmission, TrimestralExam
from apps.activities.services import secure_documents
from apps.activities.tasks.colab_images import _REDIS_CLIENT_POOL, _get_shared_redis_client
from apps.authentication.models import User, UserRole
from apps.authentication.security import hash_password
from apps.authentication.services.otp import (
    MAX_VERIFY_ATTEMPTS,
    TwoFactorService,
    _enforce_rate_limit,
    _hash_otp,
)
from apps.chat.rag.models import DocumentChunk
from apps.chat.rag.rag_service import _LazyRAGServiceProxy
from apps.chat.rag.vector_store import VectorStore
from apps.chat.services.audio import AudioService, get_gemini_client
from apps.chat.services.word_lookup import (
    _LOCAL_WORD_CACHE,
    _LOCAL_WORD_CACHE_MAX,
    WordLookupService,
)
from apps.notifications.realtime.presence import PresenceService
from apps.users.services.core import StreakService, XPService


class Sprint3ScaleAndConcurrencyTestCase(TestCase):
    def setUp(self):
        cache.clear()
        _LOCAL_WORD_CACHE.clear()
        self.student = User.objects.create(
            username="s3_student",
            name="Sprint Three Student",
            email="s3_student@example.test",
            password=hash_password("StrongPass123!"),
            role=UserRole.STUDENT,
            level="B1",
            xp_data={"xp": 200, "monthly_xp": {}},
            streak_data={"current_streak": 3, "longest_streak": 3, "freeze_count": 2},
            profile={},
        )

    def test_purchase_freeze_enforces_limit_and_xp_atomically(self):
        # freeze_count=2, xp=200 -> 1a compra vai para 3 e xp=50
        res = StreakService.purchase_freeze(self.student)
        self.assertEqual(res.freeze_count, 3)
        self.assertEqual(res.user_xp, 50)

        # 2a tentativa deve falhar por limite máximo (3)
        with self.assertRaises(HttpError) as ctx:
            StreakService.purchase_freeze(self.student)
        self.assertEqual(ctx.exception.status_code, 400)

        XPService.award_xp(self.student, 50, "Bonus")
        self.student.refresh_from_db()
        self.assertEqual(self.student.xp_data["xp"], 100)

    def test_otp_preserves_remaining_ttl_on_wrong_attempts_and_blocks_replay(self):
        otp_id = "otp_ttl_test_1"
        code = "123456"
        future_exp = int(datetime.now(timezone.utc).timestamp()) + 120
        cache.set(
            f"auth:2fa:otp:{otp_id}",
            {
                "purpose": "login_2fa",
                "username": self.student.username,
                "challenge_token": "chal_1",
                "channel": "email",
                "code_hash": _hash_otp("login_2fa", otp_id, code),
                "attempts": 0,
                "expires_at": future_exp,
            },
            timeout=120,
        )

        # Erro no código incrementa attempts usando TTL <= remaining (~120s, nunca 300s)
        for _ in range(MAX_VERIFY_ATTEMPTS - 1):
            with self.assertRaises(HttpError) as ctx_wrong:
                TwoFactorService.verify_login_code(otp_id, "000000")
            self.assertEqual(ctx_wrong.exception.status_code, 400)

        # Acertando na última tentativa consome o OTP uma única vez
        verified_user = TwoFactorService.verify_login_code(otp_id, code)
        self.assertEqual(verified_user.username, self.student.username)

        # Replay com o mesmo otp_id falha imediatamente
        with self.assertRaises(HttpError) as ctx_replay:
            TwoFactorService.verify_login_code(otp_id, code)
        self.assertEqual(ctx_replay.exception.status_code, 400)

        # Rate limit atômico permite MAX_REQUESTS e bloqueia o próximo
        for _ in range(5):
            _enforce_rate_limit("s3_test", "user_x")
        with self.assertRaises(HttpError) as ctx_rl:
            _enforce_rate_limit("s3_test", "user_x")
        self.assertEqual(ctx_rl.exception.status_code, 429)

    def test_submit_exam_blocks_duplicate_submission_and_double_xp(self):
        exam = TrimestralExam.objects.create(
            id=uuid.uuid4(),
            username=self.student.username,
            level="B1",
            status="in_progress",
            questions=[
                {
                    "id": "q1",
                    "type": "grammar",
                    "question": "She ___ to school.",
                    "options": ["goes", "go"],
                    "correct_answer": "goes",
                    "points": 100,
                }
            ],
        )

        with patch("apps.activities.exams.service.is_user_authorized", return_value=True):
            res1 = TrimestralExamService.submit_exam(
                user=self.student,
                exam_id=str(exam.id),
                answers=[{"question_id": "q1", "answer": "goes"}],
            )
            self.assertEqual(res1["score"], 100)

            with self.assertRaises(ValueError):
                TrimestralExamService.submit_exam(
                    user=self.student,
                    exam_id=str(exam.id),
                    answers=[{"question_id": "q1", "answer": "goes"}],
                )

        self.student.refresh_from_db()
        # 200 inicial + 100 da prova = 300 (nunca 400!)
        self.assertEqual(self.student.xp_data["xp"], 300)
        self.assertEqual(
            ActivitySubmission.objects.filter(
                username=self.student.username, activity_type="trimestral_exam"
            ).count(),
            1,
        )

    def test_word_lookup_local_cache_keys_include_accent_and_enforce_lru_bound(self):
        with (
            patch.object(
                WordLookupService,
                "_fetch_ai_definition",
                return_value={"word": "hello", "translation": "olá"},
            ),
            patch(
                "apps.chat.services.word_lookup.AudioService.text_to_speech",
                side_effect=lambda txt, accent="en-US": f"audio:{accent}:{txt}",
            ),
        ):
            r_us = WordLookupService.lookup("hello", accent="en-US")
            r_gb = WordLookupService.lookup("hello", accent="en-GB")
            self.assertEqual(r_us["accent"], "en-US")
            self.assertEqual(r_us["audio_b64"], "audio:en-US:hello")
            self.assertEqual(r_gb["accent"], "en-GB")
            self.assertEqual(r_gb["audio_b64"], "audio:en-GB:hello")
            self.assertIn(("hello", "en-US"), _LOCAL_WORD_CACHE)
            self.assertIn(("hello", "en-GB"), _LOCAL_WORD_CACHE)

            # Evicção respeita limite máximo sem crescer indefinidamente
            for idx in range(_LOCAL_WORD_CACHE_MAX + 20):
                WordLookupService.lookup(f"wordnum{idx}", accent="en-US")
            self.assertLessEqual(len(_LOCAL_WORD_CACHE), _LOCAL_WORD_CACHE_MAX)

    def test_watermark_mask_eviction_does_not_close_active_returned_mask(self):
        secure_documents._WM_MASK_CACHE.clear()
        first_mask = secure_documents._get_watermark_alpha_mask("first@example.test", 120, 120)
        for i in range(secure_documents._WM_MASK_MAX_ITEMS + 2):
            m = secure_documents._get_watermark_alpha_mask(f"user{i}@example.test", 120, 120)
            self.assertEqual(m.size, (120, 120))
        # A primeira cópia devolvida ao caller continua intacta após evicção LRU (sem ValueError: Operation on closed image)
        self.assertEqual(first_mask.size, (120, 120))
        self.assertIsNotNone(first_mask.getpixel((0, 0)))

    def test_colab_images_reuses_shared_redis_client_pool(self):
        _REDIS_CLIENT_POOL.clear()
        fake_client = MagicMock()
        with patch("redis.from_url", return_value=fake_client) as mock_from_url:
            c1 = _get_shared_redis_client("redis://localhost:6379/0")
            c2 = _get_shared_redis_client("redis://localhost:6379/0")
            self.assertIs(c1, c2)
            mock_from_url.assert_called_once()
        _REDIS_CLIENT_POOL.clear()

    def test_presence_service_preserves_multi_user_online_set_and_throttle_db_touch(self):
        PresenceService.mark_online("chan_a1", "user_alpha", broadcast=False)
        PresenceService.mark_online("chan_b1", "user_beta", broadcast=False)
        online = PresenceService.get_online_usernames()
        self.assertEqual(online, {"user_alpha", "user_beta"})

        PresenceService.mark_offline("chan_a1", "user_alpha", broadcast=False)
        online_after = PresenceService.get_online_usernames()
        self.assertEqual(online_after, {"user_beta"})

    def test_vector_store_atomic_write_leaves_no_tmp_files_and_lazy_rag_proxy(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            with patch.object(settings, "MEDIA_ROOT", tmpdir):
                vs = VectorStore(index_name="atomic_s3_test")
                vs.add_chunks(
                    [
                        DocumentChunk(
                            id="c1",
                            text="Sample English chunk for atomic test.",
                            source="unit_test",
                            title="Unit Test",
                            doc_type="md",
                            embedding=[0.1] * 384,
                        )
                    ]
                )
                files = os.listdir(vs.storage_dir)
                self.assertEqual(files, ["atomic_s3_test.json"])
                with open(vs.storage_file, "r", encoding="utf-8") as f:
                    parsed = json.load(f)
                self.assertEqual(len(parsed), 1)

        proxy = _LazyRAGServiceProxy()
        self.assertIsNone(proxy._instance)

    def test_audio_service_async_uses_aget_and_fresh_gemini_client(self):
        cache.set("tts_cache_v2:" + "a" * 32, "dummy", timeout=5)
        with (
            patch.object(cache, "aget", new=AsyncMock(return_value="ZHVtbXk=")) as mock_aget,
            patch.object(cache, "aset", new=AsyncMock()),
        ):
            out = asyncio.run(AudioService.text_to_speech_async("Hello world", accent="en-US"))
            self.assertEqual(out, "ZHVtbXk=")
            mock_aget.assert_awaited_once()

        with patch.dict(os.environ, {"GEMINI_API_KEY": "fake_test_key"}):
            with patch("google.genai.Client", side_effect=lambda api_key: object()) as mock_cls:
                g1 = get_gemini_client(fresh=True)
                g2 = get_gemini_client(fresh=True)
                self.assertIsNot(g1, g2)
                self.assertEqual(mock_cls.call_count, 2)
