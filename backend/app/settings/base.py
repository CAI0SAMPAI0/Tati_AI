import os
import warnings
from pathlib import Path

import dj_database_url
from dotenv import load_dotenv

# Suprime aviso de descontinuação da biblioteca legada google-generativeai
warnings.filterwarnings("ignore", category=FutureWarning, message=r"(?s).*google\.generativeai.*")

# Carrega variáveis de ambiente do .env na raiz do projeto
BASE_DIR = Path(__file__).resolve().parent.parent.parent
ROOT_DIR = BASE_DIR.parent
ENV_PATH = ROOT_DIR / ".env"
if ENV_PATH.exists():
    load_dotenv(dotenv_path=ENV_PATH, interpolate=False)
else:
    load_dotenv(interpolate=False)

for _pg_var in ("PGHOST", "PGDATABASE", "PGUSER", "PGPASSWORD", "PGPORT"):
    _val = os.getenv(_pg_var)
    if _val and ("${" in _val or "}" in _val or _val.strip() in ("}", "{")):
        os.environ.pop(_pg_var, None)

from urllib.parse import urlparse

_INSECURE_DEFAULT_SECRET_KEY = "django-insecure-change-me-in-production"
SECRET_KEY = (
    os.getenv("JWT_SECRET_KEY")
    or os.getenv("SECRET_KEY")
    or _INSECURE_DEFAULT_SECRET_KEY
)
DEBUG = os.getenv("DEBUG", "False").lower() in ("true", "1", "t")


def _build_allowed_hosts() -> list[str]:
    hosts: list[str] = []
    for raw in os.getenv("ALLOWED_HOSTS", "").split(","):
        h = raw.strip().lower()
        if h and h != "*" and h not in hosts:
            hosts.append(h)

    for env_url in (
        os.getenv("DOMAIN", ""),
        os.getenv("BACKEND_BASE_URL", ""),
        os.getenv("API_URL", ""),
    ):
        val = env_url.strip()
        if not val:
            continue
        parsed = urlparse(val if "://" in val else f"https://{val}")
        h = (parsed.hostname or "").strip().lower()
        if h and h != "*" and h not in hosts:
            hosts.append(h)

    # Always allow internal Docker/loopback hosts for container healthchecks (/health -> localhost:8000),
    # internal Swarm/Hermes service calls, and Prometheus DNS-SD container IP scrapes.
    for internal_h in ("localhost", "127.0.0.1", "app", "backend", "tati_ai_app"):
        if internal_h not in hosts:
            hosts.append(internal_h)

    try:
        import socket

        _, _, ip_list = socket.gethostbyname_ex(socket.gethostname())
        for ip_addr in ip_list:
            if ip_addr and ip_addr not in hosts:
                hosts.append(ip_addr)
    except Exception:
        pass
    return hosts


ALLOWED_HOSTS = _build_allowed_hosts()

#    INSTALLED APPS                                                    
INSTALLED_APPS = [
    # Daphne deve vir antes de django.contrib.staticfiles para ASGI WebSockets
    "daphne",
    # Núcleo do Django
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.postgres",
    # Aplicativos de terceiros
    "corsheaders",
    "channels",
    "django_celery_results",
    "django_celery_beat",
    # Aplicativos locais
    "apps.authentication",
    "apps.users",
    "apps.activities",
    "apps.chat",
    "apps.payments",
    "apps.notifications",
    "apps.dashboard",
]

AUTH_USER_MODEL = "authentication.User"

#    MIDDLEWARE                                                         
MIDDLEWARE = [
    "corsheaders.middleware.CorsMiddleware",
    "app.middleware.NormalizePathMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "app.middleware.RateLimitMiddleware",
    "app.middleware.PerformanceMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "app.middleware.StructuredLoggingMiddleware",
]


# Ativa debug_toolbar somente em desenvolvimento (DEBUG=True) quando explicitamente habilitado
_enable_debug_toolbar = DEBUG and (
    os.getenv("ENABLE_DEBUG_TOOLBAR", "false").lower() in ("true", "1")
)

if _enable_debug_toolbar:
    INSTALLED_APPS.append("debug_toolbar")
    MIDDLEWARE.insert(2, "debug_toolbar.middleware.DebugToolbarMiddleware")
    INTERNAL_IPS = ["127.0.0.1", "localhost", "172.18.0.1", "172.17.0.1", "172.19.0.1"]
    DEBUG_TOOLBAR_CONFIG = {
        "SHOW_TOOLBAR_CALLBACK": lambda req: DEBUG and req.META.get("REMOTE_ADDR") in INTERNAL_IPS,
        "RENDER_PANELS": True,
    }

ROOT_URLCONF = "app.urls"
# Silencia aviso de namespace duplicado pois a api é montada em /api/v1/, /api/ e / para compatibilidade legada
SILENCED_SYSTEM_CHECKS = ["urls.W005"]

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "app.wsgi.application"
ASGI_APPLICATION = "app.asgi.application"

#    BANCO DE DADOS                                                     
def _clean_db_url(url: str | None) -> str | None:
    if not url:
        return None
    cleaned = url.strip().strip('"').strip("'")
    if "${" in cleaned or "}" in cleaned or "@}:" in cleaned:
        return None
    return cleaned

def _resolve_postgres_url() -> str | None:
    pg_host = (os.getenv("POSTGRES_HOST") or "").strip()
    pg_pass = (os.getenv("POSTGRES_PASSWORD") or "").strip()
    if not pg_host or not pg_pass:
        return None
    pg_port = int(os.getenv("POSTGRES_PORT", "5432"))
    pg_user = os.getenv("POSTGRES_USER", "tati_user")
    pg_db = os.getenv("POSTGRES_DB", "tati_ai")
    quoted_pass = __import__("urllib.parse").parse.quote_plus(pg_pass)

    # Quando 'db' não resolve fora do Docker (ex: rodando manage.py runserver na máquina local),
    # conecta ao PostgreSQL local isolado em 127.0.0.1 em vez do servidor de produção.
    if pg_host == "db":
        import socket
        try:
            socket.gethostbyname("db")
        except OSError:
            local_host = os.getenv("LOCAL_DB_HOST", "127.0.0.1")
            return f"postgresql://{pg_user}:{quoted_pass}@{local_host}:{pg_port}/{pg_db}"

    return f"postgresql://{pg_user}:{quoted_pass}@{pg_host}:{pg_port}/{pg_db}"

_RESOLVED_PG_URL = _resolve_postgres_url()

DATABASE_URL = (
    _clean_db_url(os.getenv("DATABASE_URL"))
    or _clean_db_url(os.getenv("DATABASE_PUBLIC_URL"))
    or _RESOLVED_PG_URL
    or _clean_db_url(os.getenv("POSTGRES_URL"))
)
if os.getenv("USE_LOCAL_DB", "false").lower() in ("true", "1", "yes") and _RESOLVED_PG_URL:
    DATABASE_URL = _RESOLVED_PG_URL

if DATABASE_URL:
    os.environ["DATABASE_URL"] = DATABASE_URL
    conn_max_age = int(os.getenv("DB_CONN_MAX_AGE", "0"))
    conn_health_checks = True

    db_config = dj_database_url.parse(
        DATABASE_URL,
        conn_max_age=conn_max_age,
        conn_health_checks=conn_health_checks,
    )

    db_options = db_config.setdefault("OPTIONS", {})
    db_options["connect_timeout"] = 10
    db_options["keepalives"] = 1
    db_options["keepalives_idle"] = 30
    db_options["keepalives_interval"] = 10
    db_options["keepalives_count"] = 5
    if "postgresql" in str(db_config.get("ENGINE", "")):
        db_options["options"] = "-c idle_in_transaction_session_timeout=60000"
    DATABASES = {"default": db_config}
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "db.sqlite3",
        }
    }

#    CACHE (REDIS / DJANGO CACHE BACKEND)                              
REDIS_URL = os.getenv("REDIS_URL")

# Valida rigorosamente se a URL do Redis é válida, tem hostname/port corretos e não contém
# templates não resolvidos (ex: ${{REDISHOST}} ou resíduos como 'redis://}:}@}:}')
from urllib.parse import urlparse

def _validate_redis_url(url: str | None) -> bool:
    if not url or not isinstance(url, str):
        return False
    clean_url = url.strip()
    if not clean_url.startswith(("redis://", "rediss://")):
        return False
    if "{" in clean_url or "}" in clean_url or "$" in clean_url:
        return False
    try:
        parsed = urlparse(clean_url)
        port = parsed.port or 6379
        if not parsed.hostname:
            return False
        if parsed.hostname in ("localhost", "127.0.0.1"):
            import socket
            try:
                with socket.create_connection((parsed.hostname, port), timeout=0.25):
                    return True
            except OSError:
                return False
        return True
    except Exception:
        return False

IS_VALID_REDIS_URL = _validate_redis_url(REDIS_URL)

# Ativa Redis automaticamente se uma URL válida for fornecida, exceto se desativado explicitamente
USE_REDIS_CACHE_ENV = os.getenv("USE_REDIS_CACHE")
if USE_REDIS_CACHE_ENV is not None:
    SHOULD_USE_REDIS_CACHE = USE_REDIS_CACHE_ENV.lower() in ("true", "1")
else:
    SHOULD_USE_REDIS_CACHE = IS_VALID_REDIS_URL

if IS_VALID_REDIS_URL and SHOULD_USE_REDIS_CACHE:
    CACHES = {
        "default": {
            "BACKEND": "django_redis.cache.RedisCache",
            "LOCATION": REDIS_URL,
            "OPTIONS": {
                "CLIENT_CLASS": "django_redis.client.DefaultClient",
                "COMPRESSOR": "django_redis.compressors.zlib.ZlibCompressor",
                "IGNORE_EXCEPTIONS": True,
                "SOCKET_CONNECT_TIMEOUT": 3,
                "SOCKET_TIMEOUT": 3,
            },
            "KEY_PREFIX": "tati_ai",
            "TIMEOUT": 3600,
        }
    }
else:
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "tati-ai-local-cache",
            "TIMEOUT": 3600,
        }
    }

# Celery e tarefas em segundo plano
from celery.schedules import crontab

def _validate_broker_url(url: str | None) -> bool:
    if not url or not isinstance(url, str):
        return False
    clean_url = url.strip()
    if not clean_url.startswith(("redis://", "rediss://", "amqp://", "amqps://")):
        return False
    if "{" in clean_url or "}" in clean_url or "$" in clean_url:
        return False
    try:
        parsed = urlparse(clean_url)
        port = parsed.port or 6379
        if not parsed.hostname:
            return False
        if parsed.hostname in ("localhost", "127.0.0.1"):
            import socket
            try:
                with socket.create_connection((parsed.hostname, port), timeout=0.25):
                    return True
            except OSError:
                return False
        return True
    except Exception:
        return False

_RAW_CELERY_BROKER = (
    os.getenv("CELERY_BROKER_URL")
    or os.getenv("RABBITMQ_URL")
    or os.getenv("RABBITMQ_PRIVATE_URL")
)
if _RAW_CELERY_BROKER and _validate_broker_url(_RAW_CELERY_BROKER):
    CELERY_BROKER_URL = _RAW_CELERY_BROKER
elif IS_VALID_REDIS_URL:
    CELERY_BROKER_URL = REDIS_URL
elif _RAW_CELERY_BROKER and _RAW_CELERY_BROKER.strip().startswith(("redis://", "rediss://", "amqp://", "amqps://")):
    # Em produção, mantém a URL configurada para retry do worker em vez de ativar ALWAYS_EAGER por falha transitória no boot
    CELERY_BROKER_URL = _RAW_CELERY_BROKER.strip()
else:
    CELERY_BROKER_URL = "memory://"
    if DEBUG or os.getenv("CELERY_TASK_ALWAYS_EAGER", "").strip().lower() in ("true", "1", "yes"):
        CELERY_TASK_ALWAYS_EAGER = True
        CELERY_TASK_EAGER_PROPAGATES = True
CELERY_RESULT_BACKEND = "django-db"
CELERY_CACHE_BACKEND = "django-cache"
CELERY_BEAT_SCHEDULER = "django_celery_beat.schedulers:DatabaseScheduler"
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TASK_SERIALIZER = "json"
CELERY_RESULT_SERIALIZER = "json"
CELERY_TIMEZONE = "America/Sao_Paulo"
CELERY_ENABLE_UTC = True
CELERY_WORKER_CONCURRENCY = 2
CELERY_WORKER_MAX_TASKS_PER_CHILD = 20
CELERY_WORKER_MAX_MEMORY_PER_CHILD = 250000
CELERY_WORKER_PREFETCH_MULTIPLIER = 1
CELERY_TASK_TIME_LIMIT = 300
CELERY_TASK_SOFT_TIME_LIMIT = 240
CELERY_BEAT_SCHEDULE = {
    "sync-hub-materials-every-30-mins": {
        "task": "apps.activities.tasks.sync_hub_materials_task",
        "schedule": 1800.0,
    },
    "run-cefr-schedules-periodic": {
        "task": "apps.activities.tasks.run_cefr_schedules_task",
        "schedule": 900.0,  # A cada 15 minutos checa e executa agendamentos CEFR
    },
    "hermes-autonomous-cefr-review-every-30-mins": {
        "task": "apps.activities.tasks.hermes_autonomous_cefr_review_task",
        "schedule": 1800.0,  # A cada 30 minutos Hermes audita e melhora materiais CEFR (respeitando edições manuais)
    },
    "midnight-streak-reset-00h05": {
        "task": "apps.notifications.tasks.reset_expired_streaks_task",
        "schedule": crontab(hour=0, minute=5),  # 00:05 Horário de Brasília
    },
    "daily-streak-reminders-18h": {
        "task": "apps.notifications.tasks.send_daily_streak_reminders_task",
        "schedule": crontab(hour=18, minute=0),  # 18:00 Horário de Brasília
    },
    "weekly-progress-reports-sunday-19h": {
        "task": "apps.notifications.tasks.send_weekly_progress_reports_task",
        "schedule": crontab(
            hour=19, minute=0, day_of_week=0
        ),  # Domingo 19:00 Horário de Brasília
    },
    "inactivity-nudges-14h": {
        "task": "apps.notifications.tasks.send_inactivity_nudges_task",
        "schedule": crontab(hour=14, minute=0),  # 14:00 Horário de Brasília
    },
    "monthly-competition-reset-day-1": {
        "task": "apps.notifications.tasks.close_monthly_competition_task",
        "schedule": crontab(
            hour=9, minute=0, day_of_month=1
        ),  # Todo dia 1 às 09:00 Horário de Brasília
    },
    "check-waha-health-every-30-mins": {
        "task": "apps.notifications.tasks.check_waha_health_task",
        "schedule": 1800.0,  # A cada 30 min verifica Evolution/WAHA, tenta auto-restart e notifica a Tatiana no sistema se cair
    },
    "run-whatsapp-monthly-schedules-every-15-mins": {
        "task": "apps.notifications.tasks.run_whatsapp_monthly_schedules_task",
        "schedule": 900.0,  # A cada 15 min verifica agendamentos mensais de WhatsApp (com regra de dia útil)
    },
}

# Django Channels e camada de WebSockets
# Usa RedisChannelLayer automaticamente sempre que houver um Redis valido (multi-worker & Celery safe),
# exceto quando USE_REDIS_CHANNELS=false for definido explicitamente.
_USE_REDIS_CHANNELS_ENV = os.getenv("USE_REDIS_CHANNELS")
if _USE_REDIS_CHANNELS_ENV is not None:
    _ENABLE_REDIS_CHANNELS = _USE_REDIS_CHANNELS_ENV.lower() in ("true", "1", "yes")
else:
    _ENABLE_REDIS_CHANNELS = IS_VALID_REDIS_URL

if _ENABLE_REDIS_CHANNELS and IS_VALID_REDIS_URL:
    CHANNEL_LAYERS = {
        "default": {
            "BACKEND": "channels_redis.core.RedisChannelLayer",
            "CONFIG": {
                "hosts": [
                    {
                        "address": REDIS_URL,
                        "socket_timeout": 30,
                        "socket_connect_timeout": 5,
                        "socket_keepalive": True,
                        "health_check_interval": 30,
                    }
                ],
            },
        },
    }
else:
    CHANNEL_LAYERS = {
        "default": {
            "BACKEND": "channels.layers.InMemoryChannelLayer",
        },
    }

#    CORS & CSRF HEADERS (100% dirigidos por ambiente, sem URLs hardcoded)
def _normalize_origin(raw: str) -> str:
    val = (raw or "").strip().rstrip("/")
    if not val:
        return ""
    if not val.startswith(("http://", "https://", "capacitor://")):
        val = f"https://{val}"
    parsed = urlparse(val)
    if parsed.scheme in ("http", "https", "capacitor") and parsed.netloc:
        return f"{parsed.scheme}://{parsed.netloc}"
    return ""


FRONTEND_URL = os.getenv("FRONTEND_URL", "").strip().rstrip("/")
HUB_FRONTEND_URL = os.getenv("HUB_FRONTEND_URL", "").strip().rstrip("/")
BACKEND_BASE_URL = os.getenv("BACKEND_BASE_URL", "").strip().rstrip("/")

ALLOWED_FRONTEND_ORIGINS: list[str] = []
for _raw_origin in (
    [FRONTEND_URL, HUB_FRONTEND_URL]
    + os.getenv("ALLOWED_FRONTEND_ORIGINS", "").split(",")
    + os.getenv("CORS_ALLOWED_ORIGINS", "").split(",")
):
    _norm = _normalize_origin(_raw_origin)
    if _norm and _norm not in ALLOWED_FRONTEND_ORIGINS:
        ALLOWED_FRONTEND_ORIGINS.append(_norm)

CORS_ALLOW_ALL_ORIGINS = False
CORS_ALLOWED_ORIGINS: list[str] = list(ALLOWED_FRONTEND_ORIGINS)
if DEBUG:
    for _dev_origin in (
        "http://127.0.0.1:3000",
        "http://localhost:3000",
        "http://127.0.0.1:3001",
        "http://localhost:3001",
        "http://127.0.0.1:8000",
        "http://localhost:8000",
        "http://127.0.0.1:8080",
        "http://localhost:8080",
        "capacitor://localhost",
        "http://localhost",
    ):
        if _dev_origin not in CORS_ALLOWED_ORIGINS:
            CORS_ALLOWED_ORIGINS.append(_dev_origin)

CORS_ALLOW_CREDENTIALS = True
CORS_ALLOW_METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]

from corsheaders.defaults import default_headers

CORS_ALLOW_HEADERS = list(default_headers) + [
    "accept-encoding",
    "accept-language",
    "connection",
    "host",
    "origin",
    "referer",
    "sec-fetch-dest",
    "sec-fetch-mode",
    "sec-fetch-site",
    "sec-websocket-key",
    "sec-websocket-version",
    "sec-websocket-protocol",
    "sec-ch-ua",
    "sec-ch-ua-mobile",
    "sec-ch-ua-platform",
    "x-timezone",
    "x-cron-secret",
    "x-cron-token",
    "sentry-trace",
    "baggage",
    "cache-control",
    "pragma",
    "if-modified-since",
    "if-none-match",
    "x-request-id",
    "x-load-test-secret",
]

CORS_EXPOSE_HEADERS = ["x-request-id", "content-disposition", "content-type"]

# Regexes de CORS somente via ambiente (e localhost em DEBUG), nunca wildcard genérico de subdomínios Vercel
CORS_ALLOWED_ORIGIN_REGEXES = [
    rx.strip()
    for rx in os.getenv("CORS_ALLOWED_ORIGIN_REGEXES", "").split(",")
    if rx.strip()
]
if DEBUG:
    CORS_ALLOWED_ORIGIN_REGEXES.extend(
        [
            r"^http://localhost(:\d+)?$",
            r"^http://127\.0\.0\.1(:\d+)?$",
        ]
    )

CSRF_TRUSTED_ORIGINS: list[str] = []
for _raw_csrf in (
    ALLOWED_FRONTEND_ORIGINS
    + [os.getenv("DOMAIN", ""), BACKEND_BASE_URL]
    + os.getenv("CSRF_TRUSTED_ORIGINS", "").split(",")
):
    _norm_csrf = _normalize_origin(_raw_csrf)
    if _norm_csrf and _norm_csrf.startswith(("http://", "https://")) and _norm_csrf not in CSRF_TRUSTED_ORIGINS:
        CSRF_TRUSTED_ORIGINS.append(_norm_csrf)

if DEBUG:
    for _dev_csrf in ("http://localhost:3000", "http://127.0.0.1:3000"):
        if _dev_csrf not in CSRF_TRUSTED_ORIGINS:
            CSRF_TRUSTED_ORIGINS.append(_dev_csrf)

_domain_origin = _normalize_origin(os.getenv("DOMAIN", ""))
if _domain_origin and _domain_origin not in CORS_ALLOWED_ORIGINS:
    CORS_ALLOWED_ORIGINS.append(_domain_origin)

#    INTERNACIONALIZAÇÃO & TEMPO                                        
LANGUAGE_CODE = "pt-br"
TIME_ZONE = "America/Sao_Paulo"
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
MEDIA_URL = "/media/"
_default_media = "/app/media" if os.path.exists("/app") else (BASE_DIR / "media")
MEDIA_ROOT = os.getenv("MEDIA_ROOT", str(_default_media))

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

#    SEGURANÇA E ADMINS (RBAC)                                          
SUPERADMIN_EMAILS = [
    e.strip().lower()
    for e in os.getenv(
        "SUPERADMIN_EMAILS", ""
    ).split(",")
    if e.strip()
]
PROGRAMMER_USERNAMES = [
    u.strip()
    for u in os.getenv("PROGRAMMER_USERNAMES", "").split(",")
    if u.strip()
]
PLANS_BETA_USERNAMES = [
    u.strip().lower()
    for u in os.getenv("PLANS_BETA_USERNAMES", "caio.sampaio").split(",")
    if u.strip()
]
ADMIN_USERNAMES = [
    u.strip()
    for u in os.getenv("ADMIN_USERNAMES", "").split(",")
    if u.strip()
]
LEARNING_TRAILS_ALLOWED_USERS = os.getenv("LEARNING_TRAILS_ALLOWED_USERS", "").strip()

#    MODELAGEM DE IA E PROVEDORES                                       
LLM_MODEL = os.getenv("LLM_MODEL", "meta-llama/Llama-3.1-8B-Instruct:novita")
LLM_PROVIDER = os.getenv("LLM_PROVIDER", "groq")  # groq, meta_llama, gemini
GROQ_MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")
EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "BAAI/bge-large-en-v1.5")
AI_CACHE_ENABLED = os.getenv("AI_CACHE_ENABLED", "true").lower() in ("true", "1", "yes")
AI_CACHE_TTL = int(os.getenv("AI_CACHE_TTL", "86400"))

#    NOTIFICAÇÕES, SMTP (GMAIL PRIMÁRIO) & BREVO FALLBACK              
def _normalize_email_host(raw: str) -> str:
    host = (raw or "").strip().strip('"').strip("'")
    if not host:
        return ""
    if host.startswith("://"):
        host = host[3:]
    for prefix in ("smtp://", "smtps://", "http://", "https://"):
        if host.lower().startswith(prefix):
            host = host[len(prefix):]
    host = host.strip().strip("/")
    if host.lower() == "gmail.com":
        return "smtp.gmail.com"
    return host


DEV_NOTIFICATION_EMAIL = os.getenv(
    "DEV_NOTIFICATION_EMAIL", os.getenv("EMAIL_FEEDBACK", "")
)
EMAIL_BACKEND = (
    os.getenv("EMAIL_BACKEND", "django.core.mail.backends.smtp.EmailBackend")
    .strip()
    .strip('"')
    .strip("'")
)
EMAIL_HOST = _normalize_email_host(os.getenv("EMAIL_HOST") or os.getenv("SMTP_HOST", ""))
EMAIL_PORT = int((os.getenv("EMAIL_PORT") or os.getenv("SMTP_PORT") or "587").strip().strip('"').strip("'"))
EMAIL_USE_SSL = (
    os.getenv("EMAIL_USE_SSL", "True" if EMAIL_PORT == 465 else "False")
    .strip()
    .strip('"')
    .strip("'")
    .lower()
    in ("true", "1", "yes", "t")
)
EMAIL_USE_TLS = (
    os.getenv("EMAIL_USE_TLS", "True" if EMAIL_PORT == 587 and not EMAIL_USE_SSL else "False")
    .strip()
    .strip('"')
    .strip("'")
    .lower()
    in ("true", "1", "yes", "t")
)
if EMAIL_USE_SSL and EMAIL_USE_TLS:
    EMAIL_USE_TLS = False
EMAIL_HOST_USER = (
    (os.getenv("EMAIL_HOST_USER") or os.getenv("SMTP_USER") or "")
    .strip()
    .strip('"')
    .strip("'")
)
EMAIL_HOST_PASSWORD = (
    (os.getenv("EMAIL_HOST_PASSWORD") or os.getenv("SMTP_PASSWORD") or "")
    .strip()
    .strip('"')
    .strip("'")
)
EMAIL_TIMEOUT = int(os.getenv("EMAIL_TIMEOUT", "12"))
DEFAULT_FROM_EMAIL = (
    (os.getenv("DEFAULT_FROM_EMAIL") or EMAIL_HOST_USER or "")
    .strip()
    .strip('"')
    .strip("'")
)

#    GOOGLE OAUTH & REDIRECTS                                           
GOOGLE_CLIENT_ID = os.getenv("GOOGLE_CLIENT_ID") or os.getenv(
    "NEXT_PUBLIC_GOOGLE_CLIENT_ID", ""
)
GOOGLE_CLIENT_SECRET = os.getenv("GOOGLE_CLIENT_SECRET", "")
USE_X_FORWARDED_HOST = os.getenv("USE_X_FORWARDED_HOST", "true").lower() in ("true", "1", "yes")

#    LOGGING E MONITORAMENTO                                           
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "standard": {
            "format": "[%(asctime)s] [%(levelname)s] [%(name)s]: %(message)s",
            "datefmt": "%Y-%m-%d %H:%M:%S",
        },
        "simple": {
            "format": "%(levelname)s %(message)s",
        },
    },
    "handlers": {
        "console": {
            "level": LOG_LEVEL,
            "class": "logging.StreamHandler",
            "formatter": "standard",
        },
    },
    "root": {
        "handlers": ["console"],
        "level": LOG_LEVEL,
    },
    "loggers": {
        "django": {
            "handlers": ["console"],
            "level": "INFO",
            "propagate": False,
        },
        "django.server": {
            "handlers": ["console"],
            "level": "INFO",
            "propagate": False,
        },
        "apps": {
            "handlers": ["console"],
            "level": LOG_LEVEL,
            "propagate": False,
        },
        "performance": {
            "handlers": ["console"],
            "level": "INFO",
            "propagate": False,
        },
        "http": {
            "handlers": ["console"],
            "level": "INFO",
            "propagate": False,
        },
        "structured_json": {
            "handlers": ["console"],
            "level": "INFO",
            "propagate": False,
        },
        "audit": {
            "handlers": ["console"],
            "level": "INFO",
            "propagate": False,
        },
        "httpx": {
            "handlers": ["console"],
            "level": "WARNING",
            "propagate": False,
        },
        "httpcore": {
            "handlers": ["console"],
            "level": "WARNING",
            "propagate": False,
        },
        "urllib3": {
            "handlers": ["console"],
            "level": "WARNING",
            "propagate": False,
        },
    },
}

#    POLÍTICA DE COBRANÇAS E MENSALIDADES                               
# Conforme modelo de negócio, mensalidades/assinaturas só serão cobradas após fevereiro de 2027.
# Por padrão, início configurado para 01/03/2027 (ajustável via SUBSCRIPTION_BILLING_START_DATE).
# Materiais do Hub cadastrados pela professora Tatiana continuam disponíveis com os preços do catálogo.
SUBSCRIPTION_BILLING_START_DATE = os.getenv(
    "SUBSCRIPTION_BILLING_START_DATE", "2027-03-01"
)
SUBSCRIPTION_BILLING_ENABLED = os.getenv(
    "SUBSCRIPTION_BILLING_ENABLED", "false"
).lower() in ("true", "1", "yes")
MP_SANDBOX_MODE = os.getenv("MP_SANDBOX_MODE", "false").lower() in (
    "true",
    "1",
    "yes",
)
MP_ACCESS_TOKEN = os.getenv("MP_ACCESS_TOKEN", "")
MP_PUBLIC_KEY = os.getenv("MP_PUBLIC_KEY", "")
MP_WEBHOOK_SECRET = os.getenv("MP_WEBHOOK_SECRET", "")
WEBHOOK_MP = os.getenv("WEBHOOK_MP", "")
MP_ACCESS_TOKEN_SANDBOX = os.getenv("MP_ACCESS_TOKEN_SANDBOX", "")
MP_PUBLIC_KEY_SANDBOX = os.getenv("MP_PUBLIC_KEY_SANDBOX", "")
MP_WEBHOOK_SECRET_SANDBOX = os.getenv("MP_WEBHOOK_SECRET_SANDBOX", "")
WEBHOOK_MP_SANDBOX = os.getenv("WEBHOOK_MP_SANDBOX", "")
MP_SANDBOX_PAYER_EMAIL = os.getenv("MP_SANDBOX_PAYER_EMAIL", "")



