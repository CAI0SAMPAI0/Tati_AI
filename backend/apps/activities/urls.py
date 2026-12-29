from app.routing_utils import compat_path
from apps.activities.views.cefr_admin import (
    CefrAllView,
    CefrEmbeddingsStatusView,
    CefrExtractTopicsStreamView,
    CefrExtractTopicsView,
    CefrFlashcardGroupSaveView,
    CefrFlashcardGroupView,
    CefrGenerateFlashcardImagesColabView,
    CefrGenerateFlashcardsView,
    CefrGenerateSimulationsView,
    CefrImageResolveBatchView,
    CefrImageResolveView,
    CefrReferenceDetailView,
    CefrReferencesListView,
    CefrReindexEmbeddingsView,
    CefrScheduleDetailView,
    CefrScheduleRunNowView,
    CefrSchedulesListCreateView,
    CefrSimulationDetailView,
    CefrSingleFlashcardDetailView,
    CefrUploadMaterialView,
)
from apps.activities.views.flashcards import (
    FlashcardAssetAiImageView,
    FlashcardAssetColabEnqueueView,
    FlashcardAssetColabStatusView,
    FlashcardAssetUploadFromUrlView,
    FlashcardAssetUploadView,
    FlashcardDeckDetailView,
    FlashcardProgressView,
    FlashcardReviewView,
    FridayReviewView,
    ModuleDeckDetailView,
    ModulesListView,
    MyFlashcardsView,
    SmartDailyReviewView,
)
from apps.activities.views.gamification_submissions import (
    DeveloperBugReportView,
    MyFeedbacksView,
    MySubmissionsView,
    RankingView,
    StudentFeedbackCreateView,
    SubmissionsView,
    TrophiesView,
    UploadBugScreenshotView,
    WeeklyGoalView,
)
from apps.activities.views.grammar_speech_exams import (
    GrammarCacheClearView,
    GrammarTopicsView,
    PronunciationHistoryView,
    SpeechTranscribeView,
    SpeechTtsView,
    TrimestralExamCurrentView,
    TrimestralExamDetailView,
    TrimestralExamHistoryView,
    TrimestralExamResetView,
    TrimestralExamStartView,
    TrimestralExamStatusView,
    TrimestralExamSubmitView,
    VerifyPronunciationView,
)
from apps.activities.views.hub_catalog_premium import (
    AdminPremiumDetailView,
    AdminPremiumListCreateView,
    AdminPremiumSyncAllView,
    AdminPremiumSyncSingleView,
    AdminPremiumUploadView,
    CatalogCheckoutCancelView,
    CatalogCheckoutStatusView,
    CatalogCheckoutView,
    CatalogOrdersView,
    HubContentAccessView,
    HubMaterialsListView,
    HubPageView,
    PublicCatalogView,
)
from apps.activities.views.media import (
    ActivityImageProxyView,
    GamesListView,
    ListeningMaterialsView,
    LiveWorksheetsContentView,
    MusicsListView,
    NewsListView,
    PodcastCompleteView,
    PodcastDetailView,
    PodcastsListView,
    PodcastsProgressView,
    PodcastsWarmupView,
    ReadingMaterialsView,
    TestEnglishContentView,
)

# 1. /activities/*
activities_urlpatterns = [
    # Flashcards & Módulos (rotas estáticas antes do <deck_id> dinâmico)
    compat_path("flashcards/my", MyFlashcardsView.as_view(), name="act-fc-my"),
    compat_path(
        "flashcards/review/friday", FridayReviewView.as_view(), name="act-fc-friday"
    ),
    compat_path(
        "flashcards/review", FlashcardReviewView.as_view(), name="act-fc-review"
    ),
    compat_path(
        "flashcards/progress", FlashcardProgressView.as_view(), name="act-fc-progress"
    ),
    compat_path(
        "flashcards/flashcard-progress",
        FlashcardProgressView.as_view(),
        name="act-fc-progress-alias",
    ),
    compat_path(
        "flashcards/<str:deck_id>",
        FlashcardDeckDetailView.as_view(),
        name="act-fc-detail",
    ),
    compat_path(
        "modules/<str:module_id>/flashcards",
        ModuleDeckDetailView.as_view(),
        name="act-mod-fc",
    ),
    compat_path(
        "modules/<str:module_id>", ModuleDeckDetailView.as_view(), name="act-mod-detail"
    ),
    compat_path("modules", ModulesListView.as_view(), name="act-mod-list"),
    compat_path(
        "daily-review", SmartDailyReviewView.as_view(), name="act-daily-review"
    ),
    # Podcasts, Games, News, Reading, Listening, Worksheets, Musics & Image Proxy
    compat_path(
        "podcasts/recommendations", PodcastsListView.as_view(), name="act-pod-recs"
    ),
    compat_path("podcasts/warmup", PodcastsWarmupView.as_view(), name="act-pod-warmup"),
    compat_path(
        "podcasts/progress", PodcastsProgressView.as_view(), name="act-pod-progress"
    ),
    compat_path(
        "podcasts/<str:podcast_id>/complete",
        PodcastCompleteView.as_view(),
        name="act-pod-complete",
    ),
    compat_path(
        "podcasts/<str:podcast_id>", PodcastDetailView.as_view(), name="act-pod-detail"
    ),
    compat_path("podcasts", PodcastsListView.as_view(), name="act-pod-list"),
    compat_path("games", GamesListView.as_view(), name="act-games"),
    compat_path("news", NewsListView.as_view(), name="act-news"),
    compat_path("reading", ReadingMaterialsView.as_view(), name="act-reading"),
    compat_path("listening", ListeningMaterialsView.as_view(), name="act-listening"),
    compat_path(
        "test-english/image-proxy",
        ActivityImageProxyView.as_view(),
        name="act-te-img-proxy",
    ),
    compat_path(
        "test-english/content",
        TestEnglishContentView.as_view(),
        name="act-te-content",
    ),
    compat_path(
        "liveworksheets/image-proxy",
        ActivityImageProxyView.as_view(),
        name="act-lw-img-proxy",
    ),
    compat_path(
        "liveworksheets/content",
        LiveWorksheetsContentView.as_view(),
        name="act-lw-content",
    ),
    compat_path("musics", MusicsListView.as_view(), name="act-musics"),
    compat_path("grammar", GrammarTopicsView.as_view(), name="act-grammar"),
    # Gamificação & Submissões
    compat_path("ranking", RankingView.as_view(), name="act-ranking"),
    compat_path("trophies/my", TrophiesView.as_view(), name="act-trophies-my"),
    compat_path("trophies", TrophiesView.as_view(), name="act-trophies"),
    compat_path("achievements/my", TrophiesView.as_view(), name="act-achievements-my"),
    compat_path("achievements", TrophiesView.as_view(), name="act-achievements"),
    compat_path("weekly-goal", WeeklyGoalView.as_view(), name="act-weekly-goal"),
    compat_path(
        "submissions/my", MySubmissionsView.as_view(), name="act-submissions-my"
    ),
    compat_path("submissions", SubmissionsView.as_view(), name="act-submissions"),
    compat_path(
        "student-feedback",
        StudentFeedbackCreateView.as_view(),
        name="act-feedback-create",
    ),
    compat_path("my-feedbacks", MyFeedbacksView.as_view(), name="act-feedback-my"),
    compat_path(
        "developer-bug-report", DeveloperBugReportView.as_view(), name="act-bug-report"
    ),
    compat_path(
        "upload-bug-screenshot", UploadBugScreenshotView.as_view(), name="act-bug-shot"
    ),
    # Hub & Materiais Premium
    compat_path("hub/public", HubMaterialsListView.as_view(), name="act-hub-public"),
    compat_path(
        "hub/<str:content_id>/pages/<int:page_index>",
        HubPageView.as_view(),
        name="act-hub-page",
    ),
    compat_path(
        "hub/<str:content_id>/access",
        HubContentAccessView.as_view(),
        name="act-hub-access",
    ),
    compat_path("hub", HubMaterialsListView.as_view(), name="act-hub"),
    compat_path(
        "premium/<str:content_id>/access",
        HubContentAccessView.as_view(),
        name="act-premium-access",
    ),
    compat_path("premium", HubMaterialsListView.as_view(), name="act-premium"),
]

# 2. /catalog/*
catalog_urlpatterns = [
    compat_path("", PublicCatalogView.as_view(), name="catalog-root"),
    compat_path(
        "checkout/<str:payment_id>/cancel",
        CatalogCheckoutCancelView.as_view(),
        name="catalog-checkout-cancel",
    ),
    compat_path(
        "checkout/<str:payment_id>/status",
        CatalogCheckoutStatusView.as_view(),
        name="catalog-checkout-status",
    ),
    compat_path(
        "checkout/<str:payment_id>",
        CatalogCheckoutStatusView.as_view(),
        name="catalog-checkout-status-short",
    ),
    compat_path("checkout", CatalogCheckoutView.as_view(), name="catalog-checkout"),
    compat_path("orders", CatalogOrdersView.as_view(), name="catalog-orders"),
]

# 3. /grammar/*
grammar_urlpatterns = [
    compat_path("", GrammarTopicsView.as_view(), name="grammar-root"),
    compat_path(
        "cache-clear", GrammarCacheClearView.as_view(), name="grammar-cache-clear"
    ),
]

# 4. /speech/*
speech_urlpatterns = [
    compat_path(
        "verify-pronunciation",
        VerifyPronunciationView.as_view(),
        name="speech-verify-pronunciation",
    ),
    compat_path("transcribe", SpeechTranscribeView.as_view(), name="speech-transcribe"),
    compat_path("tts", SpeechTtsView.as_view(), name="speech-tts"),
    compat_path(
        "pronunciation-history",
        PronunciationHistoryView.as_view(),
        name="speech-pronunciation-history",
    ),
]

# 5. /exams/* (preserva ambos os prefixos: /exams/trimestral/* e /exams/exams/trimestral/*)
exams_urlpatterns = [
    compat_path(
        "trimestral/status", TrimestralExamStatusView.as_view(), name="exam-tri-status"
    ),
    compat_path(
        "trimestral/start", TrimestralExamStartView.as_view(), name="exam-tri-start"
    ),
    compat_path(
        "trimestral/current",
        TrimestralExamCurrentView.as_view(),
        name="exam-tri-current",
    ),
    compat_path(
        "trimestral/submit", TrimestralExamSubmitView.as_view(), name="exam-tri-submit"
    ),
    compat_path(
        "trimestral/history",
        TrimestralExamHistoryView.as_view(),
        name="exam-tri-history",
    ),
    compat_path(
        "trimestral/reset", TrimestralExamResetView.as_view(), name="exam-tri-reset"
    ),
    compat_path(
        "trimestral/<str:exam_id>",
        TrimestralExamDetailView.as_view(),
        name="exam-tri-detail",
    ),
    # Aliases legados /exams/exams/trimestral/*
    compat_path(
        "exams/trimestral/status",
        TrimestralExamStatusView.as_view(),
        name="exam-tri-status-alias",
    ),
    compat_path(
        "exams/trimestral/start",
        TrimestralExamStartView.as_view(),
        name="exam-tri-start-alias",
    ),
    compat_path(
        "exams/trimestral/current",
        TrimestralExamCurrentView.as_view(),
        name="exam-tri-current-alias",
    ),
    compat_path(
        "exams/trimestral/submit",
        TrimestralExamSubmitView.as_view(),
        name="exam-tri-submit-alias",
    ),
    compat_path(
        "exams/trimestral/history",
        TrimestralExamHistoryView.as_view(),
        name="exam-tri-history-alias",
    ),
    compat_path(
        "exams/trimestral/reset",
        TrimestralExamResetView.as_view(),
        name="exam-tri-reset-alias",
    ),
    compat_path(
        "exams/trimestral/<str:exam_id>",
        TrimestralExamDetailView.as_view(),
        name="exam-tri-detail-alias",
    ),
]

# 6. /flashcard-assets/*
flashcard_assets_urlpatterns = [
    compat_path(
        "upload-image", FlashcardAssetUploadView.as_view(), name="fc-asset-upload-img"
    ),
    compat_path(
        "upload-media", FlashcardAssetUploadView.as_view(), name="fc-asset-upload-media"
    ),
    compat_path(
        "upload-image-from-url",
        FlashcardAssetUploadFromUrlView.as_view(),
        name="fc-asset-upload-url",
    ),
    compat_path(
        "ai-image/colab/<str:job_id>",
        FlashcardAssetColabStatusView.as_view(),
        name="fc-asset-colab-status",
    ),
    compat_path(
        "ai-image/colab",
        FlashcardAssetColabEnqueueView.as_view(),
        name="fc-asset-colab-enqueue",
    ),
    compat_path(
        "ai-image", FlashcardAssetAiImageView.as_view(), name="fc-asset-ai-image"
    ),
]

# 7. /admin/premium/*
admin_premium_urlpatterns = [
    compat_path("", AdminPremiumListCreateView.as_view(), name="admin-premium-root"),
    compat_path(
        "upload", AdminPremiumUploadView.as_view(), name="admin-premium-upload"
    ),
    compat_path(
        "sync", AdminPremiumSyncAllView.as_view(), name="admin-premium-sync-all"
    ),
    compat_path(
        "<str:content_id>/sync",
        AdminPremiumSyncSingleView.as_view(),
        name="admin-premium-sync-one",
    ),
    compat_path(
        "<str:content_id>",
        AdminPremiumDetailView.as_view(),
        name="admin-premium-detail",
    ),
]

# 8. /cefr/admin/*
cefr_admin_urlpatterns = [
    compat_path("all", CefrAllView.as_view(), name="cefr-all"),
    compat_path(
        "references/<str:reference_id>",
        CefrReferenceDetailView.as_view(),
        name="cefr-ref-detail",
    ),
    compat_path("references", CefrReferencesListView.as_view(), name="cefr-refs"),
    compat_path(
        "schedules/<str:schedule_id>/run-now",
        CefrScheduleRunNowView.as_view(),
        name="cefr-sched-run-now",
    ),
    compat_path(
        "schedules/<str:schedule_id>",
        CefrScheduleDetailView.as_view(),
        name="cefr-sched-detail",
    ),
    compat_path(
        "schedules", CefrSchedulesListCreateView.as_view(), name="cefr-sched-list"
    ),
    compat_path(
        "extract-topics/stream",
        CefrExtractTopicsStreamView.as_view(),
        name="cefr-extract-topics-stream",
    ),
    compat_path(
        "extract-topics", CefrExtractTopicsView.as_view(), name="cefr-extract-topics"
    ),
    compat_path(
        "generate-flashcards",
        CefrGenerateFlashcardsView.as_view(),
        name="cefr-gen-flashcards",
    ),
    compat_path(
        "generate-simulations",
        CefrGenerateSimulationsView.as_view(),
        name="cefr-gen-simulations",
    ),
    compat_path(
        "upload-material", CefrUploadMaterialView.as_view(), name="cefr-upload-material"
    ),
    compat_path(
        "embeddings-status",
        CefrEmbeddingsStatusView.as_view(),
        name="cefr-embeddings-status",
    ),
    compat_path(
        "reindex-embeddings",
        CefrReindexEmbeddingsView.as_view(),
        name="cefr-reindex-embeddings",
    ),
    compat_path(
        "flashcards/generate-images-colab",
        CefrGenerateFlashcardImagesColabView.as_view(),
        name="cefr-fc-gen-colab",
    ),
    compat_path(
        "flashcards/group/save",
        CefrFlashcardGroupSaveView.as_view(),
        name="cefr-fc-group-save",
    ),
    compat_path(
        "flashcards/group",
        CefrFlashcardGroupView.as_view(),
        name="cefr-fc-group",
    ),
    compat_path(
        "flashcards/<str:card_id>",
        CefrSingleFlashcardDetailView.as_view(),
        name="cefr-fc-single",
    ),
    compat_path(
        "simulations/<str:sim_id>",
        CefrSimulationDetailView.as_view(),
        name="cefr-sim-detail",
    ),
]

# 9. /cefr/images/*
cefr_images_urlpatterns = [
    compat_path("resolve", CefrImageResolveView.as_view(), name="cefr-img-resolve"),
    compat_path(
        "resolve-batch",
        CefrImageResolveBatchView.as_view(),
        name="cefr-img-resolve-batch",
    ),
]
