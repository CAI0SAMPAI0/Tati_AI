<script setup lang="ts">
import { Loader2 } from 'lucide-vue-next';
defineProps<{ loading?: boolean; disabled?: boolean }>();
</script>
<template>
  <button type="button" :disabled="loading || disabled" :aria-busy="loading"
    class="inline-flex items-center justify-center gap-1.5 cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed">
    <Loader2 v-if="loading" class="w-4 h-4 animate-spin" />
    <slot />
  </button>
</template>
