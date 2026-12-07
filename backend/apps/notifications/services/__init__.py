import httpx

from .email_service import (
    BrevoEmailService,
    EmailService,
    _html_to_plain_text,
    _normalize_smtp_host,
    _resolve_smtp_from_header,
    get_brevo_api_key,
    get_verified_sender_email,
)
from .email_templates import (
    build_daily_streak_reminder_email_html,
    build_inactivity_nudge_email_html,
    build_new_activity_email_html,
    build_standard_email_html,
    build_streak_broken_email_html,
    build_streak_milestone_email_html,
    build_test_new_activity_email_html,
    build_weekly_report_email_html,
)
from .push_dispatcher import (
    STREAK_CATEGORIES,
    NotificationDispatcher,
    NotificationService,
    _send_fcm_v1_admin_sdk,
    is_streak_notification,
    resolve_notification_target_url,
)
from .scheduler_service import NotificationSchedulerService
from .eligibility import (
    DEFAULT_EMAIL_NOTIFICATION_CATEGORIES,
    EMAIL_NOTIFICATION_CATEGORY_KEYS,
    INACTIVITY_NOTIFICATION_CUTOFF_DAYS,
    can_receive_system_notification,
    get_user_last_activity_dt,
    is_notifications_globally_disabled,
    is_user_inactive_over_days,
    normalize_email_notification_categories,
)
from .background_runner import BRT_ZONE, BackgroundNotificationRunner
from .waha_client import WahaHttpClient, WahaService
from .whatsapp import WAHA_API_KEY, WAHA_API_URL, WahaWhatsAppService

__all__ = [
    "httpx",
    "BrevoEmailService",
    "EmailService",
    "WahaWhatsAppService",
    "WahaHttpClient",
    "WahaService",
    "BackgroundNotificationRunner",
    "BRT_ZONE",
    "NotificationService",
    "NotificationDispatcher",
    "NotificationSchedulerService",
    "INACTIVITY_NOTIFICATION_CUTOFF_DAYS",
    "EMAIL_NOTIFICATION_CATEGORY_KEYS",
    "DEFAULT_EMAIL_NOTIFICATION_CATEGORIES",
    "normalize_email_notification_categories",
    "get_user_last_activity_dt",
    "is_user_inactive_over_days",
    "is_notifications_globally_disabled",
    "can_receive_system_notification",
    "get_brevo_api_key",
    "get_verified_sender_email",
    "_normalize_smtp_host",
    "_resolve_smtp_from_header",
    "_html_to_plain_text",
    "build_standard_email_html",
    "build_new_activity_email_html",
    "build_daily_streak_reminder_email_html",
    "build_weekly_report_email_html",
    "build_inactivity_nudge_email_html",
    "build_streak_broken_email_html",
    "build_streak_milestone_email_html",
    "build_test_new_activity_email_html",
    "STREAK_CATEGORIES",
    "is_streak_notification",
    "resolve_notification_target_url",
    "_send_fcm_v1_admin_sdk",
    "WAHA_API_URL",
    "WAHA_API_KEY",
]
