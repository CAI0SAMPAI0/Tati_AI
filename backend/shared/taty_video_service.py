from __future__ import annotations

import hashlib
import logging
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

import httpx
from django.conf import settings

logger = logging.getLogger(__name__)

MAX_VIDEO_UPLOAD_BYTES = 85 * 1024 * 1024  # 85 MB
HEYGEN_API_BASE = "https://api.heygen.com"


class TatyVideoService:
    """Gerencia vídeos de dica (gravação manual + HeyGen opcional) hospedados no Cloudinary."""

    @classmethod
    def get_status(cls, user=None) -> Dict[str, Any]:
        from apps.activities.services.assets import CloudinaryService
        from shared.integrations_service import StaffIntegrationsService

        hg = (
            StaffIntegrationsService.get_heygen_runtime_config(user)
            if user is not None
            else {}
        )
        hg_enabled = bool(hg.get("enabled", False))
        hg_has_key = bool(hg.get("api_key"))
        hg_has_avatar = bool(hg.get("avatar_id"))
        hg_has_voice = bool(hg.get("voice_id"))
        hg_ready = bool(hg_enabled and hg_has_key and hg_has_avatar and hg_has_voice)

        return {
            "cloudinary_ready": CloudinaryService.is_configured(),
            "heygen_enabled": hg_enabled,
            "heygen_configured": bool(hg_has_key and hg_has_avatar and hg_has_voice),
            "heygen_ready": hg_ready,
            "mode": "heygen" if hg_ready else "manual",
        }

    @classmethod
    def _upload_video_to_storage(
        cls,
        file_bytes: bytes,
        filename: str,
        folder: str = "tati_ai/trail_videos",
        public_id: Optional[str] = None,
        request=None,
    ) -> str:
        from apps.activities.services.assets import CloudinaryService

        ext = Path(filename or "video.mp4").suffix.lower() or ".mp4"
        if ext not in {".mp4", ".webm", ".mov", ".m4v"}:
            ext = ".mp4"

        url = ""
        if CloudinaryService.is_configured():
            try:
                url = CloudinaryService.upload_file(
                    file_bytes,
                    filename=filename or f"taty_tip{ext}",
                    folder=folder,
                    public_id=public_id,
                )
            except Exception as exc:
                logger.warning(
                    "[TatyVideo] Falha ao subir vídeo no Cloudinary (%s); usando disco local.",
                    exc,
                )

        if not url:
            media_root = Path(str(getattr(settings, "MEDIA_ROOT", "") or "/app/media"))
            out_dir = media_root / "trail_videos"
            out_dir.mkdir(parents=True, exist_ok=True)
            digest = hashlib.sha256(file_bytes).hexdigest()[:18]
            stored_name = f"{public_id or f'vid_{digest}'}{ext}"
            (out_dir / stored_name).write_bytes(file_bytes)
            rel_url = f"/media/trail_videos/{stored_name}"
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

        return url

    @classmethod
    def upload_manual_step_video(
        cls,
        *,
        file_bytes: bytes,
        filename: str,
        request=None,
    ) -> Dict[str, Any]:
        if not file_bytes or len(file_bytes) < 2048:
            return {"ok": False, "error": "Arquivo de vídeo vazio ou inválido."}
        if len(file_bytes) > MAX_VIDEO_UPLOAD_BYTES:
            return {"ok": False, "error": "Vídeo excede o limite de 85 MB."}
        digest = hashlib.sha256(file_bytes).hexdigest()[:16]
        url = cls._upload_video_to_storage(
            file_bytes=file_bytes,
            filename=filename or "taty_tip.mp4",
            folder="tati_ai/trail_videos",
            public_id=f"manual_{digest}",
            request=request,
        )
        return {
            "ok": True,
            "video_url": url,
            "provider": "manual",
            "size_bytes": len(file_bytes),
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }

    @classmethod
    def generate_heygen_step_video(
        cls,
        *,
        user,
        script_text: str,
        speed: float = 1.0,
        request=None,
    ) -> Dict[str, Any]:
        """Gera vídeo pela HeyGen API v2 usando as chaves configuradas pela Tatiana em Agente → Conexões."""
        from shared.integrations_service import StaffIntegrationsService

        clean_script = re.sub(r"\s+", " ", (script_text or "").strip())
        if len(clean_script) < 5:
            return {
                "ok": False,
                "error": "Escreva um roteiro curto de dica para gerar o vídeo no HeyGen.",
            }
        if len(clean_script) > 1200:
            clean_script = clean_script[:1200].rsplit(" ", 1)[0]

        hg = StaffIntegrationsService.get_heygen_runtime_config(user)
        if not hg.get("enabled") or not hg.get("api_key"):
            return {
                "ok": False,
                "error": (
                    "HeyGen ainda não está ativado. Configure sua API Key, Avatar ID e Voice ID "
                    "em Agente → Conexões → HeyGen (ou grave o vídeo manualmente pela câmera)."
                ),
            }
        if not hg.get("avatar_id") or not hg.get("voice_id"):
            return {
                "ok": False,
                "error": "Preencha o Avatar ID e o Voice ID do HeyGen em Agente → Conexões antes de gerar.",
            }

        headers = {
            "X-Api-Key": hg["api_key"],
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        clamped_speed = max(0.75, min(1.35, float(speed or 1.0)))
        payload = {
            "video_inputs": [
                {
                    "character": {
                        "type": "avatar",
                        "avatar_id": hg["avatar_id"],
                        "avatar_style": "normal",
                    },
                    "voice": {
                        "type": "text",
                        "input_text": clean_script,
                        "voice_id": hg["voice_id"],
                        "speed": clamped_speed,
                    },
                }
            ],
            "dimension": {"width": 720, "height": 1280},
            "test": False,
        }

        try:
            t0 = time.time()
            with httpx.Client(timeout=30.0) as client:
                gen_res = client.post(
                    f"{HEYGEN_API_BASE}/v2/video/generate",
                    headers=headers,
                    json=payload,
                )
            if gen_res.status_code not in (200, 201):
                return {
                    "ok": False,
                    "error": f"HeyGen API retornou HTTP {gen_res.status_code}: {gen_res.text[:240]}",
                }
            body = gen_res.json() or {}
            video_id = ((body.get("data") or {}).get("video_id") or "").strip()
            if not video_id:
                return {
                    "ok": False,
                    "error": f"HeyGen não retornou video_id: {str(body)[:220]}",
                }

            # Polling de conclusão (até ~4 min)
            remote_video_url = ""
            duration_sec = None
            deadline = time.time() + 240.0
            with httpx.Client(timeout=20.0) as client:
                while time.time() < deadline:
                    st_res = client.get(
                        f"{HEYGEN_API_BASE}/v1/video_status.get",
                        params={"video_id": video_id},
                        headers={
                            "X-Api-Key": hg["api_key"],
                            "Accept": "application/json",
                        },
                    )
                    if st_res.status_code == 200:
                        st_data = (st_res.json() or {}).get("data") or {}
                        st = str(st_data.get("status") or "").lower()
                        if st == "completed" and st_data.get("video_url"):
                            remote_video_url = str(st_data["video_url"]).strip()
                            duration_sec = st_data.get("duration")
                            break
                        if st in ("failed", "error"):
                            err_detail = (
                                st_data.get("error")
                                or "Falha no processamento do HeyGen."
                            )
                            return {
                                "ok": False,
                                "error": f"HeyGen falhou: {str(err_detail)[:220]}",
                            }
                    time.sleep(4.0)

            if not remote_video_url:
                return {
                    "ok": False,
                    "error": "HeyGen demorou mais de 4 minutos para concluir o vídeo. Tente novamente em instantes.",
                }

            # Espelha o MP4 do HeyGen no Cloudinary (URLs do HeyGen expiram com o tempo!)
            with httpx.Client(timeout=90.0, follow_redirects=True) as client:
                dl = client.get(remote_video_url)
                if dl.status_code != 200 or len(dl.content) < 2048:
                    return {
                        "ok": False,
                        "error": f"Falha ao baixar o vídeo gerado pelo HeyGen (HTTP {dl.status_code}).",
                    }
                mp4_bytes = dl.content

            digest = hashlib.sha256(mp4_bytes).hexdigest()[:16]
            permanent_url = cls._upload_video_to_storage(
                file_bytes=mp4_bytes,
                filename=f"heygen_{digest}.mp4",
                folder="tati_ai/trail_videos",
                public_id=f"heygen_{digest}",
                request=request,
            )
            return {
                "ok": True,
                "video_url": permanent_url,
                "provider": "heygen",
                "script_text": clean_script,
                "duration_seconds": duration_sec,
                "size_bytes": len(mp4_bytes),
                "elapsed_seconds": round(time.time() - t0, 2),
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
        except Exception as exc:
            logger.exception("[TatyVideo] Erro HeyGen: %s", exc)
            return {
                "ok": False,
                "error": f"Erro ao gerar vídeo no HeyGen: {str(exc)[:240]}",
            }

    @classmethod
    def suggest_tip_script(
        cls,
        *,
        activity_title: str,
        category: str = "grammar",
        level: str = "A1",
        student_name: str = "",
        teacher_notes: str = "",
        language: str = "mixed",
    ) -> str:
        """Sugere um roteiro curto (15-20s) no estilo da Teacher Taty (para ler na câmera ou enviar ao HeyGen)."""
        title = (activity_title or "this activity").strip()
        cat = (category or "grammar").strip().lower()
        lvl = (level or "A1").strip().upper()
        lang = (language or "mixed").strip().lower()
        first_name = (student_name or "").strip().split()[0] if student_name else ""

        lang_rule = {
            "mixed": (
                "Escreva em Português do Brasil bem natural e acolhedor, misturando expressões curtas "
                "e termos-chave em inglês (como uma professora de inglês brasileira falando com o aluno)."
            ),
            "pt": "Escreva em Português do Brasil natural, acolhedor e direto.",
            "en": f"Write in natural, encouraging English adapted to CEFR level {lvl}.",
        }.get(lang, "Escreva em Português do Brasil misturando termos-chave em inglês.")

        prompt = (
            "Você é a Teacher Taty (professora de inglês acolhedora e didática). "
            "Crie um roteiro CURTÍSSIMO de vídeo (35 a 55 palavras, cerca de 15 a 20 segundos falando) "
            f"dando 1 dica prática e motivadora antes do aluno começar a atividade '{title}' "
            f"(categoria: {cat}, nível: {lvl}). "
            f"{lang_rule} "
            + (
                f"Pode mencionar o aluno pelo primeiro nome ({first_name}) no início. "
                if first_name
                else ""
            )
            + (
                f"Observação extra da professora: {teacher_notes}. "
                if teacher_notes
                else ""
            )
            + "Retorne APENAS o texto falado puro (sem aspas, sem emojis, sem marcações de palco ou asteriscos)."
        )

        try:
            gemini_key = (
                os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or ""
            ).strip()
            if gemini_key:
                url = (
                    "https://generativelanguage.googleapis.com/v1beta/models/"
                    f"gemini-2.5-flash:generateContent?key={gemini_key}"
                )
                with httpx.Client(timeout=15.0) as client:
                    r = client.post(
                        url,
                        json={"contents": [{"parts": [{"text": prompt}]}]},
                    )
                    if r.status_code == 200:
                        cands = (r.json() or {}).get("candidates") or []
                        parts = (
                            ((cands[0].get("content") or {}).get("parts") or [])
                            if cands
                            else []
                        )
                        txt = "".join(p.get("text", "") for p in parts).strip()
                        txt = re.sub(r"[*_`#\"“”]+", "", txt).strip()
                        if len(txt) >= 15:
                            return txt
        except Exception as exc:
            logger.debug("[TatyVideo] Gemini script suggest fallback: %s", exc)

        greet = f"Oi, {first_name}!" if first_name else "Hey, tudo bem?"
        if lang == "en":
            return (
                f"Hey{' ' + first_name if first_name else ''}! Before you start {title}, take a deep breath "
                f"and pay close attention to the context of each sentence. Read out loud whenever you can — "
                f"you've got this! Let's go!"
            )
        return (
            f"{greet} Antes de começar a atividade {title}, vai uma dica rápida: "
            f"leia cada frase com calma prestando atenção no contexto e tente falar os exemplos em voz alta. "
            f"Não precisa correr, o foco é entender de verdade. You've got this, vamos lá!"
        )
