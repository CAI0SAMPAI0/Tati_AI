import { WS_BASE } from '../api/client';

export interface NotificationMessage {
  type: string;
  data: Record<string, unknown>;
}

const BASE_RECONNECT_DELAY_MS = 3000;
const MAX_RECONNECT_DELAY_MS = 30000;
const PING_INTERVAL_MS = 25000;
const IS_DEBUG = false; // Mudo por padrão para não poluir o DevTools

export class NotificationWebSocket {
  private socket: WebSocket | null = null;
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  private pingTimer: ReturnType<typeof setInterval> | null = null;
  private reconnectAttempts = 0;
  private shouldReconnect = false;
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

  connect(): void {
    if (this.isConnectingOrOpen()) {
      return;
    }

    const token = typeof window !== 'undefined' ? localStorage.getItem('token') : null;

    if (!token) {
      return;
    }

    const base = WS_BASE.replace(/\/+$/, '');
    const url = `${base}/notifications/ws/`;

    this.shouldReconnect = true;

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
      const socket = new WebSocket(url, ['access_token', token]);
      this.socket = socket;

      socket.onopen = () => {
        this.reconnectAttempts = 0;
        this.startPing();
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
        if (this.socket === socket) {
          this.socket = null;
          this.stopPing();
        }

        // Se o fechamento foi normal (ex: logout ou unload) ou token inválido/restrito, não reconecta
        if (
          event.code === 1000 ||
          event.code === 4001 ||
          event.code === 4003 ||
          !this.shouldReconnect
        ) {
          return;
        }

        this.scheduleReconnect();
      };
    } catch {
      this.scheduleReconnect();
    }
  }

  private scheduleReconnect(): void {
    if (!this.shouldReconnect || this.reconnectTimer) return;

    const delay = Math.min(
      BASE_RECONNECT_DELAY_MS * Math.pow(2, this.reconnectAttempts),
      MAX_RECONNECT_DELAY_MS
    );
    this.reconnectAttempts = Math.min(this.reconnectAttempts + 1, 6);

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
