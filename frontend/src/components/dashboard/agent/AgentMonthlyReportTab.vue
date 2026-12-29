<script setup lang="ts">
import HelpDrawer from '@/components/ui/HelpDrawer.vue';
import SkeletonBlock from '@/components/ui/SkeletonBlock.vue';
import { ref, onMounted } from 'vue';
import {
  TrendingUp,
  AlertCircle,
  Clock,
  RefreshCw,
  Copy,
  Award,
  CheckCircle2,
  Users,
} from 'lucide-vue-next';
import { apiGet } from '@/api/client';
import { ENDPOINTS } from '@/api/endpoints';
import { useToast } from '@/composables/useToast';
import type { MonthlyReportData } from './types';

const props = defineProps<{
  defaultLevels: string[];
  inactivityDays: number;
}>();

const toast = useToast();

const now = new Date();
const selectedMonth = ref(
  `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}`,
);
const levelScope = ref<'focus' | 'all'>('all');
const isLoading = ref(false);
const report = ref<MonthlyReportData | null>(null);

function formatLastActivityDate(iso?: string | null): string {
  if (!iso) return '';
  try {
    return new Date(iso).toLocaleDateString('pt-BR', {
      day: '2-digit',
      month: '2-digit',
      year: 'numeric',
    });
  } catch {
    return '';
  }
}

async function loadReport() {
  isLoading.value = true;
  try {
    const params = new URLSearchParams();
    params.set('month', selectedMonth.value);
    if (levelScope.value === 'focus' && props.defaultLevels.length > 0) {
      params.set('levels', props.defaultLevels.join(','));
    }
    params.set('inactivity_days', String(props.inactivityDays || 5));

    const res = await apiGet<MonthlyReportData>(
      `${ENDPOINTS.DASHBOARD_CONFIG_HERMES_MONTHLY_REPORT}?${params.toString()}`,
    );
    if (res?.ok) {
      report.value = res;
    }
  } catch (err: any) {
    toast.error(err?.message || 'Não foi possível gerar o relatório mensal.');
  } finally {
    isLoading.value = false;
  }
}

async function copyMarkdownSummary() {
  if (!report.value?.markdown_summary) return;
  try {
    await navigator.clipboard.writeText(report.value.markdown_summary);
    toast.success('Resumo mensal copiado!');
  } catch {
    toast.error('Não foi possível copiar automaticamente.');
  }
}

onMounted(() => {
  loadReport();
});
</script>

<template>
  <div class="space-y-6">
    <!-- Controls Bar -->
    <div class="bg-surface border border-border rounded-2xl p-5 flex flex-wrap items-center justify-between gap-4">
      <div>
        <h2 class="text-base font-display font-bold text-text">Relatório mensal pra Taty</h2>
        <HelpDrawer title="Relatório mensal pra Taty">
          <p>Visão direta de quem avançou, quem travou (e em quê) e quem sumiu no mês.</p>
        </HelpDrawer>
      </div>

      <div class="flex flex-wrap items-center gap-2.5">
        <input
          v-model="selectedMonth"
          type="month"
          @change="loadReport"
          class="px-3 py-2 rounded-xl bg-input border border-border text-xs font-semibold text-text focus:outline-none focus:border-primary"
        />

        <select
          v-model="levelScope"
          @change="loadReport"
          class="px-3 py-2 rounded-xl bg-input border border-border text-xs font-semibold text-text focus:outline-none focus:border-primary"
        >
          <option value="focus">Níveis do agente ({{ defaultLevels.join(', ') || 'A1, A2, B1' }})</option>
          <option value="all">Todos os níveis (A1–C2)</option>
        </select>

        <button
          type="button"
          @click="loadReport"
          :disabled="isLoading"
          class="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl border border-border bg-bg-secondary text-xs font-bold text-text hover:border-primary disabled:opacity-50 cursor-pointer"
        >
          <RefreshCw class="w-3.5 h-3.5" :class="{ 'animate-spin': isLoading }" />
          Atualizar
        </button>

        <button
          v-if="report"
          type="button"
          @click="copyMarkdownSummary"
          class="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-primary text-white text-xs font-bold hover:bg-primary-hover cursor-pointer"
        >
          <Copy class="w-3.5 h-3.5" />
          Copiar resumo
        </button>
      </div>
    </div>

    <div v-if="isLoading && !report" class="space-y-3" aria-busy="true">
      <SkeletonBlock class="h-6 w-1/3" />
      <SkeletonBlock class="h-24 w-full" />
      <SkeletonBlock class="h-24 w-full" />
    </div>

    <template v-else-if="report">
      <!-- Summary KPIs -->
      <div class="grid grid-cols-2 lg:grid-cols-4 gap-4">
        <div class="bg-surface border border-border rounded-2xl p-4 space-y-1">
          <div class="flex items-center gap-1.5 text-xs text-text-muted">
            <Users class="w-3.5 h-3.5 text-primary" />
            Alunos acompanhados
          </div>
          <div class="text-2xl font-display font-bold text-text">{{ report.summary.total_students }}</div>
          <div class="text-[0.72rem] text-text-muted">{{ report.summary.active_students_month }} ativos no mês</div>
        </div>

        <div class="bg-surface border border-border rounded-2xl p-4 space-y-1">
          <div class="flex items-center gap-1.5 text-xs text-text-muted">
            <TrendingUp class="w-3.5 h-3.5 text-emerald-600 dark:text-emerald-400" />
            Avançaram bem
          </div>
          <div class="text-2xl font-display font-bold text-emerald-600 dark:text-emerald-400">
            {{ report.summary.advanced_count }}
          </div>
          <div class="text-[0.72rem] text-text-muted">
            {{ report.summary.level_review_candidates_count }} para você avaliar subida de nível
          </div>
        </div>

        <div class="bg-surface border border-border rounded-2xl p-4 space-y-1">
          <div class="flex items-center gap-1.5 text-xs text-text-muted">
            <AlertCircle class="w-3.5 h-3.5 text-amber-600 dark:text-amber-400" />
            Travaram em algum ponto
          </div>
          <div class="text-2xl font-display font-bold text-amber-600 dark:text-amber-400">
            {{ report.summary.stuck_count }}
          </div>
          <div class="text-[0.72rem] text-text-muted">
            Média geral do mês: {{ report.summary.average_score_month ?? '—' }}%
          </div>
        </div>

        <div class="bg-surface border border-border rounded-2xl p-4 space-y-1">
          <div class="flex items-center gap-1.5 text-xs text-text-muted">
            <Clock class="w-3.5 h-3.5 text-rose-500" />
            Sumidos ({{ report.inactivity_threshold_days }}+ dias)
          </div>
          <div class="text-2xl font-display font-bold text-rose-600 dark:text-rose-400">
            {{ report.summary.inactive_count }}
          </div>
          <div class="text-[0.72rem] text-text-muted">
            {{ report.summary.total_activities_month }} atividades concluídas no mês
          </div>
        </div>
      </div>

      <!-- 3 Main Lists -->
      <div class="grid grid-cols-1 lg:grid-cols-3 gap-5">
        <!-- Quem avançou -->
        <section class="bg-surface border border-border rounded-2xl p-5 space-y-4">
          <div class="flex items-center justify-between gap-2">
            <h3 class="text-sm font-display font-bold text-text flex items-center gap-2">
              <CheckCircle2 class="w-4 h-4 text-emerald-600 dark:text-emerald-400" />
              Quem avançou
            </h3>
            <span class="text-xs font-bold text-emerald-600 dark:text-emerald-400">{{ report.advanced.length }}</span>
          </div>

          <div v-if="report.advanced.length === 0" class="rounded-xl bg-bg-secondary/60 p-4 text-xs text-text-muted">
            Nenhum avanço consolidado neste mês ainda.
          </div>

          <div v-else class="space-y-2.5 max-h-[420px] overflow-y-auto custom-scrollbar pr-0.5">
            <div
              v-for="stu in report.advanced"
              :key="stu.username"
              class="rounded-xl border border-border bg-bg-secondary/50 p-3.5 space-y-1.5"
            >
              <div class="flex items-center justify-between gap-2">
                <span class="text-xs font-bold text-text truncate">{{ stu.name }}</span>
                <span class="px-2 py-0.5 rounded-full text-[0.68rem] font-bold bg-surface border border-border text-text">
                  {{ stu.level }}
                </span>
              </div>
              <p class="text-[0.72rem] text-text-muted leading-snug">{{ stu.highlight }}</p>
              <div
                v-if="stu.ready_for_level_review"
                class="inline-flex items-center gap-1 px-2 py-0.5 rounded-md bg-emerald-100 dark:bg-emerald-900/40 text-emerald-700 dark:text-emerald-300 text-[0.68rem] font-bold"
              >
                <Award class="w-3 h-3" />
                Revisar possível mudança de nível
              </div>
            </div>
          </div>
        </section>

        <!-- Quem travou e em quê -->
        <section class="bg-surface border border-border rounded-2xl p-5 space-y-4">
          <div class="flex items-center justify-between gap-2">
            <h3 class="text-sm font-display font-bold text-text flex items-center gap-2">
              <AlertCircle class="w-4 h-4 text-amber-600 dark:text-amber-400" />
              Quem travou e em quê
            </h3>
            <span class="text-xs font-bold text-amber-600 dark:text-amber-400">{{ report.stuck.length }}</span>
          </div>

          <div v-if="report.stuck.length === 0" class="rounded-xl bg-bg-secondary/60 p-4 text-xs text-text-muted">
            Nenhum aluno com bloqueio identificado neste período.
          </div>

          <div v-else class="space-y-2.5 max-h-[420px] overflow-y-auto custom-scrollbar pr-0.5">
            <div
              v-for="stu in report.stuck"
              :key="stu.username"
              class="rounded-xl border border-amber-300/60 dark:border-amber-800/60 bg-amber-50/40 dark:bg-amber-950/20 p-3.5 space-y-2"
            >
              <div class="flex items-center justify-between gap-2">
                <span class="text-xs font-bold text-text truncate">{{ stu.name }}</span>
                <span class="px-2 py-0.5 rounded-full text-[0.68rem] font-bold bg-surface border border-border text-text">
                  {{ stu.level }}
                </span>
              </div>
              <p class="text-[0.72rem] text-text font-medium leading-snug">
                Travou em: <span class="text-amber-700 dark:text-amber-300 font-bold">{{ stu.stuck_summary }}</span>
              </p>
              <div v-if="stu.next_trail_step" class="text-[0.68rem] text-text-muted">
                Próxima etapa na trilha: {{ stu.next_trail_step }}
              </div>
            </div>
          </div>
        </section>

        <!-- Quem sumiu -->
        <section class="bg-surface border border-border rounded-2xl p-5 space-y-4">
          <div class="flex items-center justify-between gap-2">
            <h3 class="text-sm font-display font-bold text-text flex items-center gap-2">
              <Clock class="w-4 h-4 text-rose-500" />
              Quem sumiu
            </h3>
            <span class="text-xs font-bold text-rose-600 dark:text-rose-400">{{ report.inactive.length }}</span>
          </div>

          <div v-if="report.inactive.length === 0" class="rounded-xl bg-bg-secondary/60 p-4 text-xs text-text-muted">
            Todos os alunos estudaram nos últimos {{ report.inactivity_threshold_days }} dias!
          </div>

          <div v-else class="space-y-2.5 max-h-[420px] overflow-y-auto custom-scrollbar pr-0.5">
            <div
              v-for="stu in report.inactive"
              :key="stu.username"
              class="rounded-xl border border-border bg-bg-secondary/50 p-3.5 space-y-1.5"
            >
              <div class="flex items-center justify-between gap-2">
                <span class="text-xs font-bold text-text truncate">{{ stu.name }}</span>
                <span
                  v-if="stu.never_studied"
                  class="px-2 py-0.5 rounded-full text-[0.68rem] font-bold bg-amber-100 dark:bg-amber-900/40 text-amber-800 dark:text-amber-300 shrink-0"
                >
                  Nunca iniciou
                </span>
                <span
                  v-else
                  class="px-2 py-0.5 rounded-full text-[0.68rem] font-bold bg-rose-100 dark:bg-rose-900/40 text-rose-700 dark:text-rose-300 shrink-0"
                >
                  {{ stu.days_inactive }}d sem atividade
                </span>
              </div>
              <div class="text-[0.7rem] text-text-muted flex flex-wrap items-center gap-x-2 gap-y-0.5">
                <span>Nível {{ stu.level }}</span>
                <span v-if="!stu.never_studied && stu.last_activity_at">
                  · Último uso: {{ formatLastActivityDate(stu.last_activity_at) }}
                </span>
                <span
                  v-if="stu.notifications_enabled === false"
                  class="text-[0.66rem] font-semibold text-amber-700 dark:text-amber-300"
                >
                  · Notificações desativadas
                </span>
              </div>
              <div v-if="stu.next_trail_step" class="text-[0.68rem] text-text-muted">
                Próximo passo: {{ stu.next_trail_step }}
              </div>
            </div>
          </div>
        </section>
      </div>
    </template>
  </div>
</template>
