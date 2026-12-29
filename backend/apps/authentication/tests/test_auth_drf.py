import os
from io import BytesIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from rest_framework.test import APIClient

from apps.authentication.security import hash_password

User = get_user_model()


class AuthCoreDRFTestCase(TestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()
        self.user = User.objects.create(
            username="alice_student",
            email="alice@example.com",
            name="Alice Student",
            password=hash_password("secret123"),
            role="student",
            level="A2",
            profile={},
        )

    def _auth_header(self, token: str) -> dict:
        return {"HTTP_AUTHORIZATION": f"Bearer {token}"}

    def test_register_student_and_buyer_and_reserved_username(self):
        # Reserved username rejected
        r_res = self.client.post(
            "/auth/register",
            {
                "name": "Admin Fake",
                "email": "fake@example.com",
                "username": "admin",
                "password": "password123",
            },
            format="json",
        )
        self.assertEqual(r_res.status_code, 400)
        self.assertIsInstance(r_res.json()["detail"], str)

        # Student registration returns 201 + tokens + user
        r_ok = self.client.post(
            "/api/v1/auth/register",
            {
                "name": "Bob Learner",
                "email": "bob@example.com",
                "username": "bob_learner",
                "password": "password123",
                "level": "B1",
            },
            format="json",
        )
        self.assertEqual(r_ok.status_code, 201)
        data = r_ok.json()
        self.assertIn("access_token", data)
        self.assertIn("refresh_token", data)
        self.assertEqual(data["user"]["role"], "student")
        self.assertEqual(data["user"]["level"], "B1")

        # Duplicate email rejected
        r_dup = self.client.post(
            "/auth/register",
            {
                "name": "Bob 2",
                "email": "bob@example.com",
                "username": "bob_other",
                "password": "password123",
            },
            format="json",
        )
        self.assertEqual(r_dup.status_code, 400)

        # Hub-only buyer
        r_hub = self.client.post(
            "/auth/register",
            {
                "name": "Hub Buyer",
                "email": "buyer@example.com",
                "username": "hub_buyer",
                "password": "password123",
                "is_hub_only": True,
            },
            format="json",
        )
        self.assertEqual(r_hub.status_code, 201)
        self.assertEqual(r_hub.json()["user"]["role"], "buyer")
        self.assertTrue(r_hub.json()["user"]["is_hub_only"])

    def test_login_json_and_form_and_422_and_google_only_message(self):
        # JSON login without trailing slash
        r_json = self.client.post(
            "/auth/login",
            {"username": "alice_student", "password": "secret123"},
            format="json",
        )
        self.assertEqual(r_json.status_code, 200)
        self.assertIn("access_token", r_json.json())

        # Form URL-encoded login with trailing slash & alias /auth/login_form/
        for url in ("/auth/login/", "/auth/login_form", "/auth/login_form/"):
            r_form = self.client.post(
                url,
                data="username=alice@example.com&password=secret123",
                content_type="application/x-www-form-urlencoded",
            )
            self.assertEqual(r_form.status_code, 200, url)
            self.assertEqual(r_form.json()["user"]["username"], "alice_student")

        # Missing credentials -> 422 (exact legacy contract)
        r_422 = self.client.post("/auth/login", {}, format="json")
        self.assertEqual(r_422.status_code, 422)
        self.assertIn("detail", r_422.json())

        # Wrong password -> 401
        r_401 = self.client.post(
            "/auth/login",
            {"username": "alice_student", "password": "wrong"},
            format="json",
        )
        self.assertEqual(r_401.status_code, 401)

        # Google-only account returns helpful 401
        guser = User.objects.create(
            username="google_only_user",
            email="gonly@example.com",
            name="Google Only",
            role="student",
            profile={},
        )
        guser.set_unusable_password()
        guser.save()
        r_g = self.client.post(
            "/auth/login",
            {"username": "gonly@example.com", "password": "anypassword"},
            format="json",
        )
        self.assertEqual(r_g.status_code, 401)
        self.assertIn("Google", r_g.json()["detail"])

    def test_refresh_and_password_reset_profile_revokes_previous_jwt(self):
        login_res = self.client.post(
            "/auth/login",
            {"username": "alice_student", "password": "secret123"},
            format="json",
        ).json()
        old_access = login_res["access_token"]
        old_refresh = login_res["refresh_token"]

        # Refresh works
        ref_res = self.client.post(
            "/auth/refresh", {"refresh_token": old_refresh}, format="json"
        )
        self.assertEqual(ref_res.status_code, 200)
        self.assertIn("access_token", ref_res.json())

        # Access token rejected on refresh
        bad_ref = self.client.post(
            "/auth/refresh", {"refresh_token": old_access}, format="json"
        )
        self.assertEqual(bad_ref.status_code, 401)

        # Password change requires current_password
        r_bad_pw = self.client.post(
            "/auth/password-reset-profile",
            {"current_password": "wrong", "new_password": "newpassword123"},
            format="json",
            **self._auth_header(old_access),
        )
        self.assertEqual(r_bad_pw.status_code, 400)

        # Valid password change rotates token_version & revokes old token
        r_chg = self.client.post(
            "/auth/password-reset-profile",
            {"current_password": "secret123", "new_password": "newpassword123"},
            format="json",
            **self._auth_header(old_access),
        )
        self.assertEqual(r_chg.status_code, 200)
        new_access = r_chg.json()["access_token"]

        # Old token now returns 401
        r_old_me = self.client.get("/auth/me", **self._auth_header(old_access))
        self.assertEqual(r_old_me.status_code, 401)

        # New token returns 200
        r_new_me = self.client.get("/auth/me", **self._auth_header(new_access))
        self.assertEqual(r_new_me.status_code, 200)
        self.assertEqual(r_new_me.json()["username"], "alice_student")

    def test_forgot_and_reset_password_and_consent(self):
        with patch("apps.notifications.services.BrevoEmailService.send_email", return_value=True) as mock_mail:
            r_fp = self.client.post(
                "/auth/forgot-password",
                {"identifier": "alice@example.com", "base_url": "https://evil.attacker.com"},
                format="json",
            )
            self.assertEqual(r_fp.status_code, 200)
            sent_html = mock_mail.call_args.kwargs["html_content"]
            self.assertNotIn("evil.attacker.com", sent_html)

        self.user.refresh_from_db()
        tok = self.user.reset_token
        self.assertTrue(tok)

        r_rp = self.client.post(
            "/auth/reset-password",
            {"token": tok, "new_password": "resetpassword123"},
            format="json",
        )
        self.assertEqual(r_rp.status_code, 200)
        new_access = r_rp.json()["access_token"]

        r_consent = self.client.post(
            "/auth/consent",
            {"accepted_terms": True, "parental_consent": True},
            format="json",
            **self._auth_header(new_access),
        )
        self.assertEqual(r_consent.status_code, 200)
        self.assertTrue(r_consent.json()["profile"]["lgpd_consent"]["accepted_terms"])

    def test_profile_update_security_and_avatar_upload_and_heartbeat(self):
        User.objects.create(
            username="other_user",
            email="taken@example.com",
            name="Other",
            password=hash_password("secret123"),
            role="student",
            profile={},
        )
        token = self.client.post(
            "/auth/login",
            {"username": "alice_student", "password": "secret123"},
            format="json",
        ).json()["access_token"]

        # GET /profile and /profile/
        for url in ("/profile", "/profile/", "/api/v1/profile"):
            r = self.client.get(url, **self._auth_header(token))
            self.assertEqual(r.status_code, 200, url)
            self.assertEqual(r.json()["username"], "alice_student")

        # Duplicate email -> 409
        r_dup = self.client.put(
            "/profile",
            {"email": "taken@example.com"},
            format="json",
            **self._auth_header(token),
        )
        self.assertEqual(r_dup.status_code, 409)

        # Mass assignment of two_factor via profile dict is ignored
        r_ma = self.client.patch(
            "/profile/",
            {
                "name": "Alice Updated",
                "whatsapp_number": "(24) 99999-1111",
                "profile": {"two_factor": {"enabled": True}, "bio": "Studying English"},
            },
            format="json",
            **self._auth_header(token),
        )
        self.assertEqual(r_ma.status_code, 200)
        self.assertEqual(r_ma.json()["name"], "Alice Updated")
        self.assertEqual(r_ma.json()["whatsapp_number"], "5524999991111")
        self.assertFalse(r_ma.json()["two_factor_enabled"])
        self.assertEqual(r_ma.json()["profile"]["bio"], "Studying English")

        # Unsafe avatar_url blocked
        r_xss = self.client.patch(
            "/profile",
            {"avatar_url": "javascript:alert(1)"},
            format="json",
            **self._auth_header(token),
        )
        self.assertEqual(r_xss.status_code, 400)

        # Avatar upload valid PNG
        png_file = SimpleUploadedFile("avatar.png", b"\x89PNG\r\n\x1a\n1234", content_type="image/png")
        r_av = self.client.post(
            "/profile/avatar",
            {"file": png_file},
            format="multipart",
            **self._auth_header(token),
        )
        self.assertEqual(r_av.status_code, 200)
        self.assertTrue(r_av.json()["avatar_url"].startswith("data:image/png;base64,"))

        # Avatar invalid MIME -> 400
        svg_file = SimpleUploadedFile("x.svg", b"<svg/>", content_type="image/svg+xml")
        r_svg = self.client.post(
            "/profile/avatar/",
            {"file": svg_file},
            format="multipart",
            **self._auth_header(token),
        )
        self.assertEqual(r_svg.status_code, 400)

        # Heartbeat + Presence Offline
        self.assertEqual(
            self.client.post("/auth/heartbeat", **self._auth_header(token)).status_code, 200
        )
        self.assertEqual(
            self.client.post("/profile/heartbeat", **self._auth_header(token)).status_code, 200
        )
        self.assertEqual(
            self.client.post("/auth/presence/offline", {"token": token}, format="json").status_code,
            200,
        )


class GoogleOAuthAnd2FADRFTestCase(TestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()
        self.user = User.objects.create(
            username="twofa_user",
            email="twofa@example.com",
            name="TwoFA User",
            password=hash_password("secret123"),
            role="student",
            level="B1",
            profile={},
        )

    def test_google_redirect_uri_honors_explicit_config_and_falls_back_to_public_host(self):
        with self.settings(
            ALLOWED_HOSTS=["testserver", "localhost", "127.0.0.1", "tati-ai-api.duckdns.org"],
            BACKEND_BASE_URL="https://216-22-31-110.sslip.io",
            GOOGLE_CLIENT_ID="test-client-id.apps.googleusercontent.com",
        ):
            # 1. Explicit GOOGLE_REDIRECT_URI (bridged by Vue Router /auth/google/callback) is honored
            with patch.dict(
                os.environ,
                {
                    "GOOGLE_CLIENT_ID": "test-client-id.apps.googleusercontent.com",
                    "GOOGLE_REDIRECT_URI": "https://tati-ai.vercel.app/auth/google/callback",
                    "BACKEND_BASE_URL": "https://216-22-31-110.sslip.io",
                },
            ):
                r = self.client.get(
                    "/auth/google/url?origin=https://tati-ai.vercel.app",
                    HTTP_ACCEPT="application/json",
                    HTTP_HOST="tati-ai-api.duckdns.org",
                )
                self.assertEqual(r.status_code, 200)
                url = r.json()["url"]
                self.assertIn("https%3A%2F%2Ftati-ai.vercel.app%2Fauth%2Fgoogle%2Fcallback", url)

            # 2. When GOOGLE_REDIRECT_URI is empty, prefers public request host over stale BACKEND_BASE_URL
            with patch.dict(
                os.environ,
                {
                    "GOOGLE_CLIENT_ID": "test-client-id.apps.googleusercontent.com",
                    "GOOGLE_REDIRECT_URI": "",
                    "BACKEND_BASE_URL": "https://216-22-31-110.sslip.io",
                },
            ):
                r2 = self.client.get(
                    "/auth/google/url?origin=https://tati-ai.vercel.app",
                    HTTP_ACCEPT="application/json",
                    HTTP_HOST="tati-ai-api.duckdns.org",
                )
                self.assertEqual(r2.status_code, 200)
                url2 = r2.json()["url"]
                self.assertIn("https%3A%2F%2Ftati-ai-api.duckdns.org%2Fauth%2Fgoogle%2Fcallback", url2)
                self.assertNotIn("216-22-31-110.sslip.io", url2)

        # Callback rejects forged state
        r_cb = self.client.get("/auth/google/callback?code=abc&state=forged")
        self.assertEqual(r_cb.status_code, 400)

    def test_google_post_supports_2fa_challenge_without_500(self):
        self.user.profile = {"two_factor": {"enabled": True, "channel": "email"}}
        self.user.save(update_fields=["profile"])

        with patch(
            "apps.authentication.services.auth.id_token.verify_oauth2_token",
            return_value={
                "email": "twofa@example.com",
                "email_verified": True,
                "name": "TwoFA User",
            },
        ):
            r = self.client.post(
                "/auth/google",
                {"credential": "fake-google-id-token"},
                format="json",
            )
            self.assertEqual(r.status_code, 200)
            data = r.json()
            self.assertTrue(data["requires_2fa"])
            self.assertIn("challenge_token", data)

    def test_full_2fa_setup_login_and_disable_flow(self):
        token = self.client.post(
            "/auth/login",
            {"username": "twofa_user", "password": "secret123"},
            format="json",
        ).json()["access_token"]
        hdr = {"HTTP_AUTHORIZATION": f"Bearer {token}"}

        captured_code = {"val": ""}

        def fake_send_otp(user, channel, code, destination, **kwargs):
            captured_code["val"] = code

        with patch("apps.authentication.services.otp._send_otp_via_channel", side_effect=fake_send_otp):
            # Setup send
            r_send = self.client.post(
                "/auth/2fa/setup/send",
                {"channel": "email", "preferred_channel": "email"},
                format="json",
                **hdr,
            )
            self.assertEqual(r_send.status_code, 200)
            otp_id = r_send.json()["otp_id"]

            # Cooldown enforced (429)
            r_cd = self.client.post(
                "/auth/2fa/setup/send",
                {"channel": "email", "preferred_channel": "email"},
                format="json",
                **hdr,
            )
            self.assertEqual(r_cd.status_code, 429)

            # Confirm setup
            r_conf = self.client.post(
                "/auth/2fa/setup/confirm",
                {"otp_id": otp_id, "code": captured_code["val"]},
                format="json",
                **hdr,
            )
            self.assertEqual(r_conf.status_code, 200)
            self.assertTrue(r_conf.json()["enabled"])

            # Login now requires 2FA
            r_login = self.client.post(
                "/auth/login",
                {"username": "twofa_user", "password": "secret123"},
                format="json",
            )
            self.assertEqual(r_login.status_code, 200)
            self.assertTrue(r_login.json()["requires_2fa"])
            challenge_token = r_login.json()["challenge_token"]

            # Send login OTP
            r_ls = self.client.post(
                "/auth/2fa/login/send",
                {"challenge_token": challenge_token, "channel": "email"},
                format="json",
            )
            self.assertEqual(r_ls.status_code, 200)
            login_otp_id = r_ls.json()["otp_id"]

            # Verify login OTP
            r_lv = self.client.post(
                "/auth/2fa/login/verify",
                {"otp_id": login_otp_id, "code": captured_code["val"]},
                format="json",
            )
            self.assertEqual(r_lv.status_code, 200)
            self.assertIn("access_token", r_lv.json())

            # Single-use rejected
            r_reuse = self.client.post(
                "/auth/2fa/login/verify",
                {"otp_id": login_otp_id, "code": captured_code["val"]},
                format="json",
            )
            self.assertEqual(r_reuse.status_code, 400)

            # Disable 2FA
            r_dis = self.client.post(
                "/auth/2fa/disable",
                {"current_password": "secret123"},
                format="json",
                **hdr,
            )
            self.assertEqual(r_dis.status_code, 200)
            self.assertFalse(r_dis.json()["enabled"])
