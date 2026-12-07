<script setup lang="ts">
import { ref, computed, watch, onMounted } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { ArrowLeft, CheckCircle2, KeyRound, ShieldAlert } from 'lucide-vue-next';
import { resetPasswordWithToken } from '@/api/auth';
import { useAuth } from '@/composables/useAuth';
import Button from '@/components/ui/Button.vue';
import Input from '@/components/ui/Input.vue';

const route = useRoute();
const router = useRouter();
const { setSession } = useAuth();

function extractResetToken(): string {
  const queryToken = route.query.token;
  if (typeof queryToken === 'string' && queryToken.trim()) {
    return queryToken.trim();
  }
  if (Array.isArray(queryToken) && typeof queryToken[0] === 'string' && queryToken[0].trim()) {
    return queryToken[0].trim();
  }
  if (typeof window !== 'undefined' && window.location.search) {
    try {
      const urlToken = new URLSearchParams(window.location.search).get('token');
      if (urlToken && urlToken.trim()) return urlToken.trim();
    } catch {}
  }
  return '';
}

const token = ref<string>(extractResetToken());
const newPassword = ref('');
const confirmPassword = ref('');
const error = ref('');
const success = ref('');
const loading = ref(false);

const passwordTooShort = computed(
  () => newPassword.value.length > 0 && newPassword.value.length < 6
);
const passwordsMismatch = computed(
  () => confirmPassword.value.length > 0 && newPassword.value !== confirmPassword.value
);
const canSubmit = computed(
  () =>
    Boolean(token.value) &&
    newPassword.value.length >= 6 &&
    newPassword.value === confirmPassword.value &&
    !loading.value
);

watch(
  () => route.query.token,
  () => {
    const resolved = extractResetToken();
    if (resolved) {
      token.value = resolved;
      if (error.value.includes('Link de redefinição')) {
        error.value = '';
      }
    }
  }
);

onMounted(() => {
  const resolved = extractResetToken();
  if (resolved) {
    token.value = resolved;
  } else {
    error.value = 'Link de redefinição inválido ou expirado. Solicite um novo link na tela de login.';
  }
});

async function handleSubmit() {
  error.value = '';
  success.value = '';

  if (!token.value) {
    error.value = 'Link de redefinição inválido ou ausente. Solicite um novo link.';
    return;
  }
  if (!newPassword.value || !confirmPassword.value) {
    error.value = 'Preencha a nova senha e a confirmação.';
    return;
  }
  if (newPassword.value.length < 6) {
    error.value = 'A nova senha deve ter pelo menos 6 caracteres.';
    return;
  }
  if (newPassword.value !== confirmPassword.value) {
    error.value = 'As senhas digitadas não conferem.';
    return;
  }

  loading.value = true;
  try {
    const res = await resetPasswordWithToken(token.value, newPassword.value);

    if (typeof window !== 'undefined') {
      window.history.replaceState({}, '', '/reset-password');
    }

    if (res?.access_token) {
      success.value = 'Senha redefinida com sucesso! Entrando na sua conta...';
      setSession(
        res.access_token,
        (res.user || { username: 'student' }) as any,
        res.refresh_token
      );
      if ((res.user as any)?.is_hub_only) {
        window.location.href = import.meta.env.VITE_HUB_SITE_URL || 'http://localhost:3001/materiais';
      } else {
        await router.replace('/chat');
      }
      return;
    }

    success.value = 'Senha redefinida com sucesso! Redirecionando para o login...';
    setTimeout(() => {
      router.replace('/login');
    }, 1200);
  } catch (err: any) {
    error.value =
      err?.data?.detail ||
      err?.message ||
      'Não foi possível redefinir a senha. O link pode ter expirado.';
  } finally {
    loading.value = false;
  }
}
</script>

<template>
  <main class="min-h-screen w-full flex flex-col items-center justify-center bg-bg relative overflow-y-auto py-8 px-4 sm:px-6">
    <div
      class="fixed -top-[20%] -left-[10%] w-[65%] h-[65%] pointer-events-none -z-10"
      style="background: radial-gradient(ellipse, hsla(258, 80%, 50%, 0.14) 0%, transparent 70%);"
    ></div>

    <div class="relative z-10 w-full max-w-[28.125rem] flex flex-col items-center my-auto tati-page-enter">
      <!-- Logo / Header -->
      <div class="text-center mb-6 w-full">
        <div class="relative inline-flex items-center justify-center mb-3 tati-logo-entrance">
          <div class="absolute -inset-2 rounded-full bg-primary/20 blur-md" aria-hidden="true" />
          <img
            src="/images/tati_logo.jpg"
            alt="Taty's Hub"
            class="relative w-18 h-18 rounded-full object-cover object-top border-[3px] border-primary/40 shadow-glow"
            @error="(e: any) => { e.currentTarget.style.display = 'none'; }"
          />
        </div>
        <h1 class="font-display text-2xl font-extrabold text-text tracking-tight mb-1">
          Taty's Hub
        </h1>
        <p class="text-[0.83rem] text-text-muted max-w-[18rem] leading-relaxed mx-auto">
          Crie uma nova senha segura para acessar sua conta.
        </p>
      </div>

      <!-- Card -->
      <div class="w-full bg-surface rounded-[24px] border border-border shadow-lg p-6 sm:p-7.5 space-y-5">
        <div class="flex items-start gap-3">
          <div
            class="w-10 h-10 rounded-xl flex items-center justify-center shrink-0"
            :class="token ? 'bg-primary/15 text-primary' : 'bg-danger/15 text-danger'"
          >
            <KeyRound v-if="token" class="w-5 h-5" />
            <ShieldAlert v-else class="w-5 h-5" />
          </div>
          <div>
            <h2 class="font-display text-lg font-extrabold tracking-tight text-text">
              Redefinir Senha
            </h2>
            <p class="text-xs text-text-muted mt-0.5 leading-relaxed">
              {{
                token
                  ? 'Digite sua nova senha abaixo e repita para confirmar. Você entrará automaticamente após salvar.'
                  : 'Este link de redefinição é inválido ou expirou.'
              }}
            </p>
          </div>
        </div>

        <!-- Notices -->
        <div
          v-if="error"
          class="p-3.5 rounded-xl bg-danger/10 border border-danger/30 text-danger text-xs font-semibold leading-relaxed"
        >
          {{ error }}
        </div>
        <div
          v-if="success"
          class="p-3.5 rounded-xl bg-success/10 border border-success/30 text-success text-xs font-semibold flex items-center gap-2 leading-relaxed"
        >
          <CheckCircle2 class="w-4 h-4 shrink-0" />
          <span>{{ success }}</span>
        </div>

        <!-- Missing token state -->
        <div v-if="!token" class="space-y-3 pt-1">
          <Button full-width @click="router.replace('/login')">
            Ir para o Login
          </Button>
        </div>

        <!-- Reset password form -->
        <form v-else @submit.prevent="handleSubmit" class="space-y-4">
          <Input
            id="reset-new-password"
            v-model="newPassword"
            label="Nova senha"
            type="password"
            placeholder="Mínimo de 6 caracteres"
            auto-complete="new-password"
            :error="passwordTooShort ? 'A senha deve ter pelo menos 6 caracteres.' : ''"
            :disabled="loading"
          />

          <Input
            id="reset-confirm-password"
            v-model="confirmPassword"
            label="Repetir nova senha"
            type="password"
            placeholder="Digite a nova senha novamente"
            auto-complete="new-password"
            :error="passwordsMismatch ? 'As senhas não conferem.' : ''"
            :disabled="loading"
          />

          <Button type="submit" full-width :loading="loading" :disabled="!canSubmit">
            Salvar nova senha e entrar
          </Button>

          <div class="text-center pt-1">
            <button
              type="button"
              @click="router.replace('/login')"
              class="inline-flex items-center justify-center gap-1.5 text-xs font-semibold text-text-muted hover:text-primary transition-colors cursor-pointer"
            >
              <ArrowLeft class="w-3.5 h-3.5" />
              <span>Voltar para o login</span>
            </button>
          </div>
        </form>
      </div>
    </div>
  </main>
</template>
