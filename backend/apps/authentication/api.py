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
from .services.otp import TwoFactorService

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
from .services import AuthService, is_allowed_frontend_origin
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
    """
    return is_allowed_frontend_origin(origin)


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

    # 1. Valida que o state foi emitido por este servidor (bloqueia CSRF / state fixation)
    unique_id = state.split("__")[0] if "__" in state else state
    issued_origin = cache.get(f"google_oauth_origin_{state}") or cache.get(f"google_oauth_origin_{unique_id}")
    cached_state = cache.get(f"google_oauth_state_{state}") or cache.get(f"google_oauth_state_{unique_id}")
    if issued_origin is None and cached_state is None:
        return HttpResponse(
            "<h3>Estado OAuth inválido ou expirado. Inicie o login novamente.</h3>",
            status=400,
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
            if isinstance(token_res, dict) and token_res.get("requires_2fa"):
                import json as _json
                from shared.app_config import get_frontend_url

                fallback_front = get_frontend_url()
                ch_token = token_res.get("challenge_token", "")
                cache.set(
                    f"google_oauth_state_{state}",
                    {"ready": True, "requires_2fa": True, **token_res},
                    timeout=300,
                )
                return HttpResponse(
                    f"<script>window.location.replace({_json.dumps(f'{fallback_front}/login?challenge_token={ch_token}')});</script>",
                    content_type="text/html",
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

    import html as html_lib
    import json
    from urllib.parse import quote
    from shared.app_config import get_frontend_url

    origin_meta = issued_origin or {}
    raw_origin = origin_meta.get("origin")
    frontend_origin = raw_origin if _is_allowed_frontend_origin(raw_origin) else ""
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
    refresh_param = f"&refresh_token={refresh_token_val}" if refresh_token_val else ""
    redirect_target = (
        f"{frontend_origin.rstrip('/')}/login?token={jwt_token}{refresh_param}&user={quote(safe_user_json)}{hub_param}"
    )

    username_val = safe_user["username"]

    def _js_safe(value) -> str:
        return (
            json.dumps(value)
            .replace("<", "\\u003c")
            .replace(">", "\\u003e")
            .replace("&", "\\u0026")
        )

    jwt_token_js = _js_safe(jwt_token)
    refresh_token_js = _js_safe(refresh_token_val)
    safe_user_json_js = _js_safe(safe_user_json)
    safe_user_obj_js = _js_safe(safe_user)
    username_val_js = _js_safe(username_val)
    redirect_target_js = _js_safe(redirect_target)
    redirect_target_attr = html_lib.escape(redirect_target, quote=True)
    frontend_origin_js = _js_safe(frontend_origin)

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
        <a class="btn" href="{redirect_target_attr}">Entrar Agora</a>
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
    Polling de uso único para o app mobile verificar se o login social do Google foi concluído.
    Consome (deleta) o token do cache imediatamente na primeira leitura bem-sucedida.
    """
    from django.core.cache import cache

    cache_key = f"google_oauth_state_{state}"
    data = cache.get(cache_key)
    if not data:
        return {"ready": False}
    if data.get("ready"):
        cache.delete(cache_key)
        if "__" in state:
            cache.delete(f"google_oauth_state_{state.split('__')[0]}")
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
    current_password: Optional[str] = None


@auth_router.post("/forgot-password")
def forgot_password(request: HttpRequest, payload: ForgotPasswordInput):
    """
    Solicitação de recuperação de senha com envio de e-mail e token.
    """
    candidate_base = (payload.base_url or "").strip() or (request.headers.get("Origin") or "").strip()
    return AuthService.process_forgot_password(payload.identifier, base_url=candidate_base)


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
    Exige current_password para contas que já possuem senha cadastrada e revoga tokens anteriores.
    """
    from .security import verify_password

    user: User = request.auth
    if not payload.new_password or len(payload.new_password) < 6:
        raise HttpError(400, "A senha deve conter no mínimo 6 caracteres.")

    full_user = User.objects.filter(username=user.username).first() or user
    has_existing_password = bool(
        full_user.password
        and full_user.password != "google_authenticated"
        and full_user.has_usable_password()
    )
    if has_existing_password:
        if not payload.current_password or not verify_password(payload.current_password, full_user.password):
            raise HttpError(400, "Senha atual inválida ou não informada.")

    prof = full_user.profile if isinstance(full_user.profile, dict) else {}
    prof["token_version"] = int(prof.get("token_version") or 0) + 1
    full_user.profile = prof
    full_user.set_password(payload.new_password)
    full_user.save(update_fields=["password", "profile"])
    token_res = AuthService.build_token_response(full_user)
    return {
        "ok": True,
        "message": "Senha atualizada com sucesso.",
        "detail": "Senha alterada.",
        "access_token": token_res.access_token,
        "refresh_token": token_res.refresh_token,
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
    exigindo JWT válido (header Authorization ou campo token no payload) para impedir DoS de presença.
    """
    try:
        import json
        from .security import decode_token

        body = json.loads(request.body.decode("utf-8")) if request.body else {}
        auth_header = (request.headers.get("Authorization") or "").strip()
        token = (
            auth_header[7:].strip()
            if auth_header.lower().startswith("bearer ")
            else str(body.get("token") or "").strip()
        )
        payload = decode_token(token) if token else None
        if payload and payload.get("type") != "refresh" and payload.get("token_type") != "hub_page_view":
            username = payload.get("sub")
            if username:
                from apps.notifications.realtime.presence import PresenceService

                PresenceService.force_offline(username)
    except Exception as e:
        logger.debug(f"[PresenceBeacon] Erro: {e}")
    return {"ok": True}


def _record_user_heartbeat(user: User) -> dict:
    now = django_timezone.now()
    try:
        from apps.notifications.realtime.presence import PresenceService

        PresenceService.mark_http_active(user.username)
    except Exception as e:
        logger.debug(f"[Heartbeat] Erro ao atualizar presença em cache: {e}")
    try:
        User.objects.filter(username=user.username).update(updated_at=now)
    except Exception as e:
        logger.debug(f"[Heartbeat] Erro ao atualizar presença no DB: {e}")
    return {"ok": True, "active": True, "timestamp": now.isoformat()}


@profile_router.post("/heartbeat", auth=auth_required, operation_id="profile_heartbeat_post")
def profile_heartbeat(request: HttpRequest):
    """Heartbeat periódico no router de perfil para manter status Online."""
    return _record_user_heartbeat(request.auth)


@auth_router.post("/heartbeat", auth=auth_required, operation_id="auth_heartbeat_post")
def user_heartbeat(request: HttpRequest):
    """Heartbeat periódico no router de autenticação para manter status Online."""
    return _record_user_heartbeat(request.auth)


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
    profile_dict = dict(user.profile) if isinstance(user.profile, dict) else {}
    fields_to_save: set[str] = {"profile", "updated_at"}
    prev_phone = user.phone

    # Campos que residem dentro do JSON de perfil
    for subfield in [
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
    if "profile" in update_data and isinstance(update_data["profile"], dict):
        for k, v in update_data["profile"].items():
            if k in _SAFE_PROFILE_DICT_KEYS:
                profile_dict[k] = v

    if (
        profile_dict.get("allow_email_notifications")
        or profile_dict.get("allow_whatsapp_notifications")
        or any(bool(v) for v in (profile_dict.get("email_notification_categories") or {}).values())
    ):
        profile_dict["notifications_disabled"] = False

    user.profile = profile_dict

    if user.phone != prev_phone:
        fields_to_save.add("phone")

    # Validação de e-mail (unicidade + formato + bloqueio de escalação para SUPERADMIN_EMAILS)
    if "email" in update_data and update_data["email"] is not None:
        new_email = str(update_data["email"]).strip().lower()
        if new_email and ("@" not in new_email or "." not in new_email.split("@")[-1]):
            raise HttpError(400, "E-mail inválido.")
        if new_email and new_email != (user.email or "").strip().lower():
            from django.conf import settings as _dj_settings

            if new_email in getattr(_dj_settings, "SUPERADMIN_EMAILS", []) and not user.is_superuser:
                raise HttpError(403, "Este e-mail não pode ser atribuído ao perfil.")
            if User.objects.filter(email__iexact=new_email).exclude(username=user.username).exists():
                raise HttpError(409, "Este e-mail já está em uso por outra conta.")
            user.email = new_email
            fields_to_save.add("email")
            if isinstance(profile_dict.get("two_factor"), dict):
                tf_cfg = dict(profile_dict["two_factor"])
                tf_cfg["email"] = new_email
                profile_dict["two_factor"] = tf_cfg
                user.profile = profile_dict

    # Campos diretos/propriedades no modelo (exceto email, já tratado acima)
    for field in [
        "name",
        "nickname",
        "level",
        "avatar_url",
        "native_language",
        "timezone",
        "phone",
    ]:
        if field in update_data and update_data[field] is not None:
            if hasattr(user, field):
                setattr(user, field, update_data[field])
                if field in ("name", "level", "phone"):
                    fields_to_save.add(field)
                elif field == "timezone":
                    fields_to_save.add("streak_data")

    user.save(update_fields=[f for f in fields_to_save if hasattr(user, f)])
    return AuthService._build_user_out(user)


@profile_router.post("/avatar", auth=auth_required)
@profile_router.post("/avatar/", auth=auth_required)
def upload_avatar(request: HttpRequest, file: UploadedFile = File(...)):
    """
    Salva foto de perfil enviada pelo aluno com validação de tamanho (<= 2MB) e tipo raster seguro.
    """
    import base64

    allowed_mimes = {"image/jpeg", "image/png", "image/webp", "image/gif"}
    mime = (file.content_type or "").lower().split(";")[0].strip()
    if mime not in allowed_mimes:
        raise HttpError(400, "Formato de imagem inválido. Envie JPG, PNG, WEBP ou GIF.")

    max_bytes = 2 * 1024 * 1024
    content = file.read(max_bytes + 1)
    if not content:
        raise HttpError(400, "Arquivo vazio.")
    if len(content) > max_bytes:
        raise HttpError(413, "A foto de perfil deve ter no máximo 2 MB.")

    b64 = base64.b64encode(content).decode("utf-8")
    data_uri = f"data:{mime};base64,{b64}"
    user: User = request.auth
    user.avatar_url = data_uri
    user.save(update_fields=["profile", "updated_at"])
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
    from shared.app_config import get_trusted_client_ip

    return get_trusted_client_ip(request)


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