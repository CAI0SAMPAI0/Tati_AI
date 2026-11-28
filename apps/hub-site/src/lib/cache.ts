const CACHE_PREFIX = 'tati_hub_swr_v1:';

export interface CachedEntry<T> {
  data: T;
  updatedAt: number;
  expiresAt: number;
}

export function getCachedEntry<T>(key: string): CachedEntry<T> | null {
  if (typeof window === 'undefined') return null;
  try {
    const raw = window.localStorage.getItem(`${CACHE_PREFIX}${key}`);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as CachedEntry<T>;
    if (!parsed || typeof parsed.updatedAt !== 'number') return null;
    if (typeof parsed.expiresAt === 'number' && Date.now() > parsed.expiresAt) {
      window.localStorage.removeItem(`${CACHE_PREFIX}${key}`);
      return null;
    }
    return parsed;
  } catch {
    return null;
  }
}

export function setCachedEntry<T>(key: string, data: T, ttlMs = 30 * 60 * 1000): void {
  if (typeof window === 'undefined') return;
  try {
    const now = Date.now();
    const payload: CachedEntry<T> = {
      data,
      updatedAt: now,
      expiresAt: now + ttlMs,
    };
    window.localStorage.setItem(`${CACHE_PREFIX}${key}`, JSON.stringify(payload));
  } catch {
    // Quota excedida ou navegação privada — ignora silenciosamente
  }
}

export function clearCachedEntry(key: string): void {
  if (typeof window === 'undefined') return;
  try {
    window.localStorage.removeItem(`${CACHE_PREFIX}${key}`);
  } catch {
    // noop
  }
}
