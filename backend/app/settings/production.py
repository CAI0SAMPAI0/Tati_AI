from django.core.exceptions import ImproperlyConfigured

from .base import *  # noqa: F401,F403
from .base import _INSECURE_DEFAULT_SECRET_KEY

DEBUG = False

# Garante remoção total do debug_toolbar em produção
INSTALLED_APPS = [app for app in INSTALLED_APPS if app != "debug_toolbar"]
MIDDLEWARE = [mw for mw in MIDDLEWARE if "debug_toolbar" not in mw]

# Em produção, desativa BrowsableAPIRenderer para menor overhead e menor superfície de exposição
REST_FRAMEWORK = {
    **REST_FRAMEWORK,
    "DEFAULT_RENDERER_CLASSES": [
        "rest_framework.renderers.JSONRenderer",
    ],
}

# Validação estrita de SECRET_KEY e ALLOWED_HOSTS em produção
if (
    not SECRET_KEY
    or SECRET_KEY == _INSECURE_DEFAULT_SECRET_KEY
    or SECRET_KEY.startswith("django-insecure-")
):
    raise ImproperlyConfigured(
        "SECRET_KEY / JWT_SECRET_KEY deve estar configurada com um segredo forte em produção."
    )

ALLOWED_HOSTS = [h for h in ALLOWED_HOSTS if h and h != "*"]
if not ALLOWED_HOSTS:
    raise ImproperlyConfigured(
        "ALLOWED_HOSTS (ou DOMAIN / BACKEND_BASE_URL) deve conter ao menos um host explícito em produção (nunca '*')."
    )

# SSL terminado no proxy reverso Traefik
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_SSL_REDIRECT = os.getenv("SECURE_SSL_REDIRECT", "False").lower() in ("true", "1")
SECURE_REDIRECT_EXEMPT = [r"^health/?$", r"^api/health/?$", r"^api/v1/health/?$"]
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
SECURE_HSTS_SECONDS = 31536000
SECURE_HSTS_INCLUDE_SUBDOMAINS = True
SECURE_HSTS_PRELOAD = True

# Sentry SDK
SENTRY_DSN = os.getenv("SENTRY_DSN")
if SENTRY_DSN:
    try:
        import sentry_sdk
        from sentry_sdk.integrations.celery import CeleryIntegration
        from sentry_sdk.integrations.django import DjangoIntegration
        from sentry_sdk.integrations.redis import RedisIntegration

        sentry_sdk.init(
            dsn=SENTRY_DSN,
            integrations=[
                DjangoIntegration(),
                CeleryIntegration(),
                RedisIntegration(),
            ],
            traces_sample_rate=0.1,
        )
    except Exception as _sentry_err:
        import logging

        logging.getLogger(__name__).warning(
            f"[Sentry] Falha ao inicializar Sentry SDK: {_sentry_err}"
        )
