from rest_framework import serializers


class CreatePixSerializer(serializers.Serializer):
    amount = serializers.FloatField(min_value=0.01)
    description = serializers.CharField(
        required=False, default="Assinatura Teacher Tati AI"
    )
    target_type = serializers.CharField(required=False, default="subscription")
    target_id = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=None
    )
    sandbox = serializers.BooleanField(required=False, default=False)
    preferred_due_day = serializers.IntegerField(
        required=False, allow_null=True, min_value=1, max_value=28, default=None
    )
    idempotency_key = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=None
    )
    cpf = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=None
    )


class CreatePreferenceSerializer(serializers.Serializer):
    title = serializers.CharField(required=True)
    amount = serializers.FloatField(required=True)
    quantity = serializers.IntegerField(required=False, default=1, min_value=1)
    target_type = serializers.CharField(required=False, default="subscription")
    target_id = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=None
    )
    sandbox = serializers.BooleanField(required=False, default=False)
    preferred_due_day = serializers.IntegerField(
        required=False, allow_null=True, min_value=1, max_value=28, default=None
    )
    idempotency_key = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=None
    )


class SubscribePlanSerializer(serializers.Serializer):
    plan_id = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=None
    )
    target_id = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=None
    )
    payment_method = serializers.CharField(required=False, default="preference")
    sandbox = serializers.BooleanField(required=False, default=False)
    preferred_due_day = serializers.IntegerField(
        required=False, allow_null=True, min_value=1, max_value=28, default=None
    )
    idempotency_key = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=None
    )
    cpf = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=None
    )


class CancelSubscriptionSerializer(serializers.Serializer):
    request_refund = serializers.BooleanField(required=False, default=False)
    reason = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=None
    )
    idempotency_key = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=None
    )


class RenewalDaySerializer(serializers.Serializer):
    preferred_due_day = serializers.IntegerField(min_value=1, max_value=28)
    idempotency_key = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=None
    )


class SandboxSimulateApproveSerializer(serializers.Serializer):
    plan_id = serializers.CharField(required=False, default="monthly")
    payment_id = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, default=None
    )
    preferred_due_day = serializers.IntegerField(
        required=False, allow_null=True, min_value=1, max_value=28, default=None
    )
