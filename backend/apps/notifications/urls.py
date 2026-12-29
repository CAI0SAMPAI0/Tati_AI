from app.routing_utils import compat_path

from .views import (
    BroadcastNotificationView,
    CompetitionMonthlyCloseView,
    CompetitionTop3View,
    CronDailyStreakView,
    CronInactivityNudgesView,
    CronMonthlyCompetitionView,
    CronWeeklyReportsView,
    EmailStatusView,
    NotificationMarkReadView,
    NotificationsListView,
    NotificationsReadAllView,
    PushSubscribeView,
    SendEmailView,
    SendWhatsAppView,
    TriggerInactivityNudgesView,
    TriggerStreakRemindersView,
    TriggerWeeklyReportsView,
    VapidPublicKeyView,
)

notifications_urlpatterns = [
    compat_path("", NotificationsListView.as_view(), name="notif-list"),
    compat_path("read-all", NotificationsReadAllView.as_view(), name="notif-read-all"),
    compat_path(
        "read/<str:notification_id>",
        NotificationMarkReadView.as_view(),
        name="notif-read-alt",
    ),
    compat_path("vapid-key", VapidPublicKeyView.as_view(), name="notif-vapid"),
    compat_path("subscribe-push", PushSubscribeView.as_view(), name="notif-sub-push"),
    compat_path("subscribe", PushSubscribeView.as_view(), name="notif-sub"),
    compat_path(
        "broadcast", BroadcastNotificationView.as_view(), name="notif-broadcast"
    ),
    compat_path("send-email", SendEmailView.as_view(), name="notif-send-email"),
    compat_path("email-status", EmailStatusView.as_view(), name="notif-email-status"),
    compat_path(
        "trigger-streak-reminders",
        TriggerStreakRemindersView.as_view(),
        name="notif-trigger-streak",
    ),
    compat_path(
        "trigger-weekly-reports",
        TriggerWeeklyReportsView.as_view(),
        name="notif-trigger-weekly",
    ),
    compat_path(
        "trigger-inactivity-nudges",
        TriggerInactivityNudgesView.as_view(),
        name="notif-trigger-inactivity",
    ),
    compat_path(
        "cron/daily-streak", CronDailyStreakView.as_view(), name="notif-cron-streak"
    ),
    compat_path(
        "cron/weekly-reports", CronWeeklyReportsView.as_view(), name="notif-cron-weekly"
    ),
    compat_path(
        "cron/inactivity-nudges",
        CronInactivityNudgesView.as_view(),
        name="notif-cron-inactivity",
    ),
    compat_path(
        "cron/monthly-competition",
        CronMonthlyCompetitionView.as_view(),
        name="notif-cron-competition",
    ),
    compat_path(
        "competition/monthly-close",
        CompetitionMonthlyCloseView.as_view(),
        name="notif-comp-close",
    ),
    compat_path(
        "competition/top3", CompetitionTop3View.as_view(), name="notif-comp-top3"
    ),
    compat_path(
        "send-whatsapp", SendWhatsAppView.as_view(), name="notif-send-whatsapp"
    ),
    compat_path(
        "<str:notification_id>/read",
        NotificationMarkReadView.as_view(),
        name="notif-read",
    ),
]
