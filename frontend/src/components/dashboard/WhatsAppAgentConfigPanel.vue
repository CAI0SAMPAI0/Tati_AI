<script setup lang="ts">
import HelpDrawer from '@/components/ui/HelpDrawer.vue';
import { ref, computed } from 'vue';
import {
  RefreshCw,
  Users,
  CheckCircle,
  Send,
  Plus,
  Trash2,
  CalendarClock,
  FileText,
  Image as ImageIcon,
  ShieldAlert,
  Play,
  Sparkles,
  Loader2,
  Check,
  X,
  Edit2,
} from 'lucide-vue-next';
import { apiPost, apiPut, apiDelete } from '@/api/client';
import { useToast } from '@/composables/useToast';

export interface WhatsAppScopeInfo {
  owner_scope: 'teacher' | 'programmer';
  instance_name: string;
  is_programmer_sandbox: boolean;
  provider: 'evolution' | 'waha';
  sandbox_rules?: {
    allowed_students: string[];
    allowed_phones: string[];
    note: string;
  } | null;
}

export interface WhatsAppGroupItem {
  id: string;
  owner_scope: string;
  group_jid: string;
  group_name: string;
  alias: string;
  participants_count: number;
  is_allowed: boolean;
  notes: string;
  updated_at?: string | null;
}

export interface WhatsAppTemplateItem {
  id: string;
  slug: string;
  title: string;
  category: string;
  body_template: string;
  attach_activity_card: boolean;
  is_active: boolean;
}

export interface WhatsAppScheduleItem {
  id: string;
  name: string;
  template_id: string | null;
  template_title?: string | null;
  custom_message: string;
  target_type: 'group' | 'student' | 'all_active_students';
  target_group_jid: string;
  target_group_name: string;
  target_student_username: string;
  recurrence_type?: 'monthly' | 'once';
  scheduled_date?: string;
  day_of_month: number;
  send_time: string;
  move_weekend_to_next_business_day: boolean;
  is_active: boolean;
  last_run_month: string;
  last_run_at?: string | null;
  last_run_status: string;
  next_run?: {
    date_iso: string;
    label: string;
    moved_from_weekend: boolean;
  };
}

const props = defineProps<{
  mode: 'groups' | 'templates_schedules';
  scope: WhatsAppScopeInfo | null;
  groups: WhatsAppGroupItem[];
  templates: WhatsAppTemplateItem[];
  schedules: WhatsAppScheduleItem[];
  students: { username: string; name: string }[];
}>();

const emit = defineEmits<{
  (e: 'update:groups', val: WhatsAppGroupItem[]): void;
  (e: 'update:templates', val: WhatsAppTemplateItem[]): void;
  (e: 'update:schedules', val: WhatsAppScheduleItem[]): void;
  (e: 'refresh'): void;
}>();

const toast = useToast();

// --- GROUPS ---
const groupSearch = ref('');
const syncingGroups = ref(false);
const savingGroupId = ref<string | null>(null);
const editingAliasGroupId = ref<string | null>(null);
const aliasDraft = ref('');
const testingGroupId = ref<string | null>(null);

const filteredGroups = computed(() => {
  const q = groupSearch.value.trim().toLowerCase();
  if (!q) return props.groups;
  return props.groups.filter(
    (g) =>
      g.group_name.toLowerCase().includes(q) ||
      (g.alias || '').toLowerCase().includes(q) ||
      g.group_jid.toLowerCase().includes(q),
  );
});

const allowedGroups = computed(() => props.groups.filter((g) => g.is_allowed));

async function handleSyncGroups() {
  syncingGroups.value = true;
  try {
    const res = await apiPost<any>('/dashboard/whatsapp/agent/groups/sync', {});
    if (Array.isArray(res?.groups)) {
      emit('update:groups', res.groups);
    }
    if (res?.ok) {
      toast.success(`${res.synced_count ?? 0} grupo(s) sincronizado(s) da Evolution API!`);
    } else {
      toast.error(res?.error || 'Não foi possível sincronizar grupos.');
    }
  } catch (err: any) {
    toast.error(err?.message || 'Erro ao sincronizar grupos da Evolution API.');
  } finally {
    syncingGroups.value = false;
  }
}

async function handleToggleGroupAllowed(g: WhatsAppGroupItem) {
  savingGroupId.value = g.id;
  try {
    const res = await apiPut<any>(`/dashboard/whatsapp/agent/groups/${g.id}`, {
      is_allowed: !g.is_allowed,
    });
    if (Array.isArray(res?.groups)) {
      emit('update:groups', res.groups);
    }
    toast.success(
      !g.is_allowed
        ? `Grupo "${g.alias || g.group_name}" liberado para o Taty's Agent!`
        : `Permissão revogada para "${g.alias || g.group_name}".`,
    );
  } catch (err: any) {
    toast.error(err?.message || 'Erro ao atualizar permissão do grupo.');
  } finally {
    savingGroupId.value = null;
  }
}

function startEditAlias(g: WhatsAppGroupItem) {
  editingAliasGroupId.value = g.id;
  aliasDraft.value = g.alias || '';
}

async function saveAlias(g: WhatsAppGroupItem) {
  savingGroupId.value = g.id;
  try {
    const res = await apiPut<any>(`/dashboard/whatsapp/agent/groups/${g.id}`, {
      alias: aliasDraft.value.trim(),
    });
    if (Array.isArray(res?.groups)) {
      emit('update:groups', res.groups);
    }
    editingAliasGroupId.value = null;
    toast.success('Apelido do grupo salvo!');
  } catch (err: any) {
    toast.error(err?.message || 'Erro ao salvar apelido.');
  } finally {
    savingGroupId.value = null;
  }
}

async function handleTestGroup(g: WhatsAppGroupItem, withActivityCard = false) {
  testingGroupId.value = g.id;
  try {
    const res = await apiPost<any>(`/dashboard/whatsapp/agent/groups/${g.id}/test`, {
      attach_activity_card: withActivityCard,
      activity_type: 'games',
      activity_title: withActivityCard ? 'Character Adjectives' : '',
      message: withActivityCard
        ? 'Teste de envio com card visual de atividade (Character Adjectives) pelo Taty\'s Agent.'
        : `Olá! Mensagem de teste enviada pelo Taty's Agent para o grupo *${g.alias || g.group_name}*.`,
    });
    toast.success(res?.message || 'Teste enviado no grupo!');
  } catch (err: any) {
    toast.error(err?.message || 'Erro ao enviar teste no grupo.');
  } finally {
    testingGroupId.value = null;
  }
}

// --- TEMPLATES ---
const showTemplateForm = ref(false);
const savingTemplate = ref(false);
const tplForm = ref({
  id: '',
  title: '',
  category: 'activity',
  body_template: '',
  attach_activity_card: false,
  is_active: true,
});

const TEMPLATE_PLACEHOLDERS = ['{aluno}', '{atividade}', '{nivel}', '{link}', '{data}', '{mes}'];

function openNewTemplate() {
  tplForm.value = {
    id: '',
    title: '',
    category: 'activity',
    body_template: '',
    attach_activity_card: true,
    is_active: true,
  };
  showTemplateForm.value = true;
}

function editTemplate(t: WhatsAppTemplateItem) {
  tplForm.value = {
    id: t.id,
    title: t.title,
    category: t.category,
    body_template: t.body_template,
    attach_activity_card: t.attach_activity_card,
    is_active: t.is_active,
  };
  showTemplateForm.value = true;
}

function insertPlaceholder(ph: string) {
  tplForm.value.body_template = `${tplForm.value.body_template}${tplForm.value.body_template ? ' ' : ''}${ph}`;
}

async function saveTemplate() {
  if (!tplForm.value.title.trim() || !tplForm.value.body_template.trim()) {
    toast.error('Preencha o título e o texto do formato.');
    return;
  }
  savingTemplate.value = true;
  try {
    const res = await apiPost<any>('/dashboard/whatsapp/agent/templates', tplForm.value);
    if (Array.isArray(res?.templates)) emit('update:templates', res.templates);
    showTemplateForm.value = false;
    toast.success('Formato de mensagem salvo!');
  } catch (err: any) {
    toast.error(err?.message || 'Erro ao salvar formato.');
  } finally {
    savingTemplate.value = false;
  }
}

async function removeTemplate(id: string) {
  if (!confirm('Remover este formato de mensagem?')) return;
  try {
    const res = await apiDelete<any>(`/dashboard/whatsapp/agent/templates/${id}`);
    if (Array.isArray(res?.templates)) emit('update:templates', res.templates);
    toast.success('Formato removido.');
  } catch (err: any) {
    toast.error(err?.message || 'Erro ao remover formato.');
  }
}

// --- SCHEDULES (MONTHLY OR ONE-TIME) ---
const showScheduleForm = ref(false);
const savingSchedule = ref(false);
const runningScheduleId = ref<string | null>(null);

function getDefaultTomorrowIso(): string {
  const d = new Date();
  d.setDate(d.getDate() + 1);
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, '0');
  const day = String(d.getDate()).padStart(2, '0');
  return `${y}-${m}-${day}`;
}

function formatBrDate(iso?: string): string {
  if (!iso || iso.length < 10) return '';
  const [y, m, d] = iso.slice(0, 10).split('-');
  return d && m && y ? `${d}/${m}/${y}` : iso;
}

const schedForm = ref({
  id: '',
  name: '',
  template_id: '',
  custom_message: '',
  target_type: 'group' as 'group' | 'student' | 'all_active_students',
  target_group_jid: '',
  target_student_username: '',
  recurrence_type: 'monthly' as 'monthly' | 'once',
  scheduled_date: getDefaultTomorrowIso(),
  day_of_month: 5,
  send_time: '09:00',
  move_weekend_to_next_business_day: true,
  is_active: true,
});

function setScheduleRecurrence(nextType: 'monthly' | 'once') {
  schedForm.value.recurrence_type = nextType;
  if (nextType === 'once') {
    if (!schedForm.value.scheduled_date) {
      schedForm.value.scheduled_date = getDefaultTomorrowIso();
    }
    if (!schedForm.value.id) {
      schedForm.value.move_weekend_to_next_business_day = false;
    }
  } else if (!schedForm.value.id) {
    schedForm.value.move_weekend_to_next_business_day = true;
  }
}

function openNewSchedule() {
  schedForm.value = {
    id: '',
    name: '',
    template_id: props.templates[0]?.id || '',
    custom_message: '',
    target_type: allowedGroups.value.length > 0 ? 'group' : 'student',
    target_group_jid: allowedGroups.value[0]?.group_jid || '',
    target_student_username: props.scope?.is_programmer_sandbox ? 'caio.sampaio' : '',
    recurrence_type: 'monthly',
    scheduled_date: getDefaultTomorrowIso(),
    day_of_month: 5,
    send_time: '09:00',
    move_weekend_to_next_business_day: true,
    is_active: true,
  };
  showScheduleForm.value = true;
}

function editSchedule(s: WhatsAppScheduleItem) {
  const rec: 'monthly' | 'once' = s.recurrence_type === 'once' ? 'once' : 'monthly';
  schedForm.value = {
    id: s.id,
    name: s.name,
    template_id: s.template_id || '',
    custom_message: s.custom_message || '',
    target_type: s.target_type,
    target_group_jid: s.target_group_jid || '',
    target_student_username: s.target_student_username || '',
    recurrence_type: rec,
    scheduled_date: s.scheduled_date || s.next_run?.date_iso || getDefaultTomorrowIso(),
    day_of_month: s.day_of_month,
    send_time: s.send_time || '09:00',
    move_weekend_to_next_business_day: s.move_weekend_to_next_business_day,
    is_active: s.is_active,
  };
  showScheduleForm.value = true;
}

async function saveSchedule() {
  if (!schedForm.value.name.trim()) {
    toast.error('Dê um nome para o agendamento.');
    return;
  }
  if (schedForm.value.recurrence_type === 'once' && !schedForm.value.scheduled_date) {
    toast.error('Escolha a data do envio único.');
    return;
  }
  savingSchedule.value = true;
  try {
    const res = await apiPost<any>('/dashboard/whatsapp/agent/schedules', schedForm.value);
    if (Array.isArray(res?.schedules)) emit('update:schedules', res.schedules);
    showScheduleForm.value = false;
    toast.success('Agendamento salvo!');
  } catch (err: any) {
    toast.error(err?.message || 'Erro ao salvar agendamento.');
  } finally {
    savingSchedule.value = false;
  }
}

async function toggleScheduleActive(s: WhatsAppScheduleItem) {
  try {
    const res = await apiPost<any>('/dashboard/whatsapp/agent/schedules', {
      ...s,
      is_active: !s.is_active,
    });
    if (Array.isArray(res?.schedules)) emit('update:schedules', res.schedules);
    toast.success(!s.is_active ? 'Agendamento ativado!' : 'Agendamento pausado.');
  } catch (err: any) {
    toast.error(err?.message || 'Erro ao alterar status.');
  }
}

async function removeSchedule(id: string) {
  if (!confirm('Remover este agendamento mensal?')) return;
  try {
    const res = await apiDelete<any>(`/dashboard/whatsapp/agent/schedules/${id}`);
    if (Array.isArray(res?.schedules)) emit('update:schedules', res.schedules);
    toast.success('Agendamento removido.');
  } catch (err: any) {
    toast.error(err?.message || 'Erro ao remover agendamento.');
  }
}

async function runScheduleNow(s: WhatsAppScheduleItem) {
  runningScheduleId.value = s.id;
  try {
    const res = await apiPost<any>(`/dashboard/whatsapp/agent/schedules/${s.id}/run`, {});
    if (Array.isArray(res?.schedules)) emit('update:schedules', res.schedules);
    toast.success(res?.status || 'Disparo manual concluído!');
  } catch (err: any) {
    toast.error(err?.message || 'Erro ao disparar agendamento.');
  } finally {
    runningScheduleId.value = null;
  }
}
</script>

<template>
  <!-- SANDBOX WARNING BANNER (ONLY FOR PROGRAMMER) -->
  <div
    v-if="scope?.is_programmer_sandbox"
    class="mb-6 p-4 rounded-2xl border border-amber-500/35 bg-amber-500/10 flex items-start gap-3"
  >
    <ShieldAlert class="w-5 h-5 text-amber-500 shrink-0 mt-0.5" />
    <div class="text-xs space-y-1">
      <div class="font-bold text-amber-500">
        Modo Sandbox Programador ativo (Instância: @{{ scope.instance_name }})
      </div>
      <p class="text-text-muted leading-relaxed">
        {{ scope.sandbox_rules?.note }}
      </p>
    </div>
  </div>

  <!-- ========================================================= -->
  <!-- MODE 1: ALLOWED GROUPS FOR AGENT                          -->
  <!-- ========================================================= -->
  <div v-if="mode === 'groups'" class="bg-surface border border-border rounded-3xl overflow-hidden shadow-xs">
    <div class="p-6 border-b border-border bg-bg-secondary/30 flex flex-col sm:flex-row sm:items-center justify-between gap-4">
      <div class="flex items-center gap-3">
        <div class="w-10 h-10 rounded-2xl bg-emerald-500/10 text-emerald-500 flex items-center justify-center">
          <Users class="w-5 h-5" />
        </div>
        <div>
          <h2 class="font-bold text-sm uppercase tracking-wider text-text">
            Grupos Permitidos para o Agente
          </h2>
          <HelpDrawer title="Grupos Permitidos para o Agente">
            <p>Escolha exatamente quais grupos o Taty's Agent pode enviar mensagens quando você pedir pelo nome no chat.</p>
          </HelpDrawer>
        </div>
      </div>

      <button
        type="button"
        @click="handleSyncGroups"
        :disabled="syncingGroups"
        class="px-4 py-2.5 rounded-xl bg-primary text-white text-xs font-bold hover:bg-primary-hover transition-all flex items-center gap-2 cursor-pointer disabled:opacity-50"
      >
        <RefreshCw class="w-3.5 h-3.5" :class="syncingGroups ? 'animate-spin' : ''" />
        <span>{{ syncingGroups ? 'Sincronizando...' : 'Sincronizar Grupos do WhatsApp' }}</span>
      </button>
    </div>

    <div class="p-4 sm:p-6 border-b border-border bg-bg-secondary/10 flex flex-col sm:flex-row items-stretch sm:items-center justify-between gap-3">
      <input
        v-model="groupSearch"
        type="text"
        placeholder="Filtrar grupo por nome ou apelido..."
        class="flex-1 max-w-md px-3.5 py-2 rounded-xl bg-surface border border-border text-xs text-text placeholder:text-text-subtle focus:outline-none focus:border-primary"
      />
      <div class="text-xs text-text-muted font-semibold">
        Autorizados: <span class="text-emerald-500 font-black">{{ allowedGroups.length }}</span> / {{ groups.length }}
      </div>
    </div>

    <div v-if="filteredGroups.length === 0" class="p-10 text-center space-y-2">
      <p class="text-sm font-semibold text-text">Nenhum grupo sincronizado ainda.</p>
      <p class="text-xs text-text-muted max-w-md mx-auto">
        Conecte seu WhatsApp na aba <strong>Conexão</strong> e clique em <strong>Sincronizar Grupos do WhatsApp</strong> para escolher os grupos autorizados.
      </p>
    </div>

    <div v-else class="divide-y divide-border">
      <div
        v-for="g in filteredGroups"
        :key="g.id"
        class="p-4 sm:px-6 flex flex-col md:flex-row md:items-center justify-between gap-4 hover:bg-bg-secondary/20 transition-colors"
      >
        <div class="min-w-0 space-y-1">
          <div class="flex items-center gap-2 flex-wrap">
            <span class="font-bold text-sm text-text">{{ g.group_name }}</span>
            <span
              v-if="g.is_allowed"
              class="px-2 py-0.5 rounded-full text-[10px] font-bold bg-emerald-500/10 text-emerald-500 border border-emerald-500/20"
            >
              Permitido ao Agente
            </span>
            <span class="text-[11px] text-text-subtle">
              {{ g.participants_count || 0 }} participantes
            </span>
          </div>

          <!-- Alias editor (for easy voice/chat name matching) -->
          <div v-if="editingAliasGroupId === g.id" class="flex items-center gap-1.5 pt-1">
            <input
              v-model="aliasDraft"
              type="text"
              placeholder="Apelido curto (ex.: Terça 19h, Grupo Teste)"
              class="px-2.5 py-1 rounded-lg bg-bg border border-primary text-xs w-64 focus:outline-none"
            />
            <button
              type="button"
              @click="saveAlias(g)"
              :disabled="savingGroupId === g.id"
              class="p-1 rounded-md bg-primary text-white cursor-pointer"
            >
              <Check class="w-3.5 h-3.5" />
            </button>
            <button
              type="button"
              @click="editingAliasGroupId = null"
              class="p-1 rounded-md border border-border text-text-muted cursor-pointer"
            >
              <X class="w-3.5 h-3.5" />
            </button>
          </div>
          <div v-else class="flex items-center gap-2 text-xs text-text-muted">
            <span>
              Apelido no chat:
              <strong class="text-text">{{ g.alias || '(usa o nome original)' }}</strong>
            </span>
            <button
              type="button"
              @click="startEditAlias(g)"
              class="p-1 rounded hover:text-primary cursor-pointer"
              title="Definir apelido curto para chamar no chat do agente"
            >
              <Edit2 class="w-3 h-3" />
            </button>
          </div>
        </div>

        <div class="flex items-center gap-2 flex-wrap">
          <button
            v-if="g.is_allowed"
            type="button"
            @click="handleTestGroup(g, false)"
            :disabled="testingGroupId === g.id"
            class="px-3 py-1.5 rounded-xl border border-border bg-surface hover:bg-surface-hover text-xs font-bold flex items-center gap-1.5 cursor-pointer disabled:opacity-40"
            title="Enviar mensagem de texto de teste neste grupo"
          >
            <Send class="w-3 h-3 text-emerald-500" />
            <span>Testar Texto</span>
          </button>

          <button
            v-if="g.is_allowed"
            type="button"
            @click="handleTestGroup(g, true)"
            :disabled="testingGroupId === g.id"
            class="px-3 py-1.5 rounded-xl border border-primary/30 bg-primary/10 hover:bg-primary/20 text-primary text-xs font-bold flex items-center gap-1.5 cursor-pointer disabled:opacity-40"
            title="Enviar teste com card visual de atividade (estilo print verde)"
          >
            <ImageIcon class="w-3 h-3" />
            <span>Testar c/ Print</span>
          </button>

          <button
            type="button"
            @click="handleToggleGroupAllowed(g)"
            :disabled="savingGroupId === g.id"
            class="px-3.5 py-1.5 rounded-xl text-xs font-bold transition-all cursor-pointer flex items-center gap-1.5"
            :class="
              g.is_allowed
                ? 'bg-emerald-500 text-white hover:bg-emerald-600'
                : 'bg-bg-secondary border border-border text-text-muted hover:text-text'
            "
          >
            <CheckCircle class="w-3.5 h-3.5" />
            <span>{{ g.is_allowed ? 'Autorizado' : 'Autorizar Grupo' }}</span>
          </button>
        </div>
      </div>
    </div>
  </div>

  <!-- ========================================================= -->
  <!-- MODE 2: TEMPLATES + MONTHLY SCHEDULES                     -->
  <!-- ========================================================= -->
  <div v-else class="space-y-8">
    <!-- 2A. MESSAGE FORMATS / TEMPLATES -->
    <div class="bg-surface border border-border rounded-3xl overflow-hidden shadow-xs">
      <div class="p-6 border-b border-border bg-bg-secondary/30 flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div class="flex items-center gap-3">
          <div class="w-10 h-10 rounded-2xl bg-primary/10 text-primary flex items-center justify-center">
            <FileText class="w-5 h-5" />
          </div>
          <div>
            <h2 class="font-bold text-sm uppercase tracking-wider text-text">
              Formatos de Mensagem por Tipo de Notificação
            </h2>
            <HelpDrawer title="Formatos de Mensagem por Tipo de Notificação">
              <p>Configure o jeito exato como você escreve avisos de atividades, mensalidades, aulas ou incentivos — o agente segue seus formatos automaticamente.</p>
            </HelpDrawer>
          </div>
        </div>

        <button
          type="button"
          @click="openNewTemplate"
          class="px-4 py-2.5 rounded-xl bg-primary text-white text-xs font-bold hover:bg-primary-hover flex items-center gap-1.5 cursor-pointer"
        >
          <Plus class="w-4 h-4" />
          <span>Novo Formato</span>
        </button>
      </div>

      <!-- Template Editor Form -->
      <div v-if="showTemplateForm" class="p-6 border-b border-border bg-bg-secondary/20 space-y-4">
        <div class="grid grid-cols-1 md:grid-cols-2 gap-4">
          <div class="space-y-1">
            <label class="text-xs font-bold text-text">Nome do Formato</label>
            <input
              v-model="tplForm.title"
              type="text"
              placeholder="Ex.: Divulgação de Jogo WordWall"
              class="w-full px-3 py-2 rounded-xl bg-surface border border-border text-xs text-text focus:outline-none focus:border-primary"
            />
          </div>
          <div class="space-y-1">
            <label class="text-xs font-bold text-text">Categoria</label>
            <select
              v-model="tplForm.category"
              class="w-full px-3 py-2 rounded-xl bg-surface border border-border text-xs text-text focus:outline-none focus:border-primary"
            >
              <option value="activity">Atividade / Jogo / Flashcard</option>
              <option value="payment">Mensalidade / Financeiro</option>
              <option value="class_notice">Aviso de Aula / Feriado</option>
              <option value="incentive">Incentivo / Retomada</option>
              <option value="custom">Personalizado</option>
            </select>
          </div>
        </div>

        <div class="space-y-1.5">
          <div class="flex items-center justify-between flex-wrap gap-2">
            <label class="text-xs font-bold text-text">Texto da Mensagem</label>
            <div class="flex items-center gap-1 flex-wrap">
              <span class="text-[11px] text-text-muted mr-1">Variáveis:</span>
              <button
                v-for="ph in TEMPLATE_PLACEHOLDERS"
                :key="ph"
                type="button"
                @click="insertPlaceholder(ph)"
                class="px-2 py-0.5 rounded-md bg-primary/10 text-primary text-[11px] font-mono hover:bg-primary/20 cursor-pointer"
              >
                {{ ph }}
              </button>
            </div>
          </div>
          <textarea
            v-model="tplForm.body_template"
            rows="4"
            placeholder="Escreva no seu tom natural do WhatsApp..."
            class="w-full px-3 py-2 rounded-xl bg-surface border border-border text-xs text-text focus:outline-none focus:border-primary"
          />
        </div>

        <label class="flex items-center gap-2 text-xs text-text cursor-pointer">
          <input v-model="tplForm.attach_activity_card" type="checkbox" class="rounded accent-primary" />
          <span>Anexar automaticamente card visual de destaque da atividade (estilo print com contorno verde)</span>
        </label>

        <div class="flex items-center justify-end gap-2">
          <button
            type="button"
            @click="showTemplateForm = false"
            class="px-4 py-2 rounded-xl border border-border text-xs font-bold text-text-muted hover:text-text cursor-pointer"
          >
            Cancelar
          </button>
          <button
            type="button"
            @click="saveTemplate"
            :disabled="savingTemplate"
            class="px-4 py-2 rounded-xl bg-primary text-white text-xs font-bold hover:bg-primary-hover flex items-center gap-1.5 cursor-pointer disabled:opacity-50"
          >
            <Loader2 v-if="savingTemplate" class="w-3.5 h-3.5 animate-spin" />
            <span>Salvar Formato</span>
          </button>
        </div>
      </div>

      <!-- Templates List -->
      <div class="grid grid-cols-1 md:grid-cols-2 gap-4 p-6">
        <div
          v-for="t in templates"
          :key="t.id"
          class="p-4 rounded-2xl border border-border bg-bg-secondary/20 flex flex-col justify-between gap-3"
        >
          <div class="space-y-2">
            <div class="flex items-center justify-between gap-2">
              <div class="flex items-center gap-2 flex-wrap">
                <span class="font-bold text-xs text-text">{{ t.title }}</span>
                <span class="px-2 py-0.5 rounded-full text-[10px] font-mono bg-primary/10 text-primary">
                  {{ t.slug }}
                </span>
                <span
                  v-if="t.attach_activity_card"
                  class="px-2 py-0.5 rounded-full text-[10px] font-bold bg-emerald-500/10 text-emerald-500 flex items-center gap-1"
                >
                  <Sparkles class="w-2.5 h-2.5" /> Card Visual
                </span>
              </div>
              <div class="flex items-center gap-1">
                <button
                  type="button"
                  @click="editTemplate(t)"
                  class="p-1.5 rounded-lg hover:bg-surface text-text-muted hover:text-primary cursor-pointer"
                  title="Editar formato"
                >
                  <Edit2 class="w-3.5 h-3.5" />
                </button>
                <button
                  type="button"
                  @click="removeTemplate(t.id)"
                  class="p-1.5 rounded-lg hover:bg-surface text-text-muted hover:text-danger cursor-pointer"
                  title="Excluir formato"
                >
                  <Trash2 class="w-3.5 h-3.5" />
                </button>
              </div>
            </div>
            <pre class="whitespace-pre-wrap font-sans text-xs text-text-muted bg-surface p-3 rounded-xl border border-border/60 leading-relaxed">{{ t.body_template }}</pre>
          </div>
        </div>
      </div>
    </div>

    <!-- 2B. SCHEDULES (MONTHLY OR ONE-TIME) -->
    <div class="bg-surface border border-border rounded-3xl overflow-hidden shadow-xs">
      <div class="p-6 border-b border-border bg-bg-secondary/30 flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div class="flex items-center gap-3">
          <div class="w-10 h-10 rounded-2xl bg-primary/10 text-primary flex items-center justify-center">
            <CalendarClock class="w-5 h-5" />
          </div>
          <div>
            <h2 class="font-bold text-sm uppercase tracking-wider text-text">
              Agendamentos Automáticos
            </h2>
            <HelpDrawer title="Agendamentos Automáticos">
              <p>Agende envios recorrentes (todo mês) ou disparos únicos para uma data e horário específicos (horário de Brasília).</p>
            </HelpDrawer>
          </div>
        </div>

        <button
          type="button"
          @click="openNewSchedule"
          class="px-4 py-2.5 rounded-xl bg-[var(--primary)] text-white text-xs font-bold hover:bg-[var(--primary-hover)] transition-transform duration-200 hover:scale-105 flex items-center gap-1.5 cursor-pointer"
        >
          <Plus class="w-4 h-4" />
          <span>Novo Agendamento</span>
        </button>
      </div>

      <!-- Schedule Form -->
      <div v-if="showScheduleForm" class="p-6 border-b border-border bg-bg-secondary/20 space-y-4">
        <!-- Recurrence Switch -->
        <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
          <label class="text-xs font-bold text-text">Frequência do envio</label>
          <div class="inline-flex rounded-xl border border-border bg-surface p-1 gap-1">
            <button
              type="button"
              @click="setScheduleRecurrence('monthly')"
              class="px-3.5 py-1.5 rounded-lg text-xs font-bold transition-all cursor-pointer"
              :class="
                schedForm.recurrence_type === 'monthly'
                  ? 'bg-[var(--primary)] text-white shadow-xs'
                  : 'text-text-muted hover:text-text'
              "
            >
              Recorrente (mensal)
            </button>
            <button
              type="button"
              @click="setScheduleRecurrence('once')"
              class="px-3.5 py-1.5 rounded-lg text-xs font-bold transition-all cursor-pointer"
              :class="
                schedForm.recurrence_type === 'once'
                  ? 'bg-[var(--primary)] text-white shadow-xs'
                  : 'text-text-muted hover:text-text'
              "
            >
              Apenas uma vez
            </button>
          </div>
        </div>

        <div class="grid grid-cols-1 md:grid-cols-3 gap-4">
          <div class="space-y-1">
            <label class="text-xs font-bold text-text">Nome do Agendamento</label>
            <input
              v-model="schedForm.name"
              type="text"
              placeholder="Ex.: Aviso de Mensalidade"
              class="w-full px-3 py-2 rounded-xl bg-surface border border-border text-xs text-text focus:outline-none focus:border-primary"
            />
          </div>
          <div v-if="schedForm.recurrence_type === 'monthly'" class="space-y-1">
            <label class="text-xs font-bold text-text">Dia do Mês (1 a 31)</label>
            <select
              v-model.number="schedForm.day_of_month"
              class="w-full px-3 py-2 rounded-xl bg-surface border border-border text-xs text-text focus:outline-none focus:border-primary cursor-pointer"
            >
              <option v-for="day in 31" :key="day" :value="day">
                Dia {{ day }}
              </option>
            </select>
            <p v-if="schedForm.day_of_month >= 29" class="text-[11px] text-text-muted leading-snug pt-0.5">
              Meses com 30 dias ajustam para dia 30; fevereiro ajusta para dia 28 (ou 29 em ano bissexto).
            </p>
          </div>
          <div v-else class="space-y-1">
            <label class="text-xs font-bold text-text">Data do Envio</label>
            <input
              v-model="schedForm.scheduled_date"
              type="date"
              class="w-full px-3 py-2 rounded-xl bg-surface border border-border text-xs text-text focus:outline-none focus:border-primary cursor-pointer"
            />
          </div>
          <div class="space-y-1">
            <label class="text-xs font-bold text-text">Horário (Brasília)</label>
            <input
              v-model="schedForm.send_time"
              type="time"
              class="w-full px-3 py-2 rounded-xl bg-surface border border-border text-xs text-text focus:outline-none focus:border-primary cursor-pointer"
            />
          </div>
        </div>

        <div class="grid grid-cols-1 md:grid-cols-2 gap-4">
          <div class="space-y-1">
            <label class="text-xs font-bold text-text">Enviar para</label>
            <select
              v-model="schedForm.target_type"
              class="w-full px-3 py-2 rounded-xl bg-surface border border-border text-xs text-text focus:outline-none focus:border-primary"
            >
              <option value="group">Grupo autorizado do WhatsApp</option>
              <option value="student">Aluno específico</option>
              <option value="all_active_students">
                {{ scope?.is_programmer_sandbox ? 'Todos os alunos ativos (Sandbox: apenas caio.sampaio)' : 'Todos os alunos ativos (com número e notificações ativas)' }}
              </option>
            </select>
          </div>

          <div v-if="schedForm.target_type === 'group'" class="space-y-1">
            <label class="text-xs font-bold text-text">Grupo Autorizado</label>
            <select
              v-model="schedForm.target_group_jid"
              class="w-full px-3 py-2 rounded-xl bg-surface border border-border text-xs text-text focus:outline-none focus:border-primary"
            >
              <option value="" disabled>Selecione um grupo autorizado...</option>
              <option v-for="g in allowedGroups" :key="g.group_jid" :value="g.group_jid">
                {{ g.alias || g.group_name }}
              </option>
            </select>
          </div>

          <div v-else-if="schedForm.target_type === 'student'" class="space-y-1">
            <label class="text-xs font-bold text-text">Aluno Destinatário</label>
            <select
              v-model="schedForm.target_student_username"
              class="w-full px-3 py-2 rounded-xl bg-surface border border-border text-xs text-text focus:outline-none focus:border-primary"
            >
              <option value="" disabled>Selecione o aluno...</option>
              <option
                v-for="st in students"
                :key="st.username"
                :value="st.username"
                :disabled="Boolean(scope?.is_programmer_sandbox && st.username !== 'caio.sampaio')"
              >
                {{ st.name || st.username }} (@{{ st.username }})
              </option>
            </select>
          </div>
        </div>

        <div class="grid grid-cols-1 md:grid-cols-2 gap-4">
          <div class="space-y-1">
            <label class="text-xs font-bold text-text">Usar Formato Salvo (opcional)</label>
            <select
              v-model="schedForm.template_id"
              class="w-full px-3 py-2 rounded-xl bg-surface border border-border text-xs text-text focus:outline-none focus:border-primary"
            >
              <option value="">(Usar mensagem personalizada abaixo)</option>
              <option v-for="t in templates" :key="t.id" :value="t.id">{{ t.title }}</option>
            </select>
          </div>
          <div class="flex items-end pb-1.5">
            <label class="flex items-center gap-2 text-xs text-text cursor-pointer font-semibold">
              <input v-model="schedForm.move_weekend_to_next_business_day" type="checkbox" class="rounded accent-primary" />
              <span>Se cair no sábado ou domingo, enviar no próximo dia útil (segunda-feira)</span>
            </label>
          </div>
        </div>

        <div class="space-y-1">
          <label class="text-xs font-bold text-text">Mensagem Personalizada (sobrescreve o formato se preenchida)</label>
          <textarea
            v-model="schedForm.custom_message"
            rows="3"
            placeholder="Deixe vazio para usar o formato selecionado acima..."
            class="w-full px-3 py-2 rounded-xl bg-surface border border-border text-xs text-text focus:outline-none focus:border-primary"
          />
        </div>

        <div class="flex items-center justify-end gap-2">
          <button
            type="button"
            @click="showScheduleForm = false"
            class="px-4 py-2 rounded-xl border border-border text-xs font-bold text-text-muted hover:text-text cursor-pointer"
          >
            Cancelar
          </button>
          <button
            type="button"
            @click="saveSchedule"
            :disabled="savingSchedule"
            class="px-4 py-2 rounded-xl bg-[var(--primary)] text-white text-xs font-bold hover:bg-[var(--primary-hover)] transition-transform duration-200 hover:scale-105 flex items-center gap-1.5 cursor-pointer disabled:opacity-50"
          >
            <Loader2 v-if="savingSchedule" class="w-3.5 h-3.5 animate-spin" />
            <span>Salvar Agendamento</span>
          </button>
        </div>
      </div>

      <!-- Schedules List -->
      <div v-if="schedules.length === 0" class="p-10 text-center text-xs text-text-muted">
        Nenhum agendamento configurado ainda. Clique em <strong>Novo Agendamento</strong> para criar.
      </div>
      <div v-else class="divide-y divide-border">
        <div
          v-for="s in schedules"
          :key="s.id"
          class="p-5 flex flex-col md:flex-row md:items-center justify-between gap-4 hover:bg-bg-secondary/20"
        >
          <div class="space-y-1">
            <div class="flex items-center gap-2 flex-wrap">
              <span class="font-bold text-sm text-text">{{ s.name }}</span>
              <span
                class="px-2 py-0.5 rounded-full text-[10px] font-bold"
                :class="s.is_active ? 'bg-primary/12 text-primary' : 'bg-bg-secondary text-text-muted'"
              >
                {{ s.is_active ? 'Ativo' : 'Pausado' }}
              </span>
              <span class="px-2 py-0.5 rounded-full text-[10px] font-bold bg-bg-secondary border border-border text-text">
                {{
                  s.recurrence_type === 'once'
                    ? `Envio único · ${formatBrDate(s.scheduled_date || s.next_run?.date_iso)} às ${s.send_time}`
                    : `Mensal · todo dia ${s.day_of_month} às ${s.send_time}`
                }}
              </span>
              <span
                v-if="s.move_weekend_to_next_business_day"
                class="px-2 py-0.5 rounded-full text-[10px] font-semibold bg-amber-500/10 text-amber-500"
              >
                Fim de semana → Próximo dia útil
              </span>
            </div>

            <div class="text-xs text-text-muted flex items-center gap-3 flex-wrap">
              <span>
                Destino:
                <strong class="text-text">
                  {{
                    s.target_type === 'group'
                      ? `Grupo: ${s.target_group_name || s.target_group_jid}`
                      : s.target_type === 'student'
                        ? `Aluno: @${s.target_student_username}`
                        : 'Todos os alunos ativos'
                  }}
                </strong>
              </span>
              <span v-if="s.next_run?.label">
                Próximo envio: <strong class="text-emerald-500">{{ s.next_run.label }}</strong>
              </span>
              <span v-if="s.last_run_status" class="text-[11px] text-text-subtle">
                Último: {{ s.last_run_status }}
              </span>
            </div>
          </div>

          <div class="flex items-center gap-2 flex-wrap">
            <button
              type="button"
              @click="runScheduleNow(s)"
              :disabled="runningScheduleId === s.id"
              class="px-3 py-1.5 rounded-xl border border-emerald-500/30 bg-emerald-500/10 text-emerald-500 hover:bg-emerald-500/20 text-xs font-bold flex items-center gap-1 cursor-pointer disabled:opacity-40"
              title="Disparar agora para testar"
            >
              <Play class="w-3 h-3" />
              <span>{{ runningScheduleId === s.id ? 'Enviando...' : 'Testar Agora' }}</span>
            </button>
            <button
              type="button"
              @click="toggleScheduleActive(s)"
              class="px-3 py-1.5 rounded-xl border border-border text-xs font-bold text-text-muted hover:text-text cursor-pointer"
            >
              {{ s.is_active ? 'Pausar' : 'Ativar' }}
            </button>
            <button
              type="button"
              @click="editSchedule(s)"
              class="p-1.5 rounded-lg hover:bg-surface text-text-muted hover:text-primary cursor-pointer"
              title="Editar"
            >
              <Edit2 class="w-3.5 h-3.5" />
            </button>
            <button
              type="button"
              @click="removeSchedule(s.id)"
              class="p-1.5 rounded-lg hover:bg-surface text-text-muted hover:text-danger cursor-pointer"
              title="Excluir"
            >
              <Trash2 class="w-3.5 h-3.5" />
            </button>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>
