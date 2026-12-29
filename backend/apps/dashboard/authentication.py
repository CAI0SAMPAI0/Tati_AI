import hmac
from typing import Optional

from rest_framework import authentication, exceptions

from apps.authentication.authentication import authenticate_access_token
from apps.authentication.models import User
from shared.exceptions import DomainHttpError


def resolve_hermes_profile_staff(
    profile_req: str, default_role_order: str = "tatiana"
) -> Optional[User]:
    """Resolve a conta staff isolada correspondente ao perfil Hermes solicitado."""
    from shared.hermes_service import HermesAgentService

    req = (profile_req or default_role_order).strip().lower()
    candidates = list(
        User.objects.filter(role__in=["programador", "professor", "teacher", "admin"])
    )
    for u in candidates:
        try:
            if HermesAgentService._resolve_profile_name(u) == req:
                return u
        except Exception:
            continue

    if req in ("professor", "teacher", "tatiana"):
        return (
            User.objects.filter(role__in=["professor", "teacher"])
            .order_by("username")
            .first()
            or User.objects.filter(role__in=["programador", "admin"])
            .order_by("username")
            .first()
        )

    return (
        User.objects.filter(role__in=["programador", "admin"])
        .order_by("username")
        .first()
        or User.objects.filter(role__in=["professor", "teacher"])
        .order_by("username")
        .first()
    )


def _extract_hermes_key(request) -> str:
    auth_hdr = (request.headers.get("Authorization") or "").strip()
    if auth_hdr.lower().startswith("bearer "):
        return auth_hdr[7:].strip()
    return (request.headers.get("X-Hermes-Key") or "").strip()


class HermesAPIKeyAuthentication(authentication.BaseAuthentication):
    """
    Autenticação estrita via `HERMES_API_KEY` para `/dashboard/config/hermes/mcp` e
    `/dashboard/config/hermes/tool-bridge` (chamados pelo Hermes em produção).
    """

    keyword = "Bearer"
    default_profile = "programador"

    def authenticate_header(self, request) -> str:
        return self.keyword

    def authenticate(self, request):
        from shared.hermes_service import HermesAgentService

        expected_key = HermesAgentService._get_api_key()
        if not expected_key:
            raise DomainHttpError(
                503, "HERMES_API_KEY is not configured on the server."
            )

        provided_key = _extract_hermes_key(request)
        if not provided_key or not hmac.compare_digest(provided_key, expected_key):
            raise exceptions.AuthenticationFailed("Invalid Hermes API key.")

        profile_req = (
            str(
                request.headers.get("X-Hermes-Profile")
                or request.GET.get("profile")
                or self.default_profile
            )
            .strip()
            .lower()
        )
        staff_user = resolve_hermes_profile_staff(
            profile_req, default_role_order=self.default_profile
        )
        if not staff_user:
            raise DomainHttpError(
                404, f"No Tati_AI staff account found for profile '{profile_req}'."
            )
        return (staff_user, "hermes_api_key")


class HermesOrStaffAuthentication(authentication.BaseAuthentication):
    """
    Autenticação para `/agent/*`:
    1. Aceita `Authorization: Bearer <HERMES_API_KEY>` ou `X-Hermes-Key` (+ `X-Hermes-Profile`, default `tatiana`).
    2. Fallback para JWT válido de usuário staff (`professor`, `teacher`, `programador`, `admin`).
    """

    keyword = "Bearer"
    default_profile = "tatiana"

    def authenticate_header(self, request) -> str:
        return self.keyword

    def authenticate(self, request):
        from shared.hermes_service import HermesAgentService

        expected_key = HermesAgentService._get_api_key()
        provided_key = _extract_hermes_key(request)

        if (
            expected_key
            and provided_key
            and hmac.compare_digest(provided_key, expected_key)
        ):
            profile_req = (
                str(
                    request.headers.get("X-Hermes-Profile")
                    or request.GET.get("profile")
                    or self.default_profile
                )
                .strip()
                .lower()
            )
            staff = resolve_hermes_profile_staff(
                profile_req, default_role_order=self.default_profile
            )
            if not staff:
                raise DomainHttpError(
                    404,
                    f"Nenhuma conta staff encontrada para o perfil '{profile_req}'.",
                )
            return (staff, "hermes_api_key")

        # Fallback: JWT de conta staff do Dashboard
        auth_hdr = (request.headers.get("Authorization") or "").strip()
        if auth_hdr.lower().startswith("bearer "):
            token = auth_hdr[7:].strip()
            user_obj = authenticate_access_token(token)
            if user_obj and str(getattr(user_obj, "role", "")).lower() in (
                "professor",
                "teacher",
                "programador",
                "admin",
            ):
                return (user_obj, token)

        raise exceptions.AuthenticationFailed(
            "Chave de API inválida. Envie Authorization: Bearer <HERMES_API_KEY>."
        )


try:
    from drf_spectacular.extensions import OpenApiAuthenticationExtension

    class HermesAPIKeyAuthScheme(OpenApiAuthenticationExtension):
        target_class = "apps.dashboard.authentication.HermesAPIKeyAuthentication"
        name = "HermesKeyAuth"

        def get_security_definition(self, auto_schema):
            return {"type": "apiKey", "in": "header", "name": "X-Hermes-Key"}

    class HermesOrStaffAuthScheme(OpenApiAuthenticationExtension):
        target_class = "apps.dashboard.authentication.HermesOrStaffAuthentication"
        name = "HermesOrStaffAuth"

        def get_security_definition(self, auto_schema):
            return {
                "type": "http",
                "scheme": "bearer",
                "bearerFormat": "JWT / HERMES_API_KEY",
            }

except Exception:
    pass
