from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.dashboard.models import AgentApprovalItem, AgentApprovalStatus
from shared.agent_phase2_service import (
    AgentApprovalInboxService,
    GoogleCalendarIcsService,
    PostClassWorkflowService,
    PreClassBriefingService,
    StudentGoalsService,
    TrailCoCreationService,
    build_connections_manual,
)
from shared.hermes_mcp_server import TATI_MCP_TOOLS
from shared.integrations_service import StaffIntegrationsService


class AgentPhase2Tests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.teacher = User.objects.create_user(
            username="tatiana_test",
            email="tatiana@test.local",
            password="pass123456",
            name="Tatiana",
            role="teacher",
        )
        self.programmer = User.objects.create_user(
            username="prog_test",
            email="prog@test.local",
            password="pass123456",
            name="Caio Dev",
            role="programador",
        )
        self.student = User.objects.create_user(
            username="maria_student",
            email="maria@test.local",
            password="pass123456",
            name="Maria Silva",
            role="student",
            level="B1",
        )

    def test_mcp_catalog_includes_phase2_tools(self):
        names = {t["name"] for t in TATI_MCP_TOOLS}
        expected = {
            "tati_manage_student_goals",
            "tati_co_create_learning_trail",
            "tati_post_class_workflow",
            "tati_generate_pre_class_briefing",
            "tati_list_upcoming_classes",
            "tati_queue_approval_item",
            "tati_list_approval_items",
        }
        self.assertTrue(expected.issubset(names), f"Missing MCP tools: {expected - names}")

    def test_telegram_stays_locked_until_released(self):
        cfg = StaffIntegrationsService.update_config(
            self.teacher,
            {
                "hermes": {
                    "channel": "both",
                    "telegram": {
                        "release_enabled": True,  # Teacher cannot self-release
                        "chat_id": "123456",
                        "allowed_users": "123456",
                    },
                },
                "secrets": {
                    "telegram_bot_token": "999999:FAKE_TOKEN_TEST",
                    "google_calendar_ical_url": "https://calendar.google.com/calendar/ical/test/basic.ics",
                },
                "google_calendar": {
                    "enabled": True,
                    "calendar_name": "Aulas da Taty",
                    "pre_class_briefing_minutes": 20,
                },
            },
        )
        self.assertFalse(cfg["hermes"]["telegram"]["release_enabled"])
        self.assertEqual(cfg["hermes"]["channel"], "dashboard")
        self.assertTrue(cfg["hermes"]["telegram"]["bot_token_configured"])
        self.assertTrue(cfg["google_calendar"]["ical_url_configured"])
        self.assertEqual(cfg["google_calendar"]["pre_class_briefing_minutes"], 20)

    def test_structured_goals_and_approval_inbox_flow(self):
        queued = AgentApprovalInboxService.queue_item(
            self.teacher,
            item_type="student_goals",
            title="Definir objetivo de entrevista para Maria",
            summary="Foco em entrevista em 45 dias",
            student_username="maria_student",
            payload={
                "username": "maria_student",
                "macro_objective": "Passar em entrevista internacional em inglês",
                "target_date": "2027-02-01",
                "weekly_sessions_target": 4,
                "weekly_minutes_target": 90,
                "focus_skills": ["Speaking", "Business Vocabulary"],
            },
        )
        self.assertTrue(queued["ok"])
        item_id = queued["item"]["id"]

        listed = AgentApprovalInboxService.list_items(self.teacher, status="pending")
        self.assertEqual(listed["pending_count"], 1)

        approved = AgentApprovalInboxService.approve_item(self.teacher, item_id)
        self.assertTrue(approved["ok"])
        self.assertEqual(approved["item"]["status"], AgentApprovalStatus.APPROVED)

        goals = StudentGoalsService.get_student_goals("maria_student")
        self.assertTrue(goals["ok"])
        self.assertEqual(goals["goals"]["macro_objective"], "Passar em entrevista internacional em inglês")
        self.assertEqual(goals["goals"]["weekly_sessions_target"], 4)
        self.assertTrue(any("Objetivo principal:" in g for g in goals["goals"]["study_goals"]))

    def test_post_class_workflow_and_pre_class_briefing(self):
        post_res = PostClassWorkflowService.run_post_class(
            self.teacher,
            username="maria_student",
            class_notes="Trabalhamos Present Perfect vs Past Simple e vocabulário de hotel.",
            difficulties=["Present Perfect vs Past Simple"],
            vocabulary_points=["check-in", "reservation"],
            grammar_points=["have been vs was"],
            create_flashcards=False,
            create_simulation=False,
            draft_student_message=True,
            update_notes_and_goals=True,
        )
        self.assertTrue(post_res["ok"])
        self.assertEqual(AgentApprovalItem.objects.filter(student_username="maria_student").count(), 1)

        briefing = PreClassBriefingService.generate_briefing(self.teacher, "maria_student")
        self.assertTrue(briefing["ok"])
        self.assertIn("Maria Silva", briefing["markdown"])

    def test_co_create_learning_trail_queues_locked_draft(self):
        res = TrailCoCreationService.co_create_trail(
            self.teacher,
            username="maria_student",
            teacher_brief="Viagem internacional com foco em aeroporto e restaurante",
            weeks=3,
            focus_topics=["Aeroporto", "Hotel", "Restaurante"],
            use_drive_rag=False,
            include_games=True,
            queue_for_approval=True,
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["phases_count"], 3)
        self.assertIsNotNone(res["approval_item"])

    def test_google_calendar_ics_parser_and_manual(self):
        tz = ZoneInfo("America/Sao_Paulo")
        now = datetime(2026, 12, 17, 10, 0, tzinfo=tz)
        next_day = now + timedelta(days=1)
        dtstart = next_day.strftime("%Y%m%dT150000")
        dtend = next_day.strftime("%Y%m%dT160000")
        sample_ics = (
            "BEGIN:VCALENDAR\r\n"
            "X-WR-CALNAME:Aulas da Taty\r\n"
            "BEGIN:VEVENT\r\n"
            "UID:lesson-1\r\n"
            "SUMMARY:Aula Maria Silva - B1\r\n"
            f"DTSTART;TZID=America/Sao_Paulo:{dtstart}\r\n"
            f"DTEND;TZID=America/Sao_Paulo:{dtend}\r\n"
            "END:VEVENT\r\n"
            "END:VCALENDAR\r\n"
        )
        cal_name, events = GoogleCalendarIcsService.parse_ics_events(sample_ics, days_ahead=7, now_dt=now)
        self.assertEqual(cal_name, "Aulas da Taty")
        self.assertEqual(len(events), 1)
        matched = GoogleCalendarIcsService._match_students(events)
        self.assertIsNotNone(matched[0]["matched_student"])
        self.assertEqual(matched[0]["matched_student"]["username"], "maria_student")

        manual = build_connections_manual()
        ids = {s["id"] for s in manual}
        self.assertTrue({"google_calendar", "notion", "google_drive", "email_in_app", "telegram", "whatsapp"}.issubset(ids))
