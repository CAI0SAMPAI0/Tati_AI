import json
import logging
import os
import re
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional
from zoneinfo import ZoneInfo

from django.conf import settings
from groq import Groq
from shared.exceptions import DomainHttpError as HttpError

from apps.authentication.models import User
from apps.users.services import StreakService, XPService
from shared.ai_keys import get_groq_keys
from shared.prompt_manager import PromptManager
from .audio import strip_emojis
from ..models import Conversation, Message
from .llm_clients import (
    LLAMA_MODEL_NAME,
    call_gemini_chat,
    call_groq_chat,
    call_meta_llama,
    resolve_provider_order,
)
from .prompts import (
    build_conversation_context,
    get_tati_system_prompt,
    strip_repeated_greeting,
)
from .simulations import (
    _fix_time_greeting,
    _get_level_prompt_rules,
    _get_scenario_details,
)

logger = logging.getLogger(__name__)


class AIService:
    @classmethod
    def generate_reply_sync(
        cls, messages: List[Dict[str, str]], user: Optional[User] = None
    ) -> str:
        """
        Gera resposta síncrona simples (texto direto sem áudio nem persistência),
        usada por serviços analíticos como insights pedagógicos no dashboard.
        """
        sys_prompt = (
            "You are Teacher Tatiana Duarte, an encouraging and expert English teacher."
        )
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

        def _qr_llama():
            try:
                candidate = call_meta_llama(
                    messages_payload, temperature=0.7, max_tokens=400
                )
                if candidate:
                    return strip_emojis(candidate.strip())
            except Exception:
                pass
            return None

        def _qr_groq():
            candidate, _ = call_groq_chat(
                messages_payload,
                temperature=0.7,
                max_tokens=400,
                timeout=10.0,
                record_feature="chat_quick_reply",
            )
            return candidate or None

        def _qr_gemini():
            prompt_full = f"{sys_prompt}\n\nUser: {user_content}"
            candidate, _ = call_gemini_chat(
                prompt_full,
                models=["gemini-1.5-flash"],
                log_failures=False,
            )
            return candidate or None

        step_map = {
            "groq": _qr_groq,
            "gemini": _qr_gemini,
            "llama": _qr_llama,
        }
        for provider_name in resolve_provider_order():
            res = step_map[provider_name]()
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
        from ..leveling import LevelingService

        # Verifica se o usuário digitou o comando /finish
        clean_user_lower = user_text.strip().lower()
        if clean_user_lower in [
            "/finish",
            "/fim",
            "/encerrar",
            "/end",
            "/stop",
        ] or clean_user_lower.startswith("/finish"):
            if LevelingService.is_leveling_conversation(user, conversation_id):
                res = LevelingService.finish_leveling_early(
                    user, conversation_id, accent=accent
                )
                if on_token and isinstance(res, dict) and res.get("reply"):
                    for w in res["reply"].split(" "):
                        on_token(w + " ")
                return res

        if LevelingService.is_leveling_conversation(user, conversation_id):
            res = LevelingService.process_leveling_step(
                user, conversation_id, user_text, accent=accent
            )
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
        if (
            conv
            and str(getattr(conv, "username", "") or "").strip().lower()
            != str(getattr(user, "username", "") or "").strip().lower()
        ):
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
        memory_summary, active_dialog = build_conversation_context(
            conversation_id, max_recent=8
        )
        has_prior_turns = (
            bool(memory_summary)
            or any(m.get("role") == "assistant" for m in active_dialog)
            or len(active_dialog) > 1
        )

        cross_system_memory = ""
        try:
            from apps.chat.services.memory import StudentMemoryService

            cross_system_memory = StudentMemoryService.build_student_memory_dossier(
                user, exclude_conversation_id=conversation_id
            )
        except Exception as mem_err:
            logger.debug(
                f"[StudentMemory] Failed loading cross-system dossier: {mem_err}"
            )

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
            conv = Conversation.objects.filter(id=conversation_id).first()
            if conv and (conv.is_simulation or conv.simulation_id):
                is_simulation = True
                if conv.simulation_id:
                    sim_scenario_details = _get_scenario_details(
                        str(conv.simulation_id)
                    ) or _get_scenario_details(f"cefr_sim_{conv.simulation_id}")
            elif str(conversation_id).startswith("sim_"):
                is_simulation = True
                raw_sim_id = str(conversation_id).replace("sim_", "")
                sim_scenario_details = _get_scenario_details(
                    raw_sim_id
                ) or _get_scenario_details(f"cefr_sim_{raw_sim_id}")
        except Exception as sim_check_err:
            logger.debug(f"[Simulation Check] {sim_check_err}")

        # Contexto de horário de Brasília / local
        period = "morning"
        time_instruction = ""
        try:
            user_tz = "America/Sao_Paulo"
            if user and hasattr(user, "profile") and isinstance(user.profile, dict):
                user_tz = user.profile.get("timezone") or user_tz
            tz = ZoneInfo(user_tz)
            now_local = datetime.now(tz)
            hour = now_local.hour
            period = (
                "morning"
                if 5 <= hour < 12
                else ("afternoon" if 12 <= hour < 18 else "evening")
            )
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
            student_level = (
                difficulty
                or getattr(user, "level", None)
                or sim_scenario_details.get("difficulty")
                or "A2"
            )
            level_rules = _get_level_prompt_rules(student_level)
            scenario_prompt = (
                sim_scenario_details.get("system_prompt")
                or f"You are roleplaying in the scenario: {sim_scenario_details.get('name')}."
            )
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

        def _step_llama():
            try:
                candidate = call_meta_llama(
                    messages_payload, temperature=0.7, max_tokens=500, on_token=on_token
                )
                if candidate:
                    print(
                        f"[AI Model] Resposta gerada via Meta Llama: {LLAMA_MODEL_NAME}"
                    )
                    logger.info(
                        f"[AI Model] Resposta gerada via Meta Llama: {LLAMA_MODEL_NAME}"
                    )
                    return candidate, LLAMA_MODEL_NAME
            except Exception as llama_err:
                logger.warning(f"[AI] Falha inesperada no Meta Llama: {llama_err}")
            return "", ""

        def _step_groq():
            return call_groq_chat(
                messages_payload,
                temperature=0.7,
                max_tokens=500,
                on_token=on_token,
                timeout=15.0,
            )

        def _step_gemini():
            history_lines = []
            for turn in messages_payload[1:]:
                speaker = "Student" if turn.get("role") == "user" else "Teacher Tati"
                history_lines.append(f"{speaker}: {turn.get('content', '')}")
            transcript_block = (
                "\n".join(history_lines)
                if history_lines
                else f"Student: {current_user_turn}"
            )
            prompt_full = f"{sys_prompt}\n\n=== CURRENT CONVERSATION ===\n{transcript_block}\nTeacher Tati:"
            return call_gemini_chat(prompt_full, on_token=on_token)

        step_map = {
            "groq": _step_groq,
            "gemini": _step_gemini,
            "llama": _step_llama,
        }

        for provider_name in resolve_provider_order():
            if reply_text:
                break
            candidate, m_used = step_map[provider_name]()
            if candidate:
                reply_text = candidate
                model_used = m_used

        # Fallback de contingência humanizado (Teacher Tati acolhedora, zero emojis, zero erro)
        if not reply_text:
            model_used = "contingency/humanized"
            print("[AI Model] Resposta gerada via Contingência Humanizada")
            logger.info("[AI Model] Resposta gerada via Contingência Humanizada")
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
                for word in reply_text.split(" "):
                    on_token(word + " ")
                    time.sleep(0.02)

        # Garante remoção total de emojis no texto final, saudação temporal correta e bloqueio de saudação repetida
        reply_text = strip_emojis(reply_text)
        try:
            reply_text = _fix_time_greeting(reply_text, period)
        except Exception:
            pass
        reply_text = strip_repeated_greeting(
            reply_text,
            has_prior_turns=has_prior_turns,
            user_text=clean_user_text,
        )

        # Anexa a tag de documento para persistência perene no histórico do banco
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
            if generated_doc.get("pdf_b64") and len(generated_doc["pdf_b64"]) < 400000:
                doc_dict["pdf_b64"] = generated_doc["pdf_b64"]

            doc_meta_json = json.dumps(doc_dict)
            reply_text = f"{reply_text}\n\n[ATTACHED_DOCUMENT:{doc_meta_json}]"

        # Salva resposta textual da Teacher Tati no banco de dados antes do TTS
        msg = Message.objects.create(
            session_id=conversation_id,
            username=user.username,
            role="assistant",
            content=reply_text,
            audio_b64=None,
        )

        # Atualiza memória persistente cross-chat do aluno de forma leve e não-bloqueante
        try:
            from apps.chat.services.memory import StudentMemoryService

            StudentMemoryService.record_turn_memory(
                user=user,
                conversation_id=conversation_id,
                user_text=clean_user_text,
                assistant_text=reply_text,
            )
        except Exception as mem_save_err:
            logger.debug(f"[StudentMemory] record_turn_memory skipped: {mem_save_err}")

        # Gera áudio via Edge TTS de forma resiliente
        from .audio import AudioService

        clean_tts_reply = re.sub(
            r"\[ATTACHED_DOCUMENT:.*?\]", "", reply_text, flags=re.DOTALL
        ).strip()
        audio_b64 = None
        try:
            audio_b64 = AudioService.text_to_speech(clean_tts_reply, accent=user_accent)
        except Exception as tts_err:
            logger.warning(
                f"[Chat] Falha no TTS (mensagem textual salva com sucesso): {tts_err}"
            )

        if audio_b64:
            msg.audio_b64 = audio_b64
            msg.save(update_fields=["audio_b64"])

        # Atualiza XP e Streak (30 XP para modo voz, 15 XP para chat)
        if origin == "voice":
            XPService.award_xp(user, 30, "Conversação no Modo Voz com a Teacher Tati")
        else:
            XPService.award_xp(user, 15, "Conversação no Chat da Teacher Tati")
        StreakService.record_activity(user)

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
    def generate_conversation_title(
        cls, conversation_id: str, user_text: str, user: Optional[User] = None
    ) -> Optional[str]:
        """
        Gera dinamicamente um título curto e contextual (4 a 8 palavras em inglês pedagógico)
        após a primeira mensagem do usuário, atualizando o banco de dados se o título atual
        for um placeholder ('Nova Conversa com a Teacher Tati', 'Voice Conversation', etc.)
        ou truncamento inicial. Preserva títulos de simulações, nivelamento e títulos customizados.
        """
        try:
            conv = (
                Conversation.objects.filter(id=conversation_id)
                .only("id", "username", "title", "is_simulation")
                .first()
            )
            if not conv or conv.is_simulation:
                return None
            if (
                user is not None
                and conv.username != user.username
                and not getattr(user, "is_teacher", False)
            ):
                return None

            current_title = (conv.title or "").strip()
            if current_title.startswith("CEFR Leveling") or current_title.startswith(
                "Simulation:"
            ):
                return None

            placeholder_titles = {
                "",
                "Nova Conversa com a Teacher Tati",
                "Conversa com a Teacher Tati",
                "Voice Conversation",
                "Vocal Message...",
                "Taty's Hub",
            }

            is_placeholder = current_title in placeholder_titles or (
                current_title.endswith("...") and len(current_title) <= 25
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

                groq_model = getattr(
                    settings,
                    "GROQ_MODEL",
                    os.getenv("GROQ_MODEL", "openai/gpt-oss-120b"),
                )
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
                        cand = re.sub(r'["\'`\.\?!]', "", cand).strip()
                        words = cand.split()
                        if 3 <= len(words) <= 10:
                            generated_title = " ".join(words)
                            break
                    except Exception as g_err:
                        logger.warning(
                            f"[Chat Title] Falha na chamada do Groq: {g_err}"
                        )

            # Fallback inteligente com as primeiras palavras significativas da mensagem
            if not generated_title:
                clean_words = [
                    w for w in re.findall(r"[A-Za-z0-9']+", user_text) if len(w) > 1
                ]
                if clean_words:
                    stopwords = {
                        "hi",
                        "hello",
                        "hey",
                        "the",
                        "a",
                        "an",
                        "is",
                        "am",
                        "are",
                        "i",
                        "my",
                        "me",
                        "to",
                        "for",
                        "in",
                        "on",
                    }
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
                Conversation.objects.filter(id=conversation_id).update(
                    title=generated_title
                )
                logger.info(
                    f"[Chat Title] Título gerado com sucesso para conversa {conversation_id}: '{generated_title}'"
                )
                return generated_title
        except Exception as err:
            logger.error(
                f"[Chat Title] Erro ao gerar título de conversa: {err}", exc_info=True
            )
        return None
