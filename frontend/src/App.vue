<script setup lang="ts">
import { onMounted, onUnmounted, watch } from 'vue';
import { useRouter } from 'vue-router';
import { useAuthStore } from './stores/auth';
import { useThemeStore } from './stores/theme';
import { useNotificationStore } from './stores/notifications';
import { usePresence } from './composables/usePresence';
import { useSetupVideoUpload } from './composables/useSetupVideoUpload';
import { registerServiceWorker, subscribeToPush } from './services/pushNotifications';
import { isApkOrStandalone } from './router';
import { NotificationWebSocket, setGlobalNotificationSocket } from './ws/notificationSocket';
import { applyPresenceChange, applyPresenceSync, resetLivePresence } from './utils/livePresence';
import { syncDynamicAccents } from './constants/accents';
import TatyAgentFloatingWidget from './components/agent/TatyAgentFloatingWidget.vue';

const authStore = useAuthStore();
const themeStore = useThemeStore();
const notifStore = useNotificationStore();
const router = useRouter();

// Keep user presence alive across the whole application
usePresence();
const setupVideoUpload = useSetupVideoUpload();

let notifPollTimer: any = null;
let pushInitTimer: any = null;
let notificationSocket: NotificationWebSocket | null = null;

function startNotificationWebSocket() {
  if (notificationSocket) return;

  notificationSocket = new NotificationWebSocket((message) => {
    if (message.type === 'presence_sync' && message.data) {
      applyPresenceSync((message.data as any).online_users);
    } else if (message.type === 'user_presence_changed' && message.data) {
      const d = message.data as any;
      if (d?.username) {
        applyPresenceChange(String(d.username), Boolean(d.is_online), d.last_active ? String(d.last_active) : undefined);
      }
    }

    if (message.type) {
      window.dispatchEvent(
        new CustomEvent(message.type, {
          detail: message.data,
        })
      );
      // Also dispatch kebab-case alias automatically so any component listening to either style receives it
      const kebab = message.type.replace(/_/g, '-');
      if (kebab !== message.type) {
        window.dispatchEvent(
          new CustomEvent(kebab, {
            detail: message.data,
          })
        );
      }
    }

    if (message.type === 'learning_trail_step_updated') {
      window.dispatchEvent(
        new CustomEvent('tati_streak_updated', {
          detail: message.data,
        })
      );
      window.dispatchEvent(
        new CustomEvent('tati_activity_completed', {
          detail: message.data,
        })
      );
    }

    if (message.type === 'user_stats_updated' || message.type === 'streak_updated') {
      window.dispatchEvent(
        new CustomEvent('tati_streak_updated', {
          detail: message.data,
        })
      );
    }

    if (message.type === 'user_profile_updated' && message.data) {
      const updatedLevel = (message.data as any)?.level;
      if (updatedLevel && authStore.user && authStore.user.username === (message.data as any)?.username) {
        authStore.user = { ...authStore.user, level: updatedLevel };
      }
    }

    if (message.type === 'in_app_notification' && message.data) {
      notifStore.pushLiveNotification(message.data as any);
    }
  });

  notificationSocket.connect();
  setGlobalNotificationSocket(notificationSocket);
}

function stopNotificationWebSocket() {
  notificationSocket?.disconnect();
  notificationSocket = null;
  setGlobalNotificationSocket(null);
  resetLivePresence();
}

function handleGoogleMessage(event: MessageEvent) {
  if (event.data && event.data.type === 'GOOGLE_AUTH_SUCCESS' && event.data.token) {
    const isHub = typeof window !== 'undefined' && new URLSearchParams(window.location.search).get('access') === 'hub';
    authStore.setSession(
      event.data.token,
      event.data.user || { username: 'student' },
      event.data.refreshToken || event.data.refresh_token
    );
    if (isHub || event.data.user?.is_hub_only) {
      window.location.href = import.meta.env.VITE_HUB_SITE_URL || 'http://localhost:3001/materiais';
    } else {
      router.replace('/chat');
    }
  }
}

function handleFlutterReady() {
  try {
    localStorage.setItem('is_apk', '1');
  } catch { }
  router.isReady().then(() => {
    const browserPath = typeof window !== 'undefined' ? window.location.pathname : '/';
    if (browserPath === '/' && router.currentRoute.value.path === '/') {
      router.replace(authStore.isAuthenticated ? '/chat' : '/login');
    }
  });
}

function startNotificationPolling() {
  if (notifPollTimer) return;
  notifStore.fetchNotifications();
  // Fallback lento (180s) apenas caso o WebSocket (/notifications/ws/) perca conexão temporariamente
  notifPollTimer = setInterval(() => {
    if (authStore.isAuthenticated && document.visibilityState === 'visible') {
      notifStore.fetchNotifications();
    }
  }, 180000);
}

onMounted(() => {
  themeStore.initTheme();
  authStore.init();
  syncDynamicAccents();

  if (authStore.isAuthenticated) {
    startNotificationWebSocket();
  }

  // Register service worker for PWA / push notifications
  registerServiceWorker();

  // Proteção APK/PWA: aguarda router.isReady() e confirma pathname real === '/'
  // (em Vue Router 4, antes do isReady() o currentRoute.path é START_LOCATION='/',
  // o que causava redirecionamento indevido para /chat ao recarregar outras páginas no celular)
  router.isReady().then(() => {
    const browserPath = typeof window !== 'undefined' ? window.location.pathname : '/';
    if (isApkOrStandalone() && browserPath === '/' && router.currentRoute.value.path === '/') {
      router.replace(authStore.isAuthenticated ? '/chat' : '/login');
    }
  });

  if (typeof window !== 'undefined') {
    window.addEventListener('message', handleGoogleMessage);
    window.addEventListener('flutterInAppWebViewPlatformReady', handleFlutterReady);
  }

  // Se já autenticado, inicia push e notificações
  if (authStore.isAuthenticated) {
    startNotificationPolling();
    pushInitTimer = setTimeout(() => {
      subscribeToPush();
    }, 5000);
  }
});

watch(
  () => authStore.isAuthenticated,
  (isAuth) => {
    if (isAuth) {
      startNotificationPolling();
      startNotificationWebSocket();
      if (!pushInitTimer) {
        pushInitTimer = setTimeout(() => {
          subscribeToPush();
        }, 5000);
      }
    } else {
      stopNotificationWebSocket();
      if (notifPollTimer) {
        clearInterval(notifPollTimer);
        notifPollTimer = null;
      }
    }
  }
);

onUnmounted(() => {
  stopNotificationWebSocket();
  if (typeof window !== 'undefined') {
    window.removeEventListener('message', handleGoogleMessage);
    window.removeEventListener('flutterInAppWebViewPlatformReady', handleFlutterReady);
  }
  if (notifPollTimer) clearInterval(notifPollTimer);
  if (pushInitTimer) clearTimeout(pushInitTimer);
});
</script>

<template>
  <router-view />
  <!-- Staff-only (Teacher Tatiana & Programmer) floating Hostinger-style Taty's Agent pop-up widget -->
  <TatyAgentFloatingWidget />
  <!-- Global persistent upload indicator so tutorial video upload continues smoothly even after leaving Config or logging out -->
  <div
    v-if="setupVideoUpload.isUploading.value"
    class="fixed bottom-4 right-4 z-[9999] w-80 max-w-[calc(100vw-2rem)] rounded-2xl border border-primary bg-surface shadow-2xl p-3.5 space-y-2 text-text"
  >
    <div class="flex items-center justify-between gap-2 text-xs">
      <span class="font-bold text-primary truncate">
        {{ setupVideoUpload.stageLabel.value || 'Enviando vídeo tutorial...' }}
      </span>
      <span class="font-mono font-extrabold text-primary shrink-0">
        {{ setupVideoUpload.progress.value }}%
      </span>
    </div>
    <div class="w-full h-2 rounded-full bg-bg-secondary border border-border overflow-hidden">
      <div
        class="h-full bg-primary transition-all duration-300"
        :style="{ width: `${setupVideoUpload.progress.value}%` }"
      />
    </div>
    <div class="flex items-center justify-between gap-2 text-[0.68rem] text-text-muted">
      <span class="truncate">{{ setupVideoUpload.fileName.value }}</span>
      <button
        type="button"
        @click="setupVideoUpload.cancelVideoUpload()"
        class="text-red-500 font-semibold hover:underline cursor-pointer shrink-0"
      >
        Cancelar
      </button>
    </div>
  </div>
</template>
