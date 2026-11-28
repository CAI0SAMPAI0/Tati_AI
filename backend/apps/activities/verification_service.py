import hashlib
import io
import json
import logging
import os
import re
import threading
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

from django.conf import settings
from django.core.cache import cache
from django.db import connection
from django.utils import timezone as django_timezone
from ninja.errors import HttpError

from apps.authentication.models import User
from .activity_scraper import ActivityPlaywrightScraper, ensure_scraped_activity_table
from .models import (
    ActivityAttempt,
    ActivitySubmission,
    ActivityVerificationProof,
    Podcast,
    ScrapedActivityContent,
)

logger = logging.getLogger(__name__)

_VERIFICATION_TABLES_READY = False
_VERIFICATION_TABLES_LOCK = threading.Lock()

# Categorias que representam atividades externas ou podcasts que EXIGEM verificação real
VERIFIABLE_ACTIVITY_TYPES = {
    "grammar",
    "vocabulary",
    "vocab",
    "reading",
    "readings",
    "listening",
    "listenings",
    "podcast",
    "podcasts",
    "games",
    "game",
    "wordwall",
    "musics",
    "music",
    "lingoclip",
    "news",
    "article",
    "articles",
    "worksheets",
    "worksheet",
    "liveworksheets",
    "external",
    "exercise",
}

# Categorias nativas já validadas intrinsecamente pela plataforma
NATIVE_EXEMPT_TYPES = {
    "flashcards",
    "flashcard",
    "simulations",
    "simulation",
    "pronunciation",
    "trimestral_exam",
    "leveling",
    "cefr_leveling",
}

VALID_VERIFICATION_MODES = ("both", "native_first", "proof_only")

DEFAULT_VERIFICATION_CONFIG: Dict[str, Any] = {
    "mode": "both",  # both | native_first | proof_only
    "min_seconds_external": 45,
    "min_seconds_listening": 45,
    "min_passing_score": 70,
    "require_verification": True,
    "allow_proof_fallback_on_native_error": True,
    "anti_spam_max_per_10min": 10,
    "updated_by": "",
    "updated_at": None,
}

_CONFIG_CACHE_KEY = "tati:activity_verification_config:v1"

# Equivalências comuns de contrações em inglês para correção justa no Modo Nativo
_ENGLISH_CONTRACTIONS = [
    ("don't", "do not"),
    ("doesn't", "does not"),
    ("didn't", "did not"),
    ("isn't", "is not"),
    ("aren't", "are not"),
    ("wasn't", "was not"),
    ("weren't", "were not"),
    ("haven't", "have not"),
    ("hasn't", "has not"),
    ("hadn't", "had not"),
    ("won't", "will not"),
    ("wouldn't", "would not"),
    ("can't", "cannot"),
    ("couldn't", "could not"),
    ("shouldn't", "should not"),
    ("mustn't", "must not"),
    ("i'm", "i am"),
    ("you're", "you are"),
    ("he's", "he is"),
    ("she's", "she is"),
    ("it's", "it is"),
    ("we're", "we are"),
    ("they're", "they are"),
    ("i've", "i have"),
    ("you've", "you have"),
    ("we've", "we have"),
    ("they've", "they have"),
    ("i'll", "i will"),
    ("you'll", "you will"),
    ("he'll", "he will"),
    ("she'll", "she will"),
    ("we'll", "we will"),
    ("they'll", "they will"),
    ("there's", "there is"),
    ("that's", "that is"),
    ("let's", "let us"),
]


def ensure_verification_tables() -> None:
    """Garante de forma idempotente as tabelas de verificação no PostgreSQL e SQLite."""
    global _VERIFICATION_TABLES_READY
    ensure_scraped_activity_table()
    if _VERIFICATION_TABLES_READY:
        return
    with _VERIFICATION_TABLES_LOCK:
        if _VERIFICATION_TABLES_READY:
            return
        try:
            with connection.cursor() as cur:
                if connection.vendor == "sqlite":
                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS activity_attempts (
                            id VARCHAR(36) PRIMARY KEY,
                            username VARCHAR(150) NOT NULL,
                            activity_key VARCHAR(1000) NOT NULL,
                            activity_type VARCHAR(50) DEFAULT 'exercise',
                            title VARCHAR(500) DEFAULT '',
                            level VARCHAR(20) DEFAULT 'A1',
                            source_domain VARCHAR(120) DEFAULT '',
                            verification_method VARCHAR(50) DEFAULT 'screenshot_ai',
                            status VARCHAR(40) DEFAULT 'started',
                            started_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                            completed_at DATETIME NULL,
                            metadata TEXT DEFAULT '{}'
                        )
                        """
                    )
                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS activity_verification_proofs (
                            id VARCHAR(36) PRIMARY KEY,
                            attempt_id VARCHAR(36) NULL,
                            submission_id VARCHAR(36) NULL,
                            username VARCHAR(150) NOT NULL,
                            activity_key VARCHAR(1000) NOT NULL,
                            activity_title VARCHAR(500) DEFAULT '',
                            activity_type VARCHAR(50) DEFAULT 'exercise',
                            source_domain VARCHAR(120) DEFAULT '',
                            image_url VARCHAR(1000) DEFAULT '',
                            image_sha256 VARCHAR(64) DEFAULT '',
                            image_dhash VARCHAR(32) DEFAULT '',
                            ai_verdict VARCHAR(40) DEFAULT 'needs_review',
                            ai_confidence INTEGER DEFAULT 0,
                            ai_extracted_score INTEGER NULL,
                            ai_reason TEXT DEFAULT '',
                            ai_raw_response TEXT DEFAULT '{}',
                            review_status VARCHAR(40) DEFAULT 'pending_review',
                            reviewed_by VARCHAR(150) DEFAULT '',
                            teacher_note TEXT DEFAULT '',
                            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                            reviewed_at DATETIME NULL
                        )
                        """
                    )
                else:
                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS activity_attempts (
                            id UUID PRIMARY KEY,
                            username VARCHAR(150) NOT NULL,
                            activity_key VARCHAR(1000) NOT NULL,
                            activity_type VARCHAR(50) DEFAULT 'exercise',
                            title VARCHAR(500) DEFAULT '',
                            level VARCHAR(20) DEFAULT 'A1',
                            source_domain VARCHAR(120) DEFAULT '',
                            verification_method VARCHAR(50) DEFAULT 'screenshot_ai',
                            status VARCHAR(40) DEFAULT 'started',
                            started_at TIMESTAMPTZ DEFAULT NOW(),
                            completed_at TIMESTAMPTZ NULL,
                            metadata JSONB DEFAULT '{}'::jsonb
                        );
                        CREATE INDEX IF NOT EXISTS idx_act_attempts_user_key
                            ON activity_attempts (username, activity_key);
                        CREATE TABLE IF NOT EXISTS activity_verification_proofs (
                            id UUID PRIMARY KEY,
                            attempt_id UUID NULL,
                            submission_id UUID NULL,
                            username VARCHAR(150) NOT NULL,
                            activity_key VARCHAR(1000) NOT NULL,
                            activity_title VARCHAR(500) DEFAULT '',
                            activity_type VARCHAR(50) DEFAULT 'exercise',
                            source_domain VARCHAR(120) DEFAULT '',
                            image_url VARCHAR(1000) DEFAULT '',
                            image_sha256 VARCHAR(64) DEFAULT '',
                            image_dhash VARCHAR(32) DEFAULT '',
                            ai_verdict VARCHAR(40) DEFAULT 'needs_review',
                            ai_confidence INTEGER DEFAULT 0,
                            ai_extracted_score INTEGER NULL,
                            ai_reason TEXT DEFAULT '',
                            ai_raw_response JSONB DEFAULT '{}'::jsonb,
                            review_status VARCHAR(40) DEFAULT 'pending_review',
                            reviewed_by VARCHAR(150) DEFAULT '',
                            teacher_note TEXT DEFAULT '',
                            created_at TIMESTAMPTZ DEFAULT NOW(),
                            reviewed_at TIMESTAMPTZ NULL
                        );
                        CREATE INDEX IF NOT EXISTS idx_act_proofs_user_sha
                            ON activity_verification_proofs (username, image_sha256);
                        CREATE INDEX IF NOT EXISTS idx_act_proofs_review_status
                            ON activity_verification_proofs (review_status, created_at DESC);
                        """
                    )
            _VERIFICATION_TABLES_READY = True
        except Exception as exc:
            logger.warning(f"[ActivityVerification] Could not ensure verification tables: {exc}")


class ActivityVerificationService:
    """
    Motor unificado de verificação antifraude para atividades externas e podcasts:
    - Modo 1: Player Interativo Nativo dentro do Tati_AI (Test-English multi-aba, correção 100% server-side).
    - Modo 2: Comprovante por Print (Ctrl+V / Upload) validado por Gemini Vision + detector de reuso (SHA-256 / dHash)
      + tempo mínimo rastreado no servidor + fila de revisão humana pela Professora Tatiana.
    - Modo 3: Quick Listening Check (3 perguntas do transcript/episódio) para Podcasts (/listenings/:id).
    """

    # ------------------------------------------------------------------
    # CONFIGURATION (shared across staff & students)
    # ------------------------------------------------------------------

    @staticmethod
    def _config_file_path() -> str:
        media_root = getattr(settings, "MEDIA_ROOT", "") or os.path.join(settings.BASE_DIR, "media")
        cfg_dir = os.path.join(str(media_root), "config")
        os.makedirs(cfg_dir, exist_ok=True)
        return os.path.join(cfg_dir, "activity_verification_policy.json")

    @classmethod
    def get_verification_config(cls) -> Dict[str, Any]:
        cached = cache.get(_CONFIG_CACHE_KEY)
        if isinstance(cached, dict) and cached.get("mode") in VALID_VERIFICATION_MODES:
            return dict(cached)

        data: Optional[Dict[str, Any]] = None
        try:
            fpath = cls._config_file_path()
            if os.path.isfile(fpath):
                with open(fpath, "r", encoding="utf-8") as f:
                    parsed = json.load(f)
                if isinstance(parsed, dict):
                    data = parsed
        except Exception as exc:
            logger.debug(f"[ActivityVerification] Config file read skipped: {exc}")

        if not data:
            try:
                for staff in User.objects.filter(role__in=["professor", "programador", "admin"]).only("profile")[:5]:
                    prof = staff.profile if isinstance(staff.profile, dict) else {}
                    mirrored = prof.get("activity_verification_policy")
                    if isinstance(mirrored, dict):
                        data = dict(mirrored)
                        break
            except Exception:
                pass

        cfg = dict(DEFAULT_VERIFICATION_CONFIG)
        if isinstance(data, dict):
            if data.get("mode") in VALID_VERIFICATION_MODES:
                cfg["mode"] = data["mode"]
            if data.get("min_seconds_external") is not None:
                cfg["min_seconds_external"] = max(0, min(600, int(data["min_seconds_external"])))
            if data.get("min_seconds_listening") is not None:
                cfg["min_seconds_listening"] = max(0, min(600, int(data["min_seconds_listening"])))
            if data.get("min_passing_score") is not None:
                cfg["min_passing_score"] = max(50, min(100, int(data["min_passing_score"])))
            if data.get("require_verification") is not None:
                cfg["require_verification"] = bool(data["require_verification"])
            if data.get("allow_proof_fallback_on_native_error") is not None:
                cfg["allow_proof_fallback_on_native_error"] = bool(data["allow_proof_fallback_on_native_error"])
            if data.get("anti_spam_max_per_10min") is not None:
                cfg["anti_spam_max_per_10min"] = max(2, min(50, int(data["anti_spam_max_per_10min"])))
            cfg["updated_by"] = str(data.get("updated_by") or "")
            cfg["updated_at"] = data.get("updated_at")

        cache.set(_CONFIG_CACHE_KEY, cfg, timeout=300)
        return cfg

    @classmethod
    def update_verification_config(cls, staff_user: User, payload: Dict[str, Any]) -> Dict[str, Any]:
        cfg = cls.get_verification_config()
        if "mode" in payload and payload["mode"] in VALID_VERIFICATION_MODES:
            cfg["mode"] = payload["mode"]
        if "min_seconds_external" in payload and payload["min_seconds_external"] is not None:
            cfg["min_seconds_external"] = max(0, min(600, int(payload["min_seconds_external"])))
        if "min_seconds_listening" in payload and payload["min_seconds_listening"] is not None:
            cfg["min_seconds_listening"] = max(0, min(600, int(payload["min_seconds_listening"])))
        if "min_passing_score" in payload and payload["min_passing_score"] is not None:
            cfg["min_passing_score"] = max(50, min(100, int(payload["min_passing_score"])))
        if "require_verification" in payload and payload["require_verification"] is not None:
            cfg["require_verification"] = bool(payload["require_verification"])
        if "allow_proof_fallback_on_native_error" in payload and payload["allow_proof_fallback_on_native_error"] is not None:
            cfg["allow_proof_fallback_on_native_error"] = bool(payload["allow_proof_fallback_on_native_error"])
        if "anti_spam_max_per_10min" in payload and payload["anti_spam_max_per_10min"] is not None:
            cfg["anti_spam_max_per_10min"] = max(2, min(50, int(payload["anti_spam_max_per_10min"])))

        cfg["updated_by"] = getattr(staff_user, "username", "staff")
        cfg["updated_at"] = datetime.now(timezone.utc).isoformat()

        try:
            with open(cls._config_file_path(), "w", encoding="utf-8") as f:
                json.dump(cfg, f, ensure_ascii=False, indent=2)
        except Exception as exc:
            logger.warning(f"[ActivityVerification] Could not write policy file: {exc}")

        try:
            prof = staff_user.profile if isinstance(staff_user.profile, dict) else {}
            prof["activity_verification_policy"] = cfg
            staff_user.profile = prof
            staff_user.save(update_fields=["profile"])
        except Exception as exc:
            logger.debug(f"[ActivityVerification] Could not mirror policy to staff profile: {exc}")

        cache.set(_CONFIG_CACHE_KEY, cfg, timeout=300)
        return cfg

    # ------------------------------------------------------------------
    # HELPERS: CLASSIFICATION, NORMALIZATION & IMAGE HASHING
    # ------------------------------------------------------------------

    @staticmethod
    def normalize_activity_key(raw_key: str) -> str:
        cleaned = str(raw_key or "").strip()
        if not cleaned:
            return ""
        if cleaned.startswith(("http://", "https://")):
            return ActivityPlaywrightScraper.normalize_url(cleaned)
        return cleaned

    @staticmethod
    def extract_domain(url: str) -> str:
        raw = str(url or "").strip()
        if not raw.startswith(("http://", "https://")):
            return ""
        try:
            return (urlparse(raw).hostname or "").lower().replace("www.", "")
        except Exception:
            return ""

    @classmethod
    def is_student_verification_required(
        cls,
        user: Optional[User],
        activity_type: str,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> bool:
        """Retorna True se esta submissão exige verificação real (somente para alunos)."""
        if not user or not isinstance(user, User):
            return False
        role = str(getattr(user, "role", "student") or "student").strip().lower()
        if role in ("professor", "teacher", "programador", "programmer", "admin", "administrator"):
            return False

        cfg = cls.get_verification_config()
        if not cfg.get("require_verification", True):
            return False

        act_type = str(activity_type or "").strip().lower()
        meta = metadata if isinstance(metadata, dict) else {}
        meta_cat = str(meta.get("category") or "").strip().lower()
        url = str(meta.get("url") or meta.get("route") or "").strip().lower()

        if act_type in NATIVE_EXEMPT_TYPES or meta_cat in NATIVE_EXEMPT_TYPES:
            return False
        if url.startswith(("http://", "https://")) or url.startswith("/listenings/"):
            return True
        if act_type in VERIFIABLE_ACTIVITY_TYPES or meta_cat in VERIFIABLE_ACTIVITY_TYPES:
            return True
        return False

    @classmethod
    def supports_native_mode(cls, url: str, category: str = "") -> bool:
        """Indica se esta atividade suporta o Player Interativo Nativo dentro do Tati_AI."""
        norm_url = cls.normalize_activity_key(url).lower()
        cat_low = str(category or "").strip().lower()
        if "test-english.com" in norm_url:
            if any(seg in norm_url for seg in ("/grammar-points/", "/vocabulary/", "/reading/", "/listening/")):
                return True
            if cat_low in ("grammar", "vocabulary", "reading", "listening", "listenings"):
                return True
        return False

    @classmethod
    def is_activity_verified_for_student(
        cls,
        username: str,
        *,
        activity_key: str = "",
        title: str = "",
        step_id: str = "",
    ) -> bool:
        """Verifica se o aluno já possui uma ActivitySubmission verificada para esta atividade."""
        from django.db.models import Q

        norm_key = cls.normalize_activity_key(activity_key)
        clean_title = str(title or "").strip().lower()
        clean_step_id = str(step_id or "").strip().lower()

        subs = list(
            ActivitySubmission.objects.filter(
                username__iexact=username,
                status="completed",
                score__gt=0,
            ).only("id", "score", "status", "metadata")[:250]
        )
        for s in subs:
            meta = s.metadata if isinstance(s.metadata, dict) else {}
            ver = meta.get("verification") if isinstance(meta.get("verification"), dict) else {}
            ver_status = str(ver.get("status") or meta.get("verification_status") or "").lower()
            if ver_status not in ("verified", "teacher_approved", "auto_approved"):
                continue

            sub_urls = {
                cls.normalize_activity_key(meta.get("url") or "").lower(),
                cls.normalize_activity_key(meta.get("activity_id") or "").lower(),
                cls.normalize_activity_key(meta.get("id") or "").lower(),
                str(meta.get("slug") or "").strip().lower(),
            }
            sub_urls.discard("")
            sub_title = str(meta.get("title") or "").strip().lower()

            if norm_key and norm_key.lower() in sub_urls:
                return True
            if clean_step_id and clean_step_id in sub_urls:
                return True
            if clean_title and sub_title and clean_title == sub_title:
                return True
        return False

    @staticmethod
    def _compute_image_hashes(image_bytes: bytes) -> Tuple[str, str]:
        """Calcula SHA-256 exato + dHash perceptual (64-bit) usando Pillow para detectar prints repetidos."""
        sha = hashlib.sha256(image_bytes).hexdigest()
        dhash = ""
        try:
            from PIL import Image

            with Image.open(io.BytesIO(image_bytes)) as img:
                gray = img.convert("L").resize((9, 8), Image.Resampling.LANCZOS)
                pixels = list(gray.getdata())
                bits = 0
                for row in range(8):
                    row_start = row * 9
                    for col in range(8):
                        left = pixels[row_start + col]
                        right = pixels[row_start + col + 1]
                        bits = (bits << 1) | (1 if left > right else 0)
                dhash = f"{bits:016x}"
        except Exception as exc:
            logger.debug(f"[ActivityVerification] dHash skipped: {exc}")
        return sha, dhash

    @staticmethod
    def _hamming_distance_hex(h1: str, h2: str) -> int:
        if not h1 or not h2 or len(h1) != len(h2):
            return 64
        try:
            return (int(h1, 16) ^ int(h2, 16)).bit_count()
        except Exception:
            return 64

    @classmethod
    def _check_anti_spam(cls, username: str) -> None:
        cfg = cls.get_verification_config()
        max_allowed = int(cfg.get("anti_spam_max_per_10min", 10))
        cutoff = django_timezone.now() - timedelta(minutes=10)
        recent = ActivitySubmission.objects.filter(
            username__iexact=username,
            status="completed",
            created_at__gte=cutoff,
        ).count()
        if recent >= max_allowed:
            raise HttpError(
                429,
                "Muitas conclusões em sequência rápida. Faça as atividades com calma e tente novamente em alguns minutos.",
            )

    # ------------------------------------------------------------------
    # STEP 1: START ATTEMPT (server-side timer + background scrape warm)
    # ------------------------------------------------------------------

    @classmethod
    def start_attempt(
        cls,
        user: User,
        *,
        activity_key: str,
        activity_type: str = "exercise",
        title: str = "",
        level: str = "A1",
        url: str = "",
        method: str = "screenshot_ai",
        trail_phase_id: str = "",
        trail_step_id: str = "",
    ) -> Dict[str, Any]:
        ensure_verification_tables()
        cfg = cls.get_verification_config()

        raw_key = url or activity_key
        norm_key = cls.normalize_activity_key(raw_key)
        if not norm_key:
            raise HttpError(400, "activity_key ou url é obrigatório.")

        domain = cls.extract_domain(url or norm_key)
        supports_native = cls.supports_native_mode(url or norm_key, activity_type)

        # Reaproveita tentativa ativa recente (< 2 horas) do mesmo aluno para não zerar o cronômetro se reabrir o modal
        two_hours_ago = django_timezone.now() - timedelta(hours=2)
        existing = (
            ActivityAttempt.objects.filter(
                username__iexact=user.username,
                activity_key=norm_key,
                status="started",
                started_at__gte=two_hours_ago,
            )
            .order_by("-started_at")
            .first()
        )

        if existing:
            attempt = existing
            if trail_phase_id or trail_step_id:
                meta = dict(attempt.metadata or {})
                if trail_phase_id:
                    meta["trail_phase_id"] = trail_phase_id
                if trail_step_id:
                    meta["trail_step_id"] = trail_step_id
                attempt.metadata = meta
                attempt.save(update_fields=["metadata"])
        else:
            attempt = ActivityAttempt.objects.create(
                username=user.username,
                activity_key=norm_key,
                activity_type=str(activity_type or "exercise")[:50],
                title=str(title or "")[:500],
                level=str(level or "A1")[:20],
                source_domain=domain[:120],
                verification_method=method[:50],
                status="started",
                metadata={
                    "url": url or norm_key,
                    "trail_phase_id": trail_phase_id,
                    "trail_step_id": trail_step_id,
                },
            )

        # Pré-aquece o exercício nativo em background caso o modo permita nativo e ainda não esteja no banco
        if supports_native and cfg["mode"] in ("both", "native_first"):
            cat_clean = ActivityPlaywrightScraper.classify_category(activity_type, {"category": activity_type}, norm_key)
            if cat_clean and not ScrapedActivityContent.objects.filter(url=norm_key).exists():
                def _bg_warm():
                    try:
                        cls._generate_native_cefr_exercise_with_ai(
                            url=norm_key,
                            category=cat_clean,
                            level=level or "A1",
                            title=title,
                        )
                    except Exception as err:
                        logger.debug(f"[ActivityVerification] Background warm skipped for {norm_key}: {err}")

                threading.Thread(target=_bg_warm, daemon=True, name="warm_native_activity").start()

        elapsed = max(0, int((django_timezone.now() - attempt.started_at).total_seconds()))
        min_sec = (
            int(cfg["min_seconds_listening"])
            if str(activity_type).lower() in ("podcast", "podcasts") or norm_key.startswith("/listenings/")
            else int(cfg["min_seconds_external"])
        )

        return {
            "ok": True,
            "attempt_id": str(attempt.id),
            "activity_key": norm_key,
            "started_at": attempt.started_at.isoformat(),
            "elapsed_seconds": elapsed,
            "min_seconds_required": min_sec,
            "remaining_seconds": max(0, min_sec - elapsed),
            "supports_native": supports_native,
            "policy_mode": cfg["mode"],
        }

    # ------------------------------------------------------------------
    # MODE 1: NATIVE INTERACTIVE EXERCISE INSIDE TATI_AI (TEST-ENGLISH)
    # ------------------------------------------------------------------

    @staticmethod
    def _build_exercises_from_scraped(row: ScrapedActivityContent) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
        """
        Retorna (exercises_with_answers, media_info) a partir de ScrapedActivityContent,
        suportando tanto o novo formato multi-aba em extra_data quanto registros legados em questions.
        """
        extra = row.extra_data if isinstance(row.extra_data, dict) else {}
        raw_exercises = extra.get("exercises") if isinstance(extra.get("exercises"), list) else []

        exercises: List[Dict[str, Any]] = []
        if raw_exercises:
            for t_idx, ex in enumerate(raw_exercises, start=1):
                if not isinstance(ex, dict):
                    continue
                qs = ex.get("questions") or []
                cleaned_qs = []
                for q_idx, q in enumerate(qs, start=1):
                    if not isinstance(q, dict) or not str(q.get("question") or "").strip():
                        continue
                    qid = str(q.get("id") or f"ex{t_idx}_q{q_idx}")
                    opts = list(q.get("options") or [])
                    itype = str(q.get("input_type") or ("mcq" if opts else "fill_blank"))
                    ans = str(q.get("correct_answer") or "").strip()
                    accepted = list(q.get("accepted_answers") or ([ans] if ans else []))
                    cleaned_qs.append({
                        "id": qid,
                        "number": int(q.get("number") or q_idx),
                        "question": str(q.get("question") or "").strip(),
                        "input_type": itype,
                        "options": opts,
                        "correct_answer": ans,
                        "accepted_answers": accepted,
                        "explanation": str(q.get("explanation") or "").strip(),
                    })
                if cleaned_qs:
                    exercises.append({
                        "tab_index": int(ex.get("tab_index") or t_idx),
                        "tab_label": str(ex.get("tab_label") or f"Exercise {t_idx}"),
                        "instructions": str(ex.get("instructions") or "").strip(),
                        "questions": cleaned_qs,
                    })

        # Fallback para registros antigos que só têm row.questions plano
        if not exercises and isinstance(row.questions, list) and row.questions:
            grouped: Dict[int, Dict[str, Any]] = {}
            for idx, q in enumerate(row.questions, start=1):
                if not isinstance(q, dict) or not str(q.get("question") or "").strip():
                    continue
                t_idx = int(q.get("tab_index") or 1)
                t_lbl = str(q.get("tab_label") or f"Exercise {t_idx}")
                if t_idx not in grouped:
                    grouped[t_idx] = {
                        "tab_index": t_idx,
                        "tab_label": t_lbl,
                        "instructions": "",
                        "questions": [],
                    }
                opts = list(q.get("options") or [])
                ans = str(q.get("correct_answer") or "").strip()
                accepted = list(q.get("accepted_answers") or ([ans] if ans else []))
                grouped[t_idx]["questions"].append({
                    "id": str(q.get("id") or f"ex{t_idx}_q{idx}"),
                    "number": int(q.get("number") or idx),
                    "question": str(q.get("question") or "").strip(),
                    "input_type": str(q.get("input_type") or ("mcq" if opts else "fill_blank")),
                    "options": opts,
                    "correct_answer": ans,
                    "accepted_answers": accepted,
                    "explanation": str(q.get("explanation") or "").strip(),
                })
            exercises = [grouped[k] for k in sorted(grouped.keys())]

        media_info = {
            "reading_text": row.reading_text or "",
            "audio_text": row.audio_text or "",
            "explanation_text": str(extra.get("explanation_text") or row.raw_content or "").strip(),
            "media_embed_url": str(extra.get("media_embed_url") or "").strip(),
        }
        return exercises, media_info

    @classmethod
    def _generate_native_cefr_exercise_with_ai(
        cls,
        *,
        url: str,
        category: str,
        level: str,
        title: str,
        slug: str = "",
    ) -> Optional[ScrapedActivityContent]:
        """
        Gera um exercício interativo 100% original da Tati_AI alinhado ao tópico e nível CEFR
        (2 abas: Exercise 1 Multiple Choice + Exercise 2 Fill in the Blanks, mais Reading Text,
        Listening Script ou Grammar/Vocab Explanation) via Groq/Gemini e salva no PostgreSQL
        para reuso instantâneo e compatibilidade com os exames trimestrais.
        """
        ensure_scraped_activity_table()
        lvl = (level or "A1").strip().upper()
        cat = (category or "grammar").strip().lower()
        clean_title = (title or slug.replace("-", " ").title() or f"{lvl} {cat.title()} Practice").strip()
        if not slug and url:
            slug = urlparse(url).path.strip("/").split("/")[-1]

        extra_media_spec = ""
        if cat == "reading":
            extra_media_spec = (
                'Include a rich original "reading_text" (160-230 words, strictly CEFR '
                f'{lvl}) and base ALL Exercise 1 and Exercise 2 questions directly on facts/vocabulary from that text.'
            )
        elif cat == "listening":
            extra_media_spec = (
                'Include a natural spoken dialogue or monologue in "audio_text" (140-200 words, strictly CEFR '
                f'{lvl}) and base ALL Exercise 1 and Exercise 2 questions directly on what is said in "audio_text".'
            )
        else:
            extra_media_spec = (
                'Include a concise, practical "explanation_text" (3-5 clear bullet rules + examples in English, CEFR '
                f'{lvl}) explaining "{clean_title}".'
            )

        prompt = f"""You are Teacher Tatiana Duarte's pedagogical curriculum author for the Tati_AI English platform.
Create a complete, original, high-quality interactive CEFR {lvl} English {cat} activity on the exact topic:
"{clean_title}"

Requirements:
- Strictly match CEFR level {lvl} vocabulary and grammar complexity.
- {extra_media_spec}
- Create 2 exercise tabs in "exercises":
  1) Tab 1 ("Exercise 1 — Multiple Choice"): 5 clear questions with "input_type": "mcq", 4 distinct options, exact "correct_answer" matching one of the options, and a helpful 1-sentence "explanation".
  2) Tab 2 ("Exercise 2 — Fill in the Blanks"): 5 clear fill-in-the-blank sentences using "_______" where the student types a short 1-3 word English answer ("input_type": "fill_blank", "options": [], "correct_answer", "accepted_answers" list with valid contractions/variants, and "explanation").
- Every sentence, option, and explanation must be 100% natural English and unambiguous (only ONE clearly correct answer per question).

Return ONLY valid JSON (no markdown fences) with this exact structure:
{{
  "title": "{clean_title}",
  "explanation_text": "...",
  "reading_text": "",
  "audio_text": "",
  "exercises": [
    {{
      "tab_index": 1,
      "tab_label": "Exercise 1",
      "instructions": "Choose the correct option for each sentence.",
      "questions": [
        {{
          "id": "ex1_q1",
          "number": 1,
          "question": "...",
          "input_type": "mcq",
          "options": ["opt1", "opt2", "opt3", "opt4"],
          "correct_answer": "opt1",
          "accepted_answers": ["opt1"],
          "explanation": "..."
        }}
      ]
    }},
    {{
      "tab_index": 2,
      "tab_label": "Exercise 2",
      "instructions": "Complete each sentence with the correct word or form.",
      "questions": [
        {{
          "id": "ex2_q1",
          "number": 1,
          "question": "She _______ to school every day.",
          "input_type": "fill_blank",
          "options": [],
          "correct_answer": "goes",
          "accepted_answers": ["goes"],
          "explanation": "..."
        }}
      ]
    }}
  ]
}}"""

        raw_txt = ""
        # 1. Groq (rápido: ~1.5-2.5s!)
        groq_key = os.getenv("GROQ_API_KEY") or os.getenv("GROQ_API_KEY_1")
        if groq_key:
            try:
                from groq import Groq

                client = Groq(api_key=groq_key, timeout=25.0)
                for g_model in (
                    os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile"),
                    "llama-3.1-8b-instant",
                ):
                    try:
                        comp = client.chat.completions.create(
                            model=g_model,
                            messages=[
                                {"role": "system", "content": "Output strictly valid JSON only. Never wrap in markdown."},
                                {"role": "user", "content": prompt},
                            ],
                            temperature=0.35,
                            max_tokens=2600,
                            response_format={"type": "json_object"},
                        )
                        raw_txt = (comp.choices[0].message.content or "").strip()
                        if raw_txt:
                            break
                    except Exception as g_err:
                        logger.debug(f"[ActivityVerification] Groq native exercise model '{g_model}' failed: {g_err}")
            except Exception as err:
                logger.warning(f"[ActivityVerification] Groq client error generating native exercise: {err}")

        # 2. Fallback Gemini
        if not raw_txt:
            gemini_key = os.getenv("GEMINI_API_KEY") or os.getenv("GEMINI_API_KEY_1")
            if gemini_key:
                try:
                    import google.generativeai as genai

                    genai.configure(api_key=gemini_key)
                    for gem_model in ("gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-2.0-flash"):
                        try:
                            model = genai.GenerativeModel(gem_model)
                            resp = model.generate_content(
                                prompt,
                                generation_config={
                                    "temperature": 0.35,
                                    "max_output_tokens": 2600,
                                    "response_mime_type": "application/json",
                                },
                            )
                            raw_txt = (getattr(resp, "text", "") or "").strip()
                            if raw_txt:
                                break
                        except Exception as gem_err:
                            logger.debug(f"[ActivityVerification] Gemini native exercise '{gem_model}' failed: {gem_err}")
                except Exception as err:
                    logger.warning(f"[ActivityVerification] Gemini error generating native exercise: {err}")

        if not raw_txt:
            return None

        try:
            cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_txt, flags=re.I | re.S).strip()
            m = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
            parsed = json.loads(m.group(0) if m else cleaned)
        except Exception as parse_err:
            logger.warning(f"[ActivityVerification] Could not parse generated native exercise JSON: {parse_err}")
            return None

        raw_exercises = parsed.get("exercises") if isinstance(parsed.get("exercises"), list) else []
        cleaned_exercises: List[Dict[str, Any]] = []
        flat_questions: List[Dict[str, Any]] = []

        for t_idx, ex in enumerate(raw_exercises[:3], start=1):
            if not isinstance(ex, dict):
                continue
            t_label = str(ex.get("tab_label") or f"Exercise {t_idx}").strip()
            t_instr = str(ex.get("instructions") or "").strip()
            qs_out = []
            for q_idx, q in enumerate(ex.get("questions") or [], start=1):
                if not isinstance(q, dict) or not str(q.get("question") or "").strip():
                    continue
                opts = [str(o).strip() for o in (q.get("options") or []) if str(o).strip()]
                corr = str(q.get("correct_answer") or "").strip()
                if not corr and opts:
                    corr = opts[0]
                if not corr:
                    continue
                itype = str(q.get("input_type") or ("mcq" if opts else "fill_blank")).strip().lower()
                if itype == "mcq" and opts and corr not in opts:
                    opts[0] = corr
                accepted = [str(a).strip() for a in (q.get("accepted_answers") or []) if str(a).strip()]
                if corr not in accepted:
                    accepted.insert(0, corr)
                q_obj = {
                    "id": f"ex{t_idx}_q{q_idx}",
                    "number": q_idx,
                    "tab_index": t_idx,
                    "tab_label": t_label,
                    "question": str(q["question"]).strip(),
                    "input_type": itype if itype in ("mcq", "select", "fill_blank") else ("mcq" if opts else "fill_blank"),
                    "options": opts[:6],
                    "correct_answer": corr,
                    "accepted_answers": accepted,
                    "explanation": str(q.get("explanation") or "").strip(),
                }
                qs_out.append(q_obj)
                flat_questions.append(dict(q_obj, global_number=len(flat_questions) + 1))

            if qs_out:
                cleaned_exercises.append({
                    "tab_index": t_idx,
                    "tab_label": t_label,
                    "instructions": t_instr,
                    "questions": qs_out,
                })

        if not flat_questions:
            return None

        now = django_timezone.now()
        reading_txt = str(parsed.get("reading_text") or "").strip()[:5000]
        audio_txt = str(parsed.get("audio_text") or "").strip()[:4500]
        expl_txt = str(parsed.get("explanation_text") or "").strip()[:3500]
        extra_data = {
            "origin": "tati_ai_native",
            "exercises": cleaned_exercises,
            "explanation_text": expl_txt,
            "media_embed_url": "",
            "source_url": url,
            "tabs_count": len(cleaned_exercises),
        }

        existing = ScrapedActivityContent.objects.filter(url=url).first()
        if existing:
            existing.slug = slug[:255]
            existing.title = clean_title[:500]
            existing.category = cat
            existing.level = lvl
            existing.reading_text = reading_txt
            existing.audio_text = audio_txt
            existing.questions = flat_questions
            existing.raw_content = expl_txt
            existing.extra_data = extra_data
            existing.updated_at = now
            existing.save()
            return existing

        return ScrapedActivityContent.objects.create(
            id=uuid.uuid4(),
            url=url,
            slug=slug[:255],
            title=clean_title[:500],
            category=cat,
            level=lvl,
            reading_text=reading_txt,
            audio_text=audio_txt,
            questions=flat_questions,
            raw_content=expl_txt,
            extra_data=extra_data,
            scraped_at=now,
            updated_at=now,
        )

    @classmethod
    def get_native_exercise(
        cls,
        user: User,
        *,
        url: str,
        category: str = "grammar",
        level: str = "A1",
        title: str = "",
        slug: str = "",
        force_refresh: bool = False,
        trail_phase_id: str = "",
        trail_step_id: str = "",
    ) -> Dict[str, Any]:
        ensure_verification_tables()
        cfg = cls.get_verification_config()
        norm_url = cls.normalize_activity_key(url)

        if not norm_url or not cls.supports_native_mode(norm_url, category):
            return {
                "ok": False,
                "fallback_to_proof": True,
                "error": "Esta atividade usa plataforma externa interativa e deve ser confirmada com comprovante (print).",
            }

        cat_clean = ActivityPlaywrightScraper.classify_category(category, {"category": category}, norm_url) or "grammar"

        row = ScrapedActivityContent.objects.filter(url=norm_url).first()
        has_valid_questions = bool(
            row and (row.questions or (isinstance(row.extra_data, dict) and row.extra_data.get("exercises")))
        )
        if force_refresh or not has_valid_questions:
            row = cls._generate_native_cefr_exercise_with_ai(
                url=norm_url,
                category=cat_clean,
                level=level or "A1",
                title=title,
                slug=slug,
            )

        if not row:
            return {
                "ok": False,
                "fallback_to_proof": True,
                "error": "Não foi possível gerar os exercícios dentro do sistema agora. Use a opção de Comprovante por Print.",
            }

        exercises_full, media_info = cls._build_exercises_from_scraped(row)
        total_questions = sum(len(ex["questions"]) for ex in exercises_full)
        if total_questions == 0:
            return {
                "ok": False,
                "fallback_to_proof": True,
                "error": "Esta atividade não possui questões prontas no modo nativo. Use a opção de Comprovante por Print.",
            }

        # Cria/reutiliza tentativa para este exercício nativo
        attempt = ActivityAttempt.objects.create(
            username=user.username,
            activity_key=norm_url,
            activity_type=cat_clean,
            title=str(title or row.title or slug)[:500],
            level=str(level or row.level or "A1")[:20],
            source_domain=cls.extract_domain(norm_url),
            verification_method="native_interactive",
            status="started",
            metadata={
                "url": norm_url,
                "slug": slug or row.slug,
                "scraped_id": str(row.id),
                "total_questions": total_questions,
                "trail_phase_id": trail_phase_id,
                "trail_step_id": trail_step_id,
            },
        )

        # Strip strictly ALL answers & explanations before sending to the student frontend!
        sanitized_exercises = []
        for ex in exercises_full:
            sanitized_exercises.append({
                "tab_index": ex["tab_index"],
                "tab_label": ex["tab_label"],
                "instructions": ex["instructions"],
                "questions": [
                    {
                        "id": q["id"],
                        "number": q["number"],
                        "question": q["question"],
                        "input_type": q["input_type"],
                        "options": q["options"],
                    }
                    for q in ex["questions"]
                ],
            })

        return {
            "ok": True,
            "attempt_id": str(attempt.id),
            "activity_key": norm_url,
            "title": title or row.title,
            "category": cat_clean,
            "level": level or row.level,
            "reading_text": media_info["reading_text"],
            "audio_embed_url": media_info["media_embed_url"],
            "audio_text": media_info["audio_text"] if cat_clean == "listening" else "",
            "audio_script_available": bool(media_info["audio_text"]),
            "explanation_text": media_info["explanation_text"],
            "exercises": sanitized_exercises,
            "tabs_count": len(sanitized_exercises),
            "total_questions": total_questions,
            "min_passing_score": int(cfg["min_passing_score"]),
        }

    @staticmethod
    def _normalize_english_answer(raw: str) -> str:
        s = str(raw or "").strip().lower()
        # Normaliza aspas tipográficas e espaços
        s = s.replace("’", "'").replace("‘", "'").replace("`", "'").replace("´", "'")
        s = re.sub(r"\s+", " ", s)
        s = s.strip(" .,!?;:\"'")
        return s

    @classmethod
    def _answers_match(cls, student_raw: str, accepted_list: List[str]) -> bool:
        st = cls._normalize_english_answer(student_raw)
        if not st:
            return False

        def _expand_variants(txt: str) -> set[str]:
            variants = {txt}
            for short_f, long_f in _ENGLISH_CONTRACTIONS:
                if short_f in txt:
                    variants.add(txt.replace(short_f, long_f))
                if long_f in txt:
                    variants.add(txt.replace(long_f, short_f))
            return variants

        st_variants = _expand_variants(st)
        for acc in accepted_list:
            norm_acc = cls._normalize_english_answer(acc)
            if not norm_acc:
                continue
            acc_variants = _expand_variants(norm_acc)
            if st_variants & acc_variants:
                return True
        return False

    @classmethod
    def submit_native_exercise(
        cls,
        user: User,
        *,
        attempt_id: str,
        answers: Dict[str, str],
    ) -> Dict[str, Any]:
        ensure_verification_tables()
        cfg = cls.get_verification_config()

        attempt = ActivityAttempt.objects.filter(id=attempt_id, username__iexact=user.username).first()
        if not attempt:
            raise HttpError(404, "Tentativa de exercício não encontrada.")

        row = ScrapedActivityContent.objects.filter(url=attempt.activity_key).first()
        if not row:
            raise HttpError(404, "Conteúdo do exercício não encontrado no servidor.")

        exercises_full, _ = cls._build_exercises_from_scraped(row)
        all_qs: List[Dict[str, Any]] = [q for ex in exercises_full for q in ex["questions"]]
        if not all_qs:
            raise HttpError(400, "Exercício sem questões válidas.")

        # Exige resposta em todas as questões para evitar chute parcial
        unanswered = [q["id"] for q in all_qs if not str(answers.get(q["id"]) or "").strip()]
        if unanswered:
            raise HttpError(
                400,
                f"Responda todas as questões antes de enviar ({len(all_qs) - len(unanswered)}/{len(all_qs)} respondidas).",
            )

        correct_count = 0
        results: List[Dict[str, Any]] = []
        wrong_items: List[Dict[str, Any]] = []

        for q in all_qs:
            qid = q["id"]
            st_ans = str(answers.get(qid) or "").strip()
            accepted = q.get("accepted_answers") or ([q["correct_answer"]] if q.get("correct_answer") else [])
            is_correct = cls._answers_match(st_ans, accepted) if accepted else True
            if is_correct:
                correct_count += 1
            else:
                wrong_items.append({"question": q["question"], "student": st_ans, "correct": q.get("correct_answer") or ""})

            results.append({
                "id": qid,
                "number": q["number"],
                "question": q["question"],
                "student_answer": st_ans,
                "is_correct": is_correct,
                "correct_answer": q.get("correct_answer") or "",
                "explanation": q.get("explanation") or "",
            })

        total = len(all_qs)
        score = round((correct_count / total) * 100) if total else 0
        min_passing = int(cfg["min_passing_score"])
        passed = score >= min_passing

        # Registra erros reais em UserError para alimentar Teacher Tati AI e Hermes
        if wrong_items:
            try:
                from apps.users.models import UserError

                for w in wrong_items[:5]:
                    if w["correct"]:
                        UserError.objects.create(
                            username=user.username,
                            incorrect_text=f"{w['question'][:180]} -> {w['student'][:80]}",
                            correct_text=w["correct"][:240],
                            category=attempt.activity_type or "grammar",
                        )
            except Exception as err:
                logger.debug(f"[ActivityVerification] UserError logging skipped: {err}")

        xp_earned = 0
        new_total_xp = user.total_xp
        submission_id = None

        if passed:
            cls._check_anti_spam(user.username)
            attempt.status = "verified"
            attempt.completed_at = django_timezone.now()
            attempt.metadata = {
                **(attempt.metadata or {}),
                "score": score,
                "correct_count": correct_count,
                "total_questions": total,
            }
            attempt.save(update_fields=["status", "completed_at", "metadata"])

            sub_res = cls._finalize_verified_submission(
                user=user,
                activity_key=attempt.activity_key,
                activity_type=attempt.activity_type,
                title=attempt.title,
                level=attempt.level,
                score=score,
                method="native_interactive",
                attempt_id=str(attempt.id),
                extra_meta={
                    "slug": (attempt.metadata or {}).get("slug") or row.slug,
                    "correct_count": correct_count,
                    "total_questions": total,
                    "trail_phase_id": (attempt.metadata or {}).get("trail_phase_id") or "",
                    "trail_step_id": (attempt.metadata or {}).get("trail_step_id") or "",
                },
            )
            xp_earned = int(sub_res.get("xp_earned") or 0)
            new_total_xp = int(sub_res.get("new_total_xp") or user.total_xp)
            submission_id = sub_res.get("submission_id")
        else:
            # Só revela a resposta exata se passou; se reprovou, mostra qual errou + explicação para o aluno tentar de novo!
            for r in results:
                if not r["is_correct"]:
                    r["correct_answer"] = ""

        return {
            "ok": True,
            "passed": passed,
            "verification_status": "verified" if passed else "retry_needed",
            "score": score,
            "correct_count": correct_count,
            "total_questions": total,
            "min_passing_score": min_passing,
            "xp_earned": xp_earned,
            "new_total_xp": new_total_xp,
            "submission_id": submission_id,
            "results": results,
            "message": (
                f"Excelente! Você acertou {correct_count}/{total} ({score}%) e ganhou +{xp_earned} XP!"
                if passed
                else f"Você acertou {correct_count}/{total} ({score}%). É necessário pelo menos {min_passing}% para concluir. Revise as questões destacadas e tente novamente!"
            ),
        }

    # ------------------------------------------------------------------
    # MODE 2: SCREENSHOT PROOF + GEMINI VISION + ANTI-DUPLICATE HASH
    # ------------------------------------------------------------------

    @classmethod
    def _upload_proof_image(cls, image_bytes: bytes, filename: str) -> str:
        from .assets_service import CloudinaryService

        safe_ext = os.path.splitext(filename or "proof.png")[1].lower()
        if safe_ext not in (".png", ".jpg", ".jpeg", ".webp", ".gif"):
            safe_ext = ".png"
        clean_name = f"proof_{uuid.uuid4().hex[:12]}{safe_ext}"

        try:
            CloudinaryService.configure()
            if CloudinaryService._configured:
                url = CloudinaryService.upload_file(
                    image_bytes,
                    filename=clean_name,
                    folder="tati_ai/activity_proofs",
                )
                if url:
                    return url
        except Exception as exc:
            logger.warning(f"[ActivityVerification] Cloudinary upload fallback to local media: {exc}")

        media_root = getattr(settings, "MEDIA_ROOT", "") or os.path.join(settings.BASE_DIR, "media")
        out_dir = os.path.join(str(media_root), "activity_proofs")
        os.makedirs(out_dir, exist_ok=True)
        out_path = os.path.join(out_dir, clean_name)
        with open(out_path, "wb") as f:
            f.write(image_bytes)
        media_url = getattr(settings, "MEDIA_URL", "/media/").rstrip("/")
        return f"{media_url}/activity_proofs/{clean_name}"

    @classmethod
    def _analyze_proof_with_gemini_vision(
        cls,
        *,
        image_bytes: bytes,
        filename: str,
        expected_title: str,
        expected_domain: str,
        expected_category: str,
        expected_level: str,
    ) -> Dict[str, Any]:
        gemini_key = os.getenv("GEMINI_API_KEY") or os.getenv("GEMINI_API_KEY_1")
        if not gemini_key:
            return {
                "verdict": "needs_review",
                "confidence": 0,
                "matches_site": False,
                "matches_activity_title": False,
                "appears_completed": False,
                "extracted_score": None,
                "exercises_completed_hint": "",
                "reason_pt": "IA Vision não configurada no ambiente. Comprovante encaminhado para revisão da Professora Tatiana.",
            }

        ext = os.path.splitext(filename or "proof.png")[1].lower()
        mime_map = {
            ".png": "image/png",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".webp": "image/webp",
            ".gif": "image/gif",
        }
        mime = mime_map.get(ext, "image/png")

        prompt = f"""You are an anti-cheat educational verifier for Teacher Tatiana's English platform (Tati_AI).
Analyze this screenshot submitted by an English student as proof they COMPLETED an external online activity.

Expected activity metadata:
- Title: "{expected_title}"
- Category: "{expected_category}"
- CEFR Level: "{expected_level}"
- Expected Website / Domain: "{expected_domain or 'educational website'}"

Strict evaluation criteria:
1. matches_site: Does the screenshot genuinely show the expected website/app (e.g. test-english.com, wordwall.net, lingoclip.app / LyricsTraining, liveworksheets.com, news article)?
2. matches_activity_title: Does the visible heading, topic, song, or game title reasonably match "{expected_title}" (partial match or clear topical match counts as true)?
3. appears_completed: Does the screenshot show CLEAR evidence of COMPLETION (e.g. "Score: 8/10", "Well done", "Results", green checkmarks/corrected answers, WordWall leaderboard/score screen, LingoClip score/percentage, or end of quiz)?
   - IMPORTANT: A blank exercise page with unanswered questions, a home page, or an unrelated photo/meme MUST have appears_completed = false and verdict = "rejected".
4. extracted_score: If a score or percentage is visible (e.g. 8/10 -> 80, 95% -> 95), extract it as an integer 0..100, otherwise null.
5. verdict:
   - "approved": Clearly the right site/activity AND clearly completed (confidence >= 75).
   - "needs_review": Plausible exercise screenshot, but cropped, blurry, title cut off, or partially ambiguous (confidence 40..74) so Teacher Tatiana should review it.
   - "rejected": Clearly fake, unrelated image, wrong website, or unanswered/blank exercise page.

Return ONLY valid JSON (no markdown fences) with these exact keys:
{{
  "verdict": "approved" | "needs_review" | "rejected",
  "confidence": 0-100,
  "matches_site": true | false,
  "matches_activity_title": true | false,
  "appears_completed": true | false,
  "extracted_score": integer or null,
  "exercises_completed_hint": "short text e.g. Exercise 1: 9/10",
  "reason_pt": "Explicação curta e amigável em português (1-2 frases) explicando o veredito."
}}"""

        models_to_try = [
            os.getenv("GEMINI_VISION_MODEL", "gemini-2.5-flash"),
            "gemini-2.5-flash-lite",
            "gemini-2.0-flash",
            "gemini-1.5-flash",
        ]
        # Deduplica preservando ordem
        seen_m = set()
        models_ordered = []
        for m in models_to_try:
            if m and m not in seen_m:
                seen_m.add(m)
                models_ordered.append(m)

        try:
            import google.generativeai as genai

            genai.configure(api_key=gemini_key)
            raw_text = ""
            last_err = None
            for model_name in models_ordered:
                try:
                    model = genai.GenerativeModel(model_name)
                    resp = model.generate_content(
                        [{"mime_type": mime, "data": image_bytes}, prompt],
                        generation_config={"temperature": 0.1, "max_output_tokens": 500},
                    )
                    raw_text = (getattr(resp, "text", "") or "").strip()
                    if raw_text:
                        break
                except Exception as m_err:
                    last_err = m_err
                    logger.debug(f"[ActivityVerification] Gemini Vision model '{model_name}' failed: {m_err}")

            if not raw_text:
                raise RuntimeError(str(last_err or "Empty Vision response"))

            # Remove markdown code fences se o modelo colocar
            cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_text, flags=re.IGNORECASE | re.DOTALL).strip()
            match = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
            parsed = json.loads(match.group(0) if match else cleaned)

            verdict = str(parsed.get("verdict") or "needs_review").strip().lower()
            if verdict not in ("approved", "needs_review", "rejected"):
                verdict = "needs_review"
            confidence = max(0, min(100, int(parsed.get("confidence") or 0)))
            ext_score = parsed.get("extracted_score")
            if ext_score is not None:
                try:
                    ext_score = max(0, min(100, int(round(float(ext_score)))))
                except Exception:
                    ext_score = None

            return {
                "verdict": verdict,
                "confidence": confidence,
                "matches_site": bool(parsed.get("matches_site", False)),
                "matches_activity_title": bool(parsed.get("matches_activity_title", False)),
                "appears_completed": bool(parsed.get("appears_completed", False)),
                "extracted_score": ext_score,
                "exercises_completed_hint": str(parsed.get("exercises_completed_hint") or "")[:200],
                "reason_pt": str(parsed.get("reason_pt") or "Análise concluída.")[:500],
            }
        except Exception as exc:
            logger.warning(f"[ActivityVerification] Gemini Vision failed, routing to teacher review: {exc}")
            return {
                "verdict": "needs_review",
                "confidence": 0,
                "matches_site": False,
                "matches_activity_title": False,
                "appears_completed": False,
                "extracted_score": None,
                "exercises_completed_hint": "",
                "reason_pt": "Não foi possível validar o print automaticamente agora. Enviado para revisão rápida da Professora Tatiana.",
            }

    @classmethod
    def verify_proof_screenshot(
        cls,
        user: User,
        *,
        attempt_id: str,
        image_bytes: bytes,
        filename: str,
        activity_key: str = "",
        activity_type: str = "exercise",
        title: str = "",
        level: str = "A1",
        url: str = "",
        trail_phase_id: str = "",
        trail_step_id: str = "",
    ) -> Dict[str, Any]:
        ensure_verification_tables()
        cfg = cls.get_verification_config()

        if not image_bytes or len(image_bytes) < 100:
            raise HttpError(400, "Envie uma imagem válida do comprovante da atividade.")
        if len(image_bytes) > 8 * 1024 * 1024:
            raise HttpError(400, "A imagem do comprovante deve ter no máximo 8 MB.")

        attempt = None
        if attempt_id:
            attempt = ActivityAttempt.objects.filter(id=attempt_id, username__iexact=user.username).first()

        norm_key = cls.normalize_activity_key(url or activity_key or (attempt.activity_key if attempt else ""))
        if not attempt and norm_key:
            two_hours_ago = django_timezone.now() - timedelta(hours=2)
            attempt = (
                ActivityAttempt.objects.filter(
                    username__iexact=user.username,
                    activity_key=norm_key,
                    started_at__gte=two_hours_ago,
                )
                .order_by("-started_at")
                .first()
            )

        if not attempt:
            raise HttpError(
                400,
                "Abra primeiro a atividade clicando em '1. Abrir Atividade' antes de enviar o comprovante.",
            )

        # Validação de tempo mínimo server-side
        min_sec = int(cfg.get("min_seconds_external", 45))
        elapsed = max(0, int((django_timezone.now() - attempt.started_at).total_seconds()))
        if elapsed < min_sec:
            remaining = min_sec - elapsed
            raise HttpError(
                422,
                f"Tempo mínimo ainda não atingido. Realize a atividade e aguarde mais {remaining}s antes de enviar o print.",
            )

        final_title = str(title or attempt.title or norm_key)[:500]
        final_type = str(activity_type or attempt.activity_type or "exercise")[:50]
        final_level = str(level or attempt.level or "A1")[:20]
        final_domain = cls.extract_domain(url or norm_key) or attempt.source_domain
        eff_phase_id = trail_phase_id or (attempt.metadata or {}).get("trail_phase_id") or ""
        eff_step_id = trail_step_id or (attempt.metadata or {}).get("trail_step_id") or ""

        # 1. Antifraude de print duplicado / reutilizado (SHA-256 + dHash perceptual)
        sha256, dhash = cls._compute_image_hashes(image_bytes)
        previous_proofs = list(
            ActivityVerificationProof.objects.filter(
                username__iexact=user.username,
            )
            .exclude(review_status__in=["auto_rejected", "teacher_rejected"])
            .exclude(activity_key=norm_key)
            .only("id", "activity_title", "image_sha256", "image_dhash")[:150]
        )
        for prev in previous_proofs:
            same_exact = bool(sha256 and prev.image_sha256 == sha256)
            near_dup = bool(dhash and prev.image_dhash and cls._hamming_distance_hex(dhash, prev.image_dhash) <= 6)
            if same_exact or near_dup:
                ActivityVerificationProof.objects.create(
                    attempt_id=attempt.id,
                    username=user.username,
                    activity_key=norm_key,
                    activity_title=final_title,
                    activity_type=final_type,
                    source_domain=final_domain,
                    image_url="",
                    image_sha256=sha256,
                    image_dhash=dhash,
                    ai_verdict="rejected",
                    ai_confidence=100,
                    ai_reason=f"Print duplicado detectado (já enviado na atividade '{prev.activity_title}').",
                    review_status="auto_rejected",
                )
                return {
                    "ok": False,
                    "verification_status": "rejected",
                    "verdict": "rejected",
                    "duplicate_detected": True,
                    "reason": f"Este print já foi usado em outra atividade ('{prev.activity_title}'). Envie um print real desta atividade concluída.",
                }

        # 2. Upload da imagem + Análise Gemini Vision
        image_url = cls._upload_proof_image(image_bytes, filename)
        ai_res = cls._analyze_proof_with_gemini_vision(
            image_bytes=image_bytes,
            filename=filename,
            expected_title=final_title,
            expected_domain=final_domain,
            expected_category=final_type,
            expected_level=final_level,
        )

        verdict = ai_res["verdict"]
        confidence = int(ai_res["confidence"])
        appears_completed = bool(ai_res["appears_completed"])
        extracted_score = ai_res.get("extracted_score")
        reason_pt = ai_res.get("reason_pt") or ""

        # Regra rígida: só aprova automaticamente se verdict=='approved', confidence>=75 e appears_completed==True
        if verdict == "approved" and (confidence < 75 or not appears_completed):
            verdict = "needs_review"

        if verdict == "approved":
            cls._check_anti_spam(user.username)
            review_status = "auto_approved"
            attempt.status = "verified"
            attempt.completed_at = django_timezone.now()
            attempt.save(update_fields=["status", "completed_at"])

            proof = ActivityVerificationProof.objects.create(
                attempt_id=attempt.id,
                username=user.username,
                activity_key=norm_key,
                activity_title=final_title,
                activity_type=final_type,
                source_domain=final_domain,
                image_url=image_url,
                image_sha256=sha256,
                image_dhash=dhash,
                ai_verdict="approved",
                ai_confidence=confidence,
                ai_extracted_score=extracted_score,
                ai_reason=reason_pt,
                ai_raw_response=ai_res,
                review_status=review_status,
            )

            final_score = int(extracted_score) if extracted_score is not None and extracted_score >= 60 else 100
            sub_res = cls._finalize_verified_submission(
                user=user,
                activity_key=norm_key,
                activity_type=final_type,
                title=final_title,
                level=final_level,
                score=final_score,
                method="screenshot_ai",
                attempt_id=str(attempt.id),
                proof_id=str(proof.id),
                proof_image_url=image_url,
                extra_meta={
                    "ai_confidence": confidence,
                    "ai_reason": reason_pt,
                    "exercises_completed_hint": ai_res.get("exercises_completed_hint") or "",
                    "trail_phase_id": eff_phase_id,
                    "trail_step_id": eff_step_id,
                },
            )
            if sub_res.get("submission_id"):
                proof.submission_id = sub_res["submission_id"]
                proof.save(update_fields=["submission_id"])

            return {
                "ok": True,
                "verification_status": "verified",
                "verdict": "approved",
                "confidence": confidence,
                "extracted_score": final_score,
                "reason": reason_pt or "Comprovante aprovado pela IA!",
                "proof_id": str(proof.id),
                "proof_image_url": image_url,
                "xp_earned": int(sub_res.get("xp_earned") or 0),
                "new_total_xp": int(sub_res.get("new_total_xp") or user.total_xp),
            }

        if verdict == "needs_review":
            attempt.status = "pending_review"
            attempt.save(update_fields=["status"])

            proof = ActivityVerificationProof.objects.create(
                attempt_id=attempt.id,
                username=user.username,
                activity_key=norm_key,
                activity_title=final_title,
                activity_type=final_type,
                source_domain=final_domain,
                image_url=image_url,
                image_sha256=sha256,
                image_dhash=dhash,
                ai_verdict="needs_review",
                ai_confidence=confidence,
                ai_extracted_score=extracted_score,
                ai_reason=reason_pt,
                ai_raw_response=ai_res,
                review_status="pending_review",
            )

            # Cria/atualiza submissão com status pending_review e 0 XP até a Tatiana aprovar
            sub = cls._record_pending_review_submission(
                user=user,
                activity_key=norm_key,
                activity_type=final_type,
                title=final_title,
                level=final_level,
                proof=proof,
                trail_phase_id=eff_phase_id,
                trail_step_id=eff_step_id,
            )
            if sub:
                proof.submission_id = sub.id
                proof.save(update_fields=["submission_id"])

            # Notifica a Professora Tatiana em tempo real
            try:
                from apps.notifications.websocket import notify_teacher

                notify_teacher(
                    event_type="activity_proof_pending_review",
                    data={
                        "proof_id": str(proof.id),
                        "username": user.username,
                        "student_name": user.name or user.username,
                        "activity_title": final_title,
                        "activity_type": final_type,
                        "image_url": image_url,
                        "ai_reason": reason_pt,
                    },
                )
            except Exception:
                pass

            return {
                "ok": True,
                "verification_status": "pending_review",
                "verdict": "needs_review",
                "confidence": confidence,
                "extracted_score": extracted_score,
                "reason": reason_pt or "Seu print foi enviado para revisão rápida da Professora Tatiana. Assim que aprovado, você recebe os +25 XP!",
                "proof_id": str(proof.id),
                "proof_image_url": image_url,
                "xp_earned": 0,
            }

        # verdict == "rejected"
        attempt.status = "rejected"
        attempt.save(update_fields=["status"])
        proof = ActivityVerificationProof.objects.create(
            attempt_id=attempt.id,
            username=user.username,
            activity_key=norm_key,
            activity_title=final_title,
            activity_type=final_type,
            source_domain=final_domain,
            image_url=image_url,
            image_sha256=sha256,
            image_dhash=dhash,
            ai_verdict="rejected",
            ai_confidence=confidence,
            ai_extracted_score=extracted_score,
            ai_reason=reason_pt,
            ai_raw_response=ai_res,
            review_status="auto_rejected",
        )
        return {
            "ok": False,
            "verification_status": "rejected",
            "verdict": "rejected",
            "confidence": confidence,
            "reason": reason_pt or "O print não mostra a atividade concluída com a pontuação final. Conclua o exercício e envie o print do resultado.",
            "proof_id": str(proof.id),
            "proof_image_url": image_url,
            "xp_earned": 0,
        }

    # ------------------------------------------------------------------
    # MODE 3: PODCAST / LISTENING COMPREHENSION CHECK (3 QUESTIONS)
    # ------------------------------------------------------------------

    @classmethod
    def _generate_listening_questions(cls, podcast: Podcast) -> List[Dict[str, Any]]:
        cache_key = f"tati:listening_check_quiz:{podcast.id}"
        cached = cache.get(cache_key)
        if isinstance(cached, list) and len(cached) >= 2:
            return cached

        segments = podcast.transcript_segments if isinstance(podcast.transcript_segments, list) else []
        transcript_text = " ".join(
            str(s.get("text") or "") for s in segments[:60] if isinstance(s, dict)
        ).strip()[:4000]
        source_text = transcript_text or f"{podcast.title}. {podcast.description or ''}".strip()

        questions: List[Dict[str, Any]] = []

        # Tenta gerar 3 questões rápidas com Groq ou Gemini
        prompt = f"""Create 3 short multiple-choice English comprehension questions to verify a student actually listened to this podcast/video.
Title: {podcast.title}
Level: {podcast.level}
Content/Transcript:
{source_text[:3000]}

Return ONLY a valid JSON array with 3 objects, each having:
{{"id": "lq_1", "question": "...", "options": ["A", "B", "C", "D"], "correct_answer": "exact option text", "explanation": "short explanation"}}"""

        raw_json_txt = ""
        try:
            groq_key = os.getenv("GROQ_API_KEY") or os.getenv("GROQ_API_KEY_1")
            if groq_key:
                from groq import Groq

                client = Groq(api_key=groq_key, timeout=15.0)
                comp = client.chat.completions.create(
                    model=os.getenv("GROQ_FAST_MODEL", "llama-3.1-8b-instant"),
                    messages=[{"role": "user", "content": prompt}],
                    temperature=0.2,
                    max_tokens=700,
                )
                raw_json_txt = (comp.choices[0].message.content or "").strip()
        except Exception as err:
            logger.debug(f"[ActivityVerification] Groq listening quiz skipped: {err}")

        if not raw_json_txt:
            try:
                gemini_key = os.getenv("GEMINI_API_KEY") or os.getenv("GEMINI_API_KEY_1")
                if gemini_key:
                    import google.generativeai as genai

                    genai.configure(api_key=gemini_key)
                    model = genai.GenerativeModel("gemini-2.5-flash-lite")
                    resp = model.generate_content(prompt)
                    raw_json_txt = (getattr(resp, "text", "") or "").strip()
            except Exception as err:
                logger.debug(f"[ActivityVerification] Gemini listening quiz skipped: {err}")

        if raw_json_txt:
            try:
                cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_json_txt, flags=re.I | re.S).strip()
                m = re.search(r"\[.*\]", cleaned, flags=re.DOTALL)
                parsed = json.loads(m.group(0) if m else cleaned)
                if isinstance(parsed, list):
                    for idx, item in enumerate(parsed[:3], start=1):
                        if not isinstance(item, dict):
                            continue
                        opts = [str(o).strip() for o in (item.get("options") or []) if str(o).strip()]
                        corr = str(item.get("correct_answer") or "").strip()
                        if item.get("question") and len(opts) >= 2 and corr:
                            if corr not in opts:
                                opts[0] = corr
                            questions.append({
                                "id": f"lq_{idx}",
                                "number": idx,
                                "question": str(item["question"]).strip(),
                                "options": opts[:4],
                                "correct_answer": corr,
                                "explanation": str(item.get("explanation") or "").strip(),
                            })
            except Exception as parse_err:
                logger.debug(f"[ActivityVerification] Listening quiz parse fallback: {parse_err}")

        # Fallback determinístico caso a IA esteja offline (baseado em frases reais do transcript / metadados)
        if len(questions) < 2:
            easy_words = [str(w).strip() for w in (podcast.easy_words or []) if str(w).strip()]
            questions = [
                {
                    "id": "lq_1",
                    "number": 1,
                    "question": "What is the main topic of this listening episode?",
                    "options": [
                        podcast.title[:90],
                        "Quantum Physics Laboratory Experiments",
                        "Ancient Roman Architecture Guide",
                        "Advanced Tax Accounting Rules",
                    ],
                    "correct_answer": podcast.title[:90],
                    "explanation": f"This episode focuses on '{podcast.title}'.",
                },
                {
                    "id": "lq_2",
                    "number": 2,
                    "question": f"Which category/level best matches this '{podcast.title[:50]}' episode?",
                    "options": [
                        f"{podcast.category or 'General'} ({podcast.level or 'Beginner'})",
                        "Medical Surgery (C2+)",
                        "Maritime Navigation (C2)",
                        "Astrophysics (C2)",
                    ],
                    "correct_answer": f"{podcast.category or 'General'} ({podcast.level or 'Beginner'})",
                    "explanation": f"Category: {podcast.category or 'General'}, Level: {podcast.level or 'Beginner'}.",
                },
            ]
            if easy_words:
                target_w = easy_words[0]
                questions.append({
                    "id": "lq_3",
                    "number": 3,
                    "question": "Which key vocabulary word is highlighted in this episode?",
                    "options": [target_w, "photosynthesis", "subterranean", "bureaucracy"],
                    "correct_answer": target_w,
                    "explanation": f"'{target_w}' is one of the featured vocabulary words in this listening.",
                })

        cache.set(cache_key, questions, timeout=86400)
        return questions

    @classmethod
    def get_listening_check(cls, user: User, podcast_id: str) -> Dict[str, Any]:
        ensure_verification_tables()
        cfg = cls.get_verification_config()
        podcast = Podcast.objects.filter(id=podcast_id).first()
        if not podcast:
            raise HttpError(404, "Podcast não encontrado.")

        questions = cls._generate_listening_questions(podcast)
        activity_key = f"/listenings/{podcast.id}"

        att_res = cls.start_attempt(
            user=user,
            activity_key=activity_key,
            activity_type="listening",
            title=podcast.title,
            level=podcast.level or "A1",
            url=activity_key,
            method="listening_check",
        )

        return {
            "ok": True,
            "attempt_id": att_res["attempt_id"],
            "podcast_id": podcast.id,
            "title": podcast.title,
            "elapsed_seconds": att_res["elapsed_seconds"],
            "min_seconds_required": int(cfg["min_seconds_listening"]),
            "remaining_seconds": att_res["remaining_seconds"],
            "min_passing_score": 66,
            "questions": [
                {
                    "id": q["id"],
                    "number": q["number"],
                    "question": q["question"],
                    "options": q["options"],
                }
                for q in questions
            ],
        }

    @classmethod
    def submit_listening_check(
        cls,
        user: User,
        *,
        podcast_id: str,
        attempt_id: str,
        answers: Dict[str, str],
    ) -> Dict[str, Any]:
        ensure_verification_tables()
        cfg = cls.get_verification_config()
        podcast = Podcast.objects.filter(id=podcast_id).first()
        if not podcast:
            raise HttpError(404, "Podcast não encontrado.")

        attempt = ActivityAttempt.objects.filter(id=attempt_id, username__iexact=user.username).first()
        if not attempt:
            raise HttpError(400, "Sessão de listening não encontrada. Recarregue a página e ouça o episódio.")

        min_sec = int(cfg["min_seconds_listening"])
        elapsed = max(0, int((django_timezone.now() - attempt.started_at).total_seconds()))
        if elapsed < min_sec:
            raise HttpError(
                422,
                f"Assista/ouça o episódio por pelo menos mais {min_sec - elapsed}s antes de concluir a verificação.",
            )

        questions = cls._generate_listening_questions(podcast)
        correct = 0
        results = []
        for q in questions:
            st_ans = str(answers.get(q["id"]) or "").strip()
            ok = cls._answers_match(st_ans, [q["correct_answer"]])
            if ok:
                correct += 1
            results.append({
                "id": q["id"],
                "is_correct": ok,
                "explanation": q.get("explanation") or "",
            })

        total = len(questions)
        score = round((correct / total) * 100) if total else 0
        passed = score >= 66

        if not passed:
            return {
                "ok": True,
                "passed": False,
                "verification_status": "retry_needed",
                "score": score,
                "correct_count": correct,
                "total_questions": total,
                "results": results,
                "xp_earned": 0,
                "message": f"Você acertou {correct}/{total} ({score}%). Revise o áudio/transcrição e acerte pelo menos 2 perguntas para concluir!",
            }

        cls._check_anti_spam(user.username)
        attempt.status = "verified"
        attempt.completed_at = django_timezone.now()
        attempt.save(update_fields=["status", "completed_at"])

        sub_res = cls._finalize_verified_submission(
            user=user,
            activity_key=f"/listenings/{podcast.id}",
            activity_type="listening",
            title=podcast.title,
            level=podcast.level or "A1",
            score=score,
            method="listening_check",
            attempt_id=str(attempt.id),
            extra_meta={"id": podcast.id, "activity_id": podcast.id},
        )
        return {
            "ok": True,
            "passed": True,
            "verification_status": "verified",
            "score": score,
            "correct_count": correct,
            "total_questions": total,
            "results": results,
            "xp_earned": int(sub_res.get("xp_earned") or 0),
            "new_total_xp": int(sub_res.get("new_total_xp") or user.total_xp),
            "message": f"Listening verificado! {correct}/{total} acertos ({score}%) · +{sub_res.get('xp_earned', 25)} XP!",
        }

    # ------------------------------------------------------------------
    # TEACHER REVIEW QUEUE (TATIANA / PROGRAMADOR)
    # ------------------------------------------------------------------

    @classmethod
    def list_pending_proofs(cls, username: Optional[str] = None, include_all: bool = False) -> List[Dict[str, Any]]:
        ensure_verification_tables()
        qs = ActivityVerificationProof.objects.all()
        if username:
            qs = qs.filter(username__iexact=username)
        if not include_all:
            qs = qs.filter(review_status="pending_review")

        rows = list(qs.order_by("-created_at")[:100])
        user_map = {
            u.username.lower(): (u.name or u.username)
            for u in User.objects.filter(username__in=[r.username for r in rows]).only("username", "name")
        }
        return [
            {
                "id": str(r.id),
                "attempt_id": str(r.attempt_id) if r.attempt_id else None,
                "submission_id": str(r.submission_id) if r.submission_id else None,
                "username": r.username,
                "student_name": user_map.get(r.username.lower(), r.username),
                "activity_key": r.activity_key,
                "activity_title": r.activity_title,
                "activity_type": r.activity_type,
                "source_domain": r.source_domain,
                "image_url": r.image_url,
                "ai_verdict": r.ai_verdict,
                "ai_confidence": r.ai_confidence,
                "ai_extracted_score": r.ai_extracted_score,
                "ai_reason": r.ai_reason,
                "review_status": r.review_status,
                "reviewed_by": r.reviewed_by,
                "teacher_note": r.teacher_note,
                "created_at": r.created_at.isoformat() if r.created_at else None,
                "reviewed_at": r.reviewed_at.isoformat() if r.reviewed_at else None,
            }
            for r in rows
        ]

    @classmethod
    def review_proof_by_teacher(
        cls,
        teacher_user: User,
        *,
        proof_id: str,
        decision: str,
        teacher_note: str = "",
        override_score: Optional[int] = None,
    ) -> Dict[str, Any]:
        ensure_verification_tables()
        proof = ActivityVerificationProof.objects.filter(id=proof_id).first()
        if not proof:
            raise HttpError(404, "Comprovante não encontrado.")

        dec = str(decision or "").strip().lower()
        if dec not in ("approve", "reject"):
            raise HttpError(400, "decision deve ser 'approve' ou 'reject'.")

        student = User.objects.filter(username__iexact=proof.username).first()
        now = django_timezone.now()
        proof.reviewed_by = teacher_user.username
        proof.teacher_note = str(teacher_note or "").strip()[:500]
        proof.reviewed_at = now

        if dec == "approve":
            proof.review_status = "teacher_approved"
            proof.save(update_fields=["review_status", "reviewed_by", "teacher_note", "reviewed_at"])

            if proof.attempt_id:
                ActivityAttempt.objects.filter(id=proof.attempt_id).update(status="verified", completed_at=now)

            final_score = (
                max(60, min(100, int(override_score)))
                if override_score is not None
                else (proof.ai_extracted_score if proof.ai_extracted_score and proof.ai_extracted_score >= 60 else 100)
            )

            sub_res = {}
            if student:
                attempt_meta = {}
                if proof.attempt_id:
                    att = ActivityAttempt.objects.filter(id=proof.attempt_id).first()
                    if att and isinstance(att.metadata, dict):
                        attempt_meta = att.metadata
                sub_res = cls._finalize_verified_submission(
                    user=student,
                    activity_key=proof.activity_key,
                    activity_type=proof.activity_type,
                    title=proof.activity_title,
                    level=student.level or "A1",
                    score=final_score,
                    method="screenshot_teacher_approved",
                    attempt_id=str(proof.attempt_id) if proof.attempt_id else "",
                    proof_id=str(proof.id),
                    proof_image_url=proof.image_url,
                    extra_meta={
                        "reviewed_by": teacher_user.username,
                        "teacher_note": proof.teacher_note,
                        "trail_phase_id": attempt_meta.get("trail_phase_id") or "",
                        "trail_step_id": attempt_meta.get("trail_step_id") or "",
                    },
                )
                if sub_res.get("submission_id"):
                    proof.submission_id = sub_res["submission_id"]
                    proof.save(update_fields=["submission_id"])

                try:
                    from apps.notifications.websocket import notify_user

                    notify_user(
                        student.username,
                        event_type="activity_verification_reviewed",
                        data={
                            "proof_id": str(proof.id),
                            "decision": "approved",
                            "activity_title": proof.activity_title,
                            "xp_earned": int(sub_res.get("xp_earned") or 25),
                            "teacher_note": proof.teacher_note,
                        },
                    )
                except Exception:
                    pass

            return {
                "ok": True,
                "decision": "approved",
                "proof_id": str(proof.id),
                "review_status": "teacher_approved",
                "xp_earned": int(sub_res.get("xp_earned") or 0),
                "message": f"Comprovante de @{proof.username} aprovado e XP liberado!",
            }

        # Reject
        proof.review_status = "teacher_rejected"
        proof.save(update_fields=["review_status", "reviewed_by", "teacher_note", "reviewed_at"])
        if proof.attempt_id:
            ActivityAttempt.objects.filter(id=proof.attempt_id).update(status="rejected")

        # Remove submissão pending_review para voltar a pendente
        if proof.submission_id:
            ActivitySubmission.objects.filter(id=proof.submission_id, status="pending_review").delete()
        from shared.cache import invalidate_dashboard_reports_caches, invalidate_user_submissions_cache

        invalidate_user_submissions_cache(proof.username)
        invalidate_dashboard_reports_caches(proof.username)

        if student:
            try:
                from apps.notifications.websocket import notify_user

                notify_user(
                    student.username,
                    event_type="activity_verification_reviewed",
                    data={
                        "proof_id": str(proof.id),
                        "decision": "rejected",
                        "activity_title": proof.activity_title,
                        "teacher_note": proof.teacher_note or "Envie um print completo da atividade finalizada.",
                    },
                )
            except Exception:
                pass

        return {
            "ok": True,
            "decision": "rejected",
            "proof_id": str(proof.id),
            "review_status": "teacher_rejected",
            "message": f"Comprovante de @{proof.username} rejeitado.",
        }

    # ------------------------------------------------------------------
    # INTERNAL PERSISTENCE & TRAIL SYNC
    # ------------------------------------------------------------------

    @classmethod
    def _record_pending_review_submission(
        cls,
        *,
        user: User,
        activity_key: str,
        activity_type: str,
        title: str,
        level: str,
        proof: ActivityVerificationProof,
        trail_phase_id: str = "",
        trail_step_id: str = "",
    ) -> Optional[ActivitySubmission]:
        from django.db.models import Q
        from shared.cache import invalidate_dashboard_reports_caches, invalidate_user_submissions_cache

        ActivitySubmission.objects.filter(
            Q(username=user.username)
            & Q(status="pending_review")
            & (Q(metadata__url=activity_key) | Q(metadata__activity_id=activity_key))
        ).delete()

        sub = ActivitySubmission.objects.create(
            username=user.username,
            activity_type=activity_type,
            score=0,
            status="pending_review",
            metadata={
                "id": activity_key,
                "activity_id": activity_key,
                "url": activity_key,
                "title": title,
                "level": level,
                "category": activity_type,
                "status": "pending_review",
                "verification_status": "pending_review",
                "verification_method": "screenshot_ai",
                "proof_id": str(proof.id),
                "proof_image_url": proof.image_url,
                "ai_reason": proof.ai_reason,
                "ai_confidence": proof.ai_confidence,
                "trail_phase_id": trail_phase_id,
                "trail_step_id": trail_step_id,
                "verification": {
                    "status": "pending_review",
                    "method": "screenshot_ai",
                    "proof_id": str(proof.id),
                    "proof_image_url": proof.image_url,
                    "ai_reason": proof.ai_reason,
                    "ai_confidence": proof.ai_confidence,
                },
            },
        )
        invalidate_user_submissions_cache(user.username)
        invalidate_dashboard_reports_caches(user.username)
        return sub

    @classmethod
    def _finalize_verified_submission(
        cls,
        *,
        user: User,
        activity_key: str,
        activity_type: str,
        title: str,
        level: str,
        score: int,
        method: str,
        attempt_id: str = "",
        proof_id: str = "",
        proof_image_url: str = "",
        extra_meta: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        from .services import SubmissionService

        meta = dict(extra_meta or {})
        meta.update({
            "id": meta.get("id") or activity_key,
            "activity_id": meta.get("activity_id") or activity_key,
            "url": activity_key,
            "title": title,
            "level": level,
            "category": activity_type,
            "status": "completed",
            "verification_status": "verified",
            "verification_method": method,
            "proof_id": proof_id,
            "proof_image_url": proof_image_url,
            "verification": {
                "status": "verified",
                "method": method,
                "attempt_id": attempt_id,
                "proof_id": proof_id,
                "proof_image_url": proof_image_url,
                "verified_at": datetime.now(timezone.utc).isoformat(),
            },
        })

        res = SubmissionService.submit_activity(
            user,
            {
                "activity_id": activity_key,
                "activity_type": activity_type,
                "score": score,
                "status": "completed",
                "metadata": meta,
            },
            _verified_bypass=True,
        )

        # Sincroniza automaticamente a etapa na Trilha de Aprendizagem do aluno!
        try:
            from apps.users.learning_trails import LearningTrailService

            t_phase_id = str(meta.get("trail_phase_id") or "").strip()
            t_step_id = str(meta.get("trail_step_id") or "").strip()
            if t_step_id:
                LearningTrailService.set_step_status(
                    student=user,
                    phase_id=t_phase_id,
                    step_id=t_step_id,
                    status="completed",
                )
            else:
                LearningTrailService.sync_activity_completion_to_trail(user, meta)
        except Exception as trail_err:
            logger.debug(f"[ActivityVerification] Trail sync skipped: {trail_err}")

        return res
