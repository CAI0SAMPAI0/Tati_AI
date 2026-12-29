import json
import logging
import os
import time
import warnings
from typing import Callable, List, Optional, Tuple

import httpx
from django.conf import settings
from groq import Groq

from shared.ai_keys import get_groq_keys
from .audio import EMOJI_REGEX, strip_emojis

with warnings.catch_warnings():
    warnings.simplefilter("ignore", category=FutureWarning)
    try:
        import google.generativeai as genai
    except Exception:
        genai = None

logger = logging.getLogger(__name__)

# Configuração dos clientes de IA
HF_TOKEN_LLAMA = (
    os.getenv("HF_TOKEN_LLAMA")
    or os.getenv("HF_TOKEN")
    or os.getenv("HUGGING_FACE_KEY")
)
LLAMA_MODEL_NAME = getattr(
    settings,
    "LLM_MODEL",
    os.getenv("LLM_MODEL", "meta-llama/Llama-3.1-8B-Instruct:novita"),
)

GROQ_API_KEY = os.getenv("GROQ_API_KEY") or os.getenv("GROQ_API_KEY_1")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY") or os.getenv("GEMINI_API_KEY_1")

_HF_CREDITS_DEPLETED_UNTIL: float = 0.0

if GEMINI_API_KEY and genai:
    try:
        genai.configure(api_key=GEMINI_API_KEY)
    except Exception as e:
        logger.warning(f"Erro ao configurar Gemini: {e}")

DEFAULT_GEMINI_MODELS: List[str] = [
    "gemini-flash-latest",
    "gemini-3.8-flash",
    "gemini-3.5-flash",
    "gemini-3.1-flash-lite",
    "gemini-2.5-flash-lite",
    "gemini-2.5-flash",
]


def get_groq_candidate_models() -> List[str]:
    """Retorna lista deduplicada de modelos Groq candidatos, priorizando GROQ_MODEL."""
    configured_groq = getattr(
        settings, "GROQ_MODEL", os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")
    )
    candidate_models = [
        configured_groq,
        "openai/gpt-oss-120b",
        "qwen/qwen3.8-27b",
        "openai/gpt-oss-20b",
    ]
    seen = set()
    return [m for m in candidate_models if not (m in seen or seen.add(m))]


def call_meta_llama(
    messages_payload: list,
    temperature: float = 0.7,
    max_tokens: int = 500,
    on_token: Optional[Callable[[str], None]] = None,
) -> Optional[str]:
    """
    Executa a chamada ao modelo Meta Llama 3.1 8B Instruct via Hugging Face Router API.
    Suporta streaming em tempo real token-a-token se on_token for fornecido.
    Tenta primeiro via InferenceClient e possui fallback HTTP nativo via httpx.
    Possui proteção automática para erro 402 (Payment Required / créditos esgotados).
    """
    global _HF_CREDITS_DEPLETED_UNTIL
    now = time.time()
    if now < _HF_CREDITS_DEPLETED_UNTIL:
        return None

    token = (
        os.getenv("HF_TOKEN_LLAMA")
        or os.getenv("HF_TOKEN")
        or os.getenv("HUGGING_FACE_KEY")
    )
    if not token:
        logger.warning("[AI] HF_TOKEN_LLAMA não configurado. Pulando Meta Llama.")
        return None

    # 1. Tentativa via huggingface_hub InferenceClient
    try:
        from huggingface_hub import InferenceClient

        client = InferenceClient(
            base_url="https://router.huggingface.co/v1",
            api_key=token,
            timeout=20.0,
        )
        if on_token:
            stream = client.chat.completions.create(
                model=LLAMA_MODEL_NAME,
                messages=messages_payload,
                temperature=temperature,
                max_tokens=max_tokens,
                stream=True,
            )
            tokens = []
            for chunk in stream:
                if (
                    chunk.choices
                    and chunk.choices[0].delta
                    and chunk.choices[0].delta.content
                ):
                    tok = EMOJI_REGEX.sub("", chunk.choices[0].delta.content)
                    if tok:
                        tokens.append(tok)
                        on_token(tok)
            candidate = "".join(tokens).strip()
            if candidate:
                return candidate
        else:
            completion = client.chat.completions.create(
                model=LLAMA_MODEL_NAME,
                messages=messages_payload,
                temperature=temperature,
                max_tokens=max_tokens,
            )
            if completion and completion.choices and completion.choices[0].message:
                candidate = completion.choices[0].message.content or ""
                candidate = strip_emojis(candidate.strip())
                if candidate:
                    return candidate
    except Exception as hf_err:
        err_msg = str(hf_err).lower()
        if (
            "402" in err_msg
            or "payment required" in err_msg
            or "depleted your monthly included credits" in err_msg
        ):
            _HF_CREDITS_DEPLETED_UNTIL = now + (30 * 24 * 60 * 60)
            logger.warning(
                "[AI] Hugging Face Router: Créditos de inferência esgotados (402 Payment Required). "
                "Pausando chamadas ao Hugging Face por 30 mês e ativando fallback automático."
            )
            return None
        logger.warning(
            f"[AI] Meta Llama via InferenceClient falhou: {hf_err}. Tentando via router httpx..."
        )

    # 2. Fallback direto via endpoint OpenAI-compatible do Hugging Face Router
    try:
        url = "https://router.huggingface.co/v1/chat/completions"
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        }
        data = {
            "model": LLAMA_MODEL_NAME,
            "messages": messages_payload,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if on_token:
            data["stream"] = True
            with httpx.Client(timeout=20.0) as http_client:
                with http_client.stream(
                    "POST", url, headers=headers, json=data
                ) as resp:
                    if resp.status_code == 402:
                        _HF_CREDITS_DEPLETED_UNTIL = now + 3600
                        logger.warning(
                            "[AI] Hugging Face Router (httpx) retornou 402 Payment Required. Pausando HF por 1h."
                        )
                        return None
                    if resp.status_code == 200:
                        tokens = []
                        for line in resp.iter_lines():
                            line = line.strip()
                            if not line or not line.startswith("data:"):
                                continue
                            data_str = line[5:].strip()
                            if data_str == "[DONE]":
                                break
                            try:
                                chunk_json = json.loads(data_str)
                                delta = chunk_json.get("choices", [{}])[0].get(
                                    "delta", {}
                                )
                                raw_c = delta.get("content", "")
                                tok = EMOJI_REGEX.sub("", raw_c)
                                if tok:
                                    tokens.append(tok)
                                    on_token(tok)
                            except Exception:
                                continue
                        candidate = "".join(tokens).strip()
                        if candidate:
                            return candidate
        else:
            with httpx.Client(timeout=20.0) as http_client:
                resp = http_client.post(url, headers=headers, json=data)
                if resp.status_code == 402:
                    _HF_CREDITS_DEPLETED_UNTIL = now + 3600
                    logger.warning(
                        "[AI] Hugging Face Router (httpx) retornou 402 Payment Required. Pausando HF por 1h."
                    )
                    return None
                if resp.status_code == 200:
                    body = resp.json()
                    choices = body.get("choices") or []
                    if choices:
                        candidate = choices[0].get("message", {}).get("content", "")
                        candidate = strip_emojis(candidate.strip())
                        if candidate:
                            return candidate
                else:
                    logger.warning(
                        f"[AI] Meta Llama via httpx retornou status {resp.status_code}: {resp.text[:200]}"
                    )
    except Exception as http_err:
        err_msg = str(http_err).lower()
        if "402" in err_msg or "payment required" in err_msg:
            _HF_CREDITS_DEPLETED_UNTIL = now + 3600
        logger.warning(f"[AI] Meta Llama via httpx falhou: {http_err}")

    return None


def call_groq_chat(
    messages_payload: list,
    temperature: float = 0.7,
    max_tokens: int = 500,
    on_token: Optional[Callable[[str], None]] = None,
    timeout: float = 15.0,
    record_feature: Optional[str] = None,
) -> Tuple[str, str]:
    """Tenta modelos Groq em cascata com rotação de chaves (suporta streaming opcional)."""
    keys = get_groq_keys()
    groq_models = get_groq_candidate_models()

    for g_model in groq_models:
        for key in keys:
            try:
                _t0 = time.perf_counter()
                client = Groq(api_key=key, timeout=timeout)
                if on_token:
                    stream = client.chat.completions.create(
                        messages=messages_payload,
                        model=g_model,
                        temperature=temperature,
                        max_tokens=max_tokens,
                        stream=True,
                        extra_body={"reasoning_format": "hidden"},
                    )
                    tokens = []
                    for chunk in stream:
                        if (
                            chunk.choices
                            and chunk.choices[0].delta
                            and chunk.choices[0].delta.content
                        ):
                            tok = EMOJI_REGEX.sub("", chunk.choices[0].delta.content)
                            if tok:
                                tokens.append(tok)
                                on_token(tok)
                    candidate = "".join(tokens).strip()
                    if candidate:
                        print(f"[AI Model] Resposta gerada via Groq: {g_model}")
                        logger.info(f"[AI Model] Resposta gerada via Groq: {g_model}")
                        return candidate, f"groq/{g_model}"
                else:
                    chat_completion = client.chat.completions.create(
                        messages=messages_payload,
                        model=g_model,
                        temperature=temperature,
                        max_tokens=max_tokens,
                    )
                    if record_feature:
                        try:
                            from shared.ai_metrics import record_ai_call

                            usage = getattr(chat_completion, "usage", None)
                            record_ai_call(
                                feature=record_feature,
                                provider="groq",
                                model=g_model,
                                latency_ms=(time.perf_counter() - _t0) * 1000.0,
                                input_tokens=int(
                                    getattr(usage, "prompt_tokens", 0) or 0
                                ),
                                output_tokens=int(
                                    getattr(usage, "completion_tokens", 0) or 0
                                ),
                                ok=True,
                            )
                        except Exception:
                            pass
                    candidate = chat_completion.choices[0].message.content or ""
                    candidate = strip_emojis(candidate.strip())
                    if candidate:
                        if not record_feature:
                            print(f"[AI Model] Resposta gerada via Groq: {g_model}")
                            logger.info(
                                f"[AI Model] Resposta gerada via Groq: {g_model}"
                            )
                        return candidate, f"groq/{g_model}"
            except Exception as mod_err:
                if not record_feature:
                    logger.warning(
                        f"[AI] Groq model {g_model} failed with key {key[:10]}: {mod_err}"
                    )
    return "", ""


def call_gemini_chat(
    prompt_full: str,
    models: Optional[List[str]] = None,
    on_token: Optional[Callable[[str], None]] = None,
    log_failures: bool = True,
) -> Tuple[str, str]:
    """Tenta modelos Gemini em cascata (suporta streaming opcional)."""
    if not (GEMINI_API_KEY and genai):
        return "", ""

    for gem_model in models or DEFAULT_GEMINI_MODELS:
        try:
            model = genai.GenerativeModel(gem_model)
            if on_token:
                response = model.generate_content(prompt_full, stream=True)
                tokens = []
                for chunk in response:
                    if hasattr(chunk, "text") and chunk.text:
                        tok = EMOJI_REGEX.sub("", chunk.text)
                        if tok:
                            tokens.append(tok)
                            on_token(tok)
                candidate = "".join(tokens).strip()
                if candidate:
                    print(f"[AI Model] Resposta gerada via Gemini: {gem_model}")
                    logger.info(f"[AI Model] Resposta gerada via Gemini: {gem_model}")
                    return candidate, f"gemini/{gem_model}"
            else:
                response = model.generate_content(prompt_full)
                if response and hasattr(response, "text") and response.text:
                    candidate = strip_emojis(response.text.strip())
                    if candidate:
                        if log_failures:
                            print(f"[AI Model] Resposta gerada via Gemini: {gem_model}")
                            logger.info(
                                f"[AI Model] Resposta gerada via Gemini: {gem_model}"
                            )
                        return candidate, f"gemini/{gem_model}"
        except Exception as e:
            if log_failures:
                logger.warning(f"[AI] Gemini model {gem_model} failed: {e}")
    return "", ""


def resolve_provider_order(
    provider: Optional[str] = None,
) -> List[str]:
    """Define a ordem de fallback de provedores respeitando LLM_PROVIDER."""
    prov = (
        provider or getattr(settings, "LLM_PROVIDER", os.getenv("LLM_PROVIDER", "groq"))
    ).lower()
    if prov == "groq":
        return ["groq", "gemini", "llama"]
    if prov == "gemini":
        return ["gemini", "groq", "llama"]
    return ["llama", "groq", "gemini"]
