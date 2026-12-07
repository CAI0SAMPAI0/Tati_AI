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
from apps.chat.services.memory import StudentMemoryService
from apps.chat.models import Conversation, Message
from apps.chat.services import get_tati_system_prompt, strip_repeated_greeting
from apps.notifications.models import Notification
from apps.notifications.services import (
    NotificationService,
    is_streak_notification,
    resolve_notification_target_url,
)
from apps.users.models import UserError
from shared.hermes_service import HERMES_PROVIDERS_CATALOG, HermesAgentService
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

    def test_hermes_per_account_config_sync_and_dashboard_chat(self):
        self.assertGreaterEqual(len(HERMES_PROVIDERS_CATALOG), 10)
        provider_ids = {p["id"] for p in HERMES_PROVIDERS_CATALOG}
        self.assertIn("openrouter", provider_ids)
        self.assertIn("gemini", provider_ids)
        self.assertIn("anthropic", provider_ids)
        self.assertIn("openai-api", provider_ids)

        # Teacher configures Notion + Hermes model/provider/channel (Telegram)
        cfg = StaffIntegrationsService.update_config(
            self.teacher,
            {
                "notion": {
                    "enabled": True,
                    "workspace_name": "Tatiana Lessons",
                    "pages": [
                        {
                            "title": "B1 Grammar",
                            "url": "https://www.notion.so/B1-Grammar-0123456789abcdef0123456789abcdef",
                            "category": "lesson_plans",
                            "cefr_level": "B1",
                        }
                    ],
                },
                "hermes": {
                    "provider": "openrouter",
                    "model": "google/gemini-2.5-flash",
                    "channel": "telegram",
                    "telegram": {"chat_id": "99887766"},
                },
                "secrets": {
                    "notion_api_key": "ntn_teacher_key_12345",
                    "hermes_ai_api_key": "sk-or-v1-teacher-key-99999",
                    "telegram_bot_token": "123456:ABC-teacher-bot",
                },
            },
        )
        self.assertEqual(cfg["hermes"]["profile_name"], "tatiana")
        self.assertEqual(cfg["hermes"]["provider"], "openrouter")
        self.assertEqual(cfg["hermes"]["model"], "google/gemini-2.5-flash")
        self.assertEqual(cfg["hermes"]["channel"], "telegram")
        self.assertTrue(cfg["hermes"]["ai_api_key_configured"])
        self.assertIn("••••", cfg["hermes"]["ai_api_key_masked"])
        self.assertTrue(cfg["hermes"]["telegram"]["bot_token_configured"])
        self.assertNotIn("whatsapp", cfg["hermes"])
        self.assertNotIn("other", cfg)

        # Sync isolated profile to temporary HERMES_HOME_DIR
        with tempfile.TemporaryDirectory() as tmp_hermes:
            with patch.dict(os.environ, {"HERMES_HOME_DIR": tmp_hermes, "HERMES_API_URL": ""}):
                sync_res = HermesAgentService.sync_profile_to_hermes(self.teacher)
                self.assertTrue(sync_res["ok"])
                self.assertTrue(sync_res["synced_to_disk"])
                self.assertEqual(sync_res["profile"], "tatiana")

                env_file = os.path.join(tmp_hermes, "profiles", "tatiana", ".env")
                ctx_file = os.path.join(tmp_hermes, "profiles", "tatiana", "TATI_CONTEXT.md")
                self.assertTrue(os.path.exists(env_file))
                self.assertTrue(os.path.exists(ctx_file))
                with open(env_file, "r", encoding="utf-8") as f:
                    env_txt = f.read()
                self.assertIn("OPENROUTER_API_KEY=sk-or-v1-teacher-key-99999", env_txt)
                self.assertIn("NOTION_API_KEY=ntn_teacher_key_12345", env_txt)
                self.assertIn("TELEGRAM_BOT_TOKEN=123456:ABC-teacher-bot", env_txt)
                with open(ctx_file, "r", encoding="utf-8") as f:
                    ctx_txt = f.read()
                self.assertIn("B1 Grammar", ctx_txt)

                # Dashboard chat gracefully handles offline gateway and records per-user history
                chat_res = HermesAgentService.send_chat_message(self.teacher, "List my Notion pages")
                self.assertEqual(chat_res["profile"], "tatiana")
                self.assertEqual(len(chat_res["history"]), 2)

                # Programmer has completely isolated history & profile
                prog_cfg = StaffIntegrationsService.get_public_config(self.programmer)
                self.assertEqual(prog_cfg["hermes"]["profile_name"], "programador")
                self.assertEqual(len(prog_cfg["hermes_chat_history"]), 0)
                self.assertFalse(prog_cfg["hermes"]["ai_api_key_configured"])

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
             patch("apps.notifications.realtime.websocket.notify_user"), \
             patch("apps.notifications.realtime.websocket.notify_teacher"):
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


class HermesTatiToolsTestCase(TestCase):
    def setUp(self):
        self.teacher = User.objects.create_user(
            username="tatiana_tools_test",
            email="tatiana_tools@test.com",
            password="Password123!",
            name="Teacher Tatiana",
            role=UserRole.PROFESSOR,
        )
        self.student_a2 = User.objects.create_user(
            username="ana_a2_test",
            email="ana_a2@test.com",
            password="Password123!",
            name="Ana Clara",
            role=UserRole.STUDENT,
            level="A2",
        )

    def test_flashcard_normalization_strips_markdown_images_and_queues_colab(self):
        from apps.activities.models import Module
        from shared.hermes_tati_tools import HermesTatiToolExecutor, _normalize_flashcard_items

        cards = _normalize_flashcard_items(
            [
                {
                    "front": "Boarding Pass",
                    "explanation": "![Boarding Pass](https://images.unsplash.com/photo-123) A document allowing a passenger to board an airplane.",
                    "distractors": ["Suitcase", "Boarding Pass", "Airport Gate", "Passport"],
                    "image_url": "https://images.unsplash.com/photo-999",
                    "image_prompt": "A paper airline boarding pass on an airport check-in counter, realistic photo, no text",
                },
                {
                    "front": "Luggage",
                    "explanation": "<img src='https://evil.test/x.png'/> Bags and suitcases packed for travel.",
                    "distractors": ["Ticket"],
                },
            ],
            topic="Airport Travel",
            use_colab_images=True,
        )
        self.assertEqual(len(cards), 2)
        # Markdown images & URLs stripped from explanation and back
        self.assertNotIn("![", cards[0]["explanation"])
        self.assertNotIn("unsplash", cards[0]["explanation"].lower())
        self.assertNotIn("<img", cards[1]["explanation"].lower())
        self.assertEqual(
            cards[0]["explanation"],
            "A document allowing a passenger to board an airplane.",
        )
        # Random Unsplash URL stripped so Colab GPU populates clean image_url
        self.assertEqual(cards[0]["image_url"], "")
        self.assertIn("boarding pass", cards[0]["image_prompt"].lower())
        # Auto-generated fallback English image_prompt when omitted
        self.assertIn("Luggage", cards[1]["image_prompt"])
        # front is always first in options and never duplicated in distractors
        self.assertEqual(cards[0]["options"][0], "Boarding Pass")
        self.assertNotIn("Boarding Pass", cards[0]["distractors"])
        self.assertEqual(len(cards[0]["options"]), 4)

        # Executing tati_create_flashcard_deck queues background Colab Celery task when enabled
        with patch.dict(os.environ, {"USE_CELERY": "true", "COLAB_CLI_ENABLED": "true"}), \
             patch("apps.activities.tasks.generate_module_flashcard_images_colab_task.delay") as mock_delay, \
             patch("apps.dashboard.services._notify_dashboard_section"):
            mock_delay.return_value.id = "celery-task-123"
            res = HermesTatiToolExecutor.execute(
                user=self.teacher,
                action_obj={
                    "action": "tati_create_flashcard_deck",
                    "title": "Airport Travel Vocabulary",
                    "level": "A2",
                    "is_published": False,
                    "generate_images": True,
                    "cards": [
                        {
                            "front": "Boarding Pass",
                            "explanation": "A pass that lets you enter an airplane.",
                            "distractors": ["Suitcase", "Passport", "Runway"],
                            "image_prompt": "Passenger holding a travel folder at an airport gate, natural light, no text",
                        }
                    ],
                },
            )
        self.assertTrue(res["ok"])
        self.assertFalse(res["is_published"])
        self.assertTrue(res["colab_images_queued"])
        self.assertEqual(res["colab_images_status"], "queued")
        mock_delay.assert_called_once()
        created_mod = Module.objects.filter(id=res["id"]).first()
        self.assertIsNotNone(created_mod)
        self.assertFalse(created_mod.is_published)

    def test_catalog_and_learning_trail_proposal_preserves_progress_and_level(self):
        from apps.activities.models import Module, ScrapedActivityContent
        from apps.chat.models import CEFRSimulation
        from apps.users.services.learning_trails import LearningTrailService
        from shared.hermes_tati_tools import HermesTatiToolExecutor

        Module.objects.create(
            title="A2 Travel Essentials",
            level="A2",
            levels=["A2"],
            flashcards=[{"front": "Ticket", "explanation": "A travel pass"}],
            is_published=True,
        )
        CEFRSimulation.objects.create(
            topic="Hotel Check-in",
            level="A2",
            scenario="Checking into a hotel reception desk in London.",
            goal="Confirm your reservation and ask about breakfast times.",
            roles={"student": "Guest", "ai": "Receptionist"},
            is_published=True,
        )
        ScrapedActivityContent.objects.create(
            url="https://test-english.com/grammar-points/a2/past-simple/",
            slug="past-simple",
            title="Past Simple Form and Use",
            category="grammar",
            level="A2",
        )

        # 1. Catalog returns real materials for A2
        cat_res = HermesTatiToolExecutor.execute(
            user=self.teacher,
            action_obj={"action": "tati_get_catalog", "level": "A2"},
        )
        self.assertTrue(cat_res["ok"])
        self.assertTrue(cat_res["needs_followup"])
        self.assertEqual(len(cat_res["flashcard_decks"]), 1)
        self.assertEqual(cat_res["flashcard_decks"][0]["title"], "A2 Travel Essentials")
        self.assertEqual(len(cat_res["simulations"]), 1)
        self.assertIn("grammar", cat_res["activities_by_category"])

        # Seed existing completed step on student to ensure progress is preserved
        self.student_a2.weekly_plan = {
            "learning_trail": {
                "is_unlocked_for_student": False,
                "phases": [
                    {
                        "id": "phase-1",
                        "steps": [
                            {
                                "id": "step-keep-1",
                                "title": "Past Simple Form and Use",
                                "status": "completed",
                                "is_completed": True,
                                "progress": 1,
                            }
                        ],
                    }
                ],
            }
        }
        self.student_a2.save(update_fields=["weekly_plan"])

        # 2. Propose locked English Learning Trail for level A2
        with patch("apps.users.services.learning_trails.notify_teacher"), \
             patch("apps.users.services.learning_trails.notify_user"):
            trail_res = HermesTatiToolExecutor.execute(
                user=self.teacher,
                action_obj={
                    "action": "tati_propose_learning_trail",
                    "level": "A2",
                    "title": "A2 Everyday Travel & Past Tense Trail",
                    "teacher_notes": "Built from A2 grammar and hotel roleplay.",
                    "phases": [
                        {
                            "title": "Travel Foundations",
                            "description": "Core grammar and hotel dialogue.",
                            "duration_days": 14,
                            "steps": [
                                {
                                    "id": "step-keep-1",
                                    "category": "grammar",
                                    "title": "Past Simple Form and Use",
                                    "description": "Review regular and irregular verbs.",
                                    "route": "https://test-english.com/grammar-points/a2/past-simple/",
                                },
                                {
                                    "category": "simulations",
                                    "title": "Hotel Check-in",
                                    "description": "Practice booking confirmation at reception.",
                                },
                            ],
                        }
                    ],
                },
            )

        self.assertTrue(trail_res["ok"])
        self.assertFalse(trail_res["is_unlocked_for_student"])
        self.assertEqual(trail_res["dashboard_url"], "/dashboard?tab=learning_trails")
        self.assertIn(self.student_a2.username, trail_res["updated_students"])

        # Verify saved trail is locked, preserves existing completed step, and never alters student CEFR level
        self.student_a2.refresh_from_db()
        self.assertEqual(self.student_a2.level, "A2")
        saved_trail = LearningTrailService.get_student_trail(self.student_a2)
        self.assertFalse(saved_trail["is_unlocked_for_student"])
        steps = saved_trail["phases"][0]["steps"]
        self.assertEqual(steps[0]["status"], "completed")
        self.assertTrue(steps[0]["is_completed"])
        self.assertEqual(steps[1]["route"], "/voice")
        self.assertEqual(steps[1]["status"], "pending")


class CacheSlashCommandsSessionsAndRealtimeTrailTestCase(TestCase):
    def setUp(self):
        from django.core.cache import cache

        cache.clear()
        self.teacher = User.objects.create_user(
            username="tatiana_cache_test",
            email="tatiana_cache@test.com",
            password="Password123!",
            name="Teacher Tatiana",
            role=UserRole.PROFESSOR,
        )
        self.programmer = User.objects.create_user(
            username="prog_cache_test",
            email="prog_cache@test.com",
            password="Password123!",
            name="Caio Programmer",
            role=UserRole.PROGRAMADOR,
        )
        self.student = User.objects.create_user(
            username="LucasStudent",
            email="lucas@test.com",
            password="Password123!",
            name="Lucas Silva",
            role=UserRole.STUDENT,
            level="A2",
            streak_count=5,
            total_xp=240,
        )

    def test_hermes_slash_commands_work_and_isolate_both_teacher_and_programmer(self):
        from apps.activities.models import Module

        Module.objects.create(
            title="A2 Food & Dining",
            level="A2",
            levels=["A2"],
            flashcards=[{"front": "Waiter", "explanation": "Restaurant server"}],
            is_published=True,
        )

        # /help works for BOTH teacher and programmer
        t_help = HermesAgentService.send_chat_message(self.teacher, "/help")
        p_help = HermesAgentService.send_chat_message(self.programmer, "/help")
        self.assertTrue(t_help["ok"])
        self.assertTrue(p_help["ok"])
        self.assertIn("/model", t_help["reply"])
        self.assertIn("/sessions", p_help["reply"])
        self.assertEqual(t_help["profile"], "tatiana")
        self.assertEqual(p_help["profile"], "programador")

        # /model updates ONLY programmer without touching teacher
        t_before = StaffIntegrationsService.get_public_config(self.teacher)["hermes"]["model"]
        p_switch = HermesAgentService.send_chat_message(self.programmer, "/model openai-api:gpt-5.4")
        self.assertTrue(p_switch["ok"])
        self.assertEqual(p_switch["model_updated"], {"provider": "openai-api", "model": "gpt-5.4"})
        self.assertEqual(
            StaffIntegrationsService.get_public_config(self.programmer)["hermes"]["model"],
            "gpt-5.4",
        )
        self.assertEqual(
            StaffIntegrationsService.get_public_config(self.teacher)["hermes"]["model"],
            t_before,
        )

        # /catalog & /students inspect real platform DB
        cat_res = HermesAgentService.send_chat_message(self.teacher, "/catalog A2")
        self.assertTrue(cat_res["ok"])
        self.assertIn("A2 Food & Dining", cat_res["reply"])

        stu_res = HermesAgentService.send_chat_message(self.programmer, "/students A2")
        self.assertTrue(stu_res["ok"])
        self.assertIn("Lucas Silva", stu_res["reply"])

        # /new resets cleanly & /clear clears dashboard history
        with patch.dict(os.environ, {"HERMES_API_URL": ""}):
            new_res = HermesAgentService.send_chat_message(self.teacher, "/new Weekly Plan")
            self.assertTrue(new_res["ok"])
            self.assertTrue(new_res.get("session_reset"))

            clear_res = HermesAgentService.send_chat_message(self.programmer, "/clear")
            self.assertTrue(clear_res["ok"])
            self.assertTrue(clear_res.get("session_cleared"))

    def test_hermes_sessions_detail_create_delete_and_status_cache(self):
        from unittest.mock import MagicMock

        mock_client = MagicMock()
        mock_client.__enter__.return_value = mock_client
        mock_client.__exit__.return_value = False

        def _fake_get(url, headers=None):
            resp = MagicMock()
            resp.status_code = 200
            if url.endswith("/health"):
                resp.json.return_value = {"status": "ok"}
            elif url.endswith("/api/jobs"):
                resp.json.return_value = {"jobs": [{"id": "job1", "name": "Daily Report", "cron": "0 8 * * *"}]}
            elif url.endswith("/api/sessions"):
                resp.json.return_value = {
                    "sessions": [
                        {
                            "id": "sess_tg_1",
                            "title": "Telegram Lesson Chat",
                            "preview": "Create flashcards for B1",
                            "source": "telegram",
                            "message_count": 4,
                        }
                    ]
                }
            elif url.endswith("/api/sessions/sess_tg_1"):
                resp.json.return_value = {"id": "sess_tg_1", "title": "Telegram Lesson Chat", "source": "telegram"}
            elif url.endswith("/api/sessions/sess_tg_1/messages"):
                resp.json.return_value = {
                    "messages": [
                        {"role": "system", "content": "Internal prompt"},
                        {"role": "user", "content": "Hello Hermes"},
                        {
                            "role": "assistant",
                            "content": 'Done! [TATI_ACTION]{"action":"tati_list_students"}[/TATI_ACTION]',
                        },
                    ]
                }
            else:
                resp.status_code = 404
            return resp

        def _fake_post(url, headers=None, json=None):
            resp = MagicMock()
            resp.status_code = 201
            resp.json.return_value = {"id": "sess_new_42"}
            return resp

        def _fake_delete(url, headers=None):
            resp = MagicMock()
            resp.status_code = 200
            return resp

        mock_client.get.side_effect = _fake_get
        mock_client.post.side_effect = _fake_post
        mock_client.delete.side_effect = _fake_delete

        with patch.dict(os.environ, {"HERMES_API_URL": "http://hermes.local:8642", "HERMES_API_KEY": "testkey"}), \
             patch("shared.hermes_service.httpx.Client", return_value=mock_client):
            st1 = HermesAgentService.get_status(self.programmer, force_refresh=False)
            self.assertTrue(st1["gateway_online"])
            self.assertEqual(len(st1["sessions"]), 1)
            self.assertEqual(st1["sessions"][0]["id"], "sess_tg_1")
            self.assertGreaterEqual(len(st1["commands"]), 10)
            calls_after_first = mock_client.get.call_count

            # Second call hits Redis/Django cache (zero new HTTP GETs!)
            st2 = HermesAgentService.get_status(self.programmer, force_refresh=False)
            self.assertEqual(st2["sessions"][0]["id"], "sess_tg_1")
            self.assertEqual(mock_client.get.call_count, calls_after_first)

            # Session detail strips system messages and [TATI_ACTION] tags
            detail = HermesAgentService.get_session_detail(self.programmer, "sess_tg_1")
            self.assertTrue(detail["ok"])
            self.assertEqual(len(detail["messages"]), 2)
            self.assertEqual(detail["messages"][0]["role"], "user")
            self.assertNotIn("TATI_ACTION", detail["messages"][1]["content"])

            # Create & delete session work and invalidate status cache
            created = HermesAgentService.create_session(self.programmer, title="New Idea")
            self.assertTrue(created["ok"])
            self.assertEqual(created["session_id"], "sess_new_42")

            deleted = HermesAgentService.delete_session(self.programmer, "sess_tg_1")
            self.assertTrue(deleted["ok"])
            self.assertEqual(deleted["deleted"], "sess_tg_1")

    def test_listing_endpoints_cache_and_invalidate_properly(self):
        from django.core.cache import cache

        from apps.activities.models import Module
        from apps.activities.services import FlashcardService, SubmissionService, VocabularyService
        from apps.chat.schemas import CreateConversationInput
        from apps.chat.services import ConversationService
        from shared.cache import invalidate_dashboard_content_caches

        # 1. Staff integrations config cache + invalidation/refresh
        cfg1 = StaffIntegrationsService.get_public_config(self.teacher)
        cached_before = cache.get(f"staff_integrations_cfg_{self.teacher.username.lower()}")
        self.assertIsNotNone(cached_before)
        self.assertEqual(cached_before["notion"]["workspace_name"], cfg1["notion"]["workspace_name"])
        StaffIntegrationsService.update_config(self.teacher, {"notion": {"workspace_name": "Updated WS"}})
        cfg2 = StaffIntegrationsService.get_public_config(self.teacher)
        self.assertEqual(cfg2["notion"]["workspace_name"], "Updated WS")
        self.assertNotEqual(cfg1["notion"]["workspace_name"], cfg2["notion"]["workspace_name"])

        # 2. Flashcards decks & deck details cache + version bump invalidation
        mod = Module.objects.create(
            title="Cached Deck 1",
            level="A2",
            levels=["A2"],
            flashcards=[{"front": "Apple", "explanation": "A sweet fruit"}],
            is_published=True,
        )
        decks1 = FlashcardService.get_my_decks("A2")
        self.assertEqual(len(decks1), 1)
        detail1 = FlashcardService.get_deck_details(str(mod.id))
        self.assertEqual(detail1["title"], "Cached Deck 1")
        mod.title = "Updated Deck 1"
        mod.save(update_fields=["title"])
        invalidate_dashboard_content_caches("flashcards")
        decks2 = FlashcardService.get_my_decks("A2")
        self.assertEqual(decks2[0]["title"], "Updated Deck 1")

        # 3. Vocabulary cache + invalidation on add_word
        v1 = VocabularyService.list_vocabulary(self.student.username)
        v1_items = v1.get("words") if isinstance(v1, dict) else v1
        self.assertEqual(len(v1_items or []), 0)
        VocabularyService.add_word(self.student.username, "resilient", "able to recover quickly")
        v2 = VocabularyService.list_vocabulary(self.student.username)
        v2_items = v2.get("words") if isinstance(v2, dict) else v2
        self.assertEqual(len(v2_items or []), 1)

        # 4. Submissions cache + invalidation on submit_activity
        self.assertEqual(len(SubmissionService.get_user_submissions(self.student.username)), 0)
        with patch("apps.notifications.realtime.websocket.notify_teacher"), \
             patch("apps.notifications.realtime.websocket.notify_user"):
            SubmissionService.submit_activity(
                self.student,
                {
                    "activity_type": "grammar",
                    "score": 95,
                    "metadata": {"title": "Past Simple"},
                },
            )
        self.assertEqual(len(SubmissionService.get_user_submissions(self.student.username)), 1)

        # 5. Conversations cache + invalidation on create/delete
        self.assertEqual(len(ConversationService.list_conversations(self.student)), 0)
        conv = ConversationService.create_conversation(
            self.student, CreateConversationInput(title="Daily Practice")
        )
        self.assertEqual(len(ConversationService.list_conversations(self.student)), 1)
        ConversationService.delete_conversation(self.student, conv.id)
        self.assertEqual(len(ConversationService.list_conversations(self.student)), 0)

    def test_learning_trail_realtime_broadcasts_and_lowercase_cache_invalidation(self):
        from django.core.cache import cache

        from apps.users.services.learning_trails import LearningTrailService

        cache_key = f"user_trail_{self.student.username.lower()}"
        cache.set(cache_key, {"stale": True}, 300)

        with patch("apps.users.services.learning_trails.notify_teacher") as mock_teacher, \
             patch("apps.users.services.learning_trails.notify_user") as mock_user:
            # 1. Add phase & step
            with self.captureOnCommitCallbacks(execute=True):
                saved = LearningTrailService.save_student_trail(
                    self.teacher,
                    self.student.username,
                    {
                        "title": "A2 Custom Trail",
                        "level": "A2",
                        "is_unlocked_for_student": False,
                        "phases": [
                            {
                                "id": "phase-1",
                                "number": 1,
                                "title": "Phase 1",
                                "steps": [
                                    {"id": "step-1", "category": "grammar", "title": "Verb To Be", "route": "/activities?tab=grammar"}
                                ],
                            }
                        ],
                    },
                )
            self.assertIsNone(cache.get(cache_key))
            self.assertEqual(len(saved["phases"][0]["steps"]), 1)
            teacher_events = [c.kwargs.get("event_type") or (c.args[0] if c.args else None) for c in mock_teacher.call_args_list]
            self.assertIn("learning_trail_updated", teacher_events)
            self.assertIn("dashboard_updated", teacher_events)
            mock_user.assert_called()
            self.assertEqual(mock_user.call_args_list[0].kwargs.get("event_type"), "learning_trail_updated")

            # 2. Unlock trail for student -> student gets unlocked payload in real time
            mock_teacher.reset_mock()
            mock_user.reset_mock()
            with self.captureOnCommitCallbacks(execute=True):
                unlocked = LearningTrailService.set_trail_access(
                    self.teacher, self.student.username, True
                )
            self.assertTrue(unlocked["is_unlocked_for_student"])
            student_payload = mock_user.call_args_list[0].kwargs.get("data")
            self.assertEqual(student_payload["action"], "access_updated")
            self.assertTrue(student_payload["is_unlocked_for_student"])
            self.assertIsNotNone(student_payload["trail"])

            # 3. Lock trail for student -> student gets locked payload (trail=None) in real time
            mock_user.reset_mock()
            with self.captureOnCommitCallbacks(execute=True):
                locked = LearningTrailService.set_trail_access(
                    self.teacher, self.student.username, False
                )
            self.assertFalse(locked["is_unlocked_for_student"])
            locked_payload = mock_user.call_args_list[0].kwargs.get("data")
            self.assertFalse(locked_payload["is_unlocked_for_student"])
            self.assertIsNone(locked_payload["trail"])

            # 4. Reset/remove trail -> broadcasts action='reset'
            mock_user.reset_mock()
            with self.captureOnCommitCallbacks(execute=True):
                reset_trail = LearningTrailService.reset_student_trail(
                    self.teacher, self.student.username
                )
            self.assertEqual(len(reset_trail["phases"]), 0)
            reset_payload = mock_user.call_args_list[0].kwargs.get("data")
            self.assertEqual(reset_payload["action"], "reset")

    def test_notion_subpages_recursive_read_and_list(self):
        from unittest.mock import MagicMock
        from shared.notion_client import NotionClient

        mock_client = MagicMock()
        mock_client.__enter__.return_value = mock_client
        mock_client.__exit__.return_value = False

        def _fake_get(url, headers=None, params=None):
            resp = MagicMock()
            resp.status_code = 200
            if url.endswith("/pages/root-wiki"):
                resp.json.return_value = {
                    "object": "page",
                    "id": "root-wiki",
                    "url": "https://notion.so/root-wiki",
                    "properties": {"title": {"type": "title", "title": [{"plain_text": "IA Wiki"}]}},
                }
            elif url.endswith("/blocks/root-wiki/children"):
                resp.json.return_value = {
                    "results": [
                        {"id": "sub-rag", "type": "child_page", "child_page": {"title": "Blueprint RAG"}},
                        {"id": "sub-agents", "type": "child_page", "child_page": {"title": "Agents Guide"}},
                    ]
                }
            elif url.endswith("/blocks/sub-rag/children"):
                resp.json.return_value = {
                    "results": [
                        {
                            "id": "blk-1",
                            "type": "paragraph",
                            "paragraph": {"rich_text": [{"plain_text": "Chunking splits long documents into segments."}]},
                        },
                        {"id": "sub-rag-deep", "type": "child_page", "child_page": {"title": "Reranking Notes"}},
                    ]
                }
            elif url.endswith("/blocks/sub-agents/children"):
                resp.json.return_value = {
                    "results": [
                        {
                            "id": "blk-2",
                            "type": "paragraph",
                            "paragraph": {"rich_text": [{"plain_text": "Autonomous agents plan tool calls."}]},
                        }
                    ]
                }
            elif url.endswith("/blocks/sub-rag-deep/children"):
                resp.json.return_value = {"results": []}
            else:
                resp.status_code = 404
            return resp

        mock_client.get.side_effect = _fake_get

        with patch("shared.notion_client.httpx.Client", return_value=mock_client):
            listed = NotionClient.list_subpages(token="ntn_fake", page_id="root-wiki", max_depth=2)
            self.assertTrue(listed["ok"])
            self.assertEqual(listed["count"], 3)
            titles = [s["title"] for s in listed["subpages"]]
            self.assertIn("Blueprint RAG", titles)
            self.assertIn("Reranking Notes", titles)

            content = NotionClient.read_page_content(
                token="ntn_fake", page_id="root-wiki", include_subpages=True, max_subpages=3
            )
            self.assertTrue(content["ok"])
            self.assertEqual(content["subpages_read"], 2)
            self.assertIn("Chunking splits long documents", content["text"])
            self.assertIn("Autonomous agents plan tool calls", content["text"])

    def test_hermes_delete_session_sqlite_fallback_and_no_reappear(self):
        import sqlite3
        from unittest.mock import MagicMock

        with tempfile.TemporaryDirectory() as tmp_hermes:
            db_path = os.path.join(tmp_hermes, "state.db")
            conn = sqlite3.connect(db_path)
            conn.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, title TEXT)")
            conn.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY, session_id TEXT, content TEXT)")
            conn.execute("INSERT INTO sessions VALUES ('api-stuck-500', 'Reply with exactly: Hermes Docker Online!')")
            conn.execute("INSERT INTO messages (session_id, content) VALUES ('api-stuck-500', 'stuck turn')")
            conn.commit()
            conn.close()

            mock_client = MagicMock()
            mock_client.__enter__.return_value = mock_client
            mock_client.__exit__.return_value = False

            def _fake_delete(url, headers=None):
                r = MagicMock()
                r.status_code = 500
                return r

            def _fake_get(url, headers=None):
                r = MagicMock()
                r.status_code = 200
                if url.endswith("/health") or url.endswith("/health/detailed"):
                    r.json.return_value = {"status": "ok"}
                elif url.endswith("/api/sessions"):
                    # Even if remote cache still lists the deleted ID briefly, get_status must filter it out!
                    r.json.return_value = {
                        "data": [
                            {"id": "api-stuck-500", "title": "Reply with exactly: Hermes Docker Online!"},
                            {"id": "api-alive-1", "title": "Good Session"},
                        ]
                    }
                elif url.endswith("/api/jobs"):
                    r.json.return_value = {"jobs": []}
                return r

            mock_client.delete.side_effect = _fake_delete
            mock_client.get.side_effect = _fake_get

            with patch.dict(
                os.environ,
                {"HERMES_API_URL": "http://hermes.local:8642", "HERMES_HOME_DIR": tmp_hermes},
            ), patch("shared.hermes_service.httpx.Client", return_value=mock_client):
                del_res = HermesAgentService.delete_session(self.programmer, "api-stuck-500")
                self.assertTrue(del_res["ok"])

                # Verify SQLite row was actually removed
                conn = sqlite3.connect(db_path)
                rem = conn.execute("SELECT COUNT(*) FROM sessions WHERE id = 'api-stuck-500'").fetchone()[0]
                conn.close()
                self.assertEqual(rem, 0)

                # Verify get_status never resurrects the deleted session
                st = HermesAgentService.get_status(self.programmer, force_refresh=True)
                ids = [s["id"] for s in st["sessions"]]
                self.assertNotIn("api-stuck-500", ids)
                self.assertIn("api-alive-1", ids)

    def test_autonomous_cefr_reviewer_fixes_bad_items_and_protects_manual_edits(self):
        from apps.activities.models import Flashcard
        from apps.activities.tasks import _build_custom_colab_prompt
        from apps.chat.models import CEFRSimulation
        from shared.hermes_autonomous_reviewer import (
            HermesAutonomousCEFRReviewer,
            ManualEditTracker,
        )

        # Prompt sanitizer strips text-inducing "scoreboard" and uses clean 3D editorial metaphor for RAG terms
        clean_p = _build_custom_colab_prompt(
            custom_prompt="A scoreboard showing the top 5 ranking items in a list.",
            front="Top-K",
            topic="RAG System Fundamentals",
        )
        self.assertNotIn("scoreboard", clean_p.lower())
        self.assertIn("isometric 3d", clean_p.lower())
        self.assertIn("no text", clean_p.lower())

        with tempfile.TemporaryDirectory() as tmp_media, override_settings(MEDIA_ROOT=tmp_media):
            # 1. Auto-generated bad flashcard (not manually edited) -> SHOULD be fixed & queued for Colab
            bad_fc = Flashcard.objects.create(
                level="B1",
                topic="Airport Travel",
                front="Boarding Pass https://bad.link",
                back="![img](https://evil.test/x.png) Travel doc",
                options=["Option A", "Option B"],
                image_url="",
                is_published=False,
            )
            # 2. Manually edited flashcard -> MUST NEVER be touched by autonomous Hermes review!
            manual_fc = Flashcard.objects.create(
                level="B1",
                topic="Custom Teacher Deck",
                front="My Custom Term",
                back="Custom teacher note",
                options=["My Custom Term"],
                image_url="",
                is_published=False,
            )
            ManualEditTracker.mark_manual_edit("cefr_flashcard", str(manual_fc.id), edited_by="tatiana")

            # 3. Auto-generated weak simulation (missing roles/goal) -> SHOULD be fixed
            weak_sim = CEFRSimulation.objects.create(
                level="A2",
                topic="Ordering Coffee",
                scenario="Short",
                roles={},
                goal="",
                is_published=False,
            )
            # 4. Manually edited simulation -> MUST NEVER be touched!
            manual_sim = CEFRSimulation.objects.create(
                level="A2",
                topic="Teacher Handcrafted Roleplay",
                scenario="Short manual text",
                roles={"_manual_edit": True},
                goal="",
                is_published=False,
            )

            with patch.dict(os.environ, {"GROQ_API_KEY": "", "GROQ_API_KEY_1": ""}), \
                 patch("shared.colab_runner.ColabRunner.is_available", return_value=True), \
                 patch("apps.activities.tasks.generate_flashcard_images_colab_task.delay") as mock_colab_delay, \
                 patch("apps.activities.api._broadcast_cefr_content_updated"):
                report = HermesAutonomousCEFRReviewer.review_recent_cefr_materials(trigger="unit_test")

            self.assertTrue(report["success"])
            self.assertGreaterEqual(report["flashcards_fixed"], 1)
            self.assertGreaterEqual(report["flashcards_skipped_manual"], 1)
            self.assertGreaterEqual(report["simulations_fixed"], 1)
            self.assertGreaterEqual(report["simulations_skipped_manual"], 1)
            self.assertEqual(report["flashcard_images_queued"], 1)
            mock_colab_delay.assert_called_once()

            bad_fc.refresh_from_db()
            self.assertEqual(bad_fc.front, "Boarding Pass")
            self.assertNotIn("![", bad_fc.back)

            manual_fc.refresh_from_db()
            self.assertEqual(manual_fc.front, "My Custom Term")
            self.assertEqual(manual_fc.back, "Custom teacher note")
            self.assertEqual(manual_fc.options, ["My Custom Term"])

            weak_sim.refresh_from_db()
            self.assertEqual(weak_sim.roles.get("student"), "Student")
            self.assertTrue(len(weak_sim.goal) >= 15)

            manual_sim.refresh_from_db()
            self.assertEqual(manual_sim.scenario, "Short manual text")
            self.assertEqual(manual_sim.goal, "")

    def test_hermes_edit_existing_flashcard_deck_and_single_persistent_session(self):
        import json as _json
        from unittest.mock import MagicMock

        from apps.activities.models import Module
        from shared.hermes_tati_tools import HermesTatiToolExecutor

        deck = Module.objects.create(
            title="RAG System Fundamentals: Technical English",
            level="B2",
            levels=["B2"],
            description="Technical RAG vocabulary.",
            is_published=False,
            flashcards=[
                {
                    "front": "RAG",
                    "back": "Retrieval-Augmented Generation.",
                    "explanation": "Retrieval-Augmented Generation.",
                    "options": ["RAG", "Random Access", "Rapid AI", "Raw Array"],
                    "distractors": ["Random Access", "Rapid AI", "Raw Array"],
                    "image_url": "https://res.cloudinary.com/demo/image/upload/v1/old_rag.webp",
                    "image_prompt": "A scoreboard with ranking text",
                },
                {
                    "front": "Chunking",
                    "back": "Splitting documents into smaller segments.",
                    "explanation": "Splitting documents into smaller segments.",
                    "options": ["Chunking", "Caching", "Routing", "Pooling"],
                    "distractors": ["Caching", "Routing", "Pooling"],
                    "image_url": "https://res.cloudinary.com/demo/image/upload/v1/old_chunk.webp",
                    "image_prompt": "A brick wall",
                },
            ],
        )

        # 1. Direct tool checks: list, inspect, partial update + Colab overwrite, regenerate-only
        listed = HermesTatiToolExecutor.execute(
            user=self.programmer,
            action_obj={"action": "tati_list_flashcard_decks", "search": "RAG"},
        )
        self.assertTrue(listed["ok"])
        self.assertEqual(listed["count"], 1)
        self.assertEqual(listed["decks"][0]["id"], str(deck.id))

        inspected = HermesTatiToolExecutor.execute(
            user=self.programmer,
            action_obj={"action": "tati_get_flashcard_deck", "title": "RAG System Fundamentals"},
        )
        self.assertTrue(inspected["ok"])
        self.assertEqual(inspected["id"], str(deck.id))
        self.assertEqual(len(inspected["cards"]), 2)
        self.assertEqual(inspected["cards"][0]["front"], "RAG")

        # 2. End-to-end HermesAgentService.send_chat_message:
        #    Message 1: 2-step edit (inspect deck -> update deck + regen GPU photos)
        #    Message 2: Follow-up message
        #    MUST create ONLY ONE session and reuse it for step 1, step 2, AND message 2!
        created_sessions = []
        chat_post_urls = []
        turn_counter = {"n": 0}

        mock_client = MagicMock()
        mock_client.__enter__.return_value = mock_client
        mock_client.__exit__.return_value = False

        def _fake_post(url, headers=None, json=None):
            resp = MagicMock()
            resp.headers = {}
            if url.endswith("/api/sessions"):
                sid = f"api_persist_{len(created_sessions) + 1}"
                created_sessions.append(sid)
                resp.status_code = 201
                resp.json.return_value = {"object": "hermes.session", "session": {"id": sid, "title": (json or {}).get("title", "")}}
                return resp

            if "/api/sessions/" in url and url.endswith("/chat"):
                chat_post_urls.append(url)
                turn_counter["n"] += 1
                resp.status_code = 200
                sid = url.split("/api/sessions/")[1].split("/chat")[0]
                resp.headers = {"X-Hermes-Session-Id": sid}
                if turn_counter["n"] == 1:
                    # Step 1: inspect existing RAG deck
                    resp.json.return_value = {
                        "session_id": sid,
                        "message": {
                            "role": "assistant",
                            "content": f'Checking the deck now. [TATI_ACTION]{_json.dumps({"action": "tati_get_flashcard_deck", "deck_id": str(deck.id)})}[/TATI_ACTION]',
                        },
                    }
                elif turn_counter["n"] == 2:
                    # Step 2: update card 0 prompt & trigger Colab GPU regeneration (overwrite=True)
                    upd_payload = {
                        "action": "tati_update_flashcard_deck",
                        "deck_id": str(deck.id),
                        "regenerate_images": True,
                        "overwrite_images": True,
                        "card_updates": [
                            {
                                "index": 0,
                                "image_prompt": "Isometric 3D editorial illustration of glowing translucent glass document cards flowing into a luminous crystal prism, soft studio lighting, light minimalist background, no text, no letters",
                            }
                        ],
                    }
                    resp.json.return_value = {
                        "session_id": sid,
                        "message": {
                            "role": "assistant",
                            "content": f'Atualizei os prompts e coloquei as fotos na GPU! [TATI_ACTION]{_json.dumps(upd_payload)}[/TATI_ACTION]',
                        },
                    }
                else:
                    # Message 2: plain follow-up in the SAME session
                    resp.json.return_value = {
                        "session_id": sid,
                        "message": {"role": "assistant", "content": "Tudo certo na mesma sessão!"},
                    }
                return resp

            resp.status_code = 404
            resp.text = "Not found"
            return resp

        mock_client.post.side_effect = _fake_post

        with patch.dict(
            os.environ,
            {"HERMES_API_URL": "http://hermes.local:8642", "HERMES_API_KEY": "secret", "USE_CELERY": "true"},
        ), patch("shared.hermes_service.httpx.Client", return_value=mock_client), \
           patch("shared.colab_runner.ColabRunner.is_enabled", return_value=True), \
           patch("apps.activities.tasks.generate_module_flashcard_images_colab_task.delay") as mock_colab_delay:
            res1 = HermesAgentService.send_chat_message(
                self.programmer,
                "Melhore os prompts e regenere as imagens do baralho RAG System Fundamentals: Technical English",
            )
            self.assertTrue(res1["ok"])
            self.assertEqual(res1["active_session_id"], "api_persist_1")
            self.assertIn("Flashcard deck updated in Tati_AI", res1["reply"])
            mock_colab_delay.assert_called_once_with(str(deck.id), overwrite=True)

            # Verify DB was actually updated with the clean 3D editorial prompt and card 1 stayed intact
            deck.refresh_from_db()
            self.assertIn("Isometric 3D editorial illustration", deck.flashcards[0]["image_prompt"])
            self.assertEqual(deck.flashcards[1]["front"], "Chunking")

            # Send a 2nd message in default Dashboard chat -> MUST reuse api_persist_1!
            res2 = HermesAgentService.send_chat_message(self.programmer, "Agora liste os cards de novo")
            self.assertTrue(res2["ok"])
            self.assertEqual(res2["active_session_id"], "api_persist_1")

            # ONLY ONE session was created across Step 1 + Step 2 + Message 2!
            self.assertEqual(created_sessions, ["api_persist_1"])
            self.assertEqual(len(chat_post_urls), 3)
            self.assertTrue(all("/api/sessions/api_persist_1/chat" in u for u in chat_post_urls))

            # /new creates a fresh 2nd session and switches active_session_id
            res_new = HermesAgentService.send_chat_message(self.programmer, "/new Nova Tarefa")
            self.assertTrue(res_new["ok"])
            self.assertEqual(res_new["active_session_id"], "api_persist_2")
            self.assertEqual(
                StaffIntegrationsService.get_hermes_active_session_id(self.programmer),
                "api_persist_2",
            )

    def test_setup_tutorial_video_shared_and_notion_selected_pages_auto_subpages(self):
        from shared.hermes_tati_tools import HermesTatiToolExecutor
        from shared.notion_client import NotionClient

        # 1. Setup Tutorial Video: embed resolution + save/upload/read/delete shared across Programmer -> Teacher Tatiana
        yt = StaffIntegrationsService.resolve_setup_video_embed("https://youtu.be/dQw4w9WgXcQ")
        self.assertEqual(yt["player_type"], "iframe")
        self.assertEqual(yt["embed_url"], "https://www.youtube.com/embed/dQw4w9WgXcQ?rel=0")

        loom = StaffIntegrationsService.resolve_setup_video_embed("https://www.loom.com/share/abc123def456")
        self.assertEqual(loom["player_type"], "iframe")
        self.assertEqual(loom["embed_url"], "https://www.loom.com/embed/abc123def456")

        with tempfile.TemporaryDirectory() as tmp_media, override_settings(MEDIA_ROOT=tmp_media):
            # Upload local MP4 fallback (no Cloudinary)
            with patch("apps.activities.services.assets.CloudinaryService.configure"), \
                 patch("apps.activities.services.assets.CloudinaryService._configured", False):
                saved = StaffIntegrationsService.upload_setup_tutorial_video(
                    self.programmer,
                    file_bytes=b"\x00\x00\x00\x18ftypmp42fakevideo",
                    filename="guia_tatiana.mp4",
                    title="Tutorial Configuração Notion",
                    description="Passo a passo para Tatiana",
                )
            self.assertEqual(saved["player_type"], "video")
            self.assertTrue(saved["video_url"].startswith("/media/setup_videos/"))

            # Teacher Tatiana immediately receives Programmer's setup_video in get_public_config!
            t_cfg = StaffIntegrationsService.get_public_config(self.teacher)
            self.assertIsNotNone(t_cfg.get("setup_video"))
            self.assertEqual(t_cfg["setup_video"]["title"], "Tutorial Configuração Notion")

            # Delete clears it for both
            StaffIntegrationsService.delete_setup_tutorial_video(self.programmer)
            t_cfg_after = StaffIntegrationsService.get_public_config(self.teacher)
            self.assertIsNone(t_cfg_after.get("setup_video"))

        # 2. Notion Page Selection + Automatic Subpages Scope Enforcement
        items = [
            {"page_id": "aaaa1111-1111-1111-1111-111111111111", "title": "English Lessons Hub", "parent_id": ""},
            {
                "page_id": "aaaa2222-2222-2222-2222-222222222222",
                "title": "A2 Grammar Subpage",
                "parent_id": "aaaa1111-1111-1111-1111-111111111111",
            },
            {
                "page_id": "aaaa3333-3333-3333-3333-333333333333",
                "title": "Deep Nested Notes",
                "parent_id": "aaaa2222-2222-2222-2222-222222222222",
            },
            {"page_id": "bbbb1111-1111-1111-1111-111111111111", "title": "Personal Finance (Unselected)", "parent_id": ""},
        ]
        selected_roots = ["aaaa1111-1111-1111-1111-111111111111"]
        filtered = NotionClient.filter_items_by_selected_roots(items, selected_roots)
        allowed_titles = [it["title"] for it in filtered]
        self.assertIn("English Lessons Hub", allowed_titles)
        self.assertIn("A2 Grammar Subpage", allowed_titles)
        self.assertIn("Deep Nested Notes", allowed_titles)
        self.assertNotIn("Personal Finance (Unselected)", allowed_titles)

        # Tool executor blocks unselected page and allows automatic nested subpage
        notion_cfg = {"pages": [{"page_id": "aaaa1111-1111-1111-1111-111111111111", "title": "English Lessons Hub", "enabled": True}]}
        blocked = HermesTatiToolExecutor.execute(
            user=self.teacher,
            action_obj={"action": "notion_read_page", "page_id": "bbbb1111-1111-1111-1111-111111111111"},
            notion_token="ntn_fake",
            notion_cfg=notion_cfg,
            live_items=filtered,
        )
        self.assertFalse(blocked["ok"])
        self.assertIn("outside the pages selected", blocked["error"])

        with patch("shared.notion_client.NotionClient.read_page_content", return_value={"ok": True, "title": "Deep Nested Notes", "text": "Content"}) as mock_read:
            allowed_sub = HermesTatiToolExecutor.execute(
                user=self.teacher,
                action_obj={"action": "notion_read_page", "page_id": "aaaa3333-3333-3333-3333-333333333333"},
                notion_token="ntn_fake",
                notion_cfg=notion_cfg,
                live_items=filtered,
            )
            self.assertTrue(allowed_sub["ok"])
            mock_read.assert_called_once()

    def test_hermes_profile_401_falls_back_to_base_gateway_and_sync_writes_api_server_key(self):
        from unittest.mock import MagicMock

        # 1. sync_profile_to_hermes writes API_SERVER_KEY into profiles/<profile>/.env
        with tempfile.TemporaryDirectory() as tmp_hermes:
            with patch.dict(
                os.environ,
                {"HERMES_HOME_DIR": tmp_hermes, "HERMES_API_URL": "http://hermes.local:8642", "HERMES_API_KEY": "gw_secret_123"},
            ):
                sync_res = HermesAgentService.sync_profile_to_hermes(self.programmer)
                self.assertTrue(sync_res["ok"])
                env_file = os.path.join(tmp_hermes, "profiles", "programador", ".env")
                with open(env_file, "r", encoding="utf-8") as f:
                    env_txt = f.read()
                self.assertIn("API_SERVER_KEY=gw_secret_123", env_txt)

        # 2. If /p/programador/* rejects with HTTP 401 (no profile-scoped API_SERVER_KEY), fallback to base_url succeeds!
        mock_client = MagicMock()
        mock_client.__enter__.return_value = mock_client
        mock_client.__exit__.return_value = False

        def _fake_get(url, headers=None):
            r = MagicMock()
            if "/p/programador/" in url:
                r.status_code = 401
                r.text = '{"error":{"code":"gateway_auth_failed"}}'
                return r
            r.status_code = 200
            if url.endswith("/health/detailed"):
                r.json.return_value = {"status": "ok", "model": "gemini-3.1-flash-lite"}
            elif url.endswith("/api/sessions"):
                r.json.return_value = {"data": [{"id": "sess_1", "title": "Active Chat", "message_count": 2}]}
            elif url.endswith("/api/jobs"):
                r.json.return_value = {"jobs": []}
            return r

        mock_client.get.side_effect = _fake_get
        with patch.dict(
            os.environ,
            {"HERMES_API_URL": "http://hermes.local:8642", "HERMES_API_KEY": "gw_secret_123"},
        ), patch("shared.hermes_service.httpx.Client", return_value=mock_client):
            st = HermesAgentService.get_status(self.programmer, force_refresh=True)
            self.assertTrue(st["gateway_online"])
            self.assertEqual(st["gateway_status"], "online")
            self.assertEqual(len(st["sessions"]), 1)

    def test_hermes_multilevel_flashcard_deck_and_streaming_video_upload(self):
        import io
        from apps.activities.models import Module
        from apps.activities.services import FlashcardService
        from shared.hermes_tati_tools import HermesTatiToolExecutor, _parse_cefr_levels

        # 1. Multi-level parsing supports lists AND natural Portuguese/English strings
        self.assertEqual(_parse_cefr_levels(raw_level="A1, A2 e B1"), ("A1", ["A1", "A2", "B1"]))
        self.assertEqual(_parse_cefr_levels(raw_levels=["B1", "A1", "A2"]), ("A1", ["A1", "A2", "B1"]))

        with patch("shared.colab_runner.ColabRunner.is_enabled", return_value=False), \
             patch("shared.colab_runner.ColabRunner.is_available", return_value=False):
            res = HermesTatiToolExecutor.execute(
                user=self.programmer,
                action_obj={
                    "action": "tati_create_flashcard_deck",
                    "title": "RAG System for Student Support",
                    "level": "A1, A2 e B1",
                    "is_published": True,
                    "cards": [
                        {"front": "Chunking", "explanation": "Splitting large text into parts.", "distractors": ["Sorting", "Hiding", "Printing"]},
                        {"front": "Embedding", "explanation": "Numeric vector for text meaning.", "distractors": ["Picture", "Button", "Folder"]},
                    ],
                },
            )
        self.assertTrue(res["ok"])
        self.assertEqual(res["levels"], ["A1", "A2", "B1"])
        self.assertEqual(res["level"], "A1, A2, B1")

        mod = Module.objects.get(id=res["id"])
        self.assertEqual(mod.levels, ["A1", "A2", "B1"])

        # Visible to students across ALL 3 CEFR levels (A1, A2, B1) and NOT C1
        for lvl in ("A1", "A2", "B1"):
            titles = [d["title"] for d in FlashcardService.get_my_decks(lvl)]
            self.assertIn("RAG System for Student Support", titles)
        self.assertNotIn("RAG System for Student Support", [d["title"] for d in FlashcardService.get_my_decks("C1")])

        # 2. Cloudinary upload signature + streaming chunk video upload
        with patch.dict(
            os.environ,
            {"CLOUDINARY_CLOUD_NAME": "demo_cloud", "CLOUDINARY_API_KEY": "key123", "CLOUDINARY_API_SECRET": "sec456"},
        ):
            sig = StaffIntegrationsService.get_setup_video_upload_signature()
            self.assertTrue(sig["direct_upload"])
            self.assertEqual(sig["upload_url"], "https://api.cloudinary.com/v1_1/demo_cloud/video/upload")
            self.assertTrue(len(sig["signature"]) == 40)

        class _FakeUploadedFile:
            name = "tutorial_demo.mp4"

            def chunks(self, chunk_size=1024):
                yield b"\x00\x00\x00\x18ftypmp42"
                yield b"video_payload_chunk"

        with tempfile.TemporaryDirectory() as tmp_media, override_settings(MEDIA_ROOT=tmp_media), \
             patch.dict(os.environ, {"CLOUDINARY_CLOUD_NAME": "", "CLOUDINARY_API_KEY": "", "CLOUDINARY_API_SECRET": ""}):
            saved = StaffIntegrationsService.upload_setup_tutorial_video_streaming(
                self.programmer,
                uploaded_file=_FakeUploadedFile(),
                title="Guia Rápido",
                description="Passo a passo",
            )
            self.assertEqual(saved["player_type"], "video")
            self.assertTrue(saved["video_url"].startswith("/media/setup_videos/"))
            fname = os.path.basename(saved["video_url"])
            self.assertTrue(os.path.isfile(os.path.join(tmp_media, "setup_videos", fname)))

        # 3. Telegram -> Tati_AI bridge skill installation + authenticated endpoint check
        with tempfile.TemporaryDirectory() as tmp_hermes:
            with patch.dict(
                os.environ,
                {
                    "HERMES_HOME_DIR": tmp_hermes,
                    "HERMES_API_URL": "http://hermes.local:8642",
                    "HERMES_API_KEY": "bridge_secret_xyz",
                    "API_URL": "https://tati-ai-api.duckdns.org",
                },
            ):
                sync_res = HermesAgentService.sync_profile_to_hermes(self.programmer)
                self.assertTrue(sync_res["ok"])
                self.assertTrue(os.path.isfile(os.path.join(tmp_hermes, "profiles", "programador", "tati_bridge.py")))
                self.assertTrue(os.path.isfile(os.path.join(tmp_hermes, "profiles", "programador", "skills", "tati-ai", "SKILL.md")))
                self.assertTrue(os.path.isfile(os.path.join(tmp_hermes, "tati_bridge.py")))
                self.assertTrue(os.path.isfile(os.path.join(tmp_hermes, "skills", "tati-ai", "SKILL.md")))

                # Direct HTTP call to /dashboard/config/hermes/tool-bridge
                resp_unauth = self.client.post(
                    "/dashboard/config/hermes/tool-bridge",
                    data='{"action":"tati_list_flashcard_decks"}',
                    content_type="application/json",
                )
                self.assertEqual(resp_unauth.status_code, 401)

                resp_ok = self.client.post(
                    "/dashboard/config/hermes/tool-bridge",
                    data='{"profile":"programador","action":"tati_list_flashcard_decks","search":"RAG"}',
                    content_type="application/json",
                    HTTP_AUTHORIZATION="Bearer bridge_secret_xyz",
                )
                self.assertEqual(resp_ok.status_code, 200)
                body = resp_ok.json()
                self.assertTrue(body["ok"])
                self.assertEqual(body["decks"][0]["title"], "RAG System for Student Support")


class HermesExtendedToolsMcpSkillsInstinctTestCase(TestCase):
    def setUp(self):
        from django.core.cache import cache

        cache.clear()
        self.teacher = User.objects.create_user(
            username="tatiana_ext_test",
            email="tatiana_ext@test.com",
            password="Password123!",
            name="Teacher Tatiana",
            role=UserRole.PROFESSOR,
        )
        self.programmer = User.objects.create_user(
            username="prog_ext_test",
            email="prog_ext@test.com",
            password="Password123!",
            name="Caio Dev",
            role=UserRole.PROGRAMADOR,
        )
        self.student = User.objects.create_user(
            username="maria_perf_test",
            email="maria_perf@test.com",
            password="Password123!",
            name="Maria Eduarda",
            role=UserRole.STUDENT,
            level="A2",
            focus="Business & Travel",
            streak_count=6,
            total_xp=540,
        )

    def test_list_activities_and_topics_filtered_by_topic_and_level(self):
        from apps.activities.models import Module, ScrapedActivityContent
        from apps.chat.models import CEFRSimulation
        from shared.hermes_tati_tools import HermesTatiToolExecutor

        Module.objects.create(
            title="Past Simple Verbs Mastery",
            level="A2",
            levels=["A2", "B1"],
            flashcards=[{"front": "Went", "explanation": "Past tense of go"}],
            is_published=True,
        )
        CEFRSimulation.objects.create(
            topic="Job Interview Past Experience",
            level="B1",
            scenario="Discussing past work projects.",
            goal="Use past simple accurately.",
            is_published=False,
        )
        ScrapedActivityContent.objects.create(
            url="https://test-english.com/grammar-points/a2/past-simple-extra/",
            slug="past-simple-extra",
            title="Past Simple Irregular Verbs Drill",
            category="grammar",
            level="A2",
        )

        # 1. Filter by topic "past simple" and level A2
        res_act = HermesTatiToolExecutor.execute(
            user=self.teacher,
            action_obj={
                "action": "tati_list_activities",
                "level": "A2",
                "topic": "past simple",
            },
        )
        self.assertTrue(res_act["ok"])
        self.assertTrue(res_act["needs_followup"])
        self.assertGreaterEqual(res_act["total_matched"], 2)
        titles = [a["title"] for a in res_act["activities"]]
        self.assertTrue(any("Past Simple" in t for t in titles))

        # 2. Group topics by CEFR levels A1 and A2 (grammar only)
        res_topics = HermesTatiToolExecutor.execute(
            user=self.teacher,
            action_obj={
                "action": "tati_list_topics_by_level",
                "levels": ["A1", "A2"],
                "category": "grammar",
            },
        )
        self.assertTrue(res_topics["ok"])
        self.assertIn("A1", res_topics["by_level"])
        self.assertIn("A2", res_topics["by_level"])
        self.assertGreaterEqual(res_topics["by_level"]["A1"]["count"], 1)
        self.assertGreaterEqual(res_topics["by_level"]["A2"]["count"], 1)

        # 3. Slash commands /activities and /topics work cleanly
        cmd_act = HermesAgentService.send_chat_message(self.teacher, "/activities A2 grammar past")
        self.assertTrue(cmd_act["ok"])
        self.assertIn("Past Simple", cmd_act["reply"])

        cmd_top = HermesAgentService.send_chat_message(self.programmer, "/topics A1 A2 grammar")
        self.assertTrue(cmd_top["ok"])
        self.assertIn("A1", cmd_top["reply"])
        self.assertIn("A2", cmd_top["reply"])

    def test_student_360_performance_analysis_and_platform_overview(self):
        from shared.hermes_tati_tools import HermesTatiToolExecutor

        ActivitySubmission.objects.create(
            username=self.student.username,
            activity_type="grammar",
            score=55,
            status="completed",
            metadata={"title": "Past Simple Quiz"},
        )
        ActivitySubmission.objects.create(
            username=self.student.username,
            activity_type="vocabulary",
            score=95,
            status="completed",
            metadata={"title": "Travel Words"},
        )
        UserError.objects.create(
            username=self.student.username,
            incorrect_text="She don't like coffee",
            correct_text="She doesn't like coffee",
            category="grammar",
        )
        PronunciationHistory.objects.create(
            username=self.student.username,
            target_phrase="Three thoughtful thieves.",
            spoken_phrase="Tree toughtful tieves.",
            score=62.0,
            accuracy_score=60.0,
            fluency_score=65.0,
            feedback="Focus on voiced/voiceless 'th'.",
        )
        UserVocabulary.objects.create(
            username=self.student.username,
            word="itinerary",
            definition="a planned travel route",
            last_score=1,
        )

        res = HermesTatiToolExecutor.execute(
            user=self.teacher,
            action_obj={"action": "tati_analyze_student_performance", "username": "Maria Eduarda"},
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["student"]["username"], self.student.username)
        self.assertEqual(res["weakest_areas"][0], "grammar")
        self.assertEqual(res["strongest_areas"][0], "vocabulary")
        self.assertEqual(res["pronunciation"]["total_practices"], 1)
        self.assertEqual(res["vocabulary"]["struggling_words"][0]["word"], "itinerary")
        self.assertEqual(res["errors_by_category"][0]["category"], "grammar")

        # Slash commands /analyze and /overview
        ana_cmd = HermesAgentService.send_chat_message(self.teacher, f"/analyze {self.student.username}")
        self.assertTrue(ana_cmd["ok"])
        self.assertIn("Maria Eduarda", ana_cmd["reply"])
        self.assertIn("grammar", ana_cmd["reply"])

        ov_cmd = HermesAgentService.send_chat_message(self.programmer, "/overview")
        self.assertTrue(ov_cmd["ok"])
        self.assertIn("Global Platform Overview", ov_cmd["reply"])

    def test_mcp_server_jsonrpc_custom_skills_and_instinct_bridge(self):
        import json as _json
        from unittest.mock import MagicMock

        # Configure MCP servers, Custom Skill, Large Context & Instinct (with encrypted secret)
        cfg = StaffIntegrationsService.update_config(
            self.programmer,
            {
                "hermes": {
                    "context_mode": "large",
                    "max_context_turns": 30,
                    "enable_tati_mcp": True,
                    "mcp_servers": [
                        {
                            "name": "github",
                            "transport": "stdio",
                            "command": "npx",
                            "args": ["-y", "@modelcontextprotocol/server-github"],
                            "enabled": True,
                        },
                        {
                            "name": "custom_http",
                            "transport": "http",
                            "url": "https://mcp.example.com/mcp",
                            "enabled": True,
                        },
                    ],
                    "custom_skills": [
                        {
                            "name": "business-english-coach",
                            "description": "Prepare executive English lesson plans.",
                            "content": "# Business English\nAlways include roleplay emails and KPIs.",
                            "enabled": True,
                        }
                    ],
                    "instinct": {
                        "enabled": True,
                        "name": "Instinct",
                        "api_url": "https://instinct.example.com",
                        "protocol": "open_instinct",
                    },
                },
                "secrets": {"instinct_api_key": "mk_instinct_secret_token_9876"},
            },
        )
        self.assertEqual(cfg["hermes"]["context_mode"], "large")
        self.assertEqual(cfg["hermes"]["max_context_turns"], 30)
        self.assertEqual(len(cfg["hermes"]["mcp_servers"]), 2)
        self.assertEqual(len(cfg["hermes"]["custom_skills"]), 1)
        self.assertTrue(cfg["hermes"]["instinct"]["api_key_configured"])
        self.assertIn("••••", cfg["hermes"]["instinct"]["api_key_masked"])
        self.assertEqual(
            StaffIntegrationsService.get_decrypted_secret(self.programmer, "instinct_api_key"),
            "mk_instinct_secret_token_9876",
        )

        # Verify Hermes disk sync writes config.yaml (with mcp_servers + mcp toolset) & all 5 built-in + custom skills
        with tempfile.TemporaryDirectory() as tmp_hermes:
            with patch.dict(
                os.environ,
                {
                    "HERMES_HOME_DIR": tmp_hermes,
                    "HERMES_API_KEY": "mcp_secret_abc",
                    "API_URL": "https://tati-ai-api.duckdns.org",
                },
            ):
                sync_res = HermesAgentService.sync_profile_to_hermes(self.programmer)
                self.assertTrue(sync_res["ok"])
                cfg_yaml = os.path.join(tmp_hermes, "profiles", "programador", "config.yaml")
                import yaml

                with open(cfg_yaml, "r", encoding="utf-8") as f:
                    yaml_txt = f.read()
                parsed_cfg = yaml.safe_load(yaml_txt)
                self.assertEqual(
                    parsed_cfg["platform_toolsets"]["api_server"],
                    ["memory", "session_search", "cronjob", "web", "skills", "mcp"],
                )
                self.assertIn("mcp_servers:", yaml_txt)
                self.assertIn("tati_ai:", yaml_txt)
                self.assertIn("https://tati-ai-api.duckdns.org/dashboard/config/hermes/mcp", yaml_txt)
                self.assertIn("github:", yaml_txt)
                self.assertIn("custom_http:", yaml_txt)

                # Built-in & custom skills written to disk
                for sk_slug in (
                    "tati-ai",
                    "tati-activity-curator",
                    "tati-student-analyst",
                    "tati-content-creator",
                    "instinct-bridge",
                    "business-english-coach",
                ):
                    self.assertTrue(
                        os.path.isfile(os.path.join(tmp_hermes, "profiles", "programador", "skills", sk_slug, "SKILL.md")),
                        f"Expected SKILL.md for '{sk_slug}'",
                    )

                # Verify live JSON-RPC 2.0 MCP Server endpoint (/dashboard/config/hermes/mcp)
                r_unauth = self.client.post(
                    "/dashboard/config/hermes/mcp",
                    data=_json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize"}),
                    content_type="application/json",
                )
                self.assertEqual(r_unauth.status_code, 401)

                r_init = self.client.post(
                    "/dashboard/config/hermes/mcp",
                    data=_json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize"}),
                    content_type="application/json",
                    HTTP_AUTHORIZATION="Bearer mcp_secret_abc",
                    HTTP_X_HERMES_PROFILE="programador",
                )
                self.assertEqual(r_init.status_code, 200)
                self.assertEqual(r_init.json()["result"]["serverInfo"]["name"], "tati-ai-mcp")

                r_list = self.client.post(
                    "/dashboard/config/hermes/mcp",
                    data=_json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
                    content_type="application/json",
                    HTTP_AUTHORIZATION="Bearer mcp_secret_abc",
                    HTTP_X_HERMES_PROFILE="programador",
                )
                self.assertEqual(r_list.status_code, 200)
                tool_names = {t["name"] for t in r_list.json()["result"]["tools"]}
                self.assertIn("tati_list_activities", tool_names)
                self.assertIn("tati_list_topics_by_level", tool_names)
                self.assertIn("tati_analyze_student_performance", tool_names)
                self.assertIn("instinct_delegate", tool_names)

                r_call = self.client.post(
                    "/dashboard/config/hermes/mcp",
                    data=_json.dumps(
                        {
                            "jsonrpc": "2.0",
                            "id": 3,
                            "method": "tools/call",
                            "params": {
                                "name": "tati_list_topics_by_level",
                                "arguments": {"levels": ["A1"], "category": "grammar"},
                            },
                        }
                    ),
                    content_type="application/json",
                    HTTP_AUTHORIZATION="Bearer mcp_secret_abc",
                    HTTP_X_HERMES_PROFILE="programador",
                )
                self.assertEqual(r_call.status_code, 200)
                call_payload = _json.loads(r_call.json()["result"]["content"][0]["text"])
                self.assertTrue(call_payload["ok"])
                self.assertIn("A1", call_payload["by_level"])

        # Verify /instinct delegation via mocked HTTP response
        mock_client = MagicMock()
        mock_client.__enter__.return_value = mock_client
        mock_client.__exit__.return_value = False
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.headers = {"content-type": "application/json"}
        mock_resp.json.return_value = {"reply": "Instinct booked the study reminder and synced calendar!"}
        mock_client.post.return_value = mock_resp

        with patch("shared.hermes_extended_tools.httpx.Client", return_value=mock_client):
            inst_cmd = HermesAgentService.send_chat_message(self.programmer, "/instinct Check my calendar for Friday")
            self.assertTrue(inst_cmd["ok"])
            self.assertIn("Instinct booked the study reminder", inst_cmd["reply"])

        mcps_cmd = HermesAgentService.send_chat_message(self.programmer, "/mcps")
        self.assertTrue(mcps_cmd["ok"])
        self.assertIn("github", mcps_cmd["reply"])
        self.assertIn("/dashboard/config/hermes/mcp", mcps_cmd["reply"])

        sk_cmd = HermesAgentService.send_chat_message(self.programmer, "/skills")
        self.assertTrue(sk_cmd["ok"])
        self.assertIn("business-english-coach", sk_cmd["reply"])
        self.assertIn("tati-student-analyst", sk_cmd["reply"])

    def test_multi_agent_plugins_mcps_skills_runtime_and_target_isolation(self):
        import json as _json
        from unittest.mock import MagicMock

        from apps.chat.services import get_tati_system_prompt
        from shared.hermes_tati_tools import HermesTatiToolExecutor

        with tempfile.TemporaryDirectory() as tmp_hermes, patch.dict(
            os.environ,
            {
                "HERMES_HOME_DIR": tmp_hermes,
                "HERMES_API_KEY": "multi_agent_key_123",
                "API_URL": "https://tati-ai-api.duckdns.org",
            },
        ):
            # 1. Add custom MCP via tati_manage_mcp targeting both Hermes & Instinct
            mcp_res = HermesTatiToolExecutor.execute(
                user=self.teacher,
                action_obj={
                    "action": "tati_manage_mcp",
                    "operation": "upsert",
                    "name": "playwright_browser",
                    "transport": "stdio",
                    "command": "npx",
                    "args": ["-y", "@playwright/mcp@latest"],
                    "env": {"HEADLESS": "true"},
                    "target_agents": ["hermes", "instinct"],
                    "enabled": True,
                },
            )
            self.assertTrue(mcp_res["ok"])
            self.assertEqual(mcp_res["target_agents"], ["hermes", "instinct"])

            # 2. Add custom Skills targeting specific agents:
            #    - 'pronunciation-coach-skill' -> teacher_tati + instinct
            #    - 'hermes-only-ops' -> hermes only
            sk_tati = HermesTatiToolExecutor.execute(
                user=self.teacher,
                action_obj={
                    "action": "tati_manage_skill",
                    "operation": "upsert",
                    "name": "pronunciation-coach-skill",
                    "description": "Phonetic coaching hints for Brazilian learners.",
                    "content": "Always contrast voiced TH vs D sounds gently when relevant.",
                    "target_agents": ["teacher_tati", "instinct"],
                },
            )
            self.assertTrue(sk_tati["ok"])

            sk_hermes = HermesTatiToolExecutor.execute(
                user=self.teacher,
                action_obj={
                    "action": "tati_manage_skill",
                    "operation": "upsert",
                    "name": "hermes-only-ops",
                    "description": "Internal Hermes admin skill.",
                    "content": "HERMES_SECRET_INTERNAL_RULE_XYZ",
                    "target_agents": ["hermes"],
                },
            )
            self.assertTrue(sk_hermes["ok"])

            # 3. Add Plugins of multiple types via tati_manage_plugin:
            #    a) http_tool -> hermes
            plg_http = HermesTatiToolExecutor.execute(
                user=self.teacher,
                action_obj={
                    "action": "tati_manage_plugin",
                    "operation": "upsert",
                    "name": "dictionary-lookup",
                    "plugin_type": "http_tool",
                    "description": "Fetch phonetic definitions from external dictionary API.",
                    "endpoint_url": "https://api.dictionary.example.com/v1/define",
                    "method": "POST",
                    "headers": {"X-Api-Client": "tati-ai"},
                    "instructions": "Pass {\"word\": \"...\"} in payload.",
                    "target_agents": ["hermes"],
                },
            )
            self.assertTrue(plg_http["ok"])

            #    b) prompt_extension -> teacher_tati + instinct
            plg_prompt = HermesTatiToolExecutor.execute(
                user=self.teacher,
                action_obj={
                    "action": "tati_manage_plugin",
                    "operation": "upsert",
                    "name": "exam-prep-booster",
                    "plugin_type": "prompt_extension",
                    "description": "Highlight Cambridge B1 key phrases.",
                    "instructions": "Encourage students to use linking words like however and although.",
                    "target_agents": ["teacher_tati", "instinct"],
                },
            )
            self.assertTrue(plg_prompt["ok"])

            #    c) hermes_package -> hermes
            plg_pkg = HermesTatiToolExecutor.execute(
                user=self.teacher,
                action_obj={
                    "action": "tati_manage_plugin",
                    "operation": "upsert",
                    "name": "anki-exporter",
                    "plugin_type": "hermes_package",
                    "description": "Export decks to Anki.",
                    "package_ref": "hermes-plugin-anki",
                    "config_json": {"deck_prefix": "TatiAI"},
                    "target_agents": ["hermes"],
                },
            )
            self.assertTrue(plg_pkg["ok"])

            # 4. Verify Teacher Tati AI runtime prompt receives ONLY teacher_tati skills & prompt_extension plugins
            tati_prompt = get_tati_system_prompt(self.student)
            self.assertIn("pronunciation-coach-skill", tati_prompt)
            self.assertIn("Always contrast voiced TH vs D sounds gently", tati_prompt)
            self.assertIn("exam-prep-booster", tati_prompt)
            self.assertIn("Encourage students to use linking words", tati_prompt)
            self.assertNotIn("HERMES_SECRET_INTERNAL_RULE_XYZ", tati_prompt)

            # 5. Verify Hermes disk sync writes plugins in config.yaml, plugin.json, plugin SKILL wrapper & instinct_extensions.json
            profile_dir = os.path.join(tmp_hermes, "profiles", "tatiana")
            import yaml

            with open(os.path.join(profile_dir, "config.yaml"), "r", encoding="utf-8") as f:
                yaml_txt = f.read()
            parsed_cfg = yaml.safe_load(yaml_txt)
            self.assertIn("playwright_browser", parsed_cfg["mcp_servers"])
            self.assertEqual(
                parsed_cfg["plugins"],
                [{"name": "anki-exporter", "package": "hermes-plugin-anki", "enabled": True}],
            )

            self.assertTrue(os.path.isfile(os.path.join(profile_dir, "plugins", "dictionary-lookup", "plugin.json")))
            self.assertTrue(os.path.isfile(os.path.join(profile_dir, "skills", "plugin-dictionary-lookup", "SKILL.md")))
            self.assertTrue(os.path.isfile(os.path.join(profile_dir, "skills", "hermes-only-ops", "SKILL.md")))
            self.assertFalse(os.path.isfile(os.path.join(profile_dir, "skills", "pronunciation-coach-skill", "SKILL.md")))

            with open(os.path.join(profile_dir, "instinct_extensions.json"), "r", encoding="utf-8") as f:
                inst_manifest = _json.load(f)
            self.assertIn("tati-ai", inst_manifest["mcpServers"])
            self.assertIn("playwright_browser", inst_manifest["mcpServers"])
            self.assertEqual([s["name"] for s in inst_manifest["skills"]], ["pronunciation-coach-skill"])
            self.assertEqual([p["name"] for p in inst_manifest["plugins"]], ["exam-prep-booster"])

            # 6. Verify tati_run_plugin executes HTTP Tool plugin cleanly with custom headers & payload
            mock_client = MagicMock()
            mock_client.__enter__.return_value = mock_client
            mock_client.__exit__.return_value = False
            mock_resp = MagicMock()
            mock_resp.status_code = 200
            mock_resp.headers = {"content-type": "application/json"}
            mock_resp.json.return_value = {"word": "resilient", "phonetic": "/rɪˈzɪl.jənt/"}
            mock_client.request.return_value = mock_resp

            with patch("shared.hermes_extended_tools.httpx.Client", return_value=mock_client):
                run_res = HermesTatiToolExecutor.execute(
                    user=self.teacher,
                    action_obj={
                        "action": "tati_run_plugin",
                        "name": "dictionary-lookup",
                        "payload": {"word": "resilient"},
                    },
                )
            self.assertTrue(run_res["ok"])
            self.assertEqual(run_res["response"]["phonetic"], "/rɪˈzɪl.jənt/")
            call_args = mock_client.request.call_args
            self.assertEqual(call_args.args[0], "POST")
            self.assertEqual(call_args.args[1], "https://api.dictionary.example.com/v1/define")
            self.assertEqual(call_args.kwargs["headers"]["X-Api-Client"], "tati-ai")
            self.assertEqual(call_args.kwargs["json"], {"word": "resilient"})

            # 7. Verify instinct_delegate automatically prepends instinct-targeted skill & prompt_extension plugin
            StaffIntegrationsService.update_config(
                self.teacher,
                {"hermes": {"instinct": {"enabled": True, "api_url": "https://instinct.test", "protocol": "open_instinct"}}},
            )
            mock_inst_resp = MagicMock()
            mock_inst_resp.status_code = 200
            mock_inst_resp.headers = {"content-type": "application/json"}
            mock_inst_resp.json.return_value = {"reply": "Done with TH coaching and linking words!"}
            mock_client.post.return_value = mock_inst_resp

            with patch("shared.hermes_extended_tools.httpx.Client", return_value=mock_client):
                del_res = HermesTatiToolExecutor.execute(
                    user=self.teacher,
                    action_obj={"action": "instinct_delegate", "task": "Draft a pronunciation exercise"},
                )
            self.assertTrue(del_res["ok"])
            sent_msg = mock_client.post.call_args.kwargs["json"]["message"]
            self.assertIn("[Skill: pronunciation-coach-skill]", sent_msg)
            self.assertIn("[Plugin: exam-prep-booster]", sent_msg)
            self.assertNotIn("HERMES_SECRET_INTERNAL_RULE_XYZ", sent_msg)

            # 8. Verify /plugins slash command & deletion cleanup
            plg_cmd = HermesAgentService.send_chat_message(self.teacher, "/plugins")
            self.assertTrue(plg_cmd["ok"])
            self.assertIn("dictionary-lookup", plg_cmd["reply"])
            self.assertIn("exam-prep-booster", plg_cmd["reply"])
            self.assertIn("anki-exporter", plg_cmd["reply"])

            del_plg = HermesTatiToolExecutor.execute(
                user=self.teacher,
                action_obj={"action": "tati_manage_plugin", "operation": "delete", "name": "anki-exporter"},
            )
            self.assertTrue(del_plg["ok"])
            del_mcp = HermesTatiToolExecutor.execute(
                user=self.teacher,
                action_obj={"action": "tati_manage_mcp", "operation": "delete", "name": "playwright_browser"},
            )
            self.assertTrue(del_mcp["ok"])
