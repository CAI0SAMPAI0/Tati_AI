import asyncio
import hashlib
import logging
import re
import threading
from collections import OrderedDict
from typing import Any, Iterable, Optional

from django.core.cache import cache

logger = logging.getLogger(__name__)

_SAFE_SEGMENT_RE = re.compile(r"^[a-z0-9_-]{1,32}$")


class BoundedBytesCache(OrderedDict):
    """
    Cache LRU em memória com limite rígido de quantidade de itens E de bytes totais.
    Drop-in replacement thread-safe para dict[str, bytes] ou dict[str, tuple[bytes, str]],
    evitando crescimento ilimitado de RAM nos workers Gunicorn/Uvicorn.
    """

    def __init__(self, max_items: int = 128, max_bytes: int = 24 * 1024 * 1024):
        super().__init__()
        self.max_items = max(1, int(max_items))
        self.max_bytes = max(1024, int(max_bytes))
        self._current_bytes = 0
        self._sizes: dict[Any, int] = {}
        self._lock = threading.RLock()

    @staticmethod
    def _estimate_size(value: Any) -> int:
        if isinstance(value, (bytes, bytearray, memoryview)):
            return len(value)
        if isinstance(value, str):
            return len(value.encode("utf-8", errors="ignore"))
        if isinstance(value, (tuple, list)):
            return sum(BoundedBytesCache._estimate_size(v) for v in value)
        return 128

    def get(self, key: Any, default: Any = None) -> Any:
        with self._lock:
            if key not in self:
                return default
            self.move_to_end(key)
            return super().__getitem__(key)

    def __getitem__(self, key: Any) -> Any:
        with self._lock:
            self.move_to_end(key)
            return super().__getitem__(key)

    def __contains__(self, key: object) -> bool:
        with self._lock:
            return super().__contains__(key)

    def __setitem__(self, key: Any, value: Any) -> None:
        item_size = self._estimate_size(value)
        with self._lock:
            if key in self:
                self._current_bytes -= self._sizes.pop(key, 0)
                super().__delitem__(key)
            # Evita que um único arquivo gigante expulse todo o cache
            if item_size > max(1024, self.max_bytes // 2):
                return
            super().__setitem__(key, value)
            self._sizes[key] = item_size
            self._current_bytes += item_size
            self.move_to_end(key)
            while len(self) > self.max_items or self._current_bytes > self.max_bytes:
                old_key, _ = super().popitem(last=False)
                self._current_bytes -= self._sizes.pop(old_key, 0)

    def pop(self, key: Any, *args: Any) -> Any:
        with self._lock:
            if key in self:
                self._current_bytes -= self._sizes.pop(key, 0)
            return super().pop(key, *args)

    def clear(self) -> None:
        with self._lock:
            self._sizes.clear()
            self._current_bytes = 0
            super().clear()


def make_cache_segment(value: Any, default: str = "all") -> str:
    """
    Normaliza um parâmetro de filtro para uso seguro em chaves Redis/Django cache.
    Mantém strings simples legíveis e aplica hash curto para textos longos ou com espaços/símbolos.
    """
    if value is None:
        return default
    cleaned = str(value).strip().lower()
    if not cleaned:
        return default
    if _SAFE_SEGMENT_RE.match(cleaned):
        return cleaned
    return f"h_{hashlib.md5(cleaned.encode('utf-8')).hexdigest()[:12]}"


def sync_cache_get(key: str) -> Optional[Any]:
    """Obtém valor do cache de forma síncrona e resiliente a falhas de Redis."""
    try:
        return cache.get(key)
    except Exception as e:
        logger.warning(f"[Cache] Erro ao buscar chave {key}: {e}")
        return None


def sync_cache_set(key: str, value: Any, ttl: int = 120) -> bool:
    """Salva valor no cache de forma síncrona e resiliente a falhas de Redis."""
    try:
        cache.set(key, value, ttl)
        return True
    except Exception as e:
        logger.warning(f"[Cache] Erro ao salvar chave {key}: {e}")
        return False


def sync_cache_delete(key: str) -> bool:
    """Remove uma chave do cache de forma síncrona e resiliente."""
    try:
        cache.delete(key)
        return True
    except Exception as e:
        logger.warning(f"[Cache] Erro ao deletar chave {key}: {e}")
        return False


def sync_cache_delete_many(keys: Iterable[str]) -> bool:
    """Remove múltiplas chaves do cache em lote de forma resiliente."""
    key_list = [k for k in keys if k]
    if not key_list:
        return True
    try:
        cache.delete_many(key_list)
        return True
    except Exception as e:
        logger.warning(f"[Cache] Erro ao deletar chaves em lote ({len(key_list)}): {e}")
        return False


def get_cache_version(ver_key: str) -> int:
    """Lê o contador de versão de um grupo de chaves cacheadas (default=1)."""
    try:
        val = cache.get(ver_key)
        return int(val) if val is not None else 1
    except Exception as e:
        logger.warning(f"[Cache] Erro ao ler versão {ver_key}: {e}")
        return 1


def bump_cache_version(ver_key: str, ttl: int = 86400 * 7) -> int:
    """
    Incrementa atomicamente um contador de versão no Redis (pattern Versioned Cache Key),
    invalidando instantaneamente todas as combinações de filtros de um endpoint sem KEYS/SCAN.
    """
    try:
        try:
            new_ver = int(cache.incr(ver_key))
            try:
                cache.touch(ver_key, ttl)
            except Exception:
                pass
            return new_ver
        except ValueError:
            cache.set(ver_key, 2, ttl)
            return 2
    except Exception as e:
        logger.warning(f"[Cache] Erro ao incrementar versão {ver_key}: {e}")
        return 1


def invalidate_exam_caches(username: Optional[str] = None) -> None:
    """
    Invalida os caches da aba Exams no Dashboard (visão geral filtrada + detalhe do aluno).
    Deve ser chamado ANTES de qualquer broadcast WebSocket ou recarga interna.
    """
    bump_cache_version("dashboard_exams_overview_ver")
    if username:
        clean_low = str(username).strip().lower()
        if clean_low:
            sync_cache_delete(f"exam_student_detail_{clean_low}")


def invalidate_feedback_caches(student_username: Optional[str] = None) -> None:
    """
    Invalida os caches de feedbacks (lista filtrada do Dashboard + lista do aluno).
    """
    bump_cache_version("dashboard_feedbacks_ver")
    if student_username:
        clean_low = str(student_username).strip().lower()
        if clean_low:
            sync_cache_delete(f"student_feedbacks_{clean_low}")


def invalidate_catalog_caches() -> None:
    """
    Invalida os caches do catálogo pedagógico usado no editor de Learning Trails.
    """
    bump_cache_version("dashboard_activities_catalog_ver")


def invalidate_whatsapp_students_caches() -> None:
    """
    Invalida os caches da listagem de alunos do WhatsApp no Dashboard.
    """
    bump_cache_version("dashboard_whatsapp_students_ver")


def invalidate_dashboard_content_caches(section: Optional[str] = None) -> None:
    """
    Invalida os caches das listagens administrativas E públicas de conteúdo
    (Flashcards, Simulações, Games, News, Premium/Hub, CEFR) e do catálogo de atividades.
    """
    keys_to_delete = ["cefr_admin_all_v2"]
    sec = (section or "").strip().lower() or None

    if sec in (None, "flashcards", "cefr"):
        keys_to_delete.append("dashboard_flashcards_admin_v1")
        bump_cache_version("public_flashcards_ver")
        invalidate_catalog_caches()
    if sec in (None, "simulations", "cefr"):
        bump_cache_version("dashboard_simulations_admin_ver")
        bump_cache_version("public_simulations_ver")
        invalidate_catalog_caches()
    if sec in (None, "games"):
        keys_to_delete.extend(["dashboard_games_admin_v1", "public_games_list_v1"])
        invalidate_catalog_caches()
    if sec in (None, "news"):
        keys_to_delete.extend(["dashboard_news_admin_v1", "public_news_list_v1"])
    if sec in (None, "premium", "hub"):
        keys_to_delete.append("admin_premium_list_v1")
        bump_cache_version("public_hub_materials_ver")
    if sec in (None, "cefr", "schedules"):
        keys_to_delete.append("cefr_admin_schedules_v1")

    sync_cache_delete_many(keys_to_delete)


def invalidate_user_submissions_cache(username: Optional[str]) -> None:
    clean_low = str(username or "").strip().lower()
    if clean_low:
        sync_cache_delete(f"user_submissions_{clean_low}")


def invalidate_user_conversations_cache(username: Optional[str]) -> None:
    clean_low = str(username or "").strip().lower()
    if clean_low:
        sync_cache_delete(f"user_conversations_{clean_low}")


def invalidate_user_vocabulary_cache(username: Optional[str]) -> None:
    clean_low = str(username or "").strip().lower()
    if clean_low:
        sync_cache_delete(f"user_vocabulary_{clean_low}")


def invalidate_staff_config_cache(username: Optional[str]) -> None:
    clean_low = str(username or "").strip().lower()
    if clean_low:
        sync_cache_delete_many(
            [
                f"staff_integrations_cfg_{clean_low}",
                f"hermes_status_{clean_low}",
                f"hermes_sessions_{clean_low}",
            ]
        )


def invalidate_prompts_cache() -> None:
    sync_cache_delete("dashboard_config_prompts_v1")


def invalidate_rag_materials_cache() -> None:
    """
    Invalida os caches da listagem, estatísticas e retrieval semântico de materiais RAG.
    """
    bump_cache_version("dashboard_rag_materials_ver")
    try:
        from shared.ai_cache import AICache

        AICache.invalidate_retrieval_cache()
    except Exception:
        pass


def invalidate_student_dashboard_caches(username: str) -> None:
    """
    Invalida os caches individuais de métricas e analytics de um aluno específico.
    """
    clean_low = str(username or "").strip().lower()
    if not clean_low:
        return
    sync_cache_delete_many(
        [
            f"dashboard_student_detail_{clean_low}",
            f"dashboard_student_analytics_{clean_low}",
            f"dashboard_student_progress_{clean_low}",
            f"dashboard_my_stats_{clean_low}",
        ]
    )


def invalidate_dashboard_reports_caches(username: Optional[str] = None) -> None:
    """
    Invalida caches agregados de relatórios, estatísticas globais, atividade semanal e listagem de alunos.
    """
    sync_cache_delete_many(
        [
            "dashboard_reports_overview_v1",
            "dashboard_global_stats",
            "dashboard_difficulties_stats",
            "dashboard_students_list_all_all",
        ]
    )
    bump_cache_version("dashboard_weekly_activity_ver")
    bump_cache_version("dashboard_students_list_ver")
    if username:
        invalidate_student_dashboard_caches(username)


async def cache_get(key: str) -> Optional[Any]:
    """
    Obtém valor do cache do Django de forma assíncrona (não bloqueante).
    """
    try:
        return await asyncio.to_thread(cache.get, key)
    except Exception as e:
        logger.warning(f"[Cache] Erro ao buscar chave {key}: {e}")
        return None


async def cache_set(key: str, value: Any, ttl: int = 3600) -> bool:
    """
    Salva valor no cache do Django com TTL especificado.
    """
    try:
        await asyncio.to_thread(cache.set, key, value, ttl)
        return True
    except Exception as e:
        logger.warning(f"[Cache] Erro ao salvar chave {key}: {e}")
        return False


async def cache_delete(key: str) -> bool:
    """
    Remove uma chave do cache.
    """
    try:
        await asyncio.to_thread(cache.delete, key)
        return True
    except Exception as e:
        logger.warning(f"[Cache] Erro ao deletar chave {key}: {e}")
        return False


async def invalidate_user_cache(username: str):
    """
    Invalida todo o conjunto de chaves de cache associadas a um aluno da Teacher Tati.
    """
    keys = [
        f"tati_ai:profile:{username}",
        f"tati_ai:xp:{username}",
        f"tati_ai:streak:{username}",
        f"tati_ai:vocabulary:{username}",
        f"tati_ai:trophies:{username}",
        f"tati_ai:trophies_all:{username}",
        f"tati_ai:modules:list:{username}",
        f"tati_ai:report:weekly:{username}",
        f"tati_ai:report:monthly:{username}",
        f"tati_ai:study_time:{username}",
        f"tati_ai:user_stats:{username}",
        f"tati_ai:fluency_evolution:{username}",
    ]
    for key in keys:
        await cache_delete(key)


async def acquire_lock(lock_name: str, expire_seconds: int = 300) -> bool:
    """
    Tenta adquirir um lock distribuído no Redis (SETNX via django-redis ou cache nativo).
    """
    try:
        # cache.add() no Django é o equivalente nativo do SETNX (retorna True se a chave não existia)
        return await asyncio.to_thread(
            cache.add, f"lock:{lock_name}", "1", expire_seconds
        )
    except Exception as e:
        logger.warning(f"[Lock] Falha ao adquirir lock {lock_name}: {e}")
        return True  # Fallback permissivo


async def release_lock(lock_name: str):
    """
    Libera um lock distribuído.
    """
    try:
        await asyncio.to_thread(cache.delete, f"lock:{lock_name}")
    except Exception as e:
        logger.warning(f"[Lock] Erro ao liberar lock {lock_name}: {e}")
