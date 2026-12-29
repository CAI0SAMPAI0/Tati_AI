import sys
from django.apps import AppConfig


class NotificationsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.notifications"
    verbose_name = "Notificações (Brevo & WAHA)"

    def ready(self):
        # Evita iniciar em comandos de migração, build ou testes
        cmd = " ".join(sys.argv).lower()
        if any(
            ignored in cmd
            for ignored in [
                "migrate",
                "makemigrations",
                "collectstatic",
                "test",
                "compilemessages",
            ]
        ):
            return

        # Agendamentos periódicos são executados pelo Celery Beat na VPS 24h.
        # Só ativa o runner em thread caso ENABLE_NOTIFICATION_SCHEDULER=true seja definido explicitamente.
        import os

        enable_scheduler = os.getenv(
            "ENABLE_NOTIFICATION_SCHEDULER", "false"
        ).lower() in ("true", "1", "yes")
        if not enable_scheduler:
            return

        try:
            from .services.background_runner import BackgroundNotificationRunner

            BackgroundNotificationRunner.start()
        except Exception as e:
            import logging

            logging.getLogger(__name__).warning(
                f"[NotificationsConfig] Could not start scheduler: {e}"
            )
