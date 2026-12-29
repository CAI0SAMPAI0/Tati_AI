from app.routing_utils import compat_path

from .views import (
    CancelSubscriptionView,
    CreatePixPaymentView,
    CreatePreferenceView,
    CurrentUserPaymentStatusView,
    MercadoPagoWebhookView,
    PaymentConfigView,
    PaymentPlansView,
    PaymentStatusDetailView,
    RefundSubscriptionView,
    SandboxSimulateApproveView,
    SubscribePlanView,
    SubscriptionRenewalDayView,
)

payments_urlpatterns = [
    compat_path("mercadopago/pix", CreatePixPaymentView.as_view(), name="pay-mp-pix"),
    compat_path(
        "mercadopago/preference",
        CreatePreferenceView.as_view(),
        name="pay-mp-preference",
    ),
    compat_path(
        "mercadopago/webhook", MercadoPagoWebhookView.as_view(), name="pay-mp-webhook"
    ),
    compat_path(
        "status/<str:payment_id>",
        PaymentStatusDetailView.as_view(),
        name="pay-status-detail",
    ),
    compat_path("status", CurrentUserPaymentStatusView.as_view(), name="pay-status"),
    compat_path("config", PaymentConfigView.as_view(), name="pay-config"),
    compat_path("plans", PaymentPlansView.as_view(), name="pay-plans"),
    compat_path("subscribe", SubscribePlanView.as_view(), name="pay-subscribe"),
    compat_path(
        "subscription/cancel",
        CancelSubscriptionView.as_view(),
        name="pay-sub-cancel",
    ),
    compat_path(
        "subscription/refund",
        RefundSubscriptionView.as_view(),
        name="pay-sub-refund",
    ),
    compat_path(
        "subscription/renewal-day",
        SubscriptionRenewalDayView.as_view(),
        name="pay-sub-renewal-day",
    ),
    compat_path(
        "sandbox/simulate-approve",
        SandboxSimulateApproveView.as_view(),
        name="pay-sandbox-simulate",
    ),
]
