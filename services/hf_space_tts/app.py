"""
Tati_AI — Servidor de Clonagem de Voz no Hugging Face Spaces (ZeroGPU + Chatterbox-Turbo).

Destaques:
- Motor Resemble AI Chatterbox-Turbo (350M, licença MIT comercial) rodando em GPU real via ZeroGPU (@spaces.GPU).
- Fidelidade de timbre desde o milissegundo 0, inclusive em palavras curtas ("Hello!", "Hi!", "Sure.").
- Endpoints leves (/health, /system/info, /profiles) rodam 100% em CPU sem gastar cota de ZeroGPU.
- Síntese neural roda via Gradio Queue (`POST /gradio_api/call/synthesize_tts` + SSE) alocando GPU sob demanda.
- Persistência eterna dos perfis de voz no Dataset privado do Hugging Face (`HF_PROFILES_REPO`).
"""

from __future__ import annotations

import base64
import io
import json
import logging
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

try:
    import spaces
except ImportError:
    spaces = None  # type: ignore

import gradio as gr
import numpy as np
import scipy.io.wavfile as wavfile
import torch
from fastapi import APIRouter, FastAPI, File, Form, HTTPException, UploadFile

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("tati_hf_audio")

DATA_DIR = Path(os.getenv("VOICE_TTS_DATA_DIR", "/tmp/tati_voice_data"))
PROFILES_DIR = DATA_DIR / "profiles"
PROFILES_DIR.mkdir(parents=True, exist_ok=True)

HF_TOKEN = (os.getenv("HF_TOKEN") or "").strip()
HF_PROFILES_REPO = (os.getenv("HF_PROFILES_REPO") or "").strip()

voice_router = APIRouter()

_model_lock = threading.Lock()
_turbo_model: Any = None
_model_error: str = ""


def _ensure_chatterbox_installed() -> None:
    """Instala o pacote pure-python chatterbox-tts (108 KB) com --no-deps para manter torch==2.11.0 (Blackwell sm_120)."""
    try:
        import chatterbox  # noqa: F401
        return
    except ImportError:
        pass
    logger.info("Instalando chatterbox-tts==0.1.7 (--no-deps) para manter torch==2.11.0 Blackwell...")
    subprocess.check_call(
        [sys.executable, "-m", "pip", "install", "--no-deps", "--no-cache-dir", "chatterbox-tts==0.1.7"]
    )


def _load_turbo_model(device: Optional[str] = None) -> Any:
    global _turbo_model, _model_error
    if _turbo_model is not None:
        return _turbo_model
    with _model_lock:
        if _turbo_model is not None:
            return _turbo_model
        try:
            _ensure_chatterbox_installed()
            try:
                import perth

                if getattr(perth, "PerthImplicitWatermarker", None) is None:
                    perth.PerthImplicitWatermarker = perth.DummyWatermarker
                    logger.info("Patch perth aplicado: DummyWatermarker (setuptools>=81 sem pkg_resources).")
            except Exception:
                pass

            from chatterbox.tts_turbo import ChatterboxTurboTTS

            target_device = device or ("cuda" if torch.cuda.is_available() else "cpu")
            t0 = time.time()
            logger.info("Carregando ResembleAI/chatterbox-turbo em device=%s...", target_device)
            _turbo_model = ChatterboxTurboTTS.from_pretrained(device=target_device)
            _model_error = ""
            logger.info(
                "Chatterbox-Turbo carregado em %.2fs (sr=%s, device=%s)",
                time.time() - t0,
                getattr(_turbo_model, "sr", 24000),
                target_device,
            )
            return _turbo_model
        except Exception as exc:
            _model_error = str(exc)
            logger.error("Falha ao carregar Chatterbox-Turbo: %s", exc)
            raise


# Em HF ZeroGPU, carregar o modelo no startup (com `spaces` já importado antes do `torch`)
# permite que o ZeroGPU faça snapshot na memória compartilhada e anexe à GPU em ~200ms por chamada.
if spaces is not None:
    try:
        _load_turbo_model("cuda")
    except Exception as _boot_exc:
        logger.warning("Preload no startup adiado para a 1a chamada @spaces.GPU: %s", _boot_exc)


def _hf_upload_profile(profile_id: str, wav_path: Path, meta_path: Path) -> None:
    if not HF_PROFILES_REPO or not HF_TOKEN:
        return
    try:
        from huggingface_hub import HfApi

        api = HfApi(token=HF_TOKEN)
        api.create_repo(repo_id=HF_PROFILES_REPO, repo_type="dataset", private=True, exist_ok=True)
        api.upload_file(
            path_or_fileobj=str(wav_path),
            path_in_repo=f"profiles/{profile_id}.wav",
            repo_id=HF_PROFILES_REPO,
            repo_type="dataset",
            commit_message=f"Upload voice profile {profile_id} wav",
        )
        api.upload_file(
            path_or_fileobj=str(meta_path),
            path_in_repo=f"profiles/{profile_id}.json",
            repo_id=HF_PROFILES_REPO,
            repo_type="dataset",
            commit_message=f"Upload voice profile {profile_id} metadata",
        )
        logger.info("Perfil %s salvo no Dataset privado HF (%s).", profile_id, HF_PROFILES_REPO)
    except Exception as exc:
        logger.warning("Aviso ao persistir perfil %s no HF Dataset: %s", profile_id, exc)


def _hf_restore_profile(profile_id: str) -> Optional[Path]:
    wav_path = PROFILES_DIR / f"{profile_id}.wav"
    if wav_path.is_file():
        return wav_path
    if not HF_PROFILES_REPO or not HF_TOKEN:
        return None
    try:
        from huggingface_hub import hf_hub_download

        downloaded_wav = hf_hub_download(
            repo_id=HF_PROFILES_REPO,
            repo_type="dataset",
            filename=f"profiles/{profile_id}.wav",
            token=HF_TOKEN,
            local_dir=str(DATA_DIR),
        )
        try:
            hf_hub_download(
                repo_id=HF_PROFILES_REPO,
                repo_type="dataset",
                filename=f"profiles/{profile_id}.json",
                token=HF_TOKEN,
                local_dir=str(DATA_DIR),
            )
        except Exception:
            pass
        p = Path(downloaded_wav)
        if p.is_file():
            logger.info("Perfil %s restaurado do Dataset privado HF.", profile_id)
            return p
    except Exception as exc:
        logger.debug("Perfil %s não encontrado no HF Dataset: %s", profile_id, exc)
    return None


def _convert_to_clean_wav(raw_bytes: bytes, input_ext: str, out_wav: Path) -> None:
    """Converte áudio enviado para WAV 24kHz mono limpo (até 18s) ideal para clonagem Chatterbox-Turbo."""
    with tempfile.NamedTemporaryFile(suffix=input_ext or ".webm", delete=False) as tmp_in:
        tmp_in.write(raw_bytes)
        in_path = tmp_in.name
    try:
        cmd = [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            in_path,
            "-af",
            "highpass=f=60,silenceremove=start_periods=1:start_silence=0.08:start_threshold=-40dB,loudnorm=I=-16:TP=-1.5:LRA=11,atrim=0:18",
            "-ac",
            "1",
            "-ar",
            "24000",
            "-c:a",
            "pcm_s16le",
            str(out_wav),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        if proc.returncode != 0 or not out_wav.is_file() or out_wav.stat().st_size < 1000:
            raise HTTPException(
                status_code=400,
                detail=f"Não foi possível decodificar o áudio enviado: {(proc.stderr or 'inválido')[:180]}",
            )
    finally:
        try:
            os.remove(in_path)
        except OSError:
            pass


def _trim_edges_and_fade(audio_np: np.ndarray, sr: int = 24000) -> np.ndarray:
    """Remove excesso de silêncio nas pontas e aplica micro fade-in/out de 10ms."""
    if audio_np.size < int(sr * 0.08):
        return audio_np
    win = max(1, int(sr * 0.02))
    n_frames = len(audio_np) // win
    if n_frames < 3:
        return audio_np
    frames = audio_np[: n_frames * win].reshape(n_frames, win)
    rms = np.sqrt(np.mean(frames ** 2, axis=1))
    peak = float(np.max(rms)) if rms.size else 0.0
    if peak < 1e-4:
        return audio_np
    thresh = max(0.006, peak * 0.04)
    active = np.where(rms > thresh)[0]
    if active.size == 0:
        return audio_np
    start_sample = max(0, (int(active[0]) - 2) * win)
    end_sample = min(len(audio_np), (int(active[-1]) + 4) * win)
    clipped = audio_np[start_sample:end_sample].copy()
    fade_len = min(int(sr * 0.01), len(clipped) // 4)
    if fade_len > 1:
        clipped[:fade_len] *= np.linspace(0.0, 1.0, fade_len, dtype=np.float32)
        clipped[-fade_len:] *= np.linspace(1.0, 0.0, fade_len, dtype=np.float32)
    return clipped


def _split_text_chunks(text: str, max_chars: int = 260) -> List[str]:
    clean = re.sub(r"\s+", " ", (text or "").strip())
    if not clean:
        return []
    if len(clean) <= max_chars:
        return [clean]
    sentences = re.split(r"(?<=[.!?])\s+", clean)
    chunks: List[str] = []
    current = ""
    for sent in sentences:
        sent = sent.strip()
        if not sent:
            continue
        if len(current) + len(sent) + 1 <= max_chars:
            current = f"{current} {sent}".strip()
        else:
            if current:
                chunks.append(current)
            if len(sent) <= max_chars:
                current = sent
            else:
                # Quebra frase muito longa por vírgulas ou espaços
                words = sent.split(" ")
                buf = ""
                for w in words:
                    if len(buf) + len(w) + 1 <= max_chars:
                        buf = f"{buf} {w}".strip()
                    else:
                        if buf:
                            chunks.append(buf)
                        buf = w
                current = buf
    if current:
        chunks.append(current)
    return chunks[:8]


def _apply_speed_and_encode_mp3(wav_bytes: bytes, speed: float = 1.0) -> bytes:
    base_pace = float(os.getenv("CHATTERBOX_BASE_PACE", "1.0"))
    requested_speed = max(0.70, min(1.30, float(speed or 1.0)))
    safe_speed = max(0.60, min(1.40, requested_speed * base_pace))
    cmd = [
        "ffmpeg",
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "wav",
        "-i",
        "pipe:0",
    ]
    if abs(safe_speed - 1.0) >= 0.015:
        cmd.extend(["-filter:a", f"atempo={safe_speed:.3f}"])
    cmd.extend(["-codec:a", "libmp3lame", "-b:a", "192k", "-f", "mp3", "pipe:1"])
    proc = subprocess.run(cmd, input=wav_bytes, capture_output=True, timeout=30)
    if proc.returncode != 0 or len(proc.stdout) < 200:
        raise RuntimeError(f"ffmpeg encode failed: {proc.stderr.decode('utf-8', 'ignore')[:180]}")
    return proc.stdout


def _synthesize_tts_impl(text: str, voice_id: str, speed: float = 1.0) -> str:
    clean_text = (text or "").strip()
    if not clean_text:
        raise gr.Error("Texto vazio.")
    clean_voice = (voice_id or "").strip()
    if not clean_voice:
        raise gr.Error("ID do perfil de voz não informado.")

    wav_path = _hf_restore_profile(clean_voice)
    if not wav_path or not wav_path.is_file():
        raise gr.Error(f"Perfil de voz '{clean_voice}' não encontrado.")

    t0 = time.time()
    model = _load_turbo_model("cuda" if torch.cuda.is_available() else "cpu")
    sr = int(getattr(model, "sr", 24000))

    chunks = _split_text_chunks(clean_text, max_chars=260)
    segments: List[np.ndarray] = []
    pause = np.zeros(int(sr * 0.14), dtype=np.float32)

    for idx, chunk in enumerate(chunks):
        wav_tensor = model.generate(
            chunk,
            audio_prompt_path=str(wav_path),
            temperature=0.75,
            min_p=0.05,
            top_p=0.95,
            top_k=1000,
            repetition_penalty=1.2,
            norm_loudness=True,
        )
        arr = wav_tensor.squeeze().detach().cpu().numpy().astype(np.float32)
        arr = np.clip(arr, -1.0, 1.0)
        arr = _trim_edges_and_fade(arr, sr=sr)
        if arr.size > 0:
            if idx > 0 and segments:
                segments.append(pause)
            segments.append(arr)

    if not segments:
        raise gr.Error("Nenhum áudio foi gerado pelo Chatterbox-Turbo.")

    full_audio = np.concatenate(segments) if len(segments) > 1 else segments[0]
    pcm16 = (np.clip(full_audio, -1.0, 1.0) * 32767.0).astype(np.int16)
    buf = io.BytesIO()
    wavfile.write(buf, sr, pcm16)
    mp3_bytes = _apply_speed_and_encode_mp3(buf.getvalue(), speed=float(speed or 1.0))

    logger.info(
        "Chatterbox-Turbo ZeroGPU OK: voice=%s chunks=%d dur=%.2fs mp3=%dB speed=%.2f in %.2fs",
        clean_voice,
        len(chunks),
        len(full_audio) / float(sr),
        len(mp3_bytes),
        float(speed or 1.0),
        time.time() - t0,
    )
    return base64.b64encode(mp3_bytes).decode("ascii")


synthesize_tts = spaces.GPU(duration=60)(_synthesize_tts_impl) if spaces is not None else _synthesize_tts_impl


@voice_router.get("/health")
def health() -> Dict[str, Any]:
    return {
        "status": "ok",
        "device": "ZeroGPU (HF Space · Chatterbox-Turbo)",
        "engine": "chatterbox-turbo",
        "mode": "gradio_zerogpu",
        "gradio_api_name": "synthesize_tts",
        "version": "2.0.0",
        "model_loaded": _turbo_model is not None,
        "has_hf_token": bool(HF_TOKEN),
        "profiles_repo": HF_PROFILES_REPO or None,
        "error": _model_error or None,
    }


@voice_router.get("/system/info")
def system_info() -> Dict[str, Any]:
    return {
        "app_version": "2.0.0",
        "device": "ZeroGPU (Chatterbox-Turbo)",
        "engine": "chatterbox-turbo",
        "mode": "gradio_zerogpu",
        "gradio_api_name": "synthesize_tts",
        "model_checkpoint": "ResembleAI/chatterbox-turbo",
        "model_loaded": _turbo_model is not None,
        "has_hf_token": bool(HF_TOKEN),
        "error": _model_error or None,
    }


@voice_router.get("/profiles")
def list_profiles() -> list[Dict[str, Any]]:
    out = []
    for meta_file in sorted(PROFILES_DIR.glob("*.json")):
        try:
            out.append(json.loads(meta_file.read_text(encoding="utf-8")))
        except Exception:
            continue
    return out


@voice_router.post("/profiles")
async def create_profile(
    name: str = Form("Teacher Taty"),
    kind: str = Form("clone"),
    ref_text: str = Form(""),
    language: str = Form("Auto"),
    ref_audio: UploadFile = File(...),
) -> Dict[str, Any]:
    """Salva amostra limpa 24kHz WAV em CPU + Dataset privado HF (zero uso de cota ZeroGPU)."""
    raw = await ref_audio.read()
    if not raw or len(raw) < 512:
        raise HTTPException(status_code=400, detail="Áudio muito curto ou vazio.")

    profile_id = uuid.uuid4().hex[:10]
    ext = Path(ref_audio.filename or "sample.webm").suffix.lower() or ".webm"
    wav_path = PROFILES_DIR / f"{profile_id}.wav"
    _convert_to_clean_wav(raw, ext, wav_path)

    meta = {
        "id": profile_id,
        "name": (name or "Teacher Taty").strip()[:120],
        "kind": kind or "clone",
        "language": language or "Auto",
        "ref_text": (ref_text or "").strip()[:1000],
        "ref_audio_path": wav_path.name,
        "engine": "chatterbox-turbo",
        "created_at": time.time(),
    }
    meta_path = PROFILES_DIR / f"{profile_id}.json"
    meta_path.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")

    # Persiste sincronamente no Dataset privado HF antes de responder (~0.5s) para garantir disponibilidade no worker GPU
    _hf_upload_profile(profile_id, wav_path, meta_path)
    logger.info("Perfil salvo para Chatterbox-Turbo ZeroGPU: id=%s name=%s", profile_id, meta["name"])
    return meta


with gr.Blocks(title="Tati_AI Voice Service · Chatterbox-Turbo") as demo:
    gr.Markdown(
        "# 🎙️ Tati_AI — Voice Cloning API (Chatterbox-Turbo · ZeroGPU)\n"
        "Serviço privado de clonagem de voz para o **Taty's English Class**.\n\n"
        "- CPU (sem cota GPU): `GET /gradio_api/health`, `GET /gradio_api/profiles`, `POST /gradio_api/profiles`\n"
        "- ZeroGPU (`@spaces.GPU`): `POST /gradio_api/call/synthesize_tts`"
    )
    with gr.Row():
        txt_in = gr.Textbox(label="Text", value="Hello! I'm Teacher Taty.")
        vid_in = gr.Textbox(label="Voice Profile ID", value="")
        spd_in = gr.Number(label="Speed", value=1.0)
    synth_btn = gr.Button("Synthesize (ZeroGPU)")
    b64_out = gr.Textbox(label="Base64 MP3")
    synth_btn.click(
        fn=synthesize_tts,
        inputs=[txt_in, vid_in, spd_in],
        outputs=[b64_out],
        api_name="synthesize_tts",
    )


if __name__ == "__main__":
    api_subapp = FastAPI(title="Tati_AI Voice API")
    api_subapp.include_router(voice_router)

    VOICE_PATHS = ("/health", "/system/info", "/profiles")

    class VoiceApiMiddleware:
        def __init__(self, asgi_app):
            self.asgi_app = asgi_app

        async def __call__(self, scope, receive, send):
            if scope.get("type") == "http":
                raw_path = scope.get("path") or ""
                norm_path = raw_path[len("/gradio_api"):] if raw_path.startswith("/gradio_api/") else raw_path
                if any(norm_path == p or norm_path.startswith(p + "/") for p in VOICE_PATHS):
                    new_scope = dict(scope)
                    new_scope["path"] = norm_path
                    if "raw_path" in new_scope:
                        new_scope["raw_path"] = norm_path.encode("utf-8")
                    await api_subapp(new_scope, receive, send)
                    return
            await self.asgi_app(scope, receive, send)

    _orig_create_app = gr.routes.App.create_app

    def _patched_create_app(*args, **kwargs):
        fast_app = _orig_create_app(*args, **kwargs)
        fast_app.add_middleware(VoiceApiMiddleware)
        logger.info("VoiceApiMiddleware instalado no Gradio App (Chatterbox-Turbo ZeroGPU).")
        return fast_app

    gr.routes.App.create_app = _patched_create_app
    demo.launch(server_name="0.0.0.0")
