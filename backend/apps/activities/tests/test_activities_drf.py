from unittest.mock import AsyncMock, patch
import uuid

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APITestCase

from apps.activities.models import (
    CEFRReference,
    Flashcard,
    PremiumContent,
    PronunciationHistory,
)
from apps.authentication.security import (
    create_access_token,
    create_hub_page_token,
    hash_password,
)
from apps.chat.models import CEFRSimulation
from apps.payments.models import Order

User = get_user_model()


def _auth_header(user):
    token = create_access_token({"sub": user.username, "tv": 1})
    return {"HTTP_AUTHORIZATION": f"Bearer {token}"}


class ActivitiesCoreFlashcardsMediaTests(APITestCase):
    def setUp(self):
        self.student_a1 = User.objects.create(
            username="act_student_a1",
            email="a1@example.com",
            name="Alice A1",
            password=hash_password("secret123"),
            role="student",
            level="A1",
            profile={"token_version": 1},
        )
        self.teacher = User.objects.create(
            username="act_teacher",
            email="teacher@example.com",
            name="Teacher Tati",
            password=hash_password("secret123"),
            role="professor",
            level="C2",
            profile={"token_version": 1},
        )
        self.fc_a1 = Flashcard.objects.create(
            id=uuid.uuid4(),
            level="A1",
            topic="Greetings",
            front="Hello",
            back="Olá",
            is_published=True,
        )
        self.fc_c1 = Flashcard.objects.create(
            id=uuid.uuid4(),
            level="C1",
            topic="Advanced Idioms",
            front="Bite the bullet",
            back="Encarar algo difícil",
            is_published=True,
        )

    def test_flashcards_cefr_filtering_progress_review_and_daily_review(self):
        # Unauthenticated -> 401 on /activities/flashcards/my
        self.assertEqual(self.client.get("/activities/flashcards/my").status_code, 401)

        # Student A1 sees A1 decks, not C1 decks
        r_my = self.client.get("/activities/flashcards/my", **_auth_header(self.student_a1))
        self.assertEqual(r_my.status_code, 200)
        levels = {d.get("level", "").upper() for d in r_my.json()}
        self.assertIn("A1", levels)
        self.assertNotIn("C1", levels)

        # Save progress + alias + review + friday review + daily review
        r_prog = self.client.post(
            "/activities/flashcards/progress",
            {"deck_id": str(self.fc_a1.id), "card_front": "Hello", "status": "wrong"},
            format="json",
            **_auth_header(self.student_a1),
        )
        self.assertEqual(r_prog.status_code, 200)

        r_prog_alias = self.client.post(
            "/activities/flashcards/flashcard-progress",
            {"deck_id": str(self.fc_a1.id), "card_front": "Hello", "status": "correct"},
            format="json",
            **_auth_header(self.student_a1),
        )
        self.assertEqual(r_prog_alias.status_code, 200)

        r_rev = self.client.post(
            "/activities/flashcards/review",
            {"card_id": str(self.fc_a1.id), "quality": 4},
            format="json",
            **_auth_header(self.student_a1),
        )
        self.assertEqual(r_rev.status_code, 200)
        self.assertTrue(r_rev.json()["success"])

        r_fri = self.client.get(
            "/activities/flashcards/review/friday", **_auth_header(self.student_a1)
        )
        self.assertEqual(r_fri.status_code, 200)

        r_daily = self.client.get(
            "/activities/daily-review?limit=5", **_auth_header(self.student_a1)
        )
        self.assertEqual(r_daily.status_code, 200)
        self.assertIn("items", r_daily.json())

        # Modules list works on /api/v1/ prefix too
        r_mod = self.client.get("/api/v1/activities/modules", **_auth_header(self.teacher))
        self.assertEqual(r_mod.status_code, 200)

    def test_media_gamification_submissions_and_image_proxy_ssrf_block(self):
        # Podcasts warmup & progress
        self.assertEqual(self.client.get("/activities/podcasts/warmup").status_code, 200)
        self.assertEqual(self.client.get("/activities/podcasts/progress").status_code, 200)

        # SSRF blocked on image-proxy (loopback / private / untrusted domain)
        self.assertEqual(
            self.client.get("/activities/test-english/image-proxy?url=http://127.0.0.1/admin").status_code,
            400,
        )
        self.assertEqual(
            self.client.get("/activities/liveworksheets/image-proxy?url=https://evil.example.com/a.png").status_code,
            400,
        )

        # Gamification (public / optional auth)
        self.assertEqual(self.client.get("/activities/ranking").status_code, 200)
        self.assertEqual(self.client.get("/activities/trophies").status_code, 200)
        self.assertEqual(self.client.get("/activities/achievements/my").status_code, 200)
        r_goal = self.client.get("/activities/weekly-goal")
        self.assertEqual(r_goal.status_code, 200)
        self.assertEqual(r_goal.json()["total_categories"], 8)

        # Submissions, feedback & bug reports
        r_sub = self.client.post(
            "/activities/submissions",
            {"activity_type": "reading", "activity_id": "read-1", "score": 95},
            format="json",
            **_auth_header(self.student_a1),
        )
        self.assertEqual(r_sub.status_code, 200)
        self.assertEqual(
            self.client.get("/activities/submissions/my", **_auth_header(self.student_a1)).status_code,
            200,
        )

        r_fb = self.client.post(
            "/activities/student-feedback",
            {"area": "flashcards", "rating": 5, "comment": "Muito bom!"},
            format="json",
            **_auth_header(self.student_a1),
        )
        self.assertEqual(r_fb.status_code, 200)
        r_my_fb = self.client.get("/activities/my-feedbacks", **_auth_header(self.student_a1))
        self.assertEqual(r_my_fb.status_code, 200)

        # Bug screenshot rejects invalid MIME (e.g. SVG/HTML)
        svg_file = SimpleUploadedFile("xss.svg", b"<svg></svg>", content_type="image/svg+xml")
        r_shot = self.client.post(
            "/activities/upload-bug-screenshot",
            {"file": svg_file},
            format="multipart",
            **_auth_header(self.student_a1),
        )
        self.assertEqual(r_shot.status_code, 400)


class GrammarSpeechAndExamsDRFTests(APITestCase):
    def setUp(self):
        self.student = User.objects.create(
            username="speech_student",
            email="ss@example.com",
            name="Speech Student",
            password=hash_password("secret123"),
            role="student",
            level="A2",
            profile={"token_version": 1},
        )
        self.teacher = User.objects.create(
            username="speech_teacher",
            email="st@example.com",
            name="Speech Teacher",
            password=hash_password("secret123"),
            role="professor",
            level="C2",
            profile={"token_version": 1},
        )

    def test_grammar_root_and_cache_clear_rbac(self):
        # /grammar, /grammar/ and /activities/grammar all work
        self.assertEqual(self.client.get("/grammar").status_code, 200)
        self.assertEqual(self.client.get("/activities/grammar").status_code, 200)
        # Student cannot clear cache -> 403
        self.assertEqual(
            self.client.post("/grammar/cache-clear", **_auth_header(self.student)).status_code,
            403,
        )
        # Teacher can -> 200
        self.assertEqual(
            self.client.post("/grammar/cache-clear", **_auth_header(self.teacher)).status_code,
            200,
        )

    def test_speech_async_verify_transcribe_tts_and_history(self):
        fake_out = {
            "score": 92.5,
            "transcription": "hello world",
            "words": [{"word": "hello", "score": 95.0, "accuracy": "good", "tip": None}],
            "feedback": "Great job!",
            "pedagogical_tip": "",
            "suggested_sentence": "",
            "correct_audio": "",
            "target": "hello world",
            "recognized": "hello world",
            "is_correct": True,
            "metadata": {"accuracy_score": 92.5, "fluency_score": 90.0},
        }
        with patch(
            "apps.activities.services.SpeechService.verify_pronunciation_async",
            new=AsyncMock(return_value=fake_out),
        ):
            r = self.client.post(
                "/speech/verify-pronunciation",
                {"target_phrase": "hello world", "spoken_phrase": "hello world"},
                format="json",
                **_auth_header(self.student),
            )
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.json()["score"], 92.5)

        # Saved in PronunciationHistory
        self.assertEqual(
            PronunciationHistory.objects.filter(username=self.student.username).count(), 1
        )
        r_hist = self.client.get(
            "/speech/pronunciation-history?limit=10", **_auth_header(self.student)
        )
        self.assertEqual(r_hist.status_code, 200)
        self.assertEqual(len(r_hist.json()), 1)

        with patch(
            "apps.chat.services.audio.AudioService.transcribe_audio_async",
            new=AsyncMock(return_value="good morning"),
        ):
            r_tr = self.client.post(
                "/speech/transcribe",
                {"audio": "dGVzdA=="},
                format="json",
                **_auth_header(self.student),
            )
            self.assertEqual(r_tr.status_code, 200)
            self.assertEqual(r_tr.json()["transcription"], "good morning")

        with patch(
            "apps.chat.services.audio.AudioService.text_to_speech_async",
            new=AsyncMock(return_value="UklGRg=="),
        ):
            r_tts = self.client.post(
                "/speech/tts",
                {"text": "Hello", "accent": "en-US"},
                format="json",
                **_auth_header(self.student),
            )
            self.assertEqual(r_tts.status_code, 200)
            self.assertEqual(r_tts.json()["audio_b64"], "UklGRg==")

    def test_trimestral_exams_both_prefixes_and_reset_rbac(self):
        # Status works on both /exams/trimestral/status and /exams/exams/trimestral/status
        for path in ("/exams/trimestral/status", "/exams/exams/trimestral/status"):
            r = self.client.get(path, **_auth_header(self.teacher))
            self.assertEqual(r.status_code, 200)
            self.assertIn("can_start", r.json())

        # History & 404 on unknown exam_id
        self.assertEqual(
            self.client.get("/exams/trimestral/history", **_auth_header(self.teacher)).status_code,
            200,
        )
        self.assertEqual(
            self.client.get(
                f"/exams/exams/trimestral/{uuid.uuid4()}", **_auth_header(self.teacher)
            ).status_code,
            404,
        )

        # Reset requires teacher
        self.assertEqual(
            self.client.post("/exams/trimestral/reset", **_auth_header(self.student)).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                "/exams/exams/trimestral/reset", **_auth_header(self.teacher)
            ).status_code,
            200,
        )


class HubCatalogAdminPremiumAndSecurityHardeningTests(APITestCase):
    def setUp(self):
        self.owner = User.objects.create(
            username="buyer_owner",
            email="owner@example.com",
            name="Buyer Owner",
            password=hash_password("secret123"),
            role="buyer",
            level="A1",
            profile={"token_version": 1},
        )
        self.other = User.objects.create(
            username="buyer_other",
            email="other@example.com",
            name="Other Buyer",
            password=hash_password("secret123"),
            role="buyer",
            level="A1",
            profile={"token_version": 1},
        )
        self.teacher = User.objects.create(
            username="hub_teacher",
            email="hubteacher@example.com",
            name="Teacher",
            password=hash_password("secret123"),
            role="professor",
            level="C2",
            profile={"token_version": 1},
        )
        self.material = PremiumContent.objects.create(
            id=str(uuid.uuid4()),
            title="E-book Inglês Prático",
            description="Guia completo",
            price=49.9,
            price_students=29.9,
            price_buyers=49.9,
            type="pdf",
            category="ebook",
            is_active=True,
        )
        self.order = Order.objects.create(
            username=self.owner.username,
            total_amount=49.9,
            status="pending",
            payment_method="PIX",
            asaas_id="mp_pay_123456789",
        )

    def test_catalog_checkout_status_idor_hardening(self):
        # 1. Unknown payment_id -> 404 (blocks probing arbitrary MP IDs)
        r_unknown = self.client.get("/catalog/checkout/999999999/status")
        self.assertEqual(r_unknown.status_code, 404)

        # 2. Another authenticated user -> 403 Forbidden (IDOR fixed!)
        r_idor = self.client.get(
            f"/catalog/checkout/{self.order.asaas_id}/status",
            **_auth_header(self.other),
        )
        self.assertEqual(r_idor.status_code, 403)

        # 3. Owner and teacher -> 200 OK
        with patch(
            "apps.activities.services.HubService.get_checkout_status",
            return_value={"status": "pending", "is_approved": False, "paymentId": self.order.asaas_id},
        ):
            r_owner = self.client.get(
                f"/catalog/checkout/{self.order.asaas_id}/status",
                **_auth_header(self.owner),
            )
            self.assertEqual(r_owner.status_code, 200)
            self.assertEqual(r_owner.json()["status"], "pending")

            r_staff = self.client.get(
                f"/catalog/checkout/{self.order.asaas_id}",
                **_auth_header(self.teacher),
            )
            self.assertEqual(r_staff.status_code, 200)

    def test_hub_page_token_isolation_and_admin_premium_crud(self):
        # Token issued for a DIFFERENT content_id -> 403
        wrong_token = create_hub_page_token(self.owner.username, "other-content-id")
        r_wrong = self.client.get(
            f"/activities/hub/{self.material.id}/pages/1?token={wrong_token}"
        )
        self.assertEqual(r_wrong.status_code, 403)

        # Invalid token -> 401
        r_inv = self.client.get(f"/activities/hub/{self.material.id}/pages/1?token=not-a-jwt")
        self.assertEqual(r_inv.status_code, 401)

        # Valid cover (page 0) and authorized page 1 -> 200 image/webp (regression test for int converter in compat_path)
        from django.db import connection
        from apps.activities.services.secure_documents import _RAW_IMAGE_CACHE

        with connection.cursor() as cur:
            try:
                cur.execute("ALTER TABLE premium_content ADD COLUMN secure_pages TEXT")
            except Exception:
                pass
            cur.execute(
                "UPDATE premium_content SET secure_pages = %s WHERE id = %s",
                [
                    f'["{self.material.id}/page_1.webp", "{self.material.id}/page_2.webp"]',
                    str(self.material.id),
                ],
            )

        page0_key = f"{self.material.id}/page_1.webp"
        page1_key = f"{self.material.id}/page_2.webp"
        _RAW_IMAGE_CACHE[page0_key] = b"RIFF\x00\x00\x00\x00WEBPVP8 "
        _RAW_IMAGE_CACHE[page1_key] = b"RIFF\x00\x00\x00\x00WEBPVP8 "
        try:
            r_cover = self.client.get(f"/activities/hub/{self.material.id}/pages/0")
            self.assertEqual(r_cover.status_code, 200)
            self.assertEqual(r_cover["Content-Type"], "image/webp")

            valid_token = create_hub_page_token(self.teacher.username, str(self.material.id))
            r_page1 = self.client.get(
                f"/activities/hub/{self.material.id}/pages/1?token={valid_token}"
            )
            self.assertEqual(r_page1.status_code, 200)
            self.assertEqual(r_page1["Content-Type"], "image/webp")
        finally:
            _RAW_IMAGE_CACHE.pop(page0_key, None)
            _RAW_IMAGE_CACHE.pop(page1_key, None)

        # Public catalog works on /catalog and /activities/hub/public
        self.assertEqual(self.client.get("/catalog").status_code, 200)
        self.assertEqual(self.client.get("/activities/hub/public").status_code, 200)

        # Admin Premium CRUD + RBAC
        self.assertEqual(
            self.client.get("/admin/premium", **_auth_header(self.owner)).status_code, 403
        )
        r_create = self.client.post(
            "/admin/premium",
            {"title": "Novo Workbook", "price": 35.0, "type": "pdf"},
            format="json",
            **_auth_header(self.teacher),
        )
        self.assertEqual(r_create.status_code, 200)
        new_id = r_create.json()["id"]

        r_put = self.client.put(
            f"/admin/premium/{new_id}",
            {"title": "Workbook Atualizado", "price": 40.0},
            format="json",
            **_auth_header(self.teacher),
        )
        self.assertEqual(r_put.status_code, 200)
        self.assertEqual(r_put.json()["title"], "Workbook Atualizado")

        r_del = self.client.delete(f"/admin/premium/{new_id}", **_auth_header(self.teacher))
        self.assertEqual(r_del.status_code, 200)

    def test_flashcard_assets_blocks_svg_xss_and_allows_raster(self):
        svg_file = SimpleUploadedFile(
            "payload.svg",
            b"<svg onload=alert(1)></svg>",
            content_type="image/svg+xml",
        )
        # Student -> 403
        self.assertEqual(
            self.client.post(
                "/flashcard-assets/upload-image",
                {"file": svg_file},
                format="multipart",
                **_auth_header(self.owner),
            ).status_code,
            403,
        )
        # Teacher uploading SVG -> 400 blocked!
        svg_file2 = SimpleUploadedFile(
            "payload.svg",
            b"<svg onload=alert(1)></svg>",
            content_type="image/svg+xml",
        )
        r_svg = self.client.post(
            "/flashcard-assets/upload-image",
            {"file": svg_file2},
            format="multipart",
            **_auth_header(self.teacher),
        )
        self.assertEqual(r_svg.status_code, 400)

        # Teacher uploading PNG -> 200 OK
        png_bytes = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
        png_file = SimpleUploadedFile("ok.png", png_bytes, content_type="image/png")
        with patch("apps.activities.services.assets.CloudinaryService.is_configured", return_value=False):
            r_png = self.client.post(
                "/flashcard-assets/upload-media",
                {"file": png_file},
                format="multipart",
                **_auth_header(self.teacher),
            )
            self.assertEqual(r_png.status_code, 200)
            self.assertEqual(r_png.json()["media_type"], "image")


class CefrAdminAndImagesDRFTests(APITestCase):
    def setUp(self):
        self.student = User.objects.create(
            username="cefr_student",
            email="cs@example.com",
            name="CEFR Student",
            password=hash_password("secret123"),
            role="student",
            level="A1",
            profile={"token_version": 1},
        )
        self.teacher = User.objects.create(
            username="cefr_teacher",
            email="ct@example.com",
            name="CEFR Teacher",
            password=hash_password("secret123"),
            role="professor",
            level="C2",
            profile={"token_version": 1},
        )
        self.fc = Flashcard.objects.create(
            id=uuid.uuid4(),
            level="A1",
            topic="Travel",
            front="Passport",
            back="Passaporte",
            is_published=False,
        )
        self.sim = CEFRSimulation.objects.create(
            id=uuid.uuid4(),
            level="A1",
            topic="Airport",
            scenario="Checking in at the airport",
            roles={"student": "Traveler", "ai": "Agent"},
            goal="Check in luggage",
            is_published=False,
        )

    def test_cefr_admin_rbac_crud_and_upload_hardening(self):
        # Student denied
        self.assertEqual(
            self.client.get("/cefr/admin/all", **_auth_header(self.student)).status_code, 403
        )

        # Teacher lists all
        r_all = self.client.get("/cefr/admin/all?force=1", **_auth_header(self.teacher))
        self.assertEqual(r_all.status_code, 200)
        self.assertEqual(len(r_all.json()["flashcards"]), 1)
        self.assertEqual(len(r_all.json()["simulations"]), 1)

        # Publish flashcard group + update single card + update simulation
        r_grp = self.client.put(
            "/cefr/admin/flashcards/group?level=A1&topic=Travel&is_published=true",
            **_auth_header(self.teacher),
        )
        self.assertEqual(r_grp.status_code, 200)
        self.assertEqual(r_grp.json()["updated"], 1)

        r_single = self.client.patch(
            f"/cefr/admin/flashcards/{self.fc.id}",
            {"back": "Passaporte (atualizado)"},
            format="json",
            **_auth_header(self.teacher),
        )
        self.assertEqual(r_single.status_code, 200)

        r_sim = self.client.put(
            f"/cefr/admin/simulations/cefr_sim_{self.sim.id}",
            {"level": "A2", "is_published": True},
            format="json",
            **_auth_header(self.teacher),
        )
        self.assertEqual(r_sim.status_code, 200)
        self.assertEqual(r_sim.json()["data"]["level"], "A2")

        # Upload material: blocks disallowed extension (.exe/.py)
        bad_file = SimpleUploadedFile("../../evil.py", b"print(1)", content_type="text/plain")
        r_bad = self.client.post(
            "/cefr/admin/upload-material",
            {"files": [bad_file]},
            format="multipart",
            **_auth_header(self.teacher),
        )
        self.assertEqual(r_bad.status_code, 400)

        # Upload material: sanitizes traversal filename for valid .txt
        txt_file = SimpleUploadedFile(
            "../../A2_Grammar_Guide.txt",
            b"Present simple tense practice content.",
            content_type="text/plain",
        )
        with patch(
            "apps.activities.services.assets.CloudinaryService.upload_file",
            return_value="https://cdn.example.com/a2.txt",
        ):
            r_ok = self.client.post(
                "/cefr/admin/upload-material",
                {"files": [txt_file]},
                format="multipart",
                **_auth_header(self.teacher),
            )
            self.assertEqual(r_ok.status_code, 200)
            uploaded = r_ok.json()["results"][0]
            self.assertNotIn("..", uploaded["filename"])
            self.assertEqual(uploaded["cefr_level"], "A2")
            ref_id = uploaded["id"]

        # Update & delete CEFRReference
        self.assertEqual(CEFRReference.objects.filter(id=ref_id).count(), 1)
        r_ref_patch = self.client.patch(
            f"/cefr/admin/references/{ref_id}",
            {"cefr_level": "B1"},
            format="json",
            **_auth_header(self.teacher),
        )
        self.assertEqual(r_ref_patch.status_code, 200)
        self.assertEqual(r_ref_patch.json()["reference"]["cefr_level"], "B1")
        self.assertEqual(
            self.client.delete(
                f"/cefr/admin/references/{ref_id}", **_auth_header(self.teacher)
            ).status_code,
            200,
        )

    def test_cefr_extract_topics_sse_and_images_resolve(self):
        with patch(
            "apps.activities.services.cefr_generator.CEFRGeneratorService.extract_topics_from_references",
            return_value={"success": True, "level": "A1", "topics": [{"topic": "Food", "items": []}]},
        ):
            r_sse = self.client.get(
                "/cefr/admin/extract-topics/stream?reference_ids=",
                **_auth_header(self.teacher),
            )
            self.assertEqual(r_sse.status_code, 200)
            self.assertIn("text/event-stream", r_sse["Content-Type"])
            body = b"".join(r_sse.streaming_content).decode("utf-8")
            self.assertIn('"type": "done"', body)

        with patch(
            "apps.activities.services.image_resolver.ImageResolverService.resolve_image",
            return_value="https://images.example.com/apple.jpg",
        ):
            r_img = self.client.get("/cefr/images/resolve?query=apple")
            self.assertEqual(r_img.status_code, 200)
            self.assertEqual(r_img.json()["url"], "https://images.example.com/apple.jpg")

        with patch(
            "apps.activities.services.image_resolver.ImageResolverService.resolve_batch",
            return_value={"apple": "https://images.example.com/apple.jpg"},
        ):
            r_batch = self.client.post(
                "/cefr/images/resolve-batch",
                {"terms": ["apple"]},
                format="json",
            )
            self.assertEqual(r_batch.status_code, 200)
            self.assertIn("apple", r_batch.json()["results"])
