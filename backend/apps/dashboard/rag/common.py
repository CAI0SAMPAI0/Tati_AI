import logging
import os
import re
import threading
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from django.conf import settings
from django.db.models import Q

from apps.dashboard.models import (
    RagChunk,
    RagDriveConfig,
    RagMaterial,
    RagMaterialSource,
)
from shared.cache import (
    get_cache_version,
    invalidate_rag_materials_cache,
    make_cache_segment,
    sync_cache_get,
    sync_cache_set,
)

logger = logging.getLogger(__name__)

DRIVE_SYNC_STATUS_CACHE_KEY = "rag_drive_sync_status_v1"


_DRIVE_SYNC_LOCK = threading.Lock()
_DRIVE_SYNC_IN_MEMORY_STATUS: Dict[str, Any] = {
    "status": "idle",
    "running": False,
}


ALLOWED_UPLOAD_EXTENSIONS = {".pdf", ".txt", ".md", ".pptx", ".ppt", ".docx"}


MAX_UPLOAD_SIZE_BYTES = (
    int(os.getenv("RAG_MAX_UPLOAD_MB", "300")) * 1024 * 1024
)  # 300 MB


VALID_SOURCES = {choice.value for choice in RagMaterialSource}


def _safe_filename(filename: str) -> str:
    base = os.path.basename(filename or "document.txt").strip()
    base = re.sub(r"[^A-Za-z0-9._-]+", "_", base)
    return base[:140] or "document.txt"


def _broadcast_rag_update(action: str, extra: Optional[Dict[str, Any]] = None) -> None:
    try:
        from apps.notifications.realtime.websocket import notify_teacher

        payload: Dict[str, Any] = {"section": "rag_materials", "action": action}
        if extra:
            payload.update(extra)
        notify_teacher("dashboard_updated", payload)
    except Exception:
        pass


def _serialize_material(m: RagMaterial) -> Dict[str, Any]:
    meta = m.metadata_info if isinstance(m.metadata_info, dict) else {}
    return {
        "id": str(m.id),
        "title": m.title,
        "source": m.source,
        "source_label": m.get_source_display(),
        "source_identifier": m.source_identifier or "",
        "file_url": m.file_url or "",
        "file_size": int(m.file_size or 0),
        "chunk_count": int(m.chunk_count or 0),
        "is_active": bool(m.is_active),
        "cefr_level": meta.get("cefr_level") or meta.get("level") or "",
        "doc_type": meta.get("doc_type") or meta.get("file_type") or "",
        "notes": meta.get("notes") or meta.get("description") or "",
        "has_text_content": bool(meta.get("content_text")),
        "text_content": meta.get("content_text") or "",
        "metadata_info": meta,
        "created_at": m.created_at.isoformat() if m.created_at else None,
        "updated_at": m.updated_at.isoformat() if m.updated_at else None,
    }


def _get_rag_service():
    from apps.chat.rag import rag_service

    return rag_service


def _infer_source_from_vector_path(source_str: str) -> str:
    low = (source_str or "").lower()
    if low.startswith("notion:") or "notion.so" in low:
        return RagMaterialSource.NOTION
    if "drive_mirror" in low or "drive_downloads" in low or "google_drive" in low:
        return RagMaterialSource.GOOGLE_DRIVE
    if "rag_materials" in low or low.startswith("manual:"):
        return RagMaterialSource.LOCAL_UPLOAD
    return RagMaterialSource.CEFR


def _build_module_text(mod) -> str:
    parts: List[str] = [f"CEFR Module: {mod.title}"]
    levels = (
        mod.levels
        if isinstance(mod.levels, list) and mod.levels
        else ([mod.level] if mod.level else [])
    )
    if levels:
        parts.append(f"CEFR Levels: {', '.join(str(lv) for lv in levels)}")
    if mod.description:
        parts.append(f"Description: {mod.description}")

    cards = mod.flashcards if isinstance(mod.flashcards, list) else []
    if cards:
        parts.append("Flashcards & Key Concepts:")
        for idx, card in enumerate(cards[:60], start=1):
            if not isinstance(card, dict):
                continue
            front = str(card.get("front") or "").strip()
            back = str(card.get("back") or "").strip()
            explanation = str(card.get("explanation") or "").strip()
            topic = str(card.get("topic") or "").strip()
            line = f"{idx}. {front}"
            if back:
                line += f" — {back}"
            if explanation:
                line += f" ({explanation})"
            if topic:
                line += f" [Topic: {topic}]"
            if front or explanation:
                parts.append(line)
    return "\n".join(parts).strip()
