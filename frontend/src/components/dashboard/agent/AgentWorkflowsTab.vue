<script setup lang="ts">
import HelpDrawer from '@/components/ui/HelpDrawer.vue';
import { Lock, Users, Clock, Sparkles, Compass, Inbox, Plug } from 'lucide-vue-next';

defineProps<{
  calendarConfigured: boolean;
}>();

const emit = defineEmits<{
  (e: 'open-approvals'): void;
  (e: 'open-connections'): void;
  (e: 'approval-created'): void;
}>();
</script>

<template>
  <section class="bg-surface border border-border rounded-2xl p-8 md:p-10 text-center space-y-6">
    <div class="inline-flex items-center gap-2 px-3.5 py-1.5 rounded-full bg-amber-100 dark:bg-amber-900/40 text-amber-800 dark:text-amber-200 text-xs font-extrabold uppercase tracking-wider">
      <Lock class="w-3.5 h-3.5" />
      Em desenvolvimento
    </div>

    <div class="max-w-xl mx-auto space-y-2.5">
      <h2 class="text-xl font-display font-bold text-text">
        Assistente de Aulas (Individual &amp; Grupos)
      </h2>
      <HelpDrawer title="Assistente de Aulas (Individual &amp; Grupos)">
        <p>Esta seção está temporariamente bloqueada enquanto estruturamos o suporte completo tanto para
        <strong class="text-text">aulas individuais</strong> quanto para <strong class="text-text">turmas / grupos de alunos</strong>.</p>
      </HelpDrawer>
    </div>

    <div class="grid grid-cols-1 sm:grid-cols-3 gap-3 max-w-2xl mx-auto text-left">
      <div class="rounded-xl border border-border bg-bg-secondary/50 p-4 space-y-1.5 opacity-80">
        <div class="flex items-center gap-2 text-xs font-bold text-text">
          <Clock class="w-4 h-4 text-primary" />
          Briefing Pré-aula (1 min)
        </div>
        <p class="text-[0.72rem] text-text-muted leading-relaxed">
          Resumo automático por aluno ou turma inteira antes de entrar em aula.
        </p>
      </div>

      <div class="rounded-xl border border-border bg-bg-secondary/50 p-4 space-y-1.5 opacity-80">
        <div class="flex items-center gap-2 text-xs font-bold text-text">
          <Sparkles class="w-4 h-4 text-primary" />
          Pós-aula em 30s
        </div>
        <p class="text-[0.72rem] text-text-muted leading-relaxed">
          Gera flashcards, simulações e resumo pós-aula para 1 aluno ou grupo de uma vez.
        </p>
      </div>

      <div class="rounded-xl border border-border bg-bg-secondary/50 p-4 space-y-1.5 opacity-80">
        <div class="flex items-center gap-2 text-xs font-bold text-text">
          <Compass class="w-4 h-4 text-primary" />
          Trilhas &amp; Objetivos
        </div>
        <p class="text-[0.72rem] text-text-muted leading-relaxed">
          Co-criação de trilhas e metas semanais adaptadas para individuais e grupos.
        </p>
      </div>
    </div>

    <div class="flex items-center justify-center gap-2 text-[0.75rem] text-text-muted">
      <Users class="w-4 h-4 text-primary shrink-0" />
      <span>Enquanto isso, você já pode pedir tudo diretamente no chat do <strong>Taty's Agent</strong> e aprovar na Inbox.</span>
    </div>

    <div class="flex flex-wrap items-center justify-center gap-3 pt-1">
      <button
        type="button"
        @click="emit('open-approvals')"
        class="inline-flex items-center gap-2 px-4 py-2.5 rounded-xl bg-primary text-white text-xs font-bold hover:bg-primary-hover transition-colors cursor-pointer"
      >
        <Inbox class="w-4 h-4" />
        Ir para Inbox de Aprovações
      </button>
      <button
        type="button"
        @click="emit('open-connections')"
        class="inline-flex items-center gap-2 px-4 py-2.5 rounded-xl border border-border bg-bg-secondary text-text text-xs font-bold hover:border-primary transition-colors cursor-pointer"
      >
        <Plug class="w-4 h-4" />
        Ver Conexões &amp; Manual
      </button>
    </div>
  </section>
</template>
