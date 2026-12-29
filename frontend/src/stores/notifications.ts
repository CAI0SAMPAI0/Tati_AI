import { defineStore } from 'pinia';
import { ref, computed, watch } from 'vue';
import { apiGet, apiPost } from '@/api/client';
import { useAuthStore } from './auth';

export interface AppNotification {
  id: string;
  category: string;
  title: string;
  body: string;
  created_at: string;
  is_read: boolean;
  target_url?: string | null;
  url?: string | null;
}

const STREAK_CATEGORIES = new Set([
  'streak',
  'streaks',
  'streak_reminder',
  'streak_broken',
  'streak_milestone',
]);

export function isStreakNotification(n: Pick<AppNotification, 'category' | 'title' | 'body'>): boolean {
  const cat = (n.category || '').trim().toLowerCase();
  if (STREAK_CATEGORIES.has(cat)) return true;
  const titleL = (n.title || '').toLowerCase();
  const bodyL = (n.body || '').toLowerCase();
  if (cat !== 'trophy') {
    if (titleL.includes('streak') || titleL.includes('ofensiva')) return true;
    if (cat === 'achievements' && (titleL.includes('days in a row') || bodyL.includes('study streak'))) {
      return true;
    }
  }
  return false;
}

/**
 * Resolves the Vue Router destination for any in-app notification.
 * Returns `null` for ALL streak notifications (no redirect on click — only marks as read).
 */
export function resolveNotificationTargetUrl(
  n: Pick<AppNotification, 'category' | 'title' | 'body' | 'target_url' | 'url'>,
  isStaff = false,
): string | null {
  if (isStreakNotification(n)) {
    return null;
  }

  const explicit = (n.target_url || n.url || '').trim();
  if (explicit && explicit.startsWith('/') && explicit !== '/notifications') {
    return explicit;
  }

  const cat = (n.category || '').trim().toLowerCase();
  const text = `${n.title || ''} ${n.body || ''}`.toLowerCase();

  if (cat === 'student_feedback' || cat === 'feedback' || cat === 'bug_report') {
    return isStaff ? '/dashboard?tab=agent&agent_tab=feedbacks' : '/profile?tab=feedbacks';
  }
  if (cat === 'feedback_reply') {
    return '/profile?tab=feedbacks';
  }
  if (cat === 'exam' || cat === 'exams' || cat === 'trimestral_exam') {
    return isStaff ? '/dashboard?tab=exams' : '/exams';
  }
  if (cat === 'trophy' || cat === 'achievements') {
    return '/achievements';
  }
  if (cat === 'ranking' || cat === 'competition' || cat === 'monthly_competition_close') {
    return '/competitions';
  }
  if (cat === 'weekly_report' || cat === 'report') {
    return isStaff ? '/dashboard?tab=reports' : '/progress';
  }
  if (cat === 'learning_trail' || cat === 'trail' || cat === 'goals') {
    return isStaff ? '/dashboard?tab=learning_trails' : '/goals';
  }
  if (cat === 'pronunciation') {
    return '/pronunciation';
  }
  if (cat === 'vocabulary' || cat === 'vocab') {
    return '/vocab';
  }
  if (cat === 'payment' || cat === 'purchase' || cat === 'hub' || cat === 'material' || cat === 'premium') {
    return isStaff ? '/dashboard?tab=premium' : '/activities/hub/meus-materiais';
  }
  if (cat === 'new_activity' || cat === 'activity' || cat === 'correction' || cat === 'ai_generation') {
    if (text.includes('exam') || text.includes('prova') || text.includes('simulado')) {
      return isStaff ? '/dashboard?tab=exams' : '/exams';
    }
    if (text.includes('pronunciation') || text.includes('pronúncia') || text.includes('pronuncia')) {
      return '/pronunciation';
    }
    if (text.includes('podcast') || text.includes('listening')) {
      return '/listenings';
    }
    if (text.includes('vocab')) {
      return '/vocab';
    }
    return '/activities';
  }
  if (cat === 'nudge' || cat === 'retention' || cat === 'inactivity_nudge' || cat === 'chat' || cat === 'welcome') {
    return '/chat';
  }

  // Keyword fallback for general notifications
  if (text.includes('feedback')) return isStaff ? '/dashboard?tab=agent&agent_tab=feedbacks' : '/profile?tab=feedbacks';
  if (text.includes('competition') || text.includes('competi') || text.includes('ranking')) return '/competitions';
  if (text.includes('trophy') || text.includes('troféu') || text.includes('achievement')) return '/achievements';
  if (text.includes('exam') || text.includes('prova') || text.includes('trimestral')) {
    return isStaff ? '/dashboard?tab=exams' : '/exams';
  }
  if (text.includes('report') || text.includes('relatório')) {
    return isStaff ? '/dashboard?tab=reports' : '/progress';
  }
  if (text.includes('activity') || text.includes('atividade') || text.includes('flashcard') || text.includes('quiz')) {
    return '/activities';
  }
  if (text.includes('pronunciation') || text.includes('pronúncia')) return '/pronunciation';
  if (text.includes('material') || text.includes('compra') || text.includes('hub')) {
    return isStaff ? '/dashboard?tab=premium' : '/activities/hub/meus-materiais';
  }

  return isStaff ? '/dashboard' : '/chat';
}

const SEEN_NOTIFS_STORAGE_KEY = 'tati_seen_notification_ids';

function getStoredSeenIds(): Set<string> {
  if (typeof window === 'undefined') return new Set();
  try {
    const raw = sessionStorage.getItem(SEEN_NOTIFS_STORAGE_KEY);
    if (raw) {
      return new Set(JSON.parse(raw));
    }
  } catch {}
  return new Set();
}

function saveStoredSeenIds(ids: Set<string>) {
  if (typeof window === 'undefined') return;
  try {
    sessionStorage.setItem(SEEN_NOTIFS_STORAGE_KEY, JSON.stringify(Array.from(ids)));
  } catch {}
}

export const useNotificationStore = defineStore('notifications', () => {
  const notifications = ref<AppNotification[]>([]);
  const isLoading = ref(false);
  const authStore = useAuthStore();

  const seenNotifIds = getStoredSeenIds();

  const unreadCount = computed(() => {
    return notifications.value.filter((n) => !n.is_read).length;
  });

  watch(
    () => authStore.user?.username,
    (nextUser, prevUser) => {
      if (nextUser !== prevUser) {
        notifications.value = [];
        seenNotifIds.clear();
      }
    }
  );

  async function fetchNotifications() {
    if (!authStore.isAuthenticated) return;
    try {
      isLoading.value = true;
      const res = await apiGet<AppNotification[]>('/notifications').catch(() => []);
      const rawList = Array.isArray(res) ? res : [];
      const uniqueMap = new Map<string, AppNotification>();
      rawList.forEach((n) => {
        if (n && n.id) uniqueMap.set(String(n.id), n);
      });
      const list = Array.from(uniqueMap.values());

      // Registra IDs vistos silenciosamente para manter apenas a indicação no sininho (sem pop-ups)
      list.forEach((n) => {
        const idStr = String(n.id);
        if (!n.is_read && !seenNotifIds.has(idStr)) {
          seenNotifIds.add(idStr);
        }
      });
      saveStoredSeenIds(seenNotifIds);

      notifications.value = list;
    } catch (err) {
      console.debug('[Notifications] Error fetching notifications:', err);
    } finally {
      isLoading.value = false;
    }
  }

  async function markRead(id: string) {
    // Optimistic update
    const item = notifications.value.find((n) => String(n.id) === String(id));
    if (item && !item.is_read) {
      item.is_read = true;
    }
    try {
      await apiPost(`/notifications/${id}/read`, {});
    } catch (err) {
      console.debug('[Notifications] Error marking notification as read:', err);
    }
  }

  async function markAllRead() {
    // Optimistic update
    notifications.value.forEach((n) => {
      n.is_read = true;
    });
    try {
      await apiPost('/notifications/read-all', {});
    } catch (err) {
      console.debug('[Notifications] Error marking all notifications as read:', err);
    }
  }

  function pushLiveNotification(n: AppNotification) {
    if (!n || !n.id) return;
    const idStr = String(n.id);
    if (!notifications.value.some((item) => String(item.id) === idStr)) {
      notifications.value = [n, ...notifications.value];
    }
    if (!n.is_read && !seenNotifIds.has(idStr)) {
      seenNotifIds.add(idStr);
      saveStoredSeenIds(seenNotifIds);
    }
  }

  return {
    notifications,
    unreadCount,
    isLoading,
    fetchNotifications,
    markRead,
    markAllRead,
    pushLiveNotification,
  };
});
