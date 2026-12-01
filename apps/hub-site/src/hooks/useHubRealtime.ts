import { onMounted, onUnmounted, watch } from 'vue';
import { useQueryClient } from '@tanstack/vue-query';
import { useAuthStore } from '@/stores/auth';
import { resolveApiUrl } from '@/lib/catalog';
import { clearCachedEntry } from '@/lib/cache';

export const HUB_PAYMENT_STATUS_EVENT = 'hub:payment-status';

let sharedStreamActive = false;

export function isSharedHubSocketConnected(): boolean {
  return sharedStreamActive;
}

/**
 * Stream HTTP/2 SSE único compartilhado para todo o Taty's Materials Hub.
 * Autentica exclusivamente via header `Authorization: Bearer <token>` (sem expor JWT na URL
 * e sem bloqueio por Brave Shields / extensões em WebSockets de terceiros).
 */
export function useHubRealtime() {
  const authStore = useAuthStore();
  const queryClient = useQueryClient();

  let abortController: AbortController | null = null;
  let reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  let reconnectDelay = 3000;
  let mounted = true;

  function cleanup() {
    sharedStreamActive = false;
    if (reconnectTimer) {
      clearTimeout(reconnectTimer);
      reconnectTimer = null;
    }
    if (abortController) {
      const ctrl = abortController;
      abortController = null;
      try {
        ctrl.abort();
      } catch {
        // noop
      }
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

  function parseFrame(frame: string) {
    if (!frame) return;
    const lines: string[] = [];
    for (const ln of frame.split(/\r?\n/)) {
      if (ln.startsWith('data:')) {
        lines.push(ln.slice(5).trimStart());
      }
    }
    if (!lines.length) return;
    try {
      handleIncoming(JSON.parse(lines.join('\n')));
    } catch {
      // noop
    }
  }

  async function connect() {
    if (!mounted) return;
    const token = authStore.token;
    if (!token) {
      cleanup();
      return;
    }
    if (abortController) return;

    const controller = new AbortController();
    abortController = controller;
    const apiUrl = resolveApiUrl().replace(/\/+$/, '');

    try {
      const res = await fetch(`${apiUrl}/realtime/stream`, {
        method: 'GET',
        headers: {
          Authorization: `Bearer ${token}`,
          Accept: 'text/event-stream',
        },
        cache: 'no-store',
        signal: controller.signal,
      });

      if (abortController !== controller) return;

      if (!res.ok || !res.body) {
        abortController = null;
        sharedStreamActive = false;
        if (res.status !== 401 && res.status !== 403 && mounted && authStore.token) {
          reconnectTimer = setTimeout(() => {
            reconnectDelay = Math.min(reconnectDelay * 1.5, 30_000);
            void connect();
          }, reconnectDelay);
        }
        return;
      }

      sharedStreamActive = true;
      reconnectDelay = 3000;

      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buffer = '';

      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        let sep = buffer.indexOf('\n\n');
        while (sep !== -1) {
          const chunk = buffer.slice(0, sep);
          buffer = buffer.slice(sep + 2);
          parseFrame(chunk);
          sep = buffer.indexOf('\n\n');
        }
      }
    } catch {
      // Reconexão silenciosa
    } finally {
      if (abortController === controller) {
        abortController = null;
        sharedStreamActive = false;
        if (mounted && authStore.token) {
          reconnectTimer = setTimeout(() => {
            reconnectDelay = Math.min(reconnectDelay * 1.5, 30_000);
            void connect();
          }, reconnectDelay);
        }
      }
    }
  }

  watch(
    () => authStore.token,
    (newToken, oldToken) => {
      if (newToken !== oldToken) {
        cleanup();
        if (newToken) void connect();
      }
    },
  );

  onMounted(() => {
    mounted = true;
    if (authStore.token) void connect();
  });

  onUnmounted(() => {
    mounted = false;
    cleanup();
  });

  return { cleanup, connect };
}
