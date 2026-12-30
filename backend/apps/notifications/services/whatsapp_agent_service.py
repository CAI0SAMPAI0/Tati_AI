from __future__ import annotations

import base64
import calendar
import difflib
import logging
import mimetypes
import os
import re
import unicodedata
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from django.conf import settings
from django.contrib.auth import get_user_model
from django.utils import timezone

from apps.dashboard.models import (
    WhatsAppAllowedGroup,
    WhatsAppMessageTemplate,
    WhatsAppMonthlySchedule,
)
from apps.notifications.services.activity_card_renderer import (
    render_activity_highlight_card_b64,
)
from apps.notifications.services.evolution_client import EvolutionClient
from apps.notifications.services.whatsapp import WahaWhatsAppService

logger = logging.getLogger(__name__)
User = get_user_model()

BRT_TZ = ZoneInfo("America/Sao_Paulo")

PROGRAMMER_INSTANCE_NAME = "tati_dev_programmer"
TEACHER_INSTANCE_NAME = "professor"

# Guardrails estritos do Sandbox Programador (Caio)
PROGRAMMER_ALLOWED_USERNAMES = {"caio.sampaio"}
PROGRAMMER_ALLOWED_PHONES = {"5524999139693", "24999139693"}

_WEEKDAY_PT = ("Seg", "Ter", "Qua", "Qui", "Sex", "Sáb", "Dom")
_MONTH_PT = (
    "",
    "Janeiro",
    "Fevereiro",
    "Março",
    "Abril",
    "Maio",
    "Junho",
    "Julho",
    "Agosto",
    "Setembro",
    "Outubro",
    "Novembro",
    "Dezembro",
)

DEFAULT_WHATSAPP_TEMPLATES: List[Dict[str, Any]] = [
    {
        "slug": "activity_share",
        "title": "Envio de Atividade / Jogo",
        "category": "activity",
        "attach_activity_card": True,
        "body_template": (
            "Hi, guys!\n"
            "A atividade desta semana já está liberada na plataforma:\n"
            "*{atividade}* ({nivel})\n\n"
            "Acesse pelo app e marque como concluída assim que terminar:\n"
            "{link}"
        ),
    },
    {
        "slug": "monthly_payment",
        "title": "Lembrete Mensal de Mensalidade",
        "category": "payment",
        "attach_activity_card": False,
        "body_template": (
            "Olá, {aluno}!\n"
            "Passando rapidinho para lembrar sobre a mensalidade de *{mes}* das aulas de inglês.\n"
            "Qualquer dúvida ou se já tiver feito o pagamento, pode desconsiderar esta mensagem. Obrigada!"
        ),
    },
    {
        "slug": "class_notice",
        "title": "Aviso de Aula / Recado",
        "category": "class_notice",
        "attach_activity_card": False,
        "body_template": (
            "Oi, pessoal!\n"
            "Passando para lembrar sobre nossa aula de *{data}*.\n"
            "Qualquer imprevisto, me avisem com antecedência. See you in class!"
        ),
    },
    {
        "slug": "student_incentive",
        "title": "Incentivo / Retomada de Estudos",
        "category": "incentive",
        "attach_activity_card": False,
        "body_template": (
            "Oi, {aluno}!\n"
            "Notei que você deu uma pausinha nos estudos na plataforma. "
            "Que tal fazer 5 minutinhos hoje só para manter o ritmo? Estou por aqui se precisar de ajuda!"
        ),
    },
]


def _normalize_text(text: str) -> str:
    raw = unicodedata.normalize("NFKD", (text or "").strip().lower())
    return "".join(ch for ch in raw if not unicodedata.combining(ch))


def _normalize_phone(phone: str) -> str:
    digits = "".join(c for c in str(phone or "") if c.isdigit())
    if len(digits) in (10, 11) and not digits.startswith("55"):
        digits = f"55{digits}"
    return digits


def resolve_owner_scope(user: Any) -> str:
    """Separa estritamente o ambiente Sandbox Programador do ambiente Produção da Tatiana."""
    if not user:
        return "teacher"
    role = str(getattr(user, "role", "") or "").strip().lower()
    if role in ("programador", "programmer", "admin", "superadmin"):
        return "programmer"
    try:
        from shared.app_config import is_programmer_username

        if is_programmer_username(getattr(user, "username", "")):
            return "programmer"
    except Exception:
        pass
    return "teacher"


def get_instance_name_for_scope(owner_scope: str) -> str:
    if owner_scope == "programmer":
        return (
            os.getenv("EVOLUTION_PROGRAMMER_INSTANCE", PROGRAMMER_INSTANCE_NAME).strip()
            or PROGRAMMER_INSTANCE_NAME
        )
    return (
        os.getenv("EVOLUTION_TEACHER_INSTANCE", TEACHER_INSTANCE_NAME).strip()
        or TEACHER_INSTANCE_NAME
    )


def _shift_weekend_date(
    target: date, move_weekend_to_next_business_day: bool = True
) -> tuple[date, bool]:
    if move_weekend_to_next_business_day:
        wd = target.weekday()
        if wd == 5:  # Sábado -> Segunda (+2)
            return target + timedelta(days=2), True
        if wd == 6:  # Domingo -> Segunda (+1)
            return target + timedelta(days=1), True
    return target, False


def _parse_iso_date(raw: Any) -> Optional[date]:
    if isinstance(raw, datetime):
        return raw.date()
    if isinstance(raw, date):
        return raw
    txt = str(raw or "").strip()[:10]
    if not txt:
        return None
    try:
        return date.fromisoformat(txt)
    except ValueError:
        return None


def compute_effective_send_date_details(
    year: int,
    month: int,
    day_of_month: int,
    move_weekend_to_next_business_day: bool = True,
) -> tuple[date, bool, bool]:
    """
    Calcula a data efetiva de disparo mensal com proteção completa de calendário:
    - Meses de 30 dias (abril, junho, setembro, novembro): dia 31 ajusta para 30.
    - Fevereiro: ajusta para 28 em anos comuns e 29 em anos bissextos (`calendar.monthrange`).
    - Se `move_weekend_to_next_business_day=True` e cair em sábado (5) ou domingo (6),
      posterga automaticamente para a segunda-feira seguinte (inclusive virando o mês).
    Retorna `(effective_date, was_moved_from_weekend, was_clamped_month_end)`.
    """
    requested_day = max(1, min(31, int(day_of_month or 1)))
    last_day = calendar.monthrange(year, month)[1]
    safe_day = min(requested_day, last_day)
    clamped = safe_day < requested_day
    target = date(year, month, safe_day)
    eff_date, moved = _shift_weekend_date(target, move_weekend_to_next_business_day)
    return eff_date, moved, clamped


def compute_effective_send_date(
    year: int,
    month: int,
    day_of_month: int,
    move_weekend_to_next_business_day: bool = True,
) -> tuple[date, bool]:
    """Compatibilidade: retorna `(effective_date, was_moved_from_weekend)`."""
    eff_date, moved, _ = compute_effective_send_date_details(
        year, month, day_of_month, move_weekend_to_next_business_day
    )
    return eff_date, moved


def compute_next_run_info(
    *,
    day_of_month: int,
    send_time: str = "06:00",
    move_weekend_to_next_business_day: bool = True,
    last_run_month: str = "",
    recurrence_type: str = "monthly",
    scheduled_date: Optional[date] = None,
    is_active: bool = True,
    now_brt: Optional[datetime] = None,
) -> Dict[str, Any]:
    now = now_brt or datetime.now(BRT_TZ)
    hh, mm = _parse_hhmm(send_time)
    rec = (recurrence_type or "monthly").strip().lower()

    if rec == "once":
        if not is_active and last_run_month:
            return {
                "date_iso": "",
                "datetime_iso": "",
                "label": "Concluído (envio único)",
                "moved_from_weekend": False,
            }
        base_date = _parse_iso_date(scheduled_date)
        if not base_date:
            last_day = calendar.monthrange(now.year, now.month)[1]
            base_date = date(
                now.year, now.month, max(1, min(int(day_of_month or now.day), last_day))
            )
        eff_date, moved = _shift_weekend_date(
            base_date, move_weekend_to_next_business_day
        )
        eff_dt = datetime(
            eff_date.year, eff_date.month, eff_date.day, hh, mm, tzinfo=BRT_TZ
        )
        label = f"{_WEEKDAY_PT[eff_date.weekday()]}, {eff_date.strftime('%d/%m/%Y')} às {hh:02d}:{mm:02d}"
        if moved:
            label += " (próximo dia útil)"
        if eff_dt < now - timedelta(minutes=1):
            label += " (horário já passou)"
        return {
            "date_iso": eff_date.isoformat(),
            "datetime_iso": eff_dt.isoformat(),
            "label": label,
            "moved_from_weekend": moved,
        }

    # Recorrente mensal: verifica mês anterior (se último dia caiu no fim de semana e virou o mês),
    # mês atual e próximos meses (até 13 meses para cobrir qualquer combinação de ano bissexto)
    prev_year = now.year - 1 if now.month == 1 else now.year
    prev_month = 12 if now.month == 1 else now.month - 1
    candidates = [(prev_year, prev_month)]
    y_iter, m_iter = now.year, now.month
    for _ in range(13):
        candidates.append((y_iter, m_iter))
        if m_iter == 12:
            y_iter += 1
            m_iter = 1
        else:
            m_iter += 1

    for year, month in candidates:
        month_key = f"{year:04d}-{month:02d}"
        eff_date, moved, clamped = compute_effective_send_date_details(
            year, month, day_of_month, move_weekend_to_next_business_day
        )
        eff_dt = datetime(
            eff_date.year, eff_date.month, eff_date.day, hh, mm, tzinfo=BRT_TZ
        )
        if last_run_month != month_key and eff_dt >= now - timedelta(minutes=1):
            label = f"{_WEEKDAY_PT[eff_date.weekday()]}, {eff_date.strftime('%d/%m/%Y')} às {hh:02d}:{mm:02d}"
            notes: list[str] = []
            if clamped:
                notes.append("último dia do mês")
            if moved:
                notes.append("próximo dia útil")
            if notes:
                label += f" ({', '.join(notes)})"
            return {
                "date_iso": eff_date.isoformat(),
                "datetime_iso": eff_dt.isoformat(),
                "label": label,
                "moved_from_weekend": moved,
                "adjusted_from_month_end": clamped,
            }
    return {
        "date_iso": "",
        "datetime_iso": "",
        "label": "—",
        "moved_from_weekend": False,
        "adjusted_from_month_end": False,
    }


def _parse_hhmm(raw: str) -> tuple[int, int]:
    m = re.match(r"^\s*(\d{1,2}):(\d{2})\s*$", str(raw or "09:00"))
    if not m:
        return 9, 0
    hh = max(0, min(23, int(m.group(1))))
    mm = max(0, min(59, int(m.group(2))))
    return hh, mm


def _check_student_whatsapp_eligibility(student: Any) -> tuple[bool, str, str]:
    """
    Valida se o aluno tem número cadastrado e notificações ativadas.
    Retorna `(allowed, phone_digits, human_reason_for_tatiana)`.
    """
    display = getattr(student, "name", "") or getattr(student, "username", "o aluno")
    prof = getattr(student, "profile", None)
    if not isinstance(prof, dict):
        prof = {}

    phone = WahaWhatsAppService.extract_student_phone(student)
    if not phone:
        return (
            False,
            "",
            f"Não foi possível enviar mensagem no WhatsApp para {display} (@{student.username}) porque "
            "esse aluno não tem número de WhatsApp configurado no sistema.",
        )

    # Verifica bloqueio global ou opt-out explícito de WhatsApp
    global_disabled = bool(prof.get("notifications_disabled", False))
    allow_wa = prof.get("allow_whatsapp_notifications")
    wa_explicitly_disabled = allow_wa is False or str(allow_wa).lower() in (
        "false",
        "0",
        "no",
    )

    if global_disabled or wa_explicitly_disabled:
        return (
            False,
            phone,
            f"Não foi possível enviar mensagem no WhatsApp para {display} (@{student.username}) porque "
            "esse aluno desativou as notificações no sistema.",
        )

    return True, phone, ""


def _resolve_activity_metadata(
    activity_type: str, activity_title: str
) -> Dict[str, Any]:
    """Busca metadados reais (título, descrição, níveis + atividades vizinhas) para o print 1:1 do Taty's Hub."""
    q = (activity_title or "").strip()
    atype = (activity_type or "games").strip().lower()
    fallback: Dict[str, Any] = {
        "title": q or "Character Adjectives",
        "activity_type": atype,
        "description": "Interactive WordWall language game.",
        "levels": ["B1", "B2", "C1"],
        "siblings": [],
        "total_count": None,
    }

    try:
        from apps.activities.models import Game, Module, NewsArticle
        from apps.chat.models import CEFRSimulation, SimulationScenario

        if atype in ("game", "games"):
            qs = Game.objects.filter(is_published=True).order_by("-created_at")
            total = qs.count()
            obj = (
                Game.objects.filter(title__icontains=q).first() if q else None
            ) or qs.first()
            sibs = [
                {
                    "title": g.title,
                    "description": getattr(g, "description", "")
                    or "Interactive WordWall language game.",
                    "levels": (
                        g.levels
                        if isinstance(getattr(g, "levels", None), list) and g.levels
                        else [getattr(g, "level", "B1") or "B1"]
                    ),
                }
                for g in qs[:10]
            ]
            if obj:
                lvls = getattr(obj, "levels", None) or (
                    [obj.level] if getattr(obj, "level", None) else ["B1"]
                )
                return {
                    "title": obj.title,
                    "activity_type": "games",
                    "description": getattr(obj, "description", "")
                    or "Interactive WordWall language game.",
                    "levels": lvls if isinstance(lvls, list) else [str(lvls)],
                    "siblings": sibs,
                    "total_count": total or len(sibs),
                }
            fallback["siblings"] = sibs
            fallback["total_count"] = total or None
        elif atype in ("flashcard", "flashcards"):
            qs = Module.objects.filter(is_published=True).order_by("-created_at")
            total = qs.count()
            obj = (
                Module.objects.filter(title__icontains=q).first() if q else None
            ) or qs.first()
            sibs = [
                {
                    "title": m.title,
                    "description": getattr(m, "description", "")
                    or "Interactive CEFR flashcard deck.",
                    "levels": (
                        m.levels
                        if isinstance(getattr(m, "levels", None), list) and m.levels
                        else [getattr(m, "level", "B1") or "B1"]
                    ),
                }
                for m in qs[:10]
            ]
            if obj:
                lvls = getattr(obj, "levels", None) or (
                    [obj.level] if getattr(obj, "level", None) else ["B1"]
                )
                return {
                    "title": obj.title,
                    "activity_type": "flashcards",
                    "description": getattr(obj, "description", "")
                    or "Interactive CEFR flashcard deck.",
                    "levels": lvls if isinstance(lvls, list) else [str(lvls)],
                    "siblings": sibs,
                    "total_count": total or len(sibs),
                }
        elif atype in ("simulation", "simulations"):
            qs = CEFRSimulation.objects.filter(is_published=True).order_by(
                "-created_at"
            )
            total = qs.count()
            obj = (
                CEFRSimulation.objects.filter(topic__icontains=q).first() if q else None
            ) or qs.first()
            sibs = [
                {
                    "title": s.topic,
                    "description": (
                        getattr(s, "scenario", "") or "Real-life speaking simulation."
                    )[:90],
                    "levels": [getattr(s, "level", "B1") or "B1"],
                }
                for s in qs[:10]
            ]
            if obj:
                return {
                    "title": obj.topic,
                    "activity_type": "simulations",
                    "description": (
                        getattr(obj, "scenario", "") or "Real-life speaking simulation."
                    )[:90],
                    "levels": [getattr(obj, "level", "B1") or "B1"],
                    "siblings": sibs,
                    "total_count": total or len(sibs),
                }
            sc = (
                SimulationScenario.objects.filter(title__icontains=q).first()
                if q
                else None
            )
            if sc:
                return {
                    "title": sc.title,
                    "activity_type": "simulations",
                    "description": (
                        getattr(sc, "description", "")
                        or "Real-life speaking simulation."
                    )[:90],
                    "levels": [getattr(sc, "level", "B1") or "B1"],
                    "siblings": sibs,
                    "total_count": total or 6,
                }
        elif atype == "news":
            qs = NewsArticle.objects.order_by("-created_at")
            total = qs.count()
            obj = (
                NewsArticle.objects.filter(title__icontains=q).first() if q else None
            ) or qs.first()
            sibs = [
                {
                    "title": n.title,
                    "description": (
                        getattr(n, "summary", "") or "Curated English reading article."
                    )[:90],
                    "levels": [getattr(n, "level", "B1") or "B1"],
                }
                for n in qs[:10]
            ]
            if obj:
                return {
                    "title": obj.title,
                    "activity_type": "news",
                    "description": (
                        getattr(obj, "summary", "")
                        or "Curated English reading article."
                    )[:90],
                    "levels": [getattr(obj, "level", "B1") or "B1"],
                    "siblings": sibs,
                    "total_count": total or len(sibs),
                }
    except Exception as exc:
        logger.debug("[WhatsAppAgent] lookup activity metadata skipped: %s", exc)
    return fallback


_MIME_BY_EXT = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".pdf": "application/pdf",
    ".doc": "application/msword",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xls": "application/vnd.ms-excel",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".ppt": "application/vnd.ms-powerpoint",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".txt": "text/plain",
    ".csv": "text/csv",
    ".zip": "application/zip",
    ".mp3": "audio/mpeg",
    ".ogg": "audio/ogg",
    ".wav": "audio/wav",
    ".m4a": "audio/mp4",
}


def _infer_mediatype(mimetype: str, filename: str = "") -> str:
    m = (mimetype or "").strip().lower()
    ext = Path(filename or "").suffix.lower()
    if m.startswith("image/") or ext in (".png", ".jpg", ".jpeg", ".webp", ".gif"):
        return "image"
    if m.startswith("audio/") or ext in (".mp3", ".ogg", ".wav", ".m4a"):
        return "audio"
    if m.startswith("video/") or ext in (".mp4", ".mov", ".webm"):
        return "video"
    return "document"


def _load_attachment_from_saved_path(
    file_path: str, preferred_name: str = ""
) -> tuple[str, str, str, str]:
    """Lê um arquivo salvo em `MEDIA_ROOT/agent_uploads/` retornando `(b64, mimetype, filename, mediatype)`."""
    raw_path = (file_path or "").strip()
    if not raw_path:
        return "", "image/png", "arquivo.png", "image"
    media_root = Path(
        str(getattr(settings, "MEDIA_ROOT", "") or "/app/media")
    ).resolve()
    uploads_dir = (media_root / "agent_uploads").resolve()
    candidate = Path(raw_path)
    if not candidate.is_absolute():
        candidate = (uploads_dir / candidate.name).resolve()
    else:
        candidate = candidate.resolve()
    # Segurança: só lê arquivos dentro de media/agent_uploads
    try:
        candidate.relative_to(uploads_dir)
    except ValueError:
        logger.warning(
            "[WhatsAppAgent] Tentativa bloqueada de ler anexo fora de agent_uploads: %s",
            raw_path,
        )
        return "", "image/png", "arquivo.png", "image"
    if not candidate.is_file():
        return "", "image/png", "arquivo.png", "image"
    data = candidate.read_bytes()
    ext = candidate.suffix.lower()
    mime = (
        _MIME_BY_EXT.get(ext)
        or mimetypes.guess_type(candidate.name)[0]
        or "application/octet-stream"
    )
    out_name = (preferred_name or "").strip() or candidate.name
    mtype = _infer_mediatype(mime, out_name)
    return base64.b64encode(data).decode("ascii"), mime, out_name, mtype


class WhatsAppAgentService:
    """Orquestrador de grupos permitidos, templates, agendamentos mensais e envio seguro via Evolution API."""

    @classmethod
    def get_scope_info(cls, user: Any) -> Dict[str, Any]:
        scope = resolve_owner_scope(user)
        instance = get_instance_name_for_scope(scope)
        is_sandbox = scope == "programmer"
        return {
            "owner_scope": scope,
            "instance_name": instance,
            "is_programmer_sandbox": is_sandbox,
            "provider": "evolution" if EvolutionClient.is_configured() else "waha",
            "sandbox_rules": (
                {
                    "allowed_students": sorted(PROGRAMMER_ALLOWED_USERNAMES),
                    "allowed_phones": ["24 99913-9693"],
                    "note": (
                        "Modo Sandbox Programador ativo: sua instância WhatsApp é isolada da Tatiana "
                        "e só permite envios para caio.sampaio, 24 99913-9693 e grupos que você habilitar abaixo."
                    ),
                }
                if is_sandbox
                else None
            ),
        }

    # --- GRUPOS PERMITIDOS ---

    @classmethod
    def list_groups(cls, owner_scope: str) -> List[Dict[str, Any]]:
        rows = WhatsAppAllowedGroup.objects.filter(owner_scope=owner_scope).order_by(
            "-is_allowed", "group_name"
        )
        return [
            {
                "id": str(r.id),
                "owner_scope": r.owner_scope,
                "group_jid": r.group_jid,
                "group_name": r.group_name,
                "alias": r.alias or "",
                "participants_count": int(r.participants_count or 0),
                "is_allowed": bool(r.is_allowed),
                "notes": r.notes or "",
                "updated_at": r.updated_at.isoformat() if r.updated_at else None,
            }
            for r in rows
        ]

    @classmethod
    def sync_groups_from_evolution(cls, owner_scope: str) -> Dict[str, Any]:
        instance = get_instance_name_for_scope(owner_scope)
        if not EvolutionClient.is_configured():
            return {
                "ok": False,
                "error": "Evolution API não configurada (EVOLUTION_API_URL vazia).",
                "groups": cls.list_groups(owner_scope),
            }
        state = EvolutionClient.get_connection_state(instance)
        if state != "WORKING":
            return {
                "ok": False,
                "error": f"Conecte primeiro a instância '{instance}' via QR Code antes de sincronizar grupos (status atual: {state}).",
                "groups": cls.list_groups(owner_scope),
            }
        remote = EvolutionClient.fetch_all_groups(instance, get_participants=False)
        synced = 0
        for g in remote:
            WhatsAppAllowedGroup.objects.update_or_create(
                owner_scope=owner_scope,
                group_jid=g["jid"],
                defaults={
                    "group_name": g["subject"][:255],
                    "participants_count": int(g.get("participants_count") or 0),
                },
            )
            synced += 1
        return {
            "ok": True,
            "synced_count": synced,
            "instance_name": instance,
            "groups": cls.list_groups(owner_scope),
        }

    @classmethod
    def update_group(
        cls,
        *,
        owner_scope: str,
        group_id: str,
        is_allowed: Optional[bool] = None,
        alias: Optional[str] = None,
        notes: Optional[str] = None,
    ) -> Dict[str, Any]:
        row = WhatsAppAllowedGroup.objects.filter(
            id=group_id, owner_scope=owner_scope
        ).first()
        if not row:
            return {"ok": False, "error": "Grupo não encontrado neste perfil."}
        fields: List[str] = ["updated_at"]
        if is_allowed is not None:
            row.is_allowed = bool(is_allowed)
            fields.append("is_allowed")
        if alias is not None:
            row.alias = str(alias).strip()[:160]
            fields.append("alias")
        if notes is not None:
            row.notes = str(notes).strip()[:500]
            fields.append("notes")
        row.save(update_fields=fields)
        return {"ok": True, "groups": cls.list_groups(owner_scope)}

    @classmethod
    def resolve_allowed_group(
        cls, owner_scope: str, group_query: str
    ) -> tuple[Optional[WhatsAppAllowedGroup], str]:
        """Resolve o grupo pelo nome/apelido ou JID estritamente dentre os grupos permitidos."""
        q = (group_query or "").strip()
        allowed = list(
            WhatsAppAllowedGroup.objects.filter(
                owner_scope=owner_scope, is_allowed=True
            )
        )
        if not allowed:
            return (
                None,
                "Nenhum grupo de WhatsApp está autorizado para o agente ainda. "
                "Vá em WhatsApp Config → Grupos do Agente e habilite os grupos desejados.",
            )
        if not q:
            names = ", ".join(g.alias or g.group_name for g in allowed[:10])
            return (
                None,
                f"Informe o nome do grupo de destino. Grupos permitidos: {names}.",
            )

        # 1. Match exato por JID
        for g in allowed:
            if g.group_jid == q:
                return g, ""

        nq = _normalize_text(q)
        # 2. Match exato ou substring por nome/apelido
        for g in allowed:
            if nq == _normalize_text(g.alias) or nq == _normalize_text(g.group_name):
                return g, ""
        substring_hits = [
            g
            for g in allowed
            if nq in _normalize_text(g.group_name)
            or (g.alias and nq in _normalize_text(g.alias))
        ]
        if len(substring_hits) == 1:
            return substring_hits[0], ""
        if len(substring_hits) > 1:
            names = ", ".join(g.alias or g.group_name for g in substring_hits)
            return (
                None,
                f"Encontrei mais de um grupo parecido com '{q}': {names}. Especifique qual deles.",
            )

        # 3. Fuzzy match seguro (>= 0.62)
        best_group = None
        best_score = 0.0
        for g in allowed:
            for cand in (g.alias, g.group_name):
                if not cand:
                    continue
                score = difflib.SequenceMatcher(None, nq, _normalize_text(cand)).ratio()
                if score > best_score:
                    best_score = score
                    best_group = g
        if best_group and best_score >= 0.62:
            return best_group, ""

        allowed_names = ", ".join(g.alias or g.group_name for g in allowed[:12])
        return (
            None,
            f"O grupo '{q}' não está na lista de grupos autorizados para o agente. "
            f"Grupos permitidos no momento: {allowed_names}.",
        )

    # --- TEMPLATES / FORMATOS DE MENSAGEM ---

    @classmethod
    def ensure_default_templates(cls, owner_scope: str) -> None:
        if WhatsAppMessageTemplate.objects.filter(owner_scope=owner_scope).exists():
            return
        for item in DEFAULT_WHATSAPP_TEMPLATES:
            WhatsAppMessageTemplate.objects.get_or_create(
                owner_scope=owner_scope,
                slug=item["slug"],
                defaults={
                    "title": item["title"],
                    "category": item["category"],
                    "body_template": item["body_template"],
                    "attach_activity_card": item["attach_activity_card"],
                    "is_active": True,
                },
            )

    @classmethod
    def list_templates(cls, owner_scope: str) -> List[Dict[str, Any]]:
        cls.ensure_default_templates(owner_scope)
        rows = WhatsAppMessageTemplate.objects.filter(owner_scope=owner_scope).order_by(
            "category", "title"
        )
        return [
            {
                "id": str(r.id),
                "owner_scope": r.owner_scope,
                "slug": r.slug,
                "title": r.title,
                "category": r.category,
                "body_template": r.body_template,
                "attach_activity_card": bool(r.attach_activity_card),
                "is_active": bool(r.is_active),
                "updated_at": r.updated_at.isoformat() if r.updated_at else None,
            }
            for r in rows
        ]

    @classmethod
    def upsert_template(
        cls, *, owner_scope: str, data: Dict[str, Any]
    ) -> Dict[str, Any]:
        cls.ensure_default_templates(owner_scope)
        tpl_id = (data.get("id") or "").strip()
        title = (data.get("title") or "").strip()[:180]
        if not title:
            return {"ok": False, "error": "Informe o título do formato de mensagem."}
        body_template = str(data.get("body_template") or "").strip()
        if not body_template:
            return {"ok": False, "error": "Informe o texto do formato de mensagem."}
        category = (data.get("category") or "custom").strip().lower()[:40]
        attach_card = bool(data.get("attach_activity_card", False))
        is_active = bool(data.get("is_active", True))

        if tpl_id:
            row = WhatsAppMessageTemplate.objects.filter(
                id=tpl_id, owner_scope=owner_scope
            ).first()
            if not row:
                return {"ok": False, "error": "Formato não encontrado."}
            row.title = title
            row.category = category
            row.body_template = body_template
            row.attach_activity_card = attach_card
            row.is_active = is_active
            row.save()
        else:
            raw_slug = re.sub(
                r"[^a-z0-9_]+", "_", _normalize_text(data.get("slug") or title)
            ).strip("_")[:60]
            slug = raw_slug or f"tpl_{int(timezone.now().timestamp())}"
            if WhatsAppMessageTemplate.objects.filter(
                owner_scope=owner_scope, slug=slug
            ).exists():
                slug = f"{slug}_{int(timezone.now().timestamp()) % 10000}"
            WhatsAppMessageTemplate.objects.create(
                owner_scope=owner_scope,
                slug=slug,
                title=title,
                category=category,
                body_template=body_template,
                attach_activity_card=attach_card,
                is_active=is_active,
            )
        return {"ok": True, "templates": cls.list_templates(owner_scope)}

    @classmethod
    def delete_template(cls, *, owner_scope: str, template_id: str) -> Dict[str, Any]:
        deleted, _ = WhatsAppMessageTemplate.objects.filter(
            id=template_id, owner_scope=owner_scope
        ).delete()
        if not deleted:
            return {"ok": False, "error": "Formato não encontrado."}
        return {"ok": True, "templates": cls.list_templates(owner_scope)}

    @staticmethod
    def render_message_body(
        template_text: str, variables: Optional[Dict[str, str]] = None
    ) -> str:
        now = datetime.now(BRT_TZ)
        ctx = {
            "aluno": "pessoal",
            "atividade": "Atividade da Semana",
            "nivel": "Todos os níveis",
            "link": "https://tati-ai.vercel.app/activities",
            "data": now.strftime("%d/%m/%Y"),
            "mes": _MONTH_PT[now.month],
        }
        if isinstance(variables, dict):
            for k, v in variables.items():
                if v is not None and str(v).strip():
                    ctx[str(k).strip().lower()] = str(v).strip()

        def _repl(match: re.Match[str]) -> str:
            key = match.group(1).strip().lower()
            return ctx.get(key, match.group(0))

        return re.sub(r"\{([a-zA-Z0-9_]+)\}", _repl, template_text or "")

    # --- AGENDAMENTOS MENSAIS ---

    @classmethod
    def list_schedules(cls, owner_scope: str) -> List[Dict[str, Any]]:
        rows = (
            WhatsAppMonthlySchedule.objects.filter(owner_scope=owner_scope)
            .select_related("template")
            .order_by("day_of_month", "send_time", "name")
        )
        out: List[Dict[str, Any]] = []
        for r in rows:
            rec_type = (getattr(r, "recurrence_type", None) or "monthly").strip().lower()
            sched_date = getattr(r, "scheduled_date", None)
            nxt = compute_next_run_info(
                day_of_month=r.day_of_month,
                send_time=r.send_time,
                move_weekend_to_next_business_day=r.move_weekend_to_next_business_day,
                last_run_month=r.last_run_month,
                recurrence_type=rec_type,
                scheduled_date=sched_date,
                is_active=bool(r.is_active),
            )
            out.append(
                {
                    "id": str(r.id),
                    "owner_scope": r.owner_scope,
                    "name": r.name,
                    "template_id": str(r.template_id) if r.template_id else None,
                    "template_title": r.template.title if r.template else None,
                    "custom_message": r.custom_message or "",
                    "target_type": r.target_type,
                    "target_group_jid": r.target_group_jid or "",
                    "target_group_name": r.target_group_name or "",
                    "target_student_username": r.target_student_username or "",
                    "recurrence_type": rec_type,
                    "scheduled_date": sched_date.isoformat() if sched_date else "",
                    "day_of_month": int(r.day_of_month),
                    "send_time": r.send_time or "09:00",
                    "move_weekend_to_next_business_day": bool(
                        r.move_weekend_to_next_business_day
                    ),
                    "is_active": bool(r.is_active),
                    "last_run_month": r.last_run_month or "",
                    "last_run_at": r.last_run_at.isoformat() if r.last_run_at else None,
                    "last_run_status": r.last_run_status or "",
                    "next_run": nxt,
                }
            )
        return out

    @classmethod
    def upsert_schedule(
        cls, *, owner_scope: str, data: Dict[str, Any]
    ) -> Dict[str, Any]:
        sched_id = (data.get("id") or "").strip()
        name = (data.get("name") or "").strip()[:180]
        if not name:
            return {"ok": False, "error": "Informe o nome do agendamento."}

        now_brt = datetime.now(BRT_TZ)
        recurrence_type = str(data.get("recurrence_type") or "monthly").strip().lower()
        if recurrence_type not in ("monthly", "once"):
            recurrence_type = "monthly"

        hh, mm = _parse_hhmm(data.get("send_time") or "09:00")
        send_time = f"{hh:02d}:{mm:02d}"
        scheduled_date: Optional[date] = None

        if recurrence_type == "once":
            scheduled_date = _parse_iso_date(data.get("scheduled_date"))
            if not scheduled_date:
                # Fallback inteligente caso o cliente envie apenas day_of_month
                raw_day = int(data.get("day_of_month") or now_brt.day)
                last_day = calendar.monthrange(now_brt.year, now_brt.month)[1]
                cand = date(now_brt.year, now_brt.month, max(1, min(raw_day, last_day)))
                cand_dt = datetime(
                    cand.year, cand.month, cand.day, hh, mm, tzinfo=BRT_TZ
                )
                if cand_dt < now_brt - timedelta(minutes=1):
                    next_y = now_brt.year + (1 if now_brt.month == 12 else 0)
                    next_m = 1 if now_brt.month == 12 else now_brt.month + 1
                    next_last = calendar.monthrange(next_y, next_m)[1]
                    cand = date(next_y, next_m, max(1, min(raw_day, next_last)))
                scheduled_date = cand
            day_of_month = scheduled_date.day
            move_weekend = bool(data.get("move_weekend_to_next_business_day", False))
        else:
            day_of_month = max(1, min(31, int(data.get("day_of_month") or 5)))
            move_weekend = bool(data.get("move_weekend_to_next_business_day", True))
        is_active = bool(data.get("is_active", True))
        target_type = str(data.get("target_type") or "group").strip().lower()
        if target_type not in ("group", "student", "all_active_students"):
            target_type = "group"

        template = None
        tpl_id = (data.get("template_id") or "").strip()
        if tpl_id:
            template = WhatsAppMessageTemplate.objects.filter(
                id=tpl_id, owner_scope=owner_scope
            ).first()
        custom_message = str(data.get("custom_message") or "").strip()
        if not template and not custom_message:
            return {
                "ok": False,
                "error": "Selecione um formato de mensagem ou escreva uma mensagem personalizada.",
            }

        target_group_jid = str(data.get("target_group_jid") or "").strip()
        target_group_name = str(data.get("target_group_name") or "").strip()
        target_student = str(data.get("target_student_username") or "").strip().lower()

        if target_type == "group":
            grp = None
            if target_group_jid:
                grp = WhatsAppAllowedGroup.objects.filter(
                    owner_scope=owner_scope, group_jid=target_group_jid, is_allowed=True
                ).first()
            elif target_group_name:
                grp, err = cls.resolve_allowed_group(owner_scope, target_group_name)
                if err:
                    return {"ok": False, "error": err}
            if not grp:
                return {
                    "ok": False,
                    "error": "Selecione um grupo autorizado para este agendamento.",
                }
            target_group_jid = grp.group_jid
            target_group_name = grp.alias or grp.group_name
        elif target_type == "student":
            if not target_student:
                return {
                    "ok": False,
                    "error": "Informe o aluno destinatário deste agendamento.",
                }
            if (
                owner_scope == "programmer"
                and target_student not in PROGRAMMER_ALLOWED_USERNAMES
            ):
                return {
                    "ok": False,
                    "error": "No Sandbox Programador você só pode agendar envios individuais para 'caio.sampaio'.",
                }

        defaults = {
            "name": name,
            "template": template,
            "custom_message": custom_message,
            "target_type": target_type,
            "target_group_jid": target_group_jid,
            "target_group_name": target_group_name,
            "target_student_username": target_student,
            "recurrence_type": recurrence_type,
            "scheduled_date": scheduled_date,
            "day_of_month": day_of_month,
            "send_time": send_time,
            "move_weekend_to_next_business_day": move_weekend,
            "is_active": is_active,
        }
        if sched_id:
            row = WhatsAppMonthlySchedule.objects.filter(
                id=sched_id, owner_scope=owner_scope
            ).first()
            if not row:
                return {"ok": False, "error": "Agendamento não encontrado."}

            timing_changed = (
                int(row.day_of_month) != int(day_of_month)
                or (row.send_time or "") != send_time
                or bool(row.move_weekend_to_next_business_day) != bool(move_weekend)
                or (getattr(row, "recurrence_type", "monthly") or "monthly")
                != recurrence_type
                or getattr(row, "scheduled_date", None) != scheduled_date
            )
            reactivated = (not bool(row.is_active)) and bool(is_active)

            for k, v in defaults.items():
                setattr(row, k, v)

            # Se o usuário editou data/horário/recorrência ou reativou para um momento ainda futuro,
            # limpa `last_run_month` para NÃO jogar o próximo envio para o mês seguinte.
            if timing_changed or reactivated:
                if recurrence_type == "once" and scheduled_date:
                    eff_date, _ = _shift_weekend_date(scheduled_date, move_weekend)
                    eff_dt = datetime(
                        eff_date.year, eff_date.month, eff_date.day, hh, mm, tzinfo=BRT_TZ
                    )
                    if eff_dt >= now_brt - timedelta(minutes=1):
                        row.last_run_month = ""
                else:
                    eff_date, _ = compute_effective_send_date(
                        now_brt.year, now_brt.month, day_of_month, move_weekend
                    )
                    eff_dt = datetime(
                        eff_date.year, eff_date.month, eff_date.day, hh, mm, tzinfo=BRT_TZ
                    )
                    if eff_dt >= now_brt - timedelta(minutes=1):
                        row.last_run_month = ""

            row.save()
        else:
            WhatsAppMonthlySchedule.objects.create(owner_scope=owner_scope, **defaults)

        return {"ok": True, "schedules": cls.list_schedules(owner_scope)}

    @classmethod
    def delete_schedule(cls, *, owner_scope: str, schedule_id: str) -> Dict[str, Any]:
        deleted, _ = WhatsAppMonthlySchedule.objects.filter(
            id=schedule_id, owner_scope=owner_scope
        ).delete()
        if not deleted:
            return {"ok": False, "error": "Agendamento não encontrado."}
        return {"ok": True, "schedules": cls.list_schedules(owner_scope)}

    # --- ENVIO REAL (COM GUARDRAILS + IMAGEM / CARD VISUAL) ---

    @classmethod
    def _prepare_media(
        cls,
        *,
        image_base64: str = "",
        image_path: str = "",
        image_url: str = "",
        file_name: str = "",
        file_mimetype: str = "",
        attach_activity_card: bool = False,
        activity_type: str = "",
        activity_title: str = "",
        activity_description: str = "",
        activity_levels: Optional[List[str]] = None,
        fallback_pdf_content: str = "",
    ) -> tuple[str, str, str, str, str]:
        """Retorna `(media_b64, media_url, mimetype, filename, mediatype)` suportando imagem, PDF, Word, áudio etc."""
        if image_base64 and image_base64.strip():
            raw = image_base64.strip()
            mime = (file_mimetype or "").strip()
            if raw.lower().startswith("data:") and ";" in raw:
                detected_mime = raw.split(":", 1)[1].split(";", 1)[0].strip()
                if detected_mime:
                    mime = detected_mime
            fname = (file_name or "").strip()
            if not mime and fname:
                mime = _MIME_BY_EXT.get(Path(fname).suffix.lower(), "") or (
                    mimetypes.guess_type(fname)[0] or ""
                )
            mime = mime or "image/png"
            if not fname:
                ext = (
                    "pdf"
                    if "pdf" in mime
                    else (
                        "docx"
                        if "wordprocessingml" in mime
                        else ("jpg" if "jpeg" in mime else "png")
                    )
                )
                fname = f"anexo_tati.{ext}"
            mtype = _infer_mediatype(mime, fname)
            return raw, "", mime, fname, mtype

        if image_path and image_path.strip():
            b64, mime, fname, mtype = _load_attachment_from_saved_path(
                image_path, preferred_name=file_name
            )
            if b64:
                return b64, "", mime, fname, mtype

        # Se o agente pediu para anexar um .pdf (ex.: file_name="Taty_Activities_List.pdf") mas não gerou/passou um
        # file_path válido em agent_uploads, gera o PDF A4 limpo automaticamente a partir do conteúdo!
        clean_fname = (file_name or "").strip()
        if (
            clean_fname.lower().endswith(".pdf")
            and (fallback_pdf_content or "").strip()
        ):
            try:
                from apps.notifications.services.pdf_document_builder import (
                    generate_pdf_document,
                )

                doc_title = (
                    Path(clean_fname).stem.replace("_", " ").replace("-", " ").strip()
                    or "Taty's English Class"
                )
                gen = generate_pdf_document(
                    title=doc_title,
                    filename=clean_fname,
                    markdown_content=fallback_pdf_content,
                )
                if gen.get("ok") and gen.get("file_path"):
                    b64, mime, fname, mtype = _load_attachment_from_saved_path(
                        gen["file_path"],
                        preferred_name=gen.get("file_name") or clean_fname,
                    )
                    if b64:
                        return b64, "", mime, fname, mtype
            except Exception as pdf_exc:
                logger.warning(
                    "[WhatsAppAgent] Auto-geração de PDF falhou: %s", pdf_exc
                )

        if image_url and image_url.strip():
            fname = (
                (file_name or "").strip()
                or Path(image_url.split("?", 1)[0]).name
                or "atividade.png"
            )
            mime = (file_mimetype or "").strip() or _MIME_BY_EXT.get(
                Path(fname).suffix.lower(), "image/png"
            )
            return "", image_url.strip(), mime, fname, _infer_mediatype(mime, fname)

        if attach_activity_card or activity_title:
            meta = _resolve_activity_metadata(
                activity_type or "games", activity_title or ""
            )
            card_b64 = render_activity_highlight_card_b64(
                title=activity_title or meta["title"],
                activity_type=activity_type or meta["activity_type"],
                description=activity_description or meta["description"],
                levels=activity_levels or meta["levels"],
                siblings=meta.get("siblings") or [],
                total_count=meta.get("total_count"),
            )
            return card_b64, "", "image/png", "atividade_tatys_hub.png", "image"

        return "", "", "image/png", "atividade.png", "image"

    @classmethod
    def _dispatch_raw(
        cls,
        *,
        owner_scope: str,
        target: str,
        message: str,
        media_b64: str = "",
        media_url: str = "",
        mimetype: str = "image/png",
        filename: str = "atividade.png",
        mediatype: str = "image",
    ) -> tuple[bool, str]:
        instance = get_instance_name_for_scope(owner_scope)
        if EvolutionClient.is_configured():
            if media_b64 or media_url:
                clean_msg = (message or "").strip()
                # WhatsApp limita legenda de documentos/imagens a ~1024 caracteres:
                # se o texto for longo, envia o texto completo primeiro e o arquivo em seguida!
                if clean_msg and len(clean_msg) > 900:
                    ok_txt, err_txt = EvolutionClient.send_text(
                        instance, target, clean_msg
                    )
                    if not ok_txt:
                        return False, err_txt
                    return EvolutionClient.send_media(
                        instance,
                        target,
                        media_base64=media_b64,
                        media_url=media_url,
                        caption="",
                        mimetype=mimetype,
                        filename=filename,
                        mediatype=mediatype or "image",
                    )
                return EvolutionClient.send_media(
                    instance,
                    target,
                    media_base64=media_b64,
                    media_url=media_url,
                    caption=clean_msg,
                    mimetype=mimetype,
                    filename=filename,
                    mediatype=mediatype or "image",
                )
            return EvolutionClient.send_text(instance, target, message)

        ok = WahaWhatsAppService.send_message(
            phone_number=target,
            message=message,
            session=instance,
            media_base64=media_b64,
            media_url=media_url,
            media_mimetype=mimetype,
            media_filename=filename,
        )
        return ok, "" if ok else "Falha ao enviar via WAHA/Evolution."

    @classmethod
    def send_to_group(
        cls,
        *,
        owner_scope: str,
        group_name_or_jid: str,
        message: str = "",
        template_slug: str = "",
        variables: Optional[Dict[str, str]] = None,
        image_base64: str = "",
        image_path: str = "",
        image_url: str = "",
        file_name: str = "",
        file_mimetype: str = "",
        attach_activity_card: bool = False,
        activity_type: str = "",
        activity_title: str = "",
        activity_description: str = "",
        activity_levels: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        grp, err = cls.resolve_allowed_group(owner_scope, group_name_or_jid)
        if not grp:
            return {"ok": False, "error": err}

        final_msg = (message or "").strip()
        auto_card = bool(attach_activity_card)
        if not final_msg and template_slug:
            cls.ensure_default_templates(owner_scope)
            tpl = WhatsAppMessageTemplate.objects.filter(
                owner_scope=owner_scope, slug=template_slug, is_active=True
            ).first()
            if tpl:
                final_msg = cls.render_message_body(tpl.body_template, variables)
                auto_card = auto_card or bool(tpl.attach_activity_card)
        if not final_msg and activity_title:
            final_msg = f"Nova atividade liberada: *{activity_title}*! Acesse o app Taty's English Class para fazer."
        if not final_msg and not (image_base64 or image_path or image_url):
            return {
                "ok": False,
                "error": "Informe a mensagem, um arquivo/imagem ou um formato configurado.",
            }

        media_b64, media_url, mime, fname, mtype = cls._prepare_media(
            image_base64=image_base64,
            image_path=image_path,
            image_url=image_url,
            file_name=file_name,
            file_mimetype=file_mimetype,
            attach_activity_card=auto_card,
            activity_type=activity_type,
            activity_title=activity_title,
            activity_description=activity_description,
            activity_levels=activity_levels,
            fallback_pdf_content=final_msg,
        )
        ok, send_err = cls._dispatch_raw(
            owner_scope=owner_scope,
            target=grp.group_jid,
            message=final_msg,
            media_b64=media_b64,
            media_url=media_url,
            mimetype=mime,
            filename=fname,
            mediatype=mtype,
        )
        if not ok:
            return {
                "ok": False,
                "error": f"Falha ao enviar para o grupo '{grp.alias or grp.group_name}': {send_err}",
            }
        return {
            "ok": True,
            "target_type": "group",
            "group_jid": grp.group_jid,
            "group_name": grp.alias or grp.group_name,
            "with_image": bool(media_b64 or media_url),
            "mediatype": mtype if (media_b64 or media_url) else "text",
            "filename": fname if (media_b64 or media_url) else "",
            "message": f"Mensagem enviada no grupo '{grp.alias or grp.group_name}' via WhatsApp"
            + (f" com anexo ({fname})!" if (media_b64 or media_url) else "!"),
        }

    @classmethod
    def send_to_student(
        cls,
        *,
        owner_scope: str,
        student_query: str,
        message: str = "",
        template_slug: str = "",
        variables: Optional[Dict[str, str]] = None,
        image_base64: str = "",
        image_path: str = "",
        image_url: str = "",
        file_name: str = "",
        file_mimetype: str = "",
        attach_activity_card: bool = False,
        activity_type: str = "",
        activity_title: str = "",
        activity_description: str = "",
        activity_levels: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        q = (student_query or "").strip().lstrip("@")
        if not q:
            return {"ok": False, "error": "Informe o nome ou username do aluno."}

        student = (
            User.objects.filter(username__iexact=q).first()
            or User.objects.filter(name__icontains=q).first()
            or User.objects.filter(email__iexact=q).first()
        )
        if not student:
            return {
                "ok": False,
                "error": f"Aluno '{student_query}' não encontrado no sistema.",
            }

        # Guardrail rígido no Sandbox Programador
        if (
            owner_scope == "programmer"
            and student.username.lower() not in PROGRAMMER_ALLOWED_USERNAMES
        ):
            return {
                "ok": False,
                "error": (
                    f"Bloqueado pelo Sandbox Programador: em testes locais você só pode enviar para 'caio.sampaio', "
                    f"telefone 24 99913-9693 ou grupos permitidos no seu perfil (tentou enviar para '{student.username}')."
                ),
            }

        eligible, phone, reason = _check_student_whatsapp_eligibility(student)
        if not eligible:
            return {
                "ok": False,
                "blocked_reason": (
                    "missing_phone" if not phone else "notifications_disabled"
                ),
                "student_username": student.username,
                "error": reason,
            }

        vars_ctx = dict(variables or {})
        vars_ctx.setdefault("aluno", (student.name or student.username).split()[0])
        final_msg = (message or "").strip()
        auto_card = bool(attach_activity_card)
        if not final_msg and template_slug:
            cls.ensure_default_templates(owner_scope)
            tpl = WhatsAppMessageTemplate.objects.filter(
                owner_scope=owner_scope, slug=template_slug, is_active=True
            ).first()
            if tpl:
                final_msg = cls.render_message_body(tpl.body_template, vars_ctx)
                auto_card = auto_card or bool(tpl.attach_activity_card)
        if not final_msg and not (image_base64 or image_path or image_url):
            return {
                "ok": False,
                "error": "Informe a mensagem, um arquivo/imagem ou selecione um formato configurado.",
            }

        media_b64, media_url, mime, fname, mtype = cls._prepare_media(
            image_base64=image_base64,
            image_path=image_path,
            image_url=image_url,
            file_name=file_name,
            file_mimetype=file_mimetype,
            attach_activity_card=auto_card,
            activity_type=activity_type,
            activity_title=activity_title,
            activity_description=activity_description,
            activity_levels=activity_levels,
            fallback_pdf_content=final_msg,
        )
        ok, send_err = cls._dispatch_raw(
            owner_scope=owner_scope,
            target=phone,
            message=final_msg,
            media_b64=media_b64,
            media_url=media_url,
            mimetype=mime,
            filename=fname,
            mediatype=mtype,
        )
        if not ok:
            return {
                "ok": False,
                "error": f"Falha ao enviar WhatsApp para {student.name or student.username}: {send_err}",
            }
        return {
            "ok": True,
            "target_type": "student",
            "student_username": student.username,
            "student_name": student.name or student.username,
            "with_image": bool(media_b64 or media_url),
            "mediatype": mtype if (media_b64 or media_url) else "text",
            "filename": fname if (media_b64 or media_url) else "",
            "message": f"Mensagem enviada no WhatsApp para {student.name or student.username} (@{student.username})"
            + (f" com anexo ({fname})!" if (media_b64 or media_url) else "!"),
        }

    @classmethod
    def send_direct_phone(
        cls,
        *,
        owner_scope: str,
        phone: str,
        message: str = "",
        image_base64: str = "",
        image_path: str = "",
        image_url: str = "",
        file_name: str = "",
        file_mimetype: str = "",
        attach_activity_card: bool = False,
        activity_type: str = "",
        activity_title: str = "",
    ) -> Dict[str, Any]:
        clean = _normalize_phone(phone)
        if not clean:
            return {"ok": False, "error": "Número de telefone inválido."}
        if owner_scope == "programmer" and clean not in PROGRAMMER_ALLOWED_PHONES:
            return {
                "ok": False,
                "error": (
                    "Bloqueado pelo Sandbox Programador: envio direto por número só é permitido para 24 99913-9693."
                ),
            }
        media_b64, media_url, mime, fname, mtype = cls._prepare_media(
            image_base64=image_base64,
            image_path=image_path,
            image_url=image_url,
            file_name=file_name,
            file_mimetype=file_mimetype,
            attach_activity_card=attach_activity_card,
            activity_type=activity_type,
            activity_title=activity_title,
            fallback_pdf_content=message,
        )
        ok, send_err = cls._dispatch_raw(
            owner_scope=owner_scope,
            target=clean,
            message=message,
            media_b64=media_b64,
            media_url=media_url,
            mimetype=mime,
            filename=fname,
            mediatype=mtype,
        )
        if not ok:
            return {"ok": False, "error": f"Falha ao enviar para {clean}: {send_err}"}
        return {
            "ok": True,
            "target_type": "phone",
            "phone": clean,
            "with_image": bool(media_b64 or media_url),
            "mediatype": mtype if (media_b64 or media_url) else "text",
            "filename": fname if (media_b64 or media_url) else "",
            "message": f"Mensagem enviada para {clean} via WhatsApp"
            + (f" com anexo ({fname})!" if (media_b64 or media_url) else "!"),
        }

    # --- EXECUÇÃO DOS AGENDAMENTOS MENSAIS ---

    @classmethod
    def execute_schedule(
        cls,
        schedule: WhatsAppMonthlySchedule,
        *,
        mark_month: Optional[str] = None,
    ) -> Dict[str, Any]:
        raw_text = (schedule.custom_message or "").strip()
        if not raw_text and schedule.template:
            raw_text = schedule.template.body_template
        if not raw_text:
            return {"ok": False, "error": "Agendamento sem texto definido."}

        scope = schedule.owner_scope
        sent_count = 0
        skipped_reasons: List[str] = []

        if schedule.target_type == "group":
            body = cls.render_message_body(raw_text)
            res = cls.send_to_group(
                owner_scope=scope,
                group_name_or_jid=schedule.target_group_jid
                or schedule.target_group_name,
                message=body,
            )
            if res.get("ok"):
                sent_count = 1
            else:
                skipped_reasons.append(
                    str(res.get("error") or "Erro no envio para grupo")
                )
        elif schedule.target_type == "student":
            body = cls.render_message_body(raw_text)
            res = cls.send_to_student(
                owner_scope=scope,
                student_query=schedule.target_student_username,
                message=body,
            )
            if res.get("ok"):
                sent_count = 1
            else:
                skipped_reasons.append(
                    str(res.get("error") or "Erro no envio para aluno")
                )
        elif schedule.target_type == "all_active_students":
            qs = User.objects.filter(role="student")
            if scope == "programmer":
                qs = qs.filter(username__in=list(PROGRAMMER_ALLOWED_USERNAMES))
            for st in qs:
                first_name = (st.name or st.username).split()[0]
                body = cls.render_message_body(raw_text, {"aluno": first_name})
                res = cls.send_to_student(
                    owner_scope=scope,
                    student_query=st.username,
                    message=body,
                )
                if res.get("ok"):
                    sent_count += 1
                else:
                    skipped_reasons.append(f"{st.username}: {res.get('error')}")

        status_summary = f"Enviados: {sent_count}" + (
            f" | Ignorados/Erros: {len(skipped_reasons)}" if skipped_reasons else ""
        )
        schedule.last_run_at = timezone.now()
        schedule.last_run_status = status_summary[:400]
        if mark_month:
            schedule.last_run_month = mark_month
        schedule.save(
            update_fields=[
                "last_run_at",
                "last_run_status",
                "last_run_month",
                "updated_at",
            ]
        )

        return {
            "ok": sent_count > 0 or not skipped_reasons,
            "sent_count": sent_count,
            "skipped": skipped_reasons[:20],
            "status": status_summary,
        }

    @classmethod
    def run_due_monthly_schedules(
        cls, now_brt: Optional[datetime] = None
    ) -> Dict[str, Any]:
        now = now_brt or datetime.now(BRT_TZ)
        month_key = f"{now.year:04d}-{now.month:02d}"
        today = now.date()
        executed = 0
        results: List[Dict[str, Any]] = []

        qs = WhatsAppMonthlySchedule.objects.filter(is_active=True).select_related(
            "template"
        )
        for sched in qs:
            rec_type = (
                getattr(sched, "recurrence_type", None) or "monthly"
            ).strip().lower()
            hh, mm = _parse_hhmm(sched.send_time)
            if (now.hour, now.minute) < (hh, mm):
                continue

            if rec_type == "once":
                base_date = _parse_iso_date(getattr(sched, "scheduled_date", None))
                if not base_date:
                    eff_date, _ = compute_effective_send_date(
                        now.year,
                        now.month,
                        sched.day_of_month,
                        sched.move_weekend_to_next_business_day,
                    )
                else:
                    eff_date, _ = _shift_weekend_date(
                        base_date, sched.move_weekend_to_next_business_day
                    )
                if eff_date != today:
                    continue
                res = cls.execute_schedule(sched, mark_month=month_key)
                sched.is_active = False
                sched.save(update_fields=["is_active", "updated_at"])
                executed += 1
                results.append(
                    {"schedule": sched.name, "owner_scope": sched.owner_scope, **res}
                )
                continue

            # Verifica também o mês anterior caso o último dia (28/29/30/31) tenha caído
            # no fim de semana e rolado para segunda-feira (dia 1 ou 2 do mês atual).
            prev_year = now.year - 1 if now.month == 1 else now.year
            prev_month = 12 if now.month == 1 else now.month - 1
            matched_month_key: Optional[str] = None
            for cand_y, cand_m in ((prev_year, prev_month), (now.year, now.month)):
                cand_key = f"{cand_y:04d}-{cand_m:02d}"
                if sched.last_run_month == cand_key:
                    continue
                eff_date, _ = compute_effective_send_date(
                    cand_y,
                    cand_m,
                    sched.day_of_month,
                    sched.move_weekend_to_next_business_day,
                )
                if eff_date == today:
                    matched_month_key = cand_key
                    break
            if not matched_month_key:
                continue
            res = cls.execute_schedule(sched, mark_month=matched_month_key)
            executed += 1
            results.append(
                {"schedule": sched.name, "owner_scope": sched.owner_scope, **res}
            )

        return {"executed": executed, "month": month_key, "results": results}
