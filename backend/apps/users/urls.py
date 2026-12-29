from app.routing_utils import compat_path
from apps.users.views import (
    AccessControlView,
    AvatarFramesView,
    AvatarStatusView,
    DailySummaryView,
    DictionaryLookupView,
    FluencyEvolutionView,
    GoalDeleteView,
    GoalListCreateView,
    GoalProgressView,
    MonthlyProgressReportView,
    NotificationPreferencesView,
    OnboardingView,
    ProgressReportDownloadView,
    ProgressReportSendEmailView,
    RankingByLevelView,
    RankingPositionView,
    RankingTop15View,
    RankingWinnersView,
    StreakDetailView,
    StreakPurchaseFreezeView,
    StreakRecordView,
    StudentTrailView,
    StudyTimeView,
    SubscriptionPermissionsView,
    TrailStepToggleView,
    VocabularyDueView,
    VocabularyListCreateView,
    WeeklyPlanProgressView,
    WeeklyPlanTransitionView,
    WeeklyPlanView,
    WeeklyProgressReportView,
    XPAwardView,
    XPView,
)

users_urlpatterns = [
    compat_path(
        "permissions/access",
        AccessControlView.as_view(),
        name="users-permissions-access",
    ),
    compat_path(
        "permissions/subscription",
        SubscriptionPermissionsView.as_view(),
        name="users-permissions-subscription",
    ),
    compat_path("streak", StreakDetailView.as_view(), name="users-streak"),
    compat_path(
        "streak/detail", StreakDetailView.as_view(), name="users-streak-detail"
    ),
    compat_path(
        "streak/record", StreakRecordView.as_view(), name="users-streak-record"
    ),
    compat_path(
        "streak/purchase-freeze",
        StreakPurchaseFreezeView.as_view(),
        name="users-streak-purchase-freeze",
    ),
    compat_path("xp", XPView.as_view(), name="users-xp"),
    compat_path("xp/award", XPAwardView.as_view(), name="users-xp-award"),
    compat_path("goals", GoalListCreateView.as_view(), name="users-goals"),
    compat_path(
        "goals/<str:goal_id>/progress",
        GoalProgressView.as_view(),
        name="users-goal-progress",
    ),
    compat_path(
        "goals/<str:goal_id>", GoalDeleteView.as_view(), name="users-goal-delete"
    ),
    compat_path(
        "vocabulary", VocabularyListCreateView.as_view(), name="users-vocabulary"
    ),
    compat_path(
        "vocabulary/add",
        VocabularyListCreateView.as_view(),
        name="users-vocabulary-add",
    ),
    compat_path(
        "vocabulary/due", VocabularyDueView.as_view(), name="users-vocabulary-due"
    ),
    compat_path(
        "dictionary/<str:word>", DictionaryLookupView.as_view(), name="users-dictionary"
    ),
    compat_path("weekly-plan", WeeklyPlanView.as_view(), name="users-weekly-plan"),
    compat_path(
        "progress/weekly-plan",
        WeeklyPlanView.as_view(),
        name="users-progress-weekly-plan",
    ),
    compat_path(
        "weekly-plan/transition",
        WeeklyPlanTransitionView.as_view(),
        name="users-weekly-plan-transition",
    ),
    compat_path(
        "progress/weekly-plan/progress",
        WeeklyPlanProgressView.as_view(),
        name="users-weekly-plan-progress",
    ),
    compat_path("trail", StudentTrailView.as_view(), name="users-trail"),
    compat_path(
        "trail/step/toggle",
        TrailStepToggleView.as_view(),
        name="users-trail-step-toggle",
    ),
    compat_path(
        "trail/step/status",
        TrailStepToggleView.as_view(),
        name="users-trail-step-status",
    ),
    compat_path("onboarding", OnboardingView.as_view(), name="users-onboarding"),
    compat_path("progress", WeeklyProgressReportView.as_view(), name="users-progress"),
    compat_path(
        "progress/reports/weekly",
        WeeklyProgressReportView.as_view(),
        name="users-progress-weekly",
    ),
    compat_path(
        "progress/reports/monthly",
        MonthlyProgressReportView.as_view(),
        name="users-progress-monthly",
    ),
    compat_path(
        "progress/study-time", StudyTimeView.as_view(), name="users-study-time"
    ),
    compat_path(
        "progress/fluency-evolution",
        FluencyEvolutionView.as_view(),
        name="users-fluency-evolution",
    ),
    compat_path(
        "progress/ranking/by-level",
        RankingByLevelView.as_view(),
        name="users-ranking-by-level",
    ),
    compat_path(
        "progress/ranking/top15", RankingTop15View.as_view(), name="users-ranking-top15"
    ),
    compat_path(
        "progress/ranking/position",
        RankingPositionView.as_view(),
        name="users-ranking-position",
    ),
    compat_path(
        "progress/ranking/winners",
        RankingWinnersView.as_view(),
        name="users-ranking-winners",
    ),
    compat_path(
        "progress/report/download",
        ProgressReportDownloadView.as_view(),
        name="users-progress-report-download",
    ),
    compat_path(
        "report/download",
        ProgressReportDownloadView.as_view(),
        name="users-report-download",
    ),
    compat_path(
        "progress/report/send-email",
        ProgressReportSendEmailView.as_view(),
        name="users-progress-report-send-email",
    ),
    compat_path(
        "progress/daily-summary",
        DailySummaryView.as_view(),
        name="users-progress-daily-summary",
    ),
    compat_path(
        "notification-preferences",
        NotificationPreferencesView.as_view(),
        name="users-notification-preferences",
    ),
]

avatar_urlpatterns = [
    compat_path("frames", AvatarFramesView.as_view(), name="avatar-frames"),
    compat_path("status", AvatarStatusView.as_view(), name="avatar-status"),
]
