"""
Serviço de Backup Offsite para o Google Drive (PostgreSQL 18 + Media Volume).

Prioridade de autenticação:
1. Application Default Credentials (`GOOGLE_APPLICATION_CREDENTIALS`, ex: conta Google AI Pro 2 TB)
   quando geradas com escopo `https://www.googleapis.com/auth/drive.file`.
2. Service Account (`GOOGLE_SERVICE_ACCOUNT_PATH`).
3. Modo local-only seguro caso credenciais de Drive não estejam disponíveis (registra status claro
   sem falhar o backup local).

Uso CLI (chamado por `scripts/backup_offsite.sh` dentro do container worker):
  python -m shared.backup_drive upload --db /tmp/db.dump --media /tmp/media.tar.gz
  python -m shared.backup_drive status
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

DRIVE_SCOPE = "https://www.googleapis.com/auth/drive.file"
DEFAULT_BACKUP_FOLDER_NAME = "Tati_AI_Backups"
DEFAULT_RETENTION_DAYS = 14


def _media_root() -> str:
    try:
        from django.conf import settings

        if settings.configured and getattr(settings, "MEDIA_ROOT", None):
            return str(settings.MEDIA_ROOT)
    except Exception:
        pass
    return os.getenv("MEDIA_ROOT", "/app/media")


def get_backup_status_path() -> str:
    return os.path.join(_media_root(), ".system_backup_status.json")


def read_backup_status() -> Dict[str, Any]:
    path = get_backup_status_path()
    if not os.path.isfile(path):
        return {
            "status": "never_run",
            "drive_uploaded": False,
            "message": "Nenhum backup registrado ainda.",
        }
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            return data
    except Exception as exc:
        logger.warning(f"[BackupDrive] Falha ao ler status do backup: {exc}")
    return {"status": "unknown", "drive_uploaded": False}


def write_backup_status(payload: Dict[str, Any]) -> None:
    path = get_backup_status_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = f"{path}.{os.getpid()}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except Exception as exc:
        logger.warning(f"[BackupDrive] Falha ao persistir status do backup: {exc}")


def _build_drive_client() -> Tuple[Optional[Any], str, Optional[str]]:
    """
    Constrói cliente autenticado Google Drive v3.
    Retorna `(service, auth_source, error_reason)`.
    """
    try:
        from googleapiclient.discovery import build
    except ImportError:
        return None, "none", "google-api-python-client não instalado."

    # 1. ADC (mesmo arquivo usado pelo Colab CLI — conta pessoal 2 TB Google AI Pro)
    adc_path = (
        os.getenv("BACKUP_GOOGLE_CREDENTIALS", "").strip()
        or os.getenv("GOOGLE_APPLICATION_CREDENTIALS", "").strip()
        or "/root/.config/colab-cli/application_default_credentials.json"
    )
    if adc_path and os.path.isfile(adc_path):
        try:
            import google.auth
            from google.auth.transport.requests import Request

            creds, _ = google.auth.load_credentials_from_file(
                adc_path,
                scopes=[DRIVE_SCOPE],
            )
            if not creds.valid:
                creds.refresh(Request())
            service = build("drive", "v3", credentials=creds, cache_discovery=False)
            return service, "adc", None
        except Exception as exc:
            err_txt = str(exc)
            if "invalid_scope" in err_txt.lower() or "insufficient" in err_txt.lower():
                return (
                    None,
                    "adc_missing_scope",
                    "Credencial ADC sem escopo drive.file. Reautentique incluindo https://www.googleapis.com/auth/drive.file.",
                )
            logger.warning(f"[BackupDrive] ADC falhou ({exc}); tentando Service Account...")

    # 2. Service Account (fallback legado)
    sa_path = os.getenv("GOOGLE_SERVICE_ACCOUNT_PATH", "").strip()
    if sa_path and os.path.isfile(sa_path):
        try:
            from google.oauth2 import service_account

            creds = service_account.Credentials.from_service_account_file(
                sa_path,
                scopes=[DRIVE_SCOPE],
            )
            service = build("drive", "v3", credentials=creds, cache_discovery=False)
            return service, "service_account", None
        except Exception as exc:
            return None, "service_account_error", str(exc)

    return None, "unconfigured", "Nenhuma credencial Google Drive configurada."


def _ensure_backup_folder(service: Any) -> str:
    """Resolve a pasta de destino no Drive (via env ou cria 'Tati_AI_Backups' automaticamente)."""
    configured = (
        os.getenv("BACKUP_DRIVE_FOLDER_ID", "").strip()
        or os.getenv("DRIVE_HUB_BACKUP_FOLDER_ID", "").strip()
        or os.getenv("GOOGLE_DRIVE_FOLDER_ID", "").strip()
    )
    if configured:
        try:
            service.files().get(fileId=configured, fields="id,name", supportsAllDrives=True).execute()
            return configured
        except Exception as exc:
            logger.warning(f"[BackupDrive] Pasta configurada '{configured}' inacessível ({exc}); criando pasta padrão.")

    folder_name = os.getenv("BACKUP_DRIVE_FOLDER_NAME", DEFAULT_BACKUP_FOLDER_NAME).strip() or DEFAULT_BACKUP_FOLDER_NAME
    query = (
        f"name = '{folder_name}' and mimeType = 'application/vnd.google-apps.folder' "
        "and trashed = false"
    )
    resp = service.files().list(q=query, fields="files(id, name)", pageSize=5).execute()
    files = resp.get("files") or []
    if files:
        return files[0]["id"]

    created = (
        service.files()
        .create(
            body={"name": folder_name, "mimeType": "application/vnd.google-apps.folder"},
            fields="id",
        )
        .execute()
    )
    return created["id"]


def _prune_old_drive_backups(service: Any, folder_id: str, retention_days: int) -> int:
    """Remove backups antigos da pasta do Drive acima de `retention_days` dias."""
    cutoff = (datetime.now(timezone.utc) - timedelta(days=max(1, retention_days))).isoformat()
    query = (
        f"'{folder_id}' in parents and trashed = false "
        f"and name contains 'tati_' and createdTime < '{cutoff}'"
    )
    deleted = 0
    try:
        resp = (
            service.files()
            .list(q=query, fields="files(id, name, createdTime)", pageSize=100)
            .execute()
        )
        for item in resp.get("files") or []:
            try:
                service.files().delete(fileId=item["id"]).execute()
                deleted += 1
            except Exception:
                pass
    except Exception as exc:
        logger.warning(f"[BackupDrive] Falha ao rotacionar backups antigos no Drive: {exc}")
    return deleted


def upload_backup_files(
    *,
    db_file: Optional[str] = None,
    media_file: Optional[str] = None,
    local_dir: str = "",
) -> Dict[str, Any]:
    """
    Faz upload dos arquivos de backup (DB + Media) para o Google Drive, aplica retenção de 14 dias
    e persiste o relatório estruturado em `MEDIA_ROOT/.system_backup_status.json`.
    """
    now = datetime.now(timezone.utc)
    retention_days = int(os.getenv("BACKUP_DRIVE_RETENTION_DAYS", str(DEFAULT_RETENTION_DAYS)))

    files_to_upload: List[Tuple[str, str, str]] = []
    db_size = 0
    media_size = 0

    if db_file and os.path.isfile(db_file):
        db_size = os.path.getsize(db_file)
        files_to_upload.append(("db", db_file, "application/octet-stream"))
    if media_file and os.path.isfile(media_file):
        media_size = os.path.getsize(media_file)
        files_to_upload.append(("media", media_file, "application/gzip"))

    status_payload: Dict[str, Any] = {
        "status": "local_only",
        "completed_at": now.isoformat(),
        "completed_at_ts": int(now.timestamp()),
        "db_file": os.path.basename(db_file) if db_file else None,
        "db_size_bytes": db_size,
        "media_file": os.path.basename(media_file) if media_file else None,
        "media_size_bytes": media_size,
        "local_dir": local_dir,
        "drive_uploaded": False,
        "drive_auth_source": "none",
        "drive_folder_id": None,
        "drive_files": [],
        "drive_pruned_count": 0,
        "retention_days": retention_days,
        "message": "",
    }

    if not files_to_upload:
        status_payload["status"] = "failed"
        status_payload["message"] = "Nenhum arquivo de backup encontrado para envio."
        write_backup_status(status_payload)
        return status_payload

    service, auth_source, auth_err = _build_drive_client()
    status_payload["drive_auth_source"] = auth_source

    if not service:
        status_payload["status"] = "local_ok_drive_pending"
        status_payload["message"] = (
            f"Backup local concluído ({round((db_size + media_size) / (1024 * 1024), 2)} MB). "
            f"Drive pendente: {auth_err}"
        )
        write_backup_status(status_payload)
        return status_payload

    try:
        from googleapiclient.http import MediaFileUpload

        folder_id = _ensure_backup_folder(service)
        status_payload["drive_folder_id"] = folder_id
        uploaded_list = []

        for kind, fpath, mime in files_to_upload:
            fname = os.path.basename(fpath)
            media_body = MediaFileUpload(fpath, mimetype=mime, resumable=True)
            created = (
                service.files()
                .create(
                    body={"name": fname, "parents": [folder_id]},
                    media_body=media_body,
                    fields="id,name,size,webViewLink",
                    supportsAllDrives=True,
                )
                .execute()
            )
            uploaded_list.append(
                {
                    "kind": kind,
                    "id": created.get("id"),
                    "name": created.get("name", fname),
                    "size_bytes": int(created.get("size") or os.path.getsize(fpath)),
                    "link": created.get("webViewLink", ""),
                }
            )

        pruned = _prune_old_drive_backups(service, folder_id, retention_days)
        status_payload["status"] = "ok"
        status_payload["drive_uploaded"] = True
        status_payload["drive_files"] = uploaded_list
        status_payload["drive_pruned_count"] = pruned
        status_payload["message"] = (
            f"Backup completo enviado ao Google Drive ({len(uploaded_list)} arquivo(s), "
            f"{round((db_size + media_size) / (1024 * 1024), 2)} MB)."
        )
        write_backup_status(status_payload)
        return status_payload
    except Exception as exc:
        err_msg = str(exc)
        status_payload["status"] = "local_ok_drive_error"
        status_payload["message"] = f"Backup local OK, mas upload no Drive falhou: {err_msg[:300]}"
        write_backup_status(status_payload)
        try:
            from shared.colab_runner import send_colab_telegram_alert

            send_colab_telegram_alert(f"[Backup] Falha no upload para Google Drive: {err_msg[:250]}")
        except Exception:
            pass
        return status_payload


def _main() -> int:
    parser = argparse.ArgumentParser(description="Tati_AI Offsite Google Drive Backup CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)

    up = sub.add_parser("upload", help="Envia dump do PostgreSQL e tar de mídia para o Google Drive")
    up.add_argument("--db", default="", help="Caminho do arquivo pg_dump (.dump)")
    up.add_argument("--media", default="", help="Caminho do arquivo de mídia (.tar.gz)")
    up.add_argument("--local-dir", default="", help="Diretório local de retenção na VPS")

    sub.add_parser("status", help="Exibe JSON do último backup")

    args = parser.parse_args()
    if args.cmd == "status":
        print(json.dumps(read_backup_status(), ensure_ascii=False, indent=2))
        return 0

    res = upload_backup_files(
        db_file=args.db or None,
        media_file=args.media or None,
        local_dir=args.local_dir,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("status") != "failed" else 1


if __name__ == "__main__":
    sys.exit(_main())
