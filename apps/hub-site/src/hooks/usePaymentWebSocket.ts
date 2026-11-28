import { ref, onMounted, onUnmounted, watch, type Ref } from 'vue';
import { getStoredSession } from '@tati/hub-core';
import { resolveApiUrl } from '@/lib/catalog';
import {
  HUB_PAYMENT_STATUS_EVENT,
  isSharedHubSocketConnected,
} from '@/hooks/useHubRealtime';

export interface PaymentStatusMessage {
  type: 'payment_status';
  status: 'confirmed' | 'refused';
  payment_id: string;
  content_id?: string;
  title?: string;
  reason?: string;
  event?: string;
}

export interface UsePaymentWebSocketOptions {
  onConfirmed?: (data: PaymentStatusMessage) => void;
  onRefused?: (data: PaymentStatusMessage) => void;
  enabled?: Ref<boolean> | boolean;
}

export function usePaymentWebSocket(options: UsePaymentWebSocketOptions = {}) {
  const socketRef = ref<WebSocket | null>(null);
  let pingInterval: ReturnType<typeof setInterval> | null = null;
  let reconnectTimeout: ReturnType<typeof setTimeout> | null = null;
  let isComponentMounted = true;

  function dispatchStatus(data: PaymentStatusMessage) {
    if (!isComponentMounted || data.type !== 'payment_status') return;
    if (data.status === 'confirmed') {
      options.onConfirmed?.(data);
    } else if (data.status === 'refused') {
      options.onRefused?.(data);
    }
  }

  function onSharedEvent(event: Event) {
    const custom = event as CustomEvent<PaymentStatusMessage>;
    if (custom?.detail) {
      dispatchStatus(custom.detail);
    }
  }

  function cleanup() {
    if (typeof window !== 'undefined') {
      window.removeEventListener(HUB_PAYMENT_STATUS_EVENT, onSharedEvent);
    }
    if (pingInterval) {
      clearInterval(pingInterval);
      pingInterval = null;
    }
    if (reconnectTimeout) {
      clearTimeout(reconnectTimeout);
      reconnectTimeout = null;
    }
    if (socketRef.value) {
      socketRef.value.onclose = null;
      socketRef.value.close();
      socketRef.value = null;
    }
  }

  function connect() {
    const isEnabled =
      typeof options.enabled === 'object' ? options.enabled.value : (options.enabled ?? true);
    if (!isComponentMounted || !isEnabled) return;

    if (typeof window !== 'undefined') {
      window.addEventListener(HUB_PAYMENT_STATUS_EVENT, onSharedEvent);
    }

    // Reutiliza o WebSocket único compartilhado do Hub se já estiver ativo
    if (isSharedHubSocketConnected()) return;

    const session = getStoredSession();
    if (!session?.token) return;

    const apiUrl = resolveApiUrl().replace(/\/+$/, '');
    const wsBase = apiUrl.replace(/^https:/, 'wss:').replace(/^http:/, 'ws:');
    const url = `${wsBase}/ws/notifications?token=${encodeURIComponent(session.token)}`;

    try {
      const socket = new WebSocket(url);
      socketRef.value = socket;

      socket.onopen = () => {
        if (!isComponentMounted) return;
        pingInterval = setInterval(() => {
          if (socket.readyState === WebSocket.OPEN) {
            socket.send(JSON.stringify({ type: 'ping' }));
          }
        }, 30_000);
      };

      socket.onmessage = (event) => {
        if (!isComponentMounted || event.data === 'pong') return;
        try {
          const parsed = JSON.parse(event.data);
          const payload =
            parsed?.data && typeof parsed.data === 'object'
              ? { ...parsed.data, type: parsed.data.type || parsed.type }
              : parsed;
          dispatchStatus(payload as PaymentStatusMessage);
        } catch {
          // mensagem não-JSON ignorada
        }
      };

      socket.onclose = () => {
        if (!isComponentMounted) return;
        if (pingInterval) {
          clearInterval(pingInterval);
          pingInterval = null;
        }
        reconnectTimeout = setTimeout(() => {
          if (isComponentMounted) connect();
        }, 5_000);
      };

      socket.onerror = () => {
        socket.close();
      };
    } catch {
      // Ignora erro em ambientes sem suporte
    }
  }

  if (typeof options.enabled === 'object') {
    watch(options.enabled, (newVal) => {
      if (newVal) {
        connect();
      } else {
        cleanup();
      }
    });
  }

  onMounted(() => {
    isComponentMounted = true;
    const isEnabled =
      typeof options.enabled === 'object' ? options.enabled.value : (options.enabled ?? true);
    if (isEnabled) connect();
  });

  onUnmounted(() => {
    isComponentMounted = false;
    cleanup();
  });

  return {
    cleanup,
    connect,
  };
}
