/**
 * Utilitário de resolução, detecção (imagem / vídeo / embed) e cache (Cache API + memória)
 * para mídias de Flashcards (Teacher Tatiana AI).
 */

export type FlashcardVideoMedia =
  | {
      kind: 'embed';
      provider: 'youtube' | 'vimeo' | 'gdrive';
      embedUrl: string;
      originalUrl: string;
    }
  | {
      kind: 'video';
      src: string;
      originalUrl: string;
    };

export interface ResolvedFlashcardMedia {
  imageUrl: string | null;
  video: FlashcardVideoMedia | null;
  hasAnyMedia: boolean;
}

const DIRECT_VIDEO_EXT_RE = /\.(mp4|webm|mov|m4v|ogg|ogv)(\?|#|$)/i;
const MEDIA_CACHE_NAME = 'tati-flashcard-media-v1';
const MAX_OBJECT_URL_CACHE = 50;
const MAX_CACHEABLE_BYTES = 45 * 1024 * 1024; // 45 MB por arquivo

const objectUrlCache = new Map<string, string>();
const inFlightFetches = new Map<string, Promise<string>>();

export function normalizeMediaUrl(rawUrl?: string | null): string {
  const trimmed = (rawUrl || '').trim();
  if (!trimmed) return '';
  if (
    trimmed.startsWith('http://') ||
    trimmed.startsWith('https://') ||
    trimmed.startsWith('blob:') ||
    trimmed.startsWith('data:')
  ) {
    return trimmed;
  }
  if (trimmed.startsWith('/')) {
    const apiBase = (import.meta.env.VITE_API_BASE_URL || '').trim().replace(/\/$/, '');
    return apiBase ? `${apiBase}${trimmed}` : trimmed;
  }
  return trimmed;
}

export function extractYouTubeId(url: string): string | null {
  try {
    const parsed = new URL(url);
    const host = parsed.hostname.replace(/^www\./, '').toLowerCase();
    if (host === 'youtu.be') {
      const id = parsed.pathname.replace(/^\/+/, '').split('/')[0];
      return id || null;
    }
    if (host === 'youtube.com' || host === 'm.youtube.com' || host === 'youtube-nocookie.com') {
      if (parsed.pathname === '/watch') {
        return parsed.searchParams.get('v');
      }
      const embedMatch = parsed.pathname.match(/^\/(embed|shorts|live)\/([^/?#]+)/);
      if (embedMatch?.[2]) return embedMatch[2];
    }
  } catch {
    // ignore invalid URL
  }
  return null;
}

export function extractVimeoId(url: string): string | null {
  try {
    const parsed = new URL(url);
    const host = parsed.hostname.replace(/^www\./, '').toLowerCase();
    if (host === 'vimeo.com' || host === 'player.vimeo.com') {
      const match = parsed.pathname.match(/\/(?:video\/)?(\d+)/);
      if (match?.[1]) return match[1];
    }
  } catch {
    // ignore
  }
  return null;
}

export function extractGoogleDriveId(url: string): string | null {
  try {
    const parsed = new URL(url);
    const host = parsed.hostname.replace(/^www\./, '').toLowerCase();
    if (host === 'drive.google.com') {
      const fileMatch = parsed.pathname.match(/\/file\/d\/([^/?#]+)/);
      if (fileMatch?.[1]) return fileMatch[1];
      const qId = parsed.searchParams.get('id');
      if (qId) return qId;
    }
  } catch {
    // ignore
  }
  return null;
}

export function isDirectVideoUrl(url: string): boolean {
  if (!url) return false;
  if (url.startsWith('data:video/')) return true;
  if (DIRECT_VIDEO_EXT_RE.test(url)) return true;
  if (url.includes('/video/upload/')) return true;
  return false;
}

export function parseVideoMedia(rawUrl?: string | null): FlashcardVideoMedia | null {
  const url = normalizeMediaUrl(rawUrl);
  if (!url) return null;

  const ytId = extractYouTubeId(url);
  if (ytId) {
    return {
      kind: 'embed',
      provider: 'youtube',
      embedUrl: `https://www.youtube.com/embed/${encodeURIComponent(ytId)}?rel=0&modestbranding=1`,
      originalUrl: url,
    };
  }

  const vimeoId = extractVimeoId(url);
  if (vimeoId) {
    return {
      kind: 'embed',
      provider: 'vimeo',
      embedUrl: `https://player.vimeo.com/video/${encodeURIComponent(vimeoId)}`,
      originalUrl: url,
    };
  }

  const gdriveId = extractGoogleDriveId(url);
  if (gdriveId) {
    return {
      kind: 'embed',
      provider: 'gdrive',
      embedUrl: `https://drive.google.com/file/d/${encodeURIComponent(gdriveId)}/preview`,
      originalUrl: url,
    };
  }

  if (isDirectVideoUrl(url)) {
    return {
      kind: 'video',
      src: url,
      originalUrl: url,
    };
  }

  return null;
}

/**
 * Resolve imagem e vídeo de um flashcard.
 * Também detecta automaticamente se um link de vídeo foi colado no campo image_url.
 */
export function resolveFlashcardMedia(card?: {
  image_url?: string | null;
  video_url?: string | null;
} | null): ResolvedFlashcardMedia {
  if (!card) {
    return { imageUrl: null, video: null, hasAnyMedia: false };
  }

  const normalizedVideo = normalizeMediaUrl(card.video_url);
  const normalizedImage = normalizeMediaUrl(card.image_url);

  let video: FlashcardVideoMedia | null = null;
  let imageUrl: string | null = null;

  if (normalizedVideo) {
    video = parseVideoMedia(normalizedVideo) || {
      kind: 'video',
      src: normalizedVideo,
      originalUrl: normalizedVideo,
    };
  }

  if (normalizedImage) {
    const imgAsVideo = parseVideoMedia(normalizedImage);
    if (imgAsVideo) {
      if (!video) video = imgAsVideo;
    } else {
      imageUrl = normalizedImage;
    }
  }

  return {
    imageUrl,
    video,
    hasAnyMedia: Boolean(imageUrl || video),
  };
}

function storeObjectUrl(key: string, objUrl: string) {
  if (objectUrlCache.has(key)) {
    objectUrlCache.delete(key);
  }
  objectUrlCache.set(key, objUrl);
  while (objectUrlCache.size > MAX_OBJECT_URL_CACHE) {
    const oldestKey = objectUrlCache.keys().next().value;
    if (!oldestKey) break;
    const oldestVal = objectUrlCache.get(oldestKey);
    objectUrlCache.delete(oldestKey);
    if (oldestVal && oldestVal.startsWith('blob:')) {
      try {
        URL.revokeObjectURL(oldestVal);
      } catch {
        // ignore
      }
    }
  }
}

/**
 * Obtém a URL em cache (memória -> Cache API -> rede com gravação no Cache API)
 * para imagens e vídeos diretos de flashcards. Em caso de bloqueio CORS ou erro,
 * retorna a própria URL original sem quebrar a renderização.
 */
export async function getCachedMediaUrl(rawUrl?: string | null): Promise<string> {
  const url = normalizeMediaUrl(rawUrl);
  if (!url) return '';
  if (url.startsWith('blob:') || url.startsWith('data:') || typeof window === 'undefined') {
    return url;
  }

  const memHit = objectUrlCache.get(url);
  if (memHit) {
    // Move to most-recent (LRU)
    objectUrlCache.delete(url);
    objectUrlCache.set(url, memHit);
    return memHit;
  }

  const existingPromise = inFlightFetches.get(url);
  if (existingPromise) {
    return existingPromise;
  }

  const task = (async (): Promise<string> => {
    try {
      const hasCacheApi = 'caches' in window;
      if (hasCacheApi) {
        const cache = await window.caches.open(MEDIA_CACHE_NAME);
        const cachedResp = await cache.match(url);
        if (cachedResp && cachedResp.ok) {
          const blob = await cachedResp.blob();
          if (blob.size > 0) {
            const objUrl = URL.createObjectURL(blob);
            storeObjectUrl(url, objUrl);
            return objUrl;
          }
        }

        const netResp = await fetch(url, { mode: 'cors', credentials: 'omit' });
        if (netResp.ok && netResp.type !== 'opaque') {
          const contentLen = Number(netResp.headers.get('content-length') || '0');
          if (!contentLen || contentLen <= MAX_CACHEABLE_BYTES) {
            const clone = netResp.clone();
            const blob = await netResp.blob();
            if (blob.size > 0 && blob.size <= MAX_CACHEABLE_BYTES) {
              cache.put(url, clone).catch(() => {});
              const objUrl = URL.createObjectURL(blob);
              storeObjectUrl(url, objUrl);
              return objUrl;
            }
          }
        }
      }
    } catch {
      // Fallback silencioso para URL original (ex: servidor externo sem CORS)
    }
    return url;
  })();

  inFlightFetches.set(url, task);
  try {
    return await task;
  } finally {
    inFlightFetches.delete(url);
  }
}

/**
 * Pré-carrega em background imagens e vídeos diretos dos próximos cards do deck.
 */
export function preloadFlashcardMedia(
  cards: Array<{ image_url?: string | null; video_url?: string | null }>
) {
  if (typeof window === 'undefined' || !Array.isArray(cards)) return;
  for (const card of cards) {
    const resolved = resolveFlashcardMedia(card);
    if (resolved.imageUrl) {
      getCachedMediaUrl(resolved.imageUrl).catch(() => {});
    }
    if (resolved.video?.kind === 'video') {
      getCachedMediaUrl(resolved.video.src).catch(() => {});
    }
  }
}
