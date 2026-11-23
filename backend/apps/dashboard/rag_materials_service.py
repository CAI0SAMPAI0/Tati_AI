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

from apps.dashboard.models import RagChunk, RagDriveConfig, RagMaterial, RagMaterialSource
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
MAX_UPLOAD_SIZE_BYTES = int(os.getenv("RAG_MAX_UPLOAD_MB", "300")) * 1024 * 1024  # 300 MB
VALID_SOURCES = {choice.value for choice in RagMaterialSource}


def _safe_filename(filename: str) -> str:
    base = os.path.basename(filename or "document.txt").strip()
    base = re.sub(r"[^A-Za-z0-9._-]+", "_", base)
    return base[:140] or "document.txt"


def _broadcast_rag_update(action: str, extra: Optional[Dict[str, Any]] = None) -> None:
    try:
        from apps.notifications.websocket import notify_teacher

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
    levels = mod.levels if isinstance(mod.levels, list) and mod.levels else ([mod.level] if mod.level else [])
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


class RagMaterialsService:
    """
    Serviço unificado de gestão, ingestão vetorial, sincronização e consulta
    dos materiais de RAG & Conhecimento da Teacher Tatiana.
    """

    @classmethod
    def _rag_storage_dir(cls) -> str:
        media_root = getattr(settings, "MEDIA_ROOT", "/app/media")
        path = os.path.join(str(media_root), "rag_materials")
        os.makedirs(path, exist_ok=True)
        return path

    @classmethod
    def _compute_stats(cls) -> Dict[str, Any]:
        all_rows = list(RagMaterial.objects.values("source", "is_active", "chunk_count"))
        by_source: Dict[str, int] = {
            RagMaterialSource.CEFR: 0,
            RagMaterialSource.GOOGLE_DRIVE: 0,
            RagMaterialSource.NOTION: 0,
            RagMaterialSource.LOCAL_UPLOAD: 0,
        }
        active_count = 0
        total_chunks = 0
        for row in all_rows:
            src = row["source"]
            if src in by_source:
                by_source[src] += 1
            if row["is_active"]:
                active_count += 1
                total_chunks += int(row["chunk_count"] or 0)

        try:
            vs_chunks = _get_rag_service().vector_store.count_total_active_chunks()
        except Exception:
            vs_chunks = total_chunks

        return {
            "total": len(all_rows),
            "active": active_count,
            "inactive": len(all_rows) - active_count,
            "total_chunks": total_chunks,
            "vector_store_chunks": vs_chunks,
            "by_source": by_source,
        }

    @classmethod
    def list_materials(
        cls,
        source: Optional[str] = None,
        search: Optional[str] = None,
        active_only: bool = False,
        user=None,
    ) -> Dict[str, Any]:
        # Primeiro acesso com tabela vazia: popula automaticamente o acervo já existente
        if not RagMaterial.objects.exists():
            try:
                cls.sync_all(user=user, include_notion=False, include_drive=True, broadcast=False)
            except Exception as exc:
                logger.warning(f"[RagMaterials] Auto-sync inicial falhou: {exc}")

        ver = get_cache_version("dashboard_rag_materials_ver")
        src_norm = (source or "ALL").strip().upper()
        q_norm = (search or "").strip()
        cache_key = (
            f"dashboard_rag_materials_v{ver}_"
            f"{make_cache_segment(src_norm)}_"
            f"{make_cache_segment(q_norm)}_"
            f"{'1' if active_only else '0'}"
        )
        cached = sync_cache_get(cache_key)
        if isinstance(cached, dict):
            return cached

        qs = RagMaterial.objects.all()
        if src_norm and src_norm != "ALL" and src_norm in VALID_SOURCES:
            qs = qs.filter(source=src_norm)
        if active_only:
            qs = qs.filter(is_active=True)
        if q_norm:
            qs = qs.filter(
                Q(title__icontains=q_norm)
                | Q(source_identifier__icontains=q_norm)
                | Q(file_url__icontains=q_norm)
            )

        materials = [_serialize_material(m) for m in qs[:500]]
        payload = {
            "materials": materials,
            "total": len(materials),
            "stats": cls._compute_stats(),
        }
        sync_cache_set(cache_key, payload, ttl=60)
        return payload

    @classmethod
    def _ingest_material_record(cls, material: RagMaterial, user=None) -> int:
        rag = _get_rag_service()
        meta = dict(material.metadata_info) if isinstance(material.metadata_info, dict) else {}
        extra_meta = {
            "material_id": str(material.id),
            "rag_source": material.source,
            "source_identifier": material.source_identifier or "",
            "cefr_level": meta.get("cefr_level") or meta.get("level") or "",
        }

        # Remove chunks antigos antes de re-indexar para evitar duplicatas
        rag.remove_material_chunks(
            material_id=str(material.id),
            source=material.source_identifier or meta.get("local_path"),
        )

        if not material.is_active:
            return 0

        # 1. Conteúdo textual / Markdown salvo no registro
        content_text = str(meta.get("content_text") or "").strip()
        if content_text:
            return rag.ingest_text(
                text=content_text,
                title=material.title,
                source=material.source_identifier or f"manual:{material.id}",
                doc_type=meta.get("doc_type") or "md",
                extra_metadata=extra_meta,
            )

        # 2. Arquivo físico em disco (upload local ou Drive mirror)
        local_path = meta.get("local_path") or meta.get("path")
        if local_path and os.path.exists(str(local_path)):
            return rag.ingest_document(
                str(local_path),
                title=material.title,
                extra_metadata=extra_meta,
            )

        # 3. Módulo CEFR (Flashcards)
        kind = meta.get("kind")
        if kind == "cefr_module" and meta.get("module_id"):
            try:
                from apps.activities.models import Module

                mod = Module.objects.filter(id=meta["module_id"]).first()
                if mod:
                    mod_text = _build_module_text(mod)
                    return rag.ingest_text(
                        text=mod_text,
                        title=material.title,
                        source=material.source_identifier or f"cefr_module:{mod.id}",
                        doc_type="cefr_module",
                        extra_metadata=extra_meta,
                    )
            except Exception as exc:
                logger.warning(f"[RagMaterials] Erro ao indexar módulo CEFR {meta.get('module_id')}: {exc}")

        # 4. Página do Notion (se o usuário tiver token configurado)
        if material.source == RagMaterialSource.NOTION and meta.get("notion_page_id") and user is not None:
            try:
                from shared.integrations_service import IntegrationsConfigService
                from shared.notion_client import NotionClient

                token = IntegrationsConfigService.get_decrypted_secret(user, "notion_api_token")
                if token:
                    page_data = NotionClient.read_page_content(token, str(meta["notion_page_id"]))
                    md_text = str(page_data.get("content") or page_data.get("markdown") or "").strip()
                    if md_text:
                        return rag.ingest_text(
                            text=md_text,
                            title=material.title,
                            source=material.source_identifier or f"notion:{meta['notion_page_id']}",
                            doc_type="notion",
                            extra_metadata=extra_meta,
                        )
            except Exception as exc:
                logger.warning(f"[RagMaterials] Erro ao re-indexar página Notion {meta.get('notion_page_id')}: {exc}")

        # 5. Arquivo hospedado no Google Drive público (streaming -> rag_chunks / pgvector)
        if kind == "google_drive_public" and meta.get("drive_file_id"):
            from apps.chat.rag.drive_ingest import PublicDriveCrawler
            from apps.chat.rag.ingestion import DocumentIngestion

            tmp_path = None
            try:
                fname = meta.get("original_filename") or f"{material.title}.pdf"
                tmp_path, fsize = PublicDriveCrawler.download_file_to_temp(
                    str(meta["drive_file_id"]),
                    fname,
                )
                extractor = DocumentIngestion(vector_store=None)
                doc_chunks = extractor.ingest_file(
                    tmp_path,
                    title=material.title,
                    extra_metadata={
                        **extra_meta,
                        "drive_file_id": str(meta["drive_file_id"]),
                        "drive_url": material.file_url or "",
                        "folder_path": meta.get("folder_path") or "",
                    },
                )
                for c in doc_chunks:
                    c.source = material.source_identifier or f"gdrive:{meta['drive_file_id']}"
                material.file_size = fsize
                return rag.vector_store.upsert_material_chunks_to_db(material, doc_chunks)
            except Exception as exc:
                logger.warning(f"[RagMaterials] Erro ao re-indexar arquivo Google Drive {meta.get('drive_file_id')}: {exc}")
                return int(material.chunk_count or 0)
            finally:
                if tmp_path and os.path.exists(tmp_path):
                    try:
                        os.remove(tmp_path)
                    except Exception:
                        pass

        # 6. Material curricular fundamental (seed) — garante re-seed caso reativado
        if kind == "vector_store_seed":
            raw_seed_text = str(meta.get("seed_snapshot") or "").strip()
            if raw_seed_text:
                return rag.ingest_text(
                    text=raw_seed_text,
                    title=material.title,
                    source=material.source_identifier or f"seed:{material.id}",
                    doc_type=meta.get("doc_type") or "md",
                    extra_metadata=extra_meta,
                )

        # Mantém contagem já conhecida se for referência remota (ex: CEFRReference no Cloudinary)
        return int(meta.get("remote_chunks_indexed") or material.chunk_count or 0)

    @classmethod
    def create_material(
        cls,
        title: str,
        source: str = RagMaterialSource.LOCAL_UPLOAD,
        uploaded_file=None,
        text_content: Optional[str] = None,
        file_url: Optional[str] = None,
        cefr_level: Optional[str] = None,
        notes: Optional[str] = None,
        created_by: Optional[str] = None,
    ) -> Dict[str, Any]:
        from apps.chat.rag.ingestion import DocumentIngestion

        clean_title = (title or "").strip()
        if not clean_title and uploaded_file is not None:
            clean_title = os.path.splitext(os.path.basename(uploaded_file.name or "Material"))[0]
        if not clean_title:
            raise ValueError("Informe um título para o material RAG.")

        src_upper = (source or RagMaterialSource.LOCAL_UPLOAD).strip().upper()
        if src_upper not in VALID_SOURCES:
            src_upper = RagMaterialSource.LOCAL_UPLOAD

        if DocumentIngestion.is_forbidden_path(clean_title):
            raise ValueError("Materiais marcados como PESSOAIS/privados não podem ser indexados no RAG.")

        has_file = uploaded_file is not None
        clean_text = (text_content or "").strip()
        clean_url = (file_url or "").strip()

        if not has_file and not clean_text and not clean_url:
            raise ValueError("Envie um arquivo (PDF, TXT, MD, PPTX, DOCX), um texto ou uma URL.")

        material_id = uuid.uuid4()
        saved_path = None
        saved_url = clean_url or ""
        file_size = 0
        doc_type = "md" if clean_text else "link"
        source_identifier = f"manual:{material_id}"

        if has_file:
            orig_name = getattr(uploaded_file, "name", "material.txt") or "material.txt"
            if DocumentIngestion.is_forbidden_path(orig_name):
                raise ValueError("Arquivos com nome PESSOAIS/privados são bloqueados por política de privacidade.")

            ext = os.path.splitext(orig_name)[1].lower()
            if ext not in ALLOWED_UPLOAD_EXTENSIONS:
                allowed_str = ", ".join(sorted(ALLOWED_UPLOAD_EXTENSIONS))
                raise ValueError(f"Extensão '{ext}' não suportada. Use: {allowed_str}")

            safe_name = f"{material_id.hex[:10]}_{_safe_filename(orig_name)}"
            storage_dir = cls._rag_storage_dir()
            saved_path = os.path.join(storage_dir, safe_name)

            file_size = 0
            try:
                with open(saved_path, "wb") as f:
                    if hasattr(uploaded_file, "chunks"):
                        for chunk in uploaded_file.chunks(chunk_size=1024 * 1024):
                            file_size += len(chunk)
                            if file_size > MAX_UPLOAD_SIZE_BYTES:
                                raise ValueError(
                                    f"Arquivo excede o limite máximo de {MAX_UPLOAD_SIZE_BYTES // (1024 * 1024)} MB."
                                )
                            f.write(chunk)
                    else:
                        raw_bytes = uploaded_file.read()
                        file_size = len(raw_bytes)
                        if file_size > MAX_UPLOAD_SIZE_BYTES:
                            raise ValueError(
                                f"Arquivo excede o limite máximo de {MAX_UPLOAD_SIZE_BYTES // (1024 * 1024)} MB."
                            )
                        f.write(raw_bytes)
            except Exception:
                if os.path.exists(saved_path):
                    try:
                        os.remove(saved_path)
                    except OSError:
                        pass
                raise

            saved_url = saved_url or f"/media/rag_materials/{safe_name}"
            doc_type = ext.lstrip(".")
            source_identifier = f"upload:{safe_name}"
        elif clean_text:
            file_size = len(clean_text.encode("utf-8"))

        metadata_info: Dict[str, Any] = {
            "kind": "local_upload" if has_file else "manual_note",
            "doc_type": doc_type,
            "cefr_level": (cefr_level or "").strip().upper(),
            "notes": (notes or "").strip(),
            "created_by": created_by or "",
        }
        if saved_path:
            metadata_info["local_path"] = saved_path
            metadata_info["original_filename"] = getattr(uploaded_file, "name", "")
        if clean_text:
            metadata_info["content_text"] = clean_text

        material = RagMaterial.objects.create(
            id=material_id,
            title=clean_title[:255],
            source=src_upper,
            source_identifier=source_identifier,
            file_url=saved_url or None,
            file_size=file_size,
            chunk_count=0,
            metadata_info=metadata_info,
            is_active=True,
        )

        indexed_chunks = cls._ingest_material_record(material)
        material.chunk_count = indexed_chunks
        material.save(update_fields=["chunk_count", "updated_at"])

        invalidate_rag_materials_cache()
        _broadcast_rag_update("created", {"id": str(material.id), "title": material.title})
        return _serialize_material(material)

    @classmethod
    def update_material(
        cls,
        material_id: str,
        title: Optional[str] = None,
        source: Optional[str] = None,
        is_active: Optional[bool] = None,
        cefr_level: Optional[str] = None,
        notes: Optional[str] = None,
        text_content: Optional[str] = None,
        file_url: Optional[str] = None,
        reindex: bool = False,
        user=None,
    ) -> Dict[str, Any]:
        material = RagMaterial.objects.filter(id=material_id).first()
        if not material:
            raise LookupError("Material RAG não encontrado.")

        meta = dict(material.metadata_info) if isinstance(material.metadata_info, dict) else {}
        needs_reindex = bool(reindex)
        prev_active = bool(material.is_active)

        if title is not None and title.strip():
            material.title = title.strip()[:255]
        if source is not None:
            src_upper = source.strip().upper()
            if src_upper in VALID_SOURCES:
                material.source = src_upper
        if file_url is not None:
            material.file_url = file_url.strip() or None
        if cefr_level is not None:
            meta["cefr_level"] = cefr_level.strip().upper()
        if notes is not None:
            meta["notes"] = notes.strip()
        if text_content is not None:
            clean_txt = text_content.strip()
            meta["content_text"] = clean_txt
            material.file_size = len(clean_txt.encode("utf-8"))
            needs_reindex = True
        if is_active is not None:
            material.is_active = bool(is_active)

        material.metadata_info = meta
        material.save()

        # Sincroniza o índice vetorial quando ativado, pausado ou re-indexado
        has_db_chunks = RagChunk.objects.filter(material=material).exists()
        if prev_active != material.is_active or needs_reindex:
            if not material.is_active:
                if not has_db_chunks:
                    _get_rag_service().remove_material_chunks(
                        material_id=str(material.id),
                        source=material.source_identifier or meta.get("local_path"),
                    )
                    meta["last_indexed_chunk_count"] = material.chunk_count
                    material.metadata_info = meta
                    material.chunk_count = 0
                    material.save(update_fields=["chunk_count", "metadata_info", "updated_at"])
                # Para materiais em `rag_chunks` (Google Drive / pgvector), a busca filtra `is_active=True`
                # em 1ms sem precisar apagar e baixar novamente PDFs de centenas de páginas!
            else:
                if has_db_chunks and not needs_reindex:
                    db_cnt = RagChunk.objects.filter(material=material).count()
                    if material.chunk_count != db_cnt:
                        material.chunk_count = db_cnt
                        material.save(update_fields=["chunk_count", "updated_at"])
                else:
                    new_chunks = cls._ingest_material_record(material, user=user)
                    material.chunk_count = new_chunks
                    material.save(update_fields=["chunk_count", "updated_at"])

        invalidate_rag_materials_cache()
        _broadcast_rag_update("updated", {"id": str(material.id)})
        return _serialize_material(material)

    @classmethod
    def reindex_material(cls, material_id: str, user=None) -> Dict[str, Any]:
        material = RagMaterial.objects.filter(id=material_id).first()
        if not material:
            raise LookupError("Material RAG não encontrado.")

        material.is_active = True
        new_chunks = cls._ingest_material_record(material, user=user)
        material.chunk_count = new_chunks
        material.save(update_fields=["is_active", "chunk_count", "updated_at"])

        invalidate_rag_materials_cache()
        _broadcast_rag_update("reindexed", {"id": str(material.id), "chunk_count": new_chunks})
        return _serialize_material(material)

    @classmethod
    def delete_material(cls, material_id: str) -> Dict[str, Any]:
        material = RagMaterial.objects.filter(id=material_id).first()
        if not material:
            raise LookupError("Material RAG não encontrado.")

        meta = material.metadata_info if isinstance(material.metadata_info, dict) else {}
        removed_chunks = RagChunk.objects.filter(material=material).count()
        try:
            removed_chunks += _get_rag_service().remove_material_chunks(
                material_id=str(material.id),
                source=material.source_identifier or meta.get("local_path"),
            )
        except Exception as exc:
            logger.warning(f"[RagMaterials] Aviso ao remover vetores de {material.id}: {exc}")

        # Remove arquivo local apenas se estiver dentro da pasta gerenciada MEDIA_ROOT/rag_materials
        local_path = meta.get("local_path")
        if local_path:
            try:
                managed_dir = os.path.realpath(cls._rag_storage_dir())
                real_file = os.path.realpath(str(local_path))
                if real_file.startswith(managed_dir + os.sep) and os.path.isfile(real_file):
                    os.remove(real_file)
            except Exception as exc:
                logger.warning(f"[RagMaterials] Aviso ao excluir arquivo local {local_path}: {exc}")

        title = material.title
        material.delete()
        invalidate_rag_materials_cache()
        _broadcast_rag_update("deleted", {"id": str(material_id), "title": title})
        return {
            "success": True,
            "message": f"Material '{title}' removido com sucesso.",
            "removed_chunks": removed_chunks,
        }

    @classmethod
    def test_query(cls, query: str, top_k: int = 5) -> Dict[str, Any]:
        rag = _get_rag_service()
        total_indexed = rag.vector_store.count_total_active_chunks()
        q = (query or "").strip()
        if not q:
            return {"query": "", "results": [], "total_indexed_chunks": total_indexed}
        res = rag.query(
            q,
            top_k=max(1, min(int(top_k or 5), 10)),
            score_threshold=0.10,
            use_cache=False,
        )
        items = []
        for r in res.get("results", []):
            items.append(
                {
                    "title": r.chunk.title,
                    "source": r.chunk.source,
                    "doc_type": r.chunk.doc_type,
                    "page": r.chunk.page,
                    "score": round(float(r.score), 4),
                    "citation": r.citation,
                    "excerpt": (r.chunk.text or "")[:450],
                    "metadata": r.chunk.metadata or {},
                }
            )
        return {
            "query": q,
            "has_materials": bool(items),
            "results": items,
            "total_indexed_chunks": total_indexed,
        }

    #    GOOGLE DRIVE PUBLIC LINK STREAMING CONNECTOR (20 GB SAFE)

    @classmethod
    def _set_drive_sync_status(cls, status_dict: Dict[str, Any], broadcast: bool = True) -> Dict[str, Any]:
        global _DRIVE_SYNC_IN_MEMORY_STATUS
        _DRIVE_SYNC_IN_MEMORY_STATUS = dict(status_dict)
        sync_cache_set(DRIVE_SYNC_STATUS_CACHE_KEY, status_dict, ttl=3600)
        if broadcast:
            _broadcast_rag_update("drive_sync_progress", {"drive_job": status_dict})
        return status_dict

    @classmethod
    def get_drive_sync_status(cls) -> Dict[str, Any]:
        cached = sync_cache_get(DRIVE_SYNC_STATUS_CACHE_KEY)
        if isinstance(cached, dict):
            return cached
        return dict(_DRIVE_SYNC_IN_MEMORY_STATUS)

    @classmethod
    def _get_or_create_drive_config(cls) -> RagDriveConfig:
        from apps.chat.rag.drive_ingest import (
            DEFAULT_TATIANA_DRIVE_FOLDER_ID,
            DEFAULT_TATIANA_DRIVE_URL,
        )

        cfg, _ = RagDriveConfig.objects.get_or_create(
            id="default",
            defaults={
                "folder_id": DEFAULT_TATIANA_DRIVE_FOLDER_ID,
                "folder_url": DEFAULT_TATIANA_DRIVE_URL,
                "selected_folder_ids": [],
                "cached_subfolders": [],
            },
        )
        return cfg

    @classmethod
    def get_drive_config(cls) -> Dict[str, Any]:
        cfg = cls._get_or_create_drive_config()
        return {
            "folder_id": cfg.folder_id,
            "folder_url": cfg.folder_url,
            "selected_folder_ids": list(cfg.selected_folder_ids or []),
            "subfolders": list(cfg.cached_subfolders or []),
            "last_synced_at": cfg.last_synced_at.isoformat() if cfg.last_synced_at else None,
            "last_sync_summary": cfg.last_sync_summary or {},
            "job": cls.get_drive_sync_status(),
        }

    @classmethod
    def list_drive_subfolders(
        cls,
        folder_url_or_id: Optional[str] = None,
        save_selection: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        from apps.chat.rag.drive_ingest import PublicDriveCrawler, extract_drive_folder_id

        cfg = cls._get_or_create_drive_config()
        raw_input = (folder_url_or_id or "").strip()
        target_id = extract_drive_folder_id(raw_input or cfg.folder_id)
        target_url = (
            raw_input
            if raw_input.startswith("http")
            else f"https://drive.google.com/drive/folders/{target_id}?usp=sharing"
        )

        entries = PublicDriveCrawler.list_folder_entries(target_id)
        folder_entries = [e for e in entries if e["type"] == "folder"]
        root_indexable_files = [e for e in entries if e["type"] == "file" and e["is_indexable"]]

        # Determina subpastas selecionadas (nunca permite selecionar PESSOAIS)
        allowed_ids = {e["id"] for e in folder_entries if not e["is_forbidden"]}
        if save_selection is not None:
            selected = [fid for fid in save_selection if fid in allowed_ids or fid == "__ROOT__"]
        elif cfg.folder_id == target_id and cfg.selected_folder_ids:
            selected = [fid for fid in cfg.selected_folder_ids if fid in allowed_ids or fid == "__ROOT__"]
        else:
            selected = [e["id"] for e in folder_entries if e["recommended"]]
            if root_indexable_files:
                selected.append("__ROOT__")

        cfg.folder_id = target_id
        cfg.folder_url = target_url
        cfg.selected_folder_ids = selected
        cfg.cached_subfolders = folder_entries
        cfg.save()

        return {
            "success": True,
            "folder_id": target_id,
            "folder_url": target_url,
            "subfolders": folder_entries,
            "root_files_count": len(root_indexable_files),
            "selected_folder_ids": selected,
            "blocked_count": sum(1 for e in folder_entries if e["is_forbidden"]),
            "media_skipped_count": sum(1 for e in folder_entries if e["is_media_only"] and not e["is_forbidden"]),
            "job": cls.get_drive_sync_status(),
        }

    @classmethod
    def run_drive_sync(
        cls,
        folder_url_or_id: Optional[str] = None,
        selected_folder_ids: Optional[List[str]] = None,
        max_files: int = 120,
        force_reindex: bool = False,
    ) -> Dict[str, Any]:
        """
        Executa sincronização streaming do Google Drive (0 GB acumulados em disco,
        chunks gravados em `rag_chunks` / PostgreSQL pgvector com página exata do PDF).
        """
        from apps.chat.rag.drive_ingest import PublicDriveCrawler, extract_drive_folder_id
        from apps.chat.rag.ingestion import DocumentIngestion

        cfg = cls._get_or_create_drive_config()
        raw_input = (folder_url_or_id or "").strip()
        target_id = extract_drive_folder_id(raw_input or cfg.folder_id)
        if raw_input:
            cfg.folder_id = target_id
            cfg.folder_url = (
                raw_input
                if raw_input.startswith("http")
                else f"https://drive.google.com/drive/folders/{target_id}?usp=sharing"
            )
        if selected_folder_ids is not None:
            cfg.selected_folder_ids = list(selected_folder_ids)
        cfg.save()

        effective_selected = list(cfg.selected_folder_ids or [])
        started_iso = datetime.now(timezone.utc).isoformat()
        state: Dict[str, Any] = {
            "status": "running",
            "running": True,
            "phase": "discovering",
            "folder_id": target_id,
            "total_discovered": 0,
            "processed": 0,
            "indexed_files": 0,
            "skipped_files": 0,
            "failed_files": 0,
            "total_chunks_added": 0,
            "current_file": "Scanning selected Google Drive folders...",
            "errors": [],
            "started_at": started_iso,
            "finished_at": None,
        }
        cls._set_drive_sync_status(state, broadcast=True)

        try:
            def _on_scan(msg: str) -> None:
                state["current_file"] = msg
                cls._set_drive_sync_status(state, broadcast=False)

            files = PublicDriveCrawler.discover_indexable_files(
                root_folder_id=target_id,
                selected_subfolder_ids=effective_selected or None,
                max_files=max(1, min(int(max_files or 200), 2000)),
                progress_cb=_on_scan,
            )

            state["phase"] = "indexing"
            state["total_discovered"] = len(files)
            state["current_file"] = f"Found {len(files)} indexable document(s)..."
            cls._set_drive_sync_status(state, broadcast=True)

            rag = _get_rag_service()
            extractor = DocumentIngestion(vector_store=None)

            for idx, item in enumerate(files, start=1):
                fid = item["id"]
                fname = item["name"]
                sid = f"gdrive:{fid}"
                title = os.path.splitext(fname)[0].strip()[:255] or fname[:255]

                state["processed"] = idx - 1
                state["current_file"] = f"[{idx}/{len(files)}] {item['folder_path']} / {fname}"
                cls._set_drive_sync_status(state, broadcast=(idx == 1 or idx % 3 == 0))

                existing = RagMaterial.objects.filter(source_identifier=sid).first()
                if existing and not force_reindex:
                    has_chunks = existing.chunk_count > 0 and RagChunk.objects.filter(material=existing).exists()
                    if has_chunks or not existing.is_active:
                        state["skipped_files"] += 1
                        state["processed"] = idx
                        continue

                tmp_path = None
                try:
                    tmp_path, file_size = PublicDriveCrawler.download_file_to_temp(fid, fname)
                    ext = item["extension"].lstrip(".") or "pdf"

                    # Detecta nível CEFR pelo nome do arquivo/pasta se presente
                    level_m = re.search(
                        r"(?:^|[\s_\-.()[\]/])([A-C][1-2])(?:$|[\s_\-.()[\]/])",
                        f"{item['folder_path']} {fname}",
                        re.I,
                    )
                    inferred_level = level_m.group(1).upper() if level_m else ""

                    material, _ = RagMaterial.objects.update_or_create(
                        source_identifier=sid,
                        defaults={
                            "title": title,
                            "source": RagMaterialSource.GOOGLE_DRIVE,
                            "file_url": item["url"],
                            "file_size": file_size,
                            "is_active": True,
                            "metadata_info": {
                                "kind": "google_drive_public",
                                "drive_file_id": fid,
                                "original_filename": fname,
                                "folder_path": item["folder_path"],
                                "relative_path": item["relative_path"],
                                "doc_type": ext,
                                "cefr_level": inferred_level,
                            },
                        },
                    )

                    doc_chunks = extractor.ingest_file(
                        tmp_path,
                        title=material.title,
                        extra_metadata={
                            "material_id": str(material.id),
                            "rag_source": RagMaterialSource.GOOGLE_DRIVE,
                            "source_identifier": sid,
                            "drive_file_id": fid,
                            "drive_url": item["url"],
                            "folder_path": item["folder_path"],
                            "cefr_level": inferred_level,
                        },
                    )
                    for c in doc_chunks:
                        c.source = sid

                    saved_chunks = rag.vector_store.upsert_material_chunks_to_db(material, doc_chunks)
                    material.chunk_count = saved_chunks
                    material.save(update_fields=["chunk_count", "updated_at"])

                    state["indexed_files"] += 1
                    state["total_chunks_added"] += saved_chunks
                    invalidate_rag_materials_cache()
                except Exception as f_exc:
                    state["failed_files"] += 1
                    if len(state["errors"]) < 15:
                        state["errors"].append(f"{fname}: {str(f_exc)[:160]}")
                    logger.warning(f"[DriveRagSync] Erro em '{fname}' ({fid}): {f_exc}")
                finally:
                    if tmp_path and os.path.exists(tmp_path):
                        try:
                            os.remove(tmp_path)
                        except Exception:
                            pass
                    state["processed"] = idx

            finished_iso = datetime.now(timezone.utc).isoformat()
            state["status"] = "completed"
            state["running"] = False
            state["phase"] = "done"
            state["current_file"] = "Google Drive sync completed."
            state["finished_at"] = finished_iso

            cfg.last_synced_at = datetime.now(timezone.utc)
            cfg.last_sync_summary = {
                "total_discovered": state["total_discovered"],
                "indexed_files": state["indexed_files"],
                "skipped_files": state["skipped_files"],
                "failed_files": state["failed_files"],
                "total_chunks_added": state["total_chunks_added"],
                "finished_at": finished_iso,
            }
            cfg.save(update_fields=["last_synced_at", "last_sync_summary", "updated_at"])

            invalidate_rag_materials_cache()
            cls._set_drive_sync_status(state, broadcast=True)
            _broadcast_rag_update("drive_sync_completed", {"summary": cfg.last_sync_summary})
            return state
        except Exception as exc:
            state["status"] = "error"
            state["running"] = False
            state["phase"] = "error"
            state["current_file"] = f"Error: {str(exc)[:220]}"
            state["finished_at"] = datetime.now(timezone.utc).isoformat()
            state["errors"].append(str(exc)[:220])
            cls._set_drive_sync_status(state, broadcast=True)
            return state

    @classmethod
    def start_drive_sync_job(
        cls,
        folder_url_or_id: Optional[str] = None,
        selected_folder_ids: Optional[List[str]] = None,
        max_files: int = 120,
        force_reindex: bool = False,
    ) -> Dict[str, Any]:
        """
        Dispara a sincronização streaming do Google Drive em background:
        - Em produção com Celery worker ativo -> despacha task `sync_google_drive_rag_task`.
        - Em desenvolvimento local sem Celery -> roda em thread daemon limpa para resposta instantânea.
        """
        with _DRIVE_SYNC_LOCK:
            current = cls.get_drive_sync_status()
            if current.get("running"):
                return {
                    "success": True,
                    "already_running": True,
                    "message": "Uma sincronização do Google Drive já está em andamento.",
                    "job": current,
                }

            initial_state = {
                "status": "running",
                "running": True,
                "phase": "queued",
                "folder_id": folder_url_or_id or cls._get_or_create_drive_config().folder_id,
                "total_discovered": 0,
                "processed": 0,
                "indexed_files": 0,
                "skipped_files": 0,
                "failed_files": 0,
                "total_chunks_added": 0,
                "current_file": "Starting Google Drive streaming sync...",
                "errors": [],
                "started_at": datetime.now(timezone.utc).isoformat(),
                "finished_at": None,
            }
            cls._set_drive_sync_status(initial_state, broadcast=True)

        dispatched_celery = False
        use_celery = os.getenv("USE_CELERY", "true").lower() in ("true", "1")
        if use_celery:
            try:
                from app.celery import app as celery_app
                from apps.activities.tasks import sync_google_drive_rag_task

                pong = celery_app.control.inspect(timeout=1.0).ping()
                if pong:
                    sync_google_drive_rag_task.delay(
                        folder_url_or_id=folder_url_or_id,
                        selected_folder_ids=selected_folder_ids,
                        max_files=max_files,
                        force_reindex=force_reindex,
                    )
                    dispatched_celery = True
            except Exception as exc:
                logger.info(f"[DriveRagSync] Celery indisponível ({exc}); executando em background thread.")

        if not dispatched_celery:
            def _bg_worker():
                from django.db import close_old_connections

                try:
                    cls.run_drive_sync(
                        folder_url_or_id=folder_url_or_id,
                        selected_folder_ids=selected_folder_ids,
                        max_files=max_files,
                        force_reindex=force_reindex,
                    )
                finally:
                    try:
                        close_old_connections()
                    except Exception:
                        pass

            t = threading.Thread(target=_bg_worker, daemon=True, name="rag-drive-sync")
            t.start()

        return {
            "success": True,
            "already_running": False,
            "mode": "celery" if dispatched_celery else "background_thread",
            "message": "Sincronização streaming do Google Drive iniciada em segundo plano.",
            "job": cls.get_drive_sync_status(),
        }

    @classmethod
    def sync_all(
        cls,
        user=None,
        include_notion: bool = True,
        include_drive: bool = True,
        broadcast: bool = True,
    ) -> Dict[str, Any]:
        """
        Varre e sincroniza todas as fontes reais de conhecimento já existentes no sistema:
        1. Chunks já vetorizados no VectorStore (guias curriculares fundamentais da Tatiana e uploads prévios)
        2. Referências PDF CEFR (CEFRReference)
        3. Módulos/Baralhos CEFR (Module)
        4. Espelho local / pasta sincronizada do Google Drive (bloqueando PESSOAIS)
        5. Páginas selecionadas do Notion Workspace (quando configurado pelo usuário)
        """
        from apps.chat.rag.ingestion import DocumentIngestion

        rag = _get_rag_service()
        imported_count = 0
        updated_count = 0
        warnings: List[str] = []
        breakdown = {
            "vector_store": 0,
            "cefr_references": 0,
            "cefr_modules": 0,
            "google_drive": 0,
            "notion": 0,
        }

        # 1. Fontes já indexadas no VectorStore (incluindo os 7 guias fundamentais da Tatiana)
        try:
            for item in rag.vector_store.list_indexed_sources():
                src_key = item["source"]
                meta_in = item.get("metadata") or {}
                existing_mid = meta_in.get("material_id")
                if existing_mid and RagMaterial.objects.filter(id=existing_mid).exists():
                    continue

                inferred_source = _infer_source_from_vector_path(src_key)
                # Guarda snapshot do texto dos seeds para permitir pausar e reativar sem perder conteúdo
                seed_texts = [
                    c.text for c in rag.vector_store.chunks if c.source == src_key and c.text
                ]
                defaults = {
                    "title": str(item["title"])[:255],
                    "source": inferred_source,
                    "file_url": None,
                    "file_size": int(item.get("total_chars") or 0),
                    "chunk_count": int(item.get("chunk_count") or 0),
                    "metadata_info": {
                        **meta_in,
                        "kind": "vector_store_seed" if src_key.startswith("materials/") else "vector_store_indexed",
                        "doc_type": item.get("doc_type") or "md",
                        "author": item.get("author") or "Teacher Tatiana Duarte",
                        "seed_snapshot": "\n\n".join(seed_texts)[:12000] if src_key.startswith("materials/") else "",
                    },
                }
                obj, created = RagMaterial.objects.get_or_create(
                    source_identifier=src_key,
                    defaults=defaults,
                )
                # Vincula material_id nos chunks existentes
                touched_chunks = False
                for c in rag.vector_store.chunks:
                    if c.source == src_key and not (c.metadata or {}).get("material_id"):
                        if not isinstance(c.metadata, dict):
                            c.metadata = {}
                        c.metadata["material_id"] = str(obj.id)
                        touched_chunks = True
                if touched_chunks:
                    rag.vector_store._save_to_disk()

                if created:
                    imported_count += 1
                    breakdown["vector_store"] += 1
                elif obj.is_active and obj.chunk_count != int(item.get("chunk_count") or 0):
                    obj.chunk_count = int(item.get("chunk_count") or 0)
                    obj.save(update_fields=["chunk_count", "updated_at"])
                    updated_count += 1
        except Exception as exc:
            logger.warning(f"[RagSync] Falha ao sincronizar VectorStore: {exc}")
            warnings.append(f"VectorStore: {exc}")

        # 2. Referências PDF CEFR existentes (apps.activities.models.CEFRReference)
        try:
            from apps.activities.models import CEFRReference

            for ref in CEFRReference.objects.all():
                sid = f"cefr_ref:{ref.id}"
                chunks_val = int(ref.chunks_indexed or 0)
                obj, created = RagMaterial.objects.get_or_create(
                    source_identifier=sid,
                    defaults={
                        "title": f"[{ref.cefr_level}] {ref.filename}"[:255],
                        "source": RagMaterialSource.CEFR,
                        "file_url": ref.storage_url or None,
                        "file_size": int(ref.file_size or 0),
                        "chunk_count": chunks_val,
                        "metadata_info": {
                            "kind": "cefr_reference",
                            "reference_id": str(ref.id),
                            "cefr_level": ref.cefr_level or "",
                            "file_type": ref.file_type or "pdf",
                            "doc_type": ref.file_type or "pdf",
                            "remote_chunks_indexed": chunks_val,
                        },
                    },
                )
                if created:
                    imported_count += 1
                    breakdown["cefr_references"] += 1
                elif obj.is_active and chunks_val > 0 and obj.chunk_count != chunks_val:
                    obj.chunk_count = chunks_val
                    obj.file_url = ref.storage_url or obj.file_url
                    obj.save(update_fields=["chunk_count", "file_url", "updated_at"])
                    updated_count += 1
        except Exception as exc:
            logger.warning(f"[RagSync] Falha ao sincronizar CEFRReference: {exc}")
            warnings.append(f"CEFRReference: {exc}")

        # 3. Módulos / Baralhos CEFR existentes (apps.activities.models.Module)
        try:
            from apps.activities.models import Module

            for mod in Module.objects.all():
                sid = f"cefr_module:{mod.id}"
                cards = mod.flashcards if isinstance(mod.flashcards, list) else []
                levels = mod.levels if isinstance(mod.levels, list) and mod.levels else ([mod.level] if mod.level else [])
                level_label = ", ".join(str(lv) for lv in levels if lv)
                obj, created = RagMaterial.objects.get_or_create(
                    source_identifier=sid,
                    defaults={
                        "title": f"CEFR Module: {mod.title}"[:255],
                        "source": RagMaterialSource.CEFR,
                        "file_url": mod.image_url or None,
                        "file_size": len(_build_module_text(mod).encode("utf-8")),
                        "chunk_count": 0,
                        "metadata_info": {
                            "kind": "cefr_module",
                            "module_id": str(mod.id),
                            "cefr_level": level_label,
                            "description": mod.description or "",
                            "cards_count": len(cards),
                            "doc_type": "cefr_module",
                        },
                    },
                )
                if obj.is_active:
                    existing_chunks = rag.vector_store.count_chunks(material_id=str(obj.id), source=sid)
                    if existing_chunks == 0:
                        existing_chunks = cls._ingest_material_record(obj)
                    if obj.chunk_count != existing_chunks:
                        obj.chunk_count = existing_chunks
                        obj.save(update_fields=["chunk_count", "updated_at"])
                        if not created:
                            updated_count += 1
                if created:
                    imported_count += 1
                    breakdown["cefr_modules"] += 1
        except Exception as exc:
            logger.warning(f"[RagSync] Falha ao sincronizar Module CEFR: {exc}")
            warnings.append(f"CEFR Modules: {exc}")

        # 4. Espelho local / downloads do Google Drive (respeitando rigorosamente filtro PESSOAIS)
        if include_drive:
            candidate_dirs: List[str] = []
            env_mirror = getattr(settings, "RAG_DRIVE_MIRROR_PATH", None) or os.getenv("RAG_DRIVE_MIRROR_PATH")
            if env_mirror:
                candidate_dirs.append(str(env_mirror))
            media_root = str(getattr(settings, "MEDIA_ROOT", "/app/media"))
            base_dir = str(getattr(settings, "BASE_DIR", "."))
            candidate_dirs.extend(
                [
                    os.path.join(media_root, "drive_downloads"),
                    os.path.join(media_root, "drive_mirror"),
                    os.path.join(base_dir, "data", "drive_mirror"),
                ]
            )
            seen_dirs = set()
            for drive_dir in candidate_dirs:
                if not drive_dir or not os.path.isdir(drive_dir):
                    continue
                real_dir = os.path.realpath(drive_dir)
                if real_dir in seen_dirs:
                    continue
                seen_dirs.add(real_dir)

                for root, dirs, files in os.walk(real_dir):
                    # Proteção inviolável de privacidade: nunca entra em pastas PESSOAIS
                    dirs[:] = [d for d in dirs if not DocumentIngestion.is_forbidden_path(d)]
                    for fname in files:
                        ext = os.path.splitext(fname)[1].lower()
                        if ext not in ALLOWED_UPLOAD_EXTENSIONS:
                            continue
                        fpath = os.path.join(root, fname)
                        if DocumentIngestion.is_forbidden_path(fpath):
                            continue
                        rel_path = os.path.relpath(fpath, real_dir).replace("\\", "/")
                        sid = f"drive:{rel_path}"
                        fsize = os.path.getsize(fpath)

                        obj, created = RagMaterial.objects.get_or_create(
                            source_identifier=sid,
                            defaults={
                                "title": os.path.splitext(fname)[0][:255],
                                "source": RagMaterialSource.GOOGLE_DRIVE,
                                "file_url": f"/media/drive_downloads/{rel_path}",
                                "file_size": fsize,
                                "chunk_count": 0,
                                "metadata_info": {
                                    "kind": "google_drive_file",
                                    "local_path": fpath,
                                    "relative_path": rel_path,
                                    "doc_type": ext.lstrip("."),
                                },
                            },
                        )
                        if obj.is_active:
                            existing_chunks = rag.vector_store.count_chunks(material_id=str(obj.id), source=fpath)
                            if existing_chunks == 0:
                                existing_chunks = cls._ingest_material_record(obj)
                            if obj.chunk_count != existing_chunks:
                                obj.chunk_count = existing_chunks
                                obj.save(update_fields=["chunk_count", "updated_at"])
                                if not created:
                                    updated_count += 1
                        if created:
                            imported_count += 1
                            breakdown["google_drive"] += 1

        # 5. Páginas selecionadas do Notion Workspace (escopo autorizado do usuário)
        if include_notion and user is not None:
            try:
                from shared.integrations_service import IntegrationsConfigService
                from shared.notion_client import NotionClient

                notion_token = IntegrationsConfigService.get_decrypted_secret(user, "notion_api_token")
                if notion_token:
                    pages_resp = IntegrationsConfigService.list_notion_pages(user, refresh=False)
                    all_pages = pages_resp.get("pages") or []
                    selected_ids = set(pages_resp.get("selected_page_ids") or [])
                    target_pages = (
                        [p for p in all_pages if p.get("selected") or p.get("id") in selected_ids]
                        if selected_ids
                        else all_pages
                    )

                    for page in target_pages[:25]:
                        pid = str(page.get("id") or "").strip()
                        ptitle = str(page.get("title") or "Notion Page").strip()
                        if not pid or DocumentIngestion.is_forbidden_path(ptitle):
                            continue
                        sid = f"notion:{pid}"
                        page_url = str(page.get("url") or "").strip() or None
                        obj, created = RagMaterial.objects.get_or_create(
                            source_identifier=sid,
                            defaults={
                                "title": ptitle[:255],
                                "source": RagMaterialSource.NOTION,
                                "file_url": page_url,
                                "file_size": 0,
                                "chunk_count": 0,
                                "metadata_info": {
                                    "kind": "notion_page",
                                    "notion_page_id": pid,
                                    "doc_type": "notion",
                                    "category": page.get("category") or "wiki",
                                    "synced_by": getattr(user, "username", ""),
                                },
                            },
                        )
                        if obj.is_active:
                            existing_chunks = rag.vector_store.count_chunks(material_id=str(obj.id), source=sid)
                            if existing_chunks == 0:
                                try:
                                    page_data = NotionClient.read_page_content(notion_token, pid)
                                    md_text = str(page_data.get("content") or page_data.get("markdown") or "").strip()
                                    if md_text:
                                        existing_chunks = rag.ingest_text(
                                            text=md_text,
                                            title=obj.title,
                                            source=sid,
                                            doc_type="notion",
                                            extra_metadata={
                                                "material_id": str(obj.id),
                                                "rag_source": RagMaterialSource.NOTION,
                                                "source_identifier": sid,
                                            },
                                        )
                                        obj.file_size = len(md_text.encode("utf-8"))
                                except Exception as p_exc:
                                    logger.warning(f"[RagSync] Erro ao ler página Notion {pid}: {p_exc}")
                            if obj.chunk_count != existing_chunks or (page_url and obj.file_url != page_url):
                                obj.chunk_count = existing_chunks
                                if page_url:
                                    obj.file_url = page_url
                                obj.save(update_fields=["chunk_count", "file_size", "file_url", "updated_at"])
                                if not created:
                                    updated_count += 1
                        if created:
                            imported_count += 1
                            breakdown["notion"] += 1
            except Exception as exc:
                logger.warning(f"[RagSync] Falha ao sincronizar Notion: {exc}")
                warnings.append(f"Notion: {exc}")

        invalidate_rag_materials_cache()
        stats = cls._compute_stats()
        if broadcast:
            _broadcast_rag_update(
                "synced",
                {"imported_count": imported_count, "updated_count": updated_count},
            )

        return {
            "status": "success",
            "imported_count": imported_count,
            "updated_count": updated_count,
            "breakdown": breakdown,
            "stats": stats,
            "warnings": warnings,
        }


# Alias mantido para compatibilidade com scripts/comandos existentes
ExistingMaterialsSyncService = RagMaterialsService
