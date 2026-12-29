from django.apps import apps as django_apps
from django.test.runner import DiscoverRunner

from .base import *  # noqa: F401,F403

DEBUG = False
ALLOWED_HOSTS = ["testserver", "localhost", "127.0.0.1"]
FRONTEND_URL = "https://tati-ai.vercel.app"
HUB_FRONTEND_URL = "https://tati-hub.vercel.app"
ALLOWED_FRONTEND_ORIGINS = [
    "https://tati-ai.vercel.app",
    "https://tati-hub.vercel.app",
    "http://localhost:3000",
]
CORS_ALLOWED_ORIGINS = list(ALLOWED_FRONTEND_ORIGINS)
SSRF_DNS_RESOLUTION_ENABLED = False

EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
EMAIL_HOST = ""
EMAIL_HOST_USER = ""
EMAIL_HOST_PASSWORD = ""
INSTALLED_APPS = [app for app in INSTALLED_APPS if app != "debug_toolbar"]
MIDDLEWARE = [mw for mw in MIDDLEWARE if "debug_toolbar" not in mw]

# Por padrão roda rápido em SQLite :memory:; defina TEST_USE_POSTGRES=true para integração real com PostgreSQL 18
if os.getenv("TEST_USE_POSTGRES", "false").lower() not in ("true", "1", "yes"):
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": ":memory:",
        }
    }

CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "test-cache",
    }
}
CHANNEL_LAYERS = {
    "default": {
        "BACKEND": "channels.layers.InMemoryChannelLayer",
    }
}
CELERY_BROKER_URL = "memory://"
CELERY_TASK_ALWAYS_EAGER = True
CELERY_TASK_EAGER_PROPAGATES = True

PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.MD5PasswordHasher",
]


class DisableMigrations(dict):
    def __contains__(self, item):
        return True

    def __getitem__(self, item):
        return None

    def setdefault(self, key, default=None):
        return None


MIGRATION_MODULES = DisableMigrations()


class UnmanagedModelTestRunner(DiscoverRunner):
    """
    Cria automaticamente TODAS as tabelas de modelos `managed=False` no banco de teste
    tanto em SQLite `:memory:` quanto em PostgreSQL 18 (`TEST_USE_POSTGRES=true`),
    respeitando a ordem de ForeignKeys (`users` criado antes de `django_admin_log`).
    """

    def setup_databases(self, **kwargs):
        from django.db import connection

        is_postgres = connection.vendor == "postgresql"
        toggled_models = []
        if is_postgres:
            # Em PostgreSQL todos os modelos (inclusive ArrayField e users) são criados na ordem de FKs
            for model in django_apps.get_models():
                if not model._meta.managed:
                    model._meta.managed = True
                    toggled_models.append(model)
        try:
            config = super().setup_databases(**kwargs)
        finally:
            for model in toggled_models:
                model._meta.managed = False

        if is_postgres:
            # Provisiona extensão pgvector e tabelas/colunas raw-SQL-only (cefr_documents, order_items, rag_chunks.embedding)
            with connection.cursor() as cur:
                cur.execute("CREATE EXTENSION IF NOT EXISTS vector;")
                cur.execute("""
                    CREATE TABLE IF NOT EXISTS cefr_documents (
                        id UUID PRIMARY KEY,
                        level VARCHAR(20),
                        source_file VARCHAR(500),
                        content TEXT,
                        metadata JSONB DEFAULT '{}'::jsonb,
                        embedding vector(384),
                        created_at TIMESTAMPTZ DEFAULT now()
                    );
                    """)
                cur.execute("""
                    CREATE TABLE IF NOT EXISTS order_items (
                        id UUID PRIMARY KEY,
                        order_id UUID,
                        content_id VARCHAR(255),
                        price NUMERIC(10, 2) DEFAULT 0,
                        created_at TIMESTAMPTZ DEFAULT now()
                    );
                    """)
                cur.execute(
                    "ALTER TABLE rag_chunks ADD COLUMN IF NOT EXISTS embedding vector(384);"
                )
                cur.execute(
                    "ALTER TABLE premium_content ADD COLUMN IF NOT EXISTS secure_pages JSONB DEFAULT '[]'::jsonb;"
                )
        else:
            existing_tables = set(connection.introspection.table_names())
            unmanaged_models = [
                model
                for model in django_apps.get_models()
                if not model._meta.managed
                and model._meta.db_table not in existing_tables
            ]
            with connection.schema_editor() as schema_editor:
                for model in unmanaged_models:
                    try:
                        schema_editor.create_model(model)
                    except Exception:
                        pass
        return config

    def teardown_databases(self, old_config, **kwargs):
        from django.db import connections

        for conn in connections.all():
            if conn.vendor == "postgresql":
                db_name = conn.settings_dict.get("NAME")
                if db_name and str(db_name).startswith("test_"):
                    try:
                        with conn.cursor() as cur:
                            cur.execute(
                                "SELECT pg_terminate_backend(pid) "
                                "FROM pg_stat_activity "
                                "WHERE datname = %s AND pid <> pg_backend_pid();",
                                [db_name],
                            )
                    except Exception:
                        pass
        return super().teardown_databases(old_config, **kwargs)


TEST_RUNNER = "app.settings.test.UnmanagedModelTestRunner"
