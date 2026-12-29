import logging
import os
import re
from datetime import datetime
from zoneinfo import ZoneInfo

from django.conf import settings

from apps.authentication.models import User
from shared.prompt_manager import PromptManager
from .audio import strip_emojis
from ..models import Message

logger = logging.getLogger(__name__)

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
            "\n     c) MODO DE VOZ ATIVO: O aluno está falando por áudio gravado. "
            "Diga a correção logo na primeira frase falada, para que ele escute a estrutura correta antes de você dar sequência ao diálogo!"
        )

    # Contexto de horário de Brasília / local do usuário — evita repetir saudação após o 1º turno!
    time_instruction = ""
    try:
        tz_name = "America/Sao_Paulo"
        if user and hasattr(user, "profile") and isinstance(user.profile, dict):
            tz_name = user.profile.get("timezone") or tz_name
        tz = ZoneInfo(tz_name)
        now_local = datetime.now(tz)
        hour = now_local.hour
        period = (
            "morning"
            if 5 <= hour < 12
            else ("afternoon" if 12 <= hour < 18 else "evening")
        )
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

    from shared.app_config import get_frontend_host

    frontend_host = get_frontend_host()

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
            ext_blocks.append(
                f"[Skill: {sk.get('name')}] {str(sk.get('content') or '')[:1500]}"
            )
        for plg in (ext.get("plugins") or [])[:8]:
            if plg.get("plugin_type") == "prompt_extension" and plg.get("instructions"):
                ext_blocks.append(
                    f"[Plugin: {plg.get('name')}] {str(plg.get('instructions') or '')[:1500]}"
                )
        if ext_blocks:
            prompt = (
                f"{prompt.strip()}\n\n=== SKILLS & PLUGINS ATIVOS PARA TEACHER TATI ===\n"
                + "\n\n".join(ext_blocks)
            )
    except Exception:
        pass

    return prompt.strip()


def build_conversation_context(
    conversation_id: str, max_recent: int = 8
) -> tuple[str, list]:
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
        return "", [
            {"role": m.role, "content": strip_emojis(m.content)} for m in all_msgs
        ]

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
    active_dialog = [
        {"role": m.role, "content": strip_emojis(m.content)} for m in recent_msgs
    ]

    return compressed_memory, active_dialog
