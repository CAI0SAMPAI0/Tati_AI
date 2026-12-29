<script setup lang="ts">
import HelpDrawer from '@/components/ui/HelpDrawer.vue';
import {
  Target,
  HeartHandshake,
  CheckCircle2,
  ShieldAlert,
  FileCode2,
  CalendarClock,
  Sparkles,
  MessageCircle,
  Cpu,
  Play,
  ShieldCheck,
} from 'lucide-vue-next';
import type { TrailAgentConfig, FloatingWidgetMode, CefrAutonomousReviewStatus } from './types';

const props = defineProps<{
  trailAgent: TrailAgentConfig;
  personaInstructions: string;
  cefrReviewStatus: CefrAutonomousReviewStatus | null;
  isRunningCefrReview: boolean;
}>();

const emit = defineEmits<{
  (e: 'update:personaInstructions', value: string): void;
  (e: 'open-prompts'): void;
  (e: 'preview-floating-widget'): void;
  (e: 'widget-mode-changed', mode: FloatingWidgetMode): void;
  (e: 'run-cefr-review-now'): void;
}>();

const ALL_CEFR = ['A1', 'A2', 'B1', 'B2', 'C1', 'C2'];

const WIDGET_MODE_OPTIONS: Array<{
  id: FloatingWidgetMode;
  title: string;
  desc: string;
}> = [
  {
    id: 'both',
    title: 'Dashboard + Pop-up flutuante',
    desc: 'Bonequinho no canto inferior direito em qualquer tela + painel completo aqui.',
  },
  {
    id: 'dashboard_only',
    title: 'Somente no Dashboard',
    desc: 'Oculta o bonequinho flutuante e usa o agente apenas dentro desta aba.',
  },
  {
    id: 'widget_only',
    title: 'Priorizar Pop-up flutuante',
    desc: 'Mantém o bonequinho sempre pronto para comandos em segundo plano.',
  },
  {
    id: 'disabled',
    title: 'Pop-up desativado',
    desc: 'Desliga o assistente flutuante até você reativar.',
  },
];

const CAPABILITY_ITEMS: Array<{
  key: keyof TrailAgentConfig['capabilities'];
  title: string;
  desc: string;
}> = [
  {
    key: 'orchestrate_cefr_materials',
    title: 'Orquestrar e melhorar flashcards CEFR 24h',
    desc: 'Audita proativamente flashcards e simulações gerados por IA no CEFR Materials, sem tocar em edições manuais.',
  },
  {
    key: 'prepare_exams_for_review',
    title: 'Preparar questões de Exams para verificação',
    desc: 'Monta e sugere questões de avaliação no módulo Exams — a verificação e liberação ficam sempre com a Taty.',
  },
  {
    key: 'suggest_learning_trails',
    title: 'Sugestões em tempo real nas Learning Trails',
    desc: 'Você edita as trilhas manualmente e o agente sugere etapas e exercícios do app na hora.',
  },
  {
    key: 'answer_exercise_doubts',
    title: 'Tirar dúvidas de exercícios',
    desc: 'Responde no inglês do nível do aluno e explica em português quando travar.',
  },
  {
    key: 'monitor_engagement_and_nudges',
    title: 'Engajamento e incentivos (e-mail e app)',
    desc: 'O sistema incentiva automaticamente por e-mail e no app, sempre respeitando quem desativou notificações.',
  },
  {
    key: 'generate_monthly_report',
    title: 'Gerar relatório mensal pra Taty',
    desc: 'Consolida quem avançou, quem travou (e em quê) e quem sumiu.',
  },
];

function toggleLevel(level: string) {
  const cur = [...(props.trailAgent.cefr_levels || [])];
  const idx = cur.indexOf(level);
  if (idx >= 0) {
    if (cur.length === 1) return;
    cur.splice(idx, 1);
  } else {
    cur.push(level);
  }
  props.trailAgent.cefr_levels = ALL_CEFR.filter((l) => cur.includes(l));
}

function selectWidgetMode(mode: FloatingWidgetMode) {
  props.trailAgent.floating_widget_mode = mode;
  emit('widget-mode-changed', mode);
}

function formatRunDate(iso?: string | null) {
  if (!iso) return 'Ainda não executado';
  try {
    return new Date(iso).toLocaleString('pt-BR', {
      day: '2-digit',
      month: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
    });
  } catch {
    return iso;
  }
}
</script>

<template>
  <div class="grid grid-cols-1 lg:grid-cols-12 gap-6 items-start">
    <!-- Left Column: Identity, Objective, Floating Widget Mode & Tone -->
    <div class="lg:col-span-7 space-y-6">
      <!-- Pilar 1: Identidade e Objetivo -->
      <section class="bg-surface border border-border rounded-2xl p-6 space-y-5">
        <div class="flex items-start justify-between gap-4">
          <div class="flex items-center gap-3">
            <div class="w-9 h-9 rounded-xl bg-primarySoft dark:bg-bg-secondary text-primary flex items-center justify-center shrink-0">
              <Target class="w-4.5 h-4.5" />
            </div>
            <div>
              <h2 class="text-base font-display font-bold text-text">Identidade e objetivo</h2>
              <HelpDrawer title="Identidade e objetivo">
                <p>Atende todos os alunos da escola e atua 24h como copiloto da Taty.</p>
              </HelpDrawer>
            </div>
          </div>
          <button
            type="button"
            @click="emit('open-prompts')"
            class="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-border bg-bg-secondary text-xs font-semibold text-text hover:border-primary hover:text-primary transition-colors cursor-pointer shrink-0"
          >
            <FileCode2 class="w-3.5 h-3.5" />
            Editar prompts
          </button>
        </div>

        <div class="grid grid-cols-1 sm:grid-cols-2 gap-4">
          <div class="space-y-1.5">
            <label class="text-xs font-semibold text-text">Nome do agente</label>
            <input
              v-model="trailAgent.agent_name"
              type="text"
              placeholder="Taty's Agent"
              class="w-full px-3.5 py-2.5 rounded-xl bg-input border border-border text-sm text-text focus:outline-none focus:border-primary"
            />
          </div>
          <div class="space-y-1.5">
            <label class="text-xs font-semibold text-text">Marca / Escola</label>
            <input
              v-model="trailAgent.brand_name"
              type="text"
              placeholder="Taty's English Class"
              class="w-full px-3.5 py-2.5 rounded-xl bg-input border border-border text-sm text-text focus:outline-none focus:border-primary"
            />
          </div>
        </div>

        <div class="space-y-1.5">
          <label class="text-xs font-semibold text-text">Objetivo principal</label>
          <textarea
            v-model="trailAgent.objective"
            rows="4"
            placeholder="Atuar 24h como copiloto pedagógico e operacional da Taty's English Class..."
            class="w-full px-3.5 py-2.5 rounded-xl bg-input border border-border text-sm text-text leading-relaxed focus:outline-none focus:border-primary"
          />
        </div>

        <div class="space-y-1.5">
          <div class="flex items-center justify-between gap-2">
            <label class="text-xs font-semibold text-text">Níveis CEFR atendidos (todos os alunos)</label>
            <span class="text-[0.7rem] text-text-muted">Sem restrição de público-alvo</span>
          </div>
          <div class="flex flex-wrap gap-1.5 pt-0.5">
            <button
              v-for="lvl in ALL_CEFR"
              :key="lvl"
              type="button"
              @click="toggleLevel(lvl)"
              class="px-3.5 py-1.5 rounded-lg text-xs font-bold border transition-colors cursor-pointer"
              :class="
                trailAgent.cefr_levels.includes(lvl)
                  ? 'bg-primary text-white border-primary'
                  : 'bg-bg-secondary border-border text-text-muted hover:text-text'
              "
            >
              {{ lvl }}
            </button>
          </div>
        </div>
      </section>

      <!-- Modo de Exibição: Bonequinho Pop-Up (Exclusivo Taty & Programador) -->
      <section class="bg-surface border border-border rounded-2xl p-6 space-y-4">
        <div class="flex items-start justify-between gap-3 flex-wrap">
          <div class="flex items-center gap-3">
            <div class="w-9 h-9 rounded-xl bg-primarySoft dark:bg-bg-secondary text-primary flex items-center justify-center shrink-0">
              <MessageCircle class="w-4.5 h-4.5" />
            </div>
            <div>
              <h2 class="text-base font-display font-bold text-text">Pop-up flutuante</h2>
            </div>
          </div>

          <button
            v-if="trailAgent.floating_widget_mode === 'both' || trailAgent.floating_widget_mode === 'widget_only'"
            type="button"
            @click="emit('preview-floating-widget')"
            class="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-primarySoft dark:bg-bg-secondary border border-primary/30 text-xs font-bold text-primary hover:border-primary transition-colors cursor-pointer"
          >
            <Sparkles class="w-3.5 h-3.5" />
            Abrir pop-up agora
          </button>
        </div>

        <div class="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
          <button
            v-for="opt in WIDGET_MODE_OPTIONS"
            :key="opt.id"
            type="button"
            @click="selectWidgetMode(opt.id)"
            class="text-left p-3.5 rounded-xl border transition-all cursor-pointer space-y-1"
            :class="
              trailAgent.floating_widget_mode === opt.id
                ? 'border-primary bg-primarySoft/50 dark:bg-bg-secondary ring-1 ring-primary/30'
                : 'border-border bg-bg-secondary/40 hover:border-primary/40'
            "
          >
            <div class="text-xs font-bold text-text flex items-center justify-between gap-2">
              <span>{{ opt.title }}</span>
              <span
                v-if="trailAgent.floating_widget_mode === opt.id"
                class="w-2 h-2 rounded-full bg-primary shrink-0"
              />
            </div>
            <p class="text-[0.71rem] text-text-muted leading-snug">{{ opt.desc }}</p>
          </button>
        </div>
      </section>

      <!-- Pilar 2: Personalidade e Tom -->
      <section class="bg-surface border border-border rounded-2xl p-6 space-y-5">
        <div class="flex items-center gap-3">
          <div class="w-9 h-9 rounded-xl bg-primarySoft dark:bg-bg-secondary text-primary flex items-center justify-center shrink-0">
            <HeartHandshake class="w-4.5 h-4.5" />
          </div>
          <div>
            <h2 class="text-base font-display font-bold text-text">Personalidade e tom de voz</h2>
            <HelpDrawer title="Personalidade e tom de voz">
              <p>Como o Taty's Agent fala com você e com os alunos.</p>
            </HelpDrawer>
          </div>
        </div>

        <div class="space-y-1.5">
          <label class="text-xs font-semibold text-text">Estilo de comunicação</label>
          <textarea
            v-model="trailAgent.tone_style"
            rows="3"
            placeholder="Bem friendly, leve, próximo e proativo..."
            class="w-full px-3.5 py-2.5 rounded-xl bg-input border border-border text-sm text-text leading-relaxed focus:outline-none focus:border-primary"
          />
        </div>

        <div class="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <label
            class="flex items-start gap-3 p-3.5 rounded-xl border cursor-pointer transition-colors"
            :class="
              trailAgent.celebrate_progress
                ? 'border-primary/50 bg-primarySoft/50 dark:bg-bg-secondary'
                : 'border-border bg-bg-secondary/50'
            "
          >
            <input
              v-model="trailAgent.celebrate_progress"
              type="checkbox"
              class="mt-0.5 rounded border-border text-primary focus:ring-primary"
            />
            <div>
              <div class="text-xs font-bold text-text">Comemorar avanços</div>
              <p class="text-[0.72rem] text-text-muted mt-0.5">
                Celebra metas batidas, sequências e atividades concluídas.
              </p>
            </div>
          </label>

          <label
            class="flex items-start gap-3 p-3.5 rounded-xl border cursor-pointer transition-colors"
            :class="
              trailAgent.pt_fallback_when_stuck
                ? 'border-primary/50 bg-primarySoft/50 dark:bg-bg-secondary'
                : 'border-border bg-bg-secondary/50'
            "
          >
            <input
              v-model="trailAgent.pt_fallback_when_stuck"
              type="checkbox"
              class="mt-0.5 rounded border-border text-primary focus:ring-primary"
            />
            <div>
              <div class="text-xs font-bold text-text">Explicar em português quando travar</div>
              <p class="text-[0.72rem] text-text-muted mt-0.5">
                Mantém inglês no nível do aluno e usa português para destravar dúvidas.
              </p>
            </div>
          </label>
        </div>

        <div class="space-y-1.5 pt-1">
          <label class="text-xs font-semibold text-text">Instruções extras para a conversa com você (opcional)</label>
          <textarea
            :value="personaInstructions"
            @input="emit('update:personaInstructions', ($event.target as HTMLTextAreaElement).value)"
            rows="2"
            placeholder="Ex.: Sempre destaque flashcards que precisam de foto e traga resumos em tópicos curtos."
            class="w-full px-3.5 py-2.5 rounded-xl bg-input border border-border text-xs text-text leading-relaxed focus:outline-none focus:border-primary"
          />
        </div>
      </section>

      <!-- Cadência de Acompanhamento -->
      <section class="bg-surface border border-border rounded-2xl p-6 space-y-4">
        <div class="flex items-center gap-3">
          <div class="w-9 h-9 rounded-xl bg-primarySoft dark:bg-bg-secondary text-primary flex items-center justify-center shrink-0">
            <CalendarClock class="w-4.5 h-4.5" />
          </div>
          <div>
            <h2 class="text-base font-display font-bold text-text">Ritmo de Exams e relatório</h2>
            <HelpDrawer title="Ritmo de Exams e relatório">
              <p>Frequência das avaliações e gatilho para alertas de inatividade.</p>
            </HelpDrawer>
          </div>
        </div>

        <div class="grid grid-cols-1 sm:grid-cols-3 gap-4">
          <div class="space-y-1.5">
            <label class="text-xs font-semibold text-text">Ciclo de Exams</label>
            <select
              v-model="trailAgent.trail_rules.evaluation_cadence"
              class="w-full px-3 py-2.5 rounded-xl bg-input border border-border text-xs text-text focus:outline-none focus:border-primary"
            >
              <option value="monthly">Mensal</option>
              <option value="quarterly">Trimestral</option>
              <option value="biweekly">Quinzenal</option>
              <option value="weekly">Semanal</option>
            </select>
          </div>
          <div class="space-y-1.5">
            <label class="text-xs font-semibold text-text">Sinalizar sumidos após</label>
            <div class="flex items-center gap-2">
              <input
                v-model.number="trailAgent.trail_rules.inactivity_days_threshold"
                type="number"
                min="2"
                max="30"
                class="w-full px-3 py-2.5 rounded-xl bg-input border border-border text-xs text-text focus:outline-none focus:border-primary"
              />
              <span class="text-xs text-text-muted shrink-0">dias</span>
            </div>
          </div>
          <div class="space-y-1.5">
            <label class="text-xs font-semibold text-text">Dia do relatório pra Taty</label>
            <div class="flex items-center gap-2">
              <span class="text-xs text-text-muted shrink-0">Dia</span>
              <input
                v-model.number="trailAgent.trail_rules.monthly_report_day"
                type="number"
                min="1"
                max="28"
                class="w-full px-3 py-2.5 rounded-xl bg-input border border-border text-xs text-text focus:outline-none focus:border-primary"
              />
            </div>
          </div>
        </div>
      </section>
    </div>

    <!-- Right Column: 24h CEFR Orchestrator + Capabilities + Hard Guardrails -->
    <div class="lg:col-span-5 space-y-6">
      <!-- Orquestração Proativa 24h CEFR Materials -->
      <section class="bg-surface border border-primary/35 rounded-2xl p-6 space-y-4">
        <div class="flex items-start justify-between gap-3">
          <div class="flex items-center gap-2.5">
            <div class="w-9 h-9 rounded-xl bg-primarySoft dark:bg-bg-secondary text-primary flex items-center justify-center shrink-0">
              <Cpu class="w-4.5 h-4.5" />
            </div>
            <div>
              <h3 class="text-sm font-display font-bold text-text">Orquestração CEFR 24h</h3>
              <p class="text-[0.72rem] text-text-muted">
                {{ cefrReviewStatus?.schedule_label || 'Automático 24h (a cada 30 min + pós-geração)' }}
              </p>
            </div>
          </div>
          <label class="inline-flex items-center gap-1.5 text-xs font-bold text-text cursor-pointer shrink-0">
            <input
              v-model="trailAgent.proactive_cefr_review_enabled"
              type="checkbox"
              class="rounded border-border text-primary focus:ring-primary"
            />
            24h
          </label>
        </div>

        <p class="text-xs text-text-muted leading-relaxed">
          Melhora automaticamente flashcards e simulações gerados por IA em <strong>CEFR Materials</strong>
          (distratores, inglês natural e fila de fotos), protegendo sempre qualquer edição manual da Taty.
        </p>

        <div class="grid grid-cols-2 gap-2.5">
          <div class="rounded-xl bg-bg-secondary/70 border border-border p-3">
            <div class="text-[0.68rem] text-text-muted flex items-center gap-1">
              <ShieldCheck class="w-3 h-3 text-emerald-500" />
              Edições manuais protegidas
            </div>
            <div class="text-base font-display font-bold text-text mt-0.5">
              {{ cefrReviewStatus?.protected_manual_edits_count ?? 0 }}
            </div>
          </div>
          <div class="rounded-xl bg-bg-secondary/70 border border-border p-3">
            <div class="text-[0.68rem] text-text-muted">Última auditoria</div>
            <div class="text-xs font-bold text-text mt-1">
              {{ formatRunDate(cefrReviewStatus?.last_run_at) }}
            </div>
          </div>
        </div>

        <button
          type="button"
          @click="emit('run-cefr-review-now')"
          :disabled="isRunningCefrReview"
          class="w-full inline-flex items-center justify-center gap-2 px-4 py-2.5 rounded-xl bg-primary text-white text-xs font-bold hover:bg-primary-hover disabled:opacity-50 transition-colors cursor-pointer"
        >
          <Play class="w-3.5 h-3.5" />
          {{ isRunningCefrReview ? 'Iniciando revisão em segundo plano...' : 'Auditar e melhorar CEFR Materials agora' }}
        </button>
      </section>

      <!-- O que ele FAZ -->
      <section class="bg-surface border border-border rounded-2xl p-6 space-y-4">
        <div class="flex items-center gap-2.5">
          <CheckCircle2 class="w-5 h-5 text-emerald-600 dark:text-emerald-400 shrink-0" />
          <div>
            <h3 class="text-sm font-display font-bold text-text">O que o agente faz</h3>
            <p class="text-xs text-text-muted">Responsabilidades habilitadas no sistema.</p>
          </div>
        </div>

        <div class="space-y-2.5">
          <label
            v-for="item in CAPABILITY_ITEMS"
            :key="item.key"
            class="flex items-start gap-3 p-3 rounded-xl border transition-colors cursor-pointer"
            :class="
              trailAgent.capabilities[item.key]
                ? 'border-emerald-500/30 bg-emerald-50/50 dark:bg-emerald-950/20'
                : 'border-border bg-bg-secondary/40 opacity-75'
            "
          >
            <input
              v-model="trailAgent.capabilities[item.key]"
              type="checkbox"
              class="mt-0.5 rounded border-border text-emerald-600 focus:ring-emerald-500"
            />
            <div class="min-w-0">
              <div class="text-xs font-bold text-text">{{ item.title }}</div>
              <p class="text-[0.72rem] text-text-muted mt-0.5 leading-snug">{{ item.desc }}</p>
            </div>
          </label>
        </div>
      </section>

      <!-- O que ele NÃO FAZ (Limites fixos) -->
      <section class="bg-surface border border-rose-300/60 dark:border-rose-800/60 rounded-2xl p-6 space-y-4">
        <div class="flex items-center gap-2.5">
          <ShieldAlert class="w-5 h-5 text-rose-600 dark:text-rose-400 shrink-0" />
          <div>
            <h3 class="text-sm font-display font-bold text-text">Limites e governança da Taty</h3>
            <p class="text-xs text-text-muted">Decisões que ficam 100% no seu controle.</p>
          </div>
        </div>

        <div class="space-y-2.5">
          <div class="p-3.5 rounded-xl bg-rose-50/70 dark:bg-rose-950/25 border border-rose-200 dark:border-rose-900/60 space-y-1">
            <div class="flex items-center justify-between gap-2">
              <span class="text-xs font-bold text-rose-900 dark:text-rose-200">Exams aguardam sua verificação e liberação</span>
              <span class="px-2 py-0.5 rounded-full text-[0.65rem] font-bold bg-rose-200/80 dark:bg-rose-900 text-rose-800 dark:text-rose-200">
                Obrigatório
              </span>
            </div>
            <p class="text-[0.72rem] text-rose-800/90 dark:text-rose-200/80 leading-snug">
              O agente prepara questões, mas só você revisa e libera cada prova para o aluno.
            </p>
          </div>

          <div class="p-3.5 rounded-xl bg-rose-50/70 dark:bg-rose-950/25 border border-rose-200 dark:border-rose-900/60 space-y-1">
            <div class="flex items-center justify-between gap-2">
              <span class="text-xs font-bold text-rose-900 dark:text-rose-200">Learning Trails manuais + edições protegidas</span>
              <span class="px-2 py-0.5 rounded-full text-[0.65rem] font-bold bg-rose-200/80 dark:bg-rose-900 text-rose-800 dark:text-rose-200">
                Protegido
              </span>
            </div>
            <p class="text-[0.72rem] text-rose-800/90 dark:text-rose-200/80 leading-snug">
              O agente dá sugestões em tempo real sem sobrescrever suas trilhas nem edições manuais de CEFR Materials.
            </p>
          </div>

          <div class="p-3.5 rounded-xl bg-rose-50/70 dark:bg-rose-950/25 border border-rose-200 dark:border-rose-900/60 space-y-1">
            <div class="flex items-center justify-between gap-2">
              <span class="text-xs font-bold text-rose-900 dark:text-rose-200">Não muda nível CEFR nem fala de pagamento</span>
              <span class="px-2 py-0.5 rounded-full text-[0.65rem] font-bold bg-rose-200/80 dark:bg-rose-900 text-rose-800 dark:text-rose-200">
                Bloqueado
              </span>
            </div>
            <p class="text-[0.72rem] text-rose-800/90 dark:text-rose-200/80 leading-snug">
              Sem acesso a dados financeiros; mudanças de nível são apenas sinalizadas no relatório mensal.
            </p>
          </div>

          <label class="flex items-start gap-3 p-3.5 rounded-xl border border-border bg-bg-secondary/50 cursor-pointer">
            <input
              v-model="trailAgent.guardrails.require_teacher_review_for_new_content"
              type="checkbox"
              class="mt-0.5 rounded border-border text-primary focus:ring-primary"
            />
            <div>
              <div class="text-xs font-bold text-text">Manter novos materiais em rascunho</div>
              <p class="text-[0.72rem] text-text-muted mt-0.5 leading-snug">
                Conteúdos criados pelo agente aguardam sua conferência antes de aparecerem para os alunos.
              </p>
            </div>
          </label>
        </div>
      </section>
    </div>
  </div>
</template>
