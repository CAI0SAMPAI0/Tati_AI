from rest_framework import serializers


class SubscribePushSerializer(serializers.Serializer):
    endpoint = serializers.CharField(required=True, allow_blank=False)
    p256dh = serializers.CharField(
        required=False, allow_blank=True, allow_null=True, default=""
    )
    auth = serializers.CharField(
        required=False, allow_blank=True, allow_null=True, default=""
    )
    keys = serializers.DictField(required=False, allow_null=True, default=None)
    user_agent = serializers.CharField(
        required=False, allow_blank=True, allow_null=True, default=""
    )


class BroadcastNotificationSerializer(serializers.Serializer):
    activity_type = serializers.CharField(required=False, default="Atividade")
    title = serializers.CharField(required=False, default="Nova Lição")
    levels = serializers.JSONField(required=False, default=lambda: ["ALL"])
    is_published = serializers.BooleanField(required=False, default=True)
    url = serializers.CharField(required=False, default="/activities")


class SendEmailSerializer(serializers.Serializer):
    to_email = serializers.CharField(required=True)
    subject = serializers.CharField(required=True)
    html_content = serializers.CharField(required=True)
    recipient_name = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=None
    )


class SendWhatsAppSerializer(serializers.Serializer):
    phone_number = serializers.CharField(required=True)
    message = serializers.CharField(required=True)
    media_url = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=None
    )
