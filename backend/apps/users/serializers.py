from rest_framework import serializers


class GoalCreateSerializer(serializers.Serializer):
    type = serializers.CharField(required=False, default="study_time")
    target = serializers.IntegerField(min_value=1)
    period = serializers.CharField(required=False, default="daily")


class XPAwardSerializer(serializers.Serializer):
    amount = serializers.IntegerField()
    reason = serializers.CharField(
        required=False, default="Atividade concluída", allow_blank=True
    )


class AddVocabularySerializer(serializers.Serializer):
    word = serializers.CharField(required=True, allow_blank=False)
    definition = serializers.CharField(
        required=False, allow_blank=True, allow_null=True, default=""
    )
    example = serializers.CharField(
        required=False, allow_blank=True, allow_null=True, default=""
    )


class StepToggleSerializer(serializers.Serializer):
    phase_id = serializers.CharField(
        required=False, allow_blank=True, allow_null=True, default=""
    )
    step_id = serializers.CharField(required=True, allow_blank=False)
    is_completed = serializers.BooleanField(
        required=False, allow_null=True, default=None
    )
    status = serializers.CharField(
        required=False, allow_blank=True, allow_null=True, default=None
    )


class OnboardingDoneSerializer(serializers.Serializer):
    has_seen_onboarding = serializers.BooleanField(required=False, default=True)
    initial_level = serializers.CharField(
        required=False, allow_blank=True, allow_null=True, default="A1"
    )


class NotificationPreferencesSerializer(serializers.Serializer):
    whatsapp_enabled = serializers.BooleanField(required=False)
    email_enabled = serializers.BooleanField(required=False)
    daily_reminder = serializers.BooleanField(required=False)
    streak_alerts = serializers.BooleanField(required=False)
    whatsapp_number = serializers.CharField(
        required=False, allow_blank=True, allow_null=True
    )
    allow_whatsapp_notifications = serializers.BooleanField(required=False)
    allow_email_notifications = serializers.BooleanField(required=False)
    email_notification_categories = serializers.DictField(
        required=False, allow_null=True
    )
    notifications_disabled = serializers.BooleanField(required=False)
    streaks = serializers.DictField(required=False, allow_null=True)
    challenges = serializers.DictField(required=False, allow_null=True)
    cefr = serializers.DictField(required=False, allow_null=True)
    autoplay_chat_audio = serializers.BooleanField(required=False)
    preferred_accent = serializers.CharField(
        required=False, allow_blank=True, allow_null=True
    )
    accent = serializers.CharField(required=False, allow_blank=True, allow_null=True)
