import os
from typing import Any
from shared.exceptions import DomainHttpError as HttpError

from ..models import Podcast


class PodcastService:
    # Cache em RAM do processo Python (TTL 24h) para evitar queries ao banco sem gastar a cota mensal do Redis
    _MEM_CACHE: dict[tuple[str, str], tuple[float, list[dict]]] = {}
    _TTL_SECONDS = 86400

    @classmethod
    def invalidate_cache(cls) -> None:
        cls._MEM_CACHE.clear()

    @classmethod
    def get_podcasts(cls, level: str = None, category: str = None) -> list[dict]:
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
                {
                    "id": "tati_pod_1",
                    "title": "Real English Conversation with Teacher Tati",
                    "description": "Listen and learn natural English phrases used daily in conversations.",
                    "level": level or "A1",
                    "thumbnail": "https://images.unsplash.com/photo-1590602847861-f357a9332bbc?w=800&auto=format&fit=crop&q=60",
                    "embed_url": "https://www.youtube.com/embed/dQw4w9WgXcQ",
                    "duration": "12:45",
                    "category": "Conversation",
                    "source_name": "YouTube",
                    "has_full_transcript": False,
                    "easy_words": ["conversation", "fluent", "daily"],
                },
                {
                    "id": "tati_pod_2",
                    "title": "Business English & Meetings Masterclass",
                    "description": "Essential vocabulary for job interviews, email writing, and conferences.",
                    "level": level or "B1",
                    "thumbnail": "https://images.unsplash.com/photo-1557804506-669a67965ba0?w=800&auto=format&fit=crop&q=60",
                    "embed_url": "https://www.youtube.com/embed/dQw4w9WgXcQ",
                    "duration": "18:30",
                    "category": "Business",
                    "source_name": "YouTube",
                    "has_full_transcript": False,
                    "easy_words": ["meeting", "schedule", "deadline"],
                },
            ]
            cls._MEM_CACHE[cache_key] = (now_ts + cls._TTL_SECONDS, fallback)
            return fallback

        result = [
            {
                "id": p.id,
                "title": p.title,
                "description": p.description or "",
                "level": p.level or "Beginner",
                "thumbnail": p.thumbnail,
                "embed_url": p.embed_url,
                "duration": p.duration or "",
                "category": p.category or "General",
                "source_name": p.source_name or "YouTube",
                "has_full_transcript": p.has_full_transcript,
                "easy_words": p.easy_words or [],
            }
            for p in items
        ]
        cls._MEM_CACHE[cache_key] = (now_ts + cls._TTL_SECONDS, result)
        return result

    @staticmethod
    def get_podcast(podcast_id: str) -> dict:
        p = Podcast.objects.filter(id=podcast_id).first()
        if not p:
            raise HttpError(404, "Podcast não encontrado.")
        return {
            "id": p.id,
            "title": p.title,
            "description": p.description or "",
            "level": p.level or "Beginner",
            "thumbnail": p.thumbnail,
            "embed_url": p.embed_url,
            "duration": p.duration or "",
            "category": p.category or "General",
            "source_name": p.source_name or "YouTube",
            "has_full_transcript": p.has_full_transcript,
            "easy_words": p.easy_words or [],
        }


class ExternalContentService:
    DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data")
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
        cache_key = (
            "te",
            (level or "a1").strip().lower(),
            (category or "grammar").strip().lower(),
        )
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
                    if slug in (
                        "grammar-points",
                        "vocabulary",
                        "listening",
                        "reading",
                        "",
                    ):
                        slug = (
                            it.get("title", "")
                            .lower()
                            .replace(":", "")
                            .replace("'", "")
                            .replace("?", "")
                            .replace(" ", "-")
                        )
                    url = (
                        it.get("url")
                        or f"https://test-english.com/{cat_slug}/{lvl_path}/{slug}/"
                    )
                    enriched.append({**it, "url": url, "level": lvl})
                if lvl == "B1":
                    for it in cat_data.get("B1+") or cat_data.get("B1-B2") or []:
                        slug = it.get("slug", "")
                        if slug in (
                            "grammar-points",
                            "vocabulary",
                            "listening",
                            "reading",
                            "",
                        ):
                            slug = (
                                it.get("title", "")
                                .lower()
                                .replace(":", "")
                                .replace("'", "")
                                .replace("?", "")
                                .replace(" ", "-")
                            )
                        url = (
                            it.get("url")
                            or f"https://test-english.com/{cat_slug}/b1-b2/{slug}/"
                        )
                        enriched.append({**it, "url": url, "level": "B1"})
        else:
            level_code = level.upper().strip()
            items = list(cat_data.get(level_code) or [])
            if level_code == "B1":
                items.extend(cat_data.get("B1+") or cat_data.get("B1-B2") or [])
            elif level_code == "C2" and not items:
                items = list(cat_data.get("C1") or [])

            lvl_path = (
                "b1-b2"
                if level_code in ("B1", "B1+", "B1-PLUS", "B1-B2")
                else level_code.lower()
            )
            for it in items:
                slug = it.get("slug", "")
                if slug in ("grammar-points", "vocabulary", "listening", "reading", ""):
                    slug = (
                        it.get("title", "")
                        .lower()
                        .replace(":", "")
                        .replace("'", "")
                        .replace("?", "")
                        .replace(" ", "-")
                    )
                url = (
                    it.get("url")
                    or f"https://test-english.com/{cat_slug}/{lvl_path}/{slug}/"
                )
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
        cache_key = (
            "lw",
            (level or "a1").strip().lower(),
            (category or "general").strip().lower(),
        )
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
                    url = (
                        it.get("url")
                        or f"https://www.liveworksheets.com/w/en/english-as-a-second-language-esl/{item_id}"
                    )
                    if "/worksheet/en/" in url:
                        url = f"https://www.liveworksheets.com/w/en/english-as-a-second-language-esl/{item_id}"
                    enriched.append(
                        {
                            **it,
                            "url": url,
                            "level": lvl,
                            "category": cat,
                            "source": "liveworksheets.com",
                        }
                    )
        else:
            level_code = level.upper()
            for it in cat_data.get(level_code, []):
                item_id = str(it.get("id") or it.get("slug") or "")
                url = (
                    it.get("url")
                    or f"https://www.liveworksheets.com/w/en/english-as-a-second-language-esl/{item_id}"
                )
                if "/worksheet/en/" in url:
                    url = f"https://www.liveworksheets.com/w/en/english-as-a-second-language-esl/{item_id}"
                enriched.append(
                    {
                        **it,
                        "url": url,
                        "level": level_code,
                        "category": cat,
                        "source": "liveworksheets.com",
                    }
                )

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
