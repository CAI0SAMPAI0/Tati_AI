<script setup lang="ts">
import { ref, watch, onMounted, onUnmounted } from 'vue';
import { useRouter, useRoute, RouterLink } from 'vue-router';
import { Bug, ArrowLeft } from 'lucide-vue-next';
import { isApkOrStandalone } from '@/router';
import { useAuth } from '@/composables/useAuth';
import { useToast } from '@/composables/useToast';
import OtpCodeInput from '@/components/auth/OtpCodeInput.vue';
import {
  loginWithCredentials,
  loginWithGoogle,
  registerUser,
  requestPasswordReset,
  resetPasswordWithToken,
  send2faLoginCode,
  verify2faLoginCode
} from '@/api/auth';
import { LEVEL_OPTIONS } from '@/constants/levels';
import { API_BASE } from '@/api/client';
import Button from '@/components/ui/Button.vue';
import Input from '@/components/ui/Input.vue';
import Select from '@/components/ui/Select.vue';
import DeveloperBugModal from '@/components/feedback/DeveloperBugModal.vue';

type Tab = 'login' | 'register' | 'forgot' | 'reset' | '2fa';

const router = useRouter();
const route = useRoute();
const { setSession } = useAuth();
const toast = useToast();

const activeTab = ref<Tab>('login');
const error = ref('');
const success = ref('');
const loading = ref(false);
const showBugModal = ref(false);
// Exibe o botão "Back to Landing Page" apenas em navegadores web (nunca no APK Android / standalone)
const showBackToLanding = ref(typeof window !== 'undefined' ? !isApkOrStandalone() : true);

function syncBrowserMode() {
  showBackToLanding.value = !isApkOrStandalone();
}

function handleFlutterBridgeReady() {
  showBackToLanding.value = false;
}

// Login state
const loginId = ref('');
const loginPw = ref('');

// Register state
const regName = ref('');
const regEmail = ref('');
const regUsername = ref('');
const regPassword = ref('');
const regLevel = ref('A1');
const acceptedTerms = ref(false);
const parentalConsent = ref(false);

// Forgot state
const forgotId = ref('');
const forgotResult = ref<{ type: string; html: string } | null>(null);

// Reset state
const resetToken = ref('');
const resetPw = ref('');
const resetConfirmPw = ref('');

// Two Factor Authenticate
const TWO_FA_STORAGE_KEY = 'tati_2fa_pending_v1';
const twoFactorChallenge = ref<any>(null);
const twoFactorOtpId = ref('');
const twoFactorCode = ref('');
const twoFactorDest = ref('');
const twoFactorSelectedChannel = ref<'email' | 'whatsapp'>('email');
const twoFactorCooldown = ref(30);

function persist2faState() {
  if (typeof window === 'undefined') return;
  try {
    sessionStorage.setItem(
      TWO_FA_STORAGE_KEY,
      JSON.stringify({
        challenge: twoFactorChallenge.value,
        otpId: twoFactorOtpId.value,
        dest: twoFactorDest.value,
        channel: twoFactorSelectedChannel.value,
        expiresAt: Date.now() + 5 * 60 * 1000,
      })
    );
  } catch {}
}

function clear2faState() {
  twoFactorChallenge.value = null;
  twoFactorOtpId.value = '';
  twoFactorCode.value = '';
  twoFactorDest.value = '';
  if (typeof window !== 'undefined') {
    try {
      sessionStorage.removeItem(TWO_FA_STORAGE_KEY);
    } catch {}
  }
}

function restore2faState(): boolean {
  if (typeof window === 'undefined') return false;
  try {
    const raw = sessionStorage.getItem(TWO_FA_STORAGE_KEY);
    if (!raw) return false;
    const parsed = JSON.parse(raw);
    if (!parsed || !parsed.expiresAt || Date.now() > Number(parsed.expiresAt)) {
      sessionStorage.removeItem(TWO_FA_STORAGE_KEY);
      return false;
    }
    if (parsed.challenge?.challenge_token || parsed.otpId) {
      twoFactorChallenge.value = parsed.challenge || null;
      twoFactorOtpId.value = parsed.otpId || '';
      twoFactorDest.value = parsed.dest || '';
      twoFactorSelectedChannel.value = parsed.channel === 'whatsapp' ? 'whatsapp' : 'email';
      activeTab.value = '2fa';
      return true;
    }
  } catch {}
  return false;
}

function clearMessages() {
  error.value = '';
  success.value = '';
  forgotResult.value = null;
}

function switchTab(tab: Tab) {
  if (tab !== '2fa') {
    clear2faState();
  }
  activeTab.value = tab;
  clearMessages();
}

async function handleGoogleCredential(response: { credential: string }) {
  clearMessages();
  loading.value = true;
  try {
    const res = await loginWithGoogle(response.credential);
    setSession(res.access_token, res.user, res.refresh_token);
    const isHub = typeof window !== 'undefined' && new URLSearchParams(window.location.search).get('access') === 'hub';
    if (isHub || (res.user as any)?.is_hub_only) {
      window.location.href = import.meta.env.VITE_HUB_SITE_URL || 'http://localhost:3001/materiais';
    } else {
      router.push('/chat');
    }
  } catch (err: any) {
    error.value = err?.data?.detail || err?.message || 'Error authenticating with Google.';
  } finally {
    loading.value = false;
  }
}

function handleGoogleMessage(event: MessageEvent) {
  if (event.data && event.data.type === 'GOOGLE_AUTH_SUCCESS' && event.data.token) {
    const isHub = typeof window !== 'undefined' && new URLSearchParams(window.location.search).get('access') === 'hub';
    setSession(
      event.data.token,
      event.data.user || { username: 'student' },
      event.data.refreshToken || event.data.refresh_token
    );
    if (isHub || event.data.user?.is_hub_only) {
      window.location.href = import.meta.env.VITE_HUB_SITE_URL || 'http://localhost:3001/materiais';
    } else {
      router.replace('/chat');
    }
  }
}

watch(
  () => route.query.tab,
  (tab) => {
    if (tab === 'register') {
      activeTab.value = 'register';
    } else if (tab === 'login') {
      activeTab.value = 'login';
    }
  }
);

onMounted(() => {
  syncBrowserMode();

  if (route.query.tab === 'register' || route.name === 'register') {
    activeTab.value = 'register';
  } else {
    // Restaura desafio 2FA caso o navegador do celular recarregue a aba ao ir ao Gmail/WhatsApp
    restore2faState();
  }

  if (typeof window !== 'undefined') {
    window.addEventListener('message', handleGoogleMessage);
    window.addEventListener('flutterInAppWebViewPlatformReady', handleFlutterBridgeReady);
  }

  // Verifica tokens de retorno do Google nos parâmetros da rota ou diretamente na URL
  const searchParams = typeof window !== 'undefined' ? new URLSearchParams(window.location.search) : null;
  const token = (route.query.token as string | undefined) || searchParams?.get('token') || undefined;
  const refreshToken = (route.query.refresh_token as string | undefined) || searchParams?.get('refresh_token') || undefined;
  const userParam = (route.query.user as string | undefined) || searchParams?.get('user') || undefined;
  const credential = (route.query.credential as string | undefined) || searchParams?.get('credential') || undefined;
  const isHub = route.query.access === 'hub' || searchParams?.get('access') === 'hub';

  if (credential) {
    handleGoogleCredential({ credential });
    if (typeof window !== 'undefined') {
      window.history.replaceState({}, '', window.location.pathname);
    }
    return;
  }

  if (token) {
    let userObj: any = null;
    try {
      if (userParam) {
        try {
          userObj = JSON.parse(userParam);
        } catch {
          userObj = JSON.parse(decodeURIComponent(userParam));
        }
      }
    } catch (_) {}

    if (typeof window !== 'undefined') {
      window.history.replaceState({}, '', window.location.pathname);
    }

    setSession(token, userObj || { username: 'student' }, refreshToken);
    if (isHub || userObj?.is_hub_only) {
      window.location.href = import.meta.env.VITE_HUB_SITE_URL || 'http://localhost:3001/materiais';
    } else {
      router.replace('/chat');
    }
  }
});

onUnmounted(() => {
  if (typeof window !== 'undefined') {
    window.removeEventListener('message', handleGoogleMessage);
    window.removeEventListener('flutterInAppWebViewPlatformReady', handleFlutterBridgeReady);
  }
});

function handleGoogleLogin() {
  clearMessages();
  loading.value = true;
  error.value = '';

  if (typeof window !== 'undefined') {
    const isFlutter = (window as any).isFlutterApp || (window as any).flutter_inappwebview;
    if (isFlutter && (window as any).flutter_inappwebview?.callHandler) {
      (window as any).flutter_inappwebview
        .callHandler('googleLogin')
        .then(async (res: any) => {
          try {
            if (res && res.token && res.user) {
              setSession(res.token, res.user, res.refreshToken || res.refresh_token);
              router.push('/chat');
            } else if (res && res.success) {
              router.push('/chat');
            } else {
              loading.value = false;
            }
          } catch (sessionErr) {
            console.error('[Login] Flutter google session error:', sessionErr);
            loading.value = false;
            error.value = 'Erro ao salvar sessão.';
          }
        })
        .catch(() => {
          loading.value = false;
        });
      return;
    }
  }

  const base = API_BASE || '';
  const origin = typeof window !== 'undefined' ? encodeURIComponent(window.location.origin) : '';
  const isHub = typeof window !== 'undefined' && new URLSearchParams(window.location.search).get('access') === 'hub';
  const hubParam = isHub ? '&access=hub' : '';
  const targetUrl = `${base.replace(/\/+$/, '')}/auth/google/login?origin=${origin}${hubParam}`;
  window.location.href = targetUrl;
}

async function handleLogin() {
  clearMessages();
  if (!loginId.value.trim() || !loginPw.value) {
    error.value = 'Please fill in all fields.';
    return;
  }
  loading.value = true;
  try {
    const res = await loginWithCredentials(loginId.value.trim(), loginPw.value);
    if ('requires_2fa' in res && res.requires_2fa && res.challenge_token) {
      twoFactorChallenge.value = res;
      twoFactorOtpId.value = '';
      twoFactorCode.value = '';
      activeTab.value = '2fa';
      persist2faState();
      if (res.preferred_channel === 'email' || (res.preferred_channel === 'whatsapp' && res.has_whatsapp)) {
        await handleSend2faCode(res.preferred_channel);
      }
      return;
    }
    if ('access_token' in res) {
      setSession(res.access_token, res.user, res.refresh_token);
      router.push('/chat');
    }
  } catch (err: any) {
    error.value = err?.data?.detail || err?.message || 'Invalid credentials.';
  } finally {
    loading.value = false;
  }
}

async function handleSend2faCode(channel: 'email' | 'whatsapp') {
  clearMessages();
  if (!twoFactorChallenge.value?.challenge_token) return;
  loading.value = true;
  twoFactorSelectedChannel.value = channel;
  try {
    const res = await send2faLoginCode(twoFactorChallenge.value.challenge_token, channel);
    twoFactorOtpId.value = res.otp_id;
    twoFactorDest.value = res.masked_destination;
    twoFactorCooldown.value = res.cooldown_seconds || 30;
    twoFactorCode.value = '';
    persist2faState();
  } catch (err: any) {
    error.value = err?.data?.detail || err?.message || 'Failed to send verification code.';
  } finally {
    loading.value = false;
  }
}

async function handleVerify2faCode(codeArg?: string | Event) {
  if (loading.value) return;
  clearMessages();
  const codeToVerify = (typeof codeArg === 'string' ? codeArg : twoFactorCode.value).replace(/\D/g, '');
  if (!twoFactorOtpId.value || codeToVerify.length !== 6) return;
  loading.value = true;
  try {
    const res = await verify2faLoginCode(twoFactorOtpId.value, codeToVerify);
    if (!res?.access_token) {
      throw new Error('Authentication response missing access token. Please try again.');
    }
    clear2faState();
    setSession(res.access_token, res.user, res.refresh_token);
    await router.replace('/chat');
  } catch (err: any) {
    error.value = err?.data?.detail || err?.message || 'Invalid or expired verification code.';
  } finally {
    loading.value = false;
  }
}

async function handleRegister() {
  clearMessages();
  if (!regName.value || !regEmail.value || !regUsername.value || !regPassword.value) {
    error.value = 'Please fill in all fields.';
    return;
  }
  if (regPassword.value.length < 6) {
    error.value = 'Password must be at least 6 characters.';
    return;
  }
  if (!acceptedTerms.value) {
    error.value = 'É obrigatório aceitar os Termos de Uso e Política de Privacidade (LGPD).';
    return;
  }
  if (!parentalConsent.value) {
    error.value = 'Por favor, confirme a declaração de maioridade ou autorização dos pais/responsáveis.';
    return;
  }

  loading.value = true;
  try {
    await registerUser({
      name: regName.value,
      email: regEmail.value,
      username: regUsername.value,
      password: regPassword.value,
      level: regLevel.value,
      accepted_terms: acceptedTerms.value,
      parental_consent: parentalConsent.value,
    });

    const loginRes = await loginWithCredentials(regUsername.value, regPassword.value);
    if ('access_token' in loginRes) {
      setSession(loginRes.access_token, loginRes.user, loginRes.refresh_token);
      router.push('/chat');
    }
  } catch (err: any) {
    error.value = err?.data?.detail || err?.message || 'Error creating account.';
  } finally {
    loading.value = false;
  }
}

async function handleForgot() {
  clearMessages();
  if (!forgotId.value) {
    error.value = 'Please enter your username or email.';
    return;
  }
  loading.value = true;
  try {
    const res = await requestPasswordReset(forgotId.value);
    if (res.reset_token) {
      resetToken.value = res.reset_token;
      forgotResult.value = { type: 'success', html: 'Enter your new password below.' };
      activeTab.value = 'reset';
    } else {
      forgotResult.value = {
        type: 'success',
        html: res.message || 'Check your email for the reset link.',
      };
    }
  } catch (err: any) {
    error.value = err?.data?.detail || err?.message || 'Error requesting password reset.';
  } finally {
    loading.value = false;
  }
}

async function handleResetSubmit() {
  clearMessages();
  if (!resetToken.value) {
    error.value = 'No reset token.';
    return;
  }
  if (resetPw.value.length < 6) {
    error.value = 'Password must be at least 6 characters.';
    return;
  }
  if (resetPw.value !== resetConfirmPw.value) {
    error.value = 'Passwords do not match.';
    return;
  }
  loading.value = true;
  try {
    const res = await resetPasswordWithToken(resetToken.value, resetPw.value);
    if (res?.access_token) {
      forgotResult.value = {
        type: 'success',
        html: 'Password reset successfully! Signing you in...',
      };
      setSession(
        res.access_token,
        (res.user || { username: 'student' }) as any,
        res.refresh_token
      );
      resetToken.value = '';
      resetPw.value = '';
      resetConfirmPw.value = '';
      if ((res.user as any)?.is_hub_only) {
        window.location.href = import.meta.env.VITE_HUB_SITE_URL || 'http://localhost:3001/materiais';
      } else {
        await router.replace('/chat');
      }
      return;
    }
    forgotResult.value = {
      type: 'success',
      html: 'Password reset successfully! Redirecting to login...',
    };
    setTimeout(() => {
      switchTab('login');
      resetToken.value = '';
      resetPw.value = '';
      resetConfirmPw.value = '';
    }, 2000);
  } catch (err: any) {
    error.value = err?.data?.detail || err?.message || 'Error resetting password.';
  } finally {
    loading.value = false;
  }
}
</script>

<template>
  <main class="min-h-screen w-full flex flex-col items-center justify-center bg-bg relative overflow-y-auto py-6 px-4 sm:px-6">
    <!-- Botão "Back to Landing Page" exclusivo para navegadores web (oculto no app Android/APK) -->
    <div v-if="showBackToLanding" class="w-full max-w-[28.125rem] mb-4 flex justify-start relative z-10">
      <RouterLink
        to="/"
        class="inline-flex items-center gap-2 px-3.5 py-2 rounded-full border border-border bg-surface/90 text-xs font-semibold text-text-muted hover:text-text hover:border-primary/40 hover:bg-bg-secondary transition-all shadow-xs"
      >
        <ArrowLeft class="w-3.5 h-3.5" />
        <span>Back to Landing Page</span>
      </RouterLink>
    </div>

    <div class="relative z-10 w-full max-w-[28.125rem] flex flex-col items-center my-auto">
      
      <!-- Logo / Header -->
      <div class="text-center mb-6 w-full">
        <img
          src="/images/tati_logo.jpg"
          alt="Taty's Hub"
          class="w-18 h-18 rounded-full object-cover object-top border-[3px] border-border shadow-[0_4px_16px_rgba(0,0,0,0.1)] mb-3 mx-auto"
        />
        <h1 class="font-display text-2xl font-extrabold text-text tracking-tight mb-1">Taty's Hub</h1>
        <p class="text-[0.83rem] text-text-muted max-w-[17.5rem] leading-relaxed mx-auto">
          Your AI English teacher. Practice whenever you want, at your own pace.
        </p>
      </div>

      <!-- Abas de seleção: Entrar ou Criar Conta -->
      <div
        v-if="activeTab !== 'forgot' && activeTab !== 'reset' && activeTab !== '2fa'"
        class="flex bg-bg-secondary rounded-full p-[4px] mb-5 w-full max-w-[23.75rem] border border-border shadow-sm"
      >
        <button
          type="button"
          @click="switchTab('login')"
          class="flex-1 py-2 text-[0.855rem] font-semibold rounded-full transition-all duration-200"
          :class="activeTab === 'login' ? 'bg-primary text-white shadow-glow' : 'text-text-muted hover:text-text'"
        >
          Sign in
        </button>
        <button
          type="button"
          @click="switchTab('register')"
          class="flex-1 py-2 text-[0.855rem] font-semibold rounded-full transition-all duration-200"
          :class="activeTab === 'register' ? 'bg-primary text-white shadow-glow' : 'text-text-muted hover:text-text'"
        >
          Create Account
        </button>
      </div>

      <!-- Card -->
      <div class="w-full bg-surface rounded-[24px] border border-border shadow-lg p-6 sm:p-7.5">
        <div v-if="error" class="mb-4 bg-danger/10 border border-danger/30 text-danger px-4 py-2.5 rounded-xl text-sm font-medium">
          {{ error }}
        </div>
        <div v-if="success" class="mb-4 bg-success/10 border border-success/30 text-success px-4 py-2.5 rounded-xl text-sm font-medium">
          {{ success }}
        </div>

        <!-- Social Google OAuth Button -->
        <div v-if="activeTab !== 'forgot' && activeTab !== 'reset' && activeTab !== '2fa'">
          <button
            type="button"
            @click="handleGoogleLogin"
            class="w-full py-2.5 bg-input text-text border border-border rounded-full text-sm font-medium flex items-center justify-center gap-2.5 hover:bg-bg-secondary transition-colors cursor-pointer shadow-sm"
          >
            <svg width="18" height="18" viewBox="0 0 24 24">
              <path fill="#4285F4" d="M22.56 12.25c0-.78-.07-1.53-.2-2.25H12v4.26h5.92c-.26 1.37-1.04 2.53-2.21 3.31v2.77h3.57c2.08-1.92 3.28-4.74 3.28-8.09z" />
              <path fill="#34A853" d="M12 23c2.97 0 5.46-.98 7.28-2.66l-3.57-2.77c-.98.66-2.23 1.06-3.71 1.06-2.86 0-5.29-1.93-6.16-4.53H2.18v2.84C3.99 20.53 7.7 23 12 23z" />
              <path fill="#FBBC05" d="M5.84 14.09c-.22-.66-.35-1.36-.35-2.09s.13-1.43.35-2.09V7.07H2.18C1.43 8.55 1 10.22 1 12s.43 3.45 1.18 4.93l2.85-2.22.81-.62z" />
              <path fill="#EA4335" d="M12 5.38c1.62 0 3.06.56 4.21 1.64l3.15-3.15C17.45 2.09 14.97 1 12 1 7.7 1 3.99 3.47 2.18 7.07l3.66 2.84c.87-2.6 3.3-4.53 6.16-4.53z" />
            </svg>
            <span>Continue with Google</span>
          </button>

          <div class="flex items-center gap-3 my-4 text-text-subtle text-[0.73rem] tracking-wider">
            <span class="flex-1 h-px bg-border" />
            <span>or</span>
            <span class="flex-1 h-px bg-border" />
          </div>
        </div>

        <!-- Login Form -->
        <form v-if="activeTab === 'login'" @submit.prevent="handleLogin" class="space-y-4">
          <Input
            label="Username or Email"
            placeholder="Username or Email"
            auto-complete="username"
            v-model="loginId"
          />
          <Input
            label="Password"
            type="password"
            placeholder="Password"
            auto-complete="current-password"
            v-model="loginPw"
          />
          <div class="text-right -mt-2 mb-3">
            <button
              type="button"
              @click="switchTab('forgot')"
              class="text-primary text-[0.78rem] font-medium underline underline-offset-2 opacity-80 hover:opacity-100 transition-opacity"
            >
              I forgot my password
            </button>
          </div>
          <Button type="submit" full-width :loading="loading">
            Sign in
          </Button>
        </form>

        <!-- Register Form -->
        <form v-else-if="activeTab === 'register'" @submit.prevent="handleRegister" class="space-y-4">
          <Input label="Full name" placeholder="Full name" v-model="regName" />
          <Input label="Email" type="email" placeholder="Email" v-model="regEmail" />
          <Input label="Username" placeholder="Username" v-model="regUsername" />
          <Input label="Password" type="password" placeholder="Password" v-model="regPassword" />
          <Select label="English level" v-model="regLevel" :options="LEVEL_OPTIONS" />

          <div class="space-y-3 my-4 p-3.5 rounded-xl bg-bg-secondary/40 border border-border/80 text-left">
            <label class="flex items-start gap-2.5 text-xs text-text-muted cursor-pointer select-none">
              <input
                type="checkbox"
                v-model="acceptedTerms"
                class="mt-0.5 rounded border-border text-primary focus:ring-primary h-4 w-4 cursor-pointer"
              />
              <span>
                Li e aceito os
                <a href="/privacy" target="_blank" class="text-primary font-bold underline hover:opacity-80">
                  Termos de Uso e Política de Privacidade (LGPD)
                </a>.
              </span>
            </label>
            <label class="flex items-start gap-2.5 text-xs text-text-muted cursor-pointer select-none">
              <input
                type="checkbox"
                v-model="parentalConsent"
                class="mt-0.5 rounded border-border text-primary focus:ring-primary h-4 w-4 cursor-pointer"
              />
              <span>
                Declaro que sou maior de 18 anos ou possuo autorização expressa dos pais/responsáveis legais (Art. 14 da LGPD).
              </span>
            </label>
          </div>

          <Button type="submit" full-width :loading="loading" :disabled="!acceptedTerms || !parentalConsent">
            Create Account
          </Button>
        </form>

        <!-- Forgot Form -->
        <form v-else-if="activeTab === 'forgot'" @submit.prevent="handleForgot" class="space-y-4">
          <button
            type="button"
            @click="switchTab('login')"
            class="flex items-center gap-1.5 text-text-muted text-[0.82rem] font-medium mb-4 hover:text-primary transition-colors"
          >
            ← Back to login
          </button>
          <p class="text-base font-bold text-text mb-1">Forgot my password</p>
          <p class="text-[0.82rem] text-text-muted mb-4 leading-relaxed">Enter your username or email.</p>
          <Input label="Username or Email" placeholder="Username or Email" v-model="forgotId" />
          <Button type="submit" full-width :loading="loading">
            Reset your password
          </Button>
          <div
            v-if="forgotResult"
            class="mt-4 p-3.5 rounded-xl text-[0.83rem] leading-relaxed"
            :class="forgotResult.type === 'success' ? 'bg-success/10 border border-success/30 text-success' : 'bg-danger/10 border border-danger/30 text-danger'"
          >
            {{ forgotResult.html }}
          </div>
        </form>

        <!-- Reset Form -->
        <form v-else-if="activeTab === 'reset'" @submit.prevent="handleResetSubmit" class="space-y-4">
          <button
            type="button"
            @click="switchTab('forgot')"
            class="flex items-center gap-1.5 text-text-muted text-[0.82rem] font-medium mb-4 hover:text-primary transition-colors"
          >
            ← Back
          </button>
          <p class="text-base font-bold text-text mb-1">🔐 Reset your password</p>
          <p class="text-[0.82rem] text-text-muted mb-4 leading-relaxed">Choose your new password.</p>
          <Input label="New Password" type="password" placeholder="At least 6 characters" v-model="resetPw" />
          <Input label="Confirm Password" type="password" placeholder="Repeat your new password" v-model="resetConfirmPw" />
          <Button type="submit" full-width :loading="loading">
            Reset Password
          </Button>
          <div
            v-if="forgotResult"
            class="mt-4 p-3.5 rounded-xl text-[0.83rem] leading-relaxed"
            :class="forgotResult.type === 'success' ? 'bg-success/10 border border-success/30 text-success' : 'bg-danger/10 border border-danger/30 text-danger'"
          >
            {{ forgotResult.html }}
          </div>
        </form>

        <!-- Two-Factor Authentication (2FA) Verification Step -->
        <div v-else-if="activeTab === '2fa'" class="space-y-5">
          <div class="text-center space-y-1">
            <h2 class="text-base font-bold text-text">Two-Step Verification</h2>
            <p class="text-xs text-text-muted">
              {{
                twoFactorOtpId
                  ? `Enter the 6-digit verification code sent to ${twoFactorDest}`
                  : 'Choose where you want to receive your 6-digit verification code:'
              }}
            </p>
          </div>

          <!-- Channel Selection -->
          <div v-if="!twoFactorOtpId" class="space-y-2.5">
            <Button
              v-if="twoFactorChallenge?.has_email"
              full-width
              :loading="loading && twoFactorSelectedChannel === 'email'"
              @click="handleSend2faCode('email')"
            >
              Send via Email ({{ twoFactorChallenge.masked_email }})
            </Button>
            <Button
              v-if="twoFactorChallenge?.has_whatsapp"
              variant="secondary"
              full-width
              :loading="loading && twoFactorSelectedChannel === 'whatsapp'"
              @click="handleSend2faCode('whatsapp')"
            >
              Send via WhatsApp ({{ twoFactorChallenge.masked_whatsapp }})
            </Button>
          </div>

          <!-- 6-Digit Code Entry -->
          <div v-else class="space-y-4">
            <OtpCodeInput
              v-model="twoFactorCode"
              :cooldown="twoFactorCooldown"
              :disabled="loading"
              @complete="handleVerify2faCode"
              @resend="handleSend2faCode(twoFactorSelectedChannel)"
            />
            <Button
              full-width
              :loading="loading"
              :disabled="twoFactorCode.length !== 6"
              @click="handleVerify2faCode"
            >
              Verify & Sign in
            </Button>
            <button
              v-if="twoFactorChallenge?.has_email && twoFactorChallenge?.has_whatsapp"
              type="button"
              @click="twoFactorOtpId = ''"
              class="w-full text-xs text-text-muted hover:text-primary underline"
            >
              Use another delivery method (Email / WhatsApp)
            </button>
          </div>

          <button
            type="button"
            @click="switchTab('login')"
            class="w-full text-xs text-text-muted hover:text-text flex items-center justify-center gap-1"
          >
            <ArrowLeft class="w-3.5 h-3.5" /> Back to sign in
          </button>
        </div>
      </div>

      <!-- Footer Bug Report Modal Trigger -->
      <div class="mt-8 flex flex-col items-center gap-2 text-center w-full">
        <button
          type="button"
          @click="showBugModal = true"
          class="inline-flex items-center justify-center gap-1.5 text-xs text-text-muted hover:text-red-500 transition-colors py-1 cursor-pointer font-medium"
        >
          <Bug class="w-3.5 h-3.5 text-red-400" />
          <span>Problemas para acessar? <strong class="underline underline-offset-2">Reportar Bug ao Desenvolvedor</strong></span>
        </button>
      </div>

      <DeveloperBugModal :is-open="showBugModal" @close="showBugModal = false" />
    </div>
  </main>
</template>

