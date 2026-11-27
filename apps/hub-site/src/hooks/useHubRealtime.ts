import { onMounted, onUnmounted, watch } from 'vue';
import { useQueryClient } from '@tanstack/vue-query';
import { useAuthStore } from '@/stores/auth';
import { resolveApiUrl } from '@/lib/catalog';
import { clearCachedEntry } from '@/lib/cache';

export const HUB_PAYMENT_STATUS_EVENT = 'hub:payment-status';

let activeSharedSocket: WebSocket | null = null;
let sharedSocketConnected = false;

export function isSharedHubSocketConnected(): boolean {
  return sharedSocketConnected && activeSharedSocket?.readyState === WebSocket.OPEN;
}

/**
 * WebSocket único compartilhado para todo o Taty's Materials Hub.
 * Evita abrir múltiplas conexões por card e sincroniza em tempo real:
 * - Confirmações / recusas de pagamento (payment_status)
 * - Liberação instantânea de materiais (hub_access_granted)
 * - Atualizações do catálogo (hub_catalog_updated)
 */
export function useHubRealtime() {
  const authStore = useAuthStore();
  const queryClient = useQueryClient();

  let heartbeatTimer: ReturnType<typeof setInterval> | null = null;
  let reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  let reconnectDelay = 3000;
  let mounted = true;

  function cleanup() {
    sharedSocketConnected = false;
    if (heartbeatTimer) {
      clearInterval(heartbeatTimer);
      heartbeatTimer = null;
    }
    if (reconnectTimer) {
      clearTimeout(reconnectTimer);
      reconnectTimer = null;
    }
    if (activeSharedSocket) {
      activeSharedSocket.onclose = null;
      activeSharedSocket.onerror = null;
      activeSharedSocket.onmessage = null;
      try {
        activeSharedSocket.close();
      } catch {
        // noop
      }
      activeSharedSocket = null;
    }
  }

  function handleIncoming(raw: unknown) {
    if (!raw || typeof raw !== 'object') return;
    const msg = raw as Record<string, any>;
    const eventType = String(msg.type || '');
    const payload = (msg.data && typeof msg.data === 'object' ? msg.data : msg) as Record<string, any>;

    if (eventType === 'pong') return;

    if (eventType === 'payment_status' || payload.type === 'payment_status') {
      const normalized = {
        type: 'payment_status' as const,
        status: payload.status,
        payment_id: String(payload.payment_id || ''),
        content_id: payload.content_id ? String(payload.content_id) : undefined,
        title: payload.title,
        reason: payload.reason,
      };

      if (typeof window !== 'undefined') {
        window.dispatchEvent(new CustomEvent(HUB_PAYMENT_STATUS_EVENT, { detail: normalized }));
      }

      if (normalized.status === 'confirmed') {
        clearCachedEntry('catalog_public');
        const userKey = authStore.user?.id || authStore.user?.username || 'anon';
        clearCachedEntry(`catalog_auth_${userKey}`);
        clearCachedEntry(`my_materials_${userKey}`);
        clearCachedEntry(`orders_${userKey}`);
        queryClient.invalidateQueries({ queryKey: ['hub-catalog'] });
        queryClient.invalidateQueries({ queryKey: ['hub-public-catalog'] });
        queryClient.invalidateQueries({ queryKey: ['hub-my-materials'] });
        queryClient.invalidateQueries({ queryKey: ['hub-orders'] });
      }
      return;
    }

    if (eventType === 'hub_catalog_updated' || eventType === 'hub_access_granted') {
      clearCachedEntry('catalog_public');
      queryClient.invalidateQueries({ queryKey: ['hub-catalog'] });
      queryClient.invalidateQueries({ queryKey: ['hub-public-catalog'] });
      queryClient.invalidateQueries({ queryKey: ['hub-my-materials'] });
    }
  }

  function connect() {
    if (!mounted) return;
    const token = authStore.token;
    if (!token) {
      cleanup();
      return;
    }

    if (activeSharedSocket && activeSharedSocket.readyState <= WebSocket.OPEN) {
      return;
    }

    const apiUrl = resolveApiUrl().replace(/\/+$/, '');
    const wsBase = apiUrl.replace(/^https:/, 'wss:').replace(/^http:/, 'ws:');
    const url = `${wsBase}/ws/notifications?token=${encodeURIComponent(token)}`;

    try {
      const socket = new WebSocket(url);
      activeSharedSocket = socket;

      socket.onopen = () => {
        if (!mounted) {
          socket.close();
          return;
        }
        sharedSocketConnected = true;
        reconnectDelay = 3000;
        heartbeatTimer = setInterval(() => {
          if (socket.readyState === WebSocket.OPEN) {
            try {
              socket.send(JSON.stringify({ type: 'heartbeat' }));
            } catch {
              // noop
            }
          }
        }, 45_000);
      };

      socket.onmessage = (event) => {
        if (!mounted || !event.data || event.data === 'pong') return;
        try {
          handleIncoming(JSON.parse(event.data));
        } catch {
          // ignora payload não-JSON
        }
      };

      socket.onclose = () => {
        sharedSocketConnected = false;
        if (heartbeatTimer) {
          clearInterval(heartbeatTimer);
          heartbeatTimer = null;
        }
        if (activeSharedSocket === socket) {
          activeSharedSocket = null;
        }
        if (!mounted || !authStore.token) return;
        reconnectTimer = setTimeout(() => {
          reconnectDelay = Math.min(reconnectDelay * 1.5, 30_000);
          connect();
        }, reconnectDelay);
      };

      socket.onerror = () => {
        try {
          socket.close();
        } catch {
          // noop
        }
      };
    } catch {
      // Ambiente sem suporte a WebSocket
    }
  }

  watch(
    () => authStore.token,
    (newToken, oldToken) => {
      if (newToken !== oldToken) {
        cleanup();
        if (newToken) connect();
      }
    },
  );

  onMounted(() => {
    mounted = true;
    if (authStore.token) connect();
  });

  onUnmounted(() => {
    mounted = false;
    cleanup();
  });

  return { cleanup, connect };
}
