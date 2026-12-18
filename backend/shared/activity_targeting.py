"""
Direcionamento de atividades (Flashcards e Simulações) para alunos específicos.

- Lista vazia (`[]`): atividade visível para todos os alunos do(s) nível(is) CEFR configurado(s).
- Lista preenchida (ex.: `["caio.sampaio"]`): visível EXCLUSIVAMENTE para aqueles alunos + equipe pedagógica/admin.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, Iterable, List, Optional

from django.contrib.auth import get_user_model

logger = logging.getLogger(__name__)

STAFF_ROLES = frozenset({"teacher", "professor", "admin", "programador", "programmer", "superuser"})


def is_staff_viewer(user: Any) -> bool:
    if not user:
        return False
    role = str(getattr(user, "role", "") or "").lower().strip()
    return (
        role in STAFF_ROLES
        or bool(getattr(user, "is_staff", False))
        or bool(getattr(user, "is_superuser", False))
        or bool(getattr(user, "is_programmer", False))
    )


def resolve_target_usernames(raw_targets: Any) -> List[str]:
    """
    Normaliza uma lista (ou string separada por vírgula) de usernames, nomes ou e-mails
    em usernames reais (lowercase, sem duplicatas).
    """
    if not raw_targets:
        return []
    if isinstance(raw_targets, str):
        items = [p.strip() for p in raw_targets.split(",") if p.strip()]
    elif isinstance(raw_targets, (list, tuple, set)):
        items = [str(x).strip() for x in raw_targets if str(x).strip()]
    else:
        return []

    if not items:
        return []

    User = get_user_model()
    resolved: List[str] = []
    seen: set[str] = set()
    for raw in items:
        clean = raw.lstrip("@").strip()
        if not clean:
            continue
        user = (
            User.objects.filter(username__iexact=clean).only("username").first()
            or User.objects.filter(email__iexact=clean).only("username").first()
            or User.objects.filter(name__iexact=clean).only("username").first()
            or User.objects.filter(name__icontains=clean).only("username").order_by("username").first()
        )
        uname = (user.username if user else clean).strip().lower()
        if uname and uname not in seen:
            seen.add(uname)
            resolved.append(uname)
    return resolved


def get_targets_map(activity_type: str) -> Dict[str, List[str]]:
    """Retorna `{activity_id: [usernames...]}` em 1 única consulta rápida."""
    try:
        from apps.dashboard.models import ActivityStudentTarget

        rows = ActivityStudentTarget.objects.filter(activity_type=activity_type).values(
            "activity_id", "target_students"
        )
        out: Dict[str, List[str]] = {}
        for row in rows:
            ts = row.get("target_students")
            if isinstance(ts, list) and ts:
                out[str(row["activity_id"])] = [str(u).strip().lower() for u in ts if str(u).strip()]
        return out
    except Exception as exc:
        logger.debug("[ActivityTargeting] get_targets_map(%s) skipped: %s", activity_type, exc)
        return {}


def get_targets(activity_type: str, activity_id: str) -> List[str]:
    if not activity_id:
        return []
    try:
        from apps.dashboard.models import ActivityStudentTarget

        row = (
            ActivityStudentTarget.objects.filter(
                activity_type=activity_type,
                activity_id=str(activity_id),
            )
            .values("target_students")
            .first()
        )
        ts = row.get("target_students") if row else None
        if isinstance(ts, list):
            return [str(u).strip().lower() for u in ts if str(u).strip()]
    except Exception as exc:
        logger.debug("[ActivityTargeting] get_targets(%s, %s) skipped: %s", activity_type, activity_id, exc)
    return []


def set_targets(activity_type: str, activity_id: str, raw_targets: Any) -> List[str]:
    """Salva (ou limpa se lista vazia) o direcionamento de alunos para uma atividade."""
    from apps.dashboard.models import ActivityStudentTarget
    from shared.cache import invalidate_dashboard_content_caches

    clean_id = str(activity_id or "").strip()
    if not clean_id:
        return []
    resolved = resolve_target_usernames(raw_targets)
    try:
        if resolved:
            ActivityStudentTarget.objects.update_or_create(
                activity_type=activity_type,
                activity_id=clean_id,
                defaults={"target_students": resolved},
            )
        else:
            ActivityStudentTarget.objects.filter(
                activity_type=activity_type,
                activity_id=clean_id,
            ).delete()
        invalidate_dashboard_content_caches()
    except Exception as exc:
        logger.warning("[ActivityTargeting] Failed saving targets for %s:%s: %s", activity_type, clean_id, exc)
    return resolved


def is_activity_visible_to_user(user: Any, target_students: Optional[Iterable[str]]) -> bool:
    """
    - Se `target_students` estiver vazio: visível para todos (respeitando filtro CEFR normal).
    - Se `target_students` estiver preenchido: visível apenas para staff/professores ou alunos listados.
    """
    targets = [str(u).strip().lower() for u in (target_students or []) if str(u).strip()]
    if not targets:
        return True
    if is_staff_viewer(user):
        return True
    uname = str(getattr(user, "username", "") or "").strip().lower()
    return bool(uname and uname in targets)
