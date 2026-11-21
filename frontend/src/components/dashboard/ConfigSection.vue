<script setup lang="ts">
import { ref, computed, onMounted } from 'vue';
import {
  KeyRound,
  FileCode2,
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
  Link2,
  Download,
} from 'lucide-vue-next';
import { apiGet, apiPut, apiPost } from '@/api/client';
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
  last_edited_time?: string;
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
const activeTab = ref<'integrations' | 'prompts'>('integrations');

// ===========================
// TAB 1: INTEGRATIONS STATE
// ===========================
const isLoadingConfig = ref(true);
const isSavingConfig = ref(false);
const isTestingNotion = ref(false);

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

const notionEnabled = ref(true);
const notionWorkspaceName = ref('');
const notionDefaultParentUrl = ref('');
const notionDefaultParentId = ref('');
const notionApiKeyInput = ref('');
const showNotionKey = ref(false);
const notionApiKeyConfigured = ref(false);
const notionApiKeyMasked = ref('');
const notionLastTestedAt = ref<string | null>(null);
const notionLastTestStatus = ref<string | null>(null);
const notionPages = ref<NotionPageItem[]>([]);
const discoveredNotionPages = ref<DiscoveredNotionItem[]>([]);

// Other per-account integrations & optional personal test keys
const driveFolderId = ref('');
const driveFolderUrl = ref('');
const telegramChatId = ref('');
const webhookUrl = ref('');
const otherNotes = ref('');

const secretInputs = ref<Record<string, string>>({
  groq_api_key: '',
  gemini_api_key: '',
  openai_api_key: '',
  telegram_bot_token: '',
  webhook_secret: '',
});
const secretMeta = ref<Record<string, { configured: boolean; masked: string }>>({});
const showSecretMap = ref<Record<string, boolean>>({});
const secretsToClear = ref<Set<string>>(new Set());

const NOTION_CATEGORIES = [
  { value: 'lesson_plans', label: 'Lesson Plans' },
  { value: 'student_notes', label: 'Student Notes' },
  { value: 'materials', label: 'Materials & PDFs' },
  { value: 'vocabulary', label: 'Vocabulary & Flashcards' },
  { value: 'exams', label: 'Exams & Assessments' },
  { value: 'prompts', label: 'AI Prompts & Rubrics' },
  { value: 'general', label: 'General' },
];

const CEFR_LEVELS = ['ALL', 'A1', 'A2', 'B1', 'B2', 'C1', 'C2'];

const isProgrammerSandbox = computed(() => accountScope.value.scope === 'programmer_sandbox');

function hydrateIntegrations(data: any) {
  if (!data) return;
  if (data.account) {
    accountScope.value = data.account;
  }
  const n = data.notion || {};
  notionEnabled.value = Boolean(n.enabled);
  notionWorkspaceName.value = n.workspace_name || '';
  notionDefaultParentId.value = n.default_parent_page_id || '';
  notionDefaultParentUrl.value = n.default_parent_page_url || '';
  notionApiKeyConfigured.value = Boolean(n.api_key_configured);
  notionApiKeyMasked.value = n.api_key_masked || '';
  notionLastTestedAt.value = n.last_tested_at || null;
  notionLastTestStatus.value = n.last_test_status || null;
  notionPages.value = Array.isArray(n.pages) ? n.pages.map((p: any) => ({ ...p })) : [];
  notionApiKeyInput.value = '';

  const o = data.other || {};
  driveFolderId.value = o.google_drive_folder_id || '';
  driveFolderUrl.value = o.google_drive_folder_url || '';
  telegramChatId.value = o.telegram_chat_id || '';
  webhookUrl.value = o.webhook_url || '';
  otherNotes.value = o.notes || '';

  secretMeta.value = data.secrets || {};
  secretInputs.value = {
    groq_api_key: '',
    gemini_api_key: '',
    openai_api_key: '',
    telegram_bot_token: '',
    webhook_secret: '',
  };
  secretsToClear.value = new Set();
}

async function loadIntegrations() {
  isLoadingConfig.value = true;
  try {
    const res = await apiGet<any>(ENDPOINTS.DASHBOARD_CONFIG_INTEGRATIONS);
    hydrateIntegrations(res);
  } catch (err: any) {
    toast.error(err?.message || 'Failed to load integrations configuration.');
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
    category: item.resource_type === 'database' ? 'materials' : 'lesson_plans',
    cefr_level: 'ALL',
    notes: '',
    enabled: true,
  });
  toast.success(`Imported "${item.title}" — click Save Integrations to persist.`);
}

function markClearSecret(key: string) {
  secretsToClear.value.add(key);
  if (key === 'notion_api_key') {
    notionApiKeyInput.value = '';
    notionApiKeyConfigured.value = false;
    notionApiKeyMasked.value = '';
  } else {
    secretInputs.value[key] = '';
    if (secretMeta.value[key]) {
      secretMeta.value[key] = { configured: false, masked: '' };
    }
  }
  toast.info('Key marked for removal. Click Save Integrations to apply.');
}

async function handleSaveIntegrations() {
  isSavingConfig.value = true;
  try {
    const secretsPayload: Record<string, string> = {};
    if (notionApiKeyInput.value.trim()) {
      secretsPayload.notion_api_key = notionApiKeyInput.value.trim();
    }
    for (const [k, v] of Object.entries(secretInputs.value)) {
      if (v && v.trim()) {
        secretsPayload[k] = v.trim();
      }
    }

    const res = await apiPut<any>(ENDPOINTS.DASHBOARD_CONFIG_INTEGRATIONS, {
      notion: {
        enabled: notionEnabled.value,
        workspace_name: notionWorkspaceName.value,
        default_parent_page_id: notionDefaultParentId.value,
        default_parent_page_url: notionDefaultParentUrl.value,
        pages: notionPages.value,
      },
      other: {
        google_drive_folder_id: driveFolderId.value,
        google_drive_folder_url: driveFolderUrl.value,
        telegram_chat_id: telegramChatId.value,
        webhook_url: webhookUrl.value,
        notes: otherNotes.value,
      },
      secrets: secretsPayload,
      clear_secrets: Array.from(secretsToClear.value),
    });
    hydrateIntegrations(res);
    toast.success('Your account integrations were saved securely.');
  } catch (err: any) {
    toast.error(err?.message || 'Failed to save integrations.');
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
      notionLastTestedAt.value = res.tested_at || new Date().toISOString();
      notionLastTestStatus.value = 'connected';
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
// TAB 2: AI PROMPTS STATE
// ===========================
const isLoadingPrompts = ref(false);
const isSavingPrompt = ref(false);
const isResettingPrompt = ref(false);
const promptsList = ref<PromptItem[]>([]);
const promptsDirPath = ref('');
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
  try {
    const res = await apiGet<any>(ENDPOINTS.DASHBOARD_CONFIG_PROMPTS);
    promptsList.value = Array.isArray(res?.prompts) ? res.prompts : [];
    promptsDirPath.value = res?.prompts_dir || '';
    if (promptsList.value.length > 0) {
      const existing = promptsList.value.find((p) => p.name === selectedPromptName.value);
      const target = existing || promptsList.value.find((p) => p.name === 'tati_system_prompt') || promptsList.value[0];
      selectPrompt(target);
    }
  } catch (err: any) {
    toast.error(err?.message || 'Failed to load AI prompts.');
  } finally {
    isLoadingPrompts.value = false;
  }
}

async function handleSavePrompt() {
  const p = selectedPrompt.value;
  if (!p) return;
  if (missingRequiredVariables.value.length > 0) {
    toast.error(
      `Cannot save: missing protected variable(s): ${missingRequiredVariables.value.map((v) => `{${v}}`).join(', ')}`,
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
  if (typeof window !== 'undefined' && !window.confirm(`Restore "${p.filename}" to its original default content?`)) {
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

function switchTab(tab: 'integrations' | 'prompts') {
  activeTab.value = tab;
  if (tab === 'prompts' && promptsList.value.length === 0) {
    loadPrompts();
  }
}

onMounted(() => {
  loadIntegrations();
});
</script>

<template>
  <div class="space-y-6">
    <!-- Sub-tab Switcher -->
    <div class="flex flex-wrap items-center justify-between gap-3">
      <div class="inline-flex p-1 rounded-xl bg-surface border border-border">
        <button
          type="button"
          @click="switchTab('integrations')"
          class="flex items-center gap-2 px-4 py-2 rounded-lg text-xs font-bold transition-all cursor-pointer"
          :class="
            activeTab === 'integrations'
              ? 'bg-primary text-white shadow-sm'
              : 'text-text-muted hover:text-text'
          "
        >
          <KeyRound class="w-4 h-4" />
          Integrations (Notion & Keys)
        </button>
        <button
          type="button"
          @click="switchTab('prompts')"
          class="flex items-center gap-2 px-4 py-2 rounded-lg text-xs font-bold transition-all cursor-pointer"
          :class="
            activeTab === 'prompts'
              ? 'bg-primary text-white shadow-sm'
              : 'text-text-muted hover:text-text'
          "
        >
          <FileCode2 class="w-4 h-4" />
          AI Prompts
          <span
            v-if="promptsList.length"
            class="px-1.5 py-0.2 rounded-full text-[0.65rem]"
            :class="activeTab === 'prompts' ? 'bg-white/20 text-white' : 'bg-primary/10 text-primary'"
          >
            {{ promptsList.length }}
          </span>
        </button>
      </div>
    </div>

    <!-- ===================================================== -->
    <!-- TAB 1: INTEGRATIONS (PER-ACCOUNT ISOLATED)            -->
    <!-- ===================================================== -->
    <div v-if="activeTab === 'integrations'" class="space-y-6">
      <!-- Account Isolation Banner -->
      <div
        class="rounded-2xl border p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3"
        :class="
          isProgrammerSandbox
            ? 'bg-indigo-500/10 border-indigo-500/30 text-indigo-700 dark:text-indigo-300'
            : 'bg-emerald-500/10 border-emerald-500/30 text-emerald-700 dark:text-emerald-300'
        "
      >
        <div class="flex items-start gap-3">
          <div
            class="w-9 h-9 rounded-xl flex items-center justify-center shrink-0"
            :class="isProgrammerSandbox ? 'bg-indigo-500/20' : 'bg-emerald-500/20'"
          >
            <FlaskConical v-if="isProgrammerSandbox" class="w-5 h-5" />
            <ShieldCheck v-else class="w-5 h-5" />
          </div>
          <div>
            <div class="text-sm font-bold flex items-center gap-2 flex-wrap">
              <span>{{ accountScope.label }}</span>
              <span class="text-[0.65rem] uppercase tracking-wider px-2 py-0.5 rounded-full bg-black/10 dark:bg-white/10">
                @{{ accountScope.username || 'account' }}
              </span>
            </div>
            <p class="text-xs opacity-90 mt-0.5 leading-relaxed">
              <template v-if="isProgrammerSandbox">
                You are viewing your <strong>own isolated Programmer keys & Notion pages</strong> for testing.
                Nothing configured here affects Teacher Tatiana's account or her Notion workspace.
              </template>
              <template v-else>
                All keys and Notion pages configured here belong exclusively to <strong>your account</strong> and are stored encrypted.
              </template>
            </p>
          </div>
        </div>
        <button
          type="button"
          @click="handleSaveIntegrations"
          :disabled="isSavingConfig || isLoadingConfig"
          class="inline-flex items-center justify-center gap-2 px-4 py-2.5 rounded-xl bg-primary text-white text-xs font-bold hover:opacity-95 disabled:opacity-50 transition-all cursor-pointer shrink-0 shadow-sm"
        >
          <Save class="w-4 h-4" />
          {{ isSavingConfig ? 'Saving...' : 'Save Integrations' }}
        </button>
      </div>

      <div v-if="isLoadingConfig" class="py-12 flex justify-center">
        <div class="w-7 h-7 rounded-full border-2 border-primary/20 border-t-primary animate-spin" />
      </div>

      <template v-else>
        <!-- NOTION INTEGRATION CARD -->
        <div class="bg-surface border border-border rounded-2xl p-5 md:p-6 space-y-5 shadow-xs">
          <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-3 border-b border-border pb-4">
            <div class="flex items-center gap-3">
              <div class="w-10 h-10 rounded-xl bg-bg-secondary border border-border flex items-center justify-center text-lg font-black">
                N
              </div>
              <div>
                <h2 class="text-base font-bold text-text flex items-center gap-2">
                  Notion Integration
                  <span
                    v-if="notionApiKeyConfigured"
                    class="inline-flex items-center gap-1 text-[0.65rem] font-bold px-2 py-0.5 rounded-full bg-emerald-500/15 text-emerald-600 dark:text-emerald-400"
                  >
                    <CheckCircle2 class="w-3 h-3" /> Key Saved
                  </span>
                </h2>
                <p class="text-xs text-text-muted">
                  Connect your Notion Internal Integration Secret and organize your pages & databases by category.
                </p>
              </div>
            </div>

            <div class="flex items-center gap-2">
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
                class="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl border border-primary/30 bg-primary/10 text-primary text-xs font-bold hover:bg-primary/20 disabled:opacity-50 transition-all cursor-pointer"
              >
                <RefreshCw class="w-3.5 h-3.5" :class="{ 'animate-spin': isTestingNotion }" />
                {{ isTestingNotion ? 'Testing...' : 'Test & Discover Pages' }}
              </button>
            </div>
          </div>

          <!-- Notion Key & Workspace Metadata -->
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
                  class="w-full pl-3 pr-10 py-2.5 rounded-xl bg-bg-secondary/60 border border-border text-xs text-text placeholder:text-text-subtle focus:outline-none focus:border-primary"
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
                Create at notion.so/my-integrations, then share your pages with the integration ("Connect to").
              </p>
            </div>

            <div class="space-y-1.5">
              <label class="text-xs font-bold text-text">Workspace Name</label>
              <input
                v-model="notionWorkspaceName"
                type="text"
                placeholder="e.g., Teacher Tatiana's Classroom"
                class="w-full px-3 py-2.5 rounded-xl bg-bg-secondary/60 border border-border text-xs text-text placeholder:text-text-subtle focus:outline-none focus:border-primary"
              />
              <p class="text-[0.68rem] text-text-muted">
                Auto-filled when you click "Test & Discover Pages".
              </p>
            </div>

            <div class="space-y-1.5 md:col-span-2">
              <label class="text-xs font-bold text-text">Default Parent Page URL or ID</label>
              <div class="grid grid-cols-1 md:grid-cols-2 gap-3">
                <input
                  v-model="notionDefaultParentUrl"
                  type="url"
                  placeholder="https://www.notion.so/Your-Main-Hub-Page-..."
                  class="w-full px-3 py-2.5 rounded-xl bg-bg-secondary/60 border border-border text-xs text-text placeholder:text-text-subtle focus:outline-none focus:border-primary"
                />
                <input
                  v-model="notionDefaultParentId"
                  type="text"
                  placeholder="Page ID (auto-extracted from URL on save)"
                  class="w-full px-3 py-2.5 rounded-xl bg-bg-secondary/60 border border-border text-xs font-mono text-text placeholder:text-text-subtle focus:outline-none focus:border-primary"
                />
              </div>
            </div>
          </div>

          <!-- Discovered Notion Pages (from live Test) -->
          <div
            v-if="discoveredNotionPages.length > 0"
            class="rounded-xl border border-primary/25 bg-primary/5 p-4 space-y-3"
          >
            <div class="flex items-center justify-between">
              <div class="text-xs font-bold text-primary flex items-center gap-1.5">
                <Sparkles class="w-4 h-4" />
                Discovered Notion Pages & Databases ({{ discoveredNotionPages.length }})
              </div>
              <button
                type="button"
                @click="discoveredNotionPages = []"
                class="text-[0.7rem] text-text-muted hover:text-text cursor-pointer"
              >
                Dismiss
              </button>
            </div>
            <div class="grid grid-cols-1 md:grid-cols-2 gap-2 max-h-56 overflow-y-auto custom-scrollbar">
              <div
                v-for="item in discoveredNotionPages"
                :key="item.page_id"
                class="flex items-center justify-between gap-2 p-2.5 rounded-xl bg-surface border border-border"
              >
                <div class="flex items-center gap-2 min-w-0">
                  <Database v-if="item.resource_type === 'database'" class="w-4 h-4 text-indigo-500 shrink-0" />
                  <FileText v-else class="w-4 h-4 text-primary shrink-0" />
                  <div class="min-w-0">
                    <div class="text-xs font-bold text-text truncate">{{ item.title }}</div>
                    <div class="text-[0.65rem] text-text-muted font-mono truncate">{{ item.page_id }}</div>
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

          <!-- Structured Notion Pages & Databases List -->
          <div class="space-y-3 pt-2">
            <div class="flex items-center justify-between gap-2">
              <div>
                <h3 class="text-sm font-bold text-text">Structured Notion Pages & Databases</h3>
                <p class="text-xs text-text-muted">
                  Organize your Notion pages by category and CEFR level so everything stays neatly mapped.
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
              class="rounded-xl border border-dashed border-border p-6 text-center text-xs text-text-muted"
            >
              No Notion pages configured yet. Click <strong>Add Page / Database</strong> or use
              <strong>Test & Discover Pages</strong> to import directly from your Notion workspace.
            </div>

            <div v-else class="space-y-3">
              <div
                v-for="page in notionPages"
                :key="page.id"
                class="rounded-xl border border-border bg-bg-secondary/35 p-4 space-y-3"
              >
                <div class="grid grid-cols-1 md:grid-cols-12 gap-3">
                  <div class="md:col-span-4 space-y-1">
                    <label class="text-[0.68rem] font-bold text-text-muted uppercase">Page / Database Title</label>
                    <input
                      v-model="page.title"
                      type="text"
                      placeholder="e.g., A2 Weekly Lesson Plans"
                      class="w-full px-3 py-2 rounded-lg bg-surface border border-border text-xs text-text focus:outline-none focus:border-primary"
                    />
                  </div>
                  <div class="md:col-span-3 space-y-1">
                    <label class="text-[0.68rem] font-bold text-text-muted uppercase">Category</label>
                    <select
                      v-model="page.category"
                      class="w-full px-3 py-2 rounded-lg bg-surface border border-border text-xs text-text focus:outline-none focus:border-primary"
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
                      class="w-full px-3 py-2 rounded-lg bg-surface border border-border text-xs text-text focus:outline-none focus:border-primary"
                    >
                      <option value="page">Page</option>
                      <option value="database">Database</option>
                    </select>
                  </div>
                  <div class="md:col-span-2 space-y-1">
                    <label class="text-[0.68rem] font-bold text-text-muted uppercase">CEFR Level</label>
                    <select
                      v-model="page.cefr_level"
                      class="w-full px-3 py-2 rounded-lg bg-surface border border-border text-xs text-text focus:outline-none focus:border-primary"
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
                      class="w-full px-3 py-2 rounded-lg bg-surface border border-border text-xs text-text focus:outline-none focus:border-primary"
                    />
                  </div>
                  <div class="md:col-span-3 space-y-1">
                    <label class="text-[0.68rem] font-bold text-text-muted uppercase">Page / DB ID</label>
                    <input
                      v-model="page.page_id"
                      type="text"
                      placeholder="Auto-extracted from URL"
                      class="w-full px-3 py-2 rounded-lg bg-surface border border-border text-xs font-mono text-text focus:outline-none focus:border-primary"
                    />
                  </div>
                  <div class="md:col-span-4 space-y-1">
                    <label class="text-[0.68rem] font-bold text-text-muted uppercase">Notes</label>
                    <input
                      v-model="page.notes"
                      type="text"
                      placeholder="What is stored here?"
                      class="w-full px-3 py-2 rounded-lg bg-surface border border-border text-xs text-text focus:outline-none focus:border-primary"
                    />
                  </div>
                </div>
              </div>
            </div>
          </div>
        </div>

        <!-- OTHER INTEGRATIONS & PERSONAL KEYS CARD -->
        <div class="bg-surface border border-border rounded-2xl p-5 md:p-6 space-y-5 shadow-xs">
          <div class="flex items-center gap-3 border-b border-border pb-4">
            <div class="w-10 h-10 rounded-xl bg-primary/10 text-primary flex items-center justify-center">
              <Link2 class="w-5 h-5" />
            </div>
            <div>
              <h2 class="text-base font-bold text-text">Other Account Integrations & API Keys</h2>
              <p class="text-xs text-text-muted">
                Google Drive folder, Telegram notifications, Webhook, and optional personal AI keys (encrypted per account).
              </p>
            </div>
          </div>

          <div class="grid grid-cols-1 md:grid-cols-2 gap-4">
            <div class="space-y-1.5">
              <label class="text-xs font-bold text-text">Google Drive Folder ID</label>
              <input
                v-model="driveFolderId"
                type="text"
                placeholder="e.g., 1AbCdefGhIjKlMnOpQrStUvWxYz"
                class="w-full px-3 py-2.5 rounded-xl bg-bg-secondary/60 border border-border text-xs font-mono text-text focus:outline-none focus:border-primary"
              />
            </div>
            <div class="space-y-1.5">
              <label class="text-xs font-bold text-text">Google Drive Folder URL</label>
              <input
                v-model="driveFolderUrl"
                type="url"
                placeholder="https://drive.google.com/drive/folders/..."
                class="w-full px-3 py-2.5 rounded-xl bg-bg-secondary/60 border border-border text-xs text-text focus:outline-none focus:border-primary"
              />
            </div>

            <div class="space-y-1.5">
              <label class="text-xs font-bold text-text">Telegram Chat ID</label>
              <input
                v-model="telegramChatId"
                type="text"
                placeholder="e.g., 123456789"
                class="w-full px-3 py-2.5 rounded-xl bg-bg-secondary/60 border border-border text-xs font-mono text-text focus:outline-none focus:border-primary"
              />
            </div>
            <div class="space-y-1.5">
              <div class="flex items-center justify-between">
                <label class="text-xs font-bold text-text">Telegram Bot Token</label>
                <button
                  v-if="secretMeta.telegram_bot_token?.configured"
                  type="button"
                  @click="markClearSecret('telegram_bot_token')"
                  class="text-[0.68rem] font-semibold text-red-500 hover:underline cursor-pointer"
                >
                  Remove
                </button>
              </div>
              <div class="relative">
                <input
                  v-model="secretInputs.telegram_bot_token"
                  :type="showSecretMap.telegram_bot_token ? 'text' : 'password'"
                  :placeholder="
                    secretMeta.telegram_bot_token?.configured
                      ? `Saved (${secretMeta.telegram_bot_token.masked})`
                      : '123456:ABC-DEF...'
                  "
                  autocomplete="off"
                  class="w-full pl-3 pr-10 py-2.5 rounded-xl bg-bg-secondary/60 border border-border text-xs text-text focus:outline-none focus:border-primary"
                />
                <button
                  type="button"
                  @click="showSecretMap.telegram_bot_token = !showSecretMap.telegram_bot_token"
                  class="absolute right-2.5 top-1/2 -translate-y-1/2 text-text-subtle hover:text-text cursor-pointer"
                >
                  <EyeOff v-if="showSecretMap.telegram_bot_token" class="w-4 h-4" />
                  <Eye v-else class="w-4 h-4" />
                </button>
              </div>
            </div>

            <div
              v-for="field in [
                { key: 'groq_api_key', label: 'Personal Groq API Key (Optional)', placeholder: 'gsk_...' },
                { key: 'gemini_api_key', label: 'Personal Gemini API Key (Optional)', placeholder: 'AIza...' },
                { key: 'openai_api_key', label: 'Personal OpenAI API Key (Optional)', placeholder: 'sk-...' },
                { key: 'webhook_secret', label: 'Custom Webhook Secret (Optional)', placeholder: 'whsec_...' },
              ]"
              :key="field.key"
              class="space-y-1.5"
            >
              <div class="flex items-center justify-between">
                <label class="text-xs font-bold text-text">{{ field.label }}</label>
                <button
                  v-if="secretMeta[field.key]?.configured"
                  type="button"
                  @click="markClearSecret(field.key)"
                  class="text-[0.68rem] font-semibold text-red-500 hover:underline cursor-pointer"
                >
                  Remove
                </button>
              </div>
              <div class="relative">
                <input
                  v-model="secretInputs[field.key]"
                  :type="showSecretMap[field.key] ? 'text' : 'password'"
                  :placeholder="
                    secretMeta[field.key]?.configured
                      ? `Saved (${secretMeta[field.key].masked}) — leave blank to keep`
                      : field.placeholder
                  "
                  autocomplete="off"
                  class="w-full pl-3 pr-10 py-2.5 rounded-xl bg-bg-secondary/60 border border-border text-xs text-text focus:outline-none focus:border-primary"
                />
                <button
                  type="button"
                  @click="showSecretMap[field.key] = !showSecretMap[field.key]"
                  class="absolute right-2.5 top-1/2 -translate-y-1/2 text-text-subtle hover:text-text cursor-pointer"
                >
                  <EyeOff v-if="showSecretMap[field.key]" class="w-4 h-4" />
                  <Eye v-else class="w-4 h-4" />
                </button>
              </div>
            </div>

            <div class="space-y-1.5 md:col-span-2">
              <label class="text-xs font-bold text-text">Custom Webhook URL (Optional)</label>
              <input
                v-model="webhookUrl"
                type="url"
                placeholder="https://n8n.example.com/webhook/..."
                class="w-full px-3 py-2.5 rounded-xl bg-bg-secondary/60 border border-border text-xs text-text focus:outline-none focus:border-primary"
              />
            </div>

            <div class="space-y-1.5 md:col-span-2">
              <label class="text-xs font-bold text-text">Personal Workspace Notes</label>
              <textarea
                v-model="otherNotes"
                rows="2"
                placeholder="Notes about your keys, automation links, or workflow..."
                class="w-full px-3 py-2.5 rounded-xl bg-bg-secondary/60 border border-border text-xs text-text focus:outline-none focus:border-primary"
              />
            </div>
          </div>

          <div class="flex justify-end pt-2">
            <button
              type="button"
              @click="handleSaveIntegrations"
              :disabled="isSavingConfig"
              class="inline-flex items-center gap-2 px-5 py-2.5 rounded-xl bg-primary text-white text-xs font-bold hover:opacity-95 disabled:opacity-50 transition-all cursor-pointer shadow-sm"
            >
              <Save class="w-4 h-4" />
              {{ isSavingConfig ? 'Saving...' : 'Save Integrations' }}
            </button>
          </div>
        </div>
      </template>
    </div>

    <!-- ===================================================== -->
    <!-- TAB 2: LIVE AI SYSTEM PROMPTS EDITOR                  -->
    <!-- ===================================================== -->
    <div v-else class="space-y-5">
      <!-- Important Variable Safety Warning Banner -->
      <div class="rounded-2xl border border-amber-500/35 bg-amber-500/10 p-4 flex items-start gap-3 text-amber-800 dark:text-amber-200">
        <AlertTriangle class="w-5 h-5 shrink-0 mt-0.5 text-amber-500" />
        <div class="text-xs leading-relaxed space-y-1">
          <div class="font-bold text-sm">
            Important: Do NOT remove or rename variables inside <code class="px-1.5 py-0.5 rounded bg-amber-500/20 font-mono">{curly_braces}</code>
          </div>
          <p>
            Variables like <code class="px-1 py-0.5 rounded bg-amber-500/20 font-mono">{count}</code>,
            <code class="px-1 py-0.5 rounded bg-amber-500/20 font-mono">{level}</code>,
            <code class="px-1 py-0.5 rounded bg-amber-500/20 font-mono">{name}</code>, or
            <code class="px-1 py-0.5 rounded bg-amber-500/20 font-mono">{memory_section}</code> are filled dynamically by the system at runtime.
            You can freely rewrite instructions, tone, and examples around them, and saving updates the live <code class="font-mono">.md</code> prompt file directly on the server.
          </p>
        </div>
      </div>

      <div v-if="isLoadingPrompts" class="py-12 flex justify-center">
        <div class="w-7 h-7 rounded-full border-2 border-primary/20 border-t-primary animate-spin" />
      </div>

      <div v-else class="grid grid-cols-1 lg:grid-cols-12 gap-5">
        <!-- Left Sidebar: Prompt Files List -->
        <div class="lg:col-span-4 bg-surface border border-border rounded-2xl p-4 space-y-3 flex flex-col max-h-[760px]">
          <div class="relative">
            <Search class="w-4 h-4 text-text-subtle absolute left-3 top-1/2 -translate-y-1/2" />
            <input
              v-model="promptSearch"
              type="text"
              placeholder="Search prompts..."
              class="w-full pl-9 pr-3 py-2 rounded-xl bg-bg-secondary/60 border border-border text-xs text-text focus:outline-none focus:border-primary"
            />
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
                  ? 'bg-primary/10 border-primary/40 text-text shadow-xs'
                  : 'bg-bg-secondary/30 border-transparent hover:border-border text-text-muted hover:text-text'
              "
            >
              <div class="flex items-center justify-between gap-2">
                <span class="text-xs font-bold truncate">{{ p.title }}</span>
                <span
                  v-if="p.is_customized"
                  class="px-1.5 py-0.5 rounded bg-amber-500/15 text-amber-600 dark:text-amber-400 text-[0.6rem] font-bold shrink-0"
                >
                  Edited
                </span>
              </div>
              <div class="flex items-center justify-between gap-2 mt-1">
                <span class="text-[0.65rem] font-mono text-text-subtle truncate">{{ p.filename }}</span>
                <span class="text-[0.62rem] text-text-subtle shrink-0">
                  {{ p.required_variables.length }} var{{ p.required_variables.length === 1 ? '' : 's' }}
                </span>
              </div>
            </button>
          </div>
        </div>

        <!-- Right Panel: Prompt Editor -->
        <div
          v-if="selectedPrompt"
          class="lg:col-span-8 bg-surface border border-border rounded-2xl p-5 space-y-4 flex flex-col"
        >
          <div class="flex flex-col sm:flex-row sm:items-start justify-between gap-3 border-b border-border pb-4">
            <div class="space-y-1 min-w-0">
              <div class="flex items-center gap-2 flex-wrap">
                <h3 class="text-base font-bold text-text">{{ selectedPrompt.title }}</h3>
                <span class="text-[0.65rem] font-bold px-2 py-0.5 rounded-full bg-primary/10 text-primary">
                  {{ selectedPrompt.category }}
                </span>
                <span
                  v-if="selectedPrompt.is_customized"
                  class="text-[0.65rem] font-bold px-2 py-0.5 rounded-full bg-amber-500/15 text-amber-600 dark:text-amber-400"
                >
                  Customized
                </span>
              </div>
              <p class="text-xs text-text-muted">{{ selectedPrompt.description }}</p>
              <p class="text-[0.68rem] font-mono text-text-subtle truncate">
                File: {{ selectedPrompt.filename }}
              </p>
            </div>

            <div class="flex items-center gap-2 shrink-0">
              <button
                type="button"
                @click="handleResetPrompt"
                :disabled="isResettingPrompt || (!selectedPrompt.is_customized && !hasUnsavedPromptChanges)"
                class="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl border border-border bg-bg-secondary text-xs font-bold text-text-muted hover:text-text disabled:opacity-40 transition-colors cursor-pointer"
              >
                <RotateCcw class="w-3.5 h-3.5" />
                {{ isResettingPrompt ? 'Resetting...' : 'Reset Default' }}
              </button>
              <button
                type="button"
                @click="handleSavePrompt"
                :disabled="isSavingPrompt || missingRequiredVariables.length > 0"
                class="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-primary text-white text-xs font-bold hover:opacity-95 disabled:opacity-45 transition-all cursor-pointer shadow-sm"
              >
                <Save class="w-3.5 h-3.5" />
                {{ isSavingPrompt ? 'Saving...' : 'Save Prompt' }}
              </button>
            </div>
          </div>

          <!-- Protected Variables Pills -->
          <div class="rounded-xl bg-bg-secondary/50 border border-border p-3 space-y-2">
            <div class="flex items-center justify-between gap-2">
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
                class="text-[0.68rem] font-bold text-red-500 flex items-center gap-1"
              >
                <AlertTriangle class="w-3.5 h-3.5" /> Missing {{ missingRequiredVariables.length }} variable(s)
              </span>
            </div>

            <div v-if="selectedPrompt.required_variables.length === 0" class="text-xs text-text-subtle">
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
                    ? 'bg-red-500/15 border-red-500/40 text-red-600 dark:text-red-400 animate-pulse'
                    : 'bg-emerald-500/10 border-emerald-500/30 text-emerald-700 dark:text-emerald-300 hover:bg-emerald-500/20'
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
            class="rounded-xl border border-red-500/35 bg-red-500/10 px-3.5 py-2.5 text-xs text-red-600 dark:text-red-400 font-semibold"
          >
            Saving is blocked because these required variables were removed or modified:
            <span class="font-mono">{{ missingRequiredVariables.map((v) => '{' + v + '}').join(', ') }}</span>.
            Click a red variable pill above to re-insert it.
          </div>

          <!-- Markdown Prompt Editor -->
          <textarea
            ref="editorTextareaRef"
            v-model="editorContent"
            rows="20"
            spellcheck="false"
            class="w-full flex-1 min-h-[420px] p-4 rounded-xl bg-bg-secondary/60 border border-border font-mono text-xs leading-relaxed text-text focus:outline-none focus:border-primary custom-scrollbar resize-y"
          />
        </div>
      </div>
    </div>
  </div>
</template>
