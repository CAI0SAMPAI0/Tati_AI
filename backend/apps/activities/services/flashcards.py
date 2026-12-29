import uuid
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from shared.exceptions import DomainHttpError as HttpError

from shared.text_utils import matches_level, normalize_slug
from ..models import (
    Flashcard,
    Module,
    UserFlashcardProgress,
    UserVocabulary,
)


class FlashcardService:
    @staticmethod
    def get_my_decks(user_level: str = "all") -> list[dict]:
        from shared.cache import (
            get_cache_version,
            make_cache_segment,
            sync_cache_get,
            sync_cache_set,
        )

        ver = get_cache_version("public_flashcards_ver")
        lvl_seg = make_cache_segment(user_level, "all")
        cache_key = f"public_flashcards_decks_v{ver}_{lvl_seg}"
        cached = sync_cache_get(cache_key)
        if cached is not None:
            return cached

        from shared.activity_targeting import get_targets_map

        mod_targets = get_targets_map("flashcard_module")
        cefr_targets = get_targets_map("cefr_flashcard_deck")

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
                            "target_students": mod_targets.get(str(m.id), []),
                            "is_published": True,
                            "image_url": m.image_url,
                            "created_at": (
                                m.created_at.isoformat()
                                if m.created_at
                                else datetime.now(timezone.utc).isoformat()
                            ),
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
                    "target_students": cefr_targets.get(deck_id, []),
                    "is_published": True,
                    "created_at": (
                        cards[0].created_at.isoformat()
                        if cards[0].created_at
                        else datetime.now(timezone.utc).isoformat()
                    ),
                }
            )

        filtered.sort(key=lambda x: x.get("created_at") or "", reverse=True)
        sync_cache_set(cache_key, filtered, ttl=300)
        return filtered

    @staticmethod
    def get_deck_details(deck_id: str, *, allow_draft: bool = False) -> dict:
        from shared.cache import (
            get_cache_version,
            make_cache_segment,
            sync_cache_get,
            sync_cache_set,
        )

        raw_str_id = str(deck_id)
        if raw_str_id.endswith("__draft") and not allow_draft:
            raise HttpError(
                403, "Acesso restrito: rascunhos disponíveis apenas para professores."
            )

        ver = get_cache_version("public_flashcards_ver")
        draft_flag = "draft" if allow_draft else "pub"
        detail_cache_key = f"public_flashcard_deck_v{ver}_{draft_flag}_{make_cache_segment(deck_id, 'none')}"
        cached_detail = sync_cache_get(detail_cache_key)
        if cached_detail is not None:
            return cached_detail

        if raw_str_id.startswith("cefr_fc_"):
            raw_deck_id = raw_str_id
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
                        target_slug
                        in ("general", "general_vocabulary", "general_practice")
                        and normalize_slug(t)
                        in ("general", "general_vocabulary", "general_practice")
                    ):
                        matched.append(c)
                        matched_topic = t

                # Fallback para rascunhos somente se allow_draft=True (equipe pedagógica)
                if not matched and allow_draft:
                    cefr_cards_all = Flashcard.objects.filter(level__iexact=lvl)
                    for c in cefr_cards_all:
                        t = (c.topic or "General Vocabulary").strip()
                        if normalize_slug(t) == target_slug or (
                            target_slug
                            in ("general", "general_vocabulary", "general_practice")
                            and normalize_slug(t)
                            in ("general", "general_vocabulary", "general_practice")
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
                    from shared.activity_targeting import get_targets

                    res = {
                        "id": deck_id,
                        "title": f"CEFR {lvl}: {matched_topic}",
                        "description": f"Vocabulary deck about {matched_topic}.",
                        "level": lvl,
                        "target_students": get_targets(
                            "cefr_flashcard_deck", raw_deck_id
                        ),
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
                        item.get("image_url")
                        or item.get("imageUrl")
                        or item.get("image")
                        or ""
                    ).strip()
                    raw_opts = (
                        item.get("options")
                        if isinstance(item.get("options"), list)
                        else []
                    )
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
            from shared.activity_targeting import get_targets

            res = {
                "id": str(m.id),
                "title": m.title,
                "description": m.description,
                "level": m.level,
                "levels": m.levels or ([m.level] if m.level else []),
                "target_students": get_targets("flashcard_module", str(m.id)),
                "flashcards": enhanced_fc,
                "card_count": len(enhanced_fc),
                "lessons": [],
            }
            sync_cache_set(detail_cache_key, res, ttl=300)
            return res

        raise HttpError(404, "Deck de flashcards não encontrado.")

    @staticmethod
    def get_friday_review(username: str) -> dict:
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
        deck_id = str(payload.get("deck_id", "") or "").strip()
        raw_status = str(payload.get("status", "correct") or "correct").strip().lower()
        status = (
            raw_status if raw_status in ("correct", "wrong", "unknown") else "unknown"
        )

        if not deck_id:
            return {"ok": True}

        now = datetime.now(timezone.utc)
        next_review = (
            now + timedelta(days=2)
            if status == "wrong"
            else (now + timedelta(days=1) if status == "unknown" else None)
        )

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
