from typing import Any, Optional

from django.http import HttpResponse
from drf_spectacular.utils import extend_schema
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.authentication.authentication import JWTAuthentication
from apps.authentication.permissions import IsTeacherOrStaff
from apps.dashboard.models import WhatsAppAllowedGroup, WhatsAppMonthlySchedule
from apps.dashboard.serializers import StudentWhatsAppUpdateSerializer
from apps.dashboard.services import DashboardService
from apps.notifications.services.waha_client import WahaService
from apps.notifications.services.whatsapp_agent_service import (
    WhatsAppAgentService,
    get_instance_name_for_scope,
    resolve_owner_scope,
)
from shared.exceptions import DomainHttpError as HttpError
from shared.url_safety import sanitize_safe_identifier


def _resolve_session_for_user(
    user: Any, requested_session: Optional[str] = None
) -> str:
    scope = resolve_owner_scope(user)
    scoped_instance = get_instance_name_for_scope(scope)
    if scope == "programmer":
        return scoped_instance
    return (requested_session or "").strip() or scoped_instance


def _dict_body(request) -> dict:
    return request.data if isinstance(request.data, dict) else {}


class WahaSessionsListView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Dashboard & Analytics"])
    def get(self, request):
        return Response(WahaService.get_sessions())


class WahaSessionStartView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Dashboard & Analytics"], request=None)
    def post(self, request):
        body = _dict_body(request)
        session_name = _resolve_session_for_user(request.user, body.get("session"))
        res = WahaService.start_session(session_name)
        try:
            from apps.notifications.realtime import notify_teacher

            notify_teacher(
                "waha_session_updated", {"session": session_name, "action": "start"}
            )
        except Exception:
            pass
        return Response(res)


class WahaSessionRestartView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Dashboard & Analytics"], request=None)
    def post(self, request):
        body = _dict_body(request)
        session_name = _resolve_session_for_user(request.user, body.get("session"))
        res = WahaService.restart_session(session_name)
        try:
            from apps.notifications.realtime import notify_teacher

            notify_teacher(
                "waha_session_updated", {"session": session_name, "action": "restart"}
            )
        except Exception:
            pass
        return Response(res)


class WahaSessionStopView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Dashboard & Analytics"], request=None)
    def post(self, request):
        body = _dict_body(request)
        session_name = _resolve_session_for_user(request.user, body.get("session"))
        res = WahaService.stop_session(session_name)
        try:
            from apps.notifications.realtime import notify_teacher

            notify_teacher(
                "waha_session_updated", {"session": session_name, "action": "stop"}
            )
        except Exception:
            pass
        return Response(res)


class WahaSessionQrView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Dashboard & Analytics"])
    def get(self, request):
        raw_session = _resolve_session_for_user(
            request.user, request.query_params.get("session") or None
        )
        session_name = sanitize_safe_identifier(raw_session, fallback="professor")
        qr_bytes = WahaService.get_qr_image(session_name)
        if qr_bytes:
            resp = HttpResponse(qr_bytes, content_type="image/png")
            resp["Cache-Control"] = "no-cache, no-store, must-revalidate, max-age=0"
            resp["Pragma"] = "no-cache"
            resp["Expires"] = "0"
            return resp
        return HttpResponse(b"", content_type="image/png", status=404)


class WhatsAppStudentsListView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Dashboard & Analytics"])
    def get(self, request):
        return Response(
            DashboardService.get_whatsapp_students(
                search=request.query_params.get("search") or None,
                status_filter=request.query_params.get("status") or None,
            )
        )


class WhatsAppStudentUpdateView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(
        tags=["Dashboard & Analytics"], request=StudentWhatsAppUpdateSerializer
    )
    def put(self, request, username: str):
        ser = StudentWhatsAppUpdateSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        return Response(DashboardService.update_student(username, ser.validated_data))


class WhatsAppStudentTestView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Dashboard & Analytics"], request=None)
    def post(self, request, username: str):
        scope = resolve_owner_scope(request.user)
        if scope == "programmer":
            res = WhatsAppAgentService.send_to_student(
                owner_scope=scope,
                student_query=username,
                message="Olá! Teste rápido de conexão do Taty's English Class (Evolution API · Sandbox Dev). 📲✨",
            )
            if not res.get("ok"):
                raise HttpError(400, str(res.get("error") or "Falha ao enviar teste."))
            return Response(res)
        return Response(
            DashboardService.send_test_whatsapp_to_student(
                username, sender_user=request.user
            )
        )


class WhatsAppAgentConfigView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Dashboard & Analytics"])
    def get(self, request):
        scope = resolve_owner_scope(request.user)
        return Response(
            {
                "ok": True,
                "scope": WhatsAppAgentService.get_scope_info(request.user),
                "groups": WhatsAppAgentService.list_groups(scope),
                "templates": WhatsAppAgentService.list_templates(scope),
                "schedules": WhatsAppAgentService.list_schedules(scope),
            }
        )


class WhatsAppAgentGroupsSyncView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Dashboard & Analytics"], request=None)
    def post(self, request):
        scope = resolve_owner_scope(request.user)
        return Response(WhatsAppAgentService.sync_groups_from_evolution(scope))


class WhatsAppAgentGroupUpdateView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Dashboard & Analytics"], request=None)
    def put(self, request, group_id: str):
        body = _dict_body(request)
        scope = resolve_owner_scope(request.user)
        res = WhatsAppAgentService.update_group(
            owner_scope=scope,
            group_id=group_id,
            is_allowed=body.get("is_allowed"),
            alias=body.get("alias"),
            notes=body.get("notes"),
        )
        if not res.get("ok"):
            raise HttpError(400, str(res.get("error") or "Erro ao atualizar grupo."))
        return Response(res)


class WhatsAppAgentGroupTestView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Dashboard & Analytics"], request=None)
    def post(self, request, group_id: str):
        body = _dict_body(request)
        scope = resolve_owner_scope(request.user)
        grp = WhatsAppAllowedGroup.objects.filter(
            id=group_id, owner_scope=scope
        ).first()
        if not grp:
            raise HttpError(404, "Grupo não encontrado.")
        if not grp.is_allowed:
            raise HttpError(
                400, "Habilite a permissão deste grupo antes de enviar testes."
            )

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
            raise HttpError(
                400, str(res.get("error") or "Falha no envio para o grupo.")
            )
        return Response(res)


class WhatsAppAgentTemplateUpsertView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Dashboard & Analytics"], request=None)
    def post(self, request):
        scope = resolve_owner_scope(request.user)
        res = WhatsAppAgentService.upsert_template(
            owner_scope=scope, data=_dict_body(request)
        )
        if not res.get("ok"):
            raise HttpError(400, str(res.get("error") or "Erro ao salvar formato."))
        return Response(res)


class WhatsAppAgentTemplateDeleteView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Dashboard & Analytics"])
    def delete(self, request, template_id: str):
        scope = resolve_owner_scope(request.user)
        res = WhatsAppAgentService.delete_template(
            owner_scope=scope, template_id=template_id
        )
        if not res.get("ok"):
            raise HttpError(404, str(res.get("error") or "Formato não encontrado."))
        return Response(res)


class WhatsAppAgentScheduleUpsertView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Dashboard & Analytics"], request=None)
    def post(self, request):
        scope = resolve_owner_scope(request.user)
        res = WhatsAppAgentService.upsert_schedule(
            owner_scope=scope, data=_dict_body(request)
        )
        if not res.get("ok"):
            raise HttpError(400, str(res.get("error") or "Erro ao salvar agendamento."))
        return Response(res)


class WhatsAppAgentScheduleDeleteView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Dashboard & Analytics"])
    def delete(self, request, schedule_id: str):
        scope = resolve_owner_scope(request.user)
        res = WhatsAppAgentService.delete_schedule(
            owner_scope=scope, schedule_id=schedule_id
        )
        if not res.get("ok"):
            raise HttpError(404, str(res.get("error") or "Agendamento não encontrado."))
        return Response(res)


class WhatsAppAgentScheduleRunView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Dashboard & Analytics"], request=None)
    def post(self, request, schedule_id: str):
        scope = resolve_owner_scope(request.user)
        sched = (
            WhatsAppMonthlySchedule.objects.filter(id=schedule_id, owner_scope=scope)
            .select_related("template")
            .first()
        )
        if not sched:
            raise HttpError(404, "Agendamento não encontrado.")
        res = WhatsAppAgentService.execute_schedule(sched, mark_month=None)
        if not res.get("ok"):
            raise HttpError(
                400,
                str(
                    res.get("error")
                    or res.get("status")
                    or "Erro ao executar agendamento."
                ),
            )
        return Response(
            {**res, "schedules": WhatsAppAgentService.list_schedules(scope)}
        )


class WhatsAppAgentSendTestView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Dashboard & Analytics"], request=None)
    def post(self, request):
        body = _dict_body(request)
        scope = resolve_owner_scope(request.user)
        target_type = str(body.get("target_type") or "phone").strip().lower()
        message = str(body.get("message") or "").strip()
        image_b64 = str(
            body.get("file_base64") or body.get("image_base64") or ""
        ).strip()
        file_name = str(
            body.get("file_filename") or body.get("image_filename") or ""
        ).strip()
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
                message=message
                or "Teste de WhatsApp via Evolution API — Taty's English Class! 💜",
                image_base64=image_b64,
                file_name=file_name,
                file_mimetype=file_mime,
                attach_activity_card=attach_card,
                activity_type=activity_type,
                activity_title=activity_title,
            )
        if not res.get("ok"):
            raise HttpError(400, str(res.get("error") or "Falha ao enviar teste."))
        return Response(res)
