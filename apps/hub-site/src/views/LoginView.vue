<script setup lang="ts">
import { ref, onMounted, onUnmounted, watch } from 'vue';
import { useRouter, useRoute } from 'vue-router';
import { ArrowLeft, Eye, EyeOff, Loader2, ShieldCheck, Mail, MessageCircle } from 'lucide-vue-next';
import BrandMark from '@/components/BrandMark.vue';
import { useAuthStore } from '@/stores/auth';
import {
  getGoogleLoginRedirectUrl,
  loginWithCredentials,
  loginWithGoogle,
  registerUser,
  send2faLoginCode,
  verify2faLoginCode,
  type AuthLoginResult,
  type TwoFactorChallengeResponse,
  type TwoFactorChannel,
} from '@tati/hub-core';

const router = useRouter();
const route = useRoute();
const authStore = useAuthStore();

const activeTab = ref<'login' | 'register' | '2fa'>(
  route.query.tab === 'register' ? 'register' : 'login'
);

const identifier = ref('');
const password = ref('');
const showPassword = ref(false);

const registerName = ref('');
const registerEmail = ref('');
const registerUsername = ref('');
const registerPassword = ref('');
const showRegisterPassword = ref(false);

const loading = ref(false);
const error = ref('');
const success = ref('');

// Estado 2FA
const twoFactorChallenge = ref<TwoFactorChallengeResponse | null>(null);
const twoFactorChannel = ref<TwoFactorChannel>('email');
const twoFactorOtpId = ref('');
const twoFactorDest = ref('');
const twoFactorCode = ref('');
const twoFactorCooldown = ref(0);
let cooldownTimer: ReturnType<typeof setInterval> | null = null;

function clearMessages() {
  error.value = '';
  success.value = '';
}

function startCooldownTimer(seconds: number) {
  if (cooldownTimer) clearInterval(cooldownTimer);
  twoFactorCooldown.value = Math.max(0, seconds);
  if (twoFactorCooldown.value <= 0) return;
  cooldownTimer = setInterval(() => {
    if (twoFactorCooldown.value <= 1) {
      twoFactorCooldown.value = 0;
      if (cooldownTimer) {
        clearInterval(cooldownTimer);
        cooldownTimer = null;
      }
    } else {
      twoFactorCooldown.value -= 1;
    }
  }, 1000);
}

function resetTwoFactor() {
  if (cooldownTimer) {
    clearInterval(cooldownTimer);
    cooldownTimer = null;
  }
  twoFactorChallenge.value = null;
  twoFactorOtpId.value = '';
  twoFactorDest.value = '';
  twoFactorCode.value = '';
  twoFactorCooldown.value = 0;
  activeTab.value = 'login';
  clearMessages();
}

async function beginTwoFactorChallenge(challenge: TwoFactorChallengeResponse) {
  twoFactorChallenge.value = challenge;
  twoFactorOtpId.value = '';
  twoFactorDest.value = '';
  twoFactorCode.value = '';
  activeTab.value = '2fa';

  const preferred: TwoFactorChannel =
    challenge.preferred_channel === 'whatsapp' && challenge.has_whatsapp
      ? 'whatsapp'
      : challenge.has_email
        ? 'email'
        : challenge.has_whatsapp
          ? 'whatsapp'
          : 'email';

  await handleSend2faCode(preferred);
}

async function handleAuthResult(data: AuthLoginResult | undefined | null, fallbackError: string) {
  if (!data) {
    throw new Error(fallbackError);
  }
  if ('requires_2fa' in data && data.requires_2fa && data.challenge_token) {
    await beginTwoFactorChallenge(data);
    return;
  }
  if ('access_token' in data && data.access_token && data.user) {
    authStore.saveSession(data.access_token, data.user, data.refresh_token);
    router.replace('/materiais');
    return;
  }
  throw new Error(fallbackError);
}

async function handleSend2faCode(channel: TwoFactorChannel) {
  clearMessages();
  if (!twoFactorChallenge.value?.challenge_token) return;
  loading.value = true;
  twoFactorChannel.value = channel;
  try {
    const res = await send2faLoginCode(twoFactorChallenge.value.challenge_token, channel);
    twoFactorOtpId.value = res.data.otp_id;
    twoFactorDest.value = res.data.masked_destination;
    twoFactorCode.value = '';
    startCooldownTimer(res.data.cooldown_seconds || 30);
    success.value = `Código enviado para ${res.data.masked_destination}.`;
  } catch (err: any) {
    error.value = err?.message || 'Não foi possível enviar o código de verificação.';
  } finally {
    loading.value = false;
  }
}

async function handleVerify2faCode() {
  if (loading.value) return;
  clearMessages();
  const cleanCode = twoFactorCode.value.replace(/\D/g, '');
  if (!twoFactorOtpId.value) {
    error.value = 'Solicite o envio do código primeiro.';
    return;
  }
  if (cleanCode.length !== 6) {
    error.value = 'Digite o código de 6 dígitos.';
    return;
  }
  loading.value = true;
  try {
    const res = await verify2faLoginCode(twoFactorOtpId.value, cleanCode);
    if (!res?.data?.access_token || !res?.data?.user) {
      throw new Error('Resposta de autenticação inválida. Tente novamente.');
    }
    authStore.saveSession(res.data.access_token, res.data.user, res.data.refresh_token);
    router.replace('/materiais');
  } catch (err: any) {
    error.value = err?.message || 'Código inválido ou expirado.';
  } finally {
    loading.value = false;
  }
}

async function handleGoogleCredential(response: { credential?: string }) {
  if (!response?.credential) return;
  clearMessages();
  loading.value = true;
  try {
    const res = await loginWithGoogle(response.credential, true);
    await handleAuthResult(res?.data, 'Falha ao autenticar com o Google.');
  } catch (err: any) {
    error.value = err?.message || 'Não foi possível entrar com Google. Tente novamente.';
  } finally {
    loading.value = false;
  }
}

function handleGoogleLoginRedirect() {
  clearMessages();
  const origin = typeof window !== 'undefined' ? window.location.origin : '';
  window.location.href = getGoogleLoginRedirectUrl(origin, true);
}

function handleOAuthReturnFromUrl(): boolean {
  if (typeof window === 'undefined') return false;
  const searchParams = new URLSearchParams(window.location.search);

  const token = (route.query.token as string | undefined) || searchParams.get('token') || undefined;
  const refreshToken =
    (route.query.refresh_token as string | undefined) || searchParams.get('refresh_token') || undefined;
  const userParam = (route.query.user as string | undefined) || searchParams.get('user') || undefined;

  if (token) {
    let userObj: any = null;
    if (userParam) {
      try {
        userObj = JSON.parse(userParam);
      } catch {
        try {
          userObj = JSON.parse(decodeURIComponent(userParam));
        } catch {
          userObj = null;
        }
      }
    }
    window.history.replaceState({}, '', '/login');
    authStore.saveSession(token, userObj || { username: 'student' }, refreshToken);
    authStore.refreshProfile();
    router.replace('/materiais');
    return true;
  }

  const challengeToken =
    (route.query.challenge_token as string | undefined) || searchParams.get('challenge_token') || undefined;
  if (challengeToken) {
    const preferredRaw =
      (route.query.preferred_channel as string | undefined) || searchParams.get('preferred_channel') || 'email';
    const hasEmailRaw =
      (route.query.has_email as string | undefined) || searchParams.get('has_email') || '1';
    const hasWhatsappRaw =
      (route.query.has_whatsapp as string | undefined) || searchParams.get('has_whatsapp') || '0';
    const maskedEmail =
      (route.query.masked_email as string | undefined) || searchParams.get('masked_email') || undefined;
    const maskedWhatsapp =
      (route.query.masked_whatsapp as string | undefined) || searchParams.get('masked_whatsapp') || undefined;

    window.history.replaceState({}, '', '/login');
    beginTwoFactorChallenge({
      requires_2fa: true,
      challenge_token: challengeToken,
      preferred_channel: preferredRaw === 'whatsapp' ? 'whatsapp' : 'email',
      has_email: hasEmailRaw !== '0',
      has_whatsapp: hasWhatsappRaw === '1',
      masked_email: maskedEmail,
      masked_whatsapp: maskedWhatsapp,
    });
    return true;
  }

  return false;
}

onMounted(() => {
  if (handleOAuthReturnFromUrl()) {
    return;
  }

  if (authStore.user) {
    router.replace('/materiais');
    return;
  }

  if (route.query.credential) {
    handleGoogleCredential({ credential: String(route.query.credential) });
  }
});

onUnmounted(() => {
  if (cooldownTimer) clearInterval(cooldownTimer);
});

watch(activeTab, () => {
  if (activeTab.value !== '2fa') {
    clearMessages();
  }
});

async function handleLogin() {
  clearMessages();
  if (!identifier.value.trim() || !password.value) {
    error.value = 'Preencha seu usuário/e-mail e sua senha.';
    return;
  }

  loading.value = true;
  try {
    const res = await loginWithCredentials(identifier.value.trim(), password.value);
    await handleAuthResult(res?.data, 'Credenciais inválidas');
  } catch (err: any) {
    error.value = err?.message || 'Falha ao entrar. Verifique seu login e senha.';
  } finally {
    loading.value = false;
  }
}

async function handleRegister() {
  clearMessages();

  if (!registerName.value || !registerEmail.value || !registerUsername.value || !registerPassword.value) {
    error.value = 'Preencha todos os campos para criar sua conta.';
    return;
  }

  if (registerPassword.value.length < 6) {
    error.value = 'A senha precisa ter pelo menos 6 caracteres.';
    return;
  }

  loading.value = true;
  try {
    await registerUser({
      name: registerName.value,
      email: registerEmail.value,
      username: registerUsername.value,
      password: registerPassword.value,
      level: 'A1',
      is_hub_only: true,
    });

    success.value = 'Conta criada com sucesso! Agora você já pode entrar no hub.';
    activeTab.value = 'login';
    identifier.value = registerEmail.value;
    password.value = registerPassword.value;
  } catch (err: any) {
    error.value = err?.message || 'Falha ao cadastrar. Tente novamente.';
  } finally {
    loading.value = false;
  }
}
</script>

<template>
  <div class="flex min-h-screen flex-col items-center justify-center p-4 bg-bg">
    <div class="w-full max-w-md">
      <!-- Botão Voltar -->
      <router-link
        to="/materiais"
        class="mb-6 inline-flex items-center gap-2 text-xs font-semibold text-muted hover:text-ink transition"
      >
        <ArrowLeft :size="16" />
        Voltar à galeria
      </router-link>

      <!-- Card Principal -->
      <div class="card-surface p-6 sm:p-8 shadow-card">
        <!-- Logo e Marca -->
        <div class="mb-6 flex flex-col items-center text-center">
          <BrandMark variant="hero" subtitle="Materials Hub" class="mb-2" />
          <p class="text-xs text-muted">
            {{
              activeTab === '2fa'
                ? 'Confirme o código de verificação em 2 etapas'
                : 'Acesse seus materiais de inglês exclusivos'
            }}
          </p>
        </div>

        <!-- Abas: Entrar / Criar conta -->
        <div
          v-if="activeTab !== '2fa'"
          class="mb-6 flex rounded-xl border border-line bg-bgSecondary p-1"
        >
          <button
            type="button"
            :class="[
              'flex-1 rounded-lg py-2 text-xs font-bold transition-all',
              activeTab === 'login' ? 'bg-surface text-ink shadow-sm' : 'text-muted hover:text-ink',
            ]"
            @click="activeTab = 'login'"
          >
            Entrar
          </button>
          <button
            type="button"
            :class="[
              'flex-1 rounded-lg py-2 text-xs font-bold transition-all',
              activeTab === 'register' ? 'bg-surface text-ink shadow-sm' : 'text-muted hover:text-ink',
            ]"
            @click="activeTab = 'register'"
          >
            Criar conta
          </button>
        </div>

        <!-- Mensagens de Feedback -->
        <div
          v-if="error"
          class="mb-4 rounded-xl border border-danger/30 bg-danger/10 px-4 py-2.5 text-xs text-danger animate-fade-in"
        >
          {{ error }}
        </div>

        <div
          v-if="success"
          class="mb-4 rounded-xl border border-success/30 bg-success/10 px-4 py-2.5 text-xs text-success animate-fade-in"
        >
          {{ success }}
        </div>

        <!-- Fluxo 2FA -->
        <div v-if="activeTab === '2fa'" class="space-y-4">
          <div class="flex items-center gap-2 rounded-xl border border-line bg-bgSecondary px-3.5 py-3 text-xs text-muted">
            <ShieldCheck :size="18" class="shrink-0 text-primary" />
            <span>
              Verificação em duas etapas ativa.
              <strong v-if="twoFactorDest" class="text-ink">Destino: {{ twoFactorDest }}</strong>
            </span>
          </div>

          <!-- Seletor de canal (quando ambos disponíveis) -->
          <div
            v-if="twoFactorChallenge?.has_email && twoFactorChallenge?.has_whatsapp"
            class="grid grid-cols-2 gap-2"
          >
            <button
              type="button"
              :disabled="loading || (twoFactorCooldown > 0 && twoFactorChannel === 'email')"
              :class="[
                'flex items-center justify-center gap-1.5 rounded-xl border px-3 py-2 text-xs font-semibold transition',
                twoFactorChannel === 'email'
                  ? 'border-primary bg-primary/10 text-ink'
                  : 'border-line bg-surface text-muted hover:text-ink',
              ]"
              @click="handleSend2faCode('email')"
            >
              <Mail :size="14" />
              E-mail
            </button>
            <button
              type="button"
              :disabled="loading || (twoFactorCooldown > 0 && twoFactorChannel === 'whatsapp')"
              :class="[
                'flex items-center justify-center gap-1.5 rounded-xl border px-3 py-2 text-xs font-semibold transition',
                twoFactorChannel === 'whatsapp'
                  ? 'border-primary bg-primary/10 text-ink'
                  : 'border-line bg-surface text-muted hover:text-ink',
              ]"
              @click="handleSend2faCode('whatsapp')"
            >
              <MessageCircle :size="14" />
              WhatsApp
            </button>
          </div>

          <form @submit.prevent="handleVerify2faCode" class="space-y-4">
            <div>
              <label class="mb-1 block text-xs font-semibold text-muted">Código de 6 dígitos</label>
              <input
                v-model="twoFactorCode"
                type="text"
                inputmode="numeric"
                autocomplete="one-time-code"
                maxlength="6"
                required
                placeholder="000000"
                class="input-hub w-full text-center font-mono text-base tracking-[0.4em]"
              />
            </div>

            <button
              type="submit"
              :disabled="loading || twoFactorCode.replace(/\D/g, '').length !== 6"
              class="btn-primary flex w-full items-center justify-center gap-2 py-3 text-xs"
            >
              <Loader2 v-if="loading" :size="16" class="animate-spin" />
              {{ loading ? 'Verificando...' : 'Confirmar código' }}
            </button>
          </form>

          <div class="flex items-center justify-between pt-1 text-xs">
            <button
              type="button"
              :disabled="loading || twoFactorCooldown > 0"
              class="font-semibold text-primary hover:underline disabled:opacity-50 disabled:no-underline"
              @click="handleSend2faCode(twoFactorChannel)"
            >
              {{
                twoFactorCooldown > 0
                  ? `Reenviar em ${twoFactorCooldown}s`
                  : 'Reenviar código'
              }}
            </button>
            <button
              type="button"
              class="font-semibold text-muted hover:text-ink"
              @click="resetTwoFactor"
            >
              Voltar ao login
            </button>
          </div>
        </div>

        <!-- Login e Cadastro -->
        <template v-else>
          <!-- Botão Google OAuth (Redirect seguro, sem bloqueio de pop-up) -->
          <div class="mb-5">
            <button
              type="button"
              :disabled="loading"
              class="flex w-full items-center justify-center gap-3 rounded-xl border border-line bg-surface px-4 py-2.5 text-xs font-semibold text-ink shadow-sm transition hover:bg-bgSecondary disabled:opacity-60"
              @click="handleGoogleLoginRedirect"
            >
              <svg class="h-4 w-4 shrink-0" viewBox="0 0 24 24" aria-hidden="true">
                <path
                  fill="#4285F4"
                  d="M22.56 12.25c0-.78-.07-1.53-.2-2.25H12v4.26h5.92c-.26 1.37-1.04 2.53-2.21 3.31v2.77h3.57c2.08-1.92 3.28-4.74 3.28-8.09z"
                />
                <path
                  fill="#34A853"
                  d="M12 23c2.97 0 5.46-.98 7.28-2.66l-3.57-2.77c-.98.66-2.23 1.06-3.71 1.06-2.86 0-5.29-1.93-6.16-4.53H2.18v2.84C3.99 20.53 7.7 23 12 23z"
                />
                <path
                  fill="#FBBC05"
                  d="M5.84 14.09c-.22-.66-.35-1.36-.35-2.09s.13-1.43.35-2.09V7.07H2.18C1.43 8.55 1 10.22 1 12s.43 3.45 1.18 4.93l3.66-2.84z"
                />
                <path
                  fill="#EA4335"
                  d="M12 5.38c1.62 0 3.06.56 4.21 1.64l3.15-3.15C17.45 2.09 14.97 1 12 1 7.7 1 3.99 3.47 2.18 7.07l3.66 2.84c.87-2.6 3.3-4.53 6.16-4.53z"
                />
              </svg>
              <span>Continuar com o Google</span>
            </button>
          </div>

          <!-- Separador 'ou' -->
          <div class="mb-5 flex items-center gap-3">
            <span class="h-px flex-1 bg-border" />
            <span class="text-[10px] font-bold uppercase tracking-wider text-subtle">
              ou com credenciais
            </span>
            <span class="h-px flex-1 bg-border" />
          </div>

          <!-- Formulário: Login -->
          <form v-if="activeTab === 'login'" @submit.prevent="handleLogin" class="space-y-4">
            <div>
              <label class="mb-1 block text-xs font-semibold text-muted">Usuário ou E-mail</label>
              <input
                v-model="identifier"
                type="text"
                required
                placeholder="seu_usuario ou email@exemplo.com"
                class="input-hub w-full pl-3 text-xs"
              />
            </div>

            <div>
              <label class="mb-1 block text-xs font-semibold text-muted">Senha</label>
              <div class="relative">
                <input
                  v-model="password"
                  :type="showPassword ? 'text' : 'password'"
                  required
                  placeholder="Sua senha"
                  class="input-hub w-full pl-3 pr-10 text-xs"
                />
                <button
                  type="button"
                  class="absolute right-3 top-1/2 -translate-y-1/2 text-subtle hover:text-ink"
                  @click="showPassword = !showPassword"
                >
                  <EyeOff v-if="showPassword" :size="16" />
                  <Eye v-else :size="16" />
                </button>
              </div>
            </div>

            <button
              type="submit"
              :disabled="loading"
              class="btn-primary mt-2 flex w-full items-center justify-center gap-2 py-3 text-xs"
            >
              <Loader2 v-if="loading" :size="16" class="animate-spin" />
              {{ loading ? 'Entrando...' : 'Entrar' }}
            </button>
          </form>

          <!-- Formulário: Cadastro (Sem nível de inglês) -->
          <form v-else @submit.prevent="handleRegister" class="space-y-4">
            <div>
              <label class="mb-1 block text-xs font-semibold text-muted">Nome Completo</label>
              <input
                v-model="registerName"
                type="text"
                required
                placeholder="Seu nome completo"
                class="input-hub w-full pl-3 text-xs"
              />
            </div>

            <div>
              <label class="mb-1 block text-xs font-semibold text-muted">E-mail</label>
              <input
                v-model="registerEmail"
                type="email"
                required
                placeholder="seu.email@exemplo.com"
                class="input-hub w-full pl-3 text-xs"
              />
            </div>

            <div>
              <label class="mb-1 block text-xs font-semibold text-muted">Nome de Usuário</label>
              <input
                v-model="registerUsername"
                type="text"
                required
                placeholder="usuario (letras e números)"
                class="input-hub w-full pl-3 text-xs"
              />
            </div>

            <div>
              <label class="mb-1 block text-xs font-semibold text-muted">Senha</label>
              <div class="relative">
                <input
                  v-model="registerPassword"
                  :type="showRegisterPassword ? 'text' : 'password'"
                  required
                  placeholder="Mínimo 6 caracteres"
                  class="input-hub w-full pl-3 pr-10 text-xs"
                />
                <button
                  type="button"
                  class="absolute right-3 top-1/2 -translate-y-1/2 text-subtle hover:text-ink"
                  @click="showRegisterPassword = !showRegisterPassword"
                >
                  <EyeOff v-if="showRegisterPassword" :size="16" />
                  <Eye v-else :size="16" />
                </button>
              </div>
            </div>

            <button
              type="submit"
              :disabled="loading"
              class="btn-primary mt-2 flex w-full items-center justify-center gap-2 py-3 text-xs"
            >
              <Loader2 v-if="loading" :size="16" class="animate-spin" />
              {{ loading ? 'Criando conta...' : 'Cadastrar' }}
            </button>
          </form>
        </template>
      </div>
    </div>
  </div>
</template>
