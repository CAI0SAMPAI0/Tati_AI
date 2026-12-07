from unittest.mock import patch

from django.core.cache import cache
from django.test import TestCase
from ninja.errors import HttpError

from apps.authentication.models import User, UserRole
from apps.authentication.services.otp import TwoFactorService
from apps.authentication.schemas import LoginInput
from apps.authentication.security import hash_password
from apps.authentication.services import AuthService


class TwoFactorAuthTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create(
            username="student_2fa",
            email="student2fa@example.com",
            name="Student 2FA",
            password=hash_password("secret123"),
            role=UserRole.STUDENT,
            phone="5511999998888",
            profile={"whatsapp_number": "5511999998888"},
        )

    def tearDown(self):
        cache.clear()

    def test_login_without_2fa_returns_tokens_directly(self):
        res = AuthService.authenticate_user(
            LoginInput(username="student_2fa", password="secret123")
        )
        self.assertTrue(hasattr(res, "access_token"))
        self.assertEqual(res.user.two_factor_enabled, False)

    def test_setup_2fa_and_login_flow_with_email_and_whatsapp(self):
        captured = {}

        def fake_send_email(to_email, subject, html_content, recipient_name=None, attachments=None):
            import re

            m = re.search(r">\s*(\d{6})\s*<", html_content)
            captured["code"] = m.group(1) if m else ""
            captured["html"] = html_content
            return True

        with patch("apps.authentication.services.otp.BrevoEmailService.send_email", side_effect=fake_send_email):
            setup_res = TwoFactorService.send_setup_code(
                user=self.user,
                channel="email",
                preferred_channel="ask",
                client_ip="203.0.113.10",
            )
            self.assertTrue(setup_res["ok"])
            self.assertEqual(len(captured["code"]), 6)
            self.assertIn("203.0.113.10", captured["html"])

            cfg = TwoFactorService.confirm_setup_code(
                self.user, setup_res["otp_id"], captured["code"]
            )
            self.assertTrue(cfg["enabled"])
            self.assertEqual(cfg["email"], "student2fa@example.com")
            self.assertEqual(cfg["whatsapp_number"], "5511999998888")

        # Senha errada DEVE continuar retornando 401 (não pode vazar desafio 2FA!)
        with self.assertRaises(HttpError) as wrong_ctx:
            AuthService.authenticate_user(
                LoginInput(username="student_2fa", password="wrongpassword")
            )
        self.assertEqual(wrong_ctx.exception.status_code, 401)

        # Senha correta agora retorna requires_2fa=True
        challenge = AuthService.authenticate_user(
            LoginInput(username="student_2fa", password="secret123")
        )
        self.assertIsInstance(challenge, dict)
        self.assertTrue(challenge["requires_2fa"])
        self.assertTrue(challenge["has_whatsapp"])

        # Envia código via WhatsApp
        wa_captured = {}

        def fake_send_wa(phone_number, message, recipient_user=None):
            import re

            m = re.search(r"\*(\d{6})\*", message)
            wa_captured["code"] = m.group(1) if m else ""
            wa_captured["phone"] = phone_number
            wa_captured["message"] = message
            return True

        with patch("apps.authentication.services.otp.WahaWhatsAppService.send_message", side_effect=fake_send_wa):
            sent = TwoFactorService.send_login_code(
                challenge_token=challenge["challenge_token"],
                channel="whatsapp",
                client_ip="198.51.100.7",
            )
            self.assertTrue(sent["ok"])
            self.assertEqual(wa_captured["phone"], "5511999998888")
            self.assertIn("198.51.100.7", wa_captured["message"])

        # Código errado rejeita
        with self.assertRaises(HttpError):
            TwoFactorService.verify_login_code(sent["otp_id"], "000000")

        # Código certo retorna usuário e consome o OTP (uso único)
        authed_user = TwoFactorService.verify_login_code(sent["otp_id"], wa_captured["code"])
        self.assertEqual(authed_user.username, "student_2fa")

        # Reuso do mesmo código deve falhar
        with self.assertRaises(HttpError):
            TwoFactorService.verify_login_code(sent["otp_id"], wa_captured["code"])

        # Desativar com senha errada falha; com senha certa desativa
        with self.assertRaises(HttpError):
            TwoFactorService.disable_2fa(self.user, "wrong")

        disabled = TwoFactorService.disable_2fa(self.user, "secret123")
        self.assertFalse(disabled["enabled"])

    def test_2fa_email_targets_real_user_email_even_when_debug_true(self):
        import os
        from django.test import override_settings

        sent_to = []

        def fake_send_email(to_email, subject, html_content, recipient_name=None, attachments=None):
            sent_to.append(to_email)
            return True

        old_feedback = os.environ.get("EMAIL_FEEDBACK")
        old_override = os.environ.get("OTP_DEBUG_OVERRIDE_EMAIL")
        os.environ["EMAIL_FEEDBACK"] = "wrong-dev-inbox@example.com"
        os.environ.pop("OTP_DEBUG_OVERRIDE_EMAIL", None)
        try:
            with override_settings(DEBUG=True):
                with patch(
                    "apps.authentication.services.otp.BrevoEmailService.send_email",
                    side_effect=fake_send_email,
                ):
                    setup_res = TwoFactorService.send_setup_code(
                        user=self.user,
                        channel="email",
                        preferred_channel="email",
                        client_ip="203.0.113.20",
                    )
                    self.assertEqual(setup_res.get("cooldown_seconds"), 30)
                    # Segunda tentativa imediata deve respeitar cooldown de 30 segundos
                    with self.assertRaises(HttpError) as cd_ctx:
                        TwoFactorService.send_setup_code(
                            user=self.user,
                            channel="email",
                            preferred_channel="email",
                            client_ip="203.0.113.20",
                        )
                    self.assertEqual(cd_ctx.exception.status_code, 429)
                    self.assertIn("30 segundos", str(cd_ctx.exception.message))
            self.assertEqual(sent_to, ["student2fa@example.com"])
        finally:
            if old_feedback is None:
                os.environ.pop("EMAIL_FEEDBACK", None)
            else:
                os.environ["EMAIL_FEEDBACK"] = old_feedback
            if old_override is not None:
                os.environ["OTP_DEBUG_OVERRIDE_EMAIL"] = old_override
