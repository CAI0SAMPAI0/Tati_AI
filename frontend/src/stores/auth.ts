import { defineStore } from 'pinia';
import { ref, computed } from 'vue';
import type { User } from '../api/types';
import {
  getStoredSession,
  saveStoredSession,
  clearStoredSession,
  clearUserScopedClientCaches,
} from '../api/auth';
import { apiGet, apiPut, registerUnauthorizedHandler } from '../api/client';
import { ENDPOINTS } from '../api/endpoints';
import { DEFAULT_ACCENT, getStoredAccent, saveStoredAccent } from '../constants/accents';
import { DEFAULT_AVATAR_URL } from '../constants/user';
import { getGlobalNotificationSocket } from '../ws/notificationSocket';

function normalizeUserAvatar(source: User): User {
  if (!source || typeof source !== 'object') {
    return { username: 'student', avatar_url: DEFAULT_AVATAR_URL } as User;
  }
  const profileAvatar = (source as any)?.profile?.avatar_url;
  let chosenAvatar = source.avatar_url || profileAvatar || DEFAULT_AVATAR_URL;
  if (typeof chosenAvatar === 'string' && chosenAvatar.includes('/avatar/avatar_tati') && (source as any).role !== 'teacher') {
    chosenAvatar = DEFAULT_AVATAR_URL;
  }
  return { ...source, avatar_url: typeof chosenAvatar === 'string' ? chosenAvatar : DEFAULT_AVATAR_URL };
}

export const useAuthStore = defineStore('auth', () => {
  const token = ref<string | null>(null);
  const user = ref<User | null>(null);
  const refreshToken = ref<string | null>(null);
  const isLoaded = ref(false);
  const accent = ref<string>(getStoredAccent());

  const isAuthenticated = computed(() => Boolean(token.value));
  const userLevel = computed(() => user.value?.level || 'A1');
  const userRole = computed(() => user.value?.role || 'student');
  const isTeacher = computed(() => userRole.value === 'teacher' || userRole.value === 'admin');

  function init() {
    const session = getStoredSession();
    if (session) {
      token.value = session.token;
      user.value = normalizeUserAvatar(session.user);
      refreshToken.value = session.refreshToken || null;
      accent.value = session.user?.preferred_accent || getStoredAccent();

      // Refresh in background
      apiGet<User>(ENDPOINTS.PROFILE)
        .then((fresh) => {
          if (!fresh || typeof fresh !== 'object' || !(fresh as any).username) return;
          user.value = normalizeUserAvatar(fresh);
          if (fresh.preferred_accent) {
            accent.value = fresh.preferred_accent;
            saveStoredAccent(fresh.preferred_accent);
          }
          saveStoredSession({
            token: session.token,
            user: user.value,
            refreshToken: session.refreshToken,
          });
        })
        .catch(() => {});
    }
    isLoaded.value = true;

    if (typeof window !== 'undefined') {
      window.addEventListener('tati_auth_token_refreshed', ((ev: CustomEvent) => {
        if (ev?.detail?.token) {
          token.value = ev.detail.token;
          if (ev.detail.refreshToken) {
            refreshToken.value = ev.detail.refreshToken;
          }
        }
      }) as EventListener);
    }

    registerUnauthorizedHandler(() => {
      const hadSession = Boolean(token.value || user.value);
      logout();
      if (hadSession && typeof window !== 'undefined') {
        const path = window.location.pathname || '/';
        const publicPaths = ['/', '/login', '/register', '/reset-password', '/privacy', '/cefr-test', '/activities/hub'];
        const isPublic = publicPaths.some((p) => path === p || (p !== '/' && path.startsWith(p + '/')));
        if (!isPublic) {
          const redirect = encodeURIComponent(window.location.pathname + window.location.search);
          window.location.assign(`/login?expired=1&redirect=${redirect}`);
        }
      }
    });
  }

  function setSession(newToken: string, newUser: User, newRefreshToken?: string | null) {
    const prevUsername = String(user.value?.username || '').trim().toLowerCase();
    const normalized = normalizeUserAvatar(newUser);
    const nextUsername = String(normalized.username || '').trim().toLowerCase();

    if (!prevUsername || prevUsername !== nextUsername) {
      clearUserScopedClientCaches();
    }

    token.value = newToken;
    user.value = normalized;
    refreshToken.value = newRefreshToken || null;
    saveStoredSession({ token: newToken, user: normalized, refreshToken: newRefreshToken });

    if (normalized.preferred_accent) {
      accent.value = normalized.preferred_accent;
      saveStoredAccent(normalized.preferred_accent);
    }

    // Busca imediatamente o perfil atualizado em segundo plano para preencher avatar, nome e nível
    apiGet<User>(ENDPOINTS.PROFILE)
      .then((fresh) => {
        if (
          fresh &&
          typeof fresh === 'object' &&
          (fresh as any).username &&
          String((fresh as any).username).trim().toLowerCase() === nextUsername &&
          String(user.value?.username || '').trim().toLowerCase() === nextUsername
        ) {
          const freshNormalized = normalizeUserAvatar(fresh);
          user.value = freshNormalized;
          if (fresh.preferred_accent) {
            accent.value = fresh.preferred_accent;
            saveStoredAccent(fresh.preferred_accent);
          }
          saveStoredSession({
            token: newToken,
            user: freshNormalized,
            refreshToken: newRefreshToken,
          });
        }
      })
      .catch((err) => console.debug('[Auth] Failed to fetch fresh profile after setSession:', err));
  }

  function logout() {
    try {
      getGlobalNotificationSocket()?.disconnect();
    } catch {}
    token.value = null;
    user.value = null;
    refreshToken.value = null;
    clearStoredSession();
  }

  function setAccent(newAccent: string) {
    accent.value = newAccent;
    saveStoredAccent(newAccent);
    apiPut('/profile', { preferred_accent: newAccent, accent: newAccent }).catch(() => {});
  }

  function updateUserData(updated: Partial<User>) {
    if (user.value) {
      user.value = normalizeUserAvatar({ ...user.value, ...updated });
      if (token.value) {
        saveStoredSession({ token: token.value, user: user.value, refreshToken: refreshToken.value });
      }
    }
  }

  return {
    token,
    user,
    refreshToken,
    isLoaded,
    accent,
    isAuthenticated,
    userLevel,
    userRole,
    isTeacher,
    init,
    setSession,
    logout,
    setAccent,
    updateUserData,
  };
});

