from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional
from zoneinfo import ZoneInfo


def get_local_today(tz_name: str = "America/Sao_Paulo") -> date:
    """Retorna a data local (00:00..23:59) no fuso horário do usuário."""
    try:
        return datetime.now(ZoneInfo(tz_name or "America/Sao_Paulo")).date()
    except Exception:
        return datetime.now(timezone.utc).date()


def resolve_last_study_date(
    streak_data: Optional[dict[str, Any]],
    tz_name: str = "America/Sao_Paulo",
) -> Optional[date]:
    """Extrai a data calendário (YYYY-MM-DD no fuso local) da última atividade."""
    if not isinstance(streak_data, dict):
        return None

    last_date_str = streak_data.get("last_study_date")
    if isinstance(last_date_str, str) and last_date_str.strip():
        try:
            return date.fromisoformat(last_date_str.strip()[:10])
        except ValueError:
            pass

    last_at_str = streak_data.get("last_study_at")
    if isinstance(last_at_str, str) and last_at_str.strip():
        try:
            dt = datetime.fromisoformat(last_at_str.strip().replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            try:
                return dt.astimezone(ZoneInfo(tz_name or "America/Sao_Paulo")).date()
            except Exception:
                return dt.astimezone(timezone.utc).date()
        except ValueError:
            return None

    return None


def compute_effective_streak(
    streak_data: Optional[dict[str, Any]],
    tz_name: str = "America/Sao_Paulo",
    *,
    today: Optional[date] = None,
) -> tuple[int, bool]:
    """
    Calcula o streak efetivo baseado em dias calendário locais (00:00 até 23:59).

    Regras:
    - Se estudou hoje (`diff <= 0`) ou ontem (`diff == 1`), a ofensiva continua ativa
      até às 23h59 de hoje.
    - Se passou pelo menos 1 dia completo (00:00..23:59) sem uso (`diff >= 2`),
      a ofensiva zera imediatamente a partir da meia-noite seguinte (`(0, True)`),
      exceto se houver `freeze_count > 0` protegendo exatamente 1 dia perdido (`diff == 2`).
    """
    if not isinstance(streak_data, dict):
        return 0, False

    raw_streak = int(streak_data.get("current_streak", 0) or 0)
    if raw_streak <= 0:
        return 0, False

    last_d = resolve_last_study_date(streak_data, tz_name)
    if last_d is None:
        # Preserva registros sem data explícita (ex.: fixtures sintéticas legadas)
        return raw_streak, False

    ref_today = today or get_local_today(tz_name)
    diff = (ref_today - last_d).days
    if diff <= 1:
        return raw_streak, False

    freeze_count = int(streak_data.get("freeze_count", 0) or 0)
    if diff == 2 and freeze_count > 0:
        return raw_streak, False

    return 0, True
