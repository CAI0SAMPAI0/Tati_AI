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


@dashboard_router.get("/rag-materials", auth=auth_required)
def list_rag_materials(
    request: HttpRequest,
    source: Optional[str] = None,
    search: Optional[str] = None,
    active_only: bool = False,
):
    """
    Lista todos os materiais de RAG & Conhecimento cadastrados (CEFR, Drive, Notion, Uploads)
    com estatísticas agregadas e cache invalidado automaticamente.
    """
    staff = require_programmer_user(request)
    from apps.dashboard.rag import RagMaterialsService

    return RagMaterialsService.list_materials(
        source=source,
        search=search,
        active_only=active_only,
        user=staff,
    )


@dashboard_router.post("/rag-materials", auth=auth_required)
def create_rag_material(
    request: HttpRequest,
    title: str = Form(""),
    source: str = Form("LOCAL_UPLOAD"),
    text_content: Optional[str] = Form(None),
    file_url: Optional[str] = Form(None),
    cefr_level: Optional[str] = Form(None),
    notes: Optional[str] = Form(None),
    file: Optional[UploadedFile] = File(None),
):
    """
    Adiciona um novo material ao RAG (upload de PDF/TXT/MD/PPTX/DOCX ou nota textual)
    e vetoriza imediatamente seus chunks no VectorStore.
    """
    staff = require_programmer_user(request)
    from apps.dashboard.rag import RagMaterialsService

    try:
        material = RagMaterialsService.create_material(
            title=title,
            source=source,
            uploaded_file=file,
            text_content=text_content,
            file_url=file_url,
            cefr_level=cefr_level,
            notes=notes,
            created_by=staff.username,
        )
        return {"success": True, "material": material}
    except ValueError as exc:
        raise HttpError(400, str(exc))


@dashboard_router.post("/rag-materials/sync", auth=auth_required)
@dashboard_router.post("/rag-materials/sync-sources", auth=auth_required)
def sync_rag_materials(
    request: HttpRequest,
    payload: Optional[RagMaterialSyncIn] = None,
):
    """
    Sincroniza materiais existentes (VectorStore, CEFR References & Modules, Google Drive mirror
    e páginas selecionadas do Notion) para a base de gestão RAG.
    """
    staff = require_programmer_user(request)
    from apps.dashboard.rag import RagMaterialsService

    include_notion = payload.include_notion if payload is not None else True
    include_drive = payload.include_drive if payload is not None else True
    result = RagMaterialsService.sync_all(
        user=staff,
        include_notion=include_notion,
        include_drive=include_drive,
    )
    return {"success": True, **result}


@dashboard_router.post("/rag-materials/test-query", auth=auth_required)
def test_rag_query(request: HttpRequest, payload: RagTestQueryIn):
    """
    Testa uma pergunta de aluno diretamente no índice vetorial RAG e retorna
    os chunks recuperados com scores de similaridade e citações.
    """
    require_programmer_user(request)
    from apps.dashboard.rag import RagMaterialsService

    return RagMaterialsService.test_query(query=payload.query, top_k=payload.top_k)


@dashboard_router.get("/rag-materials/drive/config", auth=auth_required)
def get_rag_drive_config(request: HttpRequest):
    """
    Retorna a configuração persistida da pasta Google Drive do RAG, subpastas em cache e status do job.
    """
    require_staff_user(request)
    from apps.dashboard.rag import RagMaterialsService

    return RagMaterialsService.get_drive_config()


@dashboard_router.post("/rag-materials/drive/folders", auth=auth_required)
def load_rag_drive_folders(request: HttpRequest, payload: RagDriveFoldersIn):
    """
    Lista ao vivo as subpastas de uma pasta pública do Google Drive (bloqueando PESSOAIS automaticamente)
    e persiste a seleção escolhida para indexação streaming.
    """
    require_programmer_user(request)
    from apps.dashboard.rag import RagMaterialsService

    try:
        return RagMaterialsService.list_drive_subfolders(
            folder_url_or_id=payload.folder_url,
            save_selection=payload.selected_folder_ids,
        )
    except PermissionError as exc:
        raise HttpError(403, str(exc))
    except Exception as exc:
        raise HttpError(400, f"Não foi possível listar a pasta do Google Drive: {exc}")


@dashboard_router.post("/rag-materials/drive/sync", auth=auth_required)
def start_rag_drive_sync(request: HttpRequest, payload: RagDriveSyncIn):
    """
    Inicia em segundo plano a indexação streaming das subpastas selecionadas do Google Drive
    para o PostgreSQL pgvector (rag_chunks), preservando citações por página do PDF.
    """
    require_staff_user(request)
    from apps.dashboard.rag import RagMaterialsService

    return RagMaterialsService.start_drive_sync_job(
        folder_url_or_id=payload.folder_url,
        selected_folder_ids=payload.selected_folder_ids,
        max_files=payload.max_files,
        force_reindex=payload.force_reindex,
    )


@dashboard_router.get("/rag-materials/drive/sync-status", auth=auth_required)
def get_rag_drive_sync_status(request: HttpRequest):
    """
    Retorna o progresso ao vivo da sincronização streaming do Google Drive.
    """
    require_staff_user(request)
    from apps.dashboard.rag import RagMaterialsService

    return {"job": RagMaterialsService.get_drive_sync_status()}


@dashboard_router.put("/rag-materials/{material_id}", auth=auth_required)
def update_rag_material(
    request: HttpRequest,
    material_id: str,
    payload: RagMaterialUpdateIn,
):
    """
    Edita título, origem, metadados, conteúdo textual ou ativa/pausa um material no índice RAG.
    """
    staff = require_programmer_user(request)
    from apps.dashboard.rag import RagMaterialsService

    try:
        updated = RagMaterialsService.update_material(
            material_id=material_id,
            title=payload.title,
            source=payload.source,
            is_active=payload.is_active,
            cefr_level=payload.cefr_level,
            notes=payload.notes,
            text_content=payload.text_content,
            file_url=payload.file_url,
            reindex=payload.reindex,
            user=staff,
        )
        return {"success": True, "material": updated}
    except LookupError as exc:
        raise HttpError(404, str(exc))
    except ValueError as exc:
        raise HttpError(400, str(exc))


@dashboard_router.post("/rag-materials/{material_id}/reindex", auth=auth_required)
def reindex_rag_material(request: HttpRequest, material_id: str):
    """
    Remove chunks antigos e re-indexa os vetores de um material específico no RAG.
    """
    staff = require_programmer_user(request)
    from apps.dashboard.rag import RagMaterialsService

    try:
        updated = RagMaterialsService.reindex_material(material_id=material_id, user=staff)
        return {"success": True, "material": updated}
    except LookupError as exc:
        raise HttpError(404, str(exc))


@dashboard_router.delete("/rag-materials/{material_id}", auth=auth_required)
def delete_rag_material(request: HttpRequest, material_id: str):
    """
    Remove um material RAG da base de gestão e expulsa seus vetores correspondentes do VectorStore.
    """
    require_programmer_user(request)
    from apps.dashboard.rag import RagMaterialsService

    try:
        return RagMaterialsService.delete_material(material_id=material_id)
    except LookupError as exc:
        raise HttpError(404, str(exc))

