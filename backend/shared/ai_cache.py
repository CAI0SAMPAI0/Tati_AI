import hashlib
import json
import logging
import os
import threading
import time
from typing import Any, Dict, List, Optional

from django.conf import settings
from django.core.cache import cache

logger = logging.getLogger(__name__)


class AICache:
    """
    Camada de Caching de Alta Performance para IA (Teacher Tatiana AI).
    - Usa django.core.cache (Redis em produção / LocMem em teste) com fallback thread-safe limitado em RAM.
    - Cache de respostas de LLM, embeddings e retrieval semântico (RAG).
    """

    _MEMORY_STORE: Dict[str, Dict[str, Any]] = {}
    _LOCK = threading.Lock()
    _MAX_MEMORY_ITEMS = 2000
    _CACHE_COOLDOWN_UNTIL: float = 0.0

    @classmethod
    def make_hash(cls, *args: Any) -> str:
        """Gera um hash SHA-256 determinístico dos argumentos."""
        hasher = hashlib.sha256()
        for a in args:
            if isinstance(a, (dict, list)):
                hasher.update(json.dumps(a, sort_keys=True).encode("utf-8"))
            else:
                hasher.update(str(a).encode("utf-8"))
        return hasher.hexdigest()

    @classmethod
    def _is_enabled(cls) -> bool:
        try:
            if settings.configured:
                return getattr(settings, "AI_CACHE_ENABLED", True)
        except Exception:
            pass
        return os.getenv("AI_CACHE_ENABLED", "true").lower() in ("true", "1", "yes")

    @classmethod
    def _get_redis(cls):
        """Shim de compatibilidade retroativa (o backend agora utiliza django.core.cache)."""
        return None

    @classmethod
    def _cache_get(cls, cache_key: str) -> Any:
        if time.monotonic() >= cls._CACHE_COOLDOWN_UNTIL:
            try:
                val = cache.get(cache_key)
                if val is not None:
                    return val
            except Exception as e:
                logger.debug(f"[AICache] Django cache get falhou ({cache_key}): {e}")
                cls._CACHE_COOLDOWN_UNTIL = time.monotonic() + 30.0

        with cls._LOCK:
            entry = cls._MEMORY_STORE.get(cache_key)
            if entry:
                if entry["expires_at"] > time.time():
                    return entry["data"]
                cls._MEMORY_STORE.pop(cache_key, None)
        return None

    @classmethod
    def _cache_set(cls, cache_key: str, value: Any, ttl: int) -> None:
        if time.monotonic() >= cls._CACHE_COOLDOWN_UNTIL:
            try:
                cache.set(cache_key, value, timeout=ttl)
                return
            except Exception as e:
                logger.debug(f"[AICache] Django cache set falhou ({cache_key}): {e}")
                cls._CACHE_COOLDOWN_UNTIL = time.monotonic() + 30.0

        with cls._LOCK:
            if len(cls._MEMORY_STORE) >= cls._MAX_MEMORY_ITEMS:
                sorted_keys = sorted(
                    cls._MEMORY_STORE.keys(),
                    key=lambda k: cls._MEMORY_STORE[k]["expires_at"],
                )
                for old_k in sorted_keys[: max(1, len(sorted_keys) // 5)]:
                    cls._MEMORY_STORE.pop(old_k, None)
            cls._MEMORY_STORE[cache_key] = {
                "data": value,
                "expires_at": time.time() + ttl,
            }

    # 1. CACHE DE RESPOSTAS DE LLM
    @classmethod
    def get_llm_response(cls, key_or_prompt: str) -> Optional[str]:
        if not cls._is_enabled():
            return None
        cache_key = f"ai:llm:{cls.make_hash(key_or_prompt)}"
        val = cls._cache_get(cache_key)
        if val is None:
            return None
        return val.decode("utf-8") if isinstance(val, bytes) else str(val)

    @classmethod
    def set_llm_response(
        cls, key_or_prompt: str, response: str, ttl: Optional[int] = None
    ):
        if not cls._is_enabled() or not response:
            return
        try:
            default_ttl = (
                getattr(settings, "AI_CACHE_TTL", 86400)
                if settings.configured
                else 86400
            )
        except Exception:
            default_ttl = int(os.getenv("AI_CACHE_TTL", "86400"))
        effective_ttl = ttl or default_ttl
        cache_key = f"ai:llm:{cls.make_hash(key_or_prompt)}"
        cls._cache_set(cache_key, response, effective_ttl)

    # 2. CACHE DE EMBEDDINGS
    @classmethod
    def get_embedding(cls, text: str, model_name: str = "") -> Optional[List[float]]:
        if not cls._is_enabled():
            return None
        cache_key = f"ai:emb:{cls.make_hash(model_name, text)}"
        val = cls._cache_get(cache_key)
        if val is None:
            return None
        if isinstance(val, list):
            return val
        try:
            data_str = val.decode("utf-8") if isinstance(val, bytes) else str(val)
            return json.loads(data_str)
        except Exception:
            return None

    @classmethod
    def set_embedding(
        cls, text: str, embedding: List[float], model_name: str = "", ttl: int = 604800
    ):
        """Salva embedding com TTL padrão de 7 dias."""
        if not cls._is_enabled() or not embedding:
            return
        cache_key = f"ai:emb:{cls.make_hash(model_name, text)}"
        cls._cache_set(cache_key, embedding, ttl)

    # 3. CACHE DE RETRIEVAL SEMÂNTICO (RAG)
    _RETRIEVAL_VERSION: int = 1

    @classmethod
    def _retrieval_version(cls) -> int:
        try:
            from shared.cache import get_cache_version

            return max(cls._RETRIEVAL_VERSION, get_cache_version("rag_retrieval_ver"))
        except Exception:
            return cls._RETRIEVAL_VERSION

    @classmethod
    def invalidate_retrieval_cache(cls) -> None:
        cls._RETRIEVAL_VERSION += 1
        with cls._LOCK:
            stale = [
                k for k in cls._MEMORY_STORE.keys() if k.startswith("ai:retrieval:")
            ]
            for k in stale:
                cls._MEMORY_STORE.pop(k, None)
        try:
            from shared.cache import bump_cache_version

            bump_cache_version("rag_retrieval_ver")
        except Exception:
            pass

    @classmethod
    def get_retrieval(
        cls, query: str, top_k: int = 4
    ) -> Optional[List[Dict[str, Any]]]:
        if not cls._is_enabled():
            return None
        ver = cls._retrieval_version()
        cache_key = f"ai:retrieval:v{ver}:{cls.make_hash(query.strip().lower(), top_k)}"
        val = cls._cache_get(cache_key)
        if val is None:
            return None
        if isinstance(val, list):
            return val
        try:
            data_str = val.decode("utf-8") if isinstance(val, bytes) else str(val)
            return json.loads(data_str)
        except Exception:
            return None

    @classmethod
    def set_retrieval(
        cls, query: str, chunks: List[Dict[str, Any]], top_k: int = 4, ttl: int = 3600
    ):
        """Salva resultados de busca semântica com TTL padrão de 1 hora."""
        if not cls._is_enabled() or not chunks:
            return
        ver = cls._retrieval_version()
        cache_key = f"ai:retrieval:v{ver}:{cls.make_hash(query.strip().lower(), top_k)}"
        cls._cache_set(cache_key, chunks, ttl)

    @classmethod
    def clear(cls):
        with cls._LOCK:
            cls._MEMORY_STORE.clear()


ai_cache = AICache()
