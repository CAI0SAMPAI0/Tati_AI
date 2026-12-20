from typing import Optional, List, Dict, Any
from pydantic import BaseModel, Field
import uuid


class DashboardMetricsOut(BaseModel):
    total_students: int
    active_students_this_week: int
    average_streak_days: float
    total_messages_exchanged: int
    total_exercises_completed: int
    top_performer: Optional[str] = None


class StudentSummaryOut(BaseModel):
    username: str
    name: str
    email: Optional[str] = ""
    role: str
    level: str
    total_xp: int
    streak_count: int
    is_exempt: bool = False
    is_premium_active: bool = False
    last_study_date: Optional[str] = None
    created_at: Optional[str] = None


class StudentDetailOut(StudentSummaryOut):
    profile: Optional[Dict[str, Any]] = {}
    streak_data: Optional[Dict[str, Any]] = {}
    xp_data: Optional[Dict[str, Any]] = {}
    study_goals: Optional[List[Any]] = []




class SubmissionReportOut(BaseModel):
    id: uuid.UUID
    username: str
    activity_type: str
    score: int
    created_at: Optional[str] = None


class FinancialSummaryOut(BaseModel):
    total_revenue: float
    active_subscriptions: int
    orders_count: int
    currency: str = "BRL"


class WeeklyActivityDayOut(BaseModel):
    day: str
    grammar: int = 0
    reading: int = 0
    listening: int = 0
    pronunciation: int = 0
    speaking: int = 0
    vocabulary: int = 0
    flashcards: int = 0
    games: int = 0
    musics: int = 0
    news: int = 0
    exam: int = 0
    other: int = 0


class WeeklyComparisonOut(BaseModel):
    active_students_prev: int
    total_activities_prev: int
    diff_students: int
    diff_activities: int
    diff_students_pct: Optional[float] = None
    diff_activities_pct: Optional[float] = None


class WeeklyActivityReportOut(BaseModel):
    week_offset: int = 0
    start_date: str
    end_date: str
    date_label: str
    is_current_week: bool
    active_students: int
    total_activities: int
    comparison: Optional[WeeklyComparisonOut] = None
    weekly_activity: List[WeeklyActivityDayOut]


# Schemas de entrada movidos de dashboard/api.py


class StudentUpdateInput(BaseModel):
    level: Optional[str] = None
    custom_prompt: Optional[str] = None
    whatsapp_number: Optional[str] = None
    phone: Optional[str] = None
    allow_whatsapp_notifications: Optional[bool] = None


class StudentNudgeInput(BaseModel):
    message: str


class TrailSaveInput(BaseModel):
    trail: Dict[str, Any]


class TrailTemplateInput(BaseModel):
    level: str = "B1"


class TrailUnlockBossInput(BaseModel):
    phase_id: str


class TrailGenerateExamInput(BaseModel):
    phase_id: Optional[str] = None
    num_questions: Optional[int] = 10


class TrailCloneInput(BaseModel):
    target_usernames: List[str]
    selected_phase_ids: Optional[List[str]] = None
    selected_step_ids: Optional[List[str]] = None
    mode: Optional[str] = "replace"
    source_trail: Optional[Dict[str, Any]] = None


class TrailStepToggleInput(BaseModel):
    phase_id: Optional[str] = ""
    step_id: str
    is_completed: Optional[bool] = None


class TrailAccessInput(BaseModel):
    is_unlocked: bool


class FlashcardDeckInput(BaseModel):
    title: Optional[str] = None
    level: Optional[str] = None
    levels: Optional[Any] = None
    description: Optional[str] = None
    flashcards: Optional[List[Dict[str, Any]]] = None
    cards: Optional[List[Dict[str, Any]]] = None
    is_published: Optional[bool] = None
    target_students: Optional[List[str]] = None


class FlashcardBulkActionInput(BaseModel):
    deck_ids: List[str] = []
    action: Optional[str] = None
    is_published: Optional[bool] = None


class FlashcardAIGenerateInput(BaseModel):
    theme: str
    level: Optional[str] = "B1"
    levels: Optional[List[str]] = []
    count: Optional[int] = 10
    with_images: Optional[bool] = True


class SimulationInput(BaseModel):
    name: Optional[str] = "Nova Simulação"
    description: Optional[str] = ""
    difficulty: Optional[str] = "all"
    levels: Optional[List[str]] = []
    system_prompt: Optional[str] = ""
    emoji: Optional[str] = "🎭"
    is_published: Optional[bool] = True
    is_active: Optional[bool] = True
    initial_message: Optional[str] = ""
    target_students: Optional[List[str]] = None


class GameInput(BaseModel):
    title: Optional[str] = ""
    description: Optional[str] = ""
    wordwall_url: Optional[str] = ""
    levels: Optional[Any] = ["ALL"]
    is_published: Optional[bool] = True


class NewsInput(BaseModel):
    title: Optional[str] = ""
    url: Optional[str] = ""
    description: Optional[str] = ""
    levels: Optional[Any] = ["ALL"]
    thumbnail_url: Optional[str] = None
    is_published: Optional[bool] = True


class StudentWhatsAppUpdateInput(BaseModel):
    whatsapp_number: Optional[str] = ""
    allow_whatsapp_notifications: Optional[bool] = True


class FeedbackUpdateInput(BaseModel):
    status: Optional[str] = None
    teacher_reply: Optional[str] = None


class ExamSyncInput(BaseModel):
    force_refresh: Optional[bool] = False


class ExamGenerateInput(BaseModel):
    num_questions: Optional[int] = 10
    phase_id: Optional[str] = None


class ExamResetInput(BaseModel):
    mode: Optional[str] = "clear_all"
    exam_id: Optional[str] = None


class QuestionApprovalInput(BaseModel):
    approval_status: str
    admin_notes: Optional[str] = None


class BulkApprovalInput(BaseModel):
    approval_status: Optional[str] = "approved"


class QuestionAIImproveInput(BaseModel):
    suggestion: str


class QuestionManualUpdateInput(BaseModel):
    question: Optional[str] = None
    reading_text: Optional[str] = None
    audio_text: Optional[str] = None
    options: Optional[List[str]] = None
    correct_answer: Optional[str] = None
    explanation: Optional[str] = None


class ExamTeacherGradeInput(BaseModel):
    teacher_score: Optional[float] = Field(default=None, ge=0, le=100)
    teacher_feedback: Optional[str] = None
    question_comments: Optional[Dict[str, Optional[str]]] = None
    passed: Optional[bool] = None
    clear_score: Optional[bool] = False
    approval_status: Optional[str] = None
    admin_notes: Optional[str] = None


class IntegrationsUpdateInput(BaseModel):
    notion: Optional[Dict[str, Any]] = None
    hermes: Optional[Dict[str, Any]] = None
    google_calendar: Optional[Dict[str, Any]] = None
    heygen: Optional[Dict[str, Any]] = None
    secrets: Optional[Dict[str, Optional[str]]] = None
    clear_secrets: Optional[List[str]] = None


class HeyGenTestInput(BaseModel):
    api_key: Optional[str] = None
    avatar_id: Optional[str] = None
    voice_id: Optional[str] = None


class CalendarTestInput(BaseModel):
    ical_url: Optional[str] = None
    days_ahead: Optional[int] = 7


class ApprovalItemCreateInput(BaseModel):
    item_type: str = "learning_trail"
    title: str
    summary: Optional[str] = ""
    student_username: Optional[str] = ""
    payload: Optional[Dict[str, Any]] = None
    dashboard_url: Optional[str] = ""
    created_by_source: Optional[str] = "manual"


class ApprovalItemUpdateInput(BaseModel):
    title: Optional[str] = None
    summary: Optional[str] = None
    payload: Optional[Dict[str, Any]] = None


class ApprovalActionInput(BaseModel):
    reason: Optional[str] = ""
    overrides: Optional[Dict[str, Any]] = None


class StudentGoalsUpdateInput(BaseModel):
    macro_objective: Optional[str] = None
    target_date: Optional[str] = None
    weekly_sessions_target: Optional[int] = None
    weekly_minutes_target: Optional[int] = None
    focus_skills: Optional[List[str]] = None
    study_goals: Optional[List[str]] = None
    custom_prompt: Optional[str] = None
    teacher_notes: Optional[str] = None


class TrailCoCreateInput(BaseModel):
    username: str
    teacher_brief: str
    weeks: Optional[int] = 4
    focus_topics: Optional[List[str]] = None
    use_drive_rag: Optional[bool] = True
    include_games: Optional[bool] = True
    queue_for_approval: Optional[bool] = True


class PostClassWorkflowInput(BaseModel):
    username: str
    class_notes: str
    difficulties: Optional[List[str]] = None
    vocabulary_points: Optional[List[str]] = None
    grammar_points: Optional[List[str]] = None
    create_flashcards: Optional[bool] = True
    generate_images: Optional[bool] = True
    create_simulation: Optional[bool] = True
    simulation_title: Optional[str] = None
    draft_student_message: Optional[bool] = True
    message_subject: Optional[str] = None
    message_body: Optional[str] = None
    message_channels: Optional[List[str]] = None
    update_notes_and_goals: Optional[bool] = True
    next_step_suggestion: Optional[str] = None


class NotionTestInput(BaseModel):
    api_key: Optional[str] = None


class SetupVideoUpdateInput(BaseModel):
    title: Optional[str] = ""
    description: Optional[str] = ""
    video_url: str
    enabled: Optional[bool] = True


class HermesChatInput(BaseModel):
    message: str
    session_id: Optional[str] = None
    image_base64: Optional[str] = None
    image_filename: Optional[str] = None
    file_base64: Optional[str] = None
    file_filename: Optional[str] = None
    file_mimetype: Optional[str] = None


class HermesSessionCreateInput(BaseModel):
    title: Optional[str] = ""


class HermesInstinctTestInput(BaseModel):
    api_url: Optional[str] = None
    api_key: Optional[str] = None
    protocol: Optional[str] = None


class PromptUpdateInput(BaseModel):
    content: str


class RagMaterialUpdateIn(BaseModel):
    title: Optional[str] = None
    source: Optional[str] = None
    is_active: Optional[bool] = None
    cefr_level: Optional[str] = None
    notes: Optional[str] = None
    text_content: Optional[str] = None
    file_url: Optional[str] = None
    reindex: bool = False


class RagMaterialSyncIn(BaseModel):
    include_notion: bool = True
    include_drive: bool = True


class RagTestQueryIn(BaseModel):
    query: str
    top_k: int = 5


class RagDriveFoldersIn(BaseModel):
    folder_url: Optional[str] = None
    selected_folder_ids: Optional[List[str]] = None


class RagDriveSyncIn(BaseModel):
    folder_url: Optional[str] = None
    selected_folder_ids: Optional[List[str]] = None
    max_files: int = 120
    force_reindex: bool = False


class TrailVideoSuggestScriptInput(BaseModel):
    activity_title: str
    category: str = "grammar"
    level: str = "A1"
    student_name: str = ""
    teacher_notes: str = ""
    language: str = "mixed"


class TrailVideoGenerateInput(BaseModel):
    script_text: str
    language: str = "mixed"
    speed: float = 1.0
    template_id: str = "teacher_taty"
    use_cloned_voice: bool = True