from rest_framework import serializers


class FlashcardProgressInputSerializer(serializers.Serializer):
    deck_id = serializers.CharField(required=False, allow_blank=True, default="")
    card_front = serializers.CharField(required=False, allow_blank=True, default="")
    status = serializers.CharField(required=False, allow_blank=True, default="correct")


class FlashcardReviewInputSerializer(serializers.Serializer):
    card_id = serializers.CharField(required=True)
    quality = serializers.IntegerField(min_value=0, max_value=5)


class SubmissionInputSerializer(serializers.Serializer):
    activity_type = serializers.CharField(
        required=False, allow_blank=True, default="exercise"
    )
    activity_id = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=None
    )
    module_id = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=None
    )
    score = serializers.IntegerField(required=False, allow_null=True, default=100)
    metadata = serializers.DictField(required=False, allow_null=True, default=None)
    details = serializers.DictField(required=False, allow_null=True, default=None)


class StudentFeedbackInputSerializer(serializers.Serializer):
    area = serializers.CharField(required=False, allow_blank=True, default="general")
    activity_id = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=""
    )
    activity_title = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=""
    )
    rating = serializers.IntegerField(required=False, default=5)
    comment = serializers.CharField(required=True, allow_blank=False)
    cefr_level = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default="A1"
    )
    student_name = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=""
    )


class DeveloperBugReportInputSerializer(serializers.Serializer):
    title = serializers.CharField(required=True, allow_blank=False)
    description = serializers.CharField(required=True, allow_blank=False)
    image_urls = serializers.ListField(
        child=serializers.CharField(), required=False, allow_null=True, default=list
    )
    page_url = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=""
    )
    user_agent = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=""
    )


class PronunciationVerifyInputSerializer(serializers.Serializer):
    audio = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=None
    )
    audio_b64 = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=None
    )
    reference_text = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=None
    )
    target_phrase = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=None
    )
    target_text = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=None
    )
    spoken_phrase = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=None
    )
    accuracy_threshold = serializers.FloatField(
        required=False, allow_null=True, default=70.0
    )
    accent = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default="en-US"
    )
    mode = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=None
    )


class SpeechTranscribeInputSerializer(serializers.Serializer):
    audio = serializers.CharField(
        required=False, allow_blank=True, allow_null=True, default=""
    )


class SpeechTtsInputSerializer(serializers.Serializer):
    text = serializers.CharField(
        required=False, allow_blank=True, allow_null=True, default=""
    )
    accent = serializers.CharField(
        required=False, allow_blank=True, allow_null=True, default="en-US"
    )


class TrimestralExamStartInputSerializer(serializers.Serializer):
    num_questions = serializers.IntegerField(
        required=False, allow_null=True, default=10
    )
    force = serializers.BooleanField(required=False, default=False)


class StudentAnswerItemSerializer(serializers.Serializer):
    question_id = serializers.CharField(required=True)
    answer = serializers.CharField(required=True, allow_blank=True)
    audio_data = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=None
    )


class TrimestralExamSubmitInputSerializer(serializers.Serializer):
    exam_id = serializers.CharField(required=True)
    answers = StudentAnswerItemSerializer(many=True)


class CheckoutInputSerializer(serializers.Serializer):
    content_id = serializers.CharField(required=True)
    name = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=""
    )
    email = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=""
    )
    cpf = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=""
    )
    billingType = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default="PIX"
    )


class UploadImageUrlPayloadSerializer(serializers.Serializer):
    url = serializers.CharField(required=True, allow_blank=True)


class GenerateAiImagePayloadSerializer(serializers.Serializer):
    prompt = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=None
    )
    front = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=None
    )
    back = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=None
    )
    topic = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=None
    )
    explanation = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=None
    )
    card_id = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=None
    )


class ColabCustomImageItemSerializer(serializers.Serializer):
    key = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=None
    )
    prompt = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=None
    )
    front = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=None
    )
    back = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=None
    )
    topic = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=None
    )
    card_id = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=None
    )


class ColabCustomImagePayloadSerializer(serializers.Serializer):
    prompt = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=None
    )
    front = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=None
    )
    back = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=None
    )
    topic = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=None
    )
    card_id = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=None
    )
    module_id = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=None
    )
    items = ColabCustomImageItemSerializer(
        many=True, required=False, allow_null=True, default=None
    )


class AdminPremiumInSerializer(serializers.Serializer):
    title = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    description = serializers.CharField(
        required=False, allow_null=True, allow_blank=True
    )
    price = serializers.FloatField(required=False, allow_null=True)
    price_students = serializers.FloatField(required=False, allow_null=True)
    price_buyers = serializers.FloatField(required=False, allow_null=True)
    type = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    category = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    content_source = serializers.CharField(
        required=False, allow_null=True, allow_blank=True
    )
    thumbnail_url = serializers.CharField(
        required=False, allow_null=True, allow_blank=True
    )
    emoji = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    is_active = serializers.BooleanField(required=False, allow_null=True)


class CEFRScheduleSerializer(serializers.Serializer):
    active = serializers.BooleanField(required=False, default=True)
    weekdays = serializers.ListField(
        child=serializers.CharField(),
        required=False,
        allow_null=True,
        default=lambda: ["wed"],
    )
    execution_time = serializers.CharField(
        required=False, allow_blank=True, default="06:00"
    )
    weekly_frequency = serializers.IntegerField(required=False, default=1)
    materials_per_execution = serializers.IntegerField(required=False, default=5)
    selected_types = serializers.ListField(
        child=serializers.CharField(),
        required=False,
        allow_null=True,
        default=lambda: ["flashcards", "simulations"],
    )
    reference_ids = serializers.ListField(
        child=serializers.CharField(), required=False, allow_null=True, default=list
    )
    topic_plan = serializers.ListField(
        child=serializers.DictField(), required=False, allow_null=True, default=None
    )


class CEFRFlashcardGroupSaveSerializer(serializers.Serializer):
    old_level = serializers.CharField(required=True)
    old_topic = serializers.CharField(required=True, allow_blank=True)
    new_level = serializers.CharField(required=True)
    new_topic = serializers.CharField(required=True, allow_blank=True)
    flashcards = serializers.ListField(
        child=serializers.DictField(), required=False, allow_null=True, default=None
    )
    cards = serializers.ListField(
        child=serializers.DictField(), required=False, allow_null=True, default=None
    )
    is_published = serializers.BooleanField(
        required=False, allow_null=True, default=None
    )
    old_is_published = serializers.BooleanField(
        required=False, allow_null=True, default=None
    )


class CEFRSingleFlashcardUpdateSerializer(serializers.Serializer):
    is_published = serializers.BooleanField(required=False, allow_null=True)
    front = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    back = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    image_url = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    topic = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    level = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    explanation = serializers.CharField(
        required=False, allow_null=True, allow_blank=True
    )
    options = serializers.ListField(
        child=serializers.CharField(), required=False, allow_null=True
    )


class CEFRReferenceUpdateSerializer(serializers.Serializer):
    cefr_level = serializers.CharField(
        required=False, allow_null=True, allow_blank=True
    )
    filename = serializers.CharField(required=False, allow_null=True, allow_blank=True)


class ColabReindexEmbeddingsPayloadSerializer(serializers.Serializer):
    only_missing = serializers.BooleanField(required=False, default=False)
    reference_id = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=None
    )


class ColabFlashcardImagesPayloadSerializer(serializers.Serializer):
    card_ids = serializers.ListField(
        child=serializers.CharField(), required=False, allow_null=True, default=None
    )
    groups = serializers.ListField(
        child=serializers.DictField(), required=False, allow_null=True, default=None
    )
    level = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=None
    )
    topic = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=None
    )
    overwrite = serializers.BooleanField(required=False, default=True)
