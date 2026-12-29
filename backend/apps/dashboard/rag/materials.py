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
from .common import (
    ALLOWED_UPLOAD_EXTENSIONS,
    DRIVE_SYNC_STATUS_CACHE_KEY,
    MAX_UPLOAD_SIZE_BYTES,
    VALID_SOURCES,
    _DRIVE_SYNC_LOCK,
    _broadcast_rag_update,
    _build_module_text,
    _infer_source_from_vector_path,
    _safe_filename,
    _serialize_material,
)

logger = logging.getLogger(__name__)


def _get_rag_service():
    import apps.dashboard.rag as _rag_pkg

    return _rag_pkg._get_rag_service()


class RagMaterialsCrudMixin:
    @classmethod
    def _rag_storage_dir(cls) -> str:
        media_root = getattr(settings, "MEDIA_ROOT", "/app/media")
        path = os.path.join(str(media_root), "rag_materials")
        os.makedirs(path, exist_ok=True)
        return path

    @classmethod
    def _compute_stats(cls) -> Dict[str, Any]:
        all_rows = list(
            RagMaterial.objects.values("source", "is_active", "chunk_count")
        )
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
                cls.sync_all(
                    user=user, include_notion=False, include_drive=True, broadcast=False
                )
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
        meta = (
            dict(material.metadata_info)
            if isinstance(material.metadata_info, dict)
            else {}
        )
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
                logger.warning(
                    f"[RagMaterials] Erro ao indexar módulo CEFR {meta.get('module_id')}: {exc}"
                )

        # 4. Página do Notion (se o usuário tiver token configurado)
        if (
            material.source == RagMaterialSource.NOTION
            and meta.get("notion_page_id")
            and user is not None
        ):
            try:
                from shared.integrations_service import StaffIntegrationsService
                from shared.notion_client import NotionClient

                token = StaffIntegrationsService.get_decrypted_secret(
                    user, "notion_api_key"
                )
                if token:
                    page_data = NotionClient.read_page_content(
                        token, str(meta["notion_page_id"])
                    )
                    md_text = str(
                        page_data.get("content") or page_data.get("markdown") or ""
                    ).strip()
                    if md_text:
                        return rag.ingest_text(
                            text=md_text,
                            title=material.title,
                            source=material.source_identifier
                            or f"notion:{meta['notion_page_id']}",
                            doc_type="notion",
                            extra_metadata=extra_meta,
                        )
            except Exception as exc:
                logger.warning(
                    f"[RagMaterials] Erro ao re-indexar página Notion {meta.get('notion_page_id')}: {exc}"
                )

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
                    c.source = (
                        material.source_identifier or f"gdrive:{meta['drive_file_id']}"
                    )
                material.file_size = fsize
                return rag.vector_store.upsert_material_chunks_to_db(
                    material, doc_chunks
                )
            except Exception as exc:
                logger.warning(
                    f"[RagMaterials] Erro ao re-indexar arquivo Google Drive {meta.get('drive_file_id')}: {exc}"
                )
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
            clean_title = os.path.splitext(
                os.path.basename(uploaded_file.name or "Material")
            )[0]
        if not clean_title:
            raise ValueError("Informe um título para o material RAG.")

        src_upper = (source or RagMaterialSource.LOCAL_UPLOAD).strip().upper()
        if src_upper not in VALID_SOURCES:
            src_upper = RagMaterialSource.LOCAL_UPLOAD

        if DocumentIngestion.is_forbidden_path(clean_title):
            raise ValueError(
                "Materiais marcados como PESSOAIS/privados não podem ser indexados no RAG."
            )

        has_file = uploaded_file is not None
        clean_text = (text_content or "").strip()
        clean_url = (file_url or "").strip()

        if not has_file and not clean_text and not clean_url:
            raise ValueError(
                "Envie um arquivo (PDF, TXT, MD, PPTX, DOCX), um texto ou uma URL."
            )

        material_id = uuid.uuid4()
        saved_path = None
        saved_url = clean_url or ""
        file_size = 0
        doc_type = "md" if clean_text else "link"
        source_identifier = f"manual:{material_id}"

        if has_file:
            orig_name = getattr(uploaded_file, "name", "material.txt") or "material.txt"
            if DocumentIngestion.is_forbidden_path(orig_name):
                raise ValueError(
                    "Arquivos com nome PESSOAIS/privados são bloqueados por política de privacidade."
                )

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
        _broadcast_rag_update(
            "created", {"id": str(material.id), "title": material.title}
        )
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

        meta = (
            dict(material.metadata_info)
            if isinstance(material.metadata_info, dict)
            else {}
        )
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
                    material.save(
                        update_fields=["chunk_count", "metadata_info", "updated_at"]
                    )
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
        _broadcast_rag_update(
            "reindexed", {"id": str(material.id), "chunk_count": new_chunks}
        )
        return _serialize_material(material)

    @classmethod
    def delete_material(cls, material_id: str) -> Dict[str, Any]:
        material = RagMaterial.objects.filter(id=material_id).first()
        if not material:
            raise LookupError("Material RAG não encontrado.")

        meta = (
            material.metadata_info if isinstance(material.metadata_info, dict) else {}
        )
        removed_chunks = RagChunk.objects.filter(material=material).count()
        try:
            removed_chunks += _get_rag_service().remove_material_chunks(
                material_id=str(material.id),
                source=material.source_identifier or meta.get("local_path"),
            )
        except Exception as exc:
            logger.warning(
                f"[RagMaterials] Aviso ao remover vetores de {material.id}: {exc}"
            )

        # Remove arquivo local apenas se estiver dentro da pasta gerenciada MEDIA_ROOT/rag_materials
        local_path = meta.get("local_path")
        if local_path:
            try:
                managed_dir = os.path.realpath(cls._rag_storage_dir())
                real_file = os.path.realpath(str(local_path))
                if real_file.startswith(managed_dir + os.sep) and os.path.isfile(
                    real_file
                ):
                    os.remove(real_file)
            except Exception as exc:
                logger.warning(
                    f"[RagMaterials] Aviso ao excluir arquivo local {local_path}: {exc}"
                )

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
