from rest_framework import serializers


class CreateConversationSerializer(serializers.Serializer):
    title = serializers.CharField(
        required=False, allow_blank=True, allow_null=True, default="New Conversation"
    )
    model = serializers.CharField(
        required=False,
        allow_blank=True,
        allow_null=True,
        default="groq/openai/gpt-oss-20b",
    )
    is_simulation = serializers.BooleanField(required=False, default=False)
    simulation_id = serializers.CharField(
        required=False, allow_blank=True, allow_null=True
    )
    accent = serializers.CharField(required=False, allow_blank=True, allow_null=True)


class EditMessageSerializer(serializers.Serializer):
    content = serializers.CharField(required=True, allow_blank=False)
    accent = serializers.CharField(required=False, allow_blank=True, allow_null=True)


class SendMessageSerializer(serializers.Serializer):
    conversation_id = serializers.CharField(
        required=False, allow_blank=True, allow_null=True
    )
    message = serializers.CharField(
        required=False, allow_blank=True, allow_null=True, default=""
    )
    content = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    current_difficulty = serializers.CharField(
        required=False, allow_blank=True, allow_null=True
    )
    accent = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    user_audio_b64 = serializers.CharField(
        required=False, allow_blank=True, allow_null=True
    )


class TTSSerializer(serializers.Serializer):
    text = serializers.CharField(
        required=False, allow_blank=True, allow_null=True, default=""
    )
    message = serializers.CharField(
        required=False, allow_blank=True, allow_null=True, default=""
    )
    accent = serializers.CharField(
        required=False, allow_blank=True, allow_null=True, default="en-US"
    )


class TranscribeSerializer(serializers.Serializer):
    audio = serializers.CharField(
        required=False, allow_blank=True, allow_null=True, default=""
    )


class WordLookupSerializer(serializers.Serializer):
    word = serializers.CharField(required=True, allow_blank=False)
    context = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    accent = serializers.CharField(required=False, allow_blank=True, allow_null=True)


class PublicLevelingStartSerializer(serializers.Serializer):
    total_questions = serializers.IntegerField(
        required=False, allow_null=True, default=8
    )
    count_per_level = serializers.IntegerField(
        required=False, allow_null=True, default=None
    )
    accent = serializers.CharField(
        required=False, allow_blank=True, allow_null=True, default="en-US"
    )


class PublicLevelingStepSerializer(serializers.Serializer):
    session_id = serializers.CharField(required=True, allow_blank=False)
    user_text = serializers.CharField(
        required=False, allow_blank=True, allow_null=True, default=""
    )
    message = serializers.CharField(
        required=False, allow_blank=True, allow_null=True, default=""
    )
    accent = serializers.CharField(
        required=False, allow_blank=True, allow_null=True, default="en-US"
    )


class PublicLevelingTranscribeSerializer(serializers.Serializer):
    session_id = serializers.CharField(required=True, allow_blank=False)
    audio = serializers.CharField(required=True, allow_blank=True)


class PublicLevelingSubmitSerializer(serializers.Serializer):
    session_id = serializers.CharField(required=True, allow_blank=False)
    name = serializers.CharField(
        required=False, allow_blank=True, allow_null=True, default=""
    )
    full_name = serializers.CharField(
        required=False, allow_blank=True, allow_null=True, default=""
    )
    email = serializers.EmailField(required=True)
    create_account = serializers.BooleanField(required=False, default=False)
    username = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    password = serializers.CharField(
        required=False, allow_blank=True, allow_null=True, write_only=True
    )


class SimStartSerializer(serializers.Serializer):
    scenario_id = serializers.CharField(required=True, allow_blank=False)
    accent = serializers.CharField(
        required=False, allow_blank=True, allow_null=True, default="en-US"
    )
    level = serializers.CharField(required=False, allow_blank=True, allow_null=True)


class SimTranscribeSerializer(serializers.Serializer):
    audio = serializers.CharField(required=True, allow_blank=True)
    prompt = serializers.CharField(
        required=False, allow_blank=True, allow_null=True, default=""
    )


class SimMessageSerializer(serializers.Serializer):
    content = serializers.CharField(required=True, allow_blank=True)
    scenario = serializers.CharField(
        required=False, allow_blank=True, allow_null=True, default=""
    )
    scenario_id = serializers.CharField(
        required=False, allow_blank=True, allow_null=True, default=""
    )
    conversation_id = serializers.CharField(
        required=False, allow_blank=True, allow_null=True, default=""
    )
    accent = serializers.CharField(
        required=False, allow_blank=True, allow_null=True, default="en-US"
    )
    level = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    audio = serializers.CharField(required=False, allow_blank=True, allow_null=True)


class SimEvaluateSerializer(serializers.Serializer):
    messages = serializers.ListField(
        child=serializers.DictField(), required=False, default=list
    )
    scenario_id = serializers.CharField(
        required=False, allow_blank=True, allow_null=True, default=""
    )
