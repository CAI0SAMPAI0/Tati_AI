<script setup lang="ts">
import { ref, computed, onMounted, onUnmounted } from 'vue';
import { useRouter } from 'vue-router';
import {
  Layers,
  Plus,
  Trash2,
  PenLine,
  Eye,
  EyeOff,
  Play,
  FileBox,
  Sparkles,
  Image as ImageIcon,
  Film,
  Upload,
  CheckSquare,
  Square,
  CheckCircle2,
  Compass,
  BookOpen,
  MessageSquare,
  GraduationCap,
  Award,
  Crown,
  ChevronRight,
  ChevronLeft,
  RotateCw,
  X,
  Lock,
} from 'lucide-vue-next';
import { apiGet, apiPost, apiPut, apiDelete, apiUpload } from '@/api/client';
import StudentTargetPicker from './StudentTargetPicker.vue';
import {
  LEVEL_FILTER_OPTIONS,
  hasLevelSelected,
  matchesTargetLevelFilter,
  toggleMultiSelectLevel,
} from '@/constants/levels';
import { useToast } from '@/composables/useToast';
import { useBodyScrollLock } from '@/composables/useBodyScrollLock';
import { peekActivityCache, setActivityCache, removeActivityCache, TTL_1_DAY_MS } from '@/utils/activityCache';
import { resolveFlashcardMedia } from '@/utils/flashcardMedia';
import { generateFlashcardImagesViaColab } from '@/utils/colabFlashcardImages';

export interface Flashcard {
  front: string;
  explanation?: string;
  back?: string;
  image_url?: string;
  video_url?: string;
  image_prompt?: string;
}

export interface FlashcardDeck {
  id: string;
  title: string;
  description?: string;
  card_count?: number;
  level?: string;
  levels?: string[];
  is_published?: boolean;
  colab_images_status?: string;
  target_students?: string[];
  flashcards?: Flashcard[];
}

const CEFR_LEVELS_METADATA = [
  { code: 'A1', label: 'Beginner', desc: 'Basic phrases & everyday expressions', icon: Compass, color: 'text-emerald-500', bgColor: 'bg-emerald-500/10', borderColor: 'border-emerald-500/20' },
  { code: 'A2', label: 'Elementary', desc: 'Simple routine daily exchanges', icon: BookOpen, color: 'text-sky-500', bgColor: 'bg-sky-500/10', borderColor: 'border-sky-500/20' },
  { code: 'B1', label: 'Intermediate', desc: 'Work, travel & leisure topics', icon: MessageSquare, color: 'text-blue-500', bgColor: 'bg-blue-500/10', borderColor: 'border-blue-500/20' },
  { code: 'B2', label: 'Upper Intermediate', desc: 'Complex ideas & discussion', icon: GraduationCap, color: 'text-violet-500', bgColor: 'bg-violet-500/10', borderColor: 'border-violet-500/20' },
  { code: 'C1', label: 'Advanced', desc: 'Nuanced & fluent expression', icon: Award, color: 'text-purple-500', bgColor: 'bg-purple-500/10', borderColor: 'border-purple-500/20' },
  { code: 'C2', label: 'Mastery', desc: 'Near-native precision', icon: Crown, color: 'text-amber-500', bgColor: 'bg-amber-500/10', borderColor: 'border-amber-500/20' },
];

const router = useRouter();
const toast = useToast();

const decks = ref<FlashcardDeck[]>([]);
const isLoading = ref(true);
const filterLevel = ref('all');
const selectedDeckIds = ref<string[]>([]);
const isBulkProcessing = ref(false);

const isModalOpen = ref(false);
useBodyScrollLock(isModalOpen);
const editingDeck = ref<FlashcardDeck | null>(null);
const activeStep = ref<1 | 2>(1);
const isSaving = ref(false);
const isGenerating = ref(false);
const showAiGen = ref(false);
const generatingColabCardMap = ref<Record<number, boolean>>({});
const uploadingMediaMap = ref<Record<string, boolean>>({});
const isGeneratingAllColabImages = ref(false);

const formData = ref<{
  title: string;
  description: string;
  card_count: number;
  level: string;
  levels: string[];
  ai_theme: string;
  ai_with_images: boolean;
  target_students: string[];
  flashcards: Flashcard[];
}>({
  title: '',
  description: '',
  card_count: 10,
  level: 'all',
  levels: [],
  ai_theme: '',
  ai_with_images: true,
  target_students: [],
  flashcards: [],
});

const filteredDecks = computed(() => {
  return decks.value.filter((d) =>
    matchesTargetLevelFilter({ level: d.level, levels: d.levels }, filterLevel.value, true)
  );
});

const CACHE_DECKS_KEY = 'dashboard:flashcards_v1';

async function loadDecks(silent = false) {
  if (!silent) {
    const cached = peekActivityCache<FlashcardDeck[]>(CACHE_DECKS_KEY);
    if (cached && cached.length > 0) {
      decks.value = cached;
      isLoading.value = false;
    } else {
      isLoading.value = true;
    }
  }
  try {
    const res = await apiGet<any>('/dashboard/flashcards');
    const list = Array.isArray(res) ? res : res?.decks || res?.data || [];
    decks.value = list;
    setActivityCache(CACHE_DECKS_KEY, list, TTL_1_DAY_MS);
  } catch (err) {
    console.error('Error loading decks:', err);
  } finally {
    isLoading.value = false;
  }
}

function handleOpenNew() {
  editingDeck.value = null;
  activeStep.value = 1;
  showAiGen.value = false;
  formData.value = {
    title: '',
    description: '',
    card_count: 10,
    level: 'all',
    levels: ['B1'],
    ai_theme: '',
    ai_with_images: true,
    target_students: [],
    flashcards: [
      { front: '', explanation: '', image_url: '', video_url: '', image_prompt: '' },
      { front: '', explanation: '', image_url: '', video_url: '', image_prompt: '' },
    ],
  };
  isModalOpen.value = true;
}

function handleOpenEdit(deck: FlashcardDeck) {
  editingDeck.value = deck;
  activeStep.value = 1;
  showAiGen.value = false;
  const rawCards = deck.flashcards || (deck as any).cards || [];
  formData.value = {
    title: deck.title,
    description: deck.description || '',
    card_count: deck.card_count || rawCards.length || 10,
    level: deck.level || 'all',
    levels: deck.levels || (deck.level ? [deck.level] : ['B1']),
    ai_theme: '',
    ai_with_images: true,
    target_students: Array.isArray(deck.target_students) ? [...deck.target_students] : [],
    flashcards: rawCards.map((c: any) => {
      const resolved = resolveFlashcardMedia({ image_url: c.image_url, video_url: c.video_url });
      return {
        front: c.front || '',
        explanation: c.explanation || c.back || '',
        image_url: resolved.imageUrl || '',
        video_url: c.video_url || resolved.video?.originalUrl || '',
        image_prompt: c.image_prompt || '',
        ...(c.back ? { back: c.back } : {}),
      };
    }),
  };
  isModalOpen.value = true;
}

function handleToggleLevel(code: string) {
  formData.value.levels = toggleMultiSelectLevel(formData.value.levels, code);
}

function handleAddCard() {
  formData.value.flashcards.push({
    front: '',
    explanation: '',
    image_url: '',
    video_url: '',
    image_prompt: '',
  });
}

async function handleGenerateCardImageColab(index: number) {
  const card = formData.value.flashcards[index];
  if (!card) return;
  const prompt = (card.image_prompt || '').trim();
  const front = (card.front || '').trim();
  if (!prompt && !front) {
    toast.error('Enter the card front word or an image prompt first.');
    return;
  }
  generatingColabCardMap.value[index] = true;
  toast.info('Generating photo on Colab GPU T4 (~40–60s on cold boot)...');
  try {
    const res = await generateFlashcardImagesViaColab(
      [
        {
          key: String(index),
          prompt,
          front,
          back: card.back || '',
          topic: formData.value.title || '',
        },
      ],
      { moduleId: editingDeck.value?.id },
    );
    const url = res.results?.[String(index)];
    if (url) {
      card.image_url = url;
      if (editingDeck.value?.id) {
        removeActivityCache(`tati_flashcard_deck_${editingDeck.value.id}`);
        removeActivityCache(CACHE_DECKS_KEY);
        loadDecks(true);
      }
      toast.success(`Photo generated on Colab GPU for "${front || 'card'}"!`);
    } else {
      toast.error('Colab GPU finished without returning an image URL.');
    }
  } catch (err: any) {
    toast.error(err?.data?.detail || err?.message || 'Failed to generate image on Colab GPU.');
  } finally {
    generatingColabCardMap.value[index] = false;
  }
}

async function handleGenerateAllDeckImagesColab() {
  const validItems = formData.value.flashcards
    .map((card, idx) => ({
      key: String(idx),
      prompt: (card.image_prompt || '').trim(),
      front: (card.front || '').trim(),
      back: card.back || '',
      topic: formData.value.title || '',
    }))
    .filter((it) => Boolean(it.prompt || it.front));

  if (validItems.length === 0) {
    toast.error('Add at least one card with a front word or prompt.');
    return;
  }

  isGeneratingAllColabImages.value = true;
  toast.info(`Generating ${validItems.length} photo(s) in batch on Colab GPU T4...`);
  try {
    const res = await generateFlashcardImagesViaColab(validItems, {
      moduleId: editingDeck.value?.id,
    });
    const urls = res.results || {};
    let updated = 0;
    for (const [k, url] of Object.entries(urls)) {
      const idx = Number(k);
      if (!isNaN(idx) && formData.value.flashcards[idx] && url) {
        formData.value.flashcards[idx].image_url = url;
        updated++;
      }
    }
    if (updated > 0 && editingDeck.value?.id) {
      removeActivityCache(`tati_flashcard_deck_${editingDeck.value.id}`);
      removeActivityCache(CACHE_DECKS_KEY);
      loadDecks(true);
    }
    toast.success(`Colab GPU generated ${updated}/${validItems.length} flashcard photo(s)!`);
  } catch (err: any) {
    toast.error(err?.data?.detail || err?.message || 'Failed to generate deck images on Colab GPU.');
  } finally {
    isGeneratingAllColabImages.value = false;
  }
}

function handleRemoveCard(index: number) {
  formData.value.flashcards.splice(index, 1);
}

async function handleGenerateAI() {
  if (!formData.value.ai_theme.trim()) {
    toast.error('Please enter a theme for AI generation.');
    return;
  }
  isGenerating.value = true;
  try {
    const res = await apiPost<any>('/dashboard/flashcards/generate-ai', {
      theme: formData.value.ai_theme,
      level: formData.value.levels[0] || 'B1',
      levels: formData.value.levels,
      count: formData.value.card_count,
      with_images: formData.value.ai_with_images,
    });
    const cards = (res as any)?.flashcards || (res as any)?.cards || (res as any)?.data || [];
    if (cards.length > 0) {
      formData.value.flashcards = cards.map((c: any) => ({
        front: c.front || '',
        explanation: c.explanation || c.back || '',
        image_url: c.image_url || '',
        video_url: c.video_url || '',
        image_prompt: c.image_prompt || '',
      }));
      if (!formData.value.title) {
        formData.value.title = `Vocabulary: ${formData.value.ai_theme}`;
      }
      toast.success(`${cards.length} cards generated with AI! 🎉`);
      activeStep.value = 2; // Jump directly to cards review
    } else {
      toast.error('AI generated 0 cards. Please try another theme.');
    }
  } catch (err: any) {
    toast.error(err?.message || 'Error generating cards with AI.');
  } finally {
    isGenerating.value = false;
  }
}

async function handleUploadCardMedia(index: number, event: Event, kind: 'image' | 'video') {
  const input = event.target as HTMLInputElement;
  const file = input.files?.[0];
  if (!file) return;

  const key = `${index}:${kind}`;
  uploadingMediaMap.value[key] = true;
  const form = new FormData();
  form.append('file', file);
  try {
    const res = await apiUpload<any>('/dashboard/flashcards/upload-media', form);
    if ((res as any)?.url) {
      if (kind === 'video') {
        formData.value.flashcards[index].video_url = (res as any).url;
        toast.success('Card video uploaded & cached.');
      } else {
        formData.value.flashcards[index].image_url = (res as any).url;
        toast.success('Card image uploaded & cached.');
      }
    }
  } catch (err: any) {
    toast.error(err?.data?.detail || err?.message || `Failed to upload ${kind}.`);
  } finally {
    uploadingMediaMap.value[key] = false;
    input.value = '';
  }
}

async function handleSaveDeck() {
  if (!formData.value.title.trim()) {
    toast.error('Please enter a title for the deck.');
    activeStep.value = 1;
    return;
  }

  const validCards = formData.value.flashcards
    .filter((c) => c.front.trim())
    .map((c) => {
      const front = c.front.trim();
      const explanation = (c.explanation || '').trim();
      const image_url = (c.image_url || '').trim();
      const video_url = (c.video_url || '').trim();
      const image_prompt = (c.image_prompt || '').trim();
      return {
        front,
        ...(explanation ? { explanation, back: explanation } : {}),
        image_url,
        ...(video_url ? { video_url } : {}),
        ...(image_prompt ? { image_prompt } : {}),
      };
    });
  if (validCards.length === 0) {
    toast.error('Deck must have at least one valid card (front word/phrase).');
    activeStep.value = 2;
    return;
  }

  isSaving.value = true;
  try {
    const payload = {
      title: formData.value.title.trim(),
      description: formData.value.description.trim(),
      level: formData.value.levels[0] || 'all',
      levels: formData.value.levels,
      card_count: validCards.length,
      flashcards: validCards,
      target_students: formData.value.target_students,
      is_published: editingDeck.value ? Boolean(editingDeck.value.is_published) : false,
    };

    if (editingDeck.value) {
      await apiPut(`/dashboard/flashcards/${editingDeck.value.id}`, payload);
      removeActivityCache(`tati_flashcard_deck_${editingDeck.value.id}`);
      if (typeof window !== 'undefined') {
        window.localStorage.removeItem(`tati_flashcard_progress_${editingDeck.value.id}`);
      }
      toast.success('Deck updated successfully!');
    } else {
      await apiPost('/dashboard/flashcards', payload);
      toast.success('Deck created in drafts!');
    }
    isModalOpen.value = false;
    await loadDecks();
  } catch (err: any) {
    toast.error(err?.message || 'Error saving deck.');
  } finally {
    isSaving.value = false;
  }
}

async function handleTogglePublish(deck: FlashcardDeck) {
  try {
    await apiPut(`/dashboard/flashcards/${encodeURIComponent(deck.id)}`, { is_published: !deck.is_published });
    toast.success(deck.is_published ? 'Deck moved to drafts.' : 'Deck published!');
    await loadDecks();
  } catch {
    toast.error('Error changing deck status.');
  }
}

async function handleDelete(id: string) {
  if (!confirm('Are you sure you want to delete this deck?')) return;
  try {
    await apiDelete(`/dashboard/flashcards/${encodeURIComponent(id)}`);
    toast.success('Deck deleted.');
    await loadDecks();
  } catch {
    toast.error('Failed to delete deck.');
  }
}

function handleSelectAll() {
  if (selectedDeckIds.value.length === filteredDecks.value.length) {
    selectedDeckIds.value = [];
  } else {
    selectedDeckIds.value = filteredDecks.value.map((d) => d.id);
  }
}

function toggleSelect(id: string) {
  if (selectedDeckIds.value.includes(id)) {
    selectedDeckIds.value = selectedDeckIds.value.filter((i) => i !== id);
  } else {
    selectedDeckIds.value.push(id);
  }
}

async function handleBulkPublish(publish: boolean) {
  if (selectedDeckIds.value.length === 0) return;
  isBulkProcessing.value = true;
  const ids = [...selectedDeckIds.value];
  try {
    try {
      await apiPost('/dashboard/flashcards/bulk', {
        deck_ids: ids,
        action: publish ? 'publish' : 'draft',
        is_published: publish,
      });
    } catch {
      for (const id of ids) {
        await apiPut(`/dashboard/flashcards/${encodeURIComponent(id)}`, { is_published: publish });
      }
    }
    toast.success(publish ? `${ids.length} decks published!` : `${ids.length} decks moved to drafts.`);
    selectedDeckIds.value = [];
    await loadDecks();
  } catch {
    toast.error('Error updating decks in bulk.');
  } finally {
    isBulkProcessing.value = false;
  }
}

async function handleBulkDelete() {
  if (selectedDeckIds.value.length === 0) return;
  if (!confirm(`Delete ${selectedDeckIds.value.length} selected decks?`)) return;
  isBulkProcessing.value = true;
  const ids = [...selectedDeckIds.value];
  try {
    try {
      await apiPost('/dashboard/flashcards/bulk', {
        deck_ids: ids,
        action: 'delete',
      });
    } catch {
      for (const id of ids) {
        await apiDelete(`/dashboard/flashcards/${encodeURIComponent(id)}`);
      }
    }
    toast.success(`${ids.length} decks deleted.`);
    selectedDeckIds.value = [];
    await loadDecks();
  } catch {
    toast.error('Error deleting decks in bulk.');
  } finally {
    isBulkProcessing.value = false;
  }
}

function handlePlayDeck(deck: FlashcardDeck) {
  const fromUrl = encodeURIComponent('/dashboard?tab=flashcards');
  router.push(`/flashcards/${deck.id}?from=${fromUrl}`);
}

const editingDeckColabStatus = computed(() => {
  if (!editingDeck.value?.id) return '';
  const live = decks.value.find((d) => d.id === editingDeck.value?.id);
  return live?.colab_images_status || editingDeck.value.colab_images_status || '';
});

const isEditingDeckColabBusy = computed(() => {
  return editingDeckColabStatus.value === 'queued' || editingDeckColabStatus.value === 'running';
});

async function handleDashboardUpdated(event: any) {
  const data = event?.detail || event;
  if (!data?.section || data.section === 'flashcards' || data.section === 'cefr') {
    removeActivityCache(CACHE_DECKS_KEY);
    if (data?.id) {
      removeActivityCache(`tati_flashcard_deck_${data.id}`);
    }
    await loadDecks(true);

    // Live-sync open edit modal when background Colab GPU photos finish or update!
    if (isModalOpen.value && editingDeck.value?.id) {
      const freshDeck = decks.value.find((d) => d.id === editingDeck.value?.id);
      if (freshDeck) {
        editingDeck.value = freshDeck;
        const freshCards = freshDeck.flashcards || (freshDeck as any).cards || [];
        let syncedImgs = 0;
        for (let i = 0; i < formData.value.flashcards.length; i++) {
          const fc = formData.value.flashcards[i];
          const match = freshCards[i];
          if (match?.image_url && match.image_url !== fc.image_url) {
            if (!fc.image_url || data?.colab_images_updated || data?.colab_images_status === 'ready') {
              fc.image_url = match.image_url;
              syncedImgs++;
            }
          }
        }
        if (syncedImgs > 0 && (data?.colab_images_updated || data?.colab_images_status === 'ready')) {
          toast.success(`Google Colab GPU finished! ${syncedImgs} flashcard photo(s) updated live.`);
        }
      }
    }
  }
}

onMounted(() => {
  loadDecks();
  window.addEventListener('dashboard_updated', handleDashboardUpdated);
  window.addEventListener('dashboard-updated', handleDashboardUpdated);
});

onUnmounted(() => {
  window.removeEventListener('dashboard_updated', handleDashboardUpdated);
  window.removeEventListener('dashboard-updated', handleDashboardUpdated);
});
</script>

<template>
  <div class="space-y-6 animate-fade-in text-text">
    <!-- Top Action Bar -->
    <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
      <div class="flex items-center gap-3 flex-wrap">
        <h3 class="text-lg font-bold flex items-center gap-2">
          <Layers class="w-5 h-5 text-primary" />
          <span>Flashcard Decks (SRS)</span>
        </h3>

        <!-- Level Filter Dropdown -->
        <select
          v-model="filterLevel"
          class="bg-surface border border-border rounded-xl px-3 py-1.5 text-xs font-bold outline-none focus:border-primary/50 transition-all text-text"
        >
          <option v-for="opt in LEVEL_FILTER_OPTIONS" :key="opt.value" :value="opt.value">
            {{ opt.label }}
          </option>
        </select>

        <!-- Select All button -->
        <button
          v-if="filteredDecks.length > 0"
          type="button"
          @click="handleSelectAll"
          class="flex items-center gap-1.5 text-xs font-bold text-text-muted hover:text-primary transition-all px-2.5 py-1.5 rounded-lg border border-border bg-surface cursor-pointer"
        >
          <CheckSquare v-if="selectedDeckIds.length === filteredDecks.length" class="w-4 h-4 text-primary" />
          <Square v-else class="w-4 h-4" />
          <span>
            {{ selectedDeckIds.length === filteredDecks.length ? 'Deselect All' : `Select All (${filteredDecks.length})` }}
          </span>
        </button>
      </div>

      <button
        type="button"
        @click="handleOpenNew"
        class="inline-flex items-center gap-1.5 px-4 py-2 bg-primary text-white text-xs font-bold rounded-xl shadow-glow hover:bg-primary-hover active:scale-95 transition-all cursor-pointer self-start sm:self-auto"
      >
        <Plus class="w-4 h-4" />
        <span>Create Deck</span>
      </button>
    </div>

    <!-- Bulk Action Bar -->
    <div
      v-if="selectedDeckIds.length > 0"
      class="bg-primary/10 border border-primary/30 rounded-2xl p-4 flex flex-wrap items-center justify-between gap-3 animate-fade-in"
    >
      <div class="flex items-center gap-2">
        <span class="bg-primary text-white text-xs font-bold px-2.5 py-1 rounded-lg">
          {{ selectedDeckIds.length }} selected
        </span>
        <span class="text-xs text-text-muted">Bulk actions on selected study decks</span>
      </div>

      <div class="flex items-center gap-2">
        <button
          type="button"
          @click="handleBulkPublish(true)"
          :disabled="isBulkProcessing"
          class="px-3 py-1.5 rounded-xl bg-success/10 text-success border border-success/30 hover:bg-success/20 text-xs font-bold flex items-center gap-1 cursor-pointer transition-all"
        >
          <Eye class="w-3.5 h-3.5" />
          <span>Publish</span>
        </button>
        <button
          type="button"
          @click="handleBulkPublish(false)"
          :disabled="isBulkProcessing"
          class="px-3 py-1.5 rounded-xl bg-warning/10 text-warning border border-warning/30 hover:bg-warning/20 text-xs font-bold flex items-center gap-1 cursor-pointer transition-all"
        >
          <EyeOff class="w-3.5 h-3.5" />
          <span>Move to Drafts</span>
        </button>
        <button
          type="button"
          @click="handleBulkDelete"
          :disabled="isBulkProcessing"
          class="px-3 py-1.5 rounded-xl bg-danger/10 text-danger border border-danger/30 hover:bg-danger/20 text-xs font-bold flex items-center gap-1 cursor-pointer transition-all"
        >
          <Trash2 class="w-3.5 h-3.5" />
          <span>Delete</span>
        </button>
      </div>
    </div>

    <!-- Loading Skeletons -->
    <div v-if="isLoading" class="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
      <div v-for="i in 6" :key="i" class="h-44 bg-surface border border-border rounded-2xl animate-pulse" />
    </div>

    <!-- Empty State -->
    <div
      v-else-if="filteredDecks.length === 0"
      class="p-12 text-center bg-surface border border-border rounded-3xl space-y-3"
    >
      <div class="w-12 h-12 rounded-2xl bg-primary/10 text-primary flex items-center justify-center mx-auto">
        <FileBox class="w-6 h-6" />
      </div>
      <h4 class="font-bold text-base text-text">No flashcard decks found</h4>
      <p class="text-xs text-text-muted max-w-sm mx-auto">
        Create your first vocabulary deck with AI or by manually entering cards.
      </p>
    </div>

    <!-- Decks Cards Grid -->
    <div v-else class="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
      <div
        v-for="deck in filteredDecks"
        :key="deck.id"
        class="bg-surface border border-border rounded-2xl p-5 flex flex-col justify-between group hover:border-primary/40 transition-all shadow-xs relative"
      >
        <div class="space-y-3">
          <!-- Card Header -->
          <div class="flex items-start justify-between gap-2">
            <div class="flex items-center gap-2">
              <button
                type="button"
                @click.stop="toggleSelect(deck.id)"
                class="cursor-pointer text-text-muted hover:text-primary transition-colors"
              >
                <CheckSquare v-if="selectedDeckIds.includes(deck.id)" class="w-4 h-4 text-primary" />
                <Square v-else class="w-4 h-4" />
              </button>
              <div class="flex items-center gap-1.5 flex-wrap">
                <span
                  v-for="lvl in (deck.levels || [deck.level || 'A1'])"
                  :key="lvl"
                  class="px-2 py-0.5 rounded-full text-[0.65rem] font-black uppercase tracking-wider bg-primary/10 text-primary"
                >
                  {{ lvl }}
                </span>
                <span
                  class="px-2 py-0.5 rounded-full text-[0.65rem] font-bold"
                  :class="deck.is_published !== false ? 'bg-success/10 text-success' : 'bg-warning/10 text-warning'"
                >
                  {{ deck.is_published !== false ? 'Published' : 'Draft' }}
                </span>
                <span
                  v-if="deck.colab_images_status === 'queued' || deck.colab_images_status === 'running'"
                  class="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[0.62rem] font-bold bg-indigo-100 dark:bg-indigo-900/60 text-indigo-700 dark:text-indigo-200 animate-pulse"
                  title="Google Colab GPU is generating photos automatically in background"
                >
                  <RotateCw class="w-2.5 h-2.5 animate-spin" />
                  GPU Photos...
                </span>
                <span
                  v-if="deck.target_students && deck.target_students.length > 0"
                  class="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[0.62rem] font-bold bg-violet-500/15 text-violet-700 dark:text-violet-300 border border-violet-500/25"
                  :title="`Visível apenas para: ${deck.target_students.map((u) => '@' + u).join(', ')}`"
                >
                  <Lock class="w-2.5 h-2.5" />
                  <span v-if="deck.target_students.length === 1">@{{ deck.target_students[0] }}</span>
                  <span v-else>{{ deck.target_students.length }} alunos</span>
                </span>
              </div>
            </div>

            <span class="text-xs font-bold text-text-muted">
              {{ deck.card_count ?? (deck.flashcards?.length || 0) }} cards
            </span>
          </div>

          <!-- Title & Description -->
          <div>
            <h4 class="font-bold text-sm text-text line-clamp-1 group-hover:text-primary transition-colors">
              {{ deck.title }}
            </h4>
            <p class="text-xs text-text-muted line-clamp-2 mt-1 leading-relaxed">
              {{ deck.description || 'Vocabulary SRS practice deck.' }}
            </p>
          </div>
        </div>

        <!-- Footer Actions -->
        <div class="flex items-center justify-between gap-2 pt-4 mt-4 border-t border-border">
          <button
            type="button"
            @click="handlePlayDeck(deck)"
            class="px-3 py-1.5 rounded-xl bg-primary/10 text-primary hover:bg-primary/20 text-xs font-bold flex items-center gap-1.5 transition-colors cursor-pointer"
          >
            <Play class="w-3.5 h-3.5 fill-current" />
            <span>Study</span>
          </button>

          <div class="flex items-center gap-1">
            <button
              type="button"
              @click="handleTogglePublish(deck)"
              :title="deck.is_published !== false ? 'Unpublish to draft' : 'Publish to students'"
              class="p-1.5 rounded-lg border border-border text-text-muted hover:text-text hover:bg-surface-hover transition-colors cursor-pointer"
            >
              <EyeOff v-if="deck.is_published !== false" class="w-4 h-4 text-warning" />
              <Eye v-else class="w-4 h-4 text-success" />
            </button>
            <button
              type="button"
              @click="handleOpenEdit(deck)"
              title="Edit deck & cards"
              class="p-1.5 rounded-lg border border-border text-text-muted hover:text-text hover:bg-surface-hover transition-colors cursor-pointer"
            >
              <PenLine class="w-4 h-4 text-primary" />
            </button>
            <button
              type="button"
              @click="handleDelete(deck.id)"
              title="Delete deck"
              class="p-1.5 rounded-lg border border-border text-text-muted hover:text-danger hover:bg-surface-hover transition-colors cursor-pointer"
            >
              <Trash2 class="w-4 h-4" />
            </button>
          </div>
        </div>
      </div>
    </div>

    <!-- 2-STEP CREATE / EDIT MODAL -->
    <Teleport to="body">
      <div
        v-if="isModalOpen"
        class="fixed inset-0 z-[9999] flex items-center justify-center p-4 bg-black/60 backdrop-blur-xs animate-in fade-in duration-200"
        @click.self="isModalOpen = false"
      >
        <div
          class="bg-surface border border-border rounded-3xl w-full max-w-2xl max-h-[90vh] flex flex-col shadow-2xl overflow-hidden animate-in zoom-in-95 duration-200"
          @click.stop
        >
        <!-- Modal Top Header -->
        <div class="p-6 border-b border-border flex items-center justify-between">
          <div class="flex items-center gap-3">
            <div class="w-9 h-9 rounded-xl bg-primary/10 text-primary flex items-center justify-center font-bold">
              <Layers class="w-5 h-5" />
            </div>
            <div>
              <h3 class="font-bold text-base text-text">
                {{ editingDeck ? 'Edit Flashcard Deck' : 'Create Flashcard Deck' }}
              </h3>
              <p class="text-xs text-text-muted">
                {{ activeStep === 1 ? 'Step 1: Deck Information & Levels' : `Step 2: Edit Cards (${formData.flashcards.length})` }}
              </p>
            </div>
          </div>

          <button
            type="button"
            @click="isModalOpen = false"
            class="p-2 rounded-xl text-text-muted hover:bg-surface-hover transition-colors cursor-pointer"
          >
            <X class="w-5 h-5" />
          </button>
        </div>

        <!-- Step Switcher Pill Indicator -->
        <div class="px-6 pt-4 pb-2 flex gap-3 border-b border-border/40 bg-bg-secondary/30">
          <button
            type="button"
            @click="activeStep = 1"
            class="px-4 py-1.5 rounded-xl text-xs font-bold transition-all cursor-pointer"
            :class="activeStep === 1 ? 'bg-primary text-white shadow-xs' : 'text-text-muted hover:text-text'"
          >
            1. Deck Info
          </button>
          <button
            type="button"
            @click="activeStep = 2"
            class="px-4 py-1.5 rounded-xl text-xs font-bold transition-all cursor-pointer"
            :class="activeStep === 2 ? 'bg-primary text-white shadow-xs' : 'text-text-muted hover:text-text'"
          >
            2. Cards Editor ({{ formData.flashcards.length }})
          </button>
        </div>

        <!-- Modal Body Content -->
        <div class="flex-1 overflow-y-auto p-6 space-y-6 custom-scrollbar">
          <!-- STEP 1: DECK INFO -->
          <div v-if="activeStep === 1" class="space-y-5">
            <div>
              <label class="block text-xs font-bold text-text mb-1.5">Deck Title *</label>
              <input
                v-model="formData.title"
                type="text"
                placeholder="e.g. Airport Transit & Border Control Vocabulary"
                class="w-full px-4 py-2.5 rounded-xl bg-bg border border-border text-xs text-text outline-none focus:border-primary transition-all font-medium"
              />
            </div>

            <div>
              <label class="block text-xs font-bold text-text mb-1.5">Description</label>
              <textarea
                v-model="formData.description"
                rows="2"
                placeholder="Brief pedagogical summary of words included in this deck..."
                class="w-full px-4 py-2.5 rounded-xl bg-bg border border-border text-xs text-text outline-none focus:border-primary transition-all font-medium custom-scrollbar"
              />
            </div>

            <!-- Target CEFR Levels Selector -->
            <div>
              <div class="flex items-center justify-between gap-2 mb-2">
                <label class="block text-xs font-bold text-text">Target CEFR Levels (Select all that apply)</label>
                <button
                  type="button"
                  @click="handleToggleLevel('ALL')"
                  class="px-2.5 py-1 rounded-lg text-[0.7rem] font-bold border transition-all cursor-pointer"
                  :class="
                    hasLevelSelected(formData.levels, 'ALL')
                      ? 'bg-primary text-white border-primary shadow-xs'
                      : 'bg-bg-secondary/40 border-border text-text-muted hover:border-primary/40'
                  "
                >
                  ALL LEVELS
                </button>
              </div>
              <div class="grid grid-cols-2 sm:grid-cols-3 gap-2.5">
                <button
                  v-for="meta in CEFR_LEVELS_METADATA"
                  :key="meta.code"
                  type="button"
                  @click="handleToggleLevel(meta.code)"
                  class="p-2.5 rounded-xl border text-left transition-all cursor-pointer flex items-center gap-2.5"
                  :class="
                    hasLevelSelected(formData.levels, meta.code)
                      ? 'bg-primary/10 border-primary ring-1 ring-primary/30 shadow-xs'
                      : 'bg-bg-secondary/40 border-border hover:border-primary/30'
                  "
                >
                  <div
                    class="w-7 h-7 rounded-lg flex items-center justify-center shrink-0 font-black text-xs"
                    :class="[meta.bgColor, meta.color]"
                  >
                    {{ meta.code }}
                  </div>
                  <div class="min-w-0">
                    <p class="text-xs font-bold text-text leading-none">{{ meta.label }}</p>
                    <p class="text-[0.65rem] text-text-muted truncate mt-0.5">{{ meta.desc }}</p>
                  </div>
                </button>
              </div>
            </div>

            <!-- Target Students Picker (Optional exclusivity) -->
            <StudentTargetPicker v-model="formData.target_students" />

            <!-- AI Generation Accordion / Banner -->
            <div class="p-4 rounded-2xl bg-primary/5 border border-primary/20 space-y-3">
              <div class="flex items-center justify-between">
                <div class="flex items-center gap-2">
                  <Sparkles class="w-4 h-4 text-primary" />
                  <span class="text-xs font-bold text-primary">Generate Deck with Teacher Tatiana AI</span>
                </div>
                <button
                  type="button"
                  @click="showAiGen = !showAiGen"
                  class="text-xs font-bold text-primary hover:underline cursor-pointer"
                >
                  {{ showAiGen ? 'Hide AI Generator' : 'Open AI Generator' }}
                </button>
              </div>

              <div v-if="showAiGen" class="space-y-3 pt-2 border-t border-primary/15 animate-in fade-in">
                <div>
                  <label class="block text-[0.7rem] font-bold text-text-muted mb-1">Theme / Scenario Prompt</label>
                  <input
                    v-model="formData.ai_theme"
                    type="text"
                    placeholder="e.g. Job interview questions, Dining out, Hotel reservation"
                    class="w-full px-3 py-2 rounded-xl bg-surface border border-border text-xs text-text outline-none focus:border-primary"
                  />
                </div>

                <div class="flex items-center gap-4 flex-wrap">
                  <div class="flex items-center gap-2">
                    <label class="text-[0.7rem] font-bold text-text-muted">Count:</label>
                    <input
                      v-model.number="formData.card_count"
                      type="number"
                      min="5"
                      max="50"
                      class="w-16 px-2 py-1 rounded-lg bg-surface border border-border text-xs text-center font-bold"
                    />
                  </div>

                  <span class="text-xs font-medium text-text-muted">
                    Word/phrase front + contextual image back
                  </span>

                  <button
                    type="button"
                    @click="handleGenerateAI"
                    :disabled="isGenerating"
                    class="ml-auto px-4 py-2 rounded-xl bg-primary text-white text-xs font-bold hover:bg-primary-hover shadow-xs flex items-center gap-1.5 cursor-pointer disabled:opacity-50"
                  >
                    <Sparkles class="w-3.5 h-3.5" />
                    <span>{{ isGenerating ? 'Generating with AI...' : 'Generate Cards' }}</span>
                  </button>
                </div>
              </div>
            </div>
          </div>

          <!-- STEP 2: CARDS EDITOR -->
          <div v-else-if="activeStep === 2" class="space-y-4">
            <div
              v-if="isEditingDeckColabBusy"
              class="p-3.5 rounded-2xl border border-indigo-300 dark:border-indigo-700 bg-indigo-50 dark:bg-indigo-950/60 text-indigo-900 dark:text-indigo-100 flex items-center gap-2.5 text-xs"
            >
              <RotateCw class="w-4 h-4 animate-spin shrink-0 text-indigo-600 dark:text-indigo-300" />
              <div>
                <span class="font-bold">Google Colab GPU is automatically generating photos for this deck in the background.</span>
                <span class="opacity-85 ml-1">No need to click manually — images will appear here automatically as soon as the GPU finishes.</span>
              </div>
            </div>

            <div class="flex flex-wrap items-center justify-between gap-2">
              <span class="text-xs font-bold text-text">Cards in this deck ({{ formData.flashcards.length }})</span>
              <div class="flex items-center gap-2">
                <button
                  type="button"
                  @click="handleGenerateAllDeckImagesColab"
                  :disabled="isGeneratingAllColabImages || isEditingDeckColabBusy || formData.flashcards.length === 0"
                  class="px-3 py-1.5 rounded-xl bg-primary text-white hover:bg-primary-hover text-xs font-bold flex items-center gap-1.5 cursor-pointer transition-colors disabled:opacity-50 shadow-xs"
                  title="Generate photos for all cards in 1 single Colab GPU T4 run"
                >
                  <RotateCw v-if="isGeneratingAllColabImages || isEditingDeckColabBusy" class="w-3.5 h-3.5 animate-spin" />
                  <Sparkles v-else class="w-3.5 h-3.5" />
                  <span>{{ isGeneratingAllColabImages || isEditingDeckColabBusy ? 'Generating on GPU...' : 'Generate All Photos (Colab GPU)' }}</span>
                </button>
                <button
                  type="button"
                  @click="handleAddCard"
                  class="px-3 py-1.5 rounded-xl bg-primary/10 text-primary hover:bg-primary/20 text-xs font-bold flex items-center gap-1 cursor-pointer transition-colors"
                >
                  <Plus class="w-3.5 h-3.5" />
                  <span>Add Card</span>
                </button>
              </div>
            </div>

            <div class="space-y-3">
              <div
                v-for="(card, idx) in formData.flashcards"
                :key="idx"
                class="p-4 rounded-2xl bg-bg-secondary/40 border border-border space-y-3 relative group"
              >
                <div class="flex items-center justify-between">
                  <span class="text-[0.65rem] font-bold uppercase tracking-wider text-text-muted">
                    Card #{{ idx + 1 }}
                  </span>
                  <button
                    type="button"
                    @click="handleRemoveCard(idx)"
                    class="p-1 rounded-md text-text-muted hover:text-danger transition-colors cursor-pointer"
                  >
                    <Trash2 class="w-3.5 h-3.5" />
                  </button>
                </div>

                <div class="space-y-3">
                  <!-- Front: Title & Description -->
                  <div class="grid grid-cols-1 sm:grid-cols-2 gap-3">
                    <div>
                      <label class="block text-[0.65rem] font-bold text-success uppercase mb-1">
                        Front — Title / Word / Phrase *
                      </label>
                      <input
                        v-model="card.front"
                        type="text"
                        placeholder="e.g. Departure Gate"
                        class="w-full px-3 py-2 rounded-xl bg-surface border border-success/40 text-xs text-text outline-none focus:border-success font-semibold"
                      />
                    </div>
                    <div>
                      <label class="block text-[0.65rem] font-bold text-text-muted uppercase mb-1">
                        Front — Description / Hint (Optional)
                      </label>
                      <input
                        v-model="card.explanation"
                        type="text"
                        placeholder="e.g. Area where passengers board the plane"
                        class="w-full px-3 py-2 rounded-xl bg-surface border border-border text-xs text-text outline-none focus:border-primary"
                      />
                    </div>
                  </div>

                  <!-- Back: Image (URL, Upload or Colab GPU) -->
                  <div>
                    <label class="block text-[0.65rem] font-bold text-text-muted uppercase mb-1">
                      Back — Image (Link, File Upload or Colab GPU)
                    </label>
                    <div class="flex items-center gap-2">
                      <ImageIcon class="w-4 h-4 text-text-subtle shrink-0" />
                      <input
                        v-model="card.image_url"
                        type="text"
                        placeholder="Image URL (https://...)"
                        class="flex-1 px-3 py-2 rounded-xl bg-surface border border-border text-xs text-text outline-none focus:border-primary"
                      />
                      <label class="px-3 py-2 rounded-xl border border-border bg-surface hover:bg-surface-hover text-text text-xs font-bold flex items-center gap-1.5 cursor-pointer shrink-0">
                        <RotateCw v-if="uploadingMediaMap[`${idx}:image`]" class="w-3.5 h-3.5 animate-spin" />
                        <Upload v-else class="w-3.5 h-3.5" />
                        <span>{{ uploadingMediaMap[`${idx}:image`] ? 'Uploading...' : 'Upload' }}</span>
                        <input
                          type="file"
                          accept="image/*"
                          class="hidden"
                          :disabled="uploadingMediaMap[`${idx}:image`]"
                          @change="handleUploadCardMedia(idx, $event, 'image')"
                        />
                      </label>
                    </div>
                    <!-- Custom Colab GPU Prompt Row -->
                    <div class="flex flex-col sm:flex-row items-stretch sm:items-center gap-2 mt-2">
                      <input
                        v-model="card.image_prompt"
                        type="text"
                        :placeholder="`Colab GPU prompt (optional — defaults to '${card.front || 'card front'}')`"
                        class="flex-1 px-3 py-1.5 rounded-xl bg-surface border border-primary/25 text-xs text-text outline-none focus:border-primary"
                      />
                      <button
                        type="button"
                        @click="handleGenerateCardImageColab(idx)"
                        :disabled="generatingColabCardMap[idx] || isGeneratingAllColabImages"
                        class="px-3 py-1.5 rounded-xl bg-primary/10 hover:bg-primary/20 text-primary border border-primary/25 text-xs font-bold flex items-center justify-center gap-1.5 cursor-pointer shrink-0 disabled:opacity-50"
                      >
                        <RotateCw v-if="generatingColabCardMap[idx]" class="w-3.5 h-3.5 animate-spin" />
                        <Sparkles v-else class="w-3.5 h-3.5" />
                        <span>{{ generatingColabCardMap[idx] ? 'Generating...' : 'Colab GPU' }}</span>
                      </button>
                    </div>
                  </div>

                  <!-- Back: Video (YouTube / Vimeo / Drive / Direct Link or File Upload) -->
                  <div>
                    <label class="block text-[0.65rem] font-bold text-text-muted uppercase mb-1">
                      Back — Video (YouTube, Vimeo, Drive, MP4/WebM Link or File Upload)
                    </label>
                    <div class="flex items-center gap-2">
                      <Film class="w-4 h-4 text-text-subtle shrink-0" />
                      <input
                        v-model="card.video_url"
                        type="text"
                        placeholder="Video URL (YouTube, Vimeo, Google Drive or .mp4/.webm)"
                        class="flex-1 px-3 py-2 rounded-xl bg-surface border border-border text-xs text-text outline-none focus:border-primary"
                      />
                      <label class="px-3 py-2 rounded-xl border border-border bg-surface hover:bg-surface-hover text-text text-xs font-bold flex items-center gap-1.5 cursor-pointer shrink-0">
                        <RotateCw v-if="uploadingMediaMap[`${idx}:video`]" class="w-3.5 h-3.5 animate-spin" />
                        <Upload v-else class="w-3.5 h-3.5" />
                        <span>{{ uploadingMediaMap[`${idx}:video`] ? 'Uploading...' : 'Upload Video' }}</span>
                        <input
                          type="file"
                          accept="video/mp4,video/webm,video/quicktime,video/ogg,.mp4,.webm,.mov,.m4v,.ogg"
                          class="hidden"
                          :disabled="uploadingMediaMap[`${idx}:video`]"
                          @change="handleUploadCardMedia(idx, $event, 'video')"
                        />
                      </label>
                    </div>
                  </div>
                </div>

                <!-- Media Previews (Image & Video) -->
                <div
                  v-if="card.image_url || card.video_url"
                  class="flex flex-wrap items-start gap-3 mt-2"
                >
                  <!-- Image Preview -->
                  <div
                    v-if="card.image_url"
                    class="relative group w-32 h-22 rounded-xl overflow-hidden border border-border bg-bg-secondary/40 flex items-center justify-center shrink-0 shadow-xs"
                  >
                    <img
                      :src="card.image_url"
                      alt="Card image preview"
                      class="w-full h-full object-cover"
                      @error="(e: any) => { e.currentTarget.style.display = 'none'; }"
                      referrerpolicy="no-referrer"
                    />
                    <button
                      type="button"
                      @click="card.image_url = ''"
                      title="Remove image"
                      class="absolute top-1 right-1 p-1 rounded-md bg-black/60 text-white hover:bg-danger transition-colors cursor-pointer"
                    >
                      <X class="w-3 h-3" />
                    </button>
                  </div>

                  <!-- Video Preview -->
                  <div
                    v-if="card.video_url"
                    class="relative group w-48 h-28 rounded-xl overflow-hidden border border-border bg-black flex items-center justify-center shrink-0 shadow-xs"
                  >
                    <iframe
                      v-if="resolveFlashcardMedia(card).video?.kind === 'embed'"
                      :src="(resolveFlashcardMedia(card).video as any).embedUrl"
                      class="w-full h-full"
                      frameborder="0"
                      allowfullscreen
                    />
                    <video
                      v-else
                      :src="card.video_url"
                      controls
                      muted
                      playsinline
                      preload="metadata"
                      class="w-full h-full object-contain"
                    />
                    <button
                      type="button"
                      @click="card.video_url = ''"
                      title="Remove video"
                      class="absolute top-1 right-1 p-1 rounded-md bg-black/70 text-white hover:bg-danger transition-colors cursor-pointer z-10"
                    >
                      <X class="w-3 h-3" />
                    </button>
                  </div>
                </div>
              </div>
            </div>

            <button
              type="button"
              @click="handleAddCard"
              class="w-full py-3 rounded-2xl border border-dashed border-border hover:border-primary text-text-muted hover:text-primary text-xs font-bold transition-all flex items-center justify-center gap-1.5 cursor-pointer"
            >
              <Plus class="w-4 h-4" />
              <span>Add Another Card</span>
            </button>
          </div>
        </div>

        <!-- Modal Bottom Actions -->
        <div class="p-4 px-6 border-t border-border flex items-center justify-between bg-surface">
          <div>
            <button
              v-if="activeStep === 2"
              type="button"
              @click="activeStep = 1"
              class="px-4 py-2 rounded-xl border border-border text-xs font-bold text-text hover:bg-surface-hover flex items-center gap-1.5 cursor-pointer"
            >
              <ChevronLeft class="w-4 h-4" />
              <span>Back to Info</span>
            </button>
          </div>

          <div class="flex items-center gap-2">
            <button
              type="button"
              @click="isModalOpen = false"
              class="px-4 py-2 rounded-xl border border-border text-xs font-bold text-text hover:bg-surface-hover cursor-pointer"
            >
              Cancel
            </button>

            <button
              v-if="activeStep === 1"
              type="button"
              @click="activeStep = 2"
              class="px-5 py-2 rounded-xl bg-primary text-white text-xs font-bold hover:bg-primary-hover shadow-xs flex items-center gap-1.5 cursor-pointer"
            >
              <span>Next: Edit Cards</span>
              <ChevronRight class="w-4 h-4" />
            </button>

            <button
              v-else
              type="button"
              @click="handleSaveDeck"
              :disabled="isSaving"
              class="px-6 py-2 rounded-xl bg-primary text-white text-xs font-bold hover:bg-primary-hover shadow-xs flex items-center gap-1.5 cursor-pointer disabled:opacity-50"
            >
              <CheckCircle2 class="w-4 h-4" />
              <span>{{ isSaving ? 'Saving Deck...' : 'Save Deck' }}</span>
            </button>
          </div>
        </div>
      </div>
    </div>
  </Teleport>
  </div>
</template>
