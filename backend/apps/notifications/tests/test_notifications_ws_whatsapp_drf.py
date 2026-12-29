import os
from unittest.mock import patch
import uuid

from asgiref.sync import async_to_sync
from channels.testing import WebsocketCommunicator
from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase, APITransactionTestCase

from app.asgi import application as asgi_application
from apps.authentication.security import (
    create_access_token,
    create_hub_page_token,
    create_refresh_token,
    hash_password,
)
from apps.notifications.models import Notification

User = get_user_model()


def _auth(user, tv=1):
    return {"HTTP_AUTHORIZATION": f"Bearer {create_access_token({'sub': user.username, 'tv': tv})}"}


class NotificationsAndWhatsAppDRFTests(APITransactionTestCase):
    def setUp(self):
        Notification.objects.filter(username="notif_student").delete()
        User.objects.filter(
            username__in=["notif_student", "notif_teacher", "notif_prog"]
        ).delete()
        self.student = User.objects.create(
            username="notif_student",
            email="ns@example.com",
            name="Notif Student",
            password=hash_password("secret123"),
            role="student",
            level="A2",
            profile={"token_version": 2},
        )
        self.teacher = User.objects.create(
            username="notif_teacher",
            email="nt@example.com",
            name="Notif Teacher",
            password=hash_password("secret123"),
            role="professor",
            level="C2",
            profile={"token_version": 1},
        )
        self.programmer = User.objects.create(
            username="notif_prog",
            email="np@example.com",
            name="Notif Prog",
            password=hash_password("secret123"),
            role="programador",
            level="C2",
            profile={"token_version": 1},
        )
        self.notif = Notification.objects.create(
            id=uuid.uuid4(),
            username=self.student.username,
            category="system",
            title="Bem-vindo",
            body="Teste de notificação",
            is_read=False,
        )

    def test_notifications_in_app_vapid_push_and_staff_rbac(self):
        # Public VAPID key + competition top3
        r_vapid = self.client.get("/notifications/vapid-key")
        self.assertEqual(r_vapid.status_code, 200)
        self.assertIn("public_key", r_vapid.json())
        self.assertEqual(self.client.get("/notifications/competition/top3").status_code, 200)

        # In-app list & mark read (root alias + trailing slash)
        self.assertEqual(self.client.get("/notifications").status_code, 401)
        r_list = self.client.get("/notifications", **_auth(self.student, tv=2))
        self.assertEqual(r_list.status_code, 200)
        self.assertEqual(len(r_list.json()), 1)

        r_read_one = self.client.post(
            f"/notifications/{self.notif.id}/read", **_auth(self.student, tv=2)
        )
        self.assertEqual(r_read_one.status_code, 200)
        r_read_all = self.client.post("/notifications/read-all", **_auth(self.student, tv=2))
        self.assertEqual(r_read_all.status_code, 200)

        # Push subscribe
        r_push = self.client.post(
            "/notifications/subscribe",
            {"endpoint": "https://push.example.com/sub/1", "p256dh": "k1", "auth": "a1"},
            format="json",
            **_auth(self.student, tv=2),
        )
        self.assertEqual(r_push.status_code, 200)

        # Staff-only endpoints block student (403) and allow teacher (200)
        self.assertEqual(
            self.client.get("/notifications/email-status", **_auth(self.student, tv=2)).status_code,
            403,
        )
        r_es = self.client.get("/notifications/email-status", **_auth(self.teacher))
        self.assertEqual(r_es.status_code, 200)
        self.assertIn("brevo_configured", r_es.json())

    def test_cron_constant_time_token_and_staff_access(self):
        with patch.dict(os.environ, {"CRON_TOKEN": "super-secret-cron-token"}, clear=False):
            # Missing / wrong cron token -> 403
            self.assertEqual(self.client.post("/notifications/cron/daily-streak").status_code, 403)
            self.assertEqual(
                self.client.post(
                    "/notifications/cron/daily-streak", HTTP_X_CRON_TOKEN="wrong"
                ).status_code,
                403,
            )
            # Valid X-Cron-Token -> 200
            with patch(
                "apps.notifications.services.NotificationSchedulerService.send_daily_streak_reminders_to_all_active_students",
                return_value={"ok": True, "sent": 0},
            ):
                r_ok = self.client.post(
                    "/notifications/cron/daily-streak",
                    HTTP_X_CRON_TOKEN="super-secret-cron-token",
                )
                self.assertEqual(r_ok.status_code, 200)
                # Staff JWT also allowed -> 200
                r_staff = self.client.post(
                    "/notifications/cron/daily-streak", **_auth(self.teacher)
                )
                self.assertEqual(r_staff.status_code, 200)

    def test_notification_websocket_hardening_all_paths(self):
        valid_tok = create_access_token({"sub": self.student.username, "tv": 2})
        stale_tok = create_access_token({"sub": self.student.username, "tv": 1})
        refresh_tok = create_refresh_token({"sub": self.student.username, "tv": 2})
        hub_tok = create_hub_page_token(self.student.username, "doc-99")
        dev_origin = [(b"origin", b"http://localhost:3000")]
        evil_origin = [(b"origin", b"https://evil.example.com")]

        async def _run():
            # 0. Untrusted Origin -> blocked
            c_evil = WebsocketCommunicator(
                asgi_application,
                "/notifications/ws",
                headers=evil_origin,
                subprotocols=["access_token", valid_tok],
            )
            ok_evil, _ = await c_evil.connect()
            self.assertFalse(ok_evil)

            # 1. Valid token on /notifications/ws and /payments/ws
            for ws_path in ("/notifications/ws", "/ws/notifications", "/payments/ws"):
                comm = WebsocketCommunicator(
                    asgi_application,
                    ws_path,
                    headers=dev_origin,
                    subprotocols=["access_token", valid_tok],
                )
                connected, subproto = await comm.connect()
                self.assertTrue(connected, f"Failed WS connect on {ws_path}")
                self.assertEqual(subproto, "access_token")
                await comm.send_json_to({"type": "ping"})
                msg = await comm.receive_json_from()
                self.assertEqual(msg["type"], "pong")
                await comm.disconnect()

            # 2. Revoked token_version -> closed 4001
            c_stale = WebsocketCommunicator(
                asgi_application,
                "/notifications/ws",
                headers=dev_origin,
                subprotocols=["access_token", stale_tok],
            )
            await c_stale.connect()
            out_stale = await c_stale.receive_output(timeout=2)
            self.assertEqual(out_stale["code"], 4001)

            # 3. Refresh token -> closed 4001
            c_ref = WebsocketCommunicator(
                asgi_application,
                f"/notifications/ws?token={refresh_tok}",
                headers=dev_origin,
            )
            await c_ref.connect()
            out_ref = await c_ref.receive_output(timeout=2)
            self.assertEqual(out_ref["code"], 4001)

            # 4. Hub page token -> closed 4003
            c_hub = WebsocketCommunicator(
                asgi_application,
                f"/notifications/ws?token={hub_tok}",
                headers=dev_origin,
            )
            await c_hub.connect()
            out_hub = await c_hub.receive_output(timeout=2)
            self.assertEqual(out_hub["code"], 4003)

        async_to_sync(_run)()

    def test_dashboard_waha_and_whatsapp_agent_sandbox_rbac(self):
        # Student denied
        self.assertEqual(
            self.client.get("/dashboard/waha/sessions", **_auth(self.student, tv=2)).status_code,
            403,
        )
        self.assertEqual(
            self.client.get(
                "/dashboard/whatsapp/agent/config", **_auth(self.student, tv=2)
            ).status_code,
            403,
        )

        # Staff WAHA sessions & WhatsApp Agent config (programmer sandbox isolated!)
        with patch(
            "apps.notifications.services.waha_client.WahaService.get_sessions",
            return_value=[{"name": "default", "status": "WORKING"}],
        ):
            r_sess = self.client.get("/dashboard/waha/sessions", **_auth(self.teacher))
            self.assertEqual(r_sess.status_code, 200)

        r_cfg = self.client.get("/dashboard/whatsapp/agent/config", **_auth(self.programmer))
        self.assertEqual(r_cfg.status_code, 200)
        self.assertTrue(r_cfg.json()["ok"])
        self.assertEqual(r_cfg.json()["scope"]["owner_scope"], "programmer")

        # Template upsert + delete
        r_tpl = self.client.post(
            "/dashboard/whatsapp/agent/templates",
            {
                "title": "Lembrete Mensal Custom",
                "body_template": "Oi {{aluno}}, bora estudar!",
                "category": "custom",
            },
            format="json",
            **_auth(self.programmer),
        )
        self.assertEqual(r_tpl.status_code, 200)
        created = [
            t for t in r_tpl.json()["templates"] if t.get("title") == "Lembrete Mensal Custom"
        ]
        self.assertEqual(len(created), 1)
        tpl_id = created[0]["id"]
        self.assertEqual(
            self.client.delete(
                f"/dashboard/whatsapp/agent/templates/{tpl_id}", **_auth(self.programmer)
            ).status_code,
            200,
        )
