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


@dashboard_router.post("/waha/session/start", auth=auth_required)
def start_waha_session(request: HttpRequest):
    """
    Inicia uma sessão do WhatsApp no WAHA.
    """
    require_staff_user(request)
    from apps.notifications.services.waha_client import WahaService
    body = {}
    if request.body:
        try:
            body = json.loads(request.body.decode("utf-8"))
        except Exception:
            pass

    user = request.auth
    session_name = body.get("session") or (
        getattr(user, "username", "default") if user else "default"
    )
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
    Reinicia forçadamente uma sessão do WhatsApp no WAHA para gerar novo QR Code limpo.
    """
    require_staff_user(request)
    from apps.notifications.services.waha_client import WahaService
    body = {}
    if request.body:
        try:
            body = json.loads(request.body.decode("utf-8"))
        except Exception:
            pass

    user = request.auth
    session_name = body.get("session") or (
        getattr(user, "username", "default") if user else "default"
    )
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
    Para uma sessão do WhatsApp no WAHA.
    """
    require_staff_user(request)
    from apps.notifications.services.waha_client import WahaService
    body = {}
    if request.body:
        try:
            body = json.loads(request.body.decode("utf-8"))
        except Exception:
            pass

    user = request.auth
    session_name = body.get("session") or (
        getattr(user, "username", "default") if user else "default"
    )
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
    Obtém a imagem do QRCode para autenticação no WhatsApp sem cache (restrito a staff autenticado via Bearer).
    """
    from apps.notifications.services.waha_client import WahaService
    from django.http import HttpResponse
    from shared.url_safety import sanitize_safe_identifier

    user = require_staff_user(request)
    raw_session = session or getattr(user, "username", "default") or "default"
    session_name = sanitize_safe_identifier(raw_session, fallback="default")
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
    Dispara mensagem de teste para o WhatsApp do estudante via sessão @professor.
    """
    require_staff_user(request)
    return DashboardService.send_test_whatsapp_to_student(
        username, sender_user=request.auth
    )

