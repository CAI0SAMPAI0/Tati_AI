import hashlib
import os
import logging
from pathlib import Path
from typing import Optional
import cloudinary
import cloudinary.uploader

logger = logging.getLogger(__name__)

# SVG removido deliberadamente para prevenir Stored XSS via upload de imagens
ALLOWED_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".avif"}
ALLOWED_VIDEO_EXTS = {".mp4", ".webm", ".mov", ".m4v", ".ogg", ".ogv"}
MAX_IMAGE_BYTES = 15 * 1024 * 1024  # 15 MB
MAX_VIDEO_BYTES = 80 * 1024 * 1024  # 80 MB


class CloudinaryService:
    _configured = False

    @classmethod
    def is_configured(cls) -> bool:
        return bool(
            os.getenv("CLOUDINARY_CLOUD_NAME")
            and os.getenv("CLOUDINARY_API_KEY")
            and os.getenv("CLOUDINARY_API_SECRET")
        )

    @classmethod
    def configure(cls):
        if not cls._configured:
            cloud_name = os.getenv("CLOUDINARY_CLOUD_NAME")
            api_key = os.getenv("CLOUDINARY_API_KEY")
            api_secret = os.getenv("CLOUDINARY_API_SECRET")
            if cloud_name and api_key and api_secret:
                cloudinary.config(
                    cloud_name=cloud_name,
                    api_key=api_key,
                    api_secret=api_secret,
                    secure=True,
                )
                cls._configured = True

    @classmethod
    def upload_file(
        cls,
        file_content: bytes,
        filename: Optional[str] = "image.png",
        folder: str = "tati_ai/materials",
        public_id: Optional[str] = None,
    ) -> str:
        cls.configure()
        try:
            ext = os.path.splitext(filename or "")[1].lower()
            if ext in ALLOWED_IMAGE_EXTS:
                res_type = "image"
            elif ext in ALLOWED_VIDEO_EXTS or ext in {".avi", ".mp3", ".wav", ".m4a"}:
                res_type = "video"
            else:
                # PDF, PPTX, PPT, DOCX, DOC, ZIP, etc.
                res_type = "raw"

            upload_kwargs = {
                "folder": folder,
                "resource_type": res_type,
                "use_filename": True,
                "unique_filename": public_id is None,
            }
            if public_id:
                upload_kwargs["public_id"] = public_id
                upload_kwargs["overwrite"] = False

            res = cloudinary.uploader.upload(file_content, **upload_kwargs)
            return res.get("secure_url") or res.get("url") or ""
        except Exception as e:
            logger.error(f"[Cloudinary] Error uploading file: {e}")
            raise

    @classmethod
    def upload_from_url(cls, image_url: str) -> str:
        cls.configure()
        try:
            res = cloudinary.uploader.upload(
                image_url,
                folder="tati_ai/flashcards",
                resource_type="image",
            )
            return res.get("secure_url") or res.get("url") or ""
        except Exception as e:
            logger.error(f"[Cloudinary] Error uploading from url: {e}")
            raise


class FlashcardMediaService:
    """
    Salva imagens e vídeos de flashcards com deduplicação por hash SHA-256,
    cache em Redis e fallback automático para disco local (/app/media/flashcard_media)
    servido com Cache-Control imutável e suporte a HTTP Range para vídeos.
    """

    @classmethod
    def detect_media_type(
        cls, filename: str, content_type: str = ""
    ) -> tuple[str, str]:
        ext = os.path.splitext(filename or "")[1].lower()
        ct = (content_type or "").lower()

        if ext == ".svg" or "svg" in ct:
            raise ValueError(
                "Formato SVG não é permitido por segurança. Envie PNG, JPG, WEBP, GIF ou AVIF."
            )

        if ext in ALLOWED_VIDEO_EXTS or ct.startswith("video/"):
            if ext not in ALLOWED_VIDEO_EXTS:
                ext = ".webm" if "webm" in ct else ".mp4"
            return "video", ext

        if ext in ALLOWED_IMAGE_EXTS or ct.startswith("image/"):
            if ext not in ALLOWED_IMAGE_EXTS:
                if "png" in ct:
                    ext = ".png"
                elif "webp" in ct:
                    ext = ".webp"
                elif "gif" in ct:
                    ext = ".gif"
                else:
                    ext = ".jpg"
            return "image", ext

        raise ValueError(
            "Formato não suportado. Envie uma imagem (PNG, JPG, WEBP, GIF) ou vídeo (MP4, WEBM, MOV, OGG)."
        )

    @classmethod
    def save_media(
        cls,
        file_content: bytes,
        filename: str,
        content_type: str = "",
        request=None,
    ) -> dict:
        if not file_content:
            raise ValueError("Arquivo vazio.")

        media_type, ext = cls.detect_media_type(filename, content_type)
        max_bytes = MAX_VIDEO_BYTES if media_type == "video" else MAX_IMAGE_BYTES
        if len(file_content) > max_bytes:
            limit_mb = max_bytes // (1024 * 1024)
            raise ValueError(
                f"Arquivo excede o limite de {limit_mb} MB para {media_type}."
            )

        content_hash = hashlib.sha256(file_content).hexdigest()[:24]
        cache_key = f"flashcard_media_upload:{media_type}:{content_hash}"

        try:
            from django.core.cache import cache

            cached_url = cache.get(cache_key)
            if isinstance(cached_url, str) and cached_url.strip():
                return {
                    "url": cached_url,
                    "media_type": media_type,
                    "cached": True,
                }
        except Exception:
            pass

        url = ""
        if CloudinaryService.is_configured():
            try:
                url = CloudinaryService.upload_file(
                    file_content,
                    filename=f"fc_{content_hash}{ext}",
                    folder="tati_ai/flashcards",
                    public_id=f"fc_{content_hash}",
                )
            except Exception as err:
                logger.warning(
                    f"[FlashcardMedia] Falha no Cloudinary ({err}); salvando no disco local."
                )

        if not url:
            from django.conf import settings

            media_dir = Path(settings.MEDIA_ROOT) / "flashcard_media"
            media_dir.mkdir(parents=True, exist_ok=True)
            stored_name = f"fc_{content_hash}{ext}"
            target_path = media_dir / stored_name
            if not target_path.exists():
                target_path.write_bytes(file_content)

            rel_url = f"/media/flashcard_media/{stored_name}"
            api_base = (
                (os.getenv("API_URL") or os.getenv("BACKEND_BASE_URL") or "")
                .strip()
                .rstrip("/")
            )
            if api_base:
                url = f"{api_base}{rel_url}"
            elif request is not None:
                url = request.build_absolute_uri(rel_url)
            else:
                url = rel_url

        try:
            from django.core.cache import cache

            cache.set(cache_key, url, timeout=60 * 60 * 24 * 30)
        except Exception:
            pass

        return {
            "url": url,
            "media_type": media_type,
            "cached": False,
        }
