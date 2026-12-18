<script setup lang="ts">
import { ref, onMounted, onUnmounted } from 'vue';
import {
  Mic,
  Square,
  Upload,
  Play,
  RefreshCw,
  CheckCircle2,
  Wifi,
  WifiOff,
  Sparkles,
  Trash2,
  Volume2,
} from 'lucide-vue-next';
import { apiGet, apiPost, apiPut, apiDelete, apiUpload, API_BASE } from '@/api/client';
import { ENDPOINTS } from '@/api/endpoints';
import { syncDynamicAccents } from '@/constants/accents';
import { useToast } from '@/composables/useToast';

defineProps<{
  isProgrammerSandbox?: boolean;
}>();

const toast = useToast();

const isLoading = ref(true);
const serverStatus = ref<any>(null);
const profile = ref<any>(null);
const suggestedScript = ref('');

// Recording state
const isRecording = ref(false);
const recordingSeconds = ref(0);
let mediaRecorder: MediaRecorder | null = null;
let mediaStream: MediaStream | null = null;
let recordChunks: BlobPart[] = [];
let recordInterval: ReturnType<typeof setInterval> | null = null;

const audioBlob = ref<Blob | null>(null);
const audioFilename = ref('teacher_taty_sample.webm');
const audioPreviewUrl = ref('');
const savedSampleUrl = ref('');
const displayNameInput = ref('Teacher Taty');

const isCloning = ref(false);
const isTestingTts = ref(false);
const isToggling = ref(false);
const isSavingSpeed = ref(false);
const speechSpeed = ref(0.92);
const testPhrase = ref("Hello! I'm Teacher Taty. Let's practice English together today!");
const testAudioUrl = ref('');

const SPEED_PRESETS = [
  { label: '0.80x (Bem pausado)', value: 0.8 },
  { label: '0.90x (Didático)', value: 0.9 },
  { label: '1.00x (Normal)', value: 1.0 },
  { label: '1.10x (Fluente)', value: 1.1 },
];

async function loadSavedSampleAudio() {
  if (!profile.value?.has_reference_audio) {
    if (savedSampleUrl.value) {
      URL.revokeObjectURL(savedSampleUrl.value);
      savedSampleUrl.value = '';
    }
    return;
  }
  try {
    const token = typeof window !== 'undefined' ? localStorage.getItem('token') : null;
    const base = API_BASE.replace(/\/$/, '');
    const url = `${base}${ENDPOINTS.DASHBOARD_CONFIG_VOICE_CLONE_SAMPLE}?v=${Date.now()}`;
    const resp = await fetch(url, {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    });
    if (!resp.ok) return;
    const blob = await resp.blob();
    if (savedSampleUrl.value) URL.revokeObjectURL(savedSampleUrl.value);
    savedSampleUrl.value = URL.createObjectURL(blob);
  } catch {
    // Silencioso se o navegador cancelar
  }
}

async function loadStatus() {
  isLoading.value = true;
  try {
    const res = await apiGet<any>(ENDPOINTS.DASHBOARD_CONFIG_VOICE_CLONE_STATUS);
    serverStatus.value = res?.server || null;
    profile.value = res?.profile || null;
    suggestedScript.value = res?.suggested_script || '';
    if (profile.value?.display_name) {
      displayNameInput.value = profile.value.display_name;
    }
    if (typeof profile.value?.speech_speed === 'number' && !Number.isNaN(profile.value.speech_speed)) {
      speechSpeed.value = Number(profile.value.speech_speed.toFixed(2));
    }
    await loadSavedSampleAudio();
  } catch (err: any) {
    toast.error(err?.message || 'Erro ao verificar status da voz.');
  } finally {
    isLoading.value = false;
  }
}

async function startRecording() {
  if (!navigator.mediaDevices?.getUserMedia) {
    toast.error('Seu navegador não suporta gravação de microfone. Use o upload de arquivo.');
    return;
  }
  try {
    mediaStream = await navigator.mediaDevices.getUserMedia({ audio: true });
    recordChunks = [];
    const mimeType = MediaRecorder.isTypeSupported('audio/webm;codecs=opus')
      ? 'audio/webm;codecs=opus'
      : 'audio/webm';
    mediaRecorder = new MediaRecorder(mediaStream, { mimeType });
    mediaRecorder.ondataavailable = (ev) => {
      if (ev.data && ev.data.size > 0) recordChunks.push(ev.data);
    };
    mediaRecorder.onstop = () => {
      const blob = new Blob(recordChunks, { type: mimeType });
      audioBlob.value = blob;
      audioFilename.value = 'teacher_taty_mic.webm';
      if (audioPreviewUrl.value) URL.revokeObjectURL(audioPreviewUrl.value);
      audioPreviewUrl.value = URL.createObjectURL(blob);
      stopMediaTracks();
    };
    mediaRecorder.start();
    isRecording.value = true;
    recordingSeconds.value = 0;
    recordInterval = setInterval(() => {
      recordingSeconds.value += 1;
      if (recordingSeconds.value >= 45) stopRecording();
    }, 1000);
  } catch (err: any) {
    toast.error(err?.message || 'Permissão de microfone negada.');
  }
}

function stopMediaTracks() {
  if (recordInterval) {
    clearInterval(recordInterval);
    recordInterval = null;
  }
  if (mediaStream) {
    mediaStream.getTracks().forEach((t) => t.stop());
    mediaStream = null;
  }
}

function stopRecording() {
  if (mediaRecorder && isRecording.value) {
    mediaRecorder.stop();
  }
  isRecording.value = false;
}

function handleFileSelect(ev: Event) {
  const input = ev.target as HTMLInputElement;
  const file = input?.files?.[0];
  if (!file) return;
  audioBlob.value = file;
  audioFilename.value = file.name || 'teacher_taty_upload.wav';
  if (audioPreviewUrl.value) URL.revokeObjectURL(audioPreviewUrl.value);
  audioPreviewUrl.value = URL.createObjectURL(file);
}

async function handleCloneVoice(activateAfter = false) {
  if (!audioBlob.value) {
    toast.info('Grave sua voz pelo microfone ou selecione um arquivo de áudio primeiro.');
    return;
  }
  isCloning.value = true;
  try {
    const fd = new FormData();
    fd.append('audio', audioBlob.value, audioFilename.value);
    fd.append('display_name', displayNameInput.value.trim() || 'Teacher Taty');
    fd.append('language', 'Auto');
    fd.append('activate', activateAfter ? 'true' : 'false');

    const res = await apiUpload<any>(ENDPOINTS.DASHBOARD_CONFIG_VOICE_CLONE_RECORD, fd, {
      timeoutMs: 90000,
    });
    if (res?.ok) {
      profile.value = res.profile || null;
      audioBlob.value = null;
      if (audioPreviewUrl.value) {
        URL.revokeObjectURL(audioPreviewUrl.value);
        audioPreviewUrl.value = '';
      }
      if (res.cloned_remote) {
        toast.success('Amostra salva, transcrita automaticamente e voz clonada com sucesso!');
      } else if (res.warning) {
        toast.info(res.warning);
      }
      await syncDynamicAccents(true);
      await loadStatus();
    }
  } catch (err: any) {
    toast.error(err?.message || 'Erro ao clonar voz.');
  } finally {
    isCloning.value = false;
  }
}

async function handleSaveSpeed(nextSpeed?: number) {
  if (typeof nextSpeed === 'number') {
    speechSpeed.value = Number(nextSpeed.toFixed(2));
  }
  if (!profile.value?.exists) return;
  isSavingSpeed.value = true;
  try {
    const res = await apiPut<any>(ENDPOINTS.DASHBOARD_CONFIG_VOICE_CLONE_SETTINGS, {
      speech_speed: speechSpeed.value,
    });
    if (res?.ok) {
      profile.value = res.profile || profile.value;
      toast.success(`Velocidade da voz salva em ${speechSpeed.value.toFixed(2)}x!`);
    }
  } catch (err: any) {
    toast.error(err?.message || 'Erro ao salvar velocidade da voz.');
  } finally {
    isSavingSpeed.value = false;
  }
}

async function handleTestVoice() {
  isTestingTts.value = true;
  try {
    if (
      profile.value?.exists &&
      Math.abs((profile.value.speech_speed ?? 0.92) - speechSpeed.value) >= 0.01
    ) {
      const saved = await apiPut<any>(ENDPOINTS.DASHBOARD_CONFIG_VOICE_CLONE_SETTINGS, {
        speech_speed: speechSpeed.value,
      }).catch(() => null);
      if (saved?.ok && saved.profile) {
        profile.value = saved.profile;
      }
    }
    const res = await apiPost<any>(
      ENDPOINTS.DASHBOARD_CONFIG_VOICE_CLONE_TEST,
      {
        text: testPhrase.value.trim(),
        speed: speechSpeed.value,
      },
      { timeoutMs: 90000 },
    );
    if (res?.audio_base64) {
      const bin = atob(res.audio_base64);
      const bytes = new Uint8Array(bin.length);
      for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
      const blob = new Blob([bytes], { type: res.mime_type || 'audio/mpeg' });
      if (testAudioUrl.value) URL.revokeObjectURL(testAudioUrl.value);
      testAudioUrl.value = URL.createObjectURL(blob);
      const player = new Audio(testAudioUrl.value);
      player.play().catch(() => {});
      toast.success('Áudio sintetizado com a voz clonada!');
    }
  } catch (err: any) {
    toast.error(err?.message || 'Não foi possível sintetizar o teste de voz.');
  } finally {
    isTestingTts.value = false;
  }
}

async function handleToggleActive(nextActive: boolean) {
  isToggling.value = true;
  try {
    const res = await apiPut<any>(ENDPOINTS.DASHBOARD_CONFIG_VOICE_CLONE_TOGGLE, {
      is_active: nextActive,
    });
    if (res?.ok) {
      profile.value = res.profile || null;
      await syncDynamicAccents(true);
      toast.success(
        nextActive
          ? 'Accent "Teacher Taty" ativado! Já aparece na seleção de sotaques.'
          : 'Accent "Teacher Taty" desativado. Alunos continuam usando os accents padrão.',
      );
    }
  } catch (err: any) {
    toast.error(err?.message || 'Não foi possível alterar o status da voz.');
  } finally {
    isToggling.value = false;
  }
}

async function handleDeleteVoice() {
  if (!window.confirm('Remover a amostra gravada e desativar o accent Teacher Taty?')) return;
  try {
    await apiDelete(ENDPOINTS.DASHBOARD_CONFIG_VOICE_CLONE);
    profile.value = null;
    audioBlob.value = null;
    if (audioPreviewUrl.value) {
      URL.revokeObjectURL(audioPreviewUrl.value);
      audioPreviewUrl.value = '';
    }
    if (savedSampleUrl.value) {
      URL.revokeObjectURL(savedSampleUrl.value);
      savedSampleUrl.value = '';
    }
    await syncDynamicAccents(true);
    toast.info('Perfil de voz clonada removido.');
  } catch (err: any) {
    toast.error(err?.message || 'Erro ao remover perfil.');
  }
}

onMounted(() => {
  loadStatus();
});

onUnmounted(() => {
  stopMediaTracks();
  if (audioPreviewUrl.value) URL.revokeObjectURL(audioPreviewUrl.value);
  if (savedSampleUrl.value) URL.revokeObjectURL(savedSampleUrl.value);
  if (testAudioUrl.value) URL.revokeObjectURL(testAudioUrl.value);
});
</script>

<template>
  <div class="space-y-5">
    <!-- Technical Server Status Banner — Programmer ONLY -->
    <section
      v-if="isProgrammerSandbox"
      class="bg-surface border border-border rounded-2xl p-5 flex flex-col md:flex-row md:items-center justify-between gap-4"
    >
      <div class="flex items-start gap-3">
        <div class="w-10 h-10 rounded-xl bg-primarySoft dark:bg-bg-secondary text-primary flex items-center justify-center shrink-0">
          <Volume2 class="w-5 h-5" />
        </div>
        <div class="space-y-1">
          <div class="flex items-center gap-2 flex-wrap">
            <h2 class="text-base font-display font-bold text-text">Clonagem de Voz — Accent "Teacher Taty"</h2>
            <span
              v-if="serverStatus?.online"
              class="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-[0.68rem] font-bold bg-emerald-100 dark:bg-emerald-900/40 text-emerald-700 dark:text-emerald-300"
            >
              <Wifi class="w-3 h-3" /> Servidor de Voz Online ({{ serverStatus.device || 'cpu' }})
            </span>
            <span
              v-else
              class="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-[0.68rem] font-bold bg-amber-100 dark:bg-amber-900/40 text-amber-800 dark:text-amber-200"
            >
              <WifiOff class="w-3 h-3" /> Servidor de Voz offline / não configurado
            </span>
            <span
              v-if="profile?.is_active"
              class="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-[0.68rem] font-bold bg-primary/15 text-primary"
            >
              <CheckCircle2 class="w-3 h-3" /> Ativo nos Accents
            </span>
          </div>
          <p class="text-xs text-text-muted leading-relaxed">
            Grave uma amostra limpa de <strong>10 a 18 segundos falando em inglês</strong> para clonar a voz via <strong>PocketTTS (CPU leve)</strong>. Enquanto estiver desativado (ou offline), os alunos continuam usando normalmente todos os accents padrão do sistema.
          </p>
        </div>
      </div>

      <button
        type="button"
        @click="loadStatus"
        :disabled="isLoading"
        class="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl border border-border bg-bg-secondary text-xs font-bold text-text hover:border-primary cursor-pointer shrink-0"
      >
        <RefreshCw class="w-3.5 h-3.5" :class="{ 'animate-spin': isLoading }" />
        Verificar Servidor
      </button>
    </section>

    <!-- Recording & Cloning Studio -->
    <div class="grid grid-cols-1 lg:grid-cols-2 gap-5">
      <section class="bg-surface border border-border rounded-2xl p-6 space-y-4">
        <div class="flex items-center justify-between gap-2">
          <div class="flex items-center gap-2">
            <Mic class="w-4.5 h-4.5 text-primary" />
            <h3 class="text-sm font-display font-bold text-text">1. Gravar ou Enviar Amostra de Voz</h3>
          </div>
          <span
            v-if="!isProgrammerSandbox && profile?.is_active"
            class="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-[0.68rem] font-bold bg-primary/15 text-primary"
          >
            <CheckCircle2 class="w-3 h-3" /> Ativo
          </span>
        </div>

        <div class="rounded-xl bg-primarySoft/40 dark:bg-bg-secondary border border-primary/20 p-3.5 space-y-1.5">
          <div class="text-[0.7rem] font-bold uppercase tracking-wider text-primary">Texto sugerido em inglês (10–15s, ambiente silencioso)</div>
          <p class="text-xs text-text leading-relaxed italic">"{{ suggestedScript }}"</p>
          <p class="text-[0.68rem] text-text-muted">
            Dica: gravar a amostra falando em <strong>inglês</strong> em ambiente silencioso evita falhas no início das frases. A transcrição é feita automaticamente pelo sistema.
          </p>
        </div>

        <div class="flex flex-wrap items-center gap-2.5">
          <button
            v-if="!isRecording"
            type="button"
            @click="startRecording"
            class="inline-flex items-center gap-2 px-4 py-2.5 rounded-xl bg-rose-600 text-white text-xs font-bold hover:bg-rose-700 cursor-pointer shadow-sm"
          >
            <Mic class="w-4 h-4" />
            Gravar pelo Microfone
          </button>
          <button
            v-else
            type="button"
            @click="stopRecording"
            class="inline-flex items-center gap-2 px-4 py-2.5 rounded-xl bg-text text-bg text-xs font-bold animate-pulse cursor-pointer"
          >
            <Square class="w-4 h-4 fill-current" />
            Parar gravação ({{ recordingSeconds }}s)
          </button>

          <label class="inline-flex items-center gap-2 px-4 py-2.5 rounded-xl border border-border bg-bg-secondary text-xs font-bold text-text hover:border-primary cursor-pointer">
            <Upload class="w-4 h-4" />
            Enviar arquivo (.wav / .mp3 / .webm / .ogg)
            <input type="file" accept="audio/*" class="hidden" @change="handleFileSelect" />
          </label>
        </div>

        <!-- Preview da nova gravação/upload antes de salvar -->
        <div v-if="audioPreviewUrl" class="rounded-xl border border-primary/40 bg-primarySoft/20 p-3 space-y-2">
          <div class="text-[0.72rem] font-bold text-primary">Nova amostra pronta para clonar ({{ audioFilename }})</div>
          <audio :src="audioPreviewUrl" controls class="w-full h-9" />
        </div>

        <!-- Áudio já salvo no servidor (persiste após recarregar a página!) -->
        <div v-else-if="savedSampleUrl" class="rounded-xl border border-border bg-bg-secondary/60 p-3 space-y-2">
          <div class="flex items-center justify-between gap-2">
            <span class="text-[0.72rem] font-bold text-text">Amostra salva atualmente ({{ profile?.reference_audio_filename || 'áudio' }})</span>
            <span class="text-[0.65rem] font-semibold text-emerald-600 dark:text-emerald-400">Salvo</span>
          </div>
          <audio :src="savedSampleUrl" controls class="w-full h-9" />
          <p v-if="profile?.reference_transcript" class="text-[0.68rem] text-text-muted leading-relaxed">
            <strong class="text-text">Transcrição automática:</strong> {{ profile.reference_transcript }}
          </p>
        </div>

        <div class="space-y-1.5">
          <label class="text-xs font-semibold text-text">Nome do Accent</label>
          <input
            v-model="displayNameInput"
            type="text"
            class="w-full px-3 py-2 rounded-xl bg-input border border-border text-xs text-text"
          />
        </div>

        <div class="flex flex-wrap items-center gap-2 pt-1">
          <button
            type="button"
            @click="handleCloneVoice(false)"
            :disabled="isCloning || !audioBlob"
            class="inline-flex items-center gap-2 px-4 py-2.5 rounded-xl bg-primary text-white text-xs font-bold hover:bg-primary-hover disabled:opacity-50 cursor-pointer"
          >
            <Sparkles class="w-4 h-4" />
            {{ isCloning ? 'Transcrevendo e clonando...' : 'Salvar e Clonar Voz' }}
          </button>
          <button
            v-if="profile?.exists"
            type="button"
            @click="handleDeleteVoice"
            class="inline-flex items-center gap-1.5 px-3 py-2.5 rounded-xl border border-rose-500/40 text-rose-500 text-xs font-bold hover:bg-rose-500/10 cursor-pointer"
          >
            <Trash2 class="w-3.5 h-3.5" />
            Remover
          </button>
        </div>
      </section>

      <!-- Test & Activate Panel -->
      <section class="bg-surface border border-border rounded-2xl p-6 space-y-4">
        <div class="flex items-center gap-2">
          <Play class="w-4.5 h-4.5 text-primary" />
          <h3 class="text-sm font-display font-bold text-text">2. Testar e Liberar Accent "Teacher Taty"</h3>
        </div>

        <div v-if="profile?.exists" class="rounded-xl border border-border bg-bg-secondary/50 p-4 space-y-2 text-xs">
          <div class="flex items-center justify-between gap-2">
            <span class="font-bold text-text">{{ profile.display_name }}</span>
            <span v-if="isProgrammerSandbox" class="font-mono text-[0.68rem] text-text-muted">ID: {{ profile.remote_profile_id || 'aguardando sync' }}</span>
          </div>
          <div class="text-text-muted">
            Gravado por: <strong class="text-text">{{ profile.recorded_by || 'staff' }}</strong>
            · Status: <strong class="text-text">{{ profile.is_active ? 'Ativo para alunos' : 'Inativo (modo teste)' }}</strong>
          </div>
        </div>
        <div v-else class="rounded-xl border border-dashed border-border p-4 text-xs text-text-muted">
          Nenhuma amostra de voz gravada ainda. Grave ou envie um áudio ao lado para clonar a voz.
        </div>

        <!-- Speed Control -->
        <div class="rounded-xl border border-border bg-bg-secondary/40 p-4 space-y-3">
          <div class="flex items-center justify-between gap-2">
            <div>
              <div class="text-xs font-bold text-text">Velocidade da Fala</div>
              <p class="text-[0.68rem] text-text-muted">Ajuste o ritmo sem alterar o timbre da voz clonada (aplicado no teste e nos alunos).</p>
            </div>
            <span class="px-2.5 py-1 rounded-lg bg-primary/15 text-primary font-mono text-xs font-extrabold">
              {{ speechSpeed.toFixed(2) }}x
            </span>
          </div>

          <input
            v-model.number="speechSpeed"
            type="range"
            min="0.70"
            max="1.25"
            step="0.02"
            class="w-full accent-primary cursor-pointer"
          />

          <div class="flex flex-wrap items-center justify-between gap-2">
            <div class="flex flex-wrap gap-1.5">
              <button
                v-for="preset in SPEED_PRESETS"
                :key="preset.value"
                type="button"
                @click="handleSaveSpeed(preset.value)"
                class="px-2 py-1 rounded-lg text-[0.68rem] font-bold border transition-colors cursor-pointer"
                :class="
                  Math.abs(speechSpeed - preset.value) < 0.015
                    ? 'bg-primary text-white border-primary'
                    : 'bg-surface border-border text-text-muted hover:text-text hover:border-primary/40'
                "
              >
                {{ preset.label }}
              </button>
            </div>

            <button
              v-if="profile?.exists"
              type="button"
              @click="handleSaveSpeed()"
              :disabled="isSavingSpeed"
              class="px-3 py-1.5 rounded-lg bg-primary text-white text-[0.72rem] font-bold hover:bg-primary-hover disabled:opacity-50 cursor-pointer"
            >
              {{ isSavingSpeed ? 'Salvando...' : 'Salvar Velocidade' }}
            </button>
          </div>
        </div>

        <div class="space-y-1.5">
          <label class="text-xs font-semibold text-text">Frase de teste em inglês</label>
          <textarea
            v-model="testPhrase"
            rows="2"
            class="w-full px-3 py-2 rounded-xl bg-input border border-border text-xs text-text"
          />
          <button
            type="button"
            @click="handleTestVoice"
            :disabled="isTestingTts || !profile?.remote_profile_id || !serverStatus?.online"
            class="inline-flex items-center gap-2 px-4 py-2 rounded-xl border border-primary/40 bg-primarySoft dark:bg-bg-secondary text-primary text-xs font-bold hover:border-primary disabled:opacity-45 cursor-pointer"
          >
            <Play class="w-3.5 h-3.5" />
            {{ isTestingTts ? 'Sintetizando áudio...' : 'Ouvir Teste com Voz Clonada' }}
          </button>
          <audio v-if="testAudioUrl" :src="testAudioUrl" controls class="w-full h-9 mt-2" />
        </div>

        <div class="pt-3 border-t border-border flex items-center justify-between gap-3">
          <div>
            <div class="text-xs font-bold text-text">Exibir "Teacher Taty" nos Accents dos alunos</div>
            <p class="text-[0.7rem] text-text-muted">
              Ative quando o teste de áudio estiver do jeito que você gosta. Os outros accents continuam disponíveis normalmente.
            </p>
          </div>
          <button
            type="button"
            @click="handleToggleActive(!profile?.is_active)"
            :disabled="isToggling || !profile?.remote_profile_id"
            class="px-4 py-2 rounded-xl text-xs font-bold transition-colors disabled:opacity-45 cursor-pointer shrink-0"
            :class="
              profile?.is_active
                ? 'bg-rose-500/15 text-rose-600 dark:text-rose-400 border border-rose-500/30'
                : 'bg-emerald-600 text-white hover:bg-emerald-700'
            "
          >
            {{ profile?.is_active ? 'Desativar Accent' : 'Ativar Accent' }}
          </button>
        </div>
      </section>
    </div>
  </div>
</template>
