import os
import io
import re
import base64
import logging
import asyncio
import time
import hashlib
from asgiref.sync import async_to_sync
from typing import List, Optional
from groq import AsyncGroq
import edge_tts
import edge_tts.constants
import edge_tts.communicate
import edge_tts.drm
from email.utils import parsedate_to_datetime
from datetime import timezone as tz
from django.core.cache import cache
from shared.ai_keys import get_groq_keys

logger = logging.getLogger(__name__)

# Cooldown de circuito fechado para Edge-TTS quando a Microsoft responde 429 (throttled) ou erro de conexão
_edge_tts_cooldown_until = 0.0

# Patch Edge-TTS para o novo endpoint da Microsoft (api.msedgeservices.com).
# O endpoint legado speech.platform.bing.com passou a responder 403 Forbidden em Outubro/2026 (upstream PR #491).
try:
    _EDGE_TTS_NEW_WSS_URL = (
        "wss://api.msedgeservices.com/tts/cognitiveservices/websocket/v1"
        f"?Ocp-Apim-Subscription-Key={edge_tts.constants.TRUSTED_CLIENT_TOKEN}"
    )
    edge_tts.constants.WSS_URL = _EDGE_TTS_NEW_WSS_URL
    edge_tts.communicate.WSS_URL = _EDGE_TTS_NEW_WSS_URL

    def _safe_parse_rfc2616_date(date: str):
        try:
            parsed = parsedate_to_datetime(date)
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=tz.utc)
            return parsed.timestamp()
        except Exception:
            return None

    edge_tts.drm.DRM.parse_rfc2616_date = staticmethod(_safe_parse_rfc2616_date)
except Exception as _patch_err:
    logger.warning(f"[AudioService] Falha ao aplicar patch no edge-tts: {_patch_err}")

VOICE_ACCENT_MAP = {
    "en-US": "en-US-JennyNeural",
    "en-GB": "en-GB-SoniaNeural",
    "en-AU": "en-AU-NatashaNeural",
    "en-CA": "en-CA-ClaraNeural",
    "en-IE": "en-IE-EmilyNeural",
    "en-IN": "en-IN-NeerjaNeural",
    "en-ZA": "en-ZA-LeahNeural",
    "en-NZ": "en-NZ-MollyNeural",
    "en-SG": "en-SG-LunaNeural",
    "en-PH": "en-PH-RosaNeural",
    "en-NG": "en-NG-EzinneNeural",
    "en-HK": "en-HK-YanNeural",
    "en-CN": "en-HK-YanNeural",
    "en-KR": "en-SG-LunaNeural",
    "en-JP": "en-SG-LunaNeural",
}


EMOJI_REGEX = re.compile(
    "["
    "\U00010000-\U0010ffff"
    "\u2600-\u27bf"
    "\u2300-\u23ff"
    "\u2b50\u2b55\u2934\u2935"
    "\u200d\ufe0f"
    "]+",
    flags=re.UNICODE,
)


def strip_emojis(text: str) -> str:
    """
    Remove todos os emojis, símbolos pictográficos e dingbats do texto
    para evitar que o TTS (Edge-TTS) tente lê-los ou pronunciá-los.
    """
    if not text:
        return ""
    cleaned = EMOJI_REGEX.sub("", text)
    return re.sub(r" {2,}", " ", cleaned).strip()


def clean_tts_text(text: str) -> str:
    if not text:
        return ""
    clean = strip_emojis(text.strip())
    if clean.startswith("```"):
        clean = re.sub(r"^```[\w]*\n?", "", clean)
        clean = re.sub(r"\n?```$", "", clean.strip())

    # Remove apenas blocos JSON de metadados da IA (não-guloso), preservando texto normal entre chaves
    clean = re.sub(
        r"\{[^{}]*\"(?:reply|correction|drill|report)\"[^{}]*\}", "", clean
    ).strip()
    clean = re.sub(
        r"\"(reply|correction|drill|report)\"\s*:\s*(null|\"[^\"]*\")", "", clean
    ).strip()
    clean = (
        clean.replace("*", "")
        .replace("#", "")
        .replace("_", "")
        .replace("{", "")
        .replace("}", "")
    )
    return strip_emojis(clean.strip())


_gemini_client = None


def get_gemini_client(*, fresh: bool = False):
    """
    Retorna instância do Google GenAI SDK.
    Em chamadas async (`client.aio`), passe `fresh=True` para não reutilizar client/pool
    preso a um event loop encerrado (`Event loop is closed`).
    """
    global _gemini_client
    api_key = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
    if not api_key:
        return None
    if fresh:
        try:
            from google import genai

            return genai.Client(api_key=api_key.strip())
        except Exception as e:
            logger.error(
                f"[AudioService] Erro ao instanciar genai.Client(fresh=True): {e}",
                exc_info=True,
            )
            return None
    if _gemini_client is None:
        try:
            from google import genai

            _gemini_client = genai.Client(api_key=api_key.strip())
        except Exception as e:
            logger.error(
                f"[AudioService] Erro ao instanciar genai.Client: {e}", exc_info=True
            )
    return _gemini_client


def detect_audio_mime_type(audio_bytes: bytes) -> str:
    """
    Detecta o MIME type a partir dos magic bytes do arquivo de áudio.
    """
    if audio_bytes.startswith(b"\x1a\x45\xdf\xa3"):
        return "audio/webm"
    elif audio_bytes.startswith(b"OggS"):
        return "audio/ogg"
    elif audio_bytes.startswith(b"RIFF"):
        return "audio/wav"
    elif audio_bytes.startswith(
        (
            b"\x00\x00\x00\x18ftypmp42",
            b"\x00\x00\x00\x20ftypM4A ",
            b"\x00\x00\x00\x1cftypM4A ",
        )
    ):
        return "audio/m4a"
    elif b"ftyp" in audio_bytes[:16]:
        return "audio/mp4"
    elif audio_bytes.startswith((b"ID3", b"\xff\xfb", b"\xff\xf3", b"\xff\xf2")):
        return "audio/mp3"
    elif audio_bytes.startswith((b"\xff\xf1", b"\xff\xf9")):
        return "audio/aac"
    return "audio/webm"


NOISE_PATTERN = re.compile(
    r"^(t+s+h+|s+h+|tsh+|t+c+h+|ps+h+|[.\s?!,-]+|\[.*\]|\(.*\)|\{.*\})+$",
    re.IGNORECASE,
)
NOISE_STRINGS = {
    "tshh",
    "tshh.",
    "tshhhhhh.",
    "shh",
    "shhh",
    "...",
    "you",
    "[blank_audio]",
    "thank you.",
    "thank you",
    "subtitles by",
    "verbatim transcription.",
    "verbatim transcription",
    "verbatim transcription...",
    "verbatim transcription....",
    "transcription.",
    "transcription",
    "and, ah......",
    "and, ah...",
    "and ah",
    "and, ah",
    "ah......",
    "and, ah.",
}


def is_noise_or_hallucination(text: str) -> bool:
    if not text:
        return True
    cleaned = text.strip()
    low = cleaned.lower()
    if low in NOISE_STRINGS:
        return True
    if low.startswith("verbatim transcription") or low.startswith("transcription:"):
        return True
    if re.match(r"^(?:and[,\s]+)?(?:ah|\.+|\s)+$", low):
        return True
    return bool(NOISE_PATTERN.match(cleaned))


class AudioService:
    @classmethod
    def _gtts_fallback(cls, text: str, accent: str = "en-US") -> str:
        """
        Fallback resiliente para Google TTS (gTTS) caso o Edge TTS falhe ou fique indisponível.
        """
        try:
            from gtts import gTTS

            tld = "com"
            norm = (accent or "").upper()
            if "GB" in norm or "UK" in norm:
                tld = "co.uk"
            elif "CA" in norm:
                tld = "ca"
            elif "AU" in norm:
                tld = "com.au"
            elif "IN" in norm:
                tld = "co.in"
            elif "IE" in norm:
                tld = "ie"
            elif "ZA" in norm:
                tld = "co.za"

            buf = io.BytesIO()
            tts = gTTS(text=text, lang="en", tld=tld, slow=False)
            tts.write_to_fp(buf)
            data = buf.getvalue()
            if data:
                return base64.b64encode(data).decode()
        except Exception as e:
            logger.error(f"[AudioService] Erro no fallback gTTS: {e}", exc_info=True)
        return ""

    @classmethod
    async def text_to_speech_async(cls, text: str, accent: str = "en-US") -> str:
        """
        Gera áudio MP3 em base64 nativamente assíncrono via Edge TTS com cache de alto desempenho,
        circuit breaker resiliente contra rate limits (429) e fallback instantâneo em gTTS.
        """
        global _edge_tts_cooldown_until

        cleaned = clean_tts_text(text)
        if not cleaned:
            return ""

        norm_accent = (accent or "en-US").strip()
        lower_acc = norm_accent.lower().replace("_", "-")
        if lower_acc in ["en-uk", "uk", "en-gb", "british"]:
            norm_accent = "en-GB"
        elif lower_acc in ["en-us", "us", "american"]:
            norm_accent = "en-US"
        elif lower_acc in ["en-au", "au", "australian"]:
            norm_accent = "en-AU"
        elif lower_acc in ["en-ca", "ca", "canadian"]:
            norm_accent = "en-CA"
        elif lower_acc in ["en-ie", "ie", "irish"]:
            norm_accent = "en-IE"
        elif lower_acc in ["en-in", "in", "indian"]:
            norm_accent = "en-IN"
        elif lower_acc in ["en-za", "za", "south-african", "south-africa"]:
            norm_accent = "en-ZA"
        elif lower_acc in ["en-nz", "nz", "new-zealand"]:
            norm_accent = "en-NZ"
        elif lower_acc in ["en-sg", "sg", "singapore"]:
            norm_accent = "en-SG"
        elif lower_acc in ["en-ph", "ph", "philippines"]:
            norm_accent = "en-PH"
        elif lower_acc in ["en-ng", "ng", "nigerian", "nigeria"]:
            norm_accent = "en-NG"
        elif lower_acc in ["en-cn", "cn", "chinese", "chines", "zh-cn"]:
            norm_accent = "en-CN"
        elif lower_acc in ["en-hk", "hk", "hong-kong", "hong kong"]:
            norm_accent = "en-HK"
        elif lower_acc in ["en-kr", "kr", "korean", "coreano", "ko-kr"]:
            norm_accent = "en-KR"
        elif lower_acc in ["en-jp", "jp", "japanese", "japones", "ja-jp"]:
            norm_accent = "en-JP"
        elif lower_acc in ["teacher-taty", "teachertaty", "taty", "tatiana"]:
            norm_accent = "teacher_taty"

        # 1. Consulta em Cache Assíncrono sem bloquear o Event Loop ASGI
        cache_variant = norm_accent
        if norm_accent == "teacher_taty":
            try:
                from asgiref.sync import sync_to_async
                from shared.omnivoice_service import OmniVoiceService

                sig = await sync_to_async(OmniVoiceService.get_cache_signature)()
                cache_variant = f"teacher_taty:{sig}"
            except Exception:
                cache_variant = "teacher_taty:default"

        cache_key = f"tts_cache_v3:{hashlib.md5(f'{cache_variant}:{cleaned}'.encode('utf-8')).hexdigest()}"
        try:
            cached_audio = await cache.aget(cache_key)
            if cached_audio:
                return cached_audio
        except Exception as c_err:
            logger.debug(f"[AudioService] Erro ao consultar cache de TTS: {c_err}")

        # 1.5 Voz clonada "Teacher Taty" (VoiceStudio / OmniVoice) com fallback transparente para Edge-TTS
        if norm_accent == "teacher_taty":
            try:
                from shared.omnivoice_service import OmniVoiceService

                cloned_b64 = await OmniVoiceService.synthesize_speech_async(cleaned)
                if cloned_b64:
                    try:
                        await cache.aset(cache_key, cloned_b64, timeout=3600)
                    except Exception:
                        pass
                    return cloned_b64
            except Exception as omni_err:
                logger.debug(
                    f"[AudioService] OmniVoice fallback para Edge-TTS: {omni_err}"
                )

        voice = VOICE_ACCENT_MAP.get(norm_accent)
        if not voice:
            for k, v in VOICE_ACCENT_MAP.items():
                if k.lower() == norm_accent.lower():
                    voice = v
                    break
        if not voice:
            voice = "en-US-JennyNeural"

        audio_b64 = ""
        now_ts = time.time()

        # 2. Tentativa primária no Edge-TTS (somente se não estiver em cooldown por 429 recente)
        if now_ts >= _edge_tts_cooldown_until:
            try:
                communicate = edge_tts.Communicate(cleaned, voice)
                buf = io.BytesIO()

                async def _stream_edge():
                    async for chunk in communicate.stream():
                        if chunk["type"] == "audio":
                            buf.write(chunk["data"])

                await asyncio.wait_for(_stream_edge(), timeout=3.5)
                if buf.tell() > 0:
                    audio_b64 = base64.b64encode(buf.getvalue()).decode()
            except Exception as e:
                err_str = str(e)
                logger.warning(
                    f"[AudioService] Edge-TTS indisponível para voz '{voice}' ({err_str}). Acionando fallback..."
                )
                # Se for 429 (Too Many Requests), 403 ou timeout de rede, aciona cooldown de 60s
                # e NÃO tenta a mesma conexão para JennyNeural (evitando somar mais 5s de delay inútil)
                is_throttled = any(
                    token in err_str.lower()
                    for token in [
                        "429",
                        "invalid response status",
                        "403",
                        "timed out",
                        "timeout",
                        "connectionreset",
                    ]
                )
                if is_throttled:
                    _edge_tts_cooldown_until = time.time() + 60.0
                    logger.info(
                        "[AudioService] Edge-TTS temporariamente throttled (429). Cooldown de 60s ativado; usando gTTS direto."
                    )
                elif voice != "en-US-JennyNeural":
                    try:
                        communicate = edge_tts.Communicate(cleaned, "en-US-JennyNeural")
                        buf = io.BytesIO()

                        async def _stream_fallback():
                            async for chunk in communicate.stream():
                                if chunk["type"] == "audio":
                                    buf.write(chunk["data"])

                        await asyncio.wait_for(_stream_fallback(), timeout=2.5)
                        if buf.tell() > 0:
                            audio_b64 = base64.b64encode(buf.getvalue()).decode()
                    except Exception as fb_err:
                        logger.warning(
                            f"[AudioService] Erro no TTS fallback Edge-TTS JennyNeural: {fb_err}"
                        )
                        _edge_tts_cooldown_until = time.time() + 60.0
        else:
            logger.info(
                f"[AudioService] Edge-TTS em cooldown (faltam {int(_edge_tts_cooldown_until - now_ts)}s). Usando fallback gTTS direto."
            )

        # 3. Fallback de emergência com gTTS (alta confiabilidade e sem bloqueios 429)
        if not audio_b64:
            try:
                gtts_audio = await asyncio.to_thread(
                    cls._gtts_fallback, cleaned, norm_accent
                )
                if gtts_audio:
                    audio_b64 = gtts_audio
            except Exception as gtts_err:
                logger.error(
                    f"[AudioService] Erro no fallback emergencial gTTS: {gtts_err}",
                    exc_info=True,
                )

        # 4. Grava no cache assíncrono por 7 dias sem bloquear o Event Loop ASGI
        if audio_b64:
            try:
                await cache.aset(cache_key, audio_b64, timeout=86400 * 7)
            except Exception as cache_err:
                logger.debug(f"[AudioService] Erro ao persistir no cache: {cache_err}")

        return audio_b64

    @classmethod
    def text_to_speech(cls, text: str, accent: str = "en-US") -> str:
        """
        Fallback síncrono para conversão de texto em áudio.
        """
        try:
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                loop = None

            if loop and loop.is_running():
                import concurrent.futures

                with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                    future = pool.submit(
                        lambda: asyncio.run(cls.text_to_speech_async(text, accent))
                    )
                    return future.result(timeout=30)
            else:
                return async_to_sync(cls.text_to_speech_async)(text, accent)
        except Exception as e:
            logger.error(f"[AudioService] Erro no TTS síncrono: {e}")
            cleaned = clean_tts_text(text)
            if cleaned:
                return cls._gtts_fallback(cleaned, accent)
            return ""

    @classmethod
    async def _transcribe_gemini_async(
        cls,
        audio_bytes: bytes,
        mime_type: str,
        prompt: str = "",
        language: Optional[str] = None,
    ) -> str:
        """
        Transcreve áudio via Google Gemini STT em memória (Inline Data).
        """
        client = get_gemini_client(fresh=True)
        if not client:
            return ""

        try:
            models_to_try = [
                os.getenv("GEMINI_AUDIO_MODEL", "gemini-3.5-flash-lite"),
                "gemini-3.5-flash-lite",
                "gemini-flash-lite-latest",
            ]
            unique_models = []
            for m in models_to_try:
                if m and m not in unique_models:
                    unique_models.append(m)

            instruction = prompt or (
                "Transcribe the audio speech verbatim and accurately in English. Do not translate to Portuguese. Output only the verbatim spoken words without markdown, introductions or commentary."
                if language == "en"
                else "Transcribe the audio speech verbatim and accurately, preserving ESL pronunciation, accents, and mixed English/Portuguese without translating or normalizing words. Output only the verbatim spoken words without markdown, introductions or commentary."
            )

            for model in unique_models:
                try:
                    from google.genai import types

                    contents = [
                        types.Part.from_bytes(data=audio_bytes, mime_type=mime_type),
                        instruction,
                    ]

                    resp = await asyncio.wait_for(
                        client.aio.models.generate_content(
                            model=model,
                            contents=contents,
                            config=types.GenerateContentConfig(temperature=0.0),
                        ),
                        timeout=4.0,
                    )
                    if not resp or not resp.candidates:
                        continue

                    cand = resp.candidates[0]
                    if cand.content and cand.content.parts:
                        for part in cand.content.parts:
                            if (
                                hasattr(part, "audio_transcription")
                                and part.audio_transcription
                            ):
                                text_found = (
                                    part.audio_transcription.text or ""
                                ).strip()
                                if text_found:
                                    return text_found
                            elif getattr(part, "text", None):
                                text_found = (part.text or "").strip()
                                if text_found:
                                    return text_found
                except Exception as mod_err:
                    err_str = str(mod_err).lower()
                    logger.warning(
                        f"[AudioService] Gemini STT ({model}) falhou ({type(mod_err).__name__}): {mod_err}"
                    )
                    if (
                        "429" in err_str
                        or "quota" in err_str
                        or "resource_exhausted" in err_str
                        or isinstance(mod_err, asyncio.TimeoutError)
                    ):
                        logger.info(
                            "[AudioService] Gemini STT quota excedida ou timeout, abortando tentativa de outros modelos Gemini."
                        )
                        break

            return ""
        except Exception as e:
            logger.warning(f"[AudioService] Erro ao transcrever com Gemini: {e}")
            return ""

    @classmethod
    async def _transcribe_groq_async(
        cls, audio_bytes: bytes, prompt: str = "", language: Optional[str] = None
    ) -> str:
        """
        Transcreve áudio com Groq Whisper com failover multi-chaves e modelos rápidos.
        """
        keys = get_groq_keys()
        if not keys:
            logger.warning("[AudioService] Nenhuma GROQ_API_KEY para transcrição.")
            return ""

        ext = "webm"
        if audio_bytes.startswith(b"RIFF"):
            ext = "wav"
        elif audio_bytes.startswith(b"OggS"):
            ext = "ogg"
        elif audio_bytes.startswith((b"ID3", b"\xff\xfb", b"\xff\xf3", b"\xff\xf2")):
            ext = "mp3"
        elif b"ftyp" in audio_bytes[:16] or audio_bytes.startswith(
            (b"\xff\xf1", b"\xff\xf9")
        ):
            ext = "m4a"

        groq_models = ["whisper-large-v3-turbo", "whisper-large-v3"]

        for key in keys:
            for g_model in groq_models:
                try:
                    async with AsyncGroq(api_key=key) as client:
                        create_kwargs = {
                            "file": (f"audio.{ext}", audio_bytes),
                            "model": g_model,
                            "response_format": "text",
                            "temperature": 0.0,
                        }
                        if language:
                            create_kwargs["language"] = language
                        if prompt:
                            create_kwargs["prompt"] = prompt
                        else:
                            create_kwargs["prompt"] = (
                                "English pronunciation and speech practice."
                                if language == "en"
                                else "English and Brazilian Portuguese conversation practice."
                            )

                        resp = await asyncio.wait_for(
                            client.audio.transcriptions.create(**create_kwargs),
                            timeout=8.0,
                        )
                        if resp:
                            text = str(resp).strip()
                            text = re.sub(
                                r"^(?:verbatim\s+)?transcription[:\s.]*",
                                "",
                                text,
                                flags=re.IGNORECASE,
                            ).strip()
                            if is_noise_or_hallucination(text):
                                logger.info(
                                    f"[AudioService] Whisper ruído ignorado: {text}"
                                )
                                return ""
                            return text
                except Exception as e:
                    logger.warning(
                        f"[AudioService] Whisper ({g_model}) falhou na chave {key[:10]}: {e}"
                    )
        return ""

    @classmethod
    async def transcribe_audio_async(
        cls, audio_data: str | bytes, prompt: str = "", language: Optional[str] = None
    ) -> str:
        """
        Transcreve áudio de forma nativamente assíncrona.
        Motor Primário: Groq Whisper Large v3 Turbo (ultrarrápido, ~0.7s, sem latência em áudios longos).
        Motor Fallback: Google Gemini STT (inline em memória, alta precisão).
        """
        if isinstance(audio_data, str):
            if "," in audio_data:
                audio_data = audio_data.split(",")[-1]
            try:
                audio_bytes = base64.b64decode(audio_data.strip(), validate=False)
            except Exception as e:
                logger.error(f"[AudioService] Erro ao decodificar base64: {e}")
                return ""
        else:
            audio_bytes = audio_data

        if not audio_bytes or len(audio_bytes) < 100:
            return ""

        if len(audio_bytes) > 15 * 1024 * 1024:
            logger.warning("[AudioService] Áudio rejeitado por exceder 15 MB")
            return ""

        known_audio_headers = (
            b"\x1a\x45\xdf\xa3",
            b"OggS",
            b"RIFF",
            b"\x00\x00\x00",
            b"ID3",
            b"\xff\xfb",
            b"\xff\xf3",
            b"\xff\xf2",
            b"\xff\xf1",
            b"\xff\xf9",
        )
        if not (
            audio_bytes.startswith(known_audio_headers) or b"ftyp" in audio_bytes[:16]
        ):
            logger.info(
                f"[AudioService] Formato com cabeçalho incomum ({audio_bytes[:8]!r}), tentando transcrever..."
            )

        provider = os.getenv("STT_PROVIDER", "whisper").lower()

        # 1. Se provedor primário for Groq Whisper (padrão de alta performance: ~0.7s)
        if provider != "gemini":
            groq_text = await cls._transcribe_groq_async(
                audio_bytes=audio_bytes, prompt=prompt, language=language
            )
            if groq_text and not is_noise_or_hallucination(groq_text):
                logger.info(
                    f"[AudioService] Transcrito com Groq Whisper: '{groq_text[:40]}...'"
                )
                return groq_text

            # Fallback para Google Gemini STT
            if get_gemini_client():
                mime_type = detect_audio_mime_type(audio_bytes)
                logger.info("[AudioService] Fallback para Google Gemini STT...")
                gemini_text = await cls._transcribe_gemini_async(
                    audio_bytes=audio_bytes,
                    mime_type=mime_type,
                    prompt=prompt,
                    language=language,
                )
                if gemini_text and not is_noise_or_hallucination(gemini_text):
                    logger.info(
                        f"[AudioService] Transcrito com Gemini STT: '{gemini_text[:40]}...'"
                    )
                    return gemini_text
        else:
            # Se explicitamente configurado STT_PROVIDER=gemini
            if get_gemini_client():
                mime_type = detect_audio_mime_type(audio_bytes)
                logger.info(
                    "[AudioService] Utilizando Gemini STT como motor primário..."
                )
                gemini_text = await cls._transcribe_gemini_async(
                    audio_bytes=audio_bytes,
                    mime_type=mime_type,
                    prompt=prompt,
                    language=language,
                )
                if gemini_text and not is_noise_or_hallucination(gemini_text):
                    logger.info(
                        f"[AudioService] Transcrito com Gemini STT: '{gemini_text[:40]}...'"
                    )
                    return gemini_text
            # Fallback resiliente imediato para Groq Whisper caso Gemini falhe ou 503
            groq_text = await cls._transcribe_groq_async(
                audio_bytes=audio_bytes, prompt=prompt, language=language
            )
            if groq_text and not is_noise_or_hallucination(groq_text):
                logger.info(
                    f"[AudioService] Fallback imediato Groq Whisper: '{groq_text[:40]}...'"
                )
                return groq_text

        return ""

    @classmethod
    def transcribe_audio(cls, audio_data: str | bytes, prompt: str = "") -> str:
        """
        Fallback síncrono para transcrição.
        """
        try:
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                loop = None

            if loop and loop.is_running():
                import concurrent.futures

                with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                    future = pool.submit(
                        lambda: asyncio.run(
                            cls.transcribe_audio_async(audio_data, prompt)
                        )
                    )
                    return future.result(timeout=30)
            else:
                return async_to_sync(cls.transcribe_audio_async)(audio_data, prompt)
        except Exception as e:
            logger.error(f"[AudioService] Erro no STT síncrono: {e}")
            return ""
