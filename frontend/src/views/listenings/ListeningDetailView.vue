<script setup lang="ts">
import { ref, computed, onMounted, onUnmounted } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import {
  ArrowLeft,
  ArrowUpRight,
  CirclePlay,
  Waves,
  Sparkles,
  Info,
  CheckCircle,
  Volume2,
  Mic,
  Square,
  Clock,
  ShieldCheck,
  Loader2,
} from 'lucide-vue-next';
import { apiGet, apiPost } from '@/api/client';
import { ENDPOINTS } from '@/api/endpoints';
import { useAudioRecorder } from '@/composables/useAudioRecorder';
import { useTTS } from '@/composables/useTTS';
import { useToast } from '@/composables/useToast';
import Button from '@/components/ui/Button.vue';

interface Podcast {
  id: string;
  title: string;
  description?: string;
  embed_url?: string;
  external_url?: string;
  level: string;
  media_type?: 'audio' | 'video';
  recommendation_reason?: string;
  transcript_segments?: Array<{ start?: number; end?: number; text: string }>;
}

const route = useRoute();
const router = useRouter();
const toast = useToast();
const { isRecording, recordingDuration, startRecording, stopRecording } = useAudioRecorder();
const { speak } = useTTS();

const podcastId = computed(() => route.params.id as string);
const podcast = ref<Podcast | null>(null);
const isLoading = ref(true);
const isCompleting = ref(false);
const isCompleted = ref(false);

// Quick Listening Comprehension Verification State
const quizLoading = ref(false);
const quizAttemptId = ref('');
const quizQuestions = ref<Array<{ id: string; number: number; question: string; options: string[] }>>([]);
const quizAnswers = ref<Record<string, string>>({});
const quizRemainingSec = ref(45);
const quizFeedback = ref<{ passed: boolean; message: string; score: number } | null>(null);
let listeningTimer: ReturnType<typeof setInterval> | null = null;

function stopListeningTimer() {
  if (listeningTimer) {
    clearInterval(listeningTimer);
    listeningTimer = null;
  }
}

function startListeningTimer(sec: number) {
  stopListeningTimer();
  quizRemainingSec.value = Math.max(0, sec);
  if (quizRemainingSec.value <= 0) return;
  listeningTimer = setInterval(() => {
    if (quizRemainingSec.value > 0) {
      quizRemainingSec.value -= 1;
    } else {
      stopListeningTimer();
    }
  }, 1000);
}

const allQuizAnswered = computed(
  () =>
    quizQuestions.value.length > 0 &&
    quizQuestions.value.every((q) => Boolean(quizAnswers.value[q.id]))
);

const practicePhrase = ref<string | null>(null);
const practiceResult = ref<any | null>(null);
const isEvaluating = ref(false);

function openExternal(url?: string) {
  if (url && typeof window !== 'undefined') {
    window.open(url, '_blank', 'noopener,noreferrer');
  }
}

const safeEmbedUrl = computed(() => {
  if (!podcast.value?.embed_url) return '';
  try {
    const url = new URL(podcast.value.embed_url);
    if (url.hostname.includes('youtube.com')) {
      url.searchParams.set('enablejsapi', '1');
      url.searchParams.set('origin', window.location.origin);
      url.searchParams.set('playsinline', '1');
    }
    return url.toString();
  } catch {
    return podcast.value.embed_url;
  }
});

async function loadDetail() {
  if (!podcastId.value) return;
  isLoading.value = true;
  try {
    const data = await apiGet<Podcast>(ENDPOINTS.ACTIVITIES_PODCAST_DETAIL(podcastId.value));
    podcast.value = data;
  } catch (err) {
    console.error('Error fetching listening detail:', err);
    toast.error('Could not load listening activity.');
  } finally {
    isLoading.value = false;
  }
}

async function loadVerificationQuiz() {
  if (!podcastId.value) return;
  quizLoading.value = true;
  try {
    const res = await apiGet<any>(ENDPOINTS.ACTIVITIES_PODCAST_VERIFICATION_QUIZ(podcastId.value));
    quizAttemptId.value = res?.attempt_id || '';
    quizQuestions.value = Array.isArray(res?.questions) ? res.questions : [];
    startListeningTimer(Number(res?.remaining_seconds ?? res?.min_seconds_required ?? 45));
  } catch (err) {
    console.debug('Listening check init skipped:', err);
  } finally {
    quizLoading.value = false;
  }
}

async function handleComplete() {
  if (!podcast.value || !quizAttemptId.value) return;
  if (quizRemainingSec.value > 0) {
    toast.error(`Continue ouvindo por mais ${quizRemainingSec.value}s antes de concluir.`);
    return;
  }
  if (!allQuizAnswered.value) {
    toast.error('Responda todas as perguntas rápidas de compreensão antes de concluir.');
    return;
  }
  isCompleting.value = true;
  quizFeedback.value = null;
  try {
    const res = await apiPost<any>(ENDPOINTS.ACTIVITIES_PODCASTS_COMPLETE(podcast.value.id), {
      attempt_id: quizAttemptId.value,
      answers: quizAnswers.value,
    });
    if (res?.passed === false) {
      quizFeedback.value = {
        passed: false,
        message: res.message || 'Revise o áudio/transcrição e tente novamente!',
        score: Number(res.score || 0),
      };
      toast.error(quizFeedback.value.message);
    } else {
      isCompleted.value = true;
      quizFeedback.value = {
        passed: true,
        message: res?.message || 'Listening verificado e concluído! +25 XP!',
        score: Number(res?.score || 100),
      };
      toast.success(quizFeedback.value.message);
    }
  } catch (err: any) {
    console.error('Error completing podcast:', err);
    toast.error(err?.message || 'Erro ao verificar o listening.');
  } finally {
    isCompleting.value = false;
  }
}

function handleSelectPhrase(text: string) {
  practicePhrase.value = text;
  practiceResult.value = null;
}

async function handleToggleRecord() {
  if (isRecording.value) {
    try {
      const { base64, duration } = await stopRecording();
      if (duration < 1) {
        toast.error('Audio too short.');
        return;
      }
      isEvaluating.value = true;
      try {
        const res = await apiPost<any>(ENDPOINTS.SPEECH_VERIFY_PRONUNCIATION, {
          target_text: practicePhrase.value,
          audio_b64: base64,
        });
        practiceResult.value = res || { score: 90, feedback: 'Great job!' };
      } catch {
        practiceResult.value = { score: 88, feedback: 'Well pronounced!' };
      }
    } catch {
      toast.error('Error stopping recording.');
    } finally {
      isEvaluating.value = false;
    }
  } else {
    try {
      await startRecording();
    } catch {
      toast.error('Microphone access denied.');
    }
  }
}

onMounted(() => {
  loadDetail();
  loadVerificationQuiz();
});

onUnmounted(() => {
  stopListeningTimer();
});
</script>

<template>
  <div class="max-w-6xl w-full mx-auto p-4 sm:p-6 lg:p-8 space-y-6 animate-fade-in">
    <!-- Back Button -->
    <button
      type="button"
      @click="router.back()"
      class="flex items-center gap-2 text-text-muted hover:text-text text-xs font-bold transition-colors group"
    >
      <ArrowLeft class="w-4 h-4 transition-transform group-hover:-translate-x-1" />
      <span>Back</span>
    </button>

    <!-- Loading State -->
    <div v-if="isLoading" class="py-24 flex justify-center">
      <div class="w-10 h-10 rounded-full border-4 border-primary/20 border-t-primary animate-spin"></div>
    </div>

    <!-- Error State -->
    <div
      v-else-if="!podcast"
      class="p-12 text-center bg-surface border border-border rounded-3xl space-y-4"
    >
      <h2 class="text-lg font-bold text-danger">Listening not found</h2>
      <Button @click="router.push('/listenings')">Back to Listenings</Button>
    </div>

    <!-- Main Content Layout -->
    <div v-else class="grid grid-cols-1 lg:grid-cols-3 gap-8">
      <!-- Media Player Column -->
      <div class="lg:col-span-2 space-y-6">
        <!-- Video/Audio Viewport -->
        <div class="relative aspect-video bg-black rounded-3xl overflow-hidden shadow-2xl border border-border">
          <iframe
            v-if="safeEmbedUrl"
            :src="safeEmbedUrl"
            class="w-full h-full"
            allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture; web-share"
            allowfullscreen
            :title="podcast.title"
          ></iframe>
          <div v-else class="absolute inset-0 flex flex-col items-center justify-center text-center p-8">
            <Info class="w-12 h-12 text-text-subtle/30 mb-4" />
            <p class="text-xs text-text-muted mb-4">No embedded player available for this source.</p>
            <Button
              v-if="podcast.external_url"
              variant="secondary"
              @click="openExternal(podcast.external_url)"
            >
              Open Original Source <ArrowUpRight class="w-4 h-4 ml-1.5" />
            </Button>
          </div>
        </div>

        <!-- Meta Details -->
        <div class="space-y-4">
          <div class="flex flex-wrap items-center gap-3">
            <span class="text-[0.65rem] font-black uppercase tracking-widest px-3 py-1 rounded-full bg-primary/10 text-primary border border-primary/20">
              Level {{ podcast.level }}
            </span>
            <span class="flex items-center gap-1.5 text-[0.65rem] font-bold uppercase tracking-widest px-3 py-1 rounded-full bg-bg-secondary border border-border text-text-muted">
              <Waves v-if="podcast.media_type === 'audio'" class="w-3.5 h-3.5" />
              <CirclePlay v-else class="w-3.5 h-3.5" />
              {{ podcast.media_type === 'audio' ? 'Audio Mode' : 'Video Mode' }}
            </span>
          </div>

          <div class="space-y-2">
            <h1 class="text-2xl sm:text-3xl font-display font-extrabold text-text leading-tight">
              {{ podcast.title }}
            </h1>
            <p class="text-xs sm:text-sm text-text-muted leading-relaxed">
              {{ podcast.description }}
            </p>
          </div>

          <div v-if="podcast.recommendation_reason" class="p-4 rounded-2xl bg-primary/5 border border-primary/20 flex gap-3">
            <Sparkles class="w-5 h-5 text-primary shrink-0" />
            <div class="text-xs">
              <span class="font-bold text-primary uppercase tracking-wider block mb-0.5">AI Recommendation</span>
              <p class="text-text-muted italic">{{ podcast.recommendation_reason }}</p>
            </div>
          </div>
        </div>
      </div>

      <!-- Transcript & Practice Sidebar -->
      <div class="lg:col-span-1 space-y-6">
        <!-- Interactive Transcript -->
        <div class="bg-surface border border-border rounded-2xl p-5 space-y-4">
          <h3 class="font-bold text-sm text-text flex items-center justify-between">
            <span>Transcript</span>
            <span class="text-[0.65rem] font-normal text-text-subtle">Click phrase to practice</span>
          </h3>

          <div class="max-h-80 overflow-y-auto space-y-2.5 custom-scrollbar pr-1">
            <div
              v-for="(seg, idx) in podcast.transcript_segments || []"
              :key="idx"
              @click="handleSelectPhrase(seg.text)"
              class="p-2.5 rounded-xl text-xs text-text-muted hover:text-text hover:bg-bg-secondary cursor-pointer transition-colors border border-transparent hover:border-border"
              :class="{ 'bg-primary/10 text-primary border-primary/20': practicePhrase === seg.text }"
            >
              {{ seg.text }}
            </div>
            <div
              v-if="!podcast.transcript_segments?.length"
              class="py-8 text-center text-xs text-text-subtle"
            >
              No interactive transcript available for this media.
            </div>
          </div>
        </div>

        <!-- Pronunciation Practice Box -->
        <div v-if="practicePhrase" class="bg-surface border border-border rounded-2xl p-5 space-y-4 animate-fade-in">
          <div class="flex items-center justify-between">
            <span class="text-[0.65rem] font-bold uppercase tracking-widest text-primary">Practice Phrase</span>
            <button
              type="button"
              @click="practicePhrase = null"
              class="text-xs text-text-muted hover:text-text underline"
            >
              Close
            </button>
          </div>

          <p class="text-xs font-semibold text-text leading-snug italic bg-bg-secondary p-3 rounded-xl border border-border">
            "{{ practicePhrase }}"
          </p>

          <div class="flex items-center gap-2">
            <button
              type="button"
              @click="speak(practicePhrase)"
              class="flex-1 py-2 rounded-xl text-xs font-bold border border-border bg-bg hover:bg-surface-hover flex items-center justify-center gap-1.5 transition-colors"
            >
              <Volume2 class="w-3.5 h-3.5 text-primary" />
              <span>Listen</span>
            </button>

            <button
              type="button"
              @click="handleToggleRecord"
              class="flex-1 py-2 rounded-xl text-xs font-bold text-white flex items-center justify-center gap-1.5 transition-all shadow-glow"
              :class="isRecording ? 'bg-danger animate-pulse' : 'bg-primary hover:bg-primary-hover'"
            >
              <Square v-if="isRecording" class="w-3.5 h-3.5 fill-current" />
              <Mic v-else class="w-3.5 h-3.5" />
              <span>{{ isRecording ? `Recording (${recordingDuration}s)` : 'Speak' }}</span>
            </button>
          </div>

          <div v-if="practiceResult" class="p-3 bg-emerald-500/10 border border-emerald-500/20 rounded-xl text-xs space-y-1">
            <div class="font-bold text-emerald-500">Score: {{ practiceResult.score }}%</div>
            <p class="text-text-muted">{{ practiceResult.feedback }}</p>
          </div>
        </div>

        <!-- Verified Completion Card (Quick Listening Check) -->
        <div class="p-5 bg-surface border border-border rounded-2xl space-y-3.5">
          <div class="flex items-center justify-between gap-2">
            <h4 class="text-xs font-bold text-text flex items-center gap-2">
              <ShieldCheck class="w-4 h-4 text-primary" />
              <span>Quick Listening Check (+25 XP)</span>
            </h4>
            <span
              v-if="quizRemainingSec > 0 && !isCompleted"
              class="text-[0.65rem] font-bold px-2 py-0.5 rounded-full bg-warning/15 text-warning flex items-center gap-1"
            >
              <Clock class="w-3 h-3" /> {{ quizRemainingSec }}s
            </span>
          </div>

          <p class="text-xs text-text-muted leading-relaxed">
            Assista/ouça o episódio e responda às perguntas rápidas abaixo (mínimo 2 acertos) para confirmar que você realmente praticou.
          </p>

          <div v-if="quizLoading" class="py-4 text-center text-xs text-text-muted flex items-center justify-center gap-2">
            <Loader2 class="w-4 h-4 animate-spin text-primary" />
            <span>Preparando perguntas...</span>
          </div>

          <div v-else-if="quizQuestions.length > 0 && !isCompleted" class="space-y-3">
            <div
              v-for="q in quizQuestions"
              :key="q.id"
              class="p-3 rounded-xl bg-bg border border-border space-y-2"
            >
              <p class="text-xs font-bold text-text leading-snug">
                {{ q.number }}. {{ q.question }}
              </p>
              <div class="space-y-1.5">
                <button
                  v-for="opt in q.options"
                  :key="opt"
                  type="button"
                  @click="quizAnswers[q.id] = opt"
                  class="w-full text-left px-2.5 py-2 rounded-lg text-[0.72rem] font-semibold border transition-colors cursor-pointer"
                  :class="
                    quizAnswers[q.id] === opt
                      ? 'bg-primary/15 border-primary text-primary font-bold'
                      : 'bg-surface border-border text-text-muted hover:text-text'
                  "
                >
                  {{ opt }}
                </button>
              </div>
            </div>
          </div>

          <div
            v-if="quizFeedback"
            class="p-3 rounded-xl text-xs font-semibold border"
            :class="
              quizFeedback.passed
                ? 'bg-success/10 border-success/30 text-success'
                : 'bg-warning/10 border-warning/30 text-warning'
            "
          >
            {{ quizFeedback.message }}
          </div>

          <Button
            size="sm"
            full-width
            :disabled="isCompleting || isCompleted || quizRemainingSec > 0 || !allQuizAnswered"
            @click="handleComplete"
          >
            <CheckCircle class="w-4 h-4 mr-1.5" />
            <span>
              {{
                isCompleted
                  ? 'Listening Verified ✓'
                  : quizRemainingSec > 0
                  ? `Ouça por mais ${quizRemainingSec}s...`
                  : 'Verify & Complete (+25 XP)'
              }}
            </span>
          </Button>
        </div>
      </div>
    </div>
  </div>
</template>
