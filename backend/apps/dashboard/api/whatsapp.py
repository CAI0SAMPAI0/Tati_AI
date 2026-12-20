import json
import os
from typing import Any, Dict, List, Optional
from ninja import File, Form, UploadedFile
from ninja.errors import HttpError

from apps.authentication.models import User
from apps.authentication.security import auth_required
from ..permissions import (
    HttpRequest,
    require_programmer_user,
    require_staff_user,
    require_strict_programador_user,
)
from ..schemas import *  # noqa: F401,F403
from ..services import DashboardService
from .routers import dashboard_router


@dashboard_router.get("/waha/sessions", auth=auth_required)
def get_waha_sessions(request: HttpRequest):
    """
    Retorna as sessões ativas do WhatsApp no WAHA.
    """
    require_staff_user(request)
    from apps.notifications.services.waha_client import WahaService

    return WahaService.get_sessions()


def _resolve_session_for_user(user: Any, requested_session: Optional[str] = None) -> str:
    from apps.notifications.services.whatsapp_agent_service import (
        get_instance_name_for_scope,
        resolve_owner_scope,
    )

    scope = resolve_owner_scope(user)
    scoped_instance = get_instance_name_for_scope(scope)
    # No Sandbox Programador, força sempre a instância isolada do programador
    if scope == "programmer":
        return scoped_instance
    return (requested_session or "").strip() or scoped_instance


@dashboard_router.post("/waha/session/start", auth=auth_required)
def start_waha_session(request: HttpRequest):
    """
    Inicia uma sessão/instância do WhatsApp (Evolution API ou WAHA).
    """
    user = require_staff_user(request)
    from apps.notifications.services.waha_client import WahaService

    body = _parse_json_body(request)
    session_name = _resolve_session_for_user(user, body.get("session"))
    res = WahaService.start_session(session_name)
    try:
        from apps.notifications.realtime import notify_teacher
        notify_teacher("waha_session_updated", {"session": session_name, "action": "start"})
    except Exception:
        pass
    return res


@dashboard_router.post("/waha/session/restart", auth=auth_required)
def restart_waha_session(request: HttpRequest):
    """
    Reinicia uma sessão/instância do WhatsApp (Evolution API ou WAHA) para gerar novo QR Code.
    """
    user = require_staff_user(request)
    from apps.notifications.services.waha_client import WahaService

    body = _parse_json_body(request)
    session_name = _resolve_session_for_user(user, body.get("session"))
    res = WahaService.restart_session(session_name)
    try:
        from apps.notifications.realtime import notify_teacher
        notify_teacher("waha_session_updated", {"session": session_name, "action": "restart"})
    except Exception:
        pass
    return res


@dashboard_router.post("/waha/session/stop", auth=auth_required)
def stop_waha_session(request: HttpRequest):
    """
    Desconecta uma sessão/instância do WhatsApp (Evolution API ou WAHA).
    """
    user = require_staff_user(request)
    from apps.notifications.services.waha_client import WahaService

    body = _parse_json_body(request)
    session_name = _resolve_session_for_user(user, body.get("session"))
    res = WahaService.stop_session(session_name)
    try:
        from apps.notifications.realtime import notify_teacher
        notify_teacher("waha_session_updated", {"session": session_name, "action": "stop"})
    except Exception:
        pass
    return res


@dashboard_router.get("/waha/session/qr", auth=auth_required)
def get_waha_session_qr(request: HttpRequest, session: Optional[str] = None):
    """
    Obtém a imagem PNG do QR Code para autenticação no WhatsApp (Evolution API ou WAHA).
    """
    from apps.notifications.services.waha_client import WahaService
    from django.http import HttpResponse
    from shared.url_safety import sanitize_safe_identifier

    user = require_staff_user(request)
    raw_session = _resolve_session_for_user(user, session)
    session_name = sanitize_safe_identifier(raw_session, fallback="professor")
    qr_bytes = WahaService.get_qr_image(session_name)
    if qr_bytes:
        resp = HttpResponse(qr_bytes, content_type="image/png")
        resp["Cache-Control"] = "no-cache, no-store, must-revalidate, max-age=0"
        resp["Pragma"] = "no-cache"
        resp["Expires"] = "0"
        return resp
    return HttpResponse(b"", content_type="image/png", status=404)


@dashboard_router.get("/whatsapp/students", auth=auth_required)
def get_whatsapp_students(
    request: HttpRequest,
    search: Optional[str] = None,
    status: Optional[str] = None,
):
    """
    Lista estudantes com seus números de WhatsApp e status de notificações.
    """
    require_staff_user(request)
    return DashboardService.get_whatsapp_students(search=search, status_filter=status)


@dashboard_router.put("/whatsapp/students/{username}", auth=auth_required)
def update_student_whatsapp(
    request: HttpRequest, username: str, payload: StudentWhatsAppUpdateInput
):
    """
    Atualiza número de WhatsApp e preferência de notificações do estudante.
    """
    require_staff_user(request)
    return DashboardService.update_student(username, payload.dict())


@dashboard_router.post("/whatsapp/students/{username}/test", auth=auth_required)
def test_student_whatsapp(request: HttpRequest, username: str):
    """
    Dispara mensagem de teste para o WhatsApp do estudante respeitando isolamento Sandbox Programador.
    """
    user = require_staff_user(request)
    from apps.notifications.services.whatsapp_agent_service import (
        WhatsAppAgentService,
        resolve_owner_scope,
    )

    scope = resolve_owner_scope(user)
    if scope == "programmer":
        res = WhatsAppAgentService.send_to_student(
            owner_scope=scope,
            student_query=username,
            message="Olá! Teste rápido de conexão do Taty's English Class (Evolution API · Sandbox Dev). 📲✨",
        )
        if not res.get("ok"):
            raise HttpError(400, str(res.get("error") or "Falha ao enviar teste."))
        return res

    return DashboardService.send_test_whatsapp_to_student(
        username, sender_user=request.auth
    )


# ---------------------------------------------------------------------------
# Evolution API + Agente WhatsApp (Grupos Permitidos, Templates, Agendamentos Mensais)
# ---------------------------------------------------------------------------


def _parse_json_body(request: HttpRequest) -> Dict[str, Any]:
    if not request.body:
        return {}
    try:
        data = json.loads(request.body.decode("utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


@dashboard_router.get("/whatsapp/agent/config", auth=auth_required)
def get_whatsapp_agent_config(request: HttpRequest):
    """
    Retorna a configuração completa do WhatsApp do Agente para o escopo do usuário
    (Sandbox Programador isolado vs Produção Tatiana): instância, grupos, formatos e agendamentos mensais.
    """
    user = require_staff_user(request)
    from apps.notifications.services.whatsapp_agent_service import (
        WhatsAppAgentService,
        resolve_owner_scope,
    )

    scope = resolve_owner_scope(user)
    return {
        "ok": True,
        "scope": WhatsAppAgentService.get_scope_info(user),
        "groups": WhatsAppAgentService.list_groups(scope),
        "templates": WhatsAppAgentService.list_templates(scope),
        "schedules": WhatsAppAgentService.list_schedules(scope),
    }


@dashboard_router.post("/whatsapp/agent/groups/sync", auth=auth_required)
def sync_whatsapp_agent_groups(request: HttpRequest):
    """Sincroniza grupos da instância conectada na Evolution API."""
    user = require_staff_user(request)
    from apps.notifications.services.whatsapp_agent_service import (
        WhatsAppAgentService,
        resolve_owner_scope,
    )

    scope = resolve_owner_scope(user)
    return WhatsAppAgentService.sync_groups_from_evolution(scope)


@dashboard_router.put("/whatsapp/agent/groups/{group_id}", auth=auth_required)
def update_whatsapp_agent_group(request: HttpRequest, group_id: str):
    """Autoriza/revoga permissão de envio do agente em um grupo e define apelido amigável."""
    user = require_staff_user(request)
    body = _parse_json_body(request)
    from apps.notifications.services.whatsapp_agent_service import (
        WhatsAppAgentService,
        resolve_owner_scope,
    )

    scope = resolve_owner_scope(user)
    res = WhatsAppAgentService.update_group(
        owner_scope=scope,
        group_id=group_id,
        is_allowed=body.get("is_allowed"),
        alias=body.get("alias"),
        notes=body.get("notes"),
    )
    if not res.get("ok"):
        raise HttpError(400, str(res.get("error") or "Erro ao atualizar grupo."))
    return res


@dashboard_router.post("/whatsapp/agent/groups/{group_id}/test", auth=auth_required)
def test_whatsapp_agent_group(request: HttpRequest, group_id: str):
    """Envia mensagem de teste (opcionalmente com card de atividade) para um grupo autorizado."""
    user = require_staff_user(request)
    body = _parse_json_body(request)
    from apps.dashboard.models import WhatsAppAllowedGroup
    from apps.notifications.services.whatsapp_agent_service import (
        WhatsAppAgentService,
        resolve_owner_scope,
    )

    scope = resolve_owner_scope(user)
    grp = WhatsAppAllowedGroup.objects.filter(id=group_id, owner_scope=scope).first()
    if not grp:
        raise HttpError(404, "Grupo não encontrado.")
    if not grp.is_allowed:
        raise HttpError(400, "Habilite a permissão deste grupo antes de enviar testes.")

    msg = str(body.get("message") or "").strip() or (
        f"Olá! Mensagem de teste enviada pelo Taty's Agent para o grupo *{grp.alias or grp.group_name}*. 🚀"
    )
    res = WhatsAppAgentService.send_to_group(
        owner_scope=scope,
        group_name_or_jid=grp.group_jid,
        message=msg,
        attach_activity_card=bool(body.get("attach_activity_card", False)),
        activity_type=str(body.get("activity_type") or "games"),
        activity_title=str(body.get("activity_title") or ""),
    )
    if not res.get("ok"):
        raise HttpError(400, str(res.get("error") or "Falha no envio para o grupo."))
    return res


@dashboard_router.post("/whatsapp/agent/templates", auth=auth_required)
def upsert_whatsapp_agent_template(request: HttpRequest):
    user = require_staff_user(request)
    body = _parse_json_body(request)
    from apps.notifications.services.whatsapp_agent_service import (
        WhatsAppAgentService,
        resolve_owner_scope,
    )

    scope = resolve_owner_scope(user)
    res = WhatsAppAgentService.upsert_template(owner_scope=scope, data=body)
    if not res.get("ok"):
        raise HttpError(400, str(res.get("error") or "Erro ao salvar formato."))
    return res


@dashboard_router.delete("/whatsapp/agent/templates/{template_id}", auth=auth_required)
def delete_whatsapp_agent_template(request: HttpRequest, template_id: str):
    user = require_staff_user(request)
    from apps.notifications.services.whatsapp_agent_service import (
        WhatsAppAgentService,
        resolve_owner_scope,
    )

    scope = resolve_owner_scope(user)
    res = WhatsAppAgentService.delete_template(owner_scope=scope, template_id=template_id)
    if not res.get("ok"):
        raise HttpError(404, str(res.get("error") or "Formato não encontrado."))
    return res


@dashboard_router.post("/whatsapp/agent/schedules", auth=auth_required)
def upsert_whatsapp_agent_schedule(request: HttpRequest):
    user = require_staff_user(request)
    body = _parse_json_body(request)
    from apps.notifications.services.whatsapp_agent_service import (
        WhatsAppAgentService,
        resolve_owner_scope,
    )

    scope = resolve_owner_scope(user)
    res = WhatsAppAgentService.upsert_schedule(owner_scope=scope, data=body)
    if not res.get("ok"):
        raise HttpError(400, str(res.get("error") or "Erro ao salvar agendamento."))
    return res


@dashboard_router.delete("/whatsapp/agent/schedules/{schedule_id}", auth=auth_required)
def delete_whatsapp_agent_schedule(request: HttpRequest, schedule_id: str):
    user = require_staff_user(request)
    from apps.notifications.services.whatsapp_agent_service import (
        WhatsAppAgentService,
        resolve_owner_scope,
    )

    scope = resolve_owner_scope(user)
    res = WhatsAppAgentService.delete_schedule(owner_scope=scope, schedule_id=schedule_id)
    if not res.get("ok"):
        raise HttpError(404, str(res.get("error") or "Agendamento não encontrado."))
    return res


@dashboard_router.post("/whatsapp/agent/schedules/{schedule_id}/run", auth=auth_required)
def run_whatsapp_agent_schedule_now(request: HttpRequest, schedule_id: str):
    user = require_staff_user(request)
    from apps.dashboard.models import WhatsAppMonthlySchedule
    from apps.notifications.services.whatsapp_agent_service import (
        WhatsAppAgentService,
        resolve_owner_scope,
    )

    scope = resolve_owner_scope(user)
    sched = (
        WhatsAppMonthlySchedule.objects.filter(id=schedule_id, owner_scope=scope)
        .select_related("template")
        .first()
    )
    if not sched:
        raise HttpError(404, "Agendamento não encontrado.")
    res = WhatsAppAgentService.execute_schedule(sched, mark_month=None)
    if not res.get("ok"):
        raise HttpError(400, str(res.get("error") or res.get("status") or "Erro ao executar agendamento."))
    return {**res, "schedules": WhatsAppAgentService.list_schedules(scope)}


@dashboard_router.post("/whatsapp/agent/send-test", auth=auth_required)
def send_whatsapp_agent_test(request: HttpRequest):
    """
    Endpoint rápido para testar envio (texto + print/card visual opcional) respeitando
    os guardrails do Sandbox Programador (caio.sampaio, 24 99913-9693 ou grupos permitidos).
    """
    user = require_staff_user(request)
    body = _parse_json_body(request)
    from apps.notifications.services.whatsapp_agent_service import (
        WhatsAppAgentService,
        resolve_owner_scope,
    )

    scope = resolve_owner_scope(user)
    target_type = str(body.get("target_type") or "phone").strip().lower()
    message = str(body.get("message") or "").strip()
    image_b64 = str(body.get("file_base64") or body.get("image_base64") or "").strip()
    file_name = str(body.get("file_filename") or body.get("image_filename") or "").strip()
    file_mime = str(body.get("file_mimetype") or "").strip()
    attach_card = bool(body.get("attach_activity_card", False))
    activity_type = str(body.get("activity_type") or "games")
    activity_title = str(body.get("activity_title") or "")

    if target_type == "group":
        res = WhatsAppAgentService.send_to_group(
            owner_scope=scope,
            group_name_or_jid=str(body.get("group") or ""),
            message=message,
            image_base64=image_b64,
            file_name=file_name,
            file_mimetype=file_mime,
            attach_activity_card=attach_card,
            activity_type=activity_type,
            activity_title=activity_title,
        )
    elif target_type == "student":
        res = WhatsAppAgentService.send_to_student(
            owner_scope=scope,
            student_query=str(body.get("student") or ""),
            message=message,
            image_base64=image_b64,
            file_name=file_name,
            file_mimetype=file_mime,
            attach_activity_card=attach_card,
            activity_type=activity_type,
            activity_title=activity_title,
        )
    else:
        res = WhatsAppAgentService.send_direct_phone(
            owner_scope=scope,
            phone=str(body.get("phone") or "5524999139693"),
            message=message or "Teste de WhatsApp via Evolution API — Taty's English Class! 💜",
            image_base64=image_b64,
            file_name=file_name,
            file_mimetype=file_mime,
            attach_activity_card=attach_card,
            activity_type=activity_type,
            activity_title=activity_title,
        )
    if not res.get("ok"):
        raise HttpError(400, str(res.get("error") or "Falha ao enviar teste."))
    return res

