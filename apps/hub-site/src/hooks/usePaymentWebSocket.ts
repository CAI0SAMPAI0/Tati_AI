import { onMounted, onUnmounted, watch, type Ref } from 'vue';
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
  let fallbackAbort: AbortController | null = null;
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
    if (reconnectTimeout) {
      clearTimeout(reconnectTimeout);
      reconnectTimeout = null;
    }
    if (fallbackAbort) {
      const ctrl = fallbackAbort;
      fallbackAbort = null;
      try {
        ctrl.abort();
      } catch {}
    }
  }

  async function connect() {
    const isEnabled =
      typeof options.enabled === 'object' ? options.enabled.value : (options.enabled ?? true);
    if (!isComponentMounted || !isEnabled) return;

    if (typeof window !== 'undefined') {
      window.addEventListener(HUB_PAYMENT_STATUS_EVENT, onSharedEvent);
    }

    if (isSharedHubSocketConnected() || fallbackAbort) return;

    const session = getStoredSession();
    if (!session?.token) return;

    const controller = new AbortController();
    fallbackAbort = controller;
    const apiUrl = resolveApiUrl().replace(/\/+$/, '');

    try {
      const res = await fetch(`${apiUrl}/realtime/stream`, {
        method: 'GET',
        headers: {
          Authorization: `Bearer ${session.token}`,
          Accept: 'text/event-stream',
        },
        cache: 'no-store',
        signal: controller.signal,
      });

      if (!res.ok || !res.body) return;

      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buffer = '';

      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        let sep = buffer.indexOf('\n\n');
        while (sep !== -1) {
          const frame = buffer.slice(0, sep);
          buffer = buffer.slice(sep + 2);
          const dataLines = frame
            .split(/\r?\n/)
            .filter((l) => l.startsWith('data:'))
            .map((l) => l.slice(5).trimStart());
          if (dataLines.length) {
            try {
              const parsed = JSON.parse(dataLines.join('\n'));
              const payload =
                parsed?.data && typeof parsed.data === 'object'
                  ? { ...parsed.data, type: parsed.data.type || parsed.type }
                  : parsed;
              dispatchStatus(payload as PaymentStatusMessage);
            } catch {}
          }
          sep = buffer.indexOf('\n\n');
        }
      }
    } catch {
      // Silencioso; CheckoutFlow também mantém polling HTTP de segurança
    } finally {
      if (fallbackAbort === controller) {
        fallbackAbort = null;
        const stillEnabled =
          typeof options.enabled === 'object' ? options.enabled.value : (options.enabled ?? true);
        if (isComponentMounted && stillEnabled && !isSharedHubSocketConnected()) {
          reconnectTimeout = setTimeout(() => {
            if (isComponentMounted) void connect();
          }, 4000);
        }
      }
    }
  }

  if (typeof options.enabled === 'object') {
    watch(options.enabled, (newVal) => {
      if (newVal) {
        void connect();
      } else {
        cleanup();
      }
    });
  }

  onMounted(() => {
    isComponentMounted = true;
    const isEnabled =
      typeof options.enabled === 'object' ? options.enabled.value : (options.enabled ?? true);
    if (isEnabled) void connect();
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
