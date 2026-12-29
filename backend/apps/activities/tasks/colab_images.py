import json
import logging
import os
import re
import shutil
import tarfile
import tempfile
import threading
import time
from typing import Any
from celery import shared_task
from django.conf import settings
from django.core.cache import cache

logger = logging.getLogger(__name__)


_COLAB_DEFAULT_IMG_MODEL = "stabilityai/stable-diffusion-xl-base-1.0"


_COLAB_DEFAULT_NEG_PROMPT = (
    "text, words, letters, numbers, digits, alphabet, typography, font, handwriting, "
    "chalkboard, blackboard, whiteboard, classroom board, speech bubble, comic caption, "
    "scoreboard, table, list, chart text, infographic, diagram, labels, captions, signage, subtitle, watermark, "
    "signature, logo, gibberish, alien symbols, blurry, out of focus, low quality, ugly, "
    "deformed, distorted, mutated, extra fingers, extra limbs, messy, cluttered, collage, "
    "split screen, frame, border, dark horror, grotesque, surreal, nonsensical, abstract art"
)


_TEXT_INDUCING_PROMPT_RE = re.compile(
    r"\b(scoreboard|ranking\s+list|command\s+console|terminal\s+screen|blinking\s+cursor|"
    r"text\s+lines|written\s+text|with\s+labels|labeled|numbered\s+list|chart\s+showing|"
    r"top\s+\d+\s+ranking|spreadsheet|code\s+editor|words\s+on|letters\s+on|"
    r"chalkboard|blackboard|whiteboard|speech\s+bubble|flashcard|grammar\s+rule)\b",
    re.IGNORECASE,
)

_META_TOPIC_NOISE_RE = re.compile(
    r"\b(grammar\s+review|common\s+errors?|mistakes?|revis[aã]o|revision|p[oó]s-?aula|exercises?|"
    r"practice|pr[aá]tica|vocabulary\s+deck|flashcards?|module|m[oó]dulo|lesson|aula|"
    r"cefr|a1|a2|b1|b2|c1|c2|review|test|exam|quiz|personalized|personalizado|personalizada|"
    r"english\s+review|student|aluno|aluna)\b",
    re.IGNORECASE,
)

_GRAMMAR_ABSTRACT_RE = re.compile(
    r"\b(grammar|tense|present\s+perfect|past\s+simple|future|conditional|preposition|"
    r"auxiliary|modal|verb|noun|adjective|adverb|pronoun|article|conjunction|"
    r"common\s+error|mistake|incorrect|correct\s+form|wrong|right\s+way|vs\.?|"
    r"phrasal|idiom|collocation|syntax|sentence\s+structure|plural|singular|"
    r"countable|uncountable|gerund|infinitive|passive\s+voice|reported\s+speech)\b",
    re.IGNORECASE,
)


def _sanitize_visual_topic(topic: str) -> str:
    """
    Remove ruídos pedagógicos/nomes próprios do título do baralho
    (ex.: "Grammar Review: Caio's Common Errors" -> "") para nunca poluir o SDXL.
    """
    raw = (topic or "").strip()
    if not raw:
        return ""
    # Remove possessivos de nomes próprios (ex.: "Caio's", "Maria's") e prefixos antes de ":"
    cleaned = re.sub(r"\b[A-ZÀ-Ý][a-zà-ÿ]+['’]s\b", "", raw)
    cleaned = re.sub(r"\(\d{1,2}/\d{1,2}\)", "", cleaned)
    cleaned = _META_TOPIC_NOISE_RE.sub("", cleaned)
    cleaned = re.sub(r"[:\-–—|/\[\]()]+", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if len(cleaned) < 3 or len(cleaned.split()) > 6:
        return ""
    return cleaned


def _needs_visual_scene_rewrite(
    *, custom_prompt: str, front: str, back: str, topic: str
) -> bool:
    cp = (custom_prompt or "").strip()
    if not cp:
        return True
    low_cp = cp.lower()
    if (
        "illustrating '" in low_cp
        or "clearly showing '" in low_cp
        or "in the context of" in low_cp
    ):
        return True
    if _GRAMMAR_ABSTRACT_RE.search(cp) or _META_TOPIC_NOISE_RE.search(cp):
        return True
    if _TEXT_INDUCING_PROMPT_RE.search(cp):
        return True
    return False


def _rewrite_cards_to_concrete_visual_scenes(card_specs: list[dict]) -> dict[str, str]:
    """
    Traduz em lote (1 única chamada rápida LLM via Groq) cards abstratos, de gramática ou
    revisões de erros (ex.: "Grammar Review: Caio's Common Errors") em cenas fotográficas
    concretas, literais e de sujeito único para o SDXL gerar imagens coerentes e com sentido.
    """
    if not card_specs:
        return {}
    try:
        from groq import Groq
        from shared.ai_keys import get_groq_keys

        keys = get_groq_keys()
        if not keys:
            return {}

        compact_items = [
            {
                "id": str(c["id"]),
                "front": str(c.get("front") or "")[:180],
                "explanation": str(c.get("back") or "")[:240],
                "topic": _sanitize_visual_topic(str(c.get("topic") or "")),
            }
            for c in card_specs[:30]
        ]

        sys_prompt = (
            "You are an expert art director writing image generation prompts for Stable Diffusion XL (SDXL) "
            "for English-learning flashcards.\n"
            "Your job: translate each flashcard (even abstract grammar rules, error corrections, or idioms) "
            "into a CONCRETE, LITERAL, EVERYDAY SINGLE-SUBJECT PHOTOGRAPHIC SCENE in English.\n"
            "STRICT RULES:\n"
            "1. Depict the REAL-WORLD ACTION, OBJECT, PLACE, or HUMAN EMOTION implied by the phrase or example.\n"
            "2. NEVER quote English words, grammar rules, 'vs', 'correct/incorrect', student names, or lesson titles.\n"
            "3. NEVER depict chalkboards, whiteboards, notebooks with writing, signs, speech bubbles, diagrams, charts, or collages.\n"
            "4. Keep each prompt 12-24 words, concrete visual nouns + lighting + uncluttered background.\n"
            "5. Example: front='I have been to Paris / I went yesterday' -> 'Smiling traveler holding a small vintage camera in front of the Eiffel Tower on a sunny afternoon, crisp lifestyle photography'.\n"
            "6. Example: front='She doesn't like coffee' -> 'Young woman at a bright cafe table gently pushing away a ceramic coffee cup with a polite grimace, natural daylight'.\n"
            'Return ONLY a JSON object: {"prompts": [{"id": "...", "scene": "..."}]}'
        )

        raw_content = ""
        for api_key in keys[:2]:
            for model_id in ("llama-3.3-70b-versatile", "llama-3.1-8b-instant"):
                try:
                    client = Groq(api_key=api_key, timeout=20.0)
                    resp = client.chat.completions.create(
                        model=model_id,
                        temperature=0.25,
                        max_tokens=1800,
                        response_format={"type": "json_object"},
                        messages=[
                            {"role": "system", "content": sys_prompt},
                            {
                                "role": "user",
                                "content": json.dumps(
                                    {"cards": compact_items}, ensure_ascii=False
                                ),
                            },
                        ],
                    )
                    raw_content = (resp.choices[0].message.content or "").strip()
                    if raw_content:
                        break
                except Exception as exc:
                    logger.debug(
                        "[Colab Img Rewriter] Groq %s skipped: %s", model_id, exc
                    )
            if raw_content:
                break

        if not raw_content:
            return {}

        parsed = json.loads(raw_content)
        rows = parsed.get("prompts") if isinstance(parsed, dict) else []
        out: dict[str, str] = {}
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, dict):
                continue
            cid = str(row.get("id") or "").strip()
            scene = str(row.get("scene") or "").strip()
            if not cid or len(scene) < 12:
                continue
            scene = _TEXT_INDUCING_PROMPT_RE.sub("clean minimal studio detail", scene)
            scene = re.sub(r"\s+", " ", scene).strip()[:260]
            out[cid] = scene
        if out:
            logger.info(
                "[Colab Img Rewriter] %d/%d cards traduzidos para cenas visuais concretas.",
                len(out),
                len(compact_items),
            )
        return out
    except Exception as exc:
        logger.debug("[Colab Img Rewriter] Fallback determinístico usado: %s", exc)
        return {}


_ABSTRACT_TECH_HINTS = (
    "rag",
    "embedding",
    "vector",
    "chunk",
    "retrieval",
    "rerank",
    "re-rank",
    "pipeline",
    "ingestion",
    "llm",
    "prompt",
    "token",
    "context",
    "hallucination",
    "top-k",
    "index",
    "database",
    "api",
    "algorithm",
    "software",
    "cloud",
    "latency",
    "cache",
    "semantic",
    "query",
    "transformer",
    "neural",
    "metadata",
    "workflow",
    "architecture",
    "microservice",
)


def _build_colab_job_payload(prompt_items: list[dict]) -> dict:
    model_id = (os.getenv("COLAB_IMAGE_MODEL") or _COLAB_DEFAULT_IMG_MODEL).strip()
    is_turbo = "turbo" in model_id.lower()
    default_steps = 4 if is_turbo else 22
    steps = int(os.getenv("COLAB_IMAGE_STEPS", str(default_steps)))
    guidance = 0.0 if is_turbo else float(os.getenv("COLAB_IMAGE_GUIDANCE", "7.5"))
    size = 512 if is_turbo else int(os.getenv("COLAB_IMAGE_SIZE", "768"))
    return {
        "model": model_id,
        "steps": steps,
        "guidance_scale": guidance,
        "width": size,
        "height": size,
        "output_size": 640,
        "quality": 85,
        "negative_prompt": _COLAB_DEFAULT_NEG_PROMPT,
        "items": prompt_items,
    }


def _build_didactic_flashcard_prompt(card) -> str:
    """Constrói prompt didático padronizado e sem texto para geração em lote no Colab GPU."""
    term = (getattr(card, "front", "") or "").strip()
    back = (getattr(card, "back", "") or "").strip()
    topic = (getattr(card, "topic", "") or "").strip()
    return _build_custom_colab_prompt(
        custom_prompt="", front=term, back=back, topic=topic
    )


def _build_custom_colab_prompt(
    *,
    custom_prompt: str = "",
    front: str = "",
    back: str = "",
    topic: str = "",
) -> str:
    """
    Constrói prompt final de alta fidelidade visual para SDXL no Colab GPU:
    - Bloqueia descrições que induzem texto ilegível/gibberish (ex: scoreboards, consoles, listas escritas).
    - Adapta automaticamente conceitos técnicos/abstratos (ex: RAG, Chunking, Top-K) para ilustrações
      3D isométricas limpas estilo editorial em estúdio, e vocabulário concreto para fotografia editorial nítida.
    """
    raw_custom = (custom_prompt or "").strip()
    term = (front or "").strip()
    clean_lower = f"{raw_custom} {term} {back} {topic}".lower()
    is_tech_abstract = any(k in clean_lower for k in _ABSTRACT_TECH_HINTS)

    if raw_custom:
        sanitized = _TEXT_INDUCING_PROMPT_RE.sub(
            "clean glowing visual symbols without any text", raw_custom
        )
        sanitized = re.sub(r"\s+", " ", sanitized).strip()
        if (
            is_tech_abstract
            and "isometric" not in sanitized.lower()
            and "3d" not in sanitized.lower()
        ):
            style = (
                "modern clean isometric 3D editorial illustration, soft studio lighting, "
                "pastel minimalist background, Apple Keynote visual metaphor style, crystal clear subject, "
                "strictly no text, no letters, no numbers, no watermark"
            )
            return f"{sanitized}, {style}"
        suffix = ""
        if "no text" not in sanitized.lower() and "sem texto" not in sanitized.lower():
            suffix = ", clean bright editorial lighting, sharp focus, minimalist uncluttered background, strictly no text, no letters, no numbers, no watermark"
        return f"{sanitized}{suffix}"

    is_food = any(
        k in clean_lower
        for k in (
            "diet",
            "food",
            "nutrition",
            "salad",
            "meal",
            "eating",
            "fruit",
            "vegetable",
            "snack",
            "breakfast",
            "dinner",
            "lunch",
        )
    )
    if is_food:
        return (
            f"Clean bright editorial photograph illustrating '{term}' with fresh appetizing food on a warm wooden table, "
            "natural soft daylight, shallow depth of field, minimalist uncluttered background, "
            "strictly no text, no letters, no numbers, no watermark, no medical equipment"
        )
    if is_tech_abstract:
        meaning_hint = f" representing {back[:110]}" if back else ""
        return (
            f"Modern clean isometric 3D editorial visual metaphor illustrating the software concept of '{term}'{meaning_hint}, "
            "translucent glass geometric modules, glowing soft blue and amber light accents, organized studio composition, "
            "clean light grey studio background, ultra sharp, strictly no text, no letters, no numbers, no code, no watermark"
        )
    clean_topic = _sanitize_visual_topic(topic)
    is_grammar_or_abstract = bool(_GRAMMAR_ABSTRACT_RE.search(f"{term} {back} {topic}"))
    if is_grammar_or_abstract:
        # Extrai palavras concretas do exemplo sem citar a regra gramatical no SDXL
        sample_src = back or term
        concrete = re.sub(r"[^a-zA-Z\s]", " ", sample_src)
        stop = {
            "the",
            "and",
            "for",
            "with",
            "that",
            "this",
            "from",
            "have",
            "has",
            "had",
            "was",
            "were",
            "are",
            "not",
            "you",
            "she",
            "they",
            "their",
            "your",
            "our",
            "wrong",
            "correct",
            "incorrect",
            "error",
            "mistake",
            "grammar",
            "rule",
            "use",
            "used",
            "using",
            "instead",
            "example",
            "sentence",
            "form",
            "verb",
            "tense",
            "present",
            "past",
            "simple",
            "perfect",
            "future",
            "common",
        }
        keywords = [
            w for w in concrete.split() if len(w) > 3 and w.lower() not in stop
        ][:5]
        visual_subject = (
            " ".join(keywords)
            if keywords
            else (clean_topic or "two friendly adults talking over coffee")
        )
        return (
            f"Warm bright editorial lifestyle photograph depicting a natural everyday situation involving {visual_subject}, "
            "clear single focal subject, natural daylight, sharp focus, uncluttered modern background, "
            "strictly no text, no letters, no numbers, no chalkboard, no signage, no watermark"
        )

    context_hint = f" in an everyday {clean_topic} setting" if clean_topic else ""
    return (
        f"Clean bright editorial lifestyle photograph clearly showing {term}{context_hint}, "
        "single clear focal subject centered in frame, natural daylight, sharp focus, uncluttered background, "
        "strictly no text, no letters, no numbers, no signage, no watermark"
    )


def _persist_colab_generated_webp(
    *,
    file_id: str,
    img_bytes: bytes,
    version_ts: int,
) -> str:
    """Salva WebP gerado no Colab em MEDIA_ROOT/flashcard_images/ e opcionalmente envia para Cloudinary."""
    media_root = getattr(settings, "MEDIA_ROOT", "/app/media")
    dest_dir = os.path.join(media_root, "flashcard_images")
    os.makedirs(dest_dir, exist_ok=True)

    safe_id = re.sub(r"[^a-zA-Z0-9_-]", "_", str(file_id))[:80]
    filename = f"{safe_id}.webp"
    local_out = os.path.join(dest_dir, filename)
    with open(local_out, "wb") as out_f:
        out_f.write(img_bytes)

    api_base = (os.getenv("API_URL") or "").strip().rstrip("/")
    final_url = (
        f"{api_base}/media/flashcard_images/{filename}?v={version_ts}"
        if api_base
        else f"/media/flashcard_images/{filename}?v={version_ts}"
    )

    use_cloudinary = bool(
        os.getenv("CLOUDINARY_URL")
        or (os.getenv("CLOUDINARY_CLOUD_NAME") and os.getenv("CLOUDINARY_API_KEY"))
    )
    if use_cloudinary:
        try:
            from ..services.assets import CloudinaryService

            cdn_url = CloudinaryService.upload_file(
                img_bytes, f"colab_fc_{safe_id}.webp"
            )
            if cdn_url:
                final_url = cdn_url
        except Exception as cdn_err:
            logger.debug(
                f"[Colab Flashcard Img] Cloudinary opcional falhou ({cdn_err}); usando /media/."
            )

    return final_url


@shared_task(
    name="apps.activities.tasks.generate_flashcard_images_colab_task",
    soft_time_limit=1080,
    time_limit=1200,
    acks_late=True,
    reject_on_worker_lost=True,
)
def generate_flashcard_images_colab_task(
    card_ids: list[str],
    overwrite: bool = True,
    prompts_by_id: dict[str, str] | None = None,
):
    """
    Gera imagens didáticas padronizadas (sem texto) em lote para flashcards selecionados
    usando GPU T4 no Google Colab (`stabilityai/sdxl-turbo`, ~1.5s/card) e salva em
    `MEDIA_ROOT/flashcard_images/{card_id}.webp` (com upload opcional para Cloudinary).
    """
    import json
    import tarfile
    from ..models import Flashcard
    from shared.colab_runner import (
        ColabRunner,
        ColabUnavailableError,
        get_colab_script_path,
    )

    if not card_ids:
        return {"success": False, "error": "Nenhum flashcard informado."}

    # Limite de segurança por lote (<= 40 cards ≈ ~1 min na T4)
    limited_ids = [str(cid) for cid in card_ids[:40]]
    cards = list(Flashcard.objects.filter(id__in=limited_ids))
    if not overwrite:
        cards = [
            c
            for c in cards
            if not c.image_url or "flashcard_images/" not in str(c.image_url)
        ]

    if not cards:
        return {
            "success": True,
            "updated": 0,
            "message": "Nenhum card elegível para geração.",
        }

    if not ColabRunner.is_available():
        return {
            "success": False,
            "error": "Google Colab CLI não está habilitado/disponível neste ambiente.",
        }

    custom_prompts = prompts_by_id or {}
    work_dir = tempfile.mkdtemp(prefix="tati_fc_img_")
    try:
        prompt_items = []
        for c in cards:
            cid = str(c.id)
            custom_p = str(custom_prompts.get(cid) or "").strip()
            if not custom_p and not (c.front or "").strip():
                continue
            prompt_items.append(
                {
                    "id": cid,
                    "prompt": _build_custom_colab_prompt(
                        custom_prompt=custom_p,
                        front=getattr(c, "front", "") or "",
                        back=getattr(c, "back", "") or "",
                        topic=getattr(c, "topic", "") or "",
                    ),
                }
            )
        if not prompt_items:
            return {"success": True, "updated": 0}

        prompts_json = os.path.join(work_dir, "flashcard_prompts.json")
        output_tar = os.path.join(work_dir, "flashcard_images.tar.gz")
        with open(prompts_json, "w", encoding="utf-8") as f:
            json.dump(
                _build_colab_job_payload(prompt_items),
                f,
                ensure_ascii=False,
            )

        gpu = os.getenv("COLAB_CEFR_GPU", "T4").strip() or "T4"
        timeout_sec = int(os.getenv("COLAB_CEFR_TIMEOUT_SEC", "900"))
        ColabRunner.run_ephemeral_job(
            job_name="flashcard-imgs",
            script_path=get_colab_script_path("flashcard_images_job.py"),
            uploads={prompts_json: "/content/flashcard_prompts.json"},
            remote_output_path="/content/flashcard_images.tar.gz",
            local_output_path=output_tar,
            gpu=gpu,
            high_mem=True,
            timeout_sec=timeout_sec,
        )

        updated = 0
        version_ts = int(time.time())
        cards_by_id = {str(c.id): c for c in cards}

        with tarfile.open(output_tar, "r:gz") as tar:
            for member in tar.getmembers():
                base = os.path.basename(member.name)
                if not member.isfile() or not base.endswith(".webp"):
                    continue
                card_id = base[:-5]
                card = cards_by_id.get(card_id)
                if not card:
                    continue
                src_f = tar.extractfile(member)
                if not src_f:
                    continue
                img_bytes = src_f.read()
                if not img_bytes:
                    continue
                final_url = _persist_colab_generated_webp(
                    file_id=card_id,
                    img_bytes=img_bytes,
                    version_ts=version_ts,
                )
                card.image_url = final_url
                card.save(update_fields=["image_url"])
                updated += 1

        try:
            from ..api import (
                _broadcast_cefr_content_updated,
                _invalidate_cefr_admin_caches,
            )

            _invalidate_cefr_admin_caches()
            _broadcast_cefr_content_updated(
                "flashcard_images_generated",
                {
                    "updated": updated,
                    "total_requested": len(prompt_items),
                    "engine": f"colab-gpu-{gpu}",
                },
            )
        except Exception:
            pass

        return {
            "success": True,
            "updated": updated,
            "total_requested": len(prompt_items),
            "engine": f"colab-gpu-{gpu}",
        }
    except ColabUnavailableError as exc:
        logger.warning(f"[Colab Flashcard Img] Colab indisponível: {exc}")
        return {"success": False, "error": str(exc)}
    except Exception as exc:
        logger.error(f"[Colab Flashcard Img] Erro inesperado: {exc}", exc_info=True)
        return {"success": False, "error": str(exc)}
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)
        try:
            from django.db import close_old_connections

            close_old_connections()
        except Exception:
            pass


_REDIS_CLIENT_POOL: dict[str, Any] = {}
_REDIS_POOL_LOCK = threading.Lock()


def _get_shared_redis_client(redis_url: str):
    if not redis_url.startswith(("redis://", "rediss://")):
        return None
    with _REDIS_POOL_LOCK:
        client = _REDIS_CLIENT_POOL.get(redis_url)
        if client is None:
            import redis as _redis

            client = _redis.from_url(
                redis_url, socket_connect_timeout=2, socket_timeout=2
            )
            _REDIS_CLIENT_POOL[redis_url] = client
        return client


def _set_colab_fc_job_state(job_id: str, payload: dict, timeout: int = 1800) -> None:
    """Persiste estado do job de imagem Colab em Redis compartilhado (pool reutilizável) com fallback para cache Django."""
    cache_key = f"tati:colab:fc_img_job:{job_id}"
    try:
        cache.set(cache_key, payload, timeout=timeout)
    except Exception:
        pass
    redis_url = (
        os.getenv("REDIS_URL") or os.getenv("CELERY_RESULT_BACKEND") or ""
    ).strip()
    if redis_url.startswith(("redis://", "rediss://")):
        try:
            r = _get_shared_redis_client(redis_url)
            if r is not None:
                r.setex(cache_key, timeout, json.dumps(payload, ensure_ascii=False))
        except Exception as r_err:
            logger.debug(f"[Colab Manual Img] Redis state write fallback ({r_err})")


def _get_colab_fc_job_state(job_id: str) -> dict | None:
    """Lê estado do job de imagem Colab priorizando Redis compartilhado entre containers."""
    cache_key = f"tati:colab:fc_img_job:{job_id}"
    redis_url = (
        os.getenv("REDIS_URL") or os.getenv("CELERY_RESULT_BACKEND") or ""
    ).strip()
    if redis_url.startswith(("redis://", "rediss://")):
        try:
            r = _get_shared_redis_client(redis_url)
            raw = r.get(cache_key) if r is not None else None
            if raw:
                parsed = json.loads(
                    raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else raw
                )
                if isinstance(parsed, dict):
                    return parsed
        except Exception as r_err:
            logger.debug(f"[Colab Manual Img] Redis state read fallback ({r_err})")
    try:
        data = cache.get(cache_key)
        if isinstance(data, dict):
            return data
    except Exception:
        pass
    return None


@shared_task(
    name="apps.activities.tasks.generate_custom_flashcard_images_colab_task",
    soft_time_limit=1080,
    time_limit=1200,
    acks_late=True,
    reject_on_worker_lost=True,
)
def generate_custom_flashcard_images_colab_task(
    job_id: str,
    items: list[dict],
    module_id: str | None = None,
):
    """
    Gera 1 ou N imagens sob demanda no Google Colab GPU T4 a partir de prompts manuais
    digitados no editor de Flashcards (funciona mesmo para cards ainda não salvos no banco).
    Salva progresso e URLs finais no Redis (`tati:colab:fc_img_job:{job_id}`) por 30 min.
    """
    import json
    import tarfile
    import uuid
    from ..models import Flashcard
    from shared.colab_runner import (
        ColabRunner,
        ColabUnavailableError,
        get_colab_script_path,
    )

    limited = (items or [])[:40]
    if not limited:
        _set_colab_fc_job_state(
            job_id, {"status": "error", "error": "Nenhum item informado."}, timeout=1800
        )
        return {"success": False, "error": "empty"}

    if not ColabRunner.is_available():
        _set_colab_fc_job_state(
            job_id,
            {
                "status": "error",
                "error": "Google Colab CLI não está ativo no servidor.",
            },
            timeout=1800,
        )
        return {"success": False, "error": "colab_disabled"}

    work_dir = tempfile.mkdtemp(prefix="tati_fc_manual_")
    try:
        prompt_items = []
        meta_by_id: dict[str, dict] = {}
        for idx, raw in enumerate(limited):
            key = str(raw.get("key") if raw.get("key") is not None else idx)
            file_id = f"manual_{job_id[:8]}_{idx}_{uuid.uuid4().hex[:6]}"
            prompt_text = _build_custom_colab_prompt(
                custom_prompt=str(raw.get("prompt") or ""),
                front=str(raw.get("front") or ""),
                back=str(raw.get("back") or ""),
                topic=str(raw.get("topic") or ""),
            )
            prompt_items.append({"id": file_id, "prompt": prompt_text})
            meta_by_id[file_id] = {
                "key": key,
                "card_id": str(raw.get("card_id") or "").strip(),
            }

        prompts_json = os.path.join(work_dir, "flashcard_prompts.json")
        output_tar = os.path.join(work_dir, "flashcard_images.tar.gz")
        with open(prompts_json, "w", encoding="utf-8") as f:
            json.dump(
                _build_colab_job_payload(prompt_items),
                f,
                ensure_ascii=False,
            )

        gpu = os.getenv("COLAB_CEFR_GPU", "T4").strip() or "T4"
        timeout_sec = int(os.getenv("COLAB_CEFR_TIMEOUT_SEC", "900"))
        ColabRunner.run_ephemeral_job(
            job_name="flashcard-manual",
            script_path=get_colab_script_path("flashcard_images_job.py"),
            uploads={prompts_json: "/content/flashcard_prompts.json"},
            remote_output_path="/content/flashcard_images.tar.gz",
            local_output_path=output_tar,
            gpu=gpu,
            high_mem=True,
            timeout_sec=timeout_sec,
        )

        results: dict[str, str] = {}
        version_ts = int(time.time())
        with tarfile.open(output_tar, "r:gz") as tar:
            for member in tar.getmembers():
                base = os.path.basename(member.name)
                if not member.isfile() or not base.endswith(".webp"):
                    continue
                file_id = base[:-5]
                meta = meta_by_id.get(file_id)
                if not meta:
                    continue
                src_f = tar.extractfile(member)
                if not src_f:
                    continue
                img_bytes = src_f.read()
                if not img_bytes:
                    continue
                final_url = _persist_colab_generated_webp(
                    file_id=meta["card_id"] or file_id,
                    img_bytes=img_bytes,
                    version_ts=version_ts,
                )
                results[meta["key"]] = final_url

                if meta["card_id"]:
                    try:
                        Flashcard.objects.filter(id=meta["card_id"]).update(
                            image_url=final_url
                        )
                    except Exception:
                        pass

        # Se a geração manual foi disparada de um deck existente (Module), persiste direto no banco
        # para que as imagens nunca se percam mesmo se o usuário fechar o modal antes de clicar em Salvar
        if module_id and results and not str(module_id).startswith("cefr_fc_"):
            try:
                from ..models import Module

                mod = Module.objects.filter(id=module_id).first()
                if mod and isinstance(mod.flashcards, list):
                    updated_cards = list(mod.flashcards)
                    changed = False
                    for k_str, img_url in results.items():
                        try:
                            idx_num = int(k_str)
                        except (TypeError, ValueError):
                            continue
                        if 0 <= idx_num < len(updated_cards) and isinstance(
                            updated_cards[idx_num], dict
                        ):
                            updated_cards[idx_num]["image_url"] = img_url
                            changed = True
                    if changed:
                        mod.flashcards = updated_cards
                        mod.save(update_fields=["flashcards"])
                        try:
                            from apps.dashboard.services import (
                                _notify_dashboard_section,
                            )

                            _notify_dashboard_section(
                                "flashcards",
                                "updated",
                                {
                                    "id": str(mod.id),
                                    "colab_images_updated": len(results),
                                },
                            )
                        except Exception:
                            pass
            except Exception as mod_err:
                logger.warning(
                    f"[Colab Manual Img] Falha ao persistir imagens no Module {module_id}: {mod_err}"
                )

        payload = {
            "status": "ready",
            "results": results,
            "updated": len(results),
            "total": len(prompt_items),
            "engine": f"colab-gpu-{gpu}",
        }
        _set_colab_fc_job_state(job_id, payload, timeout=1800)
        return {"success": True, **payload}
    except ColabUnavailableError as exc:
        _set_colab_fc_job_state(
            job_id, {"status": "error", "error": str(exc)}, timeout=1800
        )
        return {"success": False, "error": str(exc)}
    except Exception as exc:
        logger.error(
            f"[Colab Manual Img] Erro inesperado no job {job_id}: {exc}", exc_info=True
        )
        _set_colab_fc_job_state(
            job_id, {"status": "error", "error": str(exc)}, timeout=1800
        )
        return {"success": False, "error": str(exc)}
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)
        try:
            from django.db import close_old_connections

            close_old_connections()
        except Exception:
            pass


def set_module_colab_img_status(
    module_id: str, payload: dict, timeout: int = 1800
) -> None:
    """Persiste estado de geração automática de fotos GPU Colab de um Module deck no Redis."""
    if not module_id:
        return
    cache_key = f"tati:colab:module_img_status:{module_id}"
    try:
        cache.set(cache_key, payload, timeout=timeout)
    except Exception:
        pass
    redis_url = (
        os.getenv("REDIS_URL") or os.getenv("CELERY_RESULT_BACKEND") or ""
    ).strip()
    if redis_url.startswith(("redis://", "rediss://")):
        try:
            r = _get_shared_redis_client(redis_url)
            if r is not None:
                r.setex(cache_key, timeout, json.dumps(payload, ensure_ascii=False))
        except Exception:
            pass


def get_module_colab_img_status(module_id: str) -> dict | None:
    """Lê estado de geração automática de fotos GPU Colab de um Module deck."""
    if not module_id:
        return None
    cache_key = f"tati:colab:module_img_status:{module_id}"
    redis_url = (
        os.getenv("REDIS_URL") or os.getenv("CELERY_RESULT_BACKEND") or ""
    ).strip()
    if redis_url.startswith(("redis://", "rediss://")):
        try:
            r = _get_shared_redis_client(redis_url)
            raw = r.get(cache_key) if r is not None else None
            if raw:
                parsed = json.loads(
                    raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else raw
                )
                if isinstance(parsed, dict):
                    return parsed
        except Exception:
            pass
    try:
        data = cache.get(cache_key)
        if isinstance(data, dict):
            return data
    except Exception:
        pass
    return None


@shared_task(
    name="apps.activities.tasks.generate_module_flashcard_images_colab_task",
    soft_time_limit=1080,
    time_limit=1200,
    acks_late=True,
    reject_on_worker_lost=True,
)
def generate_module_flashcard_images_colab_task(
    module_id: str,
    overwrite: bool = False,
):
    """
    Gera imagens didáticas padronizadas (sem texto) em segundo plano no Google Colab GPU T4
    para todos os cards de um baralho `Module.flashcards`,
    atualizando exclusivamente o campo `image_url` de cada card e notificando o Dashboard em tempo real.
    """
    from ..models import Module
    from shared.colab_runner import (
        ColabRunner,
        ColabUnavailableError,
        get_colab_script_path,
    )

    if not module_id:
        return {"success": False, "error": "module_id obrigatório."}

    module = Module.objects.filter(id=module_id).first()
    if not module:
        set_module_colab_img_status(
            module_id, {"status": "error", "error": "Module not found"}, timeout=120
        )
        return {"success": False, "error": f"Module '{module_id}' não encontrado."}

    cards = list(module.flashcards or [])
    if not cards:
        set_module_colab_img_status(
            module_id, {"status": "ready", "updated": 0, "total": 0}, timeout=120
        )
        return {"success": True, "updated": 0, "message": "Baralho sem cards."}

    if not ColabRunner.is_available():
        logger.warning(
            f"[Colab Module Img] Google Colab CLI indisponível para o baralho {module_id}."
        )
        set_module_colab_img_status(
            module_id,
            {"status": "error", "error": "Google Colab CLI indisponível."},
            timeout=300,
        )
        return {
            "success": False,
            "error": "Google Colab CLI não está habilitado/disponível neste ambiente.",
        }

    work_dir = tempfile.mkdtemp(prefix="tati_mod_fc_img_")
    try:
        prompt_items = []
        idx_by_file_id: dict[str, int] = {}
        clean_mod = re.sub(r"[^a-zA-Z0-9]", "", str(module.id))[:12]

        raw_specs: list[dict] = []
        for idx, raw_card in enumerate(cards[:40]):
            if not isinstance(raw_card, dict):
                continue
            existing_url = str(raw_card.get("image_url") or "").strip()
            if (
                not overwrite
                and existing_url
                and (
                    "flashcard_images/" in existing_url
                    or "res.cloudinary.com/" in existing_url
                )
            ):
                continue
            front = str(raw_card.get("front") or "").strip()
            custom_p = str(raw_card.get("image_prompt") or "").strip()
            back_txt = str(
                raw_card.get("explanation") or raw_card.get("back") or ""
            ).strip()
            if not front and not custom_p:
                continue
            file_id = f"mod_{clean_mod}_{idx}"
            raw_specs.append(
                {
                    "id": file_id,
                    "idx": idx,
                    "front": front,
                    "back": back_txt,
                    "custom_prompt": custom_p,
                    "topic": module.title or "",
                }
            )
            idx_by_file_id[file_id] = idx

        # Traduz em lote cards de gramática/revisão/abstratos ou prompts genéricos em cenas literais para SDXL
        specs_needing_rewrite = [
            s
            for s in raw_specs
            if _needs_visual_scene_rewrite(
                custom_prompt=s["custom_prompt"],
                front=s["front"],
                back=s["back"],
                topic=s["topic"],
            )
        ]
        rewritten_map = _rewrite_cards_to_concrete_visual_scenes(specs_needing_rewrite)

        for spec in raw_specs:
            file_id = spec["id"]
            best_custom = rewritten_map.get(file_id) or spec["custom_prompt"]
            final_prompt = _build_custom_colab_prompt(
                custom_prompt=best_custom,
                front=spec["front"],
                back=spec["back"],
                topic=spec["topic"],
            )
            if file_id in rewritten_map and isinstance(cards[spec["idx"]], dict):
                cards[spec["idx"]]["image_prompt"] = rewritten_map[file_id]
            prompt_items.append({"id": file_id, "prompt": final_prompt})

        if not prompt_items:
            set_module_colab_img_status(
                module_id, {"status": "ready", "updated": 0, "total": 0}, timeout=120
            )
            return {"success": True, "updated": 0, "message": "Nenhum card elegível."}

        set_module_colab_img_status(
            str(module.id),
            {
                "status": "running",
                "total": len(prompt_items),
                "updated": 0,
                "started_at": int(time.time()),
            },
            timeout=1800,
        )
        try:
            from apps.dashboard.services import _notify_dashboard_section

            _notify_dashboard_section(
                "flashcards",
                "colab_images_running",
                {
                    "id": str(module.id),
                    "colab_images_status": "running",
                    "total_requested": len(prompt_items),
                },
            )
        except Exception:
            pass

        prompts_json = os.path.join(work_dir, "flashcard_prompts.json")
        output_tar = os.path.join(work_dir, "flashcard_images.tar.gz")
        with open(prompts_json, "w", encoding="utf-8") as f:
            json.dump(
                _build_colab_job_payload(prompt_items),
                f,
                ensure_ascii=False,
            )

        gpu = os.getenv("COLAB_CEFR_GPU", "T4").strip() or "T4"
        timeout_sec = int(os.getenv("COLAB_CEFR_TIMEOUT_SEC", "900"))
        ColabRunner.run_ephemeral_job(
            job_name="module-fc-imgs",
            script_path=get_colab_script_path("flashcard_images_job.py"),
            uploads={prompts_json: "/content/flashcard_prompts.json"},
            remote_output_path="/content/flashcard_images.tar.gz",
            local_output_path=output_tar,
            gpu=gpu,
            high_mem=True,
            timeout_sec=timeout_sec,
        )

        # Re-read latest module state before saving so concurrent edits aren't clobbered
        module.refresh_from_db(fields=["flashcards"])
        latest_cards = list(module.flashcards or cards)
        updated = 0
        version_ts = int(time.time())

        with tarfile.open(output_tar, "r:gz") as tar:
            for member in tar.getmembers():
                base = os.path.basename(member.name)
                if not member.isfile() or not base.endswith(".webp"):
                    continue
                file_id = base[:-5]
                idx = idx_by_file_id.get(file_id)
                if (
                    idx is None
                    or idx >= len(latest_cards)
                    or not isinstance(latest_cards[idx], dict)
                ):
                    continue
                src_f = tar.extractfile(member)
                if not src_f:
                    continue
                img_bytes = src_f.read()
                if not img_bytes:
                    continue
                final_url = _persist_colab_generated_webp(
                    file_id=file_id,
                    img_bytes=img_bytes,
                    version_ts=version_ts,
                )
                latest_cards[idx]["image_url"] = final_url
                updated += 1

        set_module_colab_img_status(
            str(module.id),
            {
                "status": "ready",
                "total": len(prompt_items),
                "updated": updated,
                "engine": f"colab-gpu-{gpu}",
                "finished_at": int(time.time()),
            },
            timeout=120,
        )

        if updated > 0:
            module.flashcards = latest_cards
            module.save(update_fields=["flashcards"])
            try:
                from apps.dashboard.services import _notify_dashboard_section

                _notify_dashboard_section(
                    "flashcards",
                    "updated",
                    {
                        "id": str(module.id),
                        "colab_images_status": "ready",
                        "colab_images_updated": updated,
                        "engine": f"colab-gpu-{gpu}",
                    },
                )
            except Exception:
                pass

        return {
            "success": True,
            "module_id": str(module.id),
            "updated": updated,
            "total_requested": len(prompt_items),
            "engine": f"colab-gpu-{gpu}",
        }
    except ColabUnavailableError as exc:
        logger.warning(f"[Colab Module Img] Colab indisponível: {exc}")
        set_module_colab_img_status(
            str(module.id), {"status": "error", "error": str(exc)[:200]}, timeout=300
        )
        return {"success": False, "error": str(exc)}
    except Exception as exc:
        logger.error(
            f"[Colab Module Img] Erro inesperado no baralho {module_id}: {exc}",
            exc_info=True,
        )
        set_module_colab_img_status(
            str(module.id), {"status": "error", "error": str(exc)[:200]}, timeout=300
        )
        return {"success": False, "error": str(exc)}
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)
        try:
            from django.db import close_old_connections

            close_old_connections()
        except Exception:
            pass
