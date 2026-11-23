<script setup lang="ts">
import { ref, computed, onMounted, onUnmounted } from 'vue';
import {
  Brain,
  RefreshCw,
  Plus,
  Search,
  Trash2,
  PenLine,
  Upload,
  FileText,
  ExternalLink,
  RotateCw,
  Sparkles,
  CheckCircle2,
  PauseCircle,
  X,
  Database,
  Layers,
  HardDrive,
  BookOpen,
  FileCode2,
  AlertTriangle,
  FolderOpen,
  ShieldAlert,
  CloudDownload,
  ChevronDown,
  ChevronUp,
} from 'lucide-vue-next';
import { apiGet, apiPost, apiPut, apiDelete, apiUpload } from '@/api/client';
import { ENDPOINTS } from '@/api/endpoints';
import { useToast } from '@/composables/useToast';
import { useBodyScrollLock } from '@/composables/useBodyScrollLock';
import { peekActivityCache, setActivityCache, TTL_1_DAY_MS } from '@/utils/activityCache';

export type RagSource = 'ALL' | 'CEFR' | 'GOOGLE_DRIVE' | 'NOTION' | 'LOCAL_UPLOAD';

interface RagMaterialItem {
  id: string;
  title: string;
  source: Exclude<RagSource, 'ALL'>;
  source_label?: string;
  source_identifier?: string;
  file_url?: string;
  file_size: number;
  chunk_count: number;
  is_active: boolean;
  cefr_level?: string;
  doc_type?: string;
  notes?: string;
  has_text_content?: boolean;
  text_content?: string;
  metadata_info?: Record<string, any>;
  created_at?: string | null;
  updated_at?: string | null;
}

interface RagStats {
  total: number;
  active: number;
  inactive: number;
  total_chunks: number;
  vector_store_chunks: number;
  by_source: Record<string, number>;
}

interface RagListResponse {
  materials: RagMaterialItem[];
  total: number;
  stats: RagStats;
}

interface RagQueryResultItem {
  title: string;
  source: string;
  doc_type: string;
  page?: number | null;
  score: number;
  citation: string;
  excerpt: string;
}

interface DriveSubfolderItem {
  id: string;
  name: string;
  type: 'folder' | 'file';
  url: string;
  is_forbidden: boolean;
  is_media_only: boolean;
  recommended: boolean;
}

interface DriveJobState {
  status: string;
  running: boolean;
  phase?: string;
  total_discovered?: number;
  processed?: number;
  indexed_files?: number;
  skipped_files?: number;
  failed_files?: number;
  total_chunks_added?: number;
  current_file?: string;
  errors?: string[];
  finished_at?: string | null;
}

const CACHE_KEY = 'dashboard:rag_materials';
const CEFR_LEVELS = ['', 'A1', 'A2', 'B1', 'B2', 'C1', 'C2'];

const SOURCE_OPTIONS: Array<{ value: Exclude<RagSource, 'ALL'>; label: string }> = [
  { value: 'LOCAL_UPLOAD', label: 'Local Upload' },
  { value: 'CEFR', label: 'CEFR Curriculum' },
  { value: 'GOOGLE_DRIVE', label: 'Google Drive' },
  { value: 'NOTION', label: 'Notion Workspace' },
];

const FILTER_TABS: Array<{ id: RagSource; label: string }> = [
  { id: 'ALL', label: 'All Sources' },
  { id: 'CEFR', label: 'CEFR' },
  { id: 'GOOGLE_DRIVE', label: 'Google Drive' },
  { id: 'NOTION', label: 'Notion' },
  { id: 'LOCAL_UPLOAD', label: 'Local Upload' },
];

const toast = useToast();

const materials = ref<RagMaterialItem[]>([]);
const stats = ref<RagStats>({
  total: 0,
  active: 0,
  inactive: 0,
  total_chunks: 0,
  vector_store_chunks: 0,
  by_source: { CEFR: 0, GOOGLE_DRIVE: 0, NOTION: 0, LOCAL_UPLOAD: 0 },
});
const isLoading = ref(true);
const isSyncing = ref(false);
const filterSource = ref<RagSource>('ALL');
const searchQuery = ref('');
const togglingIds = ref<Record<string, boolean>>({});
const reindexingIds = ref<Record<string, boolean>>({});

// Add Material Modal
const isAddModalOpen = ref(false);
const addMode = ref<'file' | 'text'>('file');
const isSubmittingAdd = ref(false);
const isDragOver = ref(false);
const addFile = ref<File | null>(null);
const addForm = ref({
  title: '',
  source: 'LOCAL_UPLOAD' as Exclude<RagSource, 'ALL'>,
  cefr_level: '',
  file_url: '',
  notes: '',
  text_content: '',
});

// Edit Material Modal
const isEditModalOpen = ref(false);
const isSubmittingEdit = ref(false);
const editingMaterial = ref<RagMaterialItem | null>(null);
const editForm = ref({
  title: '',
  source: 'LOCAL_UPLOAD' as Exclude<RagSource, 'ALL'>,
  cefr_level: '',
  file_url: '',
  notes: '',
  text_content: '',
  is_active: true,
  reindex: false,
});

// Delete Confirmation Modal
const deletingMaterial = ref<RagMaterialItem | null>(null);
const isSubmittingDelete = ref(false);

// Test RAG Query Panel
const showTestQuery = ref(false);
const testQueryInput = ref('');
const isTestingQuery = ref(false);
const testQueryResults = ref<RagQueryResultItem[]>([]);
const testQueryExecuted = ref(false);
const testQueryTotalIndexed = ref(0);

// Google Drive (20 GB Streaming) Connector Panel
const showDrivePanel = ref(true);
const driveFolderUrl = ref(
  'https://drive.google.com/drive/folders/11V1PBdnTc51UC2giYb8kUwKuzgpodlMY?usp=sharing',
);
const driveSubfolders = ref<DriveSubfolderItem[]>([]);
const selectedDriveFolderIds = ref<string[]>([]);
const isLoadingDriveFolders = ref(false);
const isStartingDriveSync = ref(false);
const driveMaxFiles = ref(80);
const driveForceReindex = ref(false);
const driveJob = ref<DriveJobState>({ status: 'idle', running: false });
const driveLastSyncedAt = ref<string | null>(null);
let drivePollTimer: ReturnType<typeof setInterval> | null = null;

const driveProgressPct = computed(() => {
  const total = Number(driveJob.value?.total_discovered || 0);
  const done = Number(driveJob.value?.processed || 0);
  if (total <= 0) return driveJob.value?.running ? 8 : 0;
  return Math.min(100, Math.round((done / total) * 100));
});

const anyModalOpen = computed(
  () => isAddModalOpen.value || isEditModalOpen.value || Boolean(deletingMaterial.value),
);
useBodyScrollLock(anyModalOpen);

const filteredMaterials = computed(() => {
  let list = materials.value;
  if (filterSource.value !== 'ALL') {
    list = list.filter((m) => m.source === filterSource.value);
  }
  const q = searchQuery.value.trim().toLowerCase();
  if (q) {
    list = list.filter(
      (m) =>
        (m.title || '').toLowerCase().includes(q) ||
        (m.source_identifier || '').toLowerCase().includes(q) ||
        (m.cefr_level || '').toLowerCase().includes(q) ||
        (m.notes || '').toLowerCase().includes(q),
    );
  }
  return list;
});

function formatBytes(bytes?: number): string {
  if (!bytes || bytes <= 0) return '—';
  const k = 1024;
  const units = ['B', 'KB', 'MB', 'GB'];
  const idx = Math.min(Math.floor(Math.log(bytes) / Math.log(k)), units.length - 1);
  return `${parseFloat((bytes / Math.pow(k, idx)).toFixed(1))} ${units[idx]}`;
}

function sourceBadgeClass(source: string): string {
  switch (source) {
    case 'GOOGLE_DRIVE':
      return 'bg-emerald-500/10 text-emerald-600 dark:text-emerald-400 border-emerald-500/20';
    case 'NOTION':
      return 'bg-purple-500/10 text-purple-600 dark:text-purple-400 border-purple-500/20';
    case 'CEFR':
      return 'bg-blue-500/10 text-blue-600 dark:text-blue-400 border-blue-500/20';
    default:
      return 'bg-amber-500/10 text-amber-600 dark:text-amber-400 border-amber-500/20';
  }
}

function sourceLabel(source: string): string {
  switch (source) {
    case 'GOOGLE_DRIVE':
      return 'Google Drive';
    case 'NOTION':
      return 'Notion';
    case 'CEFR':
      return 'CEFR';
    default:
      return 'Local Upload';
  }
}

function countForFilter(id: RagSource): number {
  if (id === 'ALL') return stats.value.total || materials.value.length;
  return stats.value.by_source?.[id] ?? materials.value.filter((m) => m.source === id).length;
}

async function fetchMaterials(silent = false) {
  if (!silent) {
    const cached = peekActivityCache<RagListResponse>(CACHE_KEY);
    if (cached && Array.isArray(cached.materials)) {
      materials.value = cached.materials;
      if (cached.stats) stats.value = cached.stats;
      isLoading.value = false;
    } else {
      isLoading.value = true;
    }
  }

  try {
    const res = await apiGet<RagListResponse>(ENDPOINTS.DASHBOARD_RAG_MATERIALS);
    if (res && Array.isArray(res.materials)) {
      materials.value = res.materials;
      if (res.stats) stats.value = res.stats;
      setActivityCache(CACHE_KEY, res, TTL_1_DAY_MS);
    }
  } catch (err: any) {
    if (!silent) {
      toast.error(err?.message || 'Failed to load RAG materials.');
    }
  } finally {
    isLoading.value = false;
  }
}

async function handleSyncSources() {
  if (isSyncing.value) return;
  isSyncing.value = true;
  try {
    const res = await apiPost<any>(ENDPOINTS.DASHBOARD_RAG_MATERIALS_SYNC, {
      include_notion: true,
      include_drive: true,
    });
    const imported = Number(res?.imported_count || 0);
    const updated = Number(res?.updated_count || 0);
    const totalChunks = Number(res?.stats?.vector_store_chunks || 0);
    toast.success(
      `Sync completed: ${imported} imported, ${updated} updated (${totalChunks} chunks in RAG).`,
    );
    await fetchMaterials(true);
  } catch (err: any) {
    toast.error(err?.message || 'Could not sync external RAG sources.');
  } finally {
    isSyncing.value = false;
  }
}

function openAddModal() {
  addMode.value = 'file';
  addFile.value = null;
  addForm.value = {
    title: '',
    source: 'LOCAL_UPLOAD',
    cefr_level: '',
    file_url: '',
    notes: '',
    text_content: '',
  };
  isAddModalOpen.value = true;
}

function handleFileInputChange(e: Event) {
  const input = e.target as HTMLInputElement;
  const f = input.files?.[0] || null;
  if (f) {
    addFile.value = f;
    if (!addForm.value.title.trim()) {
      addForm.value.title = f.name.replace(/\.[^.]+$/, '');
    }
  }
}

function handleDropFile(e: DragEvent) {
  isDragOver.value = false;
  const f = e.dataTransfer?.files?.[0] || null;
  if (f) {
    addFile.value = f;
    if (!addForm.value.title.trim()) {
      addForm.value.title = f.name.replace(/\.[^.]+$/, '');
    }
  }
}

async function handleSubmitAdd() {
  if (isSubmittingAdd.value) return;
  if (addMode.value === 'file' && !addFile.value) {
    toast.error('Please select a file (.pdf, .txt, .md, .pptx, or .docx).');
    return;
  }
  if (addMode.value === 'text' && !addForm.value.text_content.trim()) {
    toast.error('Please paste or write the knowledge content to index.');
    return;
  }
  if (!addForm.value.title.trim()) {
    toast.error('Please enter a title for this RAG material.');
    return;
  }

  isSubmittingAdd.value = true;
  try {
    const fd = new FormData();
    fd.append('title', addForm.value.title.trim());
    fd.append('source', addForm.value.source);
    if (addForm.value.cefr_level) fd.append('cefr_level', addForm.value.cefr_level);
    if (addForm.value.notes.trim()) fd.append('notes', addForm.value.notes.trim());
    if (addForm.value.file_url.trim()) fd.append('file_url', addForm.value.file_url.trim());

    if (addMode.value === 'file' && addFile.value) {
      fd.append('file', addFile.value);
    } else {
      fd.append('text_content', addForm.value.text_content.trim());
    }

    const res = await apiUpload<{ success: boolean; material: RagMaterialItem }>(
      ENDPOINTS.DASHBOARD_RAG_MATERIALS,
      fd,
      { timeoutMs: 120000 },
    );
    const chunks = res?.material?.chunk_count ?? 0;
    toast.success(`Material indexed successfully (${chunks} chunk${chunks === 1 ? '' : 's'}).`);
    isAddModalOpen.value = false;
    await fetchMaterials(true);
  } catch (err: any) {
    toast.error(err?.message || 'Failed to add and index material.');
  } finally {
    isSubmittingAdd.value = false;
  }
}

function openEditModal(item: RagMaterialItem) {
  editingMaterial.value = item;
  editForm.value = {
    title: item.title,
    source: item.source,
    cefr_level: item.cefr_level || '',
    file_url: item.file_url || '',
    notes: item.notes || '',
    text_content: item.text_content || '',
    is_active: item.is_active,
    reindex: false,
  };
  isEditModalOpen.value = true;
}

async function handleSubmitEdit() {
  if (!editingMaterial.value || isSubmittingEdit.value) return;
  if (!editForm.value.title.trim()) {
    toast.error('Title cannot be empty.');
    return;
  }

  isSubmittingEdit.value = true;
  try {
    const payload: Record<string, any> = {
      title: editForm.value.title.trim(),
      source: editForm.value.source,
      cefr_level: editForm.value.cefr_level,
      file_url: editForm.value.file_url.trim(),
      notes: editForm.value.notes.trim(),
      is_active: editForm.value.is_active,
      reindex: editForm.value.reindex,
    };
    if (editingMaterial.value.has_text_content || editForm.value.text_content.trim()) {
      payload.text_content = editForm.value.text_content;
    }

    await apiPut(ENDPOINTS.DASHBOARD_RAG_MATERIAL_DETAIL(editingMaterial.value.id), payload);
    toast.success('RAG material updated.');
    isEditModalOpen.value = false;
    editingMaterial.value = null;
    await fetchMaterials(true);
  } catch (err: any) {
    toast.error(err?.message || 'Could not update material.');
  } finally {
    isSubmittingEdit.value = false;
  }
}

async function handleToggleActive(item: RagMaterialItem) {
  if (togglingIds.value[item.id]) return;
  togglingIds.value = { ...togglingIds.value, [item.id]: true };
  try {
    const nextState = !item.is_active;
    await apiPut(ENDPOINTS.DASHBOARD_RAG_MATERIAL_DETAIL(item.id), { is_active: nextState });
    toast.success(
      nextState
        ? `"${item.title}" enabled and re-indexed in RAG.`
        : `"${item.title}" paused and removed from active RAG search.`,
    );
    await fetchMaterials(true);
  } catch (err: any) {
    toast.error(err?.message || 'Could not update material status.');
  } finally {
    const copy = { ...togglingIds.value };
    delete copy[item.id];
    togglingIds.value = copy;
  }
}

async function handleReindex(item: RagMaterialItem) {
  if (reindexingIds.value[item.id]) return;
  reindexingIds.value = { ...reindexingIds.value, [item.id]: true };
  try {
    const res = await apiPost<{ success: boolean; material: RagMaterialItem }>(
      ENDPOINTS.DASHBOARD_RAG_MATERIAL_REINDEX(item.id),
      {},
    );
    toast.success(
      `Re-indexed "${item.title}" (${res?.material?.chunk_count ?? 0} chunks).`,
    );
    await fetchMaterials(true);
  } catch (err: any) {
    toast.error(err?.message || 'Failed to re-index material.');
  } finally {
    const copy = { ...reindexingIds.value };
    delete copy[item.id];
    reindexingIds.value = copy;
  }
}

async function handleConfirmDelete() {
  if (!deletingMaterial.value || isSubmittingDelete.value) return;
  isSubmittingDelete.value = true;
  try {
    const target = deletingMaterial.value;
    await apiDelete(ENDPOINTS.DASHBOARD_RAG_MATERIAL_DETAIL(target.id));
    toast.success(`"${target.title}" removed from RAG and vector index.`);
    deletingMaterial.value = null;
    await fetchMaterials(true);
  } catch (err: any) {
    toast.error(err?.message || 'Could not remove material.');
  } finally {
    isSubmittingDelete.value = false;
  }
}

async function handleRunTestQuery() {
  const q = testQueryInput.value.trim();
  if (!q || isTestingQuery.value) return;
  isTestingQuery.value = true;
  try {
    const res = await apiPost<{
      query: string;
      results: RagQueryResultItem[];
      total_indexed_chunks: number;
    }>(ENDPOINTS.DASHBOARD_RAG_MATERIALS_TEST_QUERY, { query: q, top_k: 5 });
    testQueryResults.value = res?.results || [];
    testQueryTotalIndexed.value = res?.total_indexed_chunks || 0;
    testQueryExecuted.value = true;
  } catch (err: any) {
    toast.error(err?.message || 'Failed to test RAG query.');
  } finally {
    isTestingQuery.value = false;
  }
}

function stopDrivePolling() {
  if (drivePollTimer) {
    clearInterval(drivePollTimer);
    drivePollTimer = null;
  }
}

function startDrivePolling() {
  stopDrivePolling();
  drivePollTimer = setInterval(async () => {
    try {
      const res = await apiGet<{ job: DriveJobState }>(ENDPOINTS.DASHBOARD_RAG_DRIVE_SYNC_STATUS);
      if (res?.job) {
        const wasRunning = driveJob.value.running;
        driveJob.value = res.job;
        if (wasRunning && !res.job.running) {
          stopDrivePolling();
          if (res.job.status === 'completed') {
            toast.success(
              `Google Drive sync finished: ${res.job.indexed_files || 0} indexed, ${res.job.skipped_files || 0} already up-to-date (+${res.job.total_chunks_added || 0} chunks).`,
            );
          } else if (res.job.status === 'error') {
            toast.error(res.job.current_file || 'Google Drive sync encountered an error.');
          }
          await fetchMaterials(true);
        }
      }
    } catch {}
  }, 3000);
}

async function fetchDriveConfig() {
  try {
    const res = await apiGet<any>(ENDPOINTS.DASHBOARD_RAG_DRIVE_CONFIG);
    if (res) {
      if (res.folder_url) driveFolderUrl.value = res.folder_url;
      if (Array.isArray(res.subfolders)) driveSubfolders.value = res.subfolders;
      if (Array.isArray(res.selected_folder_ids)) selectedDriveFolderIds.value = res.selected_folder_ids;
      if (res.last_synced_at) driveLastSyncedAt.value = res.last_synced_at;
      if (res.job) {
        driveJob.value = res.job;
        if (res.job.running) startDrivePolling();
      }
    }
  } catch {}
}

async function handleLoadDriveFolders() {
  if (isLoadingDriveFolders.value) return;
  isLoadingDriveFolders.value = true;
  try {
    const res = await apiPost<any>(ENDPOINTS.DASHBOARD_RAG_DRIVE_FOLDERS, {
      folder_url: driveFolderUrl.value.trim(),
    });
    driveSubfolders.value = res?.subfolders || [];
    selectedDriveFolderIds.value = res?.selected_folder_ids || [];
    if (res?.folder_url) driveFolderUrl.value = res.folder_url;
    toast.success(
      `Loaded ${driveSubfolders.value.length} subfolders (${res?.blocked_count || 0} private blocked, ${res?.media_skipped_count || 0} media unchecked).`,
    );
  } catch (err: any) {
    toast.error(err?.message || 'Could not load Google Drive folder.');
  } finally {
    isLoadingDriveFolders.value = false;
  }
}

function toggleDriveSubfolder(item: DriveSubfolderItem) {
  if (item.is_forbidden) return;
  const set = new Set(selectedDriveFolderIds.value);
  if (set.has(item.id)) set.delete(item.id);
  else set.add(item.id);
  selectedDriveFolderIds.value = Array.from(set);
}

function selectRecommendedDriveFolders() {
  selectedDriveFolderIds.value = driveSubfolders.value
    .filter((f) => f.recommended && !f.is_forbidden)
    .map((f) => f.id);
}

function selectAllSafeDriveFolders() {
  selectedDriveFolderIds.value = driveSubfolders.value
    .filter((f) => !f.is_forbidden)
    .map((f) => f.id);
}

function clearDriveFolderSelection() {
  selectedDriveFolderIds.value = [];
}

async function handleStartDriveSync() {
  if (isStartingDriveSync.value || driveJob.value.running) return;
  if (driveSubfolders.value.length > 0 && selectedDriveFolderIds.value.length === 0) {
    toast.error('Select at least one Drive subfolder to index.');
    return;
  }
  isStartingDriveSync.value = true;
  try {
    const res = await apiPost<any>(ENDPOINTS.DASHBOARD_RAG_DRIVE_SYNC, {
      folder_url: driveFolderUrl.value.trim(),
      selected_folder_ids: selectedDriveFolderIds.value.length > 0 ? selectedDriveFolderIds.value : null,
      max_files: driveMaxFiles.value,
      force_reindex: driveForceReindex.value,
    });
    if (res?.job) {
      driveJob.value = res.job;
    }
    toast.success('Streaming Google Drive indexing started in background (0 GB kept on disk).');
    startDrivePolling();
  } catch (err: any) {
    toast.error(err?.message || 'Could not start Google Drive sync.');
  } finally {
    isStartingDriveSync.value = false;
  }
}

let wsRefreshTimer: ReturnType<typeof setTimeout> | null = null;
function handleDashboardWsUpdate(event: any) {
  const data = event?.detail || event;
  if (data?.section === 'rag_materials') {
    if (data?.drive_job) {
      driveJob.value = data.drive_job;
      if (data.drive_job.running && !drivePollTimer) startDrivePolling();
      if (!data.drive_job.running) stopDrivePolling();
    }
    if (wsRefreshTimer) clearTimeout(wsRefreshTimer);
    wsRefreshTimer = setTimeout(() => {
      fetchMaterials(true);
    }, 350);
  }
}

onMounted(() => {
  fetchMaterials();
  fetchDriveConfig();
  window.addEventListener('dashboard_updated', handleDashboardWsUpdate);
});

onUnmounted(() => {
  if (wsRefreshTimer) clearTimeout(wsRefreshTimer);
  stopDrivePolling();
  window.removeEventListener('dashboard_updated', handleDashboardWsUpdate);
});
</script>

<template>
  <div class="space-y-6">
    <!-- Top Banner & Actions -->
    <div class="bg-surface border border-border rounded-2xl p-5 md:p-6 shadow-xs">
      <div class="flex flex-col lg:flex-row lg:items-center justify-between gap-4">
        <div class="flex items-start gap-3.5">
          <div class="w-11 h-11 rounded-xl bg-primary/15 border border-primary/20 flex items-center justify-center shrink-0 text-primary">
            <Brain class="w-6 h-6" />
          </div>
          <div>
            <h2 class="text-lg font-bold text-text leading-tight">
              RAG & Knowledge Base
            </h2>
            <p class="text-xs text-text-muted mt-0.5 max-w-2xl">
              Manage every knowledge source Tatiana AI retrieves from during student chats: CEFR curriculum guides & decks, Google Drive mirror (privacy-filtered), selected Notion pages, and direct uploads.
            </p>
          </div>
        </div>

        <div class="flex flex-wrap items-center gap-2.5">
          <button
            type="button"
            @click="showTestQuery = !showTestQuery"
            class="inline-flex items-center gap-2 px-3.5 py-2 rounded-xl text-xs font-bold border transition-all cursor-pointer"
            :class="
              showTestQuery
                ? 'bg-primary/15 text-primary border-primary/30'
                : 'bg-bg border-border text-text hover:bg-surface-hover'
            "
          >
            <Sparkles class="w-4 h-4" />
            <span>Test RAG Search</span>
          </button>

          <button
            type="button"
            @click="handleSyncSources"
            :disabled="isSyncing"
            class="inline-flex items-center gap-2 px-3.5 py-2 rounded-xl text-xs font-bold bg-indigo-600 hover:bg-indigo-700 disabled:opacity-60 text-white shadow-xs transition-all cursor-pointer"
          >
            <RefreshCw class="w-4 h-4" :class="isSyncing ? 'animate-spin' : ''" />
            <span>{{ isSyncing ? 'Syncing Sources...' : 'Sync External Sources' }}</span>
          </button>

          <button
            type="button"
            @click="openAddModal"
            class="inline-flex items-center gap-2 px-4 py-2 rounded-xl text-xs font-bold bg-primary hover:bg-primary/90 text-white shadow-glow transition-all cursor-pointer"
          >
            <Plus class="w-4 h-4" />
            <span>Add Material</span>
          </button>
        </div>
      </div>

      <!-- KPI Summary Cards -->
      <div class="grid grid-cols-2 lg:grid-cols-4 gap-3 mt-5 pt-5 border-t border-border">
        <div class="rounded-xl bg-bg-secondary/60 border border-border p-3.5">
          <div class="flex items-center justify-between text-text-muted text-[0.68rem] font-bold uppercase tracking-wider">
            <span>Total Materials</span>
            <Database class="w-3.5 h-3.5 text-primary" />
          </div>
          <div class="text-2xl font-extrabold text-text mt-1">{{ stats.total }}</div>
          <div class="text-[0.7rem] text-text-muted mt-0.5">
            {{ stats.active }} active · {{ stats.inactive }} paused
          </div>
        </div>

        <div class="rounded-xl bg-bg-secondary/60 border border-border p-3.5">
          <div class="flex items-center justify-between text-text-muted text-[0.68rem] font-bold uppercase tracking-wider">
            <span>Vector Index</span>
            <Layers class="w-3.5 h-3.5 text-indigo-500" />
          </div>
          <div class="text-2xl font-extrabold text-text mt-1">{{ stats.vector_store_chunks }}</div>
          <div class="text-[0.7rem] text-text-muted mt-0.5">
            chunks searchable live
          </div>
        </div>

        <div class="rounded-xl bg-bg-secondary/60 border border-border p-3.5">
          <div class="flex items-center justify-between text-text-muted text-[0.68rem] font-bold uppercase tracking-wider">
            <span>CEFR & Guides</span>
            <BookOpen class="w-3.5 h-3.5 text-blue-500" />
          </div>
          <div class="text-2xl font-extrabold text-text mt-1">{{ stats.by_source?.CEFR ?? 0 }}</div>
          <div class="text-[0.7rem] text-text-muted mt-0.5">
            curricular sources
          </div>
        </div>

        <div class="rounded-xl bg-bg-secondary/60 border border-border p-3.5">
          <div class="flex items-center justify-between text-text-muted text-[0.68rem] font-bold uppercase tracking-wider">
            <span>Drive / Notion / Local</span>
            <HardDrive class="w-3.5 h-3.5 text-emerald-500" />
          </div>
          <div class="text-2xl font-extrabold text-text mt-1">
            {{ (stats.by_source?.GOOGLE_DRIVE ?? 0) + (stats.by_source?.NOTION ?? 0) + (stats.by_source?.LOCAL_UPLOAD ?? 0) }}
          </div>
          <div class="text-[0.7rem] text-text-muted mt-0.5">
            {{ stats.by_source?.GOOGLE_DRIVE ?? 0 }} Drive · {{ stats.by_source?.NOTION ?? 0 }} Notion · {{ stats.by_source?.LOCAL_UPLOAD ?? 0 }} Local
          </div>
        </div>
      </div>
    </div>

    <!-- Google Drive Streaming Connector (20 GB Safe + pgvector + PDF Page Citations) -->
    <div class="bg-surface border border-border rounded-2xl overflow-hidden shadow-xs">
      <button
        type="button"
        @click="showDrivePanel = !showDrivePanel"
        class="w-full px-5 py-4 flex items-center justify-between gap-3 hover:bg-bg-secondary/30 transition-colors cursor-pointer"
      >
        <div class="flex items-center gap-3 text-left">
          <div class="w-9 h-9 rounded-xl bg-emerald-500/15 border border-emerald-500/25 text-emerald-600 dark:text-emerald-400 flex items-center justify-center shrink-0">
            <CloudDownload class="w-5 h-5" />
          </div>
          <div>
            <div class="flex flex-wrap items-center gap-2">
              <h3 class="text-sm font-bold text-text">Google Drive Streaming Connector (pgvector)</h3>
              <span class="text-[0.62rem] font-bold px-2 py-0.5 rounded-full bg-emerald-500/15 text-emerald-600 dark:text-emerald-400 border border-emerald-500/20">
                0 GB Disk · Up to 300 MB/PDF · Page Citations
              </span>
              <span
                v-if="driveJob.running"
                class="text-[0.62rem] font-bold px-2 py-0.5 rounded-full bg-primary/15 text-primary animate-pulse"
              >
                Indexing {{ driveProgressPct }}%
              </span>
            </div>
            <p class="text-[0.7rem] text-text-muted mt-0.5">
              Connect a shared Google Drive folder link, pick which pedagogical subfolders to index (PESSOAIS is always hard-blocked), and stream PDFs/DOCX/PPTX directly into pgvector.
            </p>
          </div>
        </div>
        <ChevronUp v-if="showDrivePanel" class="w-4 h-4 text-text-muted shrink-0" />
        <ChevronDown v-else class="w-4 h-4 text-text-muted shrink-0" />
      </button>

      <div v-if="showDrivePanel" class="px-5 pb-5 pt-1 border-t border-border space-y-4">
        <!-- Folder Link Input -->
        <div class="flex flex-col md:flex-row gap-2.5 pt-3">
          <input
            v-model="driveFolderUrl"
            type="text"
            placeholder="https://drive.google.com/drive/folders/..."
            class="flex-1 px-3.5 py-2.5 bg-bg border border-border rounded-xl text-xs text-text outline-none focus:ring-2 focus:ring-emerald-500/25 focus:border-emerald-500/50"
          />
          <button
            type="button"
            @click="handleLoadDriveFolders"
            :disabled="isLoadingDriveFolders"
            class="inline-flex items-center justify-center gap-2 px-4 py-2.5 rounded-xl text-xs font-bold bg-bg border border-border hover:bg-surface-hover text-text transition-all cursor-pointer disabled:opacity-60 shrink-0"
          >
            <FolderOpen class="w-4 h-4 text-emerald-500" />
            <span>{{ isLoadingDriveFolders ? 'Loading Folders...' : 'Load Drive Folders' }}</span>
          </button>
          <button
            type="button"
            @click="handleStartDriveSync"
            :disabled="isStartingDriveSync || driveJob.running"
            class="inline-flex items-center justify-center gap-2 px-4 py-2.5 rounded-xl text-xs font-bold bg-emerald-600 hover:bg-emerald-700 disabled:opacity-60 text-white shadow-xs transition-all cursor-pointer shrink-0"
          >
            <RefreshCw class="w-4 h-4" :class="driveJob.running || isStartingDriveSync ? 'animate-spin' : ''" />
            <span>{{ driveJob.running ? 'Indexing in Background...' : 'Index Selected Folders' }}</span>
          </button>
        </div>

        <!-- Live Progress Banner -->
        <div
          v-if="driveJob.running || driveJob.status === 'completed' || driveJob.status === 'error'"
          class="rounded-xl border p-3.5 space-y-2"
          :class="
            driveJob.status === 'error'
              ? 'bg-red-500/5 border-red-500/25'
              : driveJob.running
              ? 'bg-primary/5 border-primary/25'
              : 'bg-emerald-500/5 border-emerald-500/25'
          "
        >
          <div class="flex flex-wrap items-center justify-between gap-2 text-xs">
            <span class="font-bold text-text truncate max-w-xl">
              {{ driveJob.current_file || (driveJob.running ? 'Syncing Google Drive...' : 'Last Google Drive sync') }}
            </span>
            <span class="text-[0.7rem] font-semibold text-text-muted">
              {{ driveJob.processed || 0 }} / {{ driveJob.total_discovered || 0 }} files ·
              <strong class="text-emerald-600 dark:text-emerald-400">{{ driveJob.indexed_files || 0 }} indexed</strong> ·
              {{ driveJob.skipped_files || 0 }} skipped ·
              +{{ driveJob.total_chunks_added || 0 }} chunks
            </span>
          </div>
          <div class="w-full h-2 rounded-full bg-bg-secondary overflow-hidden">
            <div
              class="h-full transition-all duration-300 rounded-full"
              :class="driveJob.status === 'error' ? 'bg-red-500' : 'bg-emerald-500'"
              :style="{ width: `${driveJob.running ? driveProgressPct : 100}%` }"
            />
          </div>
          <div v-if="driveJob.errors && driveJob.errors.length > 0" class="text-[0.68rem] text-amber-600 dark:text-amber-400">
            Warnings ({{ driveJob.errors.length }}): {{ driveJob.errors.slice(0, 2).join(' | ') }}
          </div>
        </div>

        <!-- Subfolders Picker Grid -->
        <div v-if="driveSubfolders.length > 0" class="space-y-2.5">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <div class="text-[0.7rem] font-bold text-text-muted uppercase tracking-wider">
              Subfolders ({{ selectedDriveFolderIds.length }} selected of {{ driveSubfolders.filter(f => !f.is_forbidden).length }} allowed)
            </div>
            <div class="flex flex-wrap items-center gap-3 text-[0.7rem]">
              <label class="inline-flex items-center gap-1.5 text-text-muted font-semibold">
                <span>Max files:</span>
                <select
                  v-model.number="driveMaxFiles"
                  class="px-2 py-0.5 rounded-md bg-bg border border-border text-text text-[0.7rem]"
                >
                  <option :value="25">25 files</option>
                  <option :value="80">80 files</option>
                  <option :value="200">200 files</option>
                  <option :value="500">500 files</option>
                  <option :value="2000">All (up to 2000)</option>
                </select>
              </label>
              <label class="inline-flex items-center gap-1.5 text-text-muted font-semibold cursor-pointer">
                <input v-model="driveForceReindex" type="checkbox" class="rounded border-border text-primary" />
                <span>Force re-index</span>
              </label>
              <button type="button" @click="selectRecommendedDriveFolders" class="font-bold text-primary hover:underline cursor-pointer">
                Recommended
              </button>
              <button type="button" @click="selectAllSafeDriveFolders" class="font-bold text-text-muted hover:text-text cursor-pointer">
                All Safe
              </button>
              <button type="button" @click="clearDriveFolderSelection" class="font-bold text-text-muted hover:text-text cursor-pointer">
                Clear
              </button>
            </div>
          </div>

          <div class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-2 max-h-60 overflow-y-auto custom-scrollbar pr-1">
            <button
              v-for="sf in driveSubfolders"
              :key="sf.id"
              type="button"
              @click="toggleDriveSubfolder(sf)"
              :disabled="sf.is_forbidden"
              class="flex items-center justify-between gap-2 px-3 py-2 rounded-xl border text-left text-xs transition-all"
              :class="
                sf.is_forbidden
                  ? 'bg-red-500/5 border-red-500/20 text-red-500/80 cursor-not-allowed'
                  : selectedDriveFolderIds.includes(sf.id)
                  ? 'bg-emerald-500/10 border-emerald-500/35 text-text font-semibold cursor-pointer'
                  : 'bg-bg border-border text-text-muted hover:bg-surface-hover cursor-pointer'
              "
            >
              <div class="flex items-center gap-2 min-w-0">
                <ShieldAlert v-if="sf.is_forbidden" class="w-3.5 h-3.5 text-red-500 shrink-0" />
                <input
                  v-else
                  type="checkbox"
                  :checked="selectedDriveFolderIds.includes(sf.id)"
                  class="rounded border-border text-emerald-600 pointer-events-none shrink-0"
                  readonly
                />
                <span class="truncate">{{ sf.name }}</span>
              </div>
              <span
                v-if="sf.is_forbidden"
                class="text-[0.58rem] font-bold px-1.5 py-0.2 rounded bg-red-500/15 text-red-500 shrink-0"
              >
                BLOCKED
              </span>
              <span
                v-else-if="sf.is_media_only"
                class="text-[0.58rem] font-semibold px-1.5 py-0.2 rounded bg-bg-secondary text-text-subtle shrink-0"
              >
                Media
              </span>
            </button>
          </div>
        </div>
      </div>
    </div>

    <!-- Collapsible RAG Test Query Sandbox -->
    <div
      v-if="showTestQuery"
      class="bg-surface border border-primary/30 rounded-2xl p-5 shadow-xs space-y-4"
    >
      <div class="flex items-center justify-between">
        <div class="flex items-center gap-2">
          <Sparkles class="w-4 h-4 text-primary" />
          <h3 class="text-sm font-bold text-text">Test Live RAG Retrieval</h3>
          <span class="text-[0.65rem] font-semibold px-2 py-0.5 rounded-full bg-primary/10 text-primary">
            Hybrid Semantic + Lexical
          </span>
        </div>
        <button
          type="button"
          @click="showTestQuery = false"
          class="p-1 rounded-lg hover:bg-surface-hover text-text-muted cursor-pointer"
        >
          <X class="w-4 h-4" />
        </button>
      </div>

      <form @submit.prevent="handleRunTestQuery" class="flex flex-col sm:flex-row gap-2.5">
        <input
          v-model="testQueryInput"
          type="text"
          placeholder="Ask a student question (e.g. 'Qual a diferença entre Present Perfect e Simple Past?' or 'false friends actually')..."
          class="flex-1 px-3.5 py-2.5 bg-bg border border-border rounded-xl text-xs text-text outline-none focus:ring-2 focus:ring-primary/20 focus:border-primary/50"
        />
        <button
          type="submit"
          :disabled="isTestingQuery || !testQueryInput.trim()"
          class="px-4 py-2.5 rounded-xl text-xs font-bold bg-primary hover:bg-primary/90 disabled:opacity-60 text-white transition-all cursor-pointer shrink-0"
        >
          {{ isTestingQuery ? 'Searching...' : 'Run Retrieval' }}
        </button>
      </form>

      <div v-if="testQueryExecuted" class="space-y-2.5">
        <div class="text-[0.7rem] text-text-muted font-medium">
          Found <strong class="text-text">{{ testQueryResults.length }}</strong> matching chunk(s) across {{ testQueryTotalIndexed }} indexed chunks.
        </div>

        <div v-if="testQueryResults.length === 0" class="text-xs text-text-muted bg-bg-secondary/50 border border-border rounded-xl p-4">
          No chunks crossed the retrieval threshold for this query. Try adding or syncing relevant materials above.
        </div>

        <div
          v-for="(hit, idx) in testQueryResults"
          :key="idx"
          class="bg-bg-secondary/50 border border-border rounded-xl p-3.5 space-y-1.5"
        >
          <div class="flex flex-wrap items-center justify-between gap-2">
            <div class="flex flex-wrap items-center gap-1.5">
              <span class="font-bold text-xs text-text">{{ hit.title }}</span>
              <span
                v-if="hit.page"
                class="text-[0.65rem] font-extrabold px-2 py-0.5 rounded-full bg-blue-500/15 text-blue-600 dark:text-blue-400 border border-blue-500/20"
              >
                Page {{ hit.page }}
              </span>
            </div>
            <div class="flex items-center gap-2">
              <span class="text-[0.65rem] font-bold px-2 py-0.5 rounded-full bg-emerald-500/15 text-emerald-600 dark:text-emerald-400">
                Score: {{ Math.round(hit.score * 100) }}%
              </span>
              <span class="text-[0.65rem] font-semibold px-2 py-0.5 rounded-full bg-surface border border-border text-text-muted uppercase">
                {{ hit.doc_type }}
              </span>
            </div>
          </div>
          <p class="text-xs text-text-muted leading-relaxed whitespace-pre-line">
            {{ hit.excerpt }}{{ hit.excerpt.length >= 450 ? '…' : '' }}
          </p>
          <div class="text-[0.65rem] text-text-subtle truncate">
            Source: {{ hit.source }}
          </div>
        </div>
      </div>
    </div>

    <!-- Filters & Materials Table -->
    <div class="bg-surface border border-border rounded-2xl overflow-hidden shadow-xs">
      <!-- Filter bar -->
      <div class="p-4 md:p-5 border-b border-border flex flex-col lg:flex-row lg:items-center justify-between gap-3">
        <div class="flex flex-wrap items-center gap-1.5">
          <button
            v-for="tab in FILTER_TABS"
            :key="tab.id"
            type="button"
            @click="filterSource = tab.id"
            class="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-bold transition-all cursor-pointer border"
            :class="
              filterSource === tab.id
                ? 'bg-primary text-white border-primary shadow-xs'
                : 'bg-bg border-border text-text-muted hover:text-text hover:bg-surface-hover'
            "
          >
            <span>{{ tab.label }}</span>
            <span
              class="text-[0.65rem] px-1.5 py-0.2 rounded-full"
              :class="filterSource === tab.id ? 'bg-white/20 text-white' : 'bg-bg-secondary text-text-subtle'"
            >
              {{ countForFilter(tab.id) }}
            </span>
          </button>
        </div>

        <div class="relative w-full lg:w-72">
          <Search class="w-4 h-4 absolute left-3 top-1/2 -translate-y-1/2 text-text-subtle" />
          <input
            v-model="searchQuery"
            type="text"
            placeholder="Filter by title, level or source..."
            class="w-full pl-9 pr-3.5 py-2 bg-bg border border-border rounded-xl text-xs text-text outline-none focus:ring-2 focus:ring-primary/20 focus:border-primary/50"
          />
        </div>
      </div>

      <!-- Loading State -->
      <div v-if="isLoading" class="p-10 text-center space-y-2">
        <RefreshCw class="w-6 h-6 text-primary animate-spin mx-auto" />
        <p class="text-xs text-text-muted font-medium">Loading RAG materials & vector inventory...</p>
      </div>

      <!-- Empty State -->
      <div v-else-if="filteredMaterials.length === 0" class="p-10 text-center space-y-3">
        <div class="w-12 h-12 rounded-2xl bg-primary/10 text-primary flex items-center justify-center mx-auto">
          <Brain class="w-6 h-6" />
        </div>
        <div>
          <p class="text-sm font-bold text-text">No RAG materials match this filter</p>
          <p class="text-xs text-text-muted mt-0.5">
            Click "Sync External Sources" to discover existing CEFR, Drive & Notion knowledge or add a new document.
          </p>
        </div>
        <div class="flex items-center justify-center gap-2 pt-1">
          <button
            type="button"
            @click="handleSyncSources"
            class="px-3.5 py-2 rounded-xl text-xs font-bold bg-indigo-600 text-white hover:bg-indigo-700 cursor-pointer"
          >
            Sync Sources
          </button>
          <button
            type="button"
            @click="openAddModal"
            class="px-3.5 py-2 rounded-xl text-xs font-bold bg-primary text-white hover:bg-primary/90 cursor-pointer"
          >
            Add Material
          </button>
        </div>
      </div>

      <!-- Materials Table -->
      <div v-else class="overflow-x-auto">
        <table class="w-full text-left border-collapse text-xs">
          <thead class="bg-bg-secondary/50 text-[0.65rem] font-bold text-text-subtle uppercase tracking-widest border-b border-border">
            <tr>
              <th class="px-5 py-3">Document / Material</th>
              <th class="px-4 py-3">Source</th>
              <th class="px-4 py-3">Chunks</th>
              <th class="px-4 py-3">Status</th>
              <th class="px-5 py-3 text-right">Actions</th>
            </tr>
          </thead>
          <tbody class="divide-y divide-border">
            <tr
              v-for="m in filteredMaterials"
              :key="m.id"
              class="hover:bg-bg-secondary/30 transition-colors"
              :class="!m.is_active ? 'opacity-65' : ''"
            >
              <!-- Title & metadata -->
              <td class="px-5 py-3.5 max-w-md">
                <div class="flex items-start gap-3">
                  <div class="w-8 h-8 rounded-lg bg-primary/10 text-primary flex items-center justify-center shrink-0 mt-0.5">
                    <FileCode2 v-if="m.has_text_content || m.doc_type === 'md'" class="w-4 h-4" />
                    <FileText v-else class="w-4 h-4" />
                  </div>
                  <div class="min-w-0">
                    <div class="flex flex-wrap items-center gap-1.5">
                      <span class="font-bold text-text text-xs leading-snug break-words">
                        {{ m.title }}
                      </span>
                      <span
                        v-if="m.cefr_level"
                        class="text-[0.6rem] font-extrabold px-1.5 py-0.2 rounded bg-primary/10 text-primary border border-primary/20"
                      >
                        {{ m.cefr_level }}
                      </span>
                      <span
                        v-if="m.doc_type"
                        class="text-[0.6rem] font-semibold px-1.5 py-0.2 rounded bg-bg-secondary text-text-subtle uppercase border border-border"
                      >
                        {{ m.doc_type }}
                      </span>
                    </div>
                    <div class="flex flex-wrap items-center gap-2 text-[0.68rem] text-text-muted mt-0.5">
                      <span v-if="m.file_size > 0">{{ formatBytes(m.file_size) }}</span>
                      <span v-if="m.notes" class="truncate max-w-xs">{{ m.notes }}</span>
                      <a
                        v-if="m.file_url && /^https?:\/\//i.test(m.file_url)"
                        :href="m.file_url"
                        target="_blank"
                        rel="noopener noreferrer"
                        class="inline-flex items-center gap-1 text-primary hover:underline font-semibold"
                      >
                        Open link <ExternalLink class="w-3 h-3" />
                      </a>
                    </div>
                  </div>
                </div>
              </td>

              <!-- Source -->
              <td class="px-4 py-3.5 whitespace-nowrap">
                <span
                  class="inline-flex items-center px-2.5 py-1 rounded-lg text-[0.68rem] font-bold border"
                  :class="sourceBadgeClass(m.source)"
                >
                  {{ sourceLabel(m.source) }}
                </span>
              </td>

              <!-- Chunks -->
              <td class="px-4 py-3.5 whitespace-nowrap">
                <div class="inline-flex items-center gap-1.5 font-bold text-text">
                  <Layers class="w-3.5 h-3.5 text-text-subtle" />
                  <span>{{ m.chunk_count }}</span>
                  <span class="font-normal text-text-muted">chunk{{ m.chunk_count === 1 ? '' : 's' }}</span>
                </div>
              </td>

              <!-- Active / Paused Toggle -->
              <td class="px-4 py-3.5 whitespace-nowrap">
                <button
                  type="button"
                  @click="handleToggleActive(m)"
                  :disabled="Boolean(togglingIds[m.id])"
                  class="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-[0.68rem] font-bold border transition-all cursor-pointer disabled:opacity-50"
                  :class="
                    m.is_active
                      ? 'bg-emerald-500/10 text-emerald-600 dark:text-emerald-400 border-emerald-500/25 hover:bg-emerald-500/20'
                      : 'bg-bg-secondary text-text-muted border-border hover:text-text'
                  "
                  :title="m.is_active ? 'Click to pause from RAG search' : 'Click to enable & index in RAG'"
                >
                  <CheckCircle2 v-if="m.is_active" class="w-3.5 h-3.5" />
                  <PauseCircle v-else class="w-3.5 h-3.5" />
                  <span>{{ m.is_active ? 'Active' : 'Paused' }}</span>
                </button>
              </td>

              <!-- Actions -->
              <td class="px-5 py-3.5 whitespace-nowrap text-right">
                <div class="inline-flex items-center gap-1.5">
                  <button
                    type="button"
                    @click="handleReindex(m)"
                    :disabled="Boolean(reindexingIds[m.id])"
                    title="Re-index chunks in VectorStore"
                    class="p-1.5 rounded-lg border border-border bg-bg hover:bg-surface-hover text-text-muted hover:text-primary transition-colors cursor-pointer disabled:opacity-50"
                  >
                    <RotateCw class="w-3.5 h-3.5" :class="reindexingIds[m.id] ? 'animate-spin' : ''" />
                  </button>
                  <button
                    type="button"
                    @click="openEditModal(m)"
                    title="Edit material"
                    class="p-1.5 rounded-lg border border-border bg-bg hover:bg-surface-hover text-text-muted hover:text-indigo-500 transition-colors cursor-pointer"
                  >
                    <PenLine class="w-3.5 h-3.5" />
                  </button>
                  <button
                    type="button"
                    @click="deletingMaterial = m"
                    title="Remove material & purge vectors"
                    class="p-1.5 rounded-lg border border-border bg-bg hover:bg-red-500/10 text-text-muted hover:text-red-500 hover:border-red-500/30 transition-colors cursor-pointer"
                  >
                    <Trash2 class="w-3.5 h-3.5" />
                  </button>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <!-- ADD MATERIAL MODAL -->
    <div
      v-if="isAddModalOpen"
      class="fixed inset-0 z-[90] flex items-center justify-center p-4 bg-black/60 backdrop-blur-xs"
      @click.self="isAddModalOpen = false"
    >
      <div class="bg-surface border border-border rounded-2xl w-full max-w-xl shadow-2xl overflow-hidden flex flex-col max-h-[90vh]">
        <div class="px-5 py-4 border-b border-border flex items-center justify-between">
          <div class="flex items-center gap-2">
            <Plus class="w-4.5 h-4.5 text-primary" />
            <h3 class="font-bold text-text text-sm">Add Material to RAG Knowledge Base</h3>
          </div>
          <button
            type="button"
            @click="isAddModalOpen = false"
            class="p-1.5 rounded-lg hover:bg-surface-hover text-text-muted cursor-pointer"
          >
            <X class="w-4 h-4" />
          </button>
        </div>

        <div class="p-5 space-y-4 overflow-y-auto custom-scrollbar">
          <!-- Mode Switch -->
          <div class="grid grid-cols-2 gap-2 p-1 rounded-xl bg-bg-secondary border border-border">
            <button
              type="button"
              @click="addMode = 'file'"
              class="py-2 rounded-lg text-xs font-bold transition-all cursor-pointer flex items-center justify-center gap-1.5"
              :class="addMode === 'file' ? 'bg-surface text-primary shadow-xs' : 'text-text-muted hover:text-text'"
            >
              <Upload class="w-3.5 h-3.5" />
              <span>Upload Document</span>
            </button>
            <button
              type="button"
              @click="addMode = 'text'"
              class="py-2 rounded-lg text-xs font-bold transition-all cursor-pointer flex items-center justify-center gap-1.5"
              :class="addMode === 'text' ? 'bg-surface text-primary shadow-xs' : 'text-text-muted hover:text-text'"
            >
              <FileCode2 class="w-3.5 h-3.5" />
              <span>Write / Paste Note</span>
            </button>
          </div>

          <!-- File Dropzone -->
          <div
            v-if="addMode === 'file'"
            @dragover.prevent="isDragOver = true"
            @dragleave.prevent="isDragOver = false"
            @drop.prevent="handleDropFile"
            class="border-2 border-dashed rounded-xl p-6 text-center transition-colors"
            :class="
              isDragOver
                ? 'border-primary bg-primary/5'
                : 'border-border bg-bg-secondary/40 hover:border-primary/40'
            "
          >
            <Upload class="w-7 h-7 text-primary mx-auto mb-2" />
            <p class="text-xs font-bold text-text">
              {{ addFile ? addFile.name : 'Drop a PDF, TXT, MD, PPTX, or DOCX file here' }}
            </p>
            <p class="text-[0.7rem] text-text-muted mt-0.5">
              {{ addFile ? formatBytes(addFile.size) : 'Max 300 MB · Automatically chunked & embedded into RAG' }}
            </p>
            <label class="inline-block mt-3 px-3.5 py-1.5 rounded-lg text-xs font-bold bg-primary/10 text-primary hover:bg-primary/20 cursor-pointer">
              <span>{{ addFile ? 'Change File' : 'Browse File' }}</span>
              <input
                type="file"
                accept=".pdf,.txt,.md,.pptx,.ppt,.docx"
                class="hidden"
                @change="handleFileInputChange"
              />
            </label>
          </div>

          <!-- Title -->
          <div>
            <label class="block text-[0.7rem] font-bold text-text-muted uppercase tracking-wider mb-1">
              Document Title *
            </label>
            <input
              v-model="addForm.title"
              type="text"
              placeholder="e.g. Present Perfect vs Simple Past — Teacher Tati Guide"
              class="w-full px-3.5 py-2 bg-bg border border-border rounded-xl text-xs text-text outline-none focus:ring-2 focus:ring-primary/20 focus:border-primary/50"
            />
          </div>

          <!-- Source & CEFR Level -->
          <div class="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <div>
              <label class="block text-[0.7rem] font-bold text-text-muted uppercase tracking-wider mb-1">
                Source Category
              </label>
              <select
                v-model="addForm.source"
                class="w-full px-3 py-2 bg-bg border border-border rounded-xl text-xs text-text outline-none focus:ring-2 focus:ring-primary/20"
              >
                <option v-for="opt in SOURCE_OPTIONS" :key="opt.value" :value="opt.value">
                  {{ opt.label }}
                </option>
              </select>
            </div>
            <div>
              <label class="block text-[0.7rem] font-bold text-text-muted uppercase tracking-wider mb-1">
                CEFR Level (optional)
              </label>
              <select
                v-model="addForm.cefr_level"
                class="w-full px-3 py-2 bg-bg border border-border rounded-xl text-xs text-text outline-none focus:ring-2 focus:ring-primary/20"
              >
                <option v-for="lv in CEFR_LEVELS" :key="lv || 'none'" :value="lv">
                  {{ lv || 'All / General' }}
                </option>
              </select>
            </div>
          </div>

          <!-- Knowledge Text (when in text mode) -->
          <div v-if="addMode === 'text'">
            <label class="block text-[0.7rem] font-bold text-text-muted uppercase tracking-wider mb-1">
              Knowledge Content (Markdown / Plain Text) *
            </label>
            <textarea
              v-model="addForm.text_content"
              rows="7"
              placeholder="Paste grammar explanations, class notes, pronunciation rules, idioms, or Teacher Tatiana's teaching tips..."
              class="w-full px-3.5 py-2.5 bg-bg border border-border rounded-xl text-xs text-text outline-none focus:ring-2 focus:ring-primary/20 resize-y"
            />
          </div>

          <!-- Optional notes & reference URL -->
          <div class="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <div>
              <label class="block text-[0.7rem] font-bold text-text-muted uppercase tracking-wider mb-1">
                Notes (optional)
              </label>
              <input
                v-model="addForm.notes"
                type="text"
                placeholder="Short internal description"
                class="w-full px-3 py-2 bg-bg border border-border rounded-xl text-xs text-text outline-none focus:ring-2 focus:ring-primary/20"
              />
            </div>
            <div>
              <label class="block text-[0.7rem] font-bold text-text-muted uppercase tracking-wider mb-1">
                Reference URL (optional)
              </label>
              <input
                v-model="addForm.file_url"
                type="url"
                placeholder="https://..."
                class="w-full px-3 py-2 bg-bg border border-border rounded-xl text-xs text-text outline-none focus:ring-2 focus:ring-primary/20"
              />
            </div>
          </div>
        </div>

        <div class="px-5 py-3.5 border-t border-border bg-bg-secondary/40 flex items-center justify-end gap-2">
          <button
            type="button"
            @click="isAddModalOpen = false"
            class="px-4 py-2 rounded-xl text-xs font-bold text-text-muted hover:bg-surface-hover cursor-pointer"
          >
            Cancel
          </button>
          <button
            type="button"
            @click="handleSubmitAdd"
            :disabled="isSubmittingAdd"
            class="px-4 py-2 rounded-xl text-xs font-bold bg-primary hover:bg-primary/90 disabled:opacity-60 text-white cursor-pointer"
          >
            {{ isSubmittingAdd ? 'Indexing...' : 'Upload & Index' }}
          </button>
        </div>
      </div>
    </div>

    <!-- EDIT MATERIAL MODAL -->
    <div
      v-if="isEditModalOpen && editingMaterial"
      class="fixed inset-0 z-[90] flex items-center justify-center p-4 bg-black/60 backdrop-blur-xs"
      @click.self="isEditModalOpen = false"
    >
      <div class="bg-surface border border-border rounded-2xl w-full max-w-xl shadow-2xl overflow-hidden flex flex-col max-h-[90vh]">
        <div class="px-5 py-4 border-b border-border flex items-center justify-between">
          <div class="flex items-center gap-2">
            <PenLine class="w-4 h-4 text-primary" />
            <h3 class="font-bold text-text text-sm">Edit RAG Material</h3>
          </div>
          <button
            type="button"
            @click="isEditModalOpen = false"
            class="p-1.5 rounded-lg hover:bg-surface-hover text-text-muted cursor-pointer"
          >
            <X class="w-4 h-4" />
          </button>
        </div>

        <div class="p-5 space-y-4 overflow-y-auto custom-scrollbar">
          <div>
            <label class="block text-[0.7rem] font-bold text-text-muted uppercase tracking-wider mb-1">
              Title *
            </label>
            <input
              v-model="editForm.title"
              type="text"
              class="w-full px-3.5 py-2 bg-bg border border-border rounded-xl text-xs text-text outline-none focus:ring-2 focus:ring-primary/20"
            />
          </div>

          <div class="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <div>
              <label class="block text-[0.7rem] font-bold text-text-muted uppercase tracking-wider mb-1">
                Source Category
              </label>
              <select
                v-model="editForm.source"
                class="w-full px-3 py-2 bg-bg border border-border rounded-xl text-xs text-text outline-none"
              >
                <option v-for="opt in SOURCE_OPTIONS" :key="opt.value" :value="opt.value">
                  {{ opt.label }}
                </option>
              </select>
            </div>

            <div>
              <label class="block text-[0.7rem] font-bold text-text-muted uppercase tracking-wider mb-1">
                CEFR Level
              </label>
              <select
                v-model="editForm.cefr_level"
                class="w-full px-3 py-2 bg-bg border border-border rounded-xl text-xs text-text outline-none"
              >
                <option v-for="lv in CEFR_LEVELS" :key="lv || 'none'" :value="lv">
                  {{ lv || 'All / General' }}
                </option>
              </select>
            </div>
          </div>

          <div class="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <div>
              <label class="block text-[0.7rem] font-bold text-text-muted uppercase tracking-wider mb-1">
                Notes
              </label>
              <input
                v-model="editForm.notes"
                type="text"
                class="w-full px-3 py-2 bg-bg border border-border rounded-xl text-xs text-text outline-none"
              />
            </div>

            <div>
              <label class="block text-[0.7rem] font-bold text-text-muted uppercase tracking-wider mb-1">
                Reference URL
              </label>
              <input
                v-model="editForm.file_url"
                type="text"
                class="w-full px-3 py-2 bg-bg border border-border rounded-xl text-xs text-text outline-none"
              />
            </div>
          </div>

          <div v-if="editingMaterial.has_text_content || editForm.text_content">
            <label class="block text-[0.7rem] font-bold text-text-muted uppercase tracking-wider mb-1">
              Knowledge Text Content (edits automatically re-index chunks)
            </label>
            <textarea
              v-model="editForm.text_content"
              rows="6"
              class="w-full px-3.5 py-2.5 bg-bg border border-border rounded-xl text-xs text-text outline-none resize-y"
            />
          </div>

          <div class="flex flex-wrap items-center gap-5 pt-1">
            <label class="inline-flex items-center gap-2 text-xs font-semibold text-text cursor-pointer">
              <input v-model="editForm.is_active" type="checkbox" class="rounded border-border text-primary" />
              <span>Active in RAG Search</span>
            </label>
            <label class="inline-flex items-center gap-2 text-xs font-semibold text-text cursor-pointer">
              <input v-model="editForm.reindex" type="checkbox" class="rounded border-border text-primary" />
              <span>Force Re-index Chunks on Save</span>
            </label>
          </div>
        </div>

        <div class="px-5 py-3.5 border-t border-border bg-bg-secondary/40 flex items-center justify-end gap-2">
          <button
            type="button"
            @click="isEditModalOpen = false"
            class="px-4 py-2 rounded-xl text-xs font-bold text-text-muted hover:bg-surface-hover cursor-pointer"
          >
            Cancel
          </button>
          <button
            type="button"
            @click="handleSubmitEdit"
            :disabled="isSubmittingEdit"
            class="px-4 py-2 rounded-xl text-xs font-bold bg-primary hover:bg-primary/90 disabled:opacity-60 text-white cursor-pointer"
          >
            {{ isSubmittingEdit ? 'Saving...' : 'Save Changes' }}
          </button>
        </div>
      </div>
    </div>

    <!-- DELETE CONFIRMATION MODAL -->
    <div
      v-if="deletingMaterial"
      class="fixed inset-0 z-[95] flex items-center justify-center p-4 bg-black/60 backdrop-blur-xs"
      @click.self="deletingMaterial = null"
    >
      <div class="bg-surface border border-border rounded-2xl w-full max-w-md shadow-2xl p-5 space-y-4">
        <div class="flex items-start gap-3">
          <div class="w-10 h-10 rounded-xl bg-red-500/15 text-red-500 flex items-center justify-center shrink-0">
            <AlertTriangle class="w-5 h-5" />
          </div>
          <div>
            <h3 class="text-sm font-bold text-text">Remove Material from RAG?</h3>
            <p class="text-xs text-text-muted mt-1 leading-relaxed">
              This will permanently delete <strong class="text-text">{{ deletingMaterial.title }}</strong> from the RAG inventory and remove its <strong class="text-text">{{ deletingMaterial.chunk_count }}</strong> indexed vector chunk(s) so Tatiana AI stops using it.
            </p>
          </div>
        </div>

        <div class="flex items-center justify-end gap-2 pt-1">
          <button
            type="button"
            @click="deletingMaterial = null"
            class="px-3.5 py-2 rounded-xl text-xs font-bold text-text-muted hover:bg-surface-hover cursor-pointer"
          >
            Cancel
          </button>
          <button
            type="button"
            @click="handleConfirmDelete"
            :disabled="isSubmittingDelete"
            class="px-4 py-2 rounded-xl text-xs font-bold bg-red-600 hover:bg-red-700 disabled:opacity-60 text-white cursor-pointer"
          >
            {{ isSubmittingDelete ? 'Removing...' : 'Remove & Purge Vectors' }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>
