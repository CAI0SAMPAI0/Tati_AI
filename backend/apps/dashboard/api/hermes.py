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


@dashboard_router.get("/config/hermes/status", auth=auth_required)
def get_config_hermes_status(request: HttpRequest, refresh: bool = False):
    """
    Returns live Hermes Agent status, active profile, sessions, commands, and scheduled jobs
    for the authenticated staff user's isolated profile (cached 45s unless refresh=true).
    """
    staff = require_staff_user(request)
    from shared.hermes_service import HermesAgentService

    return HermesAgentService.get_status(staff, force_refresh=bool(refresh))


@dashboard_router.get("/config/hermes/commands", auth=auth_required)
def list_config_hermes_commands(request: HttpRequest):
    """Returns Telegram-style slash commands available in Hermes Manager chat."""
    require_staff_user(request)
    from shared.hermes_service import HermesAgentService

    return {"commands": HermesAgentService.get_slash_commands()}


@dashboard_router.get("/config/hermes/sessions", auth=auth_required)
def list_config_hermes_sessions(request: HttpRequest, refresh: bool = False):
    """Lists recent Hermes sessions for the authenticated user's profile."""
    staff = require_staff_user(request)
    from shared.hermes_service import HermesAgentService

    st = HermesAgentService.get_status(staff, force_refresh=bool(refresh))
    return {"ok": True, "sessions": st.get("sessions") or [], "gateway_online": bool(st.get("gateway_online"))}


@dashboard_router.post("/config/hermes/sessions", auth=auth_required)
def create_config_hermes_session(request: HttpRequest, payload: Optional[HermesSessionCreateInput] = None):
    """Starts a new clean Hermes session."""
    staff = require_staff_user(request)
    from shared.hermes_service import HermesAgentService

    title = payload.title if payload and payload.title else ""
    return HermesAgentService.create_session(staff, title=title)


@dashboard_router.get("/config/hermes/sessions/{session_id}", auth=auth_required)
def get_config_hermes_session_detail(request: HttpRequest, session_id: str):
    """Fetches full message transcript for a persisted Hermes session so the user can enter & continue it."""
    staff = require_staff_user(request)
    from shared.hermes_service import HermesAgentService

    try:
        return HermesAgentService.get_session_detail(staff, session_id)
    except ValueError as e:
        raise HttpError(400, str(e))


@dashboard_router.delete("/config/hermes/sessions/{session_id}", auth=auth_required)
def delete_config_hermes_session(request: HttpRequest, session_id: str):
    """Deletes a persisted Hermes session."""
    staff = require_staff_user(request)
    from shared.hermes_service import HermesAgentService

    try:
        return HermesAgentService.delete_session(staff, session_id)
    except ValueError as e:
        raise HttpError(400, str(e))


@dashboard_router.post("/config/hermes/sync", auth=auth_required)
def sync_config_hermes(request: HttpRequest):
    """
    Syncs the authenticated staff user's saved Notion pages, AI provider/model,
    API key, Telegram settings, and Tati_AI Telegram Bridge skill into Hermes.
    """
    staff = require_staff_user(request)
    from shared.hermes_service import HermesAgentService

    res = HermesAgentService.sync_profile_to_hermes(staff)
    try:
        from apps.notifications.realtime.websocket import notify_user

        notify_user(staff.username, "dashboard_updated", {"section": "config", "action": "hermes_synced"})
    except Exception:
        pass
    return res


@dashboard_router.post("/config/hermes/tool-bridge", auth=None)
def hermes_telegram_tool_bridge(request: HttpRequest):
    """
    Authenticated internal tool bridge called by Hermes Agent from Telegram (via tati_bridge.py skill)
    so Telegram conversations can directly list, inspect, create, edit Tati_AI flashcard decks,
    regenerate Colab GPU SDXL images, create Learning Trails/Simulations, and read selected Notion pages
    using the exact same per-account isolation & guardrails as Dashboard Chat.
    """
    import hmac
    from shared.hermes_service import HermesAgentService
    from shared.hermes_tati_tools import HermesTatiToolExecutor
    from shared.integrations_service import StaffIntegrationsService

    expected_key = HermesAgentService._get_api_key()
    if not expected_key:
        raise HttpError(503, "HERMES_API_KEY is not configured on the server.")

    auth_hdr = (request.headers.get("Authorization") or "").strip()
    provided_key = ""
    if auth_hdr.lower().startswith("bearer "):
        provided_key = auth_hdr[7:].strip()
    if not provided_key:
        provided_key = (request.headers.get("X-Hermes-Key") or "").strip()

    if not provided_key or not hmac.compare_digest(provided_key, expected_key):
        raise HttpError(401, "Invalid Hermes bridge API key.")

    try:
        raw_body = json.loads((request.body or b"{}").decode("utf-8"))
        action_obj = dict(raw_body) if isinstance(raw_body, dict) else {}
    except Exception:
        raise HttpError(400, "Invalid JSON payload.")
    profile_req = str(action_obj.pop("profile", "") or request.headers.get("X-Hermes-Profile") or "programador").strip().lower()

    # Resolve isolated staff account matching requested profile
    staff_user = None
    candidates = list(User.objects.filter(role__in=["programador", "professor", "teacher", "admin"]))
    for u in candidates:
        try:
            if HermesAgentService._resolve_profile_name(u) == profile_req:
                staff_user = u
                break
        except Exception:
            continue
    if not staff_user:
        if profile_req in ("professor", "teacher"):
            staff_user = User.objects.filter(role__in=["professor", "teacher"]).order_by("username").first()
        else:
            staff_user = (
                User.objects.filter(role__in=["programador", "admin"]).order_by("username").first()
                or User.objects.filter(role__in=["professor", "teacher"]).order_by("username").first()
            )
    if not staff_user:
        raise HttpError(404, f"No Tati_AI staff account found for profile '{profile_req}'.")

    cfg = StaffIntegrationsService.get_public_config(staff_user)
    notion_cfg = cfg.get("notion") or {}
    notion_token = StaffIntegrationsService.get_decrypted_secret(staff_user, "notion_api_key")
    live_items = []
    if notion_token and str(action_obj.get("action") or "").lower().startswith("notion_"):
        try:
            from shared.notion_client import NotionClient

            all_items = NotionClient.list_all_accessible_items(
                token=notion_token, max_items=200, cache_key_user=staff_user.username
            )
            sel_ids = StaffIntegrationsService.get_selected_notion_page_ids(notion_cfg)
            live_items = (
                NotionClient.filter_items_by_selected_roots(all_items, sel_ids)
                if sel_ids
                else all_items
            )
        except Exception:
            live_items = []

    res = HermesTatiToolExecutor.execute(
        user=staff_user,
        action_obj=action_obj,
        notion_token=notion_token,
        notion_cfg=notion_cfg,
        live_items=live_items,
    )
    res["profile"] = HermesAgentService._resolve_profile_name(staff_user)
    return res


@dashboard_router.post("/config/hermes/mcp", auth=None)
def hermes_mcp_jsonrpc_server(request: HttpRequest):
    """
    Native Streamable HTTP JSON-RPC 2.0 MCP Server exposing all Tati_AI & scoped Notion tools
    to NousResearch Hermes Agent, Instinct / Open-Instinct, Claude Desktop, Cursor, or any MCP client.
    Authenticated via Bearer HERMES_API_KEY + X-Hermes-Profile header.
    """
    import hmac
    from shared.hermes_mcp_server import TatiMcpJsonRpcHandler
    from shared.hermes_service import HermesAgentService
    from shared.integrations_service import StaffIntegrationsService

    expected_key = HermesAgentService._get_api_key()
    if not expected_key:
        raise HttpError(503, "HERMES_API_KEY is not configured on the server.")

    auth_hdr = (request.headers.get("Authorization") or "").strip()
    provided_key = auth_hdr[7:].strip() if auth_hdr.lower().startswith("bearer ") else ""
    if not provided_key:
        provided_key = (request.headers.get("X-Hermes-Key") or "").strip()
    if not provided_key or not hmac.compare_digest(provided_key, expected_key):
        raise HttpError(401, "Invalid MCP Bearer API key.")

    try:
        rpc_body = json.loads((request.body or b"{}").decode("utf-8"))
        if not isinstance(rpc_body, dict):
            raise ValueError("JSON-RPC body must be an object.")
    except Exception:
        raise HttpError(400, "Invalid JSON-RPC payload.")

    profile_req = str(
        request.headers.get("X-Hermes-Profile")
        or request.GET.get("profile")
        or "programador"
    ).strip().lower()

    staff_user = None
    candidates = list(User.objects.filter(role__in=["programador", "professor", "teacher", "admin"]))
    for u in candidates:
        try:
            if HermesAgentService._resolve_profile_name(u) == profile_req:
                staff_user = u
                break
        except Exception:
            continue
    if not staff_user:
        if profile_req in ("professor", "teacher"):
            staff_user = User.objects.filter(role__in=["professor", "teacher"]).order_by("username").first()
        else:
            staff_user = (
                User.objects.filter(role__in=["programador", "admin"]).order_by("username").first()
                or User.objects.filter(role__in=["professor", "teacher"]).order_by("username").first()
            )
    if not staff_user:
        raise HttpError(404, f"No Tati_AI staff account found for profile '{profile_req}'.")

    cfg = StaffIntegrationsService.get_public_config(staff_user)
    notion_cfg = cfg.get("notion") or {}
    notion_token = StaffIntegrationsService.get_decrypted_secret(staff_user, "notion_api_key")
    live_items = []
    tool_called = str(((rpc_body.get("params") or {}) if isinstance(rpc_body.get("params"), dict) else {}).get("name") or "").lower()
    if notion_token and tool_called.startswith("notion_"):
        try:
            from shared.notion_client import NotionClient

            all_items = NotionClient.list_all_accessible_items(
                token=notion_token, max_items=200, cache_key_user=staff_user.username
            )
            sel_ids = StaffIntegrationsService.get_selected_notion_page_ids(notion_cfg)
            live_items = (
                NotionClient.filter_items_by_selected_roots(all_items, sel_ids)
                if sel_ids
                else all_items
            )
        except Exception:
            live_items = []

    return TatiMcpJsonRpcHandler.handle_rpc(
        user=staff_user,
        rpc_body=rpc_body,
        notion_token=notion_token,
        notion_cfg=notion_cfg,
        live_items=live_items,
    )


@dashboard_router.get("/config/hermes/mcp/info", auth=auth_required)
def get_hermes_mcp_connection_info(request: HttpRequest):
    """
    Returns Tati_AI's MCP server endpoint, available tools list, and ready-to-paste JSON snippet
    (including any custom MCP servers assigned to Instinct/Hermes) for connecting Instinct, Hermes, Claude, or Cursor.
    """
    staff = require_staff_user(request)
    from shared.hermes_mcp_server import TATI_MCP_TOOLS
    from shared.hermes_service import HermesAgentService
    from shared.integrations_service import StaffIntegrationsService

    profile = HermesAgentService._resolve_profile_name(staff)
    cfg = StaffIntegrationsService.get_public_config(staff)
    h_cfg = cfg.get("hermes") or {}
    api_url = (os.getenv("API_URL") or request.build_absolute_uri("/").rstrip("/")).rstrip("/")
    mcp_url = f"{api_url}/dashboard/config/hermes/mcp"

    mcp_servers_json: Dict[str, Any] = {
        "tati-ai": {
            "url": mcp_url,
            "headers": {
                "Authorization": "Bearer <YOUR_HERMES_API_KEY>",
                "X-Hermes-Profile": profile,
            },
        }
    }
    for srv in (h_cfg.get("mcp_servers") or []):
        if not isinstance(srv, dict) or not srv.get("enabled", True):
            continue
        if srv.get("transport") in ("http", "sse") and srv.get("url"):
            entry: Dict[str, Any] = {"url": srv["url"]}
            if srv.get("headers"):
                entry["headers"] = srv["headers"]
            mcp_servers_json[srv["name"]] = entry
        elif srv.get("transport") == "stdio" and srv.get("command"):
            entry = {"command": srv["command"], "args": srv.get("args") or []}
            if srv.get("env"):
                entry["env"] = srv["env"]
            mcp_servers_json[srv["name"]] = entry

    return {
        "ok": True,
        "profile": profile,
        "mcp_url": mcp_url,
        "tools_count": len(TATI_MCP_TOOLS),
        "tool_names": [t["name"] for t in TATI_MCP_TOOLS],
        "plugins_count": len([p for p in (h_cfg.get("plugins") or []) if p.get("enabled", True)]),
        "skills_count": 5 + len([s for s in (h_cfg.get("custom_skills") or []) if s.get("enabled", True)]),
        "client_config_example": {"mcpServers": mcp_servers_json},
    }


@dashboard_router.post("/config/hermes/instinct/test", auth=auth_required)
def test_config_instinct_connection(request: HttpRequest, payload: Optional[HermesInstinctTestInput] = None):
    """Tests live connectivity from Tati_AI / Hermes to the user's configured Instinct external agent."""
    staff = require_staff_user(request)
    from shared.hermes_extended_tools import HermesExtendedToolExecutor

    return HermesExtendedToolExecutor.test_instinct_connection(
        staff,
        override_url=payload.api_url if payload else None,
        override_key=payload.api_key if payload else None,
        override_protocol=payload.protocol if payload else None,
    )


@dashboard_router.post("/config/hermes/chat", auth=auth_required)
def chat_with_hermes(request: HttpRequest, payload: HermesChatInput):
    """
    Sends a direct command/message (including Telegram-style /commands) from the Dashboard
    to the authenticated user's Hermes Agent profile, optionally continuing a selected session_id.
    """
    staff = require_staff_user(request)
    from shared.hermes_service import HermesAgentService

    try:
        return HermesAgentService.send_chat_message(
            staff,
            payload.message,
            session_id=payload.session_id,
        )
    except ValueError as e:
        raise HttpError(400, str(e))


@dashboard_router.post("/config/hermes/chat/async", auth=auth_required)
def chat_with_hermes_async(request: HttpRequest, payload: HermesChatInput):
    """
    Queues a Taty's Agent command/prompt to run in the background so Teacher Tatiana or Programmer
    can close the floating pop-up or keep working elsewhere; pushes an in-app notification + SSE event when finished.
    """
    staff = require_staff_user(request)
    from shared.hermes_service import HermesAgentService

    message_text = payload.message.strip()
    display_message = message_text
    raw_upload_b64 = (payload.file_base64 or payload.image_base64 or "").strip()
    orig_upload_name = (payload.file_filename or payload.image_filename or "").strip()
    if raw_upload_b64:
        try:
            import base64
            import re as _re
            import uuid as _uuid
            from pathlib import Path
            from django.conf import settings as _dj_settings

            allowed_exts = {
                ".png", ".jpg", ".jpeg", ".webp", ".gif",
                ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",
                ".txt", ".csv", ".zip", ".mp3", ".ogg", ".wav", ".m4a",
            }
            header_mime = (payload.file_mimetype or "").strip().lower()
            raw_b64 = raw_upload_b64
            if raw_b64.lower().startswith("data:") and "," in raw_b64:
                header, raw_b64 = raw_b64.split(",", 1)
                if not header_mime and ";" in header:
                    header_mime = header.split(":", 1)[1].split(";", 1)[0].strip().lower()

            ext = Path(orig_upload_name).suffix.lower() if orig_upload_name else ""
            if ext not in allowed_exts:
                if "pdf" in header_mime:
                    ext = ".pdf"
                elif "wordprocessingml" in header_mime:
                    ext = ".docx"
                elif "msword" in header_mime:
                    ext = ".doc"
                elif "spreadsheetml" in header_mime:
                    ext = ".xlsx"
                elif "presentationml" in header_mime:
                    ext = ".pptx"
                elif "jpeg" in header_mime or "jpg" in header_mime:
                    ext = ".jpg"
                elif "webp" in header_mime:
                    ext = ".webp"
                elif "audio/mpeg" in header_mime:
                    ext = ".mp3"
                elif "audio/ogg" in header_mime:
                    ext = ".ogg"
                elif "text/plain" in header_mime:
                    ext = ".txt"
                else:
                    ext = ".png"

            file_bytes = base64.b64decode(raw_b64)
            if len(file_bytes) > 15 * 1024 * 1024:
                raise HttpError(400, "Arquivo anexado excede o limite de 15 MB.")
            if len(file_bytes) >= 16:
                uploads_dir = Path(str(getattr(_dj_settings, "MEDIA_ROOT", "") or "/app/media")) / "agent_uploads"
                uploads_dir.mkdir(parents=True, exist_ok=True)
                clean_orig = _re.sub(r"[^A-Za-z0-9._ -]+", "_", Path(orig_upload_name or f"anexo{ext}").name).strip("._ ")
                if not clean_orig:
                    clean_orig = f"anexo{ext}"
                if not clean_orig.lower().endswith(ext):
                    clean_orig = f"{clean_orig}{ext}"
                fname = f"chat_{_uuid.uuid4().hex[:10]}_{clean_orig[:60]}"
                (uploads_dir / fname).write_bytes(file_bytes)
                mtype = "image" if ext in (".png", ".jpg", ".jpeg", ".webp", ".gif") else (
                    "audio" if ext in (".mp3", ".ogg", ".wav", ".m4a") else "document"
                )
                badge = f"🖼️ [{clean_orig}]" if mtype == "image" else f"📎 [{clean_orig}]"
                display_message = f"{badge} {message_text}".strip()
                message_text = (
                    f"{message_text}\n\n"
                    f"[Arquivo anexado pelo usuário: file_path=\"{fname}\", file_name=\"{clean_orig}\", mediatype=\"{mtype}\". "
                    f"Use tati_read_uploaded_file(file_path=\"{fname}\") se precisar ler o texto do arquivo, "
                    f"tati_generate_pdf_document(...) se o usuário pedir para gerar/editar um PDF unificado, "
                    f"e tati_send_whatsapp_message(file_path=..., file_name=...) para enviar no WhatsApp.]"
                )
        except HttpError:
            raise
        except Exception as img_exc:
            raise HttpError(400, f"Não foi possível processar o arquivo anexado: {img_exc}")

    try:
        return HermesAgentService.enqueue_background_chat(
            staff,
            message_text,
            display_message=display_message,
            session_id=payload.session_id,
            source="floating_widget",
        )
    except ValueError as e:
        raise HttpError(400, str(e))


@dashboard_router.get("/config/hermes/jobs", auth=auth_required)
def list_hermes_background_jobs(request: HttpRequest, limit: int = 15):
    """Returns active/recent background Taty's Agent tasks AND fresh persisted chat history."""
    staff = require_staff_user(request)
    from shared.hermes_service import HermesAgentService
    from shared.integrations_service import StaffIntegrationsService

    staff.refresh_from_db(fields=["profile"])
    return {
        "ok": True,
        "jobs": HermesAgentService.list_background_jobs(staff, limit=limit),
        "history": StaffIntegrationsService.get_hermes_chat_history(staff),
    }


@dashboard_router.get("/config/hermes/jobs/{job_id}", auth=auth_required)
def get_hermes_background_job(request: HttpRequest, job_id: str):
    """Returns live status and full result of a specific background Taty's Agent job."""
    staff = require_staff_user(request)
    from shared.hermes_service import HermesAgentService

    job = HermesAgentService.get_background_job(staff, job_id)
    if not job:
        raise HttpError(404, "Tarefa não encontrada.")
    return {"ok": True, "job": job}


@dashboard_router.get("/config/hermes/cefr-review/status", auth=auth_required)
def get_hermes_cefr_review_status(request: HttpRequest):
    """Returns live status & recent autonomous 24h CEFR Materials review runs."""
    require_staff_user(request)
    from shared.hermes_autonomous_reviewer import HermesAutonomousCEFRReviewer

    return HermesAutonomousCEFRReviewer.get_status_summary(limit=8)


@dashboard_router.post("/config/hermes/cefr-review/run", auth=auth_required)
def trigger_hermes_cefr_review_now(request: HttpRequest):
    """Triggers an on-demand autonomous CEFR Materials quality review in the background."""
    staff = require_staff_user(request)
    import threading
    from django.db import close_old_connections
    from shared.hermes_autonomous_reviewer import HermesAutonomousCEFRReviewer

    def _run():
        close_old_connections()
        try:
            HermesAutonomousCEFRReviewer.review_recent_cefr_materials(
                trigger=f"manual:{staff.username}",
                max_groups=6,
                max_simulations=6,
            )
        finally:
            close_old_connections()

    threading.Thread(target=_run, name="hermes-cefr-review-manual", daemon=True).start()
    return {
        "ok": True,
        "status": "running",
        "message": "Revisão autônoma de CEFR Materials iniciada em segundo plano! Você será notificada se houver melhorias aplicadas.",
    }


@dashboard_router.delete("/config/hermes/chat", auth=auth_required)
def clear_hermes_chat(request: HttpRequest):
    """
    Clears the saved Dashboard Hermes chat transcript for the authenticated user.
    """
    staff = require_staff_user(request)
    from shared.integrations_service import StaffIntegrationsService

    return {"ok": True, "history": StaffIntegrationsService.clear_hermes_chat_history(staff)}


@dashboard_router.get("/config/hermes/monthly-report", auth=auth_required)
def get_hermes_monthly_report(
    request: HttpRequest,
    month: Optional[str] = None,
    levels: Optional[str] = None,
    inactivity_days: Optional[int] = None,
):
    """
    Generates Teacher Tatiana's Monthly Report directly for the Agente de Trilhas dashboard:
    who advanced, who got stuck (and in what), and who disappeared.
    """
    staff = require_staff_user(request)
    from shared.integrations_service import StaffIntegrationsService
    from shared.trail_agent_service import TrailAgentService

    cfg = StaffIntegrationsService.get_public_config(staff)
    ta = (cfg.get("hermes") or {}).get("trail_agent") or {}
    default_days = int((ta.get("trail_rules") or {}).get("inactivity_days_threshold") or 5)
    lvl_list = [x.strip().upper() for x in (levels or "").split(",") if x.strip()] or None

    return TrailAgentService.generate_monthly_teacher_report(
        month=month,
        levels=lvl_list,
        inactivity_days=int(inactivity_days or default_days),
    )


@dashboard_router.get("/config/hermes/sandbox/scenarios", auth=auth_required)
def list_hermes_sandbox_scenarios(request: HttpRequest):
    """Returns curated real-world test scenarios for the 5th pillar (Testes e Ajustes)."""
    require_staff_user(request)
    from shared.trail_agent_service import TrailAgentService

    return {"ok": True, "scenarios": TrailAgentService.get_sandbox_scenarios()}


@dashboard_router.get("/config/hermes/api-docs", auth=auth_required)
def get_hermes_agent_api_docs(request: HttpRequest):
    """
    Returns clean REST (/agent/*) + MCP (/dashboard/config/hermes/mcp) connection metadata
    for developers connecting Hermes VPS or external automations to Tati_AI.
    """
    staff = require_staff_user(request)
    from shared.hermes_mcp_server import TATI_MCP_TOOLS
    from shared.hermes_service import HermesAgentService

    profile = HermesAgentService._resolve_profile_name(staff)
    api_url = (os.getenv("API_URL") or request.build_absolute_uri("/").rstrip("/")).rstrip("/")
    api_key_configured = bool(HermesAgentService._get_api_key())

    return {
        "ok": True,
        "profile": profile,
        "api_key_configured": api_key_configured,
        "rest_base_url": f"{api_url}/agent",
        "mcp_url": f"{api_url}/dashboard/config/hermes/mcp",
        "tools_count": len(TATI_MCP_TOOLS),
        "auth_headers": {
            "Authorization": "Bearer <HERMES_API_KEY>",
            "X-Hermes-Profile": profile,
        },
        "endpoints": [
            {"method": "GET", "path": "/agent/health", "summary": "Status da API e regras ativas do Agente"},
            {"method": "GET", "path": "/agent/config", "summary": "Lê objetivo, tom, fontes, limites e refinamentos"},
            {"method": "GET", "path": "/agent/students", "summary": "Lista alunos (aceita ?level=A1&inactive_days=5)"},
            {"method": "GET", "path": "/agent/students/{username}", "summary": "Raio-X 360° do aluno, trilha e avaliações (sem financeiro)"},
            {"method": "GET", "path": "/agent/students/{username}/next-activity", "summary": "Próxima etapa da trilha + atividades recomendadas do app"},
            {"method": "GET", "path": "/agent/students/{username}/trail", "summary": "Lê a trilha atual e progresso do aluno"},
            {"method": "POST", "path": "/agent/students/{username}/trail", "summary": "Cria ou ajusta trilha preservando progresso"},
            {"method": "GET", "path": "/agent/activities", "summary": "Busca atividades reais (exercícios, jogos, notícias, simulações, CEFR)"},
            {"method": "GET", "path": "/agent/evaluations", "summary": "Lista avaliações mensais registradas"},
            {"method": "POST", "path": "/agent/evaluations", "summary": "Grava avaliação mensal + feedback + ajuste de trilha (sem mudar nível)"},
            {"method": "GET", "path": "/agent/reports/monthly", "summary": "Relatório mensal pra Taty (quem avançou, travou e sumiu)"},
            {"method": "POST", "path": "/agent/students/{username}/encourage", "summary": "Envia incentivo in-app para aluno inativo"},
        ],
    }


# ==============================================================================
# PHASE 2: INBOX DE APROVAÇÕES, CO-CRIAÇÃO DE TRILHAS, PÓS-AULA 30s, BRIEFING & OBJETIVOS
# ==============================================================================


@dashboard_router.get("/config/agent/approvals", auth=auth_required)
def list_agent_approvals(
    request: HttpRequest,
    status: Optional[str] = None,
    item_type: Optional[str] = None,
    student_username: Optional[str] = None,
    limit: int = 50,
):
    staff = require_staff_user(request)
    from shared.agent_phase2_service import AgentApprovalInboxService

    return AgentApprovalInboxService.list_items(
        staff,
        status=status,
        item_type=item_type,
        student_username=student_username,
        limit=limit,
    )


@dashboard_router.post("/config/agent/approvals", auth=auth_required)
def create_agent_approval_item(request: HttpRequest, payload: ApprovalItemCreateInput):
    staff = require_staff_user(request)
    from shared.agent_phase2_service import AgentApprovalInboxService

    return AgentApprovalInboxService.queue_item(
        staff,
        item_type=payload.item_type,
        title=payload.title,
        summary=payload.summary or "",
        student_username=payload.student_username or "",
        payload=payload.payload or {},
        dashboard_url=payload.dashboard_url or "",
        created_by_source=payload.created_by_source or "manual",
    )


@dashboard_router.put("/config/agent/approvals/{item_id}", auth=auth_required)
def update_agent_approval_item(request: HttpRequest, item_id: str, payload: ApprovalItemUpdateInput):
    staff = require_staff_user(request)
    from shared.agent_phase2_service import AgentApprovalInboxService

    try:
        return AgentApprovalInboxService.update_item(
            staff,
            item_id,
            title=payload.title,
            summary=payload.summary,
            payload=payload.payload,
        )
    except LookupError as exc:
        raise HttpError(404, str(exc))


@dashboard_router.post("/config/agent/approvals/{item_id}/approve", auth=auth_required)
def approve_agent_approval_item(
    request: HttpRequest,
    item_id: str,
    payload: Optional[ApprovalActionInput] = None,
):
    staff = require_staff_user(request)
    from shared.agent_phase2_service import AgentApprovalInboxService

    try:
        return AgentApprovalInboxService.approve_item(
            staff,
            item_id,
            overrides=payload.overrides if payload else None,
        )
    except LookupError as exc:
        raise HttpError(404, str(exc))


@dashboard_router.post("/config/agent/approvals/{item_id}/reject", auth=auth_required)
def reject_agent_approval_item(
    request: HttpRequest,
    item_id: str,
    payload: Optional[ApprovalActionInput] = None,
):
    staff = require_staff_user(request)
    from shared.agent_phase2_service import AgentApprovalInboxService

    try:
        return AgentApprovalInboxService.reject_item(
            staff,
            item_id,
            reason=payload.reason if payload and payload.reason else "",
        )
    except LookupError as exc:
        raise HttpError(404, str(exc))


@dashboard_router.get("/config/agent/briefing/{username}", auth=auth_required)
@dashboard_router.post("/config/agent/briefing/{username}", auth=auth_required)
def generate_agent_pre_class_briefing(request: HttpRequest, username: str):
    staff = require_staff_user(request)
    from shared.agent_phase2_service import PreClassBriefingService

    res = PreClassBriefingService.generate_briefing(staff, username)
    if not res.get("ok"):
        raise HttpError(404, res.get("error") or "Aluno não encontrado.")
    return res


@dashboard_router.post("/config/agent/post-class", auth=auth_required)
def run_agent_post_class_workflow(request: HttpRequest, payload: PostClassWorkflowInput):
    staff = require_staff_user(request)
    from shared.agent_phase2_service import PostClassWorkflowService

    res = PostClassWorkflowService.run_post_class(
        staff,
        username=payload.username,
        class_notes=payload.class_notes,
        difficulties=payload.difficulties,
        vocabulary_points=payload.vocabulary_points,
        grammar_points=payload.grammar_points,
        create_flashcards=bool(payload.create_flashcards),
        generate_images=bool(payload.generate_images),
        create_simulation=bool(payload.create_simulation),
        simulation_title=payload.simulation_title,
        draft_student_message=bool(payload.draft_student_message),
        message_subject=payload.message_subject,
        message_body=payload.message_body,
        message_channels=payload.message_channels,
        update_notes_and_goals=bool(payload.update_notes_and_goals),
        next_step_suggestion=payload.next_step_suggestion,
    )
    if not res.get("ok"):
        raise HttpError(400, res.get("error") or "Não foi possível executar o fluxo pós-aula.")
    return res


@dashboard_router.post("/config/agent/co-create-trail", auth=auth_required)
def run_agent_co_create_trail(request: HttpRequest, payload: TrailCoCreateInput):
    staff = require_staff_user(request)
    from shared.agent_phase2_service import TrailCoCreationService

    res = TrailCoCreationService.co_create_trail(
        staff,
        username=payload.username,
        teacher_brief=payload.teacher_brief,
        weeks=int(payload.weeks or 4),
        focus_topics=payload.focus_topics,
        use_drive_rag=bool(payload.use_drive_rag),
        include_games=bool(payload.include_games),
        queue_for_approval=bool(payload.queue_for_approval),
    )
    if not res.get("ok"):
        raise HttpError(400, res.get("error") or "Não foi possível gerar o rascunho da trilha.")
    return res


@dashboard_router.get("/config/agent/goals/{username}", auth=auth_required)
def get_agent_student_goals(request: HttpRequest, username: str):
    require_staff_user(request)
    from shared.agent_phase2_service import StudentGoalsService

    res = StudentGoalsService.get_student_goals(username)
    if not res.get("ok"):
        raise HttpError(404, res.get("error") or "Aluno não encontrado.")
    return res


@dashboard_router.put("/config/agent/goals/{username}", auth=auth_required)
def update_agent_student_goals(request: HttpRequest, username: str, payload: StudentGoalsUpdateInput):
    staff = require_staff_user(request)
    from shared.agent_phase2_service import StudentGoalsService

    res = StudentGoalsService.set_student_goals(
        staff_user=staff,
        username=username,
        macro_objective=payload.macro_objective,
        target_date=payload.target_date,
        weekly_sessions_target=payload.weekly_sessions_target,
        weekly_minutes_target=payload.weekly_minutes_target,
        focus_skills=payload.focus_skills,
        study_goals=payload.study_goals,
        custom_prompt=payload.custom_prompt,
        teacher_notes=payload.teacher_notes,
    )
    if not res.get("ok"):
        raise HttpError(404, res.get("error") or "Aluno não encontrado.")
    return res


# ==============================================================================
# VOICE CLONING (VOICESTUDIO / OMNIVOICE — ACCENT "TEACHER TATY")
# ==============================================================================


@dashboard_router.get("/config/voice-clone/status", auth=auth_required)
def get_voice_clone_status(request: HttpRequest):
    """Retorna o status do servidor de voz e do perfil clonado 'Teacher Taty'."""
    require_staff_user(request)
    from shared.omnivoice_service import OmniVoiceService

    return OmniVoiceService.get_server_status()


@dashboard_router.get("/config/voice-clone/sample", auth=auth_required)
def get_voice_clone_sample_audio(request: HttpRequest):
    """Serve o arquivo de áudio de referência salvo no servidor para reprodução no painel."""
    require_staff_user(request)
    import mimetypes
    import os
    from django.http import HttpResponse
    from shared.omnivoice_service import OmniVoiceService, TEACHER_TATY_ACCENT_ID

    prof = OmniVoiceService.get_profile_record(TEACHER_TATY_ACCENT_ID, use_cache=False)
    ref_path = (prof or {}).get("reference_audio_path") or ""
    if not ref_path or not os.path.isfile(ref_path):
        raise HttpError(404, "Nenhuma amostra de voz salva encontrada.")

    mime_type, _ = mimetypes.guess_type(ref_path)
    if not mime_type:
        mime_type = "audio/webm"
    with open(ref_path, "rb") as fh:
        content = fh.read()
    resp = HttpResponse(content, content_type=mime_type)
    resp["Cache-Control"] = "no-store"
    return resp


@dashboard_router.post("/config/voice-clone/record", auth=auth_required)
def upload_voice_clone_sample(
    request: HttpRequest,
    audio: UploadedFile = File(...),
    reference_transcript: str = Form(""),
    display_name: str = Form("Teacher Taty"),
    language: str = Form("Auto"),
    activate: bool = Form(False),
):
    """Recebe gravação de microfone ou upload de áudio da Tatiana e clona a voz no OmniVoice."""
    staff = require_staff_user(request)
    from shared.omnivoice_service import OmniVoiceService

    audio_bytes = audio.read()
    res = OmniVoiceService.register_and_clone_voice(
        staff_user=staff,
        audio_bytes=audio_bytes,
        filename=audio.name or "teacher_taty_sample.webm",
        reference_transcript=reference_transcript,
        display_name=display_name,
        language=language,
        activate=bool(activate),
    )
    if not res.get("ok"):
        raise HttpError(400, res.get("error") or "Falha ao salvar amostra de voz.")
    return res


@dashboard_router.post("/config/voice-clone/test", auth=auth_required)
def test_voice_clone_tts(request: HttpRequest):
    """Sintetiza uma frase em inglês usando a voz clonada Teacher Taty para audição imediata no painel."""
    require_staff_user(request)
    from asgiref.sync import async_to_sync
    from shared.omnivoice_service import OmniVoiceService

    text = "Hello! I'm Teacher Taty. Let's practice English together today!"
    speed_override = None
    if request.body:
        try:
            body = json.loads(request.body.decode("utf-8"))
            if isinstance(body, dict):
                if body.get("text"):
                    text = str(body["text"]).strip()[:400]
                if body.get("speed") is not None:
                    speed_override = float(body["speed"])
        except Exception:
            pass

    audio_b64 = async_to_sync(OmniVoiceService.synthesize_speech_async)(
        text,
        allow_inactive=True,
        speed=speed_override,
        timeout=90.0,
    )
    if not audio_b64:
        detail = OmniVoiceService.get_last_error() or (
            "Não foi possível sintetizar o teste. Verifique se o container OmniVoice está rodando e se a voz já foi clonada."
        )
        raise HttpError(503, detail)
    return {"ok": True, "text": text, "audio_base64": audio_b64, "mime_type": "audio/mpeg"}


@dashboard_router.put("/config/voice-clone/toggle", auth=auth_required)
def toggle_voice_clone_accent(request: HttpRequest):
    """Ativa ou desativa o accent 'Teacher Taty' para os alunos."""
    require_staff_user(request)
    from shared.omnivoice_service import OmniVoiceService

    is_active = False
    if request.body:
        try:
            body = json.loads(request.body.decode("utf-8"))
            is_active = bool(body.get("is_active", False))
        except Exception:
            pass
    res = OmniVoiceService.toggle_active(is_active=is_active)
    if not res.get("ok"):
        raise HttpError(400, res.get("error") or "Não foi possível atualizar o status da voz.")
    return res


@dashboard_router.put("/config/voice-clone/settings", auth=auth_required)
def update_voice_clone_settings(request: HttpRequest):
    """Atualiza configurações da voz clonada (ex.: velocidade de fala `speech_speed`)."""
    require_staff_user(request)
    from shared.omnivoice_service import OmniVoiceService

    try:
        body = json.loads(request.body.decode("utf-8")) if request.body else {}
    except Exception:
        body = {}
    speech_speed = body.get("speech_speed") if isinstance(body, dict) else None
    res = OmniVoiceService.update_settings(speech_speed=speech_speed)
    if not res.get("ok"):
        raise HttpError(400, res.get("error") or "Não foi possível salvar a velocidade da voz.")
    return res


@dashboard_router.delete("/config/voice-clone", auth=auth_required)
def delete_voice_clone_profile(request: HttpRequest):
    """Remove a amostra de voz clonada e desativa o accent 'Teacher Taty'."""
    require_staff_user(request)
    from shared.omnivoice_service import OmniVoiceService

    return OmniVoiceService.delete_profile()


