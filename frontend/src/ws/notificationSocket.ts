import { API_BASE, WS_BASE } from '../api/client';

export interface NotificationMessage {
  type: string;
  data: Record<string, unknown>;
}

const BASE_RECONNECT_DELAY_MS = 1500;
const MAX_RECONNECT_DELAY_MS = 15000;
const PING_INTERVAL_MS = 25000;
const IS_DEBUG = false; // Mudo por padrão para não poluir o DevTools

export class NotificationWebSocket {
  private socket: WebSocket | null = null;
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  private pingTimer: ReturnType<typeof setInterval> | null = null;
  private reconnectAttempts = 0;
  private shouldReconnect = false;
  private didOpenCurrent = false;
  private useQueryAuthFallback = false;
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

    const token = typeof window !== 'undefined' ? localStorage.getItem('token') : null;

    if (!token) {
      return;
    }

    const base = WS_BASE.replace(/\/+$/, '');
    const url = this.useQueryAuthFallback
      ? `${base}/notifications/ws/?token=${encodeURIComponent(token)}`
      : `${base}/notifications/ws/`;

    this.shouldReconnect = true;
    this.didOpenCurrent = false;

    // Garante fechamento limpo ao recarregar/descarregar a página e reconexão ao voltar online/visível
    if (typeof window !== 'undefined' && !this.beforeUnloadHandler) {
      this.beforeUnloadHandler = () => {
        this.shouldReconnect = false;
        this.stopPing();
        if (this.socket) {
          const s = this.socket;
          this.socket = null;
          if (s.readyState === WebSocket.OPEN) {
            try {
              s.close(1000, 'Page unloaded');
            } catch {}
          }
        }
      };
      this.onlineHandler = () => {
        if (this.shouldReconnect && !this.isConnectingOrOpen()) {
          this.reconnectAttempts = 0;
          this.attemptedTokenRefresh = false;
          if (this.reconnectTimer) {
            clearTimeout(this.reconnectTimer);
            this.reconnectTimer = null;
          }
          this.connect();
        }
      };
      this.visibilityHandler = () => {
        if (
          document.visibilityState === 'visible' &&
          this.shouldReconnect &&
          !this.isConnectingOrOpen()
        ) {
          this.reconnectAttempts = 0;
          this.attemptedTokenRefresh = false;
          if (this.reconnectTimer) {
            clearTimeout(this.reconnectTimer);
            this.reconnectTimer = null;
          }
          this.connect();
        }
      };
      this.tokenRefreshedHandler = () => {
        this.reconnectWithFreshToken();
      };
      window.addEventListener('beforeunload', this.beforeUnloadHandler);
      window.addEventListener('pagehide', this.beforeUnloadHandler);
      window.addEventListener('online', this.onlineHandler);
      window.addEventListener('tati_auth_token_refreshed', this.tokenRefreshedHandler);
      document.addEventListener('visibilitychange', this.visibilityHandler);
    }

    try {
      const socket = this.useQueryAuthFallback
        ? new WebSocket(url)
        : new WebSocket(url, ['access_token', token]);
      this.socket = socket;

      socket.onopen = () => {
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
          // Silencioso em caso de erro de parse para não travar
        }
      };

      socket.onerror = () => {
        // Silencioso no console para evitar poluição no DevTools
      };

      socket.onclose = (event) => {
        const openedBeforeClose = this.didOpenCurrent;
        if (this.socket === socket) {
          this.socket = null;
          this.stopPing();
        }

        // Token expirado/rejeitado: tenta renovar automaticamente via refresh_token uma vez
        if (event.code === 4001 && this.shouldReconnect && !this.attemptedTokenRefresh) {
          void this.tryRefreshTokenAndReconnect();
          return;
        }

        // Fechamento intencional (logout/unload) ou token restrito/irrecuperável: não reconecta
        if (
          event.code === 1000 ||
          event.code === 4001 ||
          event.code === 4003 ||
          !this.shouldReconnect
        ) {
          return;
        }

        // Se o handshake falhou antes de abrir (ex: proxy/rede corporativa/WebView rejeitando JWT em Sec-WebSocket-Protocol),
        // alterna automaticamente para autenticação via query string na próxima reconexão
        if (!openedBeforeClose) {
          this.useQueryAuthFallback = !this.useQueryAuthFallback;
        }

        this.scheduleReconnect();
      };
    } catch {
      this.useQueryAuthFallback = !this.useQueryAuthFallback;
      this.scheduleReconnect();
    }
  }

  private scheduleReconnect(): void {
    if (!this.shouldReconnect || this.reconnectTimer) return;

    const delay = Math.min(
      BASE_RECONNECT_DELAY_MS * Math.pow(2, this.reconnectAttempts),
      MAX_RECONNECT_DELAY_MS
    );
    this.reconnectAttempts = Math.min(this.reconnectAttempts + 1, 5);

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
    if (this.reconnectTimer) {
      clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
    this.reconnectAttempts = 0;
    this.shouldReconnect = true;
    if (this.socket) {
      const stale = this.socket;
      this.socket = null;
      this.stopPing();
      try {
        if (stale.readyState === WebSocket.OPEN) {
          stale.close(1000, 'Token refreshed');
        }
      } catch {}
    }
    this.connect();
  }

  disconnect(): void {
    this.shouldReconnect = false;
    this.stopPing();

    if (typeof window !== 'undefined') {
      if (this.beforeUnloadHandler) {
        window.removeEventListener('beforeunload', this.beforeUnloadHandler);
        window.removeEventListener('pagehide', this.beforeUnloadHandler);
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

    if (this.reconnectTimer) {
      clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }

    if (this.socket) {
      const socket = this.socket;
      this.socket = null;
      if (socket.readyState === WebSocket.OPEN) {
        try {
          socket.close(1000, 'Client disconnected');
        } catch {}
      } else if (socket.readyState === WebSocket.CONNECTING) {
        socket.onopen = () => {
          try {
            socket.close(1000, 'Client disconnected');
          } catch {}
        };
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
