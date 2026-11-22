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
        from apps.users.learning_trails import LearningTrailService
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
        with patch("apps.users.learning_trails.notify_teacher"), \
             patch("apps.users.learning_trails.notify_user"):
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
