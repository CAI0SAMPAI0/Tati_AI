import { API_BASE } from '../api/client';

export interface NotificationMessage {
  type: string;
  data: Record<string, unknown>;
}

const BASE_RECONNECT_DELAY_MS = 2000;
const MAX_RECONNECT_DELAY_MS = 30000;
const VISIBILITY_RESUME_DEBOUNCE_MS = 350;

/**
 * Cliente de eventos em tempo real via HTTP/2 Server-Sent Events (fetch stream)
 * autenticado exclusivamente pelo header `Authorization: Bearer <token>`:
 * - Nunca expõe JWT em URLs ou logs;
 * - Não dispara alertas de `WebSocket connection failed` em navegadores com Brave Shields / uBlock / firewalls;
 * - Mantém a mesma interface pública (`NotificationWebSocket`) usada por toda a aplicação.
 */
export class NotificationWebSocket {
  private abortController: AbortController | null = null;
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  private resumeTimer: ReturnType<typeof setTimeout> | null = null;
  private reconnectAttempts = 0;
  private shouldReconnect = false;
  private streamConnected = false;
  private streamConnecting = false;
  private attemptedTokenRefresh = false;
  private isRefreshingToken = false;
  private lastHttpHeartbeatAt = 0;
  private beforeUnloadHandler: (() => void) | null = null;
  private onlineHandler: (() => void) | null = null;
  private visibilityHandler: (() => void) | null = null;
  private tokenRefreshedHandler: (() => void) | null = null;

  constructor(
    private readonly onMessage: (message: NotificationMessage) => void
  ) {}

  isConnectingOrOpen(): boolean {
    return this.streamConnected || this.streamConnecting;
  }

  isOpen(): boolean {
    return this.streamConnected;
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

  private abortCurrentStream(): void {
    this.streamConnected = false;
    this.streamConnecting = false;
    if (this.abortController) {
      const ctrl = this.abortController;
      this.abortController = null;
      try {
        ctrl.abort();
      } catch {}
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

  private async tryRefreshTokenAndReconnect(): Promise<boolean> {
    if (this.isRefreshingToken || typeof window === 'undefined') return false;
    const refreshToken = localStorage.getItem('refresh_token');
    if (!refreshToken) return false;

    this.isRefreshingToken = true;
    this.attemptedTokenRefresh = true;
    try {
      const apiBase = API_BASE.replace(/\/+$/, '');
      const res = await fetch(`${apiBase}/auth/refresh`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ refresh_token: refreshToken }),
      });
      if (!res.ok) return false;
      const data = await res.json();
      if (data?.access_token) {
        localStorage.setItem('token', data.access_token);
        document.cookie = `auth_token=${data.access_token}; path=/; max-age=2592000; SameSite=Lax`;
        window.dispatchEvent(
          new CustomEvent('tati_auth_token_refreshed', {
            detail: { token: data.access_token },
          })
        );
        return true;
      }
      return false;
    } catch {
      return false;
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
      this.registerLifecycleListeners();
      return;
    }

    const token = typeof window !== 'undefined' ? localStorage.getItem('token') : null;
    if (!token) {
      return;
    }

    this.shouldReconnect = true;
    this.registerLifecycleListeners();
    void this.openStream(token);
  }

  private async openStream(token: string): Promise<void> {
    this.abortCurrentStream();
    const controller = new AbortController();
    this.abortController = controller;
    this.streamConnecting = true;

    const apiBase = API_BASE.replace(/\/+$/, '');
    const streamUrl = `${apiBase}/realtime/stream`;

    try {
      const response = await fetch(streamUrl, {
        method: 'GET',
        headers: {
          Authorization: `Bearer ${token}`,
          Accept: 'text/event-stream',
        },
        cache: 'no-store',
        signal: controller.signal,
      });

      if (this.abortController !== controller) {
        return;
      }

      if (response.status === 401) {
        this.streamConnecting = false;
        this.abortController = null;
        if (this.shouldReconnect && !this.attemptedTokenRefresh) {
          await this.tryRefreshTokenAndReconnect();
        }
        return;
      }

      if (response.status === 403 || !response.ok || !response.body) {
        this.streamConnecting = false;
        this.abortController = null;
        if (response.status !== 403) {
          this.scheduleReconnect();
        }
        return;
      }

      this.streamConnecting = false;
      this.streamConnected = true;
      this.reconnectAttempts = 0;
      this.attemptedTokenRefresh = false;

      if (typeof window !== 'undefined') {
        window.dispatchEvent(new CustomEvent('tati_ws_connected'));
      }

      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = '';

      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });

        let boundary = buffer.indexOf('\n\n');
        while (boundary !== -1) {
          const rawEvent = buffer.slice(0, boundary);
          buffer = buffer.slice(boundary + 2);
          this.processSseFrame(rawEvent);
          boundary = buffer.indexOf('\n\n');
        }
      }
    } catch {
      // Abort intencional ou oscilação de rede — reconecta silenciosamente sem poluir o console
    } finally {
      if (this.abortController === controller) {
        this.abortController = null;
        this.streamConnecting = false;
        this.streamConnected = false;
        if (this.shouldReconnect) {
          this.scheduleReconnect();
        }
      }
    }
  }

  private processSseFrame(frame: string): void {
    if (!frame) return;
    const dataLines: string[] = [];
    for (const line of frame.split(/\r?\n/)) {
      if (line.startsWith('data:')) {
        dataLines.push(line.slice(5).trimStart());
      }
    }
    if (!dataLines.length) return;
    try {
      const parsed = JSON.parse(dataLines.join('\n')) as NotificationMessage;
      if (parsed && parsed.type) {
        this.onMessage(parsed);
      }
    } catch {
      // ignora linhas malformadas
    }
  }

  private registerLifecycleListeners(): void {
    if (typeof window === 'undefined' || this.beforeUnloadHandler) return;

    this.beforeUnloadHandler = () => {
      this.clearTimers();
      this.abortCurrentStream();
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

    const jitter = Math.floor(Math.random() * 600);
    const delay =
      Math.min(
        BASE_RECONNECT_DELAY_MS * Math.pow(2, Math.min(this.reconnectAttempts, 5)),
        MAX_RECONNECT_DELAY_MS
      ) + jitter;
    this.reconnectAttempts += 1;

    this.reconnectTimer = setTimeout(() => {
      this.reconnectTimer = null;
      this.connect();
    }, delay);
  }

  send(data: any): boolean {
    if (!this.streamConnected) {
      return false;
    }

    const msgType = typeof data === 'object' && data ? data.type : '';
    if (msgType === 'request_presence_sync') {
      void this.fetchPresenceSync();
      return true;
    }

    if (msgType === 'heartbeat' || msgType === 'ping') {
      const now = Date.now();
      // O loop SSE no servidor já renova a presença a cada 20s; envia POST apenas em atividade explícita espaçada
      if (now - this.lastHttpHeartbeatAt >= 45_000) {
        this.lastHttpHeartbeatAt = now;
        const token = typeof window !== 'undefined' ? localStorage.getItem('token') : null;
        if (token) {
          const apiBase = API_BASE.replace(/\/+$/, '');
          fetch(`${apiBase}/auth/heartbeat`, {
            method: 'POST',
            headers: {
              Authorization: `Bearer ${token}`,
              'Content-Type': 'application/json',
            },
            body: '{}',
          }).catch(() => {});
        }
      }
      return true;
    }

    return true;
  }

  private async fetchPresenceSync(): Promise<void> {
    const token = typeof window !== 'undefined' ? localStorage.getItem('token') : null;
    if (!token) return;
    try {
      const apiBase = API_BASE.replace(/\/+$/, '');
      const res = await fetch(`${apiBase}/realtime/presence-sync`, {
        method: 'GET',
        headers: { Authorization: `Bearer ${token}` },
        cache: 'no-store',
      });
      if (!res.ok) return;
      const json = await res.json();
      if (Array.isArray(json?.online_users)) {
        this.onMessage({
          type: 'presence_sync',
          data: { online_users: json.online_users },
        });
      }
    } catch {}
  }

  reconnectWithFreshToken(): void {
    const token = typeof window !== 'undefined' ? localStorage.getItem('token') : null;
    if (!token) return;
    this.clearTimers();
    this.reconnectAttempts = 0;
    this.shouldReconnect = true;
    this.abortCurrentStream();
    this.connect();
  }

  disconnect(): void {
    this.shouldReconnect = false;
    this.clearTimers();
    this.abortCurrentStream();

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
  }
}

let globalNotificationSocket: NotificationWebSocket | null = null;

export function setGlobalNotificationSocket(socket: NotificationWebSocket | null): void {
  globalNotificationSocket = socket;
}

export function getGlobalNotificationSocket(): NotificationWebSocket | null {
  return globalNotificationSocket;
}
