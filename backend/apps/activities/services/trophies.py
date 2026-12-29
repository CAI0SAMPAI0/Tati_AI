import logging
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from django.contrib.auth import get_user_model

from ..models import ActivitySubmission, UserTrophy

User = get_user_model()
logger = logging.getLogger(__name__)


class TrophyService:
    SYSTEM_TROPHIES = [
        # Sequências de ofensiva (Streaks: 3, 7, 14, 21, 30, 45, 50, 100)
        {
            "id": "streak-3",
            "name": "3-Day Streak",
            "description": "Studied for 3 consecutive days without breaking rhythm!",
            "icon": "🔥",
            "category": "streak",
            "requirement_type": "streak",
            "requirement_value": 3,
        },
        {
            "id": "streak-7",
            "name": "7-Day Streak",
            "description": "A full week of consistent learning!",
            "icon": "🔥",
            "category": "streak",
            "requirement_type": "streak",
            "requirement_value": 7,
        },
        {
            "id": "streak-14",
            "name": "14-Day Streak",
            "description": "Two consecutive weeks of daily practice!",
            "icon": "🔥",
            "category": "streak",
            "requirement_type": "streak",
            "requirement_value": 14,
        },
        {
            "id": "streak-21",
            "name": "21-Day Streak",
            "description": "21 straight days! Habit successfully formed.",
            "icon": "🔥",
            "category": "streak",
            "requirement_type": "streak",
            "requirement_value": 21,
        },
        {
            "id": "streak-30",
            "name": "30-Day Streak",
            "description": "A full month of daily immersion in English!",
            "icon": "🔥",
            "category": "streak",
            "requirement_type": "streak",
            "requirement_value": 30,
        },
        {
            "id": "streak-45",
            "name": "45-Day Streak",
            "description": "45 consecutive days of pure dedication and consistency.",
            "icon": "🔥",
            "category": "streak",
            "requirement_type": "streak",
            "requirement_value": 45,
        },
        {
            "id": "streak-50",
            "name": "50-Day Streak",
            "description": "Halfway to the century! 50 days in a row.",
            "icon": "🔥",
            "category": "streak",
            "requirement_type": "streak",
            "requirement_value": 50,
        },
        {
            "id": "streak-100",
            "name": "100-Day Streak",
            "description": "Learning Legend! 100 consecutive days of study.",
            "icon": "🔥",
            "category": "streak",
            "requirement_type": "streak",
            "requirement_value": 100,
        },
        # Mensagens diárias
        {
            "id": "msg-day-10",
            "name": "Quick Chat",
            "description": "Sent at least 10 messages in a single day.",
            "icon": "💬",
            "category": "messages",
            "requirement_type": "msg_day",
            "requirement_value": 10,
        },
        {
            "id": "msg-day-25",
            "name": "Active Dialogue",
            "description": "Sent 25 messages in a single day.",
            "icon": "💬",
            "category": "messages",
            "requirement_type": "msg_day",
            "requirement_value": 25,
        },
        {
            "id": "msg-day-50",
            "name": "Deep Conversation",
            "description": "Sent 50 messages in a single day with full focus.",
            "icon": "💬",
            "category": "messages",
            "requirement_type": "msg_day",
            "requirement_value": 50,
        },
        {
            "id": "msg-day-100",
            "name": "Daily Marathon",
            "description": "Sent 100 messages in a single day.",
            "icon": "💬",
            "category": "messages",
            "requirement_type": "msg_day",
            "requirement_value": 100,
        },
        # Mensagens semanais
        {
            "id": "msg-week-50",
            "name": "Chatty Week",
            "description": "Sent 50 messages in a single week.",
            "icon": "📨",
            "category": "messages",
            "requirement_type": "msg_week",
            "requirement_value": 50,
        },
        {
            "id": "msg-week-100",
            "name": "Dedicated Week",
            "description": "Sent 100 messages in a single week.",
            "icon": "📨",
            "category": "messages",
            "requirement_type": "msg_week",
            "requirement_value": 100,
        },
        {
            "id": "msg-week-200",
            "name": "Fluent Week",
            "description": "Sent 200 messages in a single week.",
            "icon": "📨",
            "category": "messages",
            "requirement_type": "msg_week",
            "requirement_value": 200,
        },
        # Mensagens mensais
        {
            "id": "msg-month-200",
            "name": "Monthly Conversationalist",
            "description": "Sent 200 messages throughout the month.",
            "icon": "📅",
            "category": "messages",
            "requirement_type": "msg_month",
            "requirement_value": 200,
        },
        {
            "id": "msg-month-500",
            "name": "Immersive Month",
            "description": "Sent 500 messages in a single month.",
            "icon": "📅",
            "category": "messages",
            "requirement_type": "msg_month",
            "requirement_value": 500,
        },
        {
            "id": "msg-month-1000",
            "name": "Master of Dialogue",
            "description": "Sent 1,000 messages in a single month.",
            "icon": "📅",
            "category": "messages",
            "requirement_type": "msg_month",
            "requirement_value": 1000,
        },
        # Atividades de Gramática
        {
            "id": "grammar-1",
            "name": "Grammar Starter",
            "description": "Completed your 1st grammar exercise.",
            "icon": "✍️",
            "category": "grammar",
            "requirement_type": "grammar",
            "requirement_value": 1,
        },
        {
            "id": "grammar-5",
            "name": "Grammar Explorer",
            "description": "Completed 5 grammar exercises.",
            "icon": "✍️",
            "category": "grammar",
            "requirement_type": "grammar",
            "requirement_value": 5,
        },
        {
            "id": "grammar-15",
            "name": "Grammar Scholar",
            "description": "Completed 15 grammar exercises.",
            "icon": "✍️",
            "category": "grammar",
            "requirement_type": "grammar",
            "requirement_value": 15,
        },
        {
            "id": "grammar-50",
            "name": "Grammar Master",
            "description": "Completed 50 grammar exercises.",
            "icon": "✍️",
            "category": "grammar",
            "requirement_type": "grammar",
            "requirement_value": 50,
        },
        {
            "id": "grammar-100",
            "name": "Grammar Expert",
            "description": "Completed 100 grammar exercises.",
            "icon": "✍️",
            "category": "grammar",
            "requirement_type": "grammar",
            "requirement_value": 100,
        },
        {
            "id": "grammar-198",
            "name": "Grammar Legend",
            "description": "Completed all 198 grammar activities in the system!",
            "icon": "👑",
            "category": "grammar",
            "requirement_type": "grammar",
            "requirement_value": 198,
        },
        # Atividades de Vocabulário
        {
            "id": "vocab-1",
            "name": "Word Explorer",
            "description": "Completed your 1st vocabulary exercise.",
            "icon": "📖",
            "category": "vocabulary",
            "requirement_type": "vocabulary",
            "requirement_value": 1,
        },
        {
            "id": "vocab-5",
            "name": "Vocabulary Builder",
            "description": "Completed 5 vocabulary exercises.",
            "icon": "📖",
            "category": "vocabulary",
            "requirement_type": "vocabulary",
            "requirement_value": 5,
        },
        {
            "id": "vocab-15",
            "name": "Word Enthusiast",
            "description": "Completed 15 vocabulary exercises.",
            "icon": "📖",
            "category": "vocabulary",
            "requirement_type": "vocabulary",
            "requirement_value": 15,
        },
        {
            "id": "vocab-30",
            "name": "Lexicon Master",
            "description": "Completed 30 vocabulary exercises.",
            "icon": "📖",
            "category": "vocabulary",
            "requirement_type": "vocabulary",
            "requirement_value": 30,
        },
        {
            "id": "vocab-50",
            "name": "Vocabulary Master",
            "description": "Completed 50 vocabulary exercises.",
            "icon": "📖",
            "category": "vocabulary",
            "requirement_type": "vocabulary",
            "requirement_value": 50,
        },
        # Atividades de Listening
        {
            "id": "listening-1",
            "name": "First Listen",
            "description": "Completed your 1st listening activity or podcast.",
            "icon": "🎧",
            "category": "listening",
            "requirement_type": "listening",
            "requirement_value": 1,
        },
        {
            "id": "listening-5",
            "name": "Attentive Ear",
            "description": "Completed 5 listening activities or podcasts.",
            "icon": "🎧",
            "category": "listening",
            "requirement_type": "listening",
            "requirement_value": 5,
        },
        {
            "id": "listening-15",
            "name": "Audio Pro",
            "description": "Completed 15 listening activities or podcasts.",
            "icon": "🎧",
            "category": "listening",
            "requirement_type": "listening",
            "requirement_value": 15,
        },
        {
            "id": "listening-30",
            "name": "Listening Virtuoso",
            "description": "Completed 30 listening activities or podcasts.",
            "icon": "🎧",
            "category": "listening",
            "requirement_type": "listening",
            "requirement_value": 30,
        },
        {
            "id": "listening-50",
            "name": "Audio Master",
            "description": "Completed 50 listening activities or podcasts.",
            "icon": "🎧",
            "category": "listening",
            "requirement_type": "listening",
            "requirement_value": 50,
        },
        # Atividades de Reading
        {
            "id": "reading-1",
            "name": "First Reader",
            "description": "Completed your 1st reading exercise.",
            "icon": "📚",
            "category": "reading",
            "requirement_type": "reading",
            "requirement_value": 1,
        },
        {
            "id": "reading-5",
            "name": "Bookworm",
            "description": "Completed 5 reading exercises.",
            "icon": "📚",
            "category": "reading",
            "requirement_type": "reading",
            "requirement_value": 5,
        },
        {
            "id": "reading-15",
            "name": "Avid Reader",
            "description": "Completed 15 reading exercises.",
            "icon": "📚",
            "category": "reading",
            "requirement_type": "reading",
            "requirement_value": 15,
        },
        {
            "id": "reading-30",
            "name": "Master of Texts",
            "description": "Completed 30 reading exercises.",
            "icon": "📚",
            "category": "reading",
            "requirement_type": "reading",
            "requirement_value": 30,
        },
        # Atividades de Flashcards
        {
            "id": "flashcards-1",
            "name": "Card Flipper",
            "description": "Reviewed your 1st flashcard session.",
            "icon": "🃏",
            "category": "flashcards",
            "requirement_type": "flashcards",
            "requirement_value": 1,
        },
        {
            "id": "flashcards-10",
            "name": "Memory Novice",
            "description": "Reviewed 10 flashcard sessions.",
            "icon": "🃏",
            "category": "flashcards",
            "requirement_type": "flashcards",
            "requirement_value": 10,
        },
        {
            "id": "flashcards-25",
            "name": "Memory Champion",
            "description": "Reviewed 25 flashcard sessions.",
            "icon": "🃏",
            "category": "flashcards",
            "requirement_type": "flashcards",
            "requirement_value": 25,
        },
        {
            "id": "flashcards-50",
            "name": "Recall Genius",
            "description": "Reviewed 50 flashcard sessions.",
            "icon": "🃏",
            "category": "flashcards",
            "requirement_type": "flashcards",
            "requirement_value": 50,
        },
        # Atividades de Simulações
        {
            "id": "sim-1",
            "name": "First Simulation",
            "description": "Completed your 1st real-world conversation simulation.",
            "icon": "🎭",
            "category": "simulations",
            "requirement_type": "simulations",
            "requirement_value": 1,
        },
        {
            "id": "sim-5",
            "name": "Confident Roleplayer",
            "description": "Completed 5 conversation simulations.",
            "icon": "🎭",
            "category": "simulations",
            "requirement_type": "simulations",
            "requirement_value": 5,
        },
        {
            "id": "sim-10",
            "name": "Scenario Expert",
            "description": "Completed 10 conversation simulations.",
            "icon": "🎭",
            "category": "simulations",
            "requirement_type": "simulations",
            "requirement_value": 10,
        },
        {
            "id": "sim-25",
            "name": "Simulation Master",
            "description": "Completed 25 real-world simulations!",
            "icon": "🎭",
            "category": "simulations",
            "requirement_type": "simulations",
            "requirement_value": 25,
        },
        # Atividades de Jogos Pedagógicos
        {
            "id": "games-1",
            "name": "First Game",
            "description": "Played your 1st interactive learning game.",
            "icon": "🎮",
            "category": "games",
            "requirement_type": "games",
            "requirement_value": 1,
        },
        {
            "id": "games-5",
            "name": "Player Two",
            "description": "Played 5 interactive games.",
            "icon": "🎮",
            "category": "games",
            "requirement_type": "games",
            "requirement_value": 5,
        },
        {
            "id": "games-15",
            "name": "Arcade Star",
            "description": "Played 15 interactive games.",
            "icon": "🎮",
            "category": "games",
            "requirement_type": "games",
            "requirement_value": 15,
        },
        {
            "id": "games-30",
            "name": "Gaming Champion",
            "description": "Played 30 interactive games.",
            "icon": "🎮",
            "category": "games",
            "requirement_type": "games",
            "requirement_value": 30,
        },
    ]

    @classmethod
    def get_unlocked_trophies_count(cls, user: User) -> tuple[int, int]:
        """
        Retorna (troféus_desbloqueados, total_troféus) para o usuário.
        """
        try:
            achievements = cls.get_my_achievements(user)
            unlocked = sum(1 for t in achievements if t["unlocked"])
            return unlocked, len(cls.SYSTEM_TROPHIES)
        except Exception as e:
            logger.warning(f"Error calculating trophies count in TrophyService: {e}")
            from apps.activities.models import UserTrophy

            unlocked = UserTrophy.objects.filter(
                username=getattr(user, "username", "")
            ).count()
            return unlocked, len(cls.SYSTEM_TROPHIES)

    @classmethod
    def get_my_achievements(cls, user: User) -> list[dict]:
        now = datetime.now(timezone.utc)
        today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        week_start = today_start - timedelta(days=now.weekday())
        month_start = today_start.replace(day=1)

        from apps.chat.models import Message

        username = getattr(user, "username", "aluno")

        # 1. Estatísticas de ofensiva (Streak)
        streak_data = (
            user.streak_data
            if isinstance(getattr(user, "streak_data", None), dict)
            else {}
        )
        from shared.streak_utils import compute_effective_streak

        computed_streak, _ = compute_effective_streak(
            streak_data, getattr(user, "timezone", "America/Sao_Paulo")
        )
        current_streak = getattr(user, "streak_count", None)
        if current_streak is None:
            current_streak = computed_streak
        else:
            current_streak = int(current_streak or 0)
        longest_streak = max(streak_data.get("longest_streak", 0) or 0, current_streak)

        # 2. Estatísticas de mensagens no chat
        msgs_today = Message.objects.filter(
            username=username, role="user", created_at__gte=today_start
        ).count()
        msgs_week = Message.objects.filter(
            username=username, role="user", created_at__gte=week_start
        ).count()
        msgs_month = Message.objects.filter(
            username=username, role="user", created_at__gte=month_start
        ).count()

        # 3. Contagem de atividades por categoria pedagógica
        cat_counts = defaultdict(int)
        user_subs = ActivitySubmission.objects.filter(
            username=username, status="completed"
        ).only("metadata", "activity_type")
        for s in user_subs:
            meta = s.metadata if isinstance(s.metadata, dict) else {}
            cat = (meta.get("category") or "").lower().strip()
            act_type = (s.activity_type or "").lower().strip()
            if cat in (
                "grammar",
                "vocabulary",
                "listening",
                "reading",
                "flashcards",
                "simulations",
                "games",
            ):
                cat_counts[cat] += 1
            elif "grammar" in act_type or "grammar" in cat:
                cat_counts["grammar"] += 1
            elif "vocab" in act_type or "vocab" in cat:
                cat_counts["vocabulary"] += 1
            elif "listen" in act_type or "podcast" in act_type:
                cat_counts["listening"] += 1
            elif "read" in act_type:
                cat_counts["reading"] += 1
            elif "flashcard" in act_type:
                cat_counts["flashcards"] += 1
            elif (
                "simul" in act_type
                or "scenario" in act_type
                or "roleplay" in act_type
                or "interview" in act_type
            ):
                cat_counts["simulations"] += 1
            elif "game" in act_type or "wordwall" in act_type:
                cat_counts["games"] += 1

        # Também contabiliza o progresso do usuário em flashcards quando disponível
        try:
            from apps.activities.models import UserFlashcardProgress

            fc_prog = UserFlashcardProgress.objects.filter(user_id=username).count()
            cat_counts["flashcards"] = max(cat_counts["flashcards"], fc_prog)
        except Exception:
            pass

        unlocked_ids = set()
        try:
            unlocked_ids = set(
                UserTrophy.objects.filter(username=username).values_list(
                    "trophy_id", flat=True
                )
            )
        except Exception:
            pass

        newly_unlocked_ids = []
        results: list[dict] = []

        # Processa troféus do sistema (100% em inglês para os alunos)
        for t in cls.SYSTEM_TROPHIES:
            t_id = t["id"]
            target = t["requirement_value"]
            req_type = t.get("requirement_type", "")

            prog = 0
            if req_type == "streak":
                prog = longest_streak
            elif req_type == "msg_day":
                prog = msgs_today
            elif req_type == "msg_week":
                prog = msgs_week
            elif req_type == "msg_month":
                prog = msgs_month
            elif req_type in cat_counts:
                prog = cat_counts[req_type]

            is_unlocked = (t_id in unlocked_ids) or (prog >= target)

            if is_unlocked and t_id not in unlocked_ids:
                newly_unlocked_ids.append(t_id)
                unlocked_ids.add(t_id)

            results.append(
                {
                    "id": t_id,
                    "name": t["name"],
                    "title": t["name"],
                    "description": t["description"],
                    "icon": t["icon"],
                    "category": t["category"],
                    "is_unlocked": is_unlocked,
                    "unlocked": is_unlocked,
                    "progress": min(prog, target),
                    "target": target,
                }
            )

        if newly_unlocked_ids:
            try:
                UserTrophy.objects.bulk_create(
                    [
                        UserTrophy(username=username, trophy_id=tid)
                        for tid in newly_unlocked_ids
                    ],
                    ignore_conflicts=True,
                )
                from apps.notifications.services import (
                    NotificationDispatcher,
                    can_receive_system_notification,
                )
                from apps.notifications.models import Notification

                allow_in_app = can_receive_system_notification(
                    user, channel="in_app", category="achievements"
                )
                allow_push = can_receive_system_notification(
                    user, channel="push", category="achievements"
                )
                if allow_in_app or allow_push:
                    for tid in newly_unlocked_ids:
                        t_info = next(
                            (item for item in cls.SYSTEM_TROPHIES if item["id"] == tid),
                            None,
                        )
                        t_name = t_info["name"] if t_info else "New Achievement"
                        t_desc = (
                            t_info["description"]
                            if t_info
                            else "You unlocked a new trophy!"
                        )
                        t_icon = t_info.get("icon", "🏆") if t_info else "🏆"

                        notif_title = f"{t_icon} Trophy Unlocked: {t_name}!"
                        notif_body = f"Congratulations! You unlocked the trophy '{t_name}': {t_desc}"

                        if allow_in_app:
                            Notification.objects.create(
                                username=username,
                                category="trophy",
                                title=notif_title,
                                body=notif_body,
                                is_read=False,
                            )
                        if allow_push:
                            NotificationDispatcher.send_push_to_user(
                                username=username,
                                title=notif_title,
                                body=notif_body,
                                url="/achievements",
                                tag="trophy-unlocked",
                            )
            except Exception as notif_err:
                logger.warning(
                    f"Error notifying unlocked trophies for {username}: {notif_err}"
                )

        return results

    @staticmethod
    def get_trophies(user: User) -> list[dict]:
        return TrophyService.get_my_achievements(user)
