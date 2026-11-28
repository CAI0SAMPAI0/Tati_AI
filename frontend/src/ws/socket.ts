import { WS_BASE } from '../api/client';
import type { WsConnectionConfig, WsIncomingMessage, WsOutgoingMessage } from './types';

const PING_INTERVAL_MS = 20_000;
const RECONNECT_DELAY_MS = 3_000;

export class TatiWebSocket {
  private ws: WebSocket | null = null;
  private pingTimer: ReturnType<typeof setInterval> | null = null;
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  private destroyed = false;
  private didOpenCurrent = false;
  private useQueryAuthFallback = false;
  private config: WsConnectionConfig;

  constructor(config: WsConnectionConfig) {
    this.config = config;
  }

  connect(): void {
    if (this.destroyed) return;

    const token = typeof window !== 'undefined' ? localStorage.getItem('token') : null;
    if (!token) return;

    const path = '/chat/ws';
    const base = WS_BASE || (typeof window !== 'undefined' && window.location?.host
      ? `${window.location.protocol === 'https:' ? 'wss:' : 'ws:'}//${window.location.host}`
      : '');
    const wsUrl = `${base}${path}`;

    const params = new URLSearchParams();
    if (this.config.simulationId) {
      params.set('simulation_id', this.config.simulationId);
    }
    if (this.useQueryAuthFallback) {
      params.set('token', token);
    }
    const qs = params.toString();
    const finalUrl = qs ? `${wsUrl}?${qs}` : wsUrl;

    this.didOpenCurrent = false;
    try {
      this.ws = this.useQueryAuthFallback
        ? new WebSocket(finalUrl)
        : new WebSocket(finalUrl, ['access_token', token]);
    } catch {
      this.useQueryAuthFallback = !this.useQueryAuthFallback;
      return;
    }

    this.ws.onopen = () => {
      this.didOpenCurrent = true;
      this.startPing();
      this.config.onOpen?.();
    };

    this.ws.onmessage = (event) => {
      try {
        const msg: WsIncomingMessage = JSON.parse(event.data as string);
        this.config.onMessage(msg);
      } catch {
        // Ignore parse error
      }
    };

    this.ws.onclose = (event) => {
      const openedBeforeClose = this.didOpenCurrent;
      this.stopPing();
      this.config.onClose?.();
      if (!this.destroyed && event.code !== 1000 && event.code !== 4001) {
        if (!openedBeforeClose) {
          this.useQueryAuthFallback = !this.useQueryAuthFallback;
        }
        this.reconnectTimer = setTimeout(() => this.connect(), RECONNECT_DELAY_MS);
      }
    };

    this.ws.onerror = (error) => {
      this.config.onError?.(error);
    };
  }

  send(message: WsOutgoingMessage): void {
    if (this.ws?.readyState === WebSocket.OPEN) {
      this.ws.send(JSON.stringify(message));
    } else {
      console.warn('WS not open. State:', this.ws?.readyState);
    }
  }

  waitUntilOpen(timeoutMs = 6000): Promise<void> {
    if (this.ws?.readyState === WebSocket.OPEN) return Promise.resolve();
    if (!this.ws || this.ws.readyState === WebSocket.CLOSED) {
      this.connect();
    }
    return new Promise((resolve, reject) => {
      const start = Date.now();
      const timer = setInterval(() => {
        if (this.ws?.readyState === WebSocket.OPEN) {
          clearInterval(timer);
          resolve();
          return;
        }
        if (Date.now() - start > timeoutMs) {
          clearInterval(timer);
          reject(new Error('WebSocket timeout'));
        }
      }, 100);
    });
  }

  disconnect(): void {
    this.destroyed = true;
    this.stopPing();
    if (this.reconnectTimer) {
      clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
    if (this.ws) {
      this.ws.close();
      this.ws = null;
    }
  }

  private startPing(): void {
    this.stopPing();
    this.pingTimer = setInterval(() => {
      this.send({ type: 'ping' });
    }, PING_INTERVAL_MS);
  }

  private stopPing(): void {
    if (this.pingTimer) {
      clearInterval(this.pingTimer);
      this.pingTimer = null;
    }
  }

  get readyState(): number {
    return this.ws?.readyState ?? WebSocket.CLOSED;
  }
}
