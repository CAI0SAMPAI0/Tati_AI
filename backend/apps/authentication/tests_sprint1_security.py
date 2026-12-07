import hashlib
import hmac
import json
import os
import tempfile
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from django.conf import settings
from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from ninja.errors import HttpError

from apps.activities.models import PremiumContent, TrimestralExam
from apps.activities.services.hub import HubService
from apps.authentication.models import User, UserRole
from apps.authentication.security import (
    AuthBearer,
    create_access_token,
    create_refresh_token,
    hash_password,
)
from apps.chat.leveling.emails import build_email_html
from apps.chat.leveling.public_flow import (
    start_public_leveling_session,
    submit_public_leveling,
)
from apps.chat.leveling.report_pdf import generate_pdf_report
from apps.notifications.services.email_templates import (
    build_new_activity_email_html,
    build_standard_email_html,
)
from apps.payments.models import PremiumPurchase, Subscription
from apps.payments.schemas import PaymentStatusOut
from apps.payments.services import MercadoPagoService
from shared.integrations_service import StaffIntegrationsService
from shared.url_safety import sanitize_safe_identifier, validate_outbound_url


class Sprint1SecurityHardeningTestCase(TestCase):
    def setUp(self):
        cache.clear()
        self.client = Client()
        self.student = User.objects.create(
            username="sec_student_1",
            name="Security Student",
            email="sec_student_1@example.test",
            password=hash_password("StrongPass123!"),
            role=UserRole.STUDENT,
            level="A2",
            profile={},
        )
        self.other_student = User.objects.create(
            username="sec_student_2",
            name="Other Student",
            email="sec_student_2@example.test",
            password=hash_password("StrongPass123!"),
            role=UserRole.STUDENT,
            level="B1",
            profile={},
        )
        self.teacher = User.objects.create(
            username="sec_teacher_1",
            name="Security Teacher",
            email="sec_teacher_1@example.test",
            password=hash_password("StrongPass123!"),
            role=UserRole.PROFESSOR,
            level="C2",
            profile={},
        )
        self.student_token = create_access_token({"sub": self.student.username, "tv": 0})
        self.student_headers = {"HTTP_AUTHORIZATION": f"Bearer {self.student_token}"}
        self.teacher_token = create_access_token({"sub": self.teacher.username, "tv": 0})
        self.teacher_headers = {"HTTP_AUTHORIZATION": f"Bearer {self.teacher_token}"}

    # 1. Settings & ALLOWED_HOSTS
    def test_allowed_hosts_never_contains_wildcard(self):
        self.assertNotIn("*", settings.ALLOWED_HOSTS)
        self.assertTrue(len(settings.ALLOWED_HOSTS) >= 1)

    # 2. Protected media path traversal
    def test_protected_media_blocks_dot_and_traversal_variants(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            hub_dir = os.path.join(tmpdir, "hub_pages")
            os.makedirs(hub_dir, exist_ok=True)
            with open(os.path.join(hub_dir, "secret.png"), "wb") as f:
                f.write(b"\x89PNG\r\n\x1a\nfake")

            with override_settings(MEDIA_ROOT=tmpdir):
                for attack_path in (
                    "/media/hub_pages/secret.png",
                    "/media/./hub_pages/secret.png",
                    "/media/flashcard_media/../hub_pages/secret.png",
                    "/media/secure_docs/private.pdf",
                ):
                    resp = self.client.get(attack_path)
                    self.assertIn(
                        resp.status_code,
                        (400, 403, 404),
                        f"Path {attack_path} should be blocked, got {resp.status_code}",
                    )

    # 3. JWT hardening: refresh token rejected on AuthBearer + token_version revocation
    def test_refresh_token_rejected_by_auth_bearer_and_token_version_revokes_access(self):
        refresh_tok = create_refresh_token({"sub": self.student.username, "tv": 0})
        bearer = AuthBearer()
        self.assertIsNone(bearer.authenticate(None, refresh_tok))

        # Valid access token authenticates before bump
        self.assertEqual(
            bearer.authenticate(None, self.student_token).username,
            self.student.username,
        )

        # Password change bumps token_version -> old token immediately rejected
        resp = self.client.post(
            "/api/auth/password-reset-profile",
            data=json.dumps(
                {
                    "current_password": "StrongPass123!",
                    "new_password": "NewStrongPass456!",
                }
            ),
            content_type="application/json",
            **self.student_headers,
        )
        self.assertEqual(resp.status_code, 200)
        self.assertIsNone(bearer.authenticate(None, self.student_token))

    # 4. PATCH /profile blocks mass-assignment of 2FA & duplicate/superadmin email
    def test_profile_patch_blocks_2fa_mass_assignment_and_duplicate_email(self):
        resp = self.client.patch(
            "/api/profile",
            data=json.dumps(
                {
                    "profile": {
                        "two_factor_enabled": False,
                        "two_factor": {"enabled": False, "secret": "HACKED"},
                        "preferred_accent": "en-GB",
                    }
                }
            ),
            content_type="application/json",
            **self.student_headers,
        )
        self.assertEqual(resp.status_code, 200)
        self.student.refresh_from_db()
        self.assertNotIn("two_factor", self.student.profile)
        self.assertNotIn("two_factor_enabled", self.student.profile)
        self.assertEqual(self.student.profile.get("preferred_accent"), "en-GB")

        dup_resp = self.client.patch(
            "/api/profile",
            data=json.dumps({"email": self.other_student.email}),
            content_type="application/json",
            **self.student_headers,
        )
        self.assertEqual(dup_resp.status_code, 409)

    # 5. Public leveling account takeover prevention
    def test_public_leveling_rejects_forged_session_and_blocks_existing_account_takeover(self):
        with self.assertRaises(HttpError) as ctx_missing:
            submit_public_leveling(
                session_id="nonexistent-session-id",
                name="Attacker",
                email=self.student.email,
                create_account=True,
                username=self.student.username,
                password="AttackerPassword123!",
            )
        self.assertEqual(ctx_missing.exception.status_code, 404)

        started = start_public_leveling_session(
            bank={"A1": [{"id": "q1", "level": "A1", "question": "Hello?"}]},
            total_questions=1,
        )
        sid = started["session_id"]
        orig_hash = self.student.password

        with patch("apps.chat.leveling.public_flow.send_leveling_report_email", return_value=False):
            res = submit_public_leveling(
                session_id=sid,
                name="Attacker",
                email=self.student.email,
                create_account=True,
                username=self.student.username,
                password="AttackerPassword123!",
            )

        self.assertTrue(res["success"])
        self.assertIsNone(res.get("token_response"))
        self.assertFalse(res.get("account_created"))
        self.assertTrue(res.get("account_exists"))
        self.student.refresh_from_db()
        self.assertEqual(self.student.password, orig_hash)

    # 6. Hub checkout refuses issuing JWT for pre-existing user when unauthenticated
    def test_hub_checkout_does_not_issue_jwt_for_existing_account_when_unauthenticated(self):
        content = PremiumContent.objects.create(
            title="Secure Ebook",
            description="Paid guide",
            price=19.90,
            price_students=19.90,
            price_buyers=19.90,
            is_active=True,
        )
        mock_pix = type(
            "PixMock",
            (),
            {
                "payment_id": "mp_pay_999",
                "qr_code": "000201...",
                "qr_code_base64": "abc",
                "ticket_url": "https://example.test/ticket",
            },
        )()
        with patch(
            "apps.payments.services.MercadoPagoService.create_pix_payment",
            return_value=mock_pix,
        ):
            res = HubService.process_checkout(
                user=None,
                payload={
                    "content_id": str(content.id),
                    "email": self.student.email,
                    "name": "Impostor",
                    "billingType": "PIX",
                },
            )
        self.assertIsNone(res.get("token"))
        self.assertIsNone(res.get("access_token"))
        self.assertTrue(res.get("requires_login"))

    # 7. Active trimestral exam does not leak answer keys
    def test_trimestral_exam_detail_blocks_in_progress_exam(self):
        exam = TrimestralExam.objects.create(
            id=uuid.uuid4(),
            username=self.student.username,
            level="A2",
            status="in_progress",
            questions={"grammar": [{"question": "Q1", "correct_answer": "SECRET_KEY"}]},
        )
        resp = self.client.get(
            f"/api/exams/trimestral/{exam.id}",
            **self.student_headers,
        )
        self.assertEqual(resp.status_code, 404)

    # 8. Endpoint auth & RBAC lockdown checks
    def test_locked_down_endpoints_require_auth_or_staff_role(self):
        # Anonymous requests blocked
        for method, path in (
            ("get", "/api/cefr/admin/all"),
            ("get", "/api/notifications/email-status"),
            ("post", "/api/simulation/start"),
            ("get", "/api/activities/submissions/my"),
            ("get", "/api/users/report/download"),
            ("get", "/api/dashboard/waha/session/qr"),
        ):
            fn = getattr(self.client, method)
            resp = fn(path, content_type="application/json")
            self.assertEqual(resp.status_code, 401, f"{method.upper()} {path} should return 401")

        # Student forbidden on teacher/staff endpoints
        for path in (
            "/api/cefr/admin/all",
            "/api/notifications/email-status",
            "/api/dashboard/waha/session/qr",
        ):
            resp = self.client.get(path, **self.student_headers)
            self.assertEqual(resp.status_code, 403, f"GET {path} should forbid student")

        # Hardcoded username spoof ("programador" with role="student") is NOT granted staff privileges
        spoof_user = User.objects.create(
            username="programador",
            name="Fake Programmer",
            email="fake_prog@example.test",
            password=hash_password("StrongPass123!"),
            role=UserRole.STUDENT,
            level="A1",
            profile={},
        )
        spoof_token = create_access_token({"sub": spoof_user.username, "tv": 0})
        spoof_headers = {"HTTP_AUTHORIZATION": f"Bearer {spoof_token}"}
        resp_health = self.client.get("/api/dashboard/system/health", **spoof_headers)
        self.assertEqual(resp_health.status_code, 403)

    # 9. Mercado Pago webhook signature, pricing, idempotency, and anti-IDOR
    @override_settings(MP_WEBHOOK_SECRET="super_secret_webhook_key", MP_SANDBOX_MODE=False, DEBUG=False)
    def test_mercadopago_webhook_signature_idempotency_pricing_and_idor(self):
        # Unknown target_type rejected (no arbitrary requested_amount fallback)
        with self.assertRaises(HttpError) as ctx_price:
            MercadoPagoService.resolve_server_price(
                self.student, "arbitrary_custom_type", "x", requested_amount=0.01
            )
        self.assertEqual(ctx_price.exception.status_code, 400)

        # Webhook rejects missing/invalid signature
        bad_resp = self.client.post(
            "/api/payments/mercadopago/webhook",
            data=json.dumps({"data": {"id": "pay_123"}}),
            content_type="application/json",
            HTTP_X_SIGNATURE="ts=1700000000,v1=deadbeef",
            HTTP_X_REQUEST_ID="req-1",
        )
        self.assertEqual(bad_resp.status_code, 401)

        # Valid HMAC signature accepted + idempotent replay protection
        ts = "1700000000"
        req_id = "req-valid-1"
        pay_id = "pay_sub_777"
        manifest = f"id:{pay_id};request-id:{req_id};ts:{ts};"
        sig = hmac.new(
            b"super_secret_webhook_key", manifest.encode(), hashlib.sha256
        ).hexdigest()

        approved_status = PaymentStatusOut(
            payment_id=pay_id,
            status="approved",
            is_approved=True,
            paid_amount=49.90,
            external_reference=f"PLAN:{self.student.username}:monthly",
        )
        with patch.object(
            MercadoPagoService, "get_payment_status", return_value=approved_status
        ):
            r1 = self.client.post(
                "/api/payments/mercadopago/webhook",
                data=json.dumps({"data": {"id": pay_id}}),
                content_type="application/json",
                HTTP_X_SIGNATURE=f"ts={ts},v1={sig}",
                HTTP_X_REQUEST_ID=req_id,
            )
            self.assertEqual(r1.status_code, 200)
            self.assertEqual(Subscription.objects.filter(payment_id=pay_id).count(), 1)

            # Simulate admin cancelling subscription; replay MUST NOT reactivate or duplicate
            Subscription.objects.filter(payment_id=pay_id).update(status="cancelled")
            self.student.is_premium_active = False
            self.student.save(update_fields=["is_premium_active"])

            r2 = self.client.post(
                "/api/payments/mercadopago/webhook",
                data=json.dumps({"data": {"id": pay_id}}),
                content_type="application/json",
                HTTP_X_SIGNATURE=f"ts={ts},v1={sig}",
                HTTP_X_REQUEST_ID=req_id,
            )
            self.assertEqual(r2.status_code, 200)
            self.assertTrue(r2.json().get("already_processed"))
            self.assertEqual(Subscription.objects.filter(payment_id=pay_id).count(), 1)
            self.student.refresh_from_db()
            self.assertFalse(self.student.is_premium_active)

            # Anti-IDOR on GET /api/payments/status/{payment_id}
            other_token = create_access_token({"sub": self.other_student.username, "tv": 0})
            r_idor = self.client.get(
                f"/api/payments/status/{pay_id}",
                HTTP_AUTHORIZATION=f"Bearer {other_token}",
            )
            self.assertEqual(r_idor.status_code, 403)

            r_owner = self.client.get(
                f"/api/payments/status/{pay_id}",
                **self.student_headers,
            )
            self.assertEqual(r_owner.status_code, 200)

        # Underpayment with paid_amount=0 must be rejected
        zero_status = PaymentStatusOut(
            payment_id="pay_zero_1",
            status="approved",
            is_approved=True,
            paid_amount=0.0,
            external_reference=f"PLAN:{self.student.username}:monthly",
        )
        with patch.object(
            MercadoPagoService, "get_payment_status", return_value=zero_status
        ):
            res_zero = MercadoPagoService.process_webhook({"data": {"id": "pay_zero_1"}})
        self.assertEqual(res_zero.get("error"), "underpaid")

    # 10. SSRF & Hermes RCE protections
    def test_ssrf_and_hermes_command_package_validators(self):
        for unsafe_url in (
            "http://127.0.0.1:8000/admin",
            "http://169.254.169.254/latest/meta-data/",
            "http://10.0.0.5/internal",
            "http://localhost:6379/",
            "file:///etc/passwd",
            "https://user:pass@example.com/hook",
        ):
            ok, _ = validate_outbound_url(unsafe_url)
            self.assertFalse(ok, f"Expected {unsafe_url} to be blocked")

        # DNS rebinding check with explicit resolve_dns=True
        fake_addr = [(2, 1, 6, "", ("127.0.0.1", 443))]
        with patch("shared.url_safety.socket.getaddrinfo", return_value=fake_addr):
            ok_rebind, _ = validate_outbound_url(
                "https://rebind.evil.test/hook", resolve_dns=True
            )
            self.assertFalse(ok_rebind)

        # Hermes stdio command allowlist
        self.assertTrue(
            StaffIntegrationsService.is_safe_stdio_command(
                "npx", ["-y", "@playwright/mcp@latest"]
            )
        )
        self.assertFalse(StaffIntegrationsService.is_safe_stdio_command("bash", ["-c", "id"]))
        self.assertFalse(StaffIntegrationsService.is_safe_stdio_command("sh", []))
        self.assertFalse(
            StaffIntegrationsService.is_safe_stdio_command("npx", ["-e", "process.exit()"])
        )
        self.assertFalse(
            StaffIntegrationsService.is_safe_package_ref("../escape/pkg")
        )
        self.assertFalse(
            StaffIntegrationsService.is_safe_package_ref("pkg; rm -rf /")
        )
        self.assertEqual(sanitize_safe_identifier("../../etc/passwd", "default"), "default")
        self.assertEqual(sanitize_safe_identifier("professor_1", "default"), "professor_1")

    # 11. PDF XML escape & Email HTML XSS escape
    def test_pdf_and_email_templates_escape_special_characters_and_scripts(self):
        pdf_bytes = generate_pdf_report(
            student_name="Alice <script>alert(1)</script> & Bob",
            date_str="2026-12-05",
            old_level="A1",
            new_level="B1",
            scores_by_level={"A1": {"correct": 2, "total": 2}},
            qa_list=[
                {
                    "level": "A1",
                    "question": "Use <tag> & 'quotes'",
                    "user_answer": "I think 2 < 3 & 4 > 1 <img src=x>",
                    "is_correct": True,
                    "mistakes": ["Missing <verb> & tense"],
                    "corrections": ["Use <b> safely & cleanly"],
                    "feedback": "Great job & keep going <3",
                }
            ],
        )
        self.assertTrue(pdf_bytes.startswith(b"%PDF"))

        leveling_html = build_email_html(
            student_name="<script>alert(1)</script>",
            new_level="B1",
            old_level="A2",
            scores={"A1": {"correct": 1, "total": 1}},
            qa_list=[
                {
                    "level": "A1",
                    "question": "Q?",
                    "user_answer": "<img src=x onerror=alert(1)>",
                    "is_correct": False,
                    "mistakes": ["<script>bad()</script>"],
                    "corrections": [],
                    "feedback": "Fix it",
                }
            ],
        )
        self.assertNotIn("<script>alert(1)</script>", leveling_html)
        self.assertNotIn("<img src=x onerror=alert(1)>", leveling_html)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", leveling_html)

        tpl_html = build_standard_email_html(
            recipient_name="<script>x</script>",
            body_paragraphs=["Hello"],
            action_url="javascript:alert(1)",
            action_label="Click",
        )
        self.assertNotIn("javascript:alert(1)", tpl_html)
        self.assertNotIn("<script>x</script>", tpl_html)

        act_html = build_new_activity_email_html(
            first_name="Ana",
            activity_type="Grammar",
            activity_title="<b>Injected</b>",
            level_desc="B1",
            act_url="//evil.example/phish",
        )
        self.assertNotIn("evil.example", act_html)
        self.assertIn("&lt;b&gt;Injected&lt;/b&gt;", act_html)
