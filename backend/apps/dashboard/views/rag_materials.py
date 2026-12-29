from drf_spectacular.utils import OpenApiTypes, extend_schema
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.authentication.authentication import JWTAuthentication
from apps.authentication.permissions import IsProgrammer, IsTeacherOrStaff
from apps.dashboard.serializers import (
    RagDriveFoldersSerializer,
    RagDriveSyncSerializer,
    RagMaterialSyncSerializer,
    RagMaterialUpdateSerializer,
    RagTestQuerySerializer,
)
from shared.exceptions import DomainHttpError


class _ProgrammerRagView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsProgrammer]


class _StaffRagView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]


class RagMaterialsListCreateView(_ProgrammerRagView):
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    @extend_schema(tags=["Dashboard — RAG"], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        from apps.dashboard.rag import RagMaterialsService

        active_only = str(request.GET.get("active_only") or "").strip().lower() in (
            "true",
            "1",
            "yes",
        )
        return Response(
            RagMaterialsService.list_materials(
                source=request.GET.get("source") or None,
                search=request.GET.get("search") or None,
                active_only=active_only,
                user=request.user,
            )
        )

    @extend_schema(
        tags=["Dashboard — RAG"], request=None, responses={200: OpenApiTypes.OBJECT}
    )
    def post(self, request):
        from apps.dashboard.rag import RagMaterialsService

        try:
            material = RagMaterialsService.create_material(
                title=str(request.data.get("title") or ""),
                source=str(request.data.get("source") or "LOCAL_UPLOAD"),
                uploaded_file=request.FILES.get("file"),
                text_content=request.data.get("text_content"),
                file_url=request.data.get("file_url"),
                cefr_level=request.data.get("cefr_level"),
                notes=request.data.get("notes"),
                created_by=request.user.username,
            )
            return Response({"success": True, "material": material})
        except ValueError as exc:
            raise DomainHttpError(400, str(exc))


class RagMaterialsSyncView(_ProgrammerRagView):
    @extend_schema(
        tags=["Dashboard — RAG"],
        request=RagMaterialSyncSerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        from apps.dashboard.rag import RagMaterialsService

        serializer = RagMaterialSyncSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        vd = serializer.validated_data
        result = RagMaterialsService.sync_all(
            user=request.user,
            include_notion=bool(vd.get("include_notion", True)),
            include_drive=bool(vd.get("include_drive", True)),
        )
        return Response({"success": True, **result})


class RagMaterialsTestQueryView(_ProgrammerRagView):
    @extend_schema(
        tags=["Dashboard — RAG"],
        request=RagTestQuerySerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        from apps.dashboard.rag import RagMaterialsService

        serializer = RagTestQuerySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        vd = serializer.validated_data
        return Response(
            RagMaterialsService.test_query(
                query=vd["query"], top_k=int(vd.get("top_k", 5))
            )
        )


class RagDriveConfigView(_StaffRagView):
    @extend_schema(tags=["Dashboard — RAG"], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        from apps.dashboard.rag import RagMaterialsService

        return Response(RagMaterialsService.get_drive_config())


class RagDriveFoldersView(_ProgrammerRagView):
    @extend_schema(
        tags=["Dashboard — RAG"],
        request=RagDriveFoldersSerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        from apps.dashboard.rag import RagMaterialsService

        serializer = RagDriveFoldersSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        vd = serializer.validated_data
        try:
            return Response(
                RagMaterialsService.list_drive_subfolders(
                    folder_url_or_id=vd.get("folder_url"),
                    save_selection=vd.get("selected_folder_ids"),
                )
            )
        except PermissionError as exc:
            raise DomainHttpError(403, str(exc))
        except Exception as exc:
            raise DomainHttpError(
                400, f"Não foi possível listar a pasta do Google Drive: {exc}"
            )


class RagDriveSyncView(_StaffRagView):
    @extend_schema(
        tags=["Dashboard — RAG"],
        request=RagDriveSyncSerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        from apps.dashboard.rag import RagMaterialsService

        serializer = RagDriveSyncSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        vd = serializer.validated_data
        return Response(
            RagMaterialsService.start_drive_sync_job(
                folder_url_or_id=vd.get("folder_url"),
                selected_folder_ids=vd.get("selected_folder_ids"),
                max_files=int(vd.get("max_files", 120)),
                force_reindex=bool(vd.get("force_reindex", False)),
            )
        )


class RagDriveSyncStatusView(_StaffRagView):
    @extend_schema(tags=["Dashboard — RAG"], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        from apps.dashboard.rag import RagMaterialsService

        return Response({"job": RagMaterialsService.get_drive_sync_status()})


class RagMaterialDetailView(_ProgrammerRagView):
    @extend_schema(
        tags=["Dashboard — RAG"],
        request=RagMaterialUpdateSerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    def put(self, request, material_id: str):
        from apps.dashboard.rag import RagMaterialsService

        serializer = RagMaterialUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        vd = serializer.validated_data
        try:
            updated = RagMaterialsService.update_material(
                material_id=material_id,
                title=vd.get("title"),
                source=vd.get("source"),
                is_active=vd.get("is_active"),
                cefr_level=vd.get("cefr_level"),
                notes=vd.get("notes"),
                text_content=vd.get("text_content"),
                file_url=vd.get("file_url"),
                reindex=bool(vd.get("reindex", False)),
                user=request.user,
            )
            return Response({"success": True, "material": updated})
        except LookupError as exc:
            raise DomainHttpError(404, str(exc))
        except ValueError as exc:
            raise DomainHttpError(400, str(exc))

    @extend_schema(tags=["Dashboard — RAG"], responses={200: OpenApiTypes.OBJECT})
    def delete(self, request, material_id: str):
        from apps.dashboard.rag import RagMaterialsService

        try:
            return Response(
                RagMaterialsService.delete_material(material_id=material_id)
            )
        except LookupError as exc:
            raise DomainHttpError(404, str(exc))


class RagMaterialReindexView(_ProgrammerRagView):
    @extend_schema(
        tags=["Dashboard — RAG"], request=None, responses={200: OpenApiTypes.OBJECT}
    )
    def post(self, request, material_id: str):
        from apps.dashboard.rag import RagMaterialsService

        try:
            updated = RagMaterialsService.reindex_material(
                material_id=material_id, user=request.user
            )
            return Response({"success": True, "material": updated})
        except LookupError as exc:
            raise DomainHttpError(404, str(exc))
