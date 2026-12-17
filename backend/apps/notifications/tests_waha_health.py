from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.notifications.models import Notification
from apps.notifications.services.push_dispatcher import resolve_notification_target_url
from apps.notifications.tasks import WAHA_DOWN_ALERT_CACHE_KEY, check_waha_health_task
from shared.cache import sync_cache_delete


class WahaHealthMonitorTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.teacher = User.objects.create_user(
            username="tatiana_waha",
            email="tati_waha@test.local",
            password="pass123456",
            name="Tatiana",
            role="teacher",
        )
        self.student = User.objects.create_user(
            username="aluno_waha",
            email="aluno_waha@test.local",
            password="pass123456",
            name="Aluno",
            role="student",
        )
        sync_cache_delete(WAHA_DOWN_ALERT_CACHE_KEY)

    def tearDown(self):
        sync_cache_delete(WAHA_DOWN_ALERT_CACHE_KEY)

    def test_waha_alert_url_resolves_to_whatsapp_dashboard(self):
        self.assertEqual(
            resolve_notification_target_url("waha_alert", "WhatsApp desconectado", "", is_staff=True),
            "/dashboard?tab=whatsapp",
        )

    @patch("apps.notifications.services.waha_client.WahaService.check_and_recover_session")
    def test_healthy_or_recovered_does_not_notify(self, mock_check):
        mock_check.return_value = {
            "ok": True,
            "session": "professor",
            "status": "WORKING",
            "recovered": True,
            "needs_qr": False,
        }
        res = check_waha_health_task(wait_seconds=0)
        self.assertTrue(res["ok"])
        self.assertFalse(res["notified"])
        self.assertEqual(Notification.objects.count(), 0)

    @patch("apps.notifications.services.waha_client.WahaService.check_and_recover_session")
    def test_failed_notifies_teacher_in_app_and_respects_cooldown(self, mock_check):
        mock_check.return_value = {
            "ok": False,
            "session": "professor",
            "status": "SCAN_QR_CODE",
            "recovered": False,
            "needs_qr": True,
        }
        res1 = check_waha_health_task(wait_seconds=0)
        self.assertTrue(res1["notified"])
        self.assertIn("tatiana_waha", res1["notified_users"])
        self.assertNotIn("aluno_waha", res1["notified_users"])

        notif = Notification.objects.filter(username="tatiana_waha", category="waha_alert").first()
        self.assertIsNotNone(notif)
        self.assertIn("QR Code", notif.title)

        # Second check within 6h cooldown must NOT spam duplicate notifications
        res2 = check_waha_health_task(wait_seconds=0)
        self.assertFalse(res2["notified"])
        self.assertTrue(res2.get("skipped_cooldown"))
        self.assertEqual(Notification.objects.filter(username="tatiana_waha", category="waha_alert").count(), 1)
