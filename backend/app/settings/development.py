from .base import *  # noqa: F401,F403

DEBUG = True

# Nunca usar '*' em ALLOWED_HOSTS mesmo em desenvolvimento local
_dev_hosts = [
    h.strip().lower()
    for h in os.getenv(
        "ALLOWED_HOSTS",
        "localhost,127.0.0.1,0.0.0.0,backend,backend_2,host.docker.internal",
    ).split(",")
    if h.strip() and h.strip() != "*"
]
ALLOWED_HOSTS = list(
    dict.fromkeys([*ALLOWED_HOSTS, *_dev_hosts, "host.docker.internal", ".trycloudflare.com"])
)

CORS_ALLOW_ALL_ORIGINS = False
CORS_ALLOWED_ORIGIN_REGEXES = list(
    dict.fromkeys(
        [
            *CORS_ALLOWED_ORIGIN_REGEXES,
            r"^https://[a-z0-9-]+\.trycloudflare\.com$",
        ]
    )
)
CSRF_TRUSTED_ORIGINS = list(
    dict.fromkeys([*CSRF_TRUSTED_ORIGINS, "https://*.trycloudflare.com"])
)

EMAIL_BACKEND = (
    os.getenv("EMAIL_BACKEND", "django.core.mail.backends.console.EmailBackend")
    .strip()
    .strip('"')
    .strip("'")
)

# Em desenvolvimento permite Browsable API apenas quando requisitado pelo navegador
REST_FRAMEWORK = {
    **REST_FRAMEWORK,
    "DEFAULT_RENDERER_CLASSES": [
        "rest_framework.renderers.JSONRenderer",
        "rest_framework.renderers.BrowsableAPIRenderer",
    ],
}
