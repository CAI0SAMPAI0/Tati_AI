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
const STORAGE_CHAT_PREFIX = 'tati_agent_chat_v1:';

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

function readStoredChat(username: string): HermesChatTurn[] {
  if (!username) return [];
  try {
    const raw = localStorage.getItem(`${STORAGE_CHAT_PREFIX}${username}`);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed.slice(-80) : [];
  } catch {
    return [];
  }
}

function writeStoredChat(username: string, turns: HermesChatTurn[]) {
  if (!username) return;
  try {
    localStorage.setItem(`${STORAGE_CHAT_PREFIX}${username}`, JSON.stringify(turns.slice(-80)));
  } catch {
    // ignore quota errors
  }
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

  const currentUsername = computed(() => String(authStore.user?.username || '').trim().toLowerCase());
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

  function setMessages(next: HermesChatTurn[]) {
    messages.value = next.slice(-80);
    if (currentUsername.value) {
      writeStoredChat(currentUsername.value, messages.value);
    }
  }

  function mergeServerHistoryWithRunningJobs(serverHistory: HermesChatTurn[], jobList: TatyAgentBgJob[]) {
    const merged: HermesChatTurn[] = Array.isArray(serverHistory) ? [...serverHistory] : [];
    // Ensure any still-running background job prompts appear in the chat even after page reload or re-login
    for (const job of jobList) {
      if (job.status !== 'running' || !job.prompt) continue;
      const alreadyShown = merged.some(
        (m) => m.role === 'user' && m.content.trim() === job.prompt.trim() && m.id === `job_user_${job.job_id}`,
      );
      const lastMsg = merged[merged.length - 1];
      const matchesLast = lastMsg && lastMsg.role === 'user' && lastMsg.content.trim() === job.prompt.trim();
      if (!alreadyShown && !matchesLast) {
        merged.push({
          id: `job_user_${job.job_id}`,
          role: 'user',
          content: job.prompt,
          created_at: job.created_at || new Date().toISOString(),
        });
      }
    }
    setMessages(merged);
  }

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

  async function refreshJobsAndHistory() {
    if (!isStaff.value) return;
    try {
      const res = await apiGet<{ ok: boolean; jobs: TatyAgentBgJob[]; history?: HermesChatTurn[] }>(
        ENDPOINTS.DASHBOARD_CONFIG_HERMES_JOBS,
      );
      if (res?.ok) {
        const previouslyRunning = new Set(
          jobs.value.filter((j) => j.status === 'running').map((j) => j.job_id),
        );
        if (Array.isArray(res.jobs)) {
          jobs.value = res.jobs;
        }
        if (Array.isArray(res.history)) {
          mergeServerHistoryWithRunningJobs(res.history, jobs.value);
        }
        for (const j of jobs.value) {
          if (previouslyRunning.has(j.job_id) && j.status !== 'running') {
            handleJobFinishedNotification(j);
          }
        }
        if (runningJobsCount.value > 0) {
          ensurePollingRunningJobs();
        } else {
          stopPollingIfIdle();
        }
      }
    } catch {
      // Non-blocking (e.g. during staggered backend rollout)
    }
  }

  function openWidget() {
    isOpen.value = true;
    unreadCompletedCount.value = 0;
    // Always sync latest persisted history & background tasks when reopening
    void refreshJobsAndHistory();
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

    const actions: HermesChatAction[] =
      Array.isArray(job.actions) && job.actions.length > 0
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

    setMessages([
      ...messages.value,
      {
        id: msgId,
        role: 'assistant',
        content: job.reply || job.reply_preview || job.error || 'Tarefa concluída.',
        status: job.status === 'completed' ? 'ok' : 'error',
        actions,
        created_at: job.finished_at || new Date().toISOString(),
      },
    ]);
  }

  function stopPollingIfIdle() {
    if (runningJobsCount.value === 0 && pollTimer) {
      clearInterval(pollTimer);
      pollTimer = null;
    }
  }

  function ensurePollingRunningJobs() {
    if (pollTimer || runningJobsCount.value === 0) return;
    pollTimer = setInterval(() => {
      if (!isStaff.value || runningJobsCount.value === 0) {
        stopPollingIfIdle();
        return;
      }
      void refreshJobsAndHistory();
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
      // Keep localStorage intact for next login, only clear in-memory state on logout
      initializedForUser.value = null;
      isOpen.value = false;
      messages.value = [];
      jobs.value = [];
      stopPollingIfIdle();
      return;
    }
    const uname = currentUsername.value;
    if (!force && initializedForUser.value === uname) return;

    initializedForUser.value = uname;

    // Instant restore from localStorage so reopening/refreshing never flashes empty
    const cachedTurns = readStoredChat(uname);
    if (cachedTurns.length > 0 && messages.value.length === 0) {
      messages.value = cachedTurns;
    }

    isLoadingInitial.value = true;
    try {
      const [cfgRes, jobsRes] = await Promise.all([
        apiGet<any>(ENDPOINTS.DASHBOARD_CONFIG_INTEGRATIONS).catch(() => null),
        apiGet<{ ok: boolean; jobs: TatyAgentBgJob[]; history?: HermesChatTurn[] }>(
          ENDPOINTS.DASHBOARD_CONFIG_HERMES_JOBS,
        ).catch(() => null),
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

      if (jobsRes?.ok && Array.isArray(jobsRes.jobs)) {
        jobs.value = jobsRes.jobs;
      }

      const authoritativeHistory =
        Array.isArray(jobsRes?.history)
          ? jobsRes.history
          : Array.isArray(cfgRes?.hermes_chat_history)
            ? cfgRes.hermes_chat_history
            : null;

      if (authoritativeHistory) {
        mergeServerHistoryWithRunningJobs(authoritativeHistory, jobs.value);
      }

      if (runningJobsCount.value > 0) {
        ensurePollingRunningJobs();
      }
    } finally {
      isLoadingInitial.value = false;
    }
  }

  async function sendInBackground(
    text: string,
    attachment?: {
      file_base64: string;
      file_filename?: string;
      file_mimetype?: string;
      is_image?: boolean;
    } | null,
  ): Promise<boolean> {
    const clean = (text || '').trim();
    if ((!clean && !attachment?.file_base64) || isSubmitting.value || !isStaff.value) return false;
    const effectiveText = clean || `Enviar arquivo anexado: ${attachment?.file_filename || 'anexo'}`;

    isSubmitting.value = true;
    const attachBadge = attachment?.file_base64
      ? attachment.is_image
        ? `🖼️ [${attachment.file_filename || 'imagem'}] `
        : `📎 [${attachment.file_filename || 'arquivo'}] `
      : '';
    const optimisticUserMsg: HermesChatTurn = {
      id: `user_${Date.now()}`,
      role: 'user',
      content: `${attachBadge}${effectiveText}`,
      created_at: new Date().toISOString(),
    };
    setMessages([...messages.value, optimisticUserMsg]);

    const bodyPayload: Record<string, any> = { message: effectiveText };
    if (attachment?.file_base64) {
      bodyPayload.file_base64 = attachment.file_base64;
      if (attachment.file_filename) {
        bodyPayload.file_filename = attachment.file_filename;
      }
      if (attachment.file_mimetype) {
        bodyPayload.file_mimetype = attachment.file_mimetype;
      }
    }

    try {
      try {
        const res = await apiPost<any>(ENDPOINTS.DASHBOARD_CONFIG_HERMES_CHAT_ASYNC, bodyPayload);
        if (res?.ok && res.job) {
          upsertJob(res.job as TatyAgentBgJob);
          ensurePollingRunningJobs();
          return true;
        }
        setMessages([
          ...messages.value,
          {
            id: `err_${Date.now()}`,
            role: 'assistant',
            content: res?.message || 'Não foi possível iniciar a tarefa em segundo plano.',
            status: 'error',
            created_at: new Date().toISOString(),
          },
        ]);
        return false;
      } catch (asyncErr: any) {
        const status = Number(asyncErr?.status || asyncErr?.response?.status || 0);
        const msgStr = String(asyncErr?.message || '');
        const isNotFound = status === 404 || msgStr.includes('404') || msgStr.toLowerCase().includes('not found');
        if (!isNotFound) throw asyncErr;

        // Graceful fallback to synchronous /chat if frontend deploys ahead of backend VPS rollout
        const syncRes = await apiPost<any>(ENDPOINTS.DASHBOARD_CONFIG_HERMES_CHAT, {
          message: clean,
        });
        if (Array.isArray(syncRes?.history)) {
          setMessages(syncRes.history);
        } else {
          setMessages([
            ...messages.value,
            {
              id: `sync_rep_${Date.now()}`,
              role: 'assistant',
              content: syncRes?.reply || '(Sem resposta)',
              status: syncRes?.ok ? 'ok' : 'error',
              actions: syncRes?.actions || [],
              created_at: new Date().toISOString(),
            },
          ]);
        }
        triggerHappyMood();
        return Boolean(syncRes?.ok);
      }
    } catch (err: any) {
      setMessages([
        ...messages.value,
        {
          id: `err_${Date.now()}`,
          role: 'assistant',
          content: err?.message || "Erro ao enviar comando para o Taty's Agent.",
          status: 'error',
          created_at: new Date().toISOString(),
        },
      ]);
      return false;
    } finally {
      isSubmitting.value = false;
    }
  }

  async function clearConversation() {
    try {
      await apiDelete<any>(ENDPOINTS.DASHBOARD_CONFIG_HERMES_CHAT);
      setMessages([]);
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
    refreshJobsAndHistory,
    sendInBackground,
    clearConversation,
  };
}
