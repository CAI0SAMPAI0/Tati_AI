import logging
import os
import re
import difflib
import uuid
import asyncio
from asgiref.sync import async_to_sync
from typing import Optional, Any, List
from datetime import datetime, timedelta, timezone
from collections import defaultdict
from django.conf import settings
from django.core.cache import cache
from django.contrib.auth import get_user_model
from ninja.errors import HttpError

from .models import (
    Flashcard,
    Module,
    UserFlashcardProgress,
    UserVocabulary,
    Podcast,
    UserTrophy,
    PremiumContent,
    ActivitySubmission,
)
from .schemas import (
    PodcastOut,
    HubMaterialOut,
    TrophyOut,
    RankingUserOut,
    PronunciationVerifyOut,
    WordResultOut,
)
from apps.users.services import XPService, StreakService

User = get_user_model()
DEFAULT_AVATAR_URL = "/images/default-avatar.png"
logger = logging.getLogger(__name__)

from shared.prompt_manager import PromptManager

def get_pronunciation_teacher_prompt(target_phrase: str = "") -> str:
    clean_target = (target_phrase or "").strip()
    return PromptManager.get_prompt("pronunciation_teacher", target_phrase=clean_target)

def get_pronunciation_write_prompt(target_phrase: str = "") -> str:
    clean_target = (target_phrase or "").strip()
    return PromptManager.get_prompt("pronunciation_write", target_phrase=clean_target)

def get_pronunciation_free_speech_prompt() -> str:
    return PromptManager.get_prompt("pronunciation_free_speech")

# Retrocompatibilidade caso algum teste ou módulo acesse diretamente
PRONUNCIATION_TEACHER_PROMPT = PromptManager.load_raw_prompt("pronunciation_teacher")
PRONUNCIATION_WRITE_PROMPT = PromptManager.load_raw_prompt("pronunciation_write")
PRONUNCIATION_FREE_SPEECH_PROMPT = PromptManager.load_raw_prompt("pronunciation_free_speech")



def normalize_slug(s: str) -> str:
    return re.sub(r"_+", "_", re.sub(r"[^a-zA-Z0-9]", "_", (s or "").lower())).strip(
        "_"
    )


def matches_level(user_lvl: str, target_lvl: str, target_levels: list = None) -> bool:
    if not user_lvl or not target_lvl:
        return True
    u = str(user_lvl).upper().strip()
    t = str(target_lvl).upper().strip()
    if u in ("ALL", "ANY", "") or t in ("ALL", "ANY", "", u):
        return True
    if target_levels and (
        u in [str(lvl).upper().strip() for lvl in target_levels]
        or "ALL" in [str(lvl).upper().strip() for lvl in target_levels]
    ):
        return True
    return False


class FlashcardService:
    @staticmethod
    def get_my_decks(user_level: str = "all") -> list[dict]:
        from shared.cache import get_cache_version, make_cache_segment, sync_cache_get, sync_cache_set

        ver = get_cache_version("public_flashcards_ver")
        lvl_seg = make_cache_segment(user_level, "all")
        cache_key = f"public_flashcards_decks_v{ver}_{lvl_seg}"
        cached = sync_cache_get(cache_key)
        if cached is not None:
            return cached

        filtered = []

        # 1. Busca módulos que possuem flashcards
        modules = Module.objects.filter(is_published=True).exclude(
            id="00000000-0000-0000-0000-000000000001"
        )
        for m in modules:
            fc = m.flashcards
            if fc and isinstance(fc, list) and len(fc) > 0:
                if matches_level(user_level, m.level, m.levels):
                    filtered.append(
                        {
                            "id": str(m.id),
                            "title": m.title,
                            "description": m.description
                            or f"Deck com {len(fc)} flashcards",
                            "card_count": len(fc),
                            "level": m.level,
                            "levels": m.levels or ([m.level] if m.level else []),
                            "is_published": True,
                            "image_url": m.image_url,
                            "created_at": m.created_at.isoformat()
                            if m.created_at
                            else datetime.now(timezone.utc).isoformat(),
                        }
                    )

        # 2. Busca CEFR Flashcards agrupados por tópico
        cefr_cards = Flashcard.objects.filter(is_published=True)
        grouped = defaultdict(list)
        for row in cefr_cards:
            row_lvl = (row.level or "A1").upper()
            if matches_level(user_level, row_lvl):
                topic = (row.topic or "General Vocabulary").strip()
                grouped[(row_lvl, topic)].append(row)

        for (lvl, topic), cards in grouped.items():
            topic_slug = normalize_slug(topic)
            deck_id = f"cefr_fc_{lvl.lower()}_{topic_slug}"
            filtered.append(
                {
                    "id": deck_id,
                    "title": f"CEFR {lvl}: {topic}",
                    "description": f"Vocabulário essencial sobre {topic}.",
                    "card_count": len(cards),
                    "level": lvl,
                    "levels": [lvl],
                    "is_published": True,
                    "created_at": cards[0].created_at.isoformat()
                    if cards[0].created_at
                    else datetime.now(timezone.utc).isoformat(),
                }
            )

        filtered.sort(key=lambda x: x.get("created_at") or "", reverse=True)
        sync_cache_set(cache_key, filtered, ttl=300)
        return filtered

    @staticmethod
    def get_deck_details(deck_id: str) -> dict:
        from shared.cache import get_cache_version, make_cache_segment, sync_cache_get, sync_cache_set

        ver = get_cache_version("public_flashcards_ver")
        detail_cache_key = f"public_flashcard_deck_v{ver}_{make_cache_segment(deck_id, 'none')}"
        cached_detail = sync_cache_get(detail_cache_key)
        if cached_detail is not None:
            return cached_detail

        if str(deck_id).startswith("cefr_fc_"):
            raw_deck_id = str(deck_id)
            force_draft = False
            if raw_deck_id.endswith("__draft"):
                force_draft = True
                raw_deck_id = raw_deck_id[: -len("__draft")]

            parts = raw_deck_id.split("_")
            if len(parts) >= 4:
                lvl = parts[2].upper()
                target_slug = normalize_slug("_".join(parts[3:]))

                cefr_cards = Flashcard.objects.filter(
                    level__iexact=lvl, is_published=not force_draft
                )
                matched = []
                matched_topic = ""
                for c in cefr_cards:
                    t = (c.topic or "General Vocabulary").strip()
                    if normalize_slug(t) == target_slug or (
                        target_slug in ("general", "general_vocabulary", "general_practice")
                        and normalize_slug(t) in ("general", "general_vocabulary", "general_practice")
                    ):
                        matched.append(c)
                        matched_topic = t

                # Fallback: busca cards recém-gerados de qualquer status caso nenhum coincida com o filtro inicial
                if not matched:
                    cefr_cards_all = Flashcard.objects.filter(level__iexact=lvl)
                    for c in cefr_cards_all:
                        t = (c.topic or "General Vocabulary").strip()
                        if normalize_slug(t) == target_slug or (
                            target_slug in ("general", "general_vocabulary", "general_practice")
                            and normalize_slug(t) in ("general", "general_vocabulary", "general_practice")
                        ):
                            matched.append(c)
                            matched_topic = t

                if matched:
                    cards_list = [
                        {
                            "id": str(c.id),
                            "front": c.front,
                            "back": c.back or "",
                            "explanation": c.explanation or "",
                            "options": c.options if isinstance(c.options, list) else [],
                            "image_url": c.image_url or "",
                        }
                        for c in matched
                    ]
                    res = {
                        "id": deck_id,
                        "title": f"CEFR {lvl}: {matched_topic}",
                        "description": f"Vocabulary deck about {matched_topic}.",
                        "level": lvl,
                        "flashcards": cards_list,
                        "card_count": len(cards_list),
                        "lessons": [],
                    }
                    sync_cache_set(detail_cache_key, res, ttl=300)
                    return res

        # Busca módulo físico somente quando o identificador possui formato UUID.
        try:
            module_id = uuid.UUID(str(deck_id))
        except (ValueError, TypeError, AttributeError):
            raise HttpError(404, "Deck de flashcards não encontrado.")

        m = Module.objects.filter(id=module_id).first()
        if m:
            fc = m.flashcards if isinstance(m.flashcards, list) else []
            enhanced_fc = []
            for item in fc:
                if isinstance(item, dict):
                    front = str(item.get("front") or "").strip()
                    if not front:
                        continue
                    image_url = str(
                        item.get("image_url") or item.get("imageUrl") or item.get("image") or ""
                    ).strip()
                    raw_opts = item.get("options") if isinstance(item.get("options"), list) else []
                    card_payload = {
                        "front": front,
                        "back": str(item.get("back") or "").strip(),
                        "explanation": str(item.get("explanation") or "").strip(),
                        "options": [str(o).strip() for o in raw_opts if str(o).strip()],
                        "image_url": image_url,
                    }
                    if item.get("id"):
                        card_payload["id"] = str(item["id"])
                    enhanced_fc.append(card_payload)
            res = {
                "id": str(m.id),
                "title": m.title,
                "description": m.description,
                "level": m.level,
                "flashcards": enhanced_fc,
                "card_count": len(enhanced_fc),
                "lessons": [],
            }
            sync_cache_set(detail_cache_key, res, ttl=300)
            return res

        raise HttpError(404, "Deck de flashcards não encontrado.")

    @staticmethod
    def _ensure_flashcard_progress_schema() -> None:
        from django.db import connection

        if connection.vendor != "postgresql":
            return
        with connection.cursor() as cursor:
            cursor.execute(
                """
                ALTER TABLE user_flashcard_progress
                    DROP CONSTRAINT IF EXISTS user_flashcard_progress_flashcard_id_fkey,
                    DROP CONSTRAINT IF EXISTS user_flashcard_progress_user_id_fkey;
                ALTER TABLE user_flashcard_progress
                    ALTER COLUMN user_id TYPE VARCHAR(150) USING user_id::text,
                    ALTER COLUMN flashcard_id TYPE VARCHAR(255) USING flashcard_id::text;
                """
            )

    @staticmethod
    def get_friday_review(username: str) -> dict:
        from django.db import DataError

        try:
            progress_rows = list(
                UserFlashcardProgress.objects.filter(
                    user_id=username, status__in=["wrong", "unknown"]
                )
            )
        except DataError:
            FlashcardService._ensure_flashcard_progress_schema()
            progress_rows = list(
                UserFlashcardProgress.objects.filter(
                    user_id=username, status__in=["wrong", "unknown"]
                )
            )

        review_cards = []
        for r in progress_rows:
            try:
                deck = FlashcardService.get_deck_details(r.flashcard_id)
                if deck and deck.get("flashcards"):
                    review_cards.extend(deck["flashcards"][:5])
            except Exception:
                pass

        return {
            "has_review": len(review_cards) > 0,
            "total": len(review_cards),
            "cards": review_cards,
        }

    @staticmethod
    def save_flashcard_progress(username: str, payload: dict) -> dict:
        from django.db import DataError

        deck_id = str(payload.get("deck_id", "") or "").strip()
        card_front = payload.get("card_front", "")
        raw_status = str(payload.get("status", "correct") or "correct").strip().lower()
        status = (
            raw_status
            if raw_status in ("correct", "wrong", "unknown")
            else "unknown"
        )

        if not deck_id:
            return {"ok": True}

        now = datetime.now(timezone.utc)
        next_review = (
            now + timedelta(days=2)
            if status == "wrong"
            else (now + timedelta(days=1) if status == "unknown" else None)
        )

        try:
            UserFlashcardProgress.objects.update_or_create(
                user_id=username,
                flashcard_id=deck_id,
                defaults={
                    "status": status,
                    "next_review_date": next_review,
                    "reviewed_at": now,
                },
            )
        except DataError:
            FlashcardService._ensure_flashcard_progress_schema()
            UserFlashcardProgress.objects.update_or_create(
                user_id=username,
                flashcard_id=deck_id,
                defaults={
                    "status": status,
                    "next_review_date": next_review,
                    "reviewed_at": now,
                },
            )
        return {"ok": True}


class VocabularyService:
    @staticmethod
    def list_vocabulary(username: str) -> dict:
        from shared.cache import sync_cache_get, sync_cache_set

        uname_low = str(username or "").strip().lower()
        cache_key = f"user_vocabulary_{uname_low}" if uname_low else ""
        if cache_key:
            cached = sync_cache_get(cache_key)
            if isinstance(cached, dict):
                return cached

        vocab = UserVocabulary.objects.filter(username=username)
        words = []
        for v in vocab:
            status = (
                "new"
                if v.repetitions == 0
                else ("learned" if v.repetitions >= 4 else "learning")
            )
            words.append(
                {
                    "id": str(v.id),
                    "term": v.word,
                    "translation": v.definition,
                    "example": v.example_sentence,
                    "status": status,
                }
            )
        res = {"words": words, "total": len(words)}
        if cache_key:
            sync_cache_set(cache_key, res, ttl=180)
        return res

    @staticmethod
    def add_word(
        username: str, word: str, definition: str = "", example: str = ""
    ) -> dict:
        from shared.cache import invalidate_user_vocabulary_cache

        uname = username.username if hasattr(username, "username") else str(username)
        word_clean = (word or "").strip().lower()
        if not word_clean:
            return {"ok": False, "message": "Word is required"}

        vocab, created = UserVocabulary.objects.update_or_create(
            username=uname,
            word=word_clean,
            defaults={
                "definition": definition or "Word added from conversation",
                "example_sentence": example or "",
            },
        )
        invalidate_user_vocabulary_cache(uname)
        return {
            "ok": True,
            "id": str(vocab.id),
            "word": vocab.word,
            "term": vocab.word,
            "definition": vocab.definition,
            "example": vocab.example_sentence,
            "created": created,
        }

    @staticmethod
    def lookup_dictionary(word: str) -> dict:
        import re
        import json
        from groq import Groq
        from apps.chat.services import get_groq_keys

        word_clean = (word or "").strip().lower()
        word_clean = re.sub(r"[^a-z'-]", "", word_clean)
        if not word_clean:
            return {"word": word, "meanings": [], "phonetics": []}

        # Fallback inteligente com Groq caso a API pública de dicionário falhe
        keys = get_groq_keys()
        prompt = (
            f"Provide dictionary details for the English word/term '{word_clean}'. "
            "Return JSON with format:\n"
            "{\n"
            '  "partOfSpeech": "verb/noun/adjective/etc",\n'
            '  "phonetic": "/.../",\n'
            '  "definition": "Clear, concise definition in English",\n'
            '  "example": "Example sentence using the word."\n'
            "}"
        )

        for key in keys:
            try:
                client = Groq(api_key=key)
                res = client.chat.completions.create(
                    model="openai/gpt-oss-120b",
                    messages=[{"role": "user", "content": prompt}],
                    response_format={"type": "json_object"},
                    max_tokens=200,
                    temperature=0.2,
                )
                data = json.loads(res.choices[0].message.content)
                pos = data.get("partOfSpeech", "word")
                phon = data.get("phonetic", "")
                defn = data.get("definition", f"Meaning of {word_clean}")
                ex = data.get("example", f"Example with {word_clean}.")
                return {
                    "word": word_clean,
                    "phonetics": [{"text": phon}],
                    "meanings": [
                        {
                            "partOfSpeech": pos,
                            "definitions": [{"definition": defn, "example": ex}],
                        }
                    ],
                }
            except Exception:
                continue

        return {
            "word": word_clean,
            "phonetics": [],
            "meanings": [
                {
                    "partOfSpeech": "word",
                    "definitions": [
                        {"definition": f"Definition for {word_clean}", "example": ""}
                    ],
                }
            ],
        }


class PodcastService:
    # Cache em RAM do processo Python (TTL 24h) para evitar queries ao banco sem gastar a cota mensal do Redis
    _MEM_CACHE: dict[tuple[str, str], tuple[float, list[PodcastOut]]] = {}
    _TTL_SECONDS = 86400

    @classmethod
    def invalidate_cache(cls) -> None:
        cls._MEM_CACHE.clear()

    @classmethod
    def get_podcasts(cls, level: str = None, category: str = None) -> list[PodcastOut]:
        import time as _time
        from django.db.models import Q

        norm_level = (level or "all").strip().lower()
        norm_cat = (category or "").strip().lower()
        cache_key = (norm_level, norm_cat)
        now_ts = _time.monotonic()

        cached = cls._MEM_CACHE.get(cache_key)
        if cached and cached[0] > now_ts:
            return cached[1]

        qs = Podcast.objects.defer("transcript_segments")
        if norm_level not in ("all", "any", ""):
            qs = qs.filter(Q(level__iexact=norm_level) | Q(level__iexact="all"))
        if norm_cat:
            qs = qs.filter(category__iexact=norm_cat)

        items = list(qs[:30])
        if not items:
            fallback = [
                PodcastOut(
                    id="tati_pod_1",
                    title="Real English Conversation with Teacher Tati",
                    description="Listen and learn natural English phrases used daily in conversations.",
                    level=level or "A1",
                    thumbnail="https://images.unsplash.com/photo-1590602847861-f357a9332bbc?w=800&auto=format&fit=crop&q=60",
                    embed_url="https://www.youtube.com/embed/dQw4w9WgXcQ",
                    duration="12:45",
                    category="Conversation",
                    source_name="YouTube",
                    has_full_transcript=False,
                    easy_words=["conversation", "fluent", "daily"],
                ),
                PodcastOut(
                    id="tati_pod_2",
                    title="Business English & Meetings Masterclass",
                    description="Essential vocabulary for job interviews, email writing, and conferences.",
                    level=level or "B1",
                    thumbnail="https://images.unsplash.com/photo-1557804506-669a67965ba0?w=800&auto=format&fit=crop&q=60",
                    embed_url="https://www.youtube.com/embed/dQw4w9WgXcQ",
                    duration="18:30",
                    category="Business",
                    source_name="YouTube",
                    has_full_transcript=False,
                    easy_words=["meeting", "schedule", "deadline"],
                ),
            ]
            cls._MEM_CACHE[cache_key] = (now_ts + cls._TTL_SECONDS, fallback)
            return fallback

        result = [
            PodcastOut(
                id=p.id,
                title=p.title,
                description=p.description or "",
                level=p.level or "Beginner",
                thumbnail=p.thumbnail,
                embed_url=p.embed_url,
                duration=p.duration or "",
                category=p.category or "General",
                source_name=p.source_name or "YouTube",
                has_full_transcript=p.has_full_transcript,
                easy_words=p.easy_words or [],
            )
            for p in items
        ]
        cls._MEM_CACHE[cache_key] = (now_ts + cls._TTL_SECONDS, result)
        return result

    @staticmethod
    def get_podcast(podcast_id: str) -> PodcastOut:
        p = Podcast.objects.filter(id=podcast_id).first()
        if not p:
            raise HttpError(404, "Podcast não encontrado.")
        return PodcastOut(
            id=p.id,
            title=p.title,
            description=p.description or "",
            level=p.level or "Beginner",
            thumbnail=p.thumbnail,
            embed_url=p.embed_url,
            duration=p.duration or "",
            category=p.category or "General",
            source_name=p.source_name or "YouTube",
            has_full_transcript=p.has_full_transcript,
            easy_words=p.easy_words or [],
        )


class RankingService:
    EXCLUDED_STAFF = {
        "tatiana",
        "tati",
        "programador",
        "admin",
        "professor",
        "professora",
    }
    EXCLUDED_ROLES = {
        "admin",
        "administrator",
        "programmer",
        "programador",
        "teacher",
        "professor",
        "professora",
        "buyer",
    }

    ACTIVITY_POINTS = {
        "grammar": 25,
        "vocabulary": 25,
        "listening": 25,
        "listenings": 25,
        "reading": 25,
        "flashcards": 25,
        "simulations": 25,
        "games": 25,
        "news": 25,
        "quiz": 25,
        "flashcard": 25,
        "simulation": 25,
        "exercise": 25,
        "external": 25,
    }

    @classmethod
    def _activity_scores(
        cls,
        year: Optional[int] = None,
        month: Optional[int] = None,
        all_time: bool = False,
    ) -> dict[str, int]:
        now = datetime.now(timezone.utc)
        target_year = year if year is not None else now.year
        target_month = month if month is not None else now.month
        month_key = f"{target_year}-{target_month:02d}"

        scores = {}

        # 1. Base consolidada: pontuação do usuário (já agrega chat, voz, CEFR e atividades)
        for u in User.objects.only("username", "xp_data"):
            xp_data = u.xp_data if isinstance(u.xp_data, dict) else {}
            total = int(getattr(u, "total_xp", 0) or xp_data.get("xp", 0) or 0)
            legacy = int(xp_data.get("legacy_competition_points", 0) or 0)
            user_total = max(total, legacy)
            if all_time:
                scores[u.username] = user_total
            else:
                monthly_xp_map = xp_data.get("monthly_xp")
                pts = 0
                if isinstance(monthly_xp_map, dict):
                    pts = int(monthly_xp_map.get(month_key, 0) or 0)
                scores[u.username] = pts

        # 2. Para alunos legados ou registros sem bucket monthly_xp, computa a partir de ActivitySubmission
        qs = ActivitySubmission.objects.filter(score__gt=0)
        if not all_time:
            qs = qs.filter(created_at__year=target_year, created_at__month=target_month)
        rows = list(
            qs.only(
                "username", "score", "metadata", "created_at", "activity_type"
            )
        )
        for r in rows:
            if r.username in scores and scores[r.username] > 0:
                # Evita dupla contagem: pontuação do usuário já está consolidada no bucket mensal
                continue

            meta = r.metadata if isinstance(r.metadata, dict) else {}
            if r.score <= 0 or str(meta.get("status") or "").lower() == "pending":
                continue

            # Filtra por mês e ano se não for all_time
            if not all_time:
                created_at = r.created_at
                if created_at is not None:
                    if hasattr(created_at, "year") and hasattr(created_at, "month"):
                        if (
                            created_at.year != target_year
                            or created_at.month != target_month
                        ):
                            continue
                    elif isinstance(created_at, str):
                        try:
                            dt = datetime.fromisoformat(
                                created_at.replace("Z", "+00:00")
                            )
                            if dt.year != target_year or dt.month != target_month:
                                continue
                        except Exception:
                            pass

            pts = meta.get("points_awarded")
            if pts is None:
                cat = str(meta.get("category") or r.activity_type or "").lower().strip()
                pts = cls.ACTIVITY_POINTS.get(cat, 25)
            pts = int(pts or 0)
            if pts:
                scores[r.username] = scores.get(r.username, 0) + pts

        return scores

    @classmethod
    def _get_students(
        cls,
        year: Optional[int] = None,
        month: Optional[int] = None,
        all_time: bool = False,
    ) -> list[dict]:
        from django.core.cache import cache

        cache_key = f"ranking:students:{year or 'cur'}:{month or 'cur'}:{all_time}"
        try:
            cached = cache.get(cache_key)
            if cached is not None:
                return cached
        except Exception:
            pass

        scores = cls._activity_scores(year=year, month=month, all_time=all_time)
        all_users = User.objects.only(
            "username", "name", "role", "level", "profile", "streak_data", "email", "phone"
        )
        user_map = {u.username: u for u in all_users}

        students = []
        for username, user in user_map.items():
            if (
                username.lower() in cls.EXCLUDED_STAFF
                or (user.role or "").lower() in cls.EXCLUDED_ROLES
            ):
                continue
            score = scores.get(username, 0)
            if score > 0:
                raw_avatar = user.avatar_url
                # Permite fotos de perfil em base64 ou URLs válidas, descartando apenas se exceder 500KB para proteger o payload
                if raw_avatar and isinstance(raw_avatar, str) and raw_avatar.startswith("data:image/") and len(raw_avatar) > 500_000:
                    clean_avatar = DEFAULT_AVATAR_URL
                else:
                    clean_avatar = raw_avatar if (raw_avatar and str(raw_avatar).strip()) else DEFAULT_AVATAR_URL

                students.append(
                    {
                        "username": username,
                        "name": user.name or username,
                        "score": score,
                        "total_xp": score,
                        "level": (user.level or "A1").upper(),
                        "avatar_url": clean_avatar,
                        "streak_count": user.streak_count,
                        "email": user.email or "",
                        "phone": getattr(user, "phone", "") or "",
                    }
                )

        result = sorted(students, key=lambda x: x["score"], reverse=True)
        try:
            cache.set(cache_key, result, timeout=60)
        except Exception:
            pass
        return result

    @classmethod
    def get_ranking(
        cls,
        current_user: User,
        year: Optional[int] = None,
        month: Optional[int] = None,
    ) -> list[RankingUserOut]:
        students = cls._get_students(year=year, month=month)
        results = []
        for rank, u in enumerate(students[:50], start=1):
            results.append(
                RankingUserOut(
                    position=rank,
                    username=u["username"],
                    name=u["name"],
                    total_xp=u["score"],
                    level=u["level"],
                    avatar_url=u["avatar_url"],
                    streak_count=u["streak_count"],
                    is_current_user=(
                        u["username"] == getattr(current_user, "username", "")
                    ),
                )
            )
        return results

    @classmethod
    def get_top15(
        cls,
        current_user: Optional[User] = None,
        year: Optional[int] = None,
        month: Optional[int] = None,
    ) -> list[dict]:
        students = cls._get_students(year=year, month=month)
        return [
            {
                "position": i + 1,
                "username": u["username"],
                "name": u["name"],
                "score": u["score"],
                "total_xp": u["score"],
                "level": u["level"],
                "avatar_url": u["avatar_url"],
                "streak_count": u["streak_count"],
                "is_current_user": (
                    u["username"] == getattr(current_user, "username", "")
                ),
            }
            for i, u in enumerate(students[:15])
        ]

    @classmethod
    def get_ranking_by_level(
        cls,
        current_user: Optional[User] = None,
        year: Optional[int] = None,
        month: Optional[int] = None,
    ) -> dict:
        students = cls._get_students(year=year, month=month)
        cefr_levels = ["A1", "A2", "B1", "B2", "C1", "C2"]
        result = {lvl: [] for lvl in cefr_levels}

        for u in students:
            lvl = u["level"]
            if lvl not in result:
                lvl = "A1"
            pos = len(result[lvl]) + 1
            result[lvl].append(
                {
                    "position": pos,
                    "username": u["username"],
                    "name": u["name"],
                    "score": u["score"],
                    "total_xp": u["score"],
                    "level": lvl,
                    "avatar_url": u["avatar_url"],
                    "streak_count": u["streak_count"],
                    "is_current_user": (
                        u["username"] == getattr(current_user, "username", "")
                    ),
                }
            )

        user_level = (getattr(current_user, "level", "A1") or "A1").upper()
        level_list = result.get(user_level, [])
        my_pos = next(
            (
                x["position"]
                for x in level_list
                if x["username"] == getattr(current_user, "username", "")
            ),
            1,
        )

        return {
            **result,
            "user_level": user_level,
            "my_position": my_pos,
            "top15": cls.get_top15(current_user, year=year, month=month),
        }

    @classmethod
    def get_user_position(
        cls,
        current_user: User,
        year: Optional[int] = None,
        month: Optional[int] = None,
    ) -> dict:
        username = getattr(current_user, "username", "")
        role = (getattr(current_user, "role", "") or "").lower()
        is_staff = username.lower() in cls.EXCLUDED_STAFF or role in cls.EXCLUDED_ROLES

        if is_staff:
            return {
                "position": 0,
                "score": int(getattr(current_user, "total_xp", 0) or 0),
                "total_students": 0,
                "is_staff": True,
            }

        students = cls._get_students(year=year, month=month)
        my_pos = next(
            (
                i + 1
                for i, x in enumerate(students)
                if x["username"] == username
            ),
            0,
        )
        user_score = next(
            (
                x["score"]
                for x in students
                if x["username"] == username
            ),
            0,
        )

        # Se não pontuou no ciclo mensal vigente, resgata XP acumulado e posição no ranking geral
        if user_score == 0 and current_user:
            xp_data = getattr(current_user, "xp_data", {})
            if not isinstance(xp_data, dict):
                xp_data = {}
            user_score = int(getattr(current_user, "total_xp", 0) or xp_data.get("xp", 0) or 0)

        if my_pos == 0 and current_user and user_score > 0:
            all_time_students = cls._get_students(all_time=True)
            my_pos = next(
                (
                    i + 1
                    for i, x in enumerate(all_time_students)
                    if x["username"] == username
                ),
                0,
            )

        return {
            "position": my_pos,
            "score": user_score,
            "total_students": len(students),
            "is_staff": False,
        }


class MonthlyCompetitionService:
    """
    Serviço responsável pelo gerenciamento de ciclos mensais de competição,
    cálculo do Top 3 de cada mês e notificação automatizada da Professora Tatiana e Administradores.
    """

    MONTH_NAMES_PT = {
        1: "Janeiro",
        2: "Fevereiro",
        3: "Março",
        4: "Abril",
        5: "Maio",
        6: "Junho",
        7: "Julho",
        8: "Agosto",
        9: "Setembro",
        10: "Outubro",
        11: "Novembro",
        12: "Dezembro",
    }

    @classmethod
    def get_previous_month(cls) -> tuple[int, int]:
        now = datetime.now(timezone.utc)
        if now.month == 1:
            return now.year - 1, 12
        return now.year, now.month - 1

    @classmethod
    def get_top3(cls, year: int, month: int) -> list[dict]:
        students = RankingService._get_students(year=year, month=month)
        top3 = []
        medals = ["🥇", "🥈", "🥉"]
        for i, s in enumerate(students[:3]):
            top3.append(
                {
                    "position": i + 1,
                    "medal": medals[i],
                    "username": s["username"],
                    "name": s["name"],
                    "score": s["score"],
                    "level": s["level"],
                    "avatar_url": s["avatar_url"],
                    "email": s.get("email", ""),
                    "phone": s.get("phone", ""),
                }
            )
        return top3

    @classmethod
    def get_past_winners(cls, limit_months: int = 6) -> list[dict]:
        """
        Retorna o histórico dos Top 3 vencedores dos últimos ciclos mensais.
        """
        now = datetime.now(timezone.utc)
        cur_year, cur_month = now.year, now.month
        history = []

        y, m = cur_year, cur_month
        for _ in range(limit_months):
            if m == 1:
                y -= 1
                m = 12
            else:
                m -= 1

            top3 = cls.get_top3(y, m)
            if top3:
                month_name = cls.MONTH_NAMES_PT.get(m, f"Mês {m}")
                history.append(
                    {
                        "cycle": f"{y}-{m:02d}",
                        "year": y,
                        "month": m,
                        "month_label": f"{month_name} de {y}",
                        "winners": top3,
                    }
                )

        return history

    @classmethod
    def close_and_notify_admin(
        cls,
        year: Optional[int] = None,
        month: Optional[int] = None,
        force: bool = False,
    ) -> dict:
        """
        Fecha a competição do mês anterior, extrai o Top 3 e notifica os Administradores e a Professora Tatiana por E-mail e WhatsApp.
        Garante idempotência através do banco de dados e cache para evitar envios duplicados.
        """
        from django.core.cache import cache
        from apps.notifications.models import Notification

        if year is None or month is None:
            year, month = cls.get_previous_month()

        month_name = cls.MONTH_NAMES_PT.get(month, f"Mês {month}")
        month_label = f"{month_name} de {year}"
        cycle_key = f"{year}-{month:02d}"

        cache_key = f"monthly_comp_closed_{cycle_key}"

        if not force:
            if cache.get(cache_key):
                logger.info(
                    f"[MonthlyCompetition] Ciclo {cycle_key} ({month_label}) já foi fechado anteriormente (cache). Pulando execução duplicada."
                )
                return {
                    "ok": True,
                    "status": "already_closed",
                    "cycle": cycle_key,
                    "month_label": month_label,
                }

            already_processed = Notification.objects.filter(
                category="monthly_competition_close",
                body__contains=f"cycle:{cycle_key}",
            ).exists()
            if already_processed:
                cache.set(cache_key, True, timeout=86400 * 35)
                logger.info(
                    f"[MonthlyCompetition] Ciclo {cycle_key} ({month_label}) já foi fechado e notificado no banco de dados. Pulando execução duplicada."
                )
                return {
                    "ok": True,
                    "status": "already_closed",
                    "cycle": cycle_key,
                    "month_label": month_label,
                }

        logger.info(
            f"[MonthlyCompetition] Fechando ciclo {cycle_key} ({month_label})..."
        )

        top3 = cls.get_top3(year=year, month=month)
        all_participants = RankingService._get_students(year=year, month=month)
        total_participants = len(all_participants)

        # 1. Envia E-mail com o pódio do Top 3 para os administradores
        email_result = cls._send_admin_email(
            year, month, month_label, top3, total_participants
        )

        # 2. WhatsApp para ranking desativado conforme diretriz (WhatsApp é exclusivo para ofensivas/streaks)
        whatsapp_result = {
            "status": "disabled",
            "reason": "whatsapp_reserved_for_streaks_only",
        }

        # 3. Notifica e premia os 3 alunos vencedores no in-app
        cls._award_and_notify_winners(month_label, top3)

        # 4. Notifica administradores no in-app
        cls._notify_admin_in_app(month_label, top3, total_participants)

        # 5. Salva sentinel no banco de dados e cache para garantir idempotência persistente
        try:
            Notification.objects.create(
                username="system",
                category="monthly_competition_close",
                title=f"Monthly Competition {cycle_key} Closed",
                body=f"cycle:{cycle_key} concluded with {total_participants} participants on {datetime.now(timezone.utc).isoformat()}",
            )
        except Exception as e:
            logger.warning(f"[MonthlyCompetition] Erro ao salvar registro de fechamento do ciclo no banco: {e}")

        cache.set(cache_key, True, timeout=86400 * 35)

        return {
            "ok": True,
            "status": "closed",
            "cycle": cycle_key,
            "month_label": month_label,
            "top3": top3,
            "total_participants": total_participants,
            "email_sent": email_result,
            "whatsapp_sent": whatsapp_result,
        }

    @classmethod
    def _send_admin_email(
        cls,
        year: int,
        month: int,
        month_label: str,
        top3: list[dict],
        total_participants: int,
    ) -> dict:
        from apps.notifications.services import BrevoEmailService
        from django.conf import settings

        recipients = set()

        # Apenas administradores e professores cadastrados no banco de dados
        admin_users = User.objects.filter(
            role__in=["professor", "admin", "programador"],
        )
        for u in admin_users:
            if u.email and "@" in u.email:
                recipients.add(u.email.strip().lower())

        # Emails em SUPERADMIN_EMAILS só são incluídos se o usuário existir no banco
        for e in getattr(settings, "SUPERADMIN_EMAILS", []):
            if e and "@" in e:
                clean_email = e.strip().lower()
                if User.objects.filter(email__iexact=clean_email).exists():
                    recipients.add(clean_email)

        # Nota: env_from NÃO deve ser adicionado aqui (pois é apenas a credencial SMTP do remetente)
        if not recipients:
            fallback_admin = getattr(settings, "DEV_NOTIFICATION_EMAIL", "admin@tati-ai.com")
            if fallback_admin and "@" in fallback_admin:
                if User.objects.filter(email__iexact=fallback_admin).exists():
                    recipients.add(fallback_admin)

        top1 = top3[0] if len(top3) > 0 else None
        top2 = top3[1] if len(top3) > 1 else None
        top3_item = top3[2] if len(top3) > 2 else None

        def format_podium_card(item, medal, title, border_color, bg_color):
            if not item:
                return f"""
                <div style="background-color: #f8fafc; border: 1px dashed #cbd5e1; border-radius: 12px; padding: 16px; text-align: center; margin-bottom: 12px;">
                    <div style="font-weight: bold; color: #94a3b8; font-size: 13px;">{title}</div>
                    <div style="color: #64748b; font-size: 13px; margin-top: 4px;">No student registered</div>
                </div>
                """
            return f"""
            <div style="background-color: {bg_color}; border: 1px solid {border_color}; border-radius: 12px; padding: 16px; text-align: center; margin-bottom: 12px;">
                <div style="font-size: 11px; font-weight: 800; text-transform: uppercase; color: {border_color}; letter-spacing: 1px;">{title}</div>
                <div style="font-size: 17px; font-weight: 800; color: #0f172a; margin-top: 4px;">{item['name']}</div>
                <div style="font-size: 13px; color: #64748b; margin-top: 2px;">@{item['username']} • Level <strong>{item['level']}</strong></div>
                <div style="display: inline-block; background-color: #ffffff; border: 1px solid {border_color}; border-radius: 16px; padding: 4px 14px; font-size: 13px; font-weight: 800; color: #0f172a; margin-top: 8px;">
                    {item['score']} XP Earned
                </div>
            </div>
            """

        frontend_url = os.getenv("FRONTEND_URL", "https://tati-ai.vercel.app")

        highlight_content = f"""
        <div style="margin: 0 0 14px 0;">
            {format_podium_card(top1, "1st", "1st Place — Champion", "#eab308", "#fefce8")}
            {format_podium_card(top2, "2nd", "2nd Place — Runner-Up", "#94a3b8", "#f3f4f6")}
            {format_podium_card(top3_item, "3rd", "3rd Place — 3rd Position", "#f97316", "#fff7ed")}
        </div>
        <div style="background-color: #f3f4f6; border-radius: 14px; padding: 16px; margin-top: 14px;">
            <div style="font-size: 11px; font-weight: 700; text-transform: uppercase; color: #6b7280; letter-spacing: 0.06em; margin-bottom: 8px;">Cycle Statistics</div>
            <p style="margin: 4px 0; font-size: 14px; color: #374151;"><strong>Total active participants:</strong> {total_participants} students</p>
            <p style="margin: 4px 0; font-size: 14px; color: #374151;"><strong>New Cycle:</strong> Leaderboard has been reset for the current month.</p>
        </div>
        """

        html_content = BrevoEmailService.build_standard_email_html(
            recipient_name="Teacher Tatiana & Team",
            title_header=f"Monthly Competition — {month_label}",
            subtitle_header="Monthly Competition • Final Results",
            body_paragraphs=[
                f"The monthly English learning competition for <strong>{month_label}</strong> has officially concluded. Here are the 3 highest scoring students for the cycle:"
            ],
            action_url=f"{frontend_url}/competitions?cycle=previous",
            action_label="View Full Leaderboard in App",
            highlight_card_html=highlight_content,
            max_width=560,
        )

        results = {}
        subject = f"Monthly Competition Top 3 - Teacher Tati ({month_label})"
        for email in recipients:
            try:
                res = BrevoEmailService.send_email(
                    to_email=email,
                    subject=subject,
                    html_content=html_content,
                    recipient_name="Teacher Tatiana & Team",
                )
                results[email] = bool(res)
                logger.info(
                    f"[MonthlyCompetition] E-mail de Top 3 enviado para {email}: {res}"
                )
            except Exception as e:
                results[email] = False
                logger.error(
                    f"[MonthlyCompetition] Erro ao enviar e-mail para {email}: {e}"
                )

        return {"sent_to": list(recipients), "results": results}

    @classmethod
    def _send_admin_whatsapp(
        cls,
        year: int,
        month: int,
        month_label: str,
        top3: list[dict],
        total_participants: int,
    ) -> dict:
        """
        Envio de ranking via WhatsApp desativado conforme diretriz:
        o WhatsApp é de uso estrito e exclusivo para lembretes de ofensivas (streaks).
        """
        logger.info(
            "[MonthlyCompetition] Envio de ranking via WhatsApp está desativado (WhatsApp exclusivo para ofensivas/streaks)."
        )
        return {
            "status": "disabled",
            "reason": "whatsapp_reserved_for_streaks_only",
        }

    @classmethod
    def _award_and_notify_winners(cls, month_label: str, top3: list[dict]):
        from apps.notifications.services import NotificationDispatcher

        for item in top3:
            pos = item["position"]
            username = item["username"]
            pts = item["score"]
            medal = item["medal"]
            pos_suffix = "1st" if pos == 1 else "2nd" if pos == 2 else "3rd" if pos == 3 else f"{pos}th"

            title = f"{medal} Congratulations! You won {pos_suffix} Place in the Monthly Competition!"
            body = (
                f"Incredible dedication! You finished in {pos_suffix} Place in the {month_label} Overall Ranking "
                f"with {pts} XP. Keep shining in the new monthly cycle! 🚀"
            )

            try:
                NotificationDispatcher.dispatch_to_user(
                    username=username,
                    title=title,
                    body=body,
                    category="trophy",
                    send_push=True,
                    send_whatsapp=False,
                )
            except Exception as e:
                logger.error(
                    f"[MonthlyCompetition] Falha ao notificar vencedor {username}: {e}"
                )

    @classmethod
    def _notify_admin_in_app(
        cls, month_label: str, top3: list[dict], total_participants: int
    ):
        from apps.notifications.services import NotificationDispatcher

        admin_users = User.objects.filter(
            role__in=["professor", "admin", "programador"]
        )
        top1_name = top3[0]["name"] if len(top3) > 0 else "—"

        title = f"🏆 {month_label} Competition Closed!"
        body = (
            f"The {month_label} cycle has concluded with {total_participants} students. "
            f"1st Place: {top1_name}. The new monthly ranking is now open!"
        )

        for admin in admin_users:
            try:
                NotificationDispatcher.dispatch_to_user(
                    username=admin.username,
                    title=title,
                    body=body,
                    category="general",
                    send_push=True,
                )
            except Exception:
                pass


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
            unlocked = sum(1 for t in achievements if t.unlocked)
            return unlocked, len(cls.SYSTEM_TROPHIES)
        except Exception as e:
            logger.warning(f"Error calculating trophies count in TrophyService: {e}")
            from apps.activities.models import UserTrophy
            unlocked = UserTrophy.objects.filter(username=getattr(user, "username", "")).count()
            return unlocked, len(cls.SYSTEM_TROPHIES)


    @classmethod
    def get_my_achievements(cls, user: User) -> list[TrophyOut]:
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
        current_streak = (
            streak_data.get("current_streak", 0)
            or getattr(user, "streak_count", 0)
            or 0
        )
        longest_streak = max(
            streak_data.get("longest_streak", 0) or 0, current_streak
        )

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
            if cat in ("grammar", "vocabulary", "listening", "reading", "flashcards", "simulations", "games"):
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
            elif "simul" in act_type or "scenario" in act_type or "roleplay" in act_type or "interview" in act_type:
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
        results: list[TrophyOut] = []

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
                TrophyOut(
                    id=t_id,
                    name=t["name"],
                    title=t["name"],
                    description=t["description"],
                    icon=t["icon"],
                    category=t["category"],
                    is_unlocked=is_unlocked,
                    unlocked=is_unlocked,
                    progress=min(prog, target),
                    target=target,
                )
            )

        if newly_unlocked_ids:
            try:
                UserTrophy.objects.bulk_create(
                    [UserTrophy(username=username, trophy_id=tid) for tid in newly_unlocked_ids],
                    ignore_conflicts=True,
                )
                from apps.notifications.services import NotificationDispatcher
                from apps.notifications.models import Notification
                for tid in newly_unlocked_ids:
                    t_info = next((item for item in cls.SYSTEM_TROPHIES if item["id"] == tid), None)
                    t_name = t_info["name"] if t_info else "New Achievement"
                    t_desc = t_info["description"] if t_info else "You unlocked a new trophy!"
                    t_icon = t_info.get("icon", "🏆") if t_info else "🏆"

                    notif_title = f"{t_icon} Trophy Unlocked: {t_name}!"
                    notif_body = f"Congratulations! You unlocked the trophy '{t_name}': {t_desc}"

                    Notification.objects.create(
                        username=username,
                        category="trophy",
                        title=notif_title,
                        body=notif_body,
                        is_read=False,
                    )
                    NotificationDispatcher.send_push_to_user(
                        username=username,
                        title=notif_title,
                        body=notif_body,
                        url="/achievements",
                        tag="trophy-unlocked",
                    )
            except Exception as notif_err:
                logger.warning(f"Error notifying unlocked trophies for {username}: {notif_err}")

        return results

    @staticmethod
    def get_trophies(user: User) -> list[TrophyOut]:
        return TrophyService.get_my_achievements(user)


class HubService:
    @staticmethod
    def list_materials(
        user: Optional[User], category: str = None
    ) -> list[HubMaterialOut]:
        from shared.cache import get_cache_version, make_cache_segment, sync_cache_get, sync_cache_set

        ver = get_cache_version("public_hub_materials_ver")
        uname_seg = make_cache_segment(getattr(user, "username", None) if isinstance(user, User) else None, "anon")
        role_seg = make_cache_segment(getattr(user, "role", None) if isinstance(user, User) else None, "guest")
        cat_seg = make_cache_segment(category, "all")
        cache_key = f"public_hub_v{ver}_{role_seg}_{uname_seg}_{cat_seg}"
        cached = sync_cache_get(cache_key)
        if isinstance(cached, list):
            return cached

        qs = PremiumContent.objects.filter(is_active=True)
        if category:
            qs = qs.filter(category__iexact=category)

        can_access_all = False
        purchased_ids = set()

        is_student = False
        admin_usernames = getattr(
            settings,
            "ADMIN_USERNAMES",
            ["programador", "admin", "professor", "professora"],
        )

        if user and isinstance(user, User):
            role = str(getattr(user, "role", "") or "").lower()
            if role in ("student", "aluno"):
                is_student = True
            if role in ("programador", "professor", "admin") or user.username in admin_usernames:
                can_access_all = True
                is_student = True

            if not can_access_all:
                try:
                    from apps.payments.models import PremiumPurchase, Order

                    purchased_ids.update(
                        str(cid)
                        for cid in PremiumPurchase.objects.filter(
                            username=user.username,
                            status__in=["confirmed", "completed", "paid", "approved"],
                        ).values_list("content_id", flat=True)
                    )
                    confirmed_orders = Order.objects.filter(
                        username=user.username,
                        status__in=["confirmed", "paid", "approved"],
                    ).values_list("id", flat=True)
                    if confirmed_orders:
                        from django.db import connection

                        with connection.cursor() as cursor:
                            cursor.execute(
                                "SELECT content_id FROM order_items WHERE order_id = ANY(%s)",
                                [list(confirmed_orders)],
                            )
                            purchased_ids.update(
                                str(row[0]) for row in cursor.fetchall()
                            )
                except Exception as e:
                    logger.warning(
                        f"[Hub] Erro ao buscar compras do usuário {user.username}: {e}"
                    )

        base_url = os.getenv(
            "API_URL", "https://caio007-tati-ai-backend.hf.space"
        ).rstrip("/")

        results = []
        for m in qs:
            thumb = m.thumbnail_url or ""
            if thumb and not thumb.startswith("http"):
                thumb = f"{base_url}/activities/hub/{m.id}/pages/0"
            elif not thumb and m.is_secure:
                thumb = f"{base_url}/activities/hub/{m.id}/pages/0"

            p_student = float(
                m.price_students if m.price_students is not None else (m.price or 0.0)
            )
            p_buyer = float(
                m.price_buyers if m.price_buyers is not None else (m.price or 0.0)
            )
            # Para não aluno / visitante, o preço padrão é price_buyers (R$ 9,99 para Verb Tenses)
            effective_price = p_student if is_student else p_buyer

            results.append(
                {
                    "id": str(m.id),
                    "title": m.title,
                    "description": m.description or "",
                    "price": effective_price,
                    "price_students": p_student,
                    "price_buyers": p_buyer,
                    "type": m.type or "book",
                    "thumbnail_url": thumb or None,
                    "emoji": m.emoji or "📚",
                    "category": m.category or "materials",
                    "is_featured": m.is_featured,
                    "is_secure": m.is_secure,
                    "has_access": can_access_all
                    or (str(m.id) in purchased_ids)
                    or float(effective_price) == 0.0,
                }
            )
        sync_cache_set(cache_key, results, ttl=180)
        return results

    @staticmethod
    def get_content_access(user: Optional[User], content_id: str) -> dict:
        content_id = str(content_id)
        item = PremiumContent.objects.filter(id=content_id).first()
        if not item:
            raise HttpError(404, "Material não encontrado.")

        has_access = False
        if user and isinstance(user, User):
            admin_usernames = getattr(settings, "ADMIN_USERNAMES", ["programador", "admin", "professor", "professora"])
            if user.role in (
                "programador",
                "professor",
                "admin",
                "Admin",
            ) or user.username in admin_usernames:
                has_access = True

            else:
                try:
                    from apps.payments.models import PremiumPurchase, Order

                    has_purchase = PremiumPurchase.objects.filter(
                        username=user.username,
                        content_id=content_id,
                        status__in=["confirmed", "completed", "paid", "approved"],
                    ).exists()
                    has_order = False
                    confirmed_orders = Order.objects.filter(
                        username=user.username,
                        status__in=["confirmed", "paid", "approved"],
                    ).values_list("id", flat=True)
                    if confirmed_orders:
                        from django.db import connection

                        with connection.cursor() as cursor:
                            cursor.execute(
                                "SELECT 1 FROM order_items WHERE order_id = ANY(%s) AND content_id = %s LIMIT 1",
                                [list(confirmed_orders), content_id],
                            )
                            has_order = cursor.fetchone() is not None
                    has_access = has_purchase or has_order
                except Exception as e:
                    logger.warning(f"[Hub] Erro ao validar acesso: {e}")
        else:
            if float(item.price or 0.0) == 0.0:
                has_access = True

        if not has_access and float(item.price or 0.0) > 0:
            raise HttpError(
                403, "Acesso bloqueado. Adquira o material no Hub ou assine o plano."
            )

        # 1. Checa se o material é do tipo documento seguro com páginas
        from apps.activities.secure_document_service import get_client
        import json

        secure_pages = []
        raw_pages = getattr(item, "secure_pages", None)
        if not raw_pages:
            try:
                from django.db import connection

                with connection.cursor() as cursor:
                    cursor.execute(
                        "SELECT secure_pages, processing_status FROM premium_content WHERE id = %s",
                        [content_id],
                    )
                    row = cursor.fetchone()
                    if row and row[0]:
                        raw_pages = row[0]
            except Exception as e:
                logger.warning(f"[Hub] Erro ao buscar secure_pages: {e}")

        if raw_pages:
            if isinstance(raw_pages, str):
                try:
                    secure_pages = json.loads(raw_pages)
                except Exception:
                    secure_pages = []
            elif isinstance(raw_pages, list):
                secure_pages = list(raw_pages)

        # 1.1 Verificação de integridade do cache local de páginas em disco
        media_root = getattr(settings, "MEDIA_ROOT", "/app/media")
        local_dir = os.path.join(media_root, "hub_pages", content_id)
        local_has_pages = False
        if os.path.exists(local_dir):
            try:
                local_has_pages = any(
                    f.startswith("page_") and f.endswith(".webp")
                    for f in os.listdir(local_dir)
                )
            except Exception:
                local_has_pages = False

        # Auto-sync sob demanda: se o material é seguro ou possui content_source e não há páginas geradas / salvas em disco
        has_remote_pages = bool(
            secure_pages and any(isinstance(p, str) and p.startswith("http") for p in secure_pages)
        )
        needs_source_sync = (not secure_pages) or (not has_remote_pages and not local_has_pages)
        if needs_source_sync and (item.content_source or getattr(item, "is_secure", False)):
            try:
                from apps.activities.tasks import sync_material_pages, is_sync_running
                if not is_sync_running(content_id):
                    logger.info(
                        f"[Hub] Auto-sincronizando sob demanda o material '{item.title}' ({content_id})..."
                    )
                    if secure_pages:
                        # Quantidade de páginas já conhecida: aquece o cache local em background.
                        import threading

                        threading.Thread(
                            target=sync_material_pages, args=(item,), daemon=True
                        ).start()
                    else:
                        sync_material_pages(item, force=False)
                sync_ok = False
                if sync_ok:
                    item.refresh_from_db()
                    raw_pages = getattr(item, "secure_pages", None)
                    if raw_pages:
                        if isinstance(raw_pages, str):
                            try:
                                secure_pages = json.loads(raw_pages)
                            except Exception:
                                secure_pages = []
                        elif isinstance(raw_pages, list):
                            secure_pages = list(raw_pages)
            except Exception as sync_err:
                logger.warning(
                    f"[Hub] Erro na auto-sincronização do material {content_id}: {sync_err}"
                )

        external_links = []
        if (
            secure_pages
            and isinstance(secure_pages[-1], str)
            and secure_pages[-1].startswith('{"external_links"')
        ):
            try:
                meta = json.loads(secure_pages.pop())
                external_links = meta.get("external_links", [])
            except Exception:
                pass

        if secure_pages:
            base_url = os.getenv(
                "API_URL", "https://caio007-tati-ai-backend.hf.space"
            ).rstrip("/")
            token_param = ""
            if user:
                from apps.authentication.security import create_hub_page_token
                user_email = getattr(user, "email", "") or getattr(user, "username", "")
                page_token = create_hub_page_token(
                    username=user.username,
                    content_id=content_id,
                    email=user_email,
                    expires_minutes=120,
                )
                token_param = f"?token={page_token}"
            page_urls = [
                f"{base_url}/activities/hub/{content_id}/pages/{i}{token_param}"
                for i in range(len(secure_pages))
            ]
            return {
                "type": "secure_images",
                "pages": page_urls,
                "total_pages": len(page_urls),
                "is_secure_viewer": True,
                "title": item.title,
                "external_links": external_links,
                "has_access": True,
                "processing_status": getattr(item, "processing_status", "ready"),
            }

        # Se ainda está processando conversão de páginas em background
        if getattr(item, "is_secure", False) and getattr(item, "processing_status", "") == "processing":
            return {
                "type": "secure_images",
                "pages": [],
                "total_pages": 0,
                "is_secure_viewer": True,
                "title": item.title,
                "external_links": [],
                "has_access": True,
                "processing_status": "processing",
            }

        # 2. Se for arquivo direto (PPTX, PDF no Storage)
        source = item.content_source or item.preview_path or ""
        if source and not source.startswith("http"):
            try:
                db = get_client()
                res = db.storage.from_("module-files").create_signed_url(source, 3600)
                if res and isinstance(res, dict) and res.get("signedURL"):
                    source = res["signedURL"]
            except Exception as e:
                logger.warning(f"[Hub] Erro ao gerar signed URL para {source}: {e}")

        return {
            "url": source,
            "type": "direct",
            "title": item.title,
            "has_access": True,
            "is_secure_viewer": False,
            "is_secure": bool(item.is_secure),
        }

    @classmethod
    def process_checkout(cls, user: Optional[User], payload: dict) -> dict:
        content_id = payload.get("content_id")
        item = PremiumContent.objects.filter(id=content_id).first()
        if not item:
            raise HttpError(404, "Material não encontrado.")

        clean_email = (
            (payload.get("email") or getattr(user, "email", "") or "").strip().lower()
        )
        clean_name = (payload.get("name") or getattr(user, "name", "") or "").strip()
        raw_doc = "".join(
            filter(
                str.isdigit,
                str(
                    payload.get("cpf")
                    or getattr(user, "cpf", "")
                    or getattr(user, "cpf_cnpj", "")
                    or ""
                ),
            )
        )
        billing_type = str(payload.get("billingType") or "PIX").upper()

        if user and isinstance(user, User):
            target_user = user
        else:
            target_user = User.objects.filter(email=clean_email).first()
            if not target_user:
                base_username = clean_email.split("@")[0] if clean_email else "buyer"
                username = f"hub_{base_username}_{datetime.now().strftime('%H%M%S')}"
                target_user = User.objects.create(
                    username=username,
                    name=clean_name or username,
                    email=clean_email,
                    role="buyer",
                    cpf=raw_doc,
                    cpf_cnpj=raw_doc,
                )

        role = getattr(target_user, "role", "buyer")
        if role != "buyer":
            price = float(item.price_students or item.price or 0.0)
        else:
            price = float(item.price_buyers or item.price or 0.0)

        if price <= 0:
            raise HttpError(400, "Material sem preço configurado para compra.")

        from apps.payments.services import MercadoPagoService
        import uuid

        if billing_type == "PIX":
            from apps.payments.schemas import CreatePixInput

            pix_in = CreatePixInput(
                amount=price,
                description=f"Material Hub: {item.title}",
                target_id=str(item.id),
                target_type="hub",
            )
            pix_res = MercadoPagoService.create_pix_payment(target_user, pix_in)

            order_id = uuid.uuid4()
            from django.db import connection

            with connection.cursor() as cursor:
                cursor.execute(
                    "INSERT INTO orders (id, username, total_amount, status, payment_method, asaas_id, created_at) VALUES (%s, %s, %s, %s, %s, %s, NOW())",
                    [
                        order_id,
                        target_user.username,
                        price,
                        "pending",
                        "PIX",
                        pix_res.payment_id,
                    ],
                )
                cursor.execute(
                    "INSERT INTO order_items (id, order_id, content_id, price, created_at) VALUES (%s, %s, %s, %s, NOW())",
                    [uuid.uuid4(), order_id, item.id, price],
                )

            from apps.authentication.services import AuthService

            token_res = AuthService.build_token_response(target_user)
            user_data = {
                "id": str(target_user.id),
                "username": target_user.username,
                "email": target_user.email or "",
                "name": target_user.name or target_user.username,
                "role": target_user.role or "buyer",
                "level": getattr(target_user, "level", "beginner"),
            }

            return {
                "orderId": str(order_id),
                "paymentId": str(pix_res.payment_id),
                "invoiceUrl": pix_res.ticket_url,
                "pix": {
                    "qrCode": pix_res.qr_code_base64 or pix_res.qr_code,
                    "copyPaste": pix_res.qr_code,
                },
                "username": target_user.username,
                "password": None,
                "token": token_res.access_token,
                "access_token": token_res.access_token,
                "user": user_data,
            }
        else:
            from apps.payments.schemas import CreatePreferenceInput

            pref_in = CreatePreferenceInput(
                amount=price,
                title=f"Material Hub: {item.title}",
                target_id=str(item.id),
                target_type="hub",
            )
            pref_res = MercadoPagoService.create_preference(target_user, pref_in)

            order_id = uuid.uuid4()
            from django.db import connection

            with connection.cursor() as cursor:
                cursor.execute(
                    "INSERT INTO orders (id, username, total_amount, status, payment_method, asaas_id, created_at) VALUES (%s, %s, %s, %s, %s, %s, NOW())",
                    [
                        order_id,
                        target_user.username,
                        price,
                        "pending",
                        "DEBIT_CARD",
                        pref_res.preference_id,
                    ],
                )
                cursor.execute(
                    "INSERT INTO order_items (id, order_id, content_id, price, created_at) VALUES (%s, %s, %s, %s, NOW())",
                    [uuid.uuid4(), order_id, item.id, price],
                )

            from apps.authentication.services import AuthService

            token_res = AuthService.build_token_response(target_user)
            user_data = {
                "id": str(target_user.id),
                "username": target_user.username,
                "email": target_user.email or "",
                "name": target_user.name or target_user.username,
                "role": target_user.role or "buyer",
                "level": getattr(target_user, "level", "beginner"),
            }

            return {
                "orderId": str(order_id),
                "paymentId": str(pref_res.preference_id),
                "invoiceUrl": pref_res.init_point or pref_res.sandbox_init_point,
                "pix": None,
                "username": target_user.username,
                "password": None,
                "token": token_res.access_token,
                "access_token": token_res.access_token,
                "user": user_data,
            }

    @classmethod
    def cancel_checkout(cls, user: User, payment_id: str) -> dict:
        from django.db import connection

        payment_id = str(payment_id).strip()
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT username, status FROM orders WHERE asaas_id = %s LIMIT 1",
                [payment_id],
            )
            order_row = cursor.fetchone()

        if not order_row:
            raise HttpError(404, "Pedido não encontrado.")

        order_username, order_status = order_row[0], order_row[1]
        is_owner = bool(user and hasattr(user, "username") and user.username == order_username)
        is_staff = getattr(user, "is_teacher", False) or getattr(user, "is_staff", False)

        if not is_owner and not is_staff:
            raise HttpError(403, "Acesso não autorizado para cancelar este pedido.")

        if order_status == "confirmed":
            raise HttpError(400, "Não é possível cancelar um pedido já aprovado e confirmado.")

        with connection.cursor() as cursor:
            cursor.execute(
                "UPDATE orders SET status = 'cancelled' WHERE asaas_id = %s AND status != 'confirmed'",
                [payment_id],
            )
        return {"ok": True, "message": "Pedido cancelado com sucesso."}

    @classmethod
    def get_checkout_status(cls, payment_id: str) -> dict:
        from apps.payments.services import MercadoPagoService
        import uuid

        status_res = MercadoPagoService.get_payment_status(payment_id)
        if status_res.is_approved:
            from django.db import connection

            with connection.cursor() as cursor:
                cursor.execute(
                    "UPDATE orders SET status = 'confirmed', confirmed_at = NOW() WHERE asaas_id = %s",
                    [payment_id],
                )
                cursor.execute(
                    "SELECT username, id FROM orders WHERE asaas_id = %s LIMIT 1",
                    [payment_id],
                )
                row = cursor.fetchone()
                if row:
                    uname, o_id = row
                    cursor.execute(
                        "SELECT content_id FROM order_items WHERE order_id = %s", [o_id]
                    )
                    for i_row in cursor.fetchall():
                        cid = i_row[0]
                        cursor.execute(
                            "INSERT INTO premium_purchases (id, username, content_id, status, asaas_payment_id, created_at) VALUES (%s, %s, %s, %s, %s, NOW()) ON CONFLICT DO NOTHING",
                            [uuid.uuid4(), uname, cid, "confirmed", payment_id],
                        )
        return {
            "status": "confirmed" if status_res.is_approved else status_res.status,
            "is_approved": status_res.is_approved,
            "paymentId": payment_id,
        }

    @staticmethod
    def get_user_orders(user: Any) -> list[dict]:
        if not user or not hasattr(user, "username"):
            return []
        try:
            from apps.payments.models import Order
            from django.db import connection

            orders = Order.objects.filter(username=user.username).order_by("-created_at")
            if not orders.exists():
                return []

            order_ids = [o.id for o in orders]
            items_by_order = defaultdict(list)
            content_titles = dict(PremiumContent.objects.values_list("id", "title"))

            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT order_id, content_id, price FROM order_items WHERE order_id = ANY(%s)",
                    [order_ids],
                )
                for o_id, c_id, price in cursor.fetchall():
                    title = content_titles.get(c_id, "Digital Material")
                    items_by_order[str(o_id)].append({
                        "content_id": str(c_id),
                        "price": float(price or 0.0),
                        "title": title,
                    })

            res = []
            for o in orders:
                res.append({
                    "id": str(o.id),
                    "status": o.status,
                    "total_amount": float(o.total_amount or 0.0),
                    "payment_method": o.payment_method or "pix",
                    "created_at": o.created_at.isoformat() if o.created_at else None,
                    "items": items_by_order.get(str(o.id), []),
                })
            return res
        except Exception as e:
            logger.warning(f"[Hub] Erro ao buscar pedidos do usuário {getattr(user, 'username', '')}: {e}")
            return []


class SpeechService:
    @classmethod
    def _calibrate_pronunciation_score(
        cls,
        raw_score: float,
        words_out: List[WordResultOut],
        has_portuguese: bool,
    ) -> float:
        """
        Calibra pedagogicamente a pontuação geral da pronúncia:
        - Se contiver português: teto de 30% (fala em português não deve pontuar alto).
        - Se todas as palavras forem corretas e com notas altas (>= 90%) ou média >= 95%:
          a nota geral DEVE ser no mínimo a média das palavras (evitando que 100% nas palavras resulte em 65%).
        - Se média >= 60%: a nota geral não pode ser desproporcionalmente esmagada por um deslize isolado
          (piso de 88% da média).
        """
        if not words_out:
            return round(max(0.0, min(100.0, raw_score)), 1)
        if has_portuguese:
            return round(min(raw_score, 30.0), 1)

        scores = [getattr(w, "score", 0.0) for w in words_out]
        avg_word = sum(scores) / len(scores)
        min_word = min(scores)
        all_correct = all(getattr(w, "accuracy", "") == "correct" for w in words_out)
        all_high = all(s >= 90.0 for s in scores)
        all_good = all(s >= 80.0 for s in scores)

        # 1. Caso perfeito / quase perfeito (ex: 100% em todas ou média >= 95%):
        if (all_correct and all_high) or avg_word >= 95.0:
            calibrated = max(raw_score, round(avg_word, 1))

        # 2. Caso excelente (ex: Tatiana: média >= 85% ou todas as palavras >= 80%):
        # A nota não pode ser deflacionada para a faixa amarela (< 85) e nem ficar abaixo da menor palavra/média
        elif (avg_word >= 85.0 or all_good) and (raw_score < 85.0 or raw_score < min_word):
            calibrated = max(raw_score, round(avg_word, 1))

        # 3. Deflação anômala: nota geral menor que a pior palavra quando todas >= 75%
        elif min_word >= 75.0 and raw_score < min_word:
            calibrated = max(raw_score, round(avg_word, 1))

        # 4. Salvaguarda geral proporcional (piso de 88% da média quando média >= 60%)
        elif avg_word >= 60.0:
            min_score = round(avg_word * 0.88, 1)
            calibrated = max(raw_score, min_score)
        else:
            calibrated = raw_score

        return round(max(0.0, min(100.0, calibrated)), 1)

    @classmethod
    async def verify_pronunciation_async(
        cls,
        target: Optional[str] = None,
        spoken: Optional[str] = None,
        threshold: float = 70.0,
        audio_b64: Optional[str] = None,
        reference_text: Optional[str] = None,
        accent: str = "en-US",
        mode: Optional[str] = None,
    ) -> PronunciationVerifyOut:
        import re
        from apps.chat.audio_service import AudioService

        target_phrase = (reference_text or target or "").strip()
        spoken_phrase = (spoken or "").strip()

        # 🌟 1. Avaliação fonética e gramatical direta via Google Gemini
        if audio_b64:
            try:
                import base64
                from apps.chat.audio_service import detect_audio_mime_type

                raw_b64 = audio_b64.split(",")[-1] if "," in audio_b64 else audio_b64
                audio_bytes = base64.b64decode(raw_b64, validate=True)
                mime_type = detect_audio_mime_type(audio_bytes)

                import time as _t
                from shared.ai_metrics import record_ai_call

                _p_t0 = _t.perf_counter()
                gemini_res = await cls._evaluate_with_gemini_async(
                    audio_bytes=audio_bytes,
                    mime_type=mime_type,
                    target_phrase=target_phrase,
                    accent=accent,
                    mode=mode,
                )
                record_ai_call(
                    feature="pronunciation",
                    provider="gemini",
                    model=os.getenv("GEMINI_AUDIO_MODEL", "gemini-2.5-flash"),
                    latency_ms=(_t.perf_counter() - _p_t0) * 1000.0,
                    ok=bool(gemini_res),
                )

                if gemini_res and isinstance(gemini_res, dict):
                    words_out = [
                        WordResultOut(
                            word=w.get("word", ""),
                            score=float(w.get("score", 0.0)),
                            accuracy=w.get("accuracy", "correct"),
                            tip=w.get("tip"),
                        )
                        for w in gemini_res.get("words", [])
                    ]
                    score = float(gemini_res.get("score", 0.0))

                    # ⚖️ Proteção de proporcionalidade pedagógica no score:
                    if words_out:
                        pt_markers = {
                            "tudo", "voce", "você", "nao", "não", "sim", "como", "esta", "está",
                            "muito", "obrigado", "oi", "ola", "olá", "beleza", "legal", "que",
                            "mais", "para", "com", "mas", "bem", "falar", "tipo", "né"
                        }
                        has_portuguese = any(
                            (w.tip and "português" in w.tip.lower()) or
                            (re.sub(r"[^\w]", "", w.word.lower()) in pt_markers)
                            for w in words_out
                        )
                        calibrated_score = cls._calibrate_pronunciation_score(score, words_out, has_portuguese)
                        if calibrated_score != score:
                            logger.info(
                                f"[SpeechService] Calibrating score from {score} to {calibrated_score} "
                                f"(word avg: {sum(w.score for w in words_out) / len(words_out):.1f})"
                            )
                            score = calibrated_score

                    is_correct = score >= threshold
                    feedback = gemini_res.get("feedback") or "Boa tentativa!"

                    # Remove alucinações sobre gravação incompleta ou áudio cortado quando a fala foi reconhecida
                    if any(phrase in feedback.lower() for phrase in ["áudio cortou", "audio cortou", "gravação foi incompleta", "gravacao foi incompleta", "áudio incompleto", "audio incompleto"]):
                        clean_fb = re.sub(
                            r"(?:Hello!\s*)?(?:Teacher Tati aqui\.\s*)?(?:O áudio cortou no final ou a gravação foi incompleta|O áudio cortou|A gravação foi incompleta),?\s*(?:mas\s*)?",
                            "",
                            feedback,
                            flags=re.IGNORECASE
                        ).strip()
                        if clean_fb:
                            feedback = clean_fb[0].upper() + clean_fb[1:]
                        else:
                            feedback = "Excelente pronúncia! Frase clara, natural e bem articulada."

                    if score >= 85.0 and any(m in feedback.lower() for m in ["boa tentativa", "continue praticando o ritmo", "soou confusa", "bom esforço"]):
                        feedback = "Excelente pronúncia! Muito clara, natural e bem articulada."
                    pedagogical_tip = gemini_res.get("pedagogical_tip") or ""
                    suggested_sentence = gemini_res.get("suggested_sentence") or ""
                    transcription = gemini_res.get("transcription") or ""

                    correct_audio = ""
                    tts_text = target_phrase or suggested_sentence or transcription
                    if tts_text:
                        try:
                            correct_audio = await AudioService.text_to_speech_async(tts_text, accent=accent)
                        except Exception as tts_err:
                            logger.warning(f"Error generating correct audio TTS: {tts_err}")


                    return PronunciationVerifyOut(
                        score=score,
                        transcription=transcription,
                        words=words_out,
                        feedback=feedback,
                        pedagogical_tip=pedagogical_tip,
                        suggested_sentence=suggested_sentence,
                        correct_audio=correct_audio,
                        target=target_phrase or suggested_sentence,
                        recognized=transcription,
                        is_correct=is_correct,
                        metadata={
                            "accuracy_score": score,
                            "fluency_score": score,
                            "evaluator": "gemini-multimodal",
                            "free_speech": not bool(target_phrase),
                            "suggested_sentence": suggested_sentence,
                        },
                    )
            except Exception as e:
                logger.warning(
                    f"[SpeechService] Erro no fluxo Gemini multimodal, usando fallback: {e}"
                )

        # 🔄 2. Fallback resiliente (caso não haja áudio ou o Gemini esteja inacessível)
        if audio_b64 and not spoken_phrase:
            try:
                spoken_phrase = await AudioService.transcribe_audio_async(
                    audio_b64,
                    prompt=f"English pronunciation practice of sentence: {target_phrase}" if target_phrase else "English speech verbatim transcription.",
                    language="en",
                ) or ""
            except Exception as e:
                logger.warning(f"Error transcribing pronunciation audio: {e}")
                spoken_phrase = ""

        clean_target = re.sub(r"[^\w\s]", "", target_phrase.lower()).strip()
        clean_spoken = re.sub(r"[^\w\s]", "", spoken_phrase.lower()).strip()

        target_words = (
            target_phrase.split()
            if target_phrase
            else (spoken_phrase.split() if spoken_phrase else [])
        )
        spoken_words = spoken_phrase.split() if spoken_phrase else []

        words_out = []
        for tw in target_words:
            clean_tw = re.sub(r"[^\w\s]", "", tw.lower())
            best_match = 0.0
            for sw in spoken_words:
                clean_sw = re.sub(r"[^\w\s]", "", sw.lower())
                m = difflib.SequenceMatcher(None, clean_tw, clean_sw).ratio()
                if m > best_match:
                    best_match = m

            w_score = round(best_match * 100, 1)
            words_out.append(
                WordResultOut(
                    word=tw,
                    score=w_score,
                    accuracy="correct" if w_score >= 65.0 else "incorrect",
                )
            )

        # Detecção de marcadores em português e frases desconexas no fallback
        pt_markers = {
            "tudo", "voce", "você", "nao", "não", "sim", "como", "esta", "está",
            "muito", "obrigado", "oi", "ola", "olá", "beleza", "legal", "que",
            "mais", "para", "com", "mas", "bem", "falar", "tipo", "né"
        }
        spoken_tokens_lower = set(clean_spoken.split())
        has_pt_word = bool(spoken_tokens_lower.intersection(pt_markers))

        feedback = ""
        pedagogical_tip = ""
        suggested_sentence = ""

        if clean_target and clean_spoken:
            ratio = difflib.SequenceMatcher(None, clean_target, clean_spoken).ratio()
            score = round(ratio * 100, 1)
            if has_pt_word:
                score = min(score, 30.0)
        elif not clean_target and clean_spoken:
            if has_pt_word:
                score = 25.0
                feedback = "Atenção: você usou palavras em português na sua fala livre! Tente formular a frase 100% em inglês."
                pedagogical_tip = "Evite misturar termos como 'tudo' ou 'né' em frases em inglês para que sua fala soe natural e compreensível."
            elif len(spoken_words) < 2:
                score = 50.0
                feedback = "Fala muito curta. Pratique frases completas em inglês para uma avaliação fonética mais detalhada."
            else:
                avg_spoken = (sum(w.score for w in words_out) / len(words_out)) if words_out else 85.0
                score = round(avg_spoken, 1)
                feedback = "Excelente fala livre! Vocabulário em inglês bem articulado."
        else:
            score = 0.0
            feedback = "Áudio não compreendido com clareza. Tente falar novamente."

        # ⚖️ Proteção e calibração pedagógica no fallback
        if words_out:
            calibrated_score = cls._calibrate_pronunciation_score(score, words_out, has_pt_word)
            if calibrated_score != score:
                logger.info(
                    f"[SpeechService Fallback] Calibrating score from {score} to {calibrated_score} "
                    f"(word avg: {sum(w.score for w in words_out) / len(words_out):.1f})"
                )
                score = calibrated_score

        is_correct = score >= threshold

        if not feedback or (score >= 90.0 and any(m in feedback.lower() for m in ["boa tentativa", "continue praticando", "soou confusa"])):
            if score >= 85:
                feedback = (
                    "Excelente pronúncia! Muito clara, natural e bem articulada."
                )
            elif score >= 60:
                feedback = "Boa tentativa! Continue praticando o ritmo e a pronúncia das palavras."
            else:
                feedback = "A frase soou confusa ou divergiu do esperado. Ouça o áudio da Teacher Tati e repita."

        correct_audio = ""
        tts_text = target_phrase or suggested_sentence or spoken_phrase
        if tts_text:
            try:
                correct_audio = await AudioService.text_to_speech_async(tts_text, accent=accent)
            except Exception as e:
                logger.warning(f"Error generating correct audio TTS: {e}")

        return PronunciationVerifyOut(
            score=score,
            transcription=spoken_phrase,
            words=words_out,
            feedback=feedback,
            pedagogical_tip=pedagogical_tip,
            suggested_sentence=suggested_sentence,
            correct_audio=correct_audio,
            target=target_phrase or suggested_sentence,
            recognized=spoken_phrase,
            is_correct=is_correct,
            metadata={
                "accuracy_score": score,
                "fluency_score": max(40.0, score),
                "free_speech": not bool(target_phrase),
            },
        )

    @classmethod
    def verify_pronunciation(
        cls,
        target: Optional[str] = None,
        spoken: Optional[str] = None,
        threshold: float = 70.0,
        audio_b64: Optional[str] = None,
        reference_text: Optional[str] = None,
        accent: str = "en-US",
        mode: Optional[str] = None,
    ) -> PronunciationVerifyOut:
        try:
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                loop = None

            if loop and loop.is_running():
                import concurrent.futures
                with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                    future = pool.submit(
                        lambda: asyncio.run(
                            cls.verify_pronunciation_async(
                                target=target,
                                spoken=spoken,
                                threshold=threshold,
                                audio_b64=audio_b64,
                                reference_text=reference_text,
                                accent=accent,
                                mode=mode,
                            )
                        )
                    )
                    return future.result(timeout=30)
            else:
                return async_to_sync(cls.verify_pronunciation_async)(
                    target=target,
                    spoken=spoken,
                    threshold=threshold,
                    audio_b64=audio_b64,
                    reference_text=reference_text,
                    accent=accent,
                    mode=mode,
                )
        except Exception as e:
            logger.error(f"[SpeechService] Erro ao verificar pronúncia: {e}", exc_info=True)
            target_str = (reference_text or target or "").strip()
            return PronunciationVerifyOut(
                score=0.0,
                transcription=spoken or "",
                words=[],
                feedback="Could not evaluate pronunciation at this moment. Please try again.",
                correct_audio="",
                target=target_str,
                recognized=spoken or "",
                is_correct=False,
                metadata={"accuracy_score": 0.0, "fluency_score": 0.0},
            )

    @classmethod
    async def _evaluate_with_gemini_async(
        cls,
        audio_bytes: bytes,
        mime_type: str,
        target_phrase: str = "",
        accent: str = "en-US",
        mode: Optional[str] = None,
    ) -> Optional[dict]:
        from apps.chat.audio_service import get_gemini_client
        import json

        client = get_gemini_client()
        if not client:
            return None

        clean_target = (target_phrase or "").strip()
        if mode == "write" and clean_target:
            base_prompt = PromptManager.get_prompt("pronunciation_write", target_phrase=clean_target)
        elif clean_target:
            base_prompt = PromptManager.get_prompt("pronunciation_teacher", target_phrase=clean_target)
        else:
            base_prompt = PromptManager.get_prompt("pronunciation_free_speech")

        if accent and accent != "en-US":
            base_prompt += f"\n\nObservação de sotaque preferido pelo aluno: {accent}. Adapte a tolerância fonética ao dialeto correspondente."


        # Prioriza modelo rápido com timeout curto (4.0s) para evitar atraso (fallback Whisper assume se falhar)
        primary_model = os.getenv("GEMINI_AUDIO_MODEL", "gemini-3.5-flash-lite")
        models_to_try = [primary_model] if primary_model else ["gemini-3.5-flash-lite"]

        for model in models_to_try:
            try:
                from google.genai import types
                prompt = base_prompt
                contents = [
                    types.Part.from_bytes(data=audio_bytes, mime_type=mime_type),
                    prompt,
                ]
                config = types.GenerateContentConfig(
                    temperature=0.2,
                    response_mime_type="application/json",
                )
                resp = await asyncio.wait_for(
                    client.aio.models.generate_content(
                        model=model,
                        contents=contents,
                        config=config,
                    ),
                    timeout=4.0,
                )

                if resp and resp.text:
                    parsed = json.loads(resp.text.strip())
                    if isinstance(parsed, dict) and "score" in parsed:
                        return parsed
            except Exception as e:
                err_str = str(e).lower()
                logger.warning(f"[SpeechService] Tentativa Gemini multimodal ({model}) falhou ({type(e).__name__}): {e}")
                # Se for erro de quota (429/RESOURCE_EXHAUSTED) ou timeout, sai imediatamente para fallback Whisper
                if "429" in err_str or "quota" in err_str or "resource_exhausted" in err_str or isinstance(e, asyncio.TimeoutError):
                    logger.info("[SpeechService] Gemini indisponível/sem cota. Indo direto para Whisper.")
                    break
        return None



class SubmissionService:
    @staticmethod
    def get_user_submissions(username: str) -> list[dict]:
        from django.db.models import Q
        from django.contrib.auth import get_user_model
        from shared.cache import sync_cache_get, sync_cache_set

        uname_low = str(username or "").strip().lower()
        cache_key = f"user_submissions_{uname_low}" if uname_low else ""
        if cache_key:
            cached = sync_cache_get(cache_key)
            if isinstance(cached, list):
                return cached

        User = get_user_model()
        user_obj = (
            User.objects.filter(Q(username=username) | Q(email=username))
            .only("username", "email")
            .first()
        )
        query = Q(username=username)
        if user_obj:
            query = query | Q(username=user_obj.username)
            if user_obj.email:
                query = query | Q(username=user_obj.email)

        subs = list(
            ActivitySubmission.objects.filter(query)
            .only(
                "id",
                "module_id",
                "activity_type",
                "score",
                "status",
                "metadata",
                "created_at",
            )
            .order_by("-created_at")
        )
        res = []
        for s in subs:
            meta = s.metadata if isinstance(s.metadata, dict) else {}
            ver = meta.get("verification") if isinstance(meta.get("verification"), dict) else {}
            ver_status = str(
                ver.get("status")
                or meta.get("verification_status")
                or ("pending_review" if s.status == "pending_review" else "legacy")
            )
            res.append(
                {
                    "id": str(s.id),
                    "activity_id": meta.get("activity_id")
                    or (str(s.module_id) if s.module_id else str(s.id)),
                    "module_id": str(s.module_id) if s.module_id else None,
                    "activity_type": s.activity_type,
                    "score": s.score,
                    "status": s.status,
                    "verification_status": ver_status,
                    "verification_method": ver.get("method") or meta.get("verification_method") or "",
                    "proof_id": ver.get("proof_id") or meta.get("proof_id") or "",
                    "proof_image_url": ver.get("proof_image_url") or meta.get("proof_image_url") or "",
                    "metadata": meta,
                    "created_at": s.created_at.isoformat() if s.created_at else None,
                }
            )
        if cache_key:
            sync_cache_set(cache_key, res, ttl=120)
        return res

    @staticmethod
    def submit_activity(
        user: Optional[User],
        data: dict,
        *,
        enforce_verification: bool = False,
        _verified_bypass: bool = False,
    ) -> dict:
        username = user.username if user and isinstance(user, User) else "aluno"
        activity_id = data.get("activity_id") or data.get("module_id") or ""
        activity_type = data.get("activity_type", "exercise")
        score = int(data.get("score", 100))
        metadata = data.get("metadata") or data.get("details") or {}
        if activity_id and "activity_id" not in metadata:
            metadata["activity_id"] = str(activity_id)

        target_url = metadata.get("url") or str(activity_id)
        target_slug = metadata.get("slug") or str(activity_id)
        target_id = metadata.get("id") or str(activity_id)
        if target_id and "id" not in metadata:
            metadata["id"] = str(target_id)

        status_req = (
            metadata.get("status")
            or data.get("status")
            or ("completed" if score > 0 else "pending")
        )

        if not user or not isinstance(user, User):
            from django.contrib.auth import get_user_model
            U = get_user_model()
            user = U.objects.filter(username=username).first()

        # Bloqueio real antifraude: impede aluno de marcar atividade externa concluída direto via POST /activities/submissions
        if enforce_verification and not _verified_bypass and status_req != "pending" and score > 0:
            from .verification_service import ActivityVerificationService

            if ActivityVerificationService.is_student_verification_required(user, activity_type, metadata):
                raise HttpError(
                    403,
                    "Verificação obrigatória: conclua o exercício dentro do sistema ou envie o comprovante (print) para ganhar +25 XP.",
                )

        # 1. Se for marcar como PENDENTE (Reverter)
        if status_req == "pending" or score <= 0:
            from django.db.models import Q

            matching_subs = list(
                ActivitySubmission.objects.filter(
                    Q(username=username)
                    & (
                        Q(metadata__activity_id=str(activity_id))
                        | Q(metadata__id=str(target_id))
                        | Q(metadata__url=target_url)
                        | Q(metadata__slug=target_slug)
                    )
                )
            )

            # Determina os pontos a subtrair baseado no que foi concedido anteriormente
            deduct_amount = 0
            for sub in matching_subs:
                meta = sub.metadata if isinstance(sub.metadata, dict) else {}
                pts = meta.get("points_awarded")
                if pts is None and sub.score > 0:
                    pts = 25
                if pts:
                    deduct_amount += int(pts)

            if not deduct_amount and matching_subs:
                deduct_amount = 25

            if deduct_amount > 0 and user and isinstance(user, User):
                XPService.deduct_xp(user, deduct_amount, f"Reversão da atividade {activity_type}")

            ActivitySubmission.objects.filter(
                Q(username=username)
                & (
                    Q(metadata__activity_id=str(activity_id))
                    | Q(metadata__id=str(target_id))
                    | Q(metadata__url=target_url)
                    | Q(metadata__slug=target_slug)
                )
            ).delete()

            cache.delete(f"user_goals_{username}")
            cache.delete(f"user_trail_{username}")
            cache.delete(f"user_trail_{str(username).strip().lower()}")
            from shared.cache import (
                invalidate_dashboard_reports_caches,
                invalidate_exam_caches,
                invalidate_user_submissions_cache,
            )

            invalidate_user_submissions_cache(username)
            invalidate_dashboard_reports_caches(username)
            invalidate_exam_caches(username)

            total_xp = user.total_xp if user and isinstance(user, User) else 0
            streak_count = user.streak_count if user and isinstance(user, User) else 0

            return {
                "success": True,
                "status": "pending",
                "message": "Atividade revertida para pendente e pontuação subtraída.",
                "xp_earned": -deduct_amount,
                "new_total_xp": total_xp,
                "streak_count": streak_count,
            }

        # 2. Se for marcar como CONCLUÍDO
        from django.db.models import Q

        # Verifica se esta atividade já havia sido marcada como concluída anteriormente
        existing_completed = list(
            ActivitySubmission.objects.filter(
                Q(username=username)
                & (
                    Q(metadata__activity_id=str(activity_id))
                    | Q(metadata__id=str(target_id))
                    | Q(metadata__url=target_url)
                    | Q(metadata__slug=target_slug)
                )
                & Q(status="completed")
            )
        )
        already_completed = len(existing_completed) > 0
        previous_points = None
        if already_completed:
            prev_meta = existing_completed[0].metadata if isinstance(existing_completed[0].metadata, dict) else {}
            if prev_meta.get("points_awarded") is not None:
                previous_points = int(prev_meta["points_awarded"])

        ActivitySubmission.objects.filter(
            Q(username=username)
            & (
                Q(metadata__activity_id=str(activity_id))
                | Q(metadata__id=str(target_id))
                | Q(metadata__url=target_url)
                | Q(metadata__slug=target_slug)
            )
        ).delete()

        # Diretriz Teacher Tatiana: 25 pontos base para cada atividade concluída
        # Multiplicador 2x se o Objetivo da Semana já foi concluído na semana vigente
        from apps.users.services import GoalService
        is_weekly_completed = GoalService.is_weekly_goal_completed(user) if user and isinstance(user, User) else False
        multiplier = 2 if is_weekly_completed else 1

        base_xp = 25 if score >= 70 else 5
        calculated_xp = base_xp * multiplier
        metadata["points_awarded"] = previous_points if (already_completed and previous_points is not None) else calculated_xp
        metadata["multiplier_applied"] = multiplier

        actual_xp_earned = 0
        if user and isinstance(user, User):
            # Apenas concede novos XP se o aluno ainda não havia concluído esta atividade antes (ou após reverter para pendente)
            if not already_completed:
                XPService.award_xp(user, calculated_xp, f"Atividade {activity_type}")
                actual_xp_earned = calculated_xp
            StreakService.record_activity(user)

        submission = ActivitySubmission.objects.create(
            username=username,
            activity_type=activity_type,
            score=score,
            status="completed",
            metadata=metadata,
        )

        # Invalida cache de metas e trilha do usuário
        cache.delete(f"user_goals_{username}")
        cache.delete(f"user_trail_{username}")

        # Bônus único de conclusão do Objetivo da Semana
        weekly_bonus_awarded = False
        if user and isinstance(user, User) and not is_weekly_completed:
            # Verifica se completou agora com esta submissão
            if GoalService.is_weekly_goal_completed(user):
                week_key = GoalService.get_current_week_key()
                xp_data = user.xp_data if isinstance(user.xp_data, dict) else {}
                bonuses = list(xp_data.get("weekly_goal_bonuses") or [])
                if week_key not in bonuses:
                    bonuses.append(week_key)
                    xp_data["weekly_goal_bonuses"] = bonuses
                    user.xp_data = xp_data
                    user.save(update_fields=["xp_data"])
                    XPService.award_xp(user, 100, f"Bônus de conclusão do Objetivo da Semana ({week_key})")
                    weekly_bonus_awarded = True

        total_xp = user.total_xp if user and isinstance(user, User) else 25
        streak_count = user.streak_count if user and isinstance(user, User) else 1

        trophies_earned, total_trophies = 0, 50
        if user and isinstance(user, User):
            try:
                trophies_earned, total_trophies = TrophyService.get_unlocked_trophies_count(user)
            except Exception:
                pass

        cache.delete(f"user_trail_{username}")
        cache.delete(f"user_trail_{str(username).strip().lower()}")
        from shared.cache import (
            invalidate_dashboard_reports_caches,
            invalidate_exam_caches,
            invalidate_user_submissions_cache,
        )

        invalidate_user_submissions_cache(username)
        invalidate_dashboard_reports_caches(username)
        invalidate_exam_caches(username)

        # Auto-sync matching Learning Trail step + broadcast live WebSocket updates across the platform
        try:
            from apps.notifications.websocket import notify_all_users, notify_teacher, notify_user

            if user and isinstance(user, User):
                from apps.users.learning_trails import LearningTrailService
                LearningTrailService.sync_activity_completion_to_trail(user, metadata)

            notify_user(
                username,
                "user_stats_updated",
                {
                    "username": username,
                    "total_xp": total_xp,
                    "current_streak": streak_count,
                    "xp_earned": actual_xp_earned,
                    "trophies_earned": trophies_earned,
                },
            )
            notify_all_users(
                "competition_updated",
                {"username": username, "total_xp": total_xp, "current_streak": streak_count},
            )
            notify_teacher(
                "dashboard_updated",
                {
                    "section": "reports",
                    "action": "activity_submitted",
                    "username": username,
                    "activity_type": activity_type,
                },
            )
        except Exception:
            pass

        return {
            "success": True,
            "id": str(submission.id),
            "submission_id": str(submission.id),
            "xp_earned": actual_xp_earned,
            "multiplier": multiplier,
            "weekly_bonus_awarded": weekly_bonus_awarded,
            "new_total_xp": total_xp,
            "streak_count": streak_count,
            "current_streak": streak_count,
            "trophies_earned": trophies_earned,
            "total_trophies": total_trophies,
            "status": "completed",
        }


class ExternalContentService:
    DATA_DIR = os.path.join(os.path.dirname(__file__), "data")
    TE_LEVELS = ["A1", "A2", "B1", "B2", "C1", "C2"]
    TE_CATEGORIES = {
        "grammar": "grammar-points",
        "vocabulary": "vocabulary",
        "listening": "listening",
        "reading": "reading",
    }
    # Cache em RAM do processo Python (TTL 7 dias + validação de mtime do arquivo) sem consumir Redis
    _JSON_FILE_CACHE: dict[str, tuple[float, Any]] = {}
    _RESULT_CACHE: dict[tuple, tuple[float, float, Any]] = {}
    _TTL_SECONDS = 7 * 86400

    @classmethod
    def _load_json_cached(cls, data_file: str) -> tuple[float, Any]:
        import json

        mtime = os.path.getmtime(data_file)
        cached = cls._JSON_FILE_CACHE.get(data_file)
        if cached and cached[0] == mtime:
            return mtime, cached[1]
        with open(data_file, "r", encoding="utf-8") as f:
            parsed = json.load(f)
        cls._JSON_FILE_CACHE[data_file] = (mtime, parsed)
        return mtime, parsed

    @classmethod
    def get_test_english_content(
        cls, level: str = "A1", category: str = "grammar"
    ) -> dict:
        import time as _time

        data_file = os.path.join(cls.DATA_DIR, "te_english_data.json")
        if not os.path.exists(data_file):
            return {"success": True, "level": level, "category": category, "items": []}

        mtime = os.path.getmtime(data_file)
        cache_key = ("te", (level or "a1").strip().lower(), (category or "grammar").strip().lower())
        now_ts = _time.monotonic()
        hit = cls._RESULT_CACHE.get(cache_key)
        if hit and hit[0] == mtime and hit[1] > now_ts:
            return hit[2]

        _, data = cls._load_json_cached(data_file)

        cat = category.lower()
        cat_slug = cls.TE_CATEGORIES.get(cat, cat)
        cat_data = data.get(cat, {})

        enriched = []
        if level.lower() in ("all", "any"):
            for lvl in ["A1", "A2", "B1", "B2", "C1"]:
                lvl_path = "b1-b2" if lvl == "B1" else lvl.lower()
                for it in cat_data.get(lvl, []):
                    slug = it.get("slug", "")
                    if slug in ("grammar-points", "vocabulary", "listening", "reading", ""):
                        slug = it.get("title", "").lower().replace(":", "").replace("'", "").replace("?", "").replace(" ", "-")
                    url = it.get("url") or f"https://test-english.com/{cat_slug}/{lvl_path}/{slug}/"
                    enriched.append({**it, "url": url, "level": lvl})
                if lvl == "B1":
                    for it in (cat_data.get("B1+") or cat_data.get("B1-B2") or []):
                        slug = it.get("slug", "")
                        if slug in ("grammar-points", "vocabulary", "listening", "reading", ""):
                            slug = it.get("title", "").lower().replace(":", "").replace("'", "").replace("?", "").replace(" ", "-")
                        url = it.get("url") or f"https://test-english.com/{cat_slug}/b1-b2/{slug}/"
                        enriched.append({**it, "url": url, "level": "B1"})
        else:
            level_code = level.upper().strip()
            items = list(cat_data.get(level_code) or [])
            if level_code == "B1":
                items.extend(cat_data.get("B1+") or cat_data.get("B1-B2") or [])
            elif level_code == "C2" and not items:
                items = list(cat_data.get("C1") or [])

            lvl_path = "b1-b2" if level_code in ("B1", "B1+", "B1-PLUS", "B1-B2") else level_code.lower()
            for it in items:
                slug = it.get("slug", "")
                if slug in ("grammar-points", "vocabulary", "listening", "reading", ""):
                    slug = it.get("title", "").lower().replace(":", "").replace("'", "").replace("?", "").replace(" ", "-")
                url = it.get("url") or f"https://test-english.com/{cat_slug}/{lvl_path}/{slug}/"
                enriched.append({**it, "url": url, "level": level_code})

        res = {
            "success": True,
            "level": level,
            "category": category,
            "items": enriched,
            "source": "test-english.com",
        }
        cls._RESULT_CACHE[cache_key] = (mtime, now_ts + cls._TTL_SECONDS, res)
        return res

    @classmethod
    def get_liveworksheets_content(
        cls, level: str = "A1", category: str = "general"
    ) -> dict:
        import time as _time

        data_file = os.path.join(cls.DATA_DIR, "liveworksheets_data.json")
        if not os.path.exists(data_file):
            return {
                "success": True,
                "level": level,
                "category": category,
                "items": [],
                "worksheets": [],
            }

        mtime = os.path.getmtime(data_file)
        cache_key = ("lw", (level or "a1").strip().lower(), (category or "general").strip().lower())
        now_ts = _time.monotonic()
        hit = cls._RESULT_CACHE.get(cache_key)
        if hit and hit[0] == mtime and hit[1] > now_ts:
            return hit[2]

        _, data = cls._load_json_cached(data_file)

        cat = category.lower() if category.lower() in data else "grammar"
        cat_data = data.get(cat, {})
        lw_levels = ["A1", "A2", "B1", "B2", "C1", "C2"]

        enriched = []
        if level.lower() in ("all", "any"):
            for lvl in lw_levels:
                for it in cat_data.get(lvl, []):
                    item_id = str(it.get("id") or it.get("slug") or "")
                    url = it.get("url") or f"https://www.liveworksheets.com/w/en/english-as-a-second-language-esl/{item_id}"
                    if "/worksheet/en/" in url:
                        url = f"https://www.liveworksheets.com/w/en/english-as-a-second-language-esl/{item_id}"
                    enriched.append({
                        **it,
                        "url": url,
                        "level": lvl,
                        "category": cat,
                        "source": "liveworksheets.com",
                    })
        else:
            level_code = level.upper()
            for it in cat_data.get(level_code, []):
                item_id = str(it.get("id") or it.get("slug") or "")
                url = it.get("url") or f"https://www.liveworksheets.com/w/en/english-as-a-second-language-esl/{item_id}"
                if "/worksheet/en/" in url:
                    url = f"https://www.liveworksheets.com/w/en/english-as-a-second-language-esl/{item_id}"
                enriched.append({
                    **it,
                    "url": url,
                    "level": level_code,
                    "category": cat,
                    "source": "liveworksheets.com",
                })

        res = {
            "success": True,
            "level": level,
            "category": category,
            "items": enriched,
            "worksheets": enriched,
            "source": "liveworksheets.com",
        }
        cls._RESULT_CACHE[cache_key] = (mtime, now_ts + cls._TTL_SECONDS, res)
        return res

    @classmethod
    def get_musics_content(cls) -> list[dict]:
        data_file = os.path.join(cls.DATA_DIR, "lingoclip_musics.json")
        if not os.path.exists(data_file):
            return []
        _, data = cls._load_json_cached(data_file)
        return data


class StudentFeedbackService:
    @staticmethod
    def create_feedback(student_username: str, data: dict) -> dict:
        from .models import StudentFeedback
        from apps.authentication.models import User

        student_name = data.get("student_name") or ""
        cefr_level = data.get("cefr_level") or "A1"

        if not student_name or not data.get("cefr_level"):
            user = User.objects.filter(username=student_username).first()
            if user:
                if not student_name:
                    student_name = f"{user.first_name} {user.last_name}".strip() or user.username
                if not data.get("cefr_level") and hasattr(user, "cefr_level") and user.cefr_level:
                    cefr_level = user.cefr_level

        feedback = StudentFeedback.objects.create(
            student_username=student_username,
            student_name=student_name,
            cefr_level=cefr_level.upper(),
            area=data.get("area", "general").lower(),
            activity_id=str(data.get("activity_id", "")),
            activity_title=str(data.get("activity_title", "")),
            rating=int(data.get("rating", 5)),
            comment=str(data.get("comment", "")).strip(),
            status="pending",
        )
        from shared.cache import invalidate_feedback_caches

        invalidate_feedback_caches(student_username)

        # Cria notificação persistente in-app + alerta em tempo real via WebSocket para a Professora Tatiana e equipe
        try:
            from apps.notifications.models import Notification
            from apps.notifications.websocket import notify_teacher, notify_user
            from apps.notifications.services import NotificationDispatcher

            display_name = (student_name or student_username or "Student").strip()
            area_label = (feedback.area or "general").capitalize()
            level_label = (feedback.cefr_level or "A1").upper()
            comment_preview = (feedback.comment or "").strip()
            if len(comment_preview) > 160:
                comment_preview = comment_preview[:157].rstrip() + "..."

            notif_title = f"New feedback from {display_name}"
            notif_body = f"[{level_label} · {area_label}] {comment_preview}"

            staff_roles = [
                "professor",
                "professora",
                "teacher",
                "admin",
                "administrator",
                "programador",
                "programmer",
            ]
            staff_users = list(
                User.objects.filter(role__in=staff_roles).exclude(username=student_username)
            )
            for staff_user in staff_users:
                try:
                    notif = Notification.objects.create(
                        username=staff_user.username,
                        category="student_feedback",
                        title=notif_title,
                        body=notif_body,
                        is_read=False,
                    )
                    notify_user(
                        staff_user.username,
                        "in_app_notification",
                        {
                            "id": str(notif.id),
                            "category": "student_feedback",
                            "title": notif.title,
                            "body": notif.body,
                            "is_read": False,
                            "target_url": "/dashboard?tab=feedbacks",
                            "created_at": notif.created_at.isoformat()
                            if notif.created_at
                            else datetime.now(timezone.utc).isoformat(),
                        },
                    )
                    NotificationDispatcher.send_push_to_user(
                        username=staff_user.username,
                        title=notif_title,
                        body=notif_body,
                        url="/dashboard?tab=feedbacks",
                        tag="student-feedback",
                    )
                except Exception as staff_notif_err:
                    logger.warning(
                        f"[StudentFeedback] Erro ao notificar staff {staff_user.username}: {staff_notif_err}"
                    )

            notify_teacher(
                "feedback_updated",
                {"id": str(feedback.id), "action": "created", "student_username": student_username},
            )
            notify_teacher(
                "dashboard_updated",
                {"section": "feedbacks", "action": "created", "id": str(feedback.id)},
            )
        except Exception as fb_notif_err:
            logger.warning(f"[StudentFeedback] Erro no despacho de notificações: {fb_notif_err}")
        return {
            "success": True,
            "id": str(feedback.id),
            "message": "Feedback enviado para a Tatiana com sucesso!",
        }

    @staticmethod
    def list_feedbacks(level: str = None, area: str = None, student: str = None, status: str = None) -> list[dict]:
        from .models import StudentFeedback
        from django.db.models import Q
        from shared.cache import get_cache_version, make_cache_segment, sync_cache_get, sync_cache_set

        ver = get_cache_version("dashboard_feedbacks_ver")
        cache_key = (
            f"dashboard_feedbacks_v{ver}_"
            f"{make_cache_segment(level)}_"
            f"{make_cache_segment(area)}_"
            f"{make_cache_segment(student, 'none')}_"
            f"{make_cache_segment(status)}"
        )
        cached = sync_cache_get(cache_key)
        if cached is not None:
            return cached

        qs = StudentFeedback.objects.all().order_by("-created_at")

        if level and level.lower() != "all":
            qs = qs.filter(cefr_level__iexact=level.strip())

        if area and area.lower() != "all":
            qs = qs.filter(area__iexact=area.strip())

        if student and student.strip():
            term = student.strip()
            qs = qs.filter(Q(student_username__icontains=term) | Q(student_name__icontains=term))

        if status and status.lower() != "all":
            qs = qs.filter(status__iexact=status.strip())

        results = []
        from apps.authentication.models import User
        usernames = list({f.student_username for f in qs if f.student_username})
        user_avatars = {}
        if usernames:
            for u in User.objects.filter(username__in=usernames):
                av = getattr(u, "avatar_url", "")
                if av and "default-avatar" not in av:
                    user_avatars[u.username] = av

        for f in qs:
            results.append({
                "id": str(f.id),
                "username": f.student_username,
                "student_username": f.student_username,
                "student_name": f.student_name or f.student_username,
                "student_avatar_url": user_avatars.get(f.student_username, ""),
                "cefr_level": f.cefr_level,
                "area": f.area,
                "activity_id": f.activity_id,
                "activity_title": f.activity_title,
                "rating": f.rating,
                "comment": f.comment,
                "teacher_reply": f.teacher_reply,
                "status": f.status,
                "is_resolved": f.status == "resolved",
                "created_at": f.created_at.isoformat() if f.created_at else None,
            })
        sync_cache_set(cache_key, results, ttl=120)
        return results

    @staticmethod
    def list_student_feedbacks(student_username: str) -> list[dict]:
        from .models import StudentFeedback
        from shared.cache import sync_cache_get, sync_cache_set

        cache_key = f"student_feedbacks_{str(student_username or '').strip().lower()}"
        cached = sync_cache_get(cache_key)
        if cached is not None:
            return cached

        qs = StudentFeedback.objects.filter(student_username=student_username).order_by("-created_at")
        results = []
        for f in qs:
            results.append({
                "id": str(f.id),
                "student_username": f.student_username,
                "student_name": f.student_name,
                "cefr_level": f.cefr_level,
                "area": f.area,
                "activity_id": f.activity_id,
                "activity_title": f.activity_title,
                "rating": f.rating,
                "comment": f.comment,
                "teacher_reply": f.teacher_reply,
                "status": f.status,
                "created_at": f.created_at.isoformat() if f.created_at else None,
                "updated_at": f.updated_at.isoformat() if hasattr(f, "updated_at") and f.updated_at else None,
            })
        sync_cache_set(cache_key, results, ttl=120)
        return results

    @staticmethod
    def update_feedback(feedback_id: str, updates: dict) -> dict:
        from .models import StudentFeedback
        from apps.authentication.models import User
        fb = StudentFeedback.objects.filter(id=feedback_id).first()
        if not fb:
            raise HttpError(404, "Feedback não encontrado.")
        if "status" in updates:
            fb.status = updates["status"]
        
        reply_added = False
        if "teacher_reply" in updates:
            new_reply = str(updates["teacher_reply"]).strip()
            if new_reply and new_reply != fb.teacher_reply:
                reply_added = True
            fb.teacher_reply = new_reply
            if new_reply and fb.status == "pending":
                fb.status = "reviewed"

        fb.save()
        from shared.cache import invalidate_feedback_caches

        invalidate_feedback_caches(fb.student_username)
        try:
            from apps.notifications.websocket import notify_teacher

            notify_teacher(
                "dashboard_updated",
                {"section": "feedbacks", "action": "updated", "id": str(fb.id)},
            )
        except Exception:
            pass

        # Se uma resposta foi fornecida ou atualizada, notifica o aluno via Notificação Interna, E-mail e Push
        if reply_added and fb.student_username:
            try:
                student = User.objects.filter(username=fb.student_username).first()
                if student:
                    student_first_name = (
                        (student.name or student.username or "Student")
                        .strip()
                        .split()[0]
                        .capitalize()
                    )
                    title = "Teacher Tatiana respondeu ao seu feedback!"
                    activity_name = fb.activity_title or fb.area.capitalize()
                    body = (
                        f"Olá, {student_first_name}! A Teacher Tatiana respondeu ao seu feedback sobre '{activity_name}'. "
                        "Acesse seu perfil para conferir."
                    )

                    # 1. In-App Notification + WebSocket em tempo real
                    try:
                        from apps.notifications.models import Notification
                        from apps.notifications.websocket import notify_user

                        fb_notif = Notification.objects.create(
                            username=student.username,
                            category="feedback_reply",
                            title=title,
                            body=body,
                        )
                        notify_user(
                            student.username,
                            "in_app_notification",
                            {
                                "id": str(fb_notif.id),
                                "category": "feedback_reply",
                                "title": title,
                                "body": body,
                                "is_read": False,
                                "target_url": "/profile?tab=feedbacks",
                                "created_at": fb_notif.created_at.isoformat()
                                if fb_notif.created_at
                                else datetime.now(timezone.utc).isoformat(),
                            },
                        )
                    except Exception as e:
                        logger.warning(f"[FeedbackReply] Erro ao criar notificação in-app: {e}")

                    # 2. Push Notification (FCM / WebPush)
                    try:
                        from apps.notifications.services import NotificationDispatcher
                        NotificationDispatcher.send_push_to_user(
                            student.username,
                            title=title,
                            body=body,
                            url="/profile?tab=feedbacks",
                            tag="feedback-reply",
                        )
                    except Exception as e:
                        logger.warning(f"[FeedbackReply] Erro ao enviar push notification: {e}")

                    # 3. Email via Brevo
                    if student.email:
                        try:
                            from apps.notifications.services import BrevoEmailService
                            highlight_html = f"""
                            <div style="background: #f3f4f6; border-radius: 12px; padding: 16px; color: #111827;">
                                <div style="font-size: 11px; font-weight: 700; color: #6b7280; text-transform: uppercase; letter-spacing: 0.06em;">Sua Mensagem</div>
                                <div style="font-size: 14px; color: #4b5563; margin: 4px 0 14px 0; font-style: italic;">&ldquo;{fb.comment}&rdquo;</div>
                                <div style="font-size: 11px; font-weight: 700; color: #16a34a; text-transform: uppercase; letter-spacing: 0.06em;">Resposta da Teacher Tatiana</div>
                                <div style="font-size: 15px; color: #111827; margin-top: 4px; font-weight: 600;">{fb.teacher_reply}</div>
                            </div>
                            """
                            email_html = BrevoEmailService.build_standard_email_html(
                                recipient_name=student_first_name,
                                greeting=f"Olá, <strong>{student_first_name}</strong>!",
                                body_paragraphs=[
                                    f"A Teacher Tatiana acabou de responder à mensagem que você enviou sobre <strong>{activity_name}</strong>.",
                                    "Confira abaixo o resumo e acesse seu perfil no aplicativo para ver o histórico de feedbacks."
                                ],
                                action_url="https://tati-ai.vercel.app/profile?tab=feedbacks",
                                action_label="Ver no App",
                                highlight_card_html=highlight_html,
                                title_header="Resposta da Teacher Tatiana",
                                subtitle_header="Taty's English Class • Feedback",
                            )
                            BrevoEmailService.send_email_detailed(
                                to_email=student.email,
                                subject=title,
                                html_content=email_html,
                                recipient_name=student_first_name,
                            )
                        except Exception as e:
                            logger.warning(f"[FeedbackReply] Erro ao enviar e-mail via Brevo: {e}")
            except Exception as outer_err:
                logger.warning(f"[FeedbackReply] Erro geral ao notificar aluno: {outer_err}")

        try:
            from apps.notifications.websocket import notify_teacher, notify_user
            payload_ws = {
                "id": str(fb.id),
                "action": "updated",
                "status": fb.status,
                "student_username": fb.student_username,
            }
            notify_teacher("feedback_updated", payload_ws)
            notify_teacher("dashboard_updated", {"section": "feedbacks", "action": "updated", "id": str(fb.id)})
            if fb.student_username:
                notify_user(fb.student_username, "feedback_updated", payload_ws)
        except Exception:
            pass

        return {
            "success": True,
            "id": str(fb.id),
            "status": fb.status,
            "teacher_reply": fb.teacher_reply,
        }


class DeveloperBugService:
    @staticmethod
    def create_bug_report(user_info: dict, data: dict) -> dict:
        from .models import DeveloperBugReport
        from apps.notifications.services import BrevoEmailService

        username = user_info.get("username", "anonymous")
        name = user_info.get("name") or user_info.get("first_name", "") or username
        email = user_info.get("email", "")

        title = str(data.get("title", "")).strip() or "Problema reportado por aluno"
        description = str(data.get("description", "")).strip()
        image_urls = data.get("image_urls") or []
        if isinstance(image_urls, str):
            image_urls = [image_urls]
        page_url = str(data.get("page_url", "")).strip()
        user_agent = str(data.get("user_agent", "")).strip()

        report = DeveloperBugReport.objects.create(
            student_username=username,
            student_name=name,
            student_email=email,
            title=title,
            description=description,
            image_urls=image_urls,
            page_url=page_url,
            user_agent=user_agent,
            status="open",
        )

        dev_email = os.getenv("EMAIL_FEEDBACK", getattr(settings, "DEV_NOTIFICATION_EMAIL", "admin@tati-ai.com")).strip()


        images_html = ""
        if image_urls:
            images_html = (
                '<div style="margin-top: 16px;">'
                '<div style="font-size: 11px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.05em; color: #6b7280; margin-bottom: 8px;">Screenshots / Anexos</div>'
            )
            for img in image_urls:
                images_html += (
                    f'<div style="margin-bottom: 10px;">'
                    f'<a href="{img}" target="_blank"><img src="{img}" style="max-width: 100%; border-radius: 10px; border: 1px solid #e5e7eb;" alt="Bug Screenshot" /></a>'
                    f'</div>'
                )
            images_html += "</div>"

        bug_card_html = (
            f'<div style="background: #f3f4f6; border-radius: 12px; padding: 16px; color: #111827;">'
            f'<div style="font-size: 11px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.05em; color: #6b7280; margin-bottom: 6px;">Descrição do Problema</div>'
            f'<p style="white-space: pre-wrap; margin: 0; font-size: 14px; line-height: 1.6; color: #111827;">{description}</p>'
            f'</div>'
            f'{images_html}'
        )

        html_body = BrevoEmailService.build_standard_email_html(
            recipient_name="Desenvolvedor",
            greeting="Olá, <strong>Desenvolvedor</strong>!",
            body_paragraphs=[
                f"Um novo reporte de problema foi enviado por <strong>{name}</strong> (<code>@{username}</code>).",
                f"<strong>Título:</strong> {title}",
            ],
            highlight_card_html=bug_card_html,
            title_header="Novo Bug Report",
            subtitle_header="Taty's English Class • Suporte Técnico",
            metadata_lines=[
                f"<strong>Aluno:</strong> {name} (@{username})",
                f"<strong>Email:</strong> {email or 'Não informado'}",
                f"<strong>Página / URL:</strong> <a href=\"{page_url}\" style=\"color: #6366f1;\">{page_url or 'Não informada'}</a>",
                f"<strong>User Agent:</strong> {user_agent or 'Não informado'}",
                f"<strong>ID do Registro:</strong> {report.id}",
            ],
            footer_note="Reporte enviado automaticamente pelo formulário de suporte da plataforma.",
            max_width=560,
            accent_color="#dc2626",
        )

        try:
            BrevoEmailService.send_email_detailed(
                to_email=dev_email,
                subject=f"[Tati AI Bug] {title} (@{username})",
                html_content=html_body,
                recipient_name="Desenvolvedor",
            )
        except Exception as e:
            logger.error(f"[DeveloperBugService] Erro ao enviar email de bug: {e}")

        return {
            "success": True,
            "id": str(report.id),
            "message": "Relatório enviado diretamente ao desenvolvedor com sucesso!",
        }

