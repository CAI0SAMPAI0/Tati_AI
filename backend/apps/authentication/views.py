import base64
import html as html_lib
import json
import logging
import os
import uuid
from urllib.parse import parse_qs, quote, urlencode

import requests
from django.conf import settings
from django.core.cache import cache
from django.http import HttpResponse
from django.shortcuts import redirect
from django.utils import timezone as django_timezone
from drf_spectacular.utils import OpenApiTypes, extend_schema
from rest_framework import status
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.authentication.authentication import JWTAuthentication, decode_token
from apps.authentication.models import User
from apps.authentication.security import verify_password
from apps.authentication.serializers import (
    ConsentSerializer,
    ForgotPasswordSerializer,
    GoogleAuthSerializer,
    LoginSerializer,
    PasswordResetProfileSerializer,
    ProfileUpdateSerializer,
    RefreshTokenSerializer,
    RegisterSerializer,
    ResetPasswordSerializer,
    TokenResponseSerializer,
    TwoFactorDisableSerializer,
    TwoFactorSendLoginSerializer,
    TwoFactorSetupConfirmSerializer,
    TwoFactorSetupSendSerializer,
    TwoFactorVerifyLoginSerializer,
    UserOutSerializer,
)
from apps.authentication.services import AuthService, is_allowed_frontend_origin
from apps.authentication.services.otp import TwoFactorService
from shared.app_config import (
    get_frontend_url,
    get_trusted_client_ip,
)
from shared.exceptions import DomainHttpError

logger = logging.getLogger(__name__)


def _get_google_redirect_uri(request) -> str:
    """
    Resolve a redirect_uri do Google OAuth2:
    1. Em dev local (`localhost` / `127.0.0.1`), usa `http://localhost:8000/auth/google/callback`.
    2. Se `GOOGLE_REDIRECT_URI` estiver explicitamente configurado (ex.: `https://tati-ai.vercel.app/auth/google/callback`,
       que o `frontend/src/router/index.ts` redireciona automaticamente para `${API_BASE}/auth/google/callback`),
       respeita o valor configurado para manter compatibilidade exata com o Google Cloud Console.
    3. Caso não esteja configurado, usa o host público real da requisição (ex.: `tati-ai-api.duckdns.org`)
       ou a URL base configurada (`API_URL` / `DOMAIN` / `BACKEND_BASE_URL`).
    """
    host = (request.headers.get("X-Forwarded-Host") or request.get_host() or "").strip()
    is_local = "localhost" in host or "127.0.0.1" in host
    if is_local:
        return "http://localhost:8000/auth/google/callback"

    explicit_redirect = (
        getattr(settings, "GOOGLE_REDIRECT_URI", "")
        or os.getenv("GOOGLE_REDIRECT_URI", "")
    ).strip()
    if explicit_redirect:
        return explicit_redirect

    public_host = (
        host
        if (
            host
            and "." in host
            and not host.startswith(("127.", "10.", "172.", "192.168."))
        )
        else ""
    )
    if public_host:
        return f"https://{public_host}/auth/google/callback"

    domain_env = (os.getenv("DOMAIN", "") or "").strip()
    backend_base = (
        getattr(settings, "API_URL", "")
        or getattr(settings, "BACKEND_BASE_URL", "")
        or os.getenv("API_URL", "")
        or (f"https://{domain_env}" if domain_env else "")
        or os.getenv("BACKEND_BASE_URL", "")
        or getattr(settings, "BACKEND_URL", "")
        or os.getenv("BACKEND_URL", "")
    ).strip()
    if backend_base:
        url = backend_base.rstrip("/")
        if not url.startswith(("http://", "https://")):
            url = f"https://{url}"
        if "localhost" not in url and not url.startswith("https://"):
            url = url.replace("http://", "https://", 1)
        return f"{url}/auth/google/callback"

    return f"https://{host}/auth/google/callback"


def _build_google_auth_data(request) -> tuple[str, str]:
    client_id = (
        getattr(settings, "GOOGLE_CLIENT_ID", "")
        or os.getenv("GOOGLE_CLIENT_ID", "")
        or os.getenv("NEXT_PUBLIC_GOOGLE_CLIENT_ID", "")
    )
    if not client_id:
        raise DomainHttpError(
            503, "Google OAuth não configurado no servidor. Configure GOOGLE_CLIENT_ID."
        )

    unique_id = str(uuid.uuid4())
    raw_origin = (
        (request.GET.get("origin") or "").strip()
        or (request.headers.get("Origin") or "").strip()
        or (request.headers.get("Referer") or "").strip()
    )
    origin = raw_origin if is_allowed_frontend_origin(raw_origin) else ""
    access = (request.GET.get("access") or "").strip()

    meta_payload = json.dumps({"u": unique_id, "o": origin, "a": access})
    meta_b64 = base64.urlsafe_b64encode(meta_payload.encode()).decode().rstrip("=")
    state = f"{unique_id}__{meta_b64}"

    cache.set(f"google_oauth_state_{state}", {"ready": False}, timeout=600)
    cache.set(f"google_oauth_state_{unique_id}", {"ready": False}, timeout=600)
    cache.set(
        f"google_oauth_origin_{state}",
        {"origin": origin, "access": access},
        timeout=600,
    )
    cache.set(
        f"google_oauth_origin_{unique_id}",
        {"origin": origin, "access": access},
        timeout=600,
    )

    redirect_uri = _get_google_redirect_uri(request)
    params = {
        "client_id": client_id,
        "response_type": "code",
        "scope": "openid email profile",
        "redirect_uri": redirect_uri,
        "state": state,
        "access_type": "offline",
        "prompt": "select_account",
    }
    auth_url = f"https://accounts.google.com/o/oauth2/v2/auth?{urlencode(params)}"
    return auth_url, state


def _record_user_heartbeat(user: User) -> dict:
    now = django_timezone.now()
    try:
        from apps.notifications.realtime.presence import PresenceService

        PresenceService.mark_http_active(user.username)
    except Exception as exc:
        logger.debug(f"[Heartbeat] Erro ao atualizar presença em cache: {exc}")
    try:
        User.objects.filter(username=user.username).update(updated_at=now)
    except Exception as exc:
        logger.debug(f"[Heartbeat] Erro ao atualizar presença no DB: {exc}")
    return {"ok": True, "active": True, "timestamp": now.isoformat()}


def _is_safe_avatar_url(val: str) -> bool:
    clean = (val or "").strip()
    if not clean:
        return True
    lower = clean.lower()
    if lower.startswith(("javascript:", "vbscript:", "data:text/html")):
        return False
    return lower.startswith(("https://", "http://", "/")) or lower.startswith(
        ("data:image/jpeg;", "data:image/png;", "data:image/webp;", "data:image/gif;")
    )


class LoginView(APIView):
    """
    Autentica usuário com username/email e senha.
    Aceita JSON (`application/json`) e Form URL-Encoded (`application/x-www-form-urlencoded`).
    """

    authentication_classes = []
    permission_classes = [AllowAny]
    parser_classes = [JSONParser, FormParser, MultiPartParser]

    @extend_schema(
        tags=["Auth"],
        request=LoginSerializer,
        responses={200: TokenResponseSerializer},
    )
    def post(self, request):
        username = None
        password = None

        data = request.data if isinstance(request.data, dict) else {}
        username = data.get("username") or data.get("identifier") or data.get("email")
        password = data.get("password")

        if (not username or not password) and request.POST:
            username = (
                username
                or request.POST.get("username")
                or request.POST.get("identifier")
                or request.POST.get("email")
            )
            password = password or request.POST.get("password")

        if (not username or not password) and request.body:
            try:
                body_str = request.body.decode("utf-8", errors="ignore").strip()
                if body_str.startswith("{"):
                    parsed = json.loads(body_str)
                    if isinstance(parsed, dict):
                        username = (
                            username
                            or parsed.get("username")
                            or parsed.get("identifier")
                            or parsed.get("email")
                        )
                        password = password or parsed.get("password")
                else:
                    parsed_qs = parse_qs(body_str)
                    u_list = (
                        parsed_qs.get("username")
                        or parsed_qs.get("identifier")
                        or parsed_qs.get("email")
                    )
                    p_list = parsed_qs.get("password")
                    if u_list and not username:
                        username = u_list[0]
                    if p_list and not password:
                        password = p_list[0]
            except Exception:
                pass

        if not username or not password:
            raise DomainHttpError(
                422, "Credenciais não fornecidas ou formato inválido."
            )

        res = AuthService.authenticate_user(
            {"username": str(username), "password": str(password)}
        )
        return Response(res, status=status.HTTP_200_OK)


class RegisterView(APIView):
    """Registro de nova conta de estudante ou comprador do Hub (status 201)."""

    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(
        tags=["Auth"],
        request=RegisterSerializer,
        responses={201: TokenResponseSerializer},
    )
    def post(self, request):
        serializer = RegisterSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        res = AuthService.register_student(dict(serializer.validated_data))
        return Response(res, status=status.HTTP_201_CREATED)


class ConsentView(APIView):
    """Registra consentimento LGPD v2.2 e autorização parental do usuário autenticado."""

    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=["Auth"],
        request=ConsentSerializer,
        responses={200: UserOutSerializer},
    )
    def post(self, request):
        serializer = ConsentSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        res = AuthService.record_user_consent(
            request.user, dict(serializer.validated_data)
        )
        return Response(res, status=status.HTTP_200_OK)


class GoogleAuthView(APIView):
    """
    Autenticação social via Google OAuth2 (Web popup ou mobile com id_token/access_token).
    Suporta retorno tanto de `TokenResponse` quanto de desafio 2FA (`requires_2fa: True`).
    """

    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(
        tags=["Auth"],
        request=GoogleAuthSerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        serializer = GoogleAuthSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        vd = serializer.validated_data
        res = AuthService.google_login(
            vd["credential"],
            vd.get("is_hub_only", False),
            access_token=vd.get("access_token"),
        )
        return Response(res, status=status.HTTP_200_OK)


class GoogleAuthUrlView(APIView):
    """Retorna URL OAuth do Google (JSON para AJAX ou redirect 302 para navegação direta)."""

    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(tags=["Auth"], responses={200: OpenApiTypes.OBJECT, 302: None})
    def get(self, request):
        auth_url, state = _build_google_auth_data(request)
        accept = (request.headers.get("Accept") or "").lower()
        sec_dest = (request.headers.get("Sec-Fetch-Dest") or "").lower()
        if (
            "text/html" in accept
            or sec_dest == "document"
            or "application/json" not in accept
        ):
            return redirect(auth_url)
        return Response({"url": auth_url, "state": state})


class GoogleLoginRedirectView(APIView):
    """Redireciona diretamente (HTTP 302) para a tela de login do Google OAuth."""

    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(tags=["Auth"], responses={302: None})
    def get(self, request):
        auth_url, _ = _build_google_auth_data(request)
        return redirect(auth_url)


class GoogleCallbackView(APIView):
    """Callback para redirecionamento do Google OAuth2 (retorna HTML com handshake seguro)."""

    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(
        tags=["Auth"], responses={200: OpenApiTypes.STR, 400: OpenApiTypes.STR}
    )
    def get(self, request):
        code = request.GET.get("code")
        state = request.GET.get("state")
        error = request.GET.get("error")

        if error or not state:
            return HttpResponse(
                "<h3>Erro na autenticação com o Google. Pode fechar esta janela.</h3>",
                status=400,
                content_type="text/html; charset=utf-8",
            )

        unique_id = state.split("__")[0] if "__" in state else state
        issued_origin = cache.get(f"google_oauth_origin_{state}") or cache.get(
            f"google_oauth_origin_{unique_id}"
        )
        cached_state = cache.get(f"google_oauth_state_{state}") or cache.get(
            f"google_oauth_state_{unique_id}"
        )
        if issued_origin is None and cached_state is None:
            return HttpResponse(
                "<h3>Estado OAuth inválido ou expirado. Inicie o login novamente.</h3>",
                status=400,
                content_type="text/html; charset=utf-8",
            )

        if cached_state and cached_state.get("ready") and cached_state.get("jwt"):
            jwt_token = cached_state["jwt"]
            refresh_token_val = cached_state.get("refresh_token", "")
            user_dict = cached_state["user"]
        else:
            if not code:
                return HttpResponse(
                    "<h3>Código de autorização não fornecido pelo Google.</h3>",
                    status=400,
                    content_type="text/html; charset=utf-8",
                )

            client_id = (
                getattr(settings, "GOOGLE_CLIENT_ID", "")
                or os.getenv("GOOGLE_CLIENT_ID", "")
                or os.getenv("NEXT_PUBLIC_GOOGLE_CLIENT_ID", "")
            )
            client_secret = getattr(settings, "GOOGLE_CLIENT_SECRET", "") or os.getenv(
                "GOOGLE_CLIENT_SECRET", ""
            )
            redirect_uri = _get_google_redirect_uri(request)

            resp = requests.post(
                "https://oauth2.googleapis.com/token",
                data={
                    "code": code,
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "redirect_uri": redirect_uri,
                    "grant_type": "authorization_code",
                },
                timeout=10,
            )
            if not resp.ok:
                logger.error(
                    f"[Google OAuth] Falha ao trocar código ({resp.status_code}): {resp.text}"
                )
                retry_cache = cache.get(f"google_oauth_state_{state}")
                if not retry_cache and "__" in state:
                    retry_cache = cache.get(
                        f"google_oauth_state_{state.split('__')[0]}"
                    )
                if retry_cache and retry_cache.get("ready") and retry_cache.get("jwt"):
                    jwt_token = retry_cache["jwt"]
                    refresh_token_val = retry_cache.get("refresh_token", "")
                    user_dict = retry_cache["user"]
                else:
                    return HttpResponse(
                        "<h3>Falha ao trocar código com o Google. Pode fechar esta janela ou tentar novamente.</h3>",
                        status=400,
                        content_type="text/html; charset=utf-8",
                    )
            else:
                tokens = resp.json()
                id_token_str = tokens.get("id_token") or ""
                access_token_str = tokens.get("access_token") or ""
                if not id_token_str and not access_token_str:
                    return HttpResponse(
                        "<h3>Token de identidade não retornado pelo Google. Pode fechar esta janela.</h3>",
                        status=400,
                        content_type="text/html; charset=utf-8",
                    )

                origin_meta_tmp = issued_origin or {}
                is_hub_req = origin_meta_tmp.get("access") == "hub"
                token_res = AuthService.google_login(
                    credential=id_token_str or access_token_str,
                    is_hub_only=is_hub_req,
                    access_token=access_token_str,
                )
                if isinstance(token_res, dict) and token_res.get("requires_2fa"):
                    raw_2fa_origin = (origin_meta_tmp or {}).get("origin")
                    target_front = (
                        raw_2fa_origin
                        if is_allowed_frontend_origin(raw_2fa_origin)
                        else get_frontend_url()
                    )
                    ch_params = {
                        "challenge_token": str(token_res.get("challenge_token") or ""),
                        "preferred_channel": str(token_res.get("preferred_channel") or "email"),
                        "has_email": "1" if token_res.get("has_email") else "0",
                        "has_whatsapp": "1" if token_res.get("has_whatsapp") else "0",
                    }
                    if token_res.get("masked_email"):
                        ch_params["masked_email"] = str(token_res["masked_email"])
                    if token_res.get("masked_whatsapp"):
                        ch_params["masked_whatsapp"] = str(token_res["masked_whatsapp"])
                    cache.set(
                        f"google_oauth_state_{state}",
                        {"ready": True, "requires_2fa": True, **token_res},
                        timeout=300,
                    )
                    target_2fa_url = (
                        f"{target_front.rstrip('/')}/login?{urlencode(ch_params)}"
                    )
                    return HttpResponse(
                        f"<script>window.location.replace({json.dumps(target_2fa_url)});</script>",
                        content_type="text/html; charset=utf-8",
                    )
                user_dict = token_res["user"]
                jwt_token = token_res["access_token"]
                refresh_token_val = token_res.get("refresh_token") or ""

                cache_data = {
                    "ready": True,
                    "jwt": jwt_token,
                    "refresh_token": refresh_token_val,
                    "user": user_dict,
                }
                cache.set(f"google_oauth_state_{state}", cache_data, timeout=600)
                if "__" in state:
                    cache.set(
                        f"google_oauth_state_{state.split('__')[0]}",
                        cache_data,
                        timeout=600,
                    )

        origin_meta = issued_origin or {}
        raw_origin = origin_meta.get("origin")
        frontend_origin = raw_origin if is_allowed_frontend_origin(raw_origin) else ""
        is_hub = (
            origin_meta.get("access") == "hub"
            or bool(user_dict.get("is_hub_only"))
            or user_dict.get("role") == "buyer"
        )
        if not frontend_origin:
            frontend_origin = get_frontend_url()

        safe_user = {
            "id": str(user_dict.get("id") or user_dict.get("username") or ""),
            "username": str(user_dict.get("username") or ""),
            "email": str(user_dict.get("email") or ""),
            "name": str(user_dict.get("name") or user_dict.get("username") or ""),
            "role": str(user_dict.get("role") or "student"),
            "level": str(user_dict.get("level") or "A1"),
            "is_hub_only": bool(user_dict.get("is_hub_only", False)),
        }
        safe_user_json = json.dumps(safe_user)
        hub_param = "&access=hub" if is_hub else ""
        refresh_param = (
            f"&refresh_token={refresh_token_val}" if refresh_token_val else ""
        )
        redirect_target = (
            f"{frontend_origin.rstrip('/')}/login?token={jwt_token}{refresh_param}"
            f"&user={quote(safe_user_json)}{hub_param}"
        )

        def _js_safe(value) -> str:
            return (
                json.dumps(value)
                .replace("<", "\\u003c")
                .replace(">", "\\u003e")
                .replace("&", "\\u0026")
            )

        html = f"""<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8"/>
    <meta name="viewport" content="width=device-width, initial-scale=1.0"/>
    <title>Autenticado com sucesso</title>
</head>
<body style="font-family:sans-serif;background:#0f1015;color:#fff;display:flex;flex-direction:column;align-items:center;justify-content:center;height:100vh;margin:0;text-align:center;">
    <h2>Autenticado com sucesso!</h2>
    <p style="color:#9ca3af;">Redirecionando para o aplicativo...</p>
    <a href="{html_lib.escape(redirect_target, quote=True)}" style="margin-top:16px;padding:12px 24px;background:#8b5cf6;color:#fff;text-decoration:none;border-radius:12px;">Entrar Agora</a>
    <script>
        try {{
            localStorage.setItem('token', {_js_safe(jwt_token)});
            localStorage.setItem('refresh_token', {_js_safe(refresh_token_val)});
            localStorage.setItem('user', {_js_safe(safe_user_json)});
            var sec = window.location.protocol === 'https:' ? '; Secure' : '';
            document.cookie = 'auth_token=' + encodeURIComponent({_js_safe(jwt_token)}) + '; path=/; max-age=7776000; SameSite=Lax' + sec;
            document.cookie = 'token=' + encodeURIComponent({_js_safe(jwt_token)}) + '; path=/; max-age=7776000; SameSite=Lax' + sec;
        }} catch(e) {{}}
        try {{
            if (window.flutter_inappwebview) {{
                window.flutter_inappwebview.callHandler('onUserLogin', {{
                    username: {_js_safe(safe_user["username"])},
                    token: {_js_safe(jwt_token)}
                }});
            }}
        }} catch(e) {{}}
        try {{
            if (window.opener) {{
                window.opener.postMessage({{ type: 'GOOGLE_AUTH_SUCCESS', token: {_js_safe(jwt_token)}, refreshToken: {_js_safe(refresh_token_val)}, user: {_js_safe(safe_user)} }}, {_js_safe(frontend_origin)});
                window.close();
            }}
        }} catch(e) {{}}
        setTimeout(function() {{ window.location.replace({_js_safe(redirect_target)}); }}, 50);
    </script>
</body>
</html>"""
        return HttpResponse(html, content_type="text/html; charset=utf-8")


class GooglePollView(APIView):
    """Polling de uso único para app mobile confirmar login Google."""

    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(tags=["Auth"], responses={200: OpenApiTypes.OBJECT})
    def get(self, request, state: str):
        cache_key = f"google_oauth_state_{state}"
        data = cache.get(cache_key)
        if not data:
            return Response({"ready": False})
        if data.get("ready"):
            cache.delete(cache_key)
            if "__" in state:
                cache.delete(f"google_oauth_state_{state.split('__')[0]}")
        return Response(data)


class RefreshTokenView(APIView):
    """Renova o Access Token utilizando um Refresh Token válido."""

    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(
        tags=["Auth"],
        request=RefreshTokenSerializer,
        responses={200: TokenResponseSerializer},
    )
    def post(self, request):
        serializer = RefreshTokenSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        res = AuthService.refresh_access_token(
            serializer.validated_data["refresh_token"]
        )
        return Response(res)


class ForgotPasswordView(APIView):
    """Solicitação de recuperação de senha com envio de e-mail e token."""

    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(
        tags=["Auth"],
        request=ForgotPasswordSerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        serializer = ForgotPasswordSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        vd = serializer.validated_data
        candidate_base = (vd.get("base_url") or "").strip() or (
            request.headers.get("Origin") or ""
        ).strip()
        res = AuthService.process_forgot_password(
            vd["identifier"], base_url=candidate_base
        )
        return Response(res)


class ResetPasswordView(APIView):
    """Redefinição de senha com token seguro."""

    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(
        tags=["Auth"],
        request=ResetPasswordSerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        serializer = ResetPasswordSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        vd = serializer.validated_data
        res = AuthService.reset_password_with_token(vd["token"], vd["new_password"])
        return Response(res)


class PasswordResetProfileView(APIView):
    """Atualiza senha no perfil exigindo current_password e rotacionando token_version."""

    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=["Auth"],
        request=PasswordResetProfileSerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        serializer = PasswordResetProfileSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        vd = serializer.validated_data
        new_password = vd.get("new_password") or ""
        current_password = vd.get("current_password")

        if len(new_password) < 6:
            raise DomainHttpError(400, "A senha deve conter no mínimo 6 caracteres.")

        user = request.user
        full_user = User.objects.filter(username=user.username).first() or user
        has_existing_password = bool(
            full_user.password
            and full_user.password != "google_authenticated"
            and full_user.has_usable_password()
        )
        if has_existing_password:
            if not current_password or not verify_password(
                current_password, full_user.password
            ):
                raise DomainHttpError(400, "Senha atual inválida ou não informada.")

        prof = dict(full_user.profile) if isinstance(full_user.profile, dict) else {}
        prof["token_version"] = int(prof.get("token_version") or 0) + 1
        full_user.profile = prof
        full_user.set_password(new_password)
        full_user.save(update_fields=["password", "profile"])
        token_res = AuthService.build_token_response(full_user)
        return Response(
            {
                "ok": True,
                "message": "Senha atualizada com sucesso.",
                "detail": "Senha alterada.",
                "access_token": token_res["access_token"],
                "refresh_token": token_res["refresh_token"],
            }
        )


class AuthMeView(APIView):
    """Retorna os dados do usuário autenticado no token."""

    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(tags=["Auth"], responses={200: UserOutSerializer})
    def get(self, request):
        return Response(AuthService._build_user_out(request.user))


class PresenceOfflineView(APIView):
    """Recebe beacon rápido do navegador ao fechar aba (`navigator.sendBeacon`)."""

    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(tags=["Auth"], request=None, responses={200: OpenApiTypes.OBJECT})
    def post(self, request):
        try:
            body = json.loads(request.body.decode("utf-8")) if request.body else {}
            auth_header = (request.headers.get("Authorization") or "").strip()
            token = (
                auth_header[7:].strip()
                if auth_header.lower().startswith("bearer ")
                else str(body.get("token") or "").strip()
            )
            payload = decode_token(token) if token else None
            if (
                payload
                and payload.get("type") != "refresh"
                and payload.get("token_type") != "hub_page_view"
            ):
                username = payload.get("sub")
                if username:
                    from apps.notifications.realtime.presence import PresenceService

                    PresenceService.force_offline(username)
        except Exception as exc:
            logger.debug(f"[PresenceBeacon] Erro: {exc}")
        return Response({"ok": True})


class HeartbeatView(APIView):
    """Heartbeat periódico para manter status Online (`/auth/heartbeat` e `/profile/heartbeat`)."""

    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(tags=["Auth"], request=None, responses={200: OpenApiTypes.OBJECT})
    def post(self, request):
        return Response(_record_user_heartbeat(request.user))


class TwoFactorStatusView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(tags=["Auth"], responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        return Response(TwoFactorService.get_config(request.user))


class TwoFactorSetupSendView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=["Auth"],
        request=TwoFactorSetupSendSerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        serializer = TwoFactorSetupSendSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        vd = serializer.validated_data
        return Response(
            TwoFactorService.send_setup_code(
                user=request.user,
                channel=vd["channel"],
                whatsapp_number=vd.get("whatsapp_number"),
                preferred_channel=vd.get("preferred_channel", "email"),
                client_ip=get_trusted_client_ip(request),
            )
        )


class TwoFactorSetupConfirmView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=["Auth"],
        request=TwoFactorSetupConfirmSerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        serializer = TwoFactorSetupConfirmSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        vd = serializer.validated_data
        return Response(
            TwoFactorService.confirm_setup_code(request.user, vd["otp_id"], vd["code"])
        )


class TwoFactorDisableView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=["Auth"],
        request=TwoFactorDisableSerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        serializer = TwoFactorDisableSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        return Response(
            TwoFactorService.disable_2fa(
                request.user, serializer.validated_data["current_password"]
            )
        )


class TwoFactorLoginSendView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(
        tags=["Auth"],
        request=TwoFactorSendLoginSerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        serializer = TwoFactorSendLoginSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        vd = serializer.validated_data
        return Response(
            TwoFactorService.send_login_code(
                challenge_token=vd["challenge_token"],
                channel=vd["channel"],
                client_ip=get_trusted_client_ip(request),
            )
        )


class TwoFactorLoginVerifyView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(
        tags=["Auth"],
        request=TwoFactorVerifyLoginSerializer,
        responses={200: TokenResponseSerializer},
    )
    def post(self, request):
        serializer = TwoFactorVerifyLoginSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        vd = serializer.validated_data
        user = TwoFactorService.verify_login_code(vd["otp_id"], vd["code"])
        try:
            User.objects.filter(username=user.username).update(
                updated_at=django_timezone.now()
            )
        except Exception:
            pass
        return Response(AuthService.build_token_response(user))


_SAFE_PROFILE_DICT_KEYS = {
    "responsible_email",
    "whatsapp_number",
    "allow_whatsapp_notifications",
    "allow_email_notifications",
    "email_notification_categories",
    "occupation",
    "focus",
    "preferred_accent",
    "accent",
    "autoplay_chat_audio",
    "audio_speed",
    "translation_mode",
    "word_tooltip",
    "send_with_enter",
    "notification_preferences",
    "nickname",
    "native_language",
    "theme",
    "bio",
}


class ProfileView(APIView):
    """Consulta, atualização (PUT/PATCH) e exclusão LGPD (DELETE) do perfil autenticado."""

    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(tags=["Profile"], responses={200: UserOutSerializer})
    def get(self, request):
        user = request.user
        try:
            User.objects.filter(username=user.username).update(
                updated_at=django_timezone.now()
            )
        except Exception as exc:
            logger.debug(f"[Profile] Erro ao atualizar updated_at: {exc}")
        return Response(AuthService._build_user_out(user))

    def _update(self, request):
        serializer = ProfileUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        update_data = dict(serializer.validated_data)

        user: User = request.user
        profile_dict = dict(user.profile) if isinstance(user.profile, dict) else {}
        fields_to_save: set[str] = {"profile", "updated_at"}
        prev_phone = user.phone

        for subfield in (
            "responsible_email",
            "whatsapp_number",
            "allow_whatsapp_notifications",
            "allow_email_notifications",
            "email_notification_categories",
            "occupation",
            "focus",
            "preferred_accent",
            "accent",
            "autoplay_chat_audio",
            "audio_speed",
            "translation_mode",
            "word_tooltip",
            "send_with_enter",
            "notification_preferences",
        ):
            if subfield in update_data and update_data[subfield] is not None:
                val = update_data[subfield]
                if subfield == "whatsapp_number":
                    if val:
                        clean_phone = "".join(c for c in str(val) if c.isdigit())
                        if (
                            clean_phone
                            and len(clean_phone) in (10, 11)
                            and not clean_phone.startswith("55")
                        ):
                            clean_phone = f"55{clean_phone}"
                        user.phone = clean_phone
                        profile_dict[subfield] = clean_phone
                    else:
                        user.phone = None
                        profile_dict[subfield] = ""
                else:
                    profile_dict[subfield] = val
                    if subfield == "accent":
                        profile_dict["preferred_accent"] = val

        if user.phone and not profile_dict.get("whatsapp_number"):
            profile_dict["whatsapp_number"] = user.phone
        elif profile_dict.get("whatsapp_number") and not user.phone:
            user.phone = profile_dict["whatsapp_number"]

        if "profile" in update_data and isinstance(update_data["profile"], dict):
            for k, v in update_data["profile"].items():
                if k in _SAFE_PROFILE_DICT_KEYS:
                    profile_dict[k] = v

        if (
            profile_dict.get("allow_email_notifications")
            or profile_dict.get("allow_whatsapp_notifications")
            or any(
                bool(v)
                for v in (
                    profile_dict.get("email_notification_categories") or {}
                ).values()
            )
        ):
            profile_dict["notifications_disabled"] = False

        user.profile = profile_dict
        if user.phone != prev_phone:
            fields_to_save.add("phone")

        if "email" in update_data and update_data["email"] is not None:
            new_email = str(update_data["email"]).strip().lower()
            if new_email and (
                "@" not in new_email or "." not in new_email.split("@")[-1]
            ):
                raise DomainHttpError(400, "E-mail inválido.")
            if new_email and new_email != (user.email or "").strip().lower():
                if (
                    new_email in getattr(settings, "SUPERADMIN_EMAILS", [])
                    and not user.is_superuser
                ):
                    raise DomainHttpError(
                        403, "Este e-mail não pode ser atribuído ao perfil."
                    )
                if (
                    User.objects.filter(email__iexact=new_email)
                    .exclude(username=user.username)
                    .exists()
                ):
                    raise DomainHttpError(
                        409, "Este e-mail já está em uso por outra conta."
                    )
                user.email = new_email
                fields_to_save.add("email")
                if isinstance(profile_dict.get("two_factor"), dict):
                    tf_cfg = dict(profile_dict["two_factor"])
                    tf_cfg["email"] = new_email
                    profile_dict["two_factor"] = tf_cfg
                    user.profile = profile_dict

        if "avatar_url" in update_data and update_data["avatar_url"] is not None:
            if not _is_safe_avatar_url(str(update_data["avatar_url"])):
                raise DomainHttpError(400, "URL de avatar inválida.")

        for field in (
            "name",
            "nickname",
            "level",
            "avatar_url",
            "native_language",
            "timezone",
            "phone",
        ):
            if field in update_data and update_data[field] is not None:
                if hasattr(user, field):
                    setattr(user, field, update_data[field])
                    if field in ("name", "level", "phone"):
                        fields_to_save.add(field)
                    elif field == "timezone":
                        fields_to_save.add("streak_data")

        user.save(update_fields=[f for f in fields_to_save if hasattr(user, f)])
        return Response(AuthService._build_user_out(user))

    @extend_schema(
        tags=["Profile"],
        request=ProfileUpdateSerializer,
        responses={200: UserOutSerializer},
    )
    def put(self, request):
        return self._update(request)

    @extend_schema(
        tags=["Profile"],
        request=ProfileUpdateSerializer,
        responses={200: UserOutSerializer},
    )
    def patch(self, request):
        return self._update(request)

    @extend_schema(tags=["Profile"], responses={200: OpenApiTypes.OBJECT})
    def delete(self, request):
        from apps.dashboard.services import DashboardService

        return Response(DashboardService.delete_student(request.user.username))


class ProfileAvatarView(APIView):
    """Salva foto de perfil enviada pelo aluno (<= 2 MB, JPG/PNG/WEBP/GIF)."""

    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser]

    @extend_schema(tags=["Profile"], request=None, responses={200: OpenApiTypes.OBJECT})
    def post(self, request):
        uploaded = request.FILES.get("file")
        if not uploaded:
            raise DomainHttpError(400, "Arquivo de imagem obrigatório.")

        allowed_mimes = {"image/jpeg", "image/png", "image/webp", "image/gif"}
        mime = (
            (getattr(uploaded, "content_type", "") or "").lower().split(";")[0].strip()
        )
        if mime not in allowed_mimes:
            raise DomainHttpError(
                400, "Formato de imagem inválido. Envie JPG, PNG, WEBP ou GIF."
            )

        max_bytes = 2 * 1024 * 1024
        content = uploaded.read(max_bytes + 1)
        if not content:
            raise DomainHttpError(400, "Arquivo vazio.")
        if len(content) > max_bytes:
            raise DomainHttpError(413, "A foto de perfil deve ter no máximo 2 MB.")

        b64 = base64.b64encode(content).decode("utf-8")
        data_uri = f"data:{mime};base64,{b64}"
        user: User = request.user
        user.avatar_url = data_uri
        user.save(update_fields=["profile", "updated_at"])
        return Response({"avatar_url": user.avatar_url})
