import { ref, computed } from 'vue';
import { apiGet, apiPost, apiDelete } from '@/api/client';
import { ENDPOINTS } from '@/api/endpoints';
import { useAuthStore } from '@/stores/auth';
import { useToast } from '@/composables/useToast';
import { canAccessDashboard } from '@/utils';
import type { HermesChatAction, HermesChatTurn, FloatingWidgetMode } from '@/components/dashboard/agent/types';

export interface TatyAgentBgJob {
  job_id: string;
  status: 'running' | 'completed' | 'failed';
  prompt: string;
  reply_preview?: string;
  reply?: string;
  actions?: HermesChatAction[];
  dashboard_url?: string;
  dashboard_label?: string;
  session_id?: string | null;
  source?: string;
  created_at?: string;
  finished_at?: string | null;
  error?: string | null;
}

const STORAGE_MODE_KEY = 'tati_agent_floating_mode';

function readStoredMode(): FloatingWidgetMode {
  try {
    const raw = localStorage.getItem(STORAGE_MODE_KEY);
    if (raw === 'both' || raw === 'dashboard_only' || raw === 'widget_only' || raw === 'disabled') {
      return raw;
    }
  } catch {
    // ignore
  }
  return 'both';
}

// Module-level singleton state so background tasks & chat survive route transitions
const isOpen = ref(false);
const widgetMode = ref<FloatingWidgetMode>(readStoredMode());
const agentName = ref("Taty's Agent");
const messages = ref<HermesChatTurn[]>([]);
const jobs = ref<TatyAgentBgJob[]>([]);
const unreadCompletedCount = ref(0);
const isSubmitting = ref(false);
const isLoadingInitial = ref(false);
const initializedForUser = ref<string | null>(null);
const orbMoodOverride = ref<'idle' | 'thinking' | 'happy' | null>(null);

let happyResetTimer: ReturnType<typeof setTimeout> | null = null;
let pollTimer: ReturnType<typeof setInterval> | null = null;
let listenersBound = false;

export function useTatyAgentWidget() {
  const authStore = useAuthStore();
  const toast = useToast();

  const isStaff = computed(() => Boolean(authStore.isAuthenticated && canAccessDashboard(authStore.user)));

  const isWidgetVisible = computed(() => {
    if (!isStaff.value) return false;
    return widgetMode.value === 'both' || widgetMode.value === 'widget_only';
  });

  const runningJobs = computed(() => jobs.value.filter((j) => j.status === 'running'));
  const runningJobsCount = computed(() => runningJobs.value.length);

  const orbMood = computed<'idle' | 'thinking' | 'happy'>(() => {
    if (isSubmitting.value || runningJobsCount.value > 0) return 'thinking';
    if (orbMoodOverride.value) return orbMoodOverride.value;
    return 'idle';
  });

  function setWidgetMode(mode: FloatingWidgetMode) {
    widgetMode.value = mode;
    try {
      localStorage.setItem(STORAGE_MODE_KEY, mode);
    } catch {
      // ignore
    }
    if (mode === 'dashboard_only' || mode === 'disabled') {
      isOpen.value = false;
    }
  }

  function setAgentName(name: string) {
    if (name && name.trim()) {
      agentName.value = name.trim();
    }
  }

  function triggerHappyMood() {
    orbMoodOverride.value = 'happy';
    if (happyResetTimer) clearTimeout(happyResetTimer);
    happyResetTimer = setTimeout(() => {
      orbMoodOverride.value = null;
    }, 6500);
  }

  function openWidget() {
    isOpen.value = true;
    unreadCompletedCount.value = 0;
  }

  function closeWidget() {
    isOpen.value = false;
  }

  function toggleWidget() {
    if (isOpen.value) {
      closeWidget();
    } else {
      openWidget();
    }
  }

  function upsertJob(incoming: TatyAgentBgJob) {
    const idx = jobs.value.findIndex((j) => j.job_id === incoming.job_id);
    if (idx >= 0) {
      const next = [...jobs.value];
      next[idx] = { ...next[idx], ...incoming };
      jobs.value = next;
    } else {
      jobs.value = [incoming, ...jobs.value].slice(0, 20);
    }
  }

  function applyCompletedJobToMessages(job: TatyAgentBgJob) {
    const msgId = `job_reply_${job.job_id}`;
    if (messages.value.some((m) => m.id === msgId)) return;

    const actions: HermesChatAction[] = Array.isArray(job.actions) && job.actions.length > 0
      ? job.actions
      : job.dashboard_url
        ? [
            {
              ok: job.status === 'completed',
              dashboard_url: job.dashboard_url,
              dashboard_label: job.dashboard_label || 'Verificar no painel',
            },
          ]
        : [];

    messages.value = [
      ...messages.value,
      {
        id: msgId,
        role: 'assistant',
        content: job.reply || job.reply_preview || job.error || 'Tarefa concluída.',
        status: job.status === 'completed' ? 'ok' : 'error',
        actions,
        created_at: job.finished_at || new Date().toISOString(),
      },
    ];
  }

  function stopPollingIfIdle() {
    if (runningJobsCount.value === 0 && pollTimer) {
      clearInterval(pollTimer);
      pollTimer = null;
    }
  }

  function ensurePollingRunningJobs() {
    if (pollTimer || runningJobsCount.value === 0) return;
    pollTimer = setInterval(async () => {
      if (!isStaff.value || runningJobsCount.value === 0) {
        stopPollingIfIdle();
        return;
      }
      try {
        const res = await apiGet<{ ok: boolean; jobs: TatyAgentBgJob[] }>(ENDPOINTS.DASHBOARD_CONFIG_HERMES_JOBS);
        if (res?.ok && Array.isArray(res.jobs)) {
          const previouslyRunning = new Set(
            jobs.value.filter((j) => j.status === 'running').map((j) => j.job_id),
          );
          jobs.value = res.jobs;
          for (const j of res.jobs) {
            if (previouslyRunning.has(j.job_id) && j.status !== 'running') {
              handleJobFinishedNotification(j);
            }
          }
        }
      } catch {
        // non-blocking
      } finally {
        stopPollingIfIdle();
      }
    }, 5000);
  }

  function handleJobFinishedNotification(job: TatyAgentBgJob) {
    upsertJob(job);
    applyCompletedJobToMessages(job);
    triggerHappyMood();
    stopPollingIfIdle();

    if (!isOpen.value) {
      unreadCompletedCount.value += 1;
      if (job.status === 'completed') {
        toast.success(`${agentName.value} concluiu sua tarefa! Clique no assistente para verificar.`);
      } else {
        toast.info(`${agentName.value} finalizou com um aviso — clique para verificar.`);
      }
    }
  }

  function bindGlobalListeners() {
    if (listenersBound || typeof window === 'undefined') return;
    listenersBound = true;

    window.addEventListener('hermes_job_completed', ((ev: CustomEvent) => {
      const data = ev.detail as TatyAgentBgJob | undefined;
      if (!data?.job_id) return;
      handleJobFinishedNotification(data);
    }) as EventListener);
  }

  async function initForCurrentStaff(force = false) {
    bindGlobalListeners();
    if (!isStaff.value) {
      initializedForUser.value = null;
      isOpen.value = false;
      messages.value = [];
      jobs.value = [];
      stopPollingIfIdle();
      return;
    }
    const uname = String(authStore.user?.username || '').toLowerCase();
    if (!force && initializedForUser.value === uname) return;

    initializedForUser.value = uname;
    isLoadingInitial.value = true;
    try {
      const [cfgRes, jobsRes] = await Promise.all([
        apiGet<any>(ENDPOINTS.DASHBOARD_CONFIG_INTEGRATIONS).catch(() => null),
        apiGet<{ ok: boolean; jobs: TatyAgentBgJob[] }>(ENDPOINTS.DASHBOARD_CONFIG_HERMES_JOBS).catch(() => null),
      ]);

      const ta = cfgRes?.hermes?.trail_agent;
      if (ta) {
        if (ta.floating_widget_mode) {
          setWidgetMode(ta.floating_widget_mode as FloatingWidgetMode);
        }
        if (ta.agent_name) {
          setAgentName(ta.agent_name);
        }
      }
      if (Array.isArray(cfgRes?.hermes_chat_history)) {
        messages.value = cfgRes.hermes_chat_history;
      }
      if (jobsRes?.ok && Array.isArray(jobsRes.jobs)) {
        jobs.value = jobsRes.jobs;
        if (runningJobsCount.value > 0) {
          ensurePollingRunningJobs();
        }
      }
    } finally {
      isLoadingInitial.value = false;
    }
  }

  async function sendInBackground(text: string): Promise<boolean> {
    const clean = (text || '').trim();
    if (!clean || isSubmitting.value || !isStaff.value) return false;

    isSubmitting.value = true;
    const optimisticUserMsg: HermesChatTurn = {
      id: `user_${Date.now()}`,
      role: 'user',
      content: clean,
      created_at: new Date().toISOString(),
    };
    messages.value = [...messages.value, optimisticUserMsg];

    try {
      const res = await apiPost<any>(ENDPOINTS.DASHBOARD_CONFIG_HERMES_CHAT_ASYNC, {
        message: clean,
      });
      if (res?.ok && res.job) {
        upsertJob(res.job as TatyAgentBgJob);
        ensurePollingRunningJobs();
        return true;
      }
      messages.value = [
        ...messages.value,
        {
          id: `err_${Date.now()}`,
          role: 'assistant',
          content: res?.message || 'Não foi possível iniciar a tarefa em segundo plano.',
          status: 'error',
          created_at: new Date().toISOString(),
        },
      ];
      return false;
    } catch (err: any) {
      messages.value = [
        ...messages.value,
        {
          id: `err_${Date.now()}`,
          role: 'assistant',
          content: err?.message || 'Erro ao enviar comando para o Taty\'s Agent.',
          status: 'error',
          created_at: new Date().toISOString(),
        },
      ];
      return false;
    } finally {
      isSubmitting.value = false;
    }
  }

  async function clearConversation() {
    try {
      await apiDelete<any>(ENDPOINTS.DASHBOARD_CONFIG_HERMES_CHAT);
      messages.value = [];
      toast.success('Conversa limpa.');
    } catch (err: any) {
      toast.error(err?.message || 'Erro ao limpar conversa.');
    }
  }

  return {
    isStaff,
    isWidgetVisible,
    widgetMode,
    agentName,
    isOpen,
    messages,
    jobs,
    runningJobs,
    runningJobsCount,
    unreadCompletedCount,
    isSubmitting,
    isLoadingInitial,
    orbMood,
    setWidgetMode,
    setAgentName,
    openWidget,
    closeWidget,
    toggleWidget,
    initForCurrentStaff,
    sendInBackground,
    clearConversation,
  };
}
