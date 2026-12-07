from .base import *

DEBUG = True

# Nunca usar '*' em ALLOWED_HOSTS mesmo em desenvolvimento local
_dev_hosts = [
    h.strip().lower()
    for h in os.getenv("ALLOWED_HOSTS", "localhost,127.0.0.1,0.0.0.0,backend").split(",")
    if h.strip() and h.strip() != "*"
]
ALLOWED_HOSTS = list(dict.fromkeys([*ALLOWED_HOSTS, *_dev_hosts]))

CORS_ALLOW_ALL_ORIGINS = False

EMAIL_BACKEND = os.getenv(
    "EMAIL_BACKEND", "django.core.mail.backends.console.EmailBackend"
).strip().strip('"').strip("'")
