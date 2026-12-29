import logging
from datetime import datetime, timezone, timedelta
from django.utils import timezone as django_timezone
from django.contrib.auth import get_user_model
from django.conf import settings
from shared.exceptions import DomainHttpError as HttpError
from google.oauth2 import id_token
from google.auth.transport import requests as google_requests

from ..models import UserRole, CEFRLevel
from ..security import (
    create_access_token,
    create_refresh_token,
    decode_token,
    verify_password,
    hash_password,
)

User = get_user_model()
logger = logging.getLogger(__name__)


def normalize_frontend_origin(origin: str | None) -> str | None:
    """
    Valida e normaliza uma origem de frontend para o formato scheme://host[:port].
    Previne Open Redirect / phishing em links de OAuth e redefinição de senha.
    """
    if not origin or not isinstance(origin, str):
        return None
    try:
        import os
        import re
        from urllib.parse import urlparse

        parsed = urlparse(origin.strip())
        if parsed.scheme not in ("http", "https"):
            return None

        hostname = (parsed.hostname or "").lower()
        if not hostname:
            return None

        port_suffix = f":{parsed.port}" if parsed.port else ""
        canonical_origin = f"{parsed.scheme}://{hostname}{port_suffix}"

        # 1. Desenvolvimento local sempre aceito
        if hostname in ("localhost", "127.0.0.1"):
            return canonical_origin

        # 1b. Túnel temporário de desenvolvimento (Cloudflare Quick Tunnel) apenas quando DEBUG=True
        if (
            getattr(settings, "DEBUG", False)
            and parsed.scheme == "https"
            and hostname.endswith(".trycloudflare.com")
        ):
            return canonical_origin

        # 2-4. Origens configuradas centralizadamente via settings/env (sem hardcode)
        from shared.app_config import get_allowed_frontend_origins

        if canonical_origin in get_allowed_frontend_origins():
            return canonical_origin

        # 5. Domínios providos dinamicamente pela hospedagem (Railway / Vercel)
        railway_domain = (
            (
                os.getenv("RAILWAY_PUBLIC_DOMAIN")
                or os.getenv("RAILWAY_STATIC_URL")
                or ""
            )
            .strip()
            .lower()
        )
        if railway_domain and (
            hostname == railway_domain
            or canonical_origin == f"https://{railway_domain}"
        ):
            return canonical_origin

        vercel_url = (os.getenv("VERCEL_URL") or "").strip().lower()
        if vercel_url and (
            hostname == vercel_url or canonical_origin == f"https://{vercel_url}"
        ):
            return canonical_origin

        # 6. Regexes de CORS permitidas definidas centralizadamente no settings
        origin_regexes = getattr(settings, "CORS_ALLOWED_ORIGIN_REGEXES", [])
        for pattern in origin_regexes:
            if re.match(pattern, canonical_origin):
                return canonical_origin

        return None
    except Exception:
        return None


def is_allowed_frontend_origin(origin: str | None) -> bool:
    return normalize_frontend_origin(origin) is not None


class AuthService:
    @staticmethod
    def _build_user_out(user: User) -> dict:
        raw_prof = user.profile if isinstance(user.profile, dict) else {}
        # Remove chaves internas pesadas ou sensíveis do bootstrap /profile
        prof = {
            k: v
            for k, v in raw_prof.items()
            if k
            not in (
                "leveling_history",
                "active_leveling",
                "staff_integrations",
                "ai_memory",
                "reset_token",
                "reset_token_expires",
            )
        }
        phone_val = getattr(user, "phone", None) or prof.get("whatsapp_number") or ""
        if phone_val:
            prof["whatsapp_number"] = phone_val
        allow_wa = prof.get("allow_whatsapp_notifications", False)
        resp_email = prof.get("responsible_email", "")
        tf_cfg = (
            prof.get("two_factor") if isinstance(prof.get("two_factor"), dict) else {}
        )
        focus = (
            prof.get("focus") or getattr(user, "focus", None) or "General Conversation"
        )
        occupation = prof.get("occupation") or getattr(user, "occupation", None) or ""
        preferred_accent = prof.get("preferred_accent") or prof.get("accent") or "en-US"
        return {
            "id": str(user.username),
            "username": user.username,
            "email": user.email or "",
            "name": user.name or user.username,
            "nickname": getattr(user, "nickname", "") or user.name or user.username,
            "role": user.role or "student",
            "level": user.level or "A1",
            "avatar_url": user.avatar_url,
            "native_language": user.native_language,
            "timezone": user.timezone,
            "focus": focus,
            "occupation": occupation,
            "phone": phone_val or None,
            "whatsapp_number": phone_val or None,
            "allow_whatsapp_notifications": bool(allow_wa),
            "responsible_email": resp_email or None,
            "profile": prof,
            "streak_count": user.streak_count,
            "total_xp": user.total_xp,
            "is_special_access": user.is_special_access,
            "is_hub_only": user.is_hub_only,
            "preferred_accent": preferred_accent,
            "two_factor_enabled": bool(tf_cfg.get("enabled", False)),
            "two_factor_channel": tf_cfg.get("channel", "email"),
        }

    @classmethod
    def build_token_response(cls, user: User) -> dict:
        prof = user.profile if isinstance(user.profile, dict) else {}
        token_version = int(prof.get("token_version") or 0)
        token_payload = {
            "sub": user.username,
            "role": user.role,
            "level": user.level,
            "user_id": str(user.id),
            "tv": token_version,
        }
        access_token = create_access_token(token_payload)
        refresh_token = create_refresh_token(
            {"sub": user.username, "tv": token_version}
        )

        return {
            "access_token": access_token,
            "token_type": "bearer",
            "refresh_token": refresh_token,
            "user": cls._build_user_out(user),
        }

    @classmethod
    def authenticate_user(cls, login_data: dict) -> dict:
        identifier = (
            login_data.get("username")
            or login_data.get("email")
            or login_data.get("identifier")
            or ""
        ).strip()
        password = login_data.get("password") or ""

        if not identifier or not password:
            raise HttpError(422, "Identificador e senha são obrigatórios.")

        logger.debug(f"[Auth] Tentativa de login para identifier='{identifier}'")

        # Busca por username ou email (case-insensitive)
        user = (
            User.objects.filter(username__iexact=identifier).first()
            or User.objects.filter(email__iexact=identifier).first()
        )

        if not user:
            logger.info(f"[Auth] Usuário não encontrado: {identifier}")
            raise HttpError(401, "Usuário ou senha incorretos.")

        # Valida senha principal ou senha temporária
        password_ok = verify_password(password, user.password)
        temp_ok = user.temp_password and verify_password(password, user.temp_password)

        if not password_ok and not temp_ok:
            logger.info(f"[Auth] Senha inválida para: {user.username}")
            is_google_only = user.password == "google_authenticated" or (
                bool(user.password) and not user.has_usable_password()
            )
            if is_google_only:
                raise HttpError(
                    401,
                    "Esta conta utiliza login com Google. Entre com o botão Google ou redefina uma senha.",
                )
            raise HttpError(401, "Usuário ou senha incorretos.")

        now = django_timezone.now()
        prof = user.profile if isinstance(user.profile, dict) else {}
        prof["last_active"] = now.isoformat()
        user.profile = prof
        user.updated_at = now
        try:
            user.save(update_fields=["updated_at", "profile"])
        except Exception:
            pass

        if temp_ok:
            user.temp_password = None
            user.save(update_fields=["temp_password"])

        # Se o usuário ativou 2FA no perfil, exige código de 6 dígitos antes de emitir o JWT
        from .otp import TwoFactorService

        tf_cfg = TwoFactorService.get_config(user)
        if tf_cfg["enabled"]:
            return TwoFactorService.create_login_challenge(user)

        return cls.build_token_response(user)

    @classmethod
    def process_forgot_password(
        cls, identifier: str, base_url: str | None = None
    ) -> dict:
        import os
        import secrets
        from datetime import datetime, timedelta, timezone

        identifier = (identifier or "").strip().lower()
        user = (
            User.objects.filter(email__iexact=identifier).first()
            or User.objects.filter(username__iexact=identifier).first()
        )
        if not user:
            return {
                "ok": True,
                "message": "Se o e-mail existir, você receberá instruções de redefinição.",
            }

        reset_token = secrets.token_urlsafe(32)
        expires_at = (datetime.now(timezone.utc) + timedelta(minutes=30)).isoformat()

        prof = user.profile if isinstance(user.profile, dict) else {}
        prof["reset_token"] = reset_token
        prof["reset_token_expires"] = expires_at
        user.profile = prof
        if hasattr(user, "reset_token"):
            user.reset_token = reset_token
        if hasattr(user, "reset_token_expires"):
            user.reset_token_expires = expires_at
        update_fields = ["profile"]
        if hasattr(user, "reset_token") and hasattr(user, "reset_token_expires"):
            update_fields.extend(["reset_token", "reset_token_expires"])
        user.save(update_fields=update_fields)

        from zoneinfo import ZoneInfo
        from apps.notifications.services import BrevoEmailService

        from shared.app_config import get_frontend_url

        safe_base_url = normalize_frontend_origin(base_url)
        site_url = (
            safe_base_url
            or get_frontend_url()
            or os.getenv("NEXT_PUBLIC_APP_URL", "").strip().rstrip("/")
        )
        if not site_url:
            raise HttpError(500, "FRONTEND_URL não configurada no servidor.")
        reset_link = f"{site_url.rstrip('/')}/reset-password?token={reset_token}"
        requested_at = datetime.now(ZoneInfo("America/Sao_Paulo")).strftime(
            "%d/%m/%Y %H:%M:%S GMT-03:00"
        )

        link_box = (
            f'<div style="background: #f3f4f6; border-radius: 12px; padding: 14px 16px; '
            f'font-size: 12.5px; color: #4b5563; word-break: break-all;">'
            f'<div style="font-size: 11px; font-weight: 700; text-transform: uppercase; '
            f'letter-spacing: 0.05em; color: #6b7280; margin-bottom: 6px;">Link direto</div>'
            f'<a href="{reset_link}" style="color: #6366f1; text-decoration: none;">{reset_link}</a>'
            f"</div>"
            f'<p style="font-size: 13px; color: #6b7280; margin: 12px 0 0 0;">'
            f"Este link expira em <strong>30 minutos</strong>.</p>"
        )

        html_content = BrevoEmailService.build_standard_email_html(
            recipient_name=user.name or user.username,
            greeting=f"Olá, <strong>{user.name or user.username}</strong>!",
            body_paragraphs=[
                "Recebemos uma solicitação para redefinir a senha da sua conta na Teacher Tati.",
                "Clique no botão abaixo para criar uma nova senha com segurança:",
            ],
            action_url=reset_link,
            action_label="Redefinir Minha Senha",
            highlight_card_html=link_box,
            title_header="Redefinição de Senha",
            subtitle_header="Taty's English Class • Segurança",
            alert_html=(
                "<strong>Não foi você?</strong> Se você não solicitou a troca de senha, "
                "ignore este e-mail. Sua senha atual continuará protegida e inalterada."
            ),
            metadata_lines=[
                f"<strong>Conta:</strong> {user.username}",
                f"<strong>Data/hora:</strong> {requested_at}",
            ],
            footer_note="Por segurança, nunca compartilhe este link com terceiros.",
            max_width=480,
        )
        BrevoEmailService.send_email(
            to_email=user.email or identifier,
            subject="Teacher Tati — Redefinição de Senha",
            html_content=html_content,
            recipient_name=user.name or user.username,
        )

        return {
            "ok": True,
            "message": "Se o e-mail existir, você receberá instruções de redefinição.",
        }

    @classmethod
    def reset_password_with_token(cls, token: str, new_password: str) -> dict:
        from datetime import datetime, timezone

        token = (token or "").strip()
        if not token or not new_password or len(new_password) < 6:
            raise HttpError(
                400, "Senha inválida ou token ausente. Mínimo de 6 caracteres."
            )

        target_user = User.objects.filter(reset_token=token).first()
        if not target_user:
            try:
                target_user = User.objects.filter(profile__reset_token=token).first()
            except Exception:
                target_user = None

        if not target_user:
            raise HttpError(400, "Token inválido ou expirado.")

        prof = target_user.profile if isinstance(target_user.profile, dict) else {}
        expires_str = prof.get("reset_token_expires") or getattr(
            target_user, "reset_token_expires", None
        )
        if not expires_str:
            raise HttpError(400, "Token inválido ou expirado.")
        try:
            exp = datetime.fromisoformat(str(expires_str))
            if exp.tzinfo is None:
                exp = exp.replace(tzinfo=timezone.utc)
            if datetime.now(timezone.utc) > exp:
                raise HttpError(400, "Token expirado. Solicite uma nova redefinição.")
        except HttpError:
            raise
        except (ValueError, TypeError):
            raise HttpError(400, "Token inválido ou expirado.")

        now = django_timezone.now()
        target_user.set_password(new_password)
        prof.pop("reset_token", None)
        prof.pop("reset_token_expires", None)
        prof["last_active"] = now.isoformat()
        prof["token_version"] = int(prof.get("token_version") or 0) + 1
        target_user.profile = prof
        target_user.updated_at = now
        if hasattr(target_user, "temp_password"):
            target_user.temp_password = None
        if hasattr(target_user, "reset_token"):
            target_user.reset_token = None
        if hasattr(target_user, "reset_token_expires"):
            target_user.reset_token_expires = None
        target_user.save()

        from .otp import TwoFactorService

        tf_cfg = TwoFactorService.get_config(target_user)
        if tf_cfg["enabled"]:
            challenge = TwoFactorService.create_login_challenge(target_user)
            return {
                "ok": True,
                "message": "Senha redefinida com sucesso. Confirme o código 2FA para entrar.",
                **challenge,
            }

        token_data = cls.build_token_response(target_user)
        return {
            "ok": True,
            "message": "Senha redefinida com sucesso.",
            **token_data,
        }

    @classmethod
    def register_student(cls, data: dict) -> dict:
        username = str(data.get("username") or "").strip().lower()
        email = str(data.get("email") or "").strip().lower()

        from shared.app_config import parse_csv_env

        reserved_usernames = {
            "admin",
            "administrator",
            "programador",
            "programmer",
            "professor",
            "professora",
            "root",
            "system",
            *{u.lower() for u in parse_csv_env("RESERVED_USERNAMES")},
        }
        if username in reserved_usernames:
            raise HttpError(400, "Este nome de usuário é reservado.")

        if User.objects.filter(username=username).exists():
            raise HttpError(400, "Este nome de usuário já está em uso.")

        if User.objects.filter(email=email).exists():
            raise HttpError(400, "Este e-mail já está cadastrado.")

        # Define papel inicial
        superadmins = getattr(settings, "SUPERADMIN_EMAILS", [])
        if bool(data.get("is_hub_only", False)):
            role = UserRole.BUYER
        elif email in superadmins:
            role = UserRole.PROGRAMADOR
        else:
            role = UserRole.STUDENT

        now_iso = datetime.now(timezone.utc).isoformat()
        from apps.notifications.services.eligibility import (
            EMAIL_NOTIFICATION_CATEGORY_KEYS,
        )

        profile_data = {
            "notifications_disabled": True,
            "allow_email_notifications": False,
            "allow_whatsapp_notifications": False,
            "daily_reminder": False,
            "streak_alerts": False,
            "email_notification_categories": {
                k: False for k in EMAIL_NOTIFICATION_CATEGORY_KEYS
            },
            "lgpd_consent": {
                "accepted_at": now_iso,
                "terms_version": "2.2",
                "accepted_terms": bool(data.get("accepted_terms", True)),
                "parental_consent": bool(data.get("parental_consent", True)),
            },
        }

        level_raw = str(data.get("level") or "A1").upper()
        user = User.objects.create(
            username=username,
            email=email,
            name=str(data.get("name") or "").strip(),
            password=hash_password(str(data.get("password") or "")),
            role=role,
            level=level_raw if level_raw in CEFRLevel.values else CEFRLevel.A1,
            profile=profile_data,
        )

        logger.info(f"[Auth] Novo usuário registrado com sucesso: {username} ({role})")
        from shared.cache import (
            invalidate_dashboard_reports_caches,
            invalidate_exam_caches,
            invalidate_whatsapp_students_caches,
        )

        invalidate_dashboard_reports_caches(user.username)
        invalidate_exam_caches(user.username)
        invalidate_whatsapp_students_caches()
        return cls.build_token_response(user)

    @classmethod
    def record_user_consent(cls, user: User, data: dict) -> dict:
        prof = user.profile if isinstance(user.profile, dict) else {}
        now_iso = datetime.now(timezone.utc).isoformat()
        prof["lgpd_consent"] = {
            "accepted_at": now_iso,
            "terms_version": "2.2",
            "accepted_terms": bool(data.get("accepted_terms", True)),
            "parental_consent": bool(data.get("parental_consent", True)),
        }
        user.profile = prof
        user.save(update_fields=["profile"])
        logger.info(f"[Auth] Consentimento LGPD v2.2 registrado para {user.username}")
        return cls._build_user_out(user)

    @classmethod
    def google_login(
        cls,
        credential: str,
        is_hub_only: bool = False,
        access_token: str | None = None,
    ) -> dict:
        import os

        id_info = None
        google_client_id = getattr(settings, "GOOGLE_CLIENT_ID", "") or os.getenv(
            "GOOGLE_CLIENT_ID", ""
        )
        extra_client_ids = [
            c.strip()
            for c in os.getenv("GOOGLE_ALLOWED_CLIENT_IDS", "").split(",")
            if c.strip()
        ]
        allowed_audiences = [
            cid for cid in [google_client_id, *extra_client_ids] if cid
        ]

        # 1. Tenta validar como Google ID Token (JWT) com tolerância a clock skew (300s / 5 min)
        try:
            id_info = id_token.verify_oauth2_token(
                credential,
                google_requests.Request(),
                audience=allowed_audiences if allowed_audiences else None,
                clock_skew_in_seconds=300,
            )
        except Exception as e:
            logger.info(
                f"[Auth] id_token.verify_oauth2_token local falhou ({e}). Tentando validação remota via Google tokeninfo..."
            )

        # 2. Fallback 1: Validação remota do ID Token diretamente na API do Google (oauth2/v3/tokeninfo)
        if not id_info and credential:
            try:
                import httpx

                resp = httpx.get(
                    "https://oauth2.googleapis.com/tokeninfo",
                    params={"id_token": credential},
                    timeout=8.0,
                )
                if resp.status_code == 200:
                    data = resp.json()
                    aud = data.get("aud")
                    if not allowed_audiences or aud in allowed_audiences:
                        id_info = data
                        logger.info(
                            f"[Auth] ID Token validado com sucesso via tokeninfo remoto do Google (aud={aud})"
                        )
                    else:
                        logger.warning(
                            f"[Auth] Google tokeninfo retornou aud inesperado: {aud}"
                        )
            except Exception as e:
                logger.warning(
                    f"[Auth] Validação remota via Google tokeninfo falhou: {e}"
                )

        # 3. Fallback 2: Access Token — exige validação de audience via tokeninfo antes de confiar em userinfo
        if not id_info:
            candidate_tokens = []
            if access_token:
                candidate_tokens.append(access_token)
            if credential and credential != access_token:
                candidate_tokens.append(credential)

            for token_cand in candidate_tokens:
                try:
                    import httpx

                    if allowed_audiences:
                        ti_resp = httpx.get(
                            "https://oauth2.googleapis.com/tokeninfo",
                            params={"access_token": token_cand},
                            timeout=8.0,
                        )
                        if ti_resp.status_code != 200:
                            continue
                        ti_data = ti_resp.json()
                        if (
                            ti_data.get("aud") not in allowed_audiences
                            and ti_data.get("azp") not in allowed_audiences
                        ):
                            logger.warning(
                                "[Auth] Google access_token rejeitado por audience/azp inválido."
                            )
                            continue

                    resp = httpx.get(
                        "https://www.googleapis.com/oauth2/v3/userinfo",
                        headers={"Authorization": f"Bearer {token_cand}"},
                        timeout=8.0,
                    )
                    if resp.status_code == 200:
                        id_info = resp.json()
                        logger.info(
                            "[Auth] Dados do usuário obtidos com sucesso via Google userinfo (Access Token)"
                        )
                        break
                except Exception as e:
                    logger.warning(f"[Auth] Validação via Google userinfo falhou: {e}")

        if not id_info:
            raise HttpError(401, "Token do Google inválido ou expirado.")

        email_verified = id_info.get("email_verified")
        if email_verified not in (True, "true", "True", 1, "1"):
            raise HttpError(401, "A conta Google precisa ter o e-mail verificado.")

        email = id_info.get("email", "").strip().lower()
        name = id_info.get("name", "").strip()
        picture = id_info.get("picture", "")

        if not email:
            raise HttpError(400, "O token do Google não forneceu um e-mail válido.")

        user = User.objects.filter(email__iexact=email).first()
        if not user:
            # Cria username a partir do email
            base_username = email.split("@")[0].lower().replace(".", "_")
            candidate = base_username
            counter = 1
            while User.objects.filter(username=candidate).exists():
                candidate = f"{base_username}{counter}"
                counter += 1

            superadmins = getattr(settings, "SUPERADMIN_EMAILS", [])
            if is_hub_only:
                role = UserRole.BUYER
            elif email in superadmins:
                role = UserRole.PROGRAMADOR
            else:
                role = UserRole.STUDENT

            now_iso = datetime.now(timezone.utc).isoformat()
            from apps.notifications.services.eligibility import (
                EMAIL_NOTIFICATION_CATEGORY_KEYS,
            )

            profile_data = {"avatar_url": picture} if picture else {}
            profile_data["notifications_disabled"] = True
            profile_data["allow_email_notifications"] = False
            profile_data["allow_whatsapp_notifications"] = False
            profile_data["daily_reminder"] = False
            profile_data["streak_alerts"] = False
            profile_data["email_notification_categories"] = {
                k: False for k in EMAIL_NOTIFICATION_CATEGORY_KEYS
            }
            profile_data["lgpd_consent"] = {
                "accepted_at": now_iso,
                "terms_version": "2.2",
                "accepted_terms": True,
                "parental_consent": True,
            }

            user = User.objects.create(
                username=candidate,
                email=email,
                name=name or candidate,
                role=role,
                profile=profile_data,
            )
            user.set_unusable_password()
            user.save()
            logger.info(f"[Auth] Novo usuário Google criado: {user.username}")
            from shared.cache import (
                invalidate_dashboard_reports_caches,
                invalidate_exam_caches,
                invalidate_whatsapp_students_caches,
            )

            invalidate_dashboard_reports_caches(user.username)
            invalidate_exam_caches(user.username)
            invalidate_whatsapp_students_caches()
        else:
            # Atualiza avatar se não tiver foto e garante consentimento LGPD
            user_prof = user.profile if isinstance(user.profile, dict) else {}
            has_changes = False
            if picture and not user_prof.get("avatar_url"):
                user_prof["avatar_url"] = picture
                has_changes = True
            if not user_prof.get("lgpd_consent"):
                now_iso = datetime.now(timezone.utc).isoformat()
                user_prof["lgpd_consent"] = {
                    "accepted_at": now_iso,
                    "terms_version": "2.2",
                    "accepted_terms": True,
                    "parental_consent": True,
                }
                has_changes = True
            if has_changes:
                user.profile = user_prof
                user.save(update_fields=["profile"])

        now = django_timezone.now()
        user_prof = user.profile if isinstance(user.profile, dict) else {}
        user_prof["last_active"] = now.isoformat()
        user.profile = user_prof
        user.updated_at = now
        try:
            user.save(update_fields=["updated_at", "profile"])
        except Exception:
            pass

        from .otp import TwoFactorService

        tf_cfg = TwoFactorService.get_config(user)
        if tf_cfg["enabled"]:
            return TwoFactorService.create_login_challenge(user)

        return cls.build_token_response(user)

    @classmethod
    def refresh_access_token(cls, refresh_token: str) -> dict:
        from ..security import _is_token_version_valid

        payload = decode_token(refresh_token)
        if not payload or payload.get("type") != "refresh":
            raise HttpError(401, "Refresh token inválido ou expirado.")

        username = payload.get("sub")
        user = User.objects.filter(username=username).first()
        if not user or not _is_token_version_valid(user, payload):
            raise HttpError(401, "Refresh token inválido ou revogado.")

        try:
            User.objects.filter(username=user.username).update(
                updated_at=django_timezone.now()
            )
        except Exception:
            pass

        return cls.build_token_response(user)
