from __future__ import annotations

import base64
import json
import logging
import os
import re
import time
from typing import Any, Dict, Optional

import httpx
from asgiref.sync import sync_to_async
from django.conf import settings

logger = logging.getLogger(__name__)

TEACHER_TATY_ACCENT_ID = "teacher_taty"
TEACHER_TATY_DISPLAY_NAME = "Teacher Taty"
VOICE_PROFILE_CACHE_KEY = "cloned_voice_profile_teacher_taty_v1"

# Circuit breaker curto (30s) para não travar o TTS se o container OmniVoice estiver parado
_omnivoice_cooldown_until = 0.0
_last_synth_error = ""

SUGGESTED_RECORDING_SCRIPT = (
    "Hello! I'm Teacher Taty, and I'm so excited to practice English with you today. "
    "Take a deep breath, speak naturally, and don't worry about making mistakes — "
    "every single sentence helps you grow more confident and fluent!"
)


class OmniVoiceService:
    @staticmethod
    def get_api_url() -> str:
        return (os.getenv("OMNIVOICE_API_URL") or "").strip().rstrip("/")

    @classmethod
    def get_api_key(cls) -> str:
        # Em Hugging Face Spaces privados (*.hf.space), o proxy do HF exige Authorization: Bearer <HF_TOKEN>
        if ".hf.space" in cls.get_api_url().lower():
            hf_tok = (os.getenv("HF_TOKEN") or "").strip()
            if hf_tok:
                return hf_tok
        return (os.getenv("OMNIVOICE_API_KEY") or "").strip()

    @classmethod
    def get_headers(cls) -> Dict[str, str]:
        headers: Dict[str, str] = {}
        key = cls.get_api_key()
        if key:
            headers["Authorization"] = f"Bearer {key}"
        return headers

    @staticmethod
    def _voice_storage_dir() -> str:
        media_root = str(getattr(settings, "MEDIA_ROOT", "") or "/app/media")
        out_dir = os.path.join(media_root, "voice_clones")
        os.makedirs(out_dir, exist_ok=True)
        return out_dir

    @classmethod
    def invalidate_cache(cls) -> None:
        try:
            from shared.cache import sync_cache_delete

            sync_cache_delete(VOICE_PROFILE_CACHE_KEY)
        except Exception:
            pass

    @classmethod
    def get_profile_record(
        cls, accent_id: str = TEACHER_TATY_ACCENT_ID, *, use_cache: bool = True
    ) -> Optional[Dict[str, Any]]:
        from shared.cache import sync_cache_get, sync_cache_set

        if use_cache and accent_id == TEACHER_TATY_ACCENT_ID:
            cached = sync_cache_get(VOICE_PROFILE_CACHE_KEY)
            if isinstance(cached, dict):
                return cached if cached.get("exists") else None

        try:
            from apps.dashboard.models import ClonedVoiceProfile

            row = ClonedVoiceProfile.objects.filter(accent_id=accent_id).first()
            if not row:
                if use_cache and accent_id == TEACHER_TATY_ACCENT_ID:
                    sync_cache_set(VOICE_PROFILE_CACHE_KEY, {"exists": False}, ttl=60)
                return None

            ref_path = row.reference_audio_path or ""
            has_ref = bool(ref_path and os.path.isfile(ref_path))
            data = {
                "exists": True,
                "id": str(row.id),
                "accent_id": row.accent_id,
                "display_name": row.display_name,
                "provider": row.provider,
                "remote_profile_id": row.remote_profile_id or "",
                "has_reference_audio": has_ref,
                "reference_audio_filename": (
                    os.path.basename(ref_path) if has_ref else ""
                ),
                "reference_audio_path": ref_path,
                "reference_transcript": row.reference_transcript or "",
                "model_name": row.model_name or "omnivoice",
                "language": row.language or "Auto",
                "speech_speed": float(getattr(row, "speech_speed", 0.92) or 0.92),
                "is_active": bool(row.is_active),
                "recorded_by": row.recorded_by or "",
                "updated_at": row.updated_at.isoformat() if row.updated_at else None,
            }
            if use_cache and accent_id == TEACHER_TATY_ACCENT_ID:
                sync_cache_set(VOICE_PROFILE_CACHE_KEY, data, ttl=60)
            return data
        except Exception as exc:
            logger.debug("[OmniVoice] get_profile_record skipped: %s", exc)
            return None

    @classmethod
    def get_cache_signature(cls, accent_id: str = TEACHER_TATY_ACCENT_ID) -> str:
        """Retorna assinatura versionada (profile_id + speech_speed) para invalidar cache de TTS ao ajustar voz/velocidade."""
        prof = cls.get_profile_record(accent_id, use_cache=True)
        if not prof or not prof.get("is_active") or not prof.get("remote_profile_id"):
            return "inactive"
        spd = float(prof.get("speech_speed", 0.92) or 0.92)
        return f"{prof.get('remote_profile_id')}:{spd:.2f}"

    @classmethod
    def is_teacher_taty_accent_available(cls) -> bool:
        """Retorna True somente se o perfil 'teacher_taty' estiver ativo e clonado/configurado."""
        if not cls.get_api_url():
            return False
        prof = cls.get_profile_record(TEACHER_TATY_ACCENT_ID, use_cache=True)
        if not prof:
            return False
        return bool(prof.get("is_active") and prof.get("remote_profile_id"))

    @classmethod
    def get_server_status(cls) -> Dict[str, Any]:
        api_url = cls.get_api_url()
        prof = cls.get_profile_record(TEACHER_TATY_ACCENT_ID, use_cache=False)
        server_info: Dict[str, Any] = {
            "configured": bool(api_url),
            "api_url": api_url,
            "online": False,
            "device": "unknown",
            "version": "",
            "detail": "",
        }
        if api_url:
            try:
                low_url = api_url.lower()
                status_timeout = (
                    20.0 if (".modal.run" in low_url or ".hf.space" in low_url) else 6.0
                )
                with httpx.Client(timeout=status_timeout) as client:
                    resp = client.get(f"{api_url}/health", headers=cls.get_headers())
                    if resp.status_code != 200:
                        resp = client.get(
                            f"{api_url}/system/info", headers=cls.get_headers()
                        )
                    if resp.status_code == 200:
                        info = resp.json() if resp.content else {}
                        server_info["online"] = True
                        server_info["device"] = str(
                            info.get("device")
                            or (
                                "cuda"
                                if info.get("cuda_available") or info.get("gpu")
                                else "cpu"
                            )
                        )
                        server_info["version"] = str(
                            info.get("version") or info.get("app_version") or ""
                        )
                        server_info["raw_info"] = info
                    else:
                        server_info["detail"] = f"HTTP {resp.status_code}"
            except Exception as exc:
                server_info["detail"] = str(exc)[:180]
        else:
            server_info["detail"] = (
                "OMNIVOICE_API_URL não definido. Localmente rode o container VoiceStudio (porta 3900) "
                "e defina OMNIVOICE_API_URL=http://omnivoice:3900 (ou http://host.docker.internal:3900)."
            )

        return {
            "ok": True,
            "server": server_info,
            "profile": prof,
            "accent_available": bool(
                server_info["configured"]
                and prof
                and prof.get("is_active")
                and prof.get("remote_profile_id")
            ),
            "suggested_script": SUGGESTED_RECORDING_SCRIPT,
            "docker_cpu_cmd": (
                "docker run -d --pull always --name omnivoice "
                "-p 127.0.0.1:3900:3900 "
                "-v omnivoice-data:/app/omnivoice_data "
                "-v ~/.cache/huggingface:/root/.cache/huggingface "
                "ghcr.io/voicestudio-labs/voicestudio:stable"
            ),
            "docker_gpu_cmd": (
                "docker run -d --pull always --name omnivoice --gpus all "
                "-p 127.0.0.1:3900:3900 "
                "-v omnivoice-data:/app/omnivoice_data "
                "-v ~/.cache/huggingface:/root/.cache/huggingface "
                "ghcr.io/voicestudio-labs/voicestudio:stable"
            ),
        }

    @classmethod
    def register_and_clone_voice(
        cls,
        *,
        staff_user,
        audio_bytes: bytes,
        filename: str = "teacher_taty_sample.webm",
        reference_transcript: str = "",
        display_name: str = TEACHER_TATY_DISPLAY_NAME,
        language: str = "Auto",
        speech_speed: Optional[float] = None,
        activate: bool = False,
    ) -> Dict[str, Any]:
        from apps.dashboard.models import ClonedVoiceProfile

        if not audio_bytes or len(audio_bytes) < 512:
            return {
                "ok": False,
                "error": "Áudio muito curto ou vazio. Grave pelo menos 6 a 15 segundos de fala limpa.",
            }
        if len(audio_bytes) > 25 * 1024 * 1024:
            return {"ok": False, "error": "Arquivo de áudio excede o limite de 25 MB."}

        ext = os.path.splitext(filename or "sample.webm")[1].lower()
        if ext not in (".wav", ".mp3", ".webm", ".ogg", ".m4a", ".flac"):
            ext = ".webm"

        out_dir = cls._voice_storage_dir()
        safe_name = f"teacher_taty_ref{ext}"
        local_path = os.path.join(out_dir, safe_name)
        with open(local_path, "wb") as f:
            f.write(audio_bytes)

        # Transcrição automática do áudio enviado (Groq Whisper / Gemini STT) — sem exigir digitação manual
        transcript = (reference_transcript or "").strip()
        if not transcript:
            try:
                from asgiref.sync import async_to_sync
                from apps.chat.services.audio import AudioService

                auto_text = async_to_sync(AudioService.transcribe_audio_async)(
                    audio_bytes
                )
                if auto_text and auto_text.strip():
                    transcript = auto_text.strip()[:1000]
            except Exception as stt_exc:
                logger.debug("[OmniVoice] Transcrição automática ignorada: %s", stt_exc)
        if not transcript:
            transcript = SUGGESTED_RECORDING_SCRIPT
        clean_display = (display_name or TEACHER_TATY_DISPLAY_NAME).strip()[
            :120
        ] or TEACHER_TATY_DISPLAY_NAME

        remote_profile_id = ""
        clone_warning = ""
        api_url = cls.get_api_url()

        if api_url:
            try:
                mime_map = {
                    ".wav": "audio/wav",
                    ".mp3": "audio/mpeg",
                    ".webm": "audio/webm",
                    ".ogg": "audio/ogg",
                    ".m4a": "audio/mp4",
                    ".flac": "audio/flac",
                }
                mime = mime_map.get(ext, "audio/webm")
                files = {"ref_audio": (safe_name, audio_bytes, mime)}
                form_data = {
                    "name": clean_display,
                    "kind": "clone",
                    "ref_text": transcript,
                    "language": (language or "Auto").strip(),
                }
                with httpx.Client(timeout=90.0) as client:
                    resp = client.post(
                        f"{api_url}/profiles",
                        headers=cls.get_headers(),
                        data=form_data,
                        files=files,
                    )
                if resp.status_code in (200, 201):
                    body = resp.json() if resp.content else {}
                    remote_profile_id = str(
                        body.get("id")
                        or body.get("profile_id")
                        or (body.get("profile") or {}).get("id")
                        or clean_display
                    ).strip()
                else:
                    clone_warning = (
                        f"Amostra salva localmente, mas o servidor OmniVoice respondeu HTTP {resp.status_code}: "
                        f"{resp.text[:200]}"
                    )
            except Exception as exc:
                clone_warning = f"Amostra salva no sistema! Porém o servidor OmniVoice ({api_url}) não estava acessível no momento: {exc}"
        else:
            clone_warning = (
                "Amostra de voz gravada e salva com segurança! Assim que o servidor OmniVoice (OMNIVOICE_API_URL) "
                "estiver conectado, basta clicar em 'Clonar / Sincronizar' para ativar o accent Teacher Taty."
            )

        row, _ = ClonedVoiceProfile.objects.update_or_create(
            accent_id=TEACHER_TATY_ACCENT_ID,
            defaults={
                "display_name": clean_display,
                "provider": "omnivoice",
                "remote_profile_id": remote_profile_id
                or (
                    ClonedVoiceProfile.objects.filter(accent_id=TEACHER_TATY_ACCENT_ID)
                    .values_list("remote_profile_id", flat=True)
                    .first()
                    or ""
                ),
                "reference_audio_path": local_path,
                "reference_transcript": transcript,
                "language": (language or "Auto").strip()[:32],
                "speech_speed": (
                    max(0.70, min(1.30, float(speech_speed)))
                    if speech_speed is not None
                    else (
                        ClonedVoiceProfile.objects.filter(
                            accent_id=TEACHER_TATY_ACCENT_ID
                        )
                        .values_list("speech_speed", flat=True)
                        .first()
                        or 0.92
                    )
                ),
                "is_active": bool(activate and remote_profile_id),
                "recorded_by": getattr(staff_user, "username", ""),
            },
        )
        cls.invalidate_cache()
        return {
            "ok": True,
            "cloned_remote": bool(remote_profile_id),
            "warning": clone_warning,
            "profile": cls.get_profile_record(TEACHER_TATY_ACCENT_ID, use_cache=False),
        }

    @classmethod
    def update_settings(cls, *, speech_speed: Optional[float] = None) -> Dict[str, Any]:
        from apps.dashboard.models import ClonedVoiceProfile

        row = ClonedVoiceProfile.objects.filter(
            accent_id=TEACHER_TATY_ACCENT_ID
        ).first()
        if not row:
            return {
                "ok": False,
                "error": "Grave ou envie uma amostra de voz antes de ajustar a velocidade.",
            }
        if speech_speed is not None:
            row.speech_speed = round(max(0.70, min(1.30, float(speech_speed))), 2)
            row.save(update_fields=["speech_speed", "updated_at"])
            cls.invalidate_cache()
        return {
            "ok": True,
            "profile": cls.get_profile_record(TEACHER_TATY_ACCENT_ID, use_cache=False),
        }

    @classmethod
    def toggle_active(cls, *, is_active: bool) -> Dict[str, Any]:
        from apps.dashboard.models import ClonedVoiceProfile

        row = ClonedVoiceProfile.objects.filter(
            accent_id=TEACHER_TATY_ACCENT_ID
        ).first()
        if not row:
            return {
                "ok": False,
                "error": "Grave ou envie uma amostra de voz antes de ativar o accent Teacher Taty.",
            }
        if is_active and not row.remote_profile_id:
            return {
                "ok": False,
                "error": "A amostra foi salva, mas ainda não foi clonada no servidor OmniVoice. Conecte o OmniVoice e clique em Clonar Voz primeiro.",
            }
        row.is_active = bool(is_active)
        row.save(update_fields=["is_active", "updated_at"])
        cls.invalidate_cache()
        return {
            "ok": True,
            "profile": cls.get_profile_record(TEACHER_TATY_ACCENT_ID, use_cache=False),
        }

    @classmethod
    def delete_profile(cls) -> Dict[str, Any]:
        from apps.dashboard.models import ClonedVoiceProfile

        row = ClonedVoiceProfile.objects.filter(
            accent_id=TEACHER_TATY_ACCENT_ID
        ).first()
        if row:
            if row.reference_audio_path and os.path.isfile(row.reference_audio_path):
                try:
                    os.remove(row.reference_audio_path)
                except OSError:
                    pass
            row.delete()
        cls.invalidate_cache()
        return {"ok": True, "deleted": True}

    @classmethod
    def get_last_error(cls) -> str:
        return _last_synth_error

    @classmethod
    async def _synthesize_via_gradio_queue(
        cls,
        *,
        api_url: str,
        text: str,
        voice_id: str,
        speed: float,
        timeout: float,
    ) -> tuple[str, str]:
        """
        Invoca `@spaces.GPU` no HF Space via Gradio Queue API:
          1. POST {api_url}/call/synthesize_tts  -> {"event_id": "..."}
          2. GET  {api_url}/call/synthesize_tts/{event_id} (SSE) -> event: complete / data: ["<b64_mp3>"]
        Retorna (audio_base64, error_message).
        """
        headers = {**cls.get_headers(), "Content-Type": "application/json"}
        call_url = f"{api_url}/call/synthesize_tts"
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(timeout, connect=15.0, read=timeout)
        ) as client:
            init_resp = await client.post(
                call_url,
                headers=headers,
                json={"data": [text, voice_id, speed]},
            )
            if init_resp.status_code == 404:
                return "", "__GRADIO_ENDPOINT_NOT_FOUND__"
            if init_resp.status_code != 200:
                return (
                    "",
                    f"Gradio Queue HTTP {init_resp.status_code}: {init_resp.text[:160]}",
                )

            init_data = init_resp.json() if init_resp.content else {}
            event_id = str(init_data.get("event_id") or "").strip()
            if not event_id:
                return "", "Gradio Queue não retornou event_id."

            event_name = ""
            error_detail = ""
            sse_url = f"{call_url}/{event_id}"
            async with client.stream(
                "GET", sse_url, headers=cls.get_headers()
            ) as sse_resp:
                if sse_resp.status_code != 200:
                    body = (await sse_resp.aread()).decode("utf-8", "ignore")[:160]
                    return "", f"Gradio SSE HTTP {sse_resp.status_code}: {body}"

                async for raw_line in sse_resp.aiter_lines():
                    line = (raw_line or "").strip()
                    if not line:
                        continue
                    if line.startswith("event:"):
                        event_name = line[len("event:") :].strip().lower()
                        continue
                    if not line.startswith("data:"):
                        continue
                    data_str = line[len("data:") :].strip()
                    if event_name == "complete":
                        try:
                            parsed = json.loads(data_str)
                            if (
                                isinstance(parsed, list)
                                and parsed
                                and isinstance(parsed[0], str)
                                and len(parsed[0]) > 200
                            ):
                                return parsed[0], ""
                        except Exception as parse_exc:
                            return "", f"Erro ao decodificar resposta SSE: {parse_exc}"
                        return "", "Gradio Queue retornou áudio vazio."
                    if event_name == "error":
                        try:
                            err_parsed = json.loads(data_str)
                            if isinstance(err_parsed, dict):
                                error_detail = str(
                                    err_parsed.get("message")
                                    or err_parsed.get("error")
                                    or data_str
                                )
                            else:
                                error_detail = str(err_parsed or data_str)
                        except Exception:
                            error_detail = data_str
                        return "", f"ZeroGPU error: {error_detail[:220]}"

            return "", error_detail or "Stream SSE encerrado sem áudio."

    @classmethod
    async def synthesize_speech_async(
        cls,
        text: str,
        *,
        accent_id: str = TEACHER_TATY_ACCENT_ID,
        allow_inactive: bool = False,
        speed: Optional[float] = None,
        timeout: float = 35.0,
    ) -> str:
        """
        Sintetiza fala via HF Space ZeroGPU (Gradio Queue `/call/synthesize_tts`) ou
        VoiceStudio OpenAI-compatible `POST /v1/audio/speech`, retornando MP3 em base64
        (ou string vazia para acionar fallback imediato no Edge-TTS).
        """
        global _omnivoice_cooldown_until, _last_synth_error
        _last_synth_error = ""

        api_url = cls.get_api_url()
        if not api_url:
            return ""

        now = time.time()
        if not allow_inactive and now < _omnivoice_cooldown_until:
            return ""

        prof = await sync_to_async(cls.get_profile_record)(
            accent_id, use_cache=not allow_inactive
        )
        if not prof:
            return ""
        if not allow_inactive and not prof.get("is_active"):
            return ""
        voice_id = (prof.get("remote_profile_id") or "").strip()
        if not voice_id:
            return ""

        effective_speed = round(
            max(
                0.70,
                min(
                    1.30,
                    float(
                        speed if speed is not None else prof.get("speech_speed", 0.92)
                    ),
                ),
            ),
            2,
        )

        # Em HF Spaces (*.hf.space), usa Gradio Queue API para acionar `@spaces.GPU` (ZeroGPU Chatterbox-Turbo)
        is_hf_space = ".hf.space" in api_url.lower()
        if is_hf_space:
            hf_timeout = max(float(timeout), 65.0)
            try:
                audio_b64, err_msg = await cls._synthesize_via_gradio_queue(
                    api_url=api_url,
                    text=text,
                    voice_id=voice_id,
                    speed=effective_speed,
                    timeout=hf_timeout,
                )
                if audio_b64:
                    return audio_b64
                if err_msg != "__GRADIO_ENDPOINT_NOT_FOUND__":
                    _last_synth_error = err_msg
                    logger.warning(
                        "[OmniVoice] HF ZeroGPU falhou para voz '%s' (%s). Acionando fallback Edge-TTS.",
                        voice_id,
                        _last_synth_error,
                    )
                    if not allow_inactive:
                        _omnivoice_cooldown_until = time.time() + 30.0
                    return ""
            except Exception as exc:
                _last_synth_error = str(exc)[:200]
                logger.warning(
                    "[OmniVoice] Erro no HF ZeroGPU para voz '%s': %s. Acionando fallback Edge-TTS.",
                    voice_id,
                    exc,
                )
                if not allow_inactive:
                    _omnivoice_cooldown_until = time.time() + 30.0
                return ""

        payload = {
            "model": prof.get("model_name") or "omnivoice",
            "input": text,
            "voice": voice_id,
            "response_format": "mp3",
            "speed": effective_speed,
        }
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                resp = await client.post(
                    f"{api_url}/v1/audio/speech",
                    headers={**cls.get_headers(), "Content-Type": "application/json"},
                    json=payload,
                )
            if resp.status_code == 200 and resp.content and len(resp.content) > 200:
                return base64.b64encode(resp.content).decode("ascii")
            err_msg = ""
            try:
                err_json = resp.json()
                if isinstance(err_json, dict):
                    err_obj = err_json.get("error") or err_json.get("detail")
                    if isinstance(err_obj, dict):
                        err_msg = str(err_obj.get("message") or "")
                    elif isinstance(err_obj, str):
                        err_msg = err_obj
            except Exception:
                pass
            _last_synth_error = err_msg or f"HTTP {resp.status_code}: {resp.text[:160]}"
            logger.warning(
                "[OmniVoice] /v1/audio/speech retornou HTTP %s (%s). Acionando fallback Edge-TTS.",
                resp.status_code,
                _last_synth_error,
            )
            if not allow_inactive:
                _omnivoice_cooldown_until = time.time() + 30.0
        except Exception as exc:
            _last_synth_error = str(exc)[:200]
            logger.warning(
                "[OmniVoice] Erro ao sintetizar voz '%s': %s. Acionando fallback Edge-TTS.",
                voice_id,
                exc,
            )
            if not allow_inactive:
                _omnivoice_cooldown_until = time.time() + 30.0
        return ""
