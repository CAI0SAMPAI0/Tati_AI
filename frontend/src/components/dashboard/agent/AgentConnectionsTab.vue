<script setup lang="ts">
import { ref, computed } from 'vue';
import {
  Server,
  Copy,
  CheckCircle2,
  Cpu,
  Radio,
  Send,
  Eye,
  EyeOff,
  ChevronDown,
  ChevronUp,
  Plus,
  Trash2,
  Wand2,
  Puzzle,
  Plug,
  MessageSquare,
  ExternalLink,
  Video,
  Upload,
  Link2,
  Save,
  RefreshCw,
  HardDrive,
} from 'lucide-vue-next';
import { API_BASE } from '@/api/client';
import { useToast } from '@/composables/useToast';
import type {
  AgentApiDocs,
  HermesProviderDef,
  HermesMcpServerItem,
  HermesCustomSkillItem,
  HermesPluginItem,
  SetupTutorialVideo,
  RagDriveConfigSummary,
} from './types';

const props = defineProps<{
  isProgrammerSandbox: boolean;
  hermesProfileName: string;
  hermesProvider: string;
  hermesModel: string;
  hermesCustomBaseUrl: string;
  hermesAiKeyInput: string;
  hermesAiKeyConfigured: boolean;
  hermesAiKeyMasked: string;
  hermesChannel: 'dashboard' | 'telegram' | 'both';
  hermesContextMode: 'large' | 'compact';
  hermesMaxContextTurns: number;
  hermesEnableTatiMcp: boolean;
  providersCatalog: HermesProviderDef[];
  telegramBotTokenInput: string;
  telegramBotTokenConfigured: boolean;
  telegramBotTokenMasked: string;
  telegramChatId: string;
  telegramAllowedUsers: string;
  hermesMcpServers: HermesMcpServerItem[];
  hermesCustomSkills: HermesCustomSkillItem[];
  hermesPlugins: HermesPluginItem[];
  hermesMcpInfo: any;
  agentApiDocs: AgentApiDocs | null;
  notionApiKeyConfigured: boolean;
  notionWorkspaceName: string;
  notionPagesCount: number;
  ragDriveConfig: RagDriveConfigSummary | null;
  googleDriveEnabled: boolean;
  isSyncingDrive: boolean;
  gatewayOnline: boolean;
  setupVideo: SetupTutorialVideo | null;
  isSavingSetupVideo: boolean;
  isBackgroundVideoUploading: boolean;
  backgroundVideoProgress: number;
  backgroundVideoFileName: string;
  backgroundVideoStageLabel: string;
}>();

const emit = defineEmits<{
  (e: 'update:hermesProfileName', v: string): void;
  (e: 'update:hermesProvider', v: string): void;
  (e: 'update:hermesModel', v: string): void;
  (e: 'update:hermesCustomBaseUrl', v: string): void;
  (e: 'update:hermesAiKeyInput', v: string): void;
  (e: 'update:hermesChannel', v: 'dashboard' | 'telegram' | 'both'): void;
  (e: 'update:hermesContextMode', v: 'large' | 'compact'): void;
  (e: 'update:hermesMaxContextTurns', v: number): void;
  (e: 'update:hermesEnableTatiMcp', v: boolean): void;
  (e: 'update:telegramBotTokenInput', v: string): void;
  (e: 'update:telegramChatId', v: string): void;
  (e: 'update:telegramAllowedUsers', v: string): void;
  (e: 'clear-secret', field: string): void;
  (e: 'add-mcp', preset?: 'github' | 'playwright' | 'fetch'): void;
  (e: 'remove-mcp', id: string): void;
  (e: 'add-skill'): void;
  (e: 'remove-skill', id: string): void;
  (e: 'add-plugin'): void;
  (e: 'remove-plugin', id: string): void;
  (e: 'go-knowledge'): void;
  (e: 'go-whatsapp'): void;
  (e: 'go-rag'): void;
  (e: 'toggle-google-drive', enabled: boolean): void;
  (e: 'sync-drive'): void;
  (e: 'save-setup-video', payload: { mode: 'upload' | 'link'; file: File | null; url: string; title: string; description: string }): void;
  (e: 'delete-setup-video'): void;
  (e: 'cancel-video-upload'): void;
}>();

const toast = useToast();

const showAdvancedEngine = ref(props.isProgrammerSandbox || !props.hermesAiKeyConfigured);
const showRestEndpoints = ref(false);
const showExtensions = ref(false);
const useCustomModelInput = ref(false);
const showHermesAiKey = ref(false);
const showTelegramToken = ref(false);

// Tutorial video state
const showVideoPlayer = ref(false);
const showVideoEditor = ref(false);
const videoMode = ref<'upload' | 'link'>('upload');
const videoTitle = ref("Tutorial: Como configurar o Taty's Agent e Notion");
const videoDesc = ref('Passo a passo rápido para conectar seu Notion e testar o agente.');
const videoUrl = ref('');
const videoFile = ref<File | null>(null);

const selectedProviderDef = computed<HermesProviderDef>(() => {
  return (
    props.providersCatalog.find((p) => p.id === props.hermesProvider) ||
    props.providersCatalog[0] || {
      id: 'openrouter',
      label: 'OpenRouter',
      env_var: 'OPENROUTER_API_KEY',
      default_base_url: 'https://openrouter.ai/api/v1',
      key_placeholder: 'sk-or-v1-...',
      description: '',
      models: ['google/gemini-2.5-flash'],
    }
  );
});

const resolvedSetupVideoSrc = computed(() => {
  const raw = props.setupVideo?.embed_url || props.setupVideo?.video_url || '';
  if (!raw) return '';
  if (/^https?:\/\//i.test(raw)) return raw;
  const base = API_BASE.replace(/\/$/, '');
  return `${base}${raw.startsWith('/') ? raw : `/${raw}`}`;
});

const CHANNEL_OPTIONS: Array<{ id: 'dashboard' | 'telegram' | 'both'; title: string; desc: string }> = [
  { id: 'dashboard', title: 'Somente Dashboard', desc: 'Converse e teste o agente direto aqui no painel.' },
  { id: 'telegram', title: 'Telegram', desc: 'Fale com o Hermes no celular pelo seu bot privado.' },
  { id: 'both', title: 'Dashboard + Telegram', desc: 'Use o painel e o Telegram juntos com a mesma memória.' },
];

const PLUGIN_TYPES = [
  { value: 'http_tool', label: 'Ferramenta HTTP (REST)' },
  { value: 'webhook', label: 'Webhook (n8n / Planilhas / Agenda)' },
  { value: 'prompt_extension', label: 'Regra de comportamento' },
  { value: 'hermes_package', label: 'Pacote Hermes' },
];

function handleProviderSelect(event: Event) {
  const nextId = (event.target as HTMLSelectElement).value;
  emit('update:hermesProvider', nextId);
  const found = props.providersCatalog.find((p) => p.id === nextId);
  if (found && found.models.length > 0 && !found.models.includes(props.hermesModel)) {
    emit('update:hermesModel', found.models[0]);
  }
}

async function copyMcpJson() {
  const snippet = props.hermesMcpInfo?.client_config_example
    ? JSON.stringify(props.hermesMcpInfo.client_config_example, null, 2)
    : JSON.stringify(
        {
          mcpServers: {
            'tati-ai': {
              url: `${API_BASE.replace(/\/$/, '')}/dashboard/config/hermes/mcp`,
              headers: {
                Authorization: 'Bearer <HERMES_API_KEY>',
                'X-Hermes-Profile': props.hermesProfileName || 'tatiana',
              },
            },
          },
        },
        null,
        2,
      );
  try {
    await navigator.clipboard.writeText(snippet);
    toast.success('Configuração MCP copiada!');
  } catch {
    toast.error('Não foi possível copiar automaticamente.');
  }
}

async function copyRestCurl() {
  const base = props.agentApiDocs?.rest_base_url || `${API_BASE.replace(/\/$/, '')}/agent`;
  const cmd = `curl -H "Authorization: Bearer <HERMES_API_KEY>" -H "X-Hermes-Profile: ${props.hermesProfileName || 'tatiana'}" "${base}/reports/monthly"`;
  try {
    await navigator.clipboard.writeText(cmd);
    toast.success('Exemplo cURL da API REST copiado!');
  } catch {
    toast.error('Não foi possível copiar automaticamente.');
  }
}

function openVideoEditor() {
  if (props.setupVideo) {
    videoTitle.value = props.setupVideo.title || videoTitle.value;
    videoDesc.value = props.setupVideo.description || '';
    videoUrl.value = props.setupVideo.source_type === 'link' ? props.setupVideo.video_url || '' : '';
    videoMode.value = props.setupVideo.source_type === 'link' ? 'link' : 'upload';
  }
  videoFile.value = null;
  showVideoEditor.value = true;
}

function onVideoFileChange(e: Event) {
  const input = e.target as HTMLInputElement;
  videoFile.value = input?.files?.[0] || null;
}

function submitVideo() {
  emit('save-setup-video', {
    mode: videoMode.value,
    file: videoFile.value,
    url: videoUrl.value,
    title: videoTitle.value,
    description: videoDesc.value,
  });
  showVideoEditor.value = false;
}
</script>

<template>
  <div class="space-y-6">
    <!-- Resumo das Conexões Ativas -->
    <div class="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-4">
      <!-- 1. API do App & MCP -->
      <div class="bg-surface border border-border rounded-2xl p-5 flex flex-col justify-between gap-4">
        <div class="space-y-2">
          <div class="flex items-center justify-between gap-2">
            <div class="w-9 h-9 rounded-xl bg-primarySoft dark:bg-bg-secondary text-primary flex items-center justify-center">
              <Server class="w-4.5 h-4.5" />
            </div>
            <span
              class="px-2.5 py-0.5 rounded-full text-[0.68rem] font-bold"
              :class="
                agentApiDocs?.api_key_configured !== false
                  ? 'bg-emerald-100 dark:bg-emerald-900/40 text-emerald-700 dark:text-emerald-300'
                  : 'bg-amber-100 dark:bg-amber-900/40 text-amber-800 dark:text-amber-200'
              "
            >
              {{ agentApiDocs?.api_key_configured !== false ? 'API pronta' : 'Definir HERMES_API_KEY' }}
            </span>
          </div>
          <h3 class="text-sm font-display font-bold text-text">API do App &amp; MCP</h3>
          <p class="text-xs text-text-muted leading-relaxed">
            Lê e grava alunos, trilhas, atividades, avaliações mensais e relatório da Taty via REST e MCP ({{ agentApiDocs?.tools_count || 41 }} ferramentas).
          </p>
        </div>
        <button
          type="button"
          @click="showRestEndpoints = !showRestEndpoints"
          class="w-full py-2 px-3 rounded-xl border border-border bg-bg-secondary text-xs font-bold text-text hover:border-primary transition-colors cursor-pointer"
        >
          {{ showRestEndpoints ? 'Ocultar endpoints' : 'Ver endpoints e credenciais' }}
        </button>
      </div>

      <!-- 2. Google Drive (via RAG) -->
      <div class="bg-surface border border-border rounded-2xl p-5 flex flex-col justify-between gap-4">
        <div class="space-y-2">
          <div class="flex items-center justify-between gap-2">
            <div class="w-9 h-9 rounded-xl bg-sky-100/80 dark:bg-sky-900/30 text-sky-700 dark:text-sky-300 flex items-center justify-center">
              <HardDrive class="w-4.5 h-4.5" />
            </div>
            <span
              class="px-2.5 py-0.5 rounded-full text-[0.68rem] font-bold"
              :class="
                ragDriveConfig?.folder_id
                  ? 'bg-emerald-100 dark:bg-emerald-900/40 text-emerald-700 dark:text-emerald-300'
                  : 'bg-amber-100 dark:bg-amber-900/40 text-amber-800 dark:text-amber-200'
              "
            >
              {{ ragDriveConfig?.folder_id ? 'Conectado ao RAG' : 'Configurar pasta' }}
            </span>
          </div>
          <div class="flex items-center justify-between gap-2">
            <h3 class="text-sm font-display font-bold text-text">Google Drive</h3>
            <label class="inline-flex items-center gap-1.5 text-[0.7rem] font-semibold text-text-muted cursor-pointer">
              <input
                type="checkbox"
                :checked="googleDriveEnabled"
                @change="emit('toggle-google-drive', ($event.target as HTMLInputElement).checked)"
                class="rounded border-border text-primary focus:ring-primary"
              />
              Usar no agente
            </label>
          </div>
          <p class="text-xs text-text-muted leading-relaxed">
            <template v-if="ragDriveConfig?.folder_id">
              {{ (ragDriveConfig.selected_folder_ids?.length || ragDriveConfig.subfolders?.length || 0) }} pasta(s) vinculada(s) no RAG — o agente consulta todos os PDFs e materiais via <code class="font-mono">tati_search_rag</code>.
            </template>
            <template v-else>
              Conecte sua pasta do Google Drive em <strong>RAG &amp; Knowledge</strong> para o agente pesquisar suas apostilas e materiais.
            </template>
          </p>
        </div>
        <div class="flex items-center gap-2">
          <button
            type="button"
            @click="emit('go-rag')"
            class="flex-1 inline-flex items-center justify-center gap-1 py-2 px-2.5 rounded-xl border border-border bg-bg-secondary text-xs font-bold text-text hover:border-primary transition-colors cursor-pointer"
          >
            Abrir RAG
            <ExternalLink class="w-3 h-3" />
          </button>
          <button
            v-if="ragDriveConfig?.folder_id"
            type="button"
            @click="emit('sync-drive')"
            :disabled="isSyncingDrive || Boolean(ragDriveConfig?.job?.running)"
            class="inline-flex items-center justify-center gap-1 py-2 px-3 rounded-xl bg-primarySoft dark:bg-bg-secondary border border-primary/40 text-xs font-bold text-primary hover:border-primary disabled:opacity-50 transition-colors cursor-pointer"
            title="Sincronizar pasta do Google Drive agora"
          >
            <RefreshCw class="w-3.5 h-3.5" :class="{ 'animate-spin': isSyncingDrive || ragDriveConfig?.job?.running }" />
            Sync
          </button>
        </div>
      </div>

      <!-- 3. Notion -->
      <div class="bg-surface border border-border rounded-2xl p-5 flex flex-col justify-between gap-4">
        <div class="space-y-2">
          <div class="flex items-center justify-between gap-2">
            <div class="w-9 h-9 rounded-xl bg-bg-secondary border border-border flex items-center justify-center font-display font-bold text-text">
              N
            </div>
            <span
              class="px-2.5 py-0.5 rounded-full text-[0.68rem] font-bold"
              :class="
                notionApiKeyConfigured
                  ? 'bg-emerald-100 dark:bg-emerald-900/40 text-emerald-700 dark:text-emerald-300'
                  : 'bg-amber-100 dark:bg-amber-900/40 text-amber-800 dark:text-amber-200'
              "
            >
              {{ notionApiKeyConfigured ? 'Conectado' : 'Não conectado' }}
            </span>
          </div>
          <h3 class="text-sm font-display font-bold text-text">Notion</h3>
          <p class="text-xs text-text-muted leading-relaxed">
            <template v-if="notionApiKeyConfigured">
              {{ notionWorkspaceName || 'Workspace conectado' }} com {{ notionPagesCount }} página(s) autorizada(s) e subpáginas automáticas.
            </template>
            <template v-else>
              Conecte seu Notion na aba Conhecimento para o agente consultar seus materiais.
            </template>
          </p>
        </div>
        <button
          type="button"
          @click="emit('go-knowledge')"
          class="w-full py-2 px-3 rounded-xl border border-border bg-bg-secondary text-xs font-bold text-text hover:border-primary transition-colors cursor-pointer"
        >
          Gerenciar páginas no Conhecimento
        </button>
      </div>

      <!-- 3. WhatsApp (WAHA — Somente notificações já configuradas) -->
      <div class="bg-surface border border-border rounded-2xl p-5 flex flex-col justify-between gap-4">
        <div class="space-y-2">
          <div class="flex items-center justify-between gap-2">
            <div class="w-9 h-9 rounded-xl bg-emerald-100/70 dark:bg-emerald-900/30 text-emerald-700 dark:text-emerald-300 flex items-center justify-center">
              <MessageSquare class="w-4.5 h-4.5" />
            </div>
            <span class="px-2.5 py-0.5 rounded-full text-[0.68rem] font-bold bg-bg-secondary border border-border text-text-muted">
              Apenas notificações
            </span>
          </div>
          <h3 class="text-sm font-display font-bold text-text">WhatsApp (WAHA)</h3>
          <p class="text-xs text-text-muted leading-relaxed">
            Mantido exclusivamente para as notificações já configuradas no sistema. Sem conversa automática pelo agente até autorização da Tatiana.
          </p>
        </div>
        <button
          type="button"
          @click="emit('go-whatsapp')"
          class="w-full inline-flex items-center justify-center gap-1.5 py-2 px-3 rounded-xl border border-border bg-bg-secondary text-xs font-bold text-text hover:border-primary transition-colors cursor-pointer"
        >
          Abrir WhatsApp Config
          <ExternalLink class="w-3.5 h-3.5" />
        </button>
      </div>
    </div>

    <!-- Detalhes da API REST /agent/* & MCP (Ponto-chave pro Caio) -->
    <section v-if="showRestEndpoints" class="bg-surface border border-primary/40 rounded-2xl p-6 space-y-4">
      <div class="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h3 class="text-sm font-display font-bold text-text">API do Taty's Agent (REST + MCP)</h3>
          <p class="text-xs text-text-muted">
            Autenticação via <code class="font-mono text-text">Authorization: Bearer &lt;HERMES_API_KEY&gt;</code> e header opcional <code class="font-mono text-text">X-Hermes-Profile: {{ hermesProfileName }}</code>.
          </p>
        </div>
        <div class="flex flex-wrap gap-2">
          <button
            type="button"
            @click="copyRestCurl"
            class="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-border bg-bg-secondary text-xs font-bold text-text hover:border-primary cursor-pointer"
          >
            <Copy class="w-3.5 h-3.5" />
            Copiar cURL REST
          </button>
          <button
            type="button"
            @click="copyMcpJson"
            class="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-primary text-white text-xs font-bold hover:bg-primary-hover cursor-pointer"
          >
            <Copy class="w-3.5 h-3.5" />
            Copiar JSON MCP
          </button>
        </div>
      </div>

      <div class="grid grid-cols-1 md:grid-cols-2 gap-3 text-xs">
        <div class="rounded-xl bg-bg-secondary p-3 border border-border">
          <div class="text-[0.68rem] font-semibold text-text-muted">Base URL REST</div>
          <div class="font-mono text-text mt-0.5 break-all">
            {{ agentApiDocs?.rest_base_url || `${API_BASE.replace(/\/$/, '')}/agent` }}
          </div>
        </div>
        <div class="rounded-xl bg-bg-secondary p-3 border border-border">
          <div class="text-[0.68rem] font-semibold text-text-muted">Endpoint MCP (JSON-RPC 2.0)</div>
          <div class="font-mono text-text mt-0.5 break-all">
            {{ agentApiDocs?.mcp_url || `${API_BASE.replace(/\/$/, '')}/dashboard/config/hermes/mcp` }}
          </div>
        </div>
      </div>

      <div class="rounded-xl border border-border overflow-hidden">
        <div class="divide-y divide-border text-xs">
          <div
            v-for="ep in agentApiDocs?.endpoints || []"
            :key="`${ep.method}-${ep.path}`"
            class="px-3.5 py-2.5 flex flex-col sm:flex-row sm:items-center justify-between gap-1.5 bg-bg-secondary/30"
          >
            <div class="flex items-center gap-2 min-w-0">
              <span
                class="px-1.5 py-0.5 rounded text-[0.65rem] font-mono font-bold shrink-0"
                :class="
                  ep.method === 'POST'
                    ? 'bg-emerald-100 dark:bg-emerald-900/40 text-emerald-700 dark:text-emerald-300'
                    : 'bg-primarySoft dark:bg-surface text-primary'
                "
              >
                {{ ep.method }}
              </span>
              <code class="font-mono text-text truncate">{{ ep.path }}</code>
            </div>
            <span class="text-text-muted text-[0.72rem]">{{ ep.summary }}</span>
          </div>
        </div>
      </div>
    </section>

    <!-- Canal do Hermes (Dashboard / Telegram) -->
    <section class="bg-surface border border-border rounded-2xl p-6 space-y-4">
      <div class="flex items-center gap-3">
        <div class="w-9 h-9 rounded-xl bg-primarySoft dark:bg-bg-secondary text-primary flex items-center justify-center shrink-0">
          <Radio class="w-4.5 h-4.5" />
        </div>
        <div>
          <h2 class="text-base font-display font-bold text-text">Canal de conversa com o Hermes</h2>
          <p class="text-xs text-text-muted">Escolha se prefere falar com o agente só pelo Dashboard ou também no Telegram.</p>
        </div>
      </div>

      <div class="grid grid-cols-1 sm:grid-cols-3 gap-3">
        <button
          v-for="opt in CHANNEL_OPTIONS"
          :key="opt.id"
          type="button"
          @click="emit('update:hermesChannel', opt.id)"
          class="text-left p-4 rounded-xl border transition-colors cursor-pointer"
          :class="
            hermesChannel === opt.id
              ? 'bg-primarySoft/60 dark:bg-bg-secondary border-primary'
              : 'bg-bg-secondary/40 border-border hover:border-primary/50'
          "
        >
          <div class="flex items-center justify-between gap-2">
            <span class="text-xs font-bold text-text">{{ opt.title }}</span>
            <span
              class="w-3.5 h-3.5 rounded-full border-2 shrink-0"
              :class="hermesChannel === opt.id ? 'border-primary bg-primary' : 'border-text-subtle'"
            />
          </div>
          <p class="text-[0.72rem] text-text-muted mt-1 leading-snug">{{ opt.desc }}</p>
        </button>
      </div>

      <!-- Campos Telegram (exibidos apenas quando selecionado) -->
      <div
        v-if="hermesChannel === 'telegram' || hermesChannel === 'both'"
        class="rounded-xl border border-border bg-bg-secondary/60 p-4 space-y-3"
      >
        <div class="text-xs font-bold text-text flex items-center gap-2">
          <Send class="w-4 h-4 text-sky-500" />
          Credenciais do Bot Telegram
        </div>
        <div class="grid grid-cols-1 md:grid-cols-3 gap-4">
          <div class="space-y-1">
            <div class="flex items-center justify-between">
              <label class="text-xs font-semibold text-text">Bot Token (@BotFather)</label>
              <button
                v-if="telegramBotTokenConfigured"
                type="button"
                @click="emit('clear-secret', 'telegram_bot_token')"
                class="text-[0.68rem] font-semibold text-rose-500 hover:underline cursor-pointer"
              >
                Remover
              </button>
            </div>
            <div class="relative">
              <input
                :value="telegramBotTokenInput"
                @input="emit('update:telegramBotTokenInput', ($event.target as HTMLInputElement).value)"
                :type="showTelegramToken ? 'text' : 'password'"
                :placeholder="telegramBotTokenConfigured ? `Salvo (${telegramBotTokenMasked})` : '123456:ABC...'"
                autocomplete="off"
                class="w-full pl-3 pr-9 py-2 rounded-xl bg-input border border-border text-xs text-text focus:outline-none focus:border-primary"
              />
              <button
                type="button"
                @click="showTelegramToken = !showTelegramToken"
                class="absolute right-2.5 top-1/2 -translate-y-1/2 text-text-subtle hover:text-text cursor-pointer"
              >
                <EyeOff v-if="showTelegramToken" class="w-3.5 h-3.5" />
                <Eye v-else class="w-3.5 h-3.5" />
              </button>
            </div>
          </div>
          <div class="space-y-1">
            <label class="text-xs font-semibold text-text">Seu Chat ID no Telegram</label>
            <input
              :value="telegramChatId"
              @input="emit('update:telegramChatId', ($event.target as HTMLInputElement).value)"
              type="text"
              placeholder="Ex.: 8466292527"
              class="w-full px-3 py-2 rounded-xl bg-input border border-border text-xs font-mono text-text focus:outline-none focus:border-primary"
            />
          </div>
          <div class="space-y-1">
            <label class="text-xs font-semibold text-text">IDs permitidos (opcional)</label>
            <input
              :value="telegramAllowedUsers"
              @input="emit('update:telegramAllowedUsers', ($event.target as HTMLInputElement).value)"
              type="text"
              placeholder="Separados por vírgula"
              class="w-full px-3 py-2 rounded-xl bg-input border border-border text-xs font-mono text-text focus:outline-none focus:border-primary"
            />
          </div>
        </div>
      </div>
    </section>

    <!-- Motor Hermes na VPS (IA, Modelo, Chaves & Extensões — colapsável para não poluir a tela) -->
    <section class="bg-surface border border-border rounded-2xl p-6 space-y-4">
      <div class="flex flex-wrap items-center justify-between gap-3">
        <div class="flex items-center gap-3">
          <div class="w-9 h-9 rounded-xl bg-primarySoft dark:bg-bg-secondary text-primary flex items-center justify-center shrink-0">
            <Cpu class="w-4.5 h-4.5" />
          </div>
          <div>
            <div class="flex items-center gap-2 flex-wrap">
              <h2 class="text-base font-display font-bold text-text">Motor Hermes na VPS (IA e modelo)</h2>
              <span
                v-if="hermesAiKeyConfigured"
                class="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[0.68rem] font-bold bg-emerald-100 dark:bg-emerald-900/40 text-emerald-700 dark:text-emerald-300"
              >
                <CheckCircle2 class="w-3 h-3" /> Chave salva
              </span>
            </div>
            <p class="text-xs text-text-muted">
              Provedor atual: <strong class="text-text">{{ hermesProvider }}</strong> — Modelo: <code class="font-mono text-text">{{ hermesModel }}</code>
            </p>
          </div>
        </div>

        <button
          type="button"
          @click="showAdvancedEngine = !showAdvancedEngine"
          class="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-border bg-bg-secondary text-xs font-semibold text-text hover:border-primary cursor-pointer"
        >
          <ChevronUp v-if="showAdvancedEngine" class="w-3.5 h-3.5" />
          <ChevronDown v-else class="w-3.5 h-3.5" />
          {{ showAdvancedEngine ? 'Ocultar ajustes técnicos' : 'Ajustar modelo e chaves' }}
        </button>
      </div>

      <div v-if="showAdvancedEngine" class="pt-2 border-t border-border space-y-5">
        <div class="grid grid-cols-1 md:grid-cols-2 gap-4">
          <div class="space-y-1.5">
            <label class="text-xs font-semibold text-text">Provedor de IA</label>
            <select
              :value="hermesProvider"
              @change="handleProviderSelect"
              class="w-full px-3 py-2.5 rounded-xl bg-input border border-border text-xs text-text focus:outline-none focus:border-primary"
            >
              <option v-for="p in providersCatalog" :key="p.id" :value="p.id">{{ p.label }}</option>
            </select>
          </div>

          <div class="space-y-1.5">
            <div class="flex items-center justify-between">
              <label class="text-xs font-semibold text-text">Modelo de IA</label>
              <button
                type="button"
                @click="useCustomModelInput = !useCustomModelInput"
                class="text-[0.7rem] font-semibold text-primary hover:underline cursor-pointer"
              >
                {{ useCustomModelInput ? 'Escolher da lista' : 'Digitar ID customizado' }}
              </button>
            </div>
            <select
              v-if="!useCustomModelInput && selectedProviderDef.models.length > 0"
              :value="hermesModel"
              @change="emit('update:hermesModel', ($event.target as HTMLSelectElement).value)"
              class="w-full px-3 py-2.5 rounded-xl bg-input border border-border text-xs font-mono text-text focus:outline-none focus:border-primary"
            >
              <option v-for="m in selectedProviderDef.models" :key="m" :value="m">{{ m }}</option>
            </select>
            <input
              v-else
              :value="hermesModel"
              @input="emit('update:hermesModel', ($event.target as HTMLInputElement).value)"
              type="text"
              placeholder="Ex.: google/gemini-2.5-flash"
              class="w-full px-3 py-2.5 rounded-xl bg-input border border-border text-xs font-mono text-text focus:outline-none focus:border-primary"
            />
          </div>

          <div class="space-y-1.5">
            <div class="flex items-center justify-between">
              <label class="text-xs font-semibold text-text">
                Chave API ({{ selectedProviderDef.env_var }})
              </label>
              <button
                v-if="hermesAiKeyConfigured"
                type="button"
                @click="emit('clear-secret', 'hermes_ai_api_key')"
                class="text-[0.68rem] font-semibold text-rose-500 hover:underline cursor-pointer"
              >
                Remover chave
              </button>
            </div>
            <div class="relative">
              <input
                :value="hermesAiKeyInput"
                @input="emit('update:hermesAiKeyInput', ($event.target as HTMLInputElement).value)"
                :type="showHermesAiKey ? 'text' : 'password'"
                :placeholder="hermesAiKeyConfigured ? `Salva (${hermesAiKeyMasked}) — deixe vazio para manter` : selectedProviderDef.key_placeholder"
                autocomplete="off"
                class="w-full pl-3 pr-9 py-2.5 rounded-xl bg-input border border-border text-xs text-text focus:outline-none focus:border-primary"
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
          </div>

          <div v-if="hermesProvider === 'custom'" class="space-y-1.5">
            <label class="text-xs font-semibold text-text">Base URL OpenAI-Compatible</label>
            <input
              :value="hermesCustomBaseUrl"
              @input="emit('update:hermesCustomBaseUrl', ($event.target as HTMLInputElement).value)"
              type="url"
              placeholder="https://api.groq.com/openai/v1"
              class="w-full px-3 py-2.5 rounded-xl bg-input border border-border text-xs font-mono text-text focus:outline-none focus:border-primary"
            />
          </div>
          <div v-else-if="isProgrammerSandbox" class="space-y-1.5">
            <label class="text-xs font-semibold text-text">Perfil Hermes na VPS (Sandbox dev)</label>
            <input
              :value="hermesProfileName"
              @input="emit('update:hermesProfileName', ($event.target as HTMLInputElement).value)"
              type="text"
              placeholder="programador"
              class="w-full px-3 py-2.5 rounded-xl bg-input border border-border text-xs font-mono text-text focus:outline-none focus:border-primary"
            />
          </div>

          <div class="space-y-1.5">
            <label class="text-xs font-semibold text-text">Modo de contexto</label>
            <select
              :value="hermesContextMode"
              @change="emit('update:hermesContextMode', ($event.target as HTMLSelectElement).value as any)"
              class="w-full px-3 py-2.5 rounded-xl bg-input border border-border text-xs text-text focus:outline-none focus:border-primary"
            >
              <option value="large">Amplo (Recomendado — múltiplas ferramentas e Notion completo)</option>
              <option value="compact">Compacto (Modelos menores / limite de tokens)</option>
            </select>
          </div>

          <div class="space-y-1.5">
            <label class="text-xs font-semibold text-text">Memória de conversa</label>
            <select
              :value="hermesMaxContextTurns"
              @change="emit('update:hermesMaxContextTurns', Number(($event.target as HTMLSelectElement).value))"
              class="w-full px-3 py-2.5 rounded-xl bg-input border border-border text-xs text-text focus:outline-none focus:border-primary"
            >
              <option :value="8">8 turnos</option>
              <option :value="16">16 turnos</option>
              <option :value="20">20 turnos (Padrão)</option>
              <option :value="30">30 turnos</option>
              <option :value="40">40 turnos</option>
            </select>
          </div>
        </div>

        <label class="inline-flex items-center gap-2 text-xs font-semibold text-text cursor-pointer">
          <input
            :checked="hermesEnableTatiMcp"
            @change="emit('update:hermesEnableTatiMcp', ($event.target as HTMLInputElement).checked)"
            type="checkbox"
            class="rounded border-border text-primary focus:ring-primary"
          />
          Registrar automaticamente o MCP do Tati_AI no Hermes da VPS ao sincronizar
        </label>

        <!-- Extensões opcionais (MCPs externos, Planilhas/Agenda via Webhooks/Plugins, Skills customizadas) -->
        <div class="pt-3 border-t border-border/70 space-y-3">
          <button
            type="button"
            @click="showExtensions = !showExtensions"
            class="inline-flex items-center gap-1.5 text-xs font-bold text-primary hover:underline cursor-pointer"
          >
            <ChevronUp v-if="showExtensions" class="w-3.5 h-3.5" />
            <ChevronDown v-else class="w-3.5 h-3.5" />
            Conexões extras (Planilhas, Agenda, Webhooks, MCPs e Skills customizadas)
          </button>

          <div v-if="showExtensions" class="space-y-5 pt-2">
            <!-- Webhooks / Plugins (ex: Planilhas, Agenda, n8n) -->
            <div class="space-y-2.5">
              <div class="flex items-center justify-between gap-2">
                <div class="text-xs font-bold text-text flex items-center gap-1.5">
                  <Puzzle class="w-3.5 h-3.5 text-primary" />
                  Plugins e Webhooks (Planilhas, Agenda, n8n)
                </div>
                <button
                  type="button"
                  @click="emit('add-plugin')"
                  class="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-primary bg-primarySoft dark:bg-bg-secondary text-xs font-bold text-primary cursor-pointer"
                >
                  <Plus class="w-3.5 h-3.5" /> Adicionar plugin
                </button>
              </div>
              <div
                v-for="plg in hermesPlugins"
                :key="plg.id"
                class="rounded-xl border border-border bg-bg-secondary/60 p-3 space-y-2"
              >
                <div class="grid grid-cols-1 md:grid-cols-12 gap-2 items-center">
                  <input v-model="plg.name" type="text" placeholder="Nome (ex.: google-sheets-sync)" class="md:col-span-3 px-2.5 py-1.5 rounded-lg bg-input border border-border text-xs font-mono text-text" />
                  <select v-model="plg.plugin_type" class="md:col-span-3 px-2.5 py-1.5 rounded-lg bg-input border border-border text-xs text-text">
                    <option v-for="pt in PLUGIN_TYPES" :key="pt.value" :value="pt.value">{{ pt.label }}</option>
                  </select>
                  <input v-model="plg.endpoint_url" v-if="plg.plugin_type === 'http_tool' || plg.plugin_type === 'webhook'" type="url" placeholder="https://..." class="md:col-span-4 px-2.5 py-1.5 rounded-lg bg-input border border-border text-xs font-mono text-text" />
                  <input v-model="plg.description" v-else type="text" placeholder="Descrição" class="md:col-span-4 px-2.5 py-1.5 rounded-lg bg-input border border-border text-xs text-text" />
                  <div class="md:col-span-2 flex items-center justify-end gap-2">
                    <label class="text-xs text-text inline-flex items-center gap-1"><input v-model="plg.enabled" type="checkbox" class="rounded text-primary" /> Ativo</label>
                    <button type="button" @click="emit('remove-plugin', plg.id)" class="p-1.5 text-text-muted hover:text-rose-500 cursor-pointer"><Trash2 class="w-3.5 h-3.5" /></button>
                  </div>
                </div>
                <textarea v-model="plg.instructions" rows="2" placeholder="Instruções de uso para o agente..." class="w-full px-2.5 py-1.5 rounded-lg bg-input border border-border text-xs text-text" />
              </div>
            </div>

            <!-- Servidores MCP Externos -->
            <div class="space-y-2.5">
              <div class="flex items-center justify-between gap-2">
                <div class="text-xs font-bold text-text flex items-center gap-1.5">
                  <Plug class="w-3.5 h-3.5 text-primary" />
                  Servidores MCP externos
                </div>
                <button
                  type="button"
                  @click="emit('add-mcp')"
                  class="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-primary bg-primarySoft dark:bg-bg-secondary text-xs font-bold text-primary cursor-pointer"
                >
                  <Plus class="w-3.5 h-3.5" /> Adicionar MCP
                </button>
              </div>
              <div
                v-for="srv in hermesMcpServers"
                :key="srv.id"
                class="rounded-xl border border-border bg-bg-secondary/60 p-3 grid grid-cols-1 md:grid-cols-12 gap-2 items-center"
              >
                <input v-model="srv.name" type="text" placeholder="Nome (ex.: google-calendar)" class="md:col-span-3 px-2.5 py-1.5 rounded-lg bg-input border border-border text-xs font-mono text-text" />
                <select v-model="srv.transport" class="md:col-span-2 px-2.5 py-1.5 rounded-lg bg-input border border-border text-xs text-text">
                  <option value="http">HTTP</option>
                  <option value="sse">SSE</option>
                  <option value="stdio">stdio</option>
                </select>
                <input v-if="srv.transport !== 'stdio'" v-model="srv.url" type="url" placeholder="https://.../mcp" class="md:col-span-5 px-2.5 py-1.5 rounded-lg bg-input border border-border text-xs font-mono text-text" />
                <input v-else v-model="srv.command" type="text" placeholder="npx / uvx" class="md:col-span-5 px-2.5 py-1.5 rounded-lg bg-input border border-border text-xs font-mono text-text" />
                <div class="md:col-span-2 flex items-center justify-end gap-2">
                  <label class="text-xs text-text inline-flex items-center gap-1"><input v-model="srv.enabled" type="checkbox" class="rounded text-primary" /> Ativo</label>
                  <button type="button" @click="emit('remove-mcp', srv.id)" class="p-1.5 text-text-muted hover:text-rose-500 cursor-pointer"><Trash2 class="w-3.5 h-3.5" /></button>
                </div>
              </div>
            </div>

            <!-- Skills Customizadas -->
            <div class="space-y-2.5">
              <div class="flex items-center justify-between gap-2">
                <div class="text-xs font-bold text-text flex items-center gap-1.5">
                  <Wand2 class="w-3.5 h-3.5 text-primary" />
                  Skills customizadas (SKILL.md)
                </div>
                <button
                  type="button"
                  @click="emit('add-skill')"
                  class="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-primary bg-primarySoft dark:bg-bg-secondary text-xs font-bold text-primary cursor-pointer"
                >
                  <Plus class="w-3.5 h-3.5" /> Adicionar skill
                </button>
              </div>
              <div
                v-for="sk in hermesCustomSkills"
                :key="sk.id"
                class="rounded-xl border border-border bg-bg-secondary/60 p-3 space-y-2"
              >
                <div class="grid grid-cols-1 md:grid-cols-12 gap-2 items-center">
                  <input v-model="sk.name" type="text" placeholder="slug-da-skill" class="md:col-span-4 px-2.5 py-1.5 rounded-lg bg-input border border-border text-xs font-mono text-text" />
                  <input v-model="sk.description" type="text" placeholder="Quando usar esta skill..." class="md:col-span-6 px-2.5 py-1.5 rounded-lg bg-input border border-border text-xs text-text" />
                  <div class="md:col-span-2 flex items-center justify-end gap-2">
                    <label class="text-xs text-text inline-flex items-center gap-1"><input v-model="sk.enabled" type="checkbox" class="rounded text-primary" /> Ativa</label>
                    <button type="button" @click="emit('remove-skill', sk.id)" class="p-1.5 text-text-muted hover:text-rose-500 cursor-pointer"><Trash2 class="w-3.5 h-3.5" /></button>
                  </div>
                </div>
                <textarea v-model="sk.content" rows="2" placeholder="Instruções em Markdown..." class="w-full px-2.5 py-1.5 rounded-lg bg-input border border-border text-xs font-mono text-text" />
              </div>
            </div>
          </div>
        </div>
      </div>
    </section>

    <!-- Vídeo Tutorial (compacto; gerenciado pelo programador) -->
    <section
      v-if="setupVideo?.video_url || isProgrammerSandbox"
      class="bg-surface border border-border rounded-2xl p-5 space-y-4"
    >
      <div class="flex flex-wrap items-center justify-between gap-3">
        <div class="flex items-center gap-3">
          <div class="w-9 h-9 rounded-xl bg-primarySoft dark:bg-bg-secondary text-primary flex items-center justify-center shrink-0">
            <Video class="w-4.5 h-4.5" />
          </div>
          <div>
            <h3 class="text-sm font-display font-bold text-text">
              {{ setupVideo?.title || 'Vídeo tutorial de configuração' }}
            </h3>
            <p class="text-xs text-text-muted">
              {{ setupVideo?.description || 'Adicione um vídeo rápido para orientar a Professora Tatiana.' }}
            </p>
          </div>
        </div>

        <div class="flex items-center gap-2">
          <button
            v-if="isProgrammerSandbox"
            type="button"
            @click="showVideoEditor ? (showVideoEditor = false) : openVideoEditor()"
            class="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-primary bg-primarySoft dark:bg-bg-secondary text-primary text-xs font-bold cursor-pointer"
          >
            <Upload class="w-3.5 h-3.5" />
            {{ showVideoEditor ? 'Fechar' : setupVideo?.video_url ? 'Trocar vídeo' : 'Adicionar vídeo' }}
          </button>
          <button
            v-if="setupVideo?.video_url"
            type="button"
            @click="showVideoPlayer = !showVideoPlayer"
            class="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg border border-border bg-bg-secondary text-xs font-bold text-text cursor-pointer"
          >
            {{ showVideoPlayer ? 'Ocultar vídeo' : 'Assistir vídeo' }}
          </button>
        </div>
      </div>

      <div v-if="isBackgroundVideoUploading" class="rounded-xl border border-primary bg-bg-secondary p-3 space-y-1.5 text-xs">
        <div class="flex items-center justify-between">
          <span class="font-bold text-primary flex items-center gap-1.5">
            <RefreshCw class="w-3.5 h-3.5 animate-spin" />
            {{ backgroundVideoStageLabel || 'Enviando...' }} ({{ backgroundVideoFileName }})
          </span>
          <div class="flex items-center gap-2">
            <span class="font-mono font-bold text-primary">{{ backgroundVideoProgress }}%</span>
            <button type="button" @click="emit('cancel-video-upload')" class="text-rose-500 hover:underline cursor-pointer">Cancelar</button>
          </div>
        </div>
        <div class="w-full h-1.5 rounded-full bg-surface overflow-hidden">
          <div class="h-full bg-primary transition-all" :style="{ width: `${backgroundVideoProgress}%` }" />
        </div>
      </div>

      <div v-if="isProgrammerSandbox && showVideoEditor" class="rounded-xl border border-border bg-bg-secondary p-4 space-y-3">
        <div class="flex gap-2">
          <button type="button" @click="videoMode = 'upload'" class="px-3 py-1.5 rounded-lg text-xs font-bold border cursor-pointer" :class="videoMode === 'upload' ? 'bg-primary text-white border-primary' : 'bg-surface border-border text-text-muted'">
            <Upload class="w-3.5 h-3.5 inline mr-1" /> Enviar arquivo
          </button>
          <button type="button" @click="videoMode = 'link'" class="px-3 py-1.5 rounded-lg text-xs font-bold border cursor-pointer" :class="videoMode === 'link' ? 'bg-primary text-white border-primary' : 'bg-surface border-border text-text-muted'">
            <Link2 class="w-3.5 h-3.5 inline mr-1" /> Colar link
          </button>
        </div>
        <div class="grid grid-cols-1 md:grid-cols-2 gap-3">
          <input v-model="videoTitle" type="text" placeholder="Título" class="px-3 py-2 rounded-xl bg-input border border-border text-xs text-text" />
          <input v-model="videoDesc" type="text" placeholder="Descrição curta" class="px-3 py-2 rounded-xl bg-input border border-border text-xs text-text" />
        </div>
        <input v-if="videoMode === 'upload'" type="file" accept="video/*" @change="onVideoFileChange" class="w-full px-3 py-2 rounded-xl bg-input border border-border text-xs text-text" />
        <input v-else v-model="videoUrl" type="url" placeholder="https://www.youtube.com/watch?v=... ou Loom / Drive" class="w-full px-3 py-2 rounded-xl bg-input border border-border text-xs text-text" />
        <div class="flex items-center justify-between gap-2">
          <button v-if="setupVideo?.video_url" type="button" @click="emit('delete-setup-video')" class="text-xs font-bold text-rose-500 hover:underline cursor-pointer">
            Remover vídeo
          </button>
          <button type="button" @click="submitVideo" :disabled="isSavingSetupVideo" class="ml-auto inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-primary text-white text-xs font-bold cursor-pointer">
            <Save class="w-3.5 h-3.5" /> Salvar vídeo
          </button>
        </div>
      </div>

      <div v-if="setupVideo?.video_url && showVideoPlayer" class="rounded-xl overflow-hidden border border-border bg-black aspect-video max-h-[400px] w-full">
        <video v-if="setupVideo.player_type === 'video'" :src="resolvedSetupVideoSrc" controls playsinline preload="metadata" class="w-full h-full object-contain" />
        <iframe v-else :src="resolvedSetupVideoSrc" class="w-full h-full border-0" allowfullscreen />
      </div>
    </section>
  </div>
</template>
