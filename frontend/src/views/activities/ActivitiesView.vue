<script setup lang="ts">
import { ref, computed, watch, onMounted, onUnmounted } from 'vue';
import { useRouter, useRoute } from 'vue-router';
import {
  Layers,
  Drama,
  Headphones,
  Play,
  FileBox,
  Search,
  BookOpen,
  Lightbulb,
  FileText,
  Gamepad2,
  Newspaper,
  Music,
  CheckSquare,
  Keyboard,
  Mic,
  ExternalLink,
  CheckCircle2,
  Clock,
  ChevronDown,
  Award,
  X,
} from 'lucide-vue-next';
import { apiGet, apiPost } from '@/api/client';
import { ENDPOINTS } from '@/api/endpoints';
import {
  peekActivityCache,
  cachedActivityFetch,
  TTL_1_DAY_MS,
  TTL_7_DAYS_MS,
} from '@/utils/activityCache';
import { useAuth } from '@/composables/useAuth';
import { useToast } from '@/composables/useToast';
import {
  normalizeLevel,
  extractNormalizedCefrLevels,
  isUniversalLevelItem,
  matchesTargetLevelFilter,
} from '@/constants/levels';
import { isStaff } from '@/utils';
import ActivityCard from '@/components/activities/ActivityCard.vue';
import ActivityViewerModal from '@/components/activities/ActivityViewerModal.vue';

type TabType =
  | 'grammar'
  | 'vocabulary'
  | 'listenings'
  | 'reading'
  | 'musics'
  | 'flashcards'
  | 'simulations'
  | 'games'
  | 'news';

const CEFR_LEVELS = ['All', 'A1', 'A2', 'B1', 'B2', 'C1', 'C2'] as const;
const CEFR_RANK: Record<string, number> = {
  A1: 1,
  A2: 2,
  B1: 3,
  B2: 4,
  C1: 5,
  C2: 6,
};
const MUSIC_GENRES = [
  'All',
  'Pop',
  'Rock',
  'Hard Rock',
  'Heavy Metal',
  'Indie / Acoustic',
  'Dance / Electronic',
  'R&B / Soul',
  'Classics',
] as const;

const router = useRouter();
const route = useRoute();

function resolveTabFromQuery(tabParam?: any): TabType | null {
  if (!tabParam) return null;
  const t = String(tabParam).toLowerCase().trim();
  if (t === 'listening' || t === 'listenings' || t === 'podcast' || t === 'podcasts') return 'listenings';
  if (t === 'music' || t === 'musics' || t === 'lingoclip') return 'musics';
  if (t === 'game' || t === 'games') return 'games';
  if (t === 'simulation' || t === 'simulations') return 'simulations';
  if (t === 'flashcard' || t === 'flashcards') return 'flashcards';
  if (['grammar', 'vocabulary', 'reading', 'news'].includes(t)) return t as TabType;
  return null;
}

const initialTab = resolveTabFromQuery(route.query.tab);
const toast = useToast();
const { user, updateUserData } = useAuth();

const isAdminUser = computed(() => isStaff(user.value));
const userMaxRank = computed(() => {
  if (isAdminUser.value) return 99;
  const lvl = normalizeLevel(user.value?.level);
  return CEFR_RANK[lvl] || 1;
});
const availableCefrLevels = computed(() => {
  if (isAdminUser.value) return [...CEFR_LEVELS];
  return ['All', ...CEFR_LEVELS.slice(1).filter((l) => (CEFR_RANK[l] || 1) <= userMaxRank.value)];
});
const cacheLevelScope = computed(() =>
  isAdminUser.value ? 'admin_all' : normalizeLevel(user.value?.level)
);

function getActivityItemKey(item: any): string {
  return String(item?.wordwall_url || item?.url || item?.slug || item?.id || '');
}

function isItemLevelAllowed(item: any): boolean {
  if (isAdminUser.value || !item) return true;
  if (isUniversalLevelItem(item)) return true;
  const normalizedLevels = extractNormalizedCefrLevels(item);
  if (normalizedLevels.length === 0) return true;
  return normalizedLevels.some((lvl) => (CEFR_RANK[lvl] || 1) <= userMaxRank.value);
}

const activeTab = ref<TabType>(initialTab || 'grammar');
const searchQuery = ref(typeof route.query.search === 'string' ? route.query.search : '');
const filterLevel = ref<string>('All');
const statusFilter = ref<'all' | 'pending' | 'done'>('all');
const musicGenre = ref<string>('All');
const visibleCount = ref(12);
const isSubmittingCompletion = ref(false);

// Data States (scoped por nível/perfil para evitar vazamento entre contas)
const grammarItems = ref<any[]>(peekActivityCache<any[]>(`te:grammar:${cacheLevelScope.value}`) || []);
const vocabularyItems = ref<any[]>(peekActivityCache<any[]>(`te:vocabulary:${cacheLevelScope.value}`) || []);
const readingItems = ref<any[]>(peekActivityCache<any[]>(`te:reading:${cacheLevelScope.value}`) || []);
const listeningTeItems = ref<any[]>(peekActivityCache<any[]>(`te:listening:${cacheLevelScope.value}`) || []);
const listeningPodcastItems = ref<any[]>(peekActivityCache<any[]>(`podcasts:${cacheLevelScope.value}`) || []);
const musicsRaw = ref<any[]>(peekActivityCache<any[]>('musics:all') || []);
const flashcardsRaw = ref<any[]>([]);
const simulationsRaw = ref<any[]>([]);
const gamesRaw = ref<any[]>([]);
const newsRaw = ref<any[]>([]);
const mySubmissions = ref<any[]>([]);
const isLoading = ref(grammarItems.value.length === 0);

const selectedActivity = ref<any | null>(null);

watch(
  availableCefrLevels,
  (allowed) => {
    if (!allowed.includes(filterLevel.value)) {
      filterLevel.value = 'All';
    }
  },
  { immediate: true }
);

const effectiveLevel = computed(() => {
  if (filterLevel.value !== 'All') return filterLevel.value;
  return 'All';
});

// Filtra localmente itens do Test-English mantendo fallback C2 -> C1 idêntico ao backend
function filterTestEnglishByLevel(items: any[], targetLvl: string): any[] {
  if (!targetLvl || targetLvl === 'All') return items;
  const target = targetLvl.toUpperCase().trim();
  const universal = items.filter((it) => isUniversalLevelItem(it));
  const exact = items.filter(
    (it) => !isUniversalLevelItem(it) && matchesTargetLevelFilter(it, target, false)
  );
  if (exact.length > 0) return [...universal, ...exact];
  if (target === 'C2') {
    const c1Fallback = items
      .filter((it) => !isUniversalLevelItem(it) && matchesTargetLevelFilter(it, 'C1', false))
      .map((it) => ({ ...it, level: 'C2' }));
    return [...universal, ...c1Fallback];
  }
  return universal;
}

function filterPodcastsByLevel(items: any[], targetLvl: string): any[] {
  if (!targetLvl || targetLvl === 'All') return items;
  return items.filter((p) => matchesTargetLevelFilter(p, targetLvl, true));
}

function getCleanLevels(levels?: string[]): string[] {
  if (!Array.isArray(levels)) return [];
  return levels
    .map((l) => (l || '').trim().toUpperCase())
    .filter((l) => l && l !== 'ALL');
}

const completedActivityIds = computed(() => {
  const set = new Set<string>();
  if (Array.isArray(mySubmissions.value)) {
    mySubmissions.value.forEach((sub: any) => {
      const isDoneScore = sub.score !== undefined ? sub.score > 0 : true;
      const statusNotPending = sub.metadata?.status !== 'pending' && sub.status !== 'pending';
      if (isDoneScore && statusNotPending) {
        if (sub.module_id) set.add(String(sub.module_id));
        if (sub.activity_id) set.add(String(sub.activity_id));
        if (sub.metadata?.activity_id) set.add(String(sub.metadata.activity_id));
        if (sub.metadata?.url) set.add(String(sub.metadata.url));
        if (sub.metadata?.wordwall_url) set.add(String(sub.metadata.wordwall_url));
        if (sub.metadata?.slug) set.add(String(sub.metadata.slug));
        if (sub.metadata?.id) set.add(String(sub.metadata.id));
      }
    });
  }
  return set;
});

function isItemCompleted(item: any): boolean {
  if (!item) return false;
  for (const cand of [item.wordwall_url, item.url, item.slug, item.id]) {
    if (cand !== undefined && cand !== null && cand !== '' && completedActivityIds.value.has(String(cand))) {
      return true;
    }
  }
  return false;
}

async function fetchSubmissions() {
  try {
    const res = await apiGet<any[]>('/activities/submissions/my');
    mySubmissions.value = Array.isArray(res) ? res : [];
  } catch (_) {}
}

async function loadTestEnglishCategory(category: 'grammar' | 'vocabulary' | 'reading' | 'listening'): Promise<any[]> {
  const scope = cacheLevelScope.value;
  return cachedActivityFetch<any[]>(
    `te:${category}:${scope}`,
    async () => {
      const res = await apiGet<any>(ENDPOINTS.TEST_ENGLISH_CONTENT('all', category));
      return Array.isArray(res?.items) ? res.items : Array.isArray(res) ? res : [];
    },
    TTL_7_DAYS_MS
  );
}

async function loadPodcastsCatalog(): Promise<any[]> {
  const scope = cacheLevelScope.value;
  return cachedActivityFetch<any[]>(
    `podcasts:${scope}`,
    async () => {
      const res = await apiGet<any[]>(`${ENDPOINTS.ACTIVITIES_PODCASTS_RECOMMENDATIONS}?level=all`);
      return Array.isArray(res) ? res : [];
    },
    TTL_1_DAY_MS
  );
}

async function loadMusicsCatalog(): Promise<any[]> {
  return cachedActivityFetch<any[]>(
    'musics:all',
    async () => {
      const res = await apiGet<any[]>(ENDPOINTS.ACTIVITIES_MUSICS);
      return Array.isArray(res) ? res : [];
    },
    TTL_7_DAYS_MS
  );
}

async function fetchCurrentTabContent() {
  const scope = cacheLevelScope.value;
  try {
    if (activeTab.value === 'grammar') {
      const cached = peekActivityCache<any[]>(`te:grammar:${scope}`);
      if (cached && cached.length > 0) {
        grammarItems.value = cached;
        isLoading.value = false;
        return;
      }
      isLoading.value = true;
      grammarItems.value = await loadTestEnglishCategory('grammar');
    } else if (activeTab.value === 'vocabulary') {
      const cached = peekActivityCache<any[]>(`te:vocabulary:${scope}`);
      if (cached && cached.length > 0) {
        vocabularyItems.value = cached;
        isLoading.value = false;
        return;
      }
      isLoading.value = true;
      vocabularyItems.value = await loadTestEnglishCategory('vocabulary');
    } else if (activeTab.value === 'reading') {
      const cached = peekActivityCache<any[]>(`te:reading:${scope}`);
      if (cached && cached.length > 0) {
        readingItems.value = cached;
        isLoading.value = false;
        return;
      }
      isLoading.value = true;
      readingItems.value = await loadTestEnglishCategory('reading');
    } else if (activeTab.value === 'listenings') {
      const cachedTe = peekActivityCache<any[]>(`te:listening:${scope}`);
      const cachedPods = peekActivityCache<any[]>(`podcasts:${scope}`);
      if (cachedTe && cachedTe.length > 0 && cachedPods && cachedPods.length > 0) {
        listeningTeItems.value = cachedTe;
        listeningPodcastItems.value = cachedPods;
        isLoading.value = false;
        return;
      }
      isLoading.value = true;
      const [teRes, podsRes] = await Promise.allSettled([
        loadTestEnglishCategory('listening'),
        loadPodcastsCatalog(),
      ]);
      listeningTeItems.value = teRes.status === 'fulfilled' ? teRes.value : [];
      listeningPodcastItems.value = podsRes.status === 'fulfilled' ? podsRes.value : [];
    } else if (activeTab.value === 'musics') {
      const cached = peekActivityCache<any[]>('musics:all');
      if (cached && cached.length > 0) {
        musicsRaw.value = cached;
        isLoading.value = false;
        return;
      }
      isLoading.value = true;
      musicsRaw.value = await loadMusicsCatalog();
    } else if (activeTab.value === 'flashcards') {
      if (flashcardsRaw.value.length === 0) isLoading.value = true;
      const res = await apiGet<any[]>(`${ENDPOINTS.ACTIVITIES_MODULES}?level=all`);
      flashcardsRaw.value = Array.isArray(res) ? res : [];
    } else if (activeTab.value === 'simulations') {
      if (simulationsRaw.value.length === 0) isLoading.value = true;
      const res = await apiGet<any[]>('/simulation/scenarios?level=all');
      simulationsRaw.value = Array.isArray(res) ? res : [];
    } else if (activeTab.value === 'games') {
      if (gamesRaw.value.length === 0) isLoading.value = true;
      const res = await apiGet<any[]>(ENDPOINTS.ACTIVITIES_GAMES);
      gamesRaw.value = Array.isArray(res) ? res : [];
    } else if (activeTab.value === 'news') {
      if (newsRaw.value.length === 0) isLoading.value = true;
      const res = await apiGet<any[]>(ENDPOINTS.ACTIVITIES_NEWS);
      newsRaw.value = Array.isArray(res) ? res : [];
    }
  } catch (err) {
    console.warn(`Error loading ${activeTab.value}:`, err);
  } finally {
    isLoading.value = false;
  }
}

// Pré-aquece silenciosamente os 5 catálogos estáticos em segundo plano caso ainda não estejam no cache do nível
function prewarmStaticActivityCatalogs() {
  const scope = cacheLevelScope.value;
  if (!peekActivityCache<any[]>(`te:vocabulary:${scope}`)?.length) {
    loadTestEnglishCategory('vocabulary').then((d) => { vocabularyItems.value = d; }).catch(() => {});
  }
  if (!peekActivityCache<any[]>(`te:reading:${scope}`)?.length) {
    loadTestEnglishCategory('reading').then((d) => { readingItems.value = d; }).catch(() => {});
  }
  if (!peekActivityCache<any[]>(`te:listening:${scope}`)?.length) {
    loadTestEnglishCategory('listening').then((d) => { listeningTeItems.value = d; }).catch(() => {});
  }
  if (!peekActivityCache<any[]>(`podcasts:${scope}`)?.length) {
    loadPodcastsCatalog().then((d) => { listeningPodcastItems.value = d; }).catch(() => {});
  }
  if (!peekActivityCache<any[]>('musics:all')?.length) {
    loadMusicsCatalog().then((d) => { musicsRaw.value = d; }).catch(() => {});
  }
}

watch(
  () => [route.query.tab, route.query.search, route.query.level],
  ([newTab, newSearch, newLvl]) => {
    const resolved = resolveTabFromQuery(newTab);
    if (resolved && resolved !== activeTab.value) {
      activeTab.value = resolved;
    }
    if (typeof newSearch === 'string' && newSearch !== searchQuery.value) {
      searchQuery.value = newSearch;
    }
    if (typeof newLvl === 'string' && newLvl !== filterLevel.value) {
      filterLevel.value = availableCefrLevels.value.includes(newLvl) ? newLvl : 'All';
    }
  }
);

watch(
  () => [user.value?.username, user.value?.level],
  (nextVal, prevVal) => {
    if (nextVal?.[0] !== prevVal?.[0] || nextVal?.[1] !== prevVal?.[1]) {
      flashcardsRaw.value = [];
      simulationsRaw.value = [];
      fetchSubmissions();
      fetchCurrentTabContent();
    }
  }
);

watch(activeTab, () => {
  visibleCount.value = 12;
  fetchCurrentTabContent();
});

watch(filterLevel, () => {
  visibleCount.value = 12;
});

const filteredList = computed(() => {
  let list: any[] = [];
  if (activeTab.value === 'grammar') list = filterTestEnglishByLevel(grammarItems.value, filterLevel.value);
  else if (activeTab.value === 'vocabulary') list = filterTestEnglishByLevel(vocabularyItems.value, filterLevel.value);
  else if (activeTab.value === 'reading') list = filterTestEnglishByLevel(readingItems.value, filterLevel.value);
  else if (activeTab.value === 'listenings') {
    list = [
      ...filterTestEnglishByLevel(listeningTeItems.value, filterLevel.value),
      ...filterPodcastsByLevel(listeningPodcastItems.value, filterLevel.value),
    ];
  }
  else if (activeTab.value === 'musics') {
    list = musicsRaw.value;
    if (musicGenre.value !== 'All') {
      list = list.filter((m) => (m.genre || 'Pop') === musicGenre.value);
    }
  } else if (activeTab.value === 'flashcards') {
    list = flashcardsRaw.value.filter((f) => matchesTargetLevelFilter(f, filterLevel.value, true));
  } else if (activeTab.value === 'simulations') {
    list = simulationsRaw.value.filter((s) => matchesTargetLevelFilter(s, filterLevel.value, true));
  } else if (activeTab.value === 'games') {
    const gList = gamesRaw.value.filter((g) => matchesTargetLevelFilter(g, filterLevel.value, true));
    list = gList.map((g) => {
      const universal = isUniversalLevelItem(g);
      const clean = getCleanLevels(g.levels);
      const displayLevel = universal
        ? (filterLevel.value !== 'All' ? filterLevel.value.toUpperCase() : 'ALL')
        : clean.length > 0
          ? (filterLevel.value !== 'All' && clean.includes(filterLevel.value.toUpperCase())
            ? filterLevel.value.toUpperCase()
            : clean.join(', '))
          : 'ALL';
      return {
        ...g,
        url: g.wordwall_url || g.url,
        wordwall_url: g.wordwall_url || g.url,
        source: 'WordWall',
        category: 'games',
        level: displayLevel,
      };
    });
  } else if (activeTab.value === 'news') {
    list = newsRaw.value.filter((n) => matchesTargetLevelFilter(n, filterLevel.value, true));
  }

  // Restrição estrita por nível CEFR do usuário (apenas admins veem acima)
  list = list.filter((item) => isItemLevelAllowed(item));

  // Search filtering
  if (searchQuery.value.trim()) {
    const q = searchQuery.value.toLowerCase().trim();
    list = list.filter(
      (item) =>
        (item.title && item.title.toLowerCase().includes(q)) ||
        (item.name && item.name.toLowerCase().includes(q)) ||
        (item.artist && item.artist.toLowerCase().includes(q))
    );
  }

  // Status filtering
  if (statusFilter.value === 'done') {
    list = list.filter((item) => isItemCompleted(item));
  } else if (statusFilter.value === 'pending') {
    list = list.filter((item) => !isItemCompleted(item));
  }

  return list;
});

const displayedItems = computed(() => {
  return filteredList.value.slice(0, visibleCount.value);
});

const hasMore = computed(() => {
  return filteredList.value.length > visibleCount.value;
});

function handleSelectActivity(item: any) {
  if (activeTab.value === 'flashcards') {
    router.push(`/flashcards/${item.id}`);
    return;
  }
  if (activeTab.value === 'simulations') {
    router.push(`/voice?simulation_id=${item.id}`);
    return;
  }
  if (activeTab.value === 'listenings' && item.media_type) {
    router.push(`/listenings/${item.id}`);
    return;
  }
  if (activeTab.value === 'games') {
    selectedActivity.value = {
      id: item.id,
      title: item.title,
      url: item.wordwall_url || item.url,
      wordwall_url: item.wordwall_url || item.url,
      source: 'WordWall',
      category: 'games',
      level: item.level || 'ALL',
    };
    return;
  }

  selectedActivity.value = {
    ...item,
    title: item.title || item.name,
    category: activeTab.value,
  };
}

async function handleMarkDone(item: any) {
  if (isSubmittingCompletion.value) return;
  const actId = getActivityItemKey(item);
  isSubmittingCompletion.value = true;
  try {
    const res = await apiPost<any>('/activities/submissions', {
      activity_id: actId,
      activity_type: String(item.category || activeTab.value || 'exercise').slice(0, 50),
      score: 100,
      status: 'completed',
      metadata: {
        id: item.id !== undefined && item.id !== null ? String(item.id) : actId,
        activity_id: actId,
        title: item.title || item.name,
        url: item.wordwall_url || item.url,
        wordwall_url: item.wordwall_url,
        slug: item.slug,
        status: 'completed',
        category: item.category || activeTab.value,
      },
    });

    const earnedXp = Number(res?.xp_earned ?? res?.data?.xp_earned ?? 25);
    mySubmissions.value = [
      ...mySubmissions.value,
      {
        id: res?.id || `local-${Date.now()}`,
        activity_id: actId,
        module_id: item.id !== undefined && item.id !== null ? String(item.id) : undefined,
        score: 100,
        status: 'completed',
        metadata: {
          id: item.id !== undefined && item.id !== null ? String(item.id) : actId,
          activity_id: actId,
          url: item.wordwall_url || item.url,
          wordwall_url: item.wordwall_url,
          slug: item.slug,
          status: 'completed',
        },
      },
    ];
    if (res?.new_total_xp !== undefined) {
      updateUserData({
        total_xp: res.new_total_xp,
        ...(res.streak_count !== undefined ? { streak_count: res.streak_count } : {}),
      } as any);
    }

    toast.success(
      earnedXp > 0 ? `Activity completed! +${earnedXp} XP 🎉` : 'Activity completed! 🎉'
    );
    fetchSubmissions().catch(() => {});
  } catch (e: any) {
    if (e?.status === 401) {
      toast.error('Sua sessão expirou. Faça login novamente para salvar sua atividade.');
    } else {
      toast.error(e?.data?.detail || e?.message || 'Error completing activity.');
    }
  } finally {
    isSubmittingCompletion.value = false;
  }
}

async function handleMarkPending(item: any) {
  if (isSubmittingCompletion.value) return;
  const actId = getActivityItemKey(item);
  const candidateKeys = new Set(
    [item.wordwall_url, item.url, item.slug, item.id, actId]
      .filter((v) => v !== undefined && v !== null && v !== '')
      .map((v) => String(v))
  );
  isSubmittingCompletion.value = true;
  try {
    const res = await apiPost<any>('/activities/submissions', {
      activity_id: actId,
      activity_type: item.category || activeTab.value,
      score: 0,
      status: 'pending',
      metadata: {
        id: item.id !== undefined && item.id !== null ? String(item.id) : actId,
        activity_id: actId,
        title: item.title || item.name,
        url: item.wordwall_url || item.url,
        wordwall_url: item.wordwall_url,
        slug: item.slug,
        status: 'pending',
        category: item.category || activeTab.value,
      },
    });

    mySubmissions.value = mySubmissions.value.filter((sub: any) => {
      const subKeys = [
        sub.module_id,
        sub.activity_id,
        sub.metadata?.activity_id,
        sub.metadata?.id,
        sub.metadata?.url,
        sub.metadata?.wordwall_url,
        sub.metadata?.slug,
      ]
        .filter(Boolean)
        .map(String);
      return !subKeys.some((k) => candidateKeys.has(k));
    });
    if (res?.new_total_xp !== undefined) {
      updateUserData({
        total_xp: res.new_total_xp,
        ...(res.streak_count !== undefined ? { streak_count: res.streak_count } : {}),
      } as any);
    }

    toast.success('Activity reverted to pending.');
    fetchSubmissions().catch(() => {});
  } catch (e: any) {
    toast.error(e?.data?.detail || e?.message || 'Error reverting activity.');
  } finally {
    isSubmittingCompletion.value = false;
  }
}

const tabs = [
  { id: 'grammar', label: 'Grammar', icon: BookOpen },
  { id: 'vocabulary', label: 'Vocabulary', icon: Lightbulb },
  { id: 'listenings', label: 'Listening', icon: Headphones },
  { id: 'reading', label: 'Reading', icon: FileText },
  { id: 'musics', label: 'Music', icon: Music },
  { id: 'flashcards', label: 'Flashcards', icon: Layers },
  { id: 'simulations', label: 'Simulations', icon: Drama },
  { id: 'games', label: 'Games', icon: Gamepad2 },
  { id: 'news', label: 'News', icon: Newspaper },
] as const;

function handleActivitiesWsRefresh() {
  fetchSubmissions();
  fetchCurrentTabContent();
}

onMounted(() => {
  fetchSubmissions();
  fetchCurrentTabContent().then(() => {
    setTimeout(prewarmStaticActivityCatalogs, 400);
  });
  window.addEventListener('content-updated', handleActivitiesWsRefresh);
  window.addEventListener('learning-trail-step-updated', fetchSubmissions);
  window.addEventListener('user-profile-updated', handleActivitiesWsRefresh);
});

onUnmounted(() => {
  window.removeEventListener('content-updated', handleActivitiesWsRefresh);
  window.removeEventListener('learning-trail-step-updated', fetchSubmissions);
  window.removeEventListener('user-profile-updated', handleActivitiesWsRefresh);
});
</script>

<template>
  <div class="p-4 sm:p-6 lg:p-8 max-w-7xl w-full mx-auto space-y-6 animate-fade-in">
    <!-- Header banner -->
    <div class="flex flex-col sm:flex-row items-start sm:items-center justify-between gap-4">
      <div>
        <h1 class="font-display font-black text-2xl sm:text-3xl text-text">Activities & Learning Hub</h1>
        <p class="text-xs sm:text-sm text-text-muted mt-1">
          Practice vocabulary, grammar, reading and listening. Track Completed vs Pending activities!
        </p>
      </div>

      <router-link
        to="/activities/hub"
        class="px-4 py-2 rounded-xl bg-primary/10 hover:bg-primary/20 text-primary border border-primary/20 font-bold text-xs transition-colors flex items-center gap-1.5 shadow-xs"
      >
        <span>Materials Hub</span>
        <ExternalLink class="w-3.5 h-3.5" />
      </router-link>
    </div>

    <!-- 9 Navigation Category Tabs -->
        <div class="flex items-center gap-1.5 overflow-x-auto pb-2 custom-scrollbar">
          <button
            v-for="t in tabs"
            :key="t.id"
            type="button"
            @click="activeTab = t.id"
            class="flex items-center gap-2 px-4 py-2.5 rounded-2xl text-xs font-bold transition-all shrink-0 cursor-pointer shadow-xs"
            :class="
              activeTab === t.id
                ? 'bg-primary text-white shadow-primary/20 scale-[1.02]'
                : 'bg-surface hover:bg-surface-hover text-text-muted hover:text-text border border-border/60'
            "
          >
            <component :is="t.icon" class="w-4 h-4" />
            <span>{{ t.label }}</span>
          </button>
        </div>

        <!-- Filter Row: Levels + Search + Status -->
        <div class="flex flex-col md:flex-row items-stretch md:items-center justify-between gap-4 bg-surface border border-border rounded-2xl p-4 shadow-xs">
          <!-- CEFR Levels (até o nível do aluno; admins veem todos) -->
          <div class="flex items-center gap-1.5 overflow-x-auto pb-1 md:pb-0 scrollbar-none">
            <button
              v-for="lvl in availableCefrLevels"
              :key="lvl"
              type="button"
              @click="filterLevel = lvl"
              class="px-3 py-1.5 rounded-xl text-xs font-bold transition-all shrink-0 cursor-pointer"
              :class="
                filterLevel === lvl
                  ? 'bg-primary text-white shadow-xs font-black'
                  : 'bg-bg text-text-muted hover:text-text hover:bg-surface-hover border border-border/50'
              "
            >
              {{ lvl }}
            </button>
          </div>

          <div class="flex items-center gap-3">
            <!-- Status Filter -->
            <div class="flex items-center p-1 bg-bg border border-border rounded-xl">
              <button
                v-for="st in ['all', 'pending', 'done'] as const"
                :key="st"
                type="button"
                @click="statusFilter = st"
                class="px-2.5 py-1 rounded-lg text-[0.7rem] font-bold capitalize transition-colors"
                :class="
                  statusFilter === st
                    ? 'bg-primary text-white shadow-xs'
                    : 'text-text-muted hover:text-text'
                "
              >
                {{ st }}
              </button>
            </div>

            <!-- Search Bar -->
            <div class="relative w-full md:w-56">
              <Search class="w-3.5 h-3.5 absolute left-3 top-1/2 -translate-y-1/2 text-text-muted" />
              <input
                v-model="searchQuery"
                type="text"
                placeholder="Search..."
                class="w-full pl-8 pr-7 py-1.5 rounded-xl bg-bg border border-border text-text text-xs outline-none focus:border-primary transition-colors"
              />
              <button
                v-if="searchQuery"
                type="button"
                @click="searchQuery = ''"
                class="absolute right-2 top-1/2 -translate-y-1/2 text-text-muted hover:text-text"
              >
                <X class="w-3 h-3" />
              </button>
            </div>
          </div>
        </div>

        <!-- Music Genre Filter Pills (if activeTab === 'musics') -->
        <div v-if="activeTab === 'musics'" class="flex items-center gap-2 overflow-x-auto pb-1 scrollbar-none">
          <button
            v-for="g in MUSIC_GENRES"
            :key="g"
            type="button"
            @click="musicGenre = g"
            class="px-3 py-1 rounded-full text-xs font-bold transition-all shrink-0 cursor-pointer"
            :class="
              musicGenre === g
                ? 'bg-primary text-white shadow-xs'
                : 'bg-surface hover:bg-surface-hover text-text-muted hover:text-text border border-border'
            "
          >
            {{ g }}
          </button>
        </div>

        <!-- Grid of Activities -->
        <div v-if="isLoading" class="py-24 text-center">
          <div class="w-10 h-10 border-4 border-primary/20 border-t-primary rounded-full animate-spin mx-auto mb-3"></div>
          <p class="text-xs font-bold text-text-muted">Loading activities...</p>
        </div>

        <div v-else-if="filteredList.length === 0" class="py-20 text-center text-text-muted border border-dashed border-border rounded-3xl bg-surface/30">
          No activities found matching your filters.
        </div>

        <div v-else class="space-y-8">
          <div class="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-6">
            <ActivityCard
              v-for="item in displayedItems"
              :key="item.id || item.slug || item.url"
              :title="item.title || item.name"
              :description="item.description || item.artist"
              :image-url="item.image || item.thumbnail || item.thumbnail_url"
              :emoji="item.emoji || item.icon"
              :status="isItemCompleted(item) ? 'done' : 'pending'"
              :meta="[
                { icon: BookOpen, label: item.level || effectiveLevel },
                ...(item.card_count ? [{ icon: FileBox, label: `${item.card_count} cards` }] : []),
                ...(item.genre ? [{ icon: Music, label: item.genre }] : []),
              ]"
              @click="handleSelectActivity(item)"
            />
          </div>

          <!-- Load More Button -->
          <div v-if="hasMore" class="flex justify-center pt-4">
            <button
              type="button"
              @click="visibleCount += 12"
              class="px-6 py-3 bg-surface hover:bg-surface-hover border border-border hover:border-primary/50 text-text font-bold text-sm rounded-2xl transition-all shadow-sm flex items-center gap-2 cursor-pointer group"
            >
              <span>Load More ({{ filteredList.length - visibleCount }} remaining)</span>
              <ChevronDown class="w-4 h-4 group-hover:translate-y-0.5 transition-transform" />
            </button>
          </div>
        </div>

    <!-- Activity Viewer Modal -->
    <ActivityViewerModal
      :is-open="Boolean(selectedActivity)"
      :activity="selectedActivity"
      :is-done="isItemCompleted(selectedActivity)"
      :submitting="isSubmittingCompletion"
      @close="selectedActivity = null"
      @mark-done="handleMarkDone"
      @mark-pending="handleMarkPending"
    />
  </div>
</template>
