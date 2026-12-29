import logging
import os
from typing import Any, Optional

from apps.notifications.services.waha_client import WahaHttpClient, WahaService

logger = logging.getLogger(__name__)

WAHA_API_URL = os.getenv("WAHA_API_URL", "")
WAHA_API_KEY = os.getenv("WAHA_API_KEY", "")


class WahaWhatsAppService:
    """Envio de mensagens WhatsApp via cliente HTTP base unificado do WAHA."""

    @staticmethod
    def extract_student_phone(user: Any) -> Optional[str]:
        """
        Extrai e sanitiza o número de WhatsApp do usuário a partir do model ou do JSON de perfil.
        Garante que números brasileiros possuam o DDI 55.
        """
        if not user:
            return None
        prof = getattr(user, "profile", None)
        if not isinstance(prof, dict):
            prof = {}
        phone = (
            prof.get("whatsapp_number")
            or getattr(user, "phone", None)
            or getattr(user, "whatsapp_number", None)
            or prof.get("phone")
        )
        if not phone:
            return None
        clean = "".join(c for c in str(phone) if c.isdigit())
        if len(clean) in (10, 11) and not clean.startswith("55"):
            clean = f"55{clean}"
        return clean if clean else None

    @staticmethod
    def is_whatsapp_allowed(user: Any) -> bool:
        """
        Verifica se o aluno permite o recebimento de notificações no WhatsApp.
        Respeita também desativação global e corte de 30 dias de inatividade.
        """
        from .eligibility import can_receive_system_notification

        return can_receive_system_notification(
            user, channel="whatsapp", category="general"
        )

    @staticmethod
    def send_message(
        phone_number: str,
        message: str,
        sender_user: Optional[Any] = None,
        recipient_user: Optional[Any] = None,
        session: Optional[str] = None,
        media_base64: str = "",
        media_url: str = "",
        media_mimetype: str = "image/png",
        media_filename: str = "atividade.png",
    ) -> bool:
        """
        Envia mensagem (texto ou imagem+legenda) via WhatsApp usando Evolution API v2 (prioritário)
        ou fallback WAHA. Suporta números individuais e grupos (`@g.us`).
        """
        from .evolution_client import EvolutionClient

        if EvolutionClient.is_configured():
            target_instance = (
                session
                or os.getenv("EVOLUTION_DEFAULT_INSTANCE")
                or os.getenv("WAHA_SESSION", "professor")
            )
            if media_base64 or media_url:
                ok, _ = EvolutionClient.send_media(
                    target_instance,
                    phone_number,
                    media_base64=media_base64,
                    media_url=media_url,
                    caption=message,
                    mimetype=media_mimetype,
                    filename=media_filename,
                )
                return ok
            ok, _ = EvolutionClient.send_text(target_instance, phone_number, message)
            return ok

        api_url = WahaHttpClient.get_api_url(default="")
        if not api_url:
            logger.warning(
                f"[WAHA] WAHA_API_URL não configurada no ambiente. Mensagem para {phone_number}: {message}"
            )
            return False

        if session:
            target_session = session
        else:
            preferred = os.getenv("WAHA_SESSION", "professor")
            target_session = WahaService.get_active_session_name(preferred)

        clean_number = "".join(c for c in phone_number if c.isdigit())
        if not clean_number:
            logger.warning(f"[WAHA] Número inválido: '{phone_number}'")
            return False

        if len(clean_number) in (10, 11) and not clean_number.startswith("55"):
            clean_number = f"55{clean_number}"

        chat_id = (
            f"{clean_number}@c.us"
            if not clean_number.endswith("@c.us")
            else clean_number
        )

        url = WahaHttpClient.build_url("/api/sendText", default="")
        headers = WahaHttpClient.get_headers(content_type="application/json")
        payload = {
            "session": target_session,
            "chatId": chat_id,
            "text": message,
        }

        try:
            with WahaHttpClient.client(timeout=15.0) as client:
                res = client.post(url, headers=headers, json=payload)
                if res.status_code in (200, 201):
                    logger.info(
                        f"[WAHA] WhatsApp enviado com sucesso para {clean_number} (Sessão: {target_session})"
                    )
                    return True
                logger.warning(
                    f"[WAHA] Falha ao enviar para {clean_number} (Sessão: {target_session}, Status: {res.status_code}): {res.text}"
                )
                return False
        except Exception as e:
            logger.error(f"[WAHA] Erro de comunicação com o WhatsApp ({api_url}): {e}")
            return False
