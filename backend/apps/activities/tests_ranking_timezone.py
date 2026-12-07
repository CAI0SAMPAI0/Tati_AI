from datetime import datetime, timezone
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase

from apps.activities.services import MonthlyCompetitionService, RankingService
from apps.users.services import XPService

User = get_user_model()


class RankingBrazilTimezoneTests(TestCase):
    def setUp(self):
        cache.clear()
        self.student = User.objects.create(
            username="student_tz_test",
            name="Student TZ",
            role="student",
            level="B1",
            xp_data={"xp": 450, "monthly_xp": {"2026-11": 450}},
        )

    def test_ranking_and_xp_stay_in_november_at_21h_brt_when_utc_is_december(self):
        # 2026-11-30 21:16:00 BRT == 2026-12-01 00:16:00 UTC
        fake_utc = datetime(2026, 12, 1, 0, 16, 0, tzinfo=timezone.utc)
        fake_brt = fake_utc.astimezone(ZoneInfo("America/Sao_Paulo"))

        class FakeDateTime(datetime):
            @classmethod
            def now(cls, tz=None):
                if tz is None:
                    return fake_utc.replace(tzinfo=None)
                return fake_utc.astimezone(tz)

        with (
            patch("apps.activities.services.ranking.datetime", FakeDateTime),
            patch("apps.activities.services.competition.datetime", FakeDateTime),
            patch("apps.users.services.core.datetime", FakeDateTime),
        ):
            self.assertEqual((fake_brt.year, fake_brt.month), (2026, 11))

            top15 = RankingService.get_top15()
            self.assertEqual(len(top15), 1)
            self.assertEqual(top15[0]["username"], "student_tz_test")
            self.assertEqual(top15[0]["score"], 450)

            prev_year, prev_month = MonthlyCompetitionService.get_previous_month()
            self.assertEqual((prev_year, prev_month), (2026, 10))

            XPService.award_xp(self.student, 50, "Atividade às 21:16 BRT")
            self.student.refresh_from_db()
            self.assertEqual(self.student.xp_data["monthly_xp"].get("2026-11"), 500)
            self.assertIsNone(self.student.xp_data["monthly_xp"].get("2026-12"))

            updated_top15 = RankingService.get_top15()
            self.assertEqual(updated_top15[0]["score"], 500)
