from app.routing_utils import compat_path
from apps.authentication.views import (
    AuthMeView,
    ConsentView,
    ForgotPasswordView,
    GoogleAuthUrlView,
    GoogleAuthView,
    GoogleCallbackView,
    GoogleLoginRedirectView,
    GooglePollView,
    HeartbeatView,
    LoginView,
    PasswordResetProfileView,
    PresenceOfflineView,
    ProfileAvatarView,
    ProfileView,
    RefreshTokenView,
    RegisterView,
    ResetPasswordView,
    TwoFactorDisableView,
    TwoFactorLoginSendView,
    TwoFactorLoginVerifyView,
    TwoFactorSetupConfirmView,
    TwoFactorSetupSendView,
    TwoFactorStatusView,
)

auth_urlpatterns = [
    compat_path("login", LoginView.as_view(), name="auth-login"),
    compat_path("login_form", LoginView.as_view(), name="auth-login-form"),
    compat_path("register", RegisterView.as_view(), name="auth-register"),
    compat_path("consent", ConsentView.as_view(), name="auth-consent"),
    compat_path("google", GoogleAuthView.as_view(), name="auth-google"),
    compat_path("google/url", GoogleAuthUrlView.as_view(), name="auth-google-url"),
    compat_path(
        "google/login", GoogleLoginRedirectView.as_view(), name="auth-google-login"
    ),
    compat_path(
        "google/callback", GoogleCallbackView.as_view(), name="auth-google-callback"
    ),
    compat_path(
        "google/poll/<str:state>", GooglePollView.as_view(), name="auth-google-poll"
    ),
    compat_path("refresh", RefreshTokenView.as_view(), name="auth-refresh"),
    compat_path(
        "forgot-password", ForgotPasswordView.as_view(), name="auth-forgot-password"
    ),
    compat_path(
        "reset-password", ResetPasswordView.as_view(), name="auth-reset-password"
    ),
    compat_path(
        "password-reset-profile",
        PasswordResetProfileView.as_view(),
        name="auth-password-reset-profile",
    ),
    compat_path("me", AuthMeView.as_view(), name="auth-me"),
    compat_path(
        "presence/offline", PresenceOfflineView.as_view(), name="auth-presence-offline"
    ),
    compat_path("heartbeat", HeartbeatView.as_view(), name="auth-heartbeat"),
    compat_path("2fa/status", TwoFactorStatusView.as_view(), name="auth-2fa-status"),
    compat_path(
        "2fa/setup/send", TwoFactorSetupSendView.as_view(), name="auth-2fa-setup-send"
    ),
    compat_path(
        "2fa/setup/confirm",
        TwoFactorSetupConfirmView.as_view(),
        name="auth-2fa-setup-confirm",
    ),
    compat_path("2fa/disable", TwoFactorDisableView.as_view(), name="auth-2fa-disable"),
    compat_path(
        "2fa/login/send", TwoFactorLoginSendView.as_view(), name="auth-2fa-login-send"
    ),
    compat_path(
        "2fa/login/verify",
        TwoFactorLoginVerifyView.as_view(),
        name="auth-2fa-login-verify",
    ),
]

profile_urlpatterns = [
    compat_path("", ProfileView.as_view(), name="profile-detail"),
    compat_path("heartbeat", HeartbeatView.as_view(), name="profile-heartbeat"),
    compat_path("avatar", ProfileAvatarView.as_view(), name="profile-avatar"),
]
