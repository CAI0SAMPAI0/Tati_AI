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

SECRET_KEY = (
    os.getenv("JWT_SECRET_KEY")
    or os.getenv("SECRET_KEY")
    or "django-insecure-tati-ai-super-secret-key-2026"
)
DEBUG = os.getenv("DEBUG", "False").lower() in ("true", "1", "t")

ALLOWED_HOSTS = ["*"]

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


# Ativa debug_toolbar apenas se explicitamente habilitado via variável de ambiente (desativado por padrão em produção/HF)
# Ativa debug_toolbar em desenvolvimento local (DEBUG=True) ou se ENABLE_DEBUG_TOOLBAR=true (desativado por padrão em produção/HF)
_is_debug_mode = os.getenv("DEBUG", "False").lower() in ("true", "1")
_enable_debug_toolbar = os.getenv("ENABLE_DEBUG_TOOLBAR", "true" if _is_debug_mode else "false").lower() in ("true", "1")

if _enable_debug_toolbar:
    INSTALLED_APPS.append("debug_toolbar")
    MIDDLEWARE.insert(2, "debug_toolbar.middleware.DebugToolbarMiddleware")
    DEBUG_TOOLBAR_CONFIG = {
        "SHOW_TOOLBAR_CALLBACK": lambda req: True,
        "RENDER_PANELS": True,
    }
    INTERNAL_IPS = ["127.0.0.1", "localhost", "172.18.0.1", "172.17.0.1", "172.19.0.1"]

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

    # Quando 'db' não resolve na rede local (ex: rodando no Windows ou no docker-compose local sem serviço db),
    # conecta automaticamente ao PostgreSQL de produção na VPS (216.22.31.110)
    if pg_host == "db":
        import socket
        try:
            socket.gethostbyname("db")
        except OSError:
            vps_host = os.getenv("VPS_DB_HOST", "216.22.31.110")
            try:
                with socket.create_connection((vps_host, pg_port), timeout=2.0):
                    return f"postgresql://{pg_user}:{quoted_pass}@{vps_host}:{pg_port}/{pg_db}"
            except OSError:
                return None

    return f"postgresql://{pg_user}:{quoted_pass}@{pg_host}:{pg_port}/{pg_db}"

_RESOLVED_PG_URL = _resolve_postgres_url()

DATABASE_URL = (
    _clean_db_url(os.getenv("DATABASE_URL"))
    or _clean_db_url(os.getenv("DATABASE_PUBLIC_URL"))
    or _RESOLVED_PG_URL
    or _clean_db_url(os.getenv("SUPABASE_DB_URL"))
    or _clean_db_url(os.getenv("WHATSAPP_SESSIONS_POSTGRESQL_URL"))
    or _clean_db_url(os.getenv("POSTGRES_URL"))
)
if os.getenv("USE_LOCAL_DB", "false").lower() in ("true", "1", "yes") and _RESOLVED_PG_URL:
    DATABASE_URL = _RESOLVED_PG_URL

if DATABASE_URL:
    os.environ["DATABASE_URL"] = DATABASE_URL
    # Para o Supabase Pooler (limite estrito de conexões simultâneas no plano e timeouts do Supavisor),
    # manter conexões abertas (conn_max_age > 0) causa 'SSL SYSCALL error: EOF detected' e esgotamento do pool
    # de clientes em menos de 1 minuto. Deve ser 0 para fechar a cada requisição limpa.
    is_supabase = "supabase" in DATABASE_URL
    IS_SERVERLESS = os.getenv("SERVERLESS", "false").lower() in ("true", "1", "yes")
    conn_max_age = 0 if (is_supabase or IS_SERVERLESS) else int(os.getenv("DB_CONN_MAX_AGE", "60"))
    conn_health_checks = False if (is_supabase or IS_SERVERLESS) else True

    db_config = dj_database_url.parse(
        DATABASE_URL,
        conn_max_age=conn_max_age,
        conn_health_checks=conn_health_checks,
    )
    if "pooler.supabase.com" in str(db_config.get("HOST", "")):
        if str(db_config.get("PORT", "")) in ("5432", ""):
            db_config["PORT"] = 6543

    db_options = db_config.setdefault("OPTIONS", {})
    db_options["connect_timeout"] = 10
    if IS_SERVERLESS:
        # Em modo SERVERLESS (Railway App-Sleeping), desativa TCP keepalives persistentes
        # para garantir zero tráfego de rede outbound após cada request e permitir hibernação em 10 min.
        db_options["keepalives"] = 0
    else:
        # Keepalives TCP para proxies do PostgreSQL (Railway tokaido.proxy.rlwy.net, Supabase, etc.)
        db_options["keepalives"] = 1
        db_options["keepalives_idle"] = 30
        db_options["keepalives_interval"] = 10
        db_options["keepalives_count"] = 5
    DATABASES = {"default": db_config}
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "db.sqlite3",
        }
    }

#    CACHE (UPSTASH REDIS / DJANGO CACHE BACKEND)                      
UPSTASH_REDIS_URL = os.getenv("UPSTASH_REDIS_URL")
REDIS_URL = os.getenv("REDIS_URL", UPSTASH_REDIS_URL)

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
if _validate_broker_url(_RAW_CELERY_BROKER):
    CELERY_BROKER_URL = _RAW_CELERY_BROKER
elif IS_VALID_REDIS_URL:
    CELERY_BROKER_URL = REDIS_URL
else:
    CELERY_BROKER_URL = "memory://"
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
    "warmup-waha-17h50": {
        "task": "apps.notifications.tasks.warmup_waha_session_task",
        "schedule": crontab(hour=17, minute=50),  # 17:50 Horário de Brasília (aquece WAHA)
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
}

# Django Channels e camada de WebSockets
# Usa RedisChannelLayer automaticamente sempre que houver um Redis valido (multi-worker & Celery safe),
# exceto no HF Spaces ou quando USE_REDIS_CHANNELS=false for definido explicitamente.
_USE_REDIS_CHANNELS_ENV = os.getenv("USE_REDIS_CHANNELS")
_IS_HF_SPACE = bool(os.getenv("SPACE_ID"))
if _USE_REDIS_CHANNELS_ENV is not None:
    _ENABLE_REDIS_CHANNELS = _USE_REDIS_CHANNELS_ENV.lower() in ("true", "1", "yes")
else:
    _ENABLE_REDIS_CHANNELS = IS_VALID_REDIS_URL and not _IS_HF_SPACE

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

#    CORS HEADERS                                                       
CORS_ALLOW_ALL_ORIGINS = False
CORS_ALLOWED_ORIGINS = [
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
    "https://tati-ai.vercel.app",
    "https://tati-ai-git-main-caio-andrades-projects.vercel.app",
    "https://tati-hub.vercel.app",
]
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


# Origens permitidas dinâmicas para Railway, Hugging Face Spaces e Vercel (estritamente prefixadas)
CORS_ALLOWED_ORIGIN_REGEXES = [
    r"^https://tati-ai(-[a-z0-9\-]+)?\.vercel\.app$",
    r"^https://tati-hub(-[a-z0-9\-]+)?\.vercel\.app$",
    r"^https://tati-ai-git-[a-z0-9\-]+\.vercel\.app$",
    r"^https://[a-z0-9\-]+\.up\.railway\.app$",
    r"^https://caio007-tati-ai-backend\.hf\.space$",
    r"^http://localhost(:\d+)?$",
    r"^http://127\.0\.0\.1(:\d+)?$",
]

CSRF_TRUSTED_ORIGINS = [
    "https://tati-ai.vercel.app",
    "https://tati-hub.vercel.app",
    "https://caio007-tati-ai-backend.hf.space",
    "http://localhost:3000",
    "http://127.0.0.1:3000",
]

_railway_domain = (os.getenv("RAILWAY_PUBLIC_DOMAIN") or os.getenv("RAILWAY_STATIC_URL") or "").strip().rstrip("/")
if _railway_domain:
    _clean_rw = _railway_domain if _railway_domain.startswith(("http://", "https://")) else f"https://{_railway_domain}"
    if _clean_rw not in CSRF_TRUSTED_ORIGINS:
        CSRF_TRUSTED_ORIGINS.append(_clean_rw)

_domain_env = (os.getenv("DOMAIN") or "").strip().rstrip("/")
if _domain_env:
    _clean_dom = _domain_env if _domain_env.startswith(("http://", "https://")) else f"https://{_domain_env}"
    if _clean_dom not in CSRF_TRUSTED_ORIGINS:
        CSRF_TRUSTED_ORIGINS.append(_clean_dom)
    if _clean_dom not in CORS_ALLOWED_ORIGINS:
        CORS_ALLOWED_ORIGINS.append(_clean_dom)

_extra_csrf = [o.strip() for o in os.getenv("CSRF_TRUSTED_ORIGINS", "").split(",") if o.strip()]
for _origin in _extra_csrf:
    if _origin not in CSRF_TRUSTED_ORIGINS:
        CSRF_TRUSTED_ORIGINS.append(_origin)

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
ADMIN_USERNAMES = [
    u.strip()
    for u in os.getenv("ADMIN_USERNAMES", "").split(",")
    if u.strip()
]
LEARNING_TRAILS_ALLOWED_USERS = os.getenv("LEARNING_TRAILS_ALLOWED_USERS", "professor,programador").strip()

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
FRONTEND_URL = os.getenv("FRONTEND_URL", "")
BACKEND_BASE_URL = os.getenv("BACKEND_BASE_URL", "")
USE_X_FORWARDED_HOST = True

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



