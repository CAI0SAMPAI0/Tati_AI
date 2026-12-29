import logging
import os
from celery import shared_task

logger = logging.getLogger(__name__)


@shared_task(
    name="apps.activities.tasks.upload_setup_video_to_cloudinary_task",
    soft_time_limit=420,
    time_limit=480,
    acks_late=True,
    reject_on_worker_lost=True,
)
def upload_setup_video_to_cloudinary_task(
    local_path: str,
    filename: str,
    title: str,
    description: str,
    username: str = "programador",
):
    """
    Envia o vídeo tutorial salvo localmente em MEDIA_ROOT/setup_videos/ para o Cloudinary CDN
    em segundo plano e atualiza o JSON/DB + broadcast WebSocket (sobrevive mesmo se o usuário sair).
    """
    if not local_path or not os.path.isfile(local_path):
        return {"success": False, "error": "Local setup video file not found."}
    try:
        import cloudinary
        import cloudinary.uploader
        from apps.activities.services.assets import CloudinaryService
        from shared.integrations_service import StaffIntegrationsService

        CloudinaryService.configure()
        if not CloudinaryService._configured:
            return {"success": False, "error": "Cloudinary not configured."}

        res = cloudinary.uploader.upload_large(
            local_path,
            folder="tati_ai/setup_videos",
            resource_type="video",
            chunk_size=6 * 1024 * 1024,
            use_filename=True,
            unique_filename=True,
        )
        secure_url = res.get("secure_url") or res.get("url") or ""
        if not secure_url:
            return {"success": False, "error": "Cloudinary returned empty URL."}

        class _StaffStub:
            def __init__(self, uname: str):
                self.username = uname

        StaffIntegrationsService.save_setup_tutorial_video(
            _StaffStub(username),
            video_url=secure_url,
            title=title,
            description=description,
            enabled=True,
            source_type="upload",
        )
        try:
            os.remove(local_path)
        except OSError:
            pass
        try:
            from apps.notifications.realtime.websocket import notify_teacher

            notify_teacher(
                "dashboard_updated",
                {"section": "config", "action": "setup_video_updated"},
            )
        except Exception:
            pass
        logger.info(
            f"[SetupVideo CDN] Vídeo tutorial sincronizado no Cloudinary: {secure_url}"
        )
        return {"success": True, "video_url": secure_url}
    except Exception as exc:
        logger.warning(
            f"[SetupVideo CDN] Falha ao sincronizar vídeo tutorial no Cloudinary: {exc}"
        )
        return {"success": False, "error": str(exc)}
    finally:
        try:
            from django.db import close_old_connections

            close_old_connections()
        except Exception:
            pass


@shared_task(
    name="apps.activities.tasks.sync_google_drive_rag_task",
    soft_time_limit=420,
    time_limit=480,
    acks_late=True,
    reject_on_worker_lost=True,
)
def sync_google_drive_rag_task(
    folder_url_or_id=None,
    selected_folder_ids=None,
    max_files: int = 120,
    force_reindex: bool = False,
):
    """
    Executa sincronização streaming dos documentos públicos do Google Drive para o índice RAG
    (PostgreSQL pgvector `rag_chunks`), preservando citações por página do PDF e ocupando 0 GB em disco.
    """
    try:
        from apps.dashboard.rag import RagMaterialsService

        logger.info(
            f"[DriveRagSync Task] Iniciando sync streaming do Google Drive (max_files={max_files})..."
        )
        return RagMaterialsService.run_drive_sync(
            folder_url_or_id=folder_url_or_id,
            selected_folder_ids=selected_folder_ids,
            max_files=max_files,
            force_reindex=force_reindex,
        )
    except Exception as exc:
        logger.error(f"[DriveRagSync Task] Erro fatal: {exc}", exc_info=True)
        return {"status": "error", "error": str(exc)}
    finally:
        try:
            from django.db import close_old_connections

            close_old_connections()
        except Exception:
            pass
