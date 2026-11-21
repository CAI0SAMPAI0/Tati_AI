import { onMounted, onUnmounted, watch } from 'vue';
import { apiPost } from '@/api/client';
import { useAuthStore } from '@/stores/auth';
import { getGlobalNotificationSocket } from '@/ws/notificationSocket';

let lastPing = 0;
const PING_INTERVAL = 30000; // 30 seconds

export function usePresence() {
  const authStore = useAuthStore();
  let timer: any = null;
  let bootFallbackTimer: any = null;

  async function sendHeartbeat(allowHttpFallback = true) {
    if (!authStore.isAuthenticated) return;
    const now = Date.now();
    lastPing = now;

    // Preferencia absoluta: envia heartbeat leve via WebSocket sem overhead HTTP / DB
    const ws = getGlobalNotificationSocket();
    if (ws && ws.send({ type: 'heartbeat', client_time: now })) {
      return;
    }

    // Se o WebSocket ainda está conectando no boot, aguarda em vez de disparar HTTP redundante
    if (!allowHttpFallback || (ws && ws.isConnectingOrOpen())) {
      return;
    }

    // Fallback gracioso HTTP apenas se o WebSocket estiver realmente offline
    try {
      await apiPost('/auth/heartbeat', {});
    } catch {
      // ignore network errors
    }
  }

  function scheduleBootHeartbeat() {
    if (bootFallbackTimer) clearTimeout(bootFallbackTimer);
    // Aguarda 3s para o handshake do NotificationWebSocket concluir antes de avaliar fallback HTTP
    bootFallbackTimer = setTimeout(() => {
      bootFallbackTimer = null;
      if (authStore.isAuthenticated) {
        sendHeartbeat(true);
      }
    }, 3000);
  }

  function handleUserActivity() {
    const now = Date.now();
    if (now - lastPing >= PING_INTERVAL) {
      sendHeartbeat();
    }
  }

  function handleVisibilityChange() {
    if (document.visibilityState === 'visible') {
      const now = Date.now();
      if (now - lastPing >= 15000) {
        sendHeartbeat();
      }
    }
  }

  onMounted(() => {
    if (authStore.isAuthenticated) {
      scheduleBootHeartbeat();
    }

    timer = setInterval(() => {
      if (authStore.isAuthenticated && document.visibilityState === 'visible') {
        sendHeartbeat();
      }
    }, PING_INTERVAL);

    window.addEventListener('focus', handleUserActivity);
    window.addEventListener('click', handleUserActivity, { passive: true });
    window.addEventListener('keydown', handleUserActivity, { passive: true });
    document.addEventListener('visibilitychange', handleVisibilityChange);
  });

  onUnmounted(() => {
    if (timer) clearInterval(timer);
    if (bootFallbackTimer) clearTimeout(bootFallbackTimer);
    window.removeEventListener('focus', handleUserActivity);
    window.removeEventListener('click', handleUserActivity);
    window.removeEventListener('keydown', handleUserActivity);
    document.removeEventListener('visibilitychange', handleVisibilityChange);
  });

  watch(
    () => authStore.isAuthenticated,
    (isAuth) => {
      if (isAuth) {
        scheduleBootHeartbeat();
      } else if (bootFallbackTimer) {
        clearTimeout(bootFallbackTimer);
        bootFallbackTimer = null;
      }
    }
  );

  return {
    sendHeartbeat,
  };
}
