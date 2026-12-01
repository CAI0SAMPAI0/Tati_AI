<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue';
import { useRoute } from 'vue-router';
import { ChevronRight, RotateCcw, X } from 'lucide-vue-next';
import { apiGet } from '@/api/client';
import { useAuth } from '@/composables/useAuth';
import { useStreakAndTrophies } from '@/composables/useStreakAndTrophies';
import { DEFAULT_AVATAR_URL } from '@/constants/user';
import { CEFR_LEVELS } from '@/constants/levels';
import CompetitionTrophyIcon from '@/components/icons/CompetitionTrophyIcon.vue';
import PodiumCrownIcon from '@/components/icons/PodiumCrownIcon.vue';
import StreakFlameIcon from '@/components/icons/StreakFlameIcon.vue';
import StarMilestoneIcon from '@/components/icons/StarMilestoneIcon.vue';
import RankBarsIcon from '@/components/icons/RankBarsIcon.vue';
import LessonPlayIcon from '@/components/icons/LessonPlayIcon.vue';
import TaskCheckIcon from '@/components/icons/TaskCheckIcon.vue';
import CycleClockIcon from '@/components/icons/CycleClockIcon.vue';
import ParticipantsUsersIcon from '@/components/icons/ParticipantsUsersIcon.vue';
import HelpCircleIcon from '@/components/icons/HelpCircleIcon.vue';
import SearchMagnifierIcon from '@/components/icons/SearchMagnifierIcon.vue';
import ChatBubbleIcon from '@/components/icons/ChatBubbleIcon.vue';
import GoalsTargetIcon from '@/components/icons/GoalsTargetIcon.vue';

interface RankingEntry {
  position?: number;
  username: string;
  name?: string;
  score: number;
  total_xp?: number;
  level?: string;
  avatar_url?: string;
  streak_count?: number;
  is_current_user?: boolean;
}

interface RankedParticipant extends RankingEntry {
  rank: number;
  displayName: string;
  initials: string;
  color: string;
}

interface UserPositionResponse {
  position: number;
  score: number;
  total_students: number;
  is_staff?: boolean;
}

type RankingCycle = 'current' | 'previous';
type RankingScope = 'global' | 'level';

const AVATAR_PALETTE = [
  '#7970c4',
  '#578b89',
  '#b47f63',
  '#56867a',
  '#6a84b6',
  '#ad7f98',
  '#a28b62',
  '#8c79af',
  '#698f9b',
  '#ac806a',
];

const MILESTONE_STEPS = [250, 500, 1000, 2000, 3500, 5000, 10000];

const POINT_RULES = [
  { icon: LessonPlayIcon, name: 'Practice on Voice Mode', points: '+30 pts' },
  { icon: TaskCheckIcon, name: 'Complete an activity', points: '+25 pts' },
  { icon: ChatBubbleIcon, name: 'Chat with the AI', points: '+15 pts' },
  { icon: GoalsTargetIcon, name: 'Complete the Weekly Goal', points: '+100 pts' },
];

const route = useRoute();
const { user } = useAuth();
const { currentStreak } = useStreakAndTrophies();

const selectedCycle = ref<RankingCycle>('current');
const rankingMode = ref<RankingScope>('global');
const selectedLevel = ref<string>('B1');
const hasUserPickedLevel = ref(false);
const searchQuery = ref('');
const isRulesOpen = ref(false);
const isLoading = ref(true);
const hasLoadedOnce = ref(false);
const loadError = ref(false);

const top15Entries = ref<RankingEntry[]>([]);
const levelRankings = ref<Record<string, RankingEntry[]>>({});
const positionInfo = ref<UserPositionResponse | null>(null);
const brokenAvatars = ref<Record<string, boolean>>({});

<<<<<<< Updated upstream
const now = new Date();
const currentYear = now.getFullYear();
const currentMonth = now.getMonth() + 1;

const prevDate = new Date(currentYear, currentMonth - 2, 1);
const prevYear = prevDate.getFullYear();
const prevMonth = prevDate.getMonth() + 1;
=======
const rulesDialogRef = ref<HTMLElement | null>(null);
let previousFocusedEl: HTMLElement | null = null;
let latestRequestId = 0;

interface BrazilCalendarNow {
  year: number;
  month: number;
  day: number;
}

function getBrazilCalendarNow(): BrazilCalendarNow {
  try {
    const parts = new Intl.DateTimeFormat('en-CA', {
      timeZone: 'America/Sao_Paulo',
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
    }).formatToParts(new Date());
    const year = Number(parts.find((p) => p.type === 'year')?.value);
    const month = Number(parts.find((p) => p.type === 'month')?.value);
    const day = Number(parts.find((p) => p.type === 'day')?.value);
    if (year > 2020 && month >= 1 && month <= 12 && day >= 1 && day <= 31) {
      return { year, month, day };
    }
  } catch {
    // Fallback para o relógio local se o navegador não suportar timeZone
  }
  const fallback = new Date();
  return {
    year: fallback.getFullYear(),
    month: fallback.getMonth() + 1,
    day: fallback.getDate(),
  };
}

const calendar = ref<BrazilCalendarNow>(getBrazilCalendarNow());

const currentYear = computed(() => calendar.value.year);
const currentMonth = computed(() => calendar.value.month);
const prevYear = computed(() => (currentMonth.value === 1 ? currentYear.value - 1 : currentYear.value));
const prevMonth = computed(() => (currentMonth.value === 1 ? 12 : currentMonth.value - 1));
>>>>>>> Stashed changes

function formatCycleMonth(year: number, month: number): string {
  return new Intl.DateTimeFormat('pt-BR', {
    month: 'long',
    year: 'numeric',
    timeZone: 'UTC',
  }).format(new Date(Date.UTC(year, month - 1, 1)));
}

const currentMonthLabel = computed(() => formatCycleMonth(currentYear.value, currentMonth.value));
const previousMonthLabel = computed(() => formatCycleMonth(prevYear.value, prevMonth.value));
const activeCycleLabel = computed(() =>
  selectedCycle.value === 'current' ? currentMonthLabel.value : previousMonthLabel.value
);

const daysRemainingInCycle = computed(() => {
  const daysInMonth = new Date(Date.UTC(currentYear.value, currentMonth.value, 0)).getUTCDate();
  return Math.max(0, daysInMonth - calendar.value.day);
});

const cycleCountdownTitle = computed(() => {
  if (selectedCycle.value !== 'current') return 'Results finalized';
  if (daysRemainingInCycle.value === 0) return 'Last hours of this cycle!';
  if (daysRemainingInCycle.value === 1) return '1 day left until the next cycle';
  return `${daysRemainingInCycle.value} days left until the next cycle`;
});

function getInitials(name?: string, username?: string): string {
  const raw = (name || username || '?').trim();
  if (!raw) return '?';
  const parts = raw.split(/\s+/).filter(Boolean);
  if (parts.length >= 2) {
    return `${Array.from(parts[0])[0] || ''}${Array.from(parts[parts.length - 1])[0] || ''}`.toUpperCase();
  }
  return Array.from(raw).slice(0, 2).join('').toUpperCase();
}

function getColorForUser(key: string): string {
  let hash = 0;
  for (let i = 0; i < key.length; i++) {
    hash = (hash * 31 + key.charCodeAt(i)) >>> 0;
  }
  return AVATAR_PALETTE[hash % AVATAR_PALETTE.length];
}

function hasCustomAvatar(entry: RankingEntry): boolean {
  const url = entry.avatar_url;
  if (!url || typeof url !== 'string') return false;
  if (brokenAvatars.value[entry.username]) return false;
  if (url === DEFAULT_AVATAR_URL || url.includes('/avatar/avatar_tati')) return false;
  return true;
}

function markAvatarBroken(username: string) {
  brokenAvatars.value = { ...brokenAvatars.value, [username]: true };
}

function formatPoints(value: number): string {
  return Math.max(0, Math.round(value || 0)).toLocaleString('pt-BR');
}

function isRecord(val: unknown): val is Record<string, unknown> {
  return typeof val === 'object' && val !== null && !Array.isArray(val);
}

function normalizeEntry(raw: unknown): RankingEntry | null {
  if (!isRecord(raw) || typeof raw.username !== 'string') return null;
  const numericScore =
    typeof raw.score === 'number'
      ? raw.score
      : typeof raw.total_xp === 'number'
        ? raw.total_xp
        : Number(raw.score ?? raw.total_xp ?? 0);
  if (!Number.isFinite(numericScore)) return null;
  return {
    position: typeof raw.position === 'number' ? raw.position : undefined,
    username: raw.username,
    name: typeof raw.name === 'string' && raw.name.trim() ? raw.name.trim() : raw.username,
    score: numericScore,
    total_xp: typeof raw.total_xp === 'number' ? raw.total_xp : numericScore,
    level: typeof raw.level === 'string' && raw.level.trim() ? raw.level.trim().toUpperCase() : 'A1',
    avatar_url: typeof raw.avatar_url === 'string' ? raw.avatar_url : undefined,
    streak_count: typeof raw.streak_count === 'number' ? raw.streak_count : 0,
    is_current_user: Boolean(raw.is_current_user),
  };
}

function normalizeEntryList(raw: unknown): RankingEntry[] {
  const source = Array.isArray(raw) ? raw : isRecord(raw) && Array.isArray(raw.data) ? raw.data : [];
  return source.map(normalizeEntry).filter((item): item is RankingEntry => item !== null);
}

// Consolida todos os alunos ativos do ciclo combinando a ordem oficial do top15 com os demais níveis
const allGlobalEntries = computed<RankingEntry[]>(() => {
  const seen = new Set<string>();
  const ordered: RankingEntry[] = [];

  for (const item of top15Entries.value) {
    if (!seen.has(item.username)) {
      seen.add(item.username);
      ordered.push(item);
    }
  }

  const remaining: RankingEntry[] = [];
  for (const lvl of CEFR_LEVELS) {
    const list = levelRankings.value[lvl] || [];
    for (const item of list) {
      if (!seen.has(item.username)) {
        seen.add(item.username);
        remaining.push(item);
      }
    }
  }

  remaining.sort((a, b) => b.score - a.score || (a.name || a.username).localeCompare(b.name || b.username));
  return [...ordered, ...remaining];
});

const rawScopeEntries = computed<RankingEntry[]>(() => {
  if (rankingMode.value === 'global') {
    return allGlobalEntries.value;
  }
  return levelRankings.value[selectedLevel.value] || [];
});

const rankedParticipants = computed<RankedParticipant[]>(() =>
  rawScopeEntries.value.map((entry, idx) => {
    const displayName = entry.name || entry.username;
    return {
      ...entry,
      rank: idx + 1,
      displayName,
      initials: getInitials(entry.name, entry.username),
      color: getColorForUser(entry.username),
    };
  })
);

const visibleParticipants = computed<RankedParticipant[]>(() => {
  const q = searchQuery.value.trim().toLocaleLowerCase('pt-BR');
  if (!q) return rankedParticipants.value;
  return rankedParticipants.value.filter(
    (p) =>
      p.displayName.toLocaleLowerCase('pt-BR').includes(q) ||
      p.username.toLocaleLowerCase('pt-BR').includes(q) ||
      (p.level || '').toLocaleLowerCase('pt-BR').includes(q)
  );
});

<<<<<<< Updated upstream
async function loadRankings() {
  isLoading.value = true;
  const queryParams =
    selectedCycle.value === 'previous' ? `?year=${prevYear}&month=${prevMonth}` : '';
=======
const podiumParticipants = computed<RankedParticipant[]>(() => {
  const first = rankedParticipants.value[0];
  const second = rankedParticipants.value[1];
  const third = rankedParticipants.value[2];
  return [second, first, third].filter((item): item is RankedParticipant => Boolean(item));
});

const totalParticipantsCount = computed(() => {
  if (rankingMode.value === 'level') {
    return rankedParticipants.value.length;
  }
  const fromLevels = CEFR_LEVELS.reduce((acc, lvl) => acc + (levelRankings.value[lvl]?.length || 0), 0);
  const fromPos = positionInfo.value?.total_students || 0;
  return Math.max(allGlobalEntries.value.length, fromLevels, fromPos);
});

const currentUsername = computed(() => user.value?.username || '');

function isMe(entry: RankingEntry): boolean {
  return Boolean(entry.is_current_user) || (Boolean(currentUsername.value) && entry.username === currentUsername.value);
}

const myEntryInScope = computed<RankedParticipant | null>(
  () => rankedParticipants.value.find((p) => isMe(p)) || null
);

const myEntryInGlobal = computed<RankingEntry | null>(
  () => allGlobalEntries.value.find((p) => isMe(p)) || null
);

const isStaffAccount = computed(() => {
  if (positionInfo.value?.is_staff) return true;
  const role = String((user.value as any)?.role || '').toLowerCase();
  return ['teacher', 'professor', 'professora', 'admin', 'administrator', 'programador', 'programmer'].includes(role);
});

const userCefrLevel = computed(() => {
  const raw = String(myEntryInGlobal.value?.level || user.value?.level || 'A1').toUpperCase();
  return (CEFR_LEVELS as readonly string[]).includes(raw) ? raw : 'A1';
});

const myRankDisplay = computed(() => {
  if (myEntryInScope.value) {
    return `${myEntryInScope.value.rank}º`;
  }
  if (rankingMode.value === 'global' && positionInfo.value && positionInfo.value.position > 0 && myCyclePoints.value > 0) {
    return `${positionInfo.value.position}º`;
  }
  return '—';
});

const myRankBadge = computed(() => {
  if (isStaffAccount.value) return 'Equipe';
  const rank = myEntryInScope.value?.rank;
  if (rank === 1) return 'Top 1';
  if (rank && rank <= 3) return 'Pódio';
  if (rank && rank <= 10) return 'Top 10';
  return `Nível ${userCefrLevel.value}`;
});

const myRankSubtitle = computed(() => {
  if (isStaffAccount.value) return 'Institutional account (not competing)';
  if (myEntryInScope.value) {
    return rankingMode.value === 'global'
      ? `Among ${totalParticipantsCount.value} active participants`
      : `In the ${selectedLevel.value} level ranking`;
  }
  return selectedCycle.value === 'current'
    ? 'Score points this month to enter the ranking'
    : 'No points registered in this cycle';
});

const myCyclePoints = computed(() => {
  if (myEntryInGlobal.value) return myEntryInGlobal.value.score;
  if (myEntryInScope.value) return myEntryInScope.value.score;
  if (isStaffAccount.value && positionInfo.value?.score) return positionInfo.value.score;
  return 0;
});

const myPointsSubtitle = computed(() => {
  if (isStaffAccount.value) return 'XP earned from the beginning';
  return selectedCycle.value === 'current'
    ? `Score in ${currentMonthLabel.value}`
    : `Cycle ended (${previousMonthLabel.value})`;
});

const effectiveStreak = computed(() => {
  if (currentStreak.value > 0) return currentStreak.value;
  return myEntryInGlobal.value?.streak_count || 0;
});

const myStreakDisplay = computed(() => {
  const days = effectiveStreak.value;
  return `${days} ${days === 1 ? 'day' : 'days'}`;
});

const myStreakSubtitle = computed(() => {
  if (effectiveStreak.value >= 7) return 'You are creating a habit!';
  if (effectiveStreak.value >= 1) return 'Keep up the daily pace!';
  return 'Practice today to start your streak!';
});

const nextMilestone = computed(() => {
  const pts = myCyclePoints.value;
  for (const step of MILESTONE_STEPS) {
    if (pts < step) return step;
  }
  return Math.ceil((pts + 1) / 5000) * 5000;
});

const milestoneProgressPercent = computed(() => {
  const target = nextMilestone.value;
  if (target <= 0) return 0;
  return Math.min(100, Math.round((myCyclePoints.value / target) * 100));
});

const pointsToNextMilestone = computed(() => Math.max(0, nextMilestone.value - myCyclePoints.value));

async function loadRankings(silent = false) {
  const requestId = ++latestRequestId;
  calendar.value = getBrazilCalendarNow();

  const targetYear = selectedCycle.value === 'previous' ? prevYear.value : currentYear.value;
  const targetMonth = selectedCycle.value === 'previous' ? prevMonth.value : currentMonth.value;
  const query = `?year=${targetYear}&month=${targetMonth}`;

  if (!silent || !hasLoadedOnce.value) {
    isLoading.value = true;
  }
  loadError.value = false;
>>>>>>> Stashed changes

  try {
    const [top15Res, byLevelRes, posRes] = await Promise.allSettled([
      apiGet<unknown>(`/users/progress/ranking/top15${query}`),
      apiGet<unknown>(`/users/progress/ranking/by-level${query}`),
      apiGet<UserPositionResponse>(`/users/progress/ranking/position${query}`),
    ]);

    if (requestId !== latestRequestId) return;

    let anySuccess = false;

    if (top15Res.status === 'fulfilled' && top15Res.value) {
      top15Entries.value = normalizeEntryList(top15Res.value);
      anySuccess = true;
    } else if (!silent) {
      top15Entries.value = [];
    }

    if (byLevelRes.status === 'fulfilled' && isRecord(byLevelRes.value)) {
      const rawMap = isRecord(byLevelRes.value.data) ? byLevelRes.value.data : byLevelRes.value;
      const parsedLevels: Record<string, RankingEntry[]> = {};
      for (const lvl of CEFR_LEVELS) {
        parsedLevels[lvl] = normalizeEntryList(rawMap[lvl]);
      }
      levelRankings.value = parsedLevels;

      if (!top15Entries.value.length && Array.isArray(rawMap.top15)) {
        top15Entries.value = normalizeEntryList(rawMap.top15);
      }

      if (!hasUserPickedLevel.value) {
        const apiLevel = typeof rawMap.user_level === 'string' ? rawMap.user_level.toUpperCase() : '';
        const candidate = apiLevel || userCefrLevel.value;
        if ((CEFR_LEVELS as readonly string[]).includes(candidate)) {
          selectedLevel.value = candidate;
        }
      }
      anySuccess = true;
    } else if (!silent) {
      levelRankings.value = {};
    }

    if (posRes.status === 'fulfilled' && posRes.value && isRecord(posRes.value)) {
      positionInfo.value = {
        position: Number(posRes.value.position || 0),
        score: Number(posRes.value.score || 0),
        total_students: Number(posRes.value.total_students || 0),
        is_staff: Boolean(posRes.value.is_staff),
      };
    }

    if (!anySuccess) {
      loadError.value = true;
    } else {
      hasLoadedOnce.value = true;
    }
  } catch (err) {
    if (requestId !== latestRequestId) return;
    loadError.value = true;
    console.error('[Competitions] Erro ao carregar ranking:', err);
  } finally {
    if (requestId === latestRequestId) {
      isLoading.value = false;
    }
  }
}

function handleSelectCycle(cycle: RankingCycle) {
  if (selectedCycle.value === cycle) return;
  selectedCycle.value = cycle;
  void loadRankings(false);
}

function handleSelectLevel(lvl: string) {
  hasUserPickedLevel.value = true;
  selectedLevel.value = lvl;
}

function cycleFromQuery(value: unknown): RankingCycle {
  const raw = Array.isArray(value) ? value[0] : value;
  return raw === 'previous' || raw === 'prev' ? 'previous' : 'current';
}

function handleRealtimeRefresh() {
  void loadRankings(true);
}

function trapRulesFocus(event: KeyboardEvent) {
  if (event.key === 'Escape') {
    isRulesOpen.value = false;
    return;
  }
  if (event.key !== 'Tab') return;
  const focusables = rulesDialogRef.value?.querySelectorAll<HTMLElement>(
    'button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])'
  );
  if (!focusables || focusables.length === 0) return;
  const first = focusables[0];
  const last = focusables[focusables.length - 1];
  if (event.shiftKey && (document.activeElement === first || document.activeElement === rulesDialogRef.value)) {
    event.preventDefault();
    last.focus();
  } else if (!event.shiftKey && (document.activeElement === last || document.activeElement === rulesDialogRef.value)) {
    event.preventDefault();
    first.focus();
  }
}

watch(isRulesOpen, async (open) => {
  if (open) {
    previousFocusedEl = document.activeElement as HTMLElement | null;
    await nextTick();
    rulesDialogRef.value?.focus();
  } else {
    previousFocusedEl?.focus();
  }
});

watch(
  () => user.value?.level,
  (lvl) => {
    if (!hasUserPickedLevel.value && lvl) {
      const norm = lvl.toUpperCase();
      if ((CEFR_LEVELS as readonly string[]).includes(norm)) {
        selectedLevel.value = norm;
      }
    }
  },
  { immediate: true }
);

watch(
  () => route.query.cycle,
  (val) => {
    const nextCycle = cycleFromQuery(val);
    if (selectedCycle.value !== nextCycle) {
      selectedCycle.value = nextCycle;
      void loadRankings(false);
    }
  }
);

onMounted(() => {
  selectedCycle.value = cycleFromQuery(route.query.cycle);
  void loadRankings(false);

  if (typeof window !== 'undefined') {
    window.addEventListener('competition-updated', handleRealtimeRefresh);
    window.addEventListener('competition_updated', handleRealtimeRefresh);
    window.addEventListener('tati_activity_completed', handleRealtimeRefresh);
  }
});

onUnmounted(() => {
  latestRequestId++;
  if (typeof window !== 'undefined') {
    window.removeEventListener('competition-updated', handleRealtimeRefresh);
    window.removeEventListener('competition_updated', handleRealtimeRefresh);
    window.removeEventListener('tati_activity_completed', handleRealtimeRefresh);
  }
});
</script>

<template>
  <div class="w-full lg:h-[calc(100dvh-4rem)] lg:max-h-[calc(100dvh-4rem)] lg:overflow-hidden animate-fade-in">
    <div
      class="mx-auto w-full max-w-[1440px] px-4 sm:px-6 md:px-8 xl:px-10 lg:h-full lg:grid lg:grid-cols-[minmax(0,1fr)_292px] xl:grid-cols-[minmax(0,1fr)_320px] lg:gap-6 xl:gap-8"
    >
      <!-- COLUNA PRINCIPAL (Scroll independente no desktop) -->
      <section
        aria-label="Ranking de competições"
        class="min-w-0 py-6 md:py-8 lg:h-full lg:overflow-y-auto lg:overscroll-contain custom-scrollbar lg:pr-2 space-y-7"
      >
        <!-- Cabeçalho da Página -->
        <header class="flex flex-wrap items-end justify-between gap-4">
          <div>
            <div
              class="mb-2.5 flex items-center gap-2 text-[11px] sm:text-xs font-bold uppercase tracking-[0.16em] text-primary dark:text-[#bfa2e6]"
            >
              <CompetitionTrophyIcon class="w-4 h-4 shrink-0" />
              <span>LEARN. EVOLVE. CONQUER.</span>
            </div>
            <h1 class="font-display text-2xl sm:text-3xl md:text-[34px] font-bold tracking-[-0.03em] text-text">
              Every achievement counts.
            </h1>
          </div>

          <button
            type="button"
            class="flex min-h-[42px] items-center gap-2 rounded-xl border border-border dark:border-white/10 bg-surface dark:bg-[#1a181f] px-4 text-sm font-medium text-text dark:text-[#d0c8db] hover:bg-surface-hover dark:hover:bg-[#25212d] transition-colors cursor-pointer shadow-sm"
            @click="isRulesOpen = true"
          >
            <HelpCircleIcon class="w-[17px] h-[17px] text-primary dark:text-[#c6a7f4]" />
            <span>How it works</span>
          </button>
        </header>

        <!-- 3 Cards de Estatísticas Pessoais (Dados Reais da API) -->
        <div class="grid gap-3.5 sm:grid-cols-3">
          <!-- Card 1: Sua posição -->
          <div
            class="flex items-center gap-3.5 rounded-xl border border-border dark:border-white/[0.08] bg-surface dark:bg-[#19171f] px-4 py-4 sm:px-5 sm:py-4.5 shadow-sm"
          >
            <span
              class="flex w-11 h-11 shrink-0 items-center justify-center rounded-xl bg-primary/10 dark:bg-[#ad88e1]/12 text-primary dark:text-[#bfa0ea]"
            >
              <RankBarsIcon class="w-[21px] h-[21px]" />
            </span>
            <div class="min-w-0 flex-1">
              <p class="text-xs sm:text-sm text-text-muted dark:text-[#aaa1b7]">Your position</p>
              <p class="mt-0.5 text-2xl font-bold leading-tight tracking-tight text-text tabular-nums">
                {{ myRankDisplay }}
              </p>
              <p class="mt-1 truncate text-[11px] text-text-subtle dark:text-[#8f869d]" :title="myRankSubtitle">
                {{ myRankSubtitle }}
              </p>
            </div>
            <span
              class="shrink-0 rounded-md px-2 py-1 text-[11px] font-semibold"
              :class="
                myEntryInScope && myEntryInScope.rank <= 3
                  ? 'bg-emerald-500/12 text-emerald-600 dark:text-[#82d9b6]'
                  : 'bg-primary/10 dark:bg-white/[0.06] text-primary dark:text-[#cbb5ec]'
              "
            >
              {{ myRankBadge }}
            </span>
          </div>

          <!-- Card 2: Seus pontos -->
          <div
            class="flex items-center gap-3.5 rounded-xl border border-border dark:border-white/[0.08] bg-surface dark:bg-[#19171f] px-4 py-4 sm:px-5 sm:py-4.5 shadow-sm"
          >
            <span
              class="flex w-11 h-11 shrink-0 items-center justify-center rounded-xl bg-primary/10 dark:bg-[#ad88e1]/12 text-primary dark:text-[#bfa0ea]"
            >
              <StarMilestoneIcon class="w-[21px] h-[21px]" />
            </span>
            <div class="min-w-0 flex-1">
              <p class="text-xs sm:text-sm text-text-muted dark:text-[#aaa1b7]">Your points</p>
              <p class="mt-0.5 text-2xl font-bold leading-tight tracking-tight text-text tabular-nums">
                {{ formatPoints(myCyclePoints) }}
                <span class="ml-1 text-xs font-normal text-text-muted dark:text-[#a49aad]">pts</span>
              </p>
              <p class="mt-1 truncate text-[11px] text-text-subtle dark:text-[#8f869d]" :title="myPointsSubtitle">
                {{ myPointsSubtitle }}
              </p>
            </div>
          </div>

          <!-- Card 3: Sua sequência -->
          <div
            class="flex items-center gap-3.5 rounded-xl border border-border dark:border-white/[0.08] bg-surface dark:bg-[#19171f] px-4 py-4 sm:px-5 sm:py-4.5 shadow-sm"
          >
            <span
              class="flex w-11 h-11 shrink-0 items-center justify-center rounded-xl bg-amber-500/12 dark:bg-[#b77f42]/12 text-amber-600 dark:text-[#efb776]"
            >
              <StreakFlameIcon class="w-[21px] h-[21px]" />
            </span>
            <div class="min-w-0 flex-1">
              <p class="text-xs sm:text-sm text-text-muted dark:text-[#aaa1b7]">Your streak</p>
              <p class="mt-0.5 text-2xl font-bold leading-tight tracking-tight text-text tabular-nums">
                {{ myStreakDisplay }}
              </p>
              <p class="mt-1 truncate text-[11px] text-text-subtle dark:text-[#8f869d]" :title="myStreakSubtitle">
                {{ myStreakSubtitle }}
              </p>
            </div>
            <StreakFlameIcon
              class="hidden sm:block w-7 h-7 shrink-0 transition-opacity"
              :class="effectiveStreak > 0 ? 'text-amber-500 dark:text-[#e4ac69]' : 'text-text-subtle/40'"
            />
          </div>
        </div>

        <!-- Barra de Abas (Ciclo + Escopo Global / Por nível) -->
        <div>
          <div class="mb-4 flex flex-wrap items-center justify-between gap-3">
            <div role="tablist" aria-label="Ciclo da competição" class="flex items-center gap-5 sm:gap-6">
              <button
                type="button"
                role="tab"
                :aria-selected="selectedCycle === 'current'"
                class="min-h-[42px] border-b-2 pb-2 text-sm font-semibold transition-colors cursor-pointer flex items-center gap-2"
                :class="
                  selectedCycle === 'current'
                    ? 'border-primary dark:border-[#ba99eb] text-primary dark:text-[#d5bbfa]'
                    : 'border-transparent text-text-muted dark:text-[#aaa1b6] hover:text-text'
                "
                @click="handleSelectCycle('current')"
              >
                <span>CURRENT RANKING</span>
                <span class="inline-block w-2 h-2 rounded-full bg-emerald-500 dark:bg-[#7cd0ab] animate-pulse"></span>
              </button>

              <button
                type="button"
                role="tab"
                :aria-selected="selectedCycle === 'previous'"
                class="min-h-[42px] border-b-2 pb-2 text-sm font-semibold transition-colors cursor-pointer"
                :class="
                  selectedCycle === 'previous'
                    ? 'border-primary dark:border-[#ba99eb] text-primary dark:text-[#d5bbfa]'
                    : 'border-transparent text-text-muted dark:text-[#aaa1b6] hover:text-text'
                "
                @click="handleSelectCycle('previous')"
              >
                Hall of Fame
              </button>
            </div>

            <div
              role="group"
              aria-label="Filtro de escopo"
              class="inline-flex rounded-xl border border-border dark:border-white/[0.08] bg-bg-secondary dark:bg-[#18161e] p-1"
            >
              <button
                type="button"
                :aria-pressed="rankingMode === 'global'"
                class="min-h-[36px] rounded-lg px-4 text-xs sm:text-sm font-semibold transition-all cursor-pointer"
                :class="
                  rankingMode === 'global'
                    ? 'bg-surface dark:bg-[#38303f] text-primary dark:text-[#e1cefa] shadow-sm'
                    : 'text-text-muted dark:text-[#b1a6bf] hover:text-text'
                "
                @click="rankingMode = 'global'"
              >
                Global
              </button>
              <button
                type="button"
                :aria-pressed="rankingMode === 'level'"
                class="min-h-[36px] rounded-lg px-4 text-xs sm:text-sm font-semibold transition-all cursor-pointer"
                :class="
                  rankingMode === 'level'
                    ? 'bg-surface dark:bg-[#38303f] text-primary dark:text-[#e1cefa] shadow-sm'
                    : 'text-text-muted dark:text-[#b1a6bf] hover:text-text'
                "
                @click="rankingMode = 'level'"
              >
                By Level
              </button>
            </div>
          </div>

          <!-- Card Principal do Ranking -->
          <div
            class="overflow-hidden rounded-2xl border border-border dark:border-[#ae8cd8]/15 bg-surface dark:bg-[#1a1721] shadow-sm"
          >
            <!-- Barra Superior do Card (Mês + Status + Participantes) -->
            <div
              class="flex flex-wrap items-center justify-between gap-3 border-b border-border dark:border-white/[0.06] px-4 sm:px-5 py-3.5"
            >
              <div class="flex flex-wrap items-center gap-2 text-sm font-semibold capitalize text-text">
                <CompetitionTrophyIcon class="w-[17px] h-[17px] text-primary dark:text-[#c2a4ee] shrink-0" />
                <span>{{ activeCycleLabel }}</span>
                <span
                  class="ml-0.5 rounded-md border px-2 py-0.5 text-[11px] font-semibold normal-case"
                  :class="
                    selectedCycle === 'current'
                      ? 'border-emerald-500/25 bg-emerald-500/10 text-emerald-600 dark:border-[#80cfad]/20 dark:bg-[#80cfad]/10 dark:text-[#8ed7b6]'
                      : 'border-amber-500/25 bg-amber-500/10 text-amber-600 dark:border-[#e4ba72]/25 dark:text-[#e4ba72]'
                  "
                >
                  {{ selectedCycle === 'current' ? 'Live' : 'Ended' }}
                </span>
              </div>

              <span class="flex items-center gap-1.5 text-xs font-medium text-text-muted dark:text-[#b5a9c1]">
                <ParticipantsUsersIcon class="w-4 h-4 shrink-0" />
                <span>
                  {{ totalParticipantsCount }}
                  {{ totalParticipantsCount === 1 ? 'participant' : 'participants' }}
                </span>
              </span>
            </div>

            <!-- Filtro de Nível CEFR (quando 'Por nível' está ativo) -->
            <div
              v-if="rankingMode === 'level'"
              class="flex flex-wrap items-center justify-between gap-3 border-b border-border dark:border-white/[0.06] bg-bg-secondary/40 dark:bg-[#17141d]/70 px-4 sm:px-5 py-3"
            >
              <span class="text-xs font-semibold text-text-muted dark:text-[#b5a9c1]">
                Select the level to filter the ranking:
              </span>
              <div role="group" aria-label="Níveis CEFR" class="flex flex-wrap gap-1.5">
                <button
                  v-for="lvl in CEFR_LEVELS"
                  :key="lvl"
                  type="button"
                  :aria-pressed="selectedLevel === lvl"
                  class="min-h-[34px] min-w-[42px] rounded-lg border px-3 text-xs font-bold transition-all cursor-pointer"
                  :class="
                    selectedLevel === lvl
                      ? 'border-primary dark:border-[#b99adf] bg-primary/15 dark:bg-[#342844] text-primary dark:text-[#e5d4fc]'
                      : 'border-border dark:border-white/10 bg-surface dark:bg-[#221d2b] text-text-muted hover:text-text'
                  "
                  @click="handleSelectLevel(lvl)"
                >
                  {{ lvl }}
                </button>
              </div>
            </div>

            <!-- Estado de Carregamento -->
            <div v-if="isLoading" role="status" aria-live="polite" class="px-6 py-20 text-center">
              <div
                aria-hidden="true"
                class="mx-auto mb-3.5 w-9 h-9 rounded-full border-4 border-primary/20 border-t-primary animate-spin"
              ></div>
              <p class="text-sm font-medium text-text-muted">Loading ranking...</p>
            </div>

            <!-- Estado de Erro -->
            <div v-else-if="loadError" role="alert" class="px-6 py-16 text-center">
              <CompetitionTrophyIcon class="mx-auto mb-3 w-10 h-10 text-primary/70 dark:text-[#c2a4ee]" />
              <h2 class="text-base font-bold text-text">Failed to load the ranking at the moment.</h2>
              <p class="mt-1.5 text-xs sm:text-sm text-text-muted">
                Please check your connection and try again shortly.
              </p>
              <button
                type="button"
                class="mt-5 inline-flex min-h-[40px] items-center gap-2 rounded-xl bg-primary px-5 text-xs sm:text-sm font-semibold text-white hover:bg-primary-hover transition-colors cursor-pointer"
                @click="loadRankings(false)"
              >
                <RotateCcw class="w-4 h-4" />
                <span>Try Again</span>
              </button>
            </div>

            <!-- Estado Vazio -->
            <div v-else-if="rankedParticipants.length === 0" class="px-6 py-16 text-center">
              <CompetitionTrophyIcon class="mx-auto mb-3 w-11 h-11 text-primary/60 dark:text-[#c2a4ee]/70" />
              <h2 class="text-base sm:text-lg font-bold text-text">
                {{
                  selectedCycle === 'current'
                    ? 'The podium for this filter is waiting for you!'
                    : 'No records found for this period.'
                }}
              </h2>
              <p class="mx-auto mt-2 max-w-md text-xs sm:text-sm leading-6 text-text-muted">
                {{
                  selectedCycle === 'current'
                    ? 'Complete activities in the Hub or practice conversation to launch the leaderboard.'
                    : 'There were no scores recorded for this level in the selected cycle.'
                }}
              </p>
            </div>

            <!-- Conteúdo: Pódio + Tabela de Classificação Geral -->
            <template v-else>
              <!-- Pódio Top 3 -->
              <div class="relative isolate px-3 pb-0 pt-8 sm:px-8">
                <div
                  class="pointer-events-none absolute inset-0 -z-10 bg-[radial-gradient(ellipse_at_50%_55%,rgba(130,94,138,0.14),transparent_68%)] dark:bg-[radial-gradient(ellipse_at_50%_55%,#8662b026,transparent_65%)]"
                ></div>

                <div
                  class="mb-5 text-center text-[11px] sm:text-xs font-semibold uppercase tracking-[0.2em] text-text-muted dark:text-[#ad9abb]"
                >
                  {{ selectedCycle === 'current' ? 'THE MONTH\'S HIGHLIGHTS' : 'WHO MADE HISTORY' }}
                </div>

                <div class="flex min-h-[252px] sm:min-h-[268px] items-end justify-center gap-2 sm:gap-4">
                  <div
                    v-for="p in podiumParticipants"
                    :key="`${selectedCycle}-${rankingMode}-${p.username}`"
                    class="flex w-[31%] max-w-[184px] min-w-0 flex-col items-center text-center"
                    :class="p.rank === 1 ? 'z-10' : ''"
                  >
                    <PodiumCrownIcon
                      v-if="p.rank === 1"
                      class="mb-2 w-[30px] h-[23px] text-amber-500 dark:text-[#e9c77c] drop-shadow-sm"
                    />

                    <!-- Avatar com foto real ou iniciais da paleta -->
                    <div class="relative">
                      <div
                        class="flex items-center justify-center rounded-full border-[3px] overflow-hidden shadow-lg"
                        :class="
                          p.rank === 1
                            ? 'w-[68px] h-[68px] sm:w-[78px] sm:h-[78px] border-amber-400 dark:border-[#e9c77c] ring-8 ring-amber-400/10 dark:ring-[#e9c77c]/[0.06]'
                            : p.rank === 2
                              ? 'w-[54px] h-[54px] sm:w-[62px] sm:h-[62px] border-slate-300 dark:border-[#b7b5cc]'
                              : 'w-[54px] h-[54px] sm:w-[62px] sm:h-[62px] border-amber-600/80 dark:border-[#c99576]'
                        "
                        :style="!hasCustomAvatar(p) ? { backgroundColor: p.color } : undefined"
                      >
                        <img
                          v-if="hasCustomAvatar(p)"
                          :src="p.avatar_url"
                          :alt="p.displayName"
                          class="w-full h-full object-cover"
                          referrerpolicy="no-referrer"
                          @error="markAvatarBroken(p.username)"
                        />
                        <span
                          v-else
                          class="font-semibold text-white select-none"
                          :class="p.rank === 1 ? 'text-xl sm:text-2xl' : 'text-base sm:text-lg'"
                        >
                          {{ p.initials }}
                        </span>
                      </div>

                      <span
                        class="absolute -bottom-2 left-1/2 flex w-6 h-6 -translate-x-1/2 items-center justify-center rounded-full border-[3px] border-surface dark:border-[#211b2b] text-[11px] font-extrabold"
                        :class="
                          p.rank === 1
                            ? 'bg-amber-300 dark:bg-[#ebcb88] text-amber-950 dark:text-[#211b2b]'
                            : p.rank === 2
                              ? 'bg-slate-200 dark:bg-[#c2bfd3] text-slate-900 dark:text-[#211b2b]'
                              : 'bg-amber-600 dark:bg-[#d4a184] text-white dark:text-[#211b2b]'
                        "
                      >
                        {{ p.rank }}
                      </span>
                    </div>

                    <p
                      class="mt-4 w-full truncate px-1 text-xs sm:text-sm font-semibold text-text"
                      :title="p.displayName"
                    >
                      {{ p.displayName }}
                    </p>
                    <span
                      v-if="isMe(p)"
                      class="mt-0.5 rounded-full bg-primary/15 dark:bg-[#c8a7f2]/15 px-2 py-0.5 text-[10px] font-bold text-primary dark:text-[#d6b9fa]"
                    >
                      Você
                    </span>
                    <p
                      class="mb-3.5 mt-1 text-xs sm:text-sm font-bold tabular-nums"
                      :class="
                        p.rank === 1
                          ? 'text-amber-600 dark:text-[#edce87]'
                          : 'text-primary dark:text-[#c6afdf]'
                      "
                    >
                      {{ formatPoints(p.score) }}
                      <span class="text-[11px] font-normal opacity-85">pts</span>
                    </p>

                    <!-- Pedestal 3D -->
                    <div
                      class="flex w-full items-center justify-center rounded-t-xl border-x border-t"
                      :class="
                        p.rank === 1
                          ? 'h-20 border-primary/25 dark:border-[#a884d2]/30 bg-gradient-to-b from-primary/20 to-primary/5 dark:from-[#42304f] dark:to-[#292030]'
                          : p.rank === 2
                            ? 'h-14 border-border dark:border-[#9c91bc]/20 bg-gradient-to-b from-bg-secondary to-surface dark:from-[#302a3b] dark:to-[#231e2d]'
                            : 'h-10 border-amber-600/20 dark:border-[#bf9275]/20 bg-gradient-to-b from-amber-500/10 to-surface dark:from-[#352835] dark:to-[#251e2b]'
                      "
                    >
                      <span
                        class="text-2xl sm:text-3xl font-bold select-none"
                        :class="
                          p.rank === 1
                            ? 'text-primary dark:text-[#bda0d3]'
                            : 'text-text-subtle dark:text-[#9a8da9]'
                        "
                      >
                        {{ p.rank }}
                      </span>
                    </div>
                  </div>
                </div>
              </div>

              <!-- Barra de Busca da Classificação Geral -->
              <div
                class="flex flex-wrap items-center justify-between gap-3 border-y border-border dark:border-white/[0.07] bg-bg-secondary/60 dark:bg-[#17141d] px-4 sm:px-5 py-3.5"
              >
                <h2 class="text-sm font-semibold text-text">General Ranking</h2>

                <label
                  class="flex items-center gap-2 rounded-lg border border-border dark:border-white/[0.08] bg-surface dark:bg-[#211c29] px-3 py-1.5 text-text-muted dark:text-[#a99cb9] focus-within:border-primary dark:focus-within:border-[#b99adf]/60 transition-colors w-full sm:w-56"
                >
                  <SearchMagnifierIcon class="w-4 h-4 shrink-0" />
                  <input
                    v-model="searchQuery"
                    type="text"
                    aria-label="Search participant"
                    placeholder="Search participant..."
                    class="min-h-[24px] w-full bg-transparent text-xs sm:text-sm text-text outline-none placeholder:text-text-subtle dark:placeholder:text-[#9589a6]"
                  />
                  <button
                    v-if="searchQuery"
                    type="button"
                    aria-label="Clear search"
                    class="text-text-subtle hover:text-text cursor-pointer"
                    @click="searchQuery = ''"
                  >
                    <X class="w-3.5 h-3.5" />
                  </button>
                </label>
              </div>

              <!-- Cabeçalho das Colunas -->
              <div
                class="grid grid-cols-[34px_minmax(0,1fr)_48px_72px] sm:grid-cols-[44px_minmax(0,1fr)_64px_76px_88px] gap-2 px-4 sm:px-5 py-3 text-[11px] font-semibold uppercase tracking-wider text-text-muted dark:text-[#a89cb7]"
              >
                <span>Pos.</span>
                <span>Participant</span>
                <span>Level</span>
                <!-- <span class="hidden sm:block text-right">Sequence</span> -->
                <span class="text-right">Points</span>
              </div>

              <!-- Linhas dos Participantes -->
              <div v-if="visibleParticipants.length > 0">
                <div
                  v-for="s in visibleParticipants"
                  :key="s.username"
                  class="grid min-h-[62px] grid-cols-[34px_minmax(0,1fr)_48px_72px] sm:grid-cols-[44px_minmax(0,1fr)_64px_76px_88px] items-center gap-2 border-t px-4 sm:px-5 transition-colors"
                  :class="
                    isMe(s)
                      ? 'border-primary/30 dark:border-[#aa81db]/25 bg-primary/8 dark:bg-[#a67cdb]/12'
                      : 'border-border/70 dark:border-white/[0.05] hover:bg-bg-secondary/35 dark:hover:bg-white/[0.02]'
                  "
                >
                  <span
                    class="text-xs sm:text-sm font-semibold tabular-nums"
                    :class="
                      s.rank <= 3
                        ? 'text-amber-600 dark:text-[#e4c584]'
                        : 'text-text-muted dark:text-[#b5a9c1]'
                    "
                  >
                    {{ String(s.rank).padStart(2, '0') }}
                  </span>

                  <div class="flex min-w-0 items-center gap-2.5 sm:gap-3">
                    <div
                      class="flex w-8 h-8 sm:w-9 sm:h-9 shrink-0 items-center justify-center rounded-full overflow-hidden border border-border/60 dark:border-white/10"
                      :style="
                        !hasCustomAvatar(s)
                          ? { backgroundColor: `${s.color}99`, color: '#ffffff' }
                          : undefined
                      "
                    >
                      <img
                        v-if="hasCustomAvatar(s)"
                        :src="s.avatar_url"
                        :alt="s.displayName"
                        class="w-full h-full object-cover"
                        referrerpolicy="no-referrer"
                        @error="markAvatarBroken(s.username)"
                      />
                      <span v-else class="text-[11px] font-semibold select-none">
                        {{ s.initials }}
                      </span>
                    </div>

                    <div class="min-w-0 flex items-center gap-2">
                      <span class="truncate text-xs sm:text-sm font-medium text-text" :title="s.displayName">
                        {{ s.displayName }}
                      </span>
                      <span
                        v-if="isMe(s)"
                        class="shrink-0 rounded-full bg-primary/15 dark:bg-[#c8a7f2]/15 px-2 py-0.5 text-[10px] sm:text-[11px] font-semibold text-primary dark:text-[#c8a7f2]"
                      >
                        Você
                      </span>
                    </div>
                  </div>

                  <div>
                    <span
                      class="inline-flex rounded-md bg-bg-secondary dark:bg-white/[0.06] px-2 py-0.5 text-[11px] font-semibold text-text-muted dark:text-[#beb0ce]"
                    >
                      {{ s.level || 'A1' }}
                    </span>
                  </div>

                  <!-- <div class="hidden sm:flex items-center justify-end gap-1 text-xs tabular-nums">
                    <template v-if="(s.streak_count || 0) > 0">
                      <StreakFlameIcon class="w-3.5 h-3.5 text-amber-500 dark:text-[#e4ac69]" />
                      <span class="font-medium text-text-muted dark:text-[#d5c8e5]">
                        {{ s.streak_count }}d
                      </span>
                    </template>
                    <span v-else class="text-text-subtle dark:text-[#7f748d]">—</span>
                  </div> -->

                  <span class=" text-right text-xs sm:text-sm font-bold tabular-nums text-text">
                    {{ formatPoints(s.score) }}
                  </span>
                </div>
              </div>

              <!-- Busca sem resultados -->
              <p v-else class="p-8 text-center text-sm text-text-muted dark:text-[#b9acc8]">
                No participants found for “{{ searchQuery }}”.
              </p>

              <!-- Rodapé da Tabela -->
              <div
                class="border-t border-border dark:border-white/[0.06] px-4 sm:px-5 py-3.5 text-center text-xs text-text-muted dark:text-[#a99ab8]"
              >
                {{
                  selectedCycle === 'current'
                    ? `Official leaderboard in real-time · ${rankedParticipants.length} ${rankedParticipants.length === 1 ? 'participant listed' : 'participants listed'}`
                    : `Consolidated official results · ${previousMonthLabel}`
                }}
              </div>
            </template>
          </div>
        </div>
      </section>

      <!-- COLUNA LATERAL (Scroll independente no desktop / Empilhada lá embaixo e separada no celular) -->
      <aside
        aria-label="Progresso do ciclo e regras de pontuação"
        class="pr-0 lg:pr-4 mt-6 border-t border-border dark:border-white/[0.08] pt-7 pb-10 lg:mt-0 lg:border-t-0 lg:pt-8 lg:pb-8 lg:h-full lg:overflow-y-auto lg:overscroll-contain custom-scrollbar lg:pl-1 lg:-ml-3 space-y-5"
      >
        <!-- Cabeçalho divisório visível apenas no mobile/tablet para deixar a seção bem separada lá embaixo -->
        <div class="flex items-center gap-2 lg:hidden">
          <span class="w-1.5 h-1.5 rounded-full bg-primary dark:bg-[#c4a1f0]"></span>
          <span class="text-[11px] font-bold uppercase tracking-[0.16em] text-text-muted dark:text-[#b5a9c1]">
            Your pace and next steps
          </span>
        </div>

        <!-- Card 1: O DESAFIO CONTINUA / CICLO CONCLUÍDO -->
        <section
          class="relative overflow-hidden rounded-2xl border border-primary/25 dark:border-[#c4a0ee]/25 bg-gradient-to-br from-primary/15 via-primary/5 to-surface dark:from-[#30243d] dark:via-[#231b2e] dark:to-[#1c1824] p-5 shadow-sm"
        >
          <div
            aria-hidden="true"
            class="pointer-events-none absolute -right-5 -top-6 w-28 h-28 rounded-full border-[20px] border-primary/[0.06] dark:border-[#b996eb]/[0.05]"
          ></div>

          <div
            class="flex items-center gap-2 text-[11px] font-bold uppercase tracking-[0.15em] text-primary dark:text-[#c6a7ed]"
          >
            <span class="w-1.5 h-1.5 rounded-full bg-primary dark:bg-[#c4a1f0]"></span>
            <span>{{ selectedCycle === 'current' ? 'THE CHALLENGE CONTINUES' : 'CYCLE COMPLETED' }}</span>
          </div>

          <h2 class="mt-3.5 text-lg sm:text-2xl font-sans tracking-tight text-text">
            {{ selectedCycle === 'current' ? 'There is still time to shine.' : 'A conquer to remember.' }}
          </h2>

          <p class="mt-2.5 text-sm leading-6 text-text-muted dark:text-[#bfb2ce]">
            {{
              selectedCycle === 'current'
                ? 'EVERY CLASS AND PRACTICE IS A NEW CHANCE TO CLIMB. THE NEXT PLACE ON THE PODIUM COULD BE YOURS!'
                : 'THE SCORE FOR THIS CYCLE IS OFFICIALLY CLOSED. HOW ABOUT LOOKING FOR YOUR PLACE ON THE PODIUM THIS MONTH?'
            }}
          </p>

          <div class="mt-5 flex items-center gap-3 border-t border-border dark:border-white/10 pt-4">
            <CycleClockIcon class="w-5 h-5 shrink-0 text-primary dark:text-[#c7a7ed]" />
            <div class="min-w-0">
              <p class="text-sm font-semibold text-text">{{ cycleCountdownTitle }}</p>
              <p class="mt-0.5 text-xs text-text-muted dark:text-[#b1a1c0] capitalize">
                {{
                  selectedCycle === 'current'
                    ? 'The leaderboard is refreshed at the beginning of each month'
                    : previousMonthLabel
                }}
              </p>
            </div>
          </div>

          <button
            v-if="selectedCycle === 'previous'"
            type="button"
            class="mt-4 min-h-[40px] w-full rounded-xl bg-primary dark:bg-[#c3a1ed] px-4 text-xs sm:text-sm font-semibold text-white dark:text-[#25182f] hover:opacity-95 transition-opacity cursor-pointer"
            @click="handleSelectCycle('current')"
          >
            Back to Current Leaderboard
          </button>
        </section>

        <!-- Card 2: Your next step -->
        <section
          class="rounded-2xl border border-border dark:border-white/[0.08] bg-surface dark:bg-[#19171f] p-5 shadow-sm"
        >
          <h2 class="flex items-center gap-2 text-sm font-semibold text-text">
            <StarMilestoneIcon class="w-[18px] h-[18px] text-primary dark:text-[#c2a0e9]" />
            <span>Your next step</span>
          </h2>

          <div class="mt-4 flex items-end justify-between gap-2">
            <span class="text-xs sm:text-sm text-text-muted dark:text-[#b8acc7]">
              Heading toward {{ formatPoints(nextMilestone) }} points
            </span>
            <span class="text-xs font-semibold tabular-nums text-primary dark:text-[#d6b8f8]">
              {{ formatPoints(myCyclePoints) }}/{{ formatPoints(nextMilestone) }}
            </span>
          </div>

          <div
            class="mt-3 h-2 overflow-hidden rounded-full bg-bg-secondary dark:bg-[#332b3d]"
            role="progressbar"
            :aria-valuenow="myCyclePoints"
            :aria-valuemin="0"
            :aria-valuemax="nextMilestone"
            :aria-label="`Progress to ${formatPoints(nextMilestone)} points`"
          >
            <div
              class="h-full rounded-full bg-primary dark:bg-[#bb97e9] transition-all duration-500"
              :style="{ width: `${milestoneProgressPercent}%` }"
            ></div>
          </div>

          <p class="mt-3.5 text-xs sm:text-sm leading-6 text-text-muted dark:text-[#b4a7c2]">
            There are still
            <strong class="font-semibold text-text dark:text-[#e1d3ee]">
              {{ formatPoints(pointsToNextMilestone) }} points
            </strong>
            to reach this milestone. One step at a time!
          </p>
        </section>

        <!-- Card 3: Como ganhar pontos -->
        <section
          class="rounded-2xl border border-border dark:border-white/[0.08] bg-surface dark:bg-[#19171f] p-5 shadow-sm"
        >
          <h2 class="text-sm font-semibold text-text">How to Earn Points</h2>

          <div class="mt-4 space-y-3.5">
            <div
              v-for="task in POINT_RULES"
              :key="task.name"
              class="flex items-center gap-3"
            >
              <span
                class="flex w-8 h-8 shrink-0 items-center justify-center rounded-lg bg-primary/10 dark:bg-[#292231] text-primary dark:text-[#bda0df]"
              >
                <component :is="task.icon" class="w-4 h-4" />
              </span>
              <span class="flex-1 text-xs sm:text-sm text-text-muted dark:text-[#c4b8d1]">
                {{ task.name }}
              </span>
              <span class="shrink-0 text-xs font-semibold tabular-nums text-primary dark:text-[#c6a5ef]">
                {{ task.points }}
              </span>
            </div>
          </div>

          <button
            type="button"
            class="mt-5 flex min-h-[42px] w-full items-center justify-center gap-1.5 border-t border-border dark:border-white/[0.07] pt-3.5 text-xs sm:text-sm font-semibold text-primary dark:text-[#c8a8ef] hover:opacity-85 transition-opacity cursor-pointer"
            @click="isRulesOpen = true"
          >
            <span>See all rules</span>
            <ChevronRight class="w-4 h-4" />
          </button>
        </section>

        <!-- Citação Motivacional -->
        <p class="px-3 pt-1 text-center text-xs leading-5 text-text-muted dark:text-[#a59aaf]">
          The best competitor is the one you were yesterday.<br />
          <span class="font-medium text-primary dark:text-[#c0a6dd]">Enjoy the journey.</span>
        </p>
      </aside>
    </div>

    <!-- Modal Acessível: Como Funciona -->
    <Teleport to="body">
      <div
        v-if="isRulesOpen"
        class="fixed inset-0 z-[70] flex items-center justify-center p-4"
        @click.self="isRulesOpen = false"
      >
        <div class="fixed inset-0 bg-black/75 dark:bg-black/85 pointer-events-none" />
      
        <section
          ref="rulesDialogRef"
          role="dialog"
          aria-modal="true"
          aria-labelledby="competition-rules-title"
          tabindex="-1"
          class="w-full max-w-md rounded-2xl border border-border dark:border-[#b390df]/30 bg-surface dark:bg-[#221b2c] p-6 sm:p-7 text-text shadow-2xl outline-none animate-fade-in"
          @keydown="trapRulesFocus"
        >
          <div class="flex items-center justify-between">
            <span
              class="flex w-11 h-11 items-center justify-center rounded-xl bg-primary/12 dark:bg-[#ad88e1]/15 text-primary dark:text-[#d0aaf4]"
            >
              <CompetitionTrophyIcon class="w-6 h-6" />
            </span>

            <button
              type="button"
              aria-label="Fechar regras"
              class="flex w-10 h-10 items-center justify-center rounded-xl text-text-muted hover:bg-surface-hover dark:hover:bg-white/10 hover:text-text transition-colors cursor-pointer"
              @click="isRulesOpen = false"
            >
              <X class="w-5 h-5" />
            </button>
          </div>

          <h2 id="competition-rules-title" class="mt-4 font-display text-xl sm:text-2xl font-bold text-text">
            Small steps, big achievements.
          </h2>

          <p class="mt-3.5 text-sm leading-6 text-text-muted dark:text-[#cec0dc]">
            Each completed practice on the platform automatically adds points to your monthly leaderboard:
            <strong class="text-text dark:text-white">+30 pts</strong> in Voice Mode,
            <strong class="text-text dark:text-white">+25 pts</strong> for completed activity in the Hub and
            <strong class="text-text dark:text-white">+15 pts</strong> in the Chat with Teacher Tati.
          </p>

          <p class="mt-3 text-sm leading-6 text-text-muted dark:text-[#cec0dc]">
            When you complete all categories of the <strong class="text-text dark:text-white">Weekly Goal</strong>,
            you receive an extra bonus of <strong class="text-text dark:text-white">+100 pts</strong> and activate the
            weekly activity multiplier!
          </p>

          <div
            class="mt-4 rounded-xl border border-border dark:border-white/10 bg-bg-secondary/60 dark:bg-white/[0.05] p-3.5 text-xs sm:text-sm leading-6 text-text-muted dark:text-[#c9b2de]"
          >
            In <strong>By Level</strong>, you compete with students of the same CEFR level. The ranking is refreshed
            on the 1st of each month (Brasília time), and champions are immortalized in the
            <strong>Hall of Fame</strong>.
          </div>

          <button
            type="button"
            class="mt-6 min-h-[44px] w-full rounded-xl bg-primary dark:bg-[#c3a1ed] text-sm font-semibold text-white dark:text-[#25182f] hover:opacity-95 transition-opacity cursor-pointer"
            @click="isRulesOpen = false"
          >
            Lets go!
          </button>
        </section>
      </div>
    </Teleport>
  </div>
</template>
