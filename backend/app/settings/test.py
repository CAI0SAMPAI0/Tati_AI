from .base import *
from django.test.runner import DiscoverRunner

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
    def setup_databases(self, **kwargs):
        config = super().setup_databases(**kwargs)
        from django.db import connection
        from apps.authentication.models import User
        from apps.chat.models import CEFRSimulation, Conversation, Message
        from apps.notifications.models import Notification
        from apps.payments.models import Order, PremiumPurchase, Subscription
        from apps.activities.models import (
            CEFRReference,
            PremiumContent,
            Flashcard,
            Module,
            ActivitySubmission,
            ScrapedActivityContent,
            UserFlashcardProgress,
            UserVocabulary,
            StudentFeedback,
            TrimestralExam,
            Trophy,
            UserTrophy,
        )
        from apps.users.models import UserError, UserOnboarding

        with connection.schema_editor() as schema_editor:
            for model in [
                User,
                Conversation,
                Message,
                CEFRSimulation,
                Notification,
                Order,
                Subscription,
                PremiumPurchase,
                PremiumContent,
                Flashcard,
                Module,
                ActivitySubmission,
                ScrapedActivityContent,
                CEFRReference,
                UserFlashcardProgress,
                UserVocabulary,
                StudentFeedback,
                TrimestralExam,
                UserError,
                UserOnboarding,
                Trophy,
                UserTrophy,
            ]:
                try:
                    schema_editor.create_model(model)
                except Exception:
                    pass
        return config


TEST_RUNNER = "app.settings.test.UnmanagedModelTestRunner"
