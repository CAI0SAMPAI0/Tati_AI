from app.routing_utils import compat_path
from apps.chat.views.chat import (
    ChatAccentsView,
    ConversationDetailView,
    ConversationMessageEditView,
    ConversationMessagesView,
    ConversationSummaryView,
    ConversationsView,
    LevelingFinishView,
    LevelingStartView,
    LevelingStatusView,
    PublicLevelingStartView,
    PublicLevelingStepView,
    PublicLevelingSubmitView,
    PublicLevelingTranscribeView,
    SendChatMessageStreamView,
    SendChatMessageView,
    SynthesizeVoiceView,
    TranscribeVoiceView,
    WordLookupView,
)
from apps.chat.views.simulations import (
    SimulationCompleteView,
    SimulationEvaluateView,
    SimulationMessageView,
    SimulationProgressView,
    SimulationScenarioDetailView,
    SimulationScenariosListView,
    SimulationStartView,
    SimulationTranscribeView,
)

chat_urlpatterns = [
    compat_path("", SendChatMessageView.as_view(), name="chat-root-post"),
    compat_path("accents", ChatAccentsView.as_view(), name="chat-accents"),
    compat_path(
        "conversations", ConversationsView.as_view(), name="chat-conversations"
    ),
    compat_path(
        "conversations/<str:conversation_id>/messages/<str:message_id>",
        ConversationMessageEditView.as_view(),
        name="chat-message-edit",
    ),
    compat_path(
        "conversations/<str:conversation_id>/messages",
        ConversationMessagesView.as_view(),
        name="chat-messages",
    ),
    compat_path(
        "conversations/<str:conversation_id>/summary",
        ConversationSummaryView.as_view(),
        name="chat-summary",
    ),
    compat_path(
        "conversations/<str:conversation_id>",
        ConversationDetailView.as_view(),
        name="chat-conversation-detail",
    ),
    compat_path(
        "leveling/start", LevelingStartView.as_view(), name="chat-leveling-start"
    ),
    compat_path(
        "leveling/finish", LevelingFinishView.as_view(), name="chat-leveling-finish"
    ),
    compat_path(
        "leveling/status", LevelingStatusView.as_view(), name="chat-leveling-status"
    ),
    compat_path(
        "leveling/public/start",
        PublicLevelingStartView.as_view(),
        name="chat-leveling-public-start",
    ),
    compat_path(
        "leveling/public/step",
        PublicLevelingStepView.as_view(),
        name="chat-leveling-public-step",
    ),
    compat_path(
        "leveling/public/transcribe",
        PublicLevelingTranscribeView.as_view(),
        name="chat-leveling-public-transcribe",
    ),
    compat_path(
        "leveling/public/submit",
        PublicLevelingSubmitView.as_view(),
        name="chat-leveling-public-submit",
    ),
    compat_path(
        "message/stream",
        SendChatMessageStreamView.as_view(),
        name="chat-message-stream",
    ),
    compat_path("message", SendChatMessageView.as_view(), name="chat-message"),
    compat_path(
        "synthesize-voice", SynthesizeVoiceView.as_view(), name="chat-synthesize-voice"
    ),
    compat_path("tts", SynthesizeVoiceView.as_view(), name="chat-tts"),
    compat_path("transcribe", TranscribeVoiceView.as_view(), name="chat-transcribe"),
    compat_path("word-lookup", WordLookupView.as_view(), name="chat-word-lookup"),
]

simulation_urlpatterns = [
    compat_path(
        "scenarios", SimulationScenariosListView.as_view(), name="sim-scenarios"
    ),
    compat_path(
        "scenarios/<str:scenario_id>",
        SimulationScenarioDetailView.as_view(),
        name="sim-scenario-detail",
    ),
    compat_path("start", SimulationStartView.as_view(), name="sim-start"),
    compat_path(
        "transcribe", SimulationTranscribeView.as_view(), name="sim-transcribe"
    ),
    compat_path("message", SimulationMessageView.as_view(), name="sim-message"),
    compat_path("evaluate", SimulationEvaluateView.as_view(), name="sim-evaluate"),
    compat_path("progress", SimulationProgressView.as_view(), name="sim-progress"),
    compat_path(
        "complete/<str:scenario_id>",
        SimulationCompleteView.as_view(),
        name="sim-complete",
    ),
]
