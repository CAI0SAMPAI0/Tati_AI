<script setup lang="ts">
import { ref, computed, onMounted, nextTick } from 'vue';
import { useRouter } from 'vue-router';
import {
  KeyRound,
  FileCode2,
  Bot,
  Save,
  RotateCcw,
  Plus,
  Trash2,
  ExternalLink,
  RefreshCw,
  CheckCircle2,
  AlertTriangle,
  Eye,
  EyeOff,
  Search,
  Sparkles,
  ShieldCheck,
  Database,
  FileText,
  FlaskConical,
  Download,
  Send,
  MessageCircle,
  Clock,
  Cpu,
  Radio,
  Wifi,
  WifiOff,
  Eraser,
} from 'lucide-vue-next';
import { apiGet, apiPut, apiPost, apiDelete } from '@/api/client';
import { ENDPOINTS } from '@/api/endpoints';
import { useToast } from '@/composables/useToast';

interface NotionPageItem {
  id: string;
  title: string;
  page_id: string;
  url: string;
  resource_type: 'page' | 'database';
  category: string;
  cefr_level: string;
  notes: string;
  enabled: boolean;
}

interface DiscoveredNotionItem {
  page_id: string;
  title: string;
  url: string;
  resource_type: 'page' | 'database';
  is_wiki?: boolean;
  parent_title?: string;
  suggested_category?: string;
  last_edited_time?: string;
}

interface HermesProviderDef {
  id: string;
  label: string;
  env_var: string;
  default_base_url: string;
  key_placeholder: string;
  description: string;
  recommended?: boolean;
  models: string[];
}

interface HermesChatAction {
  ok: boolean;
  action?: string;
  title?: string;
  status_label?: string;
  card_count?: number;
  dashboard_url?: string;
  dashboard_label?: string;
  url?: string;
}

interface HermesChatTurn {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  status?: string;
  actions?: HermesChatAction[];
  created_at?: string;
}

interface PromptItem {
  name: string;
  filename: string;
  title: string;
  category: string;
  description: string;
  content: string;
  default_content: string;
  required_variables: string[];
  current_variables: string[];
  is_customized: boolean;
  updated_at?: string | null;
  prompts_dir?: string;
}

const toast = useToast();
const router = useRouter();
const activeTab = ref<'setup' | 'hermes' | 'prompts'>('setup');

// ===========================
// TAB 1: NOTION & HERMES SETUP
// ===========================
const isLoadingConfig = ref(true);
const isSavingConfig = ref(false);
const isTestingNotion = ref(false);
const isSyncingHermes = ref(false);

const accountScope = ref<{
  scope: string;
  label: string;
  username: string;
  name: string;
  role: string;
}>({
  scope: 'teacher_workspace',
  label: 'Teacher Tatiana Workspace',
  username: '',
  name: '',
  role: '',
});

// Notion state
const notionEnabled = ref(true);
const notionWorkspaceName = ref('');
const notionDefaultParentUrl = ref('');
const notionDefaultParentId = ref('');
const notionApiKeyInput = ref('');
const showNotionKey = ref(false);
const notionApiKeyConfigured = ref(false);
const notionApiKeyMasked = ref('');
const notionPages = ref<NotionPageItem[]>([]);
const discoveredNotionPages = ref<DiscoveredNotionItem[]>([]);

// Hermes AI & Channel state
const providersCatalog = ref<HermesProviderDef[]>([]);
const hermesEnabled = ref(true);
const hermesProfileName = ref('');
const hermesProvider = ref('openrouter');
const hermesModel = ref('google/gemini-2.5-flash');
const useCustomModelInput = ref(false);
const hermesCustomBaseUrl = ref('');
const hermesAiKeyInput = ref('');
const showHermesAiKey = ref(false);
const hermesAiKeyConfigured = ref(false);
const hermesAiKeyMasked = ref('');
const hermesChannel = ref<'dashboard' | 'telegram' | 'both'>('dashboard');
const hermesSyncNotion = ref(true);
const hermesPersona = ref('');
const hermesLastSyncedAt = ref<string | null>(null);

// Hermes Telegram settings
const telegramBotTokenInput = ref('');
const showTelegramToken = ref(false);
const telegramBotTokenConfigured = ref(false);
const telegramBotTokenMasked = ref('');
const telegramChatId = ref('');
const telegramAllowedUsers = ref('');

const secretsToClear = ref<Set<string>>(new Set());

const NOTION_CATEGORIES = [
  { value: 'wiki', label: 'AI Wiki / Knowledge Base' },
  { value: 'lesson_plans', label: 'Lesson Plans' },
  { value: 'student_notes', label: 'Student Notes' },
  { value: 'materials', label: 'Materials & PDFs' },
  { value: 'vocabulary', label: 'Vocabulary & Flashcards' },
  { value: 'exams', label: 'Exams & Assessments' },
  { value: 'prompts', label: 'AI Prompts & Rubrics' },
  { value: 'general', label: 'General' },
];

const discoveredSearch = ref('');
const filteredDiscoveredPages = computed(() => {
  const q = discoveredSearch.value.trim().toLowerCase();
  if (!q) return discoveredNotionPages.value;
  return discoveredNotionPages.value.filter(
    (item) =>
      (item.title || '').toLowerCase().includes(q) ||
      (item.parent_title || '').toLowerCase().includes(q) ||
      (item.page_id || '').toLowerCase().includes(q) ||
      (item.is_wiki && q.includes('wiki')),
  );
});

const CEFR_LEVELS = ['ALL', 'A1', 'A2', 'B1', 'B2', 'C1', 'C2'];

const HERMES_CHANNEL_OPTIONS: Array<{
  id: 'dashboard' | 'telegram' | 'both';
  title: string;
  desc: string;
}> = [
  {
    id: 'dashboard',
    title: 'Dashboard Only',
    desc: 'Manage & chat with Hermes right here inside the Tati_AI Dashboard.',
  },
  {
    id: 'telegram',
    title: 'Telegram',
    desc: 'Connect your private Telegram bot to talk to Hermes from your phone.',
  },
  {
    id: 'both',
    title: 'Dashboard + Telegram',
    desc: 'Use both the Dashboard panel and your private Telegram bot together.',
  },
];

const hermesChannelLabel = computed(() => {
  if (hermesChannel.value === 'both') return 'Dashboard + Telegram';
  if (hermesChannel.value === 'telegram') return 'Telegram';
  return 'Dashboard Only';
});

const isProgrammerSandbox = computed(() => accountScope.value.scope === 'programmer_sandbox');

const selectedProviderDef = computed<HermesProviderDef>(() => {
  return (
    providersCatalog.value.find((p) => p.id === hermesProvider.value) ||
    providersCatalog.value[0] || {
      id: 'openrouter',
      label: 'OpenRouter',
      env_var: 'OPENROUTER_API_KEY',
      default_base_url: 'https://openrouter.ai/api/v1',
      key_placeholder: 'sk-or-v1-...',
      description: 'Multi-model AI provider for Hermes.',
      models: ['google/gemini-2.5-flash'],
    }
  );
});

function handleProviderChange() {
  const def = selectedProviderDef.value;
  if (def.models.length > 0 && !def.models.includes(hermesModel.value)) {
    hermesModel.value = def.models[0];
    useCustomModelInput.value = false;
  }
  if (def.id === 'custom' && !hermesCustomBaseUrl.value && def.default_base_url) {
    hermesCustomBaseUrl.value = def.default_base_url;
  }
}

function hydrateConfig(data: any) {
  if (!data) return;
  if (data.account) accountScope.value = data.account;
  if (Array.isArray(data.providers_catalog)) {
    providersCatalog.value = data.providers_catalog;
  }

  const n = data.notion || {};
  notionEnabled.value = Boolean(n.enabled);
  notionWorkspaceName.value = n.workspace_name || '';
  notionDefaultParentId.value = n.default_parent_page_id || '';
  notionDefaultParentUrl.value = n.default_parent_page_url || '';
  notionApiKeyConfigured.value = Boolean(n.api_key_configured);
  notionApiKeyMasked.value = n.api_key_masked || '';
  notionPages.value = Array.isArray(n.pages) ? n.pages.map((p: any) => ({ ...p })) : [];
  notionApiKeyInput.value = '';

  const h = data.hermes || {};
  hermesEnabled.value = Boolean(h.enabled ?? true);
  hermesProfileName.value = h.profile_name || (isProgrammerSandbox.value ? 'programador' : 'tatiana');
  hermesProvider.value = h.provider || 'openrouter';
  hermesModel.value = h.model || 'google/gemini-2.5-flash';
  hermesCustomBaseUrl.value = h.custom_base_url || '';
  hermesAiKeyConfigured.value = Boolean(h.ai_api_key_configured);
  hermesAiKeyMasked.value = h.ai_api_key_masked || '';
  hermesAiKeyInput.value = '';
  const rawChannel = String(h.channel || 'dashboard').toLowerCase();
  hermesChannel.value =
    rawChannel === 'telegram' || rawChannel === 'both' ? rawChannel : 'dashboard';
  hermesSyncNotion.value = Boolean(h.sync_notion_to_hermes ?? true);
  hermesPersona.value = h.persona_instructions || '';
  hermesLastSyncedAt.value = h.last_synced_at || null;

  // Check if saved model is outside curated catalog for selected provider
  const pDef = providersCatalog.value.find((p) => p.id === hermesProvider.value);
  useCustomModelInput.value = Boolean(pDef && hermesModel.value && !pDef.models.includes(hermesModel.value));

  const tg = h.telegram || {};
  telegramBotTokenConfigured.value = Boolean(tg.bot_token_configured);
  telegramBotTokenMasked.value = tg.bot_token_masked || '';
  telegramBotTokenInput.value = '';
  telegramChatId.value = tg.chat_id || '';
  telegramAllowedUsers.value = tg.allowed_users || '';

  if (Array.isArray(data.hermes_chat_history)) {
    hermesChatHistory.value = data.hermes_chat_history;
  }

  secretsToClear.value = new Set();
}

async function loadIntegrations() {
  isLoadingConfig.value = true;
  try {
    const res = await apiGet<any>(ENDPOINTS.DASHBOARD_CONFIG_INTEGRATIONS);
    hydrateConfig(res);
  } catch (err: any) {
    toast.error(err?.message || 'Failed to load configuration.');
  } finally {
    isLoadingConfig.value = false;
  }
}

function addEmptyNotionPage() {
  notionPages.value.push({
    id: `np_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 6)}`,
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

function removeNotionPage(id: string) {
  notionPages.value = notionPages.value.filter((p) => p.id !== id);
}

function importDiscoveredPage(item: DiscoveredNotionItem) {
  const exists = notionPages.value.some(
    (p) => p.page_id && item.page_id && p.page_id.replace(/-/g, '') === item.page_id.replace(/-/g, ''),
  );
  if (exists) {
    toast.info(`"${item.title}" is already in your Notion pages list.`);
    return;
  }
  notionPages.value.unshift({
    id: `np_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 6)}`,
    title: item.title,
    page_id: item.page_id,
    url: item.url,
    resource_type: item.resource_type,
    category:
      item.suggested_category ||
      (item.is_wiki ? 'wiki' : item.resource_type === 'database' ? 'materials' : 'lesson_plans'),
    cefr_level: 'ALL',
    notes: item.parent_title ? `Inside: ${item.parent_title}` : '',
    enabled: true,
  });
  toast.success(`Imported "${item.title}" — click Save Configuration to persist.`);
}

function markClearSecret(key: 'notion_api_key' | 'hermes_ai_api_key' | 'telegram_bot_token') {
  secretsToClear.value.add(key);
  if (key === 'notion_api_key') {
    notionApiKeyInput.value = '';
    notionApiKeyConfigured.value = false;
    notionApiKeyMasked.value = '';
  } else if (key === 'hermes_ai_api_key') {
    hermesAiKeyInput.value = '';
    hermesAiKeyConfigured.value = false;
    hermesAiKeyMasked.value = '';
  } else if (key === 'telegram_bot_token') {
    telegramBotTokenInput.value = '';
    telegramBotTokenConfigured.value = false;
    telegramBotTokenMasked.value = '';
  }
  toast.info('Key marked for removal. Click Save Configuration to apply.');
}

async function handleSaveIntegrations(alsoSyncHermes = false) {
  isSavingConfig.value = true;
  try {
    const secretsPayload: Record<string, string> = {};
    if (notionApiKeyInput.value.trim()) {
      secretsPayload.notion_api_key = notionApiKeyInput.value.trim();
    }
    if (hermesAiKeyInput.value.trim()) {
      secretsPayload.hermes_ai_api_key = hermesAiKeyInput.value.trim();
    }
    if (telegramBotTokenInput.value.trim()) {
      secretsPayload.telegram_bot_token = telegramBotTokenInput.value.trim();
    }

    const res = await apiPut<any>(ENDPOINTS.DASHBOARD_CONFIG_INTEGRATIONS, {
      notion: {
        enabled: notionEnabled.value,
        workspace_name: notionWorkspaceName.value,
        default_parent_page_id: notionDefaultParentId.value,
        default_parent_page_url: notionDefaultParentUrl.value,
        pages: notionPages.value,
      },
      hermes: {
        enabled: hermesEnabled.value,
        profile_name: hermesProfileName.value,
        provider: hermesProvider.value,
        model: hermesModel.value,
        custom_base_url: hermesCustomBaseUrl.value,
        channel: hermesChannel.value,
        sync_notion_to_hermes: hermesSyncNotion.value,
        persona_instructions: hermesPersona.value,
        telegram: {
          chat_id: telegramChatId.value,
          allowed_users: telegramAllowedUsers.value,
        },
      },
      secrets: secretsPayload,
      clear_secrets: Array.from(secretsToClear.value),
    });
    hydrateConfig(res);

    if (alsoSyncHermes) {
      await handleSyncHermes(true);
    } else {
      toast.success('Notion & Hermes configuration saved securely.');
    }
  } catch (err: any) {
    toast.error(err?.message || 'Failed to save configuration.');
  } finally {
    isSavingConfig.value = false;
  }
}

async function handleTestNotion() {
  isTestingNotion.value = true;
  discoveredNotionPages.value = [];
  try {
    const res = await apiPost<any>(ENDPOINTS.DASHBOARD_CONFIG_NOTION_TEST, {
      api_key: notionApiKeyInput.value.trim() || null,
    });
    if (res?.ok) {
      if (res.workspace_name && !notionWorkspaceName.value) {
        notionWorkspaceName.value = res.workspace_name;
      }
      discoveredNotionPages.value = Array.isArray(res.discovered_pages) ? res.discovered_pages : [];
      toast.success(
        `Connected to Notion (${res.workspace_name})! Found ${discoveredNotionPages.value.length} shared page(s)/database(s).`,
      );
    } else {
      toast.error(res?.error || 'Could not connect to Notion.');
    }
  } catch (err: any) {
    toast.error(err?.message || 'Error testing Notion connection.');
  } finally {
    isTestingNotion.value = false;
  }
}

// ===========================
// TAB 2: HERMES MANAGER STATE
// ===========================
const isLoadingHermesStatus = ref(false);
const hermesStatus = ref<any>(null);
const hermesChatHistory = ref<HermesChatTurn[]>([]);
const hermesChatInput = ref('');
const isSendingHermesChat = ref(false);
const hermesChatBoxRef = ref<HTMLDivElement | null>(null);

const HERMES_QUICK_PROMPTS = [
  'List my connected Notion pages and Wikis.',
  'Create a 10-card English draft flashcard deck in Tati_AI with Colab images using my Notion.',
  'Create an English draft Learning Trail for level A2 using platform materials and Notion.',
  'Create a draft B1 English roleplay simulation in Tati_AI about Travel & Airport.',
];

async function loadHermesStatus() {
  isLoadingHermesStatus.value = true;
  try {
    hermesStatus.value = await apiGet<any>(ENDPOINTS.DASHBOARD_CONFIG_HERMES_STATUS);
  } catch (err: any) {
    toast.error(err?.message || 'Failed to check Hermes status.');
  } finally {
    isLoadingHermesStatus.value = false;
  }
}

async function handleSyncHermes(fromSave = false) {
  isSyncingHermes.value = true;
  try {
    const res = await apiPost<any>(ENDPOINTS.DASHBOARD_CONFIG_HERMES_SYNC, {});
    if (res?.synced_at) hermesLastSyncedAt.value = res.synced_at;
    toast.success(res?.message || (fromSave ? 'Saved & synced to Hermes!' : 'Synced to Hermes!'));
    await loadHermesStatus();
  } catch (err: any) {
    toast.error(err?.message || 'Failed to sync profile to Hermes.');
  } finally {
    isSyncingHermes.value = false;
  }
}

async function scrollChatToBottom() {
  await nextTick();
  if (hermesChatBoxRef.value) {
    hermesChatBoxRef.value.scrollTop = hermesChatBoxRef.value.scrollHeight;
  }
}

async function handleSendHermesChat(preset?: string) {
  const msg = (preset ?? hermesChatInput.value).trim();
  if (!msg || isSendingHermesChat.value) return;

  hermesChatInput.value = '';
  const pendingId = `pending_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`;
  hermesChatHistory.value = [
    ...hermesChatHistory.value,
    {
      id: pendingId,
      role: 'user',
      content: msg,
      created_at: new Date().toISOString(),
      status: 'sending',
    },
  ];
  isSendingHermesChat.value = true;
  await scrollChatToBottom();

  try {
    const res = await apiPost<any>(
      ENDPOINTS.DASHBOARD_CONFIG_HERMES_CHAT,
      { message: msg },
      { timeoutMs: 95000 },
    );
    if (Array.isArray(res?.history)) {
      hermesChatHistory.value = res.history;
    } else if (res?.reply) {
      hermesChatHistory.value = [
        ...hermesChatHistory.value.map((t) => (t.id === pendingId ? { ...t, status: 'ok' } : t)),
        {
          id: `reply_${Date.now()}`,
          role: 'assistant',
          content: res.reply,
          created_at: res.timestamp || new Date().toISOString(),
          status: res.ok ? 'ok' : 'error',
          actions: Array.isArray(res.actions) ? res.actions : [],
        },
      ];
    }
    await scrollChatToBottom();
  } catch (err: any) {
    const errMsg = err?.message || 'Failed sending message to Hermes.';
    toast.error(errMsg);
    hermesChatHistory.value = [
      ...hermesChatHistory.value.map((t) => (t.id === pendingId ? { ...t, status: 'error' } : t)),
      {
        id: `err_${Date.now()}`,
        role: 'assistant',
        content: `Error communicating with Hermes: ${errMsg}`,
        created_at: new Date().toISOString(),
        status: 'error',
      },
    ];
    await scrollChatToBottom();
  } finally {
    isSendingHermesChat.value = false;
  }
}

async function handleClearHermesChat() {
  try {
    await apiDelete(ENDPOINTS.DASHBOARD_CONFIG_HERMES_CHAT);
    hermesChatHistory.value = [];
    toast.success('Hermes dashboard chat cleared.');
  } catch (err: any) {
    toast.error(err?.message || 'Failed clearing chat.');
  }
}

function handleHermesKeydown(e: KeyboardEvent) {
  if (e.key === 'Enter' && !e.shiftKey) {
    e.preventDefault();
    handleSendHermesChat();
  }
}

// ===========================
// TAB 3: AI PROMPTS STATE
// ===========================
const isLoadingPrompts = ref(false);
const promptsError = ref<string | null>(null);
const isSavingPrompt = ref(false);
const isResettingPrompt = ref(false);
const promptsList = ref<PromptItem[]>([]);
const promptSearch = ref('');
const promptCategoryFilter = ref('ALL');
const selectedPromptName = ref<string | null>(null);
const editorContent = ref('');
const editorTextareaRef = ref<HTMLTextAreaElement | null>(null);

const promptCategories = computed(() => {
  const cats = new Set<string>();
  for (const p of promptsList.value) {
    if (p.category) cats.add(p.category);
  }
  return ['ALL', ...Array.from(cats)];
});

const filteredPrompts = computed(() => {
  const q = promptSearch.value.trim().toLowerCase();
  return promptsList.value.filter((p) => {
    if (promptCategoryFilter.value !== 'ALL' && p.category !== promptCategoryFilter.value) {
      return false;
    }
    if (!q) return true;
    return (
      p.name.toLowerCase().includes(q) ||
      p.filename.toLowerCase().includes(q) ||
      p.title.toLowerCase().includes(q) ||
      p.description.toLowerCase().includes(q)
    );
  });
});

const selectedPrompt = computed<PromptItem | null>(() => {
  if (!selectedPromptName.value) return null;
  return promptsList.value.find((p) => p.name === selectedPromptName.value) || null;
});

const hasUnsavedPromptChanges = computed(() => {
  if (!selectedPrompt.value) return false;
  return editorContent.value.replace(/\r\n/g, '\n') !== selectedPrompt.value.content.replace(/\r\n/g, '\n');
});

const missingRequiredVariables = computed<string[]>(() => {
  const p = selectedPrompt.value;
  if (!p || !p.required_variables?.length) return [];
  const txt = editorContent.value || '';
  return p.required_variables.filter((v) => !txt.includes(`{${v}}`));
});

function selectPrompt(p: PromptItem) {
  selectedPromptName.value = p.name;
  editorContent.value = p.content;
}

function insertVariableAtCursor(varName: string) {
  const token = `{${varName}}`;
  const el = editorTextareaRef.value;
  if (!el) {
    editorContent.value = `${editorContent.value}${token}`;
    return;
  }
  const start = el.selectionStart ?? editorContent.value.length;
  const end = el.selectionEnd ?? editorContent.value.length;
  editorContent.value =
    editorContent.value.slice(0, start) + token + editorContent.value.slice(end);
  requestAnimationFrame(() => {
    el.focus();
    el.setSelectionRange(start + token.length, start + token.length);
  });
}

async function loadPrompts() {
  isLoadingPrompts.value = true;
  promptsError.value = null;
  try {
    const res = await apiGet<any>(ENDPOINTS.DASHBOARD_CONFIG_PROMPTS);
    promptsList.value = Array.isArray(res?.prompts) ? res.prompts : [];
    if (promptsList.value.length > 0) {
      const existing = promptsList.value.find((p) => p.name === selectedPromptName.value);
      const target =
        existing ||
        promptsList.value.find((p) => p.name === 'tati_system_prompt') ||
        promptsList.value[0];
      selectPrompt(target);
    }
  } catch (err: any) {
    promptsError.value = err?.message || 'Failed to load AI prompts.';
    toast.error(promptsError.value || 'Failed to load AI prompts.');
  } finally {
    isLoadingPrompts.value = false;
  }
}

async function handleSavePrompt() {
  const p = selectedPrompt.value;
  if (!p) return;
  if (missingRequiredVariables.value.length > 0) {
    toast.error(
      `Cannot save: missing protected variable(s): ${missingRequiredVariables.value.map((v) => '{' + v + '}').join(', ')}`,
    );
    return;
  }
  isSavingPrompt.value = true;
  try {
    const res = await apiPut<any>(ENDPOINTS.DASHBOARD_CONFIG_PROMPT_UPDATE(p.name), {
      content: editorContent.value,
    });
    if (res?.prompt) {
      promptsList.value = promptsList.value.map((item) =>
        item.name === p.name ? res.prompt : item,
      );
      editorContent.value = res.prompt.content;
    }
    toast.success(`Saved ${p.filename} — live AI prompts updated immediately!`);
  } catch (err: any) {
    toast.error(err?.message || 'Failed to save prompt.');
  } finally {
    isSavingPrompt.value = false;
  }
}

async function handleResetPrompt() {
  const p = selectedPrompt.value;
  if (!p) return;
  if (
    typeof window !== 'undefined' &&
    !window.confirm(`Restore "${p.filename}" to its original default content?`)
  ) {
    return;
  }
  isResettingPrompt.value = true;
  try {
    const res = await apiPost<any>(ENDPOINTS.DASHBOARD_CONFIG_PROMPT_RESET(p.name), {});
    if (res?.prompt) {
      promptsList.value = promptsList.value.map((item) =>
        item.name === p.name ? res.prompt : item,
      );
      editorContent.value = res.prompt.content;
    }
    toast.success(`Restored ${p.filename} to its default version.`);
  } catch (err: any) {
    toast.error(err?.message || 'Failed to reset prompt.');
  } finally {
    isResettingPrompt.value = false;
  }
}

function switchTab(tab: 'setup' | 'hermes' | 'prompts') {
  activeTab.value = tab;
  if (tab === 'hermes') {
    loadHermesStatus();
    scrollChatToBottom();
  } else if (tab === 'prompts' && promptsList.value.length === 0) {
    loadPrompts();
  }
}

onMounted(() => {
  loadIntegrations();
  loadPrompts();
});
</script>

<template>
  <div class="space-y-6 text-text">
    <!-- Top Sub-Tab Switcher -->
    <div class="flex flex-wrap items-center justify-between gap-3">
      <div class="inline-flex flex-wrap p-1 rounded-xl bg-surface border border-border gap-1">
        <button
          type="button"
          @click="switchTab('setup')"
          class="flex items-center gap-2 px-4 py-2 rounded-lg text-xs font-bold transition-all cursor-pointer"
          :class="
            activeTab === 'setup'
              ? 'bg-primary text-white shadow-sm'
              : 'text-text-muted hover:text-text hover:bg-bg-secondary'
          "
        >
          <KeyRound class="w-4 h-4" />
          Notion &amp; Hermes Setup
        </button>

        <button
          type="button"
          @click="switchTab('hermes')"
          class="flex items-center gap-2 px-4 py-2 rounded-lg text-xs font-bold transition-all cursor-pointer"
          :class="
            activeTab === 'hermes'
              ? 'bg-primary text-white shadow-sm'
              : 'text-text-muted hover:text-text hover:bg-bg-secondary'
          "
        >
          <Bot class="w-4 h-4" />
          Hermes Manager
        </button>

        <button
          type="button"
          @click="switchTab('prompts')"
          class="flex items-center gap-2 px-4 py-2 rounded-lg text-xs font-bold transition-all cursor-pointer"
          :class="
            activeTab === 'prompts'
              ? 'bg-primary text-white shadow-sm'
              : 'text-text-muted hover:text-text hover:bg-bg-secondary'
          "
        >
          <FileCode2 class="w-4 h-4" />
          AI Prompts
          <span
            v-if="promptsList.length"
            class="px-1.5 py-0.5 rounded-full text-[0.65rem] font-extrabold"
            :class="
              activeTab === 'prompts'
                ? 'bg-white/20 text-white'
                : 'bg-bg-secondary text-primary'
            "
          >
            {{ promptsList.length }}
          </span>
        </button>
      </div>
    </div>

    <!-- ===================================================== -->
    <!-- TAB 1: NOTION & HERMES SETUP (PER-ACCOUNT ISOLATED)   -->
    <!-- ===================================================== -->
    <div v-if="activeTab === 'setup'" class="space-y-6">
      <!-- Account Isolation Banner -->
      <div
        class="rounded-2xl border p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3"
        :class="
          isProgrammerSandbox
            ? 'bg-indigo-50 dark:bg-indigo-950/50 border-indigo-300 dark:border-indigo-700 text-indigo-900 dark:text-indigo-100'
            : 'bg-emerald-50 dark:bg-emerald-950/50 border-emerald-300 dark:border-emerald-700 text-emerald-900 dark:text-emerald-100'
        "
      >
        <div class="flex items-start gap-3">
          <div
            class="w-9 h-9 rounded-xl flex items-center justify-center shrink-0"
            :class="
              isProgrammerSandbox
                ? 'bg-indigo-200/80 dark:bg-indigo-800/70 text-indigo-700 dark:text-indigo-200'
                : 'bg-emerald-200/80 dark:bg-emerald-800/70 text-emerald-700 dark:text-emerald-200'
            "
          >
            <FlaskConical v-if="isProgrammerSandbox" class="w-5 h-5" />
            <ShieldCheck v-else class="w-5 h-5" />
          </div>
          <div>
            <div class="text-sm font-bold flex items-center gap-2 flex-wrap">
              <span>{{ accountScope.label }}</span>
              <span class="text-[0.65rem] uppercase tracking-wider px-2 py-0.5 rounded-full bg-black/10 dark:bg-white/15">
                @{{ accountScope.username || 'account' }} · profile: {{ hermesProfileName }}
              </span>
            </div>
            <p class="text-xs opacity-90 mt-0.5 leading-relaxed">
              <template v-if="isProgrammerSandbox">
                You are configuring your <strong>own isolated Programmer Notion &amp; Hermes profile</strong> for testing.
                Changes here never affect Teacher Tatiana's keys, Notion pages, or Hermes setup.
              </template>
              <template v-else>
                All Notion pages, API keys, AI model choices, and Hermes channels configured here belong exclusively to
                <strong>your account</strong> and are stored encrypted.
              </template>
            </p>
          </div>
        </div>

        <div class="flex items-center gap-2 shrink-0">
          <button
            type="button"
            @click="handleSaveIntegrations(false)"
            :disabled="isSavingConfig || isLoadingConfig"
            class="inline-flex items-center justify-center gap-1.5 px-4 py-2.5 rounded-xl bg-surface border border-border text-text text-xs font-bold hover:bg-surface-hover disabled:opacity-50 transition-all cursor-pointer"
          >
            <Save class="w-4 h-4" />
            {{ isSavingConfig ? 'Saving...' : 'Save' }}
          </button>
          <button
            type="button"
            @click="handleSaveIntegrations(true)"
            :disabled="isSavingConfig || isSyncingHermes || isLoadingConfig"
            class="inline-flex items-center justify-center gap-1.5 px-4 py-2.5 rounded-xl bg-primary text-white text-xs font-bold hover:bg-primary-hover disabled:opacity-50 transition-all cursor-pointer shadow-sm"
          >
            <Sparkles class="w-4 h-4" />
            {{ isSyncingHermes ? 'Syncing...' : 'Save & Sync to Hermes' }}
          </button>
        </div>
      </div>

      <div v-if="isLoadingConfig" class="py-12 flex justify-center">
        <div class="w-7 h-7 rounded-full border-2 border-border border-t-primary animate-spin" />
      </div>

      <template v-else>
        <!-- CARD 1: NOTION INTEGRATION (CONNECTED TO HERMES) -->
        <div class="bg-surface border border-border rounded-2xl p-5 md:p-6 space-y-5 shadow-sm">
          <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-3 border-b border-border pb-4">
            <div class="flex items-center gap-3">
              <div class="w-10 h-10 rounded-xl bg-bg-secondary border border-border flex items-center justify-center text-lg font-black text-text">
                N
              </div>
              <div>
                <h2 class="text-base font-bold text-text flex items-center gap-2 flex-wrap">
                  Notion Integration
                  <span
                    v-if="notionApiKeyConfigured"
                    class="inline-flex items-center gap-1 text-[0.65rem] font-bold px-2 py-0.5 rounded-full bg-emerald-100 dark:bg-emerald-900/50 text-emerald-700 dark:text-emerald-300"
                  >
                    <CheckCircle2 class="w-3 h-3" /> Key Saved
                  </span>
                </h2>
                <p class="text-xs text-text-muted">
                  Connect your Notion Integration Secret and map the pages/databases Hermes can read &amp; create content in.
                </p>
              </div>
            </div>

            <div class="flex items-center gap-3">
              <label class="inline-flex items-center gap-2 text-xs font-semibold text-text-muted cursor-pointer">
                <input
                  v-model="notionEnabled"
                  type="checkbox"
                  class="rounded border-border text-primary focus:ring-primary"
                />
                Enabled
              </label>
              <button
                type="button"
                @click="handleTestNotion"
                :disabled="isTestingNotion"
                class="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl border border-primary bg-primarySoft dark:bg-bg-secondary text-primary text-xs font-bold hover:opacity-90 disabled:opacity-50 transition-all cursor-pointer"
              >
                <RefreshCw class="w-3.5 h-3.5" :class="{ 'animate-spin': isTestingNotion }" />
                {{ isTestingNotion ? 'Testing...' : 'Test & Discover Pages' }}
              </button>
            </div>
          </div>

          <div class="grid grid-cols-1 md:grid-cols-2 gap-4">
            <div class="space-y-1.5">
              <div class="flex items-center justify-between">
                <label class="text-xs font-bold text-text">Notion Integration Secret (API Key)</label>
                <button
                  v-if="notionApiKeyConfigured"
                  type="button"
                  @click="markClearSecret('notion_api_key')"
                  class="text-[0.68rem] font-semibold text-red-500 hover:underline cursor-pointer"
                >
                  Remove saved key
                </button>
              </div>
              <div class="relative">
                <input
                  v-model="notionApiKeyInput"
                  :type="showNotionKey ? 'text' : 'password'"
                  :placeholder="
                    notionApiKeyConfigured
                      ? `Saved (${notionApiKeyMasked}) — leave blank to keep`
                      : 'ntn_... or secret_...'
                  "
                  autocomplete="off"
                  class="w-full pl-3 pr-10 py-2.5 rounded-xl bg-input border border-border text-xs text-text placeholder:text-text-subtle focus:outline-none focus:border-primary"
                />
                <button
                  type="button"
                  @click="showNotionKey = !showNotionKey"
                  class="absolute right-2.5 top-1/2 -translate-y-1/2 text-text-subtle hover:text-text cursor-pointer"
                >
                  <EyeOff v-if="showNotionKey" class="w-4 h-4" />
                  <Eye v-else class="w-4 h-4" />
                </button>
              </div>
              <p class="text-[0.68rem] text-text-muted">
                Create at notion.so/my-integrations, then share your pages with it ("Connections → Connect to").
              </p>
            </div>

            <div class="space-y-1.5">
              <label class="text-xs font-bold text-text">Workspace Name</label>
              <input
                v-model="notionWorkspaceName"
                type="text"
                placeholder="e.g., Teacher Tatiana's Classroom"
                class="w-full px-3 py-2.5 rounded-xl bg-input border border-border text-xs text-text placeholder:text-text-subtle focus:outline-none focus:border-primary"
              />
              <p class="text-[0.68rem] text-text-muted">
                Auto-filled when you click "Test &amp; Discover Pages".
              </p>
            </div>

            <div class="space-y-1.5 md:col-span-2">
              <label class="text-xs font-bold text-text">Default Parent Page (where Hermes creates new pages)</label>
              <div class="grid grid-cols-1 md:grid-cols-2 gap-3">
                <input
                  v-model="notionDefaultParentUrl"
                  type="url"
                  placeholder="https://www.notion.so/Your-Main-Hub-Page-..."
                  class="w-full px-3 py-2.5 rounded-xl bg-input border border-border text-xs text-text placeholder:text-text-subtle focus:outline-none focus:border-primary"
                />
                <input
                  v-model="notionDefaultParentId"
                  type="text"
                  placeholder="Page ID (auto-extracted from URL on save)"
                  class="w-full px-3 py-2.5 rounded-xl bg-input border border-border text-xs font-mono text-text placeholder:text-text-subtle focus:outline-none focus:border-primary"
                />
              </div>
            </div>
          </div>

          <!-- Discovered Notion Pages -->
          <div
            v-if="discoveredNotionPages.length > 0"
            class="rounded-xl border border-primary bg-bg-secondary p-4 space-y-3"
          >
            <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
              <div class="text-xs font-bold text-primary flex items-center gap-1.5">
                <Sparkles class="w-4 h-4" />
                Discovered Notion Pages, Wikis &amp; Databases ({{ filteredDiscoveredPages.length }} / {{ discoveredNotionPages.length }})
              </div>
              <div class="flex items-center gap-2">
                <div class="relative">
                  <Search class="w-3.5 h-3.5 text-text-subtle absolute left-2.5 top-1/2 -translate-y-1/2" />
                  <input
                    v-model="discoveredSearch"
                    type="text"
                    placeholder="Filter pages (e.g. Wiki, Tati)..."
                    class="pl-8 pr-2.5 py-1.5 rounded-lg bg-input border border-border text-xs text-text placeholder:text-text-subtle focus:outline-none focus:border-primary w-52"
                  />
                </div>
                <button
                  type="button"
                  @click="discoveredNotionPages = []; discoveredSearch = ''"
                  class="text-[0.7rem] text-text-muted hover:text-text cursor-pointer"
                >
                  Dismiss
                </button>
              </div>
            </div>
            <div class="grid grid-cols-1 md:grid-cols-2 gap-2 max-h-72 overflow-y-auto custom-scrollbar">
              <div
                v-for="item in filteredDiscoveredPages"
                :key="item.page_id"
                class="flex items-center justify-between gap-2 p-2.5 rounded-xl bg-surface border border-border"
              >
                <div class="flex items-center gap-2 min-w-0">
                  <Database v-if="item.resource_type === 'database'" class="w-4 h-4 text-indigo-500 shrink-0" />
                  <FileText v-else class="w-4 h-4 text-primary shrink-0" />
                  <div class="min-w-0">
                    <div class="text-xs font-bold text-text truncate flex items-center gap-1.5">
                      <span class="truncate">{{ item.title }}</span>
                      <span
                        v-if="item.is_wiki"
                        class="px-1.5 py-0.5 rounded text-[0.58rem] font-extrabold bg-purple-100 dark:bg-purple-900/60 text-purple-700 dark:text-purple-200 shrink-0"
                      >
                        WIKI
                      </span>
                    </div>
                    <div v-if="item.parent_title" class="text-[0.64rem] text-text-muted truncate">
                      {{ item.parent_title }} › {{ item.title }}
                    </div>
                    <div class="text-[0.62rem] text-text-subtle font-mono truncate">{{ item.page_id }}</div>
                  </div>
                </div>
                <button
                  type="button"
                  @click="importDiscoveredPage(item)"
                  class="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-primary text-white text-[0.7rem] font-bold hover:opacity-90 cursor-pointer shrink-0"
                >
                  <Download class="w-3 h-3" /> Import
                </button>
              </div>
            </div>
          </div>

          <!-- Structured Notion Pages List -->
          <div class="space-y-3 pt-2">
            <div class="flex items-center justify-between gap-2 flex-wrap">
              <div>
                <h3 class="text-sm font-bold text-text">Your Notion Pages &amp; Databases</h3>
                <p class="text-xs text-text-muted">
                  Organize by category and CEFR level so Hermes knows exactly where to read and create materials.
                </p>
              </div>
              <button
                type="button"
                @click="addEmptyNotionPage"
                class="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl bg-bg-secondary border border-border text-xs font-bold text-text hover:border-primary hover:text-primary transition-all cursor-pointer"
              >
                <Plus class="w-3.5 h-3.5" /> Add Page / Database
              </button>
            </div>

            <div
              v-if="notionPages.length === 0"
              class="rounded-xl border border-dashed border-border bg-bg-secondary p-6 text-center text-xs text-text-muted"
            >
              No Notion pages configured yet. Click <strong>Add Page / Database</strong> or use
              <strong>Test &amp; Discover Pages</strong> to import directly from your Notion workspace.
            </div>

            <div v-else class="space-y-3">
              <div
                v-for="page in notionPages"
                :key="page.id"
                class="rounded-xl border border-border bg-bg-secondary p-4 space-y-3"
              >
                <div class="grid grid-cols-1 md:grid-cols-12 gap-3">
                  <div class="md:col-span-4 space-y-1">
                    <label class="text-[0.68rem] font-bold text-text-muted uppercase">Page / Database Title</label>
                    <input
                      v-model="page.title"
                      type="text"
                      placeholder="e.g., A2 Weekly Lesson Plans"
                      class="w-full px-3 py-2 rounded-lg bg-input border border-border text-xs text-text focus:outline-none focus:border-primary"
                    />
                  </div>
                  <div class="md:col-span-3 space-y-1">
                    <label class="text-[0.68rem] font-bold text-text-muted uppercase">Category</label>
                    <select
                      v-model="page.category"
                      class="w-full px-3 py-2 rounded-lg bg-input border border-border text-xs text-text focus:outline-none focus:border-primary"
                    >
                      <option v-for="c in NOTION_CATEGORIES" :key="c.value" :value="c.value">
                        {{ c.label }}
                      </option>
                    </select>
                  </div>
                  <div class="md:col-span-2 space-y-1">
                    <label class="text-[0.68rem] font-bold text-text-muted uppercase">Type</label>
                    <select
                      v-model="page.resource_type"
                      class="w-full px-3 py-2 rounded-lg bg-input border border-border text-xs text-text focus:outline-none focus:border-primary"
                    >
                      <option value="page">Page</option>
                      <option value="database">Database</option>
                    </select>
                  </div>
                  <div class="md:col-span-2 space-y-1">
                    <label class="text-[0.68rem] font-bold text-text-muted uppercase">CEFR Level</label>
                    <select
                      v-model="page.cefr_level"
                      class="w-full px-3 py-2 rounded-lg bg-input border border-border text-xs text-text focus:outline-none focus:border-primary"
                    >
                      <option v-for="lvl in CEFR_LEVELS" :key="lvl" :value="lvl">{{ lvl }}</option>
                    </select>
                  </div>
                  <div class="md:col-span-1 flex items-end justify-end gap-1">
                    <a
                      v-if="page.url"
                      :href="page.url"
                      target="_blank"
                      rel="noopener noreferrer"
                      class="p-2 rounded-lg border border-border bg-surface text-text-muted hover:text-primary transition-colors"
                      title="Open in Notion"
                    >
                      <ExternalLink class="w-4 h-4" />
                    </a>
                    <button
                      type="button"
                      @click="removeNotionPage(page.id)"
                      class="p-2 rounded-lg border border-border bg-surface text-text-muted hover:text-red-500 transition-colors cursor-pointer"
                      title="Remove"
                    >
                      <Trash2 class="w-4 h-4" />
                    </button>
                  </div>
                </div>

                <div class="grid grid-cols-1 md:grid-cols-12 gap-3">
                  <div class="md:col-span-5 space-y-1">
                    <label class="text-[0.68rem] font-bold text-text-muted uppercase">Notion URL</label>
                    <input
                      v-model="page.url"
                      type="url"
                      placeholder="https://www.notion.so/..."
                      class="w-full px-3 py-2 rounded-lg bg-input border border-border text-xs text-text focus:outline-none focus:border-primary"
                    />
                  </div>
                  <div class="md:col-span-3 space-y-1">
                    <label class="text-[0.68rem] font-bold text-text-muted uppercase">Page / DB ID</label>
                    <input
                      v-model="page.page_id"
                      type="text"
                      placeholder="Auto-extracted from URL"
                      class="w-full px-3 py-2 rounded-lg bg-input border border-border text-xs font-mono text-text focus:outline-none focus:border-primary"
                    />
                  </div>
                  <div class="md:col-span-4 space-y-1">
                    <label class="text-[0.68rem] font-bold text-text-muted uppercase">Usage Notes for Hermes</label>
                    <input
                      v-model="page.notes"
                      type="text"
                      placeholder="e.g., Save new grammar lessons here"
                      class="w-full px-3 py-2 rounded-lg bg-input border border-border text-xs text-text focus:outline-none focus:border-primary"
                    />
                  </div>
                </div>
              </div>
            </div>
          </div>
        </div>

        <!-- CARD 2: HERMES AGENT AI PROVIDER & MODEL -->
        <div class="bg-surface border border-border rounded-2xl p-5 md:p-6 space-y-5 shadow-sm">
          <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-3 border-b border-border pb-4">
            <div class="flex items-center gap-3">
              <div class="w-10 h-10 rounded-xl bg-bg-secondary border border-border text-primary flex items-center justify-center">
                <Cpu class="w-5 h-5" />
              </div>
              <div>
                <h2 class="text-base font-bold text-text flex items-center gap-2 flex-wrap">
                  Hermes AI Provider &amp; Model
                  <span
                    v-if="hermesAiKeyConfigured"
                    class="inline-flex items-center gap-1 text-[0.65rem] font-bold px-2 py-0.5 rounded-full bg-emerald-100 dark:bg-emerald-900/50 text-emerald-700 dark:text-emerald-300"
                  >
                    <CheckCircle2 class="w-3 h-3" /> API Key Saved
                  </span>
                </h2>
                <p class="text-xs text-text-muted">
                  Choose which AI provider and model Hermes Agent will use when creating Notion pages and executing your requests.
                </p>
              </div>
            </div>

            <label class="inline-flex items-center gap-2 text-xs font-semibold text-text-muted cursor-pointer">
              <input
                v-model="hermesSyncNotion"
                type="checkbox"
                class="rounded border-border text-primary focus:ring-primary"
              />
              Connect Notion pages to Hermes
            </label>
          </div>

          <div class="grid grid-cols-1 md:grid-cols-2 gap-4">
            <!-- Provider Selector -->
            <div class="space-y-1.5">
              <label class="text-xs font-bold text-text">AI Provider (supported by Hermes)</label>
              <select
                v-model="hermesProvider"
                @change="handleProviderChange"
                class="w-full px-3 py-2.5 rounded-xl bg-input border border-border text-xs text-text focus:outline-none focus:border-primary"
              >
                <option v-for="p in providersCatalog" :key="p.id" :value="p.id">
                  {{ p.label }}
                </option>
              </select>
              <p class="text-[0.68rem] text-text-muted">
                {{ selectedProviderDef.description }}
              </p>
            </div>

            <!-- Model Selector -->
            <div class="space-y-1.5">
              <div class="flex items-center justify-between">
                <label class="text-xs font-bold text-text">AI Model</label>
                <button
                  type="button"
                  @click="useCustomModelInput = !useCustomModelInput"
                  class="text-[0.68rem] font-bold text-primary hover:underline cursor-pointer"
                >
                  {{ useCustomModelInput ? 'Pick from Hermes list' : 'Type custom model ID' }}
                </button>
              </div>
              <select
                v-if="!useCustomModelInput && selectedProviderDef.models.length > 0"
                v-model="hermesModel"
                class="w-full px-3 py-2.5 rounded-xl bg-input border border-border text-xs font-mono text-text focus:outline-none focus:border-primary"
              >
                <option v-for="m in selectedProviderDef.models" :key="m" :value="m">
                  {{ m }}
                </option>
              </select>
              <input
                v-else
                v-model="hermesModel"
                type="text"
                placeholder="e.g., google/gemini-2.5-flash"
                class="w-full px-3 py-2.5 rounded-xl bg-input border border-border text-xs font-mono text-text focus:outline-none focus:border-primary"
              />
              <p class="text-[0.68rem] text-text-muted">
                Selected model will be applied to your isolated Hermes profile (<code class="font-mono">{{ hermesProfileName }}</code>).
              </p>
            </div>

            <!-- Provider API Key -->
            <div class="space-y-1.5">
              <div class="flex items-center justify-between">
                <label class="text-xs font-bold text-text">
                  {{ selectedProviderDef.label.split('(')[0].trim() }} API Key
                  <span class="text-[0.65rem] font-mono text-text-muted">({{ selectedProviderDef.env_var }})</span>
                </label>
                <button
                  v-if="hermesAiKeyConfigured"
                  type="button"
                  @click="markClearSecret('hermes_ai_api_key')"
                  class="text-[0.68rem] font-semibold text-red-500 hover:underline cursor-pointer"
                >
                  Remove saved key
                </button>
              </div>
              <div class="relative">
                <input
                  v-model="hermesAiKeyInput"
                  :type="showHermesAiKey ? 'text' : 'password'"
                  :placeholder="
                    hermesAiKeyConfigured
                      ? `Saved (${hermesAiKeyMasked}) — leave blank to keep`
                      : selectedProviderDef.key_placeholder
                  "
                  autocomplete="off"
                  class="w-full pl-3 pr-10 py-2.5 rounded-xl bg-input border border-border text-xs text-text placeholder:text-text-subtle focus:outline-none focus:border-primary"
                />
                <button
                  type="button"
                  @click="showHermesAiKey = !showHermesAiKey"
                  class="absolute right-2.5 top-1/2 -translate-y-1/2 text-text-subtle hover:text-text cursor-pointer"
                >
                  <EyeOff v-if="showHermesAiKey" class="w-4 h-4" />
                  <Eye v-else class="w-4 h-4" />
                </button>
              </div>
              <p class="text-[0.68rem] text-text-muted">
                Encrypted securely for your Hermes agent only (does not affect the platform's main `.env` keys).
              </p>
            </div>

            <!-- Custom Base URL (only when provider == custom) or Hermes Profile Name (for programmer) -->
            <div v-if="hermesProvider === 'custom'" class="space-y-1.5">
              <label class="text-xs font-bold text-text">Custom OpenAI-Compatible Base URL</label>
              <input
                v-model="hermesCustomBaseUrl"
                type="url"
                placeholder="https://api.groq.com/openai/v1"
                class="w-full px-3 py-2.5 rounded-xl bg-input border border-border text-xs font-mono text-text focus:outline-none focus:border-primary"
              />
            </div>
            <div v-else-if="isProgrammerSandbox" class="space-y-1.5">
              <label class="text-xs font-bold text-text">Hermes Profile Name (Programmer Test)</label>
              <input
                v-model="hermesProfileName"
                type="text"
                placeholder="programador"
                class="w-full px-3 py-2.5 rounded-xl bg-input border border-border text-xs font-mono text-text focus:outline-none focus:border-primary"
              />
              <p class="text-[0.68rem] text-text-muted">
                Matches <code class="font-mono">hermes -p {{ hermesProfileName }}</code> on the VPS (use <code class="font-mono">default</code> or <code class="font-mono">programador</code>).
              </p>
            </div>

            <!-- Brief Hermes Assistant Instructions -->
            <div class="space-y-1.5 md:col-span-2">
              <label class="text-xs font-bold text-text">Hermes Behavior Instructions (Optional)</label>
              <textarea
                v-model="hermesPersona"
                rows="2"
                placeholder="e.g., Always organize new Notion lesson plans by CEFR level with warm-up, grammar rules, examples, and speaking questions."
                class="w-full px-3 py-2.5 rounded-xl bg-input border border-border text-xs text-text placeholder:text-text-subtle focus:outline-none focus:border-primary"
              />
            </div>
          </div>
        </div>

        <!-- CARD 3: HERMES CHANNEL (DASHBOARD / TELEGRAM / BOTH) -->
        <div class="bg-surface border border-border rounded-2xl p-5 md:p-6 space-y-5 shadow-sm">
          <div class="flex items-center gap-3 border-b border-border pb-4">
            <div class="w-10 h-10 rounded-xl bg-bg-secondary border border-border text-primary flex items-center justify-center">
              <Radio class="w-5 h-5" />
            </div>
            <div>
              <h2 class="text-base font-bold text-text">Hermes Communication Channel</h2>
              <p class="text-xs text-text-muted">
                Choose whether to talk to Hermes inside this Dashboard, via Telegram, or both together.
              </p>
            </div>
          </div>

          <div class="grid grid-cols-1 sm:grid-cols-3 gap-3">
            <button
              v-for="opt in HERMES_CHANNEL_OPTIONS"
              :key="opt.id"
              type="button"
              @click="hermesChannel = opt.id"
              class="text-left p-3.5 rounded-xl border transition-all cursor-pointer"
              :class="
                hermesChannel === opt.id
                  ? 'bg-primarySoft dark:bg-bg-secondary border-primary text-text shadow-sm'
                  : 'bg-bg-secondary border-border text-text-muted hover:text-text'
              "
            >
              <div class="flex items-center justify-between gap-2">
                <span class="text-xs font-bold text-text">{{ opt.title }}</span>
                <span
                  class="w-3.5 h-3.5 rounded-full border-2 flex items-center justify-center shrink-0"
                  :class="hermesChannel === opt.id ? 'border-primary bg-primary' : 'border-text-subtle'"
                />
              </div>
              <p class="text-[0.68rem] text-text-muted mt-1 leading-relaxed">{{ opt.desc }}</p>
            </button>
          </div>

          <!-- Telegram Channel Fields -->
          <div
            v-if="hermesChannel === 'telegram' || hermesChannel === 'both'"
            class="rounded-xl border border-border bg-bg-secondary p-4 space-y-3"
          >
            <div class="text-xs font-bold text-text flex items-center gap-2">
              <Send class="w-4 h-4 text-sky-500" />
              Telegram Bot Configuration (Hermes)
            </div>
            <div class="grid grid-cols-1 md:grid-cols-3 gap-4">
              <div class="space-y-1.5">
                <div class="flex items-center justify-between">
                  <label class="text-xs font-bold text-text">Telegram Bot Token (@BotFather)</label>
                  <button
                    v-if="telegramBotTokenConfigured"
                    type="button"
                    @click="markClearSecret('telegram_bot_token')"
                    class="text-[0.68rem] font-semibold text-red-500 hover:underline cursor-pointer"
                  >
                    Remove
                  </button>
                </div>
                <div class="relative">
                  <input
                    v-model="telegramBotTokenInput"
                    :type="showTelegramToken ? 'text' : 'password'"
                    :placeholder="
                      telegramBotTokenConfigured
                        ? `Saved (${telegramBotTokenMasked})`
                        : '123456:ABC-DEF...'
                    "
                    autocomplete="off"
                    class="w-full pl-3 pr-10 py-2.5 rounded-xl bg-input border border-border text-xs text-text focus:outline-none focus:border-primary"
                  />
                  <button
                    type="button"
                    @click="showTelegramToken = !showTelegramToken"
                    class="absolute right-2.5 top-1/2 -translate-y-1/2 text-text-subtle hover:text-text cursor-pointer"
                  >
                    <EyeOff v-if="showTelegramToken" class="w-4 h-4" />
                    <Eye v-else class="w-4 h-4" />
                  </button>
                </div>
              </div>
              <div class="space-y-1.5">
                <label class="text-xs font-bold text-text">Your Telegram Chat / User ID</label>
                <input
                  v-model="telegramChatId"
                  type="text"
                  placeholder="e.g., 8466292527"
                  class="w-full px-3 py-2.5 rounded-xl bg-input border border-border text-xs font-mono text-text focus:outline-none focus:border-primary"
                />
              </div>
              <div class="space-y-1.5">
                <label class="text-xs font-bold text-text">Allowed User IDs (Optional)</label>
                <input
                  v-model="telegramAllowedUsers"
                  type="text"
                  placeholder="Comma-separated IDs (defaults to Chat ID)"
                  class="w-full px-3 py-2.5 rounded-xl bg-input border border-border text-xs font-mono text-text focus:outline-none focus:border-primary"
                />
              </div>
            </div>
          </div>

          <div
            v-if="hermesChannel === 'dashboard'"
            class="rounded-xl border border-border bg-bg-secondary p-4 text-xs text-text-muted flex items-center justify-between gap-3 flex-wrap"
          >
            <span>
              You selected <strong>Dashboard Only</strong> — open the <strong>Hermes Manager</strong> tab anytime to chat with Hermes and create content in Notion directly from here.
            </span>
            <button
              type="button"
              @click="switchTab('hermes')"
              class="px-3 py-1.5 rounded-lg bg-primary text-white text-xs font-bold hover:opacity-90 cursor-pointer shrink-0"
            >
              Open Hermes Manager
            </button>
          </div>

          <div class="flex justify-end gap-2 pt-2">
            <button
              type="button"
              @click="handleSaveIntegrations(false)"
              :disabled="isSavingConfig"
              class="inline-flex items-center gap-2 px-4 py-2.5 rounded-xl bg-bg-secondary border border-border text-text text-xs font-bold hover:bg-surface-hover disabled:opacity-50 transition-all cursor-pointer"
            >
              <Save class="w-4 h-4" />
              {{ isSavingConfig ? 'Saving...' : 'Save Configuration' }}
            </button>
            <button
              type="button"
              @click="handleSaveIntegrations(true)"
              :disabled="isSavingConfig || isSyncingHermes"
              class="inline-flex items-center gap-2 px-5 py-2.5 rounded-xl bg-primary text-white text-xs font-bold hover:bg-primary-hover disabled:opacity-50 transition-all cursor-pointer shadow-sm"
            >
              <Sparkles class="w-4 h-4" />
              {{ isSyncingHermes ? 'Syncing...' : 'Save & Sync to Hermes' }}
            </button>
          </div>
        </div>
      </template>
    </div>

    <!-- ===================================================== -->
    <!-- TAB 2: HERMES MANAGER (DIRECT CONTROL & CHAT)         -->
    <!-- ===================================================== -->
    <div v-else-if="activeTab === 'hermes'" class="space-y-5">
      <!-- Live Status Summary Bar -->
      <div class="bg-surface border border-border rounded-2xl p-5 space-y-4 shadow-sm">
        <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
          <div class="flex items-center gap-3">
            <div class="w-10 h-10 rounded-xl bg-bg-secondary border border-border text-primary flex items-center justify-center">
              <Bot class="w-5 h-5" />
            </div>
            <div>
              <div class="flex items-center gap-2 flex-wrap">
                <h2 class="text-base font-bold text-text">Hermes Agent Manager</h2>
                <span
                  v-if="hermesStatus?.gateway_online"
                  class="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-[0.68rem] font-bold bg-emerald-100 dark:bg-emerald-900/50 text-emerald-700 dark:text-emerald-300"
                >
                  <Wifi class="w-3 h-3" /> Gateway Online
                </span>
                <span
                  v-else
                  class="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-[0.68rem] font-bold bg-amber-100 dark:bg-amber-900/50 text-amber-800 dark:text-amber-200"
                >
                  <WifiOff class="w-3 h-3" /> {{ hermesStatus?.gateway_status || 'Offline / Not Connected' }}
                </span>
              </div>
              <p class="text-xs text-text-muted">
                Manage Hermes directly from the Dashboard — ask it to read or create Notion pages, organize lessons, and review scheduled tasks.
              </p>
            </div>
          </div>

          <div class="flex items-center gap-2 shrink-0">
            <button
              type="button"
              @click="loadHermesStatus"
              :disabled="isLoadingHermesStatus"
              class="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl border border-border bg-bg-secondary text-xs font-bold text-text hover:bg-surface-hover cursor-pointer"
            >
              <RefreshCw class="w-3.5 h-3.5" :class="{ 'animate-spin': isLoadingHermesStatus }" />
              Refresh
            </button>
            <button
              type="button"
              @click="handleSyncHermes(false)"
              :disabled="isSyncingHermes"
              class="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-primary text-white text-xs font-bold hover:bg-primary-hover disabled:opacity-50 cursor-pointer"
            >
              <Sparkles class="w-3.5 h-3.5" />
              {{ isSyncingHermes ? 'Syncing...' : 'Sync Config to Hermes' }}
            </button>
          </div>
        </div>

        <div class="grid grid-cols-2 lg:grid-cols-5 gap-3">
          <div class="rounded-xl bg-bg-secondary border border-border p-3">
            <div class="text-[0.65rem] font-bold uppercase text-text-muted">Profile</div>
            <div class="text-xs font-mono font-bold text-text mt-1 truncate">
              {{ hermesStatus?.profile || hermesProfileName }}
            </div>
          </div>
          <div class="rounded-xl bg-bg-secondary border border-border p-3">
            <div class="text-[0.65rem] font-bold uppercase text-text-muted">Provider &amp; Model</div>
            <div class="text-xs font-bold text-text mt-1 truncate" :title="hermesModel">
              {{ hermesProvider }} · {{ hermesModel }}
            </div>
          </div>
          <div class="rounded-xl bg-bg-secondary border border-border p-3">
            <div class="text-[0.65rem] font-bold uppercase text-text-muted">Active Channel</div>
            <div class="text-xs font-bold text-text mt-1">{{ hermesChannelLabel }}</div>
          </div>
          <div class="rounded-xl bg-bg-secondary border border-border p-3">
            <div class="text-[0.65rem] font-bold uppercase text-text-muted">Notion Pages</div>
            <div class="text-xs font-bold text-text mt-1">
              <template v-if="notionApiKeyConfigured || hermesStatus?.notion_configured">
                {{ hermesStatus?.notion_accessible_count ?? notionPages.length }} accessible · {{ notionPages.length }} mapped
              </template>
              <template v-else>Not connected</template>
            </div>
          </div>
          <div class="rounded-xl bg-bg-secondary border border-border p-3">
            <div class="text-[0.65rem] font-bold uppercase text-text-muted">Scheduled Jobs</div>
            <div class="text-xs font-bold text-text mt-1">
              {{ hermesStatus?.jobs?.length ?? 0 }} active
            </div>
          </div>
        </div>

        <div
          v-if="hermesStatus && !hermesStatus.gateway_online && hermesStatus.detail"
          class="rounded-xl border border-amber-400 dark:border-amber-700 bg-amber-50 dark:bg-amber-950/50 px-4 py-3 text-xs text-amber-900 dark:text-amber-100"
        >
          <strong>Connection info:</strong> {{ hermesStatus.detail }}
        </div>
      </div>

      <!-- Direct Chat + Jobs/Sessions Grid -->
      <div class="grid grid-cols-1 lg:grid-cols-12 gap-5">
        <!-- Direct Chat Console with Hermes -->
        <div class="lg:col-span-8 bg-surface border border-border rounded-2xl p-5 flex flex-col space-y-4 shadow-sm">
          <div class="flex items-center justify-between gap-2 border-b border-border pb-3">
            <div>
              <h3 class="text-sm font-bold text-text flex items-center gap-2">
                <MessageCircle class="w-4 h-4 text-primary" />
                Talk to Hermes Directly
              </h3>
              <p class="text-xs text-text-muted">
                Ask Hermes to create Notion pages, plan lessons, or run tasks without leaving the Dashboard.
              </p>
            </div>
            <button
              v-if="hermesChatHistory.length > 0"
              type="button"
              @click="handleClearHermesChat"
              class="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg border border-border bg-bg-secondary text-[0.7rem] font-bold text-text-muted hover:text-text cursor-pointer"
            >
              <Eraser class="w-3.5 h-3.5" /> Clear
            </button>
          </div>

          <!-- Quick Prompts -->
          <div class="flex flex-wrap gap-1.5">
            <button
              v-for="qp in HERMES_QUICK_PROMPTS"
              :key="qp"
              type="button"
              @click="handleSendHermesChat(qp)"
              :disabled="isSendingHermesChat"
              class="px-2.5 py-1.5 rounded-lg bg-bg-secondary border border-border text-[0.68rem] font-semibold text-text-muted hover:text-text hover:border-primary transition-colors cursor-pointer text-left"
            >
              {{ qp }}
            </button>
          </div>

          <!-- Messages Area -->
          <div
            ref="hermesChatBoxRef"
            class="flex-1 min-h-[300px] max-h-[440px] overflow-y-auto custom-scrollbar rounded-xl border border-border bg-bg-secondary p-4 space-y-3"
          >
            <div
              v-if="hermesChatHistory.length === 0"
              class="h-full min-h-[240px] flex flex-col items-center justify-center text-center text-xs text-text-muted space-y-2"
            >
              <Bot class="w-8 h-8 text-primary opacity-70" />
              <p class="font-bold text-text">Hermes is ready to assist you</p>
              <p class="max-w-md">
                Click a quick command above or type what you want Hermes to create or check in your Notion workspace.
              </p>
            </div>

            <div
              v-for="msg in hermesChatHistory"
              :key="msg.id"
              class="flex"
              :class="msg.role === 'user' ? 'justify-end' : 'justify-start'"
            >
              <div
                class="max-w-[85%] rounded-2xl px-4 py-2.5 text-xs leading-relaxed whitespace-pre-wrap"
                :class="
                  msg.role === 'user'
                    ? 'bg-primary text-white rounded-br-sm'
                    : 'bg-surface border border-border text-text rounded-bl-sm'
                "
              >
                <div class="text-[0.62rem] font-bold uppercase opacity-75 mb-1">
                  {{ msg.role === 'user' ? 'You' : `Hermes (${hermesStatus?.profile || hermesProfileName || 'agent'})` }}
                </div>
                <div>{{ msg.content }}</div>
                <div
                  v-if="msg.actions && msg.actions.length > 0"
                  class="mt-2.5 pt-2 border-t border-border flex flex-wrap gap-1.5"
                >
                  <template v-for="(act, idx) in msg.actions" :key="idx">
                    <button
                      v-if="act.dashboard_url"
                      type="button"
                      @click="router.push(act.dashboard_url)"
                      class="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-primary text-white text-[0.68rem] font-bold hover:opacity-90 cursor-pointer"
                    >
                      <ExternalLink class="w-3 h-3" />
                      {{ act.dashboard_label || 'Open in Dashboard' }}
                      <span v-if="act.status_label" class="opacity-85">({{ act.status_label }})</span>
                    </button>
                    <a
                      v-else-if="act.url"
                      :href="act.url"
                      target="_blank"
                      rel="noopener noreferrer"
                      class="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-bg-secondary border border-border text-primary text-[0.68rem] font-bold hover:border-primary"
                    >
                      <ExternalLink class="w-3 h-3" />
                      Open in Notion
                    </a>
                  </template>
                </div>
              </div>
            </div>

            <div v-if="isSendingHermesChat" class="flex justify-start">
              <div class="rounded-2xl px-4 py-2.5 text-xs bg-surface border border-border text-text-muted flex items-center gap-2">
                <RefreshCw class="w-3.5 h-3.5 animate-spin text-primary" />
                Hermes is thinking and running tools...
              </div>
            </div>
          </div>

          <!-- Input Row -->
          <div class="flex items-end gap-2">
            <textarea
              v-model="hermesChatInput"
              @keydown="handleHermesKeydown"
              rows="2"
              placeholder="Ask Hermes to create a Notion lesson, organize materials, or manage your workflow... (Enter to send)"
              :style="{ backgroundColor: 'var(--input-bg)', color: 'var(--text)' }"
              class="flex-1 px-3.5 py-2.5 rounded-xl bg-input border border-border text-xs text-text placeholder:text-text-subtle focus:outline-none focus:border-primary resize-none"
            />
            <button
              type="button"
              @click="handleSendHermesChat()"
              :disabled="isSendingHermesChat || !hermesChatInput.trim()"
              class="inline-flex items-center gap-1.5 px-4 py-3 rounded-xl bg-primary text-white text-xs font-bold hover:bg-primary-hover disabled:opacity-45 cursor-pointer shrink-0"
            >
              <Send class="w-4 h-4" />
              Send
            </button>
          </div>
        </div>

        <!-- Right Column: Scheduled Jobs & Recent Sessions -->
        <div class="lg:col-span-4 space-y-5">
          <div class="bg-surface border border-border rounded-2xl p-5 space-y-3 shadow-sm">
            <h3 class="text-sm font-bold text-text flex items-center gap-2">
              <Clock class="w-4 h-4 text-primary" />
              Scheduled Tasks (Cron)
            </h3>
            <div
              v-if="!hermesStatus?.jobs?.length"
              class="rounded-xl bg-bg-secondary border border-border p-4 text-xs text-text-muted"
            >
              No scheduled Hermes tasks found. You can ask Hermes in the chat to schedule recurring lesson or report jobs!
            </div>
            <div v-else class="space-y-2 max-h-52 overflow-y-auto custom-scrollbar">
              <div
                v-for="(job, idx) in hermesStatus.jobs"
                :key="job.id || idx"
                class="rounded-xl bg-bg-secondary border border-border p-3 space-y-1"
              >
                <div class="text-xs font-bold text-text truncate">{{ job.name || job.title || job.id || 'Scheduled Job' }}</div>
                <div class="text-[0.68rem] font-mono text-text-muted truncate">{{ job.schedule || job.cron || '' }}</div>
              </div>
            </div>
          </div>

          <div class="bg-surface border border-border rounded-2xl p-5 space-y-3 shadow-sm">
            <h3 class="text-sm font-bold text-text flex items-center gap-2">
              <Database class="w-4 h-4 text-primary" />
              Recent Hermes Sessions
            </h3>
            <div
              v-if="!hermesStatus?.sessions?.length"
              class="rounded-xl bg-bg-secondary border border-border p-4 text-xs text-text-muted"
            >
              No remote sessions returned yet (connect <code class="font-mono">HERMES_API_URL</code> to view live sessions).
            </div>
            <div v-else class="space-y-2 max-h-52 overflow-y-auto custom-scrollbar">
              <div
                v-for="(sess, idx) in hermesStatus.sessions"
                :key="sess.id || idx"
                class="rounded-xl bg-bg-secondary border border-border p-3 space-y-1"
              >
                <div class="text-xs font-bold text-text truncate">{{ sess.title || sess.id || 'Session' }}</div>
                <div class="text-[0.68rem] text-text-muted truncate">{{ sess.platform || sess.source || '' }}</div>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- ===================================================== -->
    <!-- TAB 3: LIVE AI SYSTEM PROMPTS EDITOR (HIGH CONTRAST)  -->
    <!-- ===================================================== -->
    <div v-else class="space-y-5">
      <!-- Important Variable Safety Warning Banner -->
      <div class="rounded-2xl border border-amber-400 dark:border-amber-600 bg-amber-50 dark:bg-amber-950/60 p-4 flex items-start gap-3 text-amber-950 dark:text-amber-100">
        <AlertTriangle class="w-5 h-5 shrink-0 mt-0.5 text-amber-600 dark:text-amber-400" />
        <div class="text-xs leading-relaxed space-y-1">
          <div class="font-bold text-sm">
            Important: Do NOT remove or rename variables inside
            <code class="px-1.5 py-0.5 rounded bg-amber-200/70 dark:bg-amber-800/70 font-mono">{curly_braces}</code>
          </div>
          <p>
            Variables like
            <code class="px-1 py-0.5 rounded bg-amber-200/70 dark:bg-amber-800/70 font-mono">{count}</code>,
            <code class="px-1 py-0.5 rounded bg-amber-200/70 dark:bg-amber-800/70 font-mono">{level}</code>,
            <code class="px-1 py-0.5 rounded bg-amber-200/70 dark:bg-amber-800/70 font-mono">{name}</code>, or
            <code class="px-1 py-0.5 rounded bg-amber-200/70 dark:bg-amber-800/70 font-mono">{memory_section}</code>
            are filled automatically by the system. You can freely edit instructions, tone, and examples around them; saving updates the live
            <code class="font-mono">.md</code> prompt file directly on the server.
          </p>
        </div>
      </div>

      <div v-if="isLoadingPrompts && promptsList.length === 0" class="py-12 flex justify-center">
        <div class="w-7 h-7 rounded-full border-2 border-border border-t-primary animate-spin" />
      </div>

      <div
        v-else-if="promptsError && promptsList.length === 0"
        class="rounded-2xl border border-red-400 dark:border-red-700 bg-red-50 dark:bg-red-950/50 p-5 flex items-center justify-between gap-4 text-xs text-red-900 dark:text-red-100"
      >
        <span>{{ promptsError }}</span>
        <button
          type="button"
          @click="loadPrompts"
          class="px-3 py-1.5 rounded-lg bg-primary text-white font-bold cursor-pointer"
        >
          Retry
        </button>
      </div>

      <div v-else class="grid grid-cols-1 lg:grid-cols-12 gap-5">
        <!-- Left Sidebar: Prompt Files List -->
        <div class="lg:col-span-4 bg-surface border border-border rounded-2xl p-4 space-y-3 flex flex-col max-h-[760px] shadow-sm">
          <div class="flex items-center gap-2">
            <div class="relative flex-1">
              <Search class="w-4 h-4 text-text-subtle absolute left-3 top-1/2 -translate-y-1/2" />
              <input
                v-model="promptSearch"
                type="text"
                placeholder="Search prompts..."
                :style="{ backgroundColor: 'var(--input-bg)', color: 'var(--text)' }"
                class="w-full pl-9 pr-3 py-2 rounded-xl bg-input border border-border text-xs text-text placeholder:text-text-subtle focus:outline-none focus:border-primary"
              />
            </div>
            <button
              type="button"
              @click="loadPrompts"
              :disabled="isLoadingPrompts"
              class="p-2 rounded-xl bg-bg-secondary border border-border text-text-muted hover:text-text cursor-pointer"
              title="Reload prompts"
            >
              <RefreshCw class="w-4 h-4" :class="{ 'animate-spin': isLoadingPrompts }" />
            </button>
          </div>

          <div class="flex flex-wrap gap-1.5">
            <button
              v-for="cat in promptCategories"
              :key="cat"
              type="button"
              @click="promptCategoryFilter = cat"
              class="px-2.5 py-1 rounded-lg text-[0.65rem] font-bold transition-colors cursor-pointer"
              :class="
                promptCategoryFilter === cat
                  ? 'bg-primary text-white'
                  : 'bg-bg-secondary text-text-muted hover:text-text'
              "
            >
              {{ cat }}
            </button>
          </div>

          <div class="flex-1 overflow-y-auto custom-scrollbar space-y-1.5 pr-1">
            <button
              v-for="p in filteredPrompts"
              :key="p.name"
              type="button"
              @click="selectPrompt(p)"
              class="w-full text-left p-3 rounded-xl border transition-all cursor-pointer"
              :class="
                selectedPromptName === p.name
                  ? 'bg-primarySoft dark:bg-bg-secondary border-primary text-text shadow-sm'
                  : 'bg-bg-secondary border-border text-text hover:border-primary'
              "
            >
              <div class="flex items-center justify-between gap-2">
                <span class="text-xs font-bold text-text truncate">{{ p.title }}</span>
                <span
                  v-if="p.is_customized"
                  class="px-1.5 py-0.5 rounded bg-amber-100 dark:bg-amber-900/60 text-amber-800 dark:text-amber-200 text-[0.6rem] font-bold shrink-0"
                >
                  Edited
                </span>
              </div>
              <div class="flex items-center justify-between gap-2 mt-1">
                <span class="text-[0.65rem] font-mono text-text-muted truncate">{{ p.filename }}</span>
                <span class="text-[0.62rem] text-text-muted shrink-0">
                  {{ p.required_variables.length }} var{{ p.required_variables.length === 1 ? '' : 's' }}
                </span>
              </div>
            </button>
          </div>
        </div>

        <!-- Right Panel: Prompt Editor -->
        <div
          v-if="selectedPrompt"
          class="lg:col-span-8 bg-surface border border-border rounded-2xl p-5 space-y-4 flex flex-col shadow-sm"
        >
          <div class="flex flex-col sm:flex-row sm:items-start justify-between gap-3 border-b border-border pb-4">
            <div class="space-y-1 min-w-0">
              <div class="flex items-center gap-2 flex-wrap">
                <h3 class="text-base font-bold text-text">{{ selectedPrompt.title }}</h3>
                <span class="text-[0.65rem] font-bold px-2 py-0.5 rounded-full bg-bg-secondary border border-border text-primary">
                  {{ selectedPrompt.category }}
                </span>
                <span
                  v-if="selectedPrompt.is_customized"
                  class="text-[0.65rem] font-bold px-2 py-0.5 rounded-full bg-amber-100 dark:bg-amber-900/60 text-amber-800 dark:text-amber-200"
                >
                  Customized
                </span>
              </div>
              <p class="text-xs text-text-muted">{{ selectedPrompt.description }}</p>
              <p class="text-[0.68rem] font-mono text-text-muted truncate">
                File: {{ selectedPrompt.filename }}
              </p>
            </div>

            <div class="flex items-center gap-2 shrink-0">
              <button
                type="button"
                @click="handleResetPrompt"
                :disabled="isResettingPrompt || (!selectedPrompt.is_customized && !hasUnsavedPromptChanges)"
                class="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl border border-border bg-bg-secondary text-xs font-bold text-text hover:bg-surface-hover disabled:opacity-40 transition-colors cursor-pointer"
              >
                <RotateCcw class="w-3.5 h-3.5" />
                {{ isResettingPrompt ? 'Resetting...' : 'Reset Default' }}
              </button>
              <button
                type="button"
                @click="handleSavePrompt"
                :disabled="isSavingPrompt || missingRequiredVariables.length > 0"
                class="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-primary text-white text-xs font-bold hover:bg-primary-hover disabled:opacity-45 transition-all cursor-pointer shadow-sm"
              >
                <Save class="w-3.5 h-3.5" />
                {{ isSavingPrompt ? 'Saving...' : 'Save Prompt' }}
              </button>
            </div>
          </div>

          <!-- Protected Variables Pills -->
          <div class="rounded-xl bg-bg-secondary border border-border p-3 space-y-2">
            <div class="flex items-center justify-between gap-2 flex-wrap">
              <span class="text-[0.7rem] font-bold uppercase tracking-wider text-text-muted">
                Protected Variables (keep these intact — click to re-insert)
              </span>
              <span
                v-if="missingRequiredVariables.length === 0"
                class="text-[0.68rem] font-bold text-emerald-600 dark:text-emerald-400 flex items-center gap-1"
              >
                <CheckCircle2 class="w-3.5 h-3.5" /> All variables intact
              </span>
              <span
                v-else
                class="text-[0.68rem] font-bold text-red-600 dark:text-red-400 flex items-center gap-1"
              >
                <AlertTriangle class="w-3.5 h-3.5" /> Missing {{ missingRequiredVariables.length }} variable(s)
              </span>
            </div>

            <div v-if="selectedPrompt.required_variables.length === 0" class="text-xs text-text-muted">
              This prompt has no dynamic template variables.
            </div>
            <div v-else class="flex flex-wrap gap-1.5">
              <button
                v-for="v in selectedPrompt.required_variables"
                :key="v"
                type="button"
                @click="insertVariableAtCursor(v)"
                class="px-2 py-1 rounded-lg text-[0.7rem] font-mono font-bold border transition-colors cursor-pointer"
                :class="
                  missingRequiredVariables.includes(v)
                    ? 'bg-red-100 dark:bg-red-950/70 border-red-400 dark:border-red-600 text-red-700 dark:text-red-300 animate-pulse'
                    : 'bg-emerald-100 dark:bg-emerald-950/60 border-emerald-400 dark:border-emerald-700 text-emerald-800 dark:text-emerald-200 hover:opacity-85'
                "
                :title="
                  missingRequiredVariables.includes(v)
                    ? `Missing! Click to re-insert {${v}}`
                    : `Required variable {${v}} — do not rename or delete`
                "
              >
                {{ '{' + v + '}' }}
              </button>
            </div>
          </div>

          <!-- Missing Variable Error Box -->
          <div
            v-if="missingRequiredVariables.length > 0"
            class="rounded-xl border border-red-400 dark:border-red-600 bg-red-50 dark:bg-red-950/60 px-3.5 py-2.5 text-xs text-red-800 dark:text-red-200 font-semibold"
          >
            Saving is blocked because these required variables were removed or modified:
            <span class="font-mono">{{ missingRequiredVariables.map((v) => '{' + v + '}').join(', ') }}</span>.
            Click a red variable pill above to re-insert it.
          </div>

          <!-- High-Contrast Markdown Prompt Editor -->
          <textarea
            ref="editorTextareaRef"
            v-model="editorContent"
            rows="22"
            spellcheck="false"
            :style="{ backgroundColor: 'var(--input-bg)', color: 'var(--text)' }"
            class="w-full flex-1 min-h-[440px] p-4 rounded-xl bg-input border border-border font-mono text-xs leading-relaxed text-text focus:outline-none focus:border-primary custom-scrollbar resize-y"
          />
        </div>
      </div>
    </div>
  </div>
</template>
