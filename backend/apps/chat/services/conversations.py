import logging
import uuid
from datetime import datetime, timezone
from typing import List, Optional

from groq import Groq
from shared.exceptions import DomainHttpError as HttpError

from apps.authentication.models import User
from shared.ai_keys import get_groq_keys
from shared.prompt_manager import PromptManager
from ..models import Conversation, Message

logger = logging.getLogger(__name__)


class ConversationService:
    @staticmethod
    def list_conversations(user: User) -> List[dict]:
        from shared.cache import sync_cache_get, sync_cache_set

        uname = str(getattr(user, "username", "") or "").strip().lower()
        cache_key = f"user_conversations_{uname}" if uname else ""
        if cache_key:
            cached = sync_cache_get(cache_key)
            if isinstance(cached, list):
                return cached

        convs = (
            Conversation.objects.filter(username=user.username)
            .order_by("-updated_at")
            .only("id", "title", "model", "is_simulation", "created_at", "updated_at")[
                :50
            ]
        )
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
    def create_conversation(user: User, data: dict) -> dict:
        from shared.cache import invalidate_user_conversations_cache

        now_str = datetime.now(timezone.utc).isoformat()
        new_id = str(uuid.uuid4())
        sim_uuid = None
        simulation_id = data.get("simulation_id")
        if simulation_id:
            try:
                sim_uuid = uuid.UUID(str(simulation_id).replace("cefr_sim_", ""))
            except Exception:
                sim_uuid = None
        conv = Conversation.objects.create(
            id=new_id,
            username=user.username,
            title=data.get("title") or "Nova Conversa com a Teacher Tati",
            model=data.get("model") or "groq/openai/gpt-oss-20b",
            is_simulation=bool(data.get("is_simulation", False)),
            simulation_id=sim_uuid,
            created_at=now_str,
            updated_at=now_str,
        )
        invalidate_user_conversations_cache(user.username)
        return {
            "id": conv.id,
            "title": conv.title,
            "model": conv.model,
            "is_simulation": bool(conv.is_simulation),
            "created_at": conv.created_at,
            "updated_at": conv.updated_at,
        }

    @staticmethod
    def _is_conv_owner(conv: Conversation, user: User) -> bool:
        conv_owner = str(getattr(conv, "username", "") or "").strip().lower()
        req_owner = str(getattr(user, "username", "") or "").strip().lower()
        return bool(conv_owner and req_owner and conv_owner == req_owner)

    @staticmethod
    def get_messages(user: User, conversation_id: str) -> List[dict]:
        conv = Conversation.objects.filter(id=conversation_id).first()
        if not conv:
            raise HttpError(404, "Conversa não encontrada.")
        if not ConversationService._is_conv_owner(conv, user):
            raise HttpError(403, "Acesso não autorizado a esta conversa.")

        msgs = Message.objects.filter(session_id=conversation_id).order_by("created_at")
        return [
            {
                "id": str(m.id),
                "session_id": m.session_id,
                "role": m.role,
                "content": m.content,
                "audio_b64": m.audio_b64,
                "created_at": m.created_at.isoformat() if m.created_at else None,
            }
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
        from .ai_reply import AIService

        conv = Conversation.objects.filter(id=conversation_id).first()
        if not conv:
            raise HttpError(404, "Conversa não encontrada.")
        if not ConversationService._is_conv_owner(conv, user):
            raise HttpError(403, "Acesso não autorizado a esta conversa.")

        try:
            msg_uuid = uuid.UUID(str(message_id))
            msg = Message.objects.filter(
                session_id=conversation_id, id=msg_uuid
            ).first()
        except Exception:
            msg = None

        if not msg:
            raise HttpError(404, "Mensagem não encontrada.")

        if msg.role != "user":
            raise HttpError(
                400, "Apenas mensagens enviadas pelo aluno podem ser editadas."
            )

        if (
            str(getattr(msg, "username", "") or "").strip().lower()
            != str(getattr(user, "username", "") or "").strip().lower()
        ):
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
            Conversation.objects.filter(username=user.username).values_list(
                "id", flat=True
            )
        )
        if user_conv_ids:
            Message.objects.filter(session_id__in=user_conv_ids).delete()
            Conversation.objects.filter(id__in=user_conv_ids).delete()
        invalidate_user_conversations_cache(user.username)
        return {
            "ok": True,
            "message": "Todas as conversas foram removidas com sucesso.",
        }

    @staticmethod
    def delete_conversation(user: User, conversation_id: str) -> dict:
        from shared.cache import invalidate_user_conversations_cache

        conv = Conversation.objects.filter(id=conversation_id).first()
        if not conv:
            raise HttpError(404, "Conversa não encontrada.")
        if not ConversationService._is_conv_owner(conv, user):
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
        if not ConversationService._is_conv_owner(conv, user):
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
