<script setup lang="ts">
import { RouterLink } from 'vue-router';
import { Crown, ArrowLeft } from 'lucide-vue-next';
import PlansView from '@/views/plans/PlansView.vue';
</script>

<template>
  <div class="min-h-screen bg-bg text-text flex flex-col">
    <header class="h-16 px-4 md:px-8 flex items-center justify-between border-b border-border bg-surface/80 backdrop-blur-md sticky top-0 z-40">
      <div class="flex items-center gap-3">
        <div class="w-9 h-9 rounded-xl bg-primary/15 text-primary flex items-center justify-center shadow-sm">
          <Crown :size="18" />
        </div>
        <div>
          <h1 class="text-sm font-display font-bold text-text leading-tight">Planos & Assinatura</h1>
          <p class="text-[0.65rem] text-text-muted font-bold uppercase tracking-widest">Teacher Tati AI</p>
        </div>
      </div>

      <RouterLink
        to="/chat"
        class="inline-flex items-center gap-2 px-3 py-1.5 rounded-xl border border-border text-text-muted hover:text-primary hover:border-primary/40 transition-all text-xs font-bold"
      >
        <ArrowLeft :size="14" />
        <span>Voltar ao Chat</span>
      </RouterLink>
    </header>

    <main class="flex-1 overflow-y-auto">
      <PlansView />
    </main>
  </div>
</template>
