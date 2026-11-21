import os
import hashlib
import hmac
import logging
import secrets
import uuid
from datetime import datetime, timezone
from typing import Literal, Optional
from zoneinfo import ZoneInfo
from dotenv import load_dotenv

from django.conf import settings
from django.core.cache import cache
from ninja.errors import HttpError

from apps.authentication.models import User
from apps.notifications.services import BrevoEmailService, WahaWhatsAppService

logger = logging.getLogger(__name__)

load_dotenv()

EMAIL_FEEDBACK = os.getenv("EMAIL_FEEDBACK")

OTP_TTL_SECONDS = 300
CHALLENGE_TTL_SECONDS = 600
RESEND_COOLDOWN_SECONDS = 60
MAX_VERIFY_ATTEMPTS = 5
MAX_REQUESTS_PER_WINDOW = 5
RATE_LIMIT_WINDOW_SECONDS = 900

ChannelType = Literal["email", "whatsapp"]


def get_client_ip(request) -> str:
    x_forwarded_for = request.META.get("HTTP_X_FORWARDED_FOR")
    if x_forwarded_for:
        return x_forwarded_for.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR", "Não identificado")



def _hash_otp(purpose: str, challenge_id: str, code: str) -> str:
    secret = str(getattr(settings, "SECRET_KEY", "tati-otp-secret")).encode("utf-8")
    msg = f"{purpose}:{challenge_id}:{code.strip()}".encode("utf-8")
    return hmac.new(secret, msg, hashlib.sha256).hexdigest()


def mask_email(email: Optional[str]) -> str:
    if not email or '@' not in email:
        return ''
    local, domain = email.split('@', 1)

    if len(local) <= 2:
        masked_local = local[0] + "***"
    else:
        masked_local = f"{local[:2]}{'*' * min(5, len(local) - 2)}"
    return f"{masked_local}@{domain}"


def mask_phone(phone: Optional[str]) -> str:
    digits = "".join(c for c in str(phone or "") if c.isdigit())
    if len(digits) < 4:
        return ""
    return f"(**) *****-{digits[-4:]}"


def normalize_br_phone(raw_phone: str) -> str:
    digits = "".join(c for c in str(raw_phone or "") if c.isdigit())
    if len(digits) in (10, 11) and not digits.startswith("55"):
        digits = f"55{digits}"
    if len(digits) < 12 or len(digits) > 15:
        raise HttpError(400, "Invalid WhatsApp number. Include area code + number (e.g. 11999998888).")
    return digits


def _enforce_rate_limit(scope: str, key: str) -> None:
    rl_key = f"auth:otp:rl:{scope}:{hashlib.sha256(key.encode()).hexdigest()[:16]}"
    try:
        current = cache.get(rl_key) or 0
        if int(current) >= MAX_REQUESTS_PER_WINDOW:
            raise HttpError(429, "Muitas solicitações de código. Aguarde alguns minutos e tente novamente.")
        cache.set(rl_key, int(current) + 1, timeout=RATE_LIMIT_WINDOW_SECONDS)
    except HttpError:
        raise
    except Exception:
        pass


def _enforce_cooldown(cooldown_key: str) -> None:
    if cache.get(cooldown_key):
        raise HttpError(429, "Aguarde 60 segundos antes de solicitar um novo código.")
    cache.set(cooldown_key, 1, timeout=RESEND_COOLDOWN_SECONDS)


def _send_otp_via_channel(
    user: User,
    channel: ChannelType,
    code: str,
    destination: str,
    ip_address: str = "Não identificado",
    accessed_at: Optional[str] = None,
) -> None:
    if not accessed_at:
        accessed_at = datetime.now(ZoneInfo("America/Sao_Paulo")).strftime("%d/%m/%Y %H:%M:%S GMT-03:00")

    if channel == "email":
        target_email = (EMAIL_FEEDBACK or destination) if getattr(settings, "DEBUG", False) else destination
        subject = "Seu código de verificação - Teacher Tati"
        html = f"""
        <div style="font-family: Arial, sans-serif; max-width: 480px; margin: 0 auto; padding: 24px; border: 1px solid #e5e7eb; border-radius: 16px; background-color: #ffffff; color: #111827;">
          <h2 style="color: #6366f1; margin-top: 0;">Código de Verificação (2FA)</h2>
          <p style="margin: 0 0 12px 0;">Olá, <strong>{user.name or user.username}</strong>!</p>
          <p style="margin: 0 0 16px 0;">Use o código de 6 dígitos abaixo para confirmar seu acesso:</p>

          <div style="font-size: 32px; font-weight: 800; letter-spacing: 8px; padding-left: 24px; text-align: center; padding-top: 16px; padding-bottom: 16px; padding-right: 16px; background: #f3f4f6; border-radius: 12px; color: #111827; margin: 20px 0;">
            {code}
          </div>

          <p style="font-size: 13px; color: #6b7280; margin: 0;">
            Este código expira em <strong>5 minutos</strong>.
          </p>

          <!-- Caixa de alerta vermelha -->
          <div style="background: #fef2f2; border: 1px solid #fecaca; border-radius: 14px; padding: 16px; margin-top: 22px;">
            <p style="margin: 0; font-size: 13px; line-height: 1.5; color: #991b1b;">
              <strong>Não foi você?</strong> Alguém sabe a sua senha. Não informe o código, troque a senha imediatamente e avise o nosso suporte.
            </p>
          </div>

          <!-- Bloco de IP e Data/Hora -->
          <div style="border-top: 1px solid #e5e7eb; margin-top: 22px; padding-top: 16px; font-size: 13px; line-height: 1.6; color: #4b5563;">
            <p style="margin: 0;"><strong>IP do acesso:</strong> {ip_address}</p>
            <p style="margin: 0;"><strong>Data/hora:</strong> {accessed_at}</p>
          </div>

          <!-- Rodapé -->
          <div style="border-top: 1px solid #e5e7eb; margin-top: 16px; padding-top: 16px; font-size: 12px; color: #6b7280;">
            <p style="margin: 0;">Se você não solicitou este código, ignore este e-mail ou entre em contato com o suporte.</p>
          </div>
        </div>
        """
        ok = BrevoEmailService.send_email(
            to_email=target_email,
            subject=subject,
            html_content=html,
            recipient_name=user.name or user.username,
        )
        if not ok:
            raise HttpError(502, "Não foi possível enviar o código por e-mail no momento.")

    elif channel == "whatsapp":
        text = (
            f"*Teacher Tati — Código de Verificação*\n\n"
            f"Seu código de acesso é: *{code}*\n\n"
            f"IP: {ip_address}\n"
            f"Data/hora: {accessed_at}\n\n"
            f"Válido por 5 minutos. Se não foi você, troque sua senha imediatamente."
        )
        ok = WahaWhatsAppService.send_message(
            phone_number=destination,
            message=text,
            recipient_user=user,
        )
        if not ok:
            raise HttpError(
                502,
                "Não foi possível enviar o código via WhatsApp no momento. Tente por e-mail.",
            )
    else:
        raise HttpError(400, "Canal inválido. Escolha 'email' ou 'whatsapp'.")


class TwoFactorService:
    @staticmethod
    def get_config(user: User) -> dict:
        """Pega as configurações definidas pelo usuário para caso queira o 2FA ou NÃO
        """
        prof = user.profile if isinstance(user.profile, dict) else {}
        cfg = prof.get("two_factor") if isinstance(prof.get("two_factor"), dict) else {}
        phone = WahaWhatsAppService.extract_student_phone(user) or ""
        return {
            "enabled": bool(cfg.get("enabled", False)),
            "channel": cfg.get("channel", "email"),
            "email": user.email or "",
            "has_email": bool(user.email),
            "masked_email": mask_email(user.email),
            "whatsapp_number": phone,
            "has_whatsapp": bool(phone),
            "masked_whatsapp": mask_phone(phone),
            "whatsapp_verified": bool(cfg.get("whatsapp_verified", False)),
        }
    
    @classmethod
    def create_login_challenge(cls, user: User) -> dict:
        cfg = cls.get_config(user)
        challenge_token = secrets.token_urlsafe(32)
        cache.set(
            f"auth:2fa:login_challenge:{challenge_token}",
            {
                "username": user.username,
                "preferred_channel": cfg["channel"],
            },
            timeout=CHALLENGE_TTL_SECONDS,
        )
        return {
            "requires_2fa": True,
            "challenge_token": challenge_token,
            "preferred_channel": cfg["channel"],
            "has_email": cfg["has_email"],
            "masked_email": cfg["masked_email"],
            "has_whatsapp": cfg["has_whatsapp"],
            "masked_whatsapp": cfg["masked_whatsapp"],
        }
    
    @classmethod
    def send_login_code(
        cls,
        challenge_token: str,
        channel: ChannelType,
        client_ip: str = "",
    ) -> dict:
        chal = cache.get(f"auth:2fa:login_challenge:{challenge_token}")

        if not chal or not chal.get("username"):
            raise HttpError(401, "Sessão de verificação expirada. Faça login novamente.")
        
        user = User.objects.filter(username=chal["username"]).first()
        if not user:
            raise HttpError(401, "Usuário não encontrado.")

        _enforce_rate_limit("ip", client_ip or "unknown")
        _enforce_rate_limit("user", user.username)
        _enforce_cooldown(f"auth:otp:cd:login:{user.username}")

        if channel == "email":
            destination = (user.email or "").strip()
            if not destination:
                raise HttpError(400, "Esta conta não possui e-mail cadastrado.")
            masked = mask_email(destination)
        else:
            destination = WahaWhatsAppService.extract_student_phone(user) or ""
            if not destination:
                raise HttpError(
                    400,
                    "Nenhum WhatsApp cadastrado nesta conta. Selecione E-mail para continuar.",
                )
            masked = mask_phone(destination)
        
        code = f"{secrets.randbelow(1_000_000):06d}"
        otp_id = uuid.uuid4().hex
        cache.set(
            f"auth:2fa:otp:{otp_id}",
            {
                "purpose": "login_2fa",
                "username": user.username,
                "challenge_token": challenge_token,
                "channel": channel,
                "code_hash": _hash_otp("login_2fa", otp_id, code),
                "attempts": 0,
            },
            timeout=OTP_TTL_SECONDS,
        )

        _send_otp_via_channel(
            user,
            channel,
            code,
            destination,
            ip_address=client_ip or "Não identificado",
        )
        return {
            "ok": True,
            "otp_id": otp_id,
            "channel": channel,
            "masked_destination": masked,
            "expires_in": OTP_TTL_SECONDS,
            "cooldown_seconds": RESEND_COOLDOWN_SECONDS,
        }
        
    @classmethod
    def verify_login_code(cls, otp_id: str, code: str) -> User:
        key = f"auth:2fa:otp:{otp_id}"
        entry = cache.get(key)
        if not entry or entry.get("purpose") != "login_2fa":
            raise HttpError(400, "Código expirado ou inválido. Solicite um novo código.")

        attempts = int(entry.get("attempts", 0))
        if attempts >= MAX_VERIFY_ATTEMPTS:
            cache.delete(key)
            raise HttpError(429, "Limite de tentativas excedido. Solicite um novo código.")

        expected = entry["code_hash"]
        provided = _hash_otp("login_2fa", otp_id, code)
        if not hmac.compare_digest(expected, provided):
            entry["attempts"] = attempts + 1
            if entry["attempts"] >= MAX_VERIFY_ATTEMPTS:
                cache.delete(key)
                raise HttpError(429, "Código incorreto. Limite de tentativas atingido; solicite outro código.")
            cache.set(key, entry, timeout=OTP_TTL_SECONDS)
            remaining = MAX_VERIFY_ATTEMPTS - entry["attempts"]
            raise HttpError(400, f"Código incorreto. Você ainda tem {remaining} tentativa(s).")

        # Uso único: consome código e desafio
        cache.delete(key)
        if entry.get("challenge_token"):
            cache.delete(f"auth:2fa:login_challenge:{entry['challenge_token']}")

        user = User.objects.filter(username=entry["username"]).first()
        if not user:
            raise HttpError(401, "Usuário não encontrado.")
        return user
    
    # Configuração no perfil (ativação / desativação)

    @classmethod
    def send_setup_code(
        cls,
        user: User,
        channel: ChannelType,
        whatsapp_number: Optional[str] = None,
        preferred_channel: str = "email",
        client_ip: str = "",
    ) -> dict:
        _enforce_rate_limit("ip", client_ip or "unknown")
        _enforce_rate_limit("setup", user.username)
        _enforce_cooldown(f"auth:otp:cd:setup:{user.username}")

        existing_phone = WahaWhatsAppService.extract_student_phone(user) or ""
        clean_phone = ""
        if channel == "email":
            destination = (user.email or "").strip()
            if not destination:
                raise HttpError(400, "Add an email to your profile before enabling email 2FA.")
            if preferred_channel == "whatsapp" and not existing_phone and not whatsapp_number:
                raise HttpError(
                    400,
                    "Add and verify a WhatsApp number before setting WhatsApp as your default 2FA channel.",
                )
            if whatsapp_number:
                clean_phone = normalize_br_phone(whatsapp_number)
            masked = mask_email(destination)
        else:
            raw = whatsapp_number or existing_phone
            if not raw:
                raise HttpError(400, "Enter your WhatsApp number with area code to receive the verification code.")
            clean_phone = normalize_br_phone(raw)
            destination = clean_phone
            masked = mask_phone(clean_phone)

        code = f"{secrets.randbelow(1_000_000):06d}"
        otp_id = uuid.uuid4().hex
        cache.set(
            f"auth:2fa:setup:{otp_id}",
            {
                "purpose": "setup_2fa",
                "username": user.username,
                "channel": channel,
                "preferred_channel": preferred_channel if preferred_channel in ("email", "whatsapp", "ask") else channel,
                "whatsapp_number": clean_phone,
                "code_hash": _hash_otp("setup_2fa", otp_id, code),
                "attempts": 0,
            },
            timeout=OTP_TTL_SECONDS,
        )

        _send_otp_via_channel(
            user,
            channel,
            code,
            destination,
            ip_address=client_ip or "Não identificado",
        )
        return {
            "ok": True,
            "otp_id": otp_id,
            "channel": channel,
            "masked_destination": masked,
            "expires_in": OTP_TTL_SECONDS,
            "cooldown_seconds": RESEND_COOLDOWN_SECONDS,
        }
    
    @classmethod
    def confirm_setup_code(cls, user: User, otp_id: str, code: str) -> dict:
        key = f"auth:2fa:setup:{otp_id}"
        entry = cache.get(key)
        if not entry or entry.get("username") != user.username:
            raise HttpError(400, "Código expirado ou inválido. Solicite novamente.")

        attempts = int(entry.get("attempts", 0))
        if attempts >= MAX_VERIFY_ATTEMPTS:
            cache.delete(key)
            raise HttpError(429, "Limite de tentativas atingido. Solicite um novo código.")

        if not hmac.compare_digest(entry["code_hash"], _hash_otp("setup_2fa", otp_id, code)):
            entry["attempts"] = attempts + 1
            cache.set(key, entry, timeout=OTP_TTL_SECONDS)
            raise HttpError(400, "Código de 6 dígitos incorreto.")

        cache.delete(key)
        prof = dict(user.profile) if isinstance(user.profile, dict) else {}
        update_fields = ["profile"]

        if entry.get("whatsapp_number"):
            prof["whatsapp_number"] = entry["whatsapp_number"]
            user.phone = entry["whatsapp_number"]
            update_fields.append("phone")

        prof["two_factor"] = {
            "enabled": True,
            "channel": entry["preferred_channel"],
            "whatsapp_verified": bool(entry.get("whatsapp_number") or WahaWhatsAppService.extract_student_phone(user)),
            "enabled_at": datetime.now(timezone.utc).isoformat(),
        }
        user.profile = prof
        user.save(update_fields=update_fields)
        return cls.get_config(user)

    @classmethod
    def disable_2fa(cls, user: User, current_password: str) -> dict:
        from apps.authentication.security import verify_password

        # Recarrega senha caso o AuthBearer tenha usado .defer("password")
        fresh_user = User.objects.filter(username=user.username).only("username", "password", "profile").first()
        if not fresh_user or not verify_password(current_password, fresh_user.password):
            raise HttpError(400, "Senha atual incorreta.")

        prof = dict(fresh_user.profile) if isinstance(fresh_user.profile, dict) else {}
        tf = dict(prof.get("two_factor") or {})
        tf["enabled"] = False
        prof["two_factor"] = tf
        fresh_user.profile = prof
        fresh_user.save(update_fields=["profile"])
        return cls.get_config(fresh_user)