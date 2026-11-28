<script setup lang="ts">
import { ref, computed, onMounted, onUnmounted, watch } from 'vue';
import {
  ExternalLink,
  Camera,
  Upload,
  CheckCircle2,
  Clock,
  AlertCircle,
  Loader2,
  Trash2,
  ShieldCheck,
  CheckSquare,
  Keyboard,
  Mic,
} from 'lucide-vue-next';
import { apiPost } from '@/api/client';
import { ENDPOINTS } from '@/api/endpoints';
import { useToast } from '@/composables/useToast';

const props = defineProps<{
  activity: {
    id?: string;
    slug?: string;
    title: string;
    url: string;
    wordwall_url?: string;
    level?: string;
    category?: string;
    source?: string;
    modes?: {
      choice: string;
      typing: string;
      karaoke: string;
    };
    trail_phase_id?: string;
    trail_step_id?: string;
  };
  sourceName: string;
  targetUrl: string;
  minSecondsDefault?: number;
}>();

const emit = defineEmits<{
  (e: 'verified', payload: any): void;
  (e: 'pendingReview', payload: any): void;
}>();

const toast = useToast();

const attemptId = ref('');
const hasOpenedLink = ref(false);
const remainingSeconds = ref(props.minSecondsDefault ?? 45);
const minSecondsRequired = ref(props.minSecondsDefault ?? 45);
const isStarting = ref(false);

const selectedFile = ref<File | null>(null);
const previewUrl = ref('');
const isUploading = ref(false);
const aiFeedback = ref<{
  status: 'verified' | 'pending_review' | 'rejected';
  reason: string;
  score?: number | null;
  confidence?: number;
  xp_earned?: number;
} | null>(null);

const fileInputRef = ref<HTMLInputElement | null>(null);
let countdownTimer: ReturnType<typeof setInterval> | null = null;

function stopTimer() {
  if (countdownTimer) {
    clearInterval(countdownTimer);
    countdownTimer = null;
  }
}

function startCountdown(seconds: number) {
  stopTimer();
  remainingSeconds.value = Math.max(0, seconds);
  if (remainingSeconds.value <= 0) return;
  countdownTimer = setInterval(() => {
    if (remainingSeconds.value > 0) {
      remainingSeconds.value -= 1;
    } else {
      stopTimer();
    }
  }, 1000);
}

async function handleOpenExternal(overrideUrl?: string) {
  const openUrl = overrideUrl || props.targetUrl;
  if (openUrl) {
    window.open(openUrl, '_blank', 'noopener,noreferrer');
  }
  isStarting.value = true;
  try {
    const res = await apiPost<any>(ENDPOINTS.ACTIVITIES_VERIFY_START, {
      activity_key: props.targetUrl || props.activity.url || props.activity.id || '',
      url: props.targetUrl || props.activity.url || '',
      activity_type: props.activity.category || 'exercise',
      title: props.activity.title || '',
      level: props.activity.level || 'A1',
      method: 'screenshot_ai',
      trail_phase_id: props.activity.trail_phase_id || '',
      trail_step_id: props.activity.trail_step_id || '',
    });
    attemptId.value = res?.attempt_id || '';
    hasOpenedLink.value = true;
    minSecondsRequired.value = Number(res?.min_seconds_required ?? props.minSecondsDefault ?? 45);
    startCountdown(Number(res?.remaining_seconds ?? minSecondsRequired.value));
  } catch (err: any) {
    toast.error(err?.message || 'Erro ao iniciar rastreamento da atividade.');
  } finally {
    isStarting.value = false;
  }
}

function setProofFile(file: File | null) {
  if (previewUrl.value) {
    URL.revokeObjectURL(previewUrl.value);
    previewUrl.value = '';
  }
  if (!file) {
    selectedFile.value = null;
    return;
  }
  if (!file.type.startsWith('image/')) {
    toast.error('Selecione uma imagem válida (PNG, JPG ou WEBP).');
    return;
  }
  if (file.size > 8 * 1024 * 1024) {
    toast.error('A imagem deve ter no máximo 8 MB.');
    return;
  }
  selectedFile.value = file;
  previewUrl.value = URL.createObjectURL(file);
  aiFeedback.value = null;
}

function onFileChange(e: Event) {
  const input = e.target as HTMLInputElement;
  const f = input.files?.[0] || null;
  setProofFile(f);
  if (input) input.value = '';
}

function handlePaste(e: ClipboardEvent) {
  const items = e.clipboardData?.items;
  if (!items) return;
  for (let i = 0; i < items.length; i++) {
    const item = items[i];
    if (item.type.startsWith('image/')) {
      const f = item.getAsFile();
      if (f) {
        e.preventDefault();
        setProofFile(f);
        toast.success('Print colado com sucesso!');
        break;
      }
    }
  }
}

const canSubmitProof = computed(
  () => hasOpenedLink.value && remainingSeconds.value <= 0 && Boolean(selectedFile.value) && !isUploading.value
);

async function handleSubmitProof() {
  if (!selectedFile.value || isUploading.value) return;
  if (!hasOpenedLink.value) {
    toast.error('Abra primeiro a atividade no passo 1.');
    return;
  }
  if (remainingSeconds.value > 0) {
    toast.error(`Aguarde mais ${remainingSeconds.value}s enquanto realiza a atividade.`);
    return;
  }

  isUploading.value = true;
  aiFeedback.value = null;
  try {
    const fd = new FormData();
    fd.append('file', selectedFile.value, selectedFile.value.name || 'proof.png');
    fd.append('attempt_id', attemptId.value);
    fd.append('activity_key', props.targetUrl || props.activity.url || props.activity.id || '');
    fd.append('url', props.targetUrl || props.activity.url || '');
    fd.append('activity_type', props.activity.category || 'exercise');
    fd.append('title', props.activity.title || '');
    fd.append('level', props.activity.level || 'A1');
    fd.append('trail_phase_id', props.activity.trail_phase_id || '');
    fd.append('trail_step_id', props.activity.trail_step_id || '');

    const res = await apiPost<any>(ENDPOINTS.ACTIVITIES_VERIFY_PROOF, fd, {
      timeoutMs: 45000,
    });

    if (res?.verification_status === 'verified') {
      aiFeedback.value = {
        status: 'verified',
        reason: res.reason || 'Comprovante aprovado pela IA!',
        score: res.extracted_score,
        confidence: res.confidence,
        xp_earned: res.xp_earned ?? 25,
      };
      toast.success(`Comprovante verificado! +${res.xp_earned ?? 25} XP 🎉`);
      emit('verified', res);
    } else if (res?.verification_status === 'pending_review') {
      aiFeedback.value = {
        status: 'pending_review',
        reason: res.reason || 'Print encaminhado para revisão rápida da Professora Tatiana.',
        score: res.extracted_score,
        confidence: res.confidence,
      };
      toast.success('Print enviado para revisão da Professora Tatiana!');
      emit('pendingReview', res);
    } else {
      aiFeedback.value = {
        status: 'rejected',
        reason: res?.reason || 'Print não validado. Envie uma captura mostrando o exercício finalizado e a pontuação.',
        confidence: res?.confidence,
      };
      toast.error(aiFeedback.value.reason);
    }
  } catch (err: any) {
    toast.error(err?.message || 'Não foi possível verificar o comprovante.');
  } finally {
    isUploading.value = false;
  }
}

watch(
  () => props.targetUrl,
  () => {
    stopTimer();
    hasOpenedLink.value = false;
    attemptId.value = '';
    setProofFile(null);
    aiFeedback.value = null;
  }
);

onMounted(() => {
  window.addEventListener('paste', handlePaste);
});

onUnmounted(() => {
  stopTimer();
  window.removeEventListener('paste', handlePaste);
  if (previewUrl.value) URL.revokeObjectURL(previewUrl.value);
});
</script>

<template>
  <div class="space-y-4">
    <!-- Info Banner -->
    <div class="p-3.5 rounded-2xl bg-primary/5 border border-primary/20 flex items-start gap-2.5 text-xs">
      <ShieldCheck class="w-4 h-4 text-primary shrink-0 mt-0.5" />
      <p class="text-text-muted leading-relaxed">
        <strong class="text-text">Modo Comprovante (IA Vision):</strong> faça a atividade no site externo, tire um print da tela final mostrando sua <strong>pontuação / resultado</strong> e cole (<kbd class="px-1 py-0.5 rounded bg-surface border border-border text-[0.65rem]">Ctrl+V</kbd>) ou envie da galeria do celular.
      </p>
    </div>

    <!-- Step 1: Open Activity -->
    <div class="p-4 rounded-2xl bg-bg border border-border space-y-3">
      <div class="flex items-center justify-between gap-2">
        <span class="text-xs font-black uppercase tracking-wider text-text">
          Passo 1 · Abrir Atividade em {{ sourceName }}
        </span>
        <span
          v-if="hasOpenedLink"
          class="text-[0.65rem] font-bold px-2 py-0.5 rounded-full bg-success/15 text-success"
        >
          Link aberto ✓
        </span>
      </div>

      <!-- LingoClip 3 modes -->
      <div v-if="activity.modes" class="grid grid-cols-1 sm:grid-cols-3 gap-2.5">
        <button
          type="button"
          @click="handleOpenExternal(activity.modes.choice || `https://lingoclip.app/lyrics/${activity.id}?mode=mc&level=b1#game/level`)"
          class="flex flex-col items-center justify-center p-3 rounded-2xl bg-surface hover:bg-primary/5 hover:border-primary/40 border border-border transition-all text-center group cursor-pointer"
        >
          <div class="w-8 h-8 rounded-xl bg-primary/10 text-primary flex items-center justify-center mb-1.5">
            <CheckSquare class="w-4 h-4" />
          </div>
          <span class="text-xs font-bold text-text">Multiple Choice</span>
          <span class="text-[0.65rem] text-text-muted mt-0.5">Quiz mode</span>
        </button>

        <button
          type="button"
          @click="handleOpenExternal(activity.modes.typing || `https://lingoclip.app/lyrics/${activity.id}?mode=tp&level=b1#game/level`)"
          class="flex flex-col items-center justify-center p-3 rounded-2xl bg-surface hover:bg-primary/5 hover:border-primary/40 border border-border transition-all text-center group cursor-pointer"
        >
          <div class="w-8 h-8 rounded-xl bg-primary/10 text-primary flex items-center justify-center mb-1.5">
            <Keyboard class="w-4 h-4" />
          </div>
          <span class="text-xs font-bold text-text">Typing</span>
          <span class="text-[0.65rem] text-text-muted mt-0.5">Fill in the blanks</span>
        </button>

        <button
          type="button"
          @click="handleOpenExternal(activity.modes.karaoke || `https://lingoclip.app/lyrics/${activity.id}#game`)"
          class="flex flex-col items-center justify-center p-3 rounded-2xl bg-surface hover:bg-primary/5 hover:border-primary/40 border border-border transition-all text-center group cursor-pointer"
        >
          <div class="w-8 h-8 rounded-xl bg-primary/10 text-primary flex items-center justify-center mb-1.5">
            <Mic class="w-4 h-4" />
          </div>
          <span class="text-xs font-bold text-text">Karaoke</span>
          <span class="text-[0.65rem] text-text-muted mt-0.5">Sing along</span>
        </button>
      </div>

      <!-- Standard External Open Button -->
      <button
        v-else
        type="button"
        @click="handleOpenExternal()"
        :disabled="isStarting"
        class="w-full flex items-center justify-center gap-2 py-3 px-5 rounded-xl bg-primary hover:bg-primary-hover text-white font-bold text-sm transition-all shadow-sm cursor-pointer"
      >
        <Loader2 v-if="isStarting" class="w-4 h-4 animate-spin" />
        <ExternalLink v-else class="w-4 h-4" />
        <span>1. Abrir em {{ sourceName }}</span>
      </button>

      <!-- Server-backed timer badge -->
      <div
        v-if="hasOpenedLink && remainingSeconds > 0"
        class="flex items-center justify-center gap-2 py-2 px-3 rounded-xl bg-warning/10 border border-warning/30 text-warning text-xs font-bold"
      >
        <Clock class="w-4 h-4 animate-pulse shrink-0" />
        <span>Realize a atividade no site... envio de print libera em {{ remainingSeconds }}s</span>
      </div>
      <div
        v-else-if="hasOpenedLink && remainingSeconds <= 0"
        class="flex items-center justify-center gap-2 py-2 px-3 rounded-xl bg-success/10 border border-success/30 text-success text-xs font-bold"
      >
        <CheckCircle2 class="w-4 h-4 shrink-0" />
        <span>Tempo mínimo atingido! Envie o print da tela final abaixo.</span>
      </div>
    </div>

    <!-- Step 2: Upload / Paste Screenshot -->
    <div
      class="p-4 rounded-2xl bg-bg border border-border space-y-3 transition-opacity"
      :class="!hasOpenedLink ? 'opacity-60' : ''"
    >
      <div class="flex items-center justify-between gap-2">
        <span class="text-xs font-black uppercase tracking-wider text-text">
          Passo 2 · Enviar Print do Resultado Final
        </span>
        <span class="text-[0.65rem] text-text-muted">PNG, JPG ou WEBP · Ctrl+V ou Galeria</span>
      </div>

      <input
        ref="fileInputRef"
        type="file"
        accept="image/*"
        class="hidden"
        @change="onFileChange"
      />

      <!-- Empty dropzone / Mobile camera-gallery button -->
      <div
        v-if="!previewUrl"
        @click="fileInputRef?.click()"
        class="border-2 border-dashed border-border hover:border-primary/60 rounded-2xl p-6 text-center cursor-pointer transition-colors bg-surface/50 space-y-2"
      >
        <div class="w-11 h-11 rounded-2xl bg-primary/10 text-primary flex items-center justify-center mx-auto">
          <Camera class="w-5 h-5" />
        </div>
        <p class="text-xs sm:text-sm font-bold text-text">
          Toque para escolher o print da galeria ou cole aqui (Ctrl+V)
        </p>
        <p class="text-[0.7rem] text-text-muted">
          O print deve mostrar o nome do site/exercício e sua pontuação final (ex.: Score 8/10).
        </p>
      </div>

      <!-- Preview -->
      <div v-else class="space-y-2.5">
        <div class="relative rounded-2xl overflow-hidden border border-border bg-black/5 max-h-60 flex items-center justify-center">
          <img :src="previewUrl" alt="Comprovante da atividade" class="max-h-60 w-auto object-contain" />
          <button
            type="button"
            @click="setProofFile(null)"
            class="absolute top-2 right-2 p-2 rounded-xl bg-black/70 text-white hover:bg-danger transition-colors cursor-pointer"
            title="Remover print"
          >
            <Trash2 class="w-4 h-4" />
          </button>
        </div>
      </div>

      <!-- AI Verdict Feedback -->
      <div
        v-if="aiFeedback"
        class="p-3.5 rounded-2xl border flex items-start gap-2.5 text-xs"
        :class="
          aiFeedback.status === 'verified'
            ? 'bg-success/10 border-success/30 text-success'
            : aiFeedback.status === 'pending_review'
            ? 'bg-warning/10 border-warning/30 text-warning'
            : 'bg-danger/10 border-danger/30 text-danger'
        "
      >
        <CheckCircle2 v-if="aiFeedback.status === 'verified'" class="w-4 h-4 shrink-0 mt-0.5" />
        <Clock v-else-if="aiFeedback.status === 'pending_review'" class="w-4 h-4 shrink-0 mt-0.5" />
        <AlertCircle v-else class="w-4 h-4 shrink-0 mt-0.5" />
        <div class="space-y-0.5">
          <p class="font-black">
            <template v-if="aiFeedback.status === 'verified'">
              Comprovante Aprovado! {{ aiFeedback.score ? `Nota ${aiFeedback.score}%` : '' }} (+{{ aiFeedback.xp_earned ?? 25 }} XP)
            </template>
            <template v-else-if="aiFeedback.status === 'pending_review'">
              Enviado para Revisão da Professora Tatiana
            </template>
            <template v-else>
              Comprovante Não Validado
            </template>
          </p>
          <p class="text-text-muted leading-snug">{{ aiFeedback.reason }}</p>
        </div>
      </div>

      <!-- Submit Button -->
      <button
        type="button"
        @click="handleSubmitProof"
        :disabled="!canSubmitProof"
        class="w-full py-3 px-5 rounded-2xl font-bold text-sm transition-all flex items-center justify-center gap-2"
        :class="
          canSubmitProof
            ? 'bg-success text-white hover:bg-success/90 shadow-md shadow-success/20 cursor-pointer'
            : 'bg-surface border border-border text-text-subtle cursor-not-allowed'
        "
      >
        <Loader2 v-if="isUploading" class="w-4 h-4 animate-spin" />
        <Upload v-else class="w-4 h-4" />
        <span>
          {{
            isUploading
              ? 'Analisando comprovante com IA Vision...'
              : !hasOpenedLink
              ? 'Abra o link no Passo 1 primeiro'
              : remainingSeconds > 0
              ? `Aguarde ${remainingSeconds}s para enviar`
              : !selectedFile
              ? 'Selecione ou cole o print acima'
              : '2. Verificar Comprovante com IA (+25 XP)'
          }}
        </span>
      </button>
    </div>
  </div>
</template>
