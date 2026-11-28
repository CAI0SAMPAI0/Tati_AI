<script setup lang="ts">
import { ref, computed, watch, onMounted, onUnmounted } from 'vue';
import {
  CheckCircle2,
  XCircle,
  Loader2,
  BookOpen,
  Headphones,
  Sparkles,
  RotateCcw,
  AlertTriangle,
  ChevronDown,
  ChevronUp,
  Camera,
  Volume2,
  Square,
} from 'lucide-vue-next';
import { apiPost } from '@/api/client';
import { ENDPOINTS } from '@/api/endpoints';
import { useToast } from '@/composables/useToast';
import { useTTS } from '@/composables/useTTS';

interface NativeQuestion {
  id: string;
  number: number;
  question: string;
  input_type: 'mcq' | 'select' | 'fill_blank' | string;
  options: string[];
}

interface NativeExerciseTab {
  tab_index: number;
  tab_label: string;
  instructions: string;
  questions: NativeQuestion[];
}

const props = defineProps<{
  activity: {
    id?: string;
    slug?: string;
    title: string;
    url: string;
    level?: string;
    category?: string;
    trail_phase_id?: string;
    trail_step_id?: string;
  };
}>();

const emit = defineEmits<{
  (e: 'verified', payload: any): void;
  (e: 'fallbackToProof'): void;
}>();

const toast = useToast();
const { speak, stop: stopSpeaking, isPlaying: isSpeaking } = useTTS();

const isLoading = ref(false);
const isSubmitting = ref(false);
const loadError = ref('');
const fallbackSuggested = ref(false);

const attemptId = ref('');
const readingText = ref('');
const audioEmbedUrl = ref('');
const audioText = ref('');
const showAudioTranscript = ref(false);
const explanationText = ref('');
const showExplanation = ref(false);
const showReading = ref(true);
const exercises = ref<NativeExerciseTab[]>([]);
const activeTabIndex = ref(0);
const minPassingScore = ref(70);

const answers = ref<Record<string, string>>({});
const submitResult = ref<any | null>(null);

const allQuestions = computed(() =>
  exercises.value.flatMap((ex) => ex.questions || [])
);

const totalQuestions = computed(() => allQuestions.value.length);

const answeredCount = computed(() =>
  allQuestions.value.filter((q) => String(answers.value[q.id] || '').trim().length > 0).length
);

const allAnswered = computed(
  () => totalQuestions.value > 0 && answeredCount.value === totalQuestions.value
);

const currentExercise = computed(() => exercises.value[activeTabIndex.value] || null);

const resultByQuestionId = computed<Record<string, any>>(() => {
  const map: Record<string, any> = {};
  if (Array.isArray(submitResult.value?.results)) {
    for (const r of submitResult.value.results) {
      map[r.id] = r;
    }
  }
  return map;
});

function getTabAnsweredCount(ex: NativeExerciseTab): number {
  return (ex.questions || []).filter((q) => String(answers.value[q.id] || '').trim().length > 0).length;
}

const isAudioDirectFile = computed(() =>
  /\.(mp3|ogg|wav|m4a)(\?|$)/i.test(audioEmbedUrl.value)
);

async function loadExercise(forceRefresh = false) {
  if (!props.activity?.url) return;
  isLoading.value = true;
  loadError.value = '';
  fallbackSuggested.value = false;
  submitResult.value = null;
  answers.value = {};
  activeTabIndex.value = 0;

  try {
    const res = await apiPost<any>(
      ENDPOINTS.ACTIVITIES_VERIFY_NATIVE_CONTENT,
      {
        url: props.activity.url,
        category: props.activity.category || 'grammar',
        level: props.activity.level || 'A1',
        title: props.activity.title || '',
        slug: props.activity.slug || '',
        force_refresh: forceRefresh,
        trail_phase_id: props.activity.trail_phase_id || '',
        trail_step_id: props.activity.trail_step_id || '',
      },
      { timeoutMs: 70000 }
    );

    if (!res?.ok) {
      loadError.value = res?.error || 'Não foi possível carregar o exercício dentro do sistema.';
      fallbackSuggested.value = Boolean(res?.fallback_to_proof);
      return;
    }

    attemptId.value = res.attempt_id || '';
    readingText.value = res.reading_text || '';
    audioEmbedUrl.value = res.audio_embed_url || '';
    audioText.value = res.audio_text || '';
    showAudioTranscript.value = false;
    explanationText.value = res.explanation_text || '';
    exercises.value = Array.isArray(res.exercises) ? res.exercises : [];
    minPassingScore.value = Number(res.min_passing_score || 70);
  } catch (err: any) {
    loadError.value = err?.message || 'Erro ao carregar os exercícios desta atividade.';
    fallbackSuggested.value = true;
  } finally {
    isLoading.value = false;
  }
}

async function handleSubmit() {
  if (!allAnswered.value || isSubmitting.value || !attemptId.value) return;
  isSubmitting.value = true;
  try {
    const res = await apiPost<any>(ENDPOINTS.ACTIVITIES_VERIFY_NATIVE_SUBMIT, {
      attempt_id: attemptId.value,
      answers: answers.value,
    });
    submitResult.value = res;
    if (res?.passed) {
      toast.success(res.message || `Atividade concluída! +${res.xp_earned ?? 25} XP 🎉`);
      emit('verified', res);
    } else {
      toast.error(res?.message || 'Revise as questões erradas e tente novamente!');
    }
  } catch (err: any) {
    toast.error(err?.message || 'Erro ao corrigir respostas.');
  } finally {
    isSubmitting.value = false;
  }
}

function handleRetryWrongOnly() {
  if (!submitResult.value) return;
  const wrongIds = new Set(
    (submitResult.value.results || []).filter((r: any) => !r.is_correct).map((r: any) => r.id)
  );
  const nextAnswers: Record<string, string> = { ...answers.value };
  wrongIds.forEach((id: any) => {
    nextAnswers[id] = '';
  });
  answers.value = nextAnswers;
  submitResult.value = null;
}

watch(
  () => props.activity?.url,
  () => {
    loadExercise(false);
  }
);

onMounted(() => {
  loadExercise(false);
});

onUnmounted(() => {
  stopSpeaking();
});
</script>

<template>
  <div class="space-y-4">
    <!-- Loading State -->
    <div v-if="isLoading" class="py-12 px-4 text-center space-y-3 bg-bg/60 rounded-2xl border border-border">
      <Loader2 class="w-8 h-8 animate-spin text-primary mx-auto" />
      <div>
        <p class="text-sm font-bold text-text">Preparando exercício interativo dentro do Tati_AI...</p>
        <p class="text-xs text-text-muted mt-1">
          Na primeira abertura desta atividade, extraimos todas as abas e questões (leva poucos segundos e depois fica em cache).
        </p>
      </div>
    </div>

    <!-- Error / Fallback State -->
    <div
      v-else-if="loadError"
      class="p-5 rounded-2xl bg-warning/10 border border-warning/30 space-y-3 text-center"
    >
      <AlertTriangle class="w-8 h-8 text-warning mx-auto" />
      <p class="text-sm font-bold text-text">{{ loadError }}</p>
      <div class="flex flex-wrap items-center justify-center gap-2 pt-1">
        <button
          type="button"
          @click="loadExercise(true)"
          class="px-4 py-2 rounded-xl text-xs font-bold bg-surface border border-border hover:bg-surface-hover text-text cursor-pointer"
        >
          Tentar carregar novamente
        </button>
        <button
          v-if="fallbackSuggested"
          type="button"
          @click="emit('fallbackToProof')"
          class="px-4 py-2 rounded-xl text-xs font-bold bg-primary text-white hover:bg-primary-hover flex items-center gap-1.5 cursor-pointer"
        >
          <Camera class="w-3.5 h-3.5" />
          <span>Usar Modo Site Externo + Print</span>
        </button>
      </div>
    </div>

    <!-- Interactive Exercise Content -->
    <template v-else-if="exercises.length > 0">
      <!-- Info Header -->
      <div class="flex flex-wrap items-center justify-between gap-2 p-3 rounded-2xl bg-primary/5 border border-primary/20">
        <div class="flex items-center gap-2 text-xs font-bold text-primary">
          <Sparkles class="w-4 h-4 shrink-0" />
          <span>Modo Dentro do Sistema · Nota mínima {{ minPassingScore }}% para ganhar +25 XP</span>
        </div>
        <span class="text-xs font-black px-2.5 py-1 rounded-full bg-surface border border-border text-text">
          {{ answeredCount }} / {{ totalQuestions }} respondidas
        </span>
      </div>

      <!-- Result Banner -->
      <div
        v-if="submitResult"
        class="p-4 rounded-2xl border flex flex-col sm:flex-row sm:items-center justify-between gap-3"
        :class="
          submitResult.passed
            ? 'bg-success/10 border-success/30 text-success'
            : 'bg-warning/10 border-warning/30 text-warning'
        "
      >
        <div class="flex items-start gap-3">
          <CheckCircle2 v-if="submitResult.passed" class="w-5 h-5 shrink-0 mt-0.5" />
          <XCircle v-else class="w-5 h-5 shrink-0 mt-0.5" />
          <div>
            <p class="text-sm font-black">
              {{ submitResult.passed ? 'Verificado e Concluído!' : 'Quase lá — tente novamente!' }}
              ({{ submitResult.correct_count }}/{{ submitResult.total_questions }} · {{ submitResult.score }}%)
            </p>
            <p class="text-xs text-text-muted mt-0.5">{{ submitResult.message }}</p>
          </div>
        </div>
        <button
          v-if="!submitResult.passed"
          type="button"
          @click="handleRetryWrongOnly"
          class="px-3.5 py-2 rounded-xl bg-warning text-white font-bold text-xs flex items-center justify-center gap-1.5 shrink-0 cursor-pointer hover:opacity-90"
        >
          <RotateCcw class="w-3.5 h-3.5" />
          <span>Refazer erradas</span>
        </button>
      </div>

      <!-- Reading Text Panel -->
      <div v-if="readingText" class="rounded-2xl border border-border bg-bg overflow-hidden">
        <button
          type="button"
          @click="showReading = !showReading"
          class="w-full px-4 py-3 flex items-center justify-between text-xs font-bold text-text hover:bg-surface-hover cursor-pointer"
        >
          <span class="flex items-center gap-2">
            <BookOpen class="w-4 h-4 text-primary" />
            Reading Text
          </span>
          <ChevronUp v-if="showReading" class="w-4 h-4 text-text-muted" />
          <ChevronDown v-else class="w-4 h-4 text-text-muted" />
        </button>
        <div
          v-if="showReading"
          class="px-4 pb-4 text-xs sm:text-sm text-text leading-relaxed whitespace-pre-line max-h-60 overflow-y-auto custom-scrollbar border-t border-border/50 pt-3"
        >
          {{ readingText }}
        </div>
      </div>

      <!-- Listening Media Player (Embed or Native Tati_AI TTS Audio) -->
      <div v-if="audioEmbedUrl || audioText" class="rounded-2xl border border-border bg-bg p-3.5 space-y-2.5">
        <div class="flex items-center justify-between gap-2">
          <div class="flex items-center gap-2 text-xs font-bold text-primary">
            <Headphones class="w-4 h-4" />
            <span>Listening Audio</span>
          </div>
          <button
            v-if="audioText && !audioEmbedUrl"
            type="button"
            @click="showAudioTranscript = !showAudioTranscript"
            class="text-[0.68rem] font-bold text-text-muted hover:text-primary underline cursor-pointer"
          >
            {{ showAudioTranscript ? 'Ocultar transcrição' : 'Ver transcrição' }}
          </button>
        </div>

        <template v-if="audioEmbedUrl">
          <audio v-if="isAudioDirectFile" :src="audioEmbedUrl" controls class="w-full" />
          <div v-else class="aspect-video rounded-xl overflow-hidden bg-black">
            <iframe
              :src="audioEmbedUrl"
              class="w-full h-full"
              allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture"
              allowfullscreen
            />
          </div>
        </template>

        <template v-else-if="audioText">
          <div class="flex items-center gap-2">
            <button
              type="button"
              @click="isSpeaking ? stopSpeaking() : speak(audioText)"
              class="flex-1 py-2.5 px-4 rounded-xl text-xs font-bold text-white flex items-center justify-center gap-2 transition-all cursor-pointer"
              :class="isSpeaking ? 'bg-danger hover:opacity-90' : 'bg-primary hover:bg-primary-hover'"
            >
              <Square v-if="isSpeaking" class="w-3.5 h-3.5 fill-current" />
              <Volume2 v-else class="w-4 h-4" />
              <span>{{ isSpeaking ? 'Parar Áudio' : 'Ouvir Áudio da Atividade em Inglês' }}</span>
            </button>
          </div>
          <div
            v-if="showAudioTranscript"
            class="p-3 rounded-xl bg-surface border border-border text-xs text-text-muted leading-relaxed whitespace-pre-line max-h-44 overflow-y-auto"
          >
            {{ audioText }}
          </div>
        </template>
      </div>

      <!-- Optional Grammar Explanation -->
      <div v-if="explanationText" class="rounded-2xl border border-border bg-bg/60 overflow-hidden">
        <button
          type="button"
          @click="showExplanation = !showExplanation"
          class="w-full px-4 py-2.5 flex items-center justify-between text-xs font-bold text-text-muted hover:text-text cursor-pointer"
        >
          <span>Dica / Explicação do Tópico</span>
          <ChevronUp v-if="showExplanation" class="w-4 h-4" />
          <ChevronDown v-else class="w-4 h-4" />
        </button>
        <div
          v-if="showExplanation"
          class="px-4 pb-3 pt-2 border-t border-border/40 text-xs text-text-muted leading-relaxed whitespace-pre-line max-h-44 overflow-y-auto"
        >
          {{ explanationText }}
        </div>
      </div>

      <!-- Multi-Tab Exercise Selector (Exercise 1, 2, 3...) -->
      <div v-if="exercises.length > 1" class="flex items-center gap-2 overflow-x-auto pb-1">
        <button
          v-for="(ex, idx) in exercises"
          :key="ex.tab_index"
          type="button"
          @click="activeTabIndex = idx"
          class="px-3.5 py-2 rounded-xl text-xs font-bold transition-all shrink-0 flex items-center gap-1.5 cursor-pointer border"
          :class="
            activeTabIndex === idx
              ? 'bg-primary text-white border-primary shadow-xs'
              : 'bg-bg text-text-muted border-border hover:text-text'
          "
        >
          <span>{{ ex.tab_label }}</span>
          <span
            class="text-[0.65rem] px-1.5 py-0.5 rounded-full font-black"
            :class="
              activeTabIndex === idx
                ? 'bg-white/20 text-white'
                : getTabAnsweredCount(ex) === ex.questions.length
                ? 'bg-success/15 text-success'
                : 'bg-surface text-text-subtle'
            "
          >
            {{ getTabAnsweredCount(ex) }}/{{ ex.questions.length }}
          </span>
        </button>
      </div>

      <!-- Questions List for Active Exercise Tab -->
      <div v-if="currentExercise" class="space-y-3">
        <p v-if="currentExercise.instructions" class="text-xs font-semibold text-text-muted italic px-1">
          {{ currentExercise.instructions }}
        </p>

        <div
          v-for="q in currentExercise.questions"
          :key="q.id"
          class="p-4 rounded-2xl border transition-all space-y-2.5"
          :class="
            resultByQuestionId[q.id]
              ? resultByQuestionId[q.id].is_correct
                ? 'bg-success/5 border-success/40'
                : 'bg-danger/5 border-danger/40'
              : 'bg-bg border-border'
          "
        >
          <div class="flex items-start justify-between gap-2">
            <p class="text-xs sm:text-sm font-semibold text-text leading-relaxed">
              <span class="font-black text-primary mr-1.5">{{ q.number }}.</span>
              {{ q.question }}
            </p>
            <CheckCircle2
              v-if="resultByQuestionId[q.id]?.is_correct"
              class="w-4 h-4 text-success shrink-0 mt-0.5"
            />
            <XCircle
              v-else-if="resultByQuestionId[q.id] && !resultByQuestionId[q.id].is_correct"
              class="w-4 h-4 text-danger shrink-0 mt-0.5"
            />
          </div>

          <!-- MCQ or short Select options as tappable pills (mobile-friendly) -->
          <div
            v-if="q.options && q.options.length > 0 && q.options.length <= 5"
            class="grid grid-cols-1 sm:grid-cols-2 gap-2"
          >
            <button
              v-for="opt in q.options"
              :key="opt"
              type="button"
              :disabled="Boolean(submitResult?.passed)"
              @click="answers[q.id] = opt"
              class="px-3 py-2.5 rounded-xl text-left text-xs font-semibold border transition-all cursor-pointer"
              :class="
                answers[q.id] === opt
                  ? 'bg-primary/15 border-primary text-primary font-bold shadow-xs'
                  : 'bg-surface border-border text-text hover:border-primary/40'
              "
            >
              {{ opt }}
            </button>
          </div>

          <!-- Long Select dropdown (> 5 options) -->
          <div v-else-if="q.options && q.options.length > 5">
            <select
              v-model="answers[q.id]"
              :disabled="Boolean(submitResult?.passed)"
              class="w-full px-3 py-2.5 rounded-xl bg-surface border border-border text-text text-xs sm:text-sm outline-none focus:border-primary"
            >
              <option value="">Selecione a resposta...</option>
              <option v-for="opt in q.options" :key="opt" :value="opt">
                {{ opt }}
              </option>
            </select>
          </div>

          <!-- Fill-in-the-blank input -->
          <div v-else>
            <input
              v-model="answers[q.id]"
              type="text"
              :disabled="Boolean(submitResult?.passed)"
              placeholder="Digite sua resposta em inglês..."
              autocomplete="off"
              class="w-full px-3.5 py-2.5 rounded-xl bg-surface border border-border text-text text-xs sm:text-sm outline-none focus:border-primary"
            />
          </div>

          <!-- Per-question feedback after submit -->
          <div v-if="resultByQuestionId[q.id]" class="text-[0.72rem] pt-1 space-y-0.5">
            <p
              v-if="resultByQuestionId[q.id].correct_answer"
              class="font-bold text-success"
            >
              Resposta correta: {{ resultByQuestionId[q.id].correct_answer }}
            </p>
            <p v-if="resultByQuestionId[q.id].explanation" class="text-text-muted leading-snug">
              {{ resultByQuestionId[q.id].explanation }}
            </p>
          </div>
        </div>
      </div>

      <!-- Submit Footer -->
      <div class="pt-2 flex flex-col sm:flex-row items-stretch sm:items-center justify-between gap-3">
        <div v-if="exercises.length > 1 && activeTabIndex < exercises.length - 1" class="flex-1">
          <button
            type="button"
            @click="activeTabIndex += 1"
            class="w-full py-2.5 px-4 rounded-xl bg-surface hover:bg-surface-hover border border-border text-text font-bold text-xs cursor-pointer"
          >
            Próximo Exercício ({{ exercises[activeTabIndex + 1].tab_label }}) →
          </button>
        </div>

        <button
          v-if="!submitResult?.passed"
          type="button"
          @click="handleSubmit"
          :disabled="!allAnswered || isSubmitting"
          class="flex-1 py-3 px-5 rounded-2xl font-bold text-sm transition-all flex items-center justify-center gap-2"
          :class="
            allAnswered && !isSubmitting
              ? 'bg-success text-white hover:bg-success/90 shadow-md shadow-success/20 cursor-pointer'
              : 'bg-surface border border-border text-text-subtle cursor-not-allowed'
          "
        >
          <Loader2 v-if="isSubmitting" class="w-4 h-4 animate-spin" />
          <CheckCircle2 v-else class="w-4 h-4" />
          <span>
            {{
              isSubmitting
                ? 'Corrigindo no servidor...'
                : allAnswered
                ? 'Corrigir e Concluir (+25 XP)'
                : `Responda todas (${answeredCount}/${totalQuestions})`
            }}
          </span>
        </button>
      </div>
    </template>
  </div>
</template>
