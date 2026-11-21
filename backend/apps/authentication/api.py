import os
import json
import logging
from typing import Any, Dict, Optional, Union
from urllib.parse import parse_qs
from ninja import Router, File, UploadedFile
from django.http import HttpRequest
from django.utils import timezone as django_timezone
from .models import User
from ninja.errors import HttpError
from .otp_service import TwoFactorService

logger = logging.getLogger(__name__)

from .schemas import (
    RegisterInput,
    LoginInput,
    GoogleAuthInput,
    RefreshTokenInput,
    ForgotPasswordInput,
    ResetPasswordInput,
    TokenResponse,
    UserOut,
    ProfileUpdateInput,
    ConsentInput,
    TwoFactorDisableInput,
    TwoFactorSendLoginInput,
    TwoFactorSetupConfirmInput,
    TwoFactorSetupSendInput,
    TwoFactorVerifyLoginInput,
)
from .services import AuthService
from .security import auth_required

auth_router = Router(tags=["Auth"])
profile_router = Router(tags=["Profile"])


#    AUTH ENDPOINTS                                                    


@auth_router.post("/login", response=Union[TokenResponse, Dict[str, Any]])
@auth_router.post("/login/", response=Union[TokenResponse, Dict[str, Any]])
@auth_router.post("/login_form", response=Union[TokenResponse, Dict[str, Any]])
@auth_router.post("/login_form/", response=Union[TokenResponse, Dict[str, Any]])
def login(request: HttpRequest):
    """
    Autentica usuário com username/email e senha.
    Aceita JSON (application/json) e Form URL-Encoded (apiPostForm).
    """
    username = None
    password = None
    # 1. Tenta POST form data nativo do Django
    if not username or not password:
        if request.POST:
            username = request.POST.get("username") or request.POST.get("identifier")
            password = request.POST.get("password")

    # 2. Tenta decodificar body (JSON ou URL-Encoded)
    if not username or not password:
        try:
            body_bytes = request.body
            if body_bytes:
                body_str = body_bytes.decode("utf-8", errors="ignore").strip()
                if body_str.startswith("{"):
                    data = json.loads(body_str)
                    if isinstance(data, dict):
                        username = (
                            data.get("username")
                            or data.get("identifier")
                            or data.get("email")
                        )
                        password = data.get("password")
                else:
                    parsed = parse_qs(body_str)
                    u_list = (
                        parsed.get("username")
                        or parsed.get("identifier")
                        or parsed.get("email")
                    )
                    p_list = parsed.get("password")
                    if u_list:
                        username = u_list[0]
                    if p_list:
                        password = p_list[0]
        except Exception:
            pass

    if not username or not password:
        print(
            f"[Auth API] Credenciais incompletas recebidas: username={username}, has_password={bool(password)}"
        )
        raise HttpError(422, "Credenciais não fornecidas ou formato inválido.")

    print(f"[Auth API] Processando login para '{username}'")
    auth_payload = LoginInput(username=username, password=password)
    # return AuthService.authenticate_user(auth_payload)
    res = AuthService.authenticate_user(auth_payload)
    if isinstance(res, dict):
        return res
    return res.model_dump() if hasattr(res, "model_dump") else res.dict()


@auth_router.post("/register", response={201: TokenResponse})
def register(request: HttpRequest, payload: RegisterInput):
    """
    Registro de nova conta de estudante da Teacher Tati.
    """
    res = AuthService.register_student(payload)
    return 201, res


@auth_router.post("/consent", response=UserOut, auth=auth_required)
def record_consent(request: HttpRequest, payload: ConsentInput):
    """
    Registra o consentimento LGPD v2.2 e autorização parental de um usuário logado.
    """
    user: User = request.auth
    return AuthService.record_user_consent(user, payload)


@auth_router.post("/google", response=TokenResponse)
def google_auth(request: HttpRequest, payload: GoogleAuthInput):
    """
    Autenticação social via Google OAuth2 (Web popup ou mobile com id_token).
    """
    return AuthService.google_login(payload.credential, payload.is_hub_only, access_token=payload.access_token)


def _get_google_redirect_uri(request: HttpRequest) -> str:
    from django.conf import settings
    import os

    # 1. Requisição local (localhost / 127.0.0.1) - o Google Cloud Console requer exatamente http://localhost:8000/auth/google/callback
    host = request.headers.get("X-Forwarded-Host") or request.get_host()
    is_local = "localhost" in host or "127.0.0.1" in host
    if is_local:
        return "http://localhost:8000/auth/google/callback"

    explicit_redirect = (
        getattr(settings, "GOOGLE_REDIRECT_URI", "")
        or os.getenv("GOOGLE_REDIRECT_URI", "")
    ).strip()
    if explicit_redirect:
        return explicit_redirect

    # 2. Em ambiente de hospedagem/produção, prioriza a URL base configurada
    backend_base = (
        getattr(settings, "BACKEND_BASE_URL", "")
        or os.getenv("BACKEND_BASE_URL", "")
        or getattr(settings, "BACKEND_URL", "")
        or os.getenv("BACKEND_URL", "")
    )
    if backend_base:
        url = backend_base.rstrip("/")
        if not url.startswith("http://") and not url.startswith("https://"):
            url = f"https://{url}"
        if "localhost" not in url and not url.startswith("https://"):
            url = url.replace("http://", "https://")
        return f"{url}/auth/google/callback"

    proto = "https"
    return f"{proto}://{host}/auth/google/callback"


def _is_allowed_frontend_origin(origin: str) -> bool:
    """
    Valida rigorosamente se a origem informada pertence ao ecossistema oficial da plataforma,
    prevenindo ataques de Open Redirect e vazamento de tokens OAuth2.
    Utiliza configurações dinâmicas de ambiente (FRONTEND_URL, CORS_ALLOWED_ORIGINS,
    CORS_ALLOWED_ORIGIN_REGEXES e ALLOWED_FRONTEND_ORIGINS) sem expor domínios hardcoded em código.
    """
    if not origin:
        return False
    try:
        import re
        from urllib.parse import urlparse
        from django.conf import settings

        parsed = urlparse(origin)
        if parsed.scheme not in ("http", "https"):
            return False

        hostname = (parsed.hostname or "").lower()
        if not hostname:
            return False

        port_suffix = f":{parsed.port}" if parsed.port else ""
        canonical_origin = f"{parsed.scheme}://{hostname}{port_suffix}"

        # 1. Desenvolvimento local sempre aceito
        if hostname in ("localhost", "127.0.0.1"):
            return True

        # 2. FRONTEND_URL configurado nas settings ou variável de ambiente
        frontend_url = (
            getattr(settings, "FRONTEND_URL", "")
            or os.getenv("FRONTEND_URL", "")
            or ""
        ).rstrip("/")
        if frontend_url and canonical_origin == frontend_url:
            return True

        # 3. CORS_ALLOWED_ORIGINS definido centralizadamente
        allowed_origins = getattr(settings, "CORS_ALLOWED_ORIGINS", [])
        if canonical_origin in allowed_origins:
            return True

        # 4. Origens adicionais configuradas no ambiente
        env_origins = [
            o.strip().rstrip("/")
            for o in os.getenv("ALLOWED_FRONTEND_ORIGINS", "").split(",")
            if o.strip()
        ]
        if canonical_origin in env_origins:
            return True

        # 5. Domínios providos dinamicamente pela hospedagem (Railway / Vercel)
        railway_domain = (os.getenv("RAILWAY_PUBLIC_DOMAIN") or os.getenv("RAILWAY_STATIC_URL") or "").strip().lower()
        if railway_domain and (hostname == railway_domain or canonical_origin == f"https://{railway_domain}"):
            return True

        vercel_url = (os.getenv("VERCEL_URL") or "").strip().lower()
        if vercel_url and (hostname == vercel_url or canonical_origin == f"https://{vercel_url}"):
            return True

        # 6. Regexes de CORS permitidas definidas centralizadamente no settings
        origin_regexes = getattr(settings, "CORS_ALLOWED_ORIGIN_REGEXES", [])
        for pattern in origin_regexes:
            if re.match(pattern, canonical_origin):
                return True

        return False
    except Exception:
        return False


def _build_google_auth_data(request: HttpRequest) -> tuple[str, str]:
    import base64
    import json
    import os
    import uuid
    from urllib.parse import urlencode
    from django.conf import settings
    from django.core.cache import cache

    client_id = (
        getattr(settings, "GOOGLE_CLIENT_ID", "")
        or os.getenv("GOOGLE_CLIENT_ID", "")
        or os.getenv("NEXT_PUBLIC_GOOGLE_CLIENT_ID", "")
    )
    if not client_id:
        raise HttpError(
            503, "Google OAuth não configurado no servidor. Configure GOOGLE_CLIENT_ID."
        )

    unique_id = str(uuid.uuid4())
    raw_origin = (
        request.GET.get("origin", "").strip()
        or request.headers.get("Origin", "").strip()
        or request.headers.get("Referer", "").strip()
    )
    # Valida rigorosamente a origem contra open redirect
    origin = raw_origin if _is_allowed_frontend_origin(raw_origin) else ""
    access = request.GET.get("access", "").strip()

    # Codifica metadados em base64 no state para resiliência entre instâncias sem cache compartilhado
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


@auth_router.get("/google/url")
def get_google_auth_url(request: HttpRequest):
    """
    Retorna a URL de autorização do Google OAuth e o token de estado para login mobile / popup.
    Se for acessado diretamente pelo navegador/WebView (navegação), redireciona (302) automaticamente para o Google.
    Se for chamado via AJAX/API (Accept: application/json), retorna JSON {url, state}.
    """
    from django.shortcuts import redirect

    auth_url, state = _build_google_auth_data(request)

    accept = request.headers.get("Accept", "").lower()
    sec_dest = request.headers.get("Sec-Fetch-Dest", "").lower()

    # Se a requisição veio de uma navegação direta do WebView/Navegador
    if (
        "text/html" in accept
        or sec_dest == "document"
        or "application/json" not in accept
    ):
        return redirect(auth_url)

    return {"url": auth_url, "state": state}


@auth_router.get("/google/login")
def redirect_to_google_login(request: HttpRequest):
    """
    Redireciona diretamente o navegador/app (HTTP 302) para a tela de login do Google OAuth.
    """
    from django.shortcuts import redirect

    auth_url, _ = _build_google_auth_data(request)
    return redirect(auth_url)


@auth_router.get("/google/callback")
def google_oauth_callback(
    request: HttpRequest, code: str = None, state: str = None, error: str = None
):
    """
    Callback para o redirecionamento do Google OAuth2.
    Suporta reutilização de state caso o usuário recarregue a página ou ocorra dupla requisição.
    """
    import os
    import requests
    from django.conf import settings
    from django.core.cache import cache
    from django.http import HttpResponse

    if error or not state:
        return HttpResponse(
            "<h3>Erro na autenticação com o Google. Pode fechar esta janela.</h3>",
            status=400,
        )

    # 1. Verifica se esta sessão/state já foi processada com sucesso anteriormente
    cached_state = cache.get(f"google_oauth_state_{state}")
    if not cached_state and "__" in state:
        unique_id = state.split("__")[0]
        cached_state = cache.get(f"google_oauth_state_{unique_id}")

    if cached_state and cached_state.get("ready") and cached_state.get("jwt"):
        jwt_token = cached_state["jwt"]
        refresh_token_val = cached_state.get("refresh_token", "")
        user_dict = cached_state["user"]
    else:
        if not code:
            return HttpResponse(
                "<h3>Código de autorização não fornecido pelo Google.</h3>",
                status=400,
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

        token_url = "https://oauth2.googleapis.com/token"
        data = {
            "code": code,
            "client_id": client_id,
            "client_secret": client_secret,
            "redirect_uri": redirect_uri,
            "grant_type": "authorization_code",
        }
        resp = requests.post(token_url, data=data, timeout=10)
        if not resp.ok:
            logger.error(f"[Google OAuth] Falha ao trocar código ({resp.status_code}): {resp.text}")
            # Segunda chance de leitura do cache caso tenha ocorrido corrida de requisições
            retry_cache = cache.get(f"google_oauth_state_{state}")
            if not retry_cache and "__" in state:
                retry_cache = cache.get(f"google_oauth_state_{state.split('__')[0]}")
            if retry_cache and retry_cache.get("ready") and retry_cache.get("jwt"):
                jwt_token = retry_cache["jwt"]
                refresh_token_val = retry_cache.get("refresh_token", "")
                user_dict = retry_cache["user"]
            else:
                return HttpResponse(
                    "<h3>Falha ao trocar código com o Google. Pode fechar esta janela ou tentar novamente.</h3>",
                    status=400,
                )
        else:
            tokens = resp.json()
            id_token_str = tokens.get("id_token") or ""
            access_token_str = tokens.get("access_token") or ""
            if not id_token_str and not access_token_str:
                return HttpResponse(
                    "<h3>Token de identidade não retornado pelo Google. Pode fechar esta janela.</h3>",
                    status=400,
                )

            token_res = AuthService.google_login(
                credential=id_token_str or access_token_str,
                is_hub_only=False,
                access_token=access_token_str,
            )
            user_dict = (
                token_res.user.dict()
                if hasattr(token_res.user, "dict")
                else token_res.user.model_dump()
                if hasattr(token_res.user, "model_dump")
                else token_res.user
            )
            jwt_token = token_res.access_token
            refresh_token_val = getattr(token_res, "refresh_token", "") or ""

            cache_data = {
                "ready": True,
                "jwt": jwt_token,
                "refresh_token": refresh_token_val,
                "user": user_dict,
            }
            cache.set(f"google_oauth_state_{state}", cache_data, timeout=600)
            if "__" in state:
                cache.set(f"google_oauth_state_{state.split('__')[0]}", cache_data, timeout=600)

    import base64
    import json
    from urllib.parse import quote

    origin_meta = cache.get(f"google_oauth_origin_{state}")
    if not origin_meta and "__" in state:
        unique_id = state.split("__")[0]
        origin_meta = cache.get(f"google_oauth_origin_{unique_id}")

    # Fallback: decodifica metadados encapsulados no próprio state do OAuth2
    if not origin_meta and "__" in state:
        try:
            b64_part = state.split("__", 1)[1]
            padding = len(b64_part) % 4
            if padding:
                b64_part += "=" * (4 - padding)
            decoded = json.loads(base64.urlsafe_b64decode(b64_part.encode()).decode())
            if isinstance(decoded, dict):
                origin_meta = {
                    "origin": decoded.get("o", ""),
                    "access": decoded.get("a", ""),
                }
        except Exception:
            pass

    origin_meta = origin_meta or {}
    raw_origin = origin_meta.get("origin")
    frontend_origin = raw_origin if _is_allowed_frontend_origin(raw_origin) else ""
    is_hub = (
        origin_meta.get("access") == "hub"
        or bool(user_dict.get("is_hub_only"))
        or user_dict.get("role") == "buyer"
    )

    if not frontend_origin:
        frontend_origin = (
            getattr(settings, "FRONTEND_URL", "")
            or os.getenv("FRONTEND_URL", "")
            or "https://tati-ai.vercel.app"
        )

    # Objeto de usuário enxuto e seguro para transferência via URL / bridge
    # NUNCA incluir campos pesados como profile (leveling_history, logs, áudio) na URL
    # para evitar erro HTTP 414 URI_TOO_LONG nos proxies/CDNs (Vercel Edge, Cloudflare).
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
    refresh_param = f"&refresh_token={refresh_token_val}" if refresh_token_val else ""
    redirect_target = (
        f"{frontend_origin.rstrip('/')}/login?token={jwt_token}{refresh_param}&user={quote(safe_user_json)}{hub_param}"
    )

    username_val = safe_user["username"]

    # Prepara valores serializados para injeção segura no JavaScript (evita quebra por aspas/newlines)
    jwt_token_js = json.dumps(jwt_token)
    refresh_token_js = json.dumps(refresh_token_val)
    safe_user_json_js = json.dumps(safe_user_json)
    safe_user_obj_js = safe_user_json
    username_val_js = json.dumps(username_val)
    redirect_target_js = json.dumps(redirect_target)
    frontend_origin_js = json.dumps(frontend_origin)

    html = f"""
    <!DOCTYPE html>
    <html>
    <head>
        <meta charset="utf-8"/>
        <meta name="viewport" content="width=device-width, initial-scale=1.0"/>
        <title>Autenticado com sucesso</title>
        <style>
            body {{
                font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
                background-color: #0f1015;
                color: #ffffff;
                display: flex;
                flex-direction: column;
                align-items: center;
                justify-content: center;
                height: 100vh;
                margin: 0;
                padding: 16px;
                box-sizing: border-box;
                text-align: center;
            }}
            .spinner {{
                border: 3px solid rgba(139, 92, 246, 0.2);
                border-top-color: #8b5cf6;
                border-radius: 50%;
                width: 42px;
                height: 42px;
                animation: spin 0.8s linear infinite;
                margin-bottom: 20px;
            }}
            @keyframes spin {{ to {{ transform: rotate(360deg); }} }}
            .btn {{
                display: inline-block;
                margin-top: 18px;
                padding: 12px 24px;
                background-color: #8b5cf6;
                color: #ffffff;
                text-decoration: none;
                border-radius: 12px;
                font-size: 15px;
                font-weight: 600;
                box-shadow: 0 4px 14px rgba(139, 92, 246, 0.4);
                transition: transform 0.1s ease;
            }}
            .btn:active {{
                transform: scale(0.97);
            }}
        </style>
    </head>
    <body>
        <div class="spinner"></div>
        <h2 style="margin: 0 0 8px 0;">Autenticado com sucesso!</h2>
        <p style="color: #9ca3af; margin: 0 0 12px 0;">Redirecionando para o aplicativo...</p>
        <a class="btn" href="{redirect_target}">Entrar Agora</a>
        <script>
            // 1. Salva credenciais imediatamente no localStorage e cookie
            try {{
                localStorage.setItem('token', {jwt_token_js});
                localStorage.setItem('refresh_token', {refresh_token_js});
                localStorage.setItem('user', {safe_user_json_js});
                var sec = window.location.protocol === 'https:' ? '; Secure' : '';
                document.cookie = 'auth_token=' + encodeURIComponent({jwt_token_js}) + '; path=/; max-age=7776000; SameSite=Lax' + sec;
                document.cookie = 'token=' + encodeURIComponent({jwt_token_js}) + '; path=/; max-age=7776000; SameSite=Lax' + sec;
            }} catch(e) {{}}

            // 2. Notifica o app Flutter nativo caso esteja embutido no InAppWebView
            try {{
                if (window.flutter_inappwebview) {{
                    window.flutter_inappwebview.callHandler('onUserLogin', {{
                        username: {username_val_js},
                        token: {jwt_token_js}
                    }});
                }}
            }} catch(e) {{}}

            // 3. Notifica janela pai caso seja popup Web com origem segura estrita
            try {{
                if (window.opener) {{
                    window.opener.postMessage({{ type: 'GOOGLE_AUTH_SUCCESS', token: {jwt_token_js}, refreshToken: {refresh_token_js}, user: {safe_user_obj_js} }}, {frontend_origin_js});
                    window.close();
                }}
            }} catch(e) {{}}

            // 4. Redireciona imediatamente substituindo o histórico para evitar reenvio de código
            setTimeout(function() {{
                window.location.replace({redirect_target_js});
            }}, 50);
        </script>
    </body>
    </html>
    """
    return HttpResponse(html, content_type="text/html")


@auth_router.get("/google/poll/{state}")
def poll_google_login(request: HttpRequest, state: str):
    """
    Polling para o app mobile verificar se o login social do Google foi concluído.
    """
    from django.core.cache import cache

    data = cache.get(f"google_oauth_state_{state}")
    if not data:
        return {"ready": False}
    return data


@auth_router.post("/refresh", response=TokenResponse)
def refresh_token(request: HttpRequest, payload: RefreshTokenInput):
    """
    Renova o Access Token utilizando um Refresh Token válido.
    """
    return AuthService.refresh_access_token(payload.refresh_token)


from pydantic import BaseModel


class PasswordResetProfileInput(BaseModel):
    new_password: str


@auth_router.post("/forgot-password")
def forgot_password(request: HttpRequest, payload: ForgotPasswordInput):
    """
    Solicitação de recuperação de senha com envio de e-mail e token.
    """
    return AuthService.process_forgot_password(payload.identifier)


@auth_router.post("/reset-password")
def reset_password(request: HttpRequest, payload: ResetPasswordInput):
    """
    Redefinição de senha com token seguro.
    """
    return AuthService.reset_password_with_token(payload.token, payload.new_password)


@auth_router.post("/password-reset-profile", auth=auth_required)
def reset_password_profile(request: HttpRequest, payload: PasswordResetProfileInput):
    """
    Atualiza a senha do usuário logado diretamente na página de perfil.
    """
    user: User = request.auth
    if not payload.new_password or len(payload.new_password) < 6:
        raise HttpError(400, "A senha deve conter no mínimo 6 caracteres.")
    user.set_password(payload.new_password)
    user.save()
    return {
        "ok": True,
        "message": "Senha atualizada com sucesso.",
        "detail": "Senha alterada.",
    }


@auth_router.get("/me", response=UserOut, auth=auth_required)
def get_me(request: HttpRequest):
    """
    Retorna os dados do usuário autenticado no token.
    """
    user: User = request.auth
    return AuthService._build_user_out(user)


#    PROFILE ENDPOINTS                                                  


@profile_router.get("", response=UserOut, auth=auth_required)
@profile_router.get("/", response=UserOut, auth=auth_required)
def get_profile(request: HttpRequest):
    """
    Retorna o perfil do usuário logado (usado no bootstrap do frontend).
    Atualiza timestamp de atividade para indicar presença no dashboard.
    """
    user: User = request.auth
    now = django_timezone.now()
    try:
        User.objects.filter(username=user.username).update(updated_at=now)
    except Exception as e:
        logger.debug(f"[Profile] Erro ao atualizar updated_at: {e}")
    return AuthService._build_user_out(user)


@auth_router.post("/presence/offline", auth=None)
def user_presence_offline(request: HttpRequest):
    """
    Recebe beacon rapido do navegador ao fechar aba/navegador (navigator.sendBeacon)
    garantindo que o status fique offline instantaneamente (0ms) mesmo ao fechar a janela.
    """
    try:
        import json
        body = json.loads(request.body.decode("utf-8")) if request.body else {}
        username = body.get("username")
        if username:
            from apps.notifications.presence import PresenceService
            PresenceService.force_offline(username)
    except Exception as e:
        logger.debug(f"[PresenceBeacon] Erro: {e}")
    return {"ok": True}


@profile_router.post("/heartbeat", auth=auth_required)
@auth_router.post("/heartbeat", auth=auth_required)
def user_heartbeat(request: HttpRequest):
    """
    Heartbeat leve enviado periodicamente pelo frontend enquanto o aluno
    está ativo para manter o status 'Online' no dashboard em tempo real.
    """
    user: User = request.auth
    now = django_timezone.now()
    try:
        User.objects.filter(username=user.username).update(updated_at=now)
    except Exception as e:
        logger.debug(f"[Heartbeat] Erro ao atualizar presença: {e}")
    return {"ok": True, "active": True, "timestamp": now.isoformat()}


@profile_router.put("", response=UserOut, auth=auth_required)
@profile_router.put("/", response=UserOut, auth=auth_required)
@profile_router.patch("", response=UserOut, auth=auth_required)
@profile_router.patch("/", response=UserOut, auth=auth_required)
def update_profile(request: HttpRequest, payload: ProfileUpdateInput):
    """
    Atualiza campos do perfil do usuário autenticado (PUT/PATCH).
    """
    user: User = request.auth
    update_data = payload.dict(exclude_unset=True)
    profile_dict = user.profile if isinstance(user.profile, dict) else {}

    # Campos que residem dentro do JSON de perfil
    for subfield in [
        "responsible_email",
        "whatsapp_number",
        "allow_whatsapp_notifications",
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
    ]:
        if subfield in update_data and update_data[subfield] is not None:
            val = update_data[subfield]
            if subfield == "whatsapp_number":
                if val:
                    clean_phone = "".join(c for c in str(val) if c.isdigit())
                    if clean_phone and len(clean_phone) in (10, 11) and not clean_phone.startswith("55"):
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
        profile_dict.update(update_data["profile"])

    user.profile = profile_dict

    # Campos diretos no modelo
    for field in [
        "name",
        "nickname",
        "email",
        "level",
        "avatar_url",
        "native_language",
        "timezone",
        "phone",
    ]:
        if field in update_data and update_data[field] is not None:
            if hasattr(user, field):
                setattr(user, field, update_data[field])

    user.save()
    return AuthService._build_user_out(user)


@profile_router.post("/avatar", auth=auth_required)
@profile_router.post("/avatar/", auth=auth_required)
def upload_avatar(request: HttpRequest, file: UploadedFile = File(...)):
    """
    Salva foto de perfil enviada pelo aluno e retorna a URL/DataURI da imagem.
    """
    import base64
    content = file.read()
    mime = file.content_type or "image/jpeg"
    b64 = base64.b64encode(content).decode("utf-8")
    data_uri = f"data:{mime};base64,{b64}"
    user: User = request.auth
    user.avatar_url = data_uri
    user.save()
    return {"avatar_url": user.avatar_url}



@profile_router.delete("", auth=auth_required)
@profile_router.delete("/", auth=auth_required)
def delete_own_account(request: HttpRequest):
    """
    Permite que o próprio aluno autenticado exclua sua conta e dados pedagógicos (LGPD).
    """
    user: User = request.auth
    from apps.dashboard.services import DashboardService
    return DashboardService.delete_student(user.username)

def _client_ip(request: HttpRequest) -> str:
    xff = request.META.get("HTTP_X_FORWARDED_FOR")
    return xff.split(",")[0].strip() if xff else request.META.get("REMOTE_ADDR", "")


@auth_router.get("/2fa/status", auth=auth_required)
def get_2fa_status(request: HttpRequest):
    return TwoFactorService.get_config(request.auth)


@auth_router.post("/2fa/setup/send", auth=auth_required)
def send_2fa_setup_code(request: HttpRequest, payload: TwoFactorSetupSendInput):
    return TwoFactorService.send_setup_code(
        user=request.auth,
        channel=payload.channel,
        whatsapp_number=payload.whatsapp_number,
        preferred_channel=payload.preferred_channel,
        client_ip=_client_ip(request),
    )


@auth_router.post("/2fa/setup/confirm", auth=auth_required)
def confirm_2fa_setup_code(request: HttpRequest, payload: TwoFactorSetupConfirmInput):
    return TwoFactorService.confirm_setup_code(request.auth, payload.otp_id, payload.code)


@auth_router.post("/2fa/disable", auth=auth_required)
def disable_2fa(request: HttpRequest, payload: TwoFactorDisableInput):
    return TwoFactorService.disable_2fa(request.auth, payload.current_password)


@auth_router.post("/2fa/login/send")
def send_2fa_login_code(request: HttpRequest, payload: TwoFactorSendLoginInput):
    return TwoFactorService.send_login_code(
        challenge_token=payload.challenge_token,
        channel=payload.channel,
        client_ip=_client_ip(request),
    )


@auth_router.post("/2fa/login/verify", response=TokenResponse)
def verify_2fa_login_code(request: HttpRequest, payload: TwoFactorVerifyLoginInput):
    user = TwoFactorService.verify_login_code(payload.otp_id, payload.code)
    try:
        User.objects.filter(username=user.username).update(updated_at=django_timezone.now())
    except Exception:
        pass
    return AuthService.build_token_response(user)