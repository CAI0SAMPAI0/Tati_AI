import hashlib
import logging
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from django.core.cache import cache

logger = logging.getLogger(__name__)

# Patterns that commonly signal persistent personal facts shared by a student
_PERSONAL_FACT_PATTERNS = [
    re.compile(
        r"\b(?:i work as|i am a|i'm a|my job is|i study|i am studying|i'm studying|i live in|i am from|i'm from)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:my goal is|i want to learn|i need english for|i love|my hobby|my favorite|i have a|my family|my wife|my husband|my son|my daughter)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:eu trabalho|eu estudo|eu moro|meu objetivo|eu preciso de ingl[eê]s|eu gosto de|minha profiss[ãa]o)\b",
        re.IGNORECASE,
    ),
]

_LOW_SIGNAL_UTTERANCES = {
    "hi",
    "hello",
    "hey",
    "ok",
    "okay",
    "yes",
    "no",
    "yeah",
    "nope",
    "thanks",
    "thank you",
    "good morning",
    "good afternoon",
    "good evening",
    "oi",
    "ola",
    "olá",
    "tudo bem",
    "sim",
    "nao",
    "não",
    "obrigado",
    "obrigada",
    "valeu",
}


class StudentMemoryService:
    """
    Persistent Cross-Conversation & Cross-System Student Memory Service.

    Gives Teacher Tati continuous pedagogical memory of each student by combining:
      1. Saved long-term personal facts & recent topics (User.profile['ai_memory'])
      2. Learning Trail phase, study goals, focus & CEFR level
      3. Highlights from OTHER recent conversations (cross-chat continuity)
      4. Pronunciation Practice history (average score, weak phrases, phonetic tips)
      5. Completed Activities & Trimestral Exams (scores, strengths, areas to reinforce)
      6. Saved Vocabulary & Recurring Grammar Errors (UserVocabulary + UserError)
    """

    CACHE_TTL_SECONDS = 300  # 5 minutes

    @classmethod
    def _cache_key(
        cls, username: str, exclude_conversation_id: Optional[str] = None
    ) -> str:
        exc_hash = hashlib.md5(
            str(exclude_conversation_id or "none").encode("utf-8")
        ).hexdigest()[:10]
        safe_user = re.sub(r"[^a-zA-Z0-9_\-.]", "_", (username or "anon").lower())
        return f"tati:student_memory:v1:{safe_user}:{exc_hash}"

    @classmethod
    def invalidate_cache(
        cls, username: str, exclude_conversation_id: Optional[str] = None
    ) -> None:
        try:
            cache.delete(cls._cache_key(username, exclude_conversation_id))
            cache.delete(cls._cache_key(username, None))
        except Exception:
            pass

    @classmethod
    def build_student_memory_dossier(
        cls,
        user,
        exclude_conversation_id: Optional[str] = None,
        max_chars: int = 2200,
    ) -> str:
        """
        Builds a compact, high-signal persistent dossier for Teacher Tati's system prompt.
        Every DB lookup is individually guarded so partial failures never impact chat latency or reliability.
        """
        if not user or not getattr(user, "username", None):
            return ""

        username = user.username
        cache_key = cls._cache_key(username, exclude_conversation_id)
        try:
            cached = cache.get(cache_key)
            if isinstance(cached, str) and cached:
                return cached
        except Exception:
            pass

        sections: List[str] = []

        # 1. Profile, Learning Focus, Goals, Trail & Long-Term Personal Notes
        profile_lines = cls._build_profile_and_trail_section(user)
        if profile_lines:
            sections.append("PROFILE & LONG-TERM NOTES:\n" + "\n".join(profile_lines))

        # 2. Other Recent Conversations (Cross-Chat Continuity)
        other_chats_lines = cls._build_other_conversations_section(
            username, exclude_conversation_id
        )
        if other_chats_lines:
            sections.append("RECENT PREVIOUS CHATS:\n" + "\n".join(other_chats_lines))

        # 3. Pronunciation Practice History
        pron_lines = cls._build_pronunciation_section(username)
        if pron_lines:
            sections.append("PRONUNCIATION PRACTICE:\n" + "\n".join(pron_lines))

        # 4. Activities & Trimestral Exams
        act_lines = cls._build_activities_and_exams_section(username)
        if act_lines:
            sections.append("ACTIVITIES & EXAMS:\n" + "\n".join(act_lines))

        # 5. Vocabulary & Recurring Errors
        vocab_err_lines = cls._build_vocab_and_errors_section(username)
        if vocab_err_lines:
            sections.append(
                "VOCABULARY & RECURRING ERRORS:\n" + "\n".join(vocab_err_lines)
            )

        dossier = "\n\n".join(sections).strip()
        if len(dossier) > max_chars:
            dossier = dossier[: max_chars - 3].rstrip() + "..."

        try:
            if dossier:
                cache.set(cache_key, dossier, timeout=cls.CACHE_TTL_SECONDS)
        except Exception:
            pass

        return dossier

    @classmethod
    def _build_profile_and_trail_section(cls, user) -> List[str]:
        lines: List[str] = []
        try:
            prof = (
                user.profile if isinstance(getattr(user, "profile", None), dict) else {}
            )
            focus = prof.get("focus") or getattr(user, "focus", None) or ""
            occupation = prof.get("occupation") or ""
            if focus:
                lines.append(f"- Learning focus: {focus}")
            if occupation:
                lines.append(f"- Occupation/background: {occupation}")

            # Study goals
            goals = getattr(user, "study_goals", None)
            if isinstance(goals, list) and goals:
                goal_texts = []
                for g in goals[:3]:
                    if isinstance(g, dict):
                        t = g.get("title") or g.get("name") or g.get("goal") or ""
                        if t:
                            goal_texts.append(str(t).strip())
                    elif isinstance(g, str) and g.strip():
                        goal_texts.append(g.strip())
                if goal_texts:
                    lines.append(f"- Study goals: {'; '.join(goal_texts)}")

            # Active Learning Trail phase
            wp = getattr(user, "weekly_plan", None)
            if isinstance(wp, dict):
                lt = wp.get("learning_trail")
                if isinstance(lt, dict):
                    phase = (
                        lt.get("current_phase")
                        or lt.get("phase")
                        or lt.get("title")
                        or ""
                    )
                    level_goal = lt.get("target_level") or ""
                    if phase or level_goal:
                        lines.append(
                            f"- Learning trail: {phase} {f'(target: {level_goal})' if level_goal else ''}".strip()
                        )

            # Persistent AI memory facts & recent topics
            ai_mem = (
                prof.get("ai_memory") if isinstance(prof.get("ai_memory"), dict) else {}
            )
            facts = (
                ai_mem.get("personal_facts")
                if isinstance(ai_mem.get("personal_facts"), list)
                else []
            )
            if facts:
                lines.append(
                    "- Remembered personal facts: "
                    + " | ".join(str(f)[:100] for f in facts[-6:])
                )
            topics = (
                ai_mem.get("recent_topics")
                if isinstance(ai_mem.get("recent_topics"), list)
                else []
            )
            if topics:
                lines.append(
                    "- Recent topics discussed: "
                    + " | ".join(str(t)[:85] for t in topics[-5:])
                )
        except Exception as e:
            logger.debug(f"[StudentMemory] Profile section error: {e}")
        return lines

    @classmethod
    def _build_other_conversations_section(
        cls,
        username: str,
        exclude_conversation_id: Optional[str] = None,
    ) -> List[str]:
        lines: List[str] = []
        try:
            from apps.chat.models import Conversation, Message

            qs = Conversation.objects.filter(username=username)
            if exclude_conversation_id:
                qs = qs.exclude(id=str(exclude_conversation_id))
            other_convs = list(
                qs.only("id", "title", "updated_at").order_by("-updated_at")[:4]
            )
            if not other_convs:
                return lines

            conv_ids = [str(c.id) for c in other_convs]
            recent_msgs = list(
                Message.objects.filter(session_id__in=conv_ids, role="user")
                .only("session_id", "content", "created_at")
                .order_by("-created_at")[:20]
            )
            msgs_by_conv: Dict[str, List[str]] = {}
            for m in recent_msgs:
                sid = str(m.session_id)
                bucket = msgs_by_conv.setdefault(sid, [])
                txt = (m.content or "").strip()
                if len(bucket) < 2 and len(txt) > 5:
                    bucket.append(txt[:95])

            for c in other_convs:
                sid = str(c.id)
                title = (c.title or "Previous chat").strip()[:70]
                snippets = msgs_by_conv.get(sid, [])
                if snippets:
                    lines.append(
                        f"- Chat '{title}': student mentioned \"{' / '.join(snippets)}\""
                    )
                elif title and title not in (
                    "Nova Conversa com a Teacher Tati",
                    "Conversa com a Teacher Tati",
                ):
                    lines.append(f"- Previous chat topic: '{title}'")
        except Exception as e:
            logger.debug(f"[StudentMemory] Conversations section error: {e}")
        return lines

    @classmethod
    def _build_pronunciation_section(cls, username: str) -> List[str]:
        lines: List[str] = []
        try:
            from apps.activities.models import PronunciationHistory

            records = list(
                PronunciationHistory.objects.filter(username=username)
                .only(
                    "target_phrase",
                    "score",
                    "accuracy_score",
                    "fluency_score",
                    "feedback",
                )
                .order_by("-created_at")[:10]
            )
            if not records:
                return lines

            scores = [float(r.score or 0.0) for r in records]
            avg_score = round(sum(scores) / len(scores), 1)
            lines.append(
                f"- Last {len(records)} pronunciation sessions avg score: {avg_score}%"
            )

            weak = [r for r in records if float(r.score or 0.0) < 82.0][:3]
            if weak:
                weak_strs = []
                for w in weak:
                    phrase = (w.target_phrase or "").strip()[:70]
                    tip = (w.feedback or "").strip()[:80]
                    weak_strs.append(
                        f"'{phrase}' ({int(w.score or 0)}%{f' - tip: {tip}' if tip else ''})"
                    )
                lines.append(
                    "- Pronunciation phrases to reinforce: " + "; ".join(weak_strs)
                )

            strong = [r for r in records if float(r.score or 0.0) >= 90.0][:2]
            if strong:
                strong_strs = [
                    f"'{(s.target_phrase or '').strip()[:55]}' ({int(s.score or 0)}%)"
                    for s in strong
                ]
                lines.append("- Pronunciation strengths: " + "; ".join(strong_strs))
        except Exception as e:
            logger.debug(f"[StudentMemory] Pronunciation section error: {e}")
        return lines

    @classmethod
    def _build_activities_and_exams_section(cls, username: str) -> List[str]:
        lines: List[str] = []
        try:
            from apps.activities.models import ActivitySubmission

            subs = list(
                ActivitySubmission.objects.filter(username=username)
                .only(
                    "activity_type",
                    "score",
                    "status",
                    "metadata",
                    "teacher_feedback",
                    "ai_feedback",
                )
                .order_by("-created_at")[:12]
            )
            if subs:
                by_type: Dict[str, List[int]] = {}
                weak_items: List[str] = []
                recent_titles: List[str] = []
                for s in subs:
                    atype = (s.activity_type or "activity").strip().lower()
                    score = int(s.score or 0)
                    by_type.setdefault(atype, []).append(score)
                    meta = s.metadata if isinstance(s.metadata, dict) else {}
                    title = str(meta.get("title") or meta.get("topic") or "").strip()
                    if title and len(recent_titles) < 4 and title not in recent_titles:
                        recent_titles.append(f"{title} ({atype}, {score}%)")
                    if score < 75 and len(weak_items) < 3:
                        weak_items.append(f"{title or atype} ({score}%)")

                summary_parts = [
                    f"{t}: {len(sc)} done (avg {round(sum(sc)/len(sc))}%)"
                    for t, sc in list(by_type.items())[:5]
                ]
                lines.append(
                    "- Recent completed activities: " + ", ".join(summary_parts)
                )
                if recent_titles:
                    lines.append(
                        "- Specific recent activities: " + "; ".join(recent_titles)
                    )
                if weak_items:
                    lines.append(
                        "- Lower-scoring activities to reinforce: "
                        + "; ".join(weak_items)
                    )
        except Exception as e:
            logger.debug(f"[StudentMemory] Activities section error: {e}")

        try:
            from apps.activities.models import TrimestralExam

            exams = list(
                TrimestralExam.objects.filter(username=username, status="completed")
                .only("level", "score", "passed", "feedback")
                .order_by("-completed_at", "-created_at")[:2]
            )
            for ex in exams:
                outcome = "passed" if ex.passed else "needs review"
                fb_summary = ""
                if isinstance(ex.feedback, dict):
                    raw_fb = (
                        ex.feedback.get("summary")
                        or ex.feedback.get("teacher_feedback")
                        or ""
                    )
                    if raw_fb:
                        fb_summary = f" — {str(raw_fb).strip()[:90]}"
                lines.append(
                    f"- Trimestral Exam ({ex.level}): {ex.score}% ({outcome}){fb_summary}"
                )
        except Exception as e:
            logger.debug(f"[StudentMemory] Exams section error: {e}")

        return lines

    @classmethod
    def _build_vocab_and_errors_section(cls, username: str) -> List[str]:
        lines: List[str] = []
        try:
            from apps.activities.models import UserVocabulary

            vocab = list(
                UserVocabulary.objects.filter(username=username)
                .only("word", "last_score")
                .order_by("last_score", "-created_at")[:8]
            )
            if vocab:
                words = [str(v.word).strip() for v in vocab if v.word]
                if words:
                    lines.append("- Vocabulary being studied: " + ", ".join(words))
        except Exception as e:
            logger.debug(f"[StudentMemory] Vocab section error: {e}")

        try:
            from apps.users.models import UserError

            errs = list(
                UserError.objects.filter(username=username)
                .only("incorrect_text", "correct_text", "category")
                .order_by("-created_at")[:5]
            )
            if errs:
                err_items = []
                for er in errs:
                    inc = (er.incorrect_text or "").strip()[:45]
                    cor = (er.correct_text or "").strip()[:45]
                    if inc and cor:
                        err_items.append(f"'{inc}' -> '{cor}' ({er.category})")
                if err_items:
                    lines.append("- Past recurring mistakes: " + "; ".join(err_items))
        except Exception as e:
            logger.debug(f"[StudentMemory] Errors section error: {e}")

        return lines

    @classmethod
    def record_turn_memory(
        cls,
        user,
        conversation_id: Optional[str],
        user_text: str,
        assistant_text: str = "",
    ) -> None:
        """
        Lightweight persistent update to user.profile['ai_memory'] after each substantive turn.
        Extracts personal facts & recent topics without any extra LLM call (zero latency cost)
        and invalidates the student's memory cache so future conversations stay in sync.
        """
        if not user or not getattr(user, "username", None):
            return
        clean = (user_text or "").strip()
        if not clean:
            return

        cls.invalidate_cache(user.username, conversation_id)

        lower_clean = re.sub(r"[!?.,]+$", "", clean.lower()).strip()
        if len(clean) < 14 or lower_clean in _LOW_SIGNAL_UTTERANCES:
            return

        try:
            prof = (
                dict(user.profile)
                if isinstance(getattr(user, "profile", None), dict)
                else {}
            )
            ai_mem = (
                dict(prof.get("ai_memory") or {})
                if isinstance(prof.get("ai_memory"), dict)
                else {}
            )

            facts: List[str] = list(ai_mem.get("personal_facts") or [])
            topics: List[str] = list(ai_mem.get("recent_topics") or [])

            snippet = re.sub(r"\s+", " ", clean)[:130]

            # Capture self-disclosures / goals into personal_facts
            if any(pat.search(clean) for pat in _PERSONAL_FACT_PATTERNS):
                if snippet not in facts:
                    facts.append(snippet)
                facts = facts[-15:]

            # Keep rolling recent substantive topics
            if len(clean) >= 24:
                topic_entry = snippet[:95]
                if topic_entry not in topics:
                    topics.append(topic_entry)
                topics = topics[-12:]

            ai_mem["personal_facts"] = facts
            ai_mem["recent_topics"] = topics
            ai_mem["last_interaction_at"] = datetime.now(timezone.utc).isoformat()
            ai_mem["last_conversation_id"] = str(conversation_id or "")

            prof["ai_memory"] = ai_mem
            user.profile = prof
            user.save(update_fields=["profile"])
        except Exception as e:
            logger.debug(
                f"[StudentMemory] Non-fatal error updating ai_memory for {user.username}: {e}"
            )
