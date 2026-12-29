<script setup lang="ts">
import { ref, computed, onMounted, onUnmounted, watch } from 'vue';
import {
  Compass,
  Plus,
  Trash2,
  Save,
  RotateCcw,
  Lock,
  Unlock,
  Trophy,
  BookOpen,
  Headphones,
  Music,
  Gamepad2,
  Sparkles,
  Users,
  FileText,
  Search,
  Edit2,
  Check,
  ChevronDown,
  Loader2,
  X,
  Copy,
  ExternalLink,
  Award,
  Video,
  Upload,
  Wand2,
  Camera,
  Square,
} from 'lucide-vue-next';
import { apiGet, apiPost, apiPut, apiUpload } from '@/api/client';
import { useToast } from '@/composables/useToast';
import { DEFAULT_AVATAR_URL } from '@/constants/user';
import { peekActivityCache, setActivityCache, TTL_1_DAY_MS } from '@/utils/activityCache';

const emit = defineEmits<{
  (e: 'open-student-exam', username: string): void;
}>();

interface Step {
  id: string;
  category: string;
  title: string;
  description?: string;
  route?: string;
  target_count?: number;
  progress?: number;
  status?: 'pending' | 'doing' | 'completed';
  is_completed?: boolean;
  completed_at?: string | null;
  intro_video_url?: string | null;
  intro_video_script?: string | null;
  intro_video_language?: string | null;
  intro_video_updated_at?: string | null;
}

interface BossFight {
  id?: string;
  title: string;
  description: string;
  min_score: number;
  exam_generated?: boolean;
  exam_id?: string | null;
  generated_at?: string | null;
  is_unlocked: boolean;
  is_completed: boolean;
  score?: number | null;
  completed_at?: string | null;
  teacher_feedback?: string | null;
  route?: string;
}

interface Phase {
  id: string;
  number: number;
  title: string;
  description: string;
  duration_days: number;
  status: 'active' | 'completed' | 'locked';
  steps: Step[];
  boss_fight: BossFight;
  steps_completed_count?: number;
  total_steps_count?: number;
}

interface LearningTrail {
  trail_id?: string;
  title: string;
  level: string;
  teacher_notes?: string;
  is_teacher_custom?: boolean;
  is_unlocked_for_student?: boolean;
  cloned_from?: string;
  phases: Phase[];
  updated_at?: string;
  updated_by?: string;
}

interface CatalogItem {
  id: string;
  title: string;
  level: string;
  category: string;
  route: string;
}

const toast = useToast();

const trailRequiresPayment = ref(false);
const isTogglingTrailPolicy = ref(false);

async function loadTrailAccessPolicy() {
  try {
    const res = await apiGet<{ require_payment?: boolean }>('/dashboard/trails/access-policy');
    trailRequiresPayment.value = Boolean(res?.require_payment);
  } catch {
    // Keep default free mode if unable to load
  }
}

async function handleToggleTrailAccessPolicy() {
  if (isTogglingTrailPolicy.value) return;
  isTogglingTrailPolicy.value = true;
  const nextValue = !trailRequiresPayment.value;
  try {
    const res = await apiPut<{ require_payment: boolean }>('/dashboard/trails/access-policy', {
      require_payment: nextValue,
    });
    trailRequiresPayment.value = Boolean(res?.require_payment);
    toast.success(
      trailRequiresPayment.value
        ? 'Trilha de Aprendizagem agora exige assinatura ativa.'
        : 'Trilha de Aprendizagem liberada gratuitamente para os alunos.'
    );
  } catch (err: any) {
    toast.error(err?.data?.detail || 'Erro ao atualizar política de acesso da trilha.');
  } finally {
    isTogglingTrailPolicy.value = false;
  }
}

const students = ref<any[]>([]);
const selectedUsername = ref<string>('');
const searchQuery = ref('');
const selectedLevelFilter = ref<string>('ALL');
const isLoadingStudents = ref(false);
const isLoadingTrail = ref(false);
const isSaving = ref(false);
const autoSaveState = ref<'idle' | 'saving' | 'saved'>('idle');
let autoSaveTimer: any = null;
let lastLocalSaveAt = 0;
let pendingResave = false;
const isTogglingAccess = ref(false);
const generatingPhaseId = ref<string | null>(null);
const unlockingPhaseId = ref<string | null>(null);

const trail = ref<LearningTrail | null>(null);

// Add / Edit Activity Modal State
const isStepModalOpen = ref(false);
const isEditingStep = ref(false);
const editingStepId = ref<string | null>(null);
const targetPhaseId = ref<string>('');

const newStepCategory = ref<string>('grammar');
const newStepTitle = ref<string>('');
const newStepDescription = ref<string>('');
const newStepRoute = ref<string>('/activities?tab=grammar');
const newStepIntroVideoUrl = ref<string>('');
const newStepIntroVideoScript = ref<string>('');
const newStepIntroVideoLanguage = ref<'mixed' | 'pt' | 'en'>('mixed');
const newStepIntroVideoSpeed = ref<number>(1.0);
const isSuggestingVideoScript = ref(false);
const isGeneratingStepVideo = ref(false);
const isUploadingManualStepVideo = ref(false);
const manualStepVideoInputEl = ref<HTMLInputElement | null>(null);
const heygenReady = ref(false);

// Gravação direta pela câmera no modal da etapa
const isRecordingStepVideo = ref(false);
const stepVideoRecordSeconds = ref(0);
const stepCameraPreviewEl = ref<HTMLVideoElement | null>(null);
let stepCameraStream: MediaStream | null = null;
let stepMediaRecorder: MediaRecorder | null = null;
let stepRecordedChunks: Blob[] = [];
let stepRecordTimer: any = null;

async function loadTrailVideoStatus() {
  try {
    const res = await apiGet<{ heygen_ready?: boolean }>('/dashboard/trails/video/status');
    heygenReady.value = Boolean(res?.heygen_ready);
  } catch {
    heygenReady.value = false;
  }
}

function stopStepCameraTracks() {
  if (stepRecordTimer) {
    clearInterval(stepRecordTimer);
    stepRecordTimer = null;
  }
  if (stepCameraStream) {
    stepCameraStream.getTracks().forEach((t) => t.stop());
    stepCameraStream = null;
  }
}

watch(isStepModalOpen, (open) => {
  if (!open) {
    if (stepMediaRecorder && stepMediaRecorder.state !== 'inactive') {
      try {
        stepMediaRecorder.onstop = null;
        stepMediaRecorder.stop();
      } catch {}
    }
    stopStepCameraTracks();
    isRecordingStepVideo.value = false;
  } else {
    loadTrailVideoStatus();
  }
});

onUnmounted(() => {
  stopStepCameraTracks();
});

// Catalog Autocomplete State
const catalogSuggestions = ref<CatalogItem[]>([]);
const isSearchingCatalog = ref(false);
const showSuggestions = ref(false);
let searchDebounceTimer: any = null;

// Clone Trail Modal State
const isCloneModalOpen = ref(false);
const cloneDirection = ref<'to_others' | 'from_student'>('to_others');
const cloneMode = ref<'replace' | 'append'>('replace');
const isCloning = ref(false);
const cloneTargetSearch = ref('');
const cloneTargetLevel = ref<string>('ALL');
const selectedTargetUsernames = ref<string[]>([]);
const selectedSourceUsername = ref<string>('');
const sourcePreviewTrail = ref<LearningTrail | null>(null);
const isLoadingSourcePreview = ref(false);
const selectedClonePhaseIds = ref<string[]>([]);
const selectedCloneStepIds = ref<string[]>([]);

// Unified Design System Categories
const CATEGORIES = [
  { id: 'grammar', label: 'Grammar', icon: FileText, tab: 'grammar' },
  { id: 'vocabulary', label: 'Vocabulary', icon: BookOpen, tab: 'vocabulary' },
  { id: 'reading', label: 'Reading', icon: BookOpen, tab: 'reading' },
  { id: 'listening', label: 'Listening', icon: Headphones, tab: 'listening' },
  { id: 'simulations', label: 'Simulations / Voice', icon: Users, tab: 'simulations' },
  { id: 'music', label: 'Music & Lyrics', icon: Music, tab: 'musics' },
  { id: 'games', label: 'Games & Wordwall', icon: Gamepad2, tab: 'games' },
  { id: 'flashcards', label: 'Flashcards (SRS)', icon: Sparkles, tab: 'flashcards' },
  { id: 'custom', label: 'Custom Activity', icon: Compass, tab: 'grammar' },
];

function getCategoryMeta(cat: string) {
  const c = (cat || '').toLowerCase();
  return (
    CATEGORIES.find((item) => item.id === c) || {
      id: cat,
      label: (cat || 'Activity').toUpperCase(),
      icon: Compass,
      tab: 'grammar',
    }
  );
}

function getStepStatus(step: Step): 'pending' | 'doing' | 'completed' {
  const s = (step.status || '').toLowerCase();
  if (s === 'completed' || step.is_completed) return 'completed';
  if (s === 'doing') return 'doing';
  return 'pending';
}

function mergeServerTrailInPlace(incoming: LearningTrail, syncStructure = true) {
  if (!trail.value || (incoming.trail_id && trail.value.trail_id !== incoming.trail_id)) {
    trail.value = incoming;
    return;
  }
  trail.value.is_unlocked_for_student = incoming.is_unlocked_for_student;
  trail.value.updated_at = incoming.updated_at;
  trail.value.updated_by = incoming.updated_by;
  if (syncStructure) {
    if (incoming.title !== undefined) trail.value.title = incoming.title;
    if (incoming.level !== undefined) trail.value.level = incoming.level;
    if (incoming.teacher_notes !== undefined) trail.value.teacher_notes = incoming.teacher_notes;
  }

  const existingPhasesById = new Map((trail.value.phases || []).map((p) => [p.id, p]));
  const incomingPhases = incoming.phases || [];

  if (syncStructure) {
    // Reconcile phases & steps structurally (additions, removals, edits, reorders) while preserving existing object refs
    const nextPhases: Phase[] = [];
    for (const incPh of incomingPhases) {
      const exPh = existingPhasesById.get(incPh.id);
      if (exPh) {
        exPh.number = incPh.number;
        exPh.title = incPh.title;
        exPh.description = incPh.description;
        exPh.duration_days = incPh.duration_days;
        exPh.status = incPh.status;
        exPh.steps_completed_count = incPh.steps_completed_count;
        exPh.total_steps_count = incPh.total_steps_count;
        exPh.boss_fight = { ...exPh.boss_fight, ...incPh.boss_fight };

        const existingStepsById = new Map((exPh.steps || []).map((s) => [s.id, s]));
        const nextSteps: Step[] = [];
        for (const incSt of incPh.steps || []) {
          const exSt = existingStepsById.get(incSt.id);
          if (exSt) {
            exSt.category = incSt.category;
            exSt.title = incSt.title;
            exSt.description = incSt.description;
            exSt.route = incSt.route;
            exSt.target_count = incSt.target_count;
            exSt.status = incSt.status;
            exSt.is_completed = incSt.is_completed;
            exSt.progress = incSt.progress;
            exSt.completed_at = incSt.completed_at;
            exSt.intro_video_url = incSt.intro_video_url ?? null;
            exSt.intro_video_script = incSt.intro_video_script ?? null;
            exSt.intro_video_language = incSt.intro_video_language ?? null;
            exSt.intro_video_updated_at = incSt.intro_video_updated_at ?? null;
            nextSteps.push(exSt);
          } else {
            nextSteps.push({ ...incSt });
          }
        }
        exPh.steps = nextSteps;
        nextPhases.push(exPh);
      } else {
        nextPhases.push({
          ...incPh,
          steps: (incPh.steps || []).map((s) => ({ ...s })),
          boss_fight: { ...incPh.boss_fight },
        });
      }
    }
    trail.value.phases = nextPhases;
    return;
  }

  // Self-echo lightweight merge: update server statuses and boss_fight without clobbering active typing inputs
  const incomingPhasesById = new Map(incomingPhases.map((p) => [p.id, p]));
  for (const ph of trail.value.phases || []) {
    const incPh = incomingPhasesById.get(ph.id);
    if (!incPh) continue;
    ph.status = incPh.status;
    ph.boss_fight = { ...ph.boss_fight, ...incPh.boss_fight };
    const incStepsById = new Map((incPh.steps || []).map((s) => [s.id, s]));
    for (const st of ph.steps || []) {
      const incSt = incStepsById.get(st.id);
      if (!incSt) continue;
      st.status = incSt.status;
      st.is_completed = incSt.is_completed;
      st.progress = incSt.progress;
      st.completed_at = incSt.completed_at;
    }
  }
}

function handleLearningTrailUpdate(event?: any) {
  const data = event?.detail || event;
  if (!data) return;

  const liveStatus: 'pending' | 'doing' | 'completed' =
    data.status === 'doing'
      ? 'doing'
      : data.status === 'completed' || data.is_completed
      ? 'completed'
      : 'pending';

  if (selectedUsername.value && data.student_username === selectedUsername.value && trail.value) {
    let stepFound = false;
    for (const phase of trail.value.phases) {
      if (!data.phase_id || phase.id === data.phase_id) {
        const step = phase.steps.find((s) => s.id === data.step_id);
        if (step) {
          step.status = liveStatus;
          step.is_completed = liveStatus === 'completed';
          step.progress = liveStatus === 'completed' ? (step.target_count || 1) : 0;
          stepFound = true;
        }
        if (data.boss_unlocked !== undefined && phase.boss_fight) {
          phase.boss_fight.is_unlocked = data.boss_unlocked;
        }
      }
    }

    if (!stepFound) {
      loadTrail(selectedUsername.value, true);
    }
  }

  if (data.student_name && data.step_title) {
    const label = liveStatus === 'completed' ? 'Completed' : liveStatus === 'doing' ? 'Doing' : 'Pending';
    toast.info(`${data.student_name}: "${data.step_title}" is now ${label}`);
  }
}

function handleFullTrailUpdate(event?: any) {
  const data = event?.detail || event;
  if (!data) return;

  if (data.student_username) {
    const targetUname = String(data.student_username);
    if (data.is_unlocked_for_student !== undefined) {
      const row = students.value.find((s) => s.username === targetUname);
      if (row) {
        row.trail_unlocked = Boolean(data.is_unlocked_for_student);
        setActivityCache(CACHE_STUDENTS_KEY, students.value, TTL_1_DAY_MS);
      }
    }
    if (data.trail) {
      setActivityCache(`dashboard:trail:${targetUname}`, data.trail, TTL_1_DAY_MS);
    }
  }

  if (selectedUsername.value && data.student_username === selectedUsername.value) {
    // If this WebSocket echo came from our own local auto-save within the last 2.5s, merge lightweight in-place so active inputs never lose focus
    const isSelfEcho = Date.now() - lastLocalSaveAt < 2500;
    if (data.trail) {
      if (isSelfEcho) {
        mergeServerTrailInPlace(data.trail, false);
      } else {
        mergeServerTrailInPlace(data.trail, true);
      }
    } else if (!isSelfEcho) {
      loadTrail(selectedUsername.value, true);
    }
  }
}

function handleDashboardWsUpdate(event?: any) {
  const sec = event?.detail?.section;
  if (sec === 'students' || sec === 'learning_trails') {
    const isSelfEcho = Date.now() - lastLocalSaveAt < 2500;
    if (!isSelfEcho) {
      loadStudents(true);
    }
  }
}

function handleExamWsUpdate(event?: any) {
  const data = event?.detail || event;
  if (selectedUsername.value && (!data?.student_username || data.student_username === selectedUsername.value)) {
    loadTrail(selectedUsername.value, true);
  }
}

onMounted(() => {
  loadTrailAccessPolicy();
  loadStudents();
  window.addEventListener('learning-trail-step-updated', handleLearningTrailUpdate);
  window.addEventListener('learning-trail-updated', handleFullTrailUpdate);
  window.addEventListener('dashboard-updated', handleDashboardWsUpdate);
  window.addEventListener('exam-updated', handleExamWsUpdate);
});

onUnmounted(() => {
  clearTimeout(autoSaveTimer);
  window.removeEventListener('learning-trail-step-updated', handleLearningTrailUpdate);
  window.removeEventListener('learning-trail-updated', handleFullTrailUpdate);
  window.removeEventListener('dashboard-updated', handleDashboardWsUpdate);
  window.removeEventListener('exam-updated', handleExamWsUpdate);
});

const filteredStudents = computed(() => {
  const q = searchQuery.value.trim().toLowerCase();
  return students.value.filter((s) => {
    if (selectedLevelFilter.value !== 'ALL' && (s.level || 'A1').toUpperCase() !== selectedLevelFilter.value) {
      return false;
    }
    if (!q) return true;
    return (
      (s.name || '').toLowerCase().includes(q) ||
      (s.username || '').toLowerCase().includes(q) ||
      (s.level || '').toLowerCase().includes(q)
    );
  });
});

const currentStudent = computed(() => {
  return students.value.find((s) => s.username === selectedUsername.value) || null;
});

const otherStudents = computed(() => {
  return students.value.filter((s) => s.username !== selectedUsername.value);
});

const filteredCloneTargetStudents = computed(() => {
  const q = cloneTargetSearch.value.trim().toLowerCase();
  return otherStudents.value.filter((s) => {
    if (cloneTargetLevel.value !== 'ALL' && (s.level || 'A1').toUpperCase() !== cloneTargetLevel.value) {
      return false;
    }
    if (!q) return true;
    return (
      (s.name || '').toLowerCase().includes(q) ||
      (s.username || '').toLowerCase().includes(q)
    );
  });
});

const activeCloneSourceTrail = computed<LearningTrail | null>(() => {
  if (cloneDirection.value === 'to_others') {
    return trail.value;
  }
  return sourcePreviewTrail.value;
});

const CACHE_STUDENTS_KEY = 'dashboard:students';

async function loadStudents(silent = false) {
  if (!silent) {
    const cachedStudents = peekActivityCache<any[]>(CACHE_STUDENTS_KEY);
    if (cachedStudents && cachedStudents.length > 0) {
      students.value = cachedStudents;
      if (!selectedUsername.value) {
        // watch(selectedUsername) dispara loadTrail automaticamente (evita request duplicado)
        selectedUsername.value = students.value[0].username;
      }
      isLoadingStudents.value = false;
    } else {
      isLoadingStudents.value = true;
    }
  }

  try {
    const res = await apiGet<any[]>('/dashboard/students');
    students.value = Array.isArray(res) ? res : [];
    if (students.value.length > 0) {
      setActivityCache(CACHE_STUDENTS_KEY, students.value, TTL_1_DAY_MS);
      if (!selectedUsername.value) {
        // watch(selectedUsername) dispara loadTrail automaticamente (evita request duplicado)
        selectedUsername.value = students.value[0].username;
      }
    }
  } catch {
    if (!silent && students.value.length === 0) {
      toast.error('Failed to load students.');
    }
  } finally {
    if (!silent) {
      isLoadingStudents.value = false;
    }
  }
}

async function loadTrail(username: string, silent = false) {
  if (!username) return;
  const cacheKey = `dashboard:trail:${username}`;
  if (!silent) {
    const cachedTrail = peekActivityCache<LearningTrail>(cacheKey);
    if (cachedTrail) {
      trail.value = cachedTrail;
      isLoadingTrail.value = false;
    } else {
      isLoadingTrail.value = true;
    }
  }
  try {
    const res = await apiGet<LearningTrail>(`/dashboard/students/${username}/trail`);
    setActivityCache(cacheKey, res, TTL_1_DAY_MS);
    if (silent && trail.value) {
      mergeServerTrailInPlace(res);
    } else {
      trail.value = res;
    }
  } catch {
    if (!silent) {
      toast.error('Failed to load student learning trail.');
    }
  } finally {
    if (!silent) {
      isLoadingTrail.value = false;
    }
  }
}

watch(selectedUsername, (newVal) => {
  clearTimeout(autoSaveTimer);
  autoSaveState.value = 'idle';
  if (newVal) {
    loadTrail(newVal, false);
  }
});

// Catalog Autocomplete
async function fetchCatalogSuggestions(queryText = '') {
  const cleanQ = queryText.trim();
  if (cleanQ.length < 2) {
    catalogSuggestions.value = [];
    showSuggestions.value = false;
    return;
  }
  isSearchingCatalog.value = true;
  try {
    const cat = newStepCategory.value;
    const res = await apiGet<{ items: CatalogItem[] }>(
      `/dashboard/activities/catalog?category=${cat}&query=${encodeURIComponent(cleanQ)}`
    );
    catalogSuggestions.value = res?.items || [];
    showSuggestions.value = catalogSuggestions.value.length > 0;
  } catch {
    catalogSuggestions.value = [];
    showSuggestions.value = false;
  } finally {
    isSearchingCatalog.value = false;
  }
}

function handleTitleInput() {
  clearTimeout(searchDebounceTimer);
  const q = newStepTitle.value.trim();
  if (q.length < 2) {
    catalogSuggestions.value = [];
    showSuggestions.value = false;
    return;
  }
  searchDebounceTimer = setTimeout(() => {
    fetchCatalogSuggestions(q);
  }, 250);
}

function handleCategoryChange() {
  catalogSuggestions.value = [];
  showSuggestions.value = false;
  const meta = getCategoryMeta(newStepCategory.value);
  if (newStepCategory.value === 'simulations') {
    newStepRoute.value = '/voice';
  } else {
    newStepRoute.value = `/activities?tab=${meta.tab}`;
  }
  const q = newStepTitle.value.trim();
  if (q.length >= 2) {
    fetchCatalogSuggestions(q);
  }
}

function handleSelectSuggestion(item: CatalogItem) {
  newStepTitle.value = item.title;
  newStepRoute.value = item.route;
  showSuggestions.value = false;
}

function openAddStepModal(phaseId: string) {
  targetPhaseId.value = phaseId;
  isEditingStep.value = false;
  editingStepId.value = null;
  newStepCategory.value = 'grammar';
  newStepTitle.value = '';
  newStepDescription.value = '';
  newStepRoute.value = '/activities?tab=grammar';
  newStepIntroVideoUrl.value = '';
  newStepIntroVideoScript.value = '';
  newStepIntroVideoLanguage.value = 'mixed';
  newStepIntroVideoSpeed.value = 1.0;
  catalogSuggestions.value = [];
  showSuggestions.value = false;
  isStepModalOpen.value = true;
}

function openEditStepModal(phaseId: string, step: Step) {
  targetPhaseId.value = phaseId;
  isEditingStep.value = true;
  editingStepId.value = step.id;
  newStepCategory.value = step.category || 'grammar';
  newStepTitle.value = step.title;
  newStepDescription.value = step.description || '';
  newStepRoute.value = step.route || `/activities?tab=${newStepCategory.value}`;
  newStepIntroVideoUrl.value = step.intro_video_url || '';
  newStepIntroVideoScript.value = step.intro_video_script || '';
  const lang = (step.intro_video_language || 'mixed').toLowerCase();
  newStepIntroVideoLanguage.value = lang === 'pt' || lang === 'en' ? lang : 'mixed';
  newStepIntroVideoSpeed.value = 1.0;
  catalogSuggestions.value = [];
  showSuggestions.value = false;
  isStepModalOpen.value = true;
}

async function handleSuggestIntroScript() {
  if (!newStepTitle.value.trim()) {
    toast.error('Digite primeiro o título da atividade para a IA sugerir a dica.');
    return;
  }
  isSuggestingVideoScript.value = true;
  try {
    const res = await apiPost<{ ok: boolean; script_text: string }>('/dashboard/trails/video/suggest-script', {
      activity_title: newStepTitle.value.trim(),
      category: newStepCategory.value,
      level: trail.value?.level || 'A1',
      student_name: currentStudent.value?.name || '',
      teacher_notes: newStepDescription.value.trim(),
      language: newStepIntroVideoLanguage.value,
    });
    if (res?.script_text) {
      newStepIntroVideoScript.value = res.script_text;
      toast.success('Roteiro sugerido! Você pode ler na hora de gravar pela câmera ou gerar no HeyGen.');
    }
  } catch (err: any) {
    toast.error(err?.data?.detail || err?.message || 'Erro ao sugerir roteiro.');
  } finally {
    isSuggestingVideoScript.value = false;
  }
}

async function handleGenerateIntroVideo() {
  if (!newStepIntroVideoScript.value.trim()) {
    toast.error('Escreva ou gere o roteiro de dica antes de gerar o vídeo no HeyGen.');
    return;
  }
  if (!heygenReady.value) {
    toast.error('Configure e ative o HeyGen em Agente → Conexões para gerar vídeos automaticamente.');
    return;
  }
  isGeneratingStepVideo.value = true;
  try {
    const res = await apiPost<any>(
      '/dashboard/trails/video/generate',
      {
        script_text: newStepIntroVideoScript.value.trim(),
        speed: Number(newStepIntroVideoSpeed.value || 1.0),
      },
      { timeoutMs: 280000 }
    );
    if (res?.ok && res?.video_url) {
      newStepIntroVideoUrl.value = res.video_url;
      toast.success(
        `Vídeo gerado no HeyGen (${res.duration_seconds || '~15'}s) e salvo no Cloudinary! Clique em Save Changes para aplicar.`
      );
    } else {
      toast.error(res?.error || 'Não foi possível gerar o vídeo no HeyGen.');
    }
  } catch (err: any) {
    toast.error(err?.data?.detail || err?.message || 'Falha ao gerar vídeo no HeyGen.');
  } finally {
    isGeneratingStepVideo.value = false;
  }
}

async function uploadVideoBlobForStep(blob: Blob, filename: string) {
  isUploadingManualStepVideo.value = true;
  try {
    const fd = new FormData();
    fd.append('video', blob, filename);
    const res = await apiUpload<any>('/dashboard/trails/video/upload-manual', fd, { timeoutMs: 180000 });
    if (res?.ok && res?.video_url) {
      newStepIntroVideoUrl.value = res.video_url;
      toast.success('Vídeo salvo no Cloudinary! Clique em Save Changes para aplicar nesta atividade.');
    } else {
      toast.error(res?.error || 'Falha ao enviar vídeo.');
    }
  } catch (err: any) {
    toast.error(err?.data?.detail || err?.message || 'Erro ao enviar vídeo.');
  } finally {
    isUploadingManualStepVideo.value = false;
  }
}

async function startStepCameraRecording() {
  if (isRecordingStepVideo.value) return;
  try {
    stepCameraStream = await navigator.mediaDevices.getUserMedia({
      video: { width: { ideal: 720 }, height: { ideal: 720 }, facingMode: 'user' },
      audio: true,
    });
    isRecordingStepVideo.value = true;
    stepVideoRecordSeconds.value = 0;
    stepRecordedChunks = [];

    setTimeout(() => {
      if (stepCameraPreviewEl.value && stepCameraStream) {
        stepCameraPreviewEl.value.srcObject = stepCameraStream;
        stepCameraPreviewEl.value.play().catch(() => {});
      }
    }, 60);

    const mimeTypes = ['video/webm;codecs=vp9,opus', 'video/webm;codecs=vp8,opus', 'video/webm', 'video/mp4'];
    const supportedMime = mimeTypes.find((m) => MediaRecorder.isTypeSupported(m)) || '';
    stepMediaRecorder = supportedMime
      ? new MediaRecorder(stepCameraStream, { mimeType: supportedMime })
      : new MediaRecorder(stepCameraStream);

    stepMediaRecorder.ondataavailable = (e) => {
      if (e.data && e.data.size > 0) stepRecordedChunks.push(e.data);
    };
    stepMediaRecorder.onstop = async () => {
      const mime = stepMediaRecorder?.mimeType || 'video/webm';
      const ext = mime.includes('mp4') ? 'mp4' : 'webm';
      const blob = new Blob(stepRecordedChunks, { type: mime });
      stopStepCameraTracks();
      isRecordingStepVideo.value = false;
      if (blob.size < 2048) {
        toast.error('Gravação muito curta. Tente gravar pelo menos 3 segundos.');
        return;
      }
      await uploadVideoBlobForStep(blob, `taty_tip_cam.${ext}`);
    };

    stepMediaRecorder.start(250);
    stepRecordTimer = setInterval(() => {
      stepVideoRecordSeconds.value += 1;
      if (stepVideoRecordSeconds.value >= 60) {
        stopStepCameraRecording();
      }
    }, 1000);
  } catch (err: any) {
    stopStepCameraTracks();
    isRecordingStepVideo.value = false;
    toast.error(err?.message || 'Não foi possível acessar câmera e microfone.');
  }
}

function stopStepCameraRecording() {
  if (stepMediaRecorder && stepMediaRecorder.state !== 'inactive') {
    stepMediaRecorder.stop();
  } else {
    stopStepCameraTracks();
    isRecordingStepVideo.value = false;
  }
}

async function handleUploadManualStepVideo(event: Event) {
  const input = event.target as HTMLInputElement;
  const file = input.files?.[0];
  input.value = '';
  if (!file) return;
  await uploadVideoBlobForStep(file, file.name);
}

function handleRemoveStepVideo() {
  newStepIntroVideoUrl.value = '';
}

function handleSaveStep() {
  if (!trail.value || !targetPhaseId.value) return;
  if (!newStepTitle.value.trim()) {
    toast.error('Please enter the activity title.');
    return;
  }

  const phase = trail.value.phases.find((p) => p.id === targetPhaseId.value);
  if (!phase) return;

  const cat = newStepCategory.value;
  let resolvedRoute = (newStepRoute.value || '').trim();
  if (
    !resolvedRoute ||
    resolvedRoute.startsWith('/grammar') ||
    resolvedRoute.startsWith('/vocabulary') ||
    resolvedRoute.startsWith('/activities')
  ) {
    if (cat === 'simulations') {
      resolvedRoute = '/voice';
    } else {
      const match = catalogSuggestions.value.find(
        (s) => s.title.toLowerCase() === newStepTitle.value.trim().toLowerCase()
      );
      if (match?.route) {
        resolvedRoute = match.route;
      } else if (['grammar', 'vocabulary', 'reading', 'listening'].includes(cat)) {
        const cleanSlug = newStepTitle.value
          .trim()
          .toLowerCase()
          .replace(/[^a-z0-9]+/g, '-')
          .replace(/^-|-$/g, '');
        resolvedRoute = `https://test-english.com/${cat}/${cleanSlug}/`;
      }
    }
  }

  if (isEditingStep.value && editingStepId.value) {
    const existing = phase.steps.find((s) => s.id === editingStepId.value);
    if (existing) {
      existing.category = newStepCategory.value;
      existing.title = newStepTitle.value.trim();
      existing.description = newStepDescription.value.trim();
      existing.route = resolvedRoute;
      existing.intro_video_url = newStepIntroVideoUrl.value.trim() || null;
      existing.intro_video_script = newStepIntroVideoScript.value.trim() || null;
      existing.intro_video_language = newStepIntroVideoUrl.value.trim() ? newStepIntroVideoLanguage.value : null;
      existing.intro_video_updated_at = newStepIntroVideoUrl.value.trim() ? new Date().toISOString() : null;
    }
  } else {
    const newStep: Step = {
      id: `step-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 5)}`,
      category: newStepCategory.value,
      title: newStepTitle.value.trim(),
      description: newStepDescription.value.trim(),
      route: resolvedRoute,
      target_count: 1,
      progress: 0,
      status: 'pending',
      is_completed: false,
      completed_at: null,
      intro_video_url: newStepIntroVideoUrl.value.trim() || null,
      intro_video_script: newStepIntroVideoScript.value.trim() || null,
      intro_video_language: newStepIntroVideoUrl.value.trim() ? newStepIntroVideoLanguage.value : null,
      intro_video_updated_at: newStepIntroVideoUrl.value.trim() ? new Date().toISOString() : null,
    };
    phase.steps.push(newStep);
  }

  isStepModalOpen.value = false;
  scheduleAutoSave(0);
}

function handleDeleteStep(phase: Phase, stepIdx: number) {
  phase.steps.splice(stepIdx, 1);
  scheduleAutoSave(0);
}

function scheduleAutoSave(delayMs = 600) {
  clearTimeout(autoSaveTimer);
  autoSaveState.value = 'saving';
  autoSaveTimer = setTimeout(() => {
    handleSaveTrail(true);
  }, delayMs);
}

async function handleSaveTrail(silent = false): Promise<boolean> {
  if (!trail.value || !selectedUsername.value) return false;
  if (isSaving.value) {
    pendingResave = true;
    return true;
  }
  const targetUser = selectedUsername.value;
  isSaving.value = true;
  autoSaveState.value = 'saving';
  lastLocalSaveAt = Date.now();
  try {
    const res = await apiPost<LearningTrail>(`/dashboard/students/${targetUser}/trail`, {
      trail: trail.value,
    });
    lastLocalSaveAt = Date.now();
    setActivityCache(`dashboard:trail:${targetUser}`, res, TTL_1_DAY_MS);
    if (selectedUsername.value === targetUser) {
      // Merge server fields in-place so active text inputs never reload or lose focus
      mergeServerTrailInPlace(res, false);
    }
    autoSaveState.value = 'saved';
    if (!silent) {
      toast.success('Learning trail saved!');
    }
    return true;
  } catch (err: any) {
    autoSaveState.value = 'idle';
    toast.error(err?.message || 'Failed to save learning trail.');
    return false;
  } finally {
    isSaving.value = false;
    if (pendingResave) {
      pendingResave = false;
      scheduleAutoSave(250);
    }
  }
}

async function handleClearTrail() {
  if (!selectedUsername.value) return;
  if (!confirm('Clear all phases and activities from this student trail?')) return;
  try {
    lastLocalSaveAt = Date.now();
    const res = await apiPost<LearningTrail>(`/dashboard/students/${selectedUsername.value}/trail/reset`, {});
    trail.value = res;
    setActivityCache(`dashboard:trail:${selectedUsername.value}`, res, TTL_1_DAY_MS);
    const stuRow = students.value.find((s) => s.username === selectedUsername.value);
    if (stuRow) {
      stuRow.trail_unlocked = Boolean(res.is_unlocked_for_student);
      setActivityCache(CACHE_STUDENTS_KEY, students.value, TTL_1_DAY_MS);
    }
    toast.success('Student trail cleared.');
  } catch (err: any) {
    toast.error(err?.message || 'Failed to clear trail.');
  }
}

async function handleToggleTrailAccess() {
  if (!selectedUsername.value || !trail.value || isTogglingAccess.value) return;
  const nextUnlocked = !trail.value.is_unlocked_for_student;

  if (nextUnlocked && (!trail.value.phases || trail.value.phases.length === 0)) {
    toast.error('Please add at least one phase before unlocking the Learning Trail for this student.');
    return;
  }

  isTogglingAccess.value = true;
  try {
    // Save any unsaved trail changes before toggling access
    if (nextUnlocked) {
      await handleSaveTrail(true);
    }
    lastLocalSaveAt = Date.now();
    const res = await apiPost<LearningTrail>(
      `/dashboard/students/${selectedUsername.value}/trail/access`,
      { is_unlocked: nextUnlocked }
    );
    trail.value = res;
    setActivityCache(`dashboard:trail:${selectedUsername.value}`, res, TTL_1_DAY_MS);
    const stuRow = students.value.find((s) => s.username === selectedUsername.value);
    if (stuRow) {
      stuRow.trail_unlocked = Boolean(res.is_unlocked_for_student);
      setActivityCache(CACHE_STUDENTS_KEY, students.value, TTL_1_DAY_MS);
    }
    toast.success(
      res.is_unlocked_for_student
        ? `Learning Trail unlocked for @${selectedUsername.value}! They can access it right now.`
        : `Learning Trail locked for @${selectedUsername.value}.`
    );
  } catch (err: any) {
    toast.error(err?.message || 'Failed to update trail access for this student.');
  } finally {
    isTogglingAccess.value = false;
  }
}

async function handleGeneratePhaseExam(phase: Phase) {
  if (!selectedUsername.value || !trail.value) return;
  if (!phase.steps || phase.steps.length === 0) {
    toast.error('Please add at least one activity to this phase before generating the exam.');
    return;
  }

  generatingPhaseId.value = phase.id;
  try {
    // Save current trail changes first so all newly added activities are included in the exam generation
    await handleSaveTrail(true);

    const res = await apiPost<{ trail: LearningTrail; exam: any }>(
      `/dashboard/students/${selectedUsername.value}/trail/generate-exam`,
      {
        phase_id: phase.id,
        num_questions: 10,
      }
    );
    if (res?.trail) {
      trail.value = res.trail;
    }
    toast.success('Exam generated based on this trail and level activities! You can now review it in the Exams tab or unlock it.');
  } catch (err: any) {
    toast.error(err?.message || 'Failed to generate exam for this student.');
  } finally {
    generatingPhaseId.value = null;
  }
}

async function handleUnlockBoss(phase: Phase) {
  if (!selectedUsername.value) return;
  if (!phase.boss_fight?.exam_generated) {
    toast.error('Please generate the exam first before unlocking it for the student.');
    return;
  }
  unlockingPhaseId.value = phase.id;
  try {
    const res = await apiPost<LearningTrail>(`/dashboard/students/${selectedUsername.value}/trail/unlock-boss`, {
      phase_id: phase.id,
    });
    trail.value = res;
    toast.success('Exam unlocked for the student!');
  } catch (err: any) {
    toast.error(err?.message || 'Failed to unlock exam.');
  } finally {
    unlockingPhaseId.value = null;
  }
}

function handleViewInExamsTab() {
  if (!selectedUsername.value) return;
  emit('open-student-exam', selectedUsername.value);
}

function handleAddPhase() {
  if (!trail.value) return;
  if (!Array.isArray(trail.value.phases)) {
    trail.value.phases = [];
  }
  const num = trail.value.phases.length + 1;
  const newPhase: Phase = {
    id: `phase-${num}-${Date.now().toString(36)}`,
    number: num,
    title: `Learning Module ${num}`,
    description: 'Define specific learning goals and activities for this phase.',
    duration_days: 30,
    status: num === 1 ? 'active' : 'locked',
    steps: [],
    boss_fight: {
      id: `boss-p${num}-${Date.now().toString(36)}`,
      title: `Phase ${num} Exam`,
      description: 'Custom evaluation based on this student\'s Learning Trail and level activities.',
      min_score: 7.0,
      exam_generated: false,
      exam_id: null,
      is_unlocked: false,
      is_completed: false,
      score: null,
      completed_at: null,
      teacher_feedback: null,
      route: '/exams',
    },
  };
  trail.value.phases.push(newPhase);
  scheduleAutoSave(0);
}

function handleDeletePhase(phaseIdx: number) {
  if (!trail.value) return;
  if (!confirm('Remove this phase from the learning trail?')) return;
  trail.value.phases.splice(phaseIdx, 1);
  trail.value.phases.forEach((p, idx) => {
    p.number = idx + 1;
  });
  scheduleAutoSave(0);
}

// Clone Modal Logic
function selectAllPhasesAndStepsFrom(src: LearningTrail | null) {
  if (!src?.phases) {
    selectedClonePhaseIds.value = [];
    selectedCloneStepIds.value = [];
    return;
  }
  selectedClonePhaseIds.value = src.phases.map((p) => p.id);
  selectedCloneStepIds.value = src.phases.flatMap((p) => (p.steps || []).map((s) => s.id));
}

function openCloneModal(direction: 'to_others' | 'from_student') {
  cloneDirection.value = direction;
  cloneMode.value = 'replace';
  cloneTargetSearch.value = '';
  cloneTargetLevel.value = 'ALL';
  selectedTargetUsernames.value = [];

  if (direction === 'to_others') {
    if (!trail.value?.phases?.length) {
      toast.error('Add at least one phase to this student before cloning to other students.');
      return;
    }
    selectAllPhasesAndStepsFrom(trail.value);
  } else {
    selectedClonePhaseIds.value = [];
    selectedCloneStepIds.value = [];
    sourcePreviewTrail.value = null;
    const firstOther = otherStudents.value[0]?.username || '';
    selectedSourceUsername.value = firstOther;
    if (firstOther) {
      loadSourceStudentPreview(firstOther);
    }
  }
  isCloneModalOpen.value = true;
}

async function loadSourceStudentPreview(username: string) {
  if (!username) {
    sourcePreviewTrail.value = null;
    return;
  }
  isLoadingSourcePreview.value = true;
  try {
    const res = await apiGet<LearningTrail>(`/dashboard/students/${username}/trail`);
    sourcePreviewTrail.value = res;
    selectAllPhasesAndStepsFrom(res);
  } catch {
    sourcePreviewTrail.value = null;
    toast.error('Failed to load source student trail.');
  } finally {
    isLoadingSourcePreview.value = false;
  }
}

watch(selectedSourceUsername, (newVal) => {
  if (cloneDirection.value === 'from_student' && newVal) {
    loadSourceStudentPreview(newVal);
  }
});

function togglePhaseInClone(phase: Phase) {
  const idx = selectedClonePhaseIds.value.indexOf(phase.id);
  const phaseStepIds = (phase.steps || []).map((s) => s.id);
  if (idx > -1) {
    selectedClonePhaseIds.value.splice(idx, 1);
    selectedCloneStepIds.value = selectedCloneStepIds.value.filter((id) => !phaseStepIds.includes(id));
  } else {
    selectedClonePhaseIds.value.push(phase.id);
    for (const sId of phaseStepIds) {
      if (!selectedCloneStepIds.value.includes(sId)) {
        selectedCloneStepIds.value.push(sId);
      }
    }
  }
}

function toggleStepInClone(phase: Phase, stepId: string) {
  const sIdx = selectedCloneStepIds.value.indexOf(stepId);
  if (sIdx > -1) {
    selectedCloneStepIds.value.splice(sIdx, 1);
  } else {
    selectedCloneStepIds.value.push(stepId);
    if (!selectedClonePhaseIds.value.includes(phase.id)) {
      selectedClonePhaseIds.value.push(phase.id);
    }
  }
}

function toggleAllCloneTargets() {
  const visibleUsernames = filteredCloneTargetStudents.value.map((s) => s.username);
  const allSelected = visibleUsernames.every((u) => selectedTargetUsernames.value.includes(u));
  if (allSelected) {
    selectedTargetUsernames.value = selectedTargetUsernames.value.filter((u) => !visibleUsernames.includes(u));
  } else {
    for (const u of visibleUsernames) {
      if (!selectedTargetUsernames.value.includes(u)) {
        selectedTargetUsernames.value.push(u);
      }
    }
  }
}

async function handleExecuteClone() {
  if (selectedClonePhaseIds.value.length === 0) {
    toast.error('Please select at least one phase to copy.');
    return;
  }

  const srcUsername =
    cloneDirection.value === 'to_others' ? selectedUsername.value : selectedSourceUsername.value;
  const targets =
    cloneDirection.value === 'to_others' ? selectedTargetUsernames.value : [selectedUsername.value];

  if (!srcUsername || targets.length === 0) {
    toast.error('Please select the target student(s).');
    return;
  }

  isCloning.value = true;
  try {
    const res = await apiPost<any>(`/dashboard/students/${srcUsername}/trail/clone`, {
      target_usernames: targets,
      selected_phase_ids: selectedClonePhaseIds.value,
      selected_step_ids: selectedCloneStepIds.value,
      mode: cloneMode.value,
      source_trail: cloneDirection.value === 'to_others' ? trail.value : sourcePreviewTrail.value,
    });

    isCloneModalOpen.value = false;
    if (cloneDirection.value === 'from_student' && res?.last_trail) {
      trail.value = res.last_trail;
      setActivityCache(`dashboard:trail:${selectedUsername.value}`, res.last_trail, TTL_1_DAY_MS);
      toast.success(`Trail copied from @${srcUsername}! You can now edit the activities for this student.`);
    } else {
      toast.success(`Trail cloned to ${res?.cloned_count || targets.length} student(s) successfully!`);
    }
  } catch (err: any) {
    toast.error(err?.message || 'Failed to clone learning trail.');
  } finally {
    isCloning.value = false;
  }
}
</script>

<template>
  <div class="space-y-5">
    <!-- Streamlined Top Header -->
    <div
      class="bg-surface border border-border rounded-2xl p-4 md:p-5 shadow-xs flex flex-col md:flex-row md:items-center justify-between gap-4"
    >
      <div class="flex items-center gap-3.5 min-w-0">
        <div
          class="w-10 h-10 rounded-xl bg-primary/12 border border-primary/20 flex items-center justify-center text-primary shrink-0"
        >
          <Compass class="w-5 h-5" />
        </div>
        <div class="min-w-0">
          <div class="flex flex-wrap items-center gap-2.5">
            <h2 class="text-base font-display font-bold text-text">Learning Trails</h2>
            <span
              class="inline-flex items-center gap-1.5 text-[0.7rem] font-medium text-text-muted"
              role="status"
            >
              <Loader2 v-if="autoSaveState === 'saving' || isSaving" class="w-3 h-3 animate-spin text-primary" />
              <Check v-else-if="autoSaveState === 'saved'" class="w-3 h-3 text-primary" />
              <span>
                {{
                  autoSaveState === 'saving' || isSaving
                    ? 'Salvando...'
                    : autoSaveState === 'saved'
                    ? 'Salvo automaticamente'
                    : 'Salvamento automático'
                }}
              </span>
            </span>
          </div>
          <p class="text-xs text-text-muted mt-0.5">
            Monte fases e atividades personalizadas por aluno, clone trilhas e gere provas por fase.
          </p>
        </div>
      </div>

      <!-- Compact Global Access Policy Toggle (sem verde berrante nem botão Salvar redundante) -->
      <div class="flex items-center gap-2 shrink-0">
        <button
          type="button"
          :disabled="isTogglingTrailPolicy"
          @click="handleToggleTrailAccessPolicy"
          :class="[
            'inline-flex items-center gap-1.5 px-3 py-2 rounded-xl text-xs font-semibold border transition-all cursor-pointer disabled:opacity-50',
            trailRequiresPayment
              ? 'bg-primary/12 text-primary border-primary/30 hover:bg-primary/20'
              : 'bg-bg border-border text-text-muted hover:text-text hover:border-primary/35',
          ]"
          title="Alternar entre acesso gratuito ou exclusivo para assinantes"
        >
          <Loader2 v-if="isTogglingTrailPolicy" class="w-3.5 h-3.5 animate-spin" />
          <Lock v-else-if="trailRequiresPayment" class="w-3.5 h-3.5" />
          <Unlock v-else class="w-3.5 h-3.5 text-primary" />
          <span>{{ trailRequiresPayment ? 'Só assinantes' : 'Acesso gratuito' }}</span>
        </button>
      </div>
    </div>

    <!-- Main Grid: Sticky Students Sidebar + Trail Workspace -->
    <div class="grid grid-cols-1 lg:grid-cols-12 gap-5 items-start">
      <!-- Left Column: Students List -->
      <div class="lg:col-span-4 xl:col-span-3 bg-surface border border-border rounded-2xl p-4 shadow-xs space-y-3 lg:sticky lg:top-0 lg:max-h-[calc(100vh-8rem)] flex flex-col">
        <div class="flex items-center justify-between">
          <h3 class="text-xs font-bold uppercase tracking-wider text-text-muted">
            Students ({{ filteredStudents.length }})
          </h3>
          <span v-if="isLoadingStudents" class="text-[0.65rem] text-primary animate-pulse">Loading...</span>
        </div>

        <!-- Level Filter Pills -->
        <div class="flex items-center gap-1 overflow-x-auto pb-1 custom-scrollbar">
          <button
            v-for="lvl in ['ALL', 'A1', 'A2', 'B1', 'B2', 'C1', 'C2']"
            :key="lvl"
            type="button"
            @click="selectedLevelFilter = lvl"
            class="px-2 py-1 rounded-lg text-[0.65rem] font-bold transition-colors cursor-pointer shrink-0 border"
            :class="
              selectedLevelFilter === lvl
                ? 'bg-primary text-white border-primary'
                : 'bg-bg-secondary border-border text-text-muted hover:text-text'
            "
          >
            {{ lvl === 'ALL' ? 'All' : lvl }}
          </button>
        </div>

        <!-- Search Input -->
        <div class="relative">
          <Search class="w-3.5 h-3.5 text-text-muted absolute left-3 top-1/2 -translate-y-1/2" />
          <input
            v-model="searchQuery"
            type="text"
            placeholder="Search student by name..."
            class="w-full pl-8 pr-3 py-1.5 bg-bg-secondary border border-border rounded-xl text-xs text-text placeholder:text-text-muted focus:outline-none focus:border-primary"
          />
        </div>

        <!-- Students List -->
        <div class="space-y-1 flex-1 min-h-0 max-h-[560px] lg:max-h-none overflow-y-auto custom-scrollbar pr-1">
          <button
            v-for="s in filteredStudents"
            :key="s.username"
            type="button"
            @click="selectedUsername = s.username"
            class="w-full flex items-center justify-between p-2.5 rounded-xl text-left transition-all cursor-pointer border"
            :class="
              selectedUsername === s.username
                ? 'bg-primary/10 border-primary text-primary font-bold shadow-2xs'
                : 'bg-transparent border-transparent hover:bg-surface-hover text-text'
            "
          >
            <div class="flex items-center gap-2.5 min-w-0">
              <div
                class="w-7 h-7 rounded-full bg-primary/15 flex items-center justify-center text-[0.65rem] font-bold text-primary shrink-0 overflow-hidden"
              >
                <img
                  v-if="s.avatar_url && s.avatar_url !== DEFAULT_AVATAR_URL"
                  :src="s.avatar_url"
                  :alt="s.name || s.username"
                  class="w-full h-full object-cover"
                  referrerpolicy="no-referrer"
                />
                <span v-else>{{ (s.name || s.username || '?').charAt(0).toUpperCase() }}</span>
              </div>
              <div class="min-w-0">
                <div class="text-xs font-semibold truncate">{{ s.name || s.username }}</div>
                <div class="text-[0.65rem] text-text-muted truncate">@{{ s.username }}</div>
              </div>
            </div>
            <div class="flex items-center gap-1.5 shrink-0">
              <span
                class="w-5 h-5 rounded-md flex items-center justify-center border"
                :class="
                  s.trail_unlocked
                    ? 'bg-success/10 text-success border-success/25'
                    : 'bg-bg-secondary text-text-muted border-border'
                "
                :title="s.trail_unlocked ? 'Trail unlocked for student' : 'Trail locked for student'"
              >
                <Unlock v-if="s.trail_unlocked" class="w-3 h-3" />
                <Lock v-else class="w-3 h-3" />
              </span>
              <span
                class="text-[0.62rem] font-bold px-2 py-0.5 rounded-md bg-bg-secondary border border-border text-text-muted"
              >
                {{ s.level || 'A1' }}
              </span>
            </div>
          </button>
        </div>
      </div>

      <!-- Right Column: Trail Editor -->
      <div class="lg:col-span-8 xl:col-span-9 space-y-5">
        <!-- Selected Student Banner -->
        <div
          v-if="currentStudent"
          class="p-5 rounded-2xl bg-surface border border-border shadow-xs space-y-4"
        >
          <div class="flex flex-col md:flex-row md:items-center justify-between gap-4">
            <div class="flex items-center gap-3.5">
              <div
                class="w-11 h-11 rounded-2xl bg-primary/10 border border-primary/20 flex items-center justify-center font-bold text-primary text-sm shrink-0 overflow-hidden"
              >
                <img
                  v-if="currentStudent.avatar_url && currentStudent.avatar_url !== DEFAULT_AVATAR_URL"
                  :src="currentStudent.avatar_url"
                  :alt="currentStudent.name"
                  class="w-full h-full object-cover"
                  referrerpolicy="no-referrer"
                />
                <span v-else>{{ (currentStudent.name || currentStudent.username || '?').charAt(0).toUpperCase() }}</span>
              </div>
              <div>
                <div class="flex items-center gap-2 flex-wrap">
                  <h3 class="font-display font-bold text-base text-text">
                    {{ currentStudent.name || currentStudent.username }}
                  </h3>
                  <span
                    class="px-2 py-0.5 rounded-full text-[0.65rem] font-extrabold bg-primary/10 text-primary border border-primary/20"
                  >
                    Level {{ currentStudent.level || 'A1' }}
                  </span>
                  <span class="text-xs text-text-muted">@{{ currentStudent.username }}</span>
                </div>
                <p class="text-xs text-text-muted mt-0.5">
                  Phases configured:
                  <span class="font-semibold text-text">{{ trail?.phases?.length || 0 }}</span>
                  <span v-if="trail?.cloned_from" class="ml-2 text-text-subtle">
                    • Cloned from @{{ trail.cloned_from }}
                  </span>
                </p>
              </div>
            </div>

            <!-- Per-Student Trail Page Unlock Toggle -->
            <div v-if="trail" class="flex items-center gap-2 shrink-0">
              <button
                type="button"
                @click="handleToggleTrailAccess"
                :disabled="isTogglingAccess"
                class="flex items-center gap-2 px-3.5 py-2 rounded-xl text-xs font-bold border transition-all cursor-pointer disabled:opacity-50"
                :class="
                  trail.is_unlocked_for_student
                    ? 'bg-success/10 text-success border-success/30 hover:bg-success/15'
                    : 'bg-primary text-white border-primary hover:bg-primary-hover shadow-xs'
                "
                :title="
                  trail.is_unlocked_for_student
                    ? 'Learning Trail page is visible to this student. Click to lock.'
                    : 'Unlock the Learning Trail page so this student can view and complete activities.'
                "
              >
                <Unlock v-if="trail.is_unlocked_for_student" class="w-3.5 h-3.5" />
                <Lock v-else class="w-3.5 h-3.5" />
                <span>
                  {{
                    isTogglingAccess
                      ? 'Updating...'
                      : trail.is_unlocked_for_student
                      ? 'Trail Unlocked for Student'
                      : 'Unlock Trail for Student'
                  }}
                </span>
              </button>
            </div>
          </div>

          <!-- Editable Trail Title & Teacher Notes + Contextual Actions -->
          <div v-if="trail" class="space-y-3 pt-3 border-t border-border/60">
            <div class="grid grid-cols-1 md:grid-cols-2 gap-2.5">
              <input
                v-model="trail.title"
                @input="scheduleAutoSave(650)"
                type="text"
                placeholder="Título da trilha (ex.: Trilha B1 Conversação)"
                class="w-full px-3 py-2 bg-bg border border-border rounded-xl text-xs font-semibold text-text focus:outline-none focus:border-primary"
              />
              <input
                v-model="trail.teacher_notes"
                @input="scheduleAutoSave(650)"
                type="text"
                placeholder="Orientações ou observações da professora..."
                class="w-full px-3 py-2 bg-bg border border-border rounded-xl text-xs text-text-muted focus:outline-none focus:border-primary"
              />
            </div>

            <div class="flex flex-wrap items-center justify-between gap-2">
              <div class="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  @click="handleAddPhase"
                  class="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl text-xs font-bold bg-primary text-white hover:bg-primary-hover shadow-xs transition-all cursor-pointer"
                >
                  <Plus class="w-3.5 h-3.5" />
                  <span>Nova Fase</span>
                </button>
                <button
                  type="button"
                  @click="openCloneModal('from_student')"
                  class="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl text-xs font-semibold bg-bg hover:bg-surface-hover border border-border text-text transition-all cursor-pointer"
                  title="Copiar fases e atividades de outro aluno"
                >
                  <Copy class="w-3.5 h-3.5 text-primary" />
                  <span>Copiar de aluno</span>
                </button>
                <button
                  type="button"
                  @click="openCloneModal('to_others')"
                  :disabled="!trail?.phases?.length"
                  class="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl text-xs font-semibold bg-bg hover:bg-surface-hover border border-border text-text transition-all disabled:opacity-50 cursor-pointer"
                  title="Clonar esta trilha para outros alunos"
                >
                  <Users class="w-3.5 h-3.5 text-primary" />
                  <span>Clonar para alunos</span>
                </button>
              </div>

              <button
                v-if="trail?.phases?.length"
                type="button"
                @click="handleClearTrail"
                class="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-xl text-xs font-semibold text-text-muted hover:text-destructive hover:bg-destructive/10 transition-colors cursor-pointer"
                title="Limpar todas as fases desta trilha"
              >
                <RotateCcw class="w-3.5 h-3.5" />
                <span>Limpar trilha</span>
              </button>
            </div>
          </div>
        </div>

        <!-- Loading State -->
        <div v-if="isLoadingTrail" class="py-16 text-center bg-surface border border-border rounded-2xl">
          <div class="w-8 h-8 border-2 border-primary/20 border-t-primary rounded-full animate-spin mx-auto mb-2"></div>
          <p class="text-xs font-bold text-text-muted">Loading student trail...</p>
        </div>

        <!-- Trail Phases List -->
        <div v-else-if="trail && trail.phases && trail.phases.length > 0" class="space-y-5">
          <div
            v-for="(phase, pIdx) in trail.phases"
            :key="phase.id || pIdx"
            class="bg-surface border border-border rounded-2xl overflow-hidden shadow-xs transition-all"
          >
            <!-- Phase Header -->
            <div
              class="p-4 md:p-5 border-b border-border bg-bg-secondary/40 flex flex-col md:flex-row md:items-center justify-between gap-4"
            >
              <div class="space-y-1 min-w-0 flex-1">
                <div class="flex items-center gap-2 flex-wrap">
                  <span
                    class="px-2 py-0.5 rounded-md text-[0.65rem] font-black uppercase tracking-wider bg-primary text-white shrink-0"
                  >
                    Phase {{ phase.number || pIdx + 1 }}
                  </span>
                  <input
                    v-model="phase.title"
                    @input="scheduleAutoSave(650)"
                    type="text"
                    placeholder="Phase title..."
                    class="font-display font-extrabold text-sm md:text-base text-text bg-transparent border-b border-transparent hover:border-border focus:border-primary focus:outline-none px-1 py-0.5 min-w-[220px] flex-1"
                  />
                  <span
                    class="px-2 py-0.5 rounded-full text-[0.62rem] font-bold uppercase tracking-wider border shrink-0"
                    :class="{
                      'bg-success/10 text-success border-success/25': phase.status === 'completed',
                      'bg-primary/10 text-primary border-primary/25': phase.status === 'active',
                      'bg-bg-secondary text-text-muted border-border': phase.status === 'locked',
                    }"
                  >
                    {{ phase.status }}
                  </span>
                </div>
                <input
                  v-model="phase.description"
                  @input="scheduleAutoSave(650)"
                  type="text"
                  placeholder="Phase description or learning objectives..."
                  class="w-full text-xs text-text-muted bg-transparent border-b border-transparent hover:border-border focus:border-primary focus:outline-none px-1"
                />
              </div>

              <!-- Phase Controls -->
              <div class="flex items-center gap-2.5 shrink-0">
                <div class="flex items-center gap-2 min-w-[96px]">
                  <div class="w-16 h-1.5 rounded-full bg-border/80 overflow-hidden">
                    <div
                      class="h-full rounded-full bg-primary transition-all duration-300"
                      :style="{
                        width: phase.steps.length
                          ? `${Math.round((phase.steps.filter((s) => s.is_completed).length / phase.steps.length) * 100)}%`
                          : '0%',
                      }"
                    />
                  </div>
                  <span class="text-[0.7rem] font-semibold text-text-muted tabular-nums">
                    {{ phase.steps.filter((s) => s.is_completed).length }}/{{ phase.steps.length }}
                  </span>
                </div>
                <button
                  type="button"
                  @click="openAddStepModal(phase.id)"
                  class="flex items-center gap-1 px-3 py-1.5 rounded-xl text-xs font-semibold bg-primary/10 hover:bg-primary/20 text-primary border border-primary/20 transition-all cursor-pointer"
                >
                  <Plus class="w-3.5 h-3.5" />
                  <span>Atividade</span>
                </button>
                <button
                  type="button"
                  @click="handleDeletePhase(pIdx)"
                  class="p-1.5 rounded-xl text-text-muted hover:text-destructive hover:bg-destructive/10 transition-colors cursor-pointer"
                  title="Excluir fase"
                >
                  <Trash2 class="w-3.5 h-3.5" />
                </button>
              </div>
            </div>

            <!-- Phase Steps & Exam Section -->
            <div class="p-4 md:p-5 space-y-3">
              <div
                v-if="phase.steps.length === 0"
                class="py-8 text-center border border-dashed border-border rounded-xl bg-bg-secondary/20"
              >
                <p class="text-xs text-text-muted">No activities added to this phase yet.</p>
                <button
                  type="button"
                  @click="openAddStepModal(phase.id)"
                  class="mt-2 text-xs font-bold text-primary hover:underline inline-flex items-center gap-1 cursor-pointer"
                >
                  <Plus class="w-3.5 h-3.5" />
                  <span>Add first activity</span>
                </button>
              </div>

              <!-- Activity Rows (Read-only live WebSocket status: Pending / Doing / Completed) -->
              <div
                v-for="(step, sIdx) in phase.steps"
                :key="step.id || sIdx"
                class="flex items-center justify-between p-3.5 rounded-xl border transition-all gap-3"
                :class="
                  getStepStatus(step) === 'completed'
                    ? 'bg-success/5 border-success/20'
                    : getStepStatus(step) === 'doing'
                    ? 'bg-primary/5 border-primary/30'
                    : 'bg-surface border-border hover:border-primary/30'
                "
              >
                <div class="flex items-center gap-3 min-w-0">
                  <!-- Read-only live status indicator -->
                  <div
                    class="w-5 h-5 rounded-full border flex items-center justify-center shrink-0"
                    :class="
                      getStepStatus(step) === 'completed'
                        ? 'bg-success border-success text-white'
                        : getStepStatus(step) === 'doing'
                        ? 'bg-primary/15 border-primary text-primary'
                        : 'bg-bg-secondary border-border text-text-muted'
                    "
                    :title="`Live student status: ${getStepStatus(step)}`"
                  >
                    <Check v-if="getStepStatus(step) === 'completed'" class="w-3 h-3" />
                    <span
                      v-else-if="getStepStatus(step) === 'doing'"
                      class="w-2 h-2 rounded-full bg-primary animate-pulse"
                    />
                    <span v-else class="w-1.5 h-1.5 rounded-full bg-text-muted/50" />
                  </div>

                  <div
                    class="w-8 h-8 rounded-lg flex items-center justify-center shrink-0 border bg-primary/10 text-primary border-primary/20"
                  >
                    <component :is="getCategoryMeta(step.category).icon" class="w-4 h-4" />
                  </div>

                  <div class="min-w-0">
                    <div class="flex items-center gap-2 flex-wrap">
                      <span class="text-xs font-bold text-text truncate">{{ step.title }}</span>
                      <span
                        class="px-1.5 py-0.2 rounded text-[0.6rem] font-bold uppercase tracking-wider bg-bg-secondary border border-border text-text-muted"
                      >
                        {{ getCategoryMeta(step.category).label }}
                      </span>
                      <span
                        v-if="step.intro_video_url"
                        class="px-1.5 py-0.2 rounded text-[0.6rem] font-bold uppercase tracking-wider bg-primary/15 border border-primary/30 text-primary inline-flex items-center gap-1"
                        title="Esta atividade exibe um vídeo de dica da Teacher Taty antes de abrir"
                      >
                        <Video class="w-2.5 h-2.5" /> Vídeo Dica
                      </span>
                    </div>
                    <p v-if="step.description" class="text-[0.7rem] text-text-muted truncate mt-0.5">
                      {{ step.description }}
                    </p>
                  </div>
                </div>

                <!-- Read-only Live Status Pill & Admin Edit/Remove Actions -->
                <div class="flex items-center gap-2 shrink-0">
                  <span
                    class="text-[0.62rem] font-bold uppercase px-2.5 py-0.5 rounded-full border inline-flex items-center gap-1.5"
                    :class="
                      getStepStatus(step) === 'completed'
                        ? 'bg-success/10 text-success border-success/25'
                        : getStepStatus(step) === 'doing'
                        ? 'bg-primary/10 text-primary border-primary/25'
                        : 'bg-bg-secondary text-text-muted border-border'
                    "
                  >
                    <span
                      v-if="getStepStatus(step) === 'doing'"
                      class="w-1.5 h-1.5 rounded-full bg-primary animate-pulse"
                    />
                    <span>
                      {{
                        getStepStatus(step) === 'completed'
                          ? 'Completed'
                          : getStepStatus(step) === 'doing'
                          ? 'Doing'
                          : 'Pending'
                      }}
                    </span>
                  </span>

                  <button
                    type="button"
                    @click="openEditStepModal(phase.id, step)"
                    class="p-1.5 rounded-lg text-text-muted hover:text-primary hover:bg-primary/10 transition-colors cursor-pointer"
                    title="Edit activity"
                  >
                    <Edit2 class="w-3.5 h-3.5" />
                  </button>

                  <button
                    type="button"
                    @click="handleDeleteStep(phase, sIdx)"
                    class="p-1.5 rounded-lg text-text-muted hover:text-destructive hover:bg-destructive/10 transition-colors cursor-pointer"
                    title="Remove activity"
                  >
                    <Trash2 class="w-3.5 h-3.5" />
                  </button>
                </div>
              </div>

              <!-- Phase Exam Card (Generate Exam -> View in Exams Tab -> Unlock Exam) -->
              <div class="mt-4 p-4 rounded-xl border border-border bg-bg-secondary/40">
                <div class="flex flex-col md:flex-row md:items-center justify-between gap-4">
                  <div class="flex items-center gap-3">
                    <div
                      class="w-10 h-10 rounded-xl bg-primary/10 border border-primary/20 flex items-center justify-center text-primary shrink-0"
                    >
                      <Award class="w-5 h-5" />
                    </div>
                    <div>
                      <div class="flex items-center gap-2 flex-wrap">
                        <h4 class="text-xs font-extrabold text-text uppercase tracking-wider">
                          Phase {{ phase.number }} Exam
                        </h4>
                        <span
                          class="px-2 py-0.5 rounded-full text-[0.6rem] font-bold uppercase border"
                          :class="
                            phase.boss_fight?.is_completed
                              ? 'bg-success/10 text-success border-success/25'
                              : phase.boss_fight?.is_unlocked
                              ? 'bg-primary/10 text-primary border-primary/25'
                              : phase.boss_fight?.exam_generated
                              ? 'bg-bg-secondary text-text border-border'
                              : 'bg-surface text-text-muted border-border'
                          "
                        >
                          {{
                            phase.boss_fight?.is_completed
                              ? 'Completed'
                              : phase.boss_fight?.is_unlocked
                              ? 'Unlocked for Student'
                              : phase.boss_fight?.exam_generated
                              ? 'Generated • Ready for Review'
                              : 'Not Generated Yet'
                          }}
                        </span>
                      </div>
                      <p class="text-[0.7rem] text-text-muted mt-0.5">
                        Generated from the activities in this Learning Trail and the student's completed level activities.
                      </p>
                    </div>
                  </div>

                  <!-- Phase Exam Action Buttons -->
                  <div class="flex flex-wrap items-center gap-2 shrink-0">
                    <div class="text-right mr-2 hidden sm:block">
                      <span class="text-[0.62rem] text-text-muted block">Passing score</span>
                      <span class="text-xs font-bold text-text">
                        {{ phase.boss_fight?.min_score || 7.0 }} / 10
                      </span>
                    </div>

                    <!-- 1. If Exam is Completed -->
                    <template v-if="phase.boss_fight?.is_completed">
                      <span class="flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-success/10 border border-success/25 text-xs font-bold text-success">
                        <Trophy class="w-3.5 h-3.5" />
                        <span>Passed ({{ phase.boss_fight?.score ?? '10' }}/10)</span>
                      </span>
                      <button
                        type="button"
                        @click="handleViewInExamsTab"
                        class="flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-bold bg-surface hover:bg-surface-hover border border-border text-text transition-all cursor-pointer"
                      >
                        <ExternalLink class="w-3.5 h-3.5 text-primary" />
                        <span>View in Exams Tab</span>
                      </button>
                    </template>

                    <!-- 2. Before Exam is Generated: Show Generate Exam -->
                    <template v-else-if="!phase.boss_fight?.exam_generated">
                      <button
                        type="button"
                        @click="handleGeneratePhaseExam(phase)"
                        :disabled="generatingPhaseId === phase.id || phase.steps.length === 0"
                        class="flex items-center gap-1.5 px-3.5 py-2 rounded-xl text-xs font-bold bg-primary text-white hover:bg-primary-hover shadow-xs transition-all disabled:opacity-50 cursor-pointer"
                        title="Generate exam based on this trail and completed level activities"
                      >
                        <Sparkles class="w-3.5 h-3.5" :class="generatingPhaseId === phase.id ? 'animate-spin' : ''" />
                        <span>{{ generatingPhaseId === phase.id ? 'Generating Exam...' : 'Generate Exam' }}</span>
                      </button>
                    </template>

                    <!-- 3. After Exam is Generated: Show View in Exams Tab, Regenerate, and Unlock Exam -->
                    <template v-else>
                      <button
                        type="button"
                        @click="handleViewInExamsTab"
                        class="flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-bold bg-surface hover:bg-surface-hover border border-border text-text transition-all cursor-pointer"
                        title="Inspect and edit the generated exam in the Exams tab"
                      >
                        <ExternalLink class="w-3.5 h-3.5 text-primary" />
                        <span>View in Exams Tab</span>
                      </button>

                      <button
                        type="button"
                        @click="handleGeneratePhaseExam(phase)"
                        :disabled="generatingPhaseId === phase.id"
                        class="flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-bold bg-surface hover:bg-surface-hover border border-border text-text-muted hover:text-text transition-all disabled:opacity-50 cursor-pointer"
                        title="Regenerate exam with updated trail activities"
                      >
                        <Sparkles class="w-3.5 h-3.5" :class="generatingPhaseId === phase.id ? 'animate-spin text-primary' : ''" />
                        <span>{{ generatingPhaseId === phase.id ? 'Regenerating...' : 'Regenerate' }}</span>
                      </button>

                      <button
                        v-if="!phase.boss_fight?.is_unlocked"
                        type="button"
                        @click="handleUnlockBoss(phase)"
                        :disabled="unlockingPhaseId === phase.id"
                        class="flex items-center gap-1.5 px-3.5 py-1.5 rounded-xl text-xs font-bold bg-primary text-white hover:bg-primary-hover shadow-xs transition-all disabled:opacity-50 cursor-pointer"
                      >
                        <Unlock class="w-3.5 h-3.5" />
                        <span>{{ unlockingPhaseId === phase.id ? 'Unlocking...' : 'Unlock Exam' }}</span>
                      </button>
                    </template>
                  </div>
                </div>
              </div>
            </div>
          </div>
        </div>

        <!-- Empty State (No Hardcoded Trails) -->
        <div v-else class="p-12 text-center bg-surface border border-border rounded-2xl space-y-4">
          <div class="w-12 h-12 rounded-2xl bg-primary/10 border border-primary/20 text-primary flex items-center justify-center mx-auto">
            <Compass class="w-6 h-6" />
          </div>
          <div class="space-y-1 max-w-md mx-auto">
            <h3 class="font-bold text-text text-base">No custom learning trail configured yet</h3>
            <p class="text-xs text-text-muted leading-relaxed">
              Start building a custom phase for
              <strong class="text-text">{{ currentStudent?.name || currentStudent?.username || 'this student' }}</strong>
              from scratch, or copy phases and activities from another student's trail and edit as needed.
            </p>
          </div>
          <div class="flex flex-wrap justify-center gap-2.5 pt-1">
            <button
              type="button"
              @click="handleAddPhase"
              class="px-4 py-2 rounded-xl text-xs font-bold bg-primary text-white hover:bg-primary-hover shadow-xs transition-all inline-flex items-center gap-1.5 cursor-pointer"
            >
              <Plus class="w-4 h-4" />
              <span>Create First Phase</span>
            </button>
            <button
              type="button"
              @click="openCloneModal('from_student')"
              class="px-4 py-2 rounded-xl text-xs font-bold bg-surface hover:bg-surface-hover border border-border text-text transition-all inline-flex items-center gap-1.5 cursor-pointer"
            >
              <Copy class="w-4 h-4 text-primary" />
              <span>Copy from Another Student</span>
            </button>
          </div>
        </div>
      </div>
    </div>

    <!-- MODAL 1: Add / Edit Phase Activity -->
    <Teleport to="body">
      <div v-if="isStepModalOpen" class="fixed inset-0 z-[99999] overflow-y-auto" role="dialog" aria-modal="true">
        <div class="fixed inset-0 bg-black/60 backdrop-blur-xs transition-opacity" @click="isStepModalOpen = false"></div>

        <div class="flex min-h-full items-center justify-center p-4 sm:p-6 text-center">
          <div
            class="relative w-full max-w-xl transform overflow-visible rounded-3xl bg-surface border border-border p-6 text-left shadow-2xl transition-all sm:my-8 space-y-4 animate-in fade-in zoom-in-95 duration-150 max-h-[90vh] overflow-y-auto"
            @click.stop
          >
            <div class="flex items-center justify-between pb-3 border-b border-border">
              <h3 class="text-sm font-black text-text">
                {{ isEditingStep ? 'Edit Phase Activity' : 'Add Activity to Phase' }}
              </h3>
              <button
                type="button"
                @click="isStepModalOpen = false"
                class="p-1.5 rounded-xl text-text-muted hover:text-text hover:bg-surface-hover transition-colors cursor-pointer"
              >
                <X class="w-4 h-4" />
              </button>
            </div>

            <!-- Category -->
            <div class="space-y-1.5">
              <label class="text-xs font-bold text-text">Activity Category</label>
              <select
                v-model="newStepCategory"
                @change="handleCategoryChange"
                class="w-full px-3 py-2 bg-bg-secondary border border-border rounded-xl text-xs font-semibold text-text focus:outline-none focus:border-primary cursor-pointer"
              >
                <option v-for="c in CATEGORIES" :key="c.id" :value="c.id">
                  {{ c.label }}
                </option>
              </select>
            </div>

            <!-- Title with Catalog Search Autocomplete -->
            <div class="space-y-1.5 relative">
              <div class="flex items-center justify-between">
                <label class="text-xs font-bold text-text">Activity Title</label>
                <span v-if="isSearchingCatalog" class="text-[0.65rem] text-primary flex items-center gap-1">
                  <Loader2 class="w-3 h-3 animate-spin" /> Searching catalog...
                </span>
              </div>

              <div class="relative">
                <input
                  v-model="newStepTitle"
                  type="text"
                  @input="handleTitleInput"
                  placeholder="Type activity title to search catalog or enter custom..."
                  class="w-full px-3 py-2 bg-bg-secondary border border-border rounded-xl text-xs font-semibold text-text focus:outline-none focus:border-primary"
                />
                <button
                  v-if="catalogSuggestions.length > 0"
                  type="button"
                  @click="showSuggestions = !showSuggestions"
                  class="absolute right-2.5 top-1/2 -translate-y-1/2 text-text-muted hover:text-text cursor-pointer"
                >
                  <ChevronDown class="w-4 h-4" />
                </button>
              </div>

              <!-- Autocomplete Suggestions Dropdown -->
              <div
                v-if="showSuggestions && catalogSuggestions.length > 0"
                class="absolute left-0 right-0 top-full mt-1 bg-surface border border-border rounded-xl shadow-2xl max-h-52 overflow-y-auto z-[10000] divide-y divide-border/50"
              >
                <button
                  v-for="sug in catalogSuggestions"
                  :key="sug.id || sug.title"
                  type="button"
                  @click="handleSelectSuggestion(sug)"
                  class="w-full px-3 py-2.5 text-left hover:bg-surface-hover flex items-center justify-between gap-3 text-xs transition-colors cursor-pointer"
                >
                  <div class="min-w-0">
                    <span class="font-semibold text-text block truncate">{{ sug.title }}</span>
                    <span class="text-[0.65rem] text-text-muted uppercase">{{ sug.category }}</span>
                  </div>
                  <span class="px-1.5 py-0.5 rounded text-[0.6rem] font-bold bg-primary/10 text-primary shrink-0">
                    {{ sug.level }}
                  </span>
                </button>
              </div>
            </div>

            <!-- Teacher Instructions (Optional) -->
            <div class="space-y-1.5">
              <label class="text-xs font-bold text-text">Teacher Instructions (Optional)</label>
              <textarea
                v-model="newStepDescription"
                rows="2"
                placeholder="e.g. Complete the exercises and practice the target vocabulary..."
                class="w-full px-3 py-2 bg-bg-secondary border border-border rounded-xl text-xs text-text focus:outline-none focus:border-primary resize-none"
              ></textarea>
            </div>

            <!-- Teacher Taty Intro Video (Exibido ANTES do modal da atividade para o aluno) -->
            <div class="p-3.5 rounded-2xl bg-bg-secondary/60 border border-border space-y-3">
              <div class="flex items-center justify-between gap-2 flex-wrap">
                <div class="flex items-center gap-2">
                  <Video class="w-4 h-4 text-primary" />
                  <span class="text-xs font-extrabold text-text">Vídeo de Dica da Teacher Taty (Opcional)</span>
                </div>
                <select
                  v-model="newStepIntroVideoLanguage"
                  class="px-2.5 py-1 rounded-lg bg-surface border border-border text-[0.68rem] font-bold text-text cursor-pointer"
                >
                  <option value="mixed">Misturado (PT + EN)</option>
                  <option value="pt">Português (PT)</option>
                  <option value="en">Inglês (EN)</option>
                </select>
              </div>

              <div class="space-y-1.5">
                <div class="flex items-center justify-between gap-2">
                  <label class="text-[0.7rem] font-bold text-text-muted">Roteiro / Legenda da dica (opcional — ajuda na gravação)</label>
                  <button
                    type="button"
                    @click="handleSuggestIntroScript"
                    :disabled="isSuggestingVideoScript"
                    class="text-[0.68rem] font-bold text-primary hover:underline inline-flex items-center gap-1 disabled:opacity-50 cursor-pointer"
                  >
                    <Loader2 v-if="isSuggestingVideoScript" class="w-3 h-3 animate-spin" />
                    <Wand2 v-else class="w-3 h-3" />
                    <span>{{ isSuggestingVideoScript ? 'Sugerindo...' : 'Sugerir roteiro com IA' }}</span>
                  </button>
                </div>
                <textarea
                  v-model="newStepIntroVideoScript"
                  rows="3"
                  placeholder="Ex.: Oi! Antes de começar Present Simple, lembra de colocar o 'S' no verbo quando falar de he, she ou it. You've got this!"
                  class="w-full px-3 py-2 bg-surface border border-border rounded-xl text-xs text-text focus:outline-none focus:border-primary resize-none"
                ></textarea>
              </div>

              <div class="flex flex-wrap items-center gap-2">
                <!-- Gravar pela câmera (sempre disponível!) -->
                <button
                  v-if="!isRecordingStepVideo"
                  type="button"
                  @click="startStepCameraRecording"
                  :disabled="isUploadingManualStepVideo || isGeneratingStepVideo"
                  class="px-3.5 py-2 rounded-xl text-xs font-bold bg-primary text-white hover:bg-primary-hover transition-all inline-flex items-center gap-1.5 disabled:opacity-50 cursor-pointer"
                >
                  <Camera class="w-3.5 h-3.5" />
                  <span>Gravar pela Câmera</span>
                </button>

                <button
                  v-else
                  type="button"
                  @click="stopStepCameraRecording"
                  class="px-3.5 py-2 rounded-xl text-xs font-bold bg-red-600 text-white hover:bg-red-700 transition-all inline-flex items-center gap-1.5 animate-pulse cursor-pointer"
                >
                  <Square class="w-3.5 h-3.5" />
                  <span>Parar e Salvar ({{ stepVideoRecordSeconds }}s / 60s)</span>
                </button>

                <!-- Subir vídeo do dispositivo -->
                <input
                  ref="manualStepVideoInputEl"
                  type="file"
                  accept="video/mp4,video/webm,video/quicktime,.mp4,.webm,.mov"
                  class="hidden"
                  @change="handleUploadManualStepVideo"
                />
                <button
                  type="button"
                  @click="manualStepVideoInputEl?.click()"
                  :disabled="isUploadingManualStepVideo || isRecordingStepVideo || isGeneratingStepVideo"
                  class="px-3 py-2 rounded-xl text-xs font-bold bg-surface hover:bg-surface-hover border border-border text-text transition-all inline-flex items-center gap-1.5 disabled:opacity-50 cursor-pointer"
                >
                  <Loader2 v-if="isUploadingManualStepVideo" class="w-3.5 h-3.5 animate-spin text-primary" />
                  <Upload v-else class="w-3.5 h-3.5 text-primary" />
                  <span>{{ isUploadingManualStepVideo ? 'Enviando...' : 'Subir vídeo' }}</span>
                </button>

                <!-- Botão HeyGen (só aparece quando configurado e ativado em Agente -> Conexões) -->
                <button
                  v-if="heygenReady"
                  type="button"
                  @click="handleGenerateIntroVideo"
                  :disabled="isGeneratingStepVideo || isUploadingManualStepVideo || isRecordingStepVideo"
                  class="px-3.5 py-2 rounded-xl text-xs font-bold bg-fuchsia-600 text-white hover:bg-fuchsia-700 transition-all inline-flex items-center gap-1.5 disabled:opacity-50 cursor-pointer"
                >
                  <Loader2 v-if="isGeneratingStepVideo" class="w-3.5 h-3.5 animate-spin" />
                  <Sparkles v-else class="w-3.5 h-3.5" />
                  <span>{{ isGeneratingStepVideo ? 'Gerando no HeyGen...' : 'Gerar via HeyGen' }}</span>
                </button>

                <button
                  v-if="newStepIntroVideoUrl && !isRecordingStepVideo"
                  type="button"
                  @click="handleRemoveStepVideo"
                  class="ml-auto px-2.5 py-1.5 rounded-lg text-[0.68rem] font-bold text-destructive hover:bg-destructive/10 transition-colors cursor-pointer"
                >
                  Remover vídeo
                </button>
              </div>

              <p v-if="!heygenReady" class="text-[0.65rem] text-text-muted">
                Gravação manual ativa (salva no Cloudinary). Se quiser gerar vídeos com avatar automaticamente no futuro, configure o <strong>HeyGen</strong> em <strong>Agente → Conexões</strong>.
              </p>

              <!-- Preview ao vivo da câmera durante gravação -->
              <div v-if="isRecordingStepVideo" class="relative rounded-xl overflow-hidden bg-black border border-red-500/50">
                <video
                  ref="stepCameraPreviewEl"
                  muted
                  autoplay
                  playsinline
                  class="w-full max-h-56 object-cover mx-auto"
                ></video>
                <span class="absolute top-2.5 left-2.5 px-2 py-0.5 rounded-full bg-red-600 text-white text-[0.62rem] font-black uppercase">
                  REC · {{ stepVideoRecordSeconds }}s
                </span>
              </div>

              <!-- Preview do vídeo salvo -->
              <div v-else-if="newStepIntroVideoUrl" class="space-y-1.5 pt-1">
                <div class="rounded-xl overflow-hidden bg-black border border-border">
                  <video
                    :key="newStepIntroVideoUrl"
                    :src="newStepIntroVideoUrl"
                    controls
                    playsinline
                    class="w-full max-h-48 object-contain mx-auto"
                  ></video>
                </div>
                <p class="text-[0.65rem] text-emerald-500 font-semibold">
                  Vídeo pronto e hospedado! Ao salvar esta etapa, ele abrirá automaticamente antes da atividade do aluno.
                </p>
              </div>
            </div>

            <!-- Modal Actions -->
            <div class="flex items-center justify-end gap-2 pt-2 border-t border-border">
              <button
                type="button"
                @click="isStepModalOpen = false"
                class="px-3.5 py-2 rounded-xl text-xs font-bold text-text-muted hover:bg-surface-hover transition-colors cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="button"
                @click="handleSaveStep"
                class="px-4 py-2 rounded-xl text-xs font-bold bg-primary text-white hover:bg-primary-hover shadow-xs transition-all cursor-pointer"
              >
                {{ isEditingStep ? 'Save Changes' : 'Add Activity' }}
              </button>
            </div>
          </div>
        </div>
      </div>
    </Teleport>

    <!-- MODAL 2: Clone / Copy Learning Trail (Select Phases, Activities & Target Students) -->
    <Teleport to="body">
      <div v-if="isCloneModalOpen" class="fixed inset-0 z-[99999] overflow-y-auto" role="dialog" aria-modal="true">
        <div class="fixed inset-0 bg-black/60 backdrop-blur-xs transition-opacity" @click="isCloneModalOpen = false"></div>

        <div class="flex min-h-full items-center justify-center p-4 sm:p-6">
          <div
            class="relative w-full max-w-2xl rounded-3xl bg-surface border border-border p-6 text-left shadow-2xl space-y-5 max-h-[90vh] flex flex-col animate-in fade-in zoom-in-95 duration-150"
            @click.stop
          >
            <!-- Modal Header -->
            <div class="flex items-center justify-between pb-3 border-b border-border shrink-0">
              <div class="flex items-center gap-2.5">
                <div class="w-9 h-9 rounded-xl bg-primary/10 text-primary flex items-center justify-center">
                  <Copy class="w-4 h-4" />
                </div>
                <div>
                  <h3 class="text-sm font-black text-text">
                    {{
                      cloneDirection === 'to_others'
                        ? `Clone @${selectedUsername}'s Trail to Other Students`
                        : `Copy Trail from Another Student to @${selectedUsername}`
                    }}
                  </h3>
                  <p class="text-[0.68rem] text-text-muted">
                    Select exactly which phases and activities you want to copy, then edit freely per student.
                  </p>
                </div>
              </div>
              <button
                type="button"
                @click="isCloneModalOpen = false"
                class="p-1.5 rounded-xl text-text-muted hover:text-text hover:bg-surface-hover transition-colors cursor-pointer"
              >
                <X class="w-4 h-4" />
              </button>
            </div>

            <!-- Mode Switcher -->
            <div class="flex items-center justify-between gap-3 bg-bg-secondary/50 p-2.5 rounded-xl border border-border shrink-0">
              <div class="flex items-center gap-2">
                <button
                  type="button"
                  @click="openCloneModal('to_others')"
                  class="px-3 py-1.5 rounded-lg text-xs font-bold transition-all cursor-pointer"
                  :class="
                    cloneDirection === 'to_others'
                      ? 'bg-primary text-white shadow-2xs'
                      : 'text-text-muted hover:text-text'
                  "
                >
                  Clone Current to Others
                </button>
                <button
                  type="button"
                  @click="openCloneModal('from_student')"
                  class="px-3 py-1.5 rounded-lg text-xs font-bold transition-all cursor-pointer"
                  :class="
                    cloneDirection === 'from_student'
                      ? 'bg-primary text-white shadow-2xs'
                      : 'text-text-muted hover:text-text'
                  "
                >
                  Copy from Another Student
                </button>
              </div>

              <!-- Replace vs Append -->
              <div class="flex items-center gap-1.5 text-xs">
                <span class="text-text-muted font-semibold">Mode:</span>
                <select
                  v-model="cloneMode"
                  class="px-2.5 py-1 bg-surface border border-border rounded-lg text-xs font-bold text-text focus:outline-none focus:border-primary cursor-pointer"
                >
                  <option value="replace">Replace target trail</option>
                  <option value="append">Append to target trail</option>
                </select>
              </div>
            </div>

            <!-- Scrollable Body -->
            <div class="flex-1 min-h-0 overflow-y-auto space-y-5 pr-1 custom-scrollbar">
              <!-- Source Student Selector (when copying from another student) -->
              <div v-if="cloneDirection === 'from_student'" class="space-y-1.5">
                <label class="text-xs font-bold text-text">Select Source Student</label>
                <select
                  v-model="selectedSourceUsername"
                  class="w-full px-3 py-2 bg-bg-secondary border border-border rounded-xl text-xs font-semibold text-text focus:outline-none focus:border-primary cursor-pointer"
                >
                  <option v-for="s in otherStudents" :key="s.username" :value="s.username">
                    {{ s.name || s.username }} (@{{ s.username }} — Level {{ s.level || 'A1' }})
                  </option>
                </select>
              </div>

              <!-- 1. Select Phases & Activities to Copy -->
              <div class="space-y-2.5">
                <div class="flex items-center justify-between">
                  <label class="text-xs font-bold uppercase tracking-wider text-text-muted">
                    1. Choose Phases &amp; Activities to Copy
                  </label>
                  <button
                    v-if="activeCloneSourceTrail?.phases?.length"
                    type="button"
                    @click="selectAllPhasesAndStepsFrom(activeCloneSourceTrail)"
                    class="text-[0.68rem] font-bold text-primary hover:underline cursor-pointer"
                  >
                    Select All
                  </button>
                </div>

                <div v-if="isLoadingSourcePreview" class="p-6 text-center text-xs text-text-muted bg-bg-secondary/30 rounded-xl border border-border">
                  Loading source student trail...
                </div>

                <div
                  v-else-if="!activeCloneSourceTrail?.phases?.length"
                  class="p-6 text-center text-xs text-text-muted bg-bg-secondary/30 rounded-xl border border-border"
                >
                  This source student does not have any phases configured yet.
                </div>

                <div v-else class="space-y-2.5">
                  <div
                    v-for="ph in activeCloneSourceTrail.phases"
                    :key="ph.id"
                    class="rounded-xl border border-border bg-bg-secondary/20 p-3.5 space-y-2.5"
                  >
                    <label class="flex items-center justify-between gap-2 cursor-pointer select-none">
                      <div class="flex items-center gap-2.5">
                        <input
                          type="checkbox"
                          :checked="selectedClonePhaseIds.includes(ph.id)"
                          @change="togglePhaseInClone(ph)"
                          class="rounded text-primary focus:ring-primary"
                        />
                        <span class="text-xs font-bold text-text">
                          Phase {{ ph.number }}: {{ ph.title }}
                        </span>
                      </div>
                      <span class="text-[0.65rem] text-text-muted font-semibold">
                        {{ ph.steps?.length || 0 }} activities
                      </span>
                    </label>

                    <!-- Individual Activities Checkboxes -->
                    <div v-if="ph.steps && ph.steps.length > 0" class="pl-6 space-y-1.5 border-l border-border ml-2">
                      <label
                        v-for="st in ph.steps"
                        :key="st.id"
                        class="flex items-center justify-between gap-2 text-xs py-1 px-2 rounded-lg hover:bg-surface cursor-pointer select-none"
                      >
                        <div class="flex items-center gap-2 min-w-0">
                          <input
                            type="checkbox"
                            :checked="selectedCloneStepIds.includes(st.id)"
                            @change="toggleStepInClone(ph, st.id)"
                            class="rounded text-primary focus:ring-primary"
                          />
                          <span class="truncate text-text">{{ st.title }}</span>
                        </div>
                        <span class="text-[0.6rem] uppercase font-bold px-1.5 py-0.2 rounded bg-surface border border-border text-text-muted shrink-0">
                          {{ getCategoryMeta(st.category).label }}
                        </span>
                      </label>
                    </div>
                  </div>
                </div>
              </div>

              <!-- 2. Select Target Students (when cloning current trail to others) -->
              <div v-if="cloneDirection === 'to_others'" class="space-y-2.5">
                <div class="flex items-center justify-between">
                  <label class="text-xs font-bold uppercase tracking-wider text-text-muted">
                    2. Select Target Students ({{ selectedTargetUsernames.length }} selected)
                  </label>
                  <button
                    type="button"
                    @click="toggleAllCloneTargets"
                    class="text-[0.68rem] font-bold text-primary hover:underline cursor-pointer"
                  >
                    Toggle All Visible
                  </button>
                </div>

                <div class="flex flex-col sm:flex-row gap-2">
                  <div class="relative flex-1">
                    <Search class="w-3.5 h-3.5 text-text-muted absolute left-3 top-1/2 -translate-y-1/2" />
                    <input
                      v-model="cloneTargetSearch"
                      type="text"
                      placeholder="Filter target students..."
                      class="w-full pl-8 pr-3 py-1.5 bg-bg-secondary border border-border rounded-xl text-xs text-text focus:outline-none focus:border-primary"
                    />
                  </div>
                  <div class="flex items-center gap-1">
                    <button
                      v-for="lvl in ['ALL', 'A1', 'A2', 'B1', 'B2', 'C1']"
                      :key="lvl"
                      type="button"
                      @click="cloneTargetLevel = lvl"
                      class="px-2 py-1 rounded-lg text-[0.65rem] font-bold border cursor-pointer"
                      :class="
                        cloneTargetLevel === lvl
                          ? 'bg-primary text-white border-primary'
                          : 'bg-surface border-border text-text-muted hover:text-text'
                      "
                    >
                      {{ lvl === 'ALL' ? 'All' : lvl }}
                    </button>
                  </div>
                </div>

                <div class="grid grid-cols-1 sm:grid-cols-2 gap-1.5 max-h-48 overflow-y-auto p-1 custom-scrollbar">
                  <label
                    v-for="stu in filteredCloneTargetStudents"
                    :key="stu.username"
                    class="flex items-center justify-between p-2 rounded-xl border cursor-pointer select-none transition-colors"
                    :class="
                      selectedTargetUsernames.includes(stu.username)
                        ? 'bg-primary/10 border-primary text-text'
                        : 'bg-surface border-border hover:bg-surface-hover text-text'
                    "
                  >
                    <div class="flex items-center gap-2 min-w-0">
                      <input
                        type="checkbox"
                        :value="stu.username"
                        v-model="selectedTargetUsernames"
                        class="rounded text-primary focus:ring-primary"
                      />
                      <div class="min-w-0">
                        <div class="text-xs font-bold truncate">{{ stu.name || stu.username }}</div>
                        <div class="text-[0.62rem] text-text-muted truncate">@{{ stu.username }}</div>
                      </div>
                    </div>
                    <span class="text-[0.6rem] font-bold px-1.5 py-0.5 rounded bg-bg-secondary border border-border text-text-muted shrink-0">
                      {{ stu.level || 'A1' }}
                    </span>
                  </label>
                </div>
              </div>
            </div>

            <!-- Modal Footer -->
            <div class="flex items-center justify-end gap-2.5 pt-3 border-t border-border shrink-0">
              <button
                type="button"
                @click="isCloneModalOpen = false"
                class="px-4 py-2 rounded-xl text-xs font-bold text-text-muted hover:bg-surface-hover transition-colors cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="button"
                @click="handleExecuteClone"
                :disabled="isCloning || selectedClonePhaseIds.length === 0 || (cloneDirection === 'to_others' && selectedTargetUsernames.length === 0)"
                class="px-4 py-2 rounded-xl text-xs font-bold bg-primary text-white hover:bg-primary-hover shadow-xs transition-all inline-flex items-center gap-1.5 disabled:opacity-50 cursor-pointer"
              >
                <Copy class="w-3.5 h-3.5" />
                <span>
                  {{
                    isCloning
                      ? 'Copying...'
                      : cloneDirection === 'to_others'
                      ? `Clone to ${selectedTargetUsernames.length} Student(s)`
                      : `Copy Selected to @${selectedUsername}`
                  }}
                </span>
              </button>
            </div>
          </div>
        </div>
      </div>
    </Teleport>
  </div>
</template>
