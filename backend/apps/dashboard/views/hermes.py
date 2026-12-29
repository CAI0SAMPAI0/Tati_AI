import base64
import json
import mimetypes
import os
import re
import threading
import uuid
from pathlib import Path
from typing import Any, Dict

from asgiref.sync import async_to_sync
from django.conf import settings as dj_settings
from django.db import close_old_connections
from django.http import HttpResponse
from drf_spectacular.utils import OpenApiTypes, extend_schema
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.authentication.authentication import JWTAuthentication
from apps.authentication.permissions import IsTeacherOrStaff
from apps.dashboard.authentication import (
    HermesAPIKeyAuthentication,
    resolve_hermes_profile_staff,
)
from apps.dashboard.serializers import (
    ApprovalActionSerializer,
    ApprovalItemCreateSerializer,
    ApprovalItemUpdateSerializer,
    HermesChatSerializer,
    HermesInstinctTestSerializer,
    HermesSessionCreateSerializer,
    PostClassWorkflowSerializer,
    StudentGoalsUpdateSerializer,
    TrailCoCreateSerializer,
)
from shared.exceptions import DomainHttpError


def _parse_bool_query(val, default: bool = False) -> bool:
    if val is None:
        return default
    return str(val).strip().lower() in ("true", "1", "yes", "t")


def _load_scoped_notion_items(staff_user, notion_token: str, notion_cfg: dict) -> list:
    if not notion_token:
        return []
    try:
        from shared.integrations_service import StaffIntegrationsService
        from shared.notion_client import NotionClient

        all_items = NotionClient.list_all_accessible_items(
            token=notion_token, max_items=200, cache_key_user=staff_user.username
        )
        sel_ids = StaffIntegrationsService.get_selected_notion_page_ids(notion_cfg)
        return (
            NotionClient.filter_items_by_selected_roots(all_items, sel_ids)
            if sel_ids
            else all_items
        )
    except Exception:
        return []


class _StaffConfigView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]


class HermesToolBridgeView(APIView):
    """
    Bridge autenticado via `HERMES_API_KEY` chamado pelo Hermes Agent (skill `tati_bridge.py`).
    Preserva suporte a `profile` no corpo JSON ou header `X-Hermes-Profile`.
    """

    authentication_classes = [HermesAPIKeyAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=["Hermes Production Bridge"],
        request=OpenApiTypes.OBJECT,
        responses={200: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        from shared.hermes_service import HermesAgentService
        from shared.hermes_tati_tools import HermesTatiToolExecutor
        from shared.integrations_service import StaffIntegrationsService

        if isinstance(request.data, dict):
            action_obj = dict(request.data)
        else:
            try:
                raw_body = json.loads((request.body or b"{}").decode("utf-8"))
                action_obj = dict(raw_body) if isinstance(raw_body, dict) else {}
            except Exception:
                raise DomainHttpError(400, "Invalid JSON payload.")

        # Se o corpo informar `profile` explicitamente, sobrescreve o perfil resolvido pelo header
        body_profile = str(action_obj.pop("profile", "") or "").strip().lower()
        if body_profile:
            staff_user = resolve_hermes_profile_staff(
                body_profile, default_role_order="programador"
            )
            if not staff_user:
                raise DomainHttpError(
                    404, f"No Tati_AI staff account found for profile '{body_profile}'."
                )
        else:
            staff_user = request.user

        cfg = StaffIntegrationsService.get_public_config(staff_user)
        notion_cfg = cfg.get("notion") or {}
        notion_token = StaffIntegrationsService.get_decrypted_secret(
            staff_user, "notion_api_key"
        )
        live_items = (
            _load_scoped_notion_items(staff_user, notion_token, notion_cfg)
            if str(action_obj.get("action") or "").lower().startswith("notion_")
            else []
        )

        res = HermesTatiToolExecutor.execute(
            user=staff_user,
            action_obj=action_obj,
            notion_token=notion_token,
            notion_cfg=notion_cfg,
            live_items=live_items,
        )
        res["profile"] = HermesAgentService._resolve_profile_name(staff_user)
        return Response(res)


class HermesMcpJsonRpcView(APIView):
    """
    Servidor MCP nativo Streamable HTTP JSON-RPC 2.0 expondo todas as 57 ferramentas
    (`TATI_MCP_TOOLS`) ao Hermes Agent em produção, Instinct, Claude Desktop ou Cursor.
    """

    authentication_classes = [HermesAPIKeyAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=["Hermes Production Bridge"],
        request=OpenApiTypes.OBJECT,
        responses={200: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        from shared.hermes_mcp_server import TatiMcpJsonRpcHandler
        from shared.integrations_service import StaffIntegrationsService

        if isinstance(request.data, dict):
            rpc_body = dict(request.data)
        else:
            try:
                rpc_body = json.loads((request.body or b"{}").decode("utf-8"))
                if not isinstance(rpc_body, dict):
                    raise ValueError("JSON-RPC body must be an object.")
            except Exception:
                raise DomainHttpError(400, "Invalid JSON-RPC payload.")

        staff_user = request.user
        cfg = StaffIntegrationsService.get_public_config(staff_user)
        notion_cfg = cfg.get("notion") or {}
        notion_token = StaffIntegrationsService.get_decrypted_secret(
            staff_user, "notion_api_key"
        )
        params_obj = (
            rpc_body.get("params") if isinstance(rpc_body.get("params"), dict) else {}
        )
        tool_called = str(params_obj.get("name") or "").lower()
        live_items = (
            _load_scoped_notion_items(staff_user, notion_token, notion_cfg)
            if tool_called.startswith("notion_")
            else []
        )

        return Response(
            TatiMcpJsonRpcHandler.handle_rpc(
                user=staff_user,
                rpc_body=rpc_body,
                notion_token=notion_token,
                notion_cfg=notion_cfg,
                live_items=live_items,
            )
        )


class HermesStatusView(_StaffConfigView):
    @extend_schema(tags=["Dashboard — Hermes"], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        from shared.hermes_service import HermesAgentService

        refresh = _parse_bool_query(request.GET.get("refresh"), False)
        return Response(
            HermesAgentService.get_status(request.user, force_refresh=refresh)
        )


class HermesCommandsView(_StaffConfigView):
    @extend_schema(tags=["Dashboard — Hermes"], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        from shared.hermes_service import HermesAgentService

        return Response({"commands": HermesAgentService.get_slash_commands()})


class HermesSessionsView(_StaffConfigView):
    @extend_schema(tags=["Dashboard — Hermes"], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        from shared.hermes_service import HermesAgentService

        refresh = _parse_bool_query(request.GET.get("refresh"), False)
        st = HermesAgentService.get_status(request.user, force_refresh=refresh)
        return Response(
            {
                "ok": True,
                "sessions": st.get("sessions") or [],
                "gateway_online": bool(st.get("gateway_online")),
            }
        )

    @extend_schema(
        tags=["Dashboard — Hermes"],
        request=HermesSessionCreateSerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        from shared.hermes_service import HermesAgentService

        serializer = HermesSessionCreateSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        return Response(
            HermesAgentService.create_session(
                request.user, title=serializer.validated_data.get("title") or ""
            )
        )


class HermesSessionDetailView(_StaffConfigView):
    @extend_schema(tags=["Dashboard — Hermes"], responses={200: OpenApiTypes.OBJECT})
    def get(self, request, session_id: str):
        from shared.hermes_service import HermesAgentService

        try:
            return Response(
                HermesAgentService.get_session_detail(request.user, session_id)
            )
        except ValueError as exc:
            raise DomainHttpError(400, str(exc))

    @extend_schema(tags=["Dashboard — Hermes"], responses={200: OpenApiTypes.OBJECT})
    def delete(self, request, session_id: str):
        from shared.hermes_service import HermesAgentService

        try:
            return Response(HermesAgentService.delete_session(request.user, session_id))
        except ValueError as exc:
            raise DomainHttpError(400, str(exc))


class HermesSyncView(_StaffConfigView):
    @extend_schema(
        tags=["Dashboard — Hermes"], request=None, responses={200: OpenApiTypes.OBJECT}
    )
    def post(self, request):
        from shared.hermes_service import HermesAgentService

        res = HermesAgentService.sync_profile_to_hermes(request.user)
        try:
            from apps.notifications.realtime.websocket import notify_user

            notify_user(
                request.user.username,
                "dashboard_updated",
                {"section": "config", "action": "hermes_synced"},
            )
        except Exception:
            pass
        return Response(res)


class HermesMcpInfoView(_StaffConfigView):
    @extend_schema(tags=["Dashboard — Hermes"], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        from shared.hermes_mcp_server import TATI_MCP_TOOLS
        from shared.hermes_service import HermesAgentService
        from shared.integrations_service import StaffIntegrationsService

        staff = request.user
        profile = HermesAgentService._resolve_profile_name(staff)
        cfg = StaffIntegrationsService.get_public_config(staff)
        h_cfg = cfg.get("hermes") or {}
        api_url = (
            os.getenv("API_URL") or request.build_absolute_uri("/").rstrip("/")
        ).rstrip("/")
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
        for srv in h_cfg.get("mcp_servers") or []:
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

        return Response(
            {
                "ok": True,
                "profile": profile,
                "mcp_url": mcp_url,
                "tools_count": len(TATI_MCP_TOOLS),
                "tool_names": [t["name"] for t in TATI_MCP_TOOLS],
                "plugins_count": len(
                    [p for p in (h_cfg.get("plugins") or []) if p.get("enabled", True)]
                ),
                "skills_count": 5
                + len(
                    [
                        s
                        for s in (h_cfg.get("custom_skills") or [])
                        if s.get("enabled", True)
                    ]
                ),
                "client_config_example": {"mcpServers": mcp_servers_json},
            }
        )


class HermesInstinctTestView(_StaffConfigView):
    @extend_schema(
        tags=["Dashboard — Hermes"],
        request=HermesInstinctTestSerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        from shared.hermes_extended_tools import HermesExtendedToolExecutor

        serializer = HermesInstinctTestSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        vd = serializer.validated_data
        return Response(
            HermesExtendedToolExecutor.test_instinct_connection(
                request.user,
                override_url=vd.get("api_url"),
                override_key=vd.get("api_key"),
                override_protocol=vd.get("protocol"),
            )
        )


class HermesChatView(_StaffConfigView):
    @extend_schema(
        tags=["Dashboard — Hermes"],
        request=HermesChatSerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        from shared.hermes_service import HermesAgentService

        serializer = HermesChatSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        vd = serializer.validated_data
        try:
            return Response(
                HermesAgentService.send_chat_message(
                    request.user,
                    vd["message"],
                    session_id=vd.get("session_id"),
                )
            )
        except ValueError as exc:
            raise DomainHttpError(400, str(exc))

    @extend_schema(tags=["Dashboard — Hermes"], responses={200: OpenApiTypes.OBJECT})
    def delete(self, request):
        from shared.integrations_service import StaffIntegrationsService

        return Response(
            {
                "ok": True,
                "history": StaffIntegrationsService.clear_hermes_chat_history(
                    request.user
                ),
            }
        )


class HermesChatAsyncView(_StaffConfigView):
    @extend_schema(
        tags=["Dashboard — Hermes"],
        request=HermesChatSerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        from shared.hermes_service import HermesAgentService

        serializer = HermesChatSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        vd = serializer.validated_data

        message_text = (vd.get("message") or "").strip()
        display_message = message_text
        raw_upload_b64 = (vd.get("file_base64") or vd.get("image_base64") or "").strip()
        orig_upload_name = (
            vd.get("file_filename") or vd.get("image_filename") or ""
        ).strip()

        if raw_upload_b64:
            try:
                allowed_exts = {
                    ".png",
                    ".jpg",
                    ".jpeg",
                    ".webp",
                    ".gif",
                    ".pdf",
                    ".doc",
                    ".docx",
                    ".xls",
                    ".xlsx",
                    ".ppt",
                    ".pptx",
                    ".txt",
                    ".csv",
                    ".zip",
                    ".mp3",
                    ".ogg",
                    ".wav",
                    ".m4a",
                }
                header_mime = (vd.get("file_mimetype") or "").strip().lower()
                raw_b64 = raw_upload_b64
                if raw_b64.lower().startswith("data:") and "," in raw_b64:
                    header, raw_b64 = raw_b64.split(",", 1)
                    if not header_mime and ";" in header:
                        header_mime = (
                            header.split(":", 1)[1].split(";", 1)[0].strip().lower()
                        )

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
                    raise DomainHttpError(
                        400, "Arquivo anexado excede o limite de 15 MB."
                    )
                if len(file_bytes) >= 16:
                    uploads_dir = (
                        Path(
                            str(getattr(dj_settings, "MEDIA_ROOT", "") or "/app/media")
                        )
                        / "agent_uploads"
                    )
                    uploads_dir.mkdir(parents=True, exist_ok=True)
                    clean_orig = re.sub(
                        r"[^A-Za-z0-9._ -]+",
                        "_",
                        Path(orig_upload_name or f"anexo{ext}").name,
                    ).strip("._ ")
                    if not clean_orig:
                        clean_orig = f"anexo{ext}"
                    if not clean_orig.lower().endswith(ext):
                        clean_orig = f"{clean_orig}{ext}"
                    fname = f"chat_{uuid.uuid4().hex[:10]}_{clean_orig[:60]}"
                    (uploads_dir / fname).write_bytes(file_bytes)
                    mtype = (
                        "image"
                        if ext in (".png", ".jpg", ".jpeg", ".webp", ".gif")
                        else (
                            "audio"
                            if ext in (".mp3", ".ogg", ".wav", ".m4a")
                            else "document"
                        )
                    )
                    badge = (
                        f"🖼️ [{clean_orig}]"
                        if mtype == "image"
                        else f"📎 [{clean_orig}]"
                    )
                    display_message = f"{badge} {message_text}".strip()
                    message_text = (
                        f"{message_text}\n\n"
                        f'[Arquivo anexado pelo usuário: file_path="{fname}", file_name="{clean_orig}", mediatype="{mtype}". '
                        f'Use tati_read_uploaded_file(file_path="{fname}") se precisar ler o texto do arquivo, '
                        f"tati_generate_pdf_document(...) se o usuário pedir para gerar/editar um PDF unificado, "
                        f"e tati_send_whatsapp_message(file_path=..., file_name=...) para enviar no WhatsApp.]"
                    )
            except DomainHttpError:
                raise
            except Exception as exc:
                raise DomainHttpError(
                    400, f"Não foi possível processar o arquivo anexado: {exc}"
                )

        try:
            return Response(
                HermesAgentService.enqueue_background_chat(
                    request.user,
                    message_text,
                    display_message=display_message,
                    session_id=vd.get("session_id"),
                    source="floating_widget",
                )
            )
        except ValueError as exc:
            raise DomainHttpError(400, str(exc))


class HermesJobsListView(_StaffConfigView):
    @extend_schema(tags=["Dashboard — Hermes"], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        from shared.hermes_service import HermesAgentService
        from shared.integrations_service import StaffIntegrationsService

        try:
            limit = int(request.GET.get("limit") or 15)
        except (TypeError, ValueError):
            limit = 15

        request.user.refresh_from_db(fields=["profile"])
        return Response(
            {
                "ok": True,
                "jobs": HermesAgentService.list_background_jobs(
                    request.user, limit=limit
                ),
                "history": StaffIntegrationsService.get_hermes_chat_history(
                    request.user
                ),
            }
        )


class HermesJobDetailView(_StaffConfigView):
    @extend_schema(tags=["Dashboard — Hermes"], responses={200: OpenApiTypes.OBJECT})
    def get(self, request, job_id: str):
        from shared.hermes_service import HermesAgentService

        job = HermesAgentService.get_background_job(request.user, job_id)
        if not job:
            raise DomainHttpError(404, "Tarefa não encontrada.")
        return Response({"ok": True, "job": job})


class HermesCefrReviewStatusView(_StaffConfigView):
    @extend_schema(tags=["Dashboard — Hermes"], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        from shared.hermes_autonomous_reviewer import HermesAutonomousCEFRReviewer

        return Response(HermesAutonomousCEFRReviewer.get_status_summary(limit=8))


class HermesCefrReviewRunView(_StaffConfigView):
    @extend_schema(
        tags=["Dashboard — Hermes"], request=None, responses={200: OpenApiTypes.OBJECT}
    )
    def post(self, request):
        from shared.hermes_autonomous_reviewer import HermesAutonomousCEFRReviewer

        staff = request.user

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

        threading.Thread(
            target=_run, name="hermes-cefr-review-manual", daemon=True
        ).start()
        return Response(
            {
                "ok": True,
                "status": "running",
                "message": "Revisão autônoma de CEFR Materials iniciada em segundo plano! Você será notificada se houver melhorias aplicadas.",
            }
        )


class HermesMonthlyReportView(_StaffConfigView):
    @extend_schema(tags=["Dashboard — Hermes"], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        from shared.integrations_service import StaffIntegrationsService
        from shared.trail_agent_service import TrailAgentService

        cfg = StaffIntegrationsService.get_public_config(request.user)
        ta = (cfg.get("hermes") or {}).get("trail_agent") or {}
        default_days = int(
            (ta.get("trail_rules") or {}).get("inactivity_days_threshold") or 5
        )
        levels_raw = request.GET.get("levels") or ""
        lvl_list = [
            x.strip().upper() for x in levels_raw.split(",") if x.strip()
        ] or None
        raw_days = request.GET.get("inactivity_days")
        inactivity_days = int(raw_days) if raw_days not in (None, "") else default_days

        return Response(
            TrailAgentService.generate_monthly_teacher_report(
                month=request.GET.get("month") or None,
                levels=lvl_list,
                inactivity_days=inactivity_days,
            )
        )


class HermesSandboxScenariosView(_StaffConfigView):
    @extend_schema(tags=["Dashboard — Hermes"], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        from shared.trail_agent_service import TrailAgentService

        return Response(
            {"ok": True, "scenarios": TrailAgentService.get_sandbox_scenarios()}
        )


class HermesApiDocsView(_StaffConfigView):
    @extend_schema(tags=["Dashboard — Hermes"], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        from shared.hermes_mcp_server import TATI_MCP_TOOLS
        from shared.hermes_service import HermesAgentService

        profile = HermesAgentService._resolve_profile_name(request.user)
        api_url = (
            os.getenv("API_URL") or request.build_absolute_uri("/").rstrip("/")
        ).rstrip("/")
        return Response(
            {
                "ok": True,
                "profile": profile,
                "api_key_configured": bool(HermesAgentService._get_api_key()),
                "rest_base_url": f"{api_url}/agent",
                "mcp_url": f"{api_url}/dashboard/config/hermes/mcp",
                "tools_count": len(TATI_MCP_TOOLS),
                "auth_headers": {
                    "Authorization": "Bearer <HERMES_API_KEY>",
                    "X-Hermes-Profile": profile,
                },
                "endpoints": [
                    {
                        "method": "GET",
                        "path": "/agent/health",
                        "summary": "Status da API e regras ativas do Agente",
                    },
                    {
                        "method": "GET",
                        "path": "/agent/config",
                        "summary": "Lê objetivo, tom, fontes, limites e refinamentos",
                    },
                    {
                        "method": "GET",
                        "path": "/agent/students",
                        "summary": "Lista alunos (aceita ?level=A1&inactive_days=5)",
                    },
                    {
                        "method": "GET",
                        "path": "/agent/students/{username}",
                        "summary": "Raio-X 360° do aluno, trilha e avaliações (sem financeiro)",
                    },
                    {
                        "method": "GET",
                        "path": "/agent/students/{username}/next-activity",
                        "summary": "Próxima etapa da trilha + atividades recomendadas do app",
                    },
                    {
                        "method": "GET",
                        "path": "/agent/students/{username}/trail",
                        "summary": "Lê a trilha atual e progresso do aluno",
                    },
                    {
                        "method": "POST",
                        "path": "/agent/students/{username}/trail",
                        "summary": "Cria ou ajusta trilha preservando progresso",
                    },
                    {
                        "method": "GET",
                        "path": "/agent/activities",
                        "summary": "Busca atividades reais (exercícios, jogos, notícias, simulações, CEFR)",
                    },
                    {
                        "method": "GET",
                        "path": "/agent/evaluations",
                        "summary": "Lista avaliações mensais registradas",
                    },
                    {
                        "method": "POST",
                        "path": "/agent/evaluations",
                        "summary": "Grava avaliação mensal + feedback + ajuste de trilha (sem mudar nível)",
                    },
                    {
                        "method": "GET",
                        "path": "/agent/reports/monthly",
                        "summary": "Relatório mensal pra Taty (quem avançou, travou e sumiu)",
                    },
                    {
                        "method": "POST",
                        "path": "/agent/students/{username}/encourage",
                        "summary": "Envia incentivo in-app para aluno inativo",
                    },
                ],
            }
        )


class AgentApprovalsView(_StaffConfigView):
    @extend_schema(
        tags=["Dashboard — Agent Phase 2"], responses={200: OpenApiTypes.OBJECT}
    )
    def get(self, request):
        from shared.agent_phase2_service import AgentApprovalInboxService

        try:
            limit = int(request.GET.get("limit") or 50)
        except (TypeError, ValueError):
            limit = 50

        return Response(
            AgentApprovalInboxService.list_items(
                request.user,
                status=request.GET.get("status") or None,
                item_type=request.GET.get("item_type") or None,
                student_username=request.GET.get("student_username") or None,
                limit=limit,
            )
        )

    @extend_schema(
        tags=["Dashboard — Agent Phase 2"],
        request=ApprovalItemCreateSerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        from shared.agent_phase2_service import AgentApprovalInboxService

        serializer = ApprovalItemCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        vd = serializer.validated_data
        return Response(
            AgentApprovalInboxService.queue_item(
                request.user,
                item_type=vd.get("item_type", "learning_trail"),
                title=vd["title"],
                summary=vd.get("summary") or "",
                student_username=vd.get("student_username") or "",
                payload=vd.get("payload") or {},
                dashboard_url=vd.get("dashboard_url") or "",
                created_by_source=vd.get("created_by_source") or "manual",
            )
        )


class AgentApprovalDetailView(_StaffConfigView):
    @extend_schema(
        tags=["Dashboard — Agent Phase 2"],
        request=ApprovalItemUpdateSerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    def put(self, request, item_id: str):
        from shared.agent_phase2_service import AgentApprovalInboxService

        serializer = ApprovalItemUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        vd = serializer.validated_data
        try:
            return Response(
                AgentApprovalInboxService.update_item(
                    request.user,
                    item_id,
                    title=vd.get("title"),
                    summary=vd.get("summary"),
                    payload=vd.get("payload"),
                )
            )
        except LookupError as exc:
            raise DomainHttpError(404, str(exc))


class AgentApprovalApproveView(_StaffConfigView):
    @extend_schema(
        tags=["Dashboard — Agent Phase 2"],
        request=ApprovalActionSerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    def post(self, request, item_id: str):
        from shared.agent_phase2_service import AgentApprovalInboxService

        serializer = ApprovalActionSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        try:
            return Response(
                AgentApprovalInboxService.approve_item(
                    request.user,
                    item_id,
                    overrides=serializer.validated_data.get("overrides"),
                )
            )
        except LookupError as exc:
            raise DomainHttpError(404, str(exc))


class AgentApprovalRejectView(_StaffConfigView):
    @extend_schema(
        tags=["Dashboard — Agent Phase 2"],
        request=ApprovalActionSerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    def post(self, request, item_id: str):
        from shared.agent_phase2_service import AgentApprovalInboxService

        serializer = ApprovalActionSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        try:
            return Response(
                AgentApprovalInboxService.reject_item(
                    request.user,
                    item_id,
                    reason=serializer.validated_data.get("reason") or "",
                )
            )
        except LookupError as exc:
            raise DomainHttpError(404, str(exc))


class AgentBriefingView(_StaffConfigView):
    def _handle(self, request, username: str):
        from shared.agent_phase2_service import PreClassBriefingService

        res = PreClassBriefingService.generate_briefing(request.user, username)
        if not res.get("ok"):
            raise DomainHttpError(404, res.get("error") or "Aluno não encontrado.")
        return Response(res)

    @extend_schema(
        tags=["Dashboard — Agent Phase 2"], responses={200: OpenApiTypes.OBJECT}
    )
    def get(self, request, username: str):
        return self._handle(request, username)

    @extend_schema(
        tags=["Dashboard — Agent Phase 2"],
        request=None,
        responses={200: OpenApiTypes.OBJECT},
    )
    def post(self, request, username: str):
        return self._handle(request, username)


class AgentPostClassView(_StaffConfigView):
    @extend_schema(
        tags=["Dashboard — Agent Phase 2"],
        request=PostClassWorkflowSerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        from shared.agent_phase2_service import PostClassWorkflowService

        serializer = PostClassWorkflowSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        vd = serializer.validated_data
        res = PostClassWorkflowService.run_post_class(
            request.user,
            username=vd["username"],
            class_notes=vd["class_notes"],
            difficulties=vd.get("difficulties"),
            vocabulary_points=vd.get("vocabulary_points"),
            grammar_points=vd.get("grammar_points"),
            create_flashcards=bool(vd.get("create_flashcards", True)),
            generate_images=bool(vd.get("generate_images", True)),
            create_simulation=bool(vd.get("create_simulation", True)),
            simulation_title=vd.get("simulation_title"),
            draft_student_message=bool(vd.get("draft_student_message", True)),
            message_subject=vd.get("message_subject"),
            message_body=vd.get("message_body"),
            message_channels=vd.get("message_channels"),
            update_notes_and_goals=bool(vd.get("update_notes_and_goals", True)),
            next_step_suggestion=vd.get("next_step_suggestion"),
        )
        if not res.get("ok"):
            raise DomainHttpError(
                400, res.get("error") or "Não foi possível executar o fluxo pós-aula."
            )
        return Response(res)


class AgentCoCreateTrailView(_StaffConfigView):
    @extend_schema(
        tags=["Dashboard — Agent Phase 2"],
        request=TrailCoCreateSerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        from shared.agent_phase2_service import TrailCoCreationService

        serializer = TrailCoCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        vd = serializer.validated_data
        res = TrailCoCreationService.co_create_trail(
            request.user,
            username=vd["username"],
            teacher_brief=vd["teacher_brief"],
            weeks=int(vd.get("weeks") or 4),
            focus_topics=vd.get("focus_topics"),
            use_drive_rag=bool(vd.get("use_drive_rag", True)),
            include_games=bool(vd.get("include_games", True)),
            queue_for_approval=bool(vd.get("queue_for_approval", True)),
        )
        if not res.get("ok"):
            raise DomainHttpError(
                400, res.get("error") or "Não foi possível gerar o rascunho da trilha."
            )
        return Response(res)


class AgentStudentGoalsView(_StaffConfigView):
    @extend_schema(
        tags=["Dashboard — Agent Phase 2"], responses={200: OpenApiTypes.OBJECT}
    )
    def get(self, request, username: str):
        from shared.agent_phase2_service import StudentGoalsService

        res = StudentGoalsService.get_student_goals(username)
        if not res.get("ok"):
            raise DomainHttpError(404, res.get("error") or "Aluno não encontrado.")
        return Response(res)

    @extend_schema(
        tags=["Dashboard — Agent Phase 2"],
        request=StudentGoalsUpdateSerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    def put(self, request, username: str):
        from shared.agent_phase2_service import StudentGoalsService

        serializer = StudentGoalsUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        vd = serializer.validated_data
        res = StudentGoalsService.set_student_goals(
            staff_user=request.user,
            username=username,
            macro_objective=vd.get("macro_objective"),
            target_date=vd.get("target_date"),
            weekly_sessions_target=vd.get("weekly_sessions_target"),
            weekly_minutes_target=vd.get("weekly_minutes_target"),
            focus_skills=vd.get("focus_skills"),
            study_goals=vd.get("study_goals"),
            custom_prompt=vd.get("custom_prompt"),
            teacher_notes=vd.get("teacher_notes"),
        )
        if not res.get("ok"):
            raise DomainHttpError(404, res.get("error") or "Aluno não encontrado.")
        return Response(res)


class VoiceCloneStatusView(_StaffConfigView):
    @extend_schema(
        tags=["Dashboard — Voice Clone"], responses={200: OpenApiTypes.OBJECT}
    )
    def get(self, request):
        from shared.omnivoice_service import OmniVoiceService

        return Response(OmniVoiceService.get_server_status())


class VoiceCloneSampleView(_StaffConfigView):
    @extend_schema(
        tags=["Dashboard — Voice Clone"], responses={200: OpenApiTypes.BINARY}
    )
    def get(self, request):
        from shared.omnivoice_service import TEACHER_TATY_ACCENT_ID, OmniVoiceService

        prof = OmniVoiceService.get_profile_record(
            TEACHER_TATY_ACCENT_ID, use_cache=False
        )
        ref_path = (prof or {}).get("reference_audio_path") or ""
        if not ref_path or not os.path.isfile(ref_path):
            raise DomainHttpError(404, "Nenhuma amostra de voz salva encontrada.")

        mime_type, _ = mimetypes.guess_type(ref_path)
        with open(ref_path, "rb") as fh:
            content = fh.read()
        resp = HttpResponse(content, content_type=mime_type or "audio/webm")
        resp["Cache-Control"] = "no-store"
        return resp


class VoiceCloneRecordView(_StaffConfigView):
    parser_classes = [MultiPartParser, FormParser]

    @extend_schema(
        tags=["Dashboard — Voice Clone"],
        request=None,
        responses={200: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        from shared.omnivoice_service import OmniVoiceService

        audio = request.FILES.get("audio")
        if not audio:
            raise DomainHttpError(400, "Arquivo de áudio obrigatório.")

        max_bytes = 25 * 1024 * 1024
        audio_bytes = audio.read(max_bytes + 1)
        if not audio_bytes:
            raise DomainHttpError(400, "Arquivo de áudio vazio.")
        if len(audio_bytes) > max_bytes:
            raise DomainHttpError(413, "A amostra de áudio excede o limite de 25 MB.")

        raw_activate = request.data.get("activate", False)
        activate = (
            raw_activate
            if isinstance(raw_activate, bool)
            else str(raw_activate).strip().lower() in ("true", "1", "yes")
        )
        res = OmniVoiceService.register_and_clone_voice(
            staff_user=request.user,
            audio_bytes=audio_bytes,
            filename=Path(audio.name or "teacher_taty_sample.webm").name,
            reference_transcript=str(request.data.get("reference_transcript") or ""),
            display_name=str(request.data.get("display_name") or "Teacher Taty"),
            language=str(request.data.get("language") or "Auto"),
            activate=activate,
        )
        if not res.get("ok"):
            raise DomainHttpError(
                400, res.get("error") or "Falha ao salvar amostra de voz."
            )
        return Response(res)


class VoiceCloneTestView(_StaffConfigView):
    parser_classes = [JSONParser, FormParser]

    @extend_schema(
        tags=["Dashboard — Voice Clone"],
        request=OpenApiTypes.OBJECT,
        responses={200: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        from shared.omnivoice_service import OmniVoiceService

        text = "Hello! I'm Teacher Taty. Let's practice English together today!"
        speed_override = None
        body = request.data if isinstance(request.data, dict) else {}
        if body.get("text"):
            text = str(body["text"]).strip()[:400]
        if body.get("speed") is not None:
            try:
                speed_override = float(body["speed"])
            except (TypeError, ValueError):
                pass

        audio_b64 = async_to_sync(OmniVoiceService.synthesize_speech_async)(
            text, allow_inactive=True, speed=speed_override, timeout=90.0
        )
        if not audio_b64:
            detail = OmniVoiceService.get_last_error() or (
                "Não foi possível sintetizar o teste. Verifique se o container OmniVoice está rodando e se a voz já foi clonada."
            )
            raise DomainHttpError(503, detail)
        return Response(
            {
                "ok": True,
                "text": text,
                "audio_base64": audio_b64,
                "mime_type": "audio/mpeg",
            }
        )


class VoiceCloneToggleView(_StaffConfigView):
    @extend_schema(
        tags=["Dashboard — Voice Clone"],
        request=OpenApiTypes.OBJECT,
        responses={200: OpenApiTypes.OBJECT},
    )
    def put(self, request):
        from shared.omnivoice_service import OmniVoiceService

        body = request.data if isinstance(request.data, dict) else {}
        is_active = bool(body.get("is_active", False))
        res = OmniVoiceService.toggle_active(is_active=is_active)
        if not res.get("ok"):
            raise DomainHttpError(
                400, res.get("error") or "Não foi possível atualizar o status da voz."
            )
        return Response(res)


class VoiceCloneSettingsView(_StaffConfigView):
    @extend_schema(
        tags=["Dashboard — Voice Clone"],
        request=OpenApiTypes.OBJECT,
        responses={200: OpenApiTypes.OBJECT},
    )
    def put(self, request):
        from shared.omnivoice_service import OmniVoiceService

        body = request.data if isinstance(request.data, dict) else {}
        res = OmniVoiceService.update_settings(speech_speed=body.get("speech_speed"))
        if not res.get("ok"):
            raise DomainHttpError(
                400, res.get("error") or "Não foi possível salvar a velocidade da voz."
            )
        return Response(res)


class VoiceCloneDeleteView(_StaffConfigView):
    @extend_schema(
        tags=["Dashboard — Voice Clone"], responses={200: OpenApiTypes.OBJECT}
    )
    def delete(self, request):
        from shared.omnivoice_service import OmniVoiceService

        return Response(OmniVoiceService.delete_profile())
