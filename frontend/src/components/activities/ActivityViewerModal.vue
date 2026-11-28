<script setup lang="ts">
import { ref, computed, watch } from 'vue';
import { useRouter } from 'vue-router';
import {
  CheckCircle2,
  Clock,
  X,
  MessageSquareHeart,
  Bug,
  Laptop,
  Camera,
  ShieldCheck,
  ExternalLink,
} from 'lucide-vue-next';
import StudentFeedbackModal from '@/components/feedback/StudentFeedbackModal.vue';
import DeveloperBugModal from '@/components/feedback/DeveloperBugModal.vue';
import NativeExercisePlayer from '@/components/activities/NativeExercisePlayer.vue';
import ProofUploadVerifier from '@/components/activities/ProofUploadVerifier.vue';

export interface ActivityViewerItem {
  id: string;
  slug?: string;
  title: string;
  artist?: string;
  image?: string;
  url: string;
  wordwall_url?: string;
  route?: string;
  level?: string;
  category?: string;
  genre?: string;
  source?: string;
  modes?: {
    choice: string;
    typing: string;
    karaoke: string;
  };
  trail_phase_id?: string;
  trail_step_id?: string;
}

const props = defineProps<{
  isOpen: boolean;
  activity: ActivityViewerItem | null;
  isDone: boolean;
  isPendingReview?: boolean;
  verificationMode?: 'both' | 'native_first' | 'proof_only';
  minSecondsExternal?: number;
}>();

const emit = defineEmits<{
  (e: 'close'): void;
  (e: 'verified', payload?: any): void;
  (e: 'pendingReview', payload?: any): void;
}>();

const router = useRouter();
const isFeedbackOpen = ref(false);
const isBugOpen = ref(false);

// Separação explícita: 'native' (dentro do sistema) vs 'proof' (site externo + print IA)
const activeMethod = ref<'native' | 'proof'>('native');

const sourceName = computed(() => {
  if (!props.activity) return 'Online Exercise';
  if (props.activity.source) return props.activity.source;
  const rawUrl = props.activity.url || props.activity.wordwall_url || '';
  if (rawUrl.includes('wordwall.net')) return 'WordWall';
  if (rawUrl.includes('lingoclip')) return 'LingoClip';
  if (rawUrl.includes('test-english')) return 'test-english.com';
  if (rawUrl.includes('liveworksheets')) return 'liveworksheets.com';
  return 'Site Externo';
});

const targetUrl = computed(() => {
  if (!props.activity) return '';
  const direct = props.activity.url || props.activity.wordwall_url;
  if (direct && direct.trim()) return direct;
  if (sourceName.value.includes('liveworksheets')) {
    return `https://www.liveworksheets.com/worksheet/en/esl-grammar/${props.activity.id || props.activity.slug || ''}`;
  }
  return `https://test-english.com/grammar-points/${(props.activity.level || 'a1').toLowerCase()}/${props.activity.slug || ''}`;
});

const supportsNative = computed(() => {
  if (!props.activity) return false;
  const u = (targetUrl.value || '').toLowerCase();
  const cat = (props.activity.category || '').toLowerCase();
  return (
    u.includes('test-english.com') &&
    (u.includes('/grammar-points/') ||
      u.includes('/vocabulary/') ||
      u.includes('/reading/') ||
      u.includes('/listening/') ||
      ['grammar', 'vocabulary', 'reading', 'listening', 'listenings'].includes(cat))
  );
});

const effectivePolicy = computed(() => props.verificationMode || 'both');

const showMethodSwitcher = computed(
  () => supportsNative.value && effectivePolicy.value !== 'proof_only'
);

watch(
  () => [props.isOpen, props.activity?.url, effectivePolicy.value, supportsNative.value],
  () => {
    if (!props.isOpen) return;
    if (supportsNative.value && effectivePolicy.value !== 'proof_only') {
      activeMethod.value = 'native';
    } else {
      activeMethod.value = 'proof';
    }
  },
  { immediate: true }
);

function handleVerified(payload: any) {
  emit('verified', payload);
}

function handlePendingReview(payload: any) {
  emit('pendingReview', payload);
}
</script>

<template>
  <Teleport to="body">
    <div
      v-if="isOpen && activity"
      class="fixed inset-0 z-[99999] flex items-center justify-center p-2.5 sm:p-4 animate-in fade-in duration-200"
      @click="emit('close')"
    >
      <div class="fixed inset-0 bg-black/75 dark:bg-black/85 pointer-events-none" />

      <div
        class="bg-surface border border-border rounded-3xl max-w-3xl w-full max-h-[92vh] flex flex-col shadow-2xl relative overflow-hidden transform-gpu animate-in zoom-in-95 duration-200 z-10"
        @click.stop
      >
        <!-- Header -->
        <div class="p-4 sm:p-6 pb-4 border-b border-border/40 shrink-0 relative">
          <button
            type="button"
            @click="emit('close')"
            aria-label="Close"
            class="absolute top-4 right-4 p-2 rounded-full text-text-subtle hover:text-text hover:bg-surface-hover transition-colors cursor-pointer"
          >
            <X class="w-5 h-5" />
          </button>

          <!-- Badges -->
          <div class="flex items-center gap-2 flex-wrap pr-10">
            <span
              v-if="activity.level"
              class="text-xs font-black bg-primary/10 text-primary px-2.5 py-1 rounded-full uppercase"
            >
              {{ activity.level }}
            </span>
            <span
              v-if="activity.genre"
              class="text-xs font-semibold bg-primary/10 text-primary px-2.5 py-1 rounded-full border border-primary/20"
            >
              {{ activity.genre }}
            </span>
            <span class="text-xs font-semibold bg-bg text-text-muted px-2.5 py-1 rounded-full border border-border">
              {{ sourceName }}
            </span>
            <span
              v-if="isDone"
              class="flex items-center gap-1 text-xs font-bold bg-success/15 text-success border border-success/30 px-3 py-1 rounded-full uppercase"
            >
              <CheckCircle2 class="w-3.5 h-3.5" /> Verified
            </span>
            <span
              v-else-if="isPendingReview"
              class="flex items-center gap-1 text-xs font-bold bg-blue-500/15 text-blue-400 border border-blue-500/30 px-3 py-1 rounded-full uppercase"
            >
              <Clock class="w-3.5 h-3.5" /> Under Review
            </span>
            <span
              v-else
              class="flex items-center gap-1 text-xs font-bold bg-warning/15 text-warning border border-warning/30 px-3 py-1 rounded-full uppercase"
            >
              <Clock class="w-3.5 h-3.5" /> Pending
            </span>
          </div>

          <div class="mt-2.5">
            <h2 class="text-base sm:text-xl font-bold text-text leading-snug">{{ activity.title }}</h2>
            <p v-if="activity.artist" class="text-xs sm:text-sm font-medium text-text-muted mt-0.5">
              {{ activity.artist }}
            </p>
          </div>
        </div>

        <!-- Scrollable Content -->
        <div class="p-4 sm:p-6 overflow-y-auto space-y-5 custom-scrollbar">
          <!-- Status Callout if already Done or Pending Review -->
          <div v-if="isDone" class="p-4 bg-success/10 border border-success/25 rounded-2xl flex items-start gap-3">
            <CheckCircle2 class="text-success shrink-0 mt-0.5 w-5 h-5" />
            <div class="flex-1">
              <p class="text-sm font-bold text-success">Atividade Verificada e Concluída! (+25 XP)</p>
              <p class="text-xs text-text-muted mt-0.5">
                Você já comprovou esta atividade. Se quiser praticar de novo, fique à vontade abaixo ou abra no site original.
              </p>
            </div>
            <a
              v-if="targetUrl"
              :href="targetUrl"
              target="_blank"
              rel="noopener noreferrer"
              class="px-3 py-1.5 rounded-xl bg-surface border border-border text-xs font-bold text-text hover:border-primary flex items-center gap-1 shrink-0"
            >
              <ExternalLink class="w-3.5 h-3.5" />
              <span>Revisar</span>
            </a>
          </div>

          <div v-else-if="isPendingReview" class="p-4 bg-blue-500/10 border border-blue-500/30 rounded-2xl flex items-start gap-3">
            <ShieldCheck class="text-blue-400 shrink-0 mt-0.5 w-5 h-5" />
            <div>
              <p class="text-sm font-bold text-blue-400">Comprovante em Revisão pela Teacher Tatiana</p>
              <p class="text-xs text-text-muted mt-0.5">
                Recebemos seu print e enviamos para a Tatiana conferir. Assim que ela aprovar, seus +25 XP serão liberados automaticamente!
              </p>
            </div>
          </div>

          <!-- Internal route shortcut (Flashcards/Simulations/Podcasts if opened via modal) -->
          <div v-if="activity.route && !activity.route.startsWith('http')" class="text-center py-4 space-y-3">
            <button
              type="button"
              @click="
                router.push(activity.route!);
                emit('close');
              "
              class="w-full py-3 px-5 rounded-2xl bg-primary text-white font-bold text-sm hover:bg-primary-hover transition-all cursor-pointer"
            >
              Abrir Atividade na Plataforma
            </button>
          </div>

          <!-- Dual Verification Switcher (Separating clearly: Inside System vs External + Print) -->
          <template v-else>
            <div v-if="showMethodSwitcher" class="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
              <button
                type="button"
                @click="activeMethod = 'native'"
                class="p-3.5 rounded-2xl border text-left transition-all cursor-pointer flex items-start gap-3"
                :class="
                  activeMethod === 'native'
                    ? 'bg-primary/10 border-primary shadow-sm ring-1 ring-primary/30'
                    : 'bg-bg border-border hover:border-primary/40'
                "
              >
                <div
                  class="w-9 h-9 rounded-xl flex items-center justify-center shrink-0"
                  :class="activeMethod === 'native' ? 'bg-primary text-white' : 'bg-surface text-text-muted'"
                >
                  <Laptop class="w-4 h-4" />
                </div>
                <div class="min-w-0">
                  <div class="flex items-center gap-1.5">
                    <span class="text-xs font-black text-text">1. Fazer Dentro do Sistema</span>
                  </div>
                  <p class="text-[0.68rem] text-text-muted mt-0.5 leading-snug">
                    Responda os exercícios aqui no Tati_AI com correção instantânea e nota real.
                  </p>
                </div>
              </button>

              <button
                type="button"
                @click="activeMethod = 'proof'"
                class="p-3.5 rounded-2xl border text-left transition-all cursor-pointer flex items-start gap-3"
                :class="
                  activeMethod === 'proof'
                    ? 'bg-primary/10 border-primary shadow-sm ring-1 ring-primary/30'
                    : 'bg-bg border-border hover:border-primary/40'
                "
              >
                <div
                  class="w-9 h-9 rounded-xl flex items-center justify-center shrink-0"
                  :class="activeMethod === 'proof' ? 'bg-primary text-white' : 'bg-surface text-text-muted'"
                >
                  <Camera class="w-4 h-4" />
                </div>
                <div class="min-w-0">
                  <div class="flex items-center gap-1.5">
                    <span class="text-xs font-black text-text">2. Site Externo + Print (IA)</span>
                  </div>
                  <p class="text-[0.68rem] text-text-muted mt-0.5 leading-snug">
                    Faça no {{ sourceName }} e envie o print da pontuação final validado pela IA.
                  </p>
                </div>
              </button>
            </div>

            <!-- Panel A: Native Interactive Player inside Tati_AI -->
            <NativeExercisePlayer
              v-if="activeMethod === 'native' && supportsNative"
              :activity="{ ...activity, url: targetUrl }"
              @verified="handleVerified"
              @fallback-to-proof="activeMethod = 'proof'"
            />

            <!-- Panel B: External Site + Screenshot Proof verified by Gemini Vision -->
            <ProofUploadVerifier
              v-else
              :activity="activity"
              :source-name="sourceName"
              :target-url="targetUrl"
              :min-seconds-default="minSecondsExternal ?? 45"
              @verified="handleVerified"
              @pending-review="handlePendingReview"
            />
          </template>
        </div>

        <!-- Feedback & Bug report links -->
        <div class="flex items-center justify-center gap-6 px-6 py-3 border-t border-border/50 text-xs text-text-muted bg-surface/60 shrink-0">
          <button
            type="button"
            @click="isFeedbackOpen = true"
            class="hover:text-primary transition-colors flex items-center gap-1.5 cursor-pointer font-medium"
          >
            <MessageSquareHeart class="w-3.5 h-3.5 text-primary" />
            <span>Send feedback to Tatiana</span>
          </button>
          <button
            type="button"
            @click="isBugOpen = true"
            class="hover:text-red-400 transition-colors flex items-center gap-1.5 cursor-pointer font-medium"
          >
            <Bug class="w-3.5 h-3.5 text-red-400" />
            <span>Report issue</span>
          </button>
        </div>
      </div>

      <StudentFeedbackModal
        :is-open="isFeedbackOpen"
        :default-area="activity?.category || 'general'"
        :activity-id="activity?.id || ''"
        :activity-title="activity?.title || ''"
        :cefr-level="activity?.level || 'A1'"
        @close="isFeedbackOpen = false"
      />

      <DeveloperBugModal
        :is-open="isBugOpen"
        @close="isBugOpen = false"
      />
    </div>
  </Teleport>
</template>
