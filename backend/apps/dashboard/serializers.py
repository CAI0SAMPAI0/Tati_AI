from rest_framework import serializers


class AgentTrailUpdateSerializer(serializers.Serializer):
    title = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    teacher_notes = serializers.CharField(
        required=False, allow_null=True, allow_blank=True
    )
    is_unlocked_for_student = serializers.BooleanField(required=False, default=False)
    phases = serializers.ListField(
        child=serializers.DictField(), required=False, default=list
    )


class AgentEvaluationCreateSerializer(serializers.Serializer):
    username = serializers.CharField(required=True, allow_blank=False)
    month = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    score = serializers.FloatField(
        required=False, allow_null=True, min_value=0, max_value=100
    )
    summary = serializers.CharField(required=False, allow_blank=True, default="")
    strengths = serializers.ListField(
        child=serializers.CharField(), required=False, default=list
    )
    blockers = serializers.ListField(
        child=serializers.CharField(), required=False, default=list
    )
    friendly_feedback = serializers.CharField(
        required=False, allow_blank=True, default=""
    )
    recommend_level_review = serializers.BooleanField(required=False, default=False)
    recommended_target_level = serializers.CharField(
        required=False, allow_null=True, allow_blank=True
    )
    adjust_trail_steps = serializers.ListField(
        child=serializers.DictField(), required=False, allow_null=True
    )


class AgentEncourageSerializer(serializers.Serializer):
    title = serializers.CharField(required=False, default="Taty's English Class")
    message = serializers.CharField(required=True, allow_blank=False)
    url = serializers.CharField(required=False, default="/activities", allow_blank=True)
    action_label = serializers.CharField(
        required=False, default="Acessar Taty's English Class", allow_blank=True
    )
    send_email = serializers.BooleanField(required=False, default=False)
    send_in_app = serializers.BooleanField(required=False, default=True)
    send_push = serializers.BooleanField(required=False, default=True)


class HermesSessionCreateSerializer(serializers.Serializer):
    title = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=""
    )


class HermesInstinctTestSerializer(serializers.Serializer):
    api_url = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    api_key = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    protocol = serializers.CharField(required=False, allow_null=True, allow_blank=True)


class HermesChatSerializer(serializers.Serializer):
    message = serializers.CharField(required=True, allow_blank=True)
    session_id = serializers.CharField(
        required=False, allow_null=True, allow_blank=True
    )
    image_base64 = serializers.CharField(
        required=False, allow_null=True, allow_blank=True
    )
    image_filename = serializers.CharField(
        required=False, allow_null=True, allow_blank=True
    )
    file_base64 = serializers.CharField(
        required=False, allow_null=True, allow_blank=True
    )
    file_filename = serializers.CharField(
        required=False, allow_null=True, allow_blank=True
    )
    file_mimetype = serializers.CharField(
        required=False, allow_null=True, allow_blank=True
    )


class ApprovalItemCreateSerializer(serializers.Serializer):
    item_type = serializers.CharField(required=False, default="learning_trail")
    title = serializers.CharField(required=True, allow_blank=False)
    summary = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=""
    )
    student_username = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=""
    )
    payload = serializers.DictField(required=False, allow_null=True)
    dashboard_url = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=""
    )
    created_by_source = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default="manual"
    )


class ApprovalItemUpdateSerializer(serializers.Serializer):
    title = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    summary = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    payload = serializers.DictField(required=False, allow_null=True)


class ApprovalActionSerializer(serializers.Serializer):
    reason = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=""
    )
    overrides = serializers.DictField(required=False, allow_null=True)


class PostClassWorkflowSerializer(serializers.Serializer):
    username = serializers.CharField(required=True, allow_blank=False)
    class_notes = serializers.CharField(required=True, allow_blank=True)
    difficulties = serializers.ListField(
        child=serializers.CharField(), required=False, allow_null=True
    )
    vocabulary_points = serializers.ListField(
        child=serializers.CharField(), required=False, allow_null=True
    )
    grammar_points = serializers.ListField(
        child=serializers.CharField(), required=False, allow_null=True
    )
    create_flashcards = serializers.BooleanField(required=False, default=True)
    generate_images = serializers.BooleanField(required=False, default=True)
    create_simulation = serializers.BooleanField(required=False, default=True)
    simulation_title = serializers.CharField(
        required=False, allow_null=True, allow_blank=True
    )
    draft_student_message = serializers.BooleanField(required=False, default=True)
    message_subject = serializers.CharField(
        required=False, allow_null=True, allow_blank=True
    )
    message_body = serializers.CharField(
        required=False, allow_null=True, allow_blank=True
    )
    message_channels = serializers.ListField(
        child=serializers.CharField(), required=False, allow_null=True
    )
    update_notes_and_goals = serializers.BooleanField(required=False, default=True)
    next_step_suggestion = serializers.CharField(
        required=False, allow_null=True, allow_blank=True
    )


class TrailCoCreateSerializer(serializers.Serializer):
    username = serializers.CharField(required=True, allow_blank=False)
    teacher_brief = serializers.CharField(required=True, allow_blank=False)
    weeks = serializers.IntegerField(
        required=False, default=4, min_value=1, max_value=52
    )
    focus_topics = serializers.ListField(
        child=serializers.CharField(), required=False, allow_null=True
    )
    use_drive_rag = serializers.BooleanField(required=False, default=True)
    include_games = serializers.BooleanField(required=False, default=True)
    queue_for_approval = serializers.BooleanField(required=False, default=True)


class StudentGoalsUpdateSerializer(serializers.Serializer):
    macro_objective = serializers.CharField(
        required=False, allow_null=True, allow_blank=True
    )
    target_date = serializers.CharField(
        required=False, allow_null=True, allow_blank=True
    )
    weekly_sessions_target = serializers.IntegerField(required=False, allow_null=True)
    weekly_minutes_target = serializers.IntegerField(required=False, allow_null=True)
    focus_skills = serializers.ListField(
        child=serializers.CharField(), required=False, allow_null=True
    )
    study_goals = serializers.ListField(
        child=serializers.CharField(), required=False, allow_null=True
    )
    custom_prompt = serializers.CharField(
        required=False, allow_null=True, allow_blank=True
    )
    teacher_notes = serializers.CharField(
        required=False, allow_null=True, allow_blank=True
    )


class IntegrationsUpdateSerializer(serializers.Serializer):
    notion = serializers.DictField(required=False, allow_null=True)
    hermes = serializers.DictField(required=False, allow_null=True)
    google_calendar = serializers.DictField(required=False, allow_null=True)
    heygen = serializers.DictField(required=False, allow_null=True)
    secrets = serializers.DictField(required=False, allow_null=True)
    clear_secrets = serializers.ListField(
        child=serializers.CharField(), required=False, allow_null=True
    )


class NotionTestSerializer(serializers.Serializer):
    api_key = serializers.CharField(required=False, allow_null=True, allow_blank=True)


class HeyGenTestSerializer(serializers.Serializer):
    api_key = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    avatar_id = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    voice_id = serializers.CharField(required=False, allow_null=True, allow_blank=True)


class SetupVideoUpdateSerializer(serializers.Serializer):
    title = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=""
    )
    description = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=""
    )
    video_url = serializers.CharField(required=True, allow_blank=False)
    enabled = serializers.BooleanField(required=False, allow_null=True, default=True)


class PromptUpdateSerializer(serializers.Serializer):
    content = serializers.CharField(required=True, allow_blank=False)


class CalendarTestSerializer(serializers.Serializer):
    ical_url = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    days_ahead = serializers.IntegerField(
        required=False, default=7, min_value=1, max_value=90
    )


class RagMaterialSyncSerializer(serializers.Serializer):
    include_notion = serializers.BooleanField(required=False, default=True)
    include_drive = serializers.BooleanField(required=False, default=True)


class RagTestQuerySerializer(serializers.Serializer):
    query = serializers.CharField(required=True, allow_blank=False)
    top_k = serializers.IntegerField(
        required=False, default=5, min_value=1, max_value=30
    )


class RagDriveFoldersSerializer(serializers.Serializer):
    folder_url = serializers.CharField(
        required=False, allow_null=True, allow_blank=True
    )
    selected_folder_ids = serializers.ListField(
        child=serializers.CharField(), required=False, allow_null=True
    )


class RagDriveSyncSerializer(serializers.Serializer):
    folder_url = serializers.CharField(
        required=False, allow_null=True, allow_blank=True
    )
    selected_folder_ids = serializers.ListField(
        child=serializers.CharField(), required=False, allow_null=True
    )
    max_files = serializers.IntegerField(
        required=False, default=120, min_value=1, max_value=1000
    )
    force_reindex = serializers.BooleanField(required=False, default=False)


class RagMaterialUpdateSerializer(serializers.Serializer):
    title = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    source = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    is_active = serializers.BooleanField(required=False, allow_null=True)
    cefr_level = serializers.CharField(
        required=False, allow_null=True, allow_blank=True
    )
    notes = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    text_content = serializers.CharField(
        required=False, allow_null=True, allow_blank=True
    )
    file_url = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    reindex = serializers.BooleanField(required=False, default=False)


class StudentUpdateSerializer(serializers.Serializer):
    level = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    custom_prompt = serializers.CharField(
        required=False, allow_null=True, allow_blank=True
    )
    whatsapp_number = serializers.CharField(
        required=False, allow_null=True, allow_blank=True
    )
    phone = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    allow_whatsapp_notifications = serializers.BooleanField(
        required=False, allow_null=True
    )


class StudentNudgeSerializer(serializers.Serializer):
    message = serializers.CharField(required=True, allow_blank=False)


class FeedbackUpdateSerializer(serializers.Serializer):
    status = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    teacher_reply = serializers.CharField(
        required=False, allow_null=True, allow_blank=True
    )


class ExamSyncSerializer(serializers.Serializer):
    force_refresh = serializers.BooleanField(required=False, default=False)


class ExamGenerateSerializer(serializers.Serializer):
    num_questions = serializers.IntegerField(
        required=False, allow_null=True, default=10
    )
    phase_id = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=None
    )


class ExamResetSerializer(serializers.Serializer):
    mode = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default="clear_all"
    )
    exam_id = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=None
    )


class QuestionApprovalSerializer(serializers.Serializer):
    approval_status = serializers.CharField(required=True, allow_blank=False)
    admin_notes = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=None
    )


class BulkApprovalSerializer(serializers.Serializer):
    approval_status = serializers.CharField(
        required=False, allow_null=True, default="approved"
    )


class QuestionAIImproveSerializer(serializers.Serializer):
    suggestion = serializers.CharField(required=True, allow_blank=False)


class QuestionManualUpdateSerializer(serializers.Serializer):
    question = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    reading_text = serializers.CharField(
        required=False, allow_null=True, allow_blank=True
    )
    audio_text = serializers.CharField(
        required=False, allow_null=True, allow_blank=True
    )
    options = serializers.ListField(
        child=serializers.CharField(), required=False, allow_null=True
    )
    correct_answer = serializers.CharField(
        required=False, allow_null=True, allow_blank=True
    )
    explanation = serializers.CharField(
        required=False, allow_null=True, allow_blank=True
    )


class ExamTeacherGradeSerializer(serializers.Serializer):
    teacher_score = serializers.FloatField(
        required=False, allow_null=True, min_value=0.0, max_value=100.0, default=None
    )
    teacher_feedback = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=None
    )
    question_comments = serializers.DictField(
        child=serializers.CharField(allow_null=True, allow_blank=True),
        required=False,
        allow_null=True,
        default=None,
    )
    passed = serializers.BooleanField(required=False, allow_null=True, default=None)
    clear_score = serializers.BooleanField(required=False, default=False)
    approval_status = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=None
    )
    admin_notes = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=None
    )


class FlashcardDeckSerializer(serializers.Serializer):
    title = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    level = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    levels = serializers.JSONField(required=False, allow_null=True)
    description = serializers.CharField(
        required=False, allow_null=True, allow_blank=True
    )
    flashcards = serializers.ListField(
        child=serializers.DictField(), required=False, allow_null=True
    )
    cards = serializers.ListField(
        child=serializers.DictField(), required=False, allow_null=True
    )
    is_published = serializers.BooleanField(required=False, allow_null=True)
    target_students = serializers.ListField(
        child=serializers.CharField(), required=False, allow_null=True
    )


class FlashcardBulkActionSerializer(serializers.Serializer):
    deck_ids = serializers.ListField(
        child=serializers.CharField(), required=False, default=list
    )
    action = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=None
    )
    is_published = serializers.BooleanField(
        required=False, allow_null=True, default=None
    )


class FlashcardAIGenerateSerializer(serializers.Serializer):
    theme = serializers.CharField(required=True, allow_blank=False)
    level = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default="B1"
    )
    levels = serializers.ListField(
        child=serializers.CharField(), required=False, allow_null=True, default=list
    )
    count = serializers.IntegerField(required=False, allow_null=True, default=10)
    with_images = serializers.BooleanField(required=False, default=True)


class SimulationSerializer(serializers.Serializer):
    name = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default="Nova Simulação"
    )
    description = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=""
    )
    difficulty = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default="all"
    )
    levels = serializers.ListField(
        child=serializers.CharField(), required=False, allow_null=True, default=list
    )
    system_prompt = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=""
    )
    emoji = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default="🎭"
    )
    is_published = serializers.BooleanField(required=False, default=True)
    is_active = serializers.BooleanField(required=False, default=True)
    initial_message = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=""
    )
    target_students = serializers.ListField(
        child=serializers.CharField(), required=False, allow_null=True, default=None
    )


class GameSerializer(serializers.Serializer):
    title = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=""
    )
    description = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=""
    )
    wordwall_url = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=""
    )
    levels = serializers.JSONField(
        required=False, allow_null=True, default=lambda: ["ALL"]
    )
    is_published = serializers.BooleanField(required=False, default=True)


class NewsSerializer(serializers.Serializer):
    title = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=""
    )
    url = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=""
    )
    description = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=""
    )
    levels = serializers.JSONField(
        required=False, allow_null=True, default=lambda: ["ALL"]
    )
    thumbnail_url = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=None
    )
    is_published = serializers.BooleanField(required=False, default=True)


class TrailSaveSerializer(serializers.Serializer):
    trail = serializers.DictField(required=True)


class TrailAccessSerializer(serializers.Serializer):
    is_unlocked = serializers.BooleanField(required=True)


class TrailTemplateSerializer(serializers.Serializer):
    level = serializers.CharField(required=False, default="B1")


class TrailUnlockBossSerializer(serializers.Serializer):
    phase_id = serializers.CharField(required=True)


class TrailGenerateExamSerializer(serializers.Serializer):
    phase_id = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=None
    )
    num_questions = serializers.IntegerField(
        required=False, allow_null=True, default=10
    )


class TrailCloneSerializer(serializers.Serializer):
    target_usernames = serializers.ListField(
        child=serializers.CharField(), required=True
    )
    selected_phase_ids = serializers.ListField(
        child=serializers.CharField(), required=False, allow_null=True, default=None
    )
    selected_step_ids = serializers.ListField(
        child=serializers.CharField(), required=False, allow_null=True, default=None
    )
    mode = serializers.CharField(required=False, allow_null=True, default="replace")
    source_trail = serializers.DictField(required=False, allow_null=True, default=None)


class TrailStepToggleSerializer(serializers.Serializer):
    phase_id = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=""
    )
    step_id = serializers.CharField(required=True)
    is_completed = serializers.BooleanField(
        required=False, allow_null=True, default=None
    )


class TrailAccessPolicySerializer(serializers.Serializer):
    require_payment = serializers.BooleanField(required=False, default=False)


class TrailVideoSuggestScriptSerializer(serializers.Serializer):
    activity_title = serializers.CharField(required=True)
    category = serializers.CharField(required=False, default="grammar")
    level = serializers.CharField(required=False, default="A1")
    student_name = serializers.CharField(required=False, allow_blank=True, default="")
    teacher_notes = serializers.CharField(required=False, allow_blank=True, default="")
    language = serializers.CharField(required=False, default="mixed")


class TrailVideoGenerateSerializer(serializers.Serializer):
    script_text = serializers.CharField(required=True)
    language = serializers.CharField(required=False, default="mixed")
    speed = serializers.FloatField(required=False, default=1.0)
    template_id = serializers.CharField(required=False, default="teacher_taty")
    use_cloned_voice = serializers.BooleanField(required=False, default=True)


class StudentWhatsAppUpdateSerializer(serializers.Serializer):
    whatsapp_number = serializers.CharField(
        required=False, allow_blank=True, allow_null=True, default=""
    )
    allow_whatsapp_notifications = serializers.BooleanField(
        required=False, default=True
    )
