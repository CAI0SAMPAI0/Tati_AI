import logging
from datetime import date, datetime, timezone
from typing import Optional
from zoneinfo import ZoneInfo

from shared.app_config import get_excluded_usernames, get_staff_roles
from shared.cache import (
    invalidate_dashboard_content_caches,
    invalidate_dashboard_reports_caches,
    invalidate_exam_caches,
    invalidate_whatsapp_students_caches,
)

logger = logging.getLogger(__name__)

# Lista configurável via variável de ambiente EXCLUDED_USERNAMES (sem hardcodes de contas).
EXCLUDED_USERS = sorted(get_excluded_usernames())


def exclude_staff_users(queryset):
    """
    Filtra contas administrativas/staff por role + EXCLUDED_USERNAMES de ambiente.
    """
    qs = queryset.exclude(role__in=list(get_staff_roles()))
    extra_excluded = get_excluded_usernames()
    if extra_excluded:
        qs = qs.exclude(username__in=list(extra_excluded))
    return qs


SP_TZ = ZoneInfo("America/Sao_Paulo")


def parse_dt_to_sp(val) -> datetime | None:
    if not val:
        return None
    if isinstance(val, datetime):
        dt = val
    elif isinstance(val, str):
        try:
            dt = datetime.fromisoformat(val.replace("Z", "+00:00"))
        except Exception:
            try:
                dt = datetime.strptime(val[:10], "%Y-%m-%d")
            except Exception:
                return None
    elif isinstance(val, date):
        dt = datetime.combine(val, datetime.min.time())
    else:
        return None

    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(SP_TZ)


def format_sp_datetime(dt_obj: datetime | None) -> str:
    if not dt_obj:
        return "—"
    return dt_obj.strftime("%m/%d/%Y, %I:%M %p")


def format_sp_date(dt_obj: datetime | None) -> str:
    if not dt_obj:
        return "—"
    return dt_obj.strftime("%m/%d/%Y")


def format_sp_time(dt_val) -> str:
    dt = parse_dt_to_sp(dt_val)
    return format_sp_datetime(dt)


def _notify_dashboard_section(
    section: str, action: str = "updated", extra: Optional[dict] = None
) -> None:
    try:
        invalidate_dashboard_content_caches(section)
        if section in ("students", "reports", "overview"):
            uname = (extra or {}).get("username") if isinstance(extra, dict) else None
            invalidate_dashboard_reports_caches(uname)
            if section == "students":
                invalidate_whatsapp_students_caches()
                invalidate_exam_caches(uname)
    except Exception:
        pass
    try:
        from apps.notifications.realtime import notify_all_users, notify_teacher

        payload = {"section": section, "action": action}
        if extra:
            payload.update(extra)
        notify_teacher("dashboard_updated", payload)
        if section in ("flashcards", "games", "news", "simulations", "premium", "cefr"):
            notify_all_users("content_updated", payload)
    except Exception as exc:
        logger.debug(f"[DashboardService] Falha ao notificar secao {section}: {exc}")
