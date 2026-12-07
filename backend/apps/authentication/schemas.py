from typing import Optional, Literal
from pydantic import BaseModel, EmailStr, Field


class RegisterInput(BaseModel):
    name: str = Field(..., min_length=2, max_length=150)
    email: EmailStr
    username: str = Field(..., min_length=3, max_length=150)
    password: str = Field(..., min_length=6)
    level: str = "A1"
    is_hub_only: bool = False
    accepted_terms: bool = True
    parental_consent: bool = True


class ConsentInput(BaseModel):
    accepted_terms: bool = True
    parental_consent: bool = True


class LoginInput(BaseModel):
    username: Optional[str] = None
    email: Optional[str] = None
    identifier: Optional[str] = None
    password: str


class GoogleAuthInput(BaseModel):
    credential: str
    is_hub_only: bool = False
    access_token: Optional[str] = None


class RefreshTokenInput(BaseModel):
    refresh_token: str


class ForgotPasswordInput(BaseModel):
    identifier: str
    base_url: Optional[str] = ""
    is_app: bool = False


class ResetPasswordInput(BaseModel):
    token: str
    new_password: str = Field(..., min_length=6)


class ChangePasswordInput(BaseModel):
    current_password: str
    new_password: str = Field(..., min_length=6)


class UserOut(BaseModel):
    id: str = ""
    username: str
    email: Optional[str] = ""
    name: str = ""
    nickname: Optional[str] = ""
    role: str = "student"
    level: str = "A1"
    avatar_url: Optional[str] = None
    native_language: str = "pt-BR"
    timezone: str = "America/Sao_Paulo"
    focus: Optional[str] = "General Conversation"
    occupation: Optional[str] = ""
    phone: Optional[str] = None
    whatsapp_number: Optional[str] = None
    allow_whatsapp_notifications: Optional[bool] = False
    responsible_email: Optional[str] = None
    profile: Optional[dict] = None
    streak_count: int = 0
    total_xp: int = 0
    is_special_access: bool = False
    is_hub_only: bool = False
    preferred_accent: Optional[str] = "en-US"
    two_factor_enabled: bool = False
    two_factor_channel: Optional[str] = "email"


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    refresh_token: Optional[str] = None
    user: UserOut


class ProfileUpdateInput(BaseModel):
    name: Optional[str] = None
    nickname: Optional[str] = None
    email: Optional[str] = None
    level: Optional[str] = None
    avatar_url: Optional[str] = None
    native_language: Optional[str] = None
    timezone: Optional[str] = None
    occupation: Optional[str] = None
    focus: Optional[str] = None
    responsible_email: Optional[str] = None
    whatsapp_number: Optional[str] = None
    allow_whatsapp_notifications: Optional[bool] = None
    allow_email_notifications: Optional[bool] = None
    email_notification_categories: Optional[dict] = None
    preferred_accent: Optional[str] = None
    accent: Optional[str] = None
    autoplay_chat_audio: Optional[bool] = None
    audio_speed: Optional[str] = None
    translation_mode: Optional[str] = None
    word_tooltip: Optional[bool] = None
    send_with_enter: Optional[bool] = None
    notification_preferences: Optional[dict] = None
    profile: Optional[dict] = None


class TwoFactorSendLoginInput(BaseModel):
    challenge_token: str
    channel: Literal["email", "whatsapp"]


class TwoFactorVerifyLoginInput(BaseModel):
    otp_id: str
    code: str = Field(..., min_length=6, max_length=6)


class TwoFactorSetupSendInput(BaseModel):
    channel: Literal["email", "whatsapp"]
    preferred_channel: Literal["email", "whatsapp", "ask"] = "email"
    whatsapp_number: Optional[str] = None


class TwoFactorSetupConfirmInput(BaseModel):
    otp_id: str
    code: str = Field(..., min_length=6, max_length=6)


class TwoFactorDisableInput(BaseModel):
    current_password: str = Field(..., min_length=1)
