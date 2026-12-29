from rest_framework import serializers


class RegisterSerializer(serializers.Serializer):
    name = serializers.CharField(min_length=2, max_length=150)
    email = serializers.EmailField()
    username = serializers.CharField(min_length=3, max_length=150)
    password = serializers.CharField(min_length=6, write_only=True)
    level = serializers.CharField(required=False, default="A1")
    is_hub_only = serializers.BooleanField(required=False, default=False)
    accepted_terms = serializers.BooleanField(required=False, default=True)
    parental_consent = serializers.BooleanField(required=False, default=True)


class ConsentSerializer(serializers.Serializer):
    accepted_terms = serializers.BooleanField(required=False, default=True)
    parental_consent = serializers.BooleanField(required=False, default=True)


class LoginSerializer(serializers.Serializer):
    username = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    email = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    identifier = serializers.CharField(
        required=False, allow_blank=True, allow_null=True
    )
    password = serializers.CharField(
        required=False, allow_blank=True, allow_null=True, write_only=True
    )


class GoogleAuthSerializer(serializers.Serializer):
    credential = serializers.CharField(required=True, allow_blank=False)
    is_hub_only = serializers.BooleanField(required=False, default=False)
    access_token = serializers.CharField(
        required=False, allow_blank=True, allow_null=True
    )


class RefreshTokenSerializer(serializers.Serializer):
    refresh_token = serializers.CharField(required=True, allow_blank=False)


class ForgotPasswordSerializer(serializers.Serializer):
    identifier = serializers.CharField(required=True, allow_blank=False)
    base_url = serializers.CharField(
        required=False, allow_blank=True, allow_null=True, default=""
    )
    is_app = serializers.BooleanField(required=False, default=False)


class ResetPasswordSerializer(serializers.Serializer):
    token = serializers.CharField(required=True, allow_blank=False)
    new_password = serializers.CharField(min_length=6, write_only=True)


class PasswordResetProfileSerializer(serializers.Serializer):
    new_password = serializers.CharField(
        required=True, allow_blank=True, write_only=True
    )
    current_password = serializers.CharField(
        required=False, allow_blank=True, allow_null=True, write_only=True
    )


class ProfileUpdateSerializer(serializers.Serializer):
    name = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    nickname = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    email = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    level = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    avatar_url = serializers.CharField(
        required=False, allow_null=True, allow_blank=True
    )
    native_language = serializers.CharField(
        required=False, allow_null=True, allow_blank=True
    )
    timezone = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    occupation = serializers.CharField(
        required=False, allow_null=True, allow_blank=True
    )
    focus = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    responsible_email = serializers.CharField(
        required=False, allow_null=True, allow_blank=True
    )
    whatsapp_number = serializers.CharField(
        required=False, allow_null=True, allow_blank=True
    )
    phone = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    allow_whatsapp_notifications = serializers.BooleanField(
        required=False, allow_null=True
    )
    allow_email_notifications = serializers.BooleanField(
        required=False, allow_null=True
    )
    email_notification_categories = serializers.DictField(
        required=False, allow_null=True
    )
    preferred_accent = serializers.CharField(
        required=False, allow_null=True, allow_blank=True
    )
    accent = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    autoplay_chat_audio = serializers.BooleanField(required=False, allow_null=True)
    audio_speed = serializers.CharField(
        required=False, allow_null=True, allow_blank=True
    )
    translation_mode = serializers.CharField(
        required=False, allow_null=True, allow_blank=True
    )
    word_tooltip = serializers.BooleanField(required=False, allow_null=True)
    send_with_enter = serializers.BooleanField(required=False, allow_null=True)
    notification_preferences = serializers.DictField(required=False, allow_null=True)
    profile = serializers.DictField(required=False, allow_null=True)


class TwoFactorSendLoginSerializer(serializers.Serializer):
    challenge_token = serializers.CharField(required=True, allow_blank=False)
    channel = serializers.ChoiceField(choices=["email", "whatsapp"])


class TwoFactorVerifyLoginSerializer(serializers.Serializer):
    otp_id = serializers.CharField(required=True, allow_blank=False)
    code = serializers.CharField(min_length=6, max_length=6)


class TwoFactorSetupSendSerializer(serializers.Serializer):
    channel = serializers.ChoiceField(choices=["email", "whatsapp"])
    preferred_channel = serializers.ChoiceField(
        choices=["email", "whatsapp", "ask"], required=False, default="email"
    )
    whatsapp_number = serializers.CharField(
        required=False, allow_null=True, allow_blank=True
    )


class TwoFactorSetupConfirmSerializer(serializers.Serializer):
    otp_id = serializers.CharField(required=True, allow_blank=False)
    code = serializers.CharField(min_length=6, max_length=6)


class TwoFactorDisableSerializer(serializers.Serializer):
    current_password = serializers.CharField(min_length=1, write_only=True)


class UserOutSerializer(serializers.Serializer):
    id = serializers.CharField(default="")
    username = serializers.CharField()
    email = serializers.CharField(allow_blank=True, allow_null=True, default="")
    name = serializers.CharField(allow_blank=True, default="")
    nickname = serializers.CharField(allow_blank=True, allow_null=True, default="")
    role = serializers.CharField(default="student")
    level = serializers.CharField(default="A1")
    avatar_url = serializers.CharField(
        allow_blank=True, allow_null=True, required=False
    )
    native_language = serializers.CharField(default="pt-BR")
    timezone = serializers.CharField(default="America/Sao_Paulo")
    focus = serializers.CharField(
        allow_blank=True, allow_null=True, default="General Conversation"
    )
    occupation = serializers.CharField(allow_blank=True, allow_null=True, default="")
    phone = serializers.CharField(allow_blank=True, allow_null=True, required=False)
    whatsapp_number = serializers.CharField(
        allow_blank=True, allow_null=True, required=False
    )
    allow_whatsapp_notifications = serializers.BooleanField(default=False)
    responsible_email = serializers.CharField(
        allow_blank=True, allow_null=True, required=False
    )
    profile = serializers.DictField(allow_null=True, required=False)
    streak_count = serializers.IntegerField(default=0)
    total_xp = serializers.IntegerField(default=0)
    is_special_access = serializers.BooleanField(default=False)
    is_hub_only = serializers.BooleanField(default=False)
    preferred_accent = serializers.CharField(
        allow_blank=True, allow_null=True, default="en-US"
    )
    two_factor_enabled = serializers.BooleanField(default=False)
    two_factor_channel = serializers.CharField(
        allow_blank=True, allow_null=True, default="email"
    )


class TokenResponseSerializer(serializers.Serializer):
    access_token = serializers.CharField()
    token_type = serializers.CharField(default="bearer")
    refresh_token = serializers.CharField(allow_null=True, required=False)
    user = UserOutSerializer()
