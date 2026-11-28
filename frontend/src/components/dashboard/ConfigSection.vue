<script setup lang="ts">
import { ref, computed, onMounted, onUnmounted, nextTick } from 'vue';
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
  Terminal,
  ArrowLeft,
  ChevronRight,
  ChevronDown,
  ChevronUp,
  Video,
  Upload,
  Link2,
  CheckSquare,
  Square,
  FolderTree,
  Plug,
  Wand2,
  Copy,
  Puzzle,
} from 'lucide-vue-next';
import { API_BASE, apiGet, apiPut, apiPost, apiDelete } from '@/api/client';
import { ENDPOINTS } from '@/api/endpoints';
import { useAuth } from '@/composables/useAuth';
import { useToast } from '@/composables/useToast';
import { useSetupVideoUpload } from '@/composables/useSetupVideoUpload';
import { peekActivityCache, setActivityCache, TTL_1_DAY_MS } from '@/utils/activityCache';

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
  parent_id?: string;
  parent_title?: string;
  is_subpage?: boolean;
  root_ancestor_id?: string;
  root_ancestor_title?: string;
  subpage_count?: number;
  subpages_preview?: string[];
  suggested_category?: string;
  last_edited_time?: string;
}

interface SetupTutorialVideo {
  title: string;
  description: string;
  video_url: string;
  embed_url: string;
  player_type: 'video' | 'iframe';
  provider: string;
  source_type?: string;
  enabled?: boolean;
  updated_at?: string | null;
  updated_by?: string;
}

type TargetAgentId = 'hermes' | 'instinct' | 'teacher_tati';

interface HermesMcpServerItem {
  id: string;
  name: string;
  transport: 'http' | 'sse' | 'stdio';
  url: string;
  command: string;
  args: string[];
  args_text?: string;
  headers?: Record<string, string>;
  headers_json?: string;
  env?: Record<string, string>;
  env_json?: string;
  target_agents: TargetAgentId[];
  notes: string;
  enabled: boolean;
}

interface HermesCustomSkillItem {
  id: string;
  name: string;
  description: string;
  content: string;
  target_agents: TargetAgentId[];
  enabled: boolean;
}

interface HermesPluginItem {
  id: string;
  name: string;
  plugin_type: 'http_tool' | 'webhook' | 'prompt_extension' | 'hermes_package';
  description: string;
  endpoint_url: string;
  method: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE';
  headers?: Record<string, string>;
  headers_json?: string;
  package_ref: string;
  instructions: string;
  target_agents: TargetAgentId[];
  enabled: boolean;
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

interface HermesSlashCommand {
  command: string;
  usage: string;
  description: string;
  category?: string;
}

interface HermesSessionItem {
  id: string;
  title?: string;
  preview?: string;
  source?: string;
  platform?: string;
  model?: string;
  message_count?: number;
  started_at?: number | string | null;
  last_active?: number | string | null;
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
const { user: authUser } = useAuth();
const activeTab = ref<'setup' | 'hermes' | 'prompts'>('setup');

// Synchronously infer account scope from authenticated user so we NEVER flash
// "Teacher Tatiana Workspace @account" before the API/cache finishes loading.
function buildInitialAccountScope() {
  const u = authUser.value;
  const role = String(u?.role || '').toLowerCase();
  const uname = String(u?.username || '');
  const isProg = role === 'programador' || role === 'admin' || role === 'superuser';
  return {
    scope: isProg ? 'programmer_sandbox' : 'teacher_workspace',
    label: isProg ? 'Programmer Sandbox (Isolated)' : 'Teacher Tatiana Workspace',
    username: uname,
    name: String(u?.name || uname || ''),
    role,
  };
}

const initialScope = buildInitialAccountScope();

function getStaffCacheUser(): string {
  return String(authUser.value?.username || accountScope.value.username || 'staff').toLowerCase();
}

function getIntegrationsCacheKey(): string {
  return `config:integrations:${getStaffCacheUser()}`;
}

function getHermesStatusCacheKey(): string {
  return `config:hermes_status:${getStaffCacheUser()}`;
}

const CACHE_PROMPTS_KEY = 'config:prompts';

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
}>(initialScope);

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
const isLoadingNotionPages = ref(false);
const notionPagesLoadedOnce = ref(false);
const showSubpagesInPicker = ref(false);
const showManualNotionEditor = ref(false);

// Shared Setup Tutorial Video (Programmer manages -> Teacher Tatiana watches at top of Config)
const setupVideo = ref<SetupTutorialVideo | null>(null);
const isSetupVideoExpanded = ref(
  typeof window !== 'undefined' ? window.localStorage.getItem('tati_cfg_video_collapsed') !== '1' : true,
);
const showSetupVideoEditor = ref(false);
const setupVideoMode = ref<'upload' | 'link'>('upload');
const setupVideoTitleInput = ref('Tutorial: Como configurar Notion & Hermes Agent');
const setupVideoDescInput = ref(
  'Assista a este vídeo rápido para conectar sua chave do Notion, selecionar suas páginas e ativar o Hermes.',
);
const setupVideoUrlInput = ref('');
const setupVideoSelectedFile = ref<File | null>(null);
const isSavingSetupVideo = ref(false);
const {
  isUploading: isBackgroundVideoUploading,
  progress: backgroundVideoProgress,
  fileName: backgroundVideoFileName,
  stageLabel: backgroundVideoStageLabel,
  startVideoUpload,
  cancelVideoUpload,
} = useSetupVideoUpload();

function toggleSetupVideoExpanded() {
  isSetupVideoExpanded.value = !isSetupVideoExpanded.value;
  if (typeof window !== 'undefined') {
    window.localStorage.setItem('tati_cfg_video_collapsed', isSetupVideoExpanded.value ? '0' : '1');
  }
}

const resolvedSetupVideoSrc = computed(() => {
  const raw = setupVideo.value?.embed_url || setupVideo.value?.video_url || '';
  if (!raw) return '';
  if (/^https?:\/\//i.test(raw)) return raw;
  const base = API_BASE.replace(/\/$/, '');
  return `${base}${raw.startsWith('/') ? raw : `/${raw}`}`;
});

function openSetupVideoEditor() {
  if (setupVideo.value) {
    setupVideoTitleInput.value = setupVideo.value.title || 'Tutorial: Como configurar Notion & Hermes Agent';
    setupVideoDescInput.value = setupVideo.value.description || '';
    setupVideoUrlInput.value = setupVideo.value.source_type === 'link' ? setupVideo.value.video_url || '' : '';
    setupVideoMode.value = setupVideo.value.source_type === 'link' ? 'link' : 'upload';
  } else {
    setupVideoTitleInput.value = 'Tutorial: Como configurar Notion & Hermes Agent';
    setupVideoDescInput.value =
      'Assista a este vídeo rápido para conectar sua chave do Notion, selecionar suas páginas e ativar o Hermes.';
    setupVideoUrlInput.value = '';
    setupVideoMode.value = 'upload';
  }
  setupVideoSelectedFile.value = null;
  showSetupVideoEditor.value = true;
}

function handleSetupVideoFileChange(event: Event) {
  const input = event.target as HTMLInputElement;
  const file = input?.files?.[0] || null;
  setupVideoSelectedFile.value = file;
}

async function handleSaveSetupVideo() {
  if (isSavingSetupVideo.value || isBackgroundVideoUploading.value) return;
  if (setupVideoMode.value === 'upload') {
    if (!setupVideoSelectedFile.value) {
      toast.error('Selecione um arquivo de vídeo (.mp4, .webm ou .mov) primeiro.');
      return;
    }
    const fileToUpload = setupVideoSelectedFile.value;
    const titleVal = setupVideoTitleInput.value.trim();
    const descVal = setupVideoDescInput.value.trim();
    setupVideoSelectedFile.value = null;
    showSetupVideoEditor.value = false;
    toast.info('Envio iniciado em segundo plano — você pode navegar ou sair desta tela normalmente!');
    // Runs in singleton composable so navigating away or leaving Config never interrupts upload!
    startVideoUpload({
      file: fileToUpload,
      title: titleVal,
      description: descVal,
    }).then((saved) => {
      if (saved) {
        setupVideo.value = saved;
        isSetupVideoExpanded.value = true;
      }
    });
    return;
  }

  isSavingSetupVideo.value = true;
  try {
    const cleanUrl = setupVideoUrlInput.value.trim();
    if (!cleanUrl) {
      toast.error('Cole o link do vídeo (YouTube, Loom, Vimeo, Google Drive ou MP4).');
      return;
    }
    const res = await apiPut<any>(ENDPOINTS.DASHBOARD_CONFIG_SETUP_VIDEO, {
      title: setupVideoTitleInput.value.trim(),
      description: setupVideoDescInput.value.trim(),
      video_url: cleanUrl,
      enabled: true,
    });
    if (res?.setup_video) {
      setupVideo.value = res.setup_video;
      isSetupVideoExpanded.value = true;
      showSetupVideoEditor.value = false;
      toast.success('Vídeo tutorial salvo! A Professora Tatiana já pode assistir no topo das Configurações.');
    }
  } catch (err: any) {
    toast.error(err?.message || 'Erro ao salvar vídeo tutorial.');
  } finally {
    isSavingSetupVideo.value = false;
  }
}

async function handleDeleteSetupVideo() {
  if (isSavingSetupVideo.value) return;
  if (
    typeof window !== 'undefined' &&
    !window.confirm('Remover o vídeo tutorial do topo das Configurações?')
  ) {
    return;
  }
  isSavingSetupVideo.value = true;
  try {
    await apiDelete<any>(ENDPOINTS.DASHBOARD_CONFIG_SETUP_VIDEO);
    setupVideo.value = null;
    showSetupVideoEditor.value = false;
    toast.success('Vídeo tutorial removido.');
  } catch (err: any) {
    toast.error(err?.message || 'Erro ao remover vídeo tutorial.');
  } finally {
    isSavingSetupVideo.value = false;
  }
}

// Hermes AI & Channel state
const providersCatalog = ref<HermesProviderDef[]>([]);
const hermesEnabled = ref(true);
const hermesProfileName = ref(
  initialScope.scope === 'programmer_sandbox' ? 'programador' : 'tatiana',
);
const hermesProvider = ref('openrouter');
const hermesModel = ref('google/gemini-2.5-flash');
const useCustomModelInput = ref(false);
const hermesCustomBaseUrl = ref('');
const hermesAiKeyInput = ref('');
const showHermesAiKey = ref(false);
const hermesAiKeyConfigured = ref(false);
const hermesAiKeyMasked = ref('');
const hermesChannel = ref<'dashboard' | 'telegram' | 'both'>('dashboard');
const hermesContextMode = ref<'large' | 'compact'>('large');
const hermesMaxContextTurns = ref<number>(20);
const hermesEnableTatiMcp = ref(true);
const hermesSyncNotion = ref(true);
const hermesPersona = ref('');
const hermesLastSyncedAt = ref<string | null>(null);

// MCP Servers, Custom Skills, Plugins & External Agent (Instinct)
const hermesMcpServers = ref<HermesMcpServerItem[]>([]);
const hermesCustomSkills = ref<HermesCustomSkillItem[]>([]);
const hermesPlugins = ref<HermesPluginItem[]>([]);
const hermesMcpInfo = ref<any>(null);

const TARGET_AGENT_OPTIONS: Array<{ id: TargetAgentId; label: string }> = [
  { id: 'hermes', label: 'Hermes' },
  { id: 'instinct', label: 'Instinct' },
  { id: 'teacher_tati', label: 'Teacher Tati AI' },
];

const PLUGIN_TYPE_OPTIONS = [
  { value: 'http_tool', label: 'HTTP API Tool (Callable REST)' },
  { value: 'webhook', label: 'Webhook Automation' },
  { value: 'prompt_extension', label: 'Prompt / Behavior Plugin' },
  { value: 'hermes_package', label: 'Hermes Native Package' },
];

function toggleTargetAgent(item: { target_agents: TargetAgentId[] }, agentId: TargetAgentId) {
  const cur: TargetAgentId[] = Array.isArray(item.target_agents) ? [...item.target_agents] : ['hermes'];
  const idx = cur.indexOf(agentId);
  if (idx >= 0) {
    if (cur.length === 1) return; // keep at least 1 agent selected
    cur.splice(idx, 1);
  } else {
    cur.push(agentId);
  }
  item.target_agents = cur;
}

function safeParseJsonObj(raw?: string): Record<string, string> {
  if (!raw || !raw.trim()) return {};
  try {
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === 'object' && !Array.isArray(parsed) ? parsed : {};
  } catch {
    return {};
  }
}

const instinctEnabled = ref(false);
const instinctName = ref('Instinct');
const instinctApiUrl = ref('');
const instinctProtocol = ref<'auto' | 'open_instinct' | 'openai_compatible' | 'mcp_http' | 'webhook'>('auto');
const instinctModel = ref('');
const instinctApiKeyInput = ref('');
const showInstinctApiKey = ref(false);
const instinctApiKeyConfigured = ref(false);
const instinctApiKeyMasked = ref('');
const isTestingInstinct = ref(false);

const INSTINCT_PROTOCOL_OPTIONS = [
  { value: 'auto', label: 'Auto (Open-Instinct /chat or OpenAI)' },
  { value: 'open_instinct', label: 'Open-Instinct (/chat)' },
  { value: 'mcp_http', label: 'MCP HTTP (JSON-RPC /mcp)' },
  { value: 'openai_compatible', label: 'OpenAI-Compatible (/v1/chat/completions)' },
  { value: 'webhook', label: 'Direct Webhook POST' },
];

function addMcpServer(preset?: 'github' | 'playwright' | 'fetch') {
  const base: HermesMcpServerItem = {
    id: `mcp_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 5)}`,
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
    target_agents: ['hermes', 'instinct'],
    notes: '',
    enabled: true,
  };
  if (preset === 'github') {
    base.name = 'github';
    base.transport = 'stdio';
    base.command = 'npx';
    base.args_text = '-y @modelcontextprotocol/server-github';
    base.env_json = '{"GITHUB_PERSONAL_ACCESS_TOKEN": ""}';
  } else if (preset === 'playwright') {
    base.name = 'playwright';
    base.transport = 'stdio';
    base.command = 'npx';
    base.args_text = '-y @playwright/mcp@latest';
  } else if (preset === 'fetch') {
    base.name = 'fetch';
    base.transport = 'stdio';
    base.command = 'uvx';
    base.args_text = 'mcp-server-fetch';
  }
  hermesMcpServers.value.push(base);
}

function removeMcpServer(id: string) {
  hermesMcpServers.value = hermesMcpServers.value.filter((s) => s.id !== id);
}

function addCustomSkill() {
  hermesCustomSkills.value.push({
    id: `sk_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 5)}`,
    name: '',
    description: '',
    content: '',
    target_agents: ['hermes'],
    enabled: true,
  });
}

function removeCustomSkill(id: string) {
  hermesCustomSkills.value = hermesCustomSkills.value.filter((s) => s.id !== id);
}

function addPlugin() {
  hermesPlugins.value.push({
    id: `plg_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 5)}`,
    name: '',
    plugin_type: 'http_tool',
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

function removePlugin(id: string) {
  hermesPlugins.value = hermesPlugins.value.filter((p) => p.id !== id);
}

async function loadHermesMcpInfo() {
  try {
    const res = await apiGet<any>(ENDPOINTS.DASHBOARD_CONFIG_HERMES_MCP_INFO);
    if (res?.ok) {
      hermesMcpInfo.value = res;
    }
  } catch {
    // non-blocking
  }
}

async function copyTatiMcpSnippet() {
  const snippet = hermesMcpInfo.value?.client_config_example
    ? JSON.stringify(hermesMcpInfo.value.client_config_example, null, 2)
    : JSON.stringify(
        {
          mcpServers: {
            'tati-ai': {
              url: `${API_BASE.replace(/\/$/, '')}/dashboard/config/hermes/mcp`,
              headers: {
                Authorization: 'Bearer <HERMES_API_KEY>',
                'X-Hermes-Profile': hermesProfileName.value || 'tatiana',
              },
            },
          },
        },
        null,
        2,
      );
  try {
    await navigator.clipboard.writeText(snippet);
    toast.success('JSON de configuração MCP copiado! Cole no Instinct / Open-Instinct, Hermes, Claude ou Cursor.');
  } catch {
    toast.info('Não foi possível copiar automaticamente.');
  }
}

async function handleTestInstinct() {
  isTestingInstinct.value = true;
  try {
    const res = await apiPost<any>(ENDPOINTS.DASHBOARD_CONFIG_HERMES_INSTINCT_TEST, {
      api_url: instinctApiUrl.value.trim() || null,
      api_key: instinctApiKeyInput.value.trim() || null,
      protocol: instinctProtocol.value,
    });
    if (res?.ok) {
      toast.success(res.detail || `Conectado ao agente ${instinctName.value || 'Instinct'}!`);
    } else {
      toast.error(res?.error || 'Não foi possível conectar ao agente Instinct.');
    }
  } catch (err: any) {
    toast.error(err?.message || 'Erro ao testar conexão com Instinct.');
  } finally {
    isTestingInstinct.value = false;
  }
}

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

function normalizeNotionId(raw?: string): string {
  return String(raw || '').replace(/[^0-9a-fA-F]/g, '').toLowerCase();
}

const selectedNotionIdSet = computed<Set<string>>(() => {
  const s = new Set<string>();
  for (const p of notionPages.value) {
    if (p.enabled !== false && p.page_id) {
      const n = normalizeNotionId(p.page_id);
      if (n) s.add(n);
    }
  }
  return s;
});

function isNotionItemSelected(item: DiscoveredNotionItem): boolean {
  return selectedNotionIdSet.value.has(normalizeNotionId(item.page_id));
}

function isNotionItemAutoIncluded(item: DiscoveredNotionItem): boolean {
  if (!item.is_subpage || isNotionItemSelected(item)) return false;
  const rootNorm = normalizeNotionId(item.root_ancestor_id || item.parent_id || '');
  const parentNorm = normalizeNotionId(item.parent_id || '');
  return (Boolean(rootNorm) && selectedNotionIdSet.value.has(rootNorm)) ||
    (Boolean(parentNorm) && selectedNotionIdSet.value.has(parentNorm));
}

const rootNotionCount = computed(
  () => discoveredNotionPages.value.filter((it) => !it.is_subpage).length,
);

const nestedSubpageTotalCount = computed(
  () => discoveredNotionPages.value.filter((it) => Boolean(it.is_subpage)).length,
);

const autoIncludedSubpagesCount = computed(
  () => discoveredNotionPages.value.filter((it) => isNotionItemAutoIncluded(it)).length,
);

const filteredDiscoveredPages = computed(() => {
  const q = discoveredSearch.value.trim().toLowerCase();
  const baseList =
    q || showSubpagesInPicker.value
      ? discoveredNotionPages.value
      : discoveredNotionPages.value.filter((it) => !it.is_subpage || isNotionItemSelected(it));

  if (!q) return baseList;
  return baseList.filter(
    (item) =>
      (item.title || '').toLowerCase().includes(q) ||
      (item.parent_title || '').toLowerCase().includes(q) ||
      (item.page_id || '').toLowerCase().includes(q) ||
      (item.subpages_preview || []).some((sp) => sp.toLowerCase().includes(q)) ||
      (item.is_wiki && q.includes('wiki')),
  );
});

function toggleNotionPageSelection(item: DiscoveredNotionItem) {
  const norm = normalizeNotionId(item.page_id);
  if (!norm) return;
  const existingIdx = notionPages.value.findIndex(
    (p) => normalizeNotionId(p.page_id) === norm,
  );
  if (existingIdx >= 0) {
    notionPages.value = notionPages.value.filter((_, i) => i !== existingIdx);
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
}

function selectAllRootNotionPages() {
  const roots = discoveredNotionPages.value.filter((it) => !it.is_subpage);
  for (const item of roots) {
    if (!isNotionItemSelected(item)) {
      toggleNotionPageSelection(item);
    }
  }
  toast.success(`Selected all ${roots.length} main page(s) — click Save to apply.`);
}

function clearAllSelectedNotionPages() {
  notionPages.value = [];
}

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
      notionPagesLoadedOnce.value = true;
      if (res.workspace_name && !notionWorkspaceName.value) {
        notionWorkspaceName.value = res.workspace_name;
      }
    }
  } catch {
    // Non-blocking background discovery; user can retry via "Refresh Pages"
  } finally {
    isLoadingNotionPages.value = false;
  }
}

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
  hermesContextMode.value = String(h.context_mode || 'large').toLowerCase() === 'compact' ? 'compact' : 'large';
  hermesMaxContextTurns.value = Number(h.max_context_turns || 20);
  hermesEnableTatiMcp.value = Boolean(h.enable_tati_mcp ?? true);
  hermesSyncNotion.value = Boolean(h.sync_notion_to_hermes ?? true);
  hermesPersona.value = h.persona_instructions || '';
  hermesLastSyncedAt.value = h.last_synced_at || null;
  hermesMcpServers.value = Array.isArray(h.mcp_servers)
    ? h.mcp_servers.map((m: any) => ({
        ...m,
        args: Array.isArray(m.args) ? m.args : [],
        args_text: Array.isArray(m.args) ? m.args.join(' ') : '',
        headers: m.headers || {},
        headers_json: m.headers && Object.keys(m.headers).length ? JSON.stringify(m.headers) : '',
        env: m.env || {},
        env_json: m.env && Object.keys(m.env).length ? JSON.stringify(m.env) : '',
        target_agents: Array.isArray(m.target_agents) && m.target_agents.length ? m.target_agents : ['hermes', 'instinct'],
      }))
    : [];
  hermesCustomSkills.value = Array.isArray(h.custom_skills)
    ? h.custom_skills.map((s: any) => ({
        ...s,
        target_agents: Array.isArray(s.target_agents) && s.target_agents.length ? s.target_agents : ['hermes'],
      }))
    : [];
  hermesPlugins.value = Array.isArray(h.plugins)
    ? h.plugins.map((p: any) => ({
        ...p,
        headers: p.headers || {},
        headers_json: p.headers && Object.keys(p.headers).length ? JSON.stringify(p.headers) : '',
        target_agents: Array.isArray(p.target_agents) && p.target_agents.length ? p.target_agents : ['hermes'],
      }))
    : [];
  const inst = h.instinct || {};
  instinctEnabled.value = Boolean(inst.enabled);
  instinctName.value = inst.name || 'Instinct';
  instinctApiUrl.value = inst.api_url || '';
  instinctProtocol.value = inst.protocol || 'auto';
  instinctModel.value = inst.model || '';
  instinctApiKeyConfigured.value = Boolean(inst.api_key_configured);
  instinctApiKeyMasked.value = inst.api_key_masked || '';
  instinctApiKeyInput.value = '';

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
    defaultDashboardChatHistory.value = data.hermes_chat_history;
    if (!activeHermesSessionId.value) {
      hermesChatHistory.value = data.hermes_chat_history;
    }
  }
  if ('hermes_active_session_id' in data) {
    defaultHermesSessionId.value = data.hermes_active_session_id || null;
  }
  if ('setup_video' in data) {
    setupVideo.value = data.setup_video || null;
  }

  secretsToClear.value = new Set();

  if (notionApiKeyConfigured.value && !notionPagesLoadedOnce.value) {
    loadNotionAccessiblePages(false);
  }
}

async function loadIntegrations(silent = false) {
  const cacheKey = getIntegrationsCacheKey();
  if (!silent) {
    const cached = peekActivityCache<any>(cacheKey);
    if (cached) {
      hydrateConfig(cached);
      isLoadingConfig.value = false;
    } else {
      isLoadingConfig.value = true;
    }
  }
  try {
    const res = await apiGet<any>(ENDPOINTS.DASHBOARD_CONFIG_INTEGRATIONS);
    setActivityCache(cacheKey, res, TTL_1_DAY_MS);
    hydrateConfig(res);
  } catch (err: any) {
    if (!silent && !peekActivityCache<any>(cacheKey)) {
      toast.error(err?.message || 'Failed to load configuration.');
    }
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

function markClearSecret(key: 'notion_api_key' | 'hermes_ai_api_key' | 'telegram_bot_token' | 'instinct_api_key') {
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
  } else if (key === 'instinct_api_key') {
    instinctApiKeyInput.value = '';
    instinctApiKeyConfigured.value = false;
    instinctApiKeyMasked.value = '';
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
    if (instinctApiKeyInput.value.trim()) {
      secretsPayload.instinct_api_key = instinctApiKeyInput.value.trim();
    }

    const normalizedMcps = hermesMcpServers.value.map((m) => ({
      id: m.id,
      name: m.name,
      transport: m.transport,
      url: m.url,
      command: m.command,
      args: (m.args_text || '')
        .split(/\s+/)
        .map((s) => s.trim())
        .filter(Boolean),
      headers: safeParseJsonObj(m.headers_json),
      env: safeParseJsonObj(m.env_json),
      target_agents: m.target_agents?.length ? m.target_agents : ['hermes', 'instinct'],
      notes: m.notes,
      enabled: m.enabled,
    }));

    const normalizedPlugins = hermesPlugins.value.map((p) => ({
      id: p.id,
      name: p.name,
      plugin_type: p.plugin_type,
      description: p.description,
      endpoint_url: p.endpoint_url,
      method: p.method,
      headers: safeParseJsonObj(p.headers_json),
      package_ref: p.package_ref,
      instructions: p.instructions,
      target_agents: p.target_agents?.length ? p.target_agents : ['hermes'],
      enabled: p.enabled,
    }));

    const hadNewNotionKey = Boolean(notionApiKeyInput.value.trim());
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
        context_mode: hermesContextMode.value,
        max_context_turns: hermesMaxContextTurns.value,
        enable_tati_mcp: hermesEnableTatiMcp.value,
        sync_notion_to_hermes: hermesSyncNotion.value,
        persona_instructions: hermesPersona.value,
        mcp_servers: normalizedMcps,
        custom_skills: hermesCustomSkills.value,
        plugins: normalizedPlugins,
        instinct: {
          enabled: instinctEnabled.value,
          name: instinctName.value || 'Instinct',
          api_url: instinctApiUrl.value,
          protocol: instinctProtocol.value,
          model: instinctModel.value,
        },
        telegram: {
          chat_id: telegramChatId.value,
          allowed_users: telegramAllowedUsers.value,
        },
      },
      secrets: secretsPayload,
      clear_secrets: Array.from(secretsToClear.value),
    });
    hydrateConfig(res);
    setActivityCache(getIntegrationsCacheKey(), res, TTL_1_DAY_MS);
    if (hadNewNotionKey && notionApiKeyConfigured.value) {
      loadNotionAccessiblePages(true);
    }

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
      notionPagesLoadedOnce.value = true;
      toast.success(
        `Connected to Notion (${res.workspace_name})! Found ${discoveredNotionPages.value.length} shared page(s)/database(s). Choose the ones you want below.`,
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
const defaultDashboardChatHistory = ref<HermesChatTurn[]>([]);
const hermesChatInput = ref('');
const isSendingHermesChat = ref(false);
const hermesChatBoxRef = ref<HTMLDivElement | null>(null);
const hermesInputRef = ref<HTMLTextAreaElement | null>(null);

// Clickable Recent Hermes Sessions state
const activeHermesSessionId = ref<string | null>(null);
const defaultHermesSessionId = ref<string | null>(null);
const activeHermesSessionTitle = ref<string>('');
const activeHermesSessionSource = ref<string>('');
const isLoadingSessionMessages = ref(false);
const deletingSessionId = ref<string | null>(null);

// Telegram-style Slash Command Palette (for both Teacher Tatiana & Programmer)
const DEFAULT_HERMES_SLASH_COMMANDS: HermesSlashCommand[] = [
  { command: '/help', usage: '/help', description: 'Show all available Hermes commands and Tati_AI tools.', category: 'general' },
  { command: '/new', usage: '/new [optional title]', description: 'Start a brand-new clean Hermes session.', category: 'session' },
  { command: '/sessions', usage: '/sessions', description: 'List recent Hermes sessions.', category: 'session' },
  { command: '/status', usage: '/status', description: 'Check live Hermes Gateway status, model, Notion & cron jobs.', category: 'system' },
  { command: '/model', usage: '/model [provider/model-name]', description: 'View available models or switch your active Hermes AI model.', category: 'system' },
  { command: '/notion', usage: '/notion [search term]', description: 'List or search pages and Wikis in your Notion workspace.', category: 'tati' },
  { command: '/catalog', usage: '/catalog [A1|A2|B1|B2|C1|C2|ALL]', description: 'Inspect real Tati_AI materials (flashcards, simulations, activities).', category: 'tati' },
  { command: '/activities', usage: '/activities [level] [category] [topic]', description: 'List and filter ALL activities by level, category and topic.', category: 'tati' },
  { command: '/topics', usage: '/topics [level] [category] [keyword]', description: 'Group and filter activity topics by CEFR level (A1..C2).', category: 'tati' },
  { command: '/students', usage: '/students [level or name]', description: 'List active Tati_AI students with CEFR level, streak and XP.', category: 'tati' },
  { command: '/analyze', usage: '/analyze <student>', description: 'Run a 360-degree performance analysis for a student.', category: 'tati' },
  { command: '/overview', usage: '/overview', description: 'Show platform-wide analytics, difficulties and inactive students.', category: 'tati' },
  { command: '/mcps', usage: '/mcps', description: 'List MCP servers, Tati_AI MCP endpoint & Instinct link.', category: 'system' },
  { command: '/instinct', usage: '/instinct <task>', description: 'Delegate a task directly to your connected Instinct agent.', category: 'system' },
  { command: '/jobs', usage: '/jobs', description: 'List scheduled recurring Hermes tasks (cron jobs).', category: 'system' },
  { command: '/skills', usage: '/skills', description: 'List built-in, custom, and remote Hermes Agent skills.', category: 'system' },
  { command: '/plugins', usage: '/plugins', description: 'List configured agent plugins (HTTP APIs, webhooks, prompt extensions, packages).', category: 'system' },
  { command: '/sync', usage: '/sync', description: 'Sync your Notion, AI model, MCPs, skills and Telegram settings to Hermes.', category: 'system' },
  { command: '/compress', usage: '/compress', description: 'Compact the current conversation context.', category: 'session' },
  { command: '/review', usage: '/review [now]', description: 'View autonomous CEFR quality reviews or run one now (preserves manual edits).', category: 'tati' },
  { command: '/clear', usage: '/clear', description: 'Clear the current Dashboard chat view.', category: 'session' },
];

const SLASH_ARG_COMMANDS = new Set(['/model', '/notion', '/catalog', '/activities', '/topics', '/students', '/analyze', '/instinct']);
const showSlashPalette = ref(false);
const slashSelectedIndex = ref(0);

const availableSlashCommands = computed<HermesSlashCommand[]>(() => {
  const remote = hermesStatus.value?.commands;
  if (Array.isArray(remote) && remote.length > 0) {
    return remote;
  }
  return DEFAULT_HERMES_SLASH_COMMANDS;
});

const slashQueryToken = computed(() => {
  const raw = hermesChatInput.value;
  if (!raw.startsWith('/')) return '';
  if (raw.includes(' ') || raw.includes('\n')) return '';
  return raw.toLowerCase();
});

const isSlashMenuOpen = computed(() => {
  if (showSlashPalette.value) return true;
  return Boolean(slashQueryToken.value);
});

const filteredSlashCommands = computed<HermesSlashCommand[]>(() => {
  const q = slashQueryToken.value;
  if (!q || q === '/') return availableSlashCommands.value;
  return availableSlashCommands.value.filter(
    (c) =>
      c.command.toLowerCase().includes(q) ||
      c.description.toLowerCase().includes(q.slice(1)),
  );
});

function toggleSlashPalette() {
  showSlashPalette.value = !showSlashPalette.value;
  slashSelectedIndex.value = 0;
  if (showSlashPalette.value) {
    nextTick(() => hermesInputRef.value?.focus());
  }
}

function handleSelectSlashCommand(cmd: HermesSlashCommand, forceInsertOnly = false) {
  showSlashPalette.value = false;
  slashSelectedIndex.value = 0;
  if (forceInsertOnly || SLASH_ARG_COMMANDS.has(cmd.command)) {
    hermesChatInput.value = `${cmd.command} `;
    nextTick(() => hermesInputRef.value?.focus());
    return;
  }
  hermesChatInput.value = '';
  handleSendHermesChat(cmd.command);
}

function formatSessionTimestamp(ts?: number | string | null): string {
  if (!ts) return '';
  try {
    const ms = typeof ts === 'number' ? (ts < 1e12 ? ts * 1000 : ts) : Date.parse(String(ts));
    if (!ms || Number.isNaN(ms)) return '';
    return new Date(ms).toLocaleString([], {
      month: 'short',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
    });
  } catch {
    return '';
  }
}

const HERMES_QUICK_PROMPTS = [
  'Liste todas as atividades e filtre os tópicos de gramática por nível (A1 a C1).',
  'Mostre o panorama geral da turma (/overview) e destaque alunos inativos.',
  'Analise o desempenho completo dos alunos mais ativos e sugira próximos passos.',
  'Create a 10-card English draft flashcard deck in Tati_AI with Colab images using my Notion.',
  'Create an English draft Learning Trail for level A2 using platform materials and Notion.',
];

let hermesStatusFetchSeq = 0;
const locallyDeletedSessionIds = new Set<string>();

function sanitizeSessionsList(raw: any): HermesSessionItem[] {
  if (!Array.isArray(raw)) return [];
  return raw.filter((s: HermesSessionItem) => Boolean(s?.id) && !locallyDeletedSessionIds.has(s.id));
}

async function loadHermesStatus(forceRefresh = false) {
  const cacheKey = getHermesStatusCacheKey();
  const reqSeq = ++hermesStatusFetchSeq;
  if (!forceRefresh && !hermesStatus.value) {
    const cached = peekActivityCache<any>(cacheKey);
    if (cached) {
      hermesStatus.value = {
        ...cached,
        sessions: sanitizeSessionsList(cached.sessions),
      };
    }
  }
  isLoadingHermesStatus.value = true;
  try {
    const url = forceRefresh
      ? `${ENDPOINTS.DASHBOARD_CONFIG_HERMES_STATUS}?refresh=true`
      : ENDPOINTS.DASHBOARD_CONFIG_HERMES_STATUS;
    const res = await apiGet<any>(url);
    // Discard stale responses if a newer refresh or delete happened while this request was in flight
    if (reqSeq !== hermesStatusFetchSeq) {
      return;
    }
    const cleaned = {
      ...res,
      sessions: sanitizeSessionsList(res?.sessions),
    };
    hermesStatus.value = cleaned;
    setActivityCache(cacheKey, cleaned, TTL_1_DAY_MS);
  } catch (err: any) {
    if (reqSeq === hermesStatusFetchSeq && !hermesStatus.value) {
      toast.error(err?.message || 'Failed to check Hermes status.');
    }
  } finally {
    if (reqSeq === hermesStatusFetchSeq) {
      isLoadingHermesStatus.value = false;
    }
  }
}

async function handleOpenHermesSession(sess: HermesSessionItem) {
  if (!sess?.id || isLoadingSessionMessages.value) return;
  isLoadingSessionMessages.value = true;
  try {
    const res = await apiGet<any>(ENDPOINTS.DASHBOARD_CONFIG_HERMES_SESSION_DETAIL(sess.id));
    if (res?.ok === false) {
      toast.error(res.error || 'Could not load Hermes session.');
      return;
    }
    activeHermesSessionId.value = res.session_id || sess.id;
    activeHermesSessionTitle.value = res?.session?.title || sess.title || sess.id;
    activeHermesSessionSource.value = res?.session?.source || sess.source || sess.platform || 'api_server';
    const loadedMsgs: HermesChatTurn[] = Array.isArray(res?.messages) ? res.messages : [];
    hermesChatHistory.value = loadedMsgs;
    await scrollChatToBottom();
  } catch (err: any) {
    toast.error(err?.message || 'Failed to open Hermes session.');
  } finally {
    isLoadingSessionMessages.value = false;
  }
}

function handleBackToDefaultChat() {
  activeHermesSessionId.value = null;
  activeHermesSessionTitle.value = '';
  activeHermesSessionSource.value = '';
  hermesChatHistory.value = [...defaultDashboardChatHistory.value];
  scrollChatToBottom();
}

async function handleNewHermesSession() {
  if (isSendingHermesChat.value || isLoadingSessionMessages.value) return;
  isLoadingSessionMessages.value = true;
  try {
    const res = await apiPost<any>(ENDPOINTS.DASHBOARD_CONFIG_HERMES_SESSIONS, {});
    const newId = res?.session_id || null;
    activeHermesSessionId.value = newId;
    defaultHermesSessionId.value = newId;
    activeHermesSessionTitle.value = res?.title || 'New Hermes Session';
    activeHermesSessionSource.value = 'dashboard';
    hermesChatHistory.value = [];
    toast.success('Started a fresh Hermes session!');
    loadHermesStatus(true);
    nextTick(() => hermesInputRef.value?.focus());
  } catch (err: any) {
    toast.error(err?.message || 'Failed to start new Hermes session.');
  } finally {
    isLoadingSessionMessages.value = false;
  }
}

async function handleDeleteHermesSession(sess: HermesSessionItem, ev: Event) {
  ev.stopPropagation();
  if (!sess?.id || deletingSessionId.value) return;
  if (
    typeof window !== 'undefined' &&
    !window.confirm(`Delete Hermes session "${sess.title || sess.id}"?`)
  ) {
    return;
  }
  deletingSessionId.value = sess.id;
  // Invalidate any in-flight status fetch so an older response can never restore the deleted session
  hermesStatusFetchSeq++;
  try {
    const res = await apiDelete<any>(ENDPOINTS.DASHBOARD_CONFIG_HERMES_SESSION_DETAIL(sess.id));
    if (res?.ok === false) {
      toast.error(res.error || 'Could not delete Hermes session.');
      return;
    }
    locallyDeletedSessionIds.add(sess.id);
    if (hermesStatus.value && Array.isArray(hermesStatus.value.sessions)) {
      hermesStatus.value = {
        ...hermesStatus.value,
        sessions: sanitizeSessionsList(hermesStatus.value.sessions),
      };
      setActivityCache(getHermesStatusCacheKey(), hermesStatus.value, TTL_1_DAY_MS);
    }
    if (activeHermesSessionId.value === sess.id) {
      handleBackToDefaultChat();
    }
    if (defaultHermesSessionId.value === sess.id) {
      defaultHermesSessionId.value = null;
    }
    toast.success('Hermes session deleted.');
  } catch (err: any) {
    toast.error(err?.message || 'Failed to delete session.');
  } finally {
    deletingSessionId.value = null;
  }
}

async function handleSyncHermes(fromSave = false) {
  isSyncingHermes.value = true;
  try {
    const res = await apiPost<any>(ENDPOINTS.DASHBOARD_CONFIG_HERMES_SYNC, {});
    if (res?.synced_at) hermesLastSyncedAt.value = res.synced_at;
    toast.success(res?.message || (fromSave ? 'Saved & synced to Hermes!' : 'Synced to Hermes!'));
    await loadHermesStatus(true);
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

  showSlashPalette.value = false;
  hermesChatInput.value = '';
  const pendingId = `pending_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`;
  const wasInRemoteSession = Boolean(activeHermesSessionId.value);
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
      {
        message: msg,
        session_id: activeHermesSessionId.value || null,
      },
      { timeoutMs: 160000 },
    );

    if (res?.model_updated) {
      hermesProvider.value = res.model_updated.provider || hermesProvider.value;
      hermesModel.value = res.model_updated.model || hermesModel.value;
      loadIntegrations(true);
    }

    if (res?.status_snapshot) {
      hermesStatus.value = res.status_snapshot;
      setActivityCache(getHermesStatusCacheKey(), res.status_snapshot, TTL_1_DAY_MS);
    } else if (Array.isArray(res?.sessions) && hermesStatus.value) {
      hermesStatus.value = { ...hermesStatus.value, sessions: res.sessions };
      setActivityCache(getHermesStatusCacheKey(), hermesStatus.value, TTL_1_DAY_MS);
    }

    if (res?.session_reset) {
      activeHermesSessionId.value = res.active_session_id || null;
      defaultHermesSessionId.value = res.active_session_id || null;
      activeHermesSessionTitle.value = res.active_session_id ? 'New Hermes Session' : '';
      activeHermesSessionSource.value = res.active_session_id ? 'dashboard' : '';
      defaultDashboardChatHistory.value = [];
      hermesChatHistory.value = [
        {
          id: `sys_${Date.now()}`,
          role: 'assistant',
          content: res.reply || 'Started a fresh Hermes session.',
          created_at: res.timestamp || new Date().toISOString(),
          status: 'ok',
        },
      ];
      loadHermesStatus(true);
    } else if (res?.session_cleared) {
      hermesChatHistory.value = [];
      if (!wasInRemoteSession) {
        defaultDashboardChatHistory.value = [];
      }
      toast.success('Chat history cleared.');
    } else if (!wasInRemoteSession && !res?.in_remote_session && Array.isArray(res?.history)) {
      hermesChatHistory.value = res.history;
      defaultDashboardChatHistory.value = res.history;
      if (res?.active_session_id) {
        defaultHermesSessionId.value = res.active_session_id;
      }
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

    if (!msg.startsWith('/')) {
      loadHermesStatus(true);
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
  if (activeHermesSessionId.value) {
    hermesChatHistory.value = [];
    toast.info('Cleared view (remote session stays saved in Recent Hermes Sessions).');
    return;
  }
  try {
    await apiDelete(ENDPOINTS.DASHBOARD_CONFIG_HERMES_CHAT);
    hermesChatHistory.value = [];
    defaultDashboardChatHistory.value = [];
    toast.success('Hermes dashboard chat cleared.');
  } catch (err: any) {
    toast.error(err?.message || 'Failed clearing chat.');
  }
}

function handleHermesKeydown(e: KeyboardEvent) {
  if (isSlashMenuOpen.value && filteredSlashCommands.value.length > 0) {
    const total = filteredSlashCommands.value.length;
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      slashSelectedIndex.value = (slashSelectedIndex.value + 1) % total;
      return;
    }
    if (e.key === 'ArrowUp') {
      e.preventDefault();
      slashSelectedIndex.value = (slashSelectedIndex.value - 1 + total) % total;
      return;
    }
    if (e.key === 'Escape') {
      e.preventDefault();
      showSlashPalette.value = false;
      return;
    }
    if (e.key === 'Tab') {
      e.preventDefault();
      const target = filteredSlashCommands.value[slashSelectedIndex.value] || filteredSlashCommands.value[0];
      if (target) handleSelectSlashCommand(target, true);
      return;
    }
    if (e.key === 'Enter' && !e.shiftKey) {
      const trimmed = hermesChatInput.value.trim().toLowerCase();
      const exactMatch = availableSlashCommands.value.find((c) => c.command === trimmed);
      if (exactMatch) {
        e.preventDefault();
        showSlashPalette.value = false;
        handleSendHermesChat();
        return;
      }
      const target = filteredSlashCommands.value[slashSelectedIndex.value] || filteredSlashCommands.value[0];
      if (target && (showSlashPalette.value || trimmed.startsWith('/'))) {
        e.preventDefault();
        handleSelectSlashCommand(target);
        return;
      }
    }
  }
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

function applyPromptsList(items: PromptItem[], preserveDirtyEditor = false) {
  promptsList.value = items;
  if (promptsList.value.length > 0) {
    const existing = promptsList.value.find((p) => p.name === selectedPromptName.value);
    const target =
      existing ||
      promptsList.value.find((p) => p.name === 'tati_system_prompt') ||
      promptsList.value[0];
    if (preserveDirtyEditor && existing && hasUnsavedPromptChanges.value) {
      return;
    }
    selectPrompt(target);
  }
}

async function loadPrompts(silent = false) {
  if (!silent) {
    const cached = peekActivityCache<PromptItem[]>(CACHE_PROMPTS_KEY);
    if (cached && cached.length > 0) {
      applyPromptsList(cached, false);
      isLoadingPrompts.value = false;
    } else {
      isLoadingPrompts.value = true;
    }
  }
  promptsError.value = null;
  try {
    const res = await apiGet<any>(ENDPOINTS.DASHBOARD_CONFIG_PROMPTS);
    const list = Array.isArray(res?.prompts) ? res.prompts : [];
    setActivityCache(CACHE_PROMPTS_KEY, list, TTL_1_DAY_MS);
    applyPromptsList(list, silent);
  } catch (err: any) {
    if (!silent && promptsList.value.length === 0) {
      promptsError.value = err?.message || 'Failed to load AI prompts.';
      toast.error(promptsError.value || 'Failed to load AI prompts.');
    }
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
      setActivityCache(CACHE_PROMPTS_KEY, promptsList.value, TTL_1_DAY_MS);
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
      setActivityCache(CACHE_PROMPTS_KEY, promptsList.value, TTL_1_DAY_MS);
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
    loadHermesStatus(false);
    scrollChatToBottom();
  } else if (tab === 'prompts' && promptsList.value.length === 0) {
    loadPrompts(false);
  }
}

function handleConfigWsUpdate(event?: any) {
  const sec = event?.detail?.section;
  if (sec === 'config') {
    if (event?.detail?.setup_video) {
      setupVideo.value = event.detail.setup_video;
    }
    loadIntegrations(true);
    if (activeTab.value === 'hermes') {
      loadHermesStatus(true);
    }
  } else if (sec === 'prompts') {
    loadPrompts(true);
  }
}

// Activity Verification Policy (Dentro do Sistema vs Comprovante Print IA)
const verificationPolicyForm = ref<{
  mode: 'both' | 'native_first' | 'proof_only';
  min_seconds_external: number;
  min_seconds_listening: number;
  min_passing_score: number;
  require_verification: boolean;
}>({
  mode: 'both',
  min_seconds_external: 45,
  min_seconds_listening: 45,
  min_passing_score: 70,
  require_verification: true,
});
const isSavingVerificationPolicy = ref(false);
const pendingProofsCount = ref(0);

async function loadVerificationPolicy() {
  try {
    const res = await apiGet<any>(ENDPOINTS.DASHBOARD_CONFIG_ACTIVITY_VERIFICATION);
    if (res && res.mode) {
      verificationPolicyForm.value = {
        mode: res.mode,
        min_seconds_external: Number(res.min_seconds_external ?? 45),
        min_seconds_listening: Number(res.min_seconds_listening ?? 45),
        min_passing_score: Number(res.min_passing_score ?? 70),
        require_verification: Boolean(res.require_verification ?? true),
      };
    }
    const pend = await apiGet<any>(ENDPOINTS.DASHBOARD_ACTIVITY_VERIFICATIONS_PENDING);
    pendingProofsCount.value = Number(pend?.count || 0);
  } catch (_) {}
}

async function saveVerificationPolicy() {
  isSavingVerificationPolicy.value = true;
  try {
    const res = await apiPut<any>(
      ENDPOINTS.DASHBOARD_CONFIG_ACTIVITY_VERIFICATION,
      verificationPolicyForm.value
    );
    if (res?.mode) {
      verificationPolicyForm.value.mode = res.mode;
    }
    toast.success('Política de verificação de atividades salva!');
  } catch (err: any) {
    toast.error(err?.message || 'Erro ao salvar política de verificação.');
  } finally {
    isSavingVerificationPolicy.value = false;
  }
}

onMounted(() => {
  loadIntegrations(false);
  loadHermesMcpInfo();
  loadPrompts(false);
  loadVerificationPolicy();
  window.addEventListener('dashboard-updated', handleConfigWsUpdate);
});

onUnmounted(() => {
  window.removeEventListener('dashboard-updated', handleConfigWsUpdate);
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
      <!-- ACTIVITY VERIFICATION POLICY CARD (DENTRO DO SISTEMA VS COMPROVANTE PRINT IA) -->
      <div class="bg-surface border border-border rounded-2xl p-4 md:p-5 space-y-4 shadow-sm">
        <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
          <div>
            <div class="flex items-center gap-2 flex-wrap">
              <h2 class="text-sm md:text-base font-bold text-text">
                Verificação Real de Atividades (/activities, /goals e /listenings)
              </h2>
              <span
                v-if="pendingProofsCount > 0"
                class="px-2 py-0.5 rounded-full text-[0.65rem] font-extrabold bg-blue-500/15 text-blue-400 border border-blue-500/30"
              >
                {{ pendingProofsCount }} print(s) aguardando revisão
              </span>
            </div>
            <p class="text-xs text-text-muted mt-0.5">
              Impede que o aluno marque atividades como feitas sem realizá-las. Alterne entre fazer dentro do sistema, comprovante por print (IA Vision) ou ambos lado a lado.
            </p>
          </div>
          <button
            type="button"
            :disabled="isSavingVerificationPolicy"
            @click="saveVerificationPolicy"
            class="px-4 py-2 rounded-xl bg-primary text-white text-xs font-bold hover:opacity-90 cursor-pointer shrink-0"
          >
            {{ isSavingVerificationPolicy ? 'Salvando...' : 'Salvar Política' }}
          </button>
        </div>

        <div class="grid grid-cols-1 md:grid-cols-3 gap-2.5">
          <button
            type="button"
            @click="verificationPolicyForm.mode = 'both'"
            class="p-3 rounded-xl border text-left transition-all cursor-pointer"
            :class="
              verificationPolicyForm.mode === 'both'
                ? 'bg-primary/10 border-primary ring-1 ring-primary/30'
                : 'bg-bg border-border hover:border-primary/40'
            "
          >
            <p class="text-xs font-black text-text">Ambos (Separados em Abas)</p>
            <p class="text-[0.68rem] text-text-muted mt-0.5">
              No Test-English mostra Opção 1 (Dentro do Sistema) e Opção 2 (Site + Print IA). WordWall/LingoClip/News usam Print IA.
            </p>
          </button>
          <button
            type="button"
            @click="verificationPolicyForm.mode = 'native_first'"
            class="p-3 rounded-xl border text-left transition-all cursor-pointer"
            :class="
              verificationPolicyForm.mode === 'native_first'
                ? 'bg-primary/10 border-primary ring-1 ring-primary/30'
                : 'bg-bg border-border hover:border-primary/40'
            "
          >
            <p class="text-xs font-black text-text">Dentro do Sistema Primeiro</p>
            <p class="text-[0.68rem] text-text-muted mt-0.5">
              Prioriza o Player Interativo Nativo no Test-English (com fallback automático para Print IA).
            </p>
          </button>
          <button
            type="button"
            @click="verificationPolicyForm.mode = 'proof_only'"
            class="p-3 rounded-xl border text-left transition-all cursor-pointer"
            :class="
              verificationPolicyForm.mode === 'proof_only'
                ? 'bg-primary/10 border-primary ring-1 ring-primary/30'
                : 'bg-bg border-border hover:border-primary/40'
            "
          >
            <p class="text-xs font-black text-text">Somente Comprovante (Print IA)</p>
            <p class="text-[0.68rem] text-text-muted mt-0.5">
              Todas as externas abrem o site original e exigem print da tela final validado pelo Gemini Vision.
            </p>
          </button>
        </div>

        <div class="grid grid-cols-1 sm:grid-cols-3 gap-3 pt-1">
          <label class="space-y-1 text-xs">
            <span class="font-bold text-text-muted">Tempo mínimo site externo (seg)</span>
            <input
              v-model.number="verificationPolicyForm.min_seconds_external"
              type="number"
              min="0"
              max="600"
              class="w-full px-3 py-2 rounded-xl bg-bg border border-border text-text text-xs outline-none focus:border-primary"
            />
          </label>
          <label class="space-y-1 text-xs">
            <span class="font-bold text-text-muted">Tempo mínimo Podcasts (seg)</span>
            <input
              v-model.number="verificationPolicyForm.min_seconds_listening"
              type="number"
              min="0"
              max="600"
              class="w-full px-3 py-2 rounded-xl bg-bg border border-border text-text text-xs outline-none focus:border-primary"
            />
          </label>
          <label class="space-y-1 text-xs">
            <span class="font-bold text-text-muted">Nota mínima Nativo (%)</span>
            <input
              v-model.number="verificationPolicyForm.min_passing_score"
              type="number"
              min="50"
              max="100"
              class="w-full px-3 py-2 rounded-xl bg-bg border border-border text-text text-xs outline-none focus:border-primary"
            />
          </label>
        </div>
      </div>

      <!-- PINNED SETUP TUTORIAL VIDEO (TOP OF CONFIG FOR TEACHER TATIANA; MANAGED BY PROGRAMMER) -->
      <div
        v-if="setupVideo?.video_url || isProgrammerSandbox"
        class="bg-surface border border-primary rounded-2xl p-4 md:p-5 space-y-4 shadow-sm"
      >
        <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
          <div class="flex items-start gap-3 min-w-0">
            <div class="w-10 h-10 rounded-xl bg-primarySoft dark:bg-bg-secondary border border-primary text-primary flex items-center justify-center shrink-0">
              <Video class="w-5 h-5" />
            </div>
            <div class="min-w-0">
              <div class="flex items-center gap-2 flex-wrap">
                <h2 class="text-sm md:text-base font-bold text-text">
                  {{ setupVideo?.title || 'Tutorial Video: Como configurar Notion & Hermes Agent' }}
                </h2>
                <span
                  v-if="setupVideo?.video_url"
                  class="px-2 py-0.5 rounded-full text-[0.62rem] font-extrabold uppercase bg-emerald-100 dark:bg-emerald-900/50 text-emerald-700 dark:text-emerald-300"
                >
                  Guia Rápido
                </span>
                <span
                  v-else
                  class="px-2 py-0.5 rounded-full text-[0.62rem] font-extrabold uppercase bg-amber-100 dark:bg-amber-900/50 text-amber-800 dark:text-amber-200"
                >
                  Sem vídeo ainda
                </span>
              </div>
              <p class="text-xs text-text-muted mt-0.5 leading-relaxed">
                <template v-if="setupVideo?.video_url">
                  {{ setupVideo.description }}
                </template>
                <template v-else>
                  Adicione ou faça upload do vídeo explicativo aqui — ele ficará fixado no topo das Configurações para a Professora Tatiana assistir.
                </template>
              </p>
            </div>
          </div>

          <div class="flex items-center gap-2 shrink-0">
            <button
              v-if="isProgrammerSandbox"
              type="button"
              @click="showSetupVideoEditor ? (showSetupVideoEditor = false) : openSetupVideoEditor()"
              class="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl border border-primary bg-primarySoft dark:bg-bg-secondary text-primary text-xs font-bold hover:opacity-90 cursor-pointer"
            >
              <Upload class="w-3.5 h-3.5" />
              {{ showSetupVideoEditor ? 'Fechar Editor' : (setupVideo?.video_url ? 'Trocar / Editar Vídeo' : 'Adicionar Vídeo') }}
            </button>
            <button
              v-if="setupVideo?.video_url"
              type="button"
              @click="toggleSetupVideoExpanded"
              class="inline-flex items-center gap-1 px-3 py-2 rounded-xl border border-border bg-bg-secondary text-xs font-bold text-text hover:border-primary cursor-pointer"
            >
              <ChevronUp v-if="isSetupVideoExpanded" class="w-3.5 h-3.5" />
              <ChevronDown v-else class="w-3.5 h-3.5" />
              {{ isSetupVideoExpanded ? 'Ocultar' : 'Assistir Vídeo' }}
            </button>
          </div>
        </div>

        <!-- Background Upload Live Progress Banner (survives leaving Config!) -->
        <div
          v-if="isBackgroundVideoUploading"
          class="rounded-xl border border-primary bg-bg-secondary p-3.5 space-y-2"
        >
          <div class="flex items-center justify-between gap-2 text-xs">
            <div class="flex items-center gap-2 font-bold text-primary min-w-0">
              <RefreshCw class="w-3.5 h-3.5 animate-spin shrink-0" />
              <span class="truncate">{{ backgroundVideoStageLabel || 'Enviando vídeo...' }} ({{ backgroundVideoFileName }})</span>
            </div>
            <div class="flex items-center gap-2 shrink-0">
              <span class="font-mono font-extrabold text-primary">{{ backgroundVideoProgress }}%</span>
              <button
                type="button"
                @click="cancelVideoUpload"
                class="text-[0.68rem] font-semibold text-red-500 hover:underline cursor-pointer"
              >
                Cancelar
              </button>
            </div>
          </div>
          <div class="w-full h-2 rounded-full bg-surface border border-border overflow-hidden">
            <div
              class="h-full bg-primary transition-all duration-300"
              :style="{ width: `${backgroundVideoProgress}%` }"
            />
          </div>
          <p class="text-[0.68rem] text-text-muted">
            O envio continua automaticamente em segundo plano mesmo se você mudar de aba ou sair desta tela.
          </p>
        </div>

        <!-- Programmer-Only Upload / Link Editor -->
        <div
          v-if="isProgrammerSandbox && showSetupVideoEditor"
          class="rounded-xl border border-border bg-bg-secondary p-4 space-y-4"
        >
          <div class="flex flex-wrap items-center gap-2">
            <button
              type="button"
              @click="setupVideoMode = 'upload'"
              class="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-bold border transition-colors cursor-pointer"
              :class="
                setupVideoMode === 'upload'
                  ? 'bg-primary text-white border-primary'
                  : 'bg-surface text-text-muted border-border hover:text-text'
              "
            >
              <Upload class="w-3.5 h-3.5" /> Enviar Arquivo (.mp4 / .webm / .mov)
            </button>
            <button
              type="button"
              @click="setupVideoMode = 'link'"
              class="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-bold border transition-colors cursor-pointer"
              :class="
                setupVideoMode === 'link'
                  ? 'bg-primary text-white border-primary'
                  : 'bg-surface text-text-muted border-border hover:text-text'
              "
            >
              <Link2 class="w-3.5 h-3.5" /> Colar Link (YouTube / Loom / Drive / MP4)
            </button>
          </div>

          <div class="grid grid-cols-1 md:grid-cols-2 gap-3">
            <div class="space-y-1">
              <label class="text-[0.68rem] font-bold uppercase text-text-muted">Título do Vídeo</label>
              <input
                v-model="setupVideoTitleInput"
                type="text"
                placeholder="Tutorial: Como configurar Notion & Hermes Agent"
                class="w-full px-3 py-2 rounded-xl bg-input border border-border text-xs text-text focus:outline-none focus:border-primary"
              />
            </div>
            <div class="space-y-1">
              <label class="text-[0.68rem] font-bold uppercase text-text-muted">Descrição Curta</label>
              <input
                v-model="setupVideoDescInput"
                type="text"
                placeholder="Passo a passo rápido para conectar o Notion e escolher suas páginas."
                class="w-full px-3 py-2 rounded-xl bg-input border border-border text-xs text-text focus:outline-none focus:border-primary"
              />
            </div>
          </div>

          <div v-if="setupVideoMode === 'upload'" class="space-y-1.5">
            <label class="text-[0.68rem] font-bold uppercase text-text-muted">Arquivo de Vídeo (máx. 150 MB)</label>
            <input
              type="file"
              accept="video/mp4,video/webm,video/quicktime,.mp4,.webm,.mov,.m4v"
              @change="handleSetupVideoFileChange"
              class="w-full px-3 py-2 rounded-xl bg-input border border-border text-xs text-text file:mr-3 file:py-1 file:px-3 file:rounded-lg file:border-0 file:text-xs file:font-bold file:bg-primary file:text-white cursor-pointer"
            />
            <p v-if="setupVideoSelectedFile" class="text-[0.68rem] text-emerald-600 dark:text-emerald-400 font-semibold">
              Selecionado: {{ setupVideoSelectedFile.name }} ({{ (setupVideoSelectedFile.size / (1024 * 1024)).toFixed(1) }} MB)
            </p>
          </div>

          <div v-else class="space-y-1.5">
            <label class="text-[0.68rem] font-bold uppercase text-text-muted">URL do Vídeo</label>
            <input
              v-model="setupVideoUrlInput"
              type="url"
              placeholder="https://www.youtube.com/watch?v=... ou https://www.loom.com/share/... ou https://drive.google.com/file/d/..."
              class="w-full px-3 py-2 rounded-xl bg-input border border-border text-xs text-text focus:outline-none focus:border-primary"
            />
            <p class="text-[0.68rem] text-text-muted">
              Suporta YouTube, Loom, Vimeo, Google Drive ou link direto MP4/WebM (convertido automaticamente para player embutido).
            </p>
          </div>

          <div class="flex items-center justify-between gap-2 pt-1 flex-wrap">
            <button
              v-if="setupVideo?.video_url"
              type="button"
              @click="handleDeleteSetupVideo"
              :disabled="isSavingSetupVideo"
              class="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl border border-red-300 dark:border-red-800 bg-surface text-red-600 dark:text-red-400 text-xs font-bold hover:bg-red-50 dark:hover:bg-red-950/40 disabled:opacity-50 cursor-pointer"
            >
              <Trash2 class="w-3.5 h-3.5" /> Remover Vídeo
            </button>
            <div class="flex items-center gap-2 ml-auto">
              <button
                type="button"
                @click="showSetupVideoEditor = false"
                class="px-3 py-2 rounded-xl border border-border bg-surface text-xs font-bold text-text-muted hover:text-text cursor-pointer"
              >
                Cancelar
              </button>
              <button
                type="button"
                @click="handleSaveSetupVideo"
                :disabled="isSavingSetupVideo"
                class="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-primary text-white text-xs font-bold hover:bg-primary-hover disabled:opacity-50 cursor-pointer"
              >
                <RefreshCw v-if="isSavingSetupVideo" class="w-3.5 h-3.5 animate-spin" />
                <Save v-else class="w-3.5 h-3.5" />
                {{ isSavingSetupVideo ? 'Enviando...' : (setupVideoMode === 'upload' ? 'Enviar & Fixar Vídeo' : 'Salvar & Fixar Vídeo') }}
              </button>
            </div>
          </div>
        </div>

        <!-- Embedded Responsive Video Player -->
        <div
          v-if="setupVideo?.video_url && isSetupVideoExpanded"
          class="rounded-xl overflow-hidden border border-border bg-black aspect-video max-h-[420px] w-full"
        >
          <video
            v-if="setupVideo.player_type === 'video'"
            :src="resolvedSetupVideoSrc"
            controls
            playsinline
            preload="metadata"
            class="w-full h-full object-contain bg-black"
          />
          <iframe
            v-else
            :src="resolvedSetupVideoSrc"
            class="w-full h-full border-0"
            allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture; fullscreen"
            allowfullscreen
          />
        </div>
      </div>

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

          <!-- Automatic Notion Page Selector (Checkboxes + Automatic Subpages!) -->
          <div class="rounded-xl border border-border bg-bg-secondary p-4 space-y-3">
            <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
              <div class="space-y-0.5">
                <div class="text-xs font-bold text-text flex items-center gap-1.5 flex-wrap">
                  <FolderTree class="w-4 h-4 text-primary shrink-0" />
                  <span>Choose Notion Pages for Hermes</span>
                  <span
                    class="px-2 py-0.5 rounded-full text-[0.62rem] font-extrabold bg-emerald-100 dark:bg-emerald-900/50 text-emerald-700 dark:text-emerald-300"
                  >
                    Subpages Automatic
                  </span>
                  <span
                    v-if="notionPages.length > 0"
                    class="px-2 py-0.5 rounded-full text-[0.62rem] font-extrabold bg-primary text-white"
                  >
                    {{ notionPages.length }} selected<template v-if="autoIncludedSubpagesCount > 0"> + {{ autoIncludedSubpagesCount }} subpages</template>
                  </span>
                </div>
                <p class="text-[0.7rem] text-text-muted">
                  Select which pages from your Notion API key Hermes can access. Every nested subpage inside a selected page is included automatically!
                </p>
              </div>
              <div class="flex items-center gap-1.5 flex-wrap shrink-0">
                <button
                  v-if="notionApiKeyConfigured || notionApiKeyInput.trim()"
                  type="button"
                  @click="notionApiKeyInput.trim() ? handleTestNotion() : loadNotionAccessiblePages(true)"
                  :disabled="isLoadingNotionPages || isTestingNotion"
                  class="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg border border-border bg-surface text-[0.7rem] font-bold text-text hover:border-primary cursor-pointer"
                >
                  <RefreshCw class="w-3 h-3" :class="{ 'animate-spin': isLoadingNotionPages || isTestingNotion }" />
                  Refresh Pages
                </button>
                <button
                  v-if="rootNotionCount > 0"
                  type="button"
                  @click="selectAllRootNotionPages"
                  class="px-2.5 py-1.5 rounded-lg border border-border bg-surface text-[0.7rem] font-bold text-primary hover:border-primary cursor-pointer"
                >
                  Select All ({{ rootNotionCount }})
                </button>
                <button
                  v-if="notionPages.length > 0"
                  type="button"
                  @click="clearAllSelectedNotionPages"
                  class="px-2.5 py-1.5 rounded-lg border border-border bg-surface text-[0.7rem] font-bold text-text-muted hover:text-red-500 cursor-pointer"
                >
                  Clear
                </button>
              </div>
            </div>

            <!-- Loading state -->
            <div
              v-if="isLoadingNotionPages || isTestingNotion"
              class="py-6 flex items-center justify-center gap-2 text-xs text-text-muted"
            >
              <RefreshCw class="w-4 h-4 animate-spin text-primary" />
              Loading pages from your Notion workspace...
            </div>

            <!-- Not connected yet -->
            <div
              v-else-if="discoveredNotionPages.length === 0 && !notionApiKeyConfigured"
              class="rounded-xl border border-dashed border-border bg-surface p-5 text-center text-xs text-text-muted"
            >
              Paste your <strong>Notion Integration Secret</strong> above and click <strong>Test &amp; Discover Pages</strong> (or <strong>Save</strong>) — your Notion pages will appear automatically right here so you can check the ones you want!
            </div>

            <!-- Connected, empty result -->
            <div
              v-else-if="discoveredNotionPages.length === 0"
              class="rounded-xl border border-dashed border-border bg-surface p-5 text-center text-xs text-text-muted space-y-2"
            >
              <p>No pages returned yet from Notion. Make sure your pages are shared with your integration (<strong>Connections → Connect to</strong> in Notion), then click <strong>Refresh Pages</strong>.</p>
            </div>

            <!-- Interactive Checkbox Grid -->
            <template v-else>
              <div class="flex flex-wrap items-center justify-between gap-2">
                <div class="relative flex-1 min-w-[200px] max-w-sm">
                  <Search class="w-3.5 h-3.5 text-text-subtle absolute left-2.5 top-1/2 -translate-y-1/2" />
                  <input
                    v-model="discoveredSearch"
                    type="text"
                    placeholder="Search pages, Wikis or subpages..."
                    class="w-full pl-8 pr-2.5 py-1.5 rounded-lg bg-input border border-border text-xs text-text placeholder:text-text-subtle focus:outline-none focus:border-primary"
                  />
                </div>
                <label
                  v-if="nestedSubpageTotalCount > 0"
                  class="inline-flex items-center gap-1.5 text-[0.7rem] font-semibold text-text-muted cursor-pointer"
                >
                  <input
                    v-model="showSubpagesInPicker"
                    type="checkbox"
                    class="rounded border-border text-primary focus:ring-primary"
                  />
                  Show nested subpages ({{ nestedSubpageTotalCount }})
                </label>
              </div>

              <div class="grid grid-cols-1 md:grid-cols-2 gap-2.5 max-h-80 overflow-y-auto custom-scrollbar pr-0.5">
                <div
                  v-for="item in filteredDiscoveredPages"
                  :key="item.page_id"
                  role="checkbox"
                  :aria-checked="isNotionItemSelected(item) || isNotionItemAutoIncluded(item)"
                  tabindex="0"
                  @click="toggleNotionPageSelection(item)"
                  @keydown.enter.prevent="toggleNotionPageSelection(item)"
                  @keydown.space.prevent="toggleNotionPageSelection(item)"
                  class="flex items-start justify-between gap-2.5 p-3 rounded-xl border transition-all cursor-pointer select-none"
                  :class="
                    isNotionItemSelected(item)
                      ? 'bg-primarySoft dark:bg-surface border-primary shadow-sm'
                      : isNotionItemAutoIncluded(item)
                      ? 'bg-emerald-50 dark:bg-emerald-950/30 border-emerald-300 dark:border-emerald-700'
                      : 'bg-surface border-border hover:border-primary'
                  "
                >
                  <div class="flex items-start gap-2.5 min-w-0 flex-1">
                    <CheckSquare
                      v-if="isNotionItemSelected(item)"
                      class="w-4 h-4 text-primary shrink-0 mt-0.5"
                    />
                    <CheckCircle2
                      v-else-if="isNotionItemAutoIncluded(item)"
                      class="w-4 h-4 text-emerald-600 dark:text-emerald-400 shrink-0 mt-0.5"
                    />
                    <Square
                      v-else
                      class="w-4 h-4 text-text-subtle shrink-0 mt-0.5"
                    />

                    <div class="min-w-0 flex-1">
                      <div class="text-xs font-bold text-text flex items-center gap-1.5 flex-wrap">
                        <Database v-if="item.resource_type === 'database'" class="w-3.5 h-3.5 text-indigo-500 shrink-0" />
                        <FileText v-else class="w-3.5 h-3.5 text-primary shrink-0" />
                        <span class="truncate">{{ item.title }}</span>
                        <span
                          v-if="item.is_wiki"
                          class="px-1.5 py-0.5 rounded text-[0.58rem] font-extrabold bg-purple-100 dark:bg-purple-900/60 text-purple-700 dark:text-purple-200 shrink-0"
                        >
                          WIKI
                        </span>
                      </div>

                      <div
                        v-if="item.subpage_count && item.subpage_count > 0"
                        class="text-[0.65rem] font-semibold text-emerald-700 dark:text-emerald-300 mt-1 truncate"
                        :title="(item.subpages_preview || []).join(', ')"
                      >
                        + {{ item.subpage_count }} subpage{{ item.subpage_count > 1 ? 's' : '' }} automatic
                        <span v-if="item.subpages_preview?.length" class="font-normal opacity-80">
                          ({{ item.subpages_preview.slice(0, 3).join(', ') }}{{ item.subpage_count > 3 ? '...' : '' }})
                        </span>
                      </div>

                      <div
                        v-else-if="isNotionItemAutoIncluded(item)"
                        class="text-[0.65rem] font-semibold text-emerald-700 dark:text-emerald-300 mt-0.5 truncate"
                      >
                        Included automatically via "{{ item.root_ancestor_title || item.parent_title }}"
                      </div>

                      <div v-else-if="item.parent_title" class="text-[0.64rem] text-text-muted mt-0.5 truncate">
                        {{ item.parent_title }} › {{ item.title }}
                      </div>
                    </div>
                  </div>

                  <a
                    v-if="item.url"
                    :href="item.url"
                    target="_blank"
                    rel="noopener noreferrer"
                    @click.stop
                    class="p-1 rounded-md text-text-subtle hover:text-primary shrink-0"
                    title="Open in Notion"
                  >
                    <ExternalLink class="w-3.5 h-3.5" />
                  </a>
                </div>
              </div>
              <p class="text-[0.68rem] text-text-muted">
                After selecting your pages, click <strong>Save</strong> (or <strong>Save &amp; Sync to Hermes</strong>) at the top to apply.
              </p>
            </template>
          </div>

          <!-- Selected Pages Details & Optional Manual Editor (Collapsible) -->
          <div class="space-y-3 pt-1">
            <div class="flex items-center justify-between gap-2 flex-wrap">
              <button
                type="button"
                @click="showManualNotionEditor = !showManualNotionEditor"
                class="inline-flex items-center gap-1.5 text-xs font-bold text-text-muted hover:text-text cursor-pointer"
              >
                <ChevronUp v-if="showManualNotionEditor" class="w-4 h-4" />
                <ChevronDown v-else class="w-4 h-4" />
                <span>Advanced Page Options &amp; Manual Links ({{ notionPages.length }} selected)</span>
              </button>
              <button
                type="button"
                @click="showManualNotionEditor = true; addEmptyNotionPage()"
                class="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-bg-secondary border border-border text-xs font-bold text-text hover:border-primary hover:text-primary transition-all cursor-pointer"
              >
                <Plus class="w-3.5 h-3.5" /> Add Manual URL
              </button>
            </div>

            <div v-if="showManualNotionEditor && notionPages.length === 0" class="rounded-xl border border-dashed border-border bg-bg-secondary p-5 text-center text-xs text-text-muted">
              No Notion pages selected yet. Check any pages in the list above or click <strong>Add Manual URL</strong>.
            </div>

            <div v-else-if="showManualNotionEditor" class="space-y-3">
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

            <!-- Context Size & Memory Mode -->
            <div class="space-y-1.5">
              <label class="text-xs font-bold text-text">Context Window Mode</label>
              <select
                v-model="hermesContextMode"
                class="w-full px-3 py-2.5 rounded-xl bg-input border border-border text-xs text-text focus:outline-none focus:border-primary"
              >
                <option value="large">Large Context (Recommended — up to 5 tool hops, full Notion &amp; 32k tool payloads)</option>
                <option value="compact">Compact Context (For small-window / rate-limited models)</option>
              </select>
            </div>
            <div class="space-y-1.5">
              <label class="text-xs font-bold text-text">Conversation History Window (Turns)</label>
              <select
                v-model.number="hermesMaxContextTurns"
                class="w-full px-3 py-2.5 rounded-xl bg-input border border-border text-xs font-mono text-text focus:outline-none focus:border-primary"
              >
                <option :value="8">8 turns</option>
                <option :value="16">16 turns</option>
                <option :value="20">20 turns (Default)</option>
                <option :value="30">30 turns (Deep)</option>
                <option :value="40">40 turns (Max)</option>
              </select>
            </div>

            <!-- Brief Hermes Assistant Instructions -->
            <div class="space-y-1.5 md:col-span-2">
              <label class="text-xs font-bold text-text">Hermes Behavior Instructions (Optional — up to 4,000 chars)</label>
              <textarea
                v-model="hermesPersona"
                rows="3"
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

        <!-- CARD 4: MCP SERVERS, CUSTOM SKILLS & EXTERNAL AGENT (INSTINCT) -->
        <div class="bg-surface border border-border rounded-2xl p-5 md:p-6 space-y-5 shadow-sm">
          <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-3 border-b border-border pb-4">
            <div class="flex items-center gap-3">
              <div class="w-10 h-10 rounded-xl bg-bg-secondary border border-border text-primary flex items-center justify-center">
                <Plug class="w-5 h-5" />
              </div>
              <div>
                <h2 class="text-base font-bold text-text flex items-center gap-2 flex-wrap">
                  MCP Servers, Hermes Skills &amp; Instinct Agent
                  <span
                    v-if="instinctEnabled && instinctApiUrl"
                    class="inline-flex items-center gap-1 text-[0.65rem] font-bold px-2 py-0.5 rounded-full bg-emerald-100 dark:bg-emerald-900/50 text-emerald-700 dark:text-emerald-300"
                  >
                    <CheckCircle2 class="w-3 h-3" /> {{ instinctName || 'Instinct' }} Linked
                  </span>
                </h2>
                <p class="text-xs text-text-muted">
                  Connect external MCP servers, create custom Hermes <code class="font-mono">SKILL.md</code> workflows, expose Tati_AI as an MCP server, and link your Instinct / Open-Instinct agent.
                </p>
              </div>
            </div>
            <label class="inline-flex items-center gap-2 text-xs font-semibold text-text-muted cursor-pointer">
              <input
                v-model="hermesEnableTatiMcp"
                type="checkbox"
                class="rounded border-border text-primary focus:ring-primary"
              />
              Auto-register Tati_AI MCP in Hermes
            </label>
          </div>

          <!-- Built-in Tati_AI MCP Server Info -->
          <div class="rounded-xl border border-primary/40 bg-bg-secondary p-4 space-y-2.5">
            <div class="flex flex-wrap items-center justify-between gap-2">
              <div class="text-xs font-bold text-text flex items-center gap-2">
                <Terminal class="w-4 h-4 text-primary" />
                Tati_AI Built-in MCP Server (JSON-RPC 2.0 HTTP — {{ hermesMcpInfo?.tools_count || 36 }} tools)
              </div>
              <button
                type="button"
                @click="copyTatiMcpSnippet"
                class="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-primary text-white text-[0.7rem] font-bold hover:opacity-90 cursor-pointer"
              >
                <Copy class="w-3.5 h-3.5" />
                Copy MCP JSON (Instinct / Hermes / Claude)
              </button>
            </div>
            <p class="text-[0.7rem] text-text-muted leading-relaxed">
              Endpoint: <code class="font-mono text-text">{{ hermesMcpInfo?.mcp_url || `${API_BASE.replace(/\/$/, '')}/dashboard/config/hermes/mcp` }}</code>
              — Paste the JSON into <strong>Instinct / Open-Instinct</strong>, <strong>Hermes</strong>, or any MCP client so it can list/filter activities, analyze students, and create Tati_AI materials directly.
            </p>
          </div>

          <!-- External Agent Connection: Instinct / Open-Instinct -->
          <div class="rounded-xl border border-border bg-bg-secondary p-4 space-y-4">
            <div class="flex flex-wrap items-center justify-between gap-2">
              <div class="flex items-center gap-2">
                <Bot class="w-4 h-4 text-primary" />
                <span class="text-xs font-bold text-text">Connect External Agent (Instinct / Open-Instinct)</span>
              </div>
              <div class="flex items-center gap-3">
                <label class="inline-flex items-center gap-1.5 text-xs font-semibold text-text cursor-pointer">
                  <input
                    v-model="instinctEnabled"
                    type="checkbox"
                    class="rounded border-border text-primary focus:ring-primary"
                  />
                  Enable Delegation (<code class="font-mono">/instinct</code>)
                </label>
                <button
                  type="button"
                  @click="handleTestInstinct"
                  :disabled="isTestingInstinct || !instinctApiUrl.trim()"
                  class="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-primary bg-surface text-primary text-[0.7rem] font-bold hover:opacity-90 disabled:opacity-45 cursor-pointer"
                >
                  <FlaskConical class="w-3.5 h-3.5" />
                  {{ isTestingInstinct ? 'Testing...' : 'Test Connection' }}
                </button>
              </div>
            </div>

            <div class="grid grid-cols-1 md:grid-cols-12 gap-3">
              <div class="md:col-span-3 space-y-1">
                <label class="text-[0.68rem] font-bold text-text-muted uppercase">Agent Name</label>
                <input
                  v-model="instinctName"
                  type="text"
                  placeholder="Instinct"
                  class="w-full px-3 py-2 rounded-lg bg-input border border-border text-xs text-text focus:outline-none focus:border-primary"
                />
              </div>
              <div class="md:col-span-4 space-y-1">
                <label class="text-[0.68rem] font-bold text-text-muted uppercase">Protocol</label>
                <select
                  v-model="instinctProtocol"
                  class="w-full px-3 py-2 rounded-lg bg-input border border-border text-xs text-text focus:outline-none focus:border-primary"
                >
                  <option v-for="opt in INSTINCT_PROTOCOL_OPTIONS" :key="opt.value" :value="opt.value">
                    {{ opt.label }}
                  </option>
                </select>
              </div>
              <div class="md:col-span-5 space-y-1">
                <label class="text-[0.68rem] font-bold text-text-muted uppercase">Instinct API / MCP / Webhook URL</label>
                <input
                  v-model="instinctApiUrl"
                  type="url"
                  placeholder="https://your-open-instinct.example.com or .../mcp"
                  class="w-full px-3 py-2 rounded-lg bg-input border border-border text-xs font-mono text-text focus:outline-none focus:border-primary"
                />
              </div>
              <div class="md:col-span-7 space-y-1">
                <div class="flex items-center justify-between">
                  <label class="text-[0.68rem] font-bold text-text-muted uppercase">Instinct Bearer API Key (Encrypted)</label>
                  <button
                    v-if="instinctApiKeyConfigured"
                    type="button"
                    @click="markClearSecret('instinct_api_key')"
                    class="text-[0.65rem] font-semibold text-red-500 hover:underline cursor-pointer"
                  >
                    Remove key
                  </button>
                </div>
                <div class="relative">
                  <input
                    v-model="instinctApiKeyInput"
                    :type="showInstinctApiKey ? 'text' : 'password'"
                    :placeholder="
                      instinctApiKeyConfigured
                        ? `Saved (${instinctApiKeyMasked}) — leave blank to keep`
                        : 'Optional Bearer token / MARITIME_API_KEY'
                    "
                    autocomplete="off"
                    class="w-full pl-3 pr-9 py-2 rounded-lg bg-input border border-border text-xs text-text focus:outline-none focus:border-primary"
                  />
                  <button
                    type="button"
                    @click="showInstinctApiKey = !showInstinctApiKey"
                    class="absolute right-2.5 top-1/2 -translate-y-1/2 text-text-subtle hover:text-text cursor-pointer"
                  >
                    <EyeOff v-if="showInstinctApiKey" class="w-3.5 h-3.5" />
                    <Eye v-else class="w-3.5 h-3.5" />
                  </button>
                </div>
              </div>
              <div class="md:col-span-5 space-y-1">
                <label class="text-[0.68rem] font-bold text-text-muted uppercase">Optional Model Override</label>
                <input
                  v-model="instinctModel"
                  type="text"
                  placeholder="instinct (optional for OpenAI-compatible)"
                  class="w-full px-3 py-2 rounded-lg bg-input border border-border text-xs font-mono text-text focus:outline-none focus:border-primary"
                />
              </div>
            </div>
          </div>

          <!-- Custom MCP Servers -->
          <div class="space-y-3">
            <div class="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h3 class="text-xs font-bold text-text">External MCP Servers (assign to Hermes, Instinct, or Teacher Tati)</h3>
                <p class="text-[0.68rem] text-text-muted">Add any HTTP, SSE, or stdio MCP server (GitHub, Playwright, Fetch, Drive, Supabase, etc.) with optional Headers/Env JSON.</p>
              </div>
              <div class="flex flex-wrap items-center gap-1.5">
                <button
                  type="button"
                  @click="addMcpServer('github')"
                  class="px-2.5 py-1.5 rounded-lg border border-border bg-bg-secondary text-[0.68rem] font-bold text-text-muted hover:text-text hover:border-primary cursor-pointer"
                >
                  + GitHub
                </button>
                <button
                  type="button"
                  @click="addMcpServer('playwright')"
                  class="px-2.5 py-1.5 rounded-lg border border-border bg-bg-secondary text-[0.68rem] font-bold text-text-muted hover:text-text hover:border-primary cursor-pointer"
                >
                  + Playwright
                </button>
                <button
                  type="button"
                  @click="addMcpServer('fetch')"
                  class="px-2.5 py-1.5 rounded-lg border border-border bg-bg-secondary text-[0.68rem] font-bold text-text-muted hover:text-text hover:border-primary cursor-pointer"
                >
                  + Fetch
                </button>
                <button
                  type="button"
                  @click="addMcpServer()"
                  class="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg border border-primary bg-primarySoft dark:bg-bg-secondary text-xs font-bold text-primary hover:opacity-90 cursor-pointer"
                >
                  <Plus class="w-3.5 h-3.5" /> Add MCP
                </button>
              </div>
            </div>
            <div v-if="hermesMcpServers.length === 0" class="rounded-xl border border-dashed border-border p-3 text-xs text-text-muted">
              No external MCP servers added yet. Built-in <code class="font-mono">tati_ai</code> MCP server is ready automatically!
            </div>
            <div v-for="srv in hermesMcpServers" :key="srv.id" class="rounded-xl border border-border bg-bg-secondary p-3.5 space-y-2.5">
              <div class="grid grid-cols-1 md:grid-cols-12 gap-2.5 items-end">
                <div class="md:col-span-3 space-y-1">
                  <label class="text-[0.65rem] font-bold text-text-muted uppercase">Name</label>
                  <input v-model="srv.name" type="text" placeholder="e.g. github" class="w-full px-2.5 py-1.5 rounded-lg bg-input border border-border text-xs font-mono text-text" />
                </div>
                <div class="md:col-span-2 space-y-1">
                  <label class="text-[0.65rem] font-bold text-text-muted uppercase">Transport</label>
                  <select v-model="srv.transport" class="w-full px-2.5 py-1.5 rounded-lg bg-input border border-border text-xs text-text">
                    <option value="http">HTTP</option>
                    <option value="sse">SSE</option>
                    <option value="stdio">stdio</option>
                  </select>
                </div>
                <div v-if="srv.transport !== 'stdio'" class="md:col-span-5 space-y-1">
                  <label class="text-[0.65rem] font-bold text-text-muted uppercase">MCP Endpoint URL</label>
                  <input v-model="srv.url" type="url" placeholder="https://server.example.com/mcp" class="w-full px-2.5 py-1.5 rounded-lg bg-input border border-border text-xs font-mono text-text" />
                </div>
                <template v-else>
                  <div class="md:col-span-2 space-y-1">
                    <label class="text-[0.65rem] font-bold text-text-muted uppercase">Command</label>
                    <input v-model="srv.command" type="text" placeholder="npx" class="w-full px-2.5 py-1.5 rounded-lg bg-input border border-border text-xs font-mono text-text" />
                  </div>
                  <div class="md:col-span-3 space-y-1">
                    <label class="text-[0.65rem] font-bold text-text-muted uppercase">Args (space-separated)</label>
                    <input v-model="srv.args_text" type="text" placeholder="-y @modelcontextprotocol/server-github" class="w-full px-2.5 py-1.5 rounded-lg bg-input border border-border text-xs font-mono text-text" />
                  </div>
                </template>
                <div class="md:col-span-2 flex items-center justify-end gap-2">
                  <label class="inline-flex items-center gap-1 text-[0.7rem] text-text cursor-pointer">
                    <input v-model="srv.enabled" type="checkbox" class="rounded border-border text-primary" /> On
                  </label>
                  <button type="button" @click="removeMcpServer(srv.id)" class="p-1.5 rounded-lg border border-border bg-surface text-text-muted hover:text-red-500 cursor-pointer">
                    <Trash2 class="w-3.5 h-3.5" />
                  </button>
                </div>
              </div>
              <div class="grid grid-cols-1 md:grid-cols-12 gap-2.5 items-center">
                <div class="md:col-span-6 space-y-1">
                  <label class="text-[0.62rem] font-bold text-text-muted uppercase">
                    {{ srv.transport === 'stdio' ? 'Env Vars JSON (optional)' : 'Headers JSON (optional)' }}
                  </label>
                  <input
                    v-if="srv.transport === 'stdio'"
                    v-model="srv.env_json"
                    type="text"
                    placeholder='{"API_KEY": "..."}'
                    class="w-full px-2.5 py-1.5 rounded-lg bg-input border border-border text-[0.7rem] font-mono text-text"
                  />
                  <input
                    v-else
                    v-model="srv.headers_json"
                    type="text"
                    placeholder='{"Authorization": "Bearer ..."}'
                    class="w-full px-2.5 py-1.5 rounded-lg bg-input border border-border text-[0.7rem] font-mono text-text"
                  />
                </div>
                <div class="md:col-span-6 space-y-1">
                  <label class="text-[0.62rem] font-bold text-text-muted uppercase">Target Agents</label>
                  <div class="flex flex-wrap gap-1.5">
                    <button
                      v-for="ag in TARGET_AGENT_OPTIONS"
                      :key="ag.id"
                      type="button"
                      @click="toggleTargetAgent(srv, ag.id)"
                      class="px-2 py-1 rounded-md text-[0.65rem] font-bold border transition-colors cursor-pointer"
                      :class="
                        srv.target_agents?.includes(ag.id)
                          ? 'bg-primary text-white border-primary'
                          : 'bg-surface border-border text-text-muted hover:text-text'
                      "
                    >
                      {{ ag.label }}
                    </button>
                  </div>
                </div>
              </div>
            </div>
          </div>

          <!-- Custom Skills (Multi-Agent) -->
          <div class="space-y-3 pt-2 border-t border-border">
            <div class="flex items-center justify-between gap-2">
              <div>
                <h3 class="text-xs font-bold text-text flex items-center gap-1.5">
                  <Wand2 class="w-3.5 h-3.5 text-primary" />
                  Custom Agent Skills (<code class="font-mono">SKILL.md</code> — Hermes, Instinct &amp; Teacher Tati AI)
                </h3>
                <p class="text-[0.68rem] text-text-muted">
                  5 built-in Hermes skills are installed automatically. Add any custom skill below and pick which agent(s) should load it!
                </p>
              </div>
              <button
                type="button"
                @click="addCustomSkill"
                class="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg border border-primary bg-primarySoft dark:bg-bg-secondary text-xs font-bold text-primary hover:opacity-90 cursor-pointer shrink-0"
              >
                <Plus class="w-3.5 h-3.5" /> Add Skill
              </button>
            </div>
            <div v-for="sk in hermesCustomSkills" :key="sk.id" class="rounded-xl border border-border bg-bg-secondary p-3.5 space-y-2.5">
              <div class="grid grid-cols-1 md:grid-cols-12 gap-2.5 items-end">
                <div class="md:col-span-4 space-y-1">
                  <label class="text-[0.65rem] font-bold text-text-muted uppercase">Skill Slug</label>
                  <input v-model="sk.name" type="text" placeholder="e.g. business-english-coach" class="w-full px-2.5 py-1.5 rounded-lg bg-input border border-border text-xs font-mono text-text" />
                </div>
                <div class="md:col-span-6 space-y-1">
                  <label class="text-[0.65rem] font-bold text-text-muted uppercase">Description (when agents should apply it)</label>
                  <input v-model="sk.description" type="text" placeholder="Use when preparing Business English B2/C1 lesson plans..." class="w-full px-2.5 py-1.5 rounded-lg bg-input border border-border text-xs text-text" />
                </div>
                <div class="md:col-span-2 flex items-center justify-end gap-2">
                  <label class="inline-flex items-center gap-1 text-[0.7rem] text-text cursor-pointer">
                    <input v-model="sk.enabled" type="checkbox" class="rounded border-border text-primary" /> On
                  </label>
                  <button type="button" @click="removeCustomSkill(sk.id)" class="p-1.5 rounded-lg border border-border bg-surface text-text-muted hover:text-red-500 cursor-pointer">
                    <Trash2 class="w-3.5 h-3.5" />
                  </button>
                </div>
              </div>
              <div class="flex flex-wrap items-center gap-1.5">
                <span class="text-[0.62rem] font-bold text-text-muted uppercase mr-1">Agents:</span>
                <button
                  v-for="ag in TARGET_AGENT_OPTIONS"
                  :key="ag.id"
                  type="button"
                  @click="toggleTargetAgent(sk, ag.id)"
                  class="px-2 py-0.5 rounded-md text-[0.65rem] font-bold border transition-colors cursor-pointer"
                  :class="
                    sk.target_agents?.includes(ag.id)
                      ? 'bg-primary text-white border-primary'
                      : 'bg-surface border-border text-text-muted hover:text-text'
                  "
                >
                  {{ ag.label }}
                </button>
              </div>
              <textarea
                v-model="sk.content"
                rows="3"
                placeholder="Write Markdown instructions, checklists, or rules for this skill..."
                class="w-full px-3 py-2 rounded-lg bg-input border border-border text-xs font-mono text-text focus:outline-none focus:border-primary"
              />
            </div>
          </div>

          <!-- Custom Agent Plugins -->
          <div class="space-y-3 pt-2 border-t border-border">
            <div class="flex items-center justify-between gap-2">
              <div>
                <h3 class="text-xs font-bold text-text flex items-center gap-1.5">
                  <Puzzle class="w-3.5 h-3.5 text-primary" />
                  Custom Agent Plugins (HTTP APIs, Webhooks, Prompt Extensions &amp; Hermes Packages)
                </h3>
                <p class="text-[0.68rem] text-text-muted">
                  Attach custom plugins to Hermes, Instinct, and/or Teacher Tati AI — HTTP/Webhook plugins can be executed live via <code class="font-mono">tati_run_plugin</code>!
                </p>
              </div>
              <button
                type="button"
                @click="addPlugin"
                class="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg border border-primary bg-primarySoft dark:bg-bg-secondary text-xs font-bold text-primary hover:opacity-90 cursor-pointer shrink-0"
              >
                <Plus class="w-3.5 h-3.5" /> Add Plugin
              </button>
            </div>
            <div v-if="hermesPlugins.length === 0" class="rounded-xl border border-dashed border-border p-3 text-xs text-text-muted">
              No custom plugins added yet. Click <strong>+ Add Plugin</strong> (or ask Hermes in chat) to connect any REST API, Webhook, Prompt Extension, or Hermes package!
            </div>
            <div v-for="plg in hermesPlugins" :key="plg.id" class="rounded-xl border border-border bg-bg-secondary p-3.5 space-y-2.5">
              <div class="grid grid-cols-1 md:grid-cols-12 gap-2.5 items-end">
                <div class="md:col-span-3 space-y-1">
                  <label class="text-[0.65rem] font-bold text-text-muted uppercase">Plugin Name</label>
                  <input v-model="plg.name" type="text" placeholder="e.g. n8n-lesson-sync" class="w-full px-2.5 py-1.5 rounded-lg bg-input border border-border text-xs font-mono text-text" />
                </div>
                <div class="md:col-span-3 space-y-1">
                  <label class="text-[0.65rem] font-bold text-text-muted uppercase">Plugin Type</label>
                  <select v-model="plg.plugin_type" class="w-full px-2.5 py-1.5 rounded-lg bg-input border border-border text-xs text-text">
                    <option v-for="pt in PLUGIN_TYPE_OPTIONS" :key="pt.value" :value="pt.value">{{ pt.label }}</option>
                  </select>
                </div>
                <div class="md:col-span-4 space-y-1">
                  <label class="text-[0.65rem] font-bold text-text-muted uppercase">Description</label>
                  <input v-model="plg.description" type="text" placeholder="What this plugin does for your agents..." class="w-full px-2.5 py-1.5 rounded-lg bg-input border border-border text-xs text-text" />
                </div>
                <div class="md:col-span-2 flex items-center justify-end gap-2">
                  <label class="inline-flex items-center gap-1 text-[0.7rem] text-text cursor-pointer">
                    <input v-model="plg.enabled" type="checkbox" class="rounded border-border text-primary" /> On
                  </label>
                  <button type="button" @click="removePlugin(plg.id)" class="p-1.5 rounded-lg border border-border bg-surface text-text-muted hover:text-red-500 cursor-pointer">
                    <Trash2 class="w-3.5 h-3.5" />
                  </button>
                </div>
              </div>

              <div v-if="plg.plugin_type === 'http_tool' || plg.plugin_type === 'webhook'" class="grid grid-cols-1 md:grid-cols-12 gap-2.5">
                <div class="md:col-span-2 space-y-1">
                  <label class="text-[0.62rem] font-bold text-text-muted uppercase">Method</label>
                  <select v-model="plg.method" class="w-full px-2.5 py-1.5 rounded-lg bg-input border border-border text-xs font-mono text-text">
                    <option value="POST">POST</option>
                    <option value="GET">GET</option>
                    <option value="PUT">PUT</option>
                    <option value="PATCH">PATCH</option>
                    <option value="DELETE">DELETE</option>
                  </select>
                </div>
                <div class="md:col-span-5 space-y-1">
                  <label class="text-[0.62rem] font-bold text-text-muted uppercase">Endpoint URL</label>
                  <input v-model="plg.endpoint_url" type="url" placeholder="https://hooks.example.com/plugin" class="w-full px-2.5 py-1.5 rounded-lg bg-input border border-border text-xs font-mono text-text" />
                </div>
                <div class="md:col-span-5 space-y-1">
                  <label class="text-[0.62rem] font-bold text-text-muted uppercase">Headers JSON (optional)</label>
                  <input v-model="plg.headers_json" type="text" placeholder='{"Authorization": "Bearer ..."}' class="w-full px-2.5 py-1.5 rounded-lg bg-input border border-border text-[0.7rem] font-mono text-text" />
                </div>
              </div>

              <div v-else-if="plg.plugin_type === 'hermes_package'" class="space-y-1">
                <label class="text-[0.62rem] font-bold text-text-muted uppercase">Hermes Package / Repo Ref</label>
                <input v-model="plg.package_ref" type="text" placeholder="e.g. hermes-plugin-google-calendar or git+https://..." class="w-full px-2.5 py-1.5 rounded-lg bg-input border border-border text-xs font-mono text-text" />
              </div>

              <div class="flex flex-wrap items-center gap-1.5">
                <span class="text-[0.62rem] font-bold text-text-muted uppercase mr-1">Agents:</span>
                <button
                  v-for="ag in TARGET_AGENT_OPTIONS"
                  :key="ag.id"
                  type="button"
                  @click="toggleTargetAgent(plg, ag.id)"
                  class="px-2 py-0.5 rounded-md text-[0.65rem] font-bold border transition-colors cursor-pointer"
                  :class="
                    plg.target_agents?.includes(ag.id)
                      ? 'bg-primary text-white border-primary'
                      : 'bg-surface border-border text-text-muted hover:text-text'
                  "
                >
                  {{ ag.label }}
                </button>
              </div>

              <textarea
                v-model="plg.instructions"
                rows="2"
                :placeholder="
                  plg.plugin_type === 'prompt_extension'
                    ? 'Write behavior/pedagogical rules injected directly into the selected agent(s)...'
                    : 'Optional usage instructions & expected JSON payload schema for this plugin...'
                "
                class="w-full px-3 py-2 rounded-lg bg-input border border-border text-xs font-mono text-text focus:outline-none focus:border-primary"
              />
            </div>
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
              @click="loadHermesStatus(true)"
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
            <div class="text-[0.65rem] font-bold uppercase text-text-muted">MCP · Skills · Plugins</div>
            <div class="text-xs font-bold text-text mt-1 truncate">
              {{ (hermesStatus?.mcp_servers_count ?? hermesMcpServers.length) + (hermesEnableTatiMcp ? 1 : 0) }} MCP ·
              {{ (hermesStatus?.builtin_skills_count ?? 5) + (hermesStatus?.custom_skills_count ?? hermesCustomSkills.length) }} Skills ·
              {{ hermesStatus?.plugins_count ?? hermesPlugins.length }} Plugins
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
          <div class="flex flex-wrap items-center justify-between gap-2 border-b border-border pb-3">
            <div class="min-w-0">
              <h3 class="text-sm font-bold text-text flex items-center gap-2 flex-wrap">
                <MessageCircle class="w-4 h-4 text-primary shrink-0" />
                <span>Talk to Hermes Directly</span>
                <span
                  v-if="activeHermesSessionId"
                  class="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[0.62rem] font-bold bg-indigo-100 dark:bg-indigo-900/60 text-indigo-800 dark:text-indigo-200 max-w-[260px] truncate"
                  :title="activeHermesSessionTitle || activeHermesSessionId"
                >
                  Session: {{ activeHermesSessionTitle || activeHermesSessionId }}
                </span>
              </h3>
              <p class="text-xs text-text-muted">
                Ask Hermes naturally or type <code class="font-mono text-primary">/help</code> for Telegram-style slash commands (<code class="font-mono">/model</code>, <code class="font-mono">/notion</code>, <code class="font-mono">/catalog</code>, <code class="font-mono">/students</code>, <code class="font-mono">/new</code>).
              </p>
            </div>
            <div class="flex items-center gap-1.5 shrink-0">
              <button
                v-if="activeHermesSessionId"
                type="button"
                @click="handleBackToDefaultChat"
                class="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg border border-border bg-bg-secondary text-[0.7rem] font-bold text-text hover:border-primary cursor-pointer"
              >
                <ArrowLeft class="w-3.5 h-3.5" /> Dashboard Chat
              </button>
              <button
                type="button"
                @click="handleNewHermesSession"
                :disabled="isSendingHermesChat || isLoadingSessionMessages"
                class="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg border border-primary bg-primarySoft dark:bg-bg-secondary text-[0.7rem] font-bold text-primary hover:opacity-90 disabled:opacity-50 cursor-pointer"
                title="Start a brand-new clean session (/new)"
              >
                <Plus class="w-3.5 h-3.5" /> New
              </button>
              <button
                v-if="hermesChatHistory.length > 0"
                type="button"
                @click="handleClearHermesChat"
                class="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg border border-border bg-bg-secondary text-[0.7rem] font-bold text-text-muted hover:text-text cursor-pointer"
              >
                <Eraser class="w-3.5 h-3.5" /> Clear
              </button>
            </div>
          </div>

          <!-- Active Remote Session Banner -->
          <div
            v-if="activeHermesSessionId"
            class="rounded-xl border border-indigo-300 dark:border-indigo-700 bg-indigo-50 dark:bg-indigo-950/60 px-3.5 py-2 flex items-center justify-between gap-2 text-xs text-indigo-900 dark:text-indigo-100"
          >
            <div class="flex items-center gap-2 min-w-0">
              <Database class="w-3.5 h-3.5 shrink-0" />
              <span class="truncate">
                Viewing &amp; continuing session <strong>{{ activeHermesSessionTitle || activeHermesSessionId }}</strong>
                <span v-if="activeHermesSessionSource" class="opacity-80"> ({{ activeHermesSessionSource }})</span>
              </span>
            </div>
            <span class="font-mono text-[0.65rem] opacity-75 shrink-0 hidden sm:inline">{{ activeHermesSessionId }}</span>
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
              v-if="isLoadingSessionMessages"
              class="h-full min-h-[240px] flex flex-col items-center justify-center text-center text-xs text-text-muted space-y-2"
            >
              <RefreshCw class="w-6 h-6 animate-spin text-primary" />
              <p class="font-bold text-text">Loading Hermes session history...</p>
            </div>

            <div
              v-else-if="hermesChatHistory.length === 0"
              class="h-full min-h-[240px] flex flex-col items-center justify-center text-center text-xs text-text-muted space-y-2"
            >
              <Bot class="w-8 h-8 text-primary opacity-70" />
              <p class="font-bold text-text">Hermes is ready to assist you</p>
              <p class="max-w-md">
                Click a quick command above, click <strong>/</strong> for Telegram-style slash commands, or click any session in <strong>Recent Hermes Sessions</strong> to jump back in.
              </p>
            </div>

            <template v-else>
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
            </template>

            <div v-if="isSendingHermesChat" class="flex justify-start">
              <div class="rounded-2xl px-4 py-2.5 text-xs bg-surface border border-border text-text-muted flex items-center gap-2">
                <RefreshCw class="w-3.5 h-3.5 animate-spin text-primary" />
                Hermes is thinking and running tools...
              </div>
            </div>
          </div>

          <!-- Input Row + Telegram-Style Slash Command Palette -->
          <div class="relative">
            <!-- Floating Slash Command Menu -->
            <div
              v-if="isSlashMenuOpen && filteredSlashCommands.length > 0"
              class="absolute bottom-full left-0 right-0 mb-2 z-30 rounded-2xl border border-primary bg-surface shadow-xl overflow-hidden"
            >
              <div class="px-3.5 py-2 bg-bg-secondary border-b border-border flex items-center justify-between text-[0.68rem]">
                <span class="font-bold text-text flex items-center gap-1.5">
                  <Terminal class="w-3.5 h-3.5 text-primary" />
                  Hermes Slash Commands ({{ filteredSlashCommands.length }})
                </span>
                <button
                  type="button"
                  @click="showSlashPalette = false"
                  class="text-text-muted hover:text-text font-semibold cursor-pointer"
                >
                  Close (Esc)
                </button>
              </div>
              <div class="max-h-60 overflow-y-auto custom-scrollbar divide-y divide-border">
                <button
                  v-for="(cmd, cIdx) in filteredSlashCommands"
                  :key="cmd.command"
                  type="button"
                  @click="handleSelectSlashCommand(cmd)"
                  class="w-full px-3.5 py-2.5 text-left flex items-center justify-between gap-3 transition-colors cursor-pointer"
                  :class="
                    cIdx === slashSelectedIndex
                      ? 'bg-primarySoft dark:bg-bg-secondary text-text'
                      : 'bg-surface hover:bg-bg-secondary text-text'
                  "
                >
                  <div class="min-w-0">
                    <div class="flex items-center gap-2 flex-wrap">
                      <code class="text-xs font-mono font-extrabold text-primary">{{ cmd.command }}</code>
                      <span
                        v-if="cmd.usage !== cmd.command"
                        class="text-[0.65rem] font-mono text-text-muted"
                      >
                        {{ cmd.usage.replace(cmd.command, '').trim() }}
                      </span>
                    </div>
                    <p class="text-[0.68rem] text-text-muted truncate mt-0.5">{{ cmd.description }}</p>
                  </div>
                  <span
                    class="px-2 py-0.5 rounded-md text-[0.6rem] font-bold uppercase shrink-0 border border-border bg-bg-secondary text-text-muted"
                  >
                    {{ SLASH_ARG_COMMANDS.has(cmd.command) ? 'Insert' : 'Run' }}
                  </span>
                </button>
              </div>
            </div>

            <div class="flex items-end gap-2">
              <button
                type="button"
                @click="toggleSlashPalette"
                class="inline-flex items-center justify-center gap-1 px-3 py-3 rounded-xl border text-xs font-mono font-black transition-colors cursor-pointer shrink-0"
                :class="
                  isSlashMenuOpen
                    ? 'bg-primary text-white border-primary'
                    : 'bg-bg-secondary border-border text-text hover:border-primary hover:text-primary'
                "
                title="Open Hermes Slash Commands (/help, /model, /notion, /catalog, /students, /new...)"
              >
                <Terminal class="w-4 h-4" />
                <span>/</span>
              </button>
              <textarea
                ref="hermesInputRef"
                v-model="hermesChatInput"
                @keydown="handleHermesKeydown"
                rows="2"
                placeholder="Type / for commands (/help, /model, /notion, /catalog, /new) or ask Hermes anything... (Enter to send)"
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
            <div class="flex items-center justify-between gap-2">
              <h3 class="text-sm font-bold text-text flex items-center gap-2">
                <Database class="w-4 h-4 text-primary" />
                Recent Hermes Sessions
                <span
                  v-if="hermesStatus?.sessions?.length"
                  class="px-1.5 py-0.5 rounded-full text-[0.62rem] font-extrabold bg-bg-secondary border border-border text-text-muted"
                >
                  {{ hermesStatus.sessions.length }}
                </span>
              </h3>
              <button
                type="button"
                @click="handleNewHermesSession"
                :disabled="isLoadingSessionMessages"
                class="inline-flex items-center gap-1 px-2 py-1 rounded-lg bg-bg-secondary border border-border text-[0.68rem] font-bold text-text hover:border-primary hover:text-primary cursor-pointer"
                title="Start a new Hermes session"
              >
                <Plus class="w-3 h-3" /> New
              </button>
            </div>
            <div
              v-if="!hermesStatus?.sessions?.length"
              class="rounded-xl bg-bg-secondary border border-border p-4 text-xs text-text-muted"
            >
              No remote sessions returned yet (connect <code class="font-mono">HERMES_API_URL</code> to view live sessions).
            </div>
            <div v-else class="space-y-2 max-h-80 overflow-y-auto custom-scrollbar pr-0.5">
              <div
                v-for="(sess, idx) in hermesStatus.sessions"
                :key="sess.id || idx"
                role="button"
                tabindex="0"
                @click="handleOpenHermesSession(sess)"
                @keydown.enter="handleOpenHermesSession(sess)"
                class="group rounded-xl border p-3 space-y-1.5 transition-all cursor-pointer"
                :class="
                  activeHermesSessionId === sess.id || (!activeHermesSessionId && defaultHermesSessionId === sess.id)
                    ? 'bg-primarySoft dark:bg-bg-secondary border-primary shadow-sm'
                    : 'bg-bg-secondary border-border hover:border-primary'
                "
              >
                <div class="flex items-start justify-between gap-2">
                  <div class="min-w-0 flex-1">
                    <div class="text-xs font-bold text-text truncate flex items-center gap-1.5">
                      <span class="truncate">{{ sess.title || sess.id || 'Session' }}</span>
                      <span
                        v-if="activeHermesSessionId === sess.id || (!activeHermesSessionId && defaultHermesSessionId === sess.id)"
                        class="px-1.5 py-0.5 rounded-full text-[0.58rem] font-extrabold uppercase bg-primary text-white shrink-0"
                      >
                        Active
                      </span>
                    </div>
                    <p
                      v-if="sess.preview && sess.preview !== sess.title"
                      class="text-[0.66rem] text-text-muted line-clamp-1 mt-0.5"
                    >
                      {{ sess.preview }}
                    </p>
                  </div>
                  <div class="flex items-center gap-1 shrink-0">
                    <button
                      type="button"
                      @click="handleDeleteHermesSession(sess, $event)"
                      :disabled="deletingSessionId === sess.id"
                      class="p-1 rounded-md text-text-subtle hover:text-red-500 hover:bg-surface transition-colors cursor-pointer"
                      title="Delete session"
                    >
                      <Trash2 class="w-3.5 h-3.5" />
                    </button>
                    <ChevronRight class="w-3.5 h-3.5 text-text-subtle group-hover:text-primary transition-colors" />
                  </div>
                </div>
                <div class="flex items-center justify-between gap-2 text-[0.64rem] text-text-muted">
                  <div class="flex items-center gap-1.5 min-w-0">
                    <span
                      class="px-1.5 py-0.5 rounded font-bold uppercase text-[0.58rem]"
                      :class="
                        (sess.source || sess.platform) === 'telegram'
                          ? 'bg-sky-100 dark:bg-sky-900/60 text-sky-800 dark:text-sky-200'
                          : 'bg-surface border border-border text-text-muted'
                      "
                    >
                      {{ sess.source || sess.platform || 'api' }}
                    </span>
                    <span v-if="sess.message_count !== undefined">
                      {{ sess.message_count }} msg{{ sess.message_count === 1 ? '' : 's' }}
                    </span>
                  </div>
                  <span v-if="sess.last_active || sess.started_at" class="truncate opacity-80">
                    {{ formatSessionTimestamp(sess.last_active || sess.started_at) }}
                  </span>
                </div>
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
          @click="loadPrompts(false)"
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
              @click="loadPrompts(false)"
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
