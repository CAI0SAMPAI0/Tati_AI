<script setup lang="ts">
import { ref, computed, onMounted, onUnmounted, nextTick } from 'vue';
import { RouterLink } from 'vue-router';
import {
  Send,
  Volume2,
  Mic,
  Square,
  X,
  ArrowLeft,
  Award,
  Download,
  ArrowRight,
  Loader2,
  RotateCcw,
  Flag,
  CheckCircle2,
} from 'lucide-vue-next';
import { apiPost } from '@/api/client';
import { ENDPOINTS } from '@/api/endpoints';
import { isApkOrStandalone } from '@/router';
import { useAuth } from '@/composables/useAuth';
import { useToast } from '@/composables/useToast';
import { useAudioRecorder } from '@/composables/useAudioRecorder';
import { ACCENTS } from '@/constants/accents';

interface Message {
  id: string;
  role: 'assistant' | 'user';
  content: string;
  audio_b64?: string;
  isInitial?: boolean;
}

interface ScoreBreakdown {
  [level: string]: { correct: number; total: number };
}

const { setSession } = useAuth();
const toast = useToast();
const {
  isRecording: isMediaRecording,
  recordingDuration,
  startRecording: startMediaRecording,
  stopRecording: stopMediaRecording,
  cancelRecording: cancelMediaRecording,
} = useAudioRecorder();

const showBackToLanding = ref(typeof window !== 'undefined' ? !isApkOrStandalone() : true);

const sessionId = ref<string | null>(null);
const messages = ref<Message[]>([]);
const inputText = ref('');
const inputRef = ref<HTMLInputElement | null>(null);
const currentQuestion = ref(1);
const totalQuestions = ref(8);
const isLoading = ref(false);
const isInitializing = ref(true);
const initError = ref('');
const accent = ref<string>('en-US');
const hasTeacherTatyAccent = computed(() => ACCENTS.some((a) => a.id === 'teacher_taty'));
const isCompleted = ref(false);
const assessedLevel = ref<string | null>(null);
const scores = ref<ScoreBreakdown | null>(null);

// Audio playback
const playingAudioId = ref<string | null>(null);
let audioElement: HTMLAudioElement | null = null;

// Speech recording / transcription state
const isTranscribing = ref(false);
const isSpeechRecRecording = ref(false);
let speechRecognition: any = null;
let autoStopTimer: number | null = null;

const isRecording = computed(() => isMediaRecording.value || isSpeechRecRecording.value);

// Completion Form State
const fullName = ref('');
const email = ref('');
const wantAccount = ref(true);
const username = ref('');
const password = ref('');
const confirmPassword = ref('');
const isSubmittingForm = ref(false);
const formSubmitted = ref(false);
const submitMessage = ref('');
const accountCreated = ref(false);
const downloadPdfB64 = ref<string | null>(null);

const messagesContainer = ref<HTMLDivElement | null>(null);

const levelLabel = computed(() => {
  switch (assessedLevel.value) {
    case 'A1':
      return 'Iniciante (Beginner)';
    case 'A2':
      return 'Básico (Elementary)';
    case 'B1':
      return 'Intermediário (Intermediate)';
    case 'B2':
      return 'Independente (Upper-Intermediate)';
    default:
      return 'Avaliação CEFR';
  }
});

const scoreRows = computed(() => {
  if (!scores.value) return [];
  return ['A1', 'A2', 'B1', 'B2']
    .filter((lvl) => scores.value && scores.value[lvl])
    .map((lvl) => {
      const s = scores.value![lvl];
      const total = s.total || 0;
      const correct = s.correct || 0;
      const pct = total > 0 ? Math.round((correct / total) * 100) : 0;
      return { level: lvl, correct, total, pct };
    });
});

function formatDuration(sec: number): string {
  const m = Math.floor(sec / 60);
  const s = sec % 60;
  return `${m}:${s.toString().padStart(2, '0')}`;
}

function escapeHtml(raw: string): string {
  return raw
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function formatMessageHtml(content: string): string {
  const escaped = escapeHtml(content || '');
  return escaped
    .replace(/^\s*---\s*$/gm, '<hr class="my-2.5 border-border/70" />')
    .replace(/\*\*(.+?)\*\*/g, '<strong class="font-bold text-text">$1</strong>')
    .replace(/\n/g, '<br />');
}

function scrollToBottom() {
  nextTick(() => {
    if (messagesContainer.value) {
      messagesContainer.value.scrollTop = messagesContainer.value.scrollHeight;
    }
  });
}

function stopAudioPlayback() {
  if (audioElement) {
    audioElement.pause();
    audioElement = null;
  }
  playingAudioId.value = null;
}

function playAudio(msgId: string, b64?: string) {
  if (!b64) return;
  if (playingAudioId.value === msgId) {
    stopAudioPlayback();
    return;
  }
  stopAudioPlayback();

  const src = b64.startsWith('data:') ? b64 : `data:audio/mp3;base64,${b64}`;
  audioElement = new Audio(src);
  playingAudioId.value = msgId;

  audioElement.onended = () => {
    playingAudioId.value = null;
  };
  audioElement.onerror = () => {
    playingAudioId.value = null;
  };

  audioElement.play().catch(() => {
    playingAudioId.value = null;
  });
}

function clearAutoStopTimer() {
  if (autoStopTimer !== null) {
    window.clearTimeout(autoStopTimer);
    autoStopTimer = null;
  }
}

async function startTest() {
  isInitializing.value = true;
  initError.value = '';
  isCompleted.value = false;
  assessedLevel.value = null;
  scores.value = null;
  formSubmitted.value = false;
  downloadPdfB64.value = null;
  stopAudioPlayback();

  try {
    const res = await apiPost<any>(ENDPOINTS.LEVELING_PUBLIC_START, {
      total_questions: 8,
      accent: accent.value,
    });

    if (!res?.session_id) {
      throw new Error('Sessão de avaliação não retornada pelo servidor.');
    }

    sessionId.value = res.session_id;
    totalQuestions.value = res.total_questions || 8;
    currentQuestion.value = res.current_question || 1;

    const initialMsg: Message = {
      id: `assistant-${Date.now()}`,
      role: 'assistant',
      content:
        res.reply ||
        res.message ||
        "Hello! Welcome to your CEFR English level assessment. What's your name and where are you from?",
      audio_b64: res.audio_b64 || res.audio || undefined,
      isInitial: true,
    };
    messages.value = [initialMsg];

    if (initialMsg.audio_b64) {
      playAudio(initialMsg.id, initialMsg.audio_b64);
    }
  } catch (err: any) {
    console.error('Error starting leveling test:', err);
    sessionId.value = null;
    initError.value =
      err?.data?.detail ||
      err?.message ||
      'Não foi possível iniciar o teste CEFR agora. Tente novamente em instantes.';
    toast.error(initError.value);
  } finally {
    isInitializing.value = false;
    scrollToBottom();
  }
}

function hasMediaRecorderSupport(): boolean {
  return (
    typeof window !== 'undefined' &&
    typeof navigator !== 'undefined' &&
    !!navigator.mediaDevices?.getUserMedia &&
    typeof window.MediaRecorder !== 'undefined'
  );
}

function startWebSpeechFallback() {
  const SpeechRec = (window as any).SpeechRecognition || (window as any).webkitSpeechRecognition;
  if (!SpeechRec) {
    toast.error('Seu navegador não suporta gravação de áudio. Digite sua resposta ou use Chrome/Safari/Edge.');
    return;
  }

  try {
    speechRecognition = new SpeechRec();
    speechRecognition.lang = accent.value === 'en-GB' ? 'en-GB' : 'en-US';
    speechRecognition.continuous = false;
    speechRecognition.interimResults = false;

    speechRecognition.onresult = (e: any) => {
      const transcript = e?.results?.[0]?.[0]?.transcript?.trim();
      if (transcript) {
        inputText.value = inputText.value.trim()
          ? `${inputText.value.trim()} ${transcript}`
          : transcript;
        nextTick(() => inputRef.value?.focus());
      }
      isSpeechRecRecording.value = false;
    };

    speechRecognition.onerror = (e: any) => {
      isSpeechRecRecording.value = false;
      const code = e?.error || '';
      if (code === 'not-allowed' || code === 'service-not-allowed') {
        toast.error('Permissão do microfone negada. Libere o acesso ao microfone nas configurações do navegador.');
      } else if (code === 'no-speech') {
        toast.error('Nenhuma fala detectada. Tente falar mais perto do microfone.');
      } else if (code !== 'aborted') {
        toast.error('Não foi possível capturar o áudio. Tente novamente ou digite sua resposta.');
      }
    };

    speechRecognition.onend = () => {
      isSpeechRecRecording.value = false;
    };

    speechRecognition.start();
    isSpeechRecRecording.value = true;
  } catch (err) {
    console.error('SpeechRecognition fallback error:', err);
    isSpeechRecRecording.value = false;
    toast.error('Não foi possível iniciar o microfone neste navegador.');
  }
}

async function handleStartMic() {
  if (!sessionId.value) {
    toast.error('Inicie ou recarregue o teste antes de gravar.');
    return;
  }
  if (isLoading.value || isTranscribing.value) return;

  stopAudioPlayback();

  if (hasMediaRecorderSupport()) {
    try {
      await startMediaRecording();
      clearAutoStopTimer();
      autoStopTimer = window.setTimeout(() => {
        if (isMediaRecording.value) {
          handleStopAndTranscribe();
        }
      }, 60_000);
    } catch (err: any) {
      console.error('Microphone access error:', err);
      const errName = err?.name || '';
      if (errName === 'NotAllowedError' || errName === 'PermissionDeniedError') {
        toast.error('Permissão do microfone negada. Libere o acesso ao microfone no cadeado da barra de endereço.');
      } else if (errName === 'NotFoundError' || errName === 'DevicesNotFoundError') {
        toast.error('Nenhum microfone foi encontrado neste dispositivo.');
      } else if (errName === 'NotReadableError') {
        toast.error('O microfone está sendo usado por outro aplicativo. Feche-o e tente novamente.');
      } else {
        toast.error('Não foi possível acessar o microfone. Verifique as permissões do navegador.');
      }
    }
  } else {
    startWebSpeechFallback();
  }
}

async function handleStopAndTranscribe() {
  clearAutoStopTimer();

  if (isSpeechRecRecording.value && speechRecognition) {
    try {
      speechRecognition.stop();
    } catch {}
    isSpeechRecRecording.value = false;
    return;
  }

  if (!isMediaRecording.value) return;

  try {
    const { base64 } = await stopMediaRecording();
    if (!base64 || !sessionId.value) {
      toast.error('Gravação vazia. Tente falar novamente.');
      return;
    }

    isTranscribing.value = true;
    const res = await apiPost<{ ok?: boolean; text?: string; transcription?: string }>(
      ENDPOINTS.LEVELING_PUBLIC_TRANSCRIBE,
      {
        session_id: sessionId.value,
        audio: base64,
        accent: accent.value,
      }
    );

    const transcript = (res?.text || res?.transcription || '').trim();
    if (transcript) {
      inputText.value = inputText.value.trim()
        ? `${inputText.value.trim()} ${transcript}`
        : transcript;
      nextTick(() => inputRef.value?.focus());
    } else {
      toast.error('Não foi possível entender o áudio. Tente falar um pouco mais perto do microfone.');
    }
  } catch (err: any) {
    console.error('Error transcribing public leveling audio:', err);
    toast.error(
      err?.data?.detail ||
        err?.message ||
        'Erro ao transcrever o áudio. Tente gravar novamente ou digite sua resposta.'
    );
  } finally {
    isTranscribing.value = false;
  }
}

function handleCancelMic() {
  clearAutoStopTimer();
  if (isMediaRecording.value) {
    cancelMediaRecording();
  }
  if (isSpeechRecRecording.value && speechRecognition) {
    try {
      speechRecognition.abort();
    } catch {}
    isSpeechRecRecording.value = false;
  }
}

function toggleRecording() {
  if (isRecording.value) {
    handleStopAndTranscribe();
  } else {
    handleStartMic();
  }
}

async function submitStepText(text: string) {
  if (!text || isLoading.value || !sessionId.value) return;

  const userMsg: Message = {
    id: `user-${Date.now()}`,
    role: 'user',
    content: text,
  };
  messages.value.push(userMsg);
  scrollToBottom();

  isLoading.value = true;
  try {
    const res = await apiPost<any>(ENDPOINTS.LEVELING_PUBLIC_STEP, {
      session_id: sessionId.value,
      user_text: text,
      accent: accent.value,
    });

    if (res?.ok === false) {
      toast.error(res.reply || 'Sessão expirada. Reinicie o teste.');
      return;
    }

    if (res.current_question) currentQuestion.value = res.current_question;
    if (res.total_questions) totalQuestions.value = res.total_questions;

    const botMsg: Message = {
      id: `assistant-${Date.now()}`,
      role: 'assistant',
      content: res.reply || res.message || 'Thank you for your answer.',
      audio_b64: res.audio_b64 || res.audio || undefined,
    };
    messages.value.push(botMsg);

    if (botMsg.audio_b64) {
      playAudio(botMsg.id, botMsg.audio_b64);
    }

    if (res.completed || res.is_completed || res.new_level || res.assessed_level) {
      isCompleted.value = true;
      assessedLevel.value = res.new_level || res.assessed_level || 'A1';
      scores.value = res.scores || null;
      if (res.pdf_b64) downloadPdfB64.value = res.pdf_b64;
    }
  } catch (err: any) {
    console.error('Error submitting answer:', err);
    // Remove optimistic bubble and restore input so user can retry cleanly
    messages.value = messages.value.filter((m) => m.id !== userMsg.id);
    if (text !== '/finish') {
      inputText.value = text;
    }
    toast.error(
      err?.data?.detail ||
        err?.message ||
        'Erro ao enviar sua resposta. Tente novamente.'
    );
  } finally {
    isLoading.value = false;
    scrollToBottom();
  }
}

async function handleSendMessage() {
  const text = inputText.value.trim();
  if (!text || isLoading.value || isRecording.value || isTranscribing.value || !sessionId.value) {
    return;
  }
  inputText.value = '';
  await submitStepText(text);
}

async function handleFinishEarly() {
  if (isLoading.value || !sessionId.value) return;
  handleCancelMic();
  await submitStepText('/finish');
}

function triggerPdfDownload() {
  if (!downloadPdfB64.value) return;
  try {
    const binary = atob(downloadPdfB64.value);
    const bytes = new Uint8Array(binary.length);
    for (let i = 0; i < binary.length; i++) {
      bytes[i] = binary.charCodeAt(i);
    }
    const blob = new Blob([bytes], { type: 'application/pdf' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `CEFR_Report_${assessedLevel.value || 'Result'}.pdf`;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
  } catch (err) {
    console.error('Error downloading PDF:', err);
    toast.error('Não foi possível baixar o arquivo PDF.');
  }
}

async function handleCompleteForm() {
  if (!fullName.value.trim()) {
    toast.error('Por favor, informe seu nome.');
    return;
  }
  if (!email.value.trim() || !email.value.includes('@')) {
    toast.error('Por favor, informe um e-mail válido para receber o relatório em PDF.');
    return;
  }

  if (wantAccount.value) {
    if (!username.value.trim() || !password.value) {
      toast.error('Escolha um nome de usuário e uma senha.');
      return;
    }
    if (password.value.length < 6) {
      toast.error('A senha precisa ter pelo menos 6 caracteres.');
      return;
    }
    if (password.value !== confirmPassword.value) {
      toast.error('As senhas não coincidem.');
      return;
    }
  }

  isSubmittingForm.value = true;
  try {
    const res = await apiPost<any>(ENDPOINTS.LEVELING_PUBLIC_SUBMIT, {
      session_id: sessionId.value,
      name: fullName.value.trim(),
      email: email.value.trim(),
      create_account: wantAccount.value,
      username: wantAccount.value ? username.value.trim() : undefined,
      password: wantAccount.value ? password.value : undefined,
    });

    if (res?.pdf_b64) {
      downloadPdfB64.value = res.pdf_b64;
    }
    if (res?.assigned_level) {
      assessedLevel.value = res.assigned_level;
    }

    const tokenPayload = res?.token_response || res;
    if (tokenPayload?.access_token && tokenPayload?.user) {
      setSession(tokenPayload.access_token, tokenPayload.user, tokenPayload.refresh_token);
      accountCreated.value = true;
    } else {
      accountCreated.value = Boolean(res?.account_created);
    }

    submitMessage.value =
      res?.message ||
      (res?.email_sent
        ? 'Relatório em PDF enviado para o seu e-mail com sucesso!'
        : 'Diagnóstico gerado com sucesso! Você pode baixar o PDF abaixo.');
    formSubmitted.value = true;
    toast.success(submitMessage.value);
  } catch (err: any) {
    console.error('Error completing leveling:', err);
    toast.error(
      err?.data?.detail ||
        err?.message ||
        'Não foi possível salvar seu resultado agora. Tente novamente.'
    );
  } finally {
    isSubmittingForm.value = false;
  }
}

onMounted(() => {
  showBackToLanding.value = !isApkOrStandalone();
  startTest();
});

onUnmounted(() => {
  clearAutoStopTimer();
  stopAudioPlayback();
  handleCancelMic();
});
</script>

<template>
  <div class="min-h-screen bg-bg text-text flex flex-col">
    <!-- Topbar -->
    <header class="border-b border-border bg-surface/80 backdrop-blur-md px-4 md:px-8 py-3.5 flex items-center justify-between sticky top-0 z-40">
      <div class="flex items-center gap-3">
        <RouterLink
          :to="showBackToLanding ? '/' : '/login'"
          class="flex items-center gap-1.5 text-xs font-bold text-text-muted hover:text-text transition-colors"
        >
          <ArrowLeft :size="16" />
          <span>Voltar</span>
        </RouterLink>
        <span class="text-border">|</span>
        <div class="flex items-center gap-2">
          <Award :size="18" class="text-primary" />
          <span class="font-bold text-text text-sm">Teste de Nivelamento CEFR</span>
        </div>
      </div>

      <div class="flex items-center gap-3">
        <!-- Accent toggle -->
        <div class="flex items-center gap-1 bg-bg-secondary p-1 rounded-xl text-xs font-bold border border-border/60">
          <button
            v-if="hasTeacherTatyAccent"
            type="button"
            @click="accent = 'teacher_taty'"
            :class="[
              'px-2.5 py-1 rounded-lg transition-colors cursor-pointer',
              accent === 'teacher_taty' ? 'bg-primary text-white' : 'text-text-muted hover:text-text',
            ]"
          >
            🎙️ Taty
          </button>
          <button
            type="button"
            @click="accent = 'en-US'"
            :class="[
              'px-2.5 py-1 rounded-lg transition-colors cursor-pointer',
              accent === 'en-US' ? 'bg-primary text-white' : 'text-text-muted hover:text-text',
            ]"
          >
            🇺🇸 US
          </button>
          <button
            type="button"
            @click="accent = 'en-GB'"
            :class="[
              'px-2.5 py-1 rounded-lg transition-colors cursor-pointer',
              accent === 'en-GB' ? 'bg-primary text-white' : 'text-text-muted hover:text-text',
            ]"
          >
            🇬🇧 UK
          </button>
        </div>

        <RouterLink to="/login" class="text-xs font-bold text-primary hover:underline">
          Entrar
        </RouterLink>
      </div>
    </header>

    <!-- Main Container -->
    <main class="flex-1 max-w-4xl w-full mx-auto p-4 md:p-6 flex flex-col tati-page-enter">
      <!-- Progress Bar -->
      <div v-if="!isCompleted && !initError" class="mb-4 space-y-1.5">
        <div class="flex justify-between items-center text-xs font-bold text-text-muted">
          <span>Pergunta {{ currentQuestion }} de {{ totalQuestions }}</span>
          <div class="flex items-center gap-3">
            <span>{{ Math.min(100, Math.round((currentQuestion / Math.max(1, totalQuestions)) * 100)) }}%</span>
            <button
              v-if="sessionId && currentQuestion > 1 && !isLoading"
              type="button"
              @click="handleFinishEarly"
              class="inline-flex items-center gap-1 text-[11px] font-semibold text-text-muted hover:text-primary transition-colors cursor-pointer"
              title="Encerrar e calcular nível com base nas respostas enviadas"
            >
              <Flag :size="12" />
              <span>Encerrar agora</span>
            </button>
          </div>
        </div>
        <div class="w-full h-2 rounded-full bg-border overflow-hidden">
          <div
            class="h-full bg-primary transition-all duration-300 rounded-full"
            :style="{ width: `${Math.min(100, (currentQuestion / Math.max(1, totalQuestions)) * 100)}%` }"
          />
        </div>
      </div>

      <!-- INIT ERROR STATE -->
      <div
        v-if="initError && !isInitializing"
        class="rounded-3xl border border-border bg-surface p-8 text-center space-y-4 my-auto shadow-sm"
      >
        <p class="text-sm font-bold text-danger">{{ initError }}</p>
        <button
          type="button"
          @click="startTest"
          class="inline-flex items-center gap-2 rounded-xl bg-primary px-6 py-2.5 text-xs font-bold text-white hover:opacity-90 cursor-pointer"
        >
          <RotateCcw :size="14" />
          <span>Tentar Novamente</span>
        </button>
      </div>

      <!-- COMPLETED STATE: CEFR CERTIFICATE CARD & REGISTRATION -->
      <div
        v-else-if="isCompleted"
        class="rounded-3xl border border-border bg-surface p-6 md:p-10 shadow-xl space-y-8 animate-fade-in my-auto"
      >
        <div class="text-center space-y-3">
          <div
            class="inline-flex items-center justify-center w-16 h-16 rounded-3xl bg-primary/10 text-primary shadow-sm shadow-primary/20"
          >
            <Award :size="36" />
          </div>
          <h2 class="text-3xl font-black text-text tracking-tight">Parabéns! Teste Concluído</h2>
          <p class="text-xs text-text-muted max-w-md mx-auto">
            A Teacher Tatiana avaliou suas respostas e determinou seu nível de proficiência em inglês:
          </p>
        </div>

        <!-- Level Display Card -->
        <div class="max-w-xs mx-auto rounded-2xl border-2 border-primary bg-primary/5 p-6 text-center space-y-2">
          <p class="text-xs font-bold text-primary uppercase tracking-widest">Nível Estimado</p>
          <div class="text-6xl font-black text-primary">{{ assessedLevel || 'A1' }}</div>
          <p class="text-xs font-semibold text-text-muted">{{ levelLabel }}</p>
        </div>

        <!-- CEFR Score Breakdown -->
        <div v-if="scoreRows.length" class="grid grid-cols-2 sm:grid-cols-4 gap-3 max-w-xl mx-auto">
          <div
            v-for="row in scoreRows"
            :key="row.level"
            class="rounded-xl border border-border bg-bg-secondary/60 p-3 text-center"
          >
            <p class="text-[11px] font-bold text-text-muted uppercase">Nível {{ row.level }}</p>
            <p class="text-lg font-black text-text mt-0.5">{{ row.correct }}/{{ row.total }}</p>
            <p class="text-[11px] font-semibold text-primary">{{ row.pct }}%</p>
          </div>
        </div>

        <!-- Registration & Report Form -->
        <div v-if="!formSubmitted" class="max-w-md mx-auto space-y-4 pt-4 border-t border-border/60">
          <h3 class="font-bold text-text text-sm text-center">Receber Relatório em PDF e Salvar Diagnóstico</h3>

          <div class="space-y-3">
            <div>
              <label class="block text-[11px] font-bold text-text-muted uppercase mb-1">Seu Nome</label>
              <input
                v-model="fullName"
                type="text"
                class="w-full rounded-xl border border-border bg-bg-secondary/40 px-3 py-2.5 text-xs text-text focus:border-primary focus:outline-hidden"
                placeholder="Seu nome completo"
              />
            </div>

            <div>
              <label class="block text-[11px] font-bold text-text-muted uppercase mb-1">Seu E-mail</label>
              <input
                v-model="email"
                type="email"
                class="w-full rounded-xl border border-border bg-bg-secondary/40 px-3 py-2.5 text-xs text-text focus:border-primary focus:outline-hidden"
                placeholder="seu.email@exemplo.com"
              />
            </div>

            <div class="flex items-center gap-2 pt-1">
              <input
                v-model="wantAccount"
                type="checkbox"
                id="createAcc"
                class="rounded border-border text-primary cursor-pointer"
              />
              <label for="createAcc" class="text-xs text-text font-medium cursor-pointer">
                Criar conta gratuita já configurada no meu nível ({{ assessedLevel || 'A1' }})
              </label>
            </div>

            <div v-if="wantAccount" class="space-y-3 pt-2">
              <div>
                <label class="block text-[11px] font-bold text-text-muted uppercase mb-1">Nome de Usuário</label>
                <input
                  v-model="username"
                  type="text"
                  class="w-full rounded-xl border border-border bg-bg-secondary/40 px-3 py-2.5 text-xs text-text focus:border-primary focus:outline-hidden"
                  placeholder="usuario"
                />
              </div>

              <div>
                <label class="block text-[11px] font-bold text-text-muted uppercase mb-1">Senha</label>
                <input
                  v-model="password"
                  type="password"
                  class="w-full rounded-xl border border-border bg-bg-secondary/40 px-3 py-2.5 text-xs text-text focus:border-primary focus:outline-hidden"
                  placeholder="Mínimo 6 caracteres"
                />
              </div>

              <div>
                <label class="block text-[11px] font-bold text-text-muted uppercase mb-1">Confirmar Senha</label>
                <input
                  v-model="confirmPassword"
                  type="password"
                  class="w-full rounded-xl border border-border bg-bg-secondary/40 px-3 py-2.5 text-xs text-text focus:border-primary focus:outline-hidden"
                  placeholder="Repita sua senha"
                />
              </div>
            </div>

            <button
              type="button"
              :disabled="isSubmittingForm"
              @click="handleCompleteForm"
              class="w-full rounded-xl bg-primary py-3 text-xs font-bold text-white shadow-md hover:opacity-90 disabled:opacity-50 cursor-pointer flex items-center justify-center gap-2 mt-4"
            >
              <Loader2 v-if="isSubmittingForm" class="animate-spin" :size="16" />
              <span>{{ wantAccount ? 'Gerar PDF e Criar Conta' : 'Receber Relatório em PDF' }}</span>
            </button>
          </div>
        </div>

        <div v-else class="text-center space-y-4 pt-4 border-t border-border/60">
          <div class="inline-flex items-center gap-2 text-xs text-emerald-600 dark:text-emerald-400 font-bold">
            <CheckCircle2 :size="16" />
            <span>{{ submitMessage || 'Seus resultados foram registrados com sucesso!' }}</span>
          </div>

          <div class="flex flex-wrap items-center justify-center gap-3">
            <button
              v-if="downloadPdfB64"
              type="button"
              @click="triggerPdfDownload"
              class="inline-flex items-center gap-2 rounded-xl border border-border bg-bg-secondary px-6 py-3 text-xs font-bold text-text hover:border-primary/50 cursor-pointer transition-colors"
            >
              <Download :size="14" />
              <span>Baixar Relatório em PDF</span>
            </button>

            <RouterLink
              :to="accountCreated ? '/chat' : '/login?tab=register'"
              class="inline-flex items-center gap-2 rounded-xl bg-primary px-8 py-3 text-xs font-bold text-white shadow-md hover:opacity-90"
            >
              <span>{{ accountCreated ? 'Iniciar Prática no Chat' : 'Acessar Plataforma' }}</span>
              <ArrowRight :size="14" />
            </RouterLink>
          </div>
        </div>
      </div>

      <!-- ACTIVE TEST INTERACTION: CHAT + AUDIO + INPUT -->
      <div v-else class="flex-1 flex flex-col rounded-3xl border border-border bg-surface overflow-hidden shadow-sm">
        <!-- Messages Area -->
        <div ref="messagesContainer" class="flex-1 overflow-y-auto p-4 md:p-6 space-y-4">
          <!-- Initializing loader -->
          <div v-if="isInitializing" class="flex flex-col items-center justify-center py-16 gap-3 text-text-muted">
            <Loader2 class="animate-spin text-primary" :size="28" />
            <p class="text-xs font-semibold">Preparando suas perguntas com a Teacher Tatiana...</p>
          </div>

          <template v-else>
            <div
              v-for="msg in messages"
              :key="msg.id"
              :class="['flex items-start gap-3', msg.role === 'user' ? 'justify-end' : 'justify-start']"
            >
              <div
                v-if="msg.role === 'assistant'"
                class="w-8 h-8 rounded-full overflow-hidden bg-primary/10 text-primary flex items-center justify-center font-bold text-xs shrink-0 border border-primary/20"
              >
                <img src="/images/tati_logo.jpg" alt="Teacher Tati" class="w-full h-full object-cover" />
              </div>

              <div
                :class="[
                  'rounded-2xl p-4 max-w-[85%] text-xs md:text-[13px] leading-relaxed space-y-2.5',
                  msg.role === 'user'
                    ? 'bg-primary text-white rounded-tr-xs font-medium'
                    : 'bg-bg-secondary text-text rounded-tl-xs border border-border/60',
                ]"
              >
                <div v-if="msg.role === 'assistant'" v-html="formatMessageHtml(msg.content)" />
                <p v-else class="whitespace-pre-wrap">{{ msg.content }}</p>

                <!-- Audio button if available -->
                <button
                  v-if="msg.audio_b64"
                  type="button"
                  @click="playAudio(msg.id, msg.audio_b64)"
                  :class="[
                    'inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg text-[11px] font-bold transition-colors cursor-pointer',
                    playingAudioId === msg.id
                      ? 'bg-primary text-white animate-pulse'
                      : 'bg-surface text-text border border-border/60 hover:border-primary/40',
                  ]"
                >
                  <Volume2 :size="13" />
                  <span>{{ playingAudioId === msg.id ? 'Tocando áudio...' : 'Ouvir pronúncia' }}</span>
                </button>
              </div>
            </div>

            <!-- Loading response indicator -->
            <div v-if="isLoading" class="flex items-center gap-2 text-xs text-text-muted italic p-2">
              <Loader2 class="animate-spin text-primary" :size="14" />
              <span>Teacher Tatiana está avaliando sua resposta...</span>
            </div>
          </template>
        </div>

        <!-- Input Bar -->
        <div class="border-t border-border p-3 md:p-4 bg-surface flex items-center gap-2">
          <!-- Recording / Transcribing Active State -->
          <template v-if="isRecording">
            <button
              type="button"
              @click="handleCancelMic"
              class="rounded-xl p-2.5 bg-bg-secondary text-text-muted hover:text-danger transition-colors cursor-pointer"
              title="Cancelar gravação"
            >
              <X :size="18" />
            </button>

            <div
              class="flex-1 flex items-center justify-center gap-2 rounded-xl border border-danger/40 bg-danger/10 px-4 py-2.5 text-xs font-bold text-danger"
            >
              <span class="w-2 h-2 rounded-full bg-danger animate-pulse" />
              <span>
                {{
                  isMediaRecording
                    ? `Gravando áudio... ${formatDuration(recordingDuration)} (toque para transcrever)`
                    : 'Ouvindo sua voz... fale em inglês'
                }}
              </span>
            </div>

            <button
              type="button"
              @click="handleStopAndTranscribe"
              class="rounded-xl bg-danger p-2.5 text-white hover:opacity-90 transition-opacity cursor-pointer shadow-xs"
              title="Parar e transcrever"
            >
              <Square :size="16" class="fill-current" />
            </button>
          </template>

          <template v-else-if="isTranscribing">
            <div
              class="flex-1 flex items-center justify-center gap-2 rounded-xl border border-primary/30 bg-primary/5 px-4 py-2.5 text-xs font-bold text-primary"
            >
              <Loader2 class="animate-spin" :size="15" />
              <span>Transcrevendo sua fala em inglês...</span>
            </div>
          </template>

          <!-- Standard Input + Mic + Send -->
          <template v-else>
            <button
              type="button"
              @click="toggleRecording"
              :disabled="isInitializing || isLoading || !sessionId"
              class="rounded-xl p-2.5 bg-bg-secondary text-text-muted hover:text-primary hover:bg-primary/10 transition-colors cursor-pointer disabled:opacity-40"
              title="Responder falando no microfone"
            >
              <Mic :size="18" />
            </button>

            <input
              ref="inputRef"
              v-model="inputText"
              type="text"
              @keydown.enter="handleSendMessage"
              :disabled="isInitializing || isLoading || !sessionId"
              placeholder="Digite ou grave sua resposta em inglês..."
              class="flex-1 rounded-xl border border-border bg-bg-secondary/60 px-4 py-2.5 text-xs md:text-sm text-text placeholder:text-text-muted focus:border-primary focus:outline-hidden disabled:opacity-50"
            />

            <button
              type="button"
              :disabled="!inputText.trim() || isLoading || !sessionId"
              @click="handleSendMessage"
              class="rounded-xl bg-primary p-2.5 text-white hover:opacity-90 disabled:opacity-40 transition-opacity cursor-pointer shadow-xs"
              title="Enviar resposta"
            >
              <Send :size="16" />
            </button>
          </template>
        </div>
      </div>
    </main>
  </div>
</template>
