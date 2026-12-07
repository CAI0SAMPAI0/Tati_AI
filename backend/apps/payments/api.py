from typing import Optional
from ninja import Router
from django.http import HttpRequest
from django.contrib.auth import get_user_model

from apps.authentication.security import auth_required
from .schemas import (
    CreatePixInput,
    PixPaymentOut,
    CreatePreferenceInput,
    PreferenceOut,
    PaymentStatusOut,
    SubscribePlanInput,
    CancelSubscriptionInput,
    RenewalDayInput,
    SandboxSimulateApproveInput,
)
from .services import MercadoPagoService

User = get_user_model()
payments_router = Router(tags=["Mercado Pago Payments"])


#    COBRANÇA PIX                                                       


@payments_router.post("/mercadopago/pix", response=PixPaymentOut, auth=auth_required)
def create_pix_payment(request: HttpRequest, payload: CreatePixInput):
    """
    Gera uma cobrança PIX instantânea com QR Code e Copia-e-Cola (com trava anti-clique duplo).
    """
    header_idem = request.headers.get("X-Idempotency-Key") or request.headers.get("x-idempotency-key")
    if header_idem and not payload.idempotency_key:
        payload.idempotency_key = header_idem
    return MercadoPagoService.create_pix_payment(request.auth, payload)


#    CHECKOUT TRANSPARENTE / PREFERENCE                                 


@payments_router.post(
    "/mercadopago/preference", response=PreferenceOut, auth=auth_required
)
def create_preference(request: HttpRequest, payload: CreatePreferenceInput):
    """
    Gera link de checkout do Mercado Pago (Cartão de Crédito, Boleto, PIX) com idempotência.
    """
    header_idem = request.headers.get("X-Idempotency-Key") or request.headers.get("x-idempotency-key")
    if header_idem and not payload.idempotency_key:
        payload.idempotency_key = header_idem
    return MercadoPagoService.create_preference(request.auth, payload)


#    CONSULTA DE STATUS DE PAGAMENTO / ASSINATURA                       


@payments_router.get("/status", auth=auth_required)
def get_current_user_payment_status(request: HttpRequest):
    """
    Retorna status detalhado da assinatura, validade, dia de renovação e elegibilidade para reembolso de 7 dias.
    """
    MercadoPagoService.require_plans_beta_access(request.auth)
    return MercadoPagoService.get_subscription_details(request.auth)


@payments_router.get("/config", auth=auth_required)
def get_payment_config(request: HttpRequest):
    """
    Retorna configuração pública de cobrança e ambiente (produção vs sandbox).
    Nunca expõe segredos nem cai em fallback para tokens de produção quando em sandbox.
    """
    import os
    from django.conf import settings
    from .services import are_subscriptions_active

    MercadoPagoService.require_plans_beta_access(request.auth)
    billing_active = are_subscriptions_active()
    start_date_str = getattr(
        settings,
        "SUBSCRIPTION_BILLING_START_DATE",
        os.getenv("SUBSCRIPTION_BILLING_START_DATE", "2027-03-01"),
    )
    sandbox_mode = MercadoPagoService.is_sandbox_env_enabled()
    sandbox_configured = MercadoPagoService.is_sandbox_configured()
    public_key = MercadoPagoService.get_public_key(sandbox=sandbox_mode)

    return {
        "billing_active": billing_active,
        "billing_start_date": start_date_str,
        "sandbox_mode": sandbox_mode,
        "sandbox_configured": sandbox_configured,
        "public_key": public_key,
    }


@payments_router.get("/plans", auth=auth_required)
def get_payment_plans(request: HttpRequest):
    """
    Retorna os planos de assinatura disponíveis na plataforma.
    Inclui status de disponibilidade (cobrança após fevereiro de 2027) e flag de sandbox.
    """
    import os
    from django.conf import settings
    from .services import are_subscriptions_active

    MercadoPagoService.require_plans_beta_access(request.auth)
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
    return plans


@payments_router.post("/subscribe", auth=auth_required)
def subscribe_plan(request: HttpRequest, payload: SubscribePlanInput):
    """
    Inicia assinatura de plano (cobrança real após fev/2027 ou testes em Sandbox isolado).
    Suporta dia de renovação escolhido pelo usuário (1..28) e idempotência anti-clique duplo.
    """
    import os
    from django.conf import settings
    from ninja.errors import HttpError
    from .services import are_subscriptions_active, SUBSCRIPTION_PLANS

    user = request.auth
    MercadoPagoService.require_plans_beta_access(user)
    plan_id = str(payload.plan_id or payload.target_id or "monthly").strip().lower()
    payment_method = str(payload.payment_method or "preference").strip().lower()
    requested_sandbox = bool(payload.sandbox)
    preferred_due_day = payload.preferred_due_day
    idem_key = (
        payload.idempotency_key
        or request.headers.get("X-Idempotency-Key")
        or request.headers.get("x-idempotency-key")
    )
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
        pix_in = CreatePixInput(
            amount=float(plan_price),
            description=f"Assinatura Teacher Tati AI - {plan_id}",
            target_type="subscription",
            target_id=plan_id,
            sandbox=use_sandbox,
            preferred_due_day=preferred_due_day,
            idempotency_key=idem_key,
            cpf=payload.cpf,
        )
        res = MercadoPagoService.create_pix_payment(user, pix_in)
        return {"ok": True, "method": "pix", "sandbox": use_sandbox, **res.model_dump()}

    pref_in = CreatePreferenceInput(
        title=f"Assinatura Teacher Tati AI ({plan_id})",
        amount=float(plan_price),
        quantity=1,
        target_type="subscription",
        target_id=plan_id,
        sandbox=use_sandbox,
        preferred_due_day=preferred_due_day,
        idempotency_key=idem_key,
    )
    res = MercadoPagoService.create_preference(user, pref_in)
    return {"ok": True, "method": "preference", "sandbox": use_sandbox, **res.model_dump()}


@payments_router.post("/subscription/cancel", auth=auth_required)
def cancel_subscription_endpoint(
    request: HttpRequest, payload: Optional[CancelSubscriptionInput] = None
):
    """
    Cancela a renovação da assinatura ativa ou realiza cancelamento com reembolso integral (até 7 dias após a compra).
    """
    data = payload or CancelSubscriptionInput()
    idem = (
        data.idempotency_key
        or request.headers.get("X-Idempotency-Key")
        or request.headers.get("x-idempotency-key")
    )
    return MercadoPagoService.cancel_subscription(
        request.auth,
        request_refund=bool(data.request_refund),
        reason=data.reason or "",
        idempotency_key=idem,
    )


@payments_router.post("/subscription/refund", auth=auth_required)
def refund_subscription_endpoint(
    request: HttpRequest, payload: Optional[CancelSubscriptionInput] = None
):
    """
    Solicita reembolso integral da assinatura (permitido em até 7 dias após a compra).
    """
    data = payload or CancelSubscriptionInput(request_refund=True)
    idem = (
        data.idempotency_key
        or request.headers.get("X-Idempotency-Key")
        or request.headers.get("x-idempotency-key")
    )
    return MercadoPagoService.cancel_subscription(
        request.auth,
        request_refund=True,
        reason=data.reason or "Solicitação de reembolso em até 7 dias",
        idempotency_key=idem,
    )


@payments_router.patch("/subscription/renewal-day", auth=auth_required)
@payments_router.post("/subscription/renewal-day", auth=auth_required)
def update_subscription_renewal_day(request: HttpRequest, payload: RenewalDayInput):
    """
    Permite ao usuário escolher/alterar o dia de renovação do plano (dia 1 a 28).
    """
    idem = (
        payload.idempotency_key
        or request.headers.get("X-Idempotency-Key")
        or request.headers.get("x-idempotency-key")
    )
    return MercadoPagoService.update_renewal_day(
        request.auth,
        preferred_due_day=payload.preferred_due_day,
        idempotency_key=idem,
    )


@payments_router.post("/sandbox/simulate-approve", auth=auth_required)
def simulate_sandbox_payment(
    request: HttpRequest, payload: Optional[SandboxSimulateApproveInput] = None
):
    """
    Simula a aprovação de um pagamento exclusivamente em ambiente Sandbox (para testes sem webhook público).
    """
    data = payload or SandboxSimulateApproveInput()
    return MercadoPagoService.simulate_sandbox_approval(
        request.auth,
        plan_id=data.plan_id,
        payment_id=data.payment_id,
        preferred_due_day=data.preferred_due_day,
    )


@payments_router.get(
    "/status/{payment_id}", response=PaymentStatusOut, auth=auth_required
)
def get_payment_status(request: HttpRequest, payment_id: str, sandbox: bool = False):
    """
    Consulta o status atualizado de uma transação no Mercado Pago (restrito ao titular ou staff).
    """
    return MercadoPagoService.get_payment_status_for_user(
        request.auth, payment_id, sandbox=sandbox
    )


#    WEBHOOK MERCADO PAGO                                               


@payments_router.post("/mercadopago/webhook")
def mercadopago_webhook(request: HttpRequest):
    """
    Webhook público do Mercado Pago com validação HMAC (x-signature) e idempotência.
    """
    import json
    from ninja.errors import HttpError

    try:
        body = json.loads(request.body.decode("utf-8")) if request.body else {}
        if not isinstance(body, dict):
            body = {}
    except Exception:
        body = {}

    if not body.get("id") and not (isinstance(body.get("data"), dict) and body["data"].get("id")):
        topic = request.GET.get("topic") or request.GET.get("type") or ""
        q_id = request.GET.get("data.id") or request.GET.get("id")
        if q_id and topic in ("", "payment"):
            body["id"] = q_id

    data_id = (
        request.GET.get("data.id")
        or (body.get("data", {}).get("id") if isinstance(body.get("data"), dict) else None)
        or body.get("id")
        or ""
    )
    x_signature = request.headers.get("x-signature") or ""
    x_request_id = request.headers.get("x-request-id") or ""
    sandbox_param = (request.GET.get("sandbox") or "").strip().lower() in (
        "1",
        "true",
        "yes",
    )
    use_sandbox = (
        sandbox_param
        or MercadoPagoService.is_sandbox_env_enabled()
        or (body.get("live_mode") is False)
    )

    if not MercadoPagoService.verify_webhook_signature(
        x_signature=x_signature,
        x_request_id=x_request_id,
        data_id=str(data_id),
        sandbox=use_sandbox,
    ):
        raise HttpError(401, "Assinatura de webhook inválida.")

    return MercadoPagoService.process_webhook(body, sandbox=use_sandbox)
