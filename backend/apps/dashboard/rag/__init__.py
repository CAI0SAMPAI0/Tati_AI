from .common import (
    ALLOWED_UPLOAD_EXTENSIONS,
    DRIVE_SYNC_STATUS_CACHE_KEY,
    MAX_UPLOAD_SIZE_BYTES,
    VALID_SOURCES,
    _broadcast_rag_update,
    _build_module_text,
    _get_rag_service,
    _infer_source_from_vector_path,
    _safe_filename,
    _serialize_material,
)
from .drive_sync import RagDriveSyncMixin
from .materials import RagMaterialsCrudMixin


class RagMaterialsService(RagMaterialsCrudMixin, RagDriveSyncMixin):
    """Fachada unificada para gestão de materiais RAG e sincronização Google Drive."""


ExistingMaterialsSyncService = RagMaterialsService

__all__ = [
    "RagMaterialsService",
    "ExistingMaterialsSyncService",
    "RagMaterialsCrudMixin",
    "RagDriveSyncMixin",
    "DRIVE_SYNC_STATUS_CACHE_KEY",
    "ALLOWED_UPLOAD_EXTENSIONS",
    "MAX_UPLOAD_SIZE_BYTES",
    "VALID_SOURCES",
    "_safe_filename",
    "_broadcast_rag_update",
    "_serialize_material",
    "_get_rag_service",
    "_infer_source_from_vector_path",
    "_build_module_text",
]
