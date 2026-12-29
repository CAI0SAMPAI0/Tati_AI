<script setup lang="ts">
import HelpDrawer from '@/components/ui/HelpDrawer.vue';
import { ref, computed } from 'vue';
import {
  BookOpen,
  Mic,
  Newspaper,
  Gamepad2,
  GraduationCap,
  MessageSquareHeart,
  Brain,
  FolderTree,
  Search,
  RefreshCw,
  CheckSquare,
  Square,
  CheckCircle2,
  ExternalLink,
  Eye,
  EyeOff,
  ChevronDown,
  ChevronUp,
  Database,
  FileText,
  Plus,
  Trash2,
  ScrollText,
  HardDrive,
} from 'lucide-vue-next';
import type { TrailAgentConfig, NotionPageItem, DiscoveredNotionItem } from './types';

const props = defineProps<{
  trailAgent: TrailAgentConfig;
  notionEnabled: boolean;
  notionWorkspaceName: string;
  notionDefaultParentUrl: string;
  notionDefaultParentId: string;
  notionApiKeyInput: string;
  notionApiKeyConfigured: boolean;
  notionApiKeyMasked: string;
  notionPages: NotionPageItem[];
  discoveredNotionPages: DiscoveredNotionItem[];
  isLoadingNotionPages: boolean;
  isTestingNotion: boolean;
}>();

const emit = defineEmits<{
  (e: 'update:notionEnabled', value: boolean): void;
  (e: 'update:notionWorkspaceName', value: string): void;
  (e: 'update:notionDefaultParentUrl', value: string): void;
  (e: 'update:notionDefaultParentId', value: string): void;
  (e: 'update:notionApiKeyInput', value: string): void;
  (e: 'test-notion'): void;
  (e: 'refresh-notion-pages'): void;
  (e: 'toggle-notion-page', item: DiscoveredNotionItem): void;
  (e: 'select-all-root-notion'): void;
  (e: 'clear-all-notion'): void;
  (e: 'add-manual-notion'): void;
  (e: 'remove-notion-page', id: string): void;
  (e: 'clear-notion-secret'): void;
}>();

const showNotionCredentials = ref(!props.notionApiKeyConfigured);
const showNotionKey = ref(false);
const showSubpagesInPicker = ref(false);
const showManualEditor = ref(false);
const discoveredSearch = ref('');

const APP_SOURCES: Array<{
  key: keyof TrailAgentConfig['knowledge_sources'];
  title: string;
  desc: string;
  icon: any;
}> = [
  {
    key: 'app_exercises',
    title: 'Exercícios do app',
    desc: 'Gramática, vocabulário, leitura e escuta por nível CEFR.',
    icon: BookOpen,
  },
  {
    key: 'teacher_tati',
    title: 'Teacher Tati',
    desc: 'Conversação 1-a-1 e simulações de situações reais.',
    icon: MessageSquareHeart,
  },
  {
    key: 'pronunciation',
    title: 'Pronúncia',
    desc: 'Treinos de fala, precisão fonética e fluência.',
    icon: Mic,
  },
  {
    key: 'news',
    title: 'Notícias',
    desc: 'Leituras atuais selecionadas e adaptadas por nível.',
    icon: Newspaper,
  },
  {
    key: 'games',
    title: 'Seus jogos e flashcards',
    desc: 'Jogos do Wordwall e decks de flashcards com imagens.',
    icon: Gamepad2,
  },
  {
    key: 'cefr_reference',
    title: 'Referência CEFR',
    desc: 'Matriz oficial de competências A1 a C2 para nivelar atividades.',
    icon: GraduationCap,
  },
  {
    key: 'rag_materials',
    title: 'Base RAG & Materiais da Taty',
    desc: 'PDFs, apostilas e anotações indexadas no painel.',
    icon: Brain,
  },
  {
    key: 'google_drive',
    title: 'Google Drive (via RAG)',
    desc: 'Pastas, apostilas e PDFs do Drive sincronizados no RAG.',
    icon: HardDrive,
  },
  {
    key: 'notion',
    title: 'Notion conectado',
    desc: 'Páginas e subpáginas autorizadas abaixo.',
    icon: FolderTree,
  },
];

const NOTION_CATEGORIES = [
  { value: 'wiki', label: 'Wiki / Base de Conhecimento' },
  { value: 'lesson_plans', label: 'Planos de Aula' },
  { value: 'student_notes', label: 'Notas de Alunos' },
  { value: 'materials', label: 'Materiais e PDFs' },
  { value: 'vocabulary', label: 'Vocabulário e Flashcards' },
  { value: 'exams', label: 'Avaliações' },
  { value: 'general', label: 'Geral' },
];
const CEFR_LEVELS = ['ALL', 'A1', 'A2', 'B1', 'B2', 'C1', 'C2'];

const activeSourcesCount = computed(() =>
  Object.values(props.trailAgent.knowledge_sources || {}).filter(Boolean).length,
);

function normalizeNotionId(raw?: string): string {
  return String(raw || '').replace(/[^0-9a-fA-F]/g, '').toLowerCase();
}

const selectedNotionIdSet = computed<Set<string>>(() => {
  const s = new Set<string>();
  for (const p of props.notionPages) {
    if (p.enabled !== false && p.page_id) {
      const n = normalizeNotionId(p.page_id);
      if (n) s.add(n);
    }
  }
  return s;
});

function isSelected(item: DiscoveredNotionItem): boolean {
  return selectedNotionIdSet.value.has(normalizeNotionId(item.page_id));
}

function isAutoIncluded(item: DiscoveredNotionItem): boolean {
  if (!item.is_subpage || isSelected(item)) return false;
  const rootNorm = normalizeNotionId(item.root_ancestor_id || item.parent_id || '');
  const parentNorm = normalizeNotionId(item.parent_id || '');
  return (
    (Boolean(rootNorm) && selectedNotionIdSet.value.has(rootNorm)) ||
    (Boolean(parentNorm) && selectedNotionIdSet.value.has(parentNorm))
  );
}

const rootNotionCount = computed(() => props.discoveredNotionPages.filter((it) => !it.is_subpage).length);
const subpageCount = computed(() => props.discoveredNotionPages.filter((it) => Boolean(it.is_subpage)).length);
const autoIncludedCount = computed(() => props.discoveredNotionPages.filter((it) => isAutoIncluded(it)).length);

const filteredPages = computed(() => {
  const q = discoveredSearch.value.trim().toLowerCase();
  const base =
    q || showSubpagesInPicker.value
      ? props.discoveredNotionPages
      : props.discoveredNotionPages.filter((it) => !it.is_subpage || isSelected(it));
  if (!q) return base;
  return base.filter(
    (it) =>
      (it.title || '').toLowerCase().includes(q) ||
      (it.parent_title || '').toLowerCase().includes(q) ||
      (it.subpages_preview || []).some((sp) => sp.toLowerCase().includes(q)),
  );
});
</script>

<template>
  <div class="space-y-6">
    <!-- Fontes do App -->
    <section class="bg-surface border border-border rounded-2xl p-6 space-y-5">
      <div class="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 class="text-base font-display font-bold text-text">Fontes de conhecimento do agente</h2>
          <HelpDrawer title="Fontes de conhecimento do agente">
            <p>Escolha quais materiais do Taty's English Class o agente usa para montar trilhas e responder dúvidas.</p>
          </HelpDrawer>
        </div>
        <span class="px-3 py-1 rounded-full text-xs font-bold bg-primarySoft dark:bg-bg-secondary text-primary">
          {{ activeSourcesCount }} de {{ APP_SOURCES.length }} ativas
        </span>
      </div>

      <div class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
        <label
          v-for="src in APP_SOURCES"
          :key="src.key"
          class="flex items-start gap-3 p-3.5 rounded-xl border transition-colors cursor-pointer select-none"
          :class="
            trailAgent.knowledge_sources[src.key]
              ? 'border-primary/50 bg-primarySoft/40 dark:bg-bg-secondary'
              : 'border-border bg-bg-secondary/30 opacity-70 hover:opacity-100'
          "
        >
          <input
            v-model="trailAgent.knowledge_sources[src.key]"
            type="checkbox"
            class="mt-1 rounded border-border text-primary focus:ring-primary shrink-0"
          />
          <div class="min-w-0 space-y-1">
            <div class="flex items-center gap-1.5 text-xs font-bold text-text">
              <component :is="src.icon" class="w-3.5 h-3.5 text-primary shrink-0" />
              <span class="truncate">{{ src.title }}</span>
            </div>
            <p class="text-[0.7rem] text-text-muted leading-snug">{{ src.desc }}</p>
          </div>
        </label>
      </div>
    </section>

    <!-- Regras das Trilhas -->
    <section class="bg-surface border border-border rounded-2xl p-6 space-y-4">
      <div class="flex items-center gap-3">
        <div class="w-9 h-9 rounded-xl bg-primarySoft dark:bg-bg-secondary text-primary flex items-center justify-center shrink-0">
          <ScrollText class="w-4.5 h-4.5" />
        </div>
        <div>
          <h2 class="text-base font-display font-bold text-text">Regras das trilhas</h2>
          <HelpDrawer title="Regras das trilhas">
            <p>Critérios pedagógicos que o agente segue ao sequenciar atividades e adaptar trilhas após a avaliação mensal.</p>
          </HelpDrawer>
        </div>
      </div>

      <textarea
        v-model="trailAgent.trail_rules.custom_rules"
        rows="4"
        placeholder="Ex.: Começar sempre por vocabulário/flashcards antes da simulação de fala; incluir 1 jogo por semana no A1..."
        class="w-full px-3.5 py-2.5 rounded-xl bg-input border border-border text-sm text-text leading-relaxed focus:outline-none focus:border-primary"
      />
    </section>

    <!-- Notion (já integrado — compacto e limpo) -->
    <section class="bg-surface border border-border rounded-2xl p-6 space-y-5">
      <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
        <div class="flex items-center gap-3">
          <div class="w-9 h-9 rounded-xl bg-bg-secondary border border-border flex items-center justify-center font-display font-bold text-text shrink-0">
            N
          </div>
          <div>
            <div class="flex items-center gap-2 flex-wrap">
              <h2 class="text-base font-display font-bold text-text">Notion</h2>
              <span
                v-if="notionApiKeyConfigured"
                class="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-[0.7rem] font-bold bg-emerald-100 dark:bg-emerald-900/40 text-emerald-700 dark:text-emerald-300"
              >
                <CheckCircle2 class="w-3 h-3" />
                Conectado{{ notionWorkspaceName ? ` — ${notionWorkspaceName}` : '' }}
              </span>
              <span
                v-else
                class="px-2.5 py-0.5 rounded-full text-[0.7rem] font-bold bg-amber-100 dark:bg-amber-900/40 text-amber-800 dark:text-amber-200"
              >
                Chave pendente
              </span>
            </div>
            <p class="text-xs text-text-muted">
              Selecione quais páginas o agente pode consultar. Subpáginas entram automaticamente.
            </p>
          </div>
        </div>

        <div class="flex items-center gap-2 flex-wrap">
          <button
            type="button"
            @click="showNotionCredentials = !showNotionCredentials"
            class="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-border bg-bg-secondary text-xs font-semibold text-text hover:border-primary cursor-pointer"
          >
            <ChevronUp v-if="showNotionCredentials" class="w-3.5 h-3.5" />
            <ChevronDown v-else class="w-3.5 h-3.5" />
            {{ showNotionCredentials ? 'Ocultar chave' : 'Chave e workspace' }}
          </button>
          <button
            type="button"
            @click="emit('test-notion')"
            :disabled="isTestingNotion"
            class="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-primary bg-primarySoft dark:bg-bg-secondary text-primary text-xs font-bold hover:opacity-90 disabled:opacity-50 cursor-pointer"
          >
            <RefreshCw class="w-3.5 h-3.5" :class="{ 'animate-spin': isTestingNotion }" />
            {{ isTestingNotion ? 'Testando...' : 'Testar e buscar páginas' }}
          </button>
        </div>
      </div>

      <!-- Credenciais Notion (colapsável quando já conectado) -->
      <div
        v-if="showNotionCredentials"
        class="rounded-xl border border-border bg-bg-secondary/60 p-4 grid grid-cols-1 md:grid-cols-2 gap-4"
      >
        <div class="space-y-1.5">
          <div class="flex items-center justify-between">
            <label class="text-xs font-semibold text-text">Token da integração Notion</label>
            <button
              v-if="notionApiKeyConfigured"
              type="button"
              @click="emit('clear-notion-secret')"
              class="text-[0.7rem] font-semibold text-rose-500 hover:underline cursor-pointer"
            >
              Remover chave
            </button>
          </div>
          <div class="relative">
            <input
              :value="notionApiKeyInput"
              @input="emit('update:notionApiKeyInput', ($event.target as HTMLInputElement).value)"
              :type="showNotionKey ? 'text' : 'password'"
              :placeholder="notionApiKeyConfigured ? `Salva (${notionApiKeyMasked}) — deixe vazio para manter` : 'ntn_... ou secret_...'"
              autocomplete="off"
              class="w-full pl-3 pr-9 py-2 rounded-xl bg-input border border-border text-xs text-text focus:outline-none focus:border-primary"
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
        </div>

        <div class="space-y-1.5">
          <label class="text-xs font-semibold text-text">Nome do Workspace</label>
          <input
            :value="notionWorkspaceName"
            @input="emit('update:notionWorkspaceName', ($event.target as HTMLInputElement).value)"
            type="text"
            placeholder="Ex.: Taty's English Class"
            class="w-full px-3 py-2 rounded-xl bg-input border border-border text-xs text-text focus:outline-none focus:border-primary"
          />
        </div>

        <div class="md:col-span-2 grid grid-cols-1 md:grid-cols-2 gap-3">
          <div class="space-y-1">
            <label class="text-xs font-semibold text-text">Página padrão para novas criações (URL)</label>
            <input
              :value="notionDefaultParentUrl"
              @input="emit('update:notionDefaultParentUrl', ($event.target as HTMLInputElement).value)"
              type="url"
              placeholder="https://www.notion.so/..."
              class="w-full px-3 py-2 rounded-xl bg-input border border-border text-xs text-text focus:outline-none focus:border-primary"
            />
          </div>
          <div class="space-y-1">
            <label class="text-xs font-semibold text-text">ID da página padrão (extraído automaticamente)</label>
            <input
              :value="notionDefaultParentId"
              @input="emit('update:notionDefaultParentId', ($event.target as HTMLInputElement).value)"
              type="text"
              placeholder="UUID da página"
              class="w-full px-3 py-2 rounded-xl bg-input border border-border text-xs font-mono text-text focus:outline-none focus:border-primary"
            />
          </div>
        </div>
      </div>

      <!-- Seletor de páginas do Notion -->
      <div class="space-y-3">
        <div class="flex flex-wrap items-center justify-between gap-2">
          <div class="flex items-center gap-2 text-xs font-semibold text-text">
            <span>Páginas autorizadas</span>
            <span
              v-if="notionPages.length > 0"
              class="px-2 py-0.5 rounded-full text-[0.68rem] font-bold bg-primary text-white"
            >
              {{ notionPages.length }} selecionada{{ notionPages.length > 1 ? 's' : '' }}
              <template v-if="autoIncludedCount > 0"> (+{{ autoIncludedCount }} subpáginas)</template>
            </span>
          </div>

          <div class="flex items-center gap-1.5 flex-wrap">
            <button
              v-if="notionApiKeyConfigured || notionApiKeyInput.trim()"
              type="button"
              @click="emit('refresh-notion-pages')"
              :disabled="isLoadingNotionPages"
              class="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg border border-border bg-bg-secondary text-xs font-semibold text-text hover:border-primary cursor-pointer"
            >
              <RefreshCw class="w-3 h-3" :class="{ 'animate-spin': isLoadingNotionPages }" />
              Atualizar lista
            </button>
            <button
              v-if="rootNotionCount > 0"
              type="button"
              @click="emit('select-all-root-notion')"
              class="px-2.5 py-1.5 rounded-lg border border-border bg-bg-secondary text-xs font-semibold text-primary hover:border-primary cursor-pointer"
            >
              Selecionar todas ({{ rootNotionCount }})
            </button>
            <button
              v-if="notionPages.length > 0"
              type="button"
              @click="emit('clear-all-notion')"
              class="px-2.5 py-1.5 rounded-lg border border-border bg-bg-secondary text-xs font-semibold text-text-muted hover:text-rose-500 cursor-pointer"
            >
              Limpar
            </button>
          </div>
        </div>

        <div v-if="isLoadingNotionPages" class="py-6 flex items-center justify-center gap-2 text-xs text-text-muted">
          <RefreshCw class="w-4 h-4 animate-spin text-primary" />
          Carregando páginas do Notion...
        </div>

        <div
          v-else-if="discoveredNotionPages.length === 0"
          class="rounded-xl border border-dashed border-border p-5 text-center text-xs text-text-muted"
        >
          <template v-if="notionApiKeyConfigured">
            Clique em <strong>Atualizar lista</strong> ou <strong>Testar e buscar páginas</strong> para listar seu Notion.
          </template>
          <template v-else>
            Abra <strong>Chave e workspace</strong> acima, cole o token do Notion e clique em <strong>Testar e buscar páginas</strong>.
          </template>
        </div>

        <template v-else>
          <div class="flex flex-wrap items-center justify-between gap-2">
            <div class="relative flex-1 min-w-[200px] max-w-sm">
              <Search class="w-3.5 h-3.5 text-text-subtle absolute left-3 top-1/2 -translate-y-1/2" />
              <input
                v-model="discoveredSearch"
                type="text"
                placeholder="Buscar página ou wiki..."
                class="w-full pl-8 pr-3 py-1.5 rounded-lg bg-input border border-border text-xs text-text focus:outline-none focus:border-primary"
              />
            </div>
            <label v-if="subpageCount > 0" class="inline-flex items-center gap-1.5 text-xs text-text-muted cursor-pointer">
              <input v-model="showSubpagesInPicker" type="checkbox" class="rounded border-border text-primary" />
              Mostrar subpáginas ({{ subpageCount }})
            </label>
          </div>

          <div class="grid grid-cols-1 md:grid-cols-2 gap-2.5 max-h-72 overflow-y-auto custom-scrollbar pr-0.5">
            <div
              v-for="item in filteredPages"
              :key="item.page_id"
              role="checkbox"
              :aria-checked="isSelected(item) || isAutoIncluded(item)"
              tabindex="0"
              @click="emit('toggle-notion-page', item)"
              @keydown.enter.prevent="emit('toggle-notion-page', item)"
              class="flex items-start justify-between gap-2.5 p-3 rounded-xl border transition-colors cursor-pointer select-none"
              :class="
                isSelected(item)
                  ? 'bg-primarySoft/60 dark:bg-bg-secondary border-primary'
                  : isAutoIncluded(item)
                  ? 'bg-emerald-50/70 dark:bg-emerald-950/25 border-emerald-400/50'
                  : 'bg-bg-secondary/40 border-border hover:border-primary/60'
              "
            >
              <div class="flex items-start gap-2.5 min-w-0 flex-1">
                <CheckSquare v-if="isSelected(item)" class="w-4 h-4 text-primary shrink-0 mt-0.5" />
                <CheckCircle2 v-else-if="isAutoIncluded(item)" class="w-4 h-4 text-emerald-600 dark:text-emerald-400 shrink-0 mt-0.5" />
                <Square v-else class="w-4 h-4 text-text-subtle shrink-0 mt-0.5" />
                <div class="min-w-0 flex-1">
                  <div class="text-xs font-bold text-text flex items-center gap-1.5">
                    <Database v-if="item.resource_type === 'database'" class="w-3.5 h-3.5 text-indigo-500 shrink-0" />
                    <FileText v-else class="w-3.5 h-3.5 text-primary shrink-0" />
                    <span class="truncate">{{ item.title }}</span>
                  </div>
                  <div v-if="item.subpage_count && item.subpage_count > 0" class="text-[0.68rem] text-emerald-700 dark:text-emerald-300 mt-0.5 truncate">
                    + {{ item.subpage_count }} subpágina{{ item.subpage_count > 1 ? 's' : '' }} automática{{ item.subpage_count > 1 ? 's' : '' }}
                  </div>
                  <div v-else-if="isAutoIncluded(item)" class="text-[0.68rem] text-emerald-700 dark:text-emerald-300 mt-0.5 truncate">
                    Incluída via "{{ item.root_ancestor_title || item.parent_title }}"
                  </div>
                </div>
              </div>
              <a
                v-if="item.url"
                :href="item.url"
                target="_blank"
                rel="noopener noreferrer"
                @click.stop
                class="p-1 text-text-subtle hover:text-primary shrink-0"
                title="Abrir no Notion"
              >
                <ExternalLink class="w-3.5 h-3.5" />
              </a>
            </div>
          </div>
        </template>

        <!-- Links manuais (colapsável) -->
        <div class="pt-2 border-t border-border/70">
          <div class="flex items-center justify-between gap-2">
            <button
              type="button"
              @click="showManualEditor = !showManualEditor"
              class="inline-flex items-center gap-1.5 text-xs font-semibold text-text-muted hover:text-text cursor-pointer"
            >
              <ChevronUp v-if="showManualEditor" class="w-3.5 h-3.5" />
              <ChevronDown v-else class="w-3.5 h-3.5" />
              Ajustar categorias ou adicionar link manual ({{ notionPages.length }})
            </button>
            <button
              type="button"
              @click="showManualEditor = true; emit('add-manual-notion')"
              class="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-border bg-bg-secondary text-xs font-semibold text-text hover:border-primary cursor-pointer"
            >
              <Plus class="w-3.5 h-3.5" /> Link manual
            </button>
          </div>

          <div v-if="showManualEditor && notionPages.length > 0" class="mt-3 space-y-2.5">
            <div
              v-for="page in notionPages"
              :key="page.id"
              class="rounded-xl border border-border bg-bg-secondary/60 p-3 grid grid-cols-1 md:grid-cols-12 gap-2.5 items-center"
            >
              <input
                v-model="page.title"
                type="text"
                placeholder="Título da página"
                class="md:col-span-4 px-2.5 py-1.5 rounded-lg bg-input border border-border text-xs text-text"
              />
              <select
                v-model="page.category"
                class="md:col-span-3 px-2.5 py-1.5 rounded-lg bg-input border border-border text-xs text-text"
              >
                <option v-for="c in NOTION_CATEGORIES" :key="c.value" :value="c.value">{{ c.label }}</option>
              </select>
              <select
                v-model="page.cefr_level"
                class="md:col-span-2 px-2.5 py-1.5 rounded-lg bg-input border border-border text-xs text-text"
              >
                <option v-for="lvl in CEFR_LEVELS" :key="lvl" :value="lvl">{{ lvl }}</option>
              </select>
              <input
                v-model="page.url"
                type="url"
                placeholder="https://www.notion.so/..."
                class="md:col-span-2 px-2.5 py-1.5 rounded-lg bg-input border border-border text-xs text-text"
              />
              <div class="md:col-span-1 flex justify-end">
                <button
                  type="button"
                  @click="emit('remove-notion-page', page.id)"
                  class="p-1.5 rounded-lg border border-border bg-surface text-text-muted hover:text-rose-500 cursor-pointer"
                  title="Remover"
                >
                  <Trash2 class="w-3.5 h-3.5" />
                </button>
              </div>
            </div>
          </div>
        </div>
      </div>
    </section>
  </div>
</template>
