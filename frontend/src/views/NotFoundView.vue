<script setup lang="ts">
import { useRouter } from 'vue-router';
import { ArrowLeft } from 'lucide-vue-next';
import Button from '@/components/ui/Button.vue';

const router = useRouter();
</script>

<template>
  <div class="min-h-[75vh] flex flex-col items-center justify-center p-6 text-center tati-page-enter">
    <div class="max-w-md w-full rounded-3xl border border-border bg-surface p-8 sm:p-10 shadow-lg space-y-4">
      <div class="inline-flex items-center justify-center px-4 py-1.5 rounded-full bg-primary/10 border border-primary/20 text-primary text-xs font-extrabold tracking-widest uppercase">
        Erro 404
      </div>
      <h1 class="font-display text-5xl sm:text-6xl font-extrabold text-primary">404</h1>
      <h2 class="text-xl font-display font-bold text-text">Page Not Found</h2>
      <p class="text-xs sm:text-sm text-text-muted leading-relaxed">
        The page you're looking for doesn't exist or has been moved.
      </p>
      <div class="pt-2 flex justify-center">
        <Button @click="router.push('/chat')">
          <ArrowLeft class="w-4 h-4 mr-2" />
          <span>Back to Chat</span>
        </Button>
      </div>
    </div>
  </div>
</template>

