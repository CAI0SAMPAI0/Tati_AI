import logging
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Dict, Optional, Set
from django.core.cache import cache
from asgiref.sync import sync_to_async
from .websocket import anotify_teacher, notify_teacher

logger = logging.getLogger(__name__)

PRESENCE_CHANNELS_KEY_PREFIX = "tati:presence:channels:"
PRESENCE_ONLINE_USERS_KEY = "tati:presence:online_usernames"
PRESENCE_USER_LAST_ACTIVE_KEY_PREFIX = "tati:presence:last_active:"
PRESENCE_LOCK_KEY_PREFIX = "tati:presence:lock:"

_LOCAL_PRESENCE_LOCK = threading.RLock()

# Clients send WS pings every 25s and HTTP fallback heartbeats every 30s.
# Channels silent for > 90s are treated as orphaned (e.g., dead mobile TCP or container restart) and pruned.
CHANNEL_STALE_SECONDS = 90
PRESENCE_CACHE_TTL_SECONDS = 600


class PresenceService:
    """
    Controlador central de presença em tempo real dos alunos e professores via WebSockets
    (com suporte a fallback HTTP heartbeat, locks distribuídos em cache e limpeza automática de canais órfãos).
    """

    @staticmethod
    @contextmanager
    def _distributed_lock(scope_key: str, timeout: int = 5):
        """Serializa read-modify-write entre threads locais e workers distribuídos."""
        lock_key = f"{PRESENCE_LOCK_KEY_PREFIX}{scope_key}"
        acquired_remote = False
        deadline = time.monotonic() + 0.35
        with _LOCAL_PRESENCE_LOCK:
            while time.monotonic() < deadline:
                try:
                    if cache.add(lock_key, "1", timeout=timeout):
                        acquired_remote = True
                        break
                except Exception:
                    break
                time.sleep(0.008)
            try:
                yield
            finally:
                if acquired_remote:
                    try:
                        cache.delete(lock_key)
                    except Exception:
                        pass

    @classmethod
    def _update_online_set(cls, username: str, *, add: bool) -> None:
        with cls._distributed_lock("online_users"):
            raw_online = cache.get(PRESENCE_ONLINE_USERS_KEY)
            online_set = (
                set(raw_online) if isinstance(raw_online, (set, list, tuple)) else set()
            )
            if add:
                online_set.add(username)
            else:
                online_set.discard(username)
            cache.set(
                PRESENCE_ONLINE_USERS_KEY,
                online_set,
                timeout=PRESENCE_CACHE_TTL_SECONDS,
            )

    @staticmethod
    def _coerce_channels(raw, now_ts: float) -> Dict[str, float]:
        """Normaliza formato legado (set/list) ou dict {channel_name: last_seen_ts} e remove canais expirados."""
        channels: Dict[str, float] = {}
        if isinstance(raw, dict):
            for ch, ts in raw.items():
                try:
                    ts_f = float(ts)
                except (TypeError, ValueError):
                    ts_f = now_ts
                if (now_ts - ts_f) <= CHANNEL_STALE_SECONDS:
                    channels[str(ch)] = ts_f
        elif isinstance(raw, (set, list, tuple)):
            for ch in raw:
                if ch:
                    channels[str(ch)] = now_ts
        return channels

    @classmethod
    def _get_live_channels(
        cls, username: str, now_ts: Optional[float] = None
    ) -> Dict[str, float]:
        if not username:
            return {}
        now_val = now_ts if now_ts is not None else time.time()
        chan_key = f"{PRESENCE_CHANNELS_KEY_PREFIX}{username}"
        raw = cache.get(chan_key)
        channels = cls._coerce_channels(raw, now_val)
        # Persiste limpeza se havia canais expirados
        if isinstance(raw, dict) and len(channels) != len(raw):
            if channels:
                cache.set(chan_key, channels, timeout=PRESENCE_CACHE_TTL_SECONDS)
            else:
                cache.delete(chan_key)
        return channels

    @classmethod
    def get_online_usernames(cls) -> Set[str]:
        raw = cache.get(PRESENCE_ONLINE_USERS_KEY)
        if isinstance(raw, set):
            candidates = set(raw)
        elif isinstance(raw, (list, tuple)):
            candidates = set(raw)
        else:
            candidates = set()

        if not candidates:
            return set()

        now_ts = time.time()
        live: Set[str] = set()
        for uname in candidates:
            if cls._get_live_channels(uname, now_ts):
                live.add(uname)

        if len(live) != len(candidates):
            with cls._distributed_lock("online_users"):
                latest_raw = cache.get(PRESENCE_ONLINE_USERS_KEY)
                latest_set = (
                    set(latest_raw)
                    if isinstance(latest_raw, (set, list, tuple))
                    else set()
                )
                stale = candidates - live
                latest_set.difference_update(stale)
                cache.set(
                    PRESENCE_ONLINE_USERS_KEY,
                    latest_set,
                    timeout=PRESENCE_CACHE_TTL_SECONDS,
                )
                return latest_set & (live | latest_set)
        return live

    @classmethod
    def get_last_active_map(cls, usernames: list[str] | Set[str]) -> Dict[str, str]:
        """Retorna os timestamps de última atividade em cache para uma lista de usuários em uma única chamada."""
        clean_names = [u for u in usernames if u]
        if not clean_names:
            return {}
        key_map = {f"{PRESENCE_USER_LAST_ACTIVE_KEY_PREFIX}{u}": u for u in clean_names}
        try:
            values = cache.get_many(list(key_map.keys()))
        except Exception:
            values = {k: cache.get(k) for k in key_map.keys()}
        result: Dict[str, str] = {}
        for k, val in (values or {}).items():
            if val:
                result[key_map[k]] = str(val)
        return result

    @classmethod
    def is_user_online(cls, username: str) -> bool:
        if not username:
            return False
        return len(cls._get_live_channels(username)) > 0

    @classmethod
    def _touch_user_updated_at_async(cls, username: str) -> None:
        try:
            if not cache.add(f"tati:presence:db_touch:{username}", 1, timeout=60):
                return
        except Exception:
            pass

        def _worker(uname: str):
            try:
                from django.db import close_old_connections
                from apps.authentication.models import User

                close_old_connections()
                User.objects.filter(username=uname).update(
                    updated_at=datetime.now(timezone.utc)
                )
            except Exception as e:
                logger.debug(f"[Presence] Erro ao atualizar updated_at do user: {e}")
            finally:
                try:
                    from django.db import close_old_connections

                    close_old_connections()
                except Exception:
                    pass

        threading.Thread(
            target=_worker,
            args=(username,),
            daemon=True,
            name=f"presence-touch-{username}",
        ).start()

    @classmethod
    def _register_online_state(
        cls, channel_name: str, username: str
    ) -> tuple[bool, str, int]:
        now_ts = time.time()
        now_iso = datetime.now(timezone.utc).isoformat()
        chan_key = f"{PRESENCE_CHANNELS_KEY_PREFIX}{username}"
        active_key = f"{PRESENCE_USER_LAST_ACTIVE_KEY_PREFIX}{username}"

        with cls._distributed_lock(f"user:{username}"):
            channels = cls._get_live_channels(username, now_ts)
            was_empty = len(channels) == 0
            key_name = channel_name or f"manual_{int(now_ts)}"
            channels[key_name] = now_ts
            cache.set(chan_key, channels, timeout=PRESENCE_CACHE_TTL_SECONDS)
            total_channels = len(channels)

        cache.set(active_key, now_iso, timeout=86400)
        cls._update_online_set(username, add=True)

        if was_empty:
            cls._touch_user_updated_at_async(username)

        return was_empty, now_iso, total_channels

    @classmethod
    def mark_online(
        cls, channel_name: str, username: str, broadcast: bool = True
    ) -> bool:
        """
        Registra a conexão de um canal WebSocket para o usuário.
        Retorna True se o usuário acabou de ficar online (primeiro canal ativo).
        """
        if not username:
            return False

        was_empty, now_iso, total_channels = cls._register_online_state(
            channel_name, username
        )

        if broadcast:
            logger.info(
                f"[PresenceWS] Aluno '{username}' agora está ONLINE (canais={total_channels})"
            )
            notify_teacher(
                "user_presence_changed",
                {
                    "username": username,
                    "is_online": True,
                    "last_active": now_iso,
                },
            )

        return was_empty

    @classmethod
    def _unregister_offline_state(
        cls, channel_name: str, username: str
    ) -> tuple[bool, str]:
        now_ts = time.time()
        now_iso = datetime.now(timezone.utc).isoformat()
        chan_key = f"{PRESENCE_CHANNELS_KEY_PREFIX}{username}"
        active_key = f"{PRESENCE_USER_LAST_ACTIVE_KEY_PREFIX}{username}"

        with cls._distributed_lock(f"user:{username}"):
            channels = cls._get_live_channels(username, now_ts)
            if channel_name:
                channels.pop(channel_name, None)
                # Se o canal WS fechou normalmente, limpa eventual marcador HTTP antigo para refletir offline na hora
                channels.pop("http_heartbeat", None)
            else:
                channels.clear()

            if channels:
                cache.set(chan_key, channels, timeout=PRESENCE_CACHE_TTL_SECONDS)
            else:
                cache.delete(chan_key)
            is_now_offline = len(channels) == 0

        cache.set(active_key, now_iso, timeout=86400)
        if is_now_offline:
            cls._update_online_set(username, add=False)

        return is_now_offline, now_iso

    @classmethod
    def mark_offline(
        cls, channel_name: str, username: str, broadcast: bool = True
    ) -> bool:
        """
        Registra a desconexão de um canal WebSocket.
        Quando não restam canais abertos, marca o usuário como offline e notifica os professores imediatamente.
        """
        if not username:
            return False

        is_now_offline, now_iso = cls._unregister_offline_state(channel_name, username)

        if is_now_offline and broadcast:
            logger.info(f"[PresenceWS] Aluno '{username}' ficou OFFLINE")
            notify_teacher(
                "user_presence_changed",
                {
                    "username": username,
                    "is_online": False,
                    "last_active": now_iso,
                },
            )

        return is_now_offline

    @classmethod
    def mark_http_active(cls, username: str) -> None:
        """Registra presença via fallback HTTP heartbeat (TTL automático de 90s) e notifica professores se recém-online."""
        if not username:
            return
        was_empty, now_iso, _ = cls._register_online_state("http_heartbeat", username)
        if was_empty:
            notify_teacher(
                "user_presence_changed",
                {
                    "username": username,
                    "is_online": True,
                    "last_active": now_iso,
                },
            )

    @classmethod
    def force_offline(cls, username: str) -> None:
        """Força a desconexão de todos os canais de um usuário."""
        cls.mark_offline("", username)

    @classmethod
    def record_activity(cls, username: str, channel_name: Optional[str] = None) -> None:
        """Atualiza o timestamp do canal ativo e última atividade sem bater no banco."""
        if not username:
            return
        now_ts = time.time()
        now_iso = datetime.now(timezone.utc).isoformat()
        cache.set(
            f"{PRESENCE_USER_LAST_ACTIVE_KEY_PREFIX}{username}", now_iso, timeout=86400
        )
        if channel_name:
            chan_key = f"{PRESENCE_CHANNELS_KEY_PREFIX}{username}"
            with cls._distributed_lock(f"user:{username}"):
                channels = cls._get_live_channels(username, now_ts)
                was_empty = len(channels) == 0
                channels[channel_name] = now_ts
                cache.set(chan_key, channels, timeout=PRESENCE_CACHE_TTL_SECONDS)
            if was_empty:
                cls._update_online_set(username, add=True)

    # Versões assíncronas nativas para consumo direto nos consumers ASGI (evita round-trip thread -> main loop)
    @classmethod
    async def amark_online(cls, channel_name: str, username: str) -> bool:
        if not username:
            return False
        was_empty, now_iso, total_channels = await sync_to_async(
            cls._register_online_state
        )(channel_name, username)
        logger.info(
            f"[PresenceWS] Aluno '{username}' agora está ONLINE (canais={total_channels})"
        )
        await anotify_teacher(
            "user_presence_changed",
            {
                "username": username,
                "is_online": True,
                "last_active": now_iso,
            },
        )
        return was_empty

    @classmethod
    async def amark_offline(cls, channel_name: str, username: str) -> bool:
        if not username:
            return False
        is_now_offline, now_iso = await sync_to_async(cls._unregister_offline_state)(
            channel_name, username
        )
        if is_now_offline:
            logger.info(f"[PresenceWS] Aluno '{username}' ficou OFFLINE")
            await anotify_teacher(
                "user_presence_changed",
                {
                    "username": username,
                    "is_online": False,
                    "last_active": now_iso,
                },
            )
        return is_now_offline

    @classmethod
    async def aforce_offline(cls, username: str) -> None:
        await cls.amark_offline("", username)

    @classmethod
    async def aget_online_usernames(cls) -> Set[str]:
        return await sync_to_async(cls.get_online_usernames)()

    @classmethod
    async def arecord_activity(
        cls, username: str, channel_name: Optional[str] = None
    ) -> None:
        await sync_to_async(cls.record_activity)(username, channel_name)
