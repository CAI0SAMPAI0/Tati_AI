import json
import os

from django.conf import settings
from drf_spectacular.utils import extend_schema
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.authentication.authentication import JWTAuthentication
from shared.exceptions import DomainHttpError as HttpError

from .serializers import (
    CancelSubscriptionSerializer,
    CreatePixSerializer,
    CreatePreferenceSerializer,
    RenewalDaySerializer,
    SandboxSimulateApproveSerializer,
    SubscribePlanSerializer,
)
from .services import MercadoPagoService, SUBSCRIPTION_PLANS, are_subscriptions_active


def _header_idem(request) -> str | None:
    return request.headers.get("X-Idempotency-Key") or request.headers.get(
        "x-idempotency-key"
    )


class CreatePixPaymentView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(tags=["Mercado Pago Payments"], request=CreatePixSerializer)
    def post(self, request):
        ser = CreatePixSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = dict(ser.validated_data)
        if not d.get("idempotency_key"):
            d["idempotency_key"] = _header_idem(request)
        res = MercadoPagoService.create_pix_payment(request.user, d)
        return Response(res)


class CreatePreferenceView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(tags=["Mercado Pago Payments"], request=CreatePreferenceSerializer)
    def post(self, request):
        ser = CreatePreferenceSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = dict(ser.validated_data)
        if not d.get("idempotency_key"):
            d["idempotency_key"] = _header_idem(request)
        res = MercadoPagoService.create_preference(request.user, d)
        return Response(res)


class CurrentUserPaymentStatusView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(tags=["Mercado Pago Payments"])
    def get(self, request):
        MercadoPagoService.require_plans_beta_access(request.user)
        return Response(MercadoPagoService.get_subscription_details(request.user))


class PaymentConfigView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(tags=["Mercado Pago Payments"])
    def get(self, request):
        MercadoPagoService.require_plans_beta_access(request.user)
        billing_active = are_subscriptions_active()
        start_date_str = getattr(
            settings,
            "SUBSCRIPTION_BILLING_START_DATE",
            os.getenv("SUBSCRIPTION_BILLING_START_DATE", "2027-03-01"),
        )
        sandbox_mode = MercadoPagoService.is_sandbox_env_enabled()
        sandbox_configured = MercadoPagoService.is_sandbox_configured()
        public_key = MercadoPagoService.get_public_key(sandbox=sandbox_mode)
        return Response(
            {
                "billing_active": billing_active,
                "billing_start_date": start_date_str,
                "sandbox_mode": sandbox_mode,
                "sandbox_configured": sandbox_configured,
                "public_key": public_key,
            }
        )


class PaymentPlansView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(tags=["Mercado Pago Payments"])
    def get(self, request):
        MercadoPagoService.require_plans_beta_access(request.user)
        active = are_subscriptions_active()
        sandbox_mode = MercadoPagoService.is_sandbox_env_enabled()
        sandbox_configured = MercadoPagoService.is_sandbox_configured()
        start_date_str = getattr(
            settings,
            "SUBSCRIPTION_BILLING_START_DATE",
            os.getenv("SUBSCRIPTION_BILLING_START_DATE", "2027-03-01"),
        )
        notice = (
            None
            if active
            else f"Disponível para contratação a partir de {start_date_str} (após fev/2027)."
        )
        plans = [
            {
                "id": "full",
                "name": "Plano Ilimitado",
                "price": 49.90,
                "period": "mês",
                "available": active,
                "available_from": start_date_str,
                "sandbox_mode": sandbox_mode,
                "sandbox_configured": sandbox_configured,
                "notice": notice,
                "features": [
                    "Acesso Ilimitado à Teacher Tati",
                    "Simulações CEFR",
                    "Flashcards com SRS",
                    "Podcasts Interativos",
                    "Suporte WhatsApp",
                ],
            },
            {
                "id": "monthly",
                "name": "Plano Mensal",
                "price": 49.90,
                "period": "mês",
                "available": active,
                "available_from": start_date_str,
                "sandbox_mode": sandbox_mode,
                "sandbox_configured": sandbox_configured,
                "notice": notice,
                "features": [
                    "Acesso Ilimitado à Teacher Tati",
                    "Simulações CEFR",
                    "Flashcards com SRS",
                    "Podcasts Interativos",
                    "Suporte WhatsApp",
                ],
            },
            {
                "id": "quarterly",
                "name": "Plano Trimestral",
                "price": 129.90,
                "period": "3 meses",
                "popular": True,
                "available": active,
                "available_from": start_date_str,
                "sandbox_mode": sandbox_mode,
                "sandbox_configured": sandbox_configured,
                "notice": notice,
                "features": [
                    "Tudo do plano mensal",
                    "Desconto de 15%",
                    "Relatórios de Evolução em PDF",
                    "Grupo VIP com Professora Tatiana",
                ],
            },
            {
                "id": "annual",
                "name": "Plano Anual",
                "price": 399.90,
                "period": "ano",
                "available": active,
                "available_from": start_date_str,
                "sandbox_mode": sandbox_mode,
                "sandbox_configured": sandbox_configured,
                "notice": notice,
                "features": [
                    "Tudo do plano trimestral",
                    "Melhor Custo-Benefício (Economize 35%)",
                    "Acesso a todos os materiais do Hub",
                ],
            },
        ]
        return Response(plans)


class SubscribePlanView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(tags=["Mercado Pago Payments"], request=SubscribePlanSerializer)
    def post(self, request):
        user = request.user
        MercadoPagoService.require_plans_beta_access(user)

        ser = SubscribePlanSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data

        plan_id = (
            str(d.get("plan_id") or d.get("target_id") or "monthly").strip().lower()
        )
        payment_method = str(d.get("payment_method") or "preference").strip().lower()
        requested_sandbox = bool(d.get("sandbox", False))
        preferred_due_day = d.get("preferred_due_day")
        idem_key = d.get("idempotency_key") or _header_idem(request)

        use_sandbox = MercadoPagoService.resolve_sandbox(user, requested_sandbox)
        if not are_subscriptions_active() and not use_sandbox:
            start_date_str = getattr(
                settings,
                "SUBSCRIPTION_BILLING_START_DATE",
                os.getenv("SUBSCRIPTION_BILLING_START_DATE", "2027-03-01"),
            )
            raise HttpError(
                400,
                f"As assinaturas de planos só estarão disponíveis para contratação após fevereiro de 2027 "
                f"(início previsto: {start_date_str}). Atualmente apenas a aquisição de materiais do Hub está habilitada.",
            )

        plan_price = SUBSCRIPTION_PLANS.get(plan_id)
        if plan_price is None:
            raise HttpError(400, "Plano de assinatura inválido.")

        if payment_method == "pix":
            pix_in = {
                "amount": float(plan_price),
                "description": f"Assinatura Teacher Tati AI - {plan_id}",
                "target_type": "subscription",
                "target_id": plan_id,
                "sandbox": use_sandbox,
                "preferred_due_day": preferred_due_day,
                "idempotency_key": idem_key,
                "cpf": d.get("cpf"),
            }
            res = MercadoPagoService.create_pix_payment(user, pix_in)
            return Response(
                {"ok": True, "method": "pix", "sandbox": use_sandbox, **res}
            )

        pref_in = {
            "title": f"Assinatura Teacher Tati AI ({plan_id})",
            "amount": float(plan_price),
            "quantity": 1,
            "target_type": "subscription",
            "target_id": plan_id,
            "sandbox": use_sandbox,
            "preferred_due_day": preferred_due_day,
            "idempotency_key": idem_key,
        }
        res = MercadoPagoService.create_preference(user, pref_in)
        return Response(
            {"ok": True, "method": "preference", "sandbox": use_sandbox, **res}
        )


class CancelSubscriptionView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(tags=["Mercado Pago Payments"], request=CancelSubscriptionSerializer)
    def post(self, request):
        ser = CancelSubscriptionSerializer(data=request.data or {})
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        idem = d.get("idempotency_key") or _header_idem(request)
        return Response(
            MercadoPagoService.cancel_subscription(
                request.user,
                request_refund=bool(d.get("request_refund", False)),
                reason=d.get("reason") or "",
                idempotency_key=idem,
            )
        )


class RefundSubscriptionView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(tags=["Mercado Pago Payments"], request=CancelSubscriptionSerializer)
    def post(self, request):
        ser = CancelSubscriptionSerializer(data=request.data or {})
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        idem = d.get("idempotency_key") or _header_idem(request)
        return Response(
            MercadoPagoService.cancel_subscription(
                request.user,
                request_refund=True,
                reason=d.get("reason") or "Solicitação de reembolso em até 7 dias",
                idempotency_key=idem,
            )
        )


class SubscriptionRenewalDayView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    def _update(self, request):
        ser = RenewalDaySerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        idem = d.get("idempotency_key") or _header_idem(request)
        return Response(
            MercadoPagoService.update_renewal_day(
                request.user,
                preferred_due_day=d["preferred_due_day"],
                idempotency_key=idem,
            )
        )

    @extend_schema(tags=["Mercado Pago Payments"], request=RenewalDaySerializer)
    def patch(self, request):
        return self._update(request)

    @extend_schema(tags=["Mercado Pago Payments"], request=RenewalDaySerializer)
    def post(self, request):
        return self._update(request)


class SandboxSimulateApproveView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=["Mercado Pago Payments"], request=SandboxSimulateApproveSerializer
    )
    def post(self, request):
        ser = SandboxSimulateApproveSerializer(data=request.data or {})
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        return Response(
            MercadoPagoService.simulate_sandbox_approval(
                request.user,
                plan_id=d.get("plan_id") or "monthly",
                payment_id=d.get("payment_id"),
                preferred_due_day=d.get("preferred_due_day"),
            )
        )


class PaymentStatusDetailView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(tags=["Mercado Pago Payments"])
    def get(self, request, payment_id: str):
        sandbox = str(request.query_params.get("sandbox", "false")).lower() in (
            "1",
            "true",
            "yes",
        )
        res = MercadoPagoService.get_payment_status_for_user(
            request.user, payment_id, sandbox=sandbox
        )
        return Response(res)


class MercadoPagoWebhookView(APIView):
    """
    Webhook público do Mercado Pago com validação HMAC-SHA256 (`x-signature`) e idempotência.
    Endurecido contra escalação sandbox->produção: rejeita webhooks sandbox quando `MP_SANDBOX_MODE=False`.
    """

    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(tags=["Mercado Pago Payments"], request=None)
    def post(self, request):
        try:
            body = json.loads(request.body.decode("utf-8")) if request.body else {}
            if not isinstance(body, dict):
                body = {}
        except Exception:
            body = {}

        if not body.get("id") and not (
            isinstance(body.get("data"), dict) and body["data"].get("id")
        ):
            topic = (
                request.query_params.get("topic")
                or request.query_params.get("type")
                or ""
            )
            q_id = request.query_params.get("data.id") or request.query_params.get("id")
            if q_id and topic in ("", "payment"):
                body["id"] = q_id

        data_id = (
            request.query_params.get("data.id")
            or (
                body.get("data", {}).get("id")
                if isinstance(body.get("data"), dict)
                else None
            )
            or body.get("id")
            or ""
        )
        x_signature = request.headers.get("x-signature") or ""
        x_request_id = request.headers.get("x-request-id") or ""
        sandbox_param = (request.query_params.get("sandbox") or "").strip().lower() in (
            "1",
            "true",
            "yes",
        )
        sandbox_env = MercadoPagoService.is_sandbox_env_enabled()

        # Hardening: bloqueia tentativa de forçar webhook sandbox em ambiente de produção (MP_SANDBOX_MODE=False)
        if not sandbox_env and (sandbox_param or body.get("live_mode") is False):
            raise HttpError(
                403, "Webhook sandbox não permitido em ambiente de produção."
            )

        use_sandbox = sandbox_env

        if not MercadoPagoService.verify_webhook_signature(
            x_signature=x_signature,
            x_request_id=x_request_id,
            data_id=str(data_id),
            sandbox=use_sandbox,
        ):
            raise HttpError(401, "Assinatura de webhook inválida.")

        return Response(MercadoPagoService.process_webhook(body, sandbox=use_sandbox))
