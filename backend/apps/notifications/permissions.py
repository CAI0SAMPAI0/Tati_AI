import hmac
import logging
import os

from rest_framework.permissions import BasePermission

from shared.app_config import is_staff_user
from shared.exceptions import DomainHttpError

logger = logging.getLogger(__name__)


class IsCronTokenOrStaff(BasePermission):
    """
    Autoriza execução de webhooks de cron exclusivamente quando:
    1. O caller é usuário staff autenticado via JWT, OU
    2. O header `X-Cron-Token`, `X-Cron-Secret` ou `Authorization: Bearer <token>`
       corresponde em tempo constante (`hmac.compare_digest`) a `CRON_TOKEN` / `CRON_SECRET`.
    """

    message = "Acesso não autorizado ao webhook de cron."

    def has_permission(self, request, view) -> bool:
        user = getattr(request, "user", None)
        if user and getattr(user, "is_authenticated", False) and is_staff_user(user):
            return True

        expected = (os.getenv("CRON_TOKEN") or os.getenv("CRON_SECRET") or "").strip()
        if not expected:
            logger.error("[Cron] CRON_TOKEN ou CRON_SECRET não configurado.")
            raise DomainHttpError(403, self.message)

        token = (
            request.headers.get("X-Cron-Token")
            or request.headers.get("x-cron-token")
            or request.headers.get("X-Cron-Secret")
            or request.headers.get("x-cron-secret")
            or ""
        ).strip()
        if token and hmac.compare_digest(token, expected):
            return True

        auth_header = (request.headers.get("Authorization") or "").strip()
        if auth_header.startswith("Bearer "):
            bearer_token = auth_header[7:].strip()
            if bearer_token and hmac.compare_digest(bearer_token, expected):
                return True

        raise DomainHttpError(403, self.message)
