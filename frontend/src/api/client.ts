export interface ApiResult<T> {
  ok: boolean;
  status: number;
  data: T;
}

export class ApiClientError<T = unknown> extends Error {
  readonly status: number;
  readonly data: T | null;
  readonly path: string;

  constructor(message: string, status: number, path: string, data: T | null = null) {
    super(message);
    this.name = 'ApiClientError';
    this.status = status;
    this.path = path;
    this.data = data;
  }
}

type HttpMethod = 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE';

interface RequestOptions extends Omit<RequestInit, 'headers'> {
  headers?: Record<string, string>;
  auth?: boolean;
  retry401?: boolean;
  _retried?: boolean;
  timeoutMs?: number;
}

const _rawEnvApiBase = (import.meta.env.VITE_API_BASE_URL || '').trim();
const _rawEnvWsBase = (import.meta.env.VITE_WS_BASE_URL || '').trim();

const _isBrowserLocalhost =
  typeof window !== 'undefined' &&
  (window.location.hostname === 'localhost' || window.location.hostname === '127.0.0.1');

const _isLocalTarget = (u: string) => /^https?:\/\/(localhost|127\.0\.0\.1)\b|^wss?:\/\/(localhost|127\.0\.0\.1)\b/i.test(u);

// Se acessado de fora (ex: celular via túnel Cloudflare / LAN), ignora VITE_API_BASE_URL apontando para localhost e usa o proxy same-origin
const _envApiBase = !_isBrowserLocalhost && _isLocalTarget(_rawEnvApiBase) ? '' : _rawEnvApiBase;
const _envWsBase = !_isBrowserLocalhost && _isLocalTarget(_rawEnvWsBase) ? '' : _rawEnvWsBase;

export const API_BASE =
  _envApiBase ||
  (_isBrowserLocalhost
    ? 'http://127.0.0.1:8000'
    : '');

export const WS_BASE =
  _envWsBase ||
  (API_BASE && /^https?:\/\//i.test(API_BASE)
    ? API_BASE.replace(/^http/, 'ws')
    : _isBrowserLocalhost
    ? 'ws://127.0.0.1:8000'
    : typeof window !== 'undefined' && window.location?.host
    ? `${window.location.protocol === 'https:' ? 'wss:' : 'ws:'}//${window.location.host}`
    : '');

let onUnauthorized: (() => void) | null = null;
let inflightRefreshPromise: Promise<string | null> | null = null;

async function refreshAccessTokenSingleFlight(): Promise<string | null> {
  if (inflightRefreshPromise) return inflightRefreshPromise;
  const refreshToken = typeof window !== 'undefined' ? localStorage.getItem('refresh_token') : null;
  if (!refreshToken) return null;

  inflightRefreshPromise = (async () => {
    try {
      const refreshRes = await fetch(resolvePath('/auth/refresh'), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ refresh_token: refreshToken }),
      });
      if (!refreshRes.ok) return null;
      const data = await refreshRes.json();
      if (!data?.access_token) return null;
      localStorage.setItem('token', data.access_token);
      if (data.refresh_token) {
        localStorage.setItem('refresh_token', data.refresh_token);
      }
      if (typeof window !== 'undefined') {
        document.cookie = `auth_token=${data.access_token}; path=/; max-age=2592000; SameSite=Lax`;
        window.dispatchEvent(
          new CustomEvent('tati_auth_token_refreshed', {
            detail: { token: data.access_token, refreshToken: data.refresh_token || refreshToken },
          })
        );
      }
      return data.access_token as string;
    } catch {
      return null;
    } finally {
      inflightRefreshPromise = null;
    }
  })();
  return inflightRefreshPromise;
}

export function registerUnauthorizedHandler(handler: (() => void) | null): void {
  onUnauthorized = handler;
}

function resolvePath(path: string): string {
  if (/^https?:\/\//i.test(path)) return path;
  const base = API_BASE.replace(/\/$/, '');
  const cleanPath = path.startsWith('/') ? path : `/${path}`;
  return `${base}${cleanPath}`;
}

async function request<T>(
  method: HttpMethod,
  path: string,
  body?: any,
  options: RequestOptions = {}
): Promise<T> {
  const url = resolvePath(path);
  const headers: Record<string, string> = {
    ...options.headers,
  };

  const token = typeof window !== 'undefined' ? localStorage.getItem('token') : null;
  if (options.auth !== false && token) {
    headers['Authorization'] = `Bearer ${token}`;
  }

  let finalBody = body;
  if (body !== undefined && !(body instanceof FormData) && !(body instanceof URLSearchParams)) {
    headers['Content-Type'] = 'application/json';
    finalBody = JSON.stringify(body);
  }

  let signal = options.signal;
  let timeoutId: any = null;
  const timeoutMs = options.timeoutMs ?? 20000;

  if (!signal) {
    if (typeof AbortSignal !== 'undefined' && typeof (AbortSignal as any).timeout === 'function') {
      signal = (AbortSignal as any).timeout(timeoutMs);
    } else if (typeof AbortController !== 'undefined') {
      const controller = new AbortController();
      signal = controller.signal;
      timeoutId = setTimeout(() => controller.abort(), timeoutMs);
    }
  }

  let response: Response;
  try {
    response = await fetch(url, {
      method,
      headers,
      body: finalBody,
      ...options,
      signal,
    });
  } finally {
    if (timeoutId) {
      clearTimeout(timeoutId);
    }
  }

  if (response.status === 401 && options.auth !== false && !options._retried) {
    const newAccessToken = await refreshAccessTokenSingleFlight();
    if (newAccessToken) {
      return request<T>(method, path, body, { ...options, _retried: true });
    }

    if (onUnauthorized) {
      onUnauthorized();
    }
  }

  let responseData: any = null;
  const contentType = response.headers.get('content-type') || '';
  if (contentType.includes('application/json')) {
    try {
      responseData = await response.json();
    } catch {
      responseData = null;
    }
  } else {
    try {
      responseData = await response.text();
    } catch {
      responseData = null;
    }
  }

  if (!response.ok) {
    let message = `Request failed with status ${response.status}`;
    if (responseData) {
      if (typeof responseData === 'string') {
        const trimmed = responseData.trim();
        if (/^<!doctype\s+html|^<html\b/i.test(trimmed)) {
          message =
            response.status === 404
              ? 'Service endpoint not found (404). Please refresh or try again shortly.'
              : response.status >= 500
              ? `Server temporarily unavailable (${response.status}). Please try again.`
              : `Request failed with status ${response.status}`;
        } else {
          message = trimmed.slice(0, 300);
        }
      } else if (typeof responseData.detail === 'string') {
        message = responseData.detail;
      } else if (typeof responseData.message === 'string') {
        message = responseData.message;
      } else if (typeof responseData.error === 'string') {
        message = responseData.error;
      } else if (Array.isArray(responseData.detail)) {
        message = responseData.detail
          .map((d: any) => (typeof d === 'string' ? d : d.msg || JSON.stringify(d)))
          .join(', ');
      } else if (typeof responseData === 'object') {
        const firstVal = Object.values(responseData)[0];
        if (typeof firstVal === 'string') message = firstVal;
        else if (Array.isArray(firstVal) && typeof firstVal[0] === 'string') message = firstVal[0];
        else message = JSON.stringify(responseData);
      }
    }
    throw new ApiClientError(message, response.status, path, responseData);
  }

  return responseData as T;
}

export function apiGet<T>(path: string, options?: RequestOptions): Promise<T> {
  return request<T>('GET', path, undefined, options);
}

export function apiPost<T>(path: string, body?: any, options?: RequestOptions): Promise<T> {
  return request<T>('POST', path, body, options);
}

export function apiPut<T>(path: string, body?: any, options?: RequestOptions): Promise<T> {
  return request<T>('PUT', path, body, options);
}

export function apiPatch<T>(path: string, body?: any, options?: RequestOptions): Promise<T> {
  return request<T>('PATCH', path, body, options);
}

export function apiDelete<T>(path: string, options?: RequestOptions): Promise<T> {
  return request<T>('DELETE', path, undefined, options);
}

export function apiPostForm<T>(path: string, form: URLSearchParams | FormData, options?: RequestOptions): Promise<T> {
  return request<T>('POST', path, form, options);
}

export function apiUpload<T>(path: string, form: FormData, options?: RequestOptions): Promise<T> {
  return request<T>('POST', path, form, options);
}

export async function apiFetch(path: string, options: RequestOptions = {}): Promise<Response> {
  const url = resolvePath(path);
  const { headers: optHeaders, ...restOptions } = options;
  const headers: Record<string, string> = {
    ...(optHeaders || {}),
  };

  const token = typeof window !== 'undefined' ? localStorage.getItem('token') : null;
  if (options.auth !== false && token) {
    headers['Authorization'] = `Bearer ${token}`;
  }

  return fetch(url, {
    ...restOptions,
    headers,
  });
}

