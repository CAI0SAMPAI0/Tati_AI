<script setup lang="ts">
import { ref, computed, nextTick } from 'vue';
import { useRouter } from 'vue-router';
import {
  Send,
  Plus,
  Eraser,
  Terminal,
  RefreshCw,
  Bot,
  ExternalLink,
  Trash2,
  SlidersHorizontal,
  Sparkles,
  Check,
  X,
  ArrowLeft,
  ChevronRight,
  History,
  FlaskConical,
} from 'lucide-vue-next';
import type {
  HermesChatTurn,
  HermesSlashCommand,
  HermesSessionItem,
  SandboxScenario,
  TrailAgentRefinement,
} from './types';
import { renderAgentMarkdown } from '@/utils/agentMarkdown';

const props = defineProps<{
  chatHistory: HermesChatTurn[];
  isSendingChat: boolean;
  isLoadingSessionMessages: boolean;
  activeSessionId: string | null;
  activeSessionTitle: string;
  activeSessionSource: string;
  defaultSessionId: string | null;
  sessions: HermesSessionItem[];
  deletingSessionId: string | null;
  slashCommands: HermesSlashCommand[];
  scenarios: SandboxScenario[];
  refinements: TrailAgentRefinement[];
  gatewayOnline: boolean;
  gatewayDetail?: string;
  agentName: string;
}>();

const emit = defineEmits<{
  (e: 'send-message', text: string): void;
  (e: 'new-session'): void;
  (e: 'clear-chat'): void;
  (e: 'open-session', sess: HermesSessionItem): void;
  (e: 'delete-session', sess: HermesSessionItem): void;
  (e: 'back-default-chat'): void;
  (e: 'add-refinement', item: Omit<TrailAgentRefinement, 'id' | 'created_at'>): void;
  (e: 'toggle-refinement', id: string): void;
  (e: 'remove-refinement', id: string): void;
}>();

const router = useRouter();
const chatInput = ref('');
const chatBoxRef = ref<HTMLElement | null>(null);
const inputRef = ref<HTMLTextAreaElement | null>(null);
const showSlashPalette = ref(false);
const slashSelectedIndex = ref(0);
const showSessionsPanel = ref(false);

// Inline refinement composer
const showRefinementForm = ref(false);
const refScenario = ref('');
const refIssue = ref('');
const refCorrection = ref('');

const SLASH_ARG_COMMANDS = new Set([
  '/new',
  '/model',
  '/notion',
  '/catalog',
  '/activities',
  '/topics',
  '/students',
  '/analyze',
]);

const isSlashMenuOpen = computed(() => {
  const val = chatInput.value.trimStart();
  return showSlashPalette.value || (val.startsWith('/') && !val.includes(' ') && !val.includes('\n'));
});

const filteredSlashCommands = computed(() => {
  const raw = chatInput.value.trimStart();
  const list = props.slashCommands || [];
  if (!raw.startsWith('/')) return list;
  const q = raw.split(/\s+/)[0].toLowerCase();
  return list.filter(
    (c) => c.command.toLowerCase().includes(q) || c.description.toLowerCase().includes(q),
  );
});

function scrollToBottom() {
  nextTick(() => {
    if (chatBoxRef.value) {
      chatBoxRef.value.scrollTop = chatBoxRef.value.scrollHeight;
    }
  });
}

function submitMessage(overrideText?: string) {
  const text = (overrideText ?? chatInput.value).trim();
  if (!text || props.isSendingChat) return;
  if (!overrideText) chatInput.value = '';
  showSlashPalette.value = false;
  emit('send-message', text);
  scrollToBottom();
}

function selectSlashCommand(cmd: HermesSlashCommand) {
  showSlashPalette.value = false;
  if (SLASH_ARG_COMMANDS.has(cmd.command)) {
    chatInput.value = `${cmd.command} `;
    nextTick(() => inputRef.value?.focus());
    return;
  }
  chatInput.value = '';
  submitMessage(cmd.command);
}

function handleKeydown(e: KeyboardEvent) {
  if (isSlashMenuOpen.value && filteredSlashCommands.value.length > 0) {
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      slashSelectedIndex.value = (slashSelectedIndex.value + 1) % filteredSlashCommands.value.length;
      return;
    }
    if (e.key === 'ArrowUp') {
      e.preventDefault();
      slashSelectedIndex.value =
        (slashSelectedIndex.value - 1 + filteredSlashCommands.value.length) %
        filteredSlashCommands.value.length;
      return;
    }
    if (e.key === 'Escape') {
      showSlashPalette.value = false;
      return;
    }
    if (e.key === 'Tab' || (e.key === 'Enter' && !e.shiftKey)) {
      const target = filteredSlashCommands.value[slashSelectedIndex.value];
      if (target) {
        e.preventDefault();
        selectSlashCommand(target);
        return;
      }
    }
  }
  if (e.key === 'Enter' && !e.shiftKey) {
    e.preventDefault();
    submitMessage();
  }
}

function openRefinementFromReply(replyContent: string) {
  refScenario.value = 'Ajuste de resposta no teste';
  refIssue.value = replyContent.slice(0, 180);
  refCorrection.value = '';
  showRefinementForm.value = true;
}

function saveRefinement() {
  const corr = refCorrection.value.trim();
  if (!corr) return;
  emit('add-refinement', {
    scenario: refScenario.value.trim() || 'Ajuste geral',
    issue: refIssue.value.trim(),
    correction: corr,
    active: true,
  });
  refScenario.value = '';
  refIssue.value = '';
  refCorrection.value = '';
  showRefinementForm.value = false;
}

function formatTs(raw?: number | string | null): string {
  if (!raw) return '';
  try {
    const d = typeof raw === 'number' ? new Date(raw > 1e12 ? raw : raw * 1000) : new Date(raw);
    if (Number.isNaN(d.getTime())) return '';
    return d.toLocaleDateString('pt-BR', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' });
  } catch {
    return '';
  }
}

defineExpose({ scrollToBottom });
</script>

<template>
  <div class="space-y-5">
    <!-- Offline warning if Hermes gateway isn't reachable -->
    <div
      v-if="!gatewayOnline && gatewayDetail"
      class="rounded-2xl border border-amber-400/60 dark:border-amber-700 bg-amber-50 dark:bg-amber-950/40 px-4 py-3 text-xs text-amber-950 dark:text-amber-100"
    >
      <strong>Hermes VPS offline:</strong> {{ gatewayDetail }}
    </div>

    <!-- Cenários Reais em 1 Clique -->
    <section class="bg-surface border border-border rounded-2xl p-5 space-y-3">
      <div class="flex items-center justify-between gap-2">
        <div class="flex items-center gap-2">
          <FlaskConical class="w-4 h-4 text-primary" />
          <h2 class="text-sm font-display font-bold text-text">Testar em situações reais</h2>
        </div>
        <span class="text-xs text-text-muted">Clique em um cenário para ver como o agente responde</span>
      </div>

      <div class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2.5">
        <button
          v-for="sc in scenarios"
          :key="sc.id"
          type="button"
          @click="submitMessage(sc.prompt)"
          :disabled="isSendingChat"
          class="text-left p-3 rounded-xl border border-border bg-bg-secondary/50 hover:border-primary hover:bg-primarySoft/40 dark:hover:bg-bg-secondary transition-colors cursor-pointer disabled:opacity-50"
        >
          <div class="text-xs font-bold text-text">{{ sc.title }}</div>
          <p class="text-[0.7rem] text-text-muted mt-0.5 line-clamp-2 leading-snug">{{ sc.description }}</p>
        </button>
      </div>
    </section>

    <!-- Main Split: Live Chat Console (8 cols) + Refinamentos & Sessões (4 cols) -->
    <div class="grid grid-cols-1 lg:grid-cols-12 gap-5 items-start">
      <!-- Chat Console -->
      <section class="lg:col-span-8 bg-surface border border-border rounded-2xl p-5 flex flex-col space-y-4">
        <div class="flex flex-wrap items-center justify-between gap-2 border-b border-border pb-3">
          <div class="min-w-0">
            <h3 class="text-sm font-display font-bold text-text flex items-center gap-2 flex-wrap">
              <Bot class="w-4 h-4 text-primary shrink-0" />
              <span>Conversar com {{ agentName }}</span>
              <span
                v-if="activeSessionId"
                class="px-2 py-0.5 rounded-full text-[0.68rem] font-semibold bg-primarySoft dark:bg-bg-secondary text-primary max-w-[220px] truncate"
              >
                {{ activeSessionTitle || activeSessionId }}
              </span>
            </h3>
            <p class="text-xs text-text-muted">
              Converse naturalmente ou use <code class="font-mono text-primary">/</code> para comandos rápidos (<code class="font-mono">/students</code>, <code class="font-mono">/activities</code>, <code class="font-mono">/analyze</code>).
            </p>
          </div>

          <div class="flex items-center gap-1.5 shrink-0">
            <button
              v-if="activeSessionId"
              type="button"
              @click="emit('back-default-chat')"
              class="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg border border-border bg-bg-secondary text-xs font-semibold text-text hover:border-primary cursor-pointer"
            >
              <ArrowLeft class="w-3.5 h-3.5" /> Padrão
            </button>
            <button
              type="button"
              @click="emit('new-session')"
              :disabled="isSendingChat || isLoadingSessionMessages"
              class="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg border border-primary bg-primarySoft dark:bg-bg-secondary text-xs font-bold text-primary cursor-pointer"
            >
              <Plus class="w-3.5 h-3.5" /> Nova conversa
            </button>
            <button
              v-if="chatHistory.length > 0"
              type="button"
              @click="emit('clear-chat')"
              class="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg border border-border bg-bg-secondary text-xs font-semibold text-text-muted hover:text-text cursor-pointer"
              title="Limpar visualização do chat"
            >
              <Eraser class="w-3.5 h-3.5" />
            </button>
          </div>
        </div>

        <!-- Messages -->
        <div
          ref="chatBoxRef"
          class="min-h-[340px] max-h-[480px] overflow-y-auto custom-scrollbar rounded-xl border border-border bg-bg-secondary/60 p-4 space-y-3"
        >
          <div
            v-if="isLoadingSessionMessages"
            class="h-[280px] flex flex-col items-center justify-center text-xs text-text-muted gap-2"
          >
            <RefreshCw class="w-5 h-5 animate-spin text-primary" />
            <span>Carregando histórico da sessão...</span>
          </div>

          <div
            v-else-if="chatHistory.length === 0"
            class="h-[280px] flex flex-col items-center justify-center text-center text-xs text-text-muted space-y-2 px-4"
          >
            <Sparkles class="w-7 h-7 text-primary opacity-75" />
            <p class="font-bold text-text text-sm">Pronto para testar</p>
            <p class="max-w-md leading-relaxed">
              Escolha um dos cenários reais acima ou digite uma mensagem abaixo. Se alguma resposta não ficar com a sua cara, clique em <strong>Registrar ajuste</strong> para refinar o agente.
            </p>
          </div>

          <template v-else>
            <div
              v-for="msg in chatHistory"
              :key="msg.id"
              class="flex"
              :class="msg.role === 'user' ? 'justify-end' : 'justify-start'"
            >
              <div
                class="max-w-[86%] rounded-2xl px-4 py-3 text-xs leading-relaxed break-words"
                :class="
                  msg.role === 'user'
                    ? 'bg-primary text-white rounded-br-sm whitespace-pre-wrap'
                    : 'bg-surface border border-border text-text rounded-bl-sm'
                "
              >
                <div class="flex items-center justify-between gap-3 mb-1">
                  <span class="text-[0.68rem] font-bold opacity-75">
                    {{ msg.role === 'user' ? 'Você' : agentName }}
                  </span>
                  <button
                    v-if="msg.role === 'assistant'"
                    type="button"
                    @click="openRefinementFromReply(msg.content)"
                    class="text-[0.68rem] font-semibold text-primary hover:underline cursor-pointer"
                  >
                    Registrar ajuste
                  </button>
                </div>

                <div v-if="msg.role === 'user'">{{ msg.content }}</div>
                <div
                  v-else
                  class="agent-md-content [&>*:first-child]:mt-0 [&>*:last-child]:mb-0"
                  v-html="renderAgentMarkdown(msg.content)"
                />

                <div
                  v-if="msg.actions && msg.actions.length > 0"
                  class="mt-2.5 pt-2 border-t border-border flex flex-wrap gap-1.5"
                >
                  <template v-for="(act, idx) in msg.actions" :key="idx">
                    <button
                      v-if="act.dashboard_url"
                      type="button"
                      @click="router.push(act.dashboard_url)"
                      class="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-primary text-white text-[0.7rem] font-bold cursor-pointer"
                    >
                      <ExternalLink class="w-3 h-3" />
                      {{ act.dashboard_label || 'Abrir no painel' }}
                    </button>
                    <a
                      v-else-if="act.url"
                      :href="act.url"
                      target="_blank"
                      rel="noopener noreferrer"
                      class="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-bg-secondary border border-border text-primary text-[0.7rem] font-bold"
                    >
                      <ExternalLink class="w-3 h-3" />
                      Abrir link
                    </a>
                  </template>
                </div>
              </div>
            </div>
          </template>

          <div v-if="isSendingChat" class="flex justify-start">
            <div class="rounded-2xl px-4 py-2.5 text-xs bg-surface border border-border text-text-muted flex items-center gap-2">
              <RefreshCw class="w-3.5 h-3.5 animate-spin text-primary" />
              {{ agentName }} está pensando e consultando o app...
            </div>
          </div>
        </div>

        <!-- Input + Slash Palette -->
        <div class="relative">
          <div
            v-if="isSlashMenuOpen && filteredSlashCommands.length > 0"
            class="absolute bottom-full left-0 right-0 mb-2 z-30 rounded-2xl border border-primary bg-surface shadow-lg overflow-hidden"
          >
            <div class="px-3.5 py-2 bg-bg-secondary border-b border-border flex items-center justify-between text-xs">
              <span class="font-bold text-text flex items-center gap-1.5">
                <Terminal class="w-3.5 h-3.5 text-primary" />
                Comandos rápidos ({{ filteredSlashCommands.length }})
              </span>
              <button type="button" @click="showSlashPalette = false" class="text-text-muted hover:text-text cursor-pointer">
                Fechar
              </button>
            </div>
            <div class="max-h-52 overflow-y-auto custom-scrollbar divide-y divide-border">
              <button
                v-for="(cmd, idx) in filteredSlashCommands"
                :key="cmd.command"
                type="button"
                @click="selectSlashCommand(cmd)"
                class="w-full px-3.5 py-2 text-left flex items-center justify-between gap-3 cursor-pointer"
                :class="idx === slashSelectedIndex ? 'bg-primarySoft/60 dark:bg-bg-secondary' : 'hover:bg-bg-secondary'"
              >
                <div class="min-w-0">
                  <code class="text-xs font-mono font-bold text-primary">{{ cmd.command }}</code>
                  <p class="text-[0.7rem] text-text-muted truncate">{{ cmd.description }}</p>
                </div>
              </button>
            </div>
          </div>

          <div class="flex items-end gap-2">
            <button
              type="button"
              @click="showSlashPalette = !showSlashPalette"
              class="px-3 py-3 rounded-xl border text-xs font-mono font-bold cursor-pointer shrink-0"
              :class="isSlashMenuOpen ? 'bg-primary text-white border-primary' : 'bg-bg-secondary border-border text-text hover:border-primary'"
              title="Comandos rápidos"
            >
              /
            </button>
            <textarea
              ref="inputRef"
              v-model="chatInput"
              @keydown="handleKeydown"
              rows="2"
              placeholder="Escreva uma mensagem ou teste uma situação real... (Enter para enviar)"
              class="flex-1 px-3.5 py-2.5 rounded-xl bg-input border border-border text-xs text-text placeholder:text-text-subtle focus:outline-none focus:border-primary resize-none"
            />
            <button
              type="button"
              @click="submitMessage()"
              :disabled="isSendingChat || !chatInput.trim()"
              class="inline-flex items-center gap-1.5 px-4 py-3 rounded-xl bg-primary text-white text-xs font-bold hover:bg-primary-hover disabled:opacity-45 cursor-pointer shrink-0"
            >
              <Send class="w-4 h-4" />
              Enviar
            </button>
          </div>
        </div>
      </section>

      <!-- Right Column: Refinamentos (Pilar 5) + Sessões Recentes -->
      <div class="lg:col-span-4 space-y-5">
        <!-- Ajustes & Refinamentos Salvos -->
        <section class="bg-surface border border-border rounded-2xl p-5 space-y-4">
          <div class="flex items-center justify-between gap-2">
            <div>
              <h3 class="text-sm font-display font-bold text-text flex items-center gap-1.5">
                <SlidersHorizontal class="w-4 h-4 text-primary" />
                Ajustes de comportamento
              </h3>
              <p class="text-[0.72rem] text-text-muted">
                Correções que você registrou nos testes — aplicadas automaticamente.
              </p>
            </div>
            <button
              type="button"
              @click="showRefinementForm = !showRefinementForm"
              class="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg border border-primary bg-primarySoft dark:bg-bg-secondary text-xs font-bold text-primary cursor-pointer shrink-0"
            >
              <Plus class="w-3.5 h-3.5" /> Novo
            </button>
          </div>

          <!-- New Refinement Form -->
          <div v-if="showRefinementForm" class="rounded-xl border border-primary/50 bg-bg-secondary/70 p-3.5 space-y-2.5">
            <input
              v-model="refScenario"
              type="text"
              placeholder="Situação (ex.: Aluno A1 travou em gramática)"
              class="w-full px-3 py-2 rounded-lg bg-input border border-border text-xs text-text focus:outline-none focus:border-primary"
            />
            <textarea
              v-model="refCorrection"
              rows="3"
              placeholder="Como o agente DEVE agir a partir de agora (ex.: Usar frases ainda mais curtas em inglês A1 e sempre dar 1 exemplo do dia a dia)."
              class="w-full px-3 py-2 rounded-lg bg-input border border-border text-xs text-text focus:outline-none focus:border-primary"
            />
            <div class="flex justify-end gap-1.5">
              <button
                type="button"
                @click="showRefinementForm = false"
                class="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg border border-border bg-surface text-xs font-semibold text-text-muted cursor-pointer"
              >
                <X class="w-3.5 h-3.5" /> Cancelar
              </button>
              <button
                type="button"
                @click="saveRefinement"
                :disabled="!refCorrection.trim()"
                class="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg bg-primary text-white text-xs font-bold disabled:opacity-45 cursor-pointer"
              >
                <Check class="w-3.5 h-3.5" /> Adicionar ajuste
              </button>
            </div>
          </div>

          <div v-if="refinements.length === 0" class="rounded-xl bg-bg-secondary/60 p-4 text-xs text-text-muted leading-relaxed">
            Nenhum ajuste registrado ainda. Rode um teste ao lado e clique em <strong>Registrar ajuste</strong> sempre que quiser refinar o jeito que o agente responde.
          </div>

          <div v-else class="space-y-2.5 max-h-72 overflow-y-auto custom-scrollbar pr-0.5">
            <div
              v-for="item in refinements"
              :key="item.id"
              class="rounded-xl border p-3 space-y-1.5"
              :class="item.active ? 'border-border bg-bg-secondary/50' : 'border-border/60 bg-bg-secondary/20 opacity-60'"
            >
              <div class="flex items-start justify-between gap-2">
                <span class="text-xs font-bold text-text">{{ item.scenario }}</span>
                <div class="flex items-center gap-1 shrink-0">
                  <input
                    type="checkbox"
                    :checked="item.active"
                    @change="emit('toggle-refinement', item.id)"
                    class="rounded border-border text-primary cursor-pointer"
                    title="Ativar / desativar ajuste"
                  />
                  <button
                    type="button"
                    @click="emit('remove-refinement', item.id)"
                    class="p-1 text-text-subtle hover:text-rose-500 cursor-pointer"
                    title="Remover ajuste"
                  >
                    <Trash2 class="w-3.5 h-3.5" />
                  </button>
                </div>
              </div>
              <p class="text-[0.72rem] text-text-muted leading-snug">{{ item.correction }}</p>
            </div>
          </div>
        </section>

        <!-- Sessões Recentes do Hermes (colapsável) -->
        <section class="bg-surface border border-border rounded-2xl p-5 space-y-3">
          <button
            type="button"
            @click="showSessionsPanel = !showSessionsPanel"
            class="w-full flex items-center justify-between gap-2 text-left cursor-pointer"
          >
            <span class="text-sm font-display font-bold text-text flex items-center gap-2">
              <History class="w-4 h-4 text-primary" />
              Conversas anteriores ({{ sessions.length }})
            </span>
            <ChevronRight
              class="w-4 h-4 text-text-muted transition-transform"
              :class="{ 'rotate-90': showSessionsPanel }"
            />
          </button>

          <div v-if="showSessionsPanel" class="space-y-2 max-h-64 overflow-y-auto custom-scrollbar pr-0.5 pt-1">
            <div v-if="sessions.length === 0" class="text-xs text-text-muted py-2">
              Nenhuma sessão anterior encontrada no Hermes.
            </div>
            <div
              v-for="sess in sessions"
              :key="sess.id"
              role="button"
              tabindex="0"
              @click="emit('open-session', sess)"
              @keydown.enter="emit('open-session', sess)"
              class="rounded-xl border p-2.5 space-y-1 transition-colors cursor-pointer"
              :class="
                activeSessionId === sess.id || (!activeSessionId && defaultSessionId === sess.id)
                  ? 'border-primary bg-primarySoft/50 dark:bg-bg-secondary'
                  : 'border-border bg-bg-secondary/40 hover:border-primary/60'
              "
            >
              <div class="flex items-center justify-between gap-2">
                <span class="text-xs font-bold text-text truncate">{{ sess.title || sess.id }}</span>
                <button
                  type="button"
                  @click.stop="emit('delete-session', sess)"
                  :disabled="deletingSessionId === sess.id"
                  class="p-1 text-text-subtle hover:text-rose-500 cursor-pointer shrink-0"
                  title="Excluir sessão"
                >
                  <Trash2 class="w-3.5 h-3.5" />
                </button>
              </div>
              <div class="flex items-center justify-between text-[0.68rem] text-text-muted">
                <span>{{ sess.message_count ?? 0 }} msgs</span>
                <span>{{ formatTs(sess.last_active || sess.started_at) }}</span>
              </div>
            </div>
          </div>
        </section>
      </div>
    </div>
  </div>
</template>
