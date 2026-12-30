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

    def test_whatsapp_schedule_recurrence_and_edit_does_not_skip_month(self):
        from datetime import date, datetime, timedelta
        from apps.dashboard.models import WhatsAppMonthlySchedule
        from apps.notifications.services.whatsapp_agent_service import (
            BRT_TZ,
            WhatsAppAgentService,
            compute_next_run_info,
        )

        # 1. Mensal que já rodou este mês e é editado para amanhã (ou mais tarde hoje):
        #    NÃO pode jogar para o mês seguinte!
        now_brt = datetime.now(BRT_TZ)
        tomorrow = (now_brt + timedelta(days=1)).date()
        current_month_key = f"{now_brt.year:04d}-{now_brt.month:02d}"

        r_create = self.client.post(
            "/dashboard/whatsapp/agent/schedules",
            {
                "name": "Aviso Mensalidade",
                "custom_message": "Oi pessoal, lembrete!",
                "target_type": "student",
                "target_student_username": "caio.sampaio",
                "recurrence_type": "monthly",
                "day_of_month": now_brt.day,
                "send_time": "08:00",
                "move_weekend_to_next_business_day": False,
                "is_active": True,
            },
            format="json",
            **_auth(self.programmer),
        )
        self.assertEqual(r_create.status_code, 200)
        sched_id = r_create.json()["schedules"][0]["id"]

        # Simula que já rodou neste mês
        WhatsAppMonthlySchedule.objects.filter(id=sched_id).update(
            last_run_month=current_month_key
        )

        # Edita APENAS o texto -> mantém last_run_month (não re-dispara no mesmo mês)
        r_msg_only = self.client.post(
            "/dashboard/whatsapp/agent/schedules",
            {
                "id": sched_id,
                "name": "Aviso Mensalidade",
                "custom_message": "Texto ajustado!",
                "target_type": "student",
                "target_student_username": "caio.sampaio",
                "recurrence_type": "monthly",
                "day_of_month": now_brt.day,
                "send_time": "08:00",
                "move_weekend_to_next_business_day": False,
                "is_active": True,
            },
            format="json",
            **_auth(self.programmer),
        )
        self.assertEqual(r_msg_only.status_code, 200)
        self.assertEqual(
            WhatsAppMonthlySchedule.objects.get(id=sched_id).last_run_month,
            current_month_key,
        )

        # Agora edita para um horário futuro HOJE (23:59) -> limpa last_run_month e mantém no mês atual!
        r_edit_time = self.client.post(
            "/dashboard/whatsapp/agent/schedules",
            {
                "id": sched_id,
                "name": "Aviso Mensalidade",
                "custom_message": "Texto ajustado!",
                "target_type": "student",
                "target_student_username": "caio.sampaio",
                "recurrence_type": "monthly",
                "day_of_month": now_brt.day,
                "send_time": "23:59",
                "move_weekend_to_next_business_day": False,
                "is_active": True,
            },
            format="json",
            **_auth(self.programmer),
        )
        self.assertEqual(r_edit_time.status_code, 200)
        row = WhatsAppMonthlySchedule.objects.get(id=sched_id)
        self.assertEqual(row.last_run_month, "")
        sched_json = next(
            s for s in r_edit_time.json()["schedules"] if s["id"] == sched_id
        )
        self.assertEqual(sched_json["next_run"]["date_iso"], now_brt.date().isoformat())

        # 2. Agendamento ÚNICO (recurrence_type='once') para amanhã:
        #    exibe a data exata de amanhã, executa 1 vez e desativa automaticamente (is_active=False)
        r_once = self.client.post(
            "/dashboard/whatsapp/agent/schedules",
            {
                "name": "Aviso Feriado Único",
                "custom_message": "Amanhã não haverá aula!",
                "target_type": "student",
                "target_student_username": "caio.sampaio",
                "recurrence_type": "once",
                "scheduled_date": tomorrow.isoformat(),
                "send_time": "10:30",
                "move_weekend_to_next_business_day": False,
                "is_active": True,
            },
            format="json",
            **_auth(self.programmer),
        )
        self.assertEqual(r_once.status_code, 200)
        once_json = next(
            s for s in r_once.json()["schedules"] if s["name"] == "Aviso Feriado Único"
        )
        self.assertEqual(once_json["recurrence_type"], "once")
        self.assertEqual(once_json["scheduled_date"], tomorrow.isoformat())
        self.assertEqual(once_json["next_run"]["date_iso"], tomorrow.isoformat())

        # Simula chegada do horário de amanhã (10:35 BRT) -> executa 1 vez e marca is_active=False
        due_dt = datetime(
            tomorrow.year, tomorrow.month, tomorrow.day, 10, 35, tzinfo=BRT_TZ
        )
        with patch.object(
            WhatsAppAgentService,
            "send_to_student",
            return_value={"ok": True, "message": "sent"},
        ):
            run_res = WhatsAppAgentService.run_due_monthly_schedules(now_brt=due_dt)
        self.assertGreaterEqual(run_res["executed"], 1)

        once_row = WhatsAppMonthlySchedule.objects.get(id=once_json["id"])
        self.assertFalse(once_row.is_active)
        info_after = compute_next_run_info(
            day_of_month=once_row.day_of_month,
            send_time=once_row.send_time,
            move_weekend_to_next_business_day=False,
            last_run_month=once_row.last_run_month,
            recurrence_type="once",
            scheduled_date=once_row.scheduled_date,
            is_active=once_row.is_active,
            now_brt=due_dt + timedelta(hours=1),
        )
        self.assertIn("Concluído", info_after["label"])

    def test_system_notifications_paused_until_jan_25_except_agent_and_month_end_calendar(self):
        from datetime import date, datetime
        from apps.notifications.services.eligibility import (
            can_receive_system_notification,
            is_system_notifications_paused,
        )
        from apps.notifications.services.push_dispatcher import NotificationDispatcher
        from apps.notifications.services.whatsapp_agent_service import (
            BRT_TZ,
            WhatsAppAgentService,
            compute_effective_send_date_details,
            compute_next_run_info,
        )
        from apps.notifications.tasks import send_daily_streak_reminders_task
        from apps.dashboard.models import WhatsAppMonthlySchedule

        # 1. Pausa até 25/01/2027 (antes de 25/01 está pausado; a partir de 25/01 retoma)
        self.assertTrue(
            is_system_notifications_paused(datetime(2027, 1, 24, 23, 59, tzinfo=BRT_TZ))
        )
        self.assertFalse(
            is_system_notifications_paused(datetime(2027, 1, 25, 0, 0, tzinfo=BRT_TZ))
        )

        # Notificações do sistema são bloqueadas durante a pausa (hoje = 30/12/2026)
        self.student.profile = {"allow_email_notifications": True}
        self.student.save(update_fields=["profile"])
        self.assertFalse(
            can_receive_system_notification(self.student, channel="in_app", category="general")
        )
        self.assertTrue(
            can_receive_system_notification(
                self.student, channel="in_app", category="general", from_agent=True
            )
        )

        disp_sys = NotificationDispatcher.dispatch_to_user(
            username=self.student.username,
            title="Auto",
            body="System",
            send_push=False,
        )
        self.assertFalse(disp_sys["in_app"])
        self.assertEqual(disp_sys.get("paused_until"), "2027-01-25")

        # Envio pelo agente (from_agent=True) CONTINUA funcionando durante a pausa!
        disp_agent = NotificationDispatcher.dispatch_to_user(
            username=self.teacher.username,
            title="Teste Agente",
            body="Enviado pelo agente",
            send_push=False,
            from_agent=True,
        )
        self.assertTrue(disp_agent["in_app"])

        # Task automática de streak é ignorada durante a pausa
        task_res = send_daily_streak_reminders_task()
        self.assertTrue(task_res.get("skipped"))
        self.assertEqual(task_res.get("paused_until"), "2027-01-25")

        # 2. Proteção de calendário: meses de 30 dias e Fevereiro (28 em comum, 29 em bissexto)
        # Abril (30 dias): dia 31 -> 30/04/2027 (sexta)
        d_apr, moved_apr, clamped_apr = compute_effective_send_date_details(2027, 4, 31, False)
        self.assertEqual(d_apr, date(2027, 4, 30))
        self.assertTrue(clamped_apr)
        self.assertFalse(moved_apr)

        # Fevereiro 2027 (ano comum = 28 dias): dia 31 -> 28/02/2027; com weekend shift (domingo -> segunda 01/03/2027)
        d_feb27, moved_feb27, clamped_feb27 = compute_effective_send_date_details(2027, 2, 31, False)
        self.assertEqual(d_feb27, date(2027, 2, 28))
        self.assertTrue(clamped_feb27)
        d_feb27_wk, moved_feb27_wk, _ = compute_effective_send_date_details(2027, 2, 31, True)
        self.assertEqual(d_feb27_wk, date(2027, 3, 1))
        self.assertTrue(moved_feb27_wk)

        # Fevereiro 2028 (ano bissexto = 29 dias): dia 31 -> 29/02/2028 (terça)
        d_feb28, moved_feb28, clamped_feb28 = compute_effective_send_date_details(2028, 2, 31, True)
        self.assertEqual(d_feb28, date(2028, 2, 29))
        self.assertTrue(clamped_feb28)
        self.assertFalse(moved_feb28)

        # Dia 29 em Fevereiro 2028 (bissexto): NÃO é clamped!
        d_feb28_29, _, clamped_29 = compute_effective_send_date_details(2028, 2, 29, False)
        self.assertEqual(d_feb28_29, date(2028, 2, 29))
        self.assertFalse(clamped_29)

        # Rollover de fim de semana virando o mês: 28/02/2027 (dom) -> 01/03/2027 (seg)
        sched = WhatsAppMonthlySchedule.objects.create(
            owner_scope="programmer",
            name="Mensal Fim de Mês",
            custom_message="Teste virada de mês",
            target_type="student",
            target_student_username="caio.sampaio",
            recurrence_type="monthly",
            day_of_month=31,
            send_time="09:00",
            move_weekend_to_next_business_day=True,
            is_active=True,
        )
        nxt = compute_next_run_info(
            day_of_month=31,
            send_time="09:00",
            move_weekend_to_next_business_day=True,
            now_brt=datetime(2027, 2, 15, 10, 0, tzinfo=BRT_TZ),
        )
        self.assertEqual(nxt["date_iso"], "2027-03-01")
        self.assertTrue(nxt["adjusted_from_month_end"])
        self.assertTrue(nxt["moved_from_weekend"])

        with patch.object(
            WhatsAppAgentService,
            "send_to_student",
            return_value={"ok": True, "message": "sent"},
        ):
            roll_res = WhatsAppAgentService.run_due_monthly_schedules(
                now_brt=datetime(2027, 3, 1, 9, 5, tzinfo=BRT_TZ)
            )
        self.assertEqual(roll_res["executed"], 1)
        sched.refresh_from_db()
        self.assertEqual(sched.last_run_month, "2027-02")
