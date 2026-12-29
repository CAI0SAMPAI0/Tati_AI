from drf_spectacular.utils import OpenApiTypes, extend_schema
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.authentication.authentication import JWTAuthentication
from apps.authentication.permissions import IsProgrammer, IsTeacherOrStaff
from apps.dashboard.serializers import (
    CalendarTestSerializer,
    HeyGenTestSerializer,
    IntegrationsUpdateSerializer,
    NotionTestSerializer,
    PromptUpdateSerializer,
    SetupVideoUpdateSerializer,
)
from shared.exceptions import DomainHttpError


class _StaffConfigView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]


class _ProgrammerConfigView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsProgrammer]


class ConfigIntegrationsView(_StaffConfigView):
    @extend_schema(tags=["Dashboard — Config"], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        from shared.integrations_service import StaffIntegrationsService

        return Response(StaffIntegrationsService.get_public_config(request.user))

    @extend_schema(
        tags=["Dashboard — Config"],
        request=IntegrationsUpdateSerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    def put(self, request):
        from shared.integrations_service import StaffIntegrationsService

        serializer = IntegrationsUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        res = StaffIntegrationsService.update_config(
            request.user, dict(serializer.validated_data)
        )
        try:
            from apps.notifications.realtime.websocket import notify_user

            notify_user(
                request.user.username,
                "dashboard_updated",
                {"section": "config", "action": "integrations_updated"},
            )
        except Exception:
            pass
        return Response(res)


class ConfigNotionTestView(_StaffConfigView):
    @extend_schema(
        tags=["Dashboard — Config"],
        request=NotionTestSerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        from shared.integrations_service import StaffIntegrationsService

        serializer = NotionTestSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        return Response(
            StaffIntegrationsService.test_notion_connection(
                request.user, override_token=serializer.validated_data.get("api_key")
            )
        )


class ConfigHeyGenTestView(_StaffConfigView):
    @extend_schema(
        tags=["Dashboard — Config"],
        request=HeyGenTestSerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        from shared.integrations_service import StaffIntegrationsService

        serializer = HeyGenTestSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        return Response(
            StaffIntegrationsService.test_heygen_connection(
                request.user, override_api_key=serializer.validated_data.get("api_key")
            )
        )


class ConfigNotionPagesView(_StaffConfigView):
    @extend_schema(tags=["Dashboard — Config"], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        from shared.integrations_service import StaffIntegrationsService

        refresh = str(request.GET.get("refresh") or "").strip().lower() in (
            "true",
            "1",
            "yes",
        )
        return Response(
            StaffIntegrationsService.list_notion_pages(request.user, refresh=refresh)
        )


class ConfigSetupVideoView(APIView):
    """GET acessível para toda equipe pedagógica; PUT/DELETE restrito ao Programador."""

    authentication_classes = [JWTAuthentication]

    def get_permissions(self):
        if self.request.method == "GET":
            return [IsAuthenticated(), IsTeacherOrStaff()]
        return [IsAuthenticated(), IsProgrammer()]

    @extend_schema(tags=["Dashboard — Config"], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        from shared.integrations_service import StaffIntegrationsService

        return Response(
            {
                "ok": True,
                "setup_video": StaffIntegrationsService.get_setup_tutorial_video(),
            }
        )

    @extend_schema(
        tags=["Dashboard — Config"],
        request=SetupVideoUpdateSerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    def put(self, request):
        from shared.integrations_service import StaffIntegrationsService

        serializer = SetupVideoUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        vd = serializer.validated_data
        try:
            saved = StaffIntegrationsService.save_setup_tutorial_video(
                request.user,
                video_url=vd["video_url"],
                title=vd.get("title") or "",
                description=vd.get("description") or "",
                enabled=True if vd.get("enabled") is None else bool(vd["enabled"]),
                source_type="link",
            )
        except ValueError as exc:
            raise DomainHttpError(400, str(exc))
        try:
            from apps.notifications.realtime.websocket import notify_teacher

            notify_teacher(
                "dashboard_updated",
                {"section": "config", "action": "setup_video_updated"},
            )
        except Exception:
            pass
        return Response({"ok": True, "setup_video": saved})

    @extend_schema(tags=["Dashboard — Config"], responses={200: OpenApiTypes.OBJECT})
    def delete(self, request):
        from shared.integrations_service import StaffIntegrationsService

        res = StaffIntegrationsService.delete_setup_tutorial_video(request.user)
        try:
            from apps.notifications.realtime.websocket import notify_teacher

            notify_teacher(
                "dashboard_updated",
                {"section": "config", "action": "setup_video_updated"},
            )
        except Exception:
            pass
        return Response(res)


class ConfigSetupVideoUploadSignatureView(_ProgrammerConfigView):
    @extend_schema(tags=["Dashboard — Config"], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        from shared.integrations_service import StaffIntegrationsService

        return Response(StaffIntegrationsService.get_setup_video_upload_signature())


class ConfigSetupVideoUploadView(_ProgrammerConfigView):
    parser_classes = [MultiPartParser, FormParser]

    @extend_schema(
        tags=["Dashboard — Config"], request=None, responses={200: OpenApiTypes.OBJECT}
    )
    def post(self, request):
        from shared.integrations_service import StaffIntegrationsService

        uploaded = request.FILES.get("file")
        if not uploaded:
            raise DomainHttpError(400, "Arquivo de vídeo obrigatório.")
        try:
            saved = StaffIntegrationsService.upload_setup_tutorial_video_streaming(
                request.user,
                uploaded_file=uploaded,
                title=str(request.data.get("title") or ""),
                description=str(request.data.get("description") or ""),
            )
        except ValueError as exc:
            raise DomainHttpError(400, str(exc))
        try:
            from apps.notifications.realtime.websocket import notify_teacher

            notify_teacher(
                "dashboard_updated",
                {"section": "config", "action": "setup_video_updated"},
            )
        except Exception:
            pass
        return Response({"ok": True, "setup_video": saved})


class ConfigPromptsListView(_StaffConfigView):
    @extend_schema(tags=["Dashboard — Config"], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        from shared.cache import sync_cache_get, sync_cache_set
        from shared.prompt_manager import PromptManager

        cached = sync_cache_get("dashboard_config_prompts_v1")
        if isinstance(cached, dict):
            return Response(cached)

        prompts = PromptManager.list_prompts()
        res = {
            "prompts_dir": PromptManager._get_prompts_dir(),
            "count": len(prompts),
            "prompts": prompts,
        }
        sync_cache_set("dashboard_config_prompts_v1", res, ttl=600)
        return Response(res)


class ConfigPromptDetailView(_StaffConfigView):
    @extend_schema(
        tags=["Dashboard — Config"],
        request=PromptUpdateSerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    def put(self, request, prompt_name: str):
        from shared.cache import invalidate_prompts_cache
        from shared.prompt_manager import PromptManager

        serializer = PromptUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            updated = PromptManager.save_prompt(
                prompt_name=prompt_name,
                new_content=serializer.validated_data["content"],
                updated_by=request.user.username,
            )
            invalidate_prompts_cache()
            try:
                from apps.notifications.realtime.websocket import notify_teacher

                notify_teacher(
                    "dashboard_updated",
                    {"section": "prompts", "action": "updated", "name": prompt_name},
                )
            except Exception:
                pass
            return Response({"success": True, "prompt": updated})
        except FileNotFoundError as exc:
            raise DomainHttpError(404, str(exc))
        except ValueError as exc:
            raise DomainHttpError(400, str(exc))
        except RuntimeError as exc:
            raise DomainHttpError(500, str(exc))


class ConfigPromptResetView(_StaffConfigView):
    @extend_schema(
        tags=["Dashboard — Config"], request=None, responses={200: OpenApiTypes.OBJECT}
    )
    def post(self, request, prompt_name: str):
        from shared.cache import invalidate_prompts_cache
        from shared.prompt_manager import PromptManager

        try:
            restored = PromptManager.reset_prompt(
                prompt_name=prompt_name, updated_by=request.user.username
            )
            invalidate_prompts_cache()
            try:
                from apps.notifications.realtime.websocket import notify_teacher

                notify_teacher(
                    "dashboard_updated",
                    {"section": "prompts", "action": "reset", "name": prompt_name},
                )
            except Exception:
                pass
            return Response({"success": True, "prompt": restored})
        except FileNotFoundError as exc:
            raise DomainHttpError(404, str(exc))
        except ValueError as exc:
            raise DomainHttpError(400, str(exc))


class ConfigCalendarTestView(_StaffConfigView):
    @extend_schema(
        tags=["Dashboard — Config"],
        request=CalendarTestSerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        from shared.integrations_service import StaffIntegrationsService

        serializer = CalendarTestSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        vd = serializer.validated_data
        return Response(
            StaffIntegrationsService.test_google_calendar_connection(
                request.user,
                override_url=vd.get("ical_url"),
                days_ahead=int(vd.get("days_ahead") or 7),
            )
        )


class ConfigCalendarUpcomingView(_StaffConfigView):
    @extend_schema(tags=["Dashboard — Config"], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        from shared.integrations_service import StaffIntegrationsService

        try:
            days_ahead = int(request.GET.get("days_ahead") or 7)
        except (TypeError, ValueError):
            days_ahead = 7
        return Response(
            StaffIntegrationsService.get_upcoming_calendar_classes(
                request.user, days_ahead=days_ahead
            )
        )


class ConfigConnectionsManualView(_StaffConfigView):
    @extend_schema(tags=["Dashboard — Config"], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        from shared.agent_phase2_service import build_connections_manual

        return Response({"ok": True, "sections": build_connections_manual()})
