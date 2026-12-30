from __future__ import annotations

import logging
import os
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Optional

logger = logging.getLogger(__name__)

BRT_TZ = timezone(timedelta(hours=-3))
INACTIVITY_NOTIFICATION_CUTOFF_DAYS = 30
# Pausa global das notificações automáticas do sistema até 25/01/2027 (00:00 BRT).
# Pode ser sobrescrita ou desativada ("off") via variável de ambiente SYSTEM_NOTIFICATIONS_PAUSED_UNTIL.
DEFAULT_SYSTEM_NOTIFICATIONS_PAUSED_UNTIL = "2027-01-25"


def get_system_notifications_pause_until() -> Optional[date]:
    raw = (
        os.getenv(
            "SYSTEM_NOTIFICATIONS_PAUSED_UNTIL",
            DEFAULT_SYSTEM_NOTIFICATIONS_PAUSED_UNTIL,
        )
        or ""
    ).strip()
    if not raw or raw.lower() in ("false", "0", "none", "off"):
        return None
    try:
        return date.fromisoformat(raw[:10])
    except ValueError:
        return None


def is_system_notifications_paused(now: Optional[datetime] = None) -> bool:
    """
    Retorna True enquanto as notificações automáticas do sistema estiverem pausadas
    (antes da data configurada em SYSTEM_NOTIFICATIONS_PAUSED_UNTIL, horário de Brasília).
    """
    until_date = get_system_notifications_pause_until()
    if not until_date:
        return False
    ref = now or datetime.now(BRT_TZ)
    if ref.tzinfo is None:
        ref = ref.replace(tzinfo=BRT_TZ)
    else:
        ref = ref.astimezone(BRT_TZ)
    return ref.date() < until_date

EMAIL_NOTIFICATION_CATEGORY_KEYS: tuple[str, ...] = (
    "streaks",
    "weekly_reports",
    "inactivity_nudges",
    "new_activities",
    "achievements",
    "feedback_replies",
    "learning_trails",
)

DEFAULT_EMAIL_NOTIFICATION_CATEGORIES: dict[str, bool] = {
    key: False for key in EMAIL_NOTIFICATION_CATEGORY_KEYS
}


def normalize_email_notification_categories(
    raw: Any, default_enabled: bool = False
) -> dict[str, bool]:
    """Normaliza o dicionário de categorias de notificação por e-mail."""
    normalized = {
        key: bool(default_enabled) for key in EMAIL_NOTIFICATION_CATEGORY_KEYS
    }
    if not isinstance(raw, dict):
        return normalized
    for key in EMAIL_NOTIFICATION_CATEGORY_KEYS:
        if key in raw and raw[key] is not None:
            normalized[key] = bool(raw[key])
    return normalized


def _parse_utc_datetime(
    value: Any, *, end_of_day_for_date_only: bool = False
) -> Optional[datetime]:
    """Converte string ISO, datetime ou date em `datetime` timezone-aware em UTC."""
    if not value:
        return None

    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)

    raw_str = str(value).strip()
    if not raw_str:
        return None

    try:
        # Data pura YYYY-MM-DD (ex.: last_study_date)
        if len(raw_str) == 10 and raw_str[4] == "-" and raw_str[7] == "-":
            parsed_date = datetime.fromisoformat(raw_str).date()
            base_time = time(23, 59, 59) if end_of_day_for_date_only else time(0, 0, 0)
            return datetime.combine(parsed_date, base_time, tzinfo=timezone.utc)

        normalized = raw_str.replace("Z", "+00:00")
        parsed_dt = datetime.fromisoformat(normalized)
        if parsed_dt.tzinfo is None:
            return parsed_dt.replace(tzinfo=timezone.utc)
        return parsed_dt.astimezone(timezone.utc)
    except Exception:
        return None


def get_user_last_activity_dt(
    user: Any, *, include_presence: bool = True
) -> Optional[datetime]:
    """Retorna o timestamp UTC mais recente de uso real do usuário."""
    if not user:
        return None

    candidates: list[datetime] = []
    prof = getattr(user, "profile", None)
    if isinstance(prof, dict):
        for key in ("last_active", "last_seen"):
            dt = _parse_utc_datetime(prof.get(key))
            if dt:
                candidates.append(dt)

    streak_data = getattr(user, "streak_data", None)
    if isinstance(streak_data, dict):
        dt = _parse_utc_datetime(
            streak_data.get("last_study_date"), end_of_day_for_date_only=True
        )
        if dt:
            candidates.append(dt)

    created_dt = _parse_utc_datetime(getattr(user, "created_at", None))
    if created_dt:
        candidates.append(created_dt)

    username = getattr(user, "username", None)
    if include_presence and username:
        try:
            from ..realtime.presence import PresenceService

            live_map = PresenceService.get_last_active_map([username])
            live_dt = _parse_utc_datetime(live_map.get(username))
            if live_dt:
                candidates.append(live_dt)
        except Exception:
            pass

    return max(candidates) if candidates else None


def is_user_inactive_over_days(
    user: Any,
    days: int = INACTIVITY_NOTIFICATION_CUTOFF_DAYS,
    *,
    now: Optional[datetime] = None,
    include_presence: bool = True,
) -> bool:
    """Retorna True se o usuário não usa o sistema há mais de `days` dias."""
    last_activity = get_user_last_activity_dt(user, include_presence=include_presence)
    if last_activity is None:
        return False

    ref_now = now or datetime.now(timezone.utc)
    if ref_now.tzinfo is None:
        ref_now = ref_now.replace(tzinfo=timezone.utc)
    return (ref_now - last_activity) > timedelta(days=int(days))


def is_notifications_globally_disabled(user: Any) -> bool:
    """Verifica se todas as notificações do sistema foram desativadas para o usuário."""
    if not user:
        return True
    if hasattr(user, "is_active") and not getattr(user, "is_active"):
        return True
    prof = getattr(user, "profile", None)
    if isinstance(prof, dict) and prof.get("notifications_disabled") is True:
        return True
    return False


def can_receive_system_notification(
    user: Any,
    *,
    channel: str = "email",
    category: str = "general",
    inactivity_cutoff_days: int = INACTIVITY_NOTIFICATION_CUTOFF_DAYS,
    include_presence: bool = True,
    from_agent: bool = False,
) -> bool:
    """
    Avalia se o usuário deve receber uma notificação do sistema no canal e categoria informados.

    NÃO deve ser aplicada a e-mails transacionais de segurança (2FA/OTP/redefinição de senha).
    """
    if not from_agent and is_system_notifications_paused():
        return False

    if is_notifications_globally_disabled(user):
        return False

    if is_user_inactive_over_days(
        user, days=inactivity_cutoff_days, include_presence=include_presence
    ):
        return False

    prof = getattr(user, "profile", None)
    if not isinstance(prof, dict):
        prof = {}

    norm_channel = (channel or "email").strip().lower()
    norm_category = (category or "general").strip().lower()

    if norm_channel == "email":
        email = getattr(user, "email", None)
        if not email or "@" not in str(email):
            return False

        if not bool(prof.get("allow_email_notifications", False)):
            return False

        custom_prefs = prof.get("notification_preferences")
        if isinstance(custom_prefs, dict):
            if custom_prefs.get("email_enabled") is False:
                return False
            if (
                norm_category == "streaks"
                and isinstance(custom_prefs.get("streaks"), dict)
                and custom_prefs["streaks"].get("email") is False
            ):
                return False

        categories = normalize_email_notification_categories(
            prof.get("email_notification_categories"),
            default_enabled=False,
        )
        if norm_category in EMAIL_NOTIFICATION_CATEGORY_KEYS and not categories.get(
            norm_category, False
        ):
            return False
        return True

    if norm_channel == "whatsapp":
        return bool(prof.get("allow_whatsapp_notifications", False))

    return True
