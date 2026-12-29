import hashlib
import hmac
import logging
import os
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import mercadopago
from mercadopago.config import RequestOptions
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import transaction
from shared.exceptions import DomainHttpError as HttpError

from shared.app_config import (
    get_frontend_host,
    get_frontend_url,
    is_plans_beta_user,
    is_staff_user,
)
from .models import Order, PremiumPurchase, Subscription

User = get_user_model()
logger = logging.getLogger(__name__)

SUBSCRIPTION_PLANS = {
    "monthly": 49.90,
    "quarterly": 129.90,
    "annual": 399.90,
    "full": 49.90,
}

SUBSCRIPTION_PLAN_DURATIONS_DAYS = {
    "monthly": 32,
    "full": 32,
    "quarterly": 92,
    "annual": 366,
}

_SUBSCRIPTION_TARGET_TYPES = {"subscription", "sub", "plan"}
_HUB_TARGET_TYPES = {"hub", "hub_material", "premium"}
REFUND_WINDOW_DAYS = 7


def are_subscriptions_active() -> bool:
    """
    Verifica se a cobrança de assinaturas/mensalidades está habilitada.
    Por regra de negócio, as mensalidades só serão cobradas após o mês de fevereiro de 2027
    (data padrão: 2027-03-01, configurável via SUBSCRIPTION_BILLING_START_DATE).
    Pode ser forçada via SUBSCRIPTION_BILLING_ENABLED=true/false.
    """
    override = os.getenv("SUBSCRIPTION_BILLING_ENABLED")
    if override is not None and override.strip():
        return override.strip().lower() in ("true", "1", "yes")

    start_date_str = getattr(
        settings,
        "SUBSCRIPTION_BILLING_START_DATE",
        os.getenv("SUBSCRIPTION_BILLING_START_DATE", "2027-03-01"),
    )
    try:
        start_date = datetime.strptime(str(start_date_str).strip(), "%Y-%m-%d").date()
        today = datetime.now().date()
        return today >= start_date
    except Exception:
        return False


class MercadoPagoService:
    @staticmethod
    def is_sandbox_env_enabled() -> bool:
        if hasattr(settings, "MP_SANDBOX_MODE"):
            raw = getattr(settings, "MP_SANDBOX_MODE")
            if isinstance(raw, bool):
                return raw
            return str(raw).strip().lower() in ("true", "1", "yes")
        override = os.getenv("MP_SANDBOX_MODE", "")
        return override.strip().lower() in ("true", "1", "yes")

    @classmethod
    def resolve_sandbox(
        cls, user: Optional[User] = None, requested_sandbox: bool = False
    ) -> bool:
        if cls.is_sandbox_env_enabled():
            return True
        if requested_sandbox and user is not None and is_staff_user(user):
            return True
        if requested_sandbox:
            raise HttpError(
                403,
                "Testes em modo Sandbox só podem ser iniciados pela equipe ou com MP_SANDBOX_MODE=true.",
            )
        return False

    @staticmethod
    def _env_or_setting(key: str, default: str = "") -> str:
        if hasattr(settings, key):
            return str(getattr(settings, key) or "").strip()
        return str(os.environ.get(key, default) or "").strip()

    @classmethod
    def _get_access_token(cls, sandbox: bool = False) -> str:
        if sandbox:
            return cls._env_or_setting("MP_ACCESS_TOKEN_SANDBOX")
        return cls._env_or_setting("MP_ACCESS_TOKEN") or cls._env_or_setting(
            "MERCADOPAGO_ACCESS_TOKEN"
        )

    @classmethod
    def get_public_key(cls, sandbox: bool = False) -> str:
        if sandbox:
            return cls._env_or_setting("MP_PUBLIC_KEY_SANDBOX")
        return cls._env_or_setting("MP_PUBLIC_KEY")

    @classmethod
    def is_sandbox_configured(cls) -> bool:
        return bool(cls._get_access_token(sandbox=True))

    @classmethod
    def _get_sdk(cls, sandbox: bool = False):
        token = cls._get_access_token(sandbox=sandbox)
        if sandbox and not token:
            logger.error(
                "[MercadoPago] Tentativa de uso Sandbox sem MP_ACCESS_TOKEN_SANDBOX configurado (bloqueado)."
            )
            raise HttpError(
                503,
                "Credenciais Sandbox do Mercado Pago (MP_ACCESS_TOKEN_SANDBOX) ainda não estão configuradas.",
            )
        if not token:
            logger.warning("[MercadoPago] MP_ACCESS_TOKEN não configurado.")
            raise HttpError(
                503,
                "Credenciais do Mercado Pago não configuradas no servidor.",
            )
        return mercadopago.SDK(token)

    @staticmethod
    def _is_public_https(url: str) -> bool:
        clean = (url or "").strip()
        return (
            clean.startswith("https://")
            and "localhost" not in clean
            and "127.0.0.1" not in clean
        )

    @classmethod
    def _resolve_webhook_url(cls, sandbox: bool = False) -> Optional[str]:
        if sandbox:
            sandbox_hook = cls._env_or_setting("WEBHOOK_MP_SANDBOX")
            if cls._is_public_https(sandbox_hook):
                return sandbox_hook
            api_base = cls._env_or_setting("API_URL").rstrip("/")
            if cls._is_public_https(api_base):
                return f"{api_base}/api/v1/payments/mercadopago/webhook?sandbox=1"
            return None

        live_hook = cls._env_or_setting("WEBHOOK_MP")
        if cls._is_public_https(live_hook):
            return live_hook

        api_base = cls._env_or_setting("API_URL").rstrip("/")
        if cls._is_public_https(api_base):
            return f"{api_base}/api/v1/payments/mercadopago/webhook"
        return None

    @staticmethod
    def _resolve_payer_email(user: User) -> str:
        if getattr(user, "email", None) and "@" in str(user.email):
            return str(user.email).strip()
        default_from = getattr(settings, "DEFAULT_FROM_EMAIL", "") or ""
        if "@" in default_from:
            domain = default_from.split("@", 1)[1].strip(" >")
            if domain:
                return f"{user.username}@{domain}"
        host = get_frontend_host()
        if host and "." in host:
            return f"{user.username}@{host}"
        return f"{user.username}@noreply.invalid"

    @staticmethod
    def _normalize_target_type(target_type: Optional[str]) -> str:
        normalized = (target_type or "subscription").strip().lower()
        if normalized in _SUBSCRIPTION_TARGET_TYPES:
            return "subscription"
        if normalized in _HUB_TARGET_TYPES:
            return "hub"
        raise HttpError(400, "Tipo de cobrança inválido.")

    @staticmethod
    def _validate_target_id(target_id: Optional[str], required: bool = False) -> str:
        raw = str(target_id or "").strip()
        if required and not raw:
            raise HttpError(400, "Identificador do item ausente.")
        if ":" in raw or any(ord(ch) < 32 for ch in raw):
            raise HttpError(400, "Identificador do item inválido.")
        return raw

    @classmethod
    def verify_webhook_signature(
        cls,
        x_signature: str,
        x_request_id: str,
        data_id: str,
        sandbox: bool = False,
    ) -> bool:
        """
        Valida assinatura HMAC-SHA256 oficial do Mercado Pago (header x-signature).
        Em sandbox usa exclusivamente MP_WEBHOOK_SECRET_SANDBOX (ou WEBHOOK_MP_SANDBOX se não for URL).
        Em produção (DEBUG=False), falha fechado caso o secret correspondente não esteja configurado.
        """
        if sandbox:
            raw_sandbox_hook = cls._env_or_setting("WEBHOOK_MP_SANDBOX")
            secret = cls._env_or_setting("MP_WEBHOOK_SECRET_SANDBOX") or (
                "" if raw_sandbox_hook.startswith("http") else raw_sandbox_hook
            )
            secret_name = "MP_WEBHOOK_SECRET_SANDBOX"
        else:
            secret = cls._env_or_setting("MP_WEBHOOK_SECRET")
            secret_name = "MP_WEBHOOK_SECRET"

        if not secret:
            if not getattr(settings, "DEBUG", False):
                logger.error(
                    f"[MercadoPago] {secret_name} não configurado em produção."
                )
                return False
            logger.warning(
                f"[MercadoPago] {secret_name} ausente (permitido apenas em DEBUG=True)."
            )
            return True

        if not x_signature:
            return False

        parts: dict[str, str] = {}
        for chunk in str(x_signature).split(","):
            if "=" in chunk:
                k, v = chunk.split("=", 1)
                parts[k.strip().lower()] = v.strip()

        ts = parts.get("ts", "")
        v1 = parts.get("v1", "")
        if not ts or not v1:
            return False

        manifest_segments = []
        if data_id:
            manifest_segments.append(f"id:{str(data_id).strip().lower()};")
        if x_request_id:
            manifest_segments.append(f"request-id:{str(x_request_id).strip()};")
        manifest_segments.append(f"ts:{ts};")
        manifest = "".join(manifest_segments)

        expected = hmac.new(
            secret.encode("utf-8"),
            manifest.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        return hmac.compare_digest(expected, v1)

    @classmethod
    def get_active_subscription(cls, user: User) -> Optional[Subscription]:
        """
        Retorna a assinatura vigente (ativa ou cancelada aguardando fim do período pago), se não expirada.
        Assinaturas reembolsadas ('refunded') são imediatamente revogadas.
        """
        now = datetime.now(timezone.utc)
        subs = Subscription.objects.filter(
            username=user.username, status__in=("active", "cancelled")
        ).order_by("-expires_at", "-created_at")

        for sub in subs:
            if sub.expires_at is None:
                return sub
            exp = sub.expires_at
            if exp.tzinfo is None:
                exp = exp.replace(tzinfo=timezone.utc)
            if exp > now:
                return sub

        return None

    @staticmethod
    @contextmanager
    def _payment_action_lock(username: str, action: str):
        """
        Trava distribuída + mutex por usuário/ação para impedir clique duplo e envios simultâneos.
        """
        clean_user = str(username or "").strip().lower()
        lock_key = f"mp_action_lock:{clean_user}:{action}"
        acquired = False
        try:
            acquired = bool(cache.add(lock_key, "1", timeout=20))
            if not acquired:
                raise HttpError(
                    409,
                    "Operação já está em processamento. Aguarde alguns segundos antes de clicar novamente.",
                )
            yield
        finally:
            if acquired:
                cache.delete(lock_key)

    @staticmethod
    def _clean_idempotency_key(raw_key: Optional[str]) -> Optional[str]:
        clean = str(raw_key or "").strip()
        if not clean:
            return None
        return clean[:96]

    @classmethod
    def _get_cached_idempotency(
        cls, username: str, action: str, idempotency_key: Optional[str]
    ) -> Optional[Any]:
        clean_key = cls._clean_idempotency_key(idempotency_key)
        if not clean_key:
            return None
        digest = hashlib.sha256(
            f"{str(username).lower()}:{action}:{clean_key}".encode("utf-8")
        ).hexdigest()
        return cache.get(f"mp_idem_res:{digest}")

    @classmethod
    def _store_cached_idempotency(
        cls,
        username: str,
        action: str,
        idempotency_key: Optional[str],
        value: Any,
        timeout: int = 180,
    ) -> None:
        clean_key = cls._clean_idempotency_key(idempotency_key)
        if not clean_key:
            return
        digest = hashlib.sha256(
            f"{str(username).lower()}:{action}:{clean_key}".encode("utf-8")
        ).hexdigest()
        cache.set(f"mp_idem_res:{digest}", value, timeout=timeout)

    @staticmethod
    def _validate_due_day(day: Optional[int], default: int = 5) -> int:
        if day is None:
            return default
        try:
            day_int = int(day)
        except (TypeError, ValueError):
            raise HttpError(400, "Dia de renovação inválido. Escolha entre 1 e 28.")
        if day_int < 1 or day_int > 28:
            raise HttpError(400, "O dia de renovação do plano deve estar entre 1 e 28.")
        return day_int

    @staticmethod
    def _compute_next_billing_date(
        preferred_due_day: int,
        base_dt: Optional[datetime] = None,
    ) -> str:
        now = base_dt or datetime.now(timezone.utc)
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        day = max(1, min(28, int(preferred_due_day or 5)))
        year, month = now.year, now.month
        candidate = datetime(year, month, day, tzinfo=timezone.utc)
        if candidate <= now:
            if month == 12:
                candidate = datetime(year + 1, 1, day, tzinfo=timezone.utc)
            else:
                candidate = datetime(year, month + 1, day, tzinfo=timezone.utc)
        return candidate.date().isoformat()

    @classmethod
    def _save_user_subscription_pref(
        cls,
        user: User,
        *,
        preferred_due_day: Optional[int] = None,
        meta_updates: Optional[dict] = None,
    ) -> None:
        locked_user = (
            User.objects.select_for_update().filter(username=user.username).first()
        )
        if not locked_user:
            return
        prof = (
            dict(locked_user.profile) if isinstance(locked_user.profile, dict) else {}
        )
        if preferred_due_day is not None:
            prof["subscription_preferred_due_day"] = cls._validate_due_day(
                preferred_due_day
            )
        if meta_updates:
            sub_meta = dict(prof.get("subscription_meta") or {})
            sub_meta.update(meta_updates)
            prof["subscription_meta"] = sub_meta
        locked_user.profile = prof
        locked_user.save(update_fields=["profile"])
        user.profile = prof

    @classmethod
    def get_subscription_details(cls, user: User) -> dict:
        now = datetime.now(timezone.utc)
        prof = user.profile if isinstance(getattr(user, "profile", None), dict) else {}
        sub_meta = (
            prof.get("subscription_meta")
            if isinstance(prof.get("subscription_meta"), dict)
            else {}
        )

        # Uma única query no banco para obter assinatura ativa e mais recente
        subs = list(
            Subscription.objects.filter(username=user.username).order_by(
                "-expires_at", "-created_at"
            )[:5]
        )
        latest_sub = subs[0] if subs else None
        active_sub = None
        for sub in subs:
            if sub.status not in ("active", "cancelled"):
                continue
            exp = sub.expires_at
            if exp is None:
                active_sub = sub
                break
            if exp.tzinfo is None:
                exp = exp.replace(tzinfo=timezone.utc)
            if exp > now:
                active_sub = sub
                break

        has_sub = bool(
            getattr(user, "is_exempt", False)
            or is_staff_user(user)
            or active_sub is not None
            or (not subs and getattr(user, "is_premium_active", False))
        )

        due_day = (
            int(latest_sub.preferred_due_day)
            if (latest_sub and getattr(latest_sub, "preferred_due_day", None))
            else int(prof.get("subscription_preferred_due_day") or 5)
        )
        due_day = max(1, min(28, due_day))

        purchased_at = latest_sub.created_at if latest_sub else None
        if purchased_at and purchased_at.tzinfo is None:
            purchased_at = purchased_at.replace(tzinfo=timezone.utc)

        refund_deadline = (
            purchased_at + timedelta(days=REFUND_WINDOW_DAYS) if purchased_at else None
        )
        refund_eligible = False
        refund_days_remaining = 0
        if (
            latest_sub
            and latest_sub.status in ("active", "cancelled")
            and latest_sub.payment_id
            and refund_deadline is not None
            and now <= refund_deadline
        ):
            refund_eligible = True
            diff_secs = max(0.0, (refund_deadline - now).total_seconds())
            refund_days_remaining = max(1, int((diff_secs + 86399) // 86400))

        effective_status = "inactive"
        if latest_sub and latest_sub.status == "refunded" and not has_sub:
            effective_status = "refunded"
        elif active_sub:
            effective_status = active_sub.status
        elif has_sub:
            effective_status = "active"

        valid_until = (
            active_sub.expires_at.isoformat()
            if (active_sub and active_sub.expires_at)
            else (
                latest_sub.expires_at.isoformat()
                if (
                    latest_sub
                    and latest_sub.expires_at
                    and effective_status == "cancelled"
                )
                else None
            )
        )

        return {
            "status": effective_status,
            "is_premium": has_sub,
            "is_special_access": bool(getattr(user, "is_special_access", False)),
            "role": getattr(user, "role", None) or "student",
            "plan_type": (
                (active_sub or latest_sub).plan_type
                if (active_sub or latest_sub)
                else None
            ),
            "auto_renew": bool(active_sub and active_sub.status == "active"),
            "preferred_due_day": due_day,
            "next_renewal_date": (
                cls._compute_next_billing_date(due_day, active_sub.expires_at or now)
                if (active_sub and active_sub.status == "active")
                else None
            ),
            "valid_until": valid_until,
            "purchased_at": purchased_at.isoformat() if purchased_at else None,
            "cancelled_at": (
                latest_sub.cancelled_at.isoformat()
                if (latest_sub and latest_sub.cancelled_at)
                else None
            ),
            "refund_eligible": refund_eligible,
            "refund_deadline": refund_deadline.isoformat() if refund_deadline else None,
            "refund_days_remaining": refund_days_remaining,
            "refunded_at": sub_meta.get("refunded_at"),
            "sandbox": bool(sub_meta.get("sandbox", False)),
        }

    @staticmethod
    def require_plans_beta_access(user: User) -> None:
        if not is_plans_beta_user(user):
            raise HttpError(
                403,
                "Área de planos disponível apenas para contas autorizadas no momento.",
            )

    @classmethod
    def update_renewal_day(
        cls, user: User, preferred_due_day: int, idempotency_key: Optional[str] = None
    ) -> dict:
        cls.require_plans_beta_access(user)
        clean_day = cls._validate_due_day(preferred_due_day)
        cached = cls._get_cached_idempotency(
            user.username, "renewal_day", idempotency_key
        )
        if cached is not None:
            return cached

        with cls._payment_action_lock(user.username, "renewal_day"):
            with transaction.atomic():
                cls._save_user_subscription_pref(user, preferred_due_day=clean_day)
                active_sub = (
                    Subscription.objects.select_for_update()
                    .filter(username=user.username, status__in=("active", "cancelled"))
                    .order_by("-expires_at", "-created_at")
                    .first()
                )
                if active_sub:
                    active_sub.preferred_due_day = clean_day
                    active_sub.save(update_fields=["preferred_due_day"])

        details = cls.get_subscription_details(user)
        result = {
            "ok": True,
            "message": f"Dia preferencial de renovação atualizado para todo dia {clean_day}.",
            **details,
        }
        cls._store_cached_idempotency(
            user.username, "renewal_day", idempotency_key, result
        )
        return result

    @classmethod
    def cancel_subscription(
        cls,
        user: User,
        request_refund: bool = False,
        reason: str = "",
        idempotency_key: Optional[str] = None,
    ) -> dict:
        cls.require_plans_beta_access(user)
        action_name = "refund" if request_refund else "cancel"
        cached = cls._get_cached_idempotency(
            user.username, action_name, idempotency_key
        )
        if cached is not None:
            return cached

        with cls._payment_action_lock(user.username, "subscription_manage"):
            with transaction.atomic():
                now = datetime.now(timezone.utc)
                locked_user = (
                    User.objects.select_for_update()
                    .filter(username=user.username)
                    .first()
                )
                sub = (
                    Subscription.objects.select_for_update()
                    .filter(username=user.username, status__in=("active", "cancelled"))
                    .order_by("-expires_at", "-created_at")
                    .first()
                )
                if not sub:
                    raise HttpError(404, "Nenhuma assinatura elegível encontrada.")

                exp = sub.expires_at
                if exp and exp.tzinfo is None:
                    exp = exp.replace(tzinfo=timezone.utc)
                if exp and exp <= now and not request_refund:
                    raise HttpError(400, "Esta assinatura já expirou.")

                prof = (
                    dict(locked_user.profile)
                    if (locked_user and isinstance(locked_user.profile, dict))
                    else {}
                )
                sub_meta = (
                    dict(prof.get("subscription_meta") or {})
                    if isinstance(prof.get("subscription_meta"), dict)
                    else {}
                )

                if request_refund:
                    created = sub.created_at or now
                    if created.tzinfo is None:
                        created = created.replace(tzinfo=timezone.utc)
                    deadline = created + timedelta(days=REFUND_WINDOW_DAYS)
                    if now > deadline:
                        raise HttpError(
                            400,
                            f"O prazo legal de reembolso de {REFUND_WINDOW_DAYS} dias após a compra já expirou.",
                        )
                    if not sub.payment_id:
                        raise HttpError(
                            400,
                            "Assinatura não possui pagamento externo registrado para reembolso automático.",
                        )

                    use_sandbox = bool(
                        sub_meta.get("sandbox", cls.is_sandbox_env_enabled())
                    )
                    is_local_simulated = bool(
                        use_sandbox
                        and (
                            sub_meta.get("sandbox_simulated")
                            or str(sub.payment_id).startswith("sbx_sim_")
                        )
                    )
                    refund_body = {}
                    if is_local_simulated:
                        refund_body = {"id": f"refund_sim_{uuid.uuid4().hex[:10]}"}
                    else:
                        sdk = cls._get_sdk(sandbox=use_sandbox)
                        mp_idem = (
                            cls._clean_idempotency_key(idempotency_key)
                            or f"refund-{sub.id}"
                        )
                        try:
                            req_opts = RequestOptions(
                                custom_headers={"x-idempotency-key": mp_idem}
                            )
                            refund_res = sdk.refund().create(
                                str(sub.payment_id), request_options=req_opts
                            )
                        except HttpError:
                            raise
                        except Exception as exc:
                            logger.error(
                                f"[MercadoPago] Falha ao processar reembolso payment_id={sub.payment_id}: {exc}"
                            )
                            raise HttpError(
                                502,
                                "Não foi possível processar o reembolso junto ao Mercado Pago. Tente novamente.",
                            )

                        if refund_res.get("status") not in (200, 201):
                            logger.error(
                                f"[MercadoPago] Reembolso recusado payment_id={sub.payment_id}: {refund_res}"
                            )
                            raise HttpError(
                                400,
                                "O Mercado Pago recusou o reembolso desta transação.",
                            )

                        refund_body = refund_res.get("response", {}) or {}
                    sub.status = "refunded"
                    sub.cancelled_at = now
                    sub.expires_at = now
                    sub.save(update_fields=["status", "cancelled_at", "expires_at"])

                    sub_meta.update(
                        {
                            "auto_renew": False,
                            "refund_id": str(refund_body.get("id") or ""),
                            "refunded_at": now.isoformat(),
                            "cancel_reason": (reason or "Arrependimento em 7 dias")[
                                :240
                            ],
                        }
                    )
                    if locked_user:
                        prof["subscription_meta"] = sub_meta
                        locked_user.profile = prof
                        locked_user.is_premium_active = False
                        locked_user.save(update_fields=["profile", "is_premium_active"])
                        user.profile = prof
                        user.is_premium_active = False

                    result = {
                        "ok": True,
                        "status": "refunded",
                        "refunded": True,
                        "message": "Reembolso solicitado com sucesso dentro do prazo de 7 dias e assinatura encerrada.",
                        **cls.get_subscription_details(user),
                    }
                else:
                    if sub.status == "cancelled":
                        raise HttpError(
                            409,
                            "A renovação automática desta assinatura já foi cancelada.",
                        )

                    sub.status = "cancelled"
                    sub.cancelled_at = now
                    sub.save(update_fields=["status", "cancelled_at"])

                    sub_meta.update(
                        {
                            "auto_renew": False,
                            "cancel_reason": (reason or "Cancelamento pelo aluno")[
                                :240
                            ],
                        }
                    )
                    if locked_user:
                        prof["subscription_meta"] = sub_meta
                        locked_user.profile = prof
                        locked_user.save(update_fields=["profile"])
                        user.profile = prof

                    result = {
                        "ok": True,
                        "status": "cancelled",
                        "refunded": False,
                        "message": "Renovação cancelada com sucesso. Seu acesso continua liberado até o fim do período já pago.",
                        **cls.get_subscription_details(user),
                    }

        cls._store_cached_idempotency(
            user.username, action_name, idempotency_key, result
        )
        return result

    @classmethod
    def has_active_subscription(cls, user: User) -> tuple[bool, Optional[Subscription]]:
        """
        Avalia se o usuário possui acesso premium vigente (respeitando expires_at real).
        """
        if getattr(user, "is_exempt", False) or is_staff_user(user):
            return True, None

        active_sub = cls.get_active_subscription(user)
        if active_sub is not None:
            return True, active_sub

        # Compatibilidade para usuários com flag manual sem registros de Subscription
        has_any_sub = Subscription.objects.filter(username=user.username).exists()
        if not has_any_sub and getattr(user, "is_premium_active", False):
            return True, None

        return False, None

    @classmethod
    def resolve_server_price(
        cls,
        user: User,
        target_type: str,
        target_id: Optional[str],
        requested_amount: Optional[float] = None,
        sandbox: bool = False,
    ) -> float:
        """
        Determina o preço real e imutável do produto/plano no backend,
        evitando adulteração de valores pelo cliente (price tampering).
        """
        normalized_type = cls._normalize_target_type(target_type)
        if normalized_type == "subscription":
            if not are_subscriptions_active() and not sandbox:
                start_date_str = getattr(
                    settings,
                    "SUBSCRIPTION_BILLING_START_DATE",
                    os.getenv("SUBSCRIPTION_BILLING_START_DATE", "2027-03-01"),
                )
                raise HttpError(
                    400,
                    f"Planos e mensalidades só serão cobrados após fevereiro de 2027 (início previsto: {start_date_str}). "
                    f"No momento, apenas materiais avulsos salvos no dashboard com preços definidos estão disponíveis para compra.",
                )

            plan_key = (target_id or "monthly").strip().lower()
            if plan_key not in SUBSCRIPTION_PLANS:
                raise HttpError(400, "Plano de assinatura inválido.")
            return float(SUBSCRIPTION_PLANS[plan_key])

        if normalized_type == "hub":
            clean_target_id = cls._validate_target_id(target_id, required=True)
            from apps.activities.models import PremiumContent

            item = PremiumContent.objects.filter(id=clean_target_id).first()
            if not item:
                raise HttpError(404, "Material do Hub não encontrado.")

            role = getattr(user, "role", "student")
            if role != "buyer":
                price = float(item.price_students or item.price or 0.0)
            else:
                price = float(item.price_buyers or item.price or 0.0)

            if price <= 0:
                raise HttpError(
                    400, "Material não possui preço configurado para venda."
                )
            return price

        raise HttpError(400, "Tipo de cobrança inválido.")

    @classmethod
    def create_pix_payment(cls, user: User, data: dict) -> dict:
        normalized_type = cls._normalize_target_type(
            data.get("target_type") or "subscription"
        )
        if normalized_type != "hub":
            cls.require_plans_beta_access(user)
        sandbox = cls.resolve_sandbox(user, bool(data.get("sandbox", False)))
        clean_target_id = cls._validate_target_id(
            data.get("target_id"), required=(normalized_type == "hub")
        )
        idem_key = cls._clean_idempotency_key(data.get("idempotency_key"))
        action_id = (
            f"pix:{normalized_type}:{clean_target_id or 'monthly'}:{int(sandbox)}"
        )
        cached_res = cls._get_cached_idempotency(user.username, action_id, idem_key)
        if isinstance(cached_res, dict):
            return dict(cached_res)

        with cls._payment_action_lock(user.username, f"checkout:{normalized_type}"):
            if normalized_type == "subscription":
                with transaction.atomic():
                    locked_user = (
                        User.objects.select_for_update()
                        .filter(username=user.username)
                        .first()
                    )
                    existing_active = (
                        Subscription.objects.filter(
                            username=user.username, status="active"
                        )
                        .order_by("-expires_at")
                        .first()
                    )
                    if existing_active:
                        exp = existing_active.expires_at
                        if exp and exp.tzinfo is None:
                            exp = exp.replace(tzinfo=timezone.utc)
                        if exp is None or exp > datetime.now(timezone.utc):
                            raise HttpError(
                                409,
                                "Você já possui uma assinatura ativa. Gerencie ou cancele no seu Perfil antes de assinar novamente.",
                            )
                    due_day = cls._validate_due_day(
                        data.get("preferred_due_day"),
                        default=int(
                            (locked_user.profile or {}).get(
                                "subscription_preferred_due_day", 5
                            )
                            if (locked_user and isinstance(locked_user.profile, dict))
                            else 5
                        ),
                    )
                    cls._save_user_subscription_pref(
                        user,
                        preferred_due_day=due_day,
                        meta_updates={
                            "sandbox": sandbox,
                            "pending_plan": clean_target_id or "monthly",
                        },
                    )

            server_price = cls.resolve_server_price(
                user,
                normalized_type,
                clean_target_id or None,
                float(data.get("amount") or 0.0),
                sandbox=sandbox,
            )
            sdk = cls._get_sdk(sandbox=sandbox)
            amount_val = float(server_price)

            external_reference = (
                f"PLAN:{user.username}:{clean_target_id or 'monthly'}"
                if normalized_type == "subscription"
                else f"HUB:{user.username}:{clean_target_id}"
            )

            full_name = str(user.name or user.username or "Aluno Tati").strip()
            name_parts = [p for p in full_name.split() if p]
            first_name = name_parts[0] if name_parts else "Aluno"
            last_name = " ".join(name_parts[1:]) if len(name_parts) > 1 else "Tati"

            payer_email = cls._resolve_payer_email(user)
            if sandbox:
                sandbox_payer_override = cls._env_or_setting("MP_SANDBOX_PAYER_EMAIL")
                if sandbox_payer_override:
                    payer_email = sandbox_payer_override
                elif payer_email.endswith(".invalid"):
                    safe_slug = (
                        "".join(
                            ch
                            for ch in str(user.username or "buyer").lower()
                            if ch.isalnum()
                        )
                        or "buyer"
                    )
                    payer_email = f"test_buyer_{safe_slug}@testuser.com"

            payer_data: dict = {
                "email": payer_email,
                "first_name": first_name[:60],
                "last_name": last_name[:60],
            }
            prof = (
                user.profile if isinstance(getattr(user, "profile", None), dict) else {}
            )
            raw_doc = (
                data.get("cpf")
                or getattr(user, "cpf", "")
                or getattr(user, "cpf_cnpj", "")
                or prof.get("cpf", "")
                or prof.get("cpf_cnpj", "")
                or prof.get("document", "")
                or ""
            )
            clean_cpf = "".join(filter(str.isdigit, str(raw_doc)))
            if clean_cpf and len(clean_cpf) in (11, 14):
                payer_data["identification"] = {
                    "type": "CPF" if len(clean_cpf) == 11 else "CNPJ",
                    "number": clean_cpf,
                }

            webhook_url = cls._resolve_webhook_url(sandbox=sandbox)
            payment_data = {
                "transaction_amount": amount_val,
                "description": data.get("description") or "Pagamento Teacher Tati AI",
                "payment_method_id": "pix",
                "external_reference": external_reference,
                "payer": payer_data,
                **({"notification_url": webhook_url} if webhook_url else {}),
            }

            try:
                base_idem = idem_key or f"pix-{user.username}-{uuid.uuid4().hex}"
                req_opts = RequestOptions(
                    custom_headers={"x-idempotency-key": base_idem}
                )
                payment_response = sdk.payment().create(
                    payment_data, request_options=req_opts
                )
                payment = payment_response.get("response", {}) or {}

                # No Sandbox, se o email logado coincidir com o vendedor (collector), tenta automaticamente @testuser.com
                if payment_response.get("status") not in (200, 201) and sandbox:
                    err_blob = str(payment).lower()
                    if any(
                        tok in err_blob
                        for tok in ("collector", "same", "payer", "testuser", "invalid")
                    ):
                        safe_slug = (
                            "".join(
                                ch
                                for ch in str(user.username or "buyer").lower()
                                if ch.isalnum()
                            )
                            or "buyer"
                        )
                        retry_payload = {
                            **payment_data,
                            "payer": {
                                **payer_data,
                                "email": f"test_buyer_{safe_slug}@testuser.com",
                            },
                        }
                        retry_opts = RequestOptions(
                            custom_headers={"x-idempotency-key": f"{base_idem}-sbx"}
                        )
                        payment_response = sdk.payment().create(
                            retry_payload, request_options=retry_opts
                        )
                        payment = payment_response.get("response", {}) or {}

                if payment_response.get("status") not in (200, 201):
                    logger.error(f"[MercadoPago] Erro ao criar PIX: {payment_response}")
                    mp_msg = str(payment.get("message") or "").strip()
                    causes = (
                        payment.get("cause")
                        if isinstance(payment.get("cause"), list)
                        else []
                    )
                    cause_desc = ""
                    if causes and isinstance(causes[0], dict):
                        cause_desc = str(
                            causes[0].get("description") or causes[0].get("code") or ""
                        ).strip()
                    detail_parts = [p for p in (mp_msg, cause_desc) if p]
                    detail_suffix = (
                        f" ({' - '.join(detail_parts)})" if detail_parts else ""
                    )
                    raise HttpError(
                        400,
                        f"Não foi possível gerar o PIX no Mercado Pago{detail_suffix}.",
                    )

                point_of_interaction = payment.get("point_of_interaction", {})
                transaction_data = point_of_interaction.get("transaction_data", {})

                out = {
                    "payment_id": str(payment.get("id")),
                    "qr_code": transaction_data.get("qr_code", ""),
                    "qr_code_base64": transaction_data.get("qr_code_base64"),
                    "ticket_url": transaction_data.get("ticket_url"),
                    "amount": float(payment.get("transaction_amount", amount_val)),
                    "status": payment.get("status", "pending"),
                    "sandbox": sandbox,
                }
                cls._store_cached_idempotency(user.username, action_id, idem_key, out)
                return out
            except HttpError:
                raise
            except Exception as e:
                logger.error(f"[MercadoPago] Exception ao criar PIX: {e}")
                raise HttpError(500, "Falha na comunicação com o Mercado Pago.")

    @classmethod
    def create_preference(cls, user: User, data: dict) -> dict:
        normalized_type = cls._normalize_target_type(
            data.get("target_type") or "subscription"
        )
        if normalized_type != "hub":
            cls.require_plans_beta_access(user)
        sandbox = cls.resolve_sandbox(user, bool(data.get("sandbox", False)))
        clean_target_id = cls._validate_target_id(
            data.get("target_id"), required=(normalized_type == "hub")
        )
        idem_key = cls._clean_idempotency_key(data.get("idempotency_key"))
        action_id = (
            f"pref:{normalized_type}:{clean_target_id or 'monthly'}:{int(sandbox)}"
        )
        cached_res = cls._get_cached_idempotency(user.username, action_id, idem_key)
        if isinstance(cached_res, dict):
            return dict(cached_res)

        with cls._payment_action_lock(user.username, f"checkout:{normalized_type}"):
            if normalized_type == "subscription":
                with transaction.atomic():
                    locked_user = (
                        User.objects.select_for_update()
                        .filter(username=user.username)
                        .first()
                    )
                    existing_active = (
                        Subscription.objects.filter(
                            username=user.username, status="active"
                        )
                        .order_by("-expires_at")
                        .first()
                    )
                    if existing_active:
                        exp = existing_active.expires_at
                        if exp and exp.tzinfo is None:
                            exp = exp.replace(tzinfo=timezone.utc)
                        if exp is None or exp > datetime.now(timezone.utc):
                            raise HttpError(
                                409,
                                "Você já possui uma assinatura ativa. Gerencie ou cancele no seu Perfil antes de assinar novamente.",
                            )
                    due_day = cls._validate_due_day(
                        data.get("preferred_due_day"),
                        default=int(
                            (locked_user.profile or {}).get(
                                "subscription_preferred_due_day", 5
                            )
                            if (locked_user and isinstance(locked_user.profile, dict))
                            else 5
                        ),
                    )
                    cls._save_user_subscription_pref(
                        user,
                        preferred_due_day=due_day,
                        meta_updates={
                            "sandbox": sandbox,
                            "pending_plan": clean_target_id or "monthly",
                        },
                    )

            server_price = cls.resolve_server_price(
                user,
                normalized_type,
                clean_target_id or None,
                float(data.get("amount") or 0.0),
                sandbox=sandbox,
            )
            sdk = cls._get_sdk(sandbox=sandbox)
            amount_val = float(server_price)

            external_reference = (
                f"PLAN:{user.username}:{clean_target_id or 'monthly'}"
                if normalized_type == "subscription"
                else f"HUB:{user.username}:{clean_target_id}"
            )

            success_url = get_frontend_url("/receipt")
            failure_url = get_frontend_url("/profile?tab=plans&payment=failure")
            pending_url = get_frontend_url("/profile?tab=plans&payment=pending")
            webhook_url = cls._resolve_webhook_url(sandbox=sandbox)

            preference_data = {
                "items": [
                    {
                        "title": data.get("title") or "Pagamento Teacher Tati AI",
                        "quantity": max(1, int(data.get("quantity") or 1)),
                        "unit_price": amount_val,
                        "currency_id": "BRL",
                    }
                ],
                "payer": {
                    "email": cls._resolve_payer_email(user),
                    "name": user.name or user.username,
                },
                "external_reference": external_reference,
                **(
                    {
                        "back_urls": {
                            "success": success_url,
                            "failure": failure_url,
                            "pending": pending_url,
                        },
                        "auto_return": "approved",
                    }
                    if success_url
                    else {}
                ),
                **({"notification_url": webhook_url} if webhook_url else {}),
            }

            try:
                preference_response = sdk.preference().create(preference_data)
                if preference_response.get("status") not in (200, 201):
                    logger.error(
                        f"[MercadoPago] Erro ao criar preferência: {preference_response}"
                    )
                    raise HttpError(400, "Erro ao gerar checkout do Mercado Pago.")
                pref = preference_response.get("response", {})

                out = {
                    "preference_id": pref.get("id", ""),
                    "init_point": (
                        pref.get("sandbox_init_point") or pref.get("init_point", "")
                        if sandbox
                        else pref.get("init_point", "")
                    ),
                    "sandbox_init_point": pref.get("sandbox_init_point"),
                    "sandbox": sandbox,
                }
                cls._store_cached_idempotency(user.username, action_id, idem_key, out)
                return out
            except HttpError:
                raise
            except Exception as e:
                logger.error(f"[MercadoPago] Erro ao criar preferência: {e}")
                raise HttpError(500, "Erro ao gerar checkout do Mercado Pago.")

    @classmethod
    def get_payment_status(
        cls, payment_id: str, sandbox: Optional[bool] = None
    ) -> dict:
        use_sandbox = cls.is_sandbox_env_enabled() if sandbox is None else sandbox
        sdk = cls._get_sdk(sandbox=use_sandbox)
        try:
            res = sdk.payment().get(payment_id)
            payment = res.get("response", {})
            status = payment.get("status", "pending")
            return {
                "payment_id": str(payment.get("id", payment_id)),
                "status": status,
                "is_approved": (status == "approved"),
                "paid_amount": payment.get("transaction_amount"),
                "external_reference": payment.get("external_reference"),
                "sandbox": use_sandbox,
            }
        except Exception as e:
            logger.error(f"[MercadoPago] Erro ao consultar pagamento {payment_id}: {e}")
            return {
                "payment_id": payment_id,
                "status": "unknown",
                "is_approved": False,
                "paid_amount": None,
                "external_reference": None,
                "sandbox": use_sandbox,
            }

    @classmethod
    def get_payment_status_for_user(
        cls, user: User, payment_id: str, sandbox: bool = False
    ) -> dict:
        """
        Consulta o status de pagamento garantindo isolamento de titularidade (anti-IDOR).
        """
        resolved_sandbox = cls.resolve_sandbox(user, sandbox)
        status_data = cls.get_payment_status(payment_id, sandbox=resolved_sandbox)
        if is_staff_user(user):
            return status_data

        ext_ref = status_data.get("external_reference") or ""
        ref_parts = ext_ref.split(":")
        owner_from_ref = ref_parts[1] if len(ref_parts) >= 2 else ""

        if owner_from_ref and owner_from_ref == user.username:
            if status_data.get("is_approved"):
                try:
                    cls._apply_approved_payment_status(
                        status_data, use_sandbox=resolved_sandbox
                    )
                except Exception as exc:
                    logger.warning(
                        f"[MercadoPago] Sync status->subscription falhou: {exc}"
                    )
            return status_data

        owns_locally = (
            Order.objects.filter(
                asaas_id=str(payment_id), username=user.username
            ).exists()
            or Subscription.objects.filter(
                payment_id=str(payment_id), username=user.username
            ).exists()
            or PremiumPurchase.objects.filter(
                asaas_payment_id=str(payment_id), username=user.username
            ).exists()
        )
        if owns_locally:
            if status_data.get("is_approved"):
                try:
                    cls._apply_approved_payment_status(
                        status_data, use_sandbox=resolved_sandbox
                    )
                except Exception as exc:
                    logger.warning(
                        f"[MercadoPago] Sync status->subscription falhou: {exc}"
                    )
            return status_data

        raise HttpError(403, "Acesso negado à consulta desta transação.")

    @classmethod
    def simulate_sandbox_approval(
        cls,
        user: User,
        *,
        plan_id: str = "monthly",
        payment_id: Optional[str] = None,
        preferred_due_day: Optional[int] = None,
    ) -> dict:
        """
        Permite simular aprovação de pagamento exclusivamente em ambiente Sandbox
        para testes locais sem webhook público.
        """
        cls.require_plans_beta_access(user)
        # Hardening: simulação de aprovação SÓ é permitida quando MP_SANDBOX_MODE=true
        # (nunca permite ativação simulada em produção, mesmo por staff)
        if not cls.is_sandbox_env_enabled():
            raise HttpError(
                403, "Simulação disponível somente com MP_SANDBOX_MODE=true."
            )

        clean_plan = (plan_id or "monthly").strip().lower()
        if clean_plan not in SUBSCRIPTION_PLANS:
            raise HttpError(400, "Plano de assinatura inválido.")

        with cls._payment_action_lock(user.username, "sandbox_simulate"):
            if preferred_due_day is not None:
                with transaction.atomic():
                    cls._save_user_subscription_pref(
                        user, preferred_due_day=preferred_due_day
                    )

            pay_id = str(payment_id or "").strip() or f"sbx_sim_{uuid.uuid4().hex[:12]}"
            sim_status = {
                "payment_id": pay_id,
                "status": "approved",
                "is_approved": True,
                "paid_amount": float(SUBSCRIPTION_PLANS[clean_plan]),
                "external_reference": f"PLAN:{user.username}:{clean_plan}",
                "sandbox": True,
            }
            applied = cls._apply_approved_payment_status(
                sim_status, use_sandbox=True, sandbox_simulated=True
            )
            details = cls.get_subscription_details(user)
            return {
                "ok": True,
                "simulated": True,
                "payment_id": pay_id,
                "already_processed": bool(applied.get("already_processed", False)),
                "message": "Pagamento Sandbox simulado e assinatura ativada!",
                **details,
            }

    @classmethod
    def _apply_approved_payment_status(
        cls,
        status_data: dict,
        *,
        use_sandbox: bool,
        sandbox_simulated: bool = False,
    ) -> dict:
        if not status_data.get("is_approved"):
            return {"ok": True, "status": status_data.get("status")}

        payment_id_str = str(status_data.get("payment_id") or "").strip()
        ext_ref = status_data.get("external_reference") or ""
        if ":" not in ext_ref:
            return {"ok": True, "ignored": True, "status": "approved"}

        parts = ext_ref.split(":")
        prefix = parts[0].strip().upper()
        username = parts[1].strip()
        target_id = parts[2].strip() if len(parts) > 2 else ""

        user = User.objects.filter(username=username).first()
        if not user:
            logger.warning(
                f"[MercadoPago] Usuário '{username}' não encontrado para pagamento {payment_id_str}."
            )
            return {"ok": True, "ignored": True, "status": "approved"}

        paid_amount = float(status_data.get("paid_amount") or 0.0)

        if prefix in ("PLAN", "SUB"):
            plan_key = (target_id or "monthly").lower()
            expected_price = SUBSCRIPTION_PLANS.get(plan_key, 49.90)
            if paid_amount < (expected_price - 0.5):
                logger.warning(
                    f"[MercadoPago] Pagamento insuficiente para plano {plan_key}: pago R${paid_amount}, esperado R${expected_price}"
                )
                return {"ok": True, "error": "underpaid"}

            duration_days = SUBSCRIPTION_PLAN_DURATIONS_DAYS.get(plan_key, 32)
            with transaction.atomic():
                if Subscription.objects.filter(payment_id=payment_id_str).exists():
                    logger.info(
                        f"[MercadoPago] Replay ignorado para assinatura payment_id={payment_id_str}."
                    )
                    return {"ok": True, "already_processed": True, "status": "approved"}

                locked_user = (
                    User.objects.select_for_update()
                    .filter(username=user.username)
                    .first()
                )
                prof = (
                    dict(locked_user.profile)
                    if (locked_user and isinstance(locked_user.profile, dict))
                    else {}
                )
                due_day = max(
                    1, min(28, int(prof.get("subscription_preferred_due_day") or 5))
                )
                Subscription.objects.create(
                    username=username,
                    plan_type=plan_key,
                    status="active",
                    payment_id=payment_id_str,
                    preferred_due_day=due_day,
                    expires_at=datetime.now(timezone.utc)
                    + timedelta(days=duration_days),
                )
                sub_meta = (
                    dict(prof.get("subscription_meta") or {})
                    if isinstance(prof.get("subscription_meta"), dict)
                    else {}
                )
                sub_meta.update(
                    {
                        "sandbox": bool(use_sandbox),
                        "sandbox_simulated": bool(sandbox_simulated),
                        "paid_amount": float(paid_amount),
                        "auto_renew": True,
                        "last_payment_id": payment_id_str,
                    }
                )
                prof["subscription_meta"] = sub_meta
                if locked_user:
                    locked_user.profile = prof
                    locked_user.is_premium_active = True
                    locked_user.save(update_fields=["profile", "is_premium_active"])
                else:
                    user.is_premium_active = True
                    user.save(update_fields=["is_premium_active"])

            logger.info(f"[MercadoPago] Assinatura ativada para aluno: {username}")

        elif prefix in ("HUB", "PREMIUM"):
            from apps.activities.models import PremiumContent

            item = PremiumContent.objects.filter(id=str(target_id)).first()
            if not item:
                logger.warning(
                    f"[MercadoPago] Material {target_id} não encontrado no webhook {payment_id_str}."
                )
                return {"ok": True, "error": "item_not_found"}

            role = getattr(user, "role", "student")
            expected_price = (
                float(item.price_students or item.price or 0.0)
                if role != "buyer"
                else float(item.price_buyers or item.price or 0.0)
            )
            if expected_price > 0 and paid_amount < (expected_price - 0.5):
                logger.warning(
                    f"[MercadoPago] Pagamento insuficiente para material {target_id}: pago R${paid_amount}, esperado R${expected_price}"
                )
                return {"ok": True, "error": "underpaid"}

            with transaction.atomic():
                if PremiumPurchase.objects.filter(
                    asaas_payment_id=payment_id_str
                ).exists():
                    logger.info(
                        f"[MercadoPago] Replay ignorado para compra Hub payment_id={payment_id_str}."
                    )
                    return {"ok": True, "already_processed": True, "status": "approved"}

                PremiumPurchase.objects.create(
                    username=username,
                    content_id=target_id,
                    status="confirmed",
                    asaas_payment_id=payment_id_str,
                )

                try:
                    Order.objects.filter(asaas_id=payment_id_str).update(
                        status="confirmed",
                        confirmed_at=datetime.now(timezone.utc),
                    )
                except Exception as ord_err:
                    logger.warning(
                        f"[MercadoPago] Erro ao atualizar status da order {payment_id_str}: {ord_err}"
                    )

            logger.info(f"[MercadoPago] Material {target_id} liberado para: {username}")

            try:
                from shared.cache import bump_cache_version
                from apps.notifications.realtime.websocket import notify_user

                bump_cache_version("public_hub_materials_ver")
                notify_user(
                    user.id,
                    "payment_status",
                    {
                        "type": "payment_status",
                        "status": "confirmed",
                        "payment_id": payment_id_str,
                        "content_id": str(target_id),
                        "title": item.title if item else "",
                    },
                )
            except Exception as ws_err:
                logger.warning(
                    f"[MercadoPago] Erro ao notificar WS/cache para {username}: {ws_err}"
                )

        return {"ok": True, "processed": True, "status": "approved"}

    @classmethod
    def process_webhook(cls, payload: dict, sandbox: Optional[bool] = None) -> dict:
        # Processa notificação do Mercado Pago de forma idempotente e atômica
        payment_id = payload.get("data", {}).get("id") or payload.get("id")
        if not payment_id and payload.get("resource"):
            payment_id = str(payload.get("resource", "")).split("/")[-1]

        if not payment_id:
            return {"ok": True, "ignored": True}

        payment_id_str = str(payment_id).strip()
        use_sandbox = cls.is_sandbox_env_enabled() if sandbox is None else sandbox
        status_data = cls.get_payment_status(payment_id_str, sandbox=use_sandbox)
        return cls._apply_approved_payment_status(status_data, use_sandbox=use_sandbox)
