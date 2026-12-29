<script setup lang="ts">
import SkeletonBlock from '@/components/ui/SkeletonBlock.vue';
import { ref, computed } from 'vue';
import {
  AlertTriangle,
  Search,
  Save,
  RotateCcw,
  FileCode2,
} from 'lucide-vue-next';
import type { PromptItem } from './types';

const props = defineProps<{
  promptsList: PromptItem[];
  isLoadingPrompts: boolean;
  promptsError: string | null;
  isSavingPrompt: boolean;
  isResettingPrompt: boolean;
}>();

const emit = defineEmits<{
  (e: 'reload'): void;
  (e: 'save-prompt', payload: { name: string; content: string }): void;
  (e: 'reset-prompt', name: string): void;
}>();

const promptSearch = ref('');
const promptCategoryFilter = ref('ALL');
const selectedPromptName = ref<string | null>(null);
const editorContent = ref('');
const editorTextareaRef = ref<HTMLTextAreaElement | null>(null);

const promptCategories = computed(() => {
  const cats = new Set<string>();
  for (const p of props.promptsList) {
    if (p.category) cats.add(p.category);
  }
  return ['ALL', ...Array.from(cats)];
});

const filteredPrompts = computed(() => {
  const q = promptSearch.value.trim().toLowerCase();
  return props.promptsList.filter((p) => {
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
  if (!props.promptsList.length) return null;
  const found = props.promptsList.find((p) => p.name === selectedPromptName.value);
  if (found) return found;
  return (
    props.promptsList.find((p) => p.name === 'tati_system_prompt') ||
    props.promptsList[0]
  );
});

function ensureSyncedSelection() {
  if (selectedPrompt.value && selectedPromptName.value !== selectedPrompt.value.name) {
    selectedPromptName.value = selectedPrompt.value.name;
    editorContent.value = selectedPrompt.value.content;
  }
}

function selectPrompt(p: PromptItem) {
  selectedPromptName.value = p.name;
  editorContent.value = p.content;
}

const hasUnsavedChanges = computed(() => {
  if (!selectedPrompt.value) return false;
  ensureSyncedSelection();
  return (
    editorContent.value.replace(/\r\n/g, '\n') !==
    selectedPrompt.value.content.replace(/\r\n/g, '\n')
  );
});

const missingRequiredVariables = computed<string[]>(() => {
  const p = selectedPrompt.value;
  if (!p || !p.required_variables?.length) return [];
  const txt = editorContent.value || '';
  return p.required_variables.filter((v) => !txt.includes(`{${v}}`));
});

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

function syncContentFromSelected(content: string) {
  editorContent.value = content;
}

defineExpose({ syncContentFromSelected });
</script>

<template>
  <div class="space-y-5">
    <div class="rounded-2xl border border-amber-400/70 dark:border-amber-700 bg-amber-50 dark:bg-amber-950/50 p-4 flex items-start gap-3 text-amber-950 dark:text-amber-100">
      <AlertTriangle class="w-5 h-5 shrink-0 mt-0.5 text-amber-600 dark:text-amber-400" />
      <div class="text-xs leading-relaxed">
        <div class="font-bold text-sm">Não remova variáveis entre <code class="font-mono px-1 py-0.5 rounded bg-amber-200/70 dark:bg-amber-800/70">{chaves}</code></div>
        <p class="mt-0.5">
          Você pode editar livremente o tom, as instruções e exemplos ao redor de variáveis como <code class="font-mono">{name}</code> e <code class="font-mono">{level}</code> — salvar atualiza a IA em produção na hora.
        </p>
      </div>
    </div>

    <div v-if="isLoadingPrompts && promptsList.length === 0" class="space-y-3" aria-busy="true">
      <SkeletonBlock class="h-6 w-1/3" />
      <SkeletonBlock class="h-24 w-full" />
      <SkeletonBlock class="h-24 w-full" />
    </div>

    <div
      v-else-if="promptsError && promptsList.length === 0"
      class="rounded-2xl border border-rose-400 bg-rose-50 dark:bg-rose-950/40 p-5 flex items-center justify-between gap-4 text-xs text-rose-900 dark:text-rose-100"
    >
      <span>{{ promptsError }}</span>
      <button type="button" @click="emit('reload')" class="px-3 py-1.5 rounded-lg bg-primary text-white font-bold cursor-pointer">
        Tentar novamente
      </button>
    </div>

    <div v-else class="grid grid-cols-1 lg:grid-cols-12 gap-5">
      <!-- Prompts Sidebar -->
      <div class="lg:col-span-4 bg-surface border border-border rounded-2xl p-4 space-y-3 flex flex-col max-h-[680px]">
        <div class="relative">
          <Search class="w-4 h-4 text-text-subtle absolute left-3 top-1/2 -translate-y-1/2" />
          <input
            v-model="promptSearch"
            type="text"
            placeholder="Buscar prompt..."
            class="w-full pl-9 pr-3 py-2 rounded-xl bg-input border border-border text-xs text-text focus:outline-none focus:border-primary"
          />
        </div>

        <div class="flex flex-wrap gap-1.5">
          <button
            v-for="cat in promptCategories"
            :key="cat"
            type="button"
            @click="promptCategoryFilter = cat"
            class="px-2.5 py-1 rounded-lg text-[0.7rem] font-bold border transition-colors cursor-pointer"
            :class="
              promptCategoryFilter === cat
                ? 'bg-primary text-white border-primary'
                : 'bg-bg-secondary border-border text-text-muted hover:text-text'
            "
          >
            {{ cat === 'ALL' ? 'Todos' : cat }}
          </button>
        </div>

        <div class="flex-1 overflow-y-auto custom-scrollbar space-y-1.5 pr-0.5">
          <button
            v-for="p in filteredPrompts"
            :key="p.name"
            type="button"
            @click="selectPrompt(p)"
            class="w-full text-left p-3 rounded-xl border transition-colors cursor-pointer"
            :class="
              selectedPrompt?.name === p.name
                ? 'bg-primarySoft/60 dark:bg-bg-secondary border-primary'
                : 'bg-bg-secondary/40 border-border hover:border-primary/50'
            "
          >
            <div class="flex items-center justify-between gap-2">
              <span class="text-xs font-bold text-text truncate">{{ p.title }}</span>
              <span
                v-if="p.is_customized"
                class="px-1.5 py-0.5 rounded text-[0.62rem] font-bold bg-primary text-white shrink-0"
              >
                Editado
              </span>
            </div>
            <div class="text-[0.68rem] font-mono text-text-muted truncate mt-0.5">{{ p.filename }}</div>
          </button>
        </div>
      </div>

      <!-- Prompt Editor -->
      <div v-if="selectedPrompt" class="lg:col-span-8 bg-surface border border-border rounded-2xl p-5 space-y-4">
        <div class="flex flex-wrap items-start justify-between gap-3 border-b border-border pb-3">
          <div>
            <h3 class="text-sm font-display font-bold text-text flex items-center gap-2">
              <FileCode2 class="w-4 h-4 text-primary" />
              {{ selectedPrompt.title }}
            </h3>
            <p class="text-xs text-text-muted mt-0.5">{{ selectedPrompt.description }}</p>
          </div>
          <div class="flex items-center gap-2">
            <button
              type="button"
              @click="emit('reset-prompt', selectedPrompt.name)"
              :disabled="isResettingPrompt"
              class="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl border border-border bg-bg-secondary text-xs font-bold text-text hover:border-primary cursor-pointer"
            >
              <RotateCcw class="w-3.5 h-3.5" />
              Restaurar padrão
            </button>
            <button
              type="button"
              @click="emit('save-prompt', { name: selectedPrompt.name, content: editorContent })"
              :disabled="isSavingPrompt || !hasUnsavedChanges || missingRequiredVariables.length > 0"
              class="inline-flex items-center gap-1.5 px-4 py-1.5 rounded-xl bg-primary text-white text-xs font-bold hover:bg-primary-hover disabled:opacity-45 cursor-pointer"
            >
              <Save class="w-3.5 h-3.5" />
              {{ isSavingPrompt ? 'Salvando...' : 'Salvar prompt' }}
            </button>
          </div>
        </div>

        <div v-if="selectedPrompt.required_variables?.length" class="flex flex-wrap items-center gap-1.5">
          <span class="text-xs font-semibold text-text-muted mr-1">Variáveis protegidas:</span>
          <button
            v-for="v in selectedPrompt.required_variables"
            :key="v"
            type="button"
            @click="insertVariableAtCursor(v)"
            class="px-2 py-0.5 rounded-md text-xs font-mono font-bold border cursor-pointer"
            :class="
              missingRequiredVariables.includes(v)
                ? 'bg-rose-100 dark:bg-rose-900/50 border-rose-400 text-rose-700 dark:text-rose-200'
                : 'bg-bg-secondary border-border text-primary hover:border-primary'
            "
            title="Clique para inserir no cursor"
          >
            {{ '{' + v + '}' }}
          </button>
        </div>

        <textarea
          ref="editorTextareaRef"
          v-model="editorContent"
          rows="18"
          class="w-full px-4 py-3 rounded-xl bg-input border border-border text-xs font-mono text-text leading-relaxed focus:outline-none focus:border-primary"
        />
      </div>
    </div>
  </div>
</template>
