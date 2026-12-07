from typing import Optional
from pydantic import BaseModel, Field


class CreatePixInput(BaseModel):
    amount: float = Field(..., gt=0)
    description: str = "Assinatura Teacher Tati AI"
    target_type: str = "subscription"  # subscription, hub_material
    target_id: Optional[str] = None
    sandbox: bool = False
    preferred_due_day: Optional[int] = Field(default=None, ge=1, le=28)
    idempotency_key: Optional[str] = None
    cpf: Optional[str] = None


class PixPaymentOut(BaseModel):
    payment_id: str
    qr_code: str
    qr_code_base64: Optional[str] = None
    ticket_url: Optional[str] = None
    amount: float
    status: str = "pending"
    sandbox: bool = False


class CreatePreferenceInput(BaseModel):
    title: str
    amount: float
    quantity: int = 1
    target_type: str = "subscription"
    target_id: Optional[str] = None
    sandbox: bool = False
    preferred_due_day: Optional[int] = Field(default=None, ge=1, le=28)
    idempotency_key: Optional[str] = None


class PreferenceOut(BaseModel):
    preference_id: str
    init_point: str
    sandbox_init_point: Optional[str] = None
    sandbox: bool = False


class PaymentStatusOut(BaseModel):
    payment_id: str
    status: str
    is_approved: bool
    paid_amount: Optional[float] = None
    external_reference: Optional[str] = None
    sandbox: bool = False


class SubscribePlanInput(BaseModel):
    plan_id: Optional[str] = None
    target_id: Optional[str] = None
    payment_method: str = "preference"
    sandbox: bool = False
    preferred_due_day: Optional[int] = Field(default=None, ge=1, le=28)
    idempotency_key: Optional[str] = None
    cpf: Optional[str] = None


class CancelSubscriptionInput(BaseModel):
    request_refund: bool = False
    reason: Optional[str] = None
    idempotency_key: Optional[str] = None


class RenewalDayInput(BaseModel):
    preferred_due_day: int = Field(..., ge=1, le=28)
    idempotency_key: Optional[str] = None


class SandboxSimulateApproveInput(BaseModel):
    plan_id: str = "monthly"
    payment_id: Optional[str] = None
    preferred_due_day: Optional[int] = Field(default=None, ge=1, le=28)
