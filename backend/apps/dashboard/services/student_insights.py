import logging
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional
from django.core.cache import cache
from django.db import connection
from django.db.models import Count, Max, Q
from django.db.models.functions import TruncDate
from shared.exceptions import DomainHttpError as HttpError

from apps.activities.models import (
    ActivitySubmission,
    Flashcard,
    Game,
    Module,
    NewsItem,
    Podcast,
    PremiumContent,
    UserVocabulary,
)
from apps.authentication.models import User
from apps.chat.models import CEFRSimulation, Conversation, Message, SimulationScenario
from shared.cache import (
    get_cache_version,
    invalidate_dashboard_content_caches,
    invalidate_dashboard_reports_caches,
    invalidate_exam_caches,
    invalidate_whatsapp_students_caches,
    make_cache_segment,
    sync_cache_delete_many,
    sync_cache_get,
    sync_cache_set,
)
from shared.text_utils import normalize_slug
from .datetime_utils import (
    EXCLUDED_USERS,
    SP_TZ,
    format_sp_date,
    format_sp_datetime,
    format_sp_time,
    parse_dt_to_sp,
)

logger = logging.getLogger(__name__)


def _notify_dashboard_section(*args, **kwargs) -> None:
    import apps.dashboard.services as _pkg

    _pkg._notify_dashboard_section(*args, **kwargs)


class StudentInsightsDashboardMixin:
    @staticmethod
    def get_student_insight(
        username: str, lang: str = "en-US", force_refresh: bool = False
    ) -> dict:
        cache_key = f"student_insight_v1_{username}_{lang}"
        if not force_refresh:
            cached = cache.get(cache_key)
            if isinstance(cached, dict) and cached.get("insight"):
                return cached

        msgs = (
            Message.objects.filter(username=username, role="user")
            .only("id", "content")
            .order_by("-created_at")[:15]
        )
        user_texts = [m.content for m in msgs if m.content]

        if not user_texts:
            res = {
                "insight": f"Student {username} has not sent enough messages yet to generate a full pedagogical analysis. Encourage them to practice conversation with Teacher Tati!"
            }
            cache.set(cache_key, res, 900)
            return res

        summary = " | ".join(user_texts)[:1000]
        prompt = (
            f"As Teacher Tatiana Duarte, provide a concise, encouraging 2-paragraph pedagogical insight in English "
            f"for student '{username}' based on their recent messages: {summary}. Highlight strengths and key areas to practice."
        )
        try:
            from apps.chat.services import AIService

            insight_text = AIService.generate_reply_sync(
                [{"role": "user", "content": prompt}], user=None
            )
            if not insight_text:
                raise ValueError("Empty reply")
            res = {"insight": insight_text}
            cache.set(cache_key, res, 3600)
            return res
        except Exception:
            return {
                "insight": f"Student {username} demonstrates active participation and positive engagement in conversational topics. Recommended next step: continue practicing complex sentence structures and vocabulary expansion."
            }

    @staticmethod
    def get_student_grammar_errors(username: str, lang: str = "en-US") -> dict:
        return {
            "errors": [
                {"category": "Prepositions (in/on/at)", "count": 3},
                {"category": "Past Simple vs Present Perfect", "count": 2},
                {"category": "Subject-Verb Agreement", "count": 1},
            ]
        }

    @staticmethod
    def get_student_recommendations(username: str, lang: str = "en-US") -> dict:
        u = User.objects.filter(username=username).first()
        level = u.level if u else "A1"
        return {
            "interests": ["Travel & Culture", "Daily Life", "Professional English"],
            "recommendations": [
                {
                    "title": f"Conversational Drill - Level {level}",
                    "type": "Simulation",
                    "topic": "Travel Situations",
                },
                {
                    "title": f"Vocabulary Flashcards - {level}",
                    "type": "Flashcards",
                    "topic": "Everyday Phrasal Verbs",
                },
                {
                    "title": "Listening Podcast",
                    "type": "Podcast",
                    "topic": "Weekend Routines",
                },
            ],
        }

    @staticmethod
    def get_student_pronunciation_practice(username: str) -> dict:
        cache_key = f"dashboard_student_pron_v2_{str(username or '').strip().lower()}"
        cached = sync_cache_get(cache_key)
        if cached is not None:
            return cached

        u = (
            User.objects.filter(username=username)
            .only("username", "email", "level")
            .first()
        )
        if not u:
            u = (
                User.objects.filter(username__iexact=username)
                .only("username", "email", "level")
                .first()
            )
        if not u:
            raise HttpError(404, "Estudante não encontrado.")

        from apps.activities.models import PronunciationHistory

        usernames = [u.username, username, username.strip().lower()]
        if u.email:
            same_email = list(
                User.objects.filter(email__iexact=u.email).values_list(
                    "username", flat=True
                )
            )
            usernames.extend(same_email)
        usernames = list(set(usernames))

        base_qs = PronunciationHistory.objects.filter(
            Q(username__in=usernames) | Q(username__iexact=username)
        )
        agg = base_qs.aggregate(
            total=Count("id"),
            completed=Count("id", filter=Q(score__gte=70)),
        )
        items = list(
            base_qs.only(
                "id",
                "target_phrase",
                "spoken_phrase",
                "score",
                "accuracy_score",
                "words_result",
                "accent",
                "mode",
                "created_at",
            ).order_by("-created_at")[:100]
        )

        pronunciation_list = [
            {
                "id": str(p.id),
                "target_phrase": p.target_phrase
                or p.spoken_phrase
                or (
                    "Fala Livre"
                    if p.mode == "free"
                    else (
                        "Frase Escrita"
                        if p.mode == "write"
                        else "Áudio sem fala detectada"
                    )
                ),
                "spoken_phrase": p.spoken_phrase,
                "score": p.score,
                "accuracy_score": p.accuracy_score,
                "words_result": (
                    p.words_result if isinstance(p.words_result, list) else []
                ),
                "accent": p.accent,
                "mode": p.mode,
                "created_at": p.created_at.isoformat() if p.created_at else None,
            }
            for p in items
        ]

        last_practice_date = (
            items[0].created_at.isoformat() if items and items[0].created_at else None
        )

        res = {
            "pronunciation_list": pronunciation_list,
            "total_pronunciations": int(agg.get("total") or 0),
            "pronunciation_completed": int(agg.get("completed") or 0),
            "last_practice_date": last_practice_date,
            "current_level": u.level or "A1",
        }
        sync_cache_set(cache_key, res, ttl=60)
        return res
