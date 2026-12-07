import os
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.core.cache import cache
from django.test import TestCase
from ninja.errors import HttpError

from apps.activities.exams.admin_review import AdminExamReviewService
from apps.activities.models import (
    ActivitySubmission,
    Flashcard,
    PremiumContent,
    TrimestralExam,
)
from apps.activities.services.feedback import StudentFeedbackService
from apps.activities.services.flashcards import FlashcardService
from apps.activities.services.hub import HubService
from apps.activities.services.media_content import ExternalContentService
from apps.activities.services.ranking import RankingService
from apps.activities.services.submissions import SubmissionService
from apps.authentication.models import User, UserRole
from apps.authentication.security import hash_password
from apps.chat.leveling.evaluator import calculate_best_level
from apps.chat.services.audio import clean_tts_text
from apps.notifications.models import Notification
from apps.notifications.services.scheduler_service import NotificationSchedulerService
from apps.users.services.core import GoalService, StreakService
from apps.users.services.learning_trails import LearningTrailService
from shared.ai_cache import AICache


class Sprint2LogicAndCrashesTestCase(TestCase):
    def setUp(self):
        cache.clear()
        AICache.clear()
        self.student = User.objects.create(
            username="s2_student",
            name="Sprint Two Student",
            email="s2_student@example.test",
            password=hash_password("StrongPass123!"),
            role=UserRole.STUDENT,
            level="B1",
            xp_data={"xp": 0, "monthly_xp": {}},
            streak_data={},
            profile={},
        )
        self.teacher = User.objects.create(
            username="s2_teacher",
            name="Sprint Two Teacher",
            email="s2_teacher@example.test",
            password=hash_password("StrongPass123!"),
            role=UserRole.PROFESSOR,
            level="C2",
            profile={},
        )

    def test_external_content_data_dir_points_to_real_activities_data(self):
        self.assertTrue(
            os.path.isdir(ExternalContentService.DATA_DIR),
            f"DATA_DIR inválido: {ExternalContentService.DATA_DIR}",
        )

    def test_calculate_best_level_uses_progressive_accuracy_not_raw_counts(self):
        # 5 questões: 2 A1, 1 A2, 1 B1, 1 B2 — 100% de acerto DEVE ser B2 (não A1!)
        perfect_scores = {
            "A1": {"correct": 2, "total": 2},
            "A2": {"correct": 1, "total": 1},
            "B1": {"correct": 1, "total": 1},
            "B2": {"correct": 1, "total": 1},
        }
        self.assertEqual(calculate_best_level(perfect_scores), "B2")

        # Acertar só B2 tendo zerado A1 não deve pular para B2
        lucky_b2 = {
            "A1": {"correct": 0, "total": 2},
            "A2": {"correct": 0, "total": 1},
            "B1": {"correct": 0, "total": 1},
            "B2": {"correct": 1, "total": 1},
        }
        self.assertEqual(calculate_best_level(lucky_b2), "A1")

    def test_ranking_sums_all_monthly_submissions_and_respects_brt_month_boundary(self):
        # 2026-11-30 22:00 BRT == 2026-12-01 01:00 UTC (deve contar em Novembro, NÃO Dezembro)
        nov_boundary_utc = datetime(2026, 12, 1, 1, 0, 0, tzinfo=timezone.utc)
        nov_mid_utc = datetime(2026, 11, 15, 15, 0, 0, tzinfo=timezone.utc)

        s1 = ActivitySubmission.objects.create(
            username=self.student.username,
            activity_type="grammar",
            score=100,
            status="completed",
            metadata={"points_awarded": 25},
        )
        s2 = ActivitySubmission.objects.create(
            username=self.student.username,
            activity_type="reading",
            score=100,
            status="completed",
            metadata={"points_awarded": 25},
        )
        ActivitySubmission.objects.filter(id=s1.id).update(created_at=nov_mid_utc)
        ActivitySubmission.objects.filter(id=s2.id).update(created_at=nov_boundary_utc)

        nov_scores = RankingService._activity_scores(year=2026, month=11)
        dec_scores = RankingService._activity_scores(year=2026, month=12)

        self.assertEqual(nov_scores.get(self.student.username), 50)
        self.assertEqual(dec_scores.get(self.student.username, 0), 0)

    def test_learning_trail_exam_isolated_per_phase_and_blocks_locked_toggle(self):
        exam_p1 = TrimestralExam.objects.create(
            id=uuid.uuid4(),
            username=self.student.username,
            level="B1",
            status="completed",
            score=90,
            passed=True,
            completed_at=datetime.now(timezone.utc),
            feedback={"review_meta": {"phase_id": "phase_1"}},
        )
        self.student.weekly_plan = {
            "learning_trail": {
                "is_unlocked_for_student": False,
                "phases": [
                    {
                        "id": "phase_1",
                        "title": "Phase 1",
                        "steps": [{"id": "s1", "title": "Step 1", "status": "completed"}],
                        "boss_fight": {"exam_id": str(exam_p1.id), "min_score": 7.0},
                    },
                    {
                        "id": "phase_2",
                        "title": "Phase 2",
                        "steps": [{"id": "s2", "title": "Step 2", "status": "pending"}],
                        "boss_fight": {"exam_id": None, "min_score": 7.0},
                    },
                ],
            }
        }
        self.student.save(update_fields=["weekly_plan"])

        trail = LearningTrailService.get_student_trail(self.student)
        self.assertEqual(trail["phases"][0]["status"], "completed")
        self.assertNotEqual(trail["phases"][1]["status"], "completed")

        # Aluno não pode alternar passo enquanto trilha estiver bloqueada
        with self.assertRaises(ValueError):
            LearningTrailService.toggle_step(
                user=self.student,
                student_username=self.student.username,
                phase_id="phase_2",
                step_id="s2",
                status="completed",
            )

    def test_teacher_grade_exam_uses_level_threshold_and_only_updates_matching_submission(self):
        exam1 = TrimestralExam.objects.create(
            id=uuid.uuid4(),
            username=self.student.username,
            level="B1",
            status="completed",
            score=50,
            passed=False,
        )
        exam2 = TrimestralExam.objects.create(
            id=uuid.uuid4(),
            username=self.student.username,
            level="B1",
            status="completed",
            score=85,
            passed=True,
        )
        sub1 = ActivitySubmission.objects.create(
            username=self.student.username,
            activity_type="trimestral_exam",
            score=50,
            status="completed",
            metadata={"exam_id": str(exam1.id)},
        )
        sub2 = ActivitySubmission.objects.create(
            username=self.student.username,
            activity_type="trimestral_exam",
            score=85,
            status="completed",
            metadata={"exam_id": str(exam2.id)},
        )

        # Para nível B1, nota 65 deve ser APROVADO (threshold 60) e NÃO deve alterar sub2!
        AdminExamReviewService.teacher_grade_exam(
            exam_id=str(exam1.id),
            teacher_score=65,
            teacher_username=self.teacher.username,
        )
        exam1.refresh_from_db()
        sub1.refresh_from_db()
        sub2.refresh_from_db()
        self.assertTrue(exam1.passed)
        self.assertEqual(sub1.score, 65)
        self.assertEqual(sub2.score, 85)

    def test_hub_paywall_enforces_buyer_and_student_prices_when_base_price_is_zero(self):
        item = PremiumContent.objects.create(
            title="Paid Workbook",
            description="Workbook",
            price=0.0,
            price_students=19.90,
            price_buyers=39.90,
            is_active=True,
        )
        with self.assertRaises(HttpError) as ctx_anon:
            HubService.get_content_access(None, str(item.id))
        self.assertEqual(ctx_anon.exception.status_code, 403)

        with self.assertRaises(HttpError) as ctx_student:
            HubService.get_content_access(self.student, str(item.id))
        self.assertEqual(ctx_student.exception.status_code, 403)

    def test_flashcards_draft_blocked_for_non_staff(self):
        Flashcard.objects.create(
            level="A1",
            topic="Secret Draft",
            front="Apple",
            back="Maçã",
            is_published=False,
        )
        with self.assertRaises(HttpError) as ctx:
            FlashcardService.get_deck_details("cefr_fc_A1_secret_draft__draft", allow_draft=False)
        self.assertEqual(ctx.exception.status_code, 403)

        staff_deck = FlashcardService.get_deck_details(
            "cefr_fc_A1_secret_draft__draft", allow_draft=True
        )
        self.assertEqual(staff_deck["card_count"], 1)

    def test_streak_preserved_when_traveling_west_across_timezones(self):
        tomorrow_str = (datetime.now(ZoneInfo("America/Sao_Paulo")).date() + timedelta(days=1)).isoformat()
        self.student.streak_data = {
            "current_streak": 12,
            "longest_streak": 12,
            "last_study_date": tomorrow_str,
            "study_dates": [tomorrow_str],
        }
        self.student.save(update_fields=["streak_data"])

        res = StreakService.record_activity(self.student, "America/Sao_Paulo")
        self.assertEqual(res.current_streak, 12)
        self.student.refresh_from_db()
        self.assertEqual(self.student.streak_data["current_streak"], 12)

    def test_submission_prevents_xp_farming_and_empty_identifier_deletion(self):
        other_sub = ActivitySubmission.objects.create(
            username=self.student.username,
            activity_type="reading",
            score=100,
            status="completed",
            metadata={"slug": "", "activity_id": "keep_me"},
        )

        # Identificador vazio não deve apagar submissão de outra atividade
        SubmissionService.submit_activity(
            self.student,
            {"activity_id": "", "activity_type": "grammar", "score": 0, "status": "pending"},
        )
        self.assertTrue(ActivitySubmission.objects.filter(id=other_sub.id).exists())

        # Completa em 1x (+25 XP)
        with patch.object(GoalService, "is_weekly_goal_completed", return_value=False):
            r1 = SubmissionService.submit_activity(
                self.student,
                {"activity_id": "act_farm_1", "activity_type": "grammar", "score": 100},
            )
            self.assertEqual(r1["xp_earned"], 25)

        # Reverte para pendente (-25 XP)
        r_rev = SubmissionService.submit_activity(
            self.student,
            {"activity_id": "act_farm_1", "activity_type": "grammar", "score": 0, "status": "pending"},
        )
        self.assertEqual(r_rev["xp_earned"], -25)

        # Remarca com meta semanal concluída (2x): anti-farm limita ao valor original (25, não 50!)
        with patch.object(GoalService, "is_weekly_goal_completed", return_value=True):
            r2 = SubmissionService.submit_activity(
                self.student,
                {"activity_id": "act_farm_1", "activity_type": "grammar", "score": 100},
            )
            self.assertEqual(r2["xp_earned"], 25)

    def test_inactivity_skips_new_student_and_daily_streak_job_continues_for_remaining_students(self):
        # Aluno recém-criado sem last_study_date NÃO deve receber nudge de inatividade
        self.student.created_at = datetime.now(timezone.utc)
        self.student.save(update_fields=["created_at"])

        with patch.object(
            NotificationSchedulerService, "send_inactivity_nudge_to_user"
        ) as mock_nudge:
            NotificationSchedulerService.send_inactivity_nudges_to_all_inactive_students()
            mock_nudge.assert_not_called()

        # Se 1 aluno já recebeu lembrete de streak hoje, o 2º aluno elegível AINDA recebe!
        yesterday_str = (datetime.now(ZoneInfo("America/Sao_Paulo")).date() - timedelta(days=1)).isoformat()
        second_student = User.objects.create(
            username="s2_student_two",
            name="Second Student",
            email="s2_two@example.test",
            password=hash_password("StrongPass123!"),
            role=UserRole.STUDENT,
            level="A2",
            streak_data={"current_streak": 3, "last_study_date": yesterday_str},
            profile={},
        )
        self.student.streak_data = {"current_streak": 5, "last_study_date": yesterday_str}
        self.student.save(update_fields=["streak_data"])

        Notification.objects.create(
            username=self.student.username,
            category="streaks",
            title="Keep Your Study Streak Alive",
            body="Already sent to student 1",
        )
        with (
            patch("apps.notifications.services.scheduler_service.BrevoEmailService.send_email_detailed", return_value={"success": True}),
            patch("apps.notifications.services.scheduler_service.NotificationDispatcher.send_push_to_user", return_value={"ok": True}),
        ):
            res = NotificationSchedulerService.run_daily_streak_job()
        self.assertEqual(res.get("sent"), 1)
        self.assertTrue(
            Notification.objects.filter(
                username=second_student.username, category="streaks"
            ).exists()
        )

    def test_clean_tts_text_preserves_normal_text_between_braces(self):
        txt = 'Hello {friend}, nice to meet {you}! {"reply": "hidden"}'
        cleaned = clean_tts_text(txt)
        self.assertIn("Hello friend, nice to meet you!", cleaned)
        self.assertNotIn("hidden", cleaned)

    def test_ai_cache_and_feedback_service_work_without_crashes(self):
        from apps.activities.models import StudentFeedback

        AICache.set_llm_response("sprint2-key", "cached-answer", ttl=60)
        self.assertEqual(AICache.get_llm_response("sprint2-key"), "cached-answer")

        fb = StudentFeedbackService.create_feedback(
            self.student.username,
            {"area": "grammar", "rating": 5, "comment": "Great lesson!"},
        )
        self.assertTrue(fb["success"])
        saved_fb = StudentFeedback.objects.get(id=fb["id"])
        self.assertEqual(saved_fb.student_name, "Sprint Two Student")
        self.assertEqual(saved_fb.cefr_level, "B1")

    def test_cefr_activity_visibility_by_level_and_submission_completion(self):
        import json
        import uuid
        from django.core.cache import cache
        from apps.authentication.security import create_access_token
        from apps.activities.models import Flashcard
        from apps.chat.models import CEFRSimulation

        Flashcard.objects.create(
            id=uuid.uuid4(),
            level="A2",
            topic="Daily Routine",
            front="wake up",
            back="acordar",
            is_published=True,
        )
        Flashcard.objects.create(
            id=uuid.uuid4(),
            level="C1",
            topic="Executive Rhetoric",
            front="leverage",
            back="alavancar",
            is_published=True,
        )
        sim_b1 = CEFRSimulation.objects.create(
            id=uuid.uuid4(),
            level="B1",
            topic="Hotel Complaint",
            scenario="Resolve a room issue.",
            roles={"student": "Guest", "ai": "Receptionist"},
            goal="Get a new room",
            is_published=True,
        )
        sim_c1 = CEFRSimulation.objects.create(
            id=uuid.uuid4(),
            level="C1",
            topic="Board Merger",
            scenario="Negotiate a corporate merger.",
            roles={"student": "CFO", "ai": "Board Chair"},
            goal="Approve terms",
            is_published=True,
        )
        cache.set(
            "public_games_list_v1",
            [
                {
                    "id": str(uuid.uuid4()),
                    "title": "A2 WordWall",
                    "description": "Student level game",
                    "wordwall_url": "https://wordwall.net/resource/111111",
                    "levels": ["A2"],
                },
                {
                    "id": str(uuid.uuid4()),
                    "title": "C2 WordWall",
                    "description": "High level game",
                    "wordwall_url": "https://wordwall.net/resource/999999",
                    "levels": ["C2"],
                },
            ],
            timeout=300,
        )
        cache.set(
            "public_news_list_v1",
            [
                {
                    "id": str(uuid.uuid4()),
                    "title": "B1 News",
                    "url": "https://example.com/news-b1",
                    "description": "Student level news",
                    "levels": ["B1"],
                    "thumbnail_url": None,
                },
                {
                    "id": str(uuid.uuid4()),
                    "title": "C1 News",
                    "url": "https://example.com/news-c1",
                    "description": "Advanced news",
                    "levels": ["C1"],
                    "thumbnail_url": None,
                },
            ],
            timeout=300,
        )

        # self.student tem level="B1": vê até B1 (A1, A2, B1), nunca B2/C1/C2
        b1_headers = {
            "HTTP_AUTHORIZATION": f"Bearer {create_access_token({'sub': self.student.username, 'role': 'student'})}"
        }
        teacher = User.objects.create(
            username="cefr_admin_teacher",
            name="Teacher Admin",
            email="cefr_teacher@example.test",
            password=hash_password("StrongPass123!"),
            role=UserRole.PROFESSOR,
            level="B1",
        )
        admin_headers = {
            "HTTP_AUTHORIZATION": f"Bearer {create_access_token({'sub': teacher.username, 'role': teacher.role})}"
        }

        # Test English catalog com level=all para aluno B1 vs Admin
        te_student = self.client.get("/api/v1/activities/test-english/content?level=all&category=grammar", **b1_headers)
        self.assertEqual(te_student.status_code, 200)
        student_lvls = {it.get("level") for it in te_student.json().get("items", [])}
        self.assertTrue(student_lvls.issubset({"A1", "A2", "B1"}))

        te_student_c1 = self.client.get("/api/v1/activities/test-english/content?level=C1&category=grammar", **b1_headers)
        self.assertEqual(te_student_c1.status_code, 200)
        self.assertEqual(te_student_c1.json().get("items", []), [])

        te_admin = self.client.get("/api/v1/activities/test-english/content?level=all&category=grammar", **admin_headers)
        self.assertEqual(te_admin.status_code, 200)
        admin_lvls = {it.get("level") for it in te_admin.json().get("items", [])}
        self.assertIn("C1", admin_lvls)

        # Flashcards: aluno B1 vê A2, não vê C1 e recebe 403 se tentar acessar deck C1 direto
        fc_student = self.client.get("/api/v1/activities/modules?level=all", **b1_headers).json()
        self.assertTrue(any(d.get("level") == "A2" for d in fc_student))
        self.assertFalse(any(d.get("level") == "C1" for d in fc_student))
        self.assertEqual(
            self.client.get("/api/v1/activities/flashcards/cefr_fc_c1_executive_rhetoric", **b1_headers).status_code,
            403,
        )
        self.assertEqual(
            self.client.get("/api/v1/activities/flashcards/cefr_fc_c1_executive_rhetoric", **admin_headers).status_code,
            200,
        )

        # Games & News
        games_student = self.client.get("/api/v1/activities/games", **b1_headers).json()
        self.assertTrue(any(g.get("title") == "A2 WordWall" for g in games_student))
        self.assertFalse(any(g.get("title") == "C2 WordWall" for g in games_student))
        games_admin = self.client.get("/api/v1/activities/games", **admin_headers).json()
        self.assertTrue(any(g.get("title") == "C2 WordWall" for g in games_admin))

        news_student = self.client.get("/api/v1/activities/news", **b1_headers).json()
        self.assertTrue(any(n.get("title") == "B1 News" for n in news_student))
        self.assertFalse(any(n.get("title") == "C1 News" for n in news_student))
        news_admin = self.client.get("/api/v1/activities/news", **admin_headers).json()
        self.assertTrue(any(n.get("title") == "C1 News" for n in news_admin))

        # Simulations: aluno B1 vê B1 e recebe 403 ao abrir/iniciar C1
        with patch("apps.chat.services.simulations.SimulationScenario.objects") as mock_sim_qs:
            mock_sim_qs.filter.return_value = []
            sims_student = self.client.get("/api/v1/simulation/scenarios?level=all", **b1_headers).json()
            self.assertTrue(any(s["id"] == f"cefr_sim_{sim_b1.id}" for s in sims_student))
            self.assertFalse(any(s["id"] == f"cefr_sim_{sim_c1.id}" for s in sims_student))
            self.assertEqual(
                self.client.get(f"/api/v1/simulation/scenarios/cefr_sim_{sim_c1.id}", **b1_headers).status_code,
                403,
            )
            self.assertEqual(
                self.client.get(f"/api/v1/simulation/scenarios/cefr_sim_{sim_c1.id}", **admin_headers).status_code,
                200,
            )

        # Conclusão de atividade via HTTP retorna xp_earned + status='completed' e persiste imediatamente
        sub_res = self.client.post(
            "/api/v1/activities/submissions",
            data=json.dumps({
                "activity_id": "https://test-english.com/grammar-points/b1/sample-test/",
                "activity_type": "grammar",
                "score": 100,
                "status": "completed",
                "metadata": {
                    "url": "https://test-english.com/grammar-points/b1/sample-test/",
                    "title": "Sample B1 Grammar",
                    "status": "completed",
                    "category": "grammar",
                },
            }),
            content_type="application/json",
            **b1_headers,
        )
        self.assertEqual(sub_res.status_code, 200)
        sub_data = sub_res.json()
        self.assertTrue(sub_data["success"])
        self.assertEqual(sub_data["status"], "completed")
        self.assertGreaterEqual(sub_data["xp_earned"], 25)

    def test_universal_all_and_six_cefr_levels_visible_to_a1_student(self):
        from types import SimpleNamespace
        from apps.authentication.security import create_access_token
        from apps.activities.models import Module

        a1_student = User.objects.create(
            username="cefr_a1_universal",
            name="A1 Universal",
            email="a1_universal@example.test",
            password=hash_password("StrongPass123!"),
            role=UserRole.STUDENT,
            level="A1",
        )
        a1_headers = {
            "HTTP_AUTHORIZATION": f"Bearer {create_access_token({'sub': a1_student.username, 'role': 'student'})}"
        }

        all_six = ["A1", "A2", "B1", "B2", "C1", "C2"]

        mod_all_mixed = Module.objects.create(
            id=uuid.uuid4(),
            title="Universal Mixed Module",
            description="Marked ALL and B2",
            level="B2",
            levels=["ALL", "B2"],
            is_published=True,
            flashcards=[{"front": "hi", "explanation": "hello"}],
        )
        mod_six = Module.objects.create(
            id=uuid.uuid4(),
            title="Full CEFR Module",
            description="All 6 CEFR levels",
            level="C2",
            levels=all_six,
            is_published=True,
            flashcards=[{"front": "bye", "explanation": "goodbye"}],
        )
        mod_c1 = Module.objects.create(
            id=uuid.uuid4(),
            title="Only C1 Module",
            description="Restricted C1",
            level="C1",
            levels=["C1"],
            is_published=True,
            flashcards=[{"front": "nuance", "explanation": "detail"}],
        )

        cache.set(
            "public_games_list_v1",
            [
                {
                    "id": str(uuid.uuid4()),
                    "title": "All Flag Game",
                    "description": "Marked all",
                    "wordwall_url": "https://wordwall.net/resource/101",
                    "levels": ["all"],
                },
                {
                    "id": str(uuid.uuid4()),
                    "title": "Mixed All Game",
                    "description": "Marked ALL + C1",
                    "wordwall_url": "https://wordwall.net/resource/102",
                    "levels": ["ALL", "C1"],
                },
                {
                    "id": str(uuid.uuid4()),
                    "title": "Six CEFR Game",
                    "description": "All 6 CEFR levels selected",
                    "wordwall_url": "https://wordwall.net/resource/103",
                    "levels": all_six,
                },
                {
                    "id": str(uuid.uuid4()),
                    "title": "C2 Exclusive Game",
                    "description": "Only C2",
                    "wordwall_url": "https://wordwall.net/resource/104",
                    "levels": ["C2"],
                },
            ],
            timeout=300,
        )
        cache.set(
            "public_news_list_v1",
            [
                {
                    "id": str(uuid.uuid4()),
                    "title": "All Flag News",
                    "url": "https://example.com/news-all",
                    "description": "All",
                    "levels": ["all"],
                    "thumbnail_url": None,
                },
                {
                    "id": str(uuid.uuid4()),
                    "title": "Mixed All News",
                    "url": "https://example.com/news-mixed",
                    "description": "Mixed ALL + C1",
                    "levels": ["ALL", "C1"],
                    "thumbnail_url": None,
                },
                {
                    "id": str(uuid.uuid4()),
                    "title": "Six CEFR News",
                    "url": "https://example.com/news-six",
                    "description": "All 6 CEFR levels",
                    "levels": all_six,
                    "thumbnail_url": None,
                },
                {
                    "id": str(uuid.uuid4()),
                    "title": "B2 Exclusive News",
                    "url": "https://example.com/news-b2",
                    "description": "Only B2",
                    "levels": ["B2"],
                    "thumbnail_url": None,
                },
            ],
            timeout=300,
        )

        # Flashcards / Modules
        fc_titles = {d.get("title") for d in self.client.get("/api/v1/activities/modules?level=all", **a1_headers).json()}
        self.assertIn(mod_all_mixed.title, fc_titles)
        self.assertIn(mod_six.title, fc_titles)
        self.assertNotIn(mod_c1.title, fc_titles)

        # Games
        game_titles = {g.get("title") for g in self.client.get("/api/v1/activities/games", **a1_headers).json()}
        self.assertIn("All Flag Game", game_titles)
        self.assertIn("Mixed All Game", game_titles)
        self.assertIn("Six CEFR Game", game_titles)
        self.assertNotIn("C2 Exclusive Game", game_titles)

        # News
        news_titles = {n.get("title") for n in self.client.get("/api/v1/activities/news", **a1_headers).json()}
        self.assertIn("All Flag News", news_titles)
        self.assertIn("Mixed All News", news_titles)
        self.assertIn("Six CEFR News", news_titles)
        self.assertNotIn("B2 Exclusive News", news_titles)

        # Simulations (custom SimulationScenario with difficulty/levels + all 6 CEFR)
        fake_sims = [
            SimpleNamespace(
                id=uuid.uuid4(),
                name="All Tag Simulation",
                name_en="All Tag Simulation",
                description="Universal",
                description_en="Universal",
                difficulty="C1",
                levels=["ALL", "C1"],
                system_prompt="Prompt",
                icon=None,
                emoji="🎭",
                slug=None,
                initial_message=None,
                initial_message_en=None,
                greeting=None,
                is_active=True,
                created_at=None,
            ),
            SimpleNamespace(
                id=uuid.uuid4(),
                name="Six CEFR Simulation",
                name_en="Six CEFR Simulation",
                description="All 6",
                description_en="All 6",
                difficulty="C2",
                levels=all_six,
                system_prompt="Prompt",
                icon=None,
                emoji="🎭",
                slug=None,
                initial_message=None,
                initial_message_en=None,
                greeting=None,
                is_active=True,
                created_at=None,
            ),
            SimpleNamespace(
                id=uuid.uuid4(),
                name="Exclusive C2 Simulation",
                name_en="Exclusive C2 Simulation",
                description="Only C2",
                description_en="Only C2",
                difficulty="C2",
                levels=["C2"],
                system_prompt="Prompt",
                icon=None,
                emoji="🎭",
                slug=None,
                initial_message=None,
                initial_message_en=None,
                greeting=None,
                is_active=True,
                created_at=None,
            ),
        ]
        with patch("apps.chat.services.simulations.SimulationScenario.objects") as mock_sim_qs:
            mock_sim_qs.filter.return_value = fake_sims
            sim_names = {s.get("name") for s in self.client.get("/api/v1/simulation/scenarios?level=all", **a1_headers).json()}
            self.assertIn("All Tag Simulation", sim_names)
            self.assertIn("Six CEFR Simulation", sim_names)
            self.assertNotIn("Exclusive C2 Simulation", sim_names)

    def test_streak_resets_to_zero_at_midnight_across_app_and_notifications(self):
        from datetime import date
        from apps.authentication.security import create_access_token
        from apps.notifications.models import Notification
        from apps.notifications.services import NotificationSchedulerService
        from shared.streak_utils import compute_effective_streak

        tz = ZoneInfo("America/Sao_Paulo")
        today_brt = datetime.now(tz).date()
        yesterday_str = (today_brt - timedelta(days=1)).isoformat()
        two_days_ago_str = (today_brt - timedelta(days=2)).isoformat()

        # 1. Estudou no Dia 8 às 01:00; durante TODO o Dia 9 (até 23:59) o streak de 8 dias ainda está vivo
        day8 = date(2026, 12, 8)
        day9 = date(2026, 12, 9)
        day10 = date(2026, 12, 10)
        st_sample = {
            "current_streak": 8,
            "longest_streak": 8,
            "last_study_date": day8.isoformat(),
            "last_study_at": "2026-12-08T04:00:00+00:00",  # 01:00 BRT
            "freeze_count": 0,
        }
        eff_day9, exp_day9 = compute_effective_streak(st_sample, "America/Sao_Paulo", today=day9)
        self.assertEqual(eff_day9, 8)
        self.assertFalse(exp_day9)

        # Virando para o Dia 10 (00:00 após não usar das 00:00 às 23:59 do Dia 9): zera imediatamente
        eff_day10, exp_day10 = compute_effective_streak(st_sample, "America/Sao_Paulo", today=day10)
        self.assertEqual(eff_day10, 0)
        self.assertTrue(exp_day10)

        # 2. Cenário real no app e notificações: usou 8 dias e não usou no 9º dia (hoje é o 10º dia)
        self.student.streak_data = {
            "current_streak": 8,
            "longest_streak": 8,
            "last_study_date": two_days_ago_str,
            "freeze_count": 0,
        }
        self.student.save(update_fields=["streak_data"])

        # Antes mesmo de fazer qualquer atividade, user.streak_count e GET /users/streak retornam 0
        self.assertEqual(self.student.streak_count, 0)

        headers = {
            "HTTP_AUTHORIZATION": f"Bearer {create_access_token({'sub': self.student.username, 'role': 'student'})}"
        }
        # Notificação das 18h NÃO pode enviar "8-day streak" para ofensiva já zerada
        with (
            patch("apps.notifications.services.scheduler_service.BrevoEmailService.send_email_detailed") as mock_mail,
            patch("apps.notifications.services.scheduler_service.NotificationDispatcher.send_push_to_user") as mock_push,
        ):
            rem_res = NotificationSchedulerService.send_daily_streak_reminder_to_user(self.student)
            self.assertFalse(rem_res.get("sent"))
            self.assertEqual(rem_res.get("reason"), "no_active_streak")
            mock_mail.assert_not_called()
            mock_push.assert_not_called()
        self.assertFalse(
            Notification.objects.filter(username=self.student.username, category="streaks").exists()
        )

        # Endpoint /users/streak retorna 0 e persiste 0 no banco (não fica travado em 8)
        streak_res = self.client.get("/api/v1/users/streak", **headers)
        self.assertEqual(streak_res.status_code, 200)
        self.assertEqual(streak_res.json()["current_streak"], 0)
        self.student.refresh_from_db()
        self.assertEqual(self.student.streak_data["current_streak"], 0)

        # Ao fazer uma nova atividade no Dia 10, parte de 0 para 1 normalmente
        rec = StreakService.record_activity(self.student, "America/Sao_Paulo")
        self.assertEqual(rec.current_streak, 1)

        # 3. Estudante com streak ativo (estudou ontem, dentro da janela 00:00..23:59 de hoje) mantém 8 e recebe lembrete
        active_student = User.objects.create(
            username="active_8d_student",
            name="Active Eight",
            email="active8@example.test",
            password=hash_password("StrongPass123!"),
            role=UserRole.STUDENT,
            level="B1",
            streak_data={"current_streak": 8, "longest_streak": 8, "last_study_date": yesterday_str},
            profile={},
        )
        self.assertEqual(active_student.streak_count, 8)
        with (
            patch("apps.notifications.services.scheduler_service.BrevoEmailService.send_email_detailed", return_value={"success": True}),
            patch("apps.notifications.services.scheduler_service.NotificationDispatcher.send_push_to_user", return_value={"ok": True}),
        ):
            ok_rem = NotificationSchedulerService.send_daily_streak_reminder_to_user(active_student)
            self.assertTrue(ok_rem.get("sent"))
        notif = Notification.objects.get(username=active_student.username, category="streaks")
        self.assertIn("8-day streak", notif.body)

        # 4. Job da meia-noite zera em lote usuários expirados no banco sem tocar em ativos
        expired_batch_user = User.objects.create(
            username="expired_batch_student",
            name="Expired Batch",
            email="expbatch@example.test",
            password=hash_password("StrongPass123!"),
            role=UserRole.STUDENT,
            level="A1",
            streak_data={"current_streak": 15, "longest_streak": 15, "last_study_date": two_days_ago_str},
            profile={},
        )
        reset_res = NotificationSchedulerService.run_midnight_streak_reset_job()
        self.assertGreaterEqual(reset_res.get("reset_count", 0), 1)
        expired_batch_user.refresh_from_db()
        active_student.refresh_from_db()
        self.assertEqual(expired_batch_user.streak_data["current_streak"], 0)
        self.assertEqual(active_student.streak_data["current_streak"], 8)
