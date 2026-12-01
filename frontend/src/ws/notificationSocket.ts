import { API_BASE, WS_BASE } from '../api/client';

export interface NotificationMessage {
  type: string;
  data: Record<string, unknown>;
}

const BASE_RECONNECT_DELAY_MS = 2000;
const MAX_RECONNECT_DELAY_MS = 30000;
const MAX_CONSECUTIVE_FAILURES = 6;
const PING_INTERVAL_MS = 25000;
const VISIBILITY_RESUME_DEBOUNCE_MS = 450;
const IS_DEBUG = false;

export class NotificationWebSocket {
  private socket: WebSocket | null = null;
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  private resumeTimer: ReturnType<typeof setTimeout> | null = null;
  private pingTimer: ReturnType<typeof setInterval> | null = null;
  private reconnectAttempts = 0;
  private shouldReconnect = false;
  private didOpenCurrent = false;
  // Prefere query string (?token=...) por padrão: evita bloqueios de antivírus/firewalls em headers Sec-WebSocket-Protocol longos
  private useSubprotocolFallback = false;
  private attemptedTokenRefresh = false;
  private isRefreshingToken = false;
  private beforeUnloadHandler: (() => void) | null = null;
  private onlineHandler: (() => void) | null = null;
  private visibilityHandler: (() => void) | null = null;
  private tokenRefreshedHandler: (() => void) | null = null;

  constructor(
    private readonly onMessage: (message: NotificationMessage) => void
  ) {}

  isConnectingOrOpen(): boolean {
    return (
      this.socket?.readyState === WebSocket.OPEN ||
      this.socket?.readyState === WebSocket.CONNECTING
    );
  }

  isOpen(): boolean {
    return this.socket?.readyState === WebSocket.OPEN;
  }

  private detachAndCloseSocket(target: WebSocket | null, reason = 'Client closed'): void {
    if (!target) return;
    target.onopen = null;
    target.onmessage = null;
    target.onerror = null;
    target.onclose = null;

    if (target.readyState === WebSocket.OPEN) {
      try {
        target.close(1000, reason);
      } catch {}
    } else if (target.readyState === WebSocket.CONNECTING) {
      // Nunca chama .close() diretamente em CONNECTING (evita o alerta nativo do Chrome no console);
      // aguarda abrir silenciosamente e fecha imediatamente com código 1000.
      target.onopen = () => {
        try {
          target.close(1000, reason);
        } catch {}
      };
    }
  }

  private startPing(): void {
    this.stopPing();
    this.pingTimer = setInterval(() => {
      if (this.socket?.readyState === WebSocket.OPEN) {
        try {
          this.socket.send(JSON.stringify({ type: 'ping', client_time: Date.now() }));
        } catch {}
      }
    }, PING_INTERVAL_MS);
  }

  private stopPing(): void {
    if (this.pingTimer) {
      clearInterval(this.pingTimer);
      this.pingTimer = null;
    }
  }

  private clearTimers(): void {
    if (this.reconnectTimer) {
      clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
    if (this.resumeTimer) {
      clearTimeout(this.resumeTimer);
      this.resumeTimer = null;
    }
  }

  private scheduleDebouncedResume(): void {
    if (!this.shouldReconnect || this.isConnectingOrOpen()) return;
    if (typeof navigator !== 'undefined' && navigator.onLine === false) return;

    if (this.resumeTimer) {
      clearTimeout(this.resumeTimer);
    }
    this.resumeTimer = setTimeout(() => {
      this.resumeTimer = null;
      if (
        !this.shouldReconnect ||
        this.isConnectingOrOpen() ||
        (typeof document !== 'undefined' && document.visibilityState === 'hidden') ||
        (typeof navigator !== 'undefined' && navigator.onLine === false)
      ) {
        return;
      }
      if (this.reconnectTimer) {
        clearTimeout(this.reconnectTimer);
        this.reconnectTimer = null;
      }
      this.reconnectAttempts = 0;
      this.attemptedTokenRefresh = false;
      this.connect();
    }, VISIBILITY_RESUME_DEBOUNCE_MS);
  }

  private async tryRefreshTokenAndReconnect(): Promise<void> {
    if (this.isRefreshingToken || typeof window === 'undefined') return;
    const refreshToken = localStorage.getItem('refresh_token');
    if (!refreshToken) return;

    this.isRefreshingToken = true;
    this.attemptedTokenRefresh = true;
    try {
      const apiBase = API_BASE.replace(/\/+$/, '');
      const res = await fetch(`${apiBase}/auth/refresh`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ refresh_token: refreshToken }),
      });
      if (!res.ok) return;
      const data = await res.json();
      if (data?.access_token) {
        localStorage.setItem('token', data.access_token);
        document.cookie = `auth_token=${data.access_token}; path=/; max-age=2592000; SameSite=Lax`;
        window.dispatchEvent(
          new CustomEvent('tati_auth_token_refreshed', {
            detail: { token: data.access_token },
          })
        );
      }
    } catch {
      // Silencioso; o usuário continuará com fallback HTTP se offline
    } finally {
      this.isRefreshingToken = false;
    }
  }

  connect(): void {
    if (this.isConnectingOrOpen()) {
      return;
    }

    if (typeof navigator !== 'undefined' && navigator.onLine === false) {
      this.shouldReconnect = true;
      return;
    }

    const token = typeof window !== 'undefined' ? localStorage.getItem('token') : null;
    if (!token) {
      return;
    }

    // Se a aba está oculta em segundo plano, aguarda ficar visível para abrir o socket
    if (typeof document !== 'undefined' && document.visibilityState === 'hidden') {
      this.shouldReconnect = true;
      this.registerLifecycleListeners();
      return;
    }

    const base = WS_BASE.replace(/\/+$/, '');
    const url = this.useSubprotocolFallback
      ? `${base}/notifications/ws/`
      : `${base}/notifications/ws/?token=${encodeURIComponent(token)}`;

    this.shouldReconnect = true;
    this.didOpenCurrent = false;
    this.registerLifecycleListeners();

    try {
      const socket = this.useSubprotocolFallback
        ? new WebSocket(url, ['access_token', token])
        : new WebSocket(url);
      this.socket = socket;

      socket.onopen = () => {
        if (this.socket !== socket) {
          this.detachAndCloseSocket(socket, 'Stale socket');
          return;
        }
        this.didOpenCurrent = true;
        this.reconnectAttempts = 0;
        this.attemptedTokenRefresh = false;
        this.startPing();
        if (typeof window !== 'undefined') {
          window.dispatchEvent(new CustomEvent('tati_ws_connected'));
        }
        if (IS_DEBUG) console.debug('[NotificationWS] Conectado.');
      };

      socket.onmessage = (event: MessageEvent) => {
        try {
          const message: NotificationMessage = JSON.parse(event.data);
          this.onMessage(message);
        } catch {
          // Silencioso em caso de erro de parse
        }
      };

      socket.onerror = () => {
        // Tratado em onclose
      };

      socket.onclose = (event) => {
        const openedBeforeClose = this.didOpenCurrent;
        if (this.socket === socket) {
          this.socket = null;
          this.stopPing();
        }

        if (event.code === 4001 && this.shouldReconnect && !this.attemptedTokenRefresh) {
          void this.tryRefreshTokenAndReconnect();
          return;
        }

        if (
          event.code === 1000 ||
          event.code === 4001 ||
          event.code === 4003 ||
          !this.shouldReconnect
        ) {
          return;
        }

        if (!openedBeforeClose) {
          this.useSubprotocolFallback = !this.useSubprotocolFallback;
        }

        this.scheduleReconnect();
      };
    } catch {
      this.useSubprotocolFallback = !this.useSubprotocolFallback;
      this.scheduleReconnect();
    }
  }

  private registerLifecycleListeners(): void {
    if (typeof window === 'undefined' || this.beforeUnloadHandler) return;

    this.beforeUnloadHandler = () => {
      this.stopPing();
      this.clearTimers();
      if (this.socket) {
        const s = this.socket;
        this.socket = null;
        this.detachAndCloseSocket(s, 'Page unloaded');
      }
    };
    this.onlineHandler = () => {
      this.scheduleDebouncedResume();
    };
    this.visibilityHandler = () => {
      if (document.visibilityState === 'visible') {
        this.scheduleDebouncedResume();
      }
    };
    this.tokenRefreshedHandler = () => {
      this.reconnectWithFreshToken();
    };

    window.addEventListener('beforeunload', this.beforeUnloadHandler);
    window.addEventListener('online', this.onlineHandler);
    window.addEventListener('tati_auth_token_refreshed', this.tokenRefreshedHandler);
    document.addEventListener('visibilitychange', this.visibilityHandler);
  }

  private scheduleReconnect(): void {
    if (!this.shouldReconnect || this.reconnectTimer) return;
    if (typeof document !== 'undefined' && document.visibilityState === 'hidden') return;
    if (this.reconnectAttempts >= MAX_CONSECUTIVE_FAILURES) {
      // Pausa tentativas automáticas até próxima interação de visibilidade/rede; fallback HTTP mantém presença ativa
      return;
    }

    const jitter = Math.floor(Math.random() * 600);
    const delay =
      Math.min(
        BASE_RECONNECT_DELAY_MS * Math.pow(2, this.reconnectAttempts),
        MAX_RECONNECT_DELAY_MS
      ) + jitter;
    this.reconnectAttempts += 1;

    this.reconnectTimer = setTimeout(() => {
      this.reconnectTimer = null;
      this.connect();
    }, delay);
  }

  send(data: any): boolean {
    if (this.socket && this.socket.readyState === WebSocket.OPEN) {
      try {
        const payload = typeof data === 'string' ? data : JSON.stringify(data);
        this.socket.send(payload);
        return true;
      } catch {
        return false;
      }
    }
    return false;
  }

  reconnectWithFreshToken(): void {
    const token = typeof window !== 'undefined' ? localStorage.getItem('token') : null;
    if (!token) return;
    this.clearTimers();
    this.reconnectAttempts = 0;
    this.shouldReconnect = true;
    if (this.socket) {
      const stale = this.socket;
      this.socket = null;
      this.stopPing();
      this.detachAndCloseSocket(stale, 'Token refreshed');
    }
    this.connect();
  }

  disconnect(): void {
    this.shouldReconnect = false;
    this.stopPing();
    this.clearTimers();

    if (typeof window !== 'undefined') {
      if (this.beforeUnloadHandler) {
        window.removeEventListener('beforeunload', this.beforeUnloadHandler);
        this.beforeUnloadHandler = null;
      }
      if (this.onlineHandler) {
        window.removeEventListener('online', this.onlineHandler);
        this.onlineHandler = null;
      }
      if (this.tokenRefreshedHandler) {
        window.removeEventListener('tati_auth_token_refreshed', this.tokenRefreshedHandler);
        this.tokenRefreshedHandler = null;
      }
      if (this.visibilityHandler) {
        document.removeEventListener('visibilitychange', this.visibilityHandler);
        this.visibilityHandler = null;
      }
    }

    if (this.socket) {
      const socket = this.socket;
      this.socket = null;
      this.detachAndCloseSocket(socket, 'Client disconnected');
    }
  }
}

let globalNotificationSocket: NotificationWebSocket | null = null;

export function setGlobalNotificationSocket(socket: NotificationWebSocket | null): void {
  globalNotificationSocket = socket;
}

export function getGlobalNotificationSocket(): NotificationWebSocket | null {
  return globalNotificationSocket;
}
