<script setup lang="ts">
import SkeletonBlock from '@/components/ui/SkeletonBlock.vue';
import { ref, computed, onMounted } from 'vue';
import { useRouter } from 'vue-router';
import {
  Inbox,
  CheckCircle2,
  XCircle,
  RefreshCw,
  ExternalLink,
  ChevronDown,
  ChevronUp,
  Sparkles,
  Mail,
  Compass,
  Target,
  Layers,
  Drama,
  AlertTriangle,
  Pencil,
  Save,
} from 'lucide-vue-next';
import { apiGet, apiPost, apiPut } from '@/api/client';
import { ENDPOINTS } from '@/api/endpoints';
import { useToast } from '@/composables/useToast';
import type { AgentApprovalItem } from './types';

const emit = defineEmits<{
  (e: 'pending-count', count: number): void;
}>();

const router = useRouter();
const toast = useToast();

const items = ref<AgentApprovalItem[]>([]);
const pendingCount = ref(0);
const isLoading = ref(false);
const statusFilter = ref<'pending' | 'approved' | 'rejected' | 'all'>('pending');
const expandedIds = ref<Set<string>>(new Set());
const busyIds = ref<Set<string>>(new Set());

// Inline draft edit state (for message body / title / summary before approving)
const editingId = ref<string | null>(null);
const editTitle = ref('');
const editSummary = ref('');
const editMessageSubject = ref('');
const editMessageBody = ref('');

const STATUS_TABS: Array<{ id: 'pending' | 'approved' | 'rejected' | 'all'; label: string }> = [
  { id: 'pending', label: 'Pendentes' },
  { id: 'approved', label: 'Aprovados' },
  { id: 'rejected', label: 'Descartados' },
  { id: 'all', label: 'Todos' },
];

function getItemIcon(type: string) {
  switch (type) {
    case 'learning_trail':
      return Compass;
    case 'student_goals':
      return Target;
    case 'flashcard_deck':
      return Layers;
    case 'simulation':
      return Drama;
    case 'student_message':
    case 'feedback_reply':
      return Mail;
    case 'post_class_bundle':
      return Sparkles;
    default:
      return Inbox;
  }
}

function getStatusBadgeClass(status: string) {
  if (status === 'approved') return 'bg-emerald-100 dark:bg-emerald-900/40 text-emerald-700 dark:text-emerald-300';
  if (status === 'rejected') return 'bg-bg-secondary text-text-muted border border-border';
  if (status === 'failed') return 'bg-rose-100 dark:bg-rose-900/40 text-rose-700 dark:text-rose-300';
  return 'bg-amber-100 dark:bg-amber-900/40 text-amber-800 dark:text-amber-200';
}

function formatDate(iso?: string | null) {
  if (!iso) return '';
  try {
    return new Date(iso).toLocaleString('pt-BR', {
      day: '2-digit',
      month: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
    });
  } catch {
    return iso;
  }
}

function toggleExpand(id: string) {
  const next = new Set(expandedIds.value);
  if (next.has(id)) next.delete(id);
  else next.add(id);
  expandedIds.value = next;
}

function startEdit(item: AgentApprovalItem) {
  editingId.value = item.id;
  editTitle.value = item.title;
  editSummary.value = item.summary;
  const msg = item.item_type === 'post_class_bundle' ? item.payload?.student_message : item.payload;
  editMessageSubject.value = msg?.subject || msg?.title || '';
  editMessageBody.value = msg?.body || msg?.reply || '';
  const next = new Set(expandedIds.value);
  next.add(item.id);
  expandedIds.value = next;
}

function cancelEdit() {
  editingId.value = null;
}

async function saveEdit(item: AgentApprovalItem) {
  const nextBusy = new Set(busyIds.value);
  nextBusy.add(item.id);
  busyIds.value = nextBusy;
  try {
    const payloadPatch: Record<string, any> = {};
    if (item.item_type === 'post_class_bundle' && item.payload?.student_message) {
      payloadPatch.student_message = {
        ...item.payload.student_message,
        subject: editMessageSubject.value,
        body: editMessageBody.value,
      };
    } else if (item.item_type === 'student_message') {
      payloadPatch.subject = editMessageSubject.value;
      payloadPatch.body = editMessageBody.value;
    } else if (item.item_type === 'feedback_reply') {
      payloadPatch.reply = editMessageBody.value;
    }

    await apiPut(ENDPOINTS.DASHBOARD_CONFIG_AGENT_APPROVAL_DETAIL(item.id), {
      title: editTitle.value,
      summary: editSummary.value,
      payload: Object.keys(payloadPatch).length ? payloadPatch : undefined,
    });
    toast.success('Rascunho atualizado!');
    editingId.value = null;
    await loadApprovals(true);
  } catch (err: any) {
    toast.error(err?.message || 'Erro ao atualizar item.');
  } finally {
    const clean = new Set(busyIds.value);
    clean.delete(item.id);
    busyIds.value = clean;
  }
}

async function loadApprovals(silent = false) {
  if (!silent) isLoading.value = true;
  try {
    const res = await apiGet<any>(
      `${ENDPOINTS.DASHBOARD_CONFIG_AGENT_APPROVALS}?status=${encodeURIComponent(statusFilter.value)}&limit=60`,
    );
    items.value = Array.isArray(res?.items) ? res.items : [];
    pendingCount.value = Number(res?.pending_count || 0);
    emit('pending-count', pendingCount.value);
  } catch (err: any) {
    if (!silent) toast.error(err?.message || 'Não foi possível carregar a Inbox de Aprovações.');
  } finally {
    isLoading.value = false;
  }
}

async function handleApprove(item: AgentApprovalItem) {
  const nextBusy = new Set(busyIds.value);
  nextBusy.add(item.id);
  busyIds.value = nextBusy;
  try {
    const res = await apiPost<any>(ENDPOINTS.DASHBOARD_CONFIG_AGENT_APPROVAL_APPROVE(item.id), {});
    if (res?.ok) {
      toast.success(`Aprovado e aplicado: ${item.title}`);
    } else {
      toast.error(res?.execution?.error || 'Item processado com ressalvas — veja os detalhes.');
    }
    await loadApprovals(true);
  } catch (err: any) {
    toast.error(err?.message || 'Erro ao aprovar item.');
  } finally {
    const clean = new Set(busyIds.value);
    clean.delete(item.id);
    busyIds.value = clean;
  }
}

async function handleReject(item: AgentApprovalItem) {
  const nextBusy = new Set(busyIds.value);
  nextBusy.add(item.id);
  busyIds.value = nextBusy;
  try {
    await apiPost<any>(ENDPOINTS.DASHBOARD_CONFIG_AGENT_APPROVAL_REJECT(item.id), { reason: 'Descartado pela professora' });
    toast.info('Item descartado.');
    await loadApprovals(true);
  } catch (err: any) {
    toast.error(err?.message || 'Erro ao descartar item.');
  } finally {
    const clean = new Set(busyIds.value);
    clean.delete(item.id);
    busyIds.value = clean;
  }
}

function setStatusFilter(st: 'pending' | 'approved' | 'rejected' | 'all') {
  statusFilter.value = st;
  loadApprovals(false);
}

function openDashboardLink(url: string) {
  if (!url) return;
  if (url.startsWith('/')) {
    router.push(url);
  } else {
    window.open(url, '_blank', 'noopener,noreferrer');
  }
}

const emptyMessage = computed(() => {
  if (statusFilter.value === 'pending') {
    return 'Tudo em dia! Quando o Taty\'s Agent gerar rascunhos de trilhas, pacotes pós-aula, flashcards ou mensagens, eles aparecerão aqui para sua aprovação com 1 clique.';
  }
  return 'Nenhum item encontrado neste filtro.';
});

onMounted(() => {
  loadApprovals(false);
});

defineExpose({ reload: () => loadApprovals(true) });
</script>

<template>
  <div class="space-y-5">
    <!-- Header Banner -->
    <section class="bg-surface border border-border rounded-2xl p-5 flex flex-col sm:flex-row sm:items-center justify-between gap-4">
      <div class="flex items-start gap-3">
        <div class="w-10 h-10 rounded-xl bg-primarySoft dark:bg-bg-secondary text-primary flex items-center justify-center shrink-0">
          <Inbox class="w-5 h-5" />
        </div>
        <div>
          <div class="flex items-center gap-2 flex-wrap">
            <h2 class="text-base font-display font-bold text-text">Inbox de Aprovações (Inbox da Tati)</h2>
            <span
              v-if="pendingCount > 0"
              class="px-2.5 py-0.5 rounded-full text-[0.7rem] font-extrabold bg-amber-100 dark:bg-amber-900/40 text-amber-800 dark:text-amber-200"
            >
              {{ pendingCount }} aguardando revisão
            </span>
          </div>
          <p class="text-xs text-text-muted mt-0.5 leading-relaxed">
            Revise, edite e libere com 1 clique tudo que o agente preparou em segundo plano: trilhas em rascunho, pacotes pós-aula, objetivos, flashcards, simulações e mensagens.
          </p>
        </div>
      </div>

      <button
        type="button"
        @click="loadApprovals(false)"
        :disabled="isLoading"
        class="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl border border-border bg-bg-secondary text-xs font-bold text-text hover:border-primary disabled:opacity-50 cursor-pointer shrink-0"
      >
        <RefreshCw class="w-3.5 h-3.5" :class="{ 'animate-spin': isLoading }" />
        Atualizar
      </button>
    </section>

    <!-- Filter Chips -->
    <div class="flex items-center gap-2 flex-wrap">
      <button
        v-for="st in STATUS_TABS"
        :key="st.id"
        type="button"
        @click="setStatusFilter(st.id)"
        class="px-3.5 py-1.5 rounded-xl text-xs font-bold border transition-colors cursor-pointer"
        :class="
          statusFilter === st.id
            ? 'bg-primary text-white border-primary'
            : 'bg-surface border-border text-text-muted hover:text-text hover:border-primary/40'
        "
      >
        {{ st.label }}
        <span v-if="st.id === 'pending' && pendingCount > 0" class="ml-1 opacity-90">({{ pendingCount }})</span>
      </button>
    </div>

    <!-- Loading -->
    <div v-if="isLoading" class="space-y-3" aria-busy="true">
      <SkeletonBlock class="h-6 w-1/3" />
      <SkeletonBlock class="h-24 w-full" />
      <SkeletonBlock class="h-24 w-full" />
    </div>

    <!-- Empty -->
    <div v-else-if="items.length === 0" class="bg-surface border border-dashed border-border rounded-2xl p-10 text-center space-y-2">
      <Inbox class="w-9 h-9 text-text-subtle mx-auto" />
      <p class="text-sm font-bold text-text">Inbox limpa</p>
      <p class="text-xs text-text-muted max-w-md mx-auto leading-relaxed">{{ emptyMessage }}</p>
    </div>

    <!-- Approval Cards -->
    <div v-else class="space-y-3">
      <article
        v-for="item in items"
        :key="item.id"
        class="bg-surface border border-border rounded-2xl p-5 space-y-3 transition-all hover:border-primary/40"
      >
        <div class="flex flex-col md:flex-row md:items-start justify-between gap-3">
          <div class="flex items-start gap-3 min-w-0">
            <div class="w-9 h-9 rounded-xl bg-primarySoft dark:bg-bg-secondary text-primary flex items-center justify-center shrink-0 mt-0.5">
              <component :is="getItemIcon(item.item_type)" class="w-4.5 h-4.5" />
            </div>
            <div class="min-w-0 space-y-1">
              <div class="flex items-center gap-2 flex-wrap">
                <span class="px-2 py-0.5 rounded-md text-[0.65rem] font-bold bg-bg-secondary border border-border text-text-muted">
                  {{ item.item_type_label }}
                </span>
                <span class="px-2 py-0.5 rounded-full text-[0.65rem] font-bold" :class="getStatusBadgeClass(item.status)">
                  {{ item.status_label }}
                </span>
                <span v-if="item.student_username" class="text-[0.7rem] font-mono text-primary font-semibold">
                  @{{ item.student_username }}
                </span>
                <span class="text-[0.68rem] text-text-subtle">{{ formatDate(item.created_at) }}</span>
              </div>
              <h3 class="text-sm font-display font-bold text-text">{{ item.title }}</h3>
              <p v-if="item.summary" class="text-xs text-text-muted leading-relaxed">{{ item.summary }}</p>
            </div>
          </div>

          <!-- Actions -->
          <div class="flex items-center gap-2 shrink-0 flex-wrap">
            <button
              type="button"
              @click="toggleExpand(item.id)"
              class="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg border border-border bg-bg-secondary text-xs font-semibold text-text hover:border-primary cursor-pointer"
            >
              <ChevronUp v-if="expandedIds.has(item.id)" class="w-3.5 h-3.5" />
              <ChevronDown v-else class="w-3.5 h-3.5" />
              Detalhes
            </button>

            <button
              v-if="item.dashboard_url && item.dashboard_url !== '/dashboard?tab=agent&agent_tab=approvals'"
              type="button"
              @click="openDashboardLink(item.dashboard_url)"
              class="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg border border-border bg-bg-secondary text-xs font-semibold text-text hover:border-primary cursor-pointer"
            >
              Abrir
              <ExternalLink class="w-3 h-3" />
            </button>

            <template v-if="item.status === 'pending' || item.status === 'failed'">
              <button
                type="button"
                @click="startEdit(item)"
                class="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg border border-border bg-bg-secondary text-xs font-semibold text-text hover:border-primary cursor-pointer"
              >
                <Pencil class="w-3.5 h-3.5" />
                Editar
              </button>
              <button
                type="button"
                @click="handleApprove(item)"
                :disabled="busyIds.has(item.id)"
                class="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg bg-emerald-600 text-white text-xs font-bold hover:bg-emerald-700 disabled:opacity-50 cursor-pointer"
              >
                <CheckCircle2 class="w-3.5 h-3.5" />
                {{ busyIds.has(item.id) ? 'Aplicando...' : 'Aprovar e Aplicar' }}
              </button>
              <button
                type="button"
                @click="handleReject(item)"
                :disabled="busyIds.has(item.id)"
                class="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg border border-rose-500/40 text-rose-600 dark:text-rose-400 text-xs font-bold hover:bg-rose-500/10 disabled:opacity-50 cursor-pointer"
              >
                <XCircle class="w-3.5 h-3.5" />
                Descartar
              </button>
            </template>
          </div>
        </div>

        <!-- Inline Editor -->
        <div v-if="editingId === item.id" class="rounded-xl border border-primary/40 bg-bg-secondary/60 p-4 space-y-3">
          <div class="text-xs font-bold text-primary">Editar rascunho antes de aprovar</div>
          <div class="grid grid-cols-1 md:grid-cols-2 gap-3">
            <div class="space-y-1">
              <label class="text-[0.7rem] font-semibold text-text-muted">Título</label>
              <input v-model="editTitle" type="text" class="w-full px-3 py-2 rounded-xl bg-input border border-border text-xs text-text" />
            </div>
            <div v-if="item.item_type === 'student_message' || item.payload?.student_message" class="space-y-1">
              <label class="text-[0.7rem] font-semibold text-text-muted">Assunto do e-mail / notificação</label>
              <input v-model="editMessageSubject" type="text" class="w-full px-3 py-2 rounded-xl bg-input border border-border text-xs text-text" />
            </div>
          </div>
          <div class="space-y-1">
            <label class="text-[0.7rem] font-semibold text-text-muted">Resumo</label>
            <textarea v-model="editSummary" rows="2" class="w-full px-3 py-2 rounded-xl bg-input border border-border text-xs text-text" />
          </div>
          <div v-if="item.item_type === 'student_message' || item.item_type === 'feedback_reply' || item.payload?.student_message" class="space-y-1">
            <label class="text-[0.7rem] font-semibold text-text-muted">Texto da mensagem para o aluno</label>
            <textarea v-model="editMessageBody" rows="4" class="w-full px-3 py-2 rounded-xl bg-input border border-border text-xs text-text" />
          </div>
          <div class="flex items-center justify-end gap-2">
            <button type="button" @click="cancelEdit" class="px-3 py-1.5 rounded-lg border border-border text-xs font-semibold text-text-muted cursor-pointer">
              Cancelar
            </button>
            <button type="button" @click="saveEdit(item)" :disabled="busyIds.has(item.id)" class="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg bg-primary text-white text-xs font-bold cursor-pointer">
              <Save class="w-3.5 h-3.5" />
              Salvar rascunho
            </button>
          </div>
        </div>

        <!-- Expanded Preview -->
        <div v-if="expandedIds.has(item.id)" class="rounded-xl border border-border bg-bg-secondary/50 p-4 space-y-3 text-xs">
          <!-- Post-Class Bundle Preview -->
          <template v-if="item.item_type === 'post_class_bundle'">
            <div v-if="item.payload?.class_notes" class="space-y-1">
              <div class="font-bold text-text">Notas da aula</div>
              <p class="text-text-muted whitespace-pre-line">{{ item.payload.class_notes }}</p>
            </div>
            <div class="grid grid-cols-1 md:grid-cols-2 gap-2.5">
              <div v-if="item.payload?.flashcard_deck" class="p-3 rounded-lg bg-surface border border-border">
                <div class="font-bold text-text">Flashcards: {{ item.payload.flashcard_deck.title }}</div>
                <div class="text-text-muted">{{ item.payload.flashcard_deck.card_count }} cards (rascunho — publica ao aprovar)</div>
              </div>
              <div v-if="item.payload?.simulation" class="p-3 rounded-lg bg-surface border border-border">
                <div class="font-bold text-text">Simulação: {{ item.payload.simulation.title }}</div>
                <div class="text-text-muted">Rascunho — publica ao aprovar</div>
              </div>
            </div>
            <div v-if="item.payload?.next_step_suggestion" class="p-3 rounded-lg bg-surface border border-border">
              <div class="font-bold text-text">Sugestão para a trilha</div>
              <p class="text-text-muted mt-0.5">{{ item.payload.next_step_suggestion }}</p>
            </div>
            <div v-if="item.payload?.student_message?.body" class="p-3 rounded-lg bg-surface border border-border space-y-1">
              <div class="font-bold text-text">
                Mensagem rascunho ({{ (item.payload.student_message.channels || ['email', 'in_app']).join(' + ') }}) —
                {{ item.payload.student_message.subject }}
              </div>
              <p class="text-text-muted whitespace-pre-line">{{ item.payload.student_message.body }}</p>
            </div>
          </template>

          <!-- Learning Trail Preview -->
          <template v-else-if="item.item_type === 'learning_trail' && Array.isArray(item.payload?.phases)">
            <div class="font-bold text-text">Fases da trilha proposta ({{ item.payload.phases.length }}):</div>
            <div class="space-y-2">
              <div v-for="ph in item.payload.phases" :key="ph.phase_number" class="p-3 rounded-lg bg-surface border border-border">
                <div class="font-bold text-text">{{ ph.title }}</div>
                <ul class="mt-1 space-y-0.5 text-text-muted list-disc list-inside">
                  <li v-for="(st, sIdx) in ph.steps || []" :key="sIdx">
                    <span class="font-semibold text-text">{{ st.title }}</span>
                    <span v-if="st.activity_type"> ({{ st.activity_type }})</span>
                  </li>
                </ul>
              </div>
            </div>
          </template>

          <!-- Message Preview -->
          <template v-else-if="item.item_type === 'student_message'">
            <div class="font-bold text-text">Assunto: {{ item.payload?.subject || item.title }}</div>
            <p class="text-text-muted whitespace-pre-line">{{ item.payload?.body }}</p>
          </template>

          <!-- Generic JSON summary -->
          <template v-else>
            <pre class="text-[0.7rem] font-mono text-text-muted overflow-x-auto whitespace-pre-wrap">{{ JSON.stringify(item.payload, null, 2) }}</pre>
          </template>

          <!-- Execution feedback if already processed -->
          <div v-if="item.result_info && Object.keys(item.result_info).length > 0" class="pt-2 border-t border-border">
            <div class="flex items-center gap-1.5 font-bold" :class="item.status === 'failed' ? 'text-rose-500' : 'text-emerald-600 dark:text-emerald-400'">
              <AlertTriangle v-if="item.status === 'failed'" class="w-3.5 h-3.5" />
              <CheckCircle2 v-else class="w-3.5 h-3.5" />
              Resultado da execução
            </div>
            <pre class="mt-1 text-[0.68rem] font-mono text-text-muted overflow-x-auto whitespace-pre-wrap">{{ JSON.stringify(item.result_info, null, 2) }}</pre>
          </div>
        </div>
      </article>
    </div>
  </div>
</template>
