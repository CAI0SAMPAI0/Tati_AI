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
    _DRIVE_SYNC_IN_MEMORY_STATUS,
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


class RagDriveSyncMixin:
    @classmethod
    def _set_drive_sync_status(
        cls, status_dict: Dict[str, Any], broadcast: bool = True
    ) -> Dict[str, Any]:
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
            "last_synced_at": (
                cfg.last_synced_at.isoformat() if cfg.last_synced_at else None
            ),
            "last_sync_summary": cfg.last_sync_summary or {},
            "job": cls.get_drive_sync_status(),
        }

    @classmethod
    def list_drive_subfolders(
        cls,
        folder_url_or_id: Optional[str] = None,
        save_selection: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        from apps.chat.rag.drive_ingest import (
            PublicDriveCrawler,
            extract_drive_folder_id,
        )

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
        root_indexable_files = [
            e for e in entries if e["type"] == "file" and e["is_indexable"]
        ]

        # Determina subpastas selecionadas (nunca permite selecionar PESSOAIS)
        allowed_ids = {e["id"] for e in folder_entries if not e["is_forbidden"]}
        if save_selection is not None:
            selected = [
                fid for fid in save_selection if fid in allowed_ids or fid == "__ROOT__"
            ]
        elif cfg.folder_id == target_id and cfg.selected_folder_ids:
            selected = [
                fid
                for fid in cfg.selected_folder_ids
                if fid in allowed_ids or fid == "__ROOT__"
            ]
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
            "media_skipped_count": sum(
                1
                for e in folder_entries
                if e["is_media_only"] and not e["is_forbidden"]
            ),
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
        from apps.chat.rag.drive_ingest import (
            PublicDriveCrawler,
            extract_drive_folder_id,
        )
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
                state["current_file"] = (
                    f"[{idx}/{len(files)}] {item['folder_path']} / {fname}"
                )
                cls._set_drive_sync_status(state, broadcast=(idx == 1 or idx % 3 == 0))

                existing = RagMaterial.objects.filter(source_identifier=sid).first()
                if existing and not force_reindex:
                    has_chunks = (
                        existing.chunk_count > 0
                        and RagChunk.objects.filter(material=existing).exists()
                    )
                    if has_chunks or not existing.is_active:
                        state["skipped_files"] += 1
                        state["processed"] = idx
                        continue

                tmp_path = None
                try:
                    tmp_path, file_size = PublicDriveCrawler.download_file_to_temp(
                        fid, fname
                    )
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

                    saved_chunks = rag.vector_store.upsert_material_chunks_to_db(
                        material, doc_chunks
                    )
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
            cfg.save(
                update_fields=["last_synced_at", "last_sync_summary", "updated_at"]
            )

            invalidate_rag_materials_cache()
            cls._set_drive_sync_status(state, broadcast=True)
            _broadcast_rag_update(
                "drive_sync_completed", {"summary": cfg.last_sync_summary}
            )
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
                "folder_id": folder_url_or_id
                or cls._get_or_create_drive_config().folder_id,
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
                logger.info(
                    f"[DriveRagSync] Celery indisponível ({exc}); executando em background thread."
                )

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
                if (
                    existing_mid
                    and RagMaterial.objects.filter(id=existing_mid).exists()
                ):
                    continue

                inferred_source = _infer_source_from_vector_path(src_key)
                # Guarda snapshot do texto dos seeds para permitir pausar e reativar sem perder conteúdo
                seed_texts = [
                    c.text
                    for c in rag.vector_store.chunks
                    if c.source == src_key and c.text
                ]
                defaults = {
                    "title": str(item["title"])[:255],
                    "source": inferred_source,
                    "file_url": None,
                    "file_size": int(item.get("total_chars") or 0),
                    "chunk_count": int(item.get("chunk_count") or 0),
                    "metadata_info": {
                        **meta_in,
                        "kind": (
                            "vector_store_seed"
                            if src_key.startswith("materials/")
                            else "vector_store_indexed"
                        ),
                        "doc_type": item.get("doc_type") or "md",
                        "author": item.get("author") or "Teacher Tatiana Duarte",
                        "seed_snapshot": (
                            "\n\n".join(seed_texts)[:12000]
                            if src_key.startswith("materials/")
                            else ""
                        ),
                    },
                }
                obj, created = RagMaterial.objects.get_or_create(
                    source_identifier=src_key,
                    defaults=defaults,
                )
                # Vincula material_id nos chunks existentes
                touched_chunks = False
                for c in rag.vector_store.chunks:
                    if c.source == src_key and not (c.metadata or {}).get(
                        "material_id"
                    ):
                        if not isinstance(c.metadata, dict):
                            c.metadata = {}
                        c.metadata["material_id"] = str(obj.id)
                        touched_chunks = True
                if touched_chunks:
                    rag.vector_store._save_to_disk()

                if created:
                    imported_count += 1
                    breakdown["vector_store"] += 1
                elif obj.is_active and obj.chunk_count != int(
                    item.get("chunk_count") or 0
                ):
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
                levels = (
                    mod.levels
                    if isinstance(mod.levels, list) and mod.levels
                    else ([mod.level] if mod.level else [])
                )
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
                    existing_chunks = rag.vector_store.count_chunks(
                        material_id=str(obj.id), source=sid
                    )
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
            env_mirror = getattr(settings, "RAG_DRIVE_MIRROR_PATH", None) or os.getenv(
                "RAG_DRIVE_MIRROR_PATH"
            )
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
                    dirs[:] = [
                        d for d in dirs if not DocumentIngestion.is_forbidden_path(d)
                    ]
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
                            existing_chunks = rag.vector_store.count_chunks(
                                material_id=str(obj.id), source=fpath
                            )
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
                from shared.integrations_service import StaffIntegrationsService
                from shared.notion_client import NotionClient

                notion_token = StaffIntegrationsService.get_decrypted_secret(
                    user, "notion_api_key"
                )
                if notion_token:
                    pages_resp = StaffIntegrationsService.list_notion_pages(
                        user, refresh=False
                    )
                    all_pages = pages_resp.get("pages") or []
                    selected_ids = set(pages_resp.get("selected_page_ids") or [])
                    target_pages = (
                        [
                            p
                            for p in all_pages
                            if p.get("selected") or p.get("id") in selected_ids
                        ]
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
                            existing_chunks = rag.vector_store.count_chunks(
                                material_id=str(obj.id), source=sid
                            )
                            if existing_chunks == 0:
                                try:
                                    page_data = NotionClient.read_page_content(
                                        notion_token, pid
                                    )
                                    md_text = str(
                                        page_data.get("content")
                                        or page_data.get("markdown")
                                        or ""
                                    ).strip()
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
                                    logger.warning(
                                        f"[RagSync] Erro ao ler página Notion {pid}: {p_exc}"
                                    )
                            if obj.chunk_count != existing_chunks or (
                                page_url and obj.file_url != page_url
                            ):
                                obj.chunk_count = existing_chunks
                                if page_url:
                                    obj.file_url = page_url
                                obj.save(
                                    update_fields=[
                                        "chunk_count",
                                        "file_size",
                                        "file_url",
                                        "updated_at",
                                    ]
                                )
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
