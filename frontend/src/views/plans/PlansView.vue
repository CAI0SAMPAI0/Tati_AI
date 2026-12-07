<script setup lang="ts">
import { ref, computed, onMounted, onUnmounted } from 'vue';
import { RouterLink } from 'vue-router';
import {
  Crown,
  Check,
  Sparkles,
  CalendarClock,
  FlaskConical,
  ShieldCheck,
  QrCode,
  CreditCard,
  Loader2,
  Copy,
  ExternalLink,
  X,
  BookOpen,
  ArrowRight,
  Lock,
  CheckCircle2,
  CalendarDays,
  RotateCcw,
  AlertTriangle,
  Ban,
  RefreshCw,
} from 'lucide-vue-next';
import { apiGet, apiPost, apiPatch } from '@/api/client';
import { useAuth } from '@/composables/useAuth';
import { useToast } from '@/composables/useToast';
import { formatPrice } from '@/types/catalog';
import { canAccessDashboard } from '@/utils';
import { peekActivityCache, setActivityCache } from '@/utils/activityCache';

const props = withDefaults(
  defineProps<{
    embedded?: boolean;
  }>(),
  {
    embedded: false,
  }
);

interface PlanApiItem {
  id: string;
  name: string;
  price: number;
  period?: string;
  popular?: boolean;
  available?: boolean;
  available_from?: string;
  sandbox_mode?: boolean;
  sandbox_configured?: boolean;
  notice?: string | null;
  features: string[];
}

interface PaymentConfigResponse {
  billing_active: boolean;
  billing_start_date: string;
  sandbox_mode: boolean;
  sandbox_configured: boolean;
  public_key?: string;
}

interface UserPaymentStatus {
  status: string;
  is_premium: boolean;
  is_special_access?: boolean;
  role?: string;
  plan_type?: string | null;
  auto_renew?: boolean;
  preferred_due_day?: number;
  next_renewal_date?: string | null;
  valid_until?: string | null;
  purchased_at?: string | null;
  cancelled_at?: string | null;
  refund_eligible?: boolean;
  refund_deadline?: string | null;
  refund_days_remaining?: number;
  refunded_at?: string | null;
  sandbox?: boolean;
}

interface SubscribeResult {
  ok: boolean;
  method: 'pix' | 'preference';
  sandbox: boolean;
  payment_id?: string;
  qr_code?: string;
  qr_code_base64?: string;
  ticket_url?: string;
  amount?: number;
  status?: string;
  preference_id?: string;
  init_point?: string;
  sandbox_init_point?: string;
}

const { user, updateUserData } = useAuth();
const toast = useToast();

const isLoading = ref(true);
const plans = ref<PlanApiItem[]>([]);
const config = ref<PaymentConfigResponse>({
  billing_active: false,
  billing_start_date: '2027-03-01',
  sandbox_mode: false,
  sandbox_configured: false,
});
const userStatus = ref<UserPaymentStatus | null>(null);

const selectedPlan = ref<PlanApiItem | null>(null);
const isCheckoutOpen = ref(false);
const paymentMethod = ref<'pix' | 'preference'>('pix');
const useSandboxCheckout = ref(false);
const preferredDueDay = ref<number>(5);
const savedRenewalDay = ref<number>(5);
const isProfileDayPickerOpen = ref(false);
const isModalDayPickerOpen = ref(false);
const checkoutCpf = ref<string>(
  String((user.value as any)?.cpf || (user.value as any)?.profile?.cpf || '')
);
const isSubmitting = ref(false);
const isSavingRenewalDay = ref(false);
const isCancelModalOpen = ref(false);
const isProcessingCancel = ref(false);
const cancelReason = ref('');

const pixModal = ref<(SubscribeResult & { plan_id?: string }) | null>(null);
const checkoutLinkModal = ref<{
  url: string;
  planId: string;
  planName: string;
  sandbox: boolean;
  popupBlocked: boolean;
} | null>(null);
const pixPaymentStatus = ref<string>('pending');
const isPollingPix = ref(false);
const isCheckingPix = ref(false);
const isSimulatingApproval = ref(false);
let pixPollTimer: ReturnType<typeof setInterval> | null = null;

const CACHE_PLANS_KEY = 'payments:plans_v1';
const CACHE_CFG_KEY = 'payments:config_v1';
const CACHE_STATUS_TTL_MS = 5 * 60 * 1000;

const DEFAULT_FALLBACK_PLANS: PlanApiItem[] = [
  {
    id: 'monthly',
    name: 'Plano Mensal',
    price: 49.9,
    period: 'mês',
    available: false,
    features: [
      'Acesso Ilimitado à Teacher Tati',
      'Simulações CEFR',
      'Flashcards com SRS',
      'Podcasts Interativos',
      'Suporte WhatsApp',
    ],
  },
  {
    id: 'quarterly',
    name: 'Plano Trimestral',
    price: 129.9,
    period: '3 meses',
    popular: true,
    available: false,
    features: [
      'Tudo do plano mensal',
      'Desconto de 15%',
      'Relatórios de Evolução em PDF',
      'Grupo VIP com Professora Tatiana',
    ],
  },
  {
    id: 'annual',
    name: 'Plano Anual',
    price: 399.9,
    period: 'ano',
    available: false,
    features: [
      'Tudo do plano trimestral',
      'Melhor Custo-Benefício (Economize 35%)',
      'Acesso a todos os materiais do Hub',
    ],
  },
];

// Travas síncronas contra clique duplo antes mesmo da re-renderização Vue
let actionMutex = false;
const checkoutIdempotencyKey = ref<string>('');
const cancelIdempotencyKey = ref<string>('');
const renewalIdempotencyKey = ref<string>('');

function newIdempotencyKey(prefix: string): string {
  const rand =
    typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
      ? crypto.randomUUID()
      : `${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
  return `${prefix}-${rand}`;
}

const isStaffUser = computed(() => canAccessDashboard(user.value));
const canPurchaseLive = computed(() => config.value.billing_active);
const canTestSandbox = computed(() => config.value.sandbox_mode || isStaffUser.value);
const hasActiveRecurringPlan = computed(() => userStatus.value?.status === 'active' && Boolean(userStatus.value?.auto_renew));
const hasManageableSubscription = computed(
  () => userStatus.value?.status === 'active' || userStatus.value?.status === 'cancelled'
);

const displayPlans = computed(() => {
  const filtered = plans.value.filter((p) => p.id !== 'full');
  return filtered.length > 0 ? filtered : plans.value;
});

function formatBrDate(isoDate?: string | null): string {
  if (!isoDate) return '01/03/2027';
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(isoDate.trim());
  if (match) return `${match[3]}/${match[2]}/${match[1]}`;
  const d = new Date(isoDate);
  if (!Number.isNaN(d.getTime())) {
    return d.toLocaleDateString('pt-BR');
  }
  return isoDate;
}

function getPlanLabel(planId?: string | null): string {
  const map: Record<string, string> = {
    monthly: 'Plano Mensal',
    quarterly: 'Plano Trimestral',
    annual: 'Plano Anual',
    full: 'Plano Ilimitado',
  };
  return map[String(planId || '').toLowerCase()] || (planId || 'Assinatura');
}

function getMonthlyEquivalent(plan: PlanApiItem): string | null {
  if (plan.id === 'quarterly') return formatPrice(plan.price / 3);
  if (plan.id === 'annual') return formatPrice(plan.price / 12);
  return null;
}

function getSavingsBadge(plan: PlanApiItem): string | null {
  if (plan.id === 'quarterly') return 'Mais Popular · Economize 13%';
  if (plan.id === 'annual') return 'Melhor Valor · Economize 33%';
  return null;
}

function isPlanClickable(plan: PlanApiItem): boolean {
  if (hasActiveRecurringPlan.value) return false;
  return Boolean(plan.available || canPurchaseLive.value || canTestSandbox.value);
}

async function loadPlansData() {
  const userKey = String(user.value?.username || 'anon').toLowerCase();
  const statusCacheKey = `payments:status:${userKey}`;
  const cachedPlans = peekActivityCache<PlanApiItem[]>(CACHE_PLANS_KEY);
  const cachedCfg = peekActivityCache<PaymentConfigResponse>(CACHE_CFG_KEY);
  const cachedStatus = peekActivityCache<UserPaymentStatus>(statusCacheKey);

  // Render imediato sem travar em skeleton enquanto sincroniza com o servidor
  plans.value = cachedPlans && cachedPlans.length > 0 ? cachedPlans : DEFAULT_FALLBACK_PLANS;
  if (cachedCfg) {
    config.value = cachedCfg;
    useSandboxCheckout.value = Boolean(cachedCfg.sandbox_mode || (!cachedCfg.billing_active && isStaffUser.value));
  }
  if (cachedStatus) {
    userStatus.value = cachedStatus;
    if (cachedStatus.preferred_due_day) {
      preferredDueDay.value = cachedStatus.preferred_due_day;
      savedRenewalDay.value = cachedStatus.preferred_due_day;
    }
  }
  isLoading.value = false;

  const plansReq = apiGet<PlanApiItem[]>('/payments/plans')
    .then((res) => {
      if (Array.isArray(res) && res.length > 0) {
        plans.value = res;
        setActivityCache(CACHE_PLANS_KEY, res, CACHE_STATUS_TTL_MS);
      }
    })
    .catch(() => {});

  const cfgReq = apiGet<PaymentConfigResponse>('/payments/config')
    .then((cfgRes) => {
      if (cfgRes) {
        config.value = cfgRes;
        useSandboxCheckout.value = Boolean(cfgRes.sandbox_mode || (!cfgRes.billing_active && isStaffUser.value));
        setActivityCache(CACHE_CFG_KEY, cfgRes, CACHE_STATUS_TTL_MS);
      }
    })
    .catch(() => {});

  const statusReq = apiGet<UserPaymentStatus>('/payments/status')
    .then((statusRes) => {
      if (statusRes) {
        userStatus.value = statusRes;
        setActivityCache(statusCacheKey, statusRes, CACHE_STATUS_TTL_MS);
        if (statusRes.preferred_due_day) {
          preferredDueDay.value = statusRes.preferred_due_day;
          savedRenewalDay.value = statusRes.preferred_due_day;
        }
      }
    })
    .catch(() => {});

  await Promise.all([plansReq, cfgReq, statusReq]);
}

function openPlanModal(plan: PlanApiItem) {
  if (actionMutex || isSubmitting.value) return;
  if (hasActiveRecurringPlan.value) {
    toast.info('Você já possui uma assinatura ativa. Gerencie ou cancele abaixo antes de assinar outro plano.');
    return;
  }
  if (!isPlanClickable(plan)) {
    toast.info(`As assinaturas estarão disponíveis a partir de ${formatBrDate(config.value.billing_start_date)}.`);
    return;
  }
  selectedPlan.value = plan;
  useSandboxCheckout.value = Boolean(config.value.sandbox_mode || (!canPurchaseLive.value && isStaffUser.value));
  checkoutIdempotencyKey.value = newIdempotencyKey(`sub-${plan.id}`);
  isModalDayPickerOpen.value = false;
  isCheckoutOpen.value = true;
}

function stopPixPolling() {
  if (pixPollTimer) {
    clearInterval(pixPollTimer);
    pixPollTimer = null;
  }
  isPollingPix.value = false;
}

function startPixPolling(paymentId: string, sandbox: boolean) {
  stopPixPolling();
  isPollingPix.value = true;
  pixPollTimer = setInterval(() => {
    checkPixStatusOnce(paymentId, sandbox, true);
  }, 5000);
}

async function checkPixStatusOnce(paymentId: string, sandbox: boolean, silent = false) {
  if (!paymentId) return;
  if (!silent) isCheckingPix.value = true;
  try {
    const res = await apiGet<{ status: string; is_approved: boolean }>(
      `/payments/status/${encodeURIComponent(paymentId)}?sandbox=${sandbox ? 'true' : 'false'}`
    );
    if (res?.status) {
      pixPaymentStatus.value = res.status;
    }
    if (res?.is_approved) {
      stopPixPolling();
      pixModal.value = null;
      toast.success('Pagamento confirmado! Assinatura ativada.');
      await loadPlansData();
      updateUserData({ is_premium_active: true } as any);
    } else if (!silent) {
      toast.info(`Status no Mercado Pago: ${res?.status || 'pending'}. Aguardando confirmação.`);
    }
  } catch (err: any) {
    if (!silent) {
      toast.error(err?.data?.detail || 'Não foi possível consultar o status agora.');
    }
  } finally {
    if (!silent) isCheckingPix.value = false;
  }
}

async function handleSimulateSandboxApproval(planId?: string, paymentId?: string) {
  if (actionMutex || isSimulatingApproval.value) return;
  actionMutex = true;
  isSimulatingApproval.value = true;
  try {
    const res = await apiPost<UserPaymentStatus & { message?: string }>(
      '/payments/sandbox/simulate-approve',
      {
        plan_id: planId || pixModal.value?.plan_id || selectedPlan.value?.id || 'monthly',
        payment_id: paymentId || pixModal.value?.payment_id || undefined,
        preferred_due_day: preferredDueDay.value,
      }
    );
    stopPixPolling();
    pixModal.value = null;
    checkoutLinkModal.value = null;
    isCheckoutOpen.value = false;
    userStatus.value = { ...userStatus.value, ...res };
    updateUserData({ is_premium_active: true } as any);
    await loadPlansData();
    toast.success(res?.message || 'Pagamento Sandbox simulado e assinatura ativada!');
  } catch (err: any) {
    toast.error(err?.data?.detail || err?.message || 'Erro ao simular pagamento Sandbox.');
  } finally {
    isSimulatingApproval.value = false;
    actionMutex = false;
  }
}

async function handleCheckoutSubmit() {
  if (!selectedPlan.value) return;
  if (actionMutex || isSubmitting.value) return;

  if (useSandboxCheckout.value && !config.value.sandbox_configured) {
    toast.info(
      'As chaves Sandbox (MP_ACCESS_TOKEN_SANDBOX) ainda não foram adicionadas ao servidor. As credenciais reais permanecem protegidas.'
    );
    return;
  }

  actionMutex = true;
  isSubmitting.value = true;
  const idem = checkoutIdempotencyKey.value || newIdempotencyKey('sub');
  try {
    const cleanCpf = checkoutCpf.value.replace(/\D/g, '');
    const res = await apiPost<SubscribeResult>('/payments/subscribe', {
      plan_id: selectedPlan.value.id,
      payment_method: paymentMethod.value,
      sandbox: useSandboxCheckout.value,
      preferred_due_day: preferredDueDay.value,
      idempotency_key: idem,
      ...(cleanCpf.length === 11 || cleanCpf.length === 14 ? { cpf: cleanCpf } : {}),
    });

    const activePlanId = selectedPlan.value.id;
    isCheckoutOpen.value = false;
    checkoutIdempotencyKey.value = '';
    savedRenewalDay.value = preferredDueDay.value;

    if (res.method === 'pix') {
      pixModal.value = { ...res, plan_id: activePlanId };
      pixPaymentStatus.value = res.status || 'pending';
      if (res.payment_id) {
        startPixPolling(res.payment_id, res.sandbox);
      }
      toast.success(res.sandbox ? 'PIX Sandbox gerado!' : 'PIX gerado com sucesso!');
      return;
    }

    const checkoutUrl = res.sandbox ? res.sandbox_init_point || res.init_point : res.init_point;
    if (checkoutUrl) {
      const popup = window.open(checkoutUrl, '_blank', 'noopener,noreferrer');
      checkoutLinkModal.value = {
        url: checkoutUrl,
        planId: activePlanId,
        planName: selectedPlan.value?.name || 'Assinatura Teacher Tati AI',
        sandbox: Boolean(res.sandbox),
        popupBlocked: !popup,
      };
      if (popup) {
        toast.success(
          res.sandbox
            ? 'Checkout Sandbox do Mercado Pago aberto em nova aba.'
            : 'Checkout do Mercado Pago aberto em nova aba.'
        );
      } else {
        toast.info('Clique no botão "Ir para o Mercado Pago" na janela exibida para continuar.');
      }
    } else {
      toast.error('O Mercado Pago não retornou uma URL de checkout.');
    }
  } catch (err: any) {
    const detail = err?.data?.detail || err?.message || 'Não foi possível iniciar o checkout.';
    toast.error(detail);
  } finally {
    isSubmitting.value = false;
    actionMutex = false;
  }
}

async function handleSaveRenewalDay() {
  if (actionMutex || isSavingRenewalDay.value) return;
  actionMutex = true;
  isSavingRenewalDay.value = true;
  const idem = renewalIdempotencyKey.value || newIdempotencyKey('due');
  renewalIdempotencyKey.value = idem;
  try {
    const res = await apiPatch<UserPaymentStatus & { message?: string }>(
      '/payments/subscription/renewal-day',
      {
        preferred_due_day: savedRenewalDay.value,
        idempotency_key: idem,
      }
    );
    userStatus.value = { ...userStatus.value, ...res };
    renewalIdempotencyKey.value = '';
    toast.success(res?.message || `Dia de renovação definido para todo dia ${savedRenewalDay.value}.`);
  } catch (err: any) {
    toast.error(err?.data?.detail || err?.message || 'Não foi possível atualizar a data de renovação.');
  } finally {
    isSavingRenewalDay.value = false;
    actionMutex = false;
  }
}

function openCancelModal() {
  if (actionMutex || isProcessingCancel.value) return;
  cancelIdempotencyKey.value = newIdempotencyKey('cancel');
  cancelReason.value = '';
  isCancelModalOpen.value = true;
}

async function handleCancelSubscription(requestRefund: boolean) {
  if (actionMutex || isProcessingCancel.value) return;
  actionMutex = true;
  isProcessingCancel.value = true;
  const idem = cancelIdempotencyKey.value || newIdempotencyKey(requestRefund ? 'refund' : 'cancel');
  try {
    const endpoint = requestRefund
      ? '/payments/subscription/refund'
      : '/payments/subscription/cancel';
    const res = await apiPost<UserPaymentStatus & { message?: string }>(endpoint, {
      request_refund: requestRefund,
      reason: cancelReason.value.trim() || undefined,
      idempotency_key: idem,
    });
    isCancelModalOpen.value = false;
    cancelIdempotencyKey.value = '';
    toast.success(
      res?.message ||
        (requestRefund
          ? 'Reembolso solicitado dentro do prazo de 7 dias!'
          : 'Renovação cancelada com sucesso.')
    );
    await loadPlansData();
    updateUserData({ is_premium_active: !requestRefund } as any);
  } catch (err: any) {
    toast.error(err?.data?.detail || err?.message || 'Erro ao processar solicitação.');
  } finally {
    isProcessingCancel.value = false;
    actionMutex = false;
  }
}

function copyPixCode() {
  if (pixModal.value?.qr_code) {
    navigator.clipboard.writeText(pixModal.value.qr_code);
    toast.success('Código PIX Copia e Cola copiado!');
  }
}

onMounted(() => {
  loadPlansData();
});

onUnmounted(() => {
  stopPixPolling();
});
</script>

<template>
  <div
    :class="[
      'w-full space-y-6 tati-page-enter',
      props.embedded ? '' : 'p-4 sm:p-6 md:p-10 max-w-6xl mx-auto',
    ]"
  >
    <!-- Top Intro Hero -->
    <section class="relative overflow-hidden rounded-3xl border border-border bg-surface p-6 sm:p-8 shadow-sm">
      <div
        class="pointer-events-none absolute -top-24 -right-24 w-72 h-72 rounded-full opacity-20 blur-3xl"
        style="background: radial-gradient(circle, var(--primary) 0%, transparent 70%);"
      />
      <div class="relative flex flex-col lg:flex-row lg:items-center justify-between gap-6">
        <div class="space-y-2.5 max-w-2xl">
          <div class="inline-flex items-center gap-2 px-3 py-1 rounded-full bg-primary/10 border border-primary/20 text-primary text-xs font-bold">
            <Crown class="w-3.5 h-3.5" />
            <span>Planos & Assinatura</span>
          </div>

          <h2 class="text-xl sm:text-3xl font-display font-extrabold tracking-tight text-text leading-tight">
            Gerencie seu plano, data de renovação e assinatura
          </h2>
          <p class="text-xs sm:text-sm text-text-muted leading-relaxed">
            Escolha a data de cobrança que funciona melhor para você. Garantia incondicional com reembolso integral em até 7 dias após a compra.
          </p>
        </div>

        <!-- Current Access Summary Pill -->
        <div class="shrink-0 rounded-2xl border border-border bg-bg-secondary/60 p-4 sm:p-5 min-w-[250px] space-y-2">
          <p class="text-[0.68rem] font-bold uppercase tracking-wider text-text-subtle">Seu acesso atual</p>
          <div class="flex items-center gap-2.5">
            <div
              class="w-9 h-9 rounded-xl flex items-center justify-center shrink-0"
              :class="
                userStatus?.status === 'refunded'
                  ? 'bg-danger/15 text-danger'
                  : userStatus?.is_premium || userStatus?.is_special_access
                  ? 'bg-emerald-500/15 text-emerald-500'
                  : 'bg-primary/10 text-primary'
              "
            >
              <CheckCircle2 v-if="userStatus?.is_premium || userStatus?.is_special_access" class="w-5 h-5" />
              <Sparkles v-else class="w-5 h-5" />
            </div>
            <div class="min-w-0">
              <p class="text-sm font-bold text-text truncate">
                {{
                  userStatus?.status === 'refunded'
                    ? 'Assinatura Reembolsada'
                    : userStatus?.status === 'cancelled'
                    ? `Cancelado · ${getPlanLabel(userStatus?.plan_type)}`
                    : userStatus?.is_special_access
                    ? 'Acesso Especial'
                    : userStatus?.is_premium
                    ? getPlanLabel(userStatus?.plan_type)
                    : 'Acesso Gratuito (Pré-lançamento)'
                }}
              </p>
              <p class="text-xs text-text-muted">
                {{
                  userStatus?.valid_until
                    ? `Válido até ${formatBrDate(userStatus.valid_until)}`
                    : 'Uso liberado na fase atual'
                }}
              </p>
            </div>
          </div>
        </div>
      </div>
    </section>

    <!-- Active/Cancelled Subscription Management + Renewal Day + 7-Day Refund -->
    <section
      v-if="!isLoading"
      class="rounded-3xl border border-border bg-surface p-5 sm:p-6 shadow-sm space-y-5"
    >
      <div class="flex flex-col md:flex-row md:items-center justify-between gap-4">
        <div class="flex items-start gap-3">
          <div class="w-10 h-10 rounded-xl bg-primary/10 text-primary flex items-center justify-center shrink-0">
            <CalendarDays class="w-5 h-5" />
          </div>
          <div>
            <h3 class="text-sm font-bold text-text">Data de Renovação & Garantia de 7 Dias</h3>
            <p class="text-xs text-text-muted mt-0.5">
              Escolha o dia do mês (1 a 28) para suas futuras renovações ou gerencie cancelamento e reembolso.
            </p>
          </div>
        </div>

        <div class="relative flex flex-wrap items-center gap-2.5">
          <button
            type="button"
            :disabled="isSavingRenewalDay"
            @click="isProfileDayPickerOpen = !isProfileDayPickerOpen"
            class="rounded-xl border border-border bg-bg-secondary px-3.5 py-2 text-xs font-bold text-text hover:border-primary/50 transition-all flex items-center gap-2 cursor-pointer"
          >
            <CalendarDays class="w-3.5 h-3.5 text-primary" />
            <span>Todo dia {{ savedRenewalDay }} do mês</span>
          </button>

          <button
            type="button"
            :disabled="isSavingRenewalDay"
            @click="handleSaveRenewalDay(); isProfileDayPickerOpen = false"
            class="px-4 py-2 rounded-xl bg-primary text-white text-xs font-bold hover:bg-primary-hover disabled:opacity-50 disabled:cursor-not-allowed transition-all flex items-center gap-1.5 cursor-pointer"
          >
            <Loader2 v-if="isSavingRenewalDay" class="w-3.5 h-3.5 animate-spin" />
            <span>{{ isSavingRenewalDay ? 'Salvando...' : 'Salvar Data' }}</span>
          </button>

          <div
            v-if="isProfileDayPickerOpen"
            class="absolute right-0 top-full mt-2 z-50 w-72 rounded-2xl border border-border bg-surface p-3.5 shadow-2xl space-y-2.5"
          >
            <div class="flex items-center justify-between">
              <span class="text-[0.7rem] font-bold uppercase tracking-wider text-text-muted">
                Escolha o dia (1 a 28)
              </span>
              <button
                type="button"
                @click="isProfileDayPickerOpen = false"
                class="text-text-muted hover:text-text cursor-pointer"
              >
                <X class="w-3.5 h-3.5" />
              </button>
            </div>
            <div class="grid grid-cols-7 gap-1.5">
              <button
                v-for="day in 28"
                :key="day"
                type="button"
                @click="savedRenewalDay = day; isProfileDayPickerOpen = false"
                :class="[
                  'h-8 rounded-lg text-xs font-bold transition-all cursor-pointer tabular-nums',
                  savedRenewalDay === day
                    ? 'bg-primary text-white shadow-sm'
                    : 'bg-bg-secondary text-text hover:bg-primary/15 hover:text-primary',
                ]"
              >
                {{ day }}
              </button>
            </div>
          </div>
        </div>
      </div>

      <div
        v-if="hasManageableSubscription"
        class="pt-4 border-t border-border/70 flex flex-col sm:flex-row sm:items-center justify-between gap-4"
      >
        <div class="space-y-1 text-xs">
          <div class="flex items-center gap-2 flex-wrap">
            <span
              class="px-2.5 py-0.5 rounded-full font-bold uppercase tracking-wider text-[0.65rem]"
              :class="
                userStatus?.status === 'active'
                  ? 'bg-emerald-500/15 text-emerald-600 dark:text-emerald-400'
                  : 'bg-amber-500/15 text-amber-600 dark:text-amber-400'
              "
            >
              {{ userStatus?.status === 'active' ? 'Renovação Automática Ativa' : 'Renovação Cancelada' }}
            </span>
            <span
              v-if="userStatus?.refund_eligible"
              class="px-2.5 py-0.5 rounded-full bg-primary/15 text-primary font-bold text-[0.65rem]"
            >
              Garantia de 7 dias ativa · {{ userStatus.refund_days_remaining }} dia(s) restante(s)
            </span>
          </div>
          <p class="text-text-muted">
            <template v-if="userStatus?.next_renewal_date">
              Próxima renovação prevista: <strong class="text-text">{{ formatBrDate(userStatus.next_renewal_date) }}</strong> (todo dia {{ userStatus?.preferred_due_day }})
            </template>
            <template v-else-if="userStatus?.valid_until">
              Acesso permanece disponível até <strong class="text-text">{{ formatBrDate(userStatus.valid_until) }}</strong>.
            </template>
          </p>
        </div>

        <button
          v-if="userStatus?.auto_renew || userStatus?.refund_eligible"
          type="button"
          :disabled="isProcessingCancel"
          @click="openCancelModal"
          class="shrink-0 px-4 py-2.5 rounded-xl border border-danger/30 bg-danger/10 text-danger hover:bg-danger hover:text-white text-xs font-bold transition-all disabled:opacity-50 disabled:cursor-not-allowed flex items-center justify-center gap-2 cursor-pointer"
        >
          <RotateCcw v-if="userStatus?.refund_eligible" class="w-3.5 h-3.5" />
          <Ban v-else class="w-3.5 h-3.5" />
          <span>
            {{
              userStatus?.refund_eligible
                ? 'Cancelar / Pedir Reembolso (7 dias)'
                : 'Cancelar Renovação'
            }}
          </span>
        </button>
      </div>
    </section>

    <!-- Pre-Launch 2027 & Sandbox Isolation Status Banners -->
    <div class="grid grid-cols-1 lg:grid-cols-2 gap-4">
      <div
        v-if="!canPurchaseLive"
        class="rounded-2xl border border-primary/25 bg-primary/5 p-4 sm:p-5 flex items-start gap-3.5"
      >
        <div class="w-10 h-10 rounded-xl bg-primary/15 text-primary flex items-center justify-center shrink-0">
          <CalendarClock class="w-5 h-5" />
        </div>
        <div class="space-y-1">
          <h3 class="text-sm font-bold text-text">
            Cobrança oficial prevista para {{ formatBrDate(config.billing_start_date) }}
          </h3>
          <p class="text-xs text-text-muted leading-relaxed">
            Os planos entram em vigor após fevereiro de 2027. Até lá, a Trilha de Aprendizagem segue gratuita e você pode adquirir materiais no
            <RouterLink to="/activities/hub" class="text-primary font-bold underline underline-offset-2">
              Taty's Materials
            </RouterLink>.
          </p>
        </div>
      </div>

      <div
        v-if="canTestSandbox"
        class="rounded-2xl border p-4 sm:p-5 flex items-start gap-3.5"
        :class="
          config.sandbox_configured
            ? 'border-emerald-500/30 bg-emerald-500/5'
            : 'border-amber-500/30 bg-amber-500/5'
        "
      >
        <div
          class="w-10 h-10 rounded-xl flex items-center justify-center shrink-0"
          :class="config.sandbox_configured ? 'bg-emerald-500/15 text-emerald-500' : 'bg-amber-500/15 text-amber-500'"
        >
          <FlaskConical class="w-5 h-5" />
        </div>
        <div class="space-y-1">
          <div class="flex items-center gap-2 flex-wrap">
            <h3 class="text-sm font-bold text-text">Ambiente Sandbox (Mercado Pago)</h3>
            <span
              class="text-[0.65rem] font-bold uppercase tracking-wider px-2 py-0.5 rounded-full"
              :class="config.sandbox_configured ? 'bg-emerald-500/15 text-emerald-600 dark:text-emerald-400' : 'bg-amber-500/15 text-amber-600 dark:text-amber-400'"
            >
              {{ config.sandbox_configured ? 'Chaves Sandbox Ativas' : 'Aguardando Chaves Sandbox' }}
            </span>
          </div>
          <p class="text-xs text-text-muted leading-relaxed">
            {{
              config.sandbox_configured
                ? 'Modo de testes isolado usando MP_ACCESS_TOKEN_SANDBOX. As credenciais reais da Tatiana nunca são tocadas.'
                : 'Configure MP_ACCESS_TOKEN_SANDBOX, MP_PUBLIC_KEY_SANDBOX e WEBHOOK_MP_SANDBOX para testar checkouts com segurança.'
            }}
          </p>
        </div>
      </div>
    </div>

    <!-- Loading Skeleton -->
    <div v-if="isLoading" class="grid grid-cols-1 md:grid-cols-3 gap-6">
      <div
        v-for="i in 3"
        :key="i"
        class="h-[420px] rounded-3xl border border-border bg-surface p-6 animate-pulse flex flex-col justify-between"
      >
        <div class="space-y-4">
          <div class="h-5 w-32 bg-bg-secondary rounded-lg" />
          <div class="h-10 w-40 bg-bg-secondary rounded-xl" />
          <div class="space-y-2.5 pt-4">
            <div class="h-4 w-full bg-bg-secondary rounded" />
            <div class="h-4 w-5/6 bg-bg-secondary rounded" />
            <div class="h-4 w-4/6 bg-bg-secondary rounded" />
          </div>
        </div>
        <div class="h-12 w-full bg-bg-secondary rounded-2xl" />
      </div>
    </div>

    <!-- Plans Pricing Grid -->
    <section v-else class="grid grid-cols-1 md:grid-cols-3 gap-6 items-stretch">
      <article
        v-for="plan in displayPlans"
        :key="plan.id"
        :class="[
          'rounded-3xl border p-6 sm:p-7 flex flex-col justify-between transition-all duration-300 relative',
          plan.popular
            ? 'border-primary bg-surface shadow-lg ring-2 ring-primary/15 md:-translate-y-1'
            : 'border-border bg-surface shadow-sm hover:border-primary/40 hover:-translate-y-0.5',
        ]"
      >
        <div>
          <div class="min-h-[26px] mb-3">
            <span
              v-if="getSavingsBadge(plan)"
              :class="[
                'inline-flex items-center gap-1.5 text-[0.68rem] font-extrabold uppercase tracking-wider px-2.5 py-1 rounded-full',
                plan.popular
                  ? 'bg-primary text-white shadow-sm'
                  : 'bg-emerald-500/15 text-emerald-600 dark:text-emerald-400 border border-emerald-500/20',
              ]"
            >
              <Sparkles class="w-3 h-3" />
              {{ getSavingsBadge(plan) }}
            </span>
          </div>

          <h3 class="text-xl font-display font-extrabold text-text">{{ plan.name }}</h3>

          <div class="mt-4 mb-2 flex items-baseline gap-1.5">
            <span class="text-3xl sm:text-4xl font-display font-black text-text tabular-nums">
              {{ formatPrice(plan.price) }}
            </span>
            <span class="text-xs font-bold text-text-muted">/ {{ plan.period || 'mês' }}</span>
          </div>

          <p v-if="getMonthlyEquivalent(plan)" class="text-xs font-semibold text-primary mb-5">
            Equivalente a {{ getMonthlyEquivalent(plan) }} / mês
          </p>
          <p v-else class="text-xs text-text-muted mb-5">
            Renovação mensal no dia escolhido
          </p>

          <ul class="space-y-3 pt-5 border-t border-border/70">
            <li
              v-for="(feat, idx) in plan.features"
              :key="idx"
              class="flex items-start gap-2.5 text-xs sm:text-[0.82rem] text-text"
            >
              <span class="w-4.5 h-4.5 rounded-full bg-primary/15 text-primary flex items-center justify-center shrink-0 mt-0.5">
                <Check class="w-3 h-3" stroke-width="3" />
              </span>
              <span>{{ feat }}</span>
            </li>
          </ul>
        </div>

        <div class="mt-8 pt-2">
          <button
            type="button"
            :disabled="isSubmitting || hasActiveRecurringPlan"
            @click="openPlanModal(plan)"
            :class="[
              'w-full rounded-2xl py-3.5 px-4 text-xs sm:text-sm font-bold transition-all flex items-center justify-center gap-2',
              hasActiveRecurringPlan
                ? 'bg-emerald-500/10 text-emerald-600 dark:text-emerald-400 border border-emerald-500/30 cursor-not-allowed'
                : canPurchaseLive || canTestSandbox
                ? plan.popular
                  ? 'bg-primary text-white hover:bg-primary-hover shadow-glow cursor-pointer disabled:opacity-50'
                  : 'bg-bg-secondary text-text hover:bg-primary hover:text-white border border-border cursor-pointer disabled:opacity-50'
                : 'bg-bg-secondary/70 text-text-muted border border-border cursor-not-allowed',
            ]"
          >
            <template v-if="hasActiveRecurringPlan">
              <CheckCircle2 class="w-4 h-4" />
              <span>{{ userStatus?.plan_type === plan.id ? 'Plano Atual Ativo' : 'Assinatura Já Ativa' }}</span>
            </template>
            <template v-else-if="canPurchaseLive">
              <span>Assinar {{ plan.name }}</span>
              <ArrowRight class="w-4 h-4" />
            </template>
            <template v-else-if="canTestSandbox">
              <FlaskConical class="w-4 h-4" />
              <span>Testar {{ plan.name }} (Sandbox)</span>
            </template>
            <template v-else>
              <Lock class="w-4 h-4" />
              <span>Disponível em Mar/2027</span>
            </template>
          </button>
        </div>
      </article>
    </section>

    <!-- Bottom Hub Cross-sell & Security Guarantee -->
    <section class="grid grid-cols-1 md:grid-cols-2 gap-5">
      <div class="tati-card p-5 sm:p-6 flex items-center justify-between gap-4">
        <div class="space-y-1.5">
          <div class="flex items-center gap-2 text-primary text-xs font-bold uppercase tracking-wider">
            <BookOpen class="w-4 h-4" />
            <span>Disponível Hoje</span>
          </div>
          <h3 class="text-base font-bold text-text">Taty's Materials (Hub)</h3>
          <p class="text-xs text-text-muted leading-relaxed">
            E-books, apostilas e atividades exclusivas disponíveis para acesso imediato.
          </p>
        </div>
        <RouterLink
          to="/activities/hub"
          class="shrink-0 px-4 py-2.5 rounded-xl bg-primary/10 text-primary hover:bg-primary hover:text-white text-xs font-bold transition-all flex items-center gap-1.5"
        >
          <span>Explorar Hub</span>
          <ArrowRight class="w-3.5 h-3.5" />
        </RouterLink>
      </div>

      <div class="tati-card p-5 sm:p-6 flex items-center gap-4">
        <div class="w-11 h-11 rounded-2xl bg-emerald-500/10 text-emerald-500 flex items-center justify-center shrink-0">
          <ShieldCheck class="w-6 h-6" />
        </div>
        <div class="space-y-1">
          <h3 class="text-base font-bold text-text">Garantia de 7 dias</h3>
          <p class="text-xs text-text-muted leading-relaxed">
            Se mudar de ideia em até 7 dias após a compra, solicite o reembolso integral com um clique pelo seu Perfil.
          </p>
        </div>
      </div>
    </section>

    <!-- Checkout Modal -->
    <Teleport to="body">
      <div
        v-if="isCheckoutOpen && selectedPlan"
        class="fixed inset-0 z-[9999] flex items-center justify-center p-4 bg-black/60 backdrop-blur-sm animate-fade-in"
        @click.self="!isSubmitting && (isCheckoutOpen = false)"
      >
        <div class="w-full max-w-md rounded-3xl border border-border bg-surface p-6 shadow-2xl space-y-5">
          <div class="flex items-center justify-between border-b border-border pb-3">
            <div>
              <h3 class="font-display font-bold text-text text-base">
                {{ useSandboxCheckout ? 'Testar Checkout (Sandbox)' : 'Confirmar Assinatura' }}
              </h3>
              <p class="text-[0.72rem] text-text-muted">Pagamento seguro processado pelo Mercado Pago</p>
            </div>
            <button
              type="button"
              :disabled="isSubmitting"
              @click="isCheckoutOpen = false"
              class="p-1.5 rounded-lg text-text-muted hover:text-text hover:bg-surface-hover transition-colors disabled:opacity-40"
            >
              <X class="w-4.5 h-4.5" />
            </button>
          </div>

          <div class="rounded-2xl bg-bg-secondary/70 border border-border/80 p-4 flex justify-between items-center">
            <div>
              <p class="text-sm font-bold text-text">{{ selectedPlan.name }}</p>
              <p class="text-[0.72rem] text-text-muted">Cobrança por {{ selectedPlan.period || 'mês' }}</p>
            </div>
            <span class="font-display font-black text-primary text-lg tabular-nums">
              {{ formatPrice(selectedPlan.price) }}
            </span>
          </div>

          <div
            v-if="useSandboxCheckout"
            class="rounded-xl border px-3.5 py-2.5 text-xs flex items-start gap-2.5"
            :class="
              config.sandbox_configured
                ? 'border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300'
                : 'border-amber-500/30 bg-amber-500/10 text-amber-700 dark:text-amber-300'
            "
          >
            <FlaskConical class="w-4 h-4 shrink-0 mt-0.5" />
            <span>
              {{
                config.sandbox_configured
                  ? 'Este teste usa exclusivamente MP_ACCESS_TOKEN_SANDBOX (sem cobrança real).'
                  : 'MP_ACCESS_TOKEN_SANDBOX ainda está vazio. Adicione as credenciais sandbox no servidor para testar.'
              }}
            </span>
          </div>

          <div class="space-y-2">
            <div class="flex items-center justify-between gap-2">
              <label class="block text-xs font-bold text-text-muted uppercase tracking-wider">
                Dia preferido de renovação (1 a 28)
              </label>
              <button
                type="button"
                :disabled="isSubmitting"
                @click="isModalDayPickerOpen = !isModalDayPickerOpen"
                class="text-xs font-bold text-primary hover:underline cursor-pointer"
              >
                {{ isModalDayPickerOpen ? 'Fechar seleção' : 'Alterar dia' }}
              </button>
            </div>

            <button
              type="button"
              :disabled="isSubmitting"
              @click="isModalDayPickerOpen = !isModalDayPickerOpen"
              class="w-full rounded-xl border border-border bg-bg-secondary px-3.5 py-2.5 text-left text-xs font-bold text-text hover:border-primary/50 transition-all flex items-center justify-between cursor-pointer"
            >
              <span class="flex items-center gap-2">
                <CalendarDays class="w-4 h-4 text-primary" />
                <span>Todo dia {{ preferredDueDay }} do mês</span>
              </span>
              <span class="text-[0.7rem] text-primary font-semibold">Selecionar</span>
            </button>

            <div
              v-if="isModalDayPickerOpen"
              class="rounded-2xl border border-border bg-bg-secondary/60 p-3 grid grid-cols-7 gap-1.5"
            >
              <button
                v-for="day in 28"
                :key="day"
                type="button"
                :disabled="isSubmitting"
                @click="preferredDueDay = day; isModalDayPickerOpen = false"
                :class="[
                  'h-8 rounded-lg text-xs font-bold transition-all cursor-pointer tabular-nums',
                  preferredDueDay === day
                    ? 'bg-primary text-white shadow-sm'
                    : 'bg-surface text-text border border-border/60 hover:border-primary/50 hover:text-primary',
                ]"
              >
                {{ day }}
              </button>
            </div>
          </div>

          <div v-if="paymentMethod === 'pix'" class="space-y-1.5">
            <label class="block text-xs font-bold text-text-muted uppercase tracking-wider" for="checkout-cpf">
              CPF do Pagador (recomendado para PIX)
            </label>
            <input
              id="checkout-cpf"
              v-model="checkoutCpf"
              type="text"
              :disabled="isSubmitting"
              placeholder="000.000.000-00"
              class="w-full rounded-xl border border-border bg-input px-3 py-2.5 text-xs font-medium text-text focus:border-primary focus:outline-hidden"
            />
          </div>

          <div class="space-y-2">
            <label class="block text-xs font-bold text-text-muted uppercase tracking-wider">
              Método de Pagamento
            </label>
            <div class="grid grid-cols-2 gap-3">
              <button
                type="button"
                :disabled="isSubmitting"
                @click="paymentMethod = 'pix'"
                :class="[
                  'rounded-2xl border p-3.5 font-bold text-xs transition-all cursor-pointer flex items-center justify-center gap-2 disabled:opacity-50',
                  paymentMethod === 'pix'
                    ? 'border-primary bg-primary/10 text-primary shadow-sm'
                    : 'border-border text-text-muted hover:border-text-muted/40',
                ]"
              >
                <QrCode class="w-4 h-4" />
                <span>PIX Instantâneo</span>
              </button>
              <button
                type="button"
                :disabled="isSubmitting"
                @click="paymentMethod = 'preference'"
                :class="[
                  'rounded-2xl border p-3.5 font-bold text-xs transition-all cursor-pointer flex items-center justify-center gap-2 disabled:opacity-50',
                  paymentMethod === 'preference'
                    ? 'border-primary bg-primary/10 text-primary shadow-sm'
                    : 'border-border text-text-muted hover:border-text-muted/40',
                ]"
              >
                <CreditCard class="w-4 h-4" />
                <span>Cartão / Checkout</span>
              </button>
            </div>
          </div>

          <button
            type="button"
            :disabled="isSubmitting || (useSandboxCheckout && !config.sandbox_configured)"
            @click="handleCheckoutSubmit"
            class="w-full rounded-2xl bg-primary py-3.5 text-sm font-bold text-white shadow-glow hover:bg-primary-hover disabled:opacity-50 disabled:cursor-not-allowed transition-all flex items-center justify-center gap-2 cursor-pointer"
          >
            <Loader2 v-if="isSubmitting" class="w-4 h-4 animate-spin" />
            <span>
              {{
                isSubmitting
                  ? 'Processando pagamento...'
                  : useSandboxCheckout && !config.sandbox_configured
                  ? 'Aguardando Credenciais Sandbox'
                  : paymentMethod === 'pix'
                  ? 'Gerar QR Code PIX'
                  : 'Abrir Checkout Mercado Pago'
              }}
            </span>
          </button>

          <button
            v-if="useSandboxCheckout && canTestSandbox"
            type="button"
            :disabled="isSubmitting || isSimulatingApproval"
            @click="handleSimulateSandboxApproval(selectedPlan.id)"
            class="w-full rounded-2xl border border-emerald-500/35 bg-emerald-500/10 py-3 text-xs font-bold text-emerald-700 dark:text-emerald-300 hover:bg-emerald-500/20 disabled:opacity-50 transition-all flex items-center justify-center gap-2 cursor-pointer"
          >
            <Loader2 v-if="isSimulatingApproval" class="w-4 h-4 animate-spin" />
            <FlaskConical v-else class="w-4 h-4" />
            <span>Simular Pagamento Aprovado Agora (Sandbox Local)</span>
          </button>
        </div>
      </div>

      <!-- Cancel & 7-Day Refund Confirmation Modal -->
      <div
        v-if="isCancelModalOpen"
        class="fixed inset-0 z-[9999] flex items-center justify-center p-4 bg-black/65 backdrop-blur-sm animate-fade-in"
        @click.self="!isProcessingCancel && (isCancelModalOpen = false)"
      >
        <div class="w-full max-w-md rounded-3xl border border-border bg-surface p-6 shadow-2xl space-y-5">
          <div class="flex items-start gap-3">
            <div class="w-10 h-10 rounded-xl bg-danger/10 text-danger flex items-center justify-center shrink-0">
              <AlertTriangle class="w-5 h-5" />
            </div>
            <div class="flex-1">
              <h3 class="font-display font-bold text-text text-base">Cancelar Assinatura</h3>
              <p class="text-xs text-text-muted mt-1 leading-relaxed">
                {{
                  userStatus?.refund_eligible
                    ? `Você está dentro do prazo legal de 7 dias após a compra (${userStatus.refund_days_remaining} dia(s) restante(s)). Escolha se deseja reembolso imediato ou apenas interromper a próxima renovação.`
                    : 'Você pode cancelar a renovação automática mantendo seu acesso ativo até o fim do período já pago.'
                }}
              </p>
            </div>
          </div>

          <div class="space-y-1.5">
            <label class="text-[0.7rem] font-bold uppercase tracking-wider text-text-muted">Motivo (opcional)</label>
            <input
              v-model="cancelReason"
              type="text"
              :disabled="isProcessingCancel"
              placeholder="Ex.: Mudança de plano, pausa nos estudos..."
              class="w-full rounded-xl border border-border bg-input px-3 py-2 text-xs text-text focus:border-primary focus:outline-hidden"
            />
          </div>

          <div class="flex flex-col gap-2.5">
            <button
              v-if="userStatus?.refund_eligible"
              type="button"
              :disabled="isProcessingCancel"
              @click="handleCancelSubscription(true)"
              class="w-full rounded-2xl bg-danger py-3 px-4 text-xs font-bold text-white hover:opacity-90 disabled:opacity-50 disabled:cursor-not-allowed transition-all flex items-center justify-center gap-2 cursor-pointer"
            >
              <Loader2 v-if="isProcessingCancel" class="w-4 h-4 animate-spin" />
              <RotateCcw v-else class="w-4 h-4" />
              <span>Cancelar e Solicitar Reembolso Integral (7 dias)</span>
            </button>

            <button
              v-if="userStatus?.auto_renew"
              type="button"
              :disabled="isProcessingCancel"
              @click="handleCancelSubscription(false)"
              class="w-full rounded-2xl border border-border bg-bg-secondary py-3 px-4 text-xs font-bold text-text hover:border-danger/40 disabled:opacity-50 disabled:cursor-not-allowed transition-all flex items-center justify-center gap-2 cursor-pointer"
            >
              <Loader2 v-if="isProcessingCancel" class="w-4 h-4 animate-spin" />
              <Ban v-else class="w-4 h-4" />
              <span>Apenas Cancelar Renovação Automática</span>
            </button>

            <button
              type="button"
              :disabled="isProcessingCancel"
              @click="isCancelModalOpen = false"
              class="w-full rounded-2xl py-2.5 text-xs font-bold text-text-muted hover:text-text transition-colors cursor-pointer"
            >
              Voltar
            </button>
          </div>
        </div>
      </div>

      <!-- PIX QR Code Modal -->
      <div
        v-if="pixModal"
        class="fixed inset-0 z-[9999] flex items-center justify-center p-4 bg-black/65 backdrop-blur-sm animate-fade-in"
        @click.self="pixModal = null; stopPixPolling()"
      >
        <div class="w-full max-w-md rounded-3xl border border-border bg-surface p-6 shadow-2xl space-y-5 text-center">
          <div class="flex items-center justify-between border-b border-border pb-3">
            <div class="flex items-center gap-2">
              <QrCode class="w-5 h-5 text-primary" />
              <h3 class="font-display font-bold text-text text-base">
                Pagamento PIX {{ pixModal.sandbox ? '(Sandbox)' : '' }}
              </h3>
            </div>
            <button
              type="button"
              @click="pixModal = null; stopPixPolling()"
              class="p-1.5 rounded-lg text-text-muted hover:text-text hover:bg-surface-hover"
            >
              <X class="w-4.5 h-4.5" />
            </button>
          </div>

          <div v-if="pixModal.qr_code_base64" class="flex justify-center">
            <img
              :src="`data:image/png;base64,${pixModal.qr_code_base64}`"
              alt="QR Code PIX"
              class="w-48 h-48 rounded-2xl border border-border bg-white p-2"
            />
          </div>

          <div v-if="pixModal.qr_code" class="space-y-2 text-left">
            <p class="text-xs font-bold text-text-muted uppercase tracking-wider">Código Copia e Cola</p>
            <div class="flex gap-2">
              <input
                type="text"
                readonly
                :value="pixModal.qr_code"
                class="flex-1 rounded-xl border border-border bg-bg-secondary px-3 py-2 text-xs text-text font-mono"
              />
              <button
                type="button"
                @click="copyPixCode"
                class="px-3.5 py-2 rounded-xl bg-primary text-white text-xs font-bold hover:bg-primary-hover flex items-center gap-1.5 cursor-pointer"
              >
                <Copy class="w-3.5 h-3.5" />
                <span>Copiar</span>
              </button>
            </div>
          </div>

          <div class="flex items-center justify-between rounded-xl bg-bg-secondary/60 px-4 py-2.5 text-xs">
            <span class="text-text-muted">Status atual</span>
            <span class="font-bold text-primary uppercase flex items-center gap-1.5">
              <Loader2 v-if="isPollingPix && pixPaymentStatus !== 'approved'" class="w-3.5 h-3.5 animate-spin" />
              {{ pixPaymentStatus }}
            </span>
          </div>

          <div class="flex flex-col gap-2">
            <button
              v-if="pixModal.payment_id"
              type="button"
              :disabled="isCheckingPix"
              @click="checkPixStatusOnce(pixModal.payment_id, pixModal.sandbox, false)"
              class="w-full rounded-xl border border-border bg-bg-secondary py-2.5 px-4 text-xs font-bold text-text hover:border-primary/40 disabled:opacity-50 flex items-center justify-center gap-2 cursor-pointer"
            >
              <Loader2 v-if="isCheckingPix" class="w-3.5 h-3.5 animate-spin" />
              <RefreshCw v-else class="w-3.5 h-3.5 text-primary" />
              <span>{{ isCheckingPix ? 'Verificando no Mercado Pago...' : 'Já paguei / Verificar agora' }}</span>
            </button>

            <button
              v-if="pixModal.sandbox && canTestSandbox"
              type="button"
              :disabled="isSimulatingApproval"
              @click="handleSimulateSandboxApproval(pixModal.plan_id, pixModal.payment_id)"
              class="w-full rounded-xl bg-emerald-600 py-2.5 px-4 text-xs font-bold text-white hover:bg-emerald-700 disabled:opacity-50 flex items-center justify-center gap-2 cursor-pointer shadow-sm"
            >
              <Loader2 v-if="isSimulatingApproval" class="w-3.5 h-3.5 animate-spin" />
              <FlaskConical v-else class="w-3.5 h-3.5" />
              <span>{{ isSimulatingApproval ? 'Simulando aprovação...' : 'Simular Pagamento Aprovado (Sandbox)' }}</span>
            </button>
          </div>

          <a
            v-if="pixModal.ticket_url"
            :href="pixModal.ticket_url"
            target="_blank"
            rel="noopener noreferrer"
            class="inline-flex items-center justify-center gap-1.5 text-xs font-bold text-primary hover:underline"
          >
            <span>Abrir comprovante / ticket externo</span>
            <ExternalLink class="w-3.5 h-3.5" />
          </a>
        </div>
      </div>

      <!-- Checkout Pro Link Modal (imune a bloqueador de pop-up) -->
      <div
        v-if="checkoutLinkModal"
        class="fixed inset-0 z-[10000] flex items-center justify-center p-4 bg-black/65 backdrop-blur-sm animate-fade-in"
        @click.self="checkoutLinkModal = null"
      >
        <div class="w-full max-w-md rounded-3xl border border-border bg-surface p-6 shadow-2xl space-y-5 text-center">
          <div class="flex items-center justify-between border-b border-border pb-3">
            <div class="flex items-center gap-2">
              <CreditCard class="w-5 h-5 text-primary" />
              <h3 class="font-display font-bold text-text text-base">
                Checkout Mercado Pago {{ checkoutLinkModal.sandbox ? '(Sandbox)' : '' }}
              </h3>
            </div>
            <button
              type="button"
              @click="checkoutLinkModal = null"
              class="p-1.5 rounded-lg text-text-muted hover:text-text hover:bg-surface-hover cursor-pointer"
            >
              <X class="w-4.5 h-4.5" />
            </button>
          </div>

          <div class="space-y-2">
            <p class="text-sm font-bold text-text">{{ checkoutLinkModal.planName }}</p>
            <p class="text-xs text-text-muted leading-relaxed">
              {{
                checkoutLinkModal.popupBlocked
                  ? 'Seu navegador bloqueou a abertura automática da aba. Clique no botão abaixo para abrir o checkout seguro do Mercado Pago:'
                  : 'O checkout foi preparado. Caso a aba não tenha aberto, clique no botão abaixo:'
              }}
            </p>
          </div>

          <div class="flex flex-col gap-2.5">
            <a
              :href="checkoutLinkModal.url"
              target="_blank"
              rel="noopener noreferrer"
              class="w-full rounded-2xl bg-primary py-3.5 px-4 text-sm font-bold text-white shadow-glow hover:bg-primary-hover transition-all flex items-center justify-center gap-2"
            >
              <span>Ir para o Mercado Pago</span>
              <ExternalLink class="w-4 h-4" />
            </a>

            <button
              v-if="checkoutLinkModal.sandbox && canTestSandbox"
              type="button"
              :disabled="isSimulatingApproval"
              @click="handleSimulateSandboxApproval(checkoutLinkModal.planId)"
              class="w-full rounded-2xl border border-emerald-500/35 bg-emerald-500/10 py-3 px-4 text-xs font-bold text-emerald-700 dark:text-emerald-300 hover:bg-emerald-500/20 disabled:opacity-50 transition-all flex items-center justify-center gap-2 cursor-pointer"
            >
              <Loader2 v-if="isSimulatingApproval" class="w-4 h-4 animate-spin" />
              <FlaskConical v-else class="w-4 h-4" />
              <span>Simular Pagamento Aprovado Agora (Sandbox Local)</span>
            </button>

            <button
              type="button"
              @click="checkoutLinkModal = null; loadPlansData()"
              class="w-full rounded-2xl py-2.5 text-xs font-bold text-text-muted hover:text-text transition-colors cursor-pointer"
            >
              Fechar
            </button>
          </div>
        </div>
      </div>
    </Teleport>
  </div>
</template>
