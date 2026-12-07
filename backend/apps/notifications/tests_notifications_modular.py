import os
from datetime import datetime
from unittest.mock import MagicMock, patch

from django.conf import settings
from django.core.cache import cache
from django.test import TestCase

from apps.authentication.models import User
from apps.notifications.models import Notification


class NotificationsPhase4ModularTests(TestCase):
    def setUp(self):
        cache.clear()
        self.student = User.objects.create(
            username="notif_phase4_student",
            email="notif_phase4@example.com",
            name="Lucas Costa",
            password="hashed_password",
            role="student",
            level="B1",
            streak_count=5,
            profile={"whatsapp_number": "11988887777", "allow_whatsapp_notifications": True},
        )

    def test_backwards_compatible_exports_and_realtime_modules(self):
        from apps.notifications import consumers, realtime, routing, tasks
        from apps.notifications.realtime import presence, sse as realtime_sse, websocket
        from apps.notifications.services import (
            background_runner as scheduler,
            waha_client as waha_service,
        )
        from apps.notifications.services import (
            BrevoEmailService,
            EmailService,
            NotificationDispatcher,
            NotificationSchedulerService,
            NotificationService,
            WahaWhatsAppService,
            build_daily_streak_reminder_email_html,
            build_inactivity_nudge_email_html,
            build_new_activity_email_html,
            build_standard_email_html,
            build_streak_broken_email_html,
            build_streak_milestone_email_html,
            build_test_new_activity_email_html,
            build_weekly_report_email_html,
            get_brevo_api_key,
            get_verified_sender_email,
            is_streak_notification,
            resolve_notification_target_url,
        )

        self.assertIs(EmailService, BrevoEmailService)
        self.assertTrue(issubclass(waha_service.WahaService, waha_service.WahaHttpClient))
        for fn in (
            get_brevo_api_key,
            get_verified_sender_email,
            is_streak_notification,
            resolve_notification_target_url,
            build_standard_email_html,
            build_new_activity_email_html,
            build_daily_streak_reminder_email_html,
            build_weekly_report_email_html,
            build_inactivity_nudge_email_html,
            build_streak_broken_email_html,
            build_streak_milestone_email_html,
            build_test_new_activity_email_html,
        ):
            self.assertTrue(callable(fn))

        for mod in (consumers, presence, realtime, realtime_sse, routing, scheduler, tasks, websocket):
            self.assertIsNotNone(mod)
        self.assertIsNotNone(WahaWhatsAppService)
        self.assertIsNotNone(NotificationService)
        self.assertIsNotNone(NotificationDispatcher)
        self.assertIsNotNone(NotificationSchedulerService)

    def test_all_extracted_email_templates_render_unified_card(self):
        from apps.notifications.services.email_templates import (
            build_daily_streak_reminder_email_html,
            build_inactivity_nudge_email_html,
            build_new_activity_email_html,
            build_streak_broken_email_html,
            build_streak_milestone_email_html,
            build_test_new_activity_email_html,
            build_weekly_report_email_html,
        )

        templates = [
            build_new_activity_email_html("Lucas", "Flashcards", "Travel Phrases", "B1", "/activities"),
            build_daily_streak_reminder_email_html("Lucas", 5),
            build_weekly_report_email_html("Lucas", 95, 12),
            build_inactivity_nudge_email_html("Lucas"),
            build_streak_broken_email_html("Lucas"),
            build_streak_milestone_email_html("Lucas", 14),
            build_test_new_activity_email_html("Lucas"),
        ]
        for html in templates:
            self.assertIn("border: 1px solid #e5e7eb", html)
            self.assertIn("border-radius: 16px", html)
            self.assertIn("Lucas", html)

    def test_unified_waha_http_client_used_by_both_services(self):
        from apps.notifications.services import WahaWhatsAppService
        from apps.notifications.services.waha_client import WahaHttpClient, WahaService

        with patch.dict(
            os.environ,
            {
                "WAHA_API_URL": "https://waha.example.com/",
                "WAHA_API_KEY": "secret-waha-key",
                "WAHA_SESSION": "professor",
            },
            clear=False,
        ):
            self.assertEqual(WahaHttpClient.get_api_url(), "https://waha.example.com")
            self.assertEqual(WahaService._get_api_url(), "https://waha.example.com")
            self.assertEqual(WahaHttpClient.get_headers(), {"X-Api-Key": "secret-waha-key"})
            self.assertEqual(
                WahaHttpClient.get_headers(content_type="application/json"),
                {"Content-Type": "application/json", "X-Api-Key": "secret-waha-key"},
            )
            self.assertEqual(
                WahaWhatsAppService.extract_student_phone(self.student), "5511988887777"
            )

            mock_resp = MagicMock()
            mock_resp.status_code = 201
            mock_client = MagicMock()
            mock_client.__enter__.return_value.post.return_value = mock_resp

            with (
                patch.object(WahaService, "get_active_session_name", return_value="professor"),
                patch.object(WahaHttpClient, "client", return_value=mock_client),
            ):
                ok = WahaWhatsAppService.send_message("11988887777", "Hello Lucas!")

            self.assertTrue(ok)
            mock_client.__enter__.return_value.post.assert_called_once_with(
                "https://waha.example.com/api/sendText",
                headers={"Content-Type": "application/json", "X-Api-Key": "secret-waha-key"},
                json={
                    "session": "professor",
                    "chatId": "5511988887777@c.us",
                    "text": "Hello Lucas!",
                },
            )

    def test_celery_task_names_and_single_source_scheduler_idempotency(self):
        from apps.notifications.services.background_runner import BRT_ZONE, BackgroundNotificationRunner
        from apps.notifications.services import NotificationSchedulerService
        from apps.notifications.tasks import (
            close_monthly_competition_task,
            reset_expired_streaks_task,
            send_daily_streak_reminders_task,
            send_inactivity_nudges_task,
            send_weekly_progress_reports_task,
        )

        # Preserve exact Celery Beat task names
        self.assertEqual(
            reset_expired_streaks_task.name,
            "apps.notifications.tasks.reset_expired_streaks_task",
        )
        self.assertEqual(
            send_daily_streak_reminders_task.name,
            "apps.notifications.tasks.send_daily_streak_reminders_task",
        )
        self.assertEqual(
            send_weekly_progress_reports_task.name,
            "apps.notifications.tasks.send_weekly_progress_reports_task",
        )
        self.assertEqual(
            send_inactivity_nudges_task.name,
            "apps.notifications.tasks.send_inactivity_nudges_task",
        )
        self.assertEqual(
            close_monthly_competition_task.name,
            "apps.notifications.tasks.close_monthly_competition_task",
        )

        beat_tasks = {
            cfg["task"] for cfg in getattr(settings, "CELERY_BEAT_SCHEDULE", {}).values()
        }
        for task_obj in (
            reset_expired_streaks_task,
            send_daily_streak_reminders_task,
            send_weekly_progress_reports_task,
            send_inactivity_nudges_task,
            close_monthly_competition_task,
        ):
            self.assertIn(task_obj.name, beat_tasks)

        # Idempotency check shared by both Celery tasks and BackgroundNotificationRunner
        Notification.objects.create(
            username=self.student.username,
            category="streaks",
            title="Keep Your Study Streak Alive",
            body="Body",
        )
        res = send_daily_streak_reminders_task()
        self.assertTrue(res.get("skipped"))
        self.assertEqual(res.get("reason"), "already_processed_today")

        with patch.object(
            NotificationSchedulerService,
            "run_daily_streak_job",
            return_value={"success": True, "skipped": True},
        ) as mock_job:
            BackgroundNotificationRunner._run_daily_streak(datetime.now(BRT_ZONE))
            mock_job.assert_called_once_with(stop_waha_after=True)

    def test_notification_crud_and_openapi_parity(self):
        from app.api import api
        from apps.notifications.services import NotificationDispatcher, NotificationService

        with patch.object(
            NotificationDispatcher, "send_push_to_user", return_value={"sent": 0, "failed": 0}
        ):
            disp = NotificationDispatcher.dispatch_to_user(
                username=self.student.username,
                title="New Activity!",
                body="Check out your B1 lesson.",
                category="new_activity",
            )
        self.assertTrue(disp["in_app"])

        items = NotificationService.list_notifications(self.student)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].target_url, "/activities")

        NotificationService.mark_all_as_read(self.student)
        self.assertFalse(
            Notification.objects.filter(username=self.student.username, is_read=False).exists()
        )

        schema = api.get_openapi_schema()
        paths = schema.get("paths", {})
        self.assertIn("/api/v1/notifications", paths)

    def test_inactivity_over_30_days_lilyluvaz_mute_and_granular_email_preferences(self):
        from datetime import timedelta, timezone as dt_tz
        from apps.authentication.security import create_access_token
        from apps.notifications.services import (
            NotificationSchedulerService,
            can_receive_system_notification,
            is_user_inactive_over_days,
        )

        # 1. Aluno com uso > 30 dias atrás NÃO recebe notificações do sistema
        dormant = User.objects.create(
            username="dormant_35d",
            email="dormant35@example.com",
            name="Dormant Student",
            password="hashed_password",
            role="student",
            level="A2",
            streak_data={"current_streak": 0, "last_study_date": "2020-01-01"},
            profile={"last_active": "2020-01-01T12:00:00+00:00"},
        )
        User.objects.filter(username="dormant_35d").update(
            created_at=datetime.now(dt_tz.utc) - timedelta(days=45)
        )
        dormant.refresh_from_db()

        self.assertTrue(is_user_inactive_over_days(dormant, days=30, include_presence=False))
        self.assertFalse(
            can_receive_system_notification(
                dormant, channel="email", category="streaks", include_presence=False
            )
        )
        with (
            patch("apps.notifications.services.scheduler_service.BrevoEmailService.send_email_detailed") as mock_email,
            patch("apps.notifications.services.scheduler_service.NotificationDispatcher.send_push_to_user") as mock_push,
        ):
            res_dormant = NotificationSchedulerService.send_daily_streak_reminder_to_user(
                dormant, force=True
            )
            self.assertFalse(res_dormant["sent"])
            self.assertEqual(res_dormant["reason"], "notifications_disabled_or_inactive_30d")
            mock_email.assert_not_called()
            mock_push.assert_not_called()

        # 2. Conta com notifications_disabled (ex.: @lilyluvaz) fica totalmente silenciada
        muted = User.objects.create(
            username="lilyluvaz",
            email="lilyluvaz@example.com",
            name="Lily",
            password="hashed_password",
            role="student",
            profile={"notifications_disabled": True, "allow_email_notifications": False},
        )
        self.assertFalse(
            can_receive_system_notification(muted, channel="email", category="weekly_reports")
        )
        self.assertFalse(
            can_receive_system_notification(muted, channel="push", category="achievements")
        )
        self.assertFalse(
            can_receive_system_notification(muted, channel="whatsapp", category="general")
        )

        # 3. Preferências granulares no /users/notification-preferences bloqueiam só categorias desmarcadas
        headers = {
            "HTTP_AUTHORIZATION": f"Bearer {create_access_token({'sub': self.student.username, 'role': self.student.role})}"
        }
        put_res = self.client.put(
            "/api/v1/users/notification-preferences",
            data='{"email_enabled": true, "email_notification_categories": {"streaks": false, "weekly_reports": true}}',
            content_type="application/json",
            **headers,
        )
        self.assertEqual(put_res.status_code, 200)
        get_res = self.client.get("/api/v1/users/notification-preferences", **headers)
        self.assertEqual(get_res.status_code, 200)
        cats = get_res.json()["email_notification_categories"]
        self.assertFalse(cats["streaks"])
        self.assertTrue(cats["weekly_reports"])

        self.student.refresh_from_db()
        self.assertFalse(
            can_receive_system_notification(self.student, channel="email", category="streaks")
        )
        self.assertTrue(
            can_receive_system_notification(self.student, channel="email", category="weekly_reports")
        )

        # 4. Contas novas e padrões sem opt-in deixam todas as notificações desativadas
        from apps.authentication.schemas import RegisterInput
        from apps.authentication.services.auth import AuthService

        reg_res = AuthService.register_student(
            RegisterInput(
                name="Fresh Account",
                email="fresh_notif_default@example.com",
                username="fresh_notif_default",
                password="StrongPassword!123",
                level="A1",
                accepted_terms=True,
                parental_consent=True,
            )
        )
        fresh_user = User.objects.get(username=reg_res.user.username)
        self.assertTrue(fresh_user.profile.get("notifications_disabled"))
        self.assertFalse(fresh_user.profile.get("allow_email_notifications"))
        self.assertFalse(fresh_user.profile.get("allow_whatsapp_notifications"))
        self.assertFalse(
            can_receive_system_notification(fresh_user, channel="email", category="weekly_reports")
        )
        self.assertFalse(
            can_receive_system_notification(fresh_user, channel="push", category="general")
        )
        self.assertFalse(
            can_receive_system_notification(fresh_user, channel="whatsapp", category="general")
        )
