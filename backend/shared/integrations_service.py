import base64
import hashlib
import json
import logging
import os
import re
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import httpx
from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings

logger = logging.getLogger(__name__)

NOTION_API_VERSION = "2022-06-28"
NOTION_BASE_URL = "https://api.notion.com/v1"

SECRET_FIELDS = (
    "notion_api_key",
    "hermes_ai_api_key",
    "telegram_bot_token",
)

VALID_NOTION_CATEGORIES = (
    "wiki",
    "lesson_plans",
    "student_notes",
    "materials",
    "vocabulary",
    "prompts",
    "exams",
    "general",
)

VALID_HERMES_CHANNELS = ("dashboard", "telegram", "both")


def _get_fernet() -> Fernet:
    raw_secret = getattr(settings, "SECRET_KEY", "tati-ai-fallback-secret") or "tati-ai-fallback-secret"
    digest = hashlib.sha256(f"tati-staff-integrations:{raw_secret}".encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt_secret(plaintext: str) -> str:
    clean = (plaintext or "").strip()
    if not clean:
        return ""
    if clean.startswith("enc::"):
        return clean
    token = _get_fernet().encrypt(clean.encode("utf-8")).decode("ascii")
    return f"enc::{token}"


def decrypt_secret(stored: str) -> str:
    raw = (stored or "").strip()
    if not raw:
        return ""
    if not raw.startswith("enc::"):
        return raw
    try:
        return _get_fernet().decrypt(raw[5:].encode("ascii")).decode("utf-8")
    except (InvalidToken, Exception):
        logger.warning("[Integrations] Failed decrypting stored secret (SECRET_KEY changed or corrupted).")
        return ""


def mask_secret(plaintext: str) -> str:
    clean = (plaintext or "").strip()
    if not clean:
        return ""
    if len(clean) <= 8:
        return "••••" + clean[-2:] if len(clean) > 2 else "••••"
    return f"{clean[:4]}••••{clean[-4:]}"


def extract_notion_id(url_or_id: str) -> str:
    """
    Extracts and normalizes a 32-character hex Notion Page/Database ID (hyphenated UUID format)
    from either a raw ID or any full Notion URL.
    """
    raw = (url_or_id or "").strip()
    if not raw:
        return ""

    uuid_match = re.search(
        r"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})",
        raw,
    )
    if uuid_match:
        return uuid_match.group(1).lower()

    no_query = raw.split("?", 1)[0].split("#", 1)[0]
    hex_matches = re.findall(r"([0-9a-fA-F]{32})", no_query)
    if hex_matches:
        h = hex_matches[-1].lower()
        return f"{h[0:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:32]}"

    return raw


class StaffIntegrationsService:
    """
    Per-account isolated Notion + Hermes Agent configuration manager stored in
    User.profile['staff_integrations'].

    - Teacher Tatiana ('professor') manages her own Notion pages/keys, her chosen
      Hermes AI provider/model + API key, and her messaging channel (WhatsApp / Telegram / Dashboard).
    - Programmer ('programador') sees the exact same interface bound strictly to
      their own isolated sandbox profile & keys for testing.
    """

    PROFILE_KEY = "staff_integrations"

    @classmethod
    def _get_raw_store(cls, user) -> Dict[str, Any]:
        prof = user.profile if isinstance(getattr(user, "profile", None), dict) else {}
        store = prof.get(cls.PROFILE_KEY)
        return dict(store) if isinstance(store, dict) else {}

    @classmethod
    def _save_raw_store(cls, user, store: Dict[str, Any]) -> None:
        from shared.cache import invalidate_staff_config_cache

        prof = dict(user.profile) if isinstance(getattr(user, "profile", None), dict) else {}
        prof[cls.PROFILE_KEY] = store
        user.profile = prof
        user.save(update_fields=["profile"])
        invalidate_staff_config_cache(getattr(user, "username", None))

    @classmethod
    def get_account_scope(cls, user) -> Dict[str, str]:
        is_prog = bool(getattr(user, "is_programmer", False))
        role = str(getattr(user, "role", "") or "").lower().strip()
        return {
            "scope": "programmer_sandbox" if is_prog else "teacher_workspace",
            "label": "Programmer Sandbox (Isolated Test Profile)" if is_prog else "Teacher Tatiana Workspace",
            "username": getattr(user, "username", ""),
            "name": getattr(user, "name", "") or getattr(user, "username", ""),
            "role": role,
        }

    @classmethod
    def get_decrypted_secret(cls, user, secret_name: str) -> str:
        if secret_name not in SECRET_FIELDS:
            return ""
        store = cls._get_raw_store(user)
        secrets_map = store.get("secrets") if isinstance(store.get("secrets"), dict) else {}
        return decrypt_secret(secrets_map.get(secret_name, ""))

    @classmethod
    def _normalize_notion_pages(cls, raw_pages: Any) -> List[Dict[str, Any]]:
        if not isinstance(raw_pages, list):
            return []
        cleaned: List[Dict[str, Any]] = []
        for idx, item in enumerate(raw_pages[:100]):
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or "").strip()
            url = str(item.get("url") or "").strip()
            page_id = extract_notion_id(str(item.get("page_id") or "") or url)
            if not title and not page_id and not url:
                continue
            res_type = str(item.get("resource_type") or "page").strip().lower()
            if res_type not in ("page", "database"):
                res_type = "page"
            cat = str(item.get("category") or "general").strip().lower()
            if cat not in VALID_NOTION_CATEGORIES:
                cat = "general"
            level = str(item.get("cefr_level") or "ALL").strip().upper() or "ALL"
            cleaned.append(
                {
                    "id": str(item.get("id") or f"np_{uuid.uuid4().hex[:10]}"),
                    "title": title or f"Notion {res_type.title()} #{idx + 1}",
                    "page_id": page_id,
                    "url": url,
                    "resource_type": res_type,
                    "category": cat,
                    "cefr_level": level,
                    "notes": str(item.get("notes") or "").strip()[:500],
                    "enabled": bool(item.get("enabled", True)),
                }
            )
        return cleaned

    @classmethod
    def get_selected_notion_page_ids(cls, notion_cfg: Optional[Dict[str, Any]]) -> List[str]:
        """Returns selected/enabled Notion root page/database IDs chosen by the user."""
        if not isinstance(notion_cfg, dict):
            return []
        ids: List[str] = []
        seen: set[str] = set()
        for p in (notion_cfg.get("pages") or []):
            if not isinstance(p, dict):
                continue
            if p.get("enabled") is False:
                continue
            pid = extract_notion_id(str(p.get("page_id") or p.get("url") or ""))
            norm = re.sub(r"[^0-9a-f]", "", pid.lower())
            if pid and norm and norm not in seen:
                seen.add(norm)
                ids.append(pid)
        return ids

    # ------------------------------------------------------------------
    # SHARED SETUP TUTORIAL VIDEO (PROGRAMMER UPLOADS/EDITS -> TATIANA WATCHES)
    # ------------------------------------------------------------------

    SETUP_VIDEO_CACHE_KEY = "dashboard_setup_tutorial_video_v1"
    ALLOWED_VIDEO_EXTENSIONS = (".mp4", ".webm", ".mov", ".m4v", ".ogg")
    MAX_VIDEO_UPLOAD_BYTES = 150 * 1024 * 1024  # 150 MB

    @staticmethod
    def _setup_video_json_path() -> str:
        media_root = str(getattr(settings, "MEDIA_ROOT", "") or "/app/media")
        return os.path.join(media_root, "config", "setup_tutorial_video.json")

    @staticmethod
    def resolve_setup_video_embed(raw_url: str) -> Dict[str, str]:
        """
        Normalizes a video URL (uploaded MP4/WebM/Cloudinary, YouTube, Loom, Vimeo, Google Drive)
        into player_type ('video' or 'iframe'), embed_url, and provider label.
        """
        url = str(raw_url or "").strip()
        if not url:
            return {"video_url": "", "embed_url": "", "player_type": "video", "provider": "none"}

        low = url.lower()
        # Direct video file or Cloudinary video asset
        path_part = low.split("?", 1)[0].split("#", 1)[0]
        if (
            path_part.endswith((".mp4", ".webm", ".mov", ".m4v", ".ogg"))
            or "/video/upload/" in low
            or "/media/setup_videos/" in low
        ):
            return {"video_url": url, "embed_url": url, "player_type": "video", "provider": "direct"}

        # YouTube (watch?v=, youtu.be/, shorts/, embed/)
        yt = re.search(
            r"(?:youtube\.com/(?:watch\?v=|embed/|shorts/)|youtu\.be/)([A-Za-z0-9_-]{11})",
            url,
        )
        if yt:
            vid = yt.group(1)
            return {
                "video_url": url,
                "embed_url": f"https://www.youtube.com/embed/{vid}?rel=0",
                "player_type": "iframe",
                "provider": "youtube",
            }

        # Loom
        loom = re.search(r"loom\.com/(?:share|embed)/([A-Za-z0-9]+)", url)
        if loom:
            vid = loom.group(1)
            return {
                "video_url": url,
                "embed_url": f"https://www.loom.com/embed/{vid}",
                "player_type": "iframe",
                "provider": "loom",
            }

        # Vimeo
        vimeo = re.search(r"vimeo\.com/(?:video/)?(\d+)", url)
        if vimeo:
            vid = vimeo.group(1)
            return {
                "video_url": url,
                "embed_url": f"https://player.vimeo.com/video/{vid}",
                "player_type": "iframe",
                "provider": "vimeo",
            }

        # Google Drive
        gdrive = re.search(r"drive\.google\.com/file/d/([A-Za-z0-9_-]+)", url)
        if gdrive:
            vid = gdrive.group(1)
            return {
                "video_url": url,
                "embed_url": f"https://drive.google.com/file/d/{vid}/preview",
                "player_type": "iframe",
                "provider": "google_drive",
            }

        return {"video_url": url, "embed_url": url, "player_type": "iframe", "provider": "embed"}

    @classmethod
    def _mirror_setup_video_to_db(cls, payload: Optional[Dict[str, Any]]) -> None:
        try:
            from django.contrib.auth import get_user_model

            User = get_user_model()
            anchor = (
                User.objects.filter(role__in=["programador", "admin"]).order_by("id").first()
                or User.objects.filter(is_superuser=True).order_by("id").first()
            )
            if not anchor:
                return
            prof = dict(anchor.profile) if isinstance(anchor.profile, dict) else {}
            if payload:
                prof["shared_setup_video"] = payload
            else:
                prof.pop("shared_setup_video", None)
            anchor.profile = prof
            anchor.save(update_fields=["profile"])
        except Exception as exc:
            logger.debug(f"[Integrations] Setup video DB mirror skipped: {exc}")

    @classmethod
    def get_setup_tutorial_video(cls) -> Optional[Dict[str, Any]]:
        """
        Returns the shared onboarding/setup tutorial video pinned at the top of Config
        (configured by Programmer, watched by Teacher Tatiana & staff).
        """
        from shared.cache import sync_cache_get, sync_cache_set

        cached = sync_cache_get(cls.SETUP_VIDEO_CACHE_KEY)
        if isinstance(cached, dict):
            return cached if cached.get("video_url") else None

        data: Optional[Dict[str, Any]] = None
        json_path = cls._setup_video_json_path()
        if os.path.isfile(json_path):
            try:
                with open(json_path, "r", encoding="utf-8") as f:
                    parsed = json.load(f)
                if isinstance(parsed, dict) and parsed.get("video_url"):
                    data = parsed
            except Exception as exc:
                logger.warning(f"[Integrations] Failed reading setup video JSON: {exc}")

        if not data:
            try:
                from django.contrib.auth import get_user_model

                User = get_user_model()
                for staff in User.objects.filter(role__in=["programador", "admin"]).only("profile")[:5]:
                    prof = staff.profile if isinstance(staff.profile, dict) else {}
                    mirrored = prof.get("shared_setup_video")
                    if isinstance(mirrored, dict) and mirrored.get("video_url"):
                        data = dict(mirrored)
                        break
            except Exception:
                pass

        if data and data.get("video_url"):
            resolved = cls.resolve_setup_video_embed(data["video_url"])
            result = {
                "title": str(data.get("title") or "Tutorial: Como configurar Notion & Hermes Agent").strip(),
                "description": str(
                    data.get("description")
                    or "Assista a este vídeo rápido para conectar sua chave do Notion, escolher suas páginas e ativar o Hermes."
                ).strip(),
                "video_url": resolved["video_url"],
                "embed_url": resolved["embed_url"],
                "player_type": resolved["player_type"],
                "provider": resolved["provider"],
                "source_type": str(data.get("source_type") or "link"),
                "enabled": bool(data.get("enabled", True)),
                "updated_at": data.get("updated_at"),
                "updated_by": data.get("updated_by") or "",
            }
            sync_cache_set(cls.SETUP_VIDEO_CACHE_KEY, result, ttl=600)
            return result

        sync_cache_set(cls.SETUP_VIDEO_CACHE_KEY, {"video_url": ""}, ttl=300)
        return None

    @classmethod
    def save_setup_tutorial_video(
        cls,
        staff_user,
        *,
        video_url: str,
        title: str = "",
        description: str = "",
        enabled: bool = True,
        source_type: str = "link",
    ) -> Dict[str, Any]:
        from shared.cache import sync_cache_delete

        clean_url = str(video_url or "").strip()
        if not clean_url:
            raise ValueError("Video URL is required.")
        if not clean_url.startswith(("http://", "https://", "/media/")):
            raise ValueError("Video URL must start with https://, http://, or /media/.")

        resolved = cls.resolve_setup_video_embed(clean_url)
        now_iso = datetime.now(timezone.utc).isoformat()
        payload = {
            "title": str(title or "").strip()[:160] or "Tutorial: Como configurar Notion & Hermes Agent",
            "description": str(description or "").strip()[:500]
            or "Assista a este vídeo rápido para conectar sua chave do Notion, escolher suas páginas e ativar o Hermes.",
            "video_url": resolved["video_url"],
            "embed_url": resolved["embed_url"],
            "player_type": resolved["player_type"],
            "provider": resolved["provider"],
            "source_type": source_type,
            "enabled": bool(enabled),
            "updated_at": now_iso,
            "updated_by": str(getattr(staff_user, "username", "") or "programador"),
        }

        json_path = cls._setup_video_json_path()
        try:
            os.makedirs(os.path.dirname(json_path), exist_ok=True)
            with open(json_path, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)
        except Exception as exc:
            logger.warning(f"[Integrations] Failed writing setup video JSON ({json_path}): {exc}")

        cls._mirror_setup_video_to_db(payload)
        sync_cache_delete(cls.SETUP_VIDEO_CACHE_KEY)
        return payload

    @classmethod
    def get_setup_video_upload_signature(cls) -> Dict[str, Any]:
        """
        Generates a short-lived signed Cloudinary direct-upload payload so large recorded
        tutorial videos upload directly from the browser to Cloudinary CDN (0 VPS RAM,
        no proxy body limit, resilient progress bar).
        """
        cloud_name = (os.getenv("CLOUDINARY_CLOUD_NAME") or "").strip()
        api_key = (os.getenv("CLOUDINARY_API_KEY") or "").strip()
        api_secret = (os.getenv("CLOUDINARY_API_SECRET") or "").strip()
        if not (cloud_name and api_key and api_secret):
            return {"ok": True, "direct_upload": False}
        import time as _time

        timestamp = int(_time.time())
        folder = "tati_ai/setup_videos"
        # Official Cloudinary signature: sha1 of sorted params + api_secret
        to_sign = f"folder={folder}&timestamp={timestamp}{api_secret}"
        signature = hashlib.sha1(to_sign.encode("utf-8")).hexdigest()
        return {
            "ok": True,
            "direct_upload": True,
            "cloud_name": cloud_name,
            "api_key": api_key,
            "timestamp": timestamp,
            "folder": folder,
            "signature": signature,
            "upload_url": f"https://api.cloudinary.com/v1_1/{cloud_name}/video/upload",
        }

    @classmethod
    def upload_setup_tutorial_video_streaming(
        cls,
        staff_user,
        *,
        uploaded_file,
        title: str = "",
        description: str = "",
    ) -> Dict[str, Any]:
        """
        Streams an uploaded video file directly to disk in 1 MB chunks (constant RAM, safe on 1 GB VPS),
        immediately saves & returns the playable video URL, and offloads Cloudinary CDN persistence
        to a background Celery task so the upload completes even if the user leaves/closes the system!
        """
        filename = getattr(uploaded_file, "name", "tutorial.mp4") or "tutorial.mp4"
        ext = os.path.splitext(filename)[1].lower() or ".mp4"
        if ext not in cls.ALLOWED_VIDEO_EXTENSIONS:
            raise ValueError(f"Unsupported video format '{ext}'. Use MP4, WebM, MOV, or M4V.")

        media_root = str(getattr(settings, "MEDIA_ROOT", "") or "/app/media")
        out_dir = os.path.join(media_root, "setup_videos")
        os.makedirs(out_dir, exist_ok=True)
        safe_name = f"setup_tutorial_{uuid.uuid4().hex[:10]}{ext}"
        out_path = os.path.join(out_dir, safe_name)

        total_bytes = 0
        try:
            with open(out_path, "wb") as dst:
                chunks_fn = getattr(uploaded_file, "chunks", None)
                if callable(chunks_fn):
                    for chunk in chunks_fn(chunk_size=1024 * 1024):
                        total_bytes += len(chunk)
                        if total_bytes > cls.MAX_VIDEO_UPLOAD_BYTES:
                            raise ValueError(
                                "Video file exceeds the 150 MB upload limit. For larger videos, paste a YouTube/Loom/Drive link."
                            )
                        dst.write(chunk)
                else:
                    data = uploaded_file.read()
                    total_bytes = len(data or b"")
                    if total_bytes > cls.MAX_VIDEO_UPLOAD_BYTES:
                        raise ValueError("Video file exceeds the 150 MB upload limit.")
                    dst.write(data)
            if total_bytes == 0:
                raise ValueError("Empty video file.")
        except Exception:
            try:
                if os.path.exists(out_path):
                    os.remove(out_path)
            except OSError:
                pass
            raise

        local_url = f"/media/setup_videos/{safe_name}"
        saved = cls.save_setup_tutorial_video(
            staff_user,
            video_url=local_url,
            title=title,
            description=description,
            enabled=True,
            source_type="upload",
        )

        # Offload Cloudinary CDN persistence asynchronously so the response is instant
        # and finishes safely even if the user closes the browser right away!
        has_cloudinary = bool(
            (os.getenv("CLOUDINARY_CLOUD_NAME") or "").strip()
            and (os.getenv("CLOUDINARY_API_KEY") or "").strip()
            and (os.getenv("CLOUDINARY_API_SECRET") or "").strip()
        )
        if has_cloudinary:
            use_celery = str(os.getenv("USE_CELERY", "false")).strip().lower() in ("1", "true", "yes", "on")
            uname = str(getattr(staff_user, "username", "") or "programador")
            try:
                from apps.activities.tasks import upload_setup_video_to_cloudinary_task

                if use_celery:
                    upload_setup_video_to_cloudinary_task.delay(
                        out_path, safe_name, saved["title"], saved["description"], uname
                    )
                else:
                    import threading

                    threading.Thread(
                        target=upload_setup_video_to_cloudinary_task,
                        args=(out_path, safe_name, saved["title"], saved["description"], uname),
                        name="setup-video-cdn",
                        daemon=True,
                    ).start()
                saved["cdn_sync_queued"] = True
            except Exception as bg_err:
                logger.warning(f"[Integrations] Background Cloudinary setup video dispatch skipped: {bg_err}")

        return saved

    @classmethod
    def upload_setup_tutorial_video(
        cls,
        staff_user,
        *,
        file_bytes: bytes,
        filename: str,
        title: str = "",
        description: str = "",
    ) -> Dict[str, Any]:
        if not file_bytes:
            raise ValueError("Empty video file.")
        if len(file_bytes) > cls.MAX_VIDEO_UPLOAD_BYTES:
            raise ValueError("Video file exceeds the 150 MB upload limit. For larger videos, paste a YouTube/Loom/Drive link.")

        ext = os.path.splitext(filename or "tutorial.mp4")[1].lower()
        if ext not in cls.ALLOWED_VIDEO_EXTENSIONS:
            raise ValueError(f"Unsupported video format '{ext}'. Use MP4, WebM, MOV, or M4V.")

        uploaded_url = ""
        try:
            from apps.activities.assets_service import CloudinaryService

            CloudinaryService.configure()
            if CloudinaryService._configured:
                uploaded_url = CloudinaryService.upload_file(
                    file_content=file_bytes,
                    filename=f"setup_tutorial_{uuid.uuid4().hex[:8]}{ext}",
                    folder="tati_ai/setup_videos",
                )
        except Exception as cloud_err:
            logger.warning(f"[Integrations] Cloudinary setup video upload fallback to local media: {cloud_err}")

        if not uploaded_url:
            media_root = str(getattr(settings, "MEDIA_ROOT", "") or "/app/media")
            out_dir = os.path.join(media_root, "setup_videos")
            os.makedirs(out_dir, exist_ok=True)
            safe_name = f"setup_tutorial_{uuid.uuid4().hex[:10]}{ext}"
            out_path = os.path.join(out_dir, safe_name)
            with open(out_path, "wb") as f:
                f.write(file_bytes)
            uploaded_url = f"/media/setup_videos/{safe_name}"

        return cls.save_setup_tutorial_video(
            staff_user,
            video_url=uploaded_url,
            title=title,
            description=description,
            enabled=True,
            source_type="upload",
        )

    @classmethod
    def delete_setup_tutorial_video(cls, staff_user) -> Dict[str, Any]:
        from shared.cache import sync_cache_delete

        json_path = cls._setup_video_json_path()
        if os.path.isfile(json_path):
            try:
                os.remove(json_path)
            except OSError:
                pass
        cls._mirror_setup_video_to_db(None)
        sync_cache_delete(cls.SETUP_VIDEO_CACHE_KEY)
        return {"ok": True, "deleted": True}

    @classmethod
    def list_notion_pages(cls, user, *, refresh: bool = False) -> Dict[str, Any]:
        """
        Lists all Notion pages/databases accessible via the authenticated staff user's
        saved Notion API key, enriched with hierarchy metadata (`is_subpage`, `subpage_count`,
        `subpages_preview`) so they can simply check/uncheck which root pages Hermes can access
        (nested subpages are automatically included).
        """
        token = cls.get_decrypted_secret(user, "notion_api_key")
        store = cls._get_raw_store(user)
        notion_cfg = store.get("notion") if isinstance(store.get("notion"), dict) else {}
        selected_ids = cls.get_selected_notion_page_ids(notion_cfg)

        if not token:
            return {
                "ok": True,
                "configured": False,
                "workspace_name": str(notion_cfg.get("workspace_name") or ""),
                "items": [],
                "total_count": 0,
                "root_count": 0,
                "selected_ids": selected_ids,
            }

        from shared.notion_client import NotionClient

        items = NotionClient.list_all_accessible_items(
            token=token,
            max_items=200,
            cache_key_user=getattr(user, "username", None),
            bypass_cache=bool(refresh),
        )
        root_count = sum(1 for it in items if not it.get("is_subpage"))
        return {
            "ok": True,
            "configured": True,
            "workspace_name": str(notion_cfg.get("workspace_name") or ""),
            "items": items,
            "total_count": len(items),
            "root_count": root_count,
            "selected_ids": selected_ids,
        }

    @classmethod
    def get_public_config(cls, user, *, use_cache: bool = True) -> Dict[str, Any]:
        """
        Returns the current authenticated staff user's own Notion + Hermes Agent settings
        with all API keys strictly masked (never exposing raw secrets).
        Always attaches the latest shared setup_video so Teacher Tatiana sees video updates live.
        """
        from shared.cache import sync_cache_get, sync_cache_set
        from shared.hermes_service import HERMES_PROVIDERS_CATALOG

        setup_video = cls.get_setup_tutorial_video()
        uname = str(getattr(user, "username", "") or "").strip().lower()
        cache_key = f"staff_integrations_cfg_{uname}" if uname else ""
        if use_cache and cache_key:
            cached = sync_cache_get(cache_key)
            if isinstance(cached, dict):
                out = dict(cached)
                out["setup_video"] = setup_video
                return out

        store = cls._get_raw_store(user)
        secrets_map = store.get("secrets") if isinstance(store.get("secrets"), dict) else {}
        notion_cfg = store.get("notion") if isinstance(store.get("notion"), dict) else {}
        hermes_cfg = store.get("hermes") if isinstance(store.get("hermes"), dict) else {}

        masked_secrets: Dict[str, Dict[str, Any]] = {}
        for field in SECRET_FIELDS:
            plain = decrypt_secret(secrets_map.get(field, ""))
            masked_secrets[field] = {
                "configured": bool(plain),
                "masked": mask_secret(plain) if plain else "",
            }

        default_profile = "programador" if getattr(user, "is_programmer", False) else "tatiana"
        tg_cfg = hermes_cfg.get("telegram") if isinstance(hermes_cfg.get("telegram"), dict) else {}

        channel = str(hermes_cfg.get("channel") or "dashboard").strip().lower()
        if channel not in VALID_HERMES_CHANNELS:
            channel = "dashboard"

        result = {
            "account": cls.get_account_scope(user),
            "notion": {
                "enabled": bool(notion_cfg.get("enabled", bool(masked_secrets["notion_api_key"]["configured"]))),
                "workspace_name": str(notion_cfg.get("workspace_name") or ""),
                "default_parent_page_id": str(notion_cfg.get("default_parent_page_id") or ""),
                "default_parent_page_url": str(notion_cfg.get("default_parent_page_url") or ""),
                "api_key_configured": masked_secrets["notion_api_key"]["configured"],
                "api_key_masked": masked_secrets["notion_api_key"]["masked"],
                "pages": cls._normalize_notion_pages(notion_cfg.get("pages")),
                "last_tested_at": notion_cfg.get("last_tested_at"),
                "last_test_status": notion_cfg.get("last_test_status"),
            },
            "hermes": {
                "enabled": bool(hermes_cfg.get("enabled", True)),
                "profile_name": str(hermes_cfg.get("profile_name") or default_profile),
                "provider": str(hermes_cfg.get("provider") or "openrouter"),
                "model": str(hermes_cfg.get("model") or "google/gemini-2.5-flash"),
                "custom_base_url": str(hermes_cfg.get("custom_base_url") or ""),
                "ai_api_key_configured": masked_secrets["hermes_ai_api_key"]["configured"],
                "ai_api_key_masked": masked_secrets["hermes_ai_api_key"]["masked"],
                "channel": channel,
                "sync_notion_to_hermes": bool(hermes_cfg.get("sync_notion_to_hermes", True)),
                "persona_instructions": str(
                    hermes_cfg.get("persona_instructions")
                    or "Help organize English lesson plans, student materials, and CEFR activities in Notion."
                ),
                "telegram": {
                    "bot_token_configured": masked_secrets["telegram_bot_token"]["configured"],
                    "bot_token_masked": masked_secrets["telegram_bot_token"]["masked"],
                    "chat_id": str(tg_cfg.get("chat_id") or ""),
                    "allowed_users": str(tg_cfg.get("allowed_users") or ""),
                },
                "last_synced_at": hermes_cfg.get("last_synced_at"),
            },
            "providers_catalog": HERMES_PROVIDERS_CATALOG,
            "secrets": masked_secrets,
            "hermes_chat_history": cls.get_hermes_chat_history(user),
            "hermes_active_session_id": store.get("hermes_active_session_id") or None,
            "setup_video": setup_video,
            "updated_at": store.get("updated_at"),
        }
        if cache_key:
            sync_cache_set(cache_key, result, ttl=300)
        return result

    @classmethod
    def update_config(cls, user, payload: Dict[str, Any]) -> Dict[str, Any]:
        """
        Updates ONLY the authenticated user's own Notion + Hermes Agent config.
        Existing encrypted secrets are preserved unless explicitly replaced or cleared.
        """
        store = cls._get_raw_store(user)
        secrets_map = dict(store.get("secrets") or {}) if isinstance(store.get("secrets"), dict) else {}
        notion_cfg = dict(store.get("notion") or {}) if isinstance(store.get("notion"), dict) else {}
        hermes_cfg = dict(store.get("hermes") or {}) if isinstance(store.get("hermes"), dict) else {}

        # 1. Update secrets safely
        clear_keys = set(payload.get("clear_secrets") or [])
        incoming_secrets = dict(payload.get("secrets") or {}) if isinstance(payload.get("secrets"), dict) else {}

        notion_in = payload.get("notion") if isinstance(payload.get("notion"), dict) else {}
        hermes_in = payload.get("hermes") if isinstance(payload.get("hermes"), dict) else {}

        if "api_key" in notion_in and notion_in.get("api_key") is not None:
            incoming_secrets["notion_api_key"] = notion_in.get("api_key")
        if "ai_api_key" in hermes_in and hermes_in.get("ai_api_key") is not None:
            incoming_secrets["hermes_ai_api_key"] = hermes_in.get("ai_api_key")
        if isinstance(hermes_in.get("telegram"), dict) and hermes_in["telegram"].get("bot_token") is not None:
            incoming_secrets["telegram_bot_token"] = hermes_in["telegram"].get("bot_token")

        for field in SECRET_FIELDS:
            if field in clear_keys:
                secrets_map.pop(field, None)
                continue
            val = incoming_secrets.get(field)
            if isinstance(val, str):
                trimmed = val.strip()
                if trimmed and "••••" not in trimmed:
                    secrets_map[field] = encrypt_secret(trimmed)

        # 2. Update Notion workspace & structured pages
        if notion_in:
            if "enabled" in notion_in:
                notion_cfg["enabled"] = bool(notion_in.get("enabled"))
            if "workspace_name" in notion_in:
                notion_cfg["workspace_name"] = str(notion_in.get("workspace_name") or "").strip()[:150]
            if "default_parent_page_url" in notion_in:
                parent_url = str(notion_in.get("default_parent_page_url") or "").strip()[:500]
                notion_cfg["default_parent_page_url"] = parent_url
                if parent_url and not notion_in.get("default_parent_page_id"):
                    notion_cfg["default_parent_page_id"] = extract_notion_id(parent_url)
            if "default_parent_page_id" in notion_in:
                raw_pid = str(notion_in.get("default_parent_page_id") or "").strip()
                notion_cfg["default_parent_page_id"] = extract_notion_id(raw_pid) if raw_pid else ""
            if "pages" in notion_in and isinstance(notion_in.get("pages"), list):
                notion_cfg["pages"] = cls._normalize_notion_pages(notion_in.get("pages"))

        # 3. Update Hermes Agent settings (provider, model, channel: whatsapp/telegram/dashboard)
        if hermes_in:
            if "enabled" in hermes_in:
                hermes_cfg["enabled"] = bool(hermes_in.get("enabled"))
            if "provider" in hermes_in:
                hermes_cfg["provider"] = str(hermes_in.get("provider") or "openrouter").strip().lower()[:60]
            if "model" in hermes_in:
                hermes_cfg["model"] = str(hermes_in.get("model") or "").strip()[:160]
            if "custom_base_url" in hermes_in:
                hermes_cfg["custom_base_url"] = str(hermes_in.get("custom_base_url") or "").strip()[:300]
            if "channel" in hermes_in:
                ch = str(hermes_in.get("channel") or "dashboard").strip().lower()
                hermes_cfg["channel"] = ch if ch in VALID_HERMES_CHANNELS else "dashboard"
            if "sync_notion_to_hermes" in hermes_in:
                hermes_cfg["sync_notion_to_hermes"] = bool(hermes_in.get("sync_notion_to_hermes"))
            if "persona_instructions" in hermes_in:
                hermes_cfg["persona_instructions"] = str(hermes_in.get("persona_instructions") or "").strip()[:1200]
            # Programmers can optionally customize their test profile name; teacher stays on 'tatiana'
            if "profile_name" in hermes_in and getattr(user, "is_programmer", False):
                clean_prof = re.sub(r"[^a-z0-9_\-]", "", str(hermes_in.get("profile_name") or "").lower().strip())[:32]
                if clean_prof:
                    hermes_cfg["profile_name"] = clean_prof

            if isinstance(hermes_in.get("telegram"), dict):
                tg_in = hermes_in["telegram"]
                tg_cur = dict(hermes_cfg.get("telegram") or {}) if isinstance(hermes_cfg.get("telegram"), dict) else {}
                if "chat_id" in tg_in:
                    tg_cur["chat_id"] = str(tg_in.get("chat_id") or "").strip()[:80]
                if "allowed_users" in tg_in:
                    tg_cur["allowed_users"] = str(tg_in.get("allowed_users") or "").strip()[:200]
                hermes_cfg["telegram"] = tg_cur

            # Remove legacy WhatsApp Hermes channel settings (Hermes uses Dashboard and/or Telegram only)
            hermes_cfg.pop("whatsapp", None)

        now_iso = datetime.now(timezone.utc).isoformat()
        store["secrets"] = secrets_map
        store["notion"] = notion_cfg
        store["hermes"] = hermes_cfg
        # Clean up removed legacy keys if present
        store.pop("other", None)
        store["updated_at"] = now_iso

        cls._save_raw_store(user, store)
        logger.info(f"[Integrations] Updated Notion+Hermes config for '{user.username}' (role={user.role})")
        return cls.get_public_config(user)

    @classmethod
    def mark_hermes_synced(cls, user, synced_at_iso: str) -> None:
        store = cls._get_raw_store(user)
        hermes_cfg = dict(store.get("hermes") or {}) if isinstance(store.get("hermes"), dict) else {}
        hermes_cfg["last_synced_at"] = synced_at_iso
        store["hermes"] = hermes_cfg
        cls._save_raw_store(user, store)

    @classmethod
    def get_hermes_chat_history(cls, user) -> List[Dict[str, Any]]:
        store = cls._get_raw_store(user)
        hist = store.get("hermes_chat_history")
        return list(hist)[-30:] if isinstance(hist, list) else []

    @classmethod
    def append_hermes_chat_turn(
        cls,
        user,
        user_msg: str,
        assistant_reply: str,
        status: str = "ok",
        actions: Optional[List[Dict[str, Any]]] = None,
    ) -> List[Dict[str, Any]]:
        now_iso = datetime.now(timezone.utc).isoformat()
        store = cls._get_raw_store(user)
        hist = list(store.get("hermes_chat_history") or []) if isinstance(store.get("hermes_chat_history"), list) else []
        hist.append({"id": uuid.uuid4().hex[:10], "role": "user", "content": user_msg, "created_at": now_iso})
        assistant_entry: Dict[str, Any] = {
            "id": uuid.uuid4().hex[:10],
            "role": "assistant",
            "content": assistant_reply,
            "status": status,
            "created_at": now_iso,
        }
        if actions:
            assistant_entry["actions"] = [
                {
                    "ok": bool(a.get("ok")),
                    "action": a.get("action"),
                    "title": a.get("title"),
                    "status_label": a.get("status_label"),
                    "card_count": a.get("card_count"),
                    "dashboard_url": a.get("dashboard_url"),
                    "dashboard_label": a.get("dashboard_label"),
                    "url": a.get("url"),
                }
                for a in actions
                if isinstance(a, dict) and a.get("ok") and (a.get("dashboard_url") or a.get("url"))
            ]
        hist.append(assistant_entry)
        hist = hist[-30:]
        store["hermes_chat_history"] = hist
        cls._save_raw_store(user, store)
        return hist

    @classmethod
    def get_hermes_active_session_id(cls, user) -> Optional[str]:
        store = cls._get_raw_store(user)
        sid = str(store.get("hermes_active_session_id") or "").strip()
        return sid or None

    @classmethod
    def set_hermes_active_session_id(cls, user, session_id: Optional[str]) -> None:
        store = cls._get_raw_store(user)
        clean_id = str(session_id or "").strip() or None
        if store.get("hermes_active_session_id") == clean_id:
            return
        if clean_id:
            store["hermes_active_session_id"] = clean_id
        else:
            store.pop("hermes_active_session_id", None)
        cls._save_raw_store(user, store)

    @classmethod
    def clear_hermes_chat_history(cls, user, clear_active_session: bool = False) -> List[Dict[str, Any]]:
        store = cls._get_raw_store(user)
        store["hermes_chat_history"] = []
        if clear_active_session:
            store.pop("hermes_active_session_id", None)
        cls._save_raw_store(user, store)
        return []

    @classmethod
    def _extract_notion_title(cls, obj: Dict[str, Any]) -> str:
        if obj.get("object") == "database":
            title_arr = obj.get("title") or []
            if isinstance(title_arr, list):
                txt = "".join(t.get("plain_text", "") for t in title_arr if isinstance(t, dict)).strip()
                if txt:
                    return txt
        props = obj.get("properties") if isinstance(obj.get("properties"), dict) else {}
        for prop_val in props.values():
            if isinstance(prop_val, dict) and prop_val.get("type") == "title":
                title_arr = prop_val.get("title") or []
                txt = "".join(t.get("plain_text", "") for t in title_arr if isinstance(t, dict)).strip()
                if txt:
                    return txt
        return "Untitled Notion Item"

    @classmethod
    def test_notion_connection(cls, user, override_token: Optional[str] = None) -> Dict[str, Any]:
        """
        Tests the user's Notion integration token live against Notion API (/v1/users/me + /v1/search)
        and discovers pages & databases shared with the integration for 1-click import.
        """
        token = (override_token or "").strip()
        if not token or "••••" in token:
            token = cls.get_decrypted_secret(user, "notion_api_key")

        if not token:
            return {
                "ok": False,
                "error": "No Notion API token configured for your account yet. Paste your Notion Integration Secret first.",
                "discovered_pages": [],
            }

        headers = {
            "Authorization": f"Bearer {token}",
            "Notion-Version": NOTION_API_VERSION,
            "Content-Type": "application/json",
        }

        now_iso = datetime.now(timezone.utc).isoformat()
        try:
            with httpx.Client(timeout=12.0) as client:
                me_res = client.get(f"{NOTION_BASE_URL}/users/me", headers=headers)
                if me_res.status_code != 200:
                    err_detail = ""
                    try:
                        err_detail = me_res.json().get("message", "")
                    except Exception:
                        err_detail = me_res.text[:200]
                    return {
                        "ok": False,
                        "status_code": me_res.status_code,
                        "error": f"Notion rejected the token ({me_res.status_code}): {err_detail or 'Unauthorized'}",
                        "discovered_pages": [],
                    }

                me_data = me_res.json()
                bot_info = me_data.get("bot") if isinstance(me_data.get("bot"), dict) else {}
                workspace_name = bot_info.get("workspace_name") or me_data.get("name") or "Notion Workspace"

            # Paginate ALL accessible pages, databases & Wikis (including parent breadcrumbs)
            from shared.notion_client import NotionClient

            discovered = NotionClient.list_all_accessible_items(
                token=token,
                max_items=200,
                cache_key_user=getattr(user, "username", None),
                bypass_cache=True,
            )

            try:
                store = cls._get_raw_store(user)
                notion_cfg = dict(store.get("notion") or {}) if isinstance(store.get("notion"), dict) else {}
                notion_cfg["last_tested_at"] = now_iso
                notion_cfg["last_test_status"] = "connected"
                if not notion_cfg.get("workspace_name") and workspace_name:
                    notion_cfg["workspace_name"] = workspace_name
                store["notion"] = notion_cfg
                cls._save_raw_store(user, store)
            except Exception:
                pass

            return {
                "ok": True,
                "bot_name": me_data.get("name") or "Notion Integration",
                "workspace_name": workspace_name,
                "discovered_count": len(discovered),
                "discovered_pages": discovered,
                "tested_at": now_iso,
            }
        except httpx.TimeoutException:
            return {
                "ok": False,
                "error": "Timed out connecting to Notion API. Please try again.",
                "discovered_pages": [],
            }
        except Exception as e:
            logger.warning(f"[Integrations] Notion test error for '{user.username}': {e}")
            return {
                "ok": False,
                "error": f"Connection error: {e}",
                "discovered_pages": [],
            }
