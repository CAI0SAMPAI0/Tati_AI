<script setup lang="ts">
import { ref, nextTick, watch, onMounted } from 'vue';
import { useRouter } from 'vue-router';
import {
  X,
  ArrowUp,
  ArrowUpRight,
  Wand2,
  Sparkles,
  Bot,
  ExternalLink,
  Trash2,
  Loader2,
  CheckCircle2,
  AlertCircle,
  SlidersHorizontal,
  Paperclip,
  FileText,
  RotateCcw,
} from 'lucide-vue-next';
import TatyAgentOrb from './TatyAgentOrb.vue';
import TatiLogo from '@/components/ui/TatiLogo.vue';
import { useTatyAgentWidget } from '@/composables/useTatyAgentWidget';
import { useSetupVideoUpload } from '@/composables/useSetupVideoUpload';
import { useAuthStore } from '@/stores/auth';
import { renderAgentMarkdown } from '@/utils/agentMarkdown';

const router = useRouter();
const authStore = useAuthStore();
const setupVideoUpload = useSetupVideoUpload();

const {
  isStaff,
  isWidgetVisible,
  agentName,
  isOpen,
  messages,
  runningJobsCount,
  unreadCompletedCount,
  isSubmitting,
  orbMood,
  openWidget,
  closeWidget,
  toggleWidget,
  initForCurrentStaff,
  sendInBackground,
  clearConversation,
} = useTatyAgentWidget();

const inputText = ref('');
const textareaRef = ref<HTMLTextAreaElement | null>(null);
const scrollContainerRef = ref<HTMLElement | null>(null);
const fileInputRef = ref<HTMLInputElement | null>(null);
const attachedFileDataUrl = ref<string>('');
const attachedFileName = ref<string>('');
const attachedFileMime = ref<string>('');
const attachedFileSizeLabel = ref<string>('');
const attachedIsImage = ref<boolean>(false);

function clearAttachedFile() {
  attachedFileDataUrl.value = '';
  attachedFileName.value = '';
  attachedFileMime.value = '';
  attachedFileSizeLabel.value = '';
  attachedIsImage.value = false;
  if (fileInputRef.value) fileInputRef.value.value = '';
}

function formatBytesLabel(bytes: number): string {
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  return `${Math.max(1, Math.round(bytes / 1024))} KB`;
}

function readAttachedFile(file: File) {
  if (file.size > 15 * 1024 * 1024) return;
  const reader = new FileReader();
  reader.onload = () => {
    if (typeof reader.result === 'string') {
      attachedFileDataUrl.value = reader.result;
      attachedFileName.value = file.name || 'anexo';
      attachedFileMime.value = file.type || '';
      attachedFileSizeLabel.value = formatBytesLabel(file.size);
      attachedIsImage.value = file.type.startsWith('image/');
    }
  };
  reader.readAsDataURL(file);
}

function handleFilePick(e: Event) {
  const input = e.target as HTMLInputElement;
  const file = input.files?.[0];
  if (file) readAttachedFile(file);
}

function handlePaste(e: ClipboardEvent) {
  const items = e.clipboardData?.items;
  if (!items) return;
  for (let i = 0; i < items.length; i++) {
    const item = items[i];
    if (item && item.kind === 'file') {
      const file = item.getAsFile();
      if (file) {
        e.preventDefault();
        readAttachedFile(file);
        return;
      }
    }
  }
}

const STARTER_PROMPTS = [
  {
    icon: Wand2,
    label: 'Revisar e melhorar flashcards do CEFR Materials',
    prompt:
      'Audite agora os flashcards gerados recentemente em CEFR Materials, melhore o que estiver fraco ou incompleto e preserve todas as minhas edições manuais.',
  },
  {
    icon: ArrowUpRight,
    label: 'Sugerir etapas em tempo real para uma Learning Trail',
    prompt:
      'Liste atividades reais do app e sugira 4 etapas bem sequenciadas para eu adicionar manualmente numa Learning Trail de aluno intermediário (B1).',
  },
  {
    icon: Sparkles,
    label: 'Preparar questões de Exam para minha verificação',
    prompt:
      'Prepare 6 questões de avaliação (Exam) alinhadas ao nível A2 com gabarito e justificativa pedagógica, deixando pronto para minha verificação e liberação.',
  },
  {
    icon: Bot,
    label: 'Gerar resumo mensal (quem avançou, travou e sumiu)',
    prompt:
      'Gere agora o relatório mensal da Taty (tati_generate_monthly_teacher_report) destacando quem avançou, quem travou e em quê, e quem sumiu.',
  },
];

function autoResizeTextarea() {
  const el = textareaRef.value;
  if (!el) return;
  el.style.height = 'auto';
  el.style.height = `${Math.min(el.scrollHeight, 132)}px`;
}

async function scrollToBottom() {
  await nextTick();
  if (scrollContainerRef.value) {
    scrollContainerRef.value.scrollTop = scrollContainerRef.value.scrollHeight;
  }
}

async function handleSend(overrideText?: string) {
  const txt = (overrideText ?? inputText.value).trim();
  if ((!txt && !attachedFileDataUrl.value) || isSubmitting.value) return;
  const attachment = attachedFileDataUrl.value
    ? {
        file_base64: attachedFileDataUrl.value,
        file_filename: attachedFileName.value || 'anexo',
        file_mimetype: attachedFileMime.value || '',
        is_image: attachedIsImage.value,
      }
    : null;
  if (!overrideText) {
    inputText.value = '';
    clearAttachedFile();
    nextTick(autoResizeTextarea);
  }
  await sendInBackground(txt, attachment);
  scrollToBottom();
}

function sanitizeVisibleAssistantMessage(raw: string): string {
  const cleaned = (raw || '')
    .replace(/\[TATI_ACTION\][\s\S]*?\[\/TATI_ACTION\]/gi, '')
    .trim();
  return cleaned || 'Ação concluída com sucesso!';
}

function sanitizeVisibleUserMessage(raw: string): string {
  return (raw || '')
    .replace(/\n*\[\s*(?:Arquivo anexado pelo usuário|Imagem anexada pelo usuário):[\s\S]*?\]\s*/gi, '')
    .trim();
}

async function handleRetryForError(msgIndex: number) {
  if (isSubmitting.value) return;
  for (let i = msgIndex - 1; i >= 0; i--) {
    const prev = messages.value[i];
    if (prev && prev.role === 'user' && prev.content) {
      const cleanRetry = sanitizeVisibleUserMessage(prev.content)
        .replace(/^(?:📎|🖼️)\s*\[[^\]]+\]\s*/, '')
        .trim();
      if (cleanRetry) {
        await sendInBackground(cleanRetry);
        scrollToBottom();
      }
      return;
    }
  }
}

function handleKeydown(e: KeyboardEvent) {
  if (e.key === 'Enter' && !e.shiftKey) {
    e.preventDefault();
    handleSend();
  }
}

function handleNavigateAction(url?: string) {
  if (!url) return;
  if (url.startsWith('http://') || url.startsWith('https://')) {
    window.open(url, '_blank', 'noopener,noreferrer');
    return;
  }
  closeWidget();
  router.push(url);
}

function openFullDashboard() {
  closeWidget();
  router.push('/dashboard?tab=agent');
}

watch(
  () => [authStore.isAuthenticated, authStore.user?.username, authStore.user?.role],
  () => {
    initForCurrentStaff();
  },
  { immediate: true },
);

watch(
  () => [messages.value.length, isOpen.value],
  ([, open]) => {
    if (open) scrollToBottom();
  },
);

onMounted(() => {
  initForCurrentStaff();
});
</script>

<template>
  <!-- Strictly visible ONLY to Teacher Tatiana (professor/teacher) and Programmer (programador/admin) -->
  <div
    v-if="isStaff && isWidgetVisible"
    class="fixed right-5 z-[9990] flex flex-col items-end pointer-events-none"
    :class="setupVideoUpload.isUploading.value ? 'bottom-28' : 'bottom-5'"
    data-testid="taty-agent-shell-frame"
  >
    <!-- Hostinger-style Pop-Up Dialog Panel -->
    <Transition name="agent-panel">
      <section
        v-if="isOpen"
        role="dialog"
        :aria-label="agentName"
        class="pointer-events-auto mb-3 w-[392px] max-w-[calc(100vw-24px)] h-[min(640px,calc(100vh-124px))] rounded-[24px] border border-border bg-surface text-text shadow-2xl flex flex-col overflow-hidden"
      >
        <!-- Header Bar (static Taty's English Class icon) -->
        <header class="shrink-0 px-4 py-3 border-b border-border/70 flex items-center justify-between gap-2 bg-surface">
          <div class="flex items-center gap-2.5 min-w-0">
            <TatiLogo :size="32" class-name="ring-1 ring-[var(--bg)] shadow-sm" />
            <div class="min-w-0">
              <div class="text-sm font-display font-bold text-text truncate leading-tight">
                {{ agentName }}
              </div>
              <div class="flex items-center gap-1.5 text-[0.68rem] text-text-muted leading-tight mt-0.5">
                <span
                  class="w-1.5 h-1.5 rounded-full"
                  :class="runningJobsCount > 0 ? 'bg-amber-500 animate-pulse' : 'bg-emerald-500'"
                />
                <span v-if="runningJobsCount > 0">
                  Trabalhando em segundo plano ({{ runningJobsCount }})
                </span>
                <span v-else>Ativo 24h · Exclusivo Staff</span>
              </div>
            </div>
          </div>

          <div class="flex items-center gap-1 shrink-0">
            <button
              type="button"
              @click="openFullDashboard"
              title="Abrir painel completo do Taty's Agent"
              class="p-2 rounded-full text-text-muted hover:text-primary hover:bg-bg-secondary transition-colors cursor-pointer"
            >
              <SlidersHorizontal class="w-4 h-4" />
            </button>
            <button
              v-if="messages.length > 0"
              type="button"
              @click="clearConversation"
              title="Limpar conversa"
              class="p-2 rounded-full text-text-muted hover:text-rose-500 hover:bg-bg-secondary transition-colors cursor-pointer"
            >
              <Trash2 class="w-4 h-4" />
            </button>
            <button
              type="button"
              @click="closeWidget"
              aria-label="Fechar"
              class="p-2 rounded-full text-text-muted hover:text-text hover:bg-bg-secondary transition-colors cursor-pointer"
            >
              <X class="w-4.5 h-4.5" />
            </button>
          </div>
        </header>

        <!-- Background Execution Banner -->
        <div
          v-if="runningJobsCount > 0"
          class="shrink-0 px-4 py-2 bg-primarySoft/70 dark:bg-bg-secondary border-b border-border/70 flex items-center gap-2 text-[0.72rem] text-primary font-medium"
        >
          <Loader2 class="w-3.5 h-3.5 animate-spin shrink-0" />
          <span class="leading-snug">
            Executando em segundo plano — pode fechar esta janela que eu te aviso assim que terminar!
          </span>
        </div>

        <!-- Main Scrollable Area -->
        <div
          ref="scrollContainerRef"
          class="flex-1 overflow-y-auto custom-scrollbar"
        >
          <!-- Hostinger-style Start Screen when conversation is empty -->
          <div
            v-if="messages.length === 0"
            class="h-full flex flex-col justify-between px-5 pt-7 pb-4"
          >
            <div class="flex flex-col items-center text-center gap-3.5">
              <button
                type="button"
                @click="textareaRef?.focus()"
                class="focus:outline-none cursor-pointer"
                :aria-label="agentName"
              >
                <TatyAgentOrb :size="88" :mood="orbMood" />
              </button>
              <div class="space-y-1">
                <h2 class="text-lg font-display font-bold text-text tracking-tight">
                  Como posso te ajudar hoje?
                </h2>
                <p class="text-xs text-text-muted max-w-[280px] mx-auto leading-relaxed">
                  Mande qualquer comando e continue usando o app — executo em segundo plano e te notifico pra verificar.
                </p>
              </div>
            </div>

            <!-- Vertical Starter List with Dividers -->
            <menu class="mt-5 divide-y divide-border/70 border-t border-border/70" aria-label="Sugestões rápidas">
              <li v-for="(starter, idx) in STARTER_PROMPTS" :key="idx">
                <button
                  type="button"
                  @click="handleSend(starter.prompt)"
                  :disabled="isSubmitting"
                  class="w-full py-3 px-1 flex items-center gap-3 text-left text-[0.8rem] font-medium text-text hover:text-primary transition-colors cursor-pointer disabled:opacity-50"
                >
                  <span class="w-6 h-6 rounded-lg bg-primarySoft/70 dark:bg-bg-secondary text-primary flex items-center justify-center shrink-0">
                    <component :is="starter.icon" class="w-3.5 h-3.5" />
                  </span>
                  <span class="truncate">{{ starter.label }}</span>
                </button>
              </li>
            </menu>
          </div>

          <!-- Active Chat Transcript -->
          <div v-else class="p-4 space-y-3">
            <div
              v-for="(msg, mIdx) in messages"
              :key="msg.id"
              class="flex flex-col"
              :class="msg.role === 'user' ? 'items-end' : 'items-start'"
            >
              <div
                class="max-w-[88%] rounded-2xl px-3.5 py-2.5 text-[0.8rem] leading-relaxed break-words"
                :class="
                  msg.role === 'user'
                    ? 'bg-primary text-white rounded-br-sm whitespace-pre-wrap'
                    : msg.status === 'error'
                      ? 'bg-rose-50 dark:bg-rose-950/30 border border-rose-300 dark:border-rose-800 text-rose-900 dark:text-rose-200 rounded-bl-sm'
                      : 'bg-bg-secondary border border-border text-text rounded-bl-sm'
                "
              >
                <div v-if="msg.role === 'assistant' && msg.status === 'error'" class="flex items-center gap-1.5 font-bold mb-1 text-xs">
                  <AlertCircle class="w-3.5 h-3.5" />
                  Aviso
                </div>
                <template v-if="msg.role === 'user'">{{ sanitizeVisibleUserMessage(msg.content) }}</template>
                <div
                  v-else
                  class="agent-md-content [&>*:first-child]:mt-0 [&>*:last-child]:mb-0"
                  v-html="renderAgentMarkdown(sanitizeVisibleAssistantMessage(msg.content))"
                />

                <!-- Retry Button on Error -->
                <div
                  v-if="msg.role === 'assistant' && msg.status === 'error'"
                  class="mt-2.5 pt-2 border-t border-rose-300/60 dark:border-rose-800/60 flex items-center"
                >
                  <button
                    type="button"
                    @click="handleRetryForError(mIdx)"
                    :disabled="isSubmitting || runningJobsCount > 0"
                    class="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-[0.72rem] font-bold bg-surface border border-rose-300 dark:border-rose-700 text-rose-700 dark:text-rose-200 hover:bg-rose-100 dark:hover:bg-rose-900/40 transition-colors cursor-pointer disabled:opacity-40"
                  >
                    <RotateCcw class="w-3 h-3" />
                    <span>Tentar novamente</span>
                  </button>
                </div>

                <!-- Action Verification Links -->
                <div v-if="msg.actions && msg.actions.length > 0" class="mt-2.5 pt-2 border-t border-border/60 flex flex-wrap gap-1.5">
                  <button
                    v-for="(act, aIdx) in msg.actions"
                    :key="aIdx"
                    type="button"
                    @click="handleNavigateAction(act.dashboard_url || act.url)"
                    class="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg text-[0.7rem] font-bold bg-surface border border-border text-primary hover:border-primary transition-colors cursor-pointer"
                  >
                    <CheckCircle2 v-if="act.ok !== false" class="w-3 h-3 text-emerald-500" />
                    <span>{{ act.dashboard_label || act.title || 'Verificar no painel' }}</span>
                    <ExternalLink class="w-2.5 h-2.5" />
                  </button>
                </div>
              </div>
            </div>

            <!-- Live Running Job Bubble (clean & concise) -->
            <div
              v-if="runningJobsCount > 0"
              class="flex items-start"
            >
              <div class="max-w-[88%] rounded-2xl rounded-bl-sm bg-bg-secondary border border-primary/35 px-3.5 py-2.5 text-xs text-text space-y-1">
                <div class="flex items-center gap-2 font-bold text-primary">
                  <Loader2 class="w-3.5 h-3.5 animate-spin" />
                  Processando em segundo plano...
                </div>
                <p class="text-[0.72rem] text-text-muted leading-snug">
                  Pode fechar o pop-up ou sair do sistema tranquilamente — eu continuo executando e te aviso quando terminar.
                </p>
              </div>
            </div>
          </div>
        </div>

        <!-- Stacked Composer Footer (Hostinger Style) -->
        <footer class="shrink-0 p-3 border-t border-border/70 bg-surface space-y-1.5">
          <!-- Attached File / Photo Preview (Foto, PDF, Word, Excel, Áudio) -->
          <div
            v-if="attachedFileDataUrl"
            class="flex items-center gap-2.5 px-2.5 py-1.5 rounded-xl bg-bg-secondary border border-primary/40"
          >
            <img
              v-if="attachedIsImage"
              :src="attachedFileDataUrl"
              alt="Imagem anexada"
              class="w-10 h-10 rounded-lg object-cover border border-border shrink-0"
            />
            <div
              v-else
              class="w-10 h-10 rounded-lg bg-primary/15 text-primary border border-primary/30 flex items-center justify-center shrink-0"
            >
              <FileText class="w-5 h-5" />
            </div>
            <div class="flex-1 min-w-0">
              <div class="text-[0.72rem] font-semibold text-text truncate">{{ attachedFileName || 'anexo' }}</div>
              <div class="text-[0.66rem] text-emerald-500">
                {{ attachedIsImage ? 'Foto/print' : 'Arquivo' }} pronto para envio ({{ attachedFileSizeLabel }})
              </div>
            </div>
            <button
              type="button"
              @click="clearAttachedFile"
              class="p-1 rounded-lg hover:bg-surface text-text-muted hover:text-text cursor-pointer"
              title="Remover anexo"
            >
              <X class="w-3.5 h-3.5" />
            </button>
          </div>

          <input
            ref="fileInputRef"
            type="file"
            accept="image/*,.pdf,.doc,.docx,.xls,.xlsx,.ppt,.pptx,.txt,.csv,.zip,.mp3,.ogg,.wav,.m4a"
            class="hidden"
            @change="handleFilePick"
          />

          <div class="rounded-2xl border border-border bg-input focus-within:border-primary transition-colors px-2.5 py-2 flex items-end gap-1.5">
            <button
              type="button"
              @click="fileInputRef?.click()"
              title="Anexar foto, PDF, Word, planilha ou áudio (ou cole print com Ctrl+V)"
              aria-label="Anexar arquivo"
              class="w-8 h-8 rounded-full flex items-center justify-center shrink-0 text-text-muted hover:text-primary hover:bg-primary/10 transition-colors cursor-pointer"
            >
              <Paperclip class="w-4 h-4" />
            </button>
            <textarea
              ref="textareaRef"
              v-model="inputText"
              rows="1"
              maxlength="10000"
              placeholder="Peça algo, anexe foto/PDF/Word ou cole print (Ctrl+V)..."
              aria-label="Enviar mensagem para Taty's Agent"
              @input="autoResizeTextarea"
              @keydown="handleKeydown"
              @paste="handlePaste"
              class="flex-1 resize-none bg-transparent text-[0.82rem] text-text placeholder:text-text-muted focus:outline-none max-h-[132px] py-1 leading-snug"
            />
            <button
              type="button"
              @click="handleSend()"
              :disabled="(!inputText.trim() && !attachedFileDataUrl) || isSubmitting"
              aria-label="Enviar"
              class="w-8 h-8 rounded-full flex items-center justify-center shrink-0 transition-all cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed"
              :class="
                (inputText.trim() || attachedFileDataUrl) && !isSubmitting
                  ? 'bg-primary text-white hover:bg-primary-hover shadow-sm'
                  : 'bg-bg-secondary text-text-muted'
              "
            >
              <Loader2 v-if="isSubmitting" class="w-4 h-4 animate-spin" />
              <ArrowUp v-else class="w-4 h-4" />
            </button>
          </div>
          <p class="text-[0.66rem] text-text-muted text-center">
            Anexe foto, PDF, Word ou cole prints (Ctrl+V) para o agente enviar no WhatsApp.
          </p>
        </footer>
      </section>
    </Transition>

    <!-- Static Floating Launcher Button (official Taty's English Class icon) -->
    <button
      type="button"
      @click="toggleWidget"
      :aria-label="isOpen ? 'Minimizar Taty\'s Agent' : 'Abrir Taty\'s Agent'"
      :title="`${agentName} — Clique para abrir`"
      class="pointer-events-auto group relative w-14 h-14 rounded-full bg-surface shadow-xl hover:shadow-2xl hover:scale-105 active:scale-95 transition-all flex items-center justify-center cursor-pointer ring-2 ring-[var(--bg)]"
    >
      <!-- Spinning ring ONLY while a background task is actively running -->
      <span
        v-if="runningJobsCount > 0"
        class="absolute inset-[-4px] rounded-full border-2 border-transparent border-t-primary border-r-fuchsia-400 animate-spin pointer-events-none"
      />

      <TatiLogo :size="52" class-name="border-0 shadow-none" />

      <!-- Unread Completed Notification Badge -->
      <span
        v-if="unreadCompletedCount > 0 && !isOpen"
        class="absolute -top-1 -right-1 min-w-[20px] h-5 px-1.5 rounded-full bg-emerald-500 text-white text-[0.68rem] font-extrabold flex items-center justify-center shadow-md ring-2 ring-surface"
      >
        {{ unreadCompletedCount > 9 ? '9+' : unreadCompletedCount }}
      </span>

      <!-- Running Background Task Indicator Dot -->
      <span
        v-else-if="runningJobsCount > 0 && !isOpen"
        class="absolute -top-0.5 -right-0.5 w-3.5 h-3.5 rounded-full bg-amber-500 ring-2 ring-surface animate-pulse"
      />
    </button>
  </div>
</template>

<style scoped>
.agent-panel-enter-active,
.agent-panel-leave-active {
  transition: opacity 200ms ease, transform 220ms cubic-bezier(0.2, 0.8, 0.2, 1);
  transform-origin: bottom right;
}

.agent-panel-enter-from,
.agent-panel-leave-to {
  opacity: 0;
  transform: translateY(14px) scale(0.95);
}
</style>
