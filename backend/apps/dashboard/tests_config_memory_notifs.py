import os
import tempfile
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from apps.activities.models import (
    ActivitySubmission,
    PronunciationHistory,
    StudentFeedback,
    UserVocabulary,
)
from apps.activities.services import StudentFeedbackService
from apps.authentication.models import UserRole
from apps.authentication.services import AuthService
from apps.chat.memory_service import StudentMemoryService
from apps.chat.models import Conversation, Message
from apps.chat.services import get_tati_system_prompt, strip_repeated_greeting
from apps.notifications.models import Notification
from apps.notifications.services import (
    NotificationService,
    is_streak_notification,
    resolve_notification_target_url,
)
from apps.users.models import UserError
from shared.integrations_service import StaffIntegrationsService, extract_notion_id
from shared.prompt_manager import PromptManager

User = get_user_model()


class ConfigIntegrationsAndPromptsTestCase(TestCase):
    def setUp(self):
        self.teacher = User.objects.create_user(
            username="tatiana_test",
            email="tatiana@test.com",
            password="Password123!",
            name="Teacher Tatiana",
            role=UserRole.PROFESSOR,
        )
        self.programmer = User.objects.create_user(
            username="caio_prog_test",
            email="caio@test.com",
            password="Password123!",
            name="Caio Dev",
            role=UserRole.PROGRAMADOR,
        )

    def test_per_account_integrations_isolation_and_encryption(self):
        # Teacher saves her own Notion key and page
        t_cfg = StaffIntegrationsService.update_config(
            self.teacher,
            {
                "notion": {
                    "enabled": True,
                    "workspace_name": "Tatiana Classroom",
                    "default_parent_page_url": "https://www.notion.so/Lesson-Hub-0123456789abcdef0123456789abcdef",
                    "pages": [
                        {
                            "title": "A2 Lesson Plans",
                            "url": "https://www.notion.so/A2-Plans-abcdef0123456789abcdef0123456789",
                            "resource_type": "database",
                            "category": "lesson_plans",
                            "cefr_level": "A2",
                        }
                    ],
                },
                "secrets": {"notion_api_key": "ntn_teacher_super_secret_token_9999"},
            },
        )
        # Programmer saves his own separate sandbox key and page
        p_cfg = StaffIntegrationsService.update_config(
            self.programmer,
            {
                "notion": {
                    "enabled": True,
                    "workspace_name": "Caio Dev Sandbox",
                    "pages": [
                        {
                            "title": "Sandbox Test Page",
                            "page_id": "11111111-2222-3333-4444-555555555555",
                            "resource_type": "page",
                            "category": "general",
                        }
                    ],
                },
                "secrets": {"notion_api_key": "ntn_dev_sandbox_secret_1234"},
            },
        )

        # Verify scopes & complete isolation
        self.assertEqual(t_cfg["account"]["scope"], "teacher_workspace")
        self.assertEqual(p_cfg["account"]["scope"], "programmer_sandbox")
        self.assertEqual(t_cfg["notion"]["workspace_name"], "Tatiana Classroom")
        self.assertEqual(p_cfg["notion"]["workspace_name"], "Caio Dev Sandbox")
        self.assertEqual(len(t_cfg["notion"]["pages"]), 1)
        self.assertEqual(t_cfg["notion"]["pages"][0]["title"], "A2 Lesson Plans")
        self.assertEqual(p_cfg["notion"]["pages"][0]["title"], "Sandbox Test Page")

        # Verify Notion ID extraction from URL
        self.assertEqual(
            t_cfg["notion"]["default_parent_page_id"],
            "01234567-89ab-cdef-0123-456789abcdef",
        )
        self.assertEqual(
            extract_notion_id("https://www.notion.so/Page-abcdef0123456789abcdef0123456789?v=1"),
            "abcdef01-2345-6789-abcd-ef0123456789",
        )

        # Verify secrets are encrypted at rest and masked in public GET
        self.teacher.refresh_from_db()
        stored_secret = self.teacher.profile["staff_integrations"]["secrets"]["notion_api_key"]
        self.assertTrue(stored_secret.startswith("enc::"))
        self.assertNotIn("ntn_teacher_super_secret_token_9999", stored_secret)
        self.assertIn("••••", t_cfg["notion"]["api_key_masked"])
        self.assertEqual(
            StaffIntegrationsService.get_decrypted_secret(self.teacher, "notion_api_key"),
            "ntn_teacher_super_secret_token_9999",
        )
        self.assertEqual(
            StaffIntegrationsService.get_decrypted_secret(self.programmer, "notion_api_key"),
            "ntn_dev_sandbox_secret_1234",
        )

        # Verify /profile serializer strips staff_integrations (never leaks secrets)
        user_out = AuthService._build_user_out(self.teacher)
        self.assertNotIn("staff_integrations", user_out.profile)

    def test_prompt_manager_variable_validation_save_and_reset(self):
        with tempfile.TemporaryDirectory() as tmp_prompts, tempfile.TemporaryDirectory() as tmp_media:
            sample_path = os.path.join(tmp_prompts, "sample_activity.md")
            original_text = (
                "# Sample Prompt\n\n"
                "Generate {count} exercises for CEFR {level} about {topic}.\n"
                'Output JSON: {"title": "example"}\n'
            )
            with open(sample_path, "w", encoding="utf-8") as f:
                f.write(original_text)

            with override_settings(MEDIA_ROOT=tmp_media), patch.object(
                PromptManager, "_get_prompts_dir", return_value=tmp_prompts
            ):
                PromptManager.clear_cache()
                items = PromptManager.list_prompts()
                self.assertEqual(len(items), 1)
                self.assertEqual(items[0]["required_variables"], ["count", "level", "topic"])
                self.assertFalse(items[0]["is_customized"])

                # Missing {count} must raise ValueError
                with self.assertRaises(ValueError) as ctx:
                    PromptManager.save_prompt(
                        "sample_activity",
                        "# Sample Prompt\nGenerate exercises for {level} about {topic}.\n",
                        updated_by="tatiana_test",
                    )
                self.assertIn("{count}", str(ctx.exception))

                # Valid edit keeping all variables succeeds and updates both repo & shared mirror
                new_text = (
                    "# Sample Prompt\n\n"
                    "Create {count} super engaging tasks for level {level} covering {topic}.\n"
                )
                saved = PromptManager.save_prompt("sample_activity", new_text, updated_by="tatiana_test")
                self.assertTrue(saved["is_customized"])
                with open(sample_path, "r", encoding="utf-8") as f:
                    self.assertIn("super engaging tasks", f.read())
                self.assertTrue(os.path.exists(os.path.join(tmp_media, "ai_prompts", "sample_activity.md")))
                rendered = PromptManager.get_prompt("sample_activity", count=5, level="B1", topic="travel")
                self.assertIn("Create 5 super engaging tasks for level B1 covering travel.", rendered)

                # Reset restores original default content
                reset = PromptManager.reset_prompt("sample_activity", updated_by="tatiana_test")
                self.assertFalse(reset["is_customized"])
                with open(sample_path, "r", encoding="utf-8") as f:
                    self.assertEqual(f.read(), original_text)
                self.assertFalse(os.path.exists(os.path.join(tmp_media, "ai_prompts", "sample_activity.md")))


class FeedbackNotificationsAndRoutingTestCase(TestCase):
    def setUp(self):
        self.teacher = User.objects.create_user(
            username="tati_notif_test",
            email="tati_notif@test.com",
            password="Password123!",
            name="Teacher Tatiana",
            role=UserRole.PROFESSOR,
        )
        self.student = User.objects.create_user(
            username="pedro_student_test",
            email="pedro@test.com",
            password="Password123!",
            name="Pedro Henrique",
            role=UserRole.STUDENT,
            level="A2",
        )

    def test_streak_notifications_never_redirect_and_others_do(self):
        # Streak notifications MUST return None
        self.assertTrue(is_streak_notification("streaks", "Keep Your Study Streak Alive", "Body"))
        self.assertIsNone(resolve_notification_target_url("streaks", "Keep Your Study Streak Alive", "", is_staff=False))
        self.assertIsNone(resolve_notification_target_url("streak", "Streak reminder", "", is_staff=False))
        self.assertIsNone(resolve_notification_target_url("streak_broken", "Start Fresh Today", "", is_staff=False))
        self.assertIsNone(resolve_notification_target_url("nudge", "Your streak is at risk, Pedro!", "", is_staff=False))
        self.assertIsNone(
            resolve_notification_target_url(
                "achievements",
                "Milestone Achieved: 7 Days in a Row - Teacher Tati",
                "You have reached a 7-day study streak.",
                is_staff=False,
            )
        )

        # Non-streak notifications MUST resolve to accurate routes
        self.assertEqual(
            resolve_notification_target_url("student_feedback", "New feedback from Pedro", "", is_staff=True),
            "/dashboard?tab=feedbacks",
        )
        self.assertEqual(
            resolve_notification_target_url("feedback_reply", "Teacher Tatiana replied", "", is_staff=False),
            "/profile?tab=feedbacks",
        )
        self.assertEqual(
            resolve_notification_target_url("new_activity", "New Grammar Activity", "", is_staff=False),
            "/activities",
        )
        self.assertEqual(
            resolve_notification_target_url("trophy", "Trophy Unlocked: First Chat!", "", is_staff=False),
            "/achievements",
        )
        self.assertEqual(
            resolve_notification_target_url("weekly_report", "Weekly Progress Report", "", is_staff=False),
            "/progress",
        )
        self.assertEqual(
            resolve_notification_target_url("ranking", "Monthly Competition", "", is_staff=False),
            "/competitions",
        )

    def test_student_feedback_creates_persistent_staff_notification_with_redirect(self):
        with patch("apps.notifications.services.NotificationDispatcher.send_push_to_user", return_value={"sent": 0}), \
             patch("apps.notifications.websocket.notify_user"), \
             patch("apps.notifications.websocket.notify_teacher"):
            res = StudentFeedbackService.create_feedback(
                student_username=self.student.username,
                data={
                    "student_name": "Pedro Henrique",
                    "cefr_level": "A2",
                    "area": "general",
                    "rating": 5,
                    "comment": "Adorei o chat, mas ela repete good evening toda hora!",
                },
            )
        self.assertTrue(res["success"])
        self.assertTrue(StudentFeedback.objects.filter(student_username=self.student.username).exists())

        # Teacher receives persistent in-app notification with redirect to /dashboard?tab=feedbacks
        teacher_notifs = NotificationService.list_notifications(self.teacher)
        fb_notifs = [n for n in teacher_notifs if n.category == "student_feedback"]
        self.assertEqual(len(fb_notifs), 1)
        self.assertEqual(fb_notifs[0].target_url, "/dashboard?tab=feedbacks")
        self.assertIn("Pedro Henrique", fb_notifs[0].title)
        self.assertIn("good evening", fb_notifs[0].body)

        # Regular student does NOT receive staff feedback notification
        student_fb_notifs = Notification.objects.filter(
            username=self.student.username, category="student_feedback"
        )
        self.assertEqual(student_fb_notifs.count(), 0)


class ChatGreetingFixAndStudentMemoryTestCase(TestCase):
    def setUp(self):
        self.student = User.objects.create_user(
            username="pedro_mem_test",
            email="pedro_mem@test.com",
            password="Password123!",
            name="Pedro",
            role=UserRole.STUDENT,
            level="A2",
            focus="Travel & Work English",
        )

    def test_no_repeated_greeting_on_ongoing_turns(self):
        first_turn_prompt = get_tati_system_prompt(self.student, has_prior_turns=False)
        ongoing_prompt = get_tati_system_prompt(self.student, has_prior_turns=True)

        self.assertIn("primeira mensagem desta conversa", first_turn_prompt)
        self.assertIn("TERMINANTEMENTE PROIBIDO", ongoing_prompt)

        # Ongoing turn where student did NOT greet -> strips repeated "Good evening, Pedro!"
        cleaned = strip_repeated_greeting(
            "Good evening, Pedro! That sounds like a fun weekend in Rio. What did you eat there?",
            has_prior_turns=True,
            user_text="I went to Rio last weekend with my family.",
        )
        self.assertFalse(cleaned.lower().startswith("good evening"))
        self.assertTrue(cleaned.startswith("That sounds like a fun weekend in Rio."))

        # First turn -> preserves greeting
        first_reply = "Good evening, Pedro! How was your day today?"
        self.assertEqual(
            strip_repeated_greeting(first_reply, has_prior_turns=False, user_text="I had a busy day."),
            first_reply,
        )

        # Ongoing turn where student explicitly says "Good evening" -> allows reciprocal greeting
        self.assertEqual(
            strip_repeated_greeting(first_reply, has_prior_turns=True, user_text="Good evening teacher!"),
            first_reply,
        )

    def test_student_memory_dossier_aggregates_cross_system_data(self):
        # 1. Another previous conversation (should be included when excluding current chat)
        prev_conv = Conversation.objects.create(
            id="conv_prev_1",
            username=self.student.username,
            title="Job Interview Preparation",
        )
        Message.objects.create(
            session_id=prev_conv.id,
            username=self.student.username,
            role="user",
            content="I have an English interview for a software developer role next week.",
        )

        # 2. Pronunciation practice record
        PronunciationHistory.objects.create(
            username=self.student.username,
            target_phrase="I thoroughly thought through the problem.",
            spoken_phrase="I toroughly tought trough the problem.",
            score=68.0,
            accuracy_score=65.0,
            fluency_score=72.0,
            feedback="Practice the voiceless 'th' sound with tongue between teeth.",
        )

        # 3. Completed activity submission
        ActivitySubmission.objects.create(
            username=self.student.username,
            activity_type="grammar",
            score=70,
            status="completed",
            metadata={"title": "Past Simple vs Present Perfect"},
        )

        # 4. Vocabulary & UserError
        UserVocabulary.objects.create(
            username=self.student.username,
            word="schedule",
            definition="a plan of activities",
            last_score=2,
        )
        UserError.objects.create(
            username=self.student.username,
            incorrect_text="I have 25 years",
            correct_text="I am 25 years old",
            category="grammar",
        )

        # 5. Record a personal fact from a substantive turn
        StudentMemoryService.record_turn_memory(
            user=self.student,
            conversation_id="conv_current_99",
            user_text="I work as a graphic designer and I live in Curitiba.",
            assistant_text="That sounds awesome!",
        )
        self.student.refresh_from_db()
        self.assertIn("ai_memory", self.student.profile)
        # Ensure /profile strips ai_memory
        self.assertNotIn("ai_memory", AuthService._build_user_out(self.student).profile)

        dossier = StudentMemoryService.build_student_memory_dossier(
            self.student, exclude_conversation_id="conv_current_99"
        )
        self.assertIn("graphic designer", dossier)
        self.assertIn("Job Interview Preparation", dossier)
        self.assertIn("thoroughly thought through", dossier)
        self.assertIn("Past Simple vs Present Perfect", dossier)
        self.assertIn("schedule", dossier)
        self.assertIn("I have 25 years", dossier)
