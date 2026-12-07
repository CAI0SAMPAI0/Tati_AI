import { ref, onMounted, onUnmounted } from 'vue';
import { apiGet } from '../api/client';
import { ENDPOINTS } from '../api/endpoints';
import { useAuth } from './useAuth';
import { getLocalCalendarDate, sanitizeEffectiveStreak } from '../utils/streak';

export function useStreakAndTrophies() {
  const { user, updateUserData } = useAuth();
  const currentStreak = ref(0);
  const isStreakActive = ref(false);
  const trophiesEarned = ref(0);
  const totalTrophies = ref(50);
  let lastFetchedDate = getLocalCalendarDate(user.value?.timezone || 'America/Sao_Paulo');
  let lastFetchMs = 0;

  async function fetchStats() {
    const tz = user.value?.timezone || 'America/Sao_Paulo';
    lastFetchedDate = getLocalCalendarDate(tz);
    lastFetchMs = Date.now();
    try {
      const streakRes = await apiGet<any>(ENDPOINTS.STREAK);
      if (streakRes) {
        const sanitized = sanitizeEffectiveStreak(streakRes, tz);
        const resolvedStreak =
          sanitized?.current_streak ??
          (user.value as any)?.streak_count ??
          (user.value as any)?.streak ??
          0;
        currentStreak.value = resolvedStreak;
        isStreakActive.value = resolvedStreak > 0;
        if (user.value && typeof resolvedStreak === 'number' && (user.value as any).streak_count !== resolvedStreak) {
          updateUserData({ streak_count: resolvedStreak });
        }
        if (typeof streakRes.trophies_earned === 'number') {
          trophiesEarned.value = streakRes.trophies_earned;
        }
        if (typeof streakRes.total_trophies === 'number') {
          totalTrophies.value = streakRes.total_trophies;
        }
      }
    } catch {
      if (user.value) {
        currentStreak.value =
          (user.value as any)?.streak_count ??
          (user.value as any)?.streak ??
          0;
        isStreakActive.value = currentStreak.value > 0;
      }
    }

    try {
      const achRes = await apiGet<any>('/activities/achievements/my');
      if (achRes) {
        if (typeof achRes.earned_count === 'number') {
          trophiesEarned.value = achRes.earned_count;
          totalTrophies.value = achRes.total_count || 50;
        } else if (Array.isArray(achRes)) {
          trophiesEarned.value = achRes.filter((a: any) => a.unlocked).length;
          totalTrophies.value = achRes.length || 50;
        }
      }
    } catch {}
  }

  function handleEventUpdate(event?: any) {
    const data = event?.detail;
    if (data && typeof data.current_streak === 'number') {
      currentStreak.value = data.current_streak;
      isStreakActive.value = data.current_streak > 0;
    }
    if (data && typeof data.trophies_earned === 'number') {
      trophiesEarned.value = data.trophies_earned;
    }
    fetchStats();
  }

  function handleWindowResume() {
    if (typeof document !== 'undefined' && document.visibilityState === 'hidden') return;
    const todayStr = getLocalCalendarDate(user.value?.timezone || 'America/Sao_Paulo');
    if (todayStr !== lastFetchedDate || Date.now() - lastFetchMs > 60_000) {
      fetchStats();
    }
  }

  onMounted(() => {
    fetchStats();
    if (typeof window !== 'undefined') {
      window.addEventListener('tati_streak_updated', handleEventUpdate);
      window.addEventListener('tati_chat_activity', handleEventUpdate);
      window.addEventListener('tati_activity_completed', handleEventUpdate);
      window.addEventListener('learning-trail-step-updated', handleEventUpdate);
      window.addEventListener('storage', handleEventUpdate);
      window.addEventListener('focus', handleWindowResume);
      document.addEventListener('visibilitychange', handleWindowResume);
    }
  });

  onUnmounted(() => {
    if (typeof window !== 'undefined') {
      window.removeEventListener('tati_streak_updated', handleEventUpdate);
      window.removeEventListener('tati_chat_activity', handleEventUpdate);
      window.removeEventListener('tati_activity_completed', handleEventUpdate);
      window.removeEventListener('learning-trail-step-updated', handleEventUpdate);
      window.removeEventListener('storage', handleEventUpdate);
      window.removeEventListener('focus', handleWindowResume);
      document.removeEventListener('visibilitychange', handleWindowResume);
    }
  });

  return {
    currentStreak,
    isStreakActive,
    trophiesEarned,
    totalTrophies,
    refresh: fetchStats,
  };
}
