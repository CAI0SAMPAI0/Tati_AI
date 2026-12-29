<script setup lang="ts">
import { ref } from 'vue';
defineProps<{ title: string }>();
const open = ref(false);
</script>
<template>
  <button type="button" class="text-xs font-semibold text-text-muted hover:text-primary underline underline-offset-4 cursor-pointer" @click="open = true">
    Como funciona?
  </button>
  <Teleport to="body">
    <div v-if="open" class="fixed inset-0 z-[200] flex justify-end bg-black/60" @click.self="open = false">
      <aside role="dialog" aria-modal="true" class="w-full max-w-sm h-full overflow-y-auto bg-surface border-l border-border p-6 space-y-4 text-sm text-text">
        <div class="flex items-center justify-between gap-3">
          <h2 class="font-bold">{{ title }}</h2>
          <button type="button" class="text-text-muted cursor-pointer" @click="open = false">Fechar</button>
        </div>
        <slot />
      </aside>
    </div>
  </Teleport>
</template>
