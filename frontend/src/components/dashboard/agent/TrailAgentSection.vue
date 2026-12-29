<script setup lang="ts">
import SkeletonBlock from '@/components/ui/SkeletonBlock.vue';
import { ref, computed, watch, onMounted, onUnmounted } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import {
  Bot,
  Save,
  Sparkles,
  Wifi,
  WifiOff,
  Target,
  BookOpen,
  Plug,
  FlaskConical,
  BarChart3,
  FileCode2,
  RefreshCw,
  Inbox,
  Wand2,
  Mic,
} from 'lucide-vue-next';
import { apiGet, apiPut, apiPost, apiDelete } from '@/api/client';
import { ENDPOINTS } from '@/api/endpoints';
import { useAuth } from '@/composables/useAuth';
import { useToast } from '@/composables/useToast';
import { useSetupVideoUpload } from '@/composables/useSetupVideoUpload';
import { useTatyAgentWidget } from '@/composables/useTatyAgentWidget';
import { peekActivityCache, setActivityCache, TTL_1_DAY_MS } from '@/utils/activityCache';

import AgentObjectiveTab from './AgentObjectiveTab.vue';
import AgentApprovalsTab from './AgentApprovalsTab.vue';
import FeedbacksSection from '../FeedbacksSection.vue';
import AgentWorkflowsTab from './AgentWorkflowsTab.vue';
import AgentKnowledgeTab from './AgentKnowledgeTab.vue';
import AgentConnectionsTab from './AgentConnectionsTab.vue';
import AgentSandboxTab from './AgentSandboxTab.vue';
import AgentMonthlyReportTab from './AgentMonthlyReportTab.vue';
import AgentPromptsTab from './AgentPromptsTab.vue';
import AgentVoiceCloneTab from './AgentVoiceCloneTab.vue';
import {
  createDefaultTrailAgent,
  type TrailAgentConfig,
  type TrailAgentRefinement,
  type NotionPageItem,
  type DiscoveredNotionItem,
  type SetupTutorialVideo,
  type HermesProviderDef,
  type HermesMcpServerItem,
  type HermesCustomSkillItem,
  type HermesPluginItem,
  type HermesChatTurn,
  type HermesSlashCommand,
  type HermesSessionItem,
  type SandboxScenario,
  type AgentApiDocs,
  type PromptItem,
  type FloatingWidgetMode,
  type CefrAutonomousReviewStatus,
  type RagDriveConfigSummary,
  type GoogleCalendarConfigSummary,
  type HeyGenConfigSummary,
  type ConnectionManualSection,
  type UpcomingCalendarClass,
} from './types';

const emit = defineEmits<{
  (e: 'navigate-section', section: 'whatsapp' | 'rag_materials'): void;
}>();

const route = useRoute();
const router = useRouter();
const toast = useToast();
const { user: authUser } = useAuth();
const floatingWidget = useTatyAgentWidget();
const cefrReviewStatus = ref<CefrAutonomousReviewStatus | null>(null);
const isRunningCefrReview = ref(false);
const ragDriveConfig = ref<RagDriveConfigSummary | null>(null);
const isSyncingDrive = ref(false);
const pendingApprovalsCount = ref(0);
const approvalsTabRef = ref<InstanceType<typeof AgentApprovalsTab> | null>(null);

type AgentTabId = 'objective' | 'approvals' | 'feedbacks' | 'workflows' | 'knowledge' | 'connections' | 'voice_clone' | 'sandbox' | 'report' | 'prompts';
const VALID_AGENT_TABS: AgentTabId[] = [
  'objective',
  'approvals',
  'feedbacks',
  'workflows',
  'knowledge',
  'connections',
  'voice_clone',
  'sandbox',
  'report',
  'prompts',
];
const AGENT_SUBTAB_STORAGE_KEY = 'tati_last_agent_subtab';

function resolveInitialAgentTab(): AgentTabId {
  const fromQuery = String(route.query.agent_tab || '').trim();
  if (VALID_AGENT_TABS.includes(fromQuery as AgentTabId)) {
    return fromQuery as AgentTabId;
  }
  return 'objective';
}

const activeTab = ref<AgentTabId>(resolveInitialAgentTab());

// Scroll horizontal nas sub-abas (rodinha do mouse + arrastar segurando)
const tabsNavRef = ref<HTMLElement | null>(null);
const isDraggingTabs = ref(false);
let dragStartX = 0;
let dragStartScrollLeft = 0;
let dragMoved = false;

function onTabsWheel(ev: WheelEvent) {
  const el = tabsNavRef.value;
  if (!el) return;
  if (el.scrollWidth <= el.clientWidth) return;
  const delta = Math.abs(ev.deltaY) > Math.abs(ev.deltaX) ? ev.deltaY : ev.deltaX;
  if (delta !== 0) {
    ev.preventDefault();
    el.scrollLeft += delta;
  }
}

function onTabsMouseDown(ev: MouseEvent) {
  const el = tabsNavRef.value;
  if (!el || ev.button !== 0) return;
  isDraggingTabs.value = true;
  dragMoved = false;
  dragStartX = ev.pageX - el.offsetLeft;
  dragStartScrollLeft = el.scrollLeft;
}

function onTabsMouseMove(ev: MouseEvent) {
  const el = tabsNavRef.value;
  if (!isDraggingTabs.value || !el) return;
  const x = ev.pageX - el.offsetLeft;
  const walk = x - dragStartX;
  if (Math.abs(walk) > 5) {
    dragMoved = true;
    ev.preventDefault();
    el.scrollLeft = dragStartScrollLeft - walk;
  }
}

function onTabsMouseUp() {
  isDraggingTabs.value = false;
}

function handleTabClick(tabId: AgentTabId) {
  if (dragMoved) {
    dragMoved = false;
    return;
  }
  switchTab(tabId);
}

const TABS: Array<{ id: AgentTabId; label: string; icon: any }> = [
  { id: 'objective', label: 'Objetivo e Tom', icon: Target },
  { id: 'approvals', label: 'Inbox de Aprovações', icon: Inbox },
  { id: 'feedbacks', label: 'Feedbacks', icon: Inbox },
  { id: 'workflows', label: 'Assistente de Aulas', icon: Wand2 },
  { id: 'knowledge', label: 'Conhecimento', icon: BookOpen },
  { id: 'connections', label: 'Conexões', icon: Plug },
  { id: 'voice_clone', label: 'Voz da Taty', icon: Mic },
  { id: 'sandbox', label: 'Testes e Ajustes', icon: FlaskConical },
  { id: 'report', label: 'Relatório Mensal', icon: BarChart3 },
  { id: 'prompts', label: 'Prompts', icon: FileCode2 },
];

function buildInitialAccountScope() {
  const u = authUser.value;
  const role = String(u?.role || '').toLowerCase();
  const uname = String(u?.username || '');
  const isProg = role === 'programador' || role === 'admin' || role === 'superuser';
  return {
    scope: isProg ? 'programmer_sandbox' : 'teacher_workspace',
    label: isProg ? 'Sandbox Programador' : 'Workspace Professora Tatiana',
    username: uname,
    name: String(u?.name || uname || ''),
    role,
  };
}

const accountScope = ref(buildInitialAccountScope());
const isProgrammerSandbox = computed(() => accountScope.value.scope === 'programmer_sandbox');

function getStaffCacheUser(): string {
  return String(authUser.value?.username || accountScope.value.username || 'staff').toLowerCase();
}
const getIntegrationsCacheKey = () => `config:integrations:${getStaffCacheUser()}`;
const getHermesStatusCacheKey = () => `config:hermes_status:${getStaffCacheUser()}`;
const CACHE_PROMPTS_KEY = 'config:prompts';

// Global Loading / Save State
const isLoadingConfig = ref(true);
const isSavingConfig = ref(false);
const isSyncingHermes = ref(false);
const secretsToClear = ref<Set<string>>(new Set());

// 5-Pillar Agente de Trilhas Config
const trailAgent = ref<TrailAgentConfig>(createDefaultTrailAgent());

// Notion State
const notionEnabled = ref(true);
const notionWorkspaceName = ref('');
const notionDefaultParentUrl = ref('');
const notionDefaultParentId = ref('');
const notionApiKeyInput = ref('');
const notionApiKeyConfigured = ref(false);
const notionApiKeyMasked = ref('');
const notionPages = ref<NotionPageItem[]>([]);
const discoveredNotionPages = ref<DiscoveredNotionItem[]>([]);
const isLoadingNotionPages = ref(false);
const isTestingNotion = ref(false);

// Hermes Engine & Channel State
const providersCatalog = ref<HermesProviderDef[]>([]);
const hermesProfileName = ref(isProgrammerSandbox.value ? 'programador' : 'tatiana');
const hermesProvider = ref('openrouter');
const hermesModel = ref('google/gemini-2.5-flash');
const hermesCustomBaseUrl = ref('');
const hermesAiKeyInput = ref('');
const hermesAiKeyConfigured = ref(false);
const hermesAiKeyMasked = ref('');
const hermesChannel = ref<'dashboard' | 'telegram' | 'both'>('dashboard');
const hermesContextMode = ref<'large' | 'compact'>('large');
const hermesMaxContextTurns = ref<number>(20);
const hermesEnableTatiMcp = ref(true);
const hermesSyncNotion = ref(true);
const hermesPersona = ref('');

const telegramBotTokenInput = ref('');
const telegramBotTokenConfigured = ref(false);
const telegramBotTokenMasked = ref('');
const telegramChatId = ref('');
const telegramAllowedUsers = ref('');
const telegramReleaseEnabled = ref(false);
const telegramVoiceNotesEnabled = ref(true);

const googleCalendar = ref<GoogleCalendarConfigSummary>({
  enabled: false,
  calendar_name: '',
  pre_class_briefing_minutes: 15,
  ical_url_configured: false,
  ical_url_masked: '',
  last_tested_at: null,
  last_upcoming_count: 0,
});
const googleCalendarIcalUrlInput = ref('');
const isTestingCalendar = ref(false);
const upcomingClassesPreview = ref<UpcomingCalendarClass[]>([]);

const heygen = ref<HeyGenConfigSummary>({
  enabled: false,
  avatar_id: '',
  voice_id: '',
  api_key_configured: false,
  api_key_masked: '',
  last_tested_at: null,
  last_test_status: null,
});
const heygenApiKeyInput = ref('');
const isTestingHeygen = ref(false);
const heygenSampleAvatars = ref<Array<{ avatar_id: string; avatar_name: string }>>([]);
const connectionsManual = ref<ConnectionManualSection[]>([]);

const hermesMcpServers = ref<HermesMcpServerItem[]>([]);
const hermesCustomSkills = ref<HermesCustomSkillItem[]>([]);
const hermesPlugins = ref<HermesPluginItem[]>([]);
const hermesMcpInfo = ref<any>(null);
const agentApiDocs = ref<AgentApiDocs | null>(null);

// Setup Video State
const setupVideo = ref<SetupTutorialVideo | null>(null);
const isSavingSetupVideo = ref(false);
const {
  isUploading: isBackgroundVideoUploading,
  progress: backgroundVideoProgress,
  fileName: backgroundVideoFileName,
  stageLabel: backgroundVideoStageLabel,
  startVideoUpload,
  cancelVideoUpload,
} = useSetupVideoUpload();

// Hermes Live Status & Sandbox Chat State
const hermesStatus = ref<any>(null);
const isLoadingHermesStatus = ref(false);
const hermesChatHistory = ref<HermesChatTurn[]>([]);
const isSendingHermesChat = ref(false);
const isLoadingSessionMessages = ref(false);
const activeHermesSessionId = ref<string | null>(null);
const activeHermesSessionTitle = ref('');
const activeHermesSessionSource = ref('');
const defaultHermesSessionId = ref<string | null>(null);
const deletingSessionId = ref<string | null>(null);
const slashCommands = ref<HermesSlashCommand[]>([]);
const sandboxScenarios = ref<SandboxScenario[]>([]);
const sandboxTabRef = ref<InstanceType<typeof AgentSandboxTab> | null>(null);

// Prompts State
const promptsList = ref<PromptItem[]>([]);
const isLoadingPrompts = ref(false);
const promptsError = ref<string | null>(null);
const isSavingPrompt = ref(false);
const isResettingPrompt = ref(false);
const promptsTabRef = ref<InstanceType<typeof AgentPromptsTab> | null>(null);

function safeParseJsonObj(raw?: string): Record<string, string> {
  if (!raw || !raw.trim()) return {};
  try {
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === 'object' && !Array.isArray(parsed) ? parsed : {};
  } catch {
    return {};
  }
}

function hydrateIntegrations(res: any) {
  queueMicrotask(markSaved);
  if (!res) return;
  if (res.account) accountScope.value = res.account;
  if (Array.isArray(res.providers_catalog)) providersCatalog.value = res.providers_catalog;
  setupVideo.value = res.setup_video || null;

  const n = res.notion || {};
  notionEnabled.value = n.enabled !== false;
  notionWorkspaceName.value = n.workspace_name || '';
  notionDefaultParentUrl.value = n.default_parent_page_url || '';
  notionDefaultParentId.value = n.default_parent_page_id || '';
  notionApiKeyConfigured.value = Boolean(n.api_key_configured);
  notionApiKeyMasked.value = n.api_key_masked || '';
  notionPages.value = Array.isArray(n.pages) ? n.pages : [];

  const h = res.hermes || {};
  hermesProfileName.value = h.profile_name || (isProgrammerSandbox.value ? 'programador' : 'tatiana');
  hermesProvider.value = h.provider || 'openrouter';
  hermesModel.value = h.model || 'google/gemini-2.5-flash';
  hermesCustomBaseUrl.value = h.custom_base_url || '';
  hermesAiKeyConfigured.value = Boolean(h.ai_api_key_configured);
  hermesAiKeyMasked.value = h.ai_api_key_masked || '';
  hermesChannel.value = h.channel === 'telegram' || h.channel === 'both' ? h.channel : 'dashboard';
  hermesContextMode.value = h.context_mode === 'compact' ? 'compact' : 'large';
  hermesMaxContextTurns.value = Number(h.max_context_turns) || 20;
  hermesEnableTatiMcp.value = h.enable_tati_mcp !== false;
  hermesSyncNotion.value = h.sync_notion_to_hermes !== false;
  hermesPersona.value = h.persona_instructions || '';

  if (h.trail_agent && typeof h.trail_agent === 'object') {
    const def = createDefaultTrailAgent();
    trailAgent.value = {
      ...def,
      ...h.trail_agent,
      capabilities: { ...def.capabilities, ...(h.trail_agent.capabilities || {}) },
      guardrails: { ...def.guardrails, ...(h.trail_agent.guardrails || {}) },
      knowledge_sources: { ...def.knowledge_sources, ...(h.trail_agent.knowledge_sources || {}) },
      trail_rules: { ...def.trail_rules, ...(h.trail_agent.trail_rules || {}) },
      refinements: Array.isArray(h.trail_agent.refinements) ? h.trail_agent.refinements : [],
    };
    if (trailAgent.value.floating_widget_mode) {
      floatingWidget.setWidgetMode(trailAgent.value.floating_widget_mode);
    }
    if (trailAgent.value.agent_name) {
      floatingWidget.setAgentName(trailAgent.value.agent_name);
    }
  }

  const tg = h.telegram || {};
  telegramBotTokenConfigured.value = Boolean(tg.bot_token_configured);
  telegramBotTokenMasked.value = tg.bot_token_masked || '';
  telegramChatId.value = tg.chat_id || '';
  telegramAllowedUsers.value = tg.allowed_users || '';
  telegramReleaseEnabled.value = Boolean(tg.release_enabled);
  telegramVoiceNotesEnabled.value = tg.voice_notes_enabled !== false;

  const gcal = res.google_calendar || {};
  googleCalendar.value = {
    enabled: Boolean(gcal.enabled),
    calendar_name: gcal.calendar_name || '',
    pre_class_briefing_minutes: Number(gcal.pre_class_briefing_minutes) || 15,
    ical_url_configured: Boolean(gcal.ical_url_configured),
    ical_url_masked: gcal.ical_url_masked || '',
    last_tested_at: gcal.last_tested_at || null,
    last_upcoming_count: Number(gcal.last_upcoming_count || 0),
  };

  const hg = res.heygen || {};
  heygen.value = {
    enabled: Boolean(hg.enabled),
    avatar_id: hg.avatar_id || '',
    voice_id: hg.voice_id || '',
    api_key_configured: Boolean(hg.api_key_configured),
    api_key_masked: hg.api_key_masked || '',
    last_tested_at: hg.last_tested_at || null,
    last_test_status: hg.last_test_status || null,
  };

  hermesMcpServers.value = Array.isArray(h.mcp_servers)
    ? h.mcp_servers.map((m: any) => ({
        ...m,
        args_text: Array.isArray(m.args) ? m.args.join(' ') : '',
        headers_json: m.headers && Object.keys(m.headers).length ? JSON.stringify(m.headers) : '',
        env_json: m.env && Object.keys(m.env).length ? JSON.stringify(m.env) : '',
        target_agents: (Array.isArray(m.target_agents) ? m.target_agents : ['hermes']).filter(
          (a: string) => a === 'hermes' || a === 'teacher_tati',
        ),
      }))
    : [];
  hermesCustomSkills.value = Array.isArray(h.custom_skills)
    ? h.custom_skills.map((s: any) => ({
        ...s,
        target_agents: (Array.isArray(s.target_agents) ? s.target_agents : ['hermes']).filter(
          (a: string) => a === 'hermes' || a === 'teacher_tati',
        ),
      }))
    : [];
  hermesPlugins.value = Array.isArray(h.plugins)
    ? h.plugins.map((p: any) => ({
        ...p,
        headers_json: p.headers && Object.keys(p.headers).length ? JSON.stringify(p.headers) : '',
        target_agents: (Array.isArray(p.target_agents) ? p.target_agents : ['hermes']).filter(
          (a: string) => a === 'hermes' || a === 'teacher_tati',
        ),
      }))
    : [];

  if (!activeHermesSessionId.value && Array.isArray(res.hermes_chat_history)) {
    hermesChatHistory.value = res.hermes_chat_history;
  }
  defaultHermesSessionId.value = res.hermes_active_session_id || null;
}

async function loadIntegrations(silent = false) {
  if (!silent) {
    const cached = peekActivityCache<any>(getIntegrationsCacheKey());
    if (cached) {
      hydrateIntegrations(cached);
      isLoadingConfig.value = false;
    } else {
      isLoadingConfig.value = true;
    }
  }
  try {
    const res = await apiGet<any>(ENDPOINTS.DASHBOARD_CONFIG_INTEGRATIONS);
    setActivityCache(getIntegrationsCacheKey(), res, TTL_1_DAY_MS);
    hydrateIntegrations(res);
    if (notionApiKeyConfigured.value && discoveredNotionPages.value.length === 0) {
      loadNotionAccessiblePages(false);
    }
  } catch (err: any) {
    if (!silent) toast.error(err?.message || 'Erro ao carregar configurações do agente.');
  } finally {
    isLoadingConfig.value = false;
  }
}

async function loadHermesStatus(forceRefresh = false) {
  if (!forceRefresh) {
    const cached = peekActivityCache<any>(getHermesStatusCacheKey());
    if (cached) {
      hermesStatus.value = cached;
      if (Array.isArray(cached.commands)) slashCommands.value = cached.commands;
    }
  }
  isLoadingHermesStatus.value = true;
  try {
    const url = forceRefresh
      ? `${ENDPOINTS.DASHBOARD_CONFIG_HERMES_STATUS}?refresh=true`
      : ENDPOINTS.DASHBOARD_CONFIG_HERMES_STATUS;
    const res = await apiGet<any>(url);
    hermesStatus.value = res;
    if (Array.isArray(res?.commands)) slashCommands.value = res.commands;
    setActivityCache(getHermesStatusCacheKey(), res, TTL_1_DAY_MS);
  } catch {
    // Non-blocking
  } finally {
    isLoadingHermesStatus.value = false;
  }
}

async function loadMetaEndpoints() {
  try {
    const [mcpRes, docsRes, scenRes, cefrRes, driveRes] = await Promise.all([
      apiGet<any>(ENDPOINTS.DASHBOARD_CONFIG_HERMES_MCP_INFO).catch(() => null),
      apiGet<AgentApiDocs>(ENDPOINTS.DASHBOARD_CONFIG_HERMES_API_DOCS).catch(() => null),
      apiGet<any>(ENDPOINTS.DASHBOARD_CONFIG_HERMES_SANDBOX_SCENARIOS).catch(() => null),
      apiGet<CefrAutonomousReviewStatus>(ENDPOINTS.DASHBOARD_CONFIG_HERMES_CEFR_REVIEW_STATUS).catch(() => null),
      apiGet<RagDriveConfigSummary>(ENDPOINTS.DASHBOARD_RAG_DRIVE_CONFIG).catch(() => null),
    ]);
    if (mcpRes?.ok) hermesMcpInfo.value = mcpRes;
    if (docsRes?.ok) agentApiDocs.value = docsRes;
    if (Array.isArray(scenRes?.scenarios)) sandboxScenarios.value = scenRes.scenarios;
    if (cefrRes?.ok) cefrReviewStatus.value = cefrRes;
    if (driveRes) ragDriveConfig.value = driveRes;
  } catch {
    // Non-blocking
  }
}

async function handleSyncGoogleDrive() {
  if (isSyncingDrive.value) return;
  isSyncingDrive.value = true;
  try {
    const res = await apiPost<any>(ENDPOINTS.DASHBOARD_RAG_DRIVE_SYNC, {
      folder_url: ragDriveConfig.value?.folder_url || undefined,
      selected_folder_ids: ragDriveConfig.value?.selected_folder_ids || undefined,
    });
    toast.success(res?.message || 'Sincronização do Google Drive iniciada em segundo plano!');
    const updated = await apiGet<RagDriveConfigSummary>(ENDPOINTS.DASHBOARD_RAG_DRIVE_CONFIG).catch(() => null);
    if (updated) ragDriveConfig.value = updated;
  } catch (err: any) {
    toast.error(err?.message || 'Erro ao sincronizar o Google Drive.');
  } finally {
    isSyncingDrive.value = false;
  }
}

async function handleRunCefrReviewNow() {
  if (isRunningCefrReview.value) return;
  isRunningCefrReview.value = true;
  try {
    const res = await apiPost<any>(ENDPOINTS.DASHBOARD_CONFIG_HERMES_CEFR_REVIEW_RUN, {});
    if (res?.ok) {
      toast.success(res.message || 'Revisão CEFR 24h iniciada em segundo plano!');
      setTimeout(() => {
        apiGet<CefrAutonomousReviewStatus>(ENDPOINTS.DASHBOARD_CONFIG_HERMES_CEFR_REVIEW_STATUS)
          .then((st) => {
            if (st?.ok) cefrReviewStatus.value = st;
          })
          .catch(() => {});
      }, 4500);
    }
  } catch (err: any) {
    toast.error(err?.message || 'Erro ao acionar revisão CEFR.');
  } finally {
    isRunningCefrReview.value = false;
  }
}

function handleWidgetModeChanged(mode: FloatingWidgetMode) {
  floatingWidget.setWidgetMode(mode);
}

function handlePreviewFloatingWidget() {
  floatingWidget.openWidget();
}

// Salvamento automático
let lastSaved = '';
let autoTimer: ReturnType<typeof setTimeout> | undefined;
function snapshot() {
  return JSON.stringify([
    notionEnabled.value, notionWorkspaceName.value, notionDefaultParentUrl.value, notionDefaultParentId.value, notionPages.value,
    hermesProfileName.value, hermesProvider.value, hermesModel.value, hermesCustomBaseUrl.value, hermesChannel.value,
    hermesContextMode.value, hermesMaxContextTurns.value, hermesEnableTatiMcp.value, hermesSyncNotion.value, hermesPersona.value,
    trailAgent.value, telegramReleaseEnabled.value, telegramVoiceNotesEnabled.value, telegramChatId.value, telegramAllowedUsers.value,
    hermesMcpServers.value, hermesCustomSkills.value, hermesPlugins.value, googleCalendar.value, heygen.value,
    Array.from(secretsToClear.value),
  ]);
}
function markSaved() {
  lastSaved = snapshot();
}
function scheduleAutoSave() {
  clearTimeout(autoTimer);
  autoTimer = setTimeout(() => handleSaveIntegrations(true, true), 2000);
}
// Chaves secretas só são salvas quando a pessoa sai do campo
function handleFieldCommit() {
  const typed = [notionApiKeyInput, hermesAiKeyInput, telegramBotTokenInput, googleCalendarIcalUrlInput, heygenApiKeyInput];
  if (typed.some((r) => r.value.trim())) handleSaveIntegrations(true);
}
watch(snapshot, (now) => {
  if (lastSaved && now !== lastSaved) scheduleAutoSave();
});

async function handleSaveIntegrations(alsoSyncHermes = false, auto = false) {
  if (isSavingConfig.value || isSyncingHermes.value) {
    scheduleAutoSave();
    return;
  }
  const sent = snapshot();
  isSavingConfig.value = true;
  try {
    const payload: any = {
      notion: {
        enabled: notionEnabled.value,
        workspace_name: notionWorkspaceName.value.trim(),
        default_parent_page_url: notionDefaultParentUrl.value.trim(),
        default_parent_page_id: notionDefaultParentId.value.trim(),
        pages: notionPages.value,
      },
      hermes: {
        enabled: true,
        profile_name: hermesProfileName.value.trim(),
        provider: hermesProvider.value,
        model: hermesModel.value.trim(),
        custom_base_url: hermesCustomBaseUrl.value.trim(),
        channel: hermesChannel.value,
        context_mode: hermesContextMode.value,
        max_context_turns: hermesMaxContextTurns.value,
        enable_tati_mcp: hermesEnableTatiMcp.value,
        sync_notion_to_hermes: hermesSyncNotion.value,
        persona_instructions: hermesPersona.value.trim(),
        trail_agent: trailAgent.value,
        telegram: {
          release_enabled: telegramReleaseEnabled.value,
          voice_notes_enabled: telegramVoiceNotesEnabled.value,
          chat_id: telegramChatId.value.trim(),
          allowed_users: telegramAllowedUsers.value.trim(),
        },
        mcp_servers: hermesMcpServers.value
          .filter((s) => s.name.trim())
          .map((s) => ({
            id: s.id,
            name: s.name.trim(),
            transport: s.transport,
            url: s.url.trim(),
            command: s.command.trim(),
            args: (s.args_text || '').split(/\s+/).filter(Boolean),
            headers: safeParseJsonObj(s.headers_json),
            env: safeParseJsonObj(s.env_json),
            target_agents: s.target_agents.length ? s.target_agents : ['hermes'],
            notes: s.notes || '',
            enabled: s.enabled,
          })),
        custom_skills: hermesCustomSkills.value
          .filter((sk) => sk.name.trim() && sk.content.trim())
          .map((sk) => ({
            ...sk,
            target_agents: sk.target_agents.length ? sk.target_agents : ['hermes'],
          })),
        plugins: hermesPlugins.value
          .filter((p) => p.name.trim())
          .map((p) => ({
            ...p,
            headers: safeParseJsonObj(p.headers_json),
            target_agents: p.target_agents.length ? p.target_agents : ['hermes'],
          })),
      },
      google_calendar: {
        enabled: googleCalendar.value.enabled,
        calendar_name: googleCalendar.value.calendar_name,
        pre_class_briefing_minutes: googleCalendar.value.pre_class_briefing_minutes,
      },
      heygen: {
        enabled: heygen.value.enabled,
        avatar_id: heygen.value.avatar_id.trim(),
        voice_id: heygen.value.voice_id.trim(),
      },
      secrets: {} as Record<string, string>,
      clear_secrets: Array.from(secretsToClear.value),
    };

    if (!auto) {
    if (notionApiKeyInput.value.trim()) payload.secrets.notion_api_key = notionApiKeyInput.value.trim();
    if (hermesAiKeyInput.value.trim()) payload.secrets.hermes_ai_api_key = hermesAiKeyInput.value.trim();
    if (telegramBotTokenInput.value.trim()) payload.secrets.telegram_bot_token = telegramBotTokenInput.value.trim();
    if (googleCalendarIcalUrlInput.value.trim()) {
      payload.secrets.google_calendar_ical_url = googleCalendarIcalUrlInput.value.trim();
    }
    if (heygenApiKeyInput.value.trim()) {
      payload.secrets.heygen_api_key = heygenApiKeyInput.value.trim();
    }
    }

    const updated = await apiPut<any>(ENDPOINTS.DASHBOARD_CONFIG_INTEGRATIONS, payload);
    setActivityCache(getIntegrationsCacheKey(), updated, TTL_1_DAY_MS);
    if (auto) {
      lastSaved = sent;
    } else {
      hydrateIntegrations(updated);
      notionApiKeyInput.value = '';
      hermesAiKeyInput.value = '';
      telegramBotTokenInput.value = '';
      googleCalendarIcalUrlInput.value = '';
      heygenApiKeyInput.value = '';
    }
    secretsToClear.value = new Set();

    if (alsoSyncHermes) {
      await handleSyncHermes(true);
    } else if (!auto) {
      toast.success("Configurações do Taty's Agent salvas!");
    }
  } catch (err: any) {
    toast.error(err?.message || 'Erro ao salvar configurações.');
  } finally {
    isSavingConfig.value = false;
  }
}

async function handleSyncHermes(fromSave = false) {
  isSyncingHermes.value = true;
  try {
    const res = await apiPost<any>(ENDPOINTS.DASHBOARD_CONFIG_HERMES_SYNC, {});
    if (res?.ok) {
      toast.success(
        fromSave
          ? 'Salvo e sincronizado com o Hermes na VPS!'
          : 'Configurações sincronizadas com o Hermes na VPS!',
      );
      loadHermesStatus(true);
    } else {
      toast.error(res?.message || 'Falha ao sincronizar com o Hermes.');
    }
  } catch (err: any) {
    toast.error(err?.message || 'Erro ao sincronizar com o Hermes.');
  } finally {
    isSyncingHermes.value = false;
  }
}

// Notion Handlers
async function loadNotionAccessiblePages(refresh = false) {
  if (!notionApiKeyConfigured.value && !notionApiKeyInput.value.trim()) return;
  if (isLoadingNotionPages.value) return;
  isLoadingNotionPages.value = true;
  try {
    const url = refresh
      ? `${ENDPOINTS.DASHBOARD_CONFIG_NOTION_PAGES}?refresh=true`
      : ENDPOINTS.DASHBOARD_CONFIG_NOTION_PAGES;
    const res = await apiGet<any>(url);
    if (res?.ok && Array.isArray(res.items)) {
      discoveredNotionPages.value = res.items;
      if (res.workspace_name && !notionWorkspaceName.value) {
        notionWorkspaceName.value = res.workspace_name;
      }
    }
  } catch {
    // non-blocking
  } finally {
    isLoadingNotionPages.value = false;
  }
}

async function handleTestNotion() {
  isTestingNotion.value = true;
  try {
    const res = await apiPost<any>(ENDPOINTS.DASHBOARD_CONFIG_NOTION_TEST, {
      api_key: notionApiKeyInput.value.trim() || null,
    });
    if (res?.ok) {
      if (res.workspace_name) notionWorkspaceName.value = res.workspace_name;
      if (Array.isArray(res.discovered_pages)) discoveredNotionPages.value = res.discovered_pages;
      toast.success(`Notion conectado! ${res.discovered_count || 0} páginas encontradas.`);
    } else {
      toast.error(res?.error || 'Não foi possível conectar ao Notion.');
    }
  } catch (err: any) {
    toast.error(err?.message || 'Erro ao testar Notion.');
  } finally {
    isTestingNotion.value = false;
  }
}

function normalizeNotionId(raw?: string): string {
  return String(raw || '').replace(/[^0-9a-fA-F]/g, '').toLowerCase();
}

function toggleNotionPageSelection(item: DiscoveredNotionItem) {
  const norm = normalizeNotionId(item.page_id);
  if (!norm) return;
  const idx = notionPages.value.findIndex((p) => normalizeNotionId(p.page_id) === norm);
  if (idx >= 0) {
    notionPages.value = notionPages.value.filter((_, i) => i !== idx);
    return;
  }
  notionPages.value.unshift({
    id: `np_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 6)}`,
    title: item.title,
    page_id: item.page_id,
    url: item.url,
    resource_type: item.resource_type,
    category: item.suggested_category || (item.is_wiki ? 'wiki' : 'lesson_plans'),
    cefr_level: 'ALL',
    notes: item.parent_title ? `Dentro de: ${item.parent_title}` : '',
    enabled: true,
  });
}

function selectAllRootNotionPages() {
  for (const it of discoveredNotionPages.value.filter((x) => !x.is_subpage)) {
    const norm = normalizeNotionId(it.page_id);
    if (!notionPages.value.some((p) => normalizeNotionId(p.page_id) === norm)) {
      toggleNotionPageSelection(it);
    }
  }
  toast.info('Todas as páginas principais selecionadas — salvando automaticamente.');
}

function addManualNotionPage() {
  notionPages.value.unshift({
    id: `np_${Date.now().toString(36)}`,
    title: '',
    page_id: '',
    url: '',
    resource_type: 'page',
    category: 'lesson_plans',
    cefr_level: 'ALL',
    notes: '',
    enabled: true,
  });
}

function markClearSecret(field: string) {
  const next = new Set(secretsToClear.value);
  next.add(field);
  secretsToClear.value = next;
  if (field === 'notion_api_key') {
    notionApiKeyConfigured.value = false;
    notionApiKeyMasked.value = '';
    notionApiKeyInput.value = '';
  } else if (field === 'hermes_ai_api_key') {
    hermesAiKeyConfigured.value = false;
    hermesAiKeyMasked.value = '';
    hermesAiKeyInput.value = '';
  } else if (field === 'telegram_bot_token') {
    telegramBotTokenConfigured.value = false;
    telegramBotTokenMasked.value = '';
    telegramBotTokenInput.value = '';
  } else if (field === 'google_calendar_ical_url') {
    googleCalendar.value.ical_url_configured = false;
    googleCalendar.value.ical_url_masked = '';
    googleCalendarIcalUrlInput.value = '';
    upcomingClassesPreview.value = [];
  } else if (field === 'heygen_api_key') {
    heygen.value.api_key_configured = false;
    heygen.value.api_key_masked = '';
    heygenApiKeyInput.value = '';
    heygenSampleAvatars.value = [];
  }
  toast.info('Chave removida — salvando automaticamente.');
}

// Extensions Handlers
function addMcpServer() {
  hermesMcpServers.value.push({
    id: `mcp_${Date.now().toString(36)}`,
    name: '',
    transport: 'http',
    url: '',
    command: '',
    args: [],
    args_text: '',
    headers: {},
    headers_json: '',
    env: {},
    env_json: '',
    target_agents: ['hermes'],
    notes: '',
    enabled: true,
  });
}
function addCustomSkill() {
  hermesCustomSkills.value.push({
    id: `sk_${Date.now().toString(36)}`,
    name: '',
    description: '',
    content: '',
    target_agents: ['hermes'],
    enabled: true,
  });
}
function addPlugin() {
  hermesPlugins.value.push({
    id: `plg_${Date.now().toString(36)}`,
    name: '',
    plugin_type: 'webhook',
    description: '',
    endpoint_url: '',
    method: 'POST',
    headers: {},
    headers_json: '',
    package_ref: '',
    instructions: '',
    target_agents: ['hermes'],
    enabled: true,
  });
}

// Video Handlers
async function handleSaveSetupVideo(payload: {
  mode: 'upload' | 'link';
  file: File | null;
  url: string;
  title: string;
  description: string;
}) {
  if (payload.mode === 'upload') {
    if (!payload.file) {
      toast.error('Selecione um arquivo de vídeo primeiro.');
      return;
    }
    toast.info('Envio iniciado em segundo plano!');
    startVideoUpload({
      file: payload.file,
      title: payload.title,
      description: payload.description,
    }).then((saved) => {
      if (saved) setupVideo.value = saved;
    });
    return;
  }
  isSavingSetupVideo.value = true;
  try {
    const res = await apiPut<any>(ENDPOINTS.DASHBOARD_CONFIG_SETUP_VIDEO, {
      title: payload.title,
      description: payload.description,
      video_url: payload.url.trim(),
      enabled: true,
    });
    if (res?.setup_video) {
      setupVideo.value = res.setup_video;
      toast.success('Vídeo tutorial salvo!');
    }
  } catch (err: any) {
    toast.error(err?.message || 'Erro ao salvar vídeo.');
  } finally {
    isSavingSetupVideo.value = false;
  }
}

async function handleDeleteSetupVideo() {
  if (typeof window !== 'undefined' && !window.confirm('Remover o vídeo tutorial?')) return;
  try {
    await apiDelete<any>(ENDPOINTS.DASHBOARD_CONFIG_SETUP_VIDEO);
    setupVideo.value = null;
    toast.success('Vídeo removido.');
  } catch (err: any) {
    toast.error(err?.message || 'Erro ao remover vídeo.');
  }
}

// Sandbox Chat & Refinements Handlers
async function handleSendHermesChat(text: string) {
  if (isSendingHermesChat.value) return;
  isSendingHermesChat.value = true;

  const optimisticId = `tmp_${Date.now()}`;
  hermesChatHistory.value = [
    ...hermesChatHistory.value,
    { id: optimisticId, role: 'user', content: text, created_at: new Date().toISOString() },
  ];

  try {
    const res = await apiPost<any>(ENDPOINTS.DASHBOARD_CONFIG_HERMES_CHAT, {
      message: text,
      session_id: activeHermesSessionId.value || null,
    });

    if (res?.session_reset || res?.session_cleared) {
      activeHermesSessionId.value = res.active_session_id || null;
      hermesChatHistory.value = [];
      if (res.reply) {
        hermesChatHistory.value = [
          { id: `sys_${Date.now()}`, role: 'assistant', content: res.reply, status: 'ok' },
        ];
      }
      loadHermesStatus(true);
      return;
    }

    if (activeHermesSessionId.value) {
      hermesChatHistory.value = [
        ...hermesChatHistory.value,
        {
          id: `rep_${Date.now()}`,
          role: 'assistant',
          content: res?.reply || '(Sem resposta)',
          status: res?.ok ? 'ok' : 'error',
          actions: res?.actions || [],
        },
      ];
    } else if (Array.isArray(res?.history)) {
      hermesChatHistory.value = res.history;
      if (res?.active_session_id) defaultHermesSessionId.value = res.active_session_id;
    }
    sandboxTabRef.value?.scrollToBottom();
  } catch (err: any) {
    hermesChatHistory.value = [
      ...hermesChatHistory.value,
      {
        id: `err_${Date.now()}`,
        role: 'assistant',
        content: err?.message || 'Erro ao se comunicar com o Hermes.',
        status: 'error',
      },
    ];
  } finally {
    isSendingHermesChat.value = false;
  }
}

async function handleNewHermesSession() {
  try {
    const res = await apiPost<any>(ENDPOINTS.DASHBOARD_CONFIG_HERMES_SESSIONS, { title: '' });
    activeHermesSessionId.value = res?.session_id || null;
    activeHermesSessionTitle.value = res?.title || 'Nova conversa';
    hermesChatHistory.value = [];
    loadHermesStatus(true);
    toast.success('Nova conversa iniciada!');
  } catch (err: any) {
    toast.error(err?.message || 'Erro ao iniciar nova conversa.');
  }
}

async function handleClearHermesChat() {
  try {
    await apiDelete<any>(ENDPOINTS.DASHBOARD_CONFIG_HERMES_CHAT);
    hermesChatHistory.value = [];
    toast.success('Histórico limpo.');
  } catch (err: any) {
    toast.error(err?.message || 'Erro ao limpar histórico.');
  }
}

async function handleOpenHermesSession(sess: HermesSessionItem) {
  isLoadingSessionMessages.value = true;
  activeHermesSessionId.value = sess.id;
  activeHermesSessionTitle.value = sess.title || sess.id;
  activeHermesSessionSource.value = sess.source || sess.platform || '';
  try {
    const res = await apiGet<any>(ENDPOINTS.DASHBOARD_CONFIG_HERMES_SESSION_DETAIL(sess.id));
    hermesChatHistory.value = Array.isArray(res?.messages) ? res.messages : [];
    sandboxTabRef.value?.scrollToBottom();
  } catch (err: any) {
    toast.error(err?.message || 'Erro ao abrir sessão.');
  } finally {
    isLoadingSessionMessages.value = false;
  }
}

async function handleDeleteHermesSession(sess: HermesSessionItem) {
  deletingSessionId.value = sess.id;
  try {
    const res = await apiDelete<any>(ENDPOINTS.DASHBOARD_CONFIG_HERMES_SESSION_DETAIL(sess.id));
    if (res?.ok) {
      if (activeHermesSessionId.value === sess.id) {
        activeHermesSessionId.value = null;
        hermesChatHistory.value = [];
      }
      loadHermesStatus(true);
      toast.success('Conversa removida.');
    }
  } catch (err: any) {
    toast.error(err?.message || 'Erro ao remover conversa.');
  } finally {
    deletingSessionId.value = null;
  }
}

function handleBackToDefaultChat() {
  activeHermesSessionId.value = null;
  activeHermesSessionTitle.value = '';
  loadIntegrations(true);
}

function handleAddRefinement(item: Omit<TrailAgentRefinement, 'id' | 'created_at'>) {
  trailAgent.value.refinements.unshift({
    id: `ref_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 5)}`,
    ...item,
    created_at: new Date().toISOString(),
  });
  handleSaveIntegrations(true);
}

function handleToggleRefinement(id: string) {
  const target = trailAgent.value.refinements.find((r) => r.id === id);
  if (target) {
    target.active = !target.active;
    handleSaveIntegrations(false);
  }
}

function handleRemoveRefinement(id: string) {
  trailAgent.value.refinements = trailAgent.value.refinements.filter((r) => r.id !== id);
  handleSaveIntegrations(false);
}

// Prompts Handlers
async function loadPrompts(silent = false) {
  if (!silent) {
    const cached = peekActivityCache<PromptItem[]>(CACHE_PROMPTS_KEY);
    if (cached?.length) {
      promptsList.value = cached;
      isLoadingPrompts.value = false;
    } else {
      isLoadingPrompts.value = true;
    }
  }
  promptsError.value = null;
  try {
    const res = await apiGet<any>(ENDPOINTS.DASHBOARD_CONFIG_PROMPTS);
    const list = Array.isArray(res?.prompts) ? res.prompts : [];
    promptsList.value = list;
    setActivityCache(CACHE_PROMPTS_KEY, list, TTL_1_DAY_MS);
  } catch (err: any) {
    if (!silent && promptsList.value.length === 0) {
      promptsError.value = err?.message || 'Erro ao carregar prompts.';
    }
  } finally {
    isLoadingPrompts.value = false;
  }
}

async function handleSavePrompt(payload: { name: string; content: string }) {
  isSavingPrompt.value = true;
  try {
    const res = await apiPut<any>(ENDPOINTS.DASHBOARD_CONFIG_PROMPT_UPDATE(payload.name), {
      content: payload.content,
    });
    if (res?.prompt) {
      promptsList.value = promptsList.value.map((p) => (p.name === payload.name ? res.prompt : p));
      setActivityCache(CACHE_PROMPTS_KEY, promptsList.value, TTL_1_DAY_MS);
      promptsTabRef.value?.syncContentFromSelected(res.prompt.content);
    }
    toast.success('Prompt salvo e aplicado!');
  } catch (err: any) {
    toast.error(err?.message || 'Erro ao salvar prompt.');
  } finally {
    isSavingPrompt.value = false;
  }
}

async function handleResetPrompt(name: string) {
  if (typeof window !== 'undefined' && !window.confirm('Restaurar este prompt para o texto original?')) return;
  isResettingPrompt.value = true;
  try {
    const res = await apiPost<any>(ENDPOINTS.DASHBOARD_CONFIG_PROMPT_RESET(name), {});
    if (res?.prompt) {
      promptsList.value = promptsList.value.map((p) => (p.name === name ? res.prompt : p));
      setActivityCache(CACHE_PROMPTS_KEY, promptsList.value, TTL_1_DAY_MS);
      promptsTabRef.value?.syncContentFromSelected(res.prompt.content);
    }
    toast.success('Prompt restaurado!');
  } catch (err: any) {
    toast.error(err?.message || 'Erro ao restaurar prompt.');
  } finally {
    isResettingPrompt.value = false;
  }
}

async function loadPendingApprovalsCount() {
  try {
    const res = await apiGet<any>(`${ENDPOINTS.DASHBOARD_CONFIG_AGENT_APPROVALS}?status=pending&limit=1`);
    pendingApprovalsCount.value = Number(res?.pending_count || 0);
  } catch {
    // non-blocking
  }
}

async function loadConnectionsManual() {
  try {
    const res = await apiGet<any>(ENDPOINTS.DASHBOARD_CONFIG_CONNECTIONS_MANUAL);
    if (Array.isArray(res?.sections)) {
      connectionsManual.value = res.sections;
    }
  } catch {
    // non-blocking
  }
}

async function handleTestGoogleCalendar() {
  isTestingCalendar.value = true;
  try {
    const res = await apiPost<any>(ENDPOINTS.DASHBOARD_CONFIG_CALENDAR_TEST, {
      ical_url: googleCalendarIcalUrlInput.value.trim() || null,
      days_ahead: 7,
    });
    if (res?.ok) {
      if (res.calendar_name) googleCalendar.value.calendar_name = res.calendar_name;
      googleCalendar.value.last_upcoming_count = Number(res.count || 0);
      upcomingClassesPreview.value = Array.isArray(res.events) ? res.events : [];
      toast.success(`Google Calendar conectado! ${res.count || 0} aula(s) encontrada(s) nos próximos 7 dias.`);
    } else {
      toast.error(res?.error || 'Não foi possível validar o link .ics do Google Calendar.');
    }
  } catch (err: any) {
    toast.error(err?.message || 'Erro ao testar Google Calendar.');
  } finally {
    isTestingCalendar.value = false;
  }
}

async function handleTestHeyGen() {
  isTestingHeygen.value = true;
  try {
    const res = await apiPost<any>('/dashboard/config/integrations/heygen/test', {
      api_key: heygenApiKeyInput.value.trim() || null,
    });
    if (res?.ok) {
      heygenSampleAvatars.value = Array.isArray(res.sample_avatars) ? res.sample_avatars : [];
      heygen.value.last_test_status = `ok (${res.avatars_count || 0} avatares)`;
      toast.success(res.message || 'Conexão HeyGen validada com sucesso!');
    } else {
      toast.error(res?.error || 'Não foi possível validar a chave do HeyGen.');
    }
  } catch (err: any) {
    toast.error(err?.data?.detail || err?.message || 'Erro ao testar conexão com HeyGen.');
  } finally {
    isTestingHeygen.value = false;
  }
}

function switchTab(tab: AgentTabId) {
  if (!VALID_AGENT_TABS.includes(tab)) tab = 'objective';
  activeTab.value = tab;
  if (typeof window !== 'undefined') {
    localStorage.setItem(AGENT_SUBTAB_STORAGE_KEY, tab);
  }
  if (route.query.agent_tab !== tab) {
    router.replace({ query: { ...route.query, tab: 'agent', agent_tab: tab } });
  }
  if (tab === 'sandbox') {
    loadHermesStatus(false);
    sandboxTabRef.value?.scrollToBottom();
  } else if (tab === 'prompts' && promptsList.value.length === 0) {
    loadPrompts(false);
  } else if (tab === 'approvals') {
    approvalsTabRef.value?.reload();
  }
}

watch(
  () => route.query.agent_tab,
  (nextSubtab) => {
    const raw = String(nextSubtab || '').trim();
    if (VALID_AGENT_TABS.includes(raw as AgentTabId) && raw !== activeTab.value) {
      activeTab.value = raw as AgentTabId;
      if (typeof window !== 'undefined') {
        localStorage.setItem(AGENT_SUBTAB_STORAGE_KEY, raw);
      }
    }
  },
);

function handleWsUpdate(event?: any) {
  const sec = event?.detail?.section;
  if (sec === 'config') {
    loadIntegrations(true);
    if (activeTab.value === 'sandbox') loadHermesStatus(true);
  } else if (sec === 'agent') {
    loadPendingApprovalsCount();
    if (activeTab.value === 'approvals') approvalsTabRef.value?.reload();
  } else if (sec === 'prompts') {
    loadPrompts(true);
  }
}

onMounted(() => {
  if (route.query.agent_tab !== activeTab.value) {
    router.replace({ query: { ...route.query, tab: 'agent', agent_tab: activeTab.value } });
  }
  loadIntegrations(false);
  loadHermesStatus(false);
  loadMetaEndpoints();
  loadPrompts(false);
  loadPendingApprovalsCount();
  loadConnectionsManual();
  window.addEventListener('dashboard-updated', handleWsUpdate);
});

onUnmounted(() => {
  window.removeEventListener('dashboard-updated', handleWsUpdate);
});
</script>

<template>
  <div @change="handleFieldCommit" class="space-y-6 text-text">
    <!-- Clean Agent Identity & Status Strip -->
    <header class="bg-surface border border-border rounded-2xl p-5 flex flex-col lg:flex-row lg:items-center justify-between gap-4">
      <div class="flex items-start sm:items-center gap-3.5 min-w-0">
        <div class="w-11 h-11 rounded-2xl bg-primary text-white flex items-center justify-center shrink-0 shadow-sm">
          <Bot class="w-5.5 h-5.5" />
        </div>
        <div class="min-w-0">
          <div class="flex items-center gap-2.5 flex-wrap">
            <h1 class="text-lg font-display font-bold text-text truncate">
              {{ trailAgent.agent_name || "Taty's Agent" }}
            </h1>
            <span
              v-if="hermesStatus?.gateway_online"
              class="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-[0.7rem] font-bold bg-emerald-100 dark:bg-emerald-900/40 text-emerald-700 dark:text-emerald-300"
            >
              <Wifi class="w-3 h-3" /> Hermes online
            </span>
            <span
              v-else
              class="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-[0.7rem] font-bold bg-amber-100 dark:bg-amber-900/40 text-amber-800 dark:text-amber-200"
            >
              <WifiOff class="w-3 h-3" /> Hermes offline
            </span>
            <span
              v-if="isProgrammerSandbox"
              class="px-2 py-0.5 rounded-full text-[0.68rem] font-semibold bg-bg-secondary border border-border text-text-muted"
            >
              Perfil dev: {{ hermesProfileName }}
            </span>
          </div>
          <p class="text-xs text-text-muted mt-0.5 truncate">
            {{ trailAgent.brand_name }} — Níveis {{ trailAgent.cefr_levels.join(', ') }}
          </p>
        </div>
      </div>

      <div class="flex items-center gap-2 shrink-0 flex-wrap">
        <button
          type="button"
          @click="loadHermesStatus(true)"
          :disabled="isLoadingHermesStatus"
          class="p-2.5 rounded-xl border border-border bg-bg-secondary text-text-muted hover:text-text hover:border-primary transition-colors cursor-pointer"
          title="Verificar status do Hermes na VPS"
        >
          <RefreshCw class="w-4 h-4" :class="{ 'animate-spin': isLoadingHermesStatus }" />
        </button>
        <span class="text-xs text-text-muted" role="status">
          {{ isSavingConfig || isSyncingHermes ? 'Salvando...' : 'Salvamento automático' }}
        </span>
      </div>
    </header>

    <!-- 5 Pillars + Relatório + Prompts Navigation (arrastar com mouse ou girar rodinha) -->
    <nav
      ref="tabsNavRef"
      @wheel="onTabsWheel"
      @mousedown="onTabsMouseDown"
      @mousemove="onTabsMouseMove"
      @mouseup="onTabsMouseUp"
      @mouseleave="onTabsMouseUp"
      class="flex items-center gap-1.5 overflow-x-auto pb-1 scrollbar-none select-none"
      :class="isDraggingTabs ? 'cursor-grabbing' : 'cursor-grab'"
    >
      <button
        v-for="tab in TABS"
        :key="tab.id"
        type="button"
        @click="handleTabClick(tab.id)"
        class="inline-flex items-center gap-2 px-4 py-2.5 rounded-xl text-xs font-bold transition-all whitespace-nowrap cursor-pointer border shrink-0"
        :class="
          activeTab === tab.id
            ? 'bg-primary text-white border-primary shadow-sm'
            : 'bg-surface border-border text-text-muted hover:text-text hover:border-primary/40'
        "
      >
        <component :is="tab.icon" class="w-4 h-4 shrink-0" />
        <span>{{ tab.label }}</span>
        <span
          v-if="tab.id === 'workflows'"
          class="px-1.5 py-0.5 rounded-full text-[0.62rem] font-extrabold"
          :class="activeTab === tab.id ? 'bg-white/25 text-white' : 'bg-amber-100 dark:bg-amber-900/40 text-amber-800 dark:text-amber-200'"
        >
          Em breve
        </span>
        <span
          v-if="tab.id === 'approvals' && pendingApprovalsCount > 0"
          class="px-1.5 py-0.5 rounded-full text-[0.65rem] font-extrabold"
          :class="activeTab === tab.id ? 'bg-white/25 text-white' : 'bg-amber-100 dark:bg-amber-900/40 text-amber-800 dark:text-amber-200'"
        >
          {{ pendingApprovalsCount }}
        </span>
        <span
          v-if="tab.id === 'sandbox' && trailAgent.refinements.length > 0"
          class="px-1.5 py-0.5 rounded-full text-[0.65rem] font-extrabold"
          :class="activeTab === tab.id ? 'bg-white/20 text-white' : 'bg-bg-secondary text-primary'"
        >
          {{ trailAgent.refinements.length }}
        </span>
      </button>
    </nav>

    <div v-if="isLoadingConfig && !['report', 'prompts', 'approvals', 'feedbacks', 'workflows', 'voice_clone'].includes(activeTab)" class="space-y-3" aria-busy="true">
      <SkeletonBlock class="h-6 w-1/3" />
      <SkeletonBlock class="h-24 w-full" />
      <SkeletonBlock class="h-24 w-full" />
    </div>

    <template v-else>
      <AgentObjectiveTab
        v-if="activeTab === 'objective'"
        :trail-agent="trailAgent"
        :persona-instructions="hermesPersona"
        :cefr-review-status="cefrReviewStatus"
        :is-running-cefr-review="isRunningCefrReview"
        @update:persona-instructions="hermesPersona = $event"
        @open-prompts="switchTab('prompts')"
        @widget-mode-changed="handleWidgetModeChanged"
        @preview-floating-widget="handlePreviewFloatingWidget"
        @run-cefr-review-now="handleRunCefrReviewNow"
      />

      <FeedbacksSection v-else-if="activeTab === 'feedbacks'" />
      <AgentApprovalsTab
        v-else-if="activeTab === 'approvals'"
        ref="approvalsTabRef"
        @pending-count="pendingApprovalsCount = $event"
      />

      <AgentWorkflowsTab
        v-else-if="activeTab === 'workflows'"
        :calendar-configured="googleCalendar.ical_url_configured"
        @open-approvals="switchTab('approvals')"
        @open-connections="switchTab('connections')"
        @approval-created="loadPendingApprovalsCount"
      />

      <AgentKnowledgeTab
        v-else-if="activeTab === 'knowledge'"
        :trail-agent="trailAgent"
        :notion-enabled="notionEnabled"
        :notion-workspace-name="notionWorkspaceName"
        :notion-default-parent-url="notionDefaultParentUrl"
        :notion-default-parent-id="notionDefaultParentId"
        :notion-api-key-input="notionApiKeyInput"
        :notion-api-key-configured="notionApiKeyConfigured"
        :notion-api-key-masked="notionApiKeyMasked"
        :notion-pages="notionPages"
        :discovered-notion-pages="discoveredNotionPages"
        :is-loading-notion-pages="isLoadingNotionPages"
        :is-testing-notion="isTestingNotion"
        @update:notion-enabled="notionEnabled = $event"
        @update:notion-workspace-name="notionWorkspaceName = $event"
        @update:notion-default-parent-url="notionDefaultParentUrl = $event"
        @update:notion-default-parent-id="notionDefaultParentId = $event"
        @update:notion-api-key-input="notionApiKeyInput = $event"
        @test-notion="handleTestNotion"
        @refresh-notion-pages="loadNotionAccessiblePages(true)"
        @toggle-notion-page="toggleNotionPageSelection"
        @select-all-root-notion="selectAllRootNotionPages"
        @clear-all-notion="notionPages = []"
        @add-manual-notion="addManualNotionPage"
        @remove-notion-page="notionPages = notionPages.filter((p) => p.id !== $event)"
        @clear-notion-secret="markClearSecret('notion_api_key')"
      />

      <AgentConnectionsTab
        v-else-if="activeTab === 'connections'"
        :is-programmer-sandbox="isProgrammerSandbox"
        :hermes-profile-name="hermesProfileName"
        :hermes-provider="hermesProvider"
        :hermes-model="hermesModel"
        :hermes-custom-base-url="hermesCustomBaseUrl"
        :hermes-ai-key-input="hermesAiKeyInput"
        :hermes-ai-key-configured="hermesAiKeyConfigured"
        :hermes-ai-key-masked="hermesAiKeyMasked"
        :hermes-channel="hermesChannel"
        :hermes-context-mode="hermesContextMode"
        :hermes-max-context-turns="hermesMaxContextTurns"
        :hermes-enable-tati-mcp="hermesEnableTatiMcp"
        :providers-catalog="providersCatalog"
        :telegram-bot-token-input="telegramBotTokenInput"
        :telegram-bot-token-configured="telegramBotTokenConfigured"
        :telegram-bot-token-masked="telegramBotTokenMasked"
        :telegram-chat-id="telegramChatId"
        :telegram-allowed-users="telegramAllowedUsers"
        :telegram-release-enabled="telegramReleaseEnabled"
        :telegram-voice-notes-enabled="telegramVoiceNotesEnabled"
        :google-calendar="googleCalendar"
        :google-calendar-ical-url-input="googleCalendarIcalUrlInput"
        :is-testing-calendar="isTestingCalendar"
        :upcoming-classes-preview="upcomingClassesPreview"
        :heygen="heygen"
        :heygen-api-key-input="heygenApiKeyInput"
        :is-testing-heygen="isTestingHeygen"
        :heygen-sample-avatars="heygenSampleAvatars"
        :connections-manual="connectionsManual"
        :hermes-mcp-servers="hermesMcpServers"
        :hermes-custom-skills="hermesCustomSkills"
        :hermes-plugins="hermesPlugins"
        :hermes-mcp-info="hermesMcpInfo"
        :agent-api-docs="agentApiDocs"
        :notion-api-key-configured="notionApiKeyConfigured"
        :notion-workspace-name="notionWorkspaceName"
        :notion-pages-count="notionPages.length"
        :rag-drive-config="ragDriveConfig"
        :google-drive-enabled="trailAgent.knowledge_sources.google_drive"
        :is-syncing-drive="isSyncingDrive"
        :gateway-online="Boolean(hermesStatus?.gateway_online)"
        :setup-video="setupVideo"
        :is-saving-setup-video="isSavingSetupVideo"
        :is-background-video-uploading="isBackgroundVideoUploading"
        :background-video-progress="backgroundVideoProgress"
        :background-video-file-name="backgroundVideoFileName"
        :background-video-stage-label="backgroundVideoStageLabel"
        @update:hermes-profile-name="hermesProfileName = $event"
        @update:hermes-provider="hermesProvider = $event"
        @update:hermes-model="hermesModel = $event"
        @update:hermes-custom-base-url="hermesCustomBaseUrl = $event"
        @update:hermes-ai-key-input="hermesAiKeyInput = $event"
        @update:hermes-channel="hermesChannel = $event"
        @update:hermes-context-mode="hermesContextMode = $event"
        @update:hermes-max-context-turns="hermesMaxContextTurns = $event"
        @update:hermes-enable-tati-mcp="hermesEnableTatiMcp = $event"
        @update:telegram-bot-token-input="telegramBotTokenInput = $event"
        @update:telegram-chat-id="telegramChatId = $event"
        @update:telegram-allowed-users="telegramAllowedUsers = $event"
        @update:telegram-release-enabled="telegramReleaseEnabled = $event"
        @update:telegram-voice-notes-enabled="telegramVoiceNotesEnabled = $event"
        @update:google-calendar-enabled="googleCalendar.enabled = $event"
        @update:google-calendar-name="googleCalendar.calendar_name = $event"
        @update:google-calendar-briefing-minutes="googleCalendar.pre_class_briefing_minutes = $event"
        @update:google-calendar-ical-url-input="googleCalendarIcalUrlInput = $event"
        @test-calendar="handleTestGoogleCalendar"
        @update:heygen-enabled="heygen.enabled = $event"
        @update:heygen-avatar-id="heygen.avatar_id = $event"
        @update:heygen-voice-id="heygen.voice_id = $event"
        @update:heygen-api-key-input="heygenApiKeyInput = $event"
        @test-heygen="handleTestHeyGen"
        @clear-secret="markClearSecret"
        @add-mcp="addMcpServer"
        @remove-mcp="hermesMcpServers = hermesMcpServers.filter((s) => s.id !== $event)"
        @add-skill="addCustomSkill"
        @remove-skill="hermesCustomSkills = hermesCustomSkills.filter((s) => s.id !== $event)"
        @add-plugin="addPlugin"
        @remove-plugin="hermesPlugins = hermesPlugins.filter((p) => p.id !== $event)"
        @go-knowledge="switchTab('knowledge')"
        @go-whatsapp="emit('navigate-section', 'whatsapp')"
        @go-rag="emit('navigate-section', 'rag_materials')"
        @toggle-google-drive="trailAgent.knowledge_sources.google_drive = $event"
        @sync-drive="handleSyncGoogleDrive"
        @save-setup-video="handleSaveSetupVideo"
        @delete-setup-video="handleDeleteSetupVideo"
        @cancel-video-upload="cancelVideoUpload"
      />

      <AgentVoiceCloneTab
        v-else-if="activeTab === 'voice_clone'"
        :is-programmer-sandbox="isProgrammerSandbox"
      />

      <AgentSandboxTab
        v-else-if="activeTab === 'sandbox'"
        ref="sandboxTabRef"
        :chat-history="hermesChatHistory"
        :is-sending-chat="isSendingHermesChat"
        :is-loading-session-messages="isLoadingSessionMessages"
        :active-session-id="activeHermesSessionId"
        :active-session-title="activeHermesSessionTitle"
        :active-session-source="activeHermesSessionSource"
        :default-session-id="defaultHermesSessionId"
        :sessions="hermesStatus?.sessions || []"
        :deleting-session-id="deletingSessionId"
        :slash-commands="slashCommands"
        :scenarios="sandboxScenarios"
        :refinements="trailAgent.refinements"
        :gateway-online="Boolean(hermesStatus?.gateway_online)"
        :gateway-detail="hermesStatus?.detail"
        :agent-name="trailAgent.agent_name || 'Taty\'s Agent'"
        @send-message="handleSendHermesChat"
        @new-session="handleNewHermesSession"
        @clear-chat="handleClearHermesChat"
        @open-session="handleOpenHermesSession"
        @delete-session="handleDeleteHermesSession"
        @back-default-chat="handleBackToDefaultChat"
        @add-refinement="handleAddRefinement"
        @toggle-refinement="handleToggleRefinement"
        @remove-refinement="handleRemoveRefinement"
      />

      <AgentMonthlyReportTab
        v-else-if="activeTab === 'report'"
        :default-levels="trailAgent.cefr_levels"
        :inactivity-days="trailAgent.trail_rules.inactivity_days_threshold"
      />

      <AgentPromptsTab
        v-else-if="activeTab === 'prompts'"
        ref="promptsTabRef"
        :prompts-list="promptsList"
        :is-loading-prompts="isLoadingPrompts"
        :prompts-error="promptsError"
        :is-saving-prompt="isSavingPrompt"
        :is-resetting-prompt="isResettingPrompt"
        @reload="loadPrompts(false)"
        @save-prompt="handleSavePrompt"
        @reset-prompt="handleResetPrompt"
      />
    </template>
  </div>
</template>