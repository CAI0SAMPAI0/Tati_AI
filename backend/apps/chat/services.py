import json
import logging
import os
import re
import uuid
import warnings
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

import httpx

with warnings.catch_warnings():
    warnings.simplefilter("ignore", category=FutureWarning)
    try:
        import google.generativeai as genai
    except Exception:
        genai = None
from groq import Groq

from .models import Conversation, Message
from .schemas import (
    ConversationOut,
    CreateConversationInput,
    MessageOut,
)
from apps.authentication.models import User
from apps.users.services import XPService, StreakService
from .audio_service import strip_emojis, EMOJI_REGEX

logger = logging.getLogger(__name__)

from django.conf import settings
from ninja.errors import HttpError
from shared.prompt_manager import PromptManager

# Configuração dos clientes de IA
HF_TOKEN_LLAMA = (
    os.getenv("HF_TOKEN_LLAMA")
    or os.getenv("HF_TOKEN")
    or os.getenv("HUGGING_FACE_KEY")
)
LLAMA_MODEL_NAME = getattr(
    settings, "LLM_MODEL", os.getenv("LLM_MODEL", "meta-llama/Llama-3.1-8B-Instruct:novita")
)

GROQ_API_KEY = os.getenv("GROQ_API_KEY") or os.getenv("GROQ_API_KEY_1")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY") or os.getenv("GEMINI_API_KEY_1")

_HF_CREDITS_DEPLETED_UNTIL: float = 0.0

if GEMINI_API_KEY:
    try:
        genai.configure(api_key=GEMINI_API_KEY)
    except Exception as e:
        logger.warning(f"Erro ao configurar Gemini: {e}")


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
                if chunk.choices and chunk.choices[0].delta and chunk.choices[0].delta.content:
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
        if "402" in err_msg or "payment required" in err_msg or "depleted your monthly included credits" in err_msg:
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
                with http_client.stream("POST", url, headers=headers, json=data) as resp:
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
                                delta = chunk_json.get("choices", [{}])[0].get("delta", {})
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


_USER_GREETING_RE = re.compile(
    r"^\s*(?:good\s+(?:morning|afternoon|evening|night)|hello|hi|hey|oi|ol[aá]|bom\s+dia|boa\s+tarde|boa\s+noite)\b",
    re.IGNORECASE,
)

# Strips redundant repeated leading greetings on turn 2+ (e.g. "Good evening, Pedro! How...")
_LEADING_REPEATED_GREETING_RE = re.compile(
    r"^\s*(?:(?:hi|hello|hey)(?:\s+there)?\s*,?\s*)?"
    r"(?:good\s+(?:morning|afternoon|evening|night)|welcome\s+back)"
    r"(?:[\s,]+(?:again|my\s+friend|there|[A-Z][a-zA-ZÀ-ÿ'-]{1,20}))*"
    r"\s*[!.,:\-—]+\s*",
    re.IGNORECASE,
)


def strip_repeated_greeting(
    reply_text: str,
    has_prior_turns: bool,
    user_text: str = "",
) -> str:
    """
    Safety guard against repetitive greetings (e.g. repeating 'Good evening' on every turn
    in the same chat). Only strips leading time-of-day / 'welcome back' greetings when:
      1) has_prior_turns is True (conversation is already underway), AND
      2) the student's current message did NOT start with a fresh greeting, AND
      3) meaningful content remains after stripping.
    """
    if not reply_text or not has_prior_turns:
        return reply_text
    if user_text and _USER_GREETING_RE.match(user_text.strip()):
        return reply_text

    cleaned = _LEADING_REPEATED_GREETING_RE.sub("", reply_text, count=1).strip()
    if len(cleaned) >= 12:
        # Capitalize first character if stripping left a lowercase continuation
        if cleaned[0].islower():
            cleaned = cleaned[0].upper() + cleaned[1:]
        return cleaned
    return reply_text


def get_tati_system_prompt(
    user: User,
    difficulty: str = None,
    memory_summary: str = "",
    accent: str = None,
    origin: str = "chat",
    student_message: str = "",
    has_prior_turns: bool = False,
) -> str:
    """
    Prompt Humanizado Anti-IA da Teacher Tatiana Duarte (Teacher Tati).
    Proíbe respostas robóticas, proíbe emojis (nem no texto nem no áudio),
    evita cumprimentos repetitivos em conversas já iniciadas,
    integra memória persistente cross-chat e cross-sistema do aluno,
    adapta dinamicamente ao nível CEFR e espelha a cadência natural do aluno.
    """
    level = (difficulty or getattr(user, "level", None) or "A1").upper()
    name = getattr(user, "name", None) or getattr(user, "username", "there")

    accent_instruction = ""
    if accent:
        norm = accent.upper().replace("_", "-")
        accent_key = "US"
        if "GB" in norm or "UK" in norm or "BRITISH" in norm:
            accent_key = "UK"
        elif "AU" in norm or "AUSTRALIAN" in norm:
            accent_key = "AU"
        elif "CA" in norm or "CANADIAN" in norm:
            accent_key = "CA"
        elif "IE" in norm or "IRISH" in norm:
            accent_key = "IE"
        elif "IN" in norm or "INDIAN" in norm:
            accent_key = "IN"
        elif "ZA" in norm or "SOUTH" in norm:
            accent_key = "ZA"
        elif "NZ" in norm or "ZEALAND" in norm:
            accent_key = "NZ"
        elif "CN" in norm or "CHINESE" in norm:
            accent_key = "CN"
        elif "JP" in norm or "JAPANESE" in norm:
            accent_key = "JP"
        elif "US" in norm or "AMERICAN" in norm:
            accent_key = "US"

        raw_accent = PromptManager.get_prompt("accent_instructions", section=accent_key)
        if raw_accent:
            accent_instruction = f"\n   {raw_accent}"

    is_voice = str(origin).lower() == "voice"

    voice_clause = ""
    if is_voice:
        voice_clause = (
            "\n     c) MODO DE VOZ ATIVO: O aluno está falando por áudio gravado. Diga a correção logo na primeira frase falada, para que ele escute a estrutura correta antes de você dar sequência ao diálogo!"
        )
    # Contexto de horário de Brasília / local do usuário — evita repetir saudação após o 1º turno!
    time_instruction = ""
    try:
        from zoneinfo import ZoneInfo
        from datetime import datetime
        tz_name = "America/Sao_Paulo"
        if user and hasattr(user, "profile") and isinstance(user.profile, dict):
            tz_name = user.profile.get("timezone") or tz_name
        tz = ZoneInfo(tz_name)
        now_local = datetime.now(tz)
        hour = now_local.hour
        period = "morning" if 5 <= hour < 12 else ("afternoon" if 12 <= hour < 18 else "evening")
        if has_prior_turns:
            time_instruction = (
                f"\n   - CONVERSA JÁ EM ANDAMENTO (TURNO SUBSEQUENTE — {now_local.strftime('%I:%M %p')}): "
                "Você JÁ cumprimentou este aluno antes nesta mesma conversa. "
                "É TERMINANTEMENTE PROIBIDO começar ou repetir 'Good morning', 'Good afternoon', 'Good evening', "
                "'Hello', 'Hi' ou 'Welcome back'. Responda diretamente ao que o aluno disse de forma natural!"
            )
        else:
            time_instruction = (
                f"\n   - HORÁRIO LOCAL ATUAL (BRASÍLIA): {now_local.strftime('%I:%M %p')} ({period}). "
                f"Esta é a primeira mensagem desta conversa: você pode cumprimentar UMA ÚNICA VEZ usando 'Good {period}' "
                "(NUNCA diga 'Good morning' à tarde ou à noite). Nas próximas mensagens desta conversa, não repita cumprimentos."
            )
    except Exception:
        if has_prior_turns:
            time_instruction = (
                "\n   - CONVERSA JÁ EM ANDAMENTO: NÃO repita 'Good morning', 'Good afternoon', 'Good evening', 'Hello' ou 'Hi'. "
                "Continue o diálogo diretamente."
            )
        else:
            time_instruction = ""

    level_guidelines = PromptManager.get_prompt("cefr_level_guidelines", section=level)
    if not level_guidelines:
        level_guidelines = "Speak in clear, natural, level-appropriate English."

    memory_section = ""
    if memory_summary:
        memory_section = f"""=== RETENÇÃO DE CONTEXTO E MEMÓRIA PERSISTENTE DO ALUNO ===
Você conhece este aluno de conversas anteriores e do desempenho dele na plataforma (Pronunciation Practice, atividades, provas, vocabulário e erros recorrentes).
Use estas informações com naturalidade de professora humana para personalizar o papo, elogiar avanços ou reforçar pontos fracos quando fizer sentido (NUNCA diga "segundo meu banco de dados" nem liste o dossiê):
{memory_summary}"""

    rag_context_section = ""
    if student_message and not is_voice:
        try:
            from apps.chat.rag import rag_service
            rag_data = rag_service.query(student_message, top_k=2)
            rag_context_section = rag_data.get("context_block", "")
        except Exception as e:
            logger.debug(f"[RAG] Context retrieval error: {e}")

    frontend_raw = getattr(settings, "FRONTEND_URL", "") or os.getenv("FRONTEND_URL", "") or "tati-ai.vercel.app"
    frontend_host = frontend_raw.replace("https://", "").replace("http://", "").rstrip("/")
    if not frontend_host:
        frontend_host = "tati-ai.vercel.app"

    prompt = PromptManager.get_prompt(
        "tati_system_prompt",
        name=name,
        level=level,
        level_guidelines=level_guidelines,
        accent_instruction=accent_instruction,
        voice_clause=voice_clause,
        time_instruction=time_instruction,
        correction_guidelines="",
        rag_context_section=rag_context_section,
        memory_section=memory_section,
        url=frontend_host,
    )
    if not prompt:
        prompt = f"You are Tatiana Duarte (Teacher Tati) talking with {name} at CEFR Level {level}. {level_guidelines}\n{memory_section}"

    # Injeta Skills e Plugins (prompt_extension) ativados pelos gestores especificamente para o agente Teacher Tati AI
    try:
        from shared.integrations_service import StaffIntegrationsService

        ext = StaffIntegrationsService.get_active_agent_extensions("teacher_tati")
        ext_blocks = []
        for sk in (ext.get("skills") or [])[:8]:
            ext_blocks.append(f"[Skill: {sk.get('name')}] {str(sk.get('content') or '')[:1500]}")
        for plg in (ext.get("plugins") or [])[:8]:
            if plg.get("plugin_type") == "prompt_extension" and plg.get("instructions"):
                ext_blocks.append(f"[Plugin: {plg.get('name')}] {str(plg.get('instructions') or '')[:1500]}")
        if ext_blocks:
            prompt = f"{prompt.strip()}\n\n=== SKILLS & PLUGINS ATIVOS PARA TEACHER TATI ===\n" + "\n\n".join(ext_blocks)
    except Exception:
        pass

    return prompt.strip()




def build_conversation_context(conversation_id: str, max_recent: int = 8) -> tuple[str, list]:
    """
    Compressão e Retenção de Dados:
    - Retém os fatos e tópicos de mensagens anteriores para evitar o 'erro de esquecimento'.
    - Mantém as últimas mensagens intactas para preservar o fluxo imediato da conversa.
    - Otimiza o consumo de tokens e previne limites de contexto.
    """
    all_msgs = list(
        Message.objects.filter(session_id=conversation_id)
        .only("id", "role", "content", "created_at")
        .order_by("created_at")[:60]
    )
    if not all_msgs:
        return "", []

    if len(all_msgs) <= max_recent:
        return "", [{"role": m.role, "content": strip_emojis(m.content)} for m in all_msgs]

    older_msgs = all_msgs[:-max_recent]
    recent_msgs = all_msgs[-max_recent:]

    # Compacta mensagens anteriores em notas chave de memória
    memory_notes = []
    for m in older_msgs:
        content_clean = strip_emojis(m.content.strip())
        if len(content_clean) > 3:
            if m.role == "user":
                memory_notes.append(f"Student: {content_clean[:120]}")
            elif m.role == "assistant":
                memory_notes.append(f"Tati: {content_clean[:80]}")

    compressed_memory = " | ".join(memory_notes[-8:])
    active_dialog = [{"role": m.role, "content": strip_emojis(m.content)} for m in recent_msgs]

    return compressed_memory, active_dialog


def get_groq_keys() -> List[str]:
    keys = []
    if os.getenv("GROQ_KEYS"):
        keys.extend([k.strip() for k in os.getenv("GROQ_KEYS").split(",") if k.strip()])
    for env_var in [
        "GROQ_API_KEY",
        "GROQ_API_KEY_1",
        "GROQ_API_KEY_2",
        "GROQ_API_KEY_3",
        "GROQ_API_KEY_4",
    ]:
        val = os.getenv(env_var)
        if val and val.strip() and val.strip() not in keys:
            keys.append(val.strip())
    return keys


class ConversationService:
    @staticmethod
    def list_conversations(user: User) -> List[ConversationOut]:
        from shared.cache import sync_cache_get, sync_cache_set

        uname = str(getattr(user, "username", "") or "").strip().lower()
        cache_key = f"user_conversations_{uname}" if uname else ""
        if cache_key:
            cached = sync_cache_get(cache_key)
            if isinstance(cached, list):
                return cached

        convs = Conversation.objects.filter(username=user.username).order_by("-updated_at").only(
            "id", "title", "model", "is_simulation", "created_at", "updated_at"
        )[:50]
        res = [
            {
                "id": c.id,
                "title": c.title,
                "model": c.model,
                "is_simulation": bool(c.is_simulation),
                "created_at": str(c.created_at),
                "updated_at": str(c.updated_at),
            }
            for c in convs
        ]
        if cache_key:
            sync_cache_set(cache_key, res, ttl=120)
        return res

    @staticmethod
    def create_conversation(
        user: User, data: CreateConversationInput
    ) -> ConversationOut:
        from shared.cache import invalidate_user_conversations_cache

        now_str = datetime.now(timezone.utc).isoformat()
        new_id = str(uuid.uuid4())
        sim_uuid = None
        if data.simulation_id:
            try:
                sim_uuid = uuid.UUID(str(data.simulation_id).replace("cefr_sim_", ""))
            except Exception:
                sim_uuid = None
        conv = Conversation.objects.create(
            id=new_id,
            username=user.username,
            title=data.title or "Nova Conversa com a Teacher Tati",
            model=data.model or "groq/openai/gpt-oss-20b",
            is_simulation=data.is_simulation,
            simulation_id=sim_uuid,
            created_at=now_str,
            updated_at=now_str,
        )
        invalidate_user_conversations_cache(user.username)
        return ConversationOut(
            id=conv.id,
            title=conv.title,
            model=conv.model,
            is_simulation=bool(conv.is_simulation),
            created_at=conv.created_at,
            updated_at=conv.updated_at,
        )

    @staticmethod
    def get_messages(user: User, conversation_id: str) -> List[MessageOut]:
        conv = Conversation.objects.filter(id=conversation_id).first()
        if not conv:
            raise HttpError(404, "Conversa não encontrada.")
        if conv.username != user.username and not getattr(user, "is_teacher", False):
            raise HttpError(403, "Acesso não autorizado a esta conversa.")

        msgs = Message.objects.filter(session_id=conversation_id).order_by("created_at")
        return [
            MessageOut(
                id=m.id,
                session_id=m.session_id,
                role=m.role,
                content=m.content,
                audio_b64=m.audio_b64,
                created_at=m.created_at.isoformat() if m.created_at else None,
            )
            for m in msgs
        ]

    @staticmethod
    def edit_message(
        user: User,
        conversation_id: str,
        message_id: str,
        new_content: str,
        accent: Optional[str] = None,
    ) -> dict:
        conv = Conversation.objects.filter(id=conversation_id).first()
        if not conv:
            raise HttpError(404, "Conversa não encontrada.")
        if conv.username != user.username and not getattr(user, "is_teacher", False) and not getattr(user, "is_staff", False):
            raise HttpError(403, "Acesso não autorizado a esta conversa.")

        try:
            msg_uuid = uuid.UUID(str(message_id))
            msg = Message.objects.filter(session_id=conversation_id, id=msg_uuid).first()
        except Exception:
            msg = None

        if not msg:
            raise HttpError(404, "Mensagem não encontrada.")

        if msg.username != user.username and not getattr(user, "is_teacher", False) and not getattr(user, "is_staff", False):
            raise HttpError(403, "Apenas o autor pode editar esta mensagem.")

        # 1. Atualiza a mensagem do aluno
        msg.content = new_content
        msg.save(update_fields=["content"])

        # 2. Deleta as mensagens posteriores na conversa (incluindo a resposta anterior da IA)
        Message.objects.filter(
            session_id=conversation_id,
            created_at__gt=msg.created_at,
        ).delete()

        # 3. Gera uma nova resposta contextualizada da Teacher Tati
        reply_res = AIService.generate_reply(
            user=user,
            conversation_id=conversation_id,
            user_text=new_content,
            accent=accent,
            skip_create_user_msg=True,
        )

        return {
            "ok": True,
            "user_message": {
                "id": str(msg.id),
                "session_id": msg.session_id,
                "role": msg.role,
                "content": msg.content,
                "created_at": msg.created_at.isoformat() if msg.created_at else None,
            },
            "reply": reply_res.get("reply", ""),
            "audio_b64": reply_res.get("audio_b64"),
            "assistant_message_id": reply_res.get("id"),
        }

    @staticmethod
    def delete_all_conversations(user: User) -> dict:
        from shared.cache import invalidate_user_conversations_cache

        user_conv_ids = list(
            Conversation.objects.filter(username=user.username).values_list("id", flat=True)
        )
        if user_conv_ids:
            Message.objects.filter(session_id__in=user_conv_ids).delete()
            Conversation.objects.filter(id__in=user_conv_ids).delete()
        invalidate_user_conversations_cache(user.username)
        return {"ok": True, "message": "Todas as conversas foram removidas com sucesso."}

    @staticmethod
    def delete_conversation(user: User, conversation_id: str) -> dict:
        from shared.cache import invalidate_user_conversations_cache

        conv = Conversation.objects.filter(id=conversation_id).first()
        if not conv:
            raise HttpError(404, "Conversa não encontrada.")
        if conv.username != user.username and not getattr(user, "is_teacher", False):
            raise HttpError(403, "Acesso não autorizado a esta conversa.")

        owner = conv.username
        conv.delete()
        Message.objects.filter(session_id=conversation_id).delete()
        invalidate_user_conversations_cache(owner)
        return {"ok": True, "message": "Conversa removida com sucesso."}

    @staticmethod
    def get_summary(user: User, conversation_id: str, lang: str = "pt") -> dict:
        conv = Conversation.objects.filter(id=conversation_id).first()
        if not conv:
            raise HttpError(404, "Conversa não encontrada.")
        if conv.username != user.username and not getattr(user, "is_teacher", False):
            raise HttpError(403, "Acesso não autorizado a esta conversa.")

        msgs = (
            Message.objects.filter(session_id=conversation_id)
            .only("role", "content")
            .order_by("created_at")[:25]
        )
        if not msgs:
            return {
                "summary": "Nenhuma mensagem encontrada nesta conversa para resumir."
            }

        history_text = "\n".join([f"{m.role.upper()}: {m.content}" for m in msgs])
        prompt = PromptManager.get_prompt(
            "chat_summary",
            section="Summary Prompt",
            student_name=user.name or user.username,
            lang=lang,
            history_text=history_text,
        )
        if not prompt:
            prompt = (
                f"Please generate a structured, encouraging summary of this English practice session between Teacher Tatiana and student {user.name or user.username}. "
                f"Highlight key vocabulary/expressions learned, main grammar concepts practiced, and 2 helpful tips for further study. "
                f"Write the response in {lang}.\n\nConversation:\n{history_text}"
            )


        keys = get_groq_keys()
        summary_text = ""
        for key in keys:
            try:
                client = Groq(api_key=key)
                res = client.chat.completions.create(
                    model="openai/gpt-oss-20b",
                    messages=[{"role": "user", "content": prompt}],
                    max_tokens=600,
                    temperature=0.5,
                )
                summary_text = res.choices[0].message.content.strip()
                if summary_text:
                    break
            except Exception as e:
                logger.warning(f"[Summary AI] Key {key[:10]} failed: {e}")

        if not summary_text:
            summary_text = f"Sessão de conversação em inglês com a Teacher Tati abordando vocabulário prático e conversação para o nível {user.level or 'A1'}."

        return {"summary": summary_text}


class AIService:
    @classmethod
    def generate_reply_sync(
        cls, messages: List[Dict[str, str]], user: Optional[User] = None
    ) -> str:
        """
        Gera resposta síncrona simples (texto direto sem áudio nem persistência),
        usada por serviços analíticos como insights pedagógicos no dashboard.
        """
        sys_prompt = "You are Teacher Tatiana Duarte, an encouraging and expert English teacher."
        user_content = ""
        for m in messages:
            if m.get("role") == "system":
                sys_prompt = m.get("content", sys_prompt)
            elif m.get("role") == "user":
                user_content = m.get("content", "")

        messages_payload = [
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": user_content},
        ]

        provider = getattr(settings, "LLM_PROVIDER", os.getenv("LLM_PROVIDER", "groq")).lower()

        def _qr_llama():
            try:
                candidate = call_meta_llama(messages_payload, temperature=0.7, max_tokens=400)
                if candidate:
                    return strip_emojis(candidate.strip())
            except Exception:
                pass
            return None

        def _qr_groq():
            keys = get_groq_keys()
            configured_groq = getattr(settings, "GROQ_MODEL", os.getenv("GROQ_MODEL", "openai/gpt-oss-120b"))
            candidate_models = [
                configured_groq,
                "openai/gpt-oss-120b",
                "qwen/qwen3.8-27b",
                "openai/gpt-oss-20b",
            ]
            seen = set()
            models_to_try = [m for m in candidate_models if not (m in seen or seen.add(m))]
            for g_model in models_to_try:
                for key in keys:
                    try:
                        import time as _t
                        from shared.ai_metrics import record_ai_call

                        _t0 = _t.perf_counter()
                        client = Groq(api_key=key, timeout=10.0)
                        chat_completion = client.chat.completions.create(
                            messages=messages_payload,
                            model=g_model,
                            temperature=0.7,
                            max_tokens=400,
                        )
                        usage = getattr(chat_completion, "usage", None)
                        record_ai_call(
                            feature="chat_quick_reply",
                            provider="groq",
                            model=g_model,
                            latency_ms=(_t.perf_counter() - _t0) * 1000.0,
                            input_tokens=int(getattr(usage, "prompt_tokens", 0) or 0),
                            output_tokens=int(getattr(usage, "completion_tokens", 0) or 0),
                            ok=True,
                        )
                        ans = chat_completion.choices[0].message.content or ""
                        if ans.strip():
                            return strip_emojis(ans.strip())
                    except Exception:
                        pass
            return None

        def _qr_gemini():
            if GEMINI_API_KEY and genai:
                try:
                    model = genai.GenerativeModel("gemini-1.5-flash")
                    prompt_full = f"{sys_prompt}\n\nUser: {user_content}"
                    res = model.generate_content(prompt_full)
                    if res and hasattr(res, "text") and res.text:
                        return strip_emojis(res.text.strip())
                except Exception:
                    pass
            return None

        if provider == "groq":
            steps = [_qr_groq, _qr_gemini, _qr_llama]
        elif provider == "gemini":
            steps = [_qr_gemini, _qr_groq, _qr_llama]
        else:
            steps = [_qr_llama, _qr_groq, _qr_gemini]

        for step in steps:
            res = step()
            if res:
                return res

        return (
            "Student demonstrates active participation and positive engagement in conversational topics. "
            "Recommended next step: continue practicing complex sentence structures and vocabulary expansion."
        )

    @classmethod
    def generate_reply(
        cls,
        user: User,
        conversation_id: str,
        user_text: str,
        difficulty: str = None,
        files: Optional[List[Dict[str, Any]]] = None,
        accent: Optional[str] = None,
        origin: Optional[str] = "chat",
        on_token: Optional[Callable[[str], None]] = None,
        on_doc: Optional[Callable[[dict], None]] = None,
        user_audio_b64: Optional[str] = None,
        skip_create_user_msg: bool = False,
    ) -> dict:
        # Verifica se esta conversa é uma sessão de nivelamento ativa
        from .leveling_service import LevelingService
        from .document_service import DocumentService

        # Verifica se o usuário digitou o comando /finish
        clean_user_lower = user_text.strip().lower()
        if clean_user_lower in ["/finish", "/fim", "/encerrar", "/end", "/stop"] or clean_user_lower.startswith("/finish"):
            if LevelingService.is_leveling_conversation(user, conversation_id):
                res = LevelingService.finish_leveling_early(user, conversation_id, accent=accent)
                if on_token and isinstance(res, dict) and res.get("reply"):
                    for w in res["reply"].split(" "):
                        on_token(w + " ")
                return res

        if LevelingService.is_leveling_conversation(user, conversation_id):
            res = LevelingService.process_leveling_step(user, conversation_id, user_text, accent=accent)
            if on_token and isinstance(res, dict) and res.get("reply"):
                for w in res["reply"].split(" "):
                    on_token(w + " ")
            return res

        clean_user_text = strip_emojis(user_text.strip())

        # Processamento de arquivos (desativado conforme diretriz pedagógica de foco em conversação)
        files_extracted_text = ""
        generated_doc = None

        # Verifica autorização na conversa se ela já existir
        conv = Conversation.objects.filter(id=conversation_id).first()
        if conv and conv.username != user.username and not getattr(user, "is_teacher", False):
            raise HttpError(403, "Acesso não autorizado a esta conversa.")

        # 1. Salva mensagem do usuário com áudio da voz (se houver, e a menos que já tenha sido salva/editada)
        user_msg_obj = None
        if not skip_create_user_msg:
            user_msg_obj = Message.objects.create(
                session_id=conversation_id,
                username=user.username,
                role="user",
                content=clean_user_text or user_text,
                audio_b64=user_audio_b64,
            )

        # 2. Constrói histórico com Compressão e Retenção de Dados + Memória Persistente Cross-Sistema
        memory_summary, active_dialog = build_conversation_context(conversation_id, max_recent=8)
        has_prior_turns = (
            bool(memory_summary)
            or any(m.get("role") == "assistant" for m in active_dialog)
            or len(active_dialog) > 1
        )

        cross_system_memory = ""
        try:
            from apps.chat.memory_service import StudentMemoryService

            cross_system_memory = StudentMemoryService.build_student_memory_dossier(
                user, exclude_conversation_id=conversation_id
            )
        except Exception as mem_err:
            logger.debug(f"[StudentMemory] Failed loading cross-system dossier: {mem_err}")

        combined_memory_parts = []
        if cross_system_memory:
            combined_memory_parts.append(cross_system_memory)
        if memory_summary:
            combined_memory_parts.append(f"EARLIER IN THIS CHAT:\n{memory_summary}")
        combined_memory = "\n\n".join(combined_memory_parts)

        user_accent = accent
        user_pref = None
        if user:
            prof = getattr(user, "profile", None)
            if isinstance(prof, dict):
                user_pref = prof.get("preferred_accent") or prof.get("accent")
            if not user_pref and hasattr(user, "preferred_accent"):
                user_pref = getattr(user, "preferred_accent")
        if not user_accent or str(user_accent).lower() in ["default", ""]:
            user_accent = user_pref or "en-US"
        user_accent = user_accent or "en-US"

        # Verifica se esta conversa é uma simulação de cenário (Activities / Simulations / Voice)
        is_simulation = False
        sim_scenario_details = None
        try:
            from apps.chat.simulation_api import _get_scenario_details
            conv = Conversation.objects.filter(id=conversation_id).first()
            if conv and (conv.is_simulation or conv.simulation_id):
                is_simulation = True
                if conv.simulation_id:
                    sim_scenario_details = (
                        _get_scenario_details(str(conv.simulation_id))
                        or _get_scenario_details(f"cefr_sim_{conv.simulation_id}")
                    )
            elif str(conversation_id).startswith("sim_"):
                is_simulation = True
                raw_sim_id = str(conversation_id).replace("sim_", "")
                sim_scenario_details = (
                    _get_scenario_details(raw_sim_id)
                    or _get_scenario_details(f"cefr_sim_{raw_sim_id}")
                )
        except Exception as sim_check_err:
            logger.debug(f"[Simulation Check] {sim_check_err}")

        # Contexto de horário de Brasília / local
        period = "morning"
        time_instruction = ""
        try:
            from zoneinfo import ZoneInfo
            from datetime import datetime
            user_tz = "America/Sao_Paulo"
            if user and hasattr(user, "profile") and isinstance(user.profile, dict):
                user_tz = user.profile.get("timezone") or user_tz
            tz = ZoneInfo(user_tz)
            now_local = datetime.now(tz)
            hour = now_local.hour
            period = "morning" if 5 <= hour < 12 else ("afternoon" if 12 <= hour < 18 else "evening")
            if has_prior_turns:
                time_instruction = (
                    "- ONGOING CONVERSATION: You have ALREADY greeted the student earlier in this chat. "
                    "Do NOT repeat 'Good morning', 'Good afternoon', 'Good evening', 'Hello', or 'Hi'. Continue naturally.\n"
                )
            else:
                time_instruction = (
                    f"- CURRENT LOCAL TIME IN BRASÍLIA / BRAZIL: {now_local.strftime('%I:%M %p')} ({period}). "
                    f"If you use a time-based greeting on this first turn, you MUST say 'Good {period}' (NEVER say 'Good morning' in the afternoon or evening!).\n"
                )
        except Exception:
            pass

        if is_simulation and sim_scenario_details:
            student_level = difficulty or getattr(user, "level", None) or sim_scenario_details.get("difficulty") or "A2"
            from apps.chat.simulation_api import _get_level_prompt_rules
            level_rules = _get_level_prompt_rules(student_level)
            scenario_prompt = sim_scenario_details.get("system_prompt") or f"You are roleplaying in the scenario: {sim_scenario_details.get('name')}."
            sys_prompt = (
                f"{scenario_prompt}\n\n"
                f"{level_rules}\n\n"
                f"{time_instruction}\n"
                "CRITICAL INSTRUCTIONS:\n"
                "- Respond ENTIRELY in natural English, staying strictly in character for this scenario.\n"
                "- Keep answers engaging and concise (2 to 3 sentences, under 65 words).\n"
                "- ALWAYS complete every sentence you start. NEVER leave a sentence unfinished or cut off mid-thought.\n"
                "- Advance the scenario naturally and end with ONE clear question to pass the turn to the student."
            )
        else:
            sys_prompt = get_tati_system_prompt(
                user,
                difficulty,
                memory_summary=combined_memory,
                accent=user_accent,
                origin=origin or "chat",
                student_message=clean_user_text,
                has_prior_turns=has_prior_turns,
            )

        messages_payload = [{"role": "system", "content": sys_prompt}]

        for m in active_dialog:
            messages_payload.append({"role": m["role"], "content": m["content"]})

        # Se houver arquivos lidos nesta rodada, anexa ao conteúdo do prompt do usuário
        current_user_turn = clean_user_text
        if files_extracted_text:
            current_user_turn = f"{clean_user_text}\n\n{files_extracted_text}"

        if messages_payload and messages_payload[-1]["role"] == "user":
            messages_payload[-1]["content"] = current_user_turn
        else:
            messages_payload.append({"role": "user", "content": current_user_turn})

        reply_text = ""
        model_used = ""
        provider = getattr(settings, "LLM_PROVIDER", os.getenv("LLM_PROVIDER", "groq")).lower()

        def _step_llama():
            try:
                candidate = call_meta_llama(
                    messages_payload, temperature=0.7, max_tokens=500, on_token=on_token
                )
                if candidate:
                    print(f"[AI Model] Resposta gerada via Meta Llama: {LLAMA_MODEL_NAME}")
                    logger.info(f"[AI Model] Resposta gerada via Meta Llama: {LLAMA_MODEL_NAME}")
                    return candidate, LLAMA_MODEL_NAME
            except Exception as llama_err:
                logger.warning(f"[AI] Falha inesperada no Meta Llama: {llama_err}")
            return "", ""

        def _step_groq():
            keys = get_groq_keys()
            configured_groq = getattr(settings, "GROQ_MODEL", os.getenv("GROQ_MODEL", "openai/gpt-oss-120b"))
            candidate_groq_models = [
                configured_groq,
                "openai/gpt-oss-120b",
                "qwen/qwen3.8-27b",
                "openai/gpt-oss-20b",
            ]
            seen_models = set()
            groq_models = [m for m in candidate_groq_models if not (m in seen_models or seen_models.add(m))]

            for g_model in groq_models:
                for key in keys:
                    try:
                        client = Groq(api_key=key, timeout=15.0)
                        if on_token:
                            stream = client.chat.completions.create(
                                messages=messages_payload,
                                model=g_model,
                                temperature=0.7,
                                max_tokens=500,
                                stream=True,
                                extra_body={"reasoning_format": "hidden"},
                            )
                            tokens = []
                            for chunk in stream:
                                if chunk.choices and chunk.choices[0].delta and chunk.choices[0].delta.content:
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
                                temperature=0.7,
                                max_tokens=500,
                            )
                            candidate = chat_completion.choices[0].message.content or ""
                            candidate = strip_emojis(candidate.strip())
                            if candidate:
                                print(f"[AI Model] Resposta gerada via Groq: {g_model}")
                                logger.info(f"[AI Model] Resposta gerada via Groq: {g_model}")
                                return candidate, f"groq/{g_model}"
                    except Exception as mod_err:
                        logger.warning(
                            f"[AI] Groq model {g_model} failed with key {key[:10]}: {mod_err}"
                        )
            return "", ""

        def _step_gemini():
            if not (GEMINI_API_KEY and genai):
                return "", ""
            gemini_models = ["gemini-flash-latest", "gemini-3.8-flash", "gemini-3.5-flash", "gemini-3.1-flash-lite", "gemini-2.5-flash-lite", "gemini-2.5-flash"]
            history_lines = []
            for turn in messages_payload[1:]:
                speaker = "Student" if turn.get("role") == "user" else "Teacher Tati"
                history_lines.append(f"{speaker}: {turn.get('content', '')}")
            transcript_block = "\n".join(history_lines) if history_lines else f"Student: {current_user_turn}"
            prompt_full = f"{sys_prompt}\n\n=== CURRENT CONVERSATION ===\n{transcript_block}\nTeacher Tati:"
            for gem_model in gemini_models:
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
                        candidate = strip_emojis(response.text.strip())
                        if candidate:
                            print(f"[AI Model] Resposta gerada via Gemini: {gem_model}")
                            logger.info(f"[AI Model] Resposta gerada via Gemini: {gem_model}")
                            return candidate, f"gemini/{gem_model}"
                except Exception as e:
                    logger.warning(f"[AI] Gemini model {gem_model} failed: {e}")
            return "", ""

        # Ordem de tentativa respeitando LLM_PROVIDER
        if provider == "groq":
            pipeline_steps = [_step_groq, _step_gemini, _step_llama]
        elif provider == "gemini":
            pipeline_steps = [_step_gemini, _step_groq, _step_llama]
        else:
            pipeline_steps = [_step_llama, _step_groq, _step_gemini]

        for step in pipeline_steps:
            if reply_text:
                break
            candidate, m_used = step()
            if candidate:
                reply_text = candidate
                model_used = m_used

        # 6. Fallback de contingência humanizado (Teacher Tati acolhedora, zero emojis, zero erro)
        if not reply_text:
            model_used = "contingency/humanized"
            print(f"[AI Model] Resposta gerada via Contingência Humanizada")
            logger.info(f"[AI Model] Resposta gerada via Contingência Humanizada")
            student_first_name = (user.name or user.username or "there").split()[0]
            level = getattr(user, "level", "A1") or "A1"
            if generated_doc:
                reply_text = (
                    f"Here is your formatted {generated_doc['format'].upper()} document, {student_first_name}! "
                    f"I processed your request and organized everything. You can open it in your browser or download it below."
                )
            elif level in ("A1", "A2"):
                reply_text = (
                    f"I hear you, {student_first_name}! Let us keep practicing together. "
                    f"Could you tell me a little bit more about that?"
                )
            else:
                reply_text = (
                    f"That is a great point, {student_first_name}. "
                    f"How does that usually work out in your experience?"
                )
            if on_token:
                import time
                for word in reply_text.split(" "):
                    on_token(word + " ")
                    time.sleep(0.02)

        # 6. Garante remoção total de emojis no texto final, saudação temporal correta e bloqueio de saudação repetida
        reply_text = strip_emojis(reply_text)
        try:
            from apps.chat.simulation_api import _fix_time_greeting
            reply_text = _fix_time_greeting(reply_text, period)
        except Exception:
            pass
        reply_text = strip_repeated_greeting(
            reply_text,
            has_prior_turns=has_prior_turns,
            user_text=clean_user_text,
        )

        # 7. Anexa a tag de documento para persistência perene no histórico do banco
        if generated_doc:
            doc_dict = {
                "id": generated_doc["id"],
                "filename": generated_doc["filename"],
                "format": generated_doc["format"],
                "url": generated_doc["url"],
                "preview_url": generated_doc.get("preview_url", generated_doc["url"]),
                "size": generated_doc["size"],
                "title": generated_doc["title"],
            }
            # Se houver pdf_b64 de tamanho razoável (< 400KB), armazena para exibição offline perene
            if generated_doc.get("pdf_b64") and len(generated_doc["pdf_b64"]) < 400000:
                doc_dict["pdf_b64"] = generated_doc["pdf_b64"]

            doc_meta_json = json.dumps(doc_dict)
            reply_text = f"{reply_text}\n\n[ATTACHED_DOCUMENT:{doc_meta_json}]"

        # 8. Salva resposta textual da Teacher Tati no banco de dados antes do TTS (garante persistência mesmo com desconexão)
        msg = Message.objects.create(
            session_id=conversation_id,
            username=user.username,
            role="assistant",
            content=reply_text,
            audio_b64=None,
        )

        # 8b. Atualiza memória persistente cross-chat do aluno de forma leve e não-bloqueante
        try:
            from apps.chat.memory_service import StudentMemoryService

            StudentMemoryService.record_turn_memory(
                user=user,
                conversation_id=conversation_id,
                user_text=clean_user_text,
                assistant_text=reply_text,
            )
        except Exception as mem_save_err:
            logger.debug(f"[StudentMemory] record_turn_memory skipped: {mem_save_err}")

        # 9. Gera áudio via Edge TTS de forma resiliente
        from .audio_service import AudioService

        clean_tts_reply = re.sub(r"\[ATTACHED_DOCUMENT:.*?\]", "", reply_text, flags=re.DOTALL).strip()
        audio_b64 = None
        try:
            audio_b64 = AudioService.text_to_speech(clean_tts_reply, accent=user_accent)
        except Exception as tts_err:
            logger.warning(f"[Chat] Falha no TTS (mensagem textual salva com sucesso): {tts_err}")

        # Atualiza áudio no banco se gerado com sucesso
        if audio_b64:
            msg.audio_b64 = audio_b64
            msg.save(update_fields=["audio_b64"])

        # 10. Atualiza XP e Streak (30 XP para modo voz, 15 XP para chat)
        if origin == "voice":
            XPService.award_xp(user, 30, "Conversação no Modo Voz com a Teacher Tati")
        else:
            XPService.award_xp(user, 15, "Conversação no Chat da Teacher Tati")
        StreakService.record_activity(user)

        # Atualiza timestamp da conversa
        Conversation.objects.filter(id=conversation_id).update(
            updated_at=datetime.now(timezone.utc).isoformat()
        )

        return {
            "reply": reply_text,
            "audio_b64": audio_b64,
            "audio": audio_b64,
            "id": str(msg.id),
            "user_message_id": str(user_msg_obj.id) if user_msg_obj else None,
            "model": model_used,
            "document": generated_doc,
            "pdf_b64": generated_doc.get("pdf_b64", "") if generated_doc else "",
        }

    @classmethod
    def generate_conversation_title(cls, conversation_id: str, user_text: str) -> Optional[str]:
        """
        Gera dinamicamente um título curto e contextual (4 a 8 palavras em inglês pedagógico)
        após a primeira mensagem do usuário, atualizando o banco de dados se o título atual
        for um placeholder ('Nova Conversa com a Teacher Tati', 'Voice Conversation', etc.)
        ou truncamento inicial. Preserva títulos de simulações, nivelamento e títulos customizados.
        """
        try:
            conv = Conversation.objects.filter(id=conversation_id).only("id", "title", "is_simulation").first()
            if not conv or conv.is_simulation:
                return None

            current_title = (conv.title or "").strip()
            # Nunca alterar nivelamentos, simulações ou títulos já customizados
            if current_title.startswith("CEFR Leveling") or current_title.startswith("Simulation:"):
                return None

            placeholder_titles = {
                "",
                "Nova Conversa com a Teacher Tati",
                "Conversa com a Teacher Tati",
                "Voice Conversation",
                "Vocal Message...",
                "Taty's Hub",
            }

            is_placeholder = (
                current_title in placeholder_titles
                or (current_title.endswith("...") and len(current_title) <= 25)
            )
            if not is_placeholder:
                return None

            generated_title = None
            keys = get_groq_keys()

            if keys and user_text and len(user_text.strip()) > 3:
                prompt = PromptManager.get_prompt(
                    "chat_title",
                    section="Title Prompt",
                    user_text=user_text[:250],
                )
                if not prompt:
                    prompt = (
                        "You are Teacher Tatiana Duarte's pedagogical assistant. "
                        "Generate a natural, encouraging conversation title (4 to 8 words, educational English, "
                        "no quotes, no emojis, no trailing punctuation) summarizing the topic of this student message:\n\n"
                        f"Student message: {user_text[:250]}\n\n"
                        "Title:"
                    )

                groq_model = getattr(settings, "GROQ_MODEL", os.getenv("GROQ_MODEL", "openai/gpt-oss-120b"))
                for key in keys:
                    try:
                        client = Groq(api_key=key, timeout=8.0)
                        completion = client.chat.completions.create(
                            model=groq_model,
                            messages=[{"role": "user", "content": prompt}],
                            max_tokens=25,
                            temperature=0.3,
                        )
                        cand = (completion.choices[0].message.content or "").strip()
                        cand = re.sub(r'["\'`\.\?!]', '', cand).strip()
                        words = cand.split()
                        if 3 <= len(words) <= 10:
                            generated_title = " ".join(words)
                            break
                    except Exception as g_err:
                        logger.warning(f"[Chat Title] Falha na chamada do Groq: {g_err}")

            # Fallback inteligente com as primeiras palavras significativas da mensagem
            if not generated_title:
                clean_words = [w for w in re.findall(r"[A-Za-z0-9']+", user_text) if len(w) > 1]
                if clean_words:
                    stopwords = {"hi", "hello", "hey", "the", "a", "an", "is", "am", "are", "i", "my", "me", "to", "for", "in", "on"}
                    meaningful = [w for w in clean_words if w.lower() not in stopwords]
                    chosen = meaningful[:6] if len(meaningful) >= 3 else clean_words[:6]
                    raw_phrase = " ".join(chosen).capitalize()
                    if len(raw_phrase.split()) >= 2:
                        generated_title = f"Practicing: {raw_phrase}"
                    else:
                        generated_title = f"Conversation about {raw_phrase}"
                else:
                    generated_title = "English Practice with Teacher Tati"

            if generated_title:
                Conversation.objects.filter(id=conversation_id).update(title=generated_title)
                logger.info(f"[Chat Title] Título gerado com sucesso para conversa {conversation_id}: '{generated_title}'")
                return generated_title
        except Exception as err:
            logger.error(f"[Chat Title] Erro ao gerar título de conversa: {err}", exc_info=True)
        return None

