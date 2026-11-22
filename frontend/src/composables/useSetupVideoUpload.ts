import { ref } from 'vue';
import { API_BASE, apiGet, apiPut } from '@/api/client';
import { ENDPOINTS } from '@/api/endpoints';
import { useToast } from '@/composables/useToast';

export interface SetupVideoUploadState {
  isUploading: boolean;
  progress: number;
  fileName: string;
  stageLabel: string;
  error: string | null;
  lastSavedVideo: any | null;
}

// Module-level singleton state so video upload SURVIVES leaving ConfigSection,
// switching Dashboard tabs, navigating across routes, or even clicking Logout mid-flight!
const isUploading = ref(false);
const progress = ref(0);
const fileName = ref('');
const stageLabel = ref('');
const error = ref<string | null>(null);
const lastSavedVideo = ref<any | null>(null);

let activeXhr: XMLHttpRequest | null = null;
let unloadListenerAttached = false;

function handleBeforeUnload(e: BeforeUnloadEvent) {
  if (isUploading.value) {
    e.preventDefault();
    e.returnValue = 'O vídeo tutorial ainda está sendo enviado. Fechar a aba interromperá a transferência.';
  }
}

function attachUnloadGuard() {
  if (typeof window !== 'undefined' && !unloadListenerAttached) {
    window.addEventListener('beforeunload', handleBeforeUnload);
    unloadListenerAttached = true;
  }
}

function detachUnloadGuard() {
  if (typeof window !== 'undefined' && unloadListenerAttached) {
    window.removeEventListener('beforeunload', handleBeforeUnload);
    unloadListenerAttached = false;
  }
}

function resolveUrl(path: string): string {
  if (/^https?:\/\//i.test(path)) return path;
  const base = API_BASE.replace(/\/$/, '');
  return `${base}${path.startsWith('/') ? path : `/${path}`}`;
}

function sendXhrFormData(
  url: string,
  formData: FormData,
  headers: Record<string, string>,
  onProgress: (pct: number) => void,
): Promise<{ status: number; json: any; rawText: string }> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    activeXhr = xhr;
    xhr.open('POST', url, true);
    xhr.timeout = 10 * 60 * 1000; // 10 min for large screen recordings
    for (const [k, v] of Object.entries(headers)) {
      xhr.setRequestHeader(k, v);
    }
    xhr.upload.onprogress = (ev) => {
      if (ev.lengthComputable && ev.total > 0) {
        onProgress(Math.min(99, Math.round((ev.loaded / ev.total) * 100)));
      }
    };
    xhr.onload = () => {
      activeXhr = null;
      let parsed: any = null;
      try {
        parsed = JSON.parse(xhr.responseText || '{}');
      } catch {
        parsed = null;
      }
      resolve({ status: xhr.status, json: parsed, rawText: xhr.responseText || '' });
    };
    xhr.onerror = () => {
      activeXhr = null;
      reject(new Error('Falha de rede durante o envio do vídeo.'));
    };
    xhr.ontimeout = () => {
      activeXhr = null;
      reject(new Error('Tempo limite excedido ao enviar o vídeo.'));
    };
    xhr.onabort = () => {
      activeXhr = null;
      reject(new Error('Envio do vídeo cancelado.'));
    };
    xhr.send(formData);
  });
}

async function startVideoUpload(params: {
  file: File;
  title: string;
  description: string;
}): Promise<any | null> {
  if (isUploading.value) {
    return null;
  }

  const toast = useToast();
  const capturedToken = typeof window !== 'undefined' ? localStorage.getItem('token') : null;
  const authHeaders: Record<string, string> = capturedToken
    ? { Authorization: `Bearer ${capturedToken}` }
    : {};

  isUploading.value = true;
  progress.value = 1;
  fileName.value = params.file.name || 'tutorial.mp4';
  stageLabel.value = 'Preparando envio do vídeo...';
  error.value = null;
  attachUnloadGuard();

  try {
    let savedVideo: any = null;

    // 1. Prefer direct signed upload to Cloudinary CDN (0 VPS RAM, no proxy body size limit!)
    try {
      const sig = await apiGet<any>(ENDPOINTS.DASHBOARD_CONFIG_SETUP_VIDEO_SIGNATURE);
      if (sig?.direct_upload && sig?.upload_url && sig?.signature && sig?.api_key) {
        stageLabel.value = 'Enviando vídeo em segundo plano...';
        const cloudFd = new FormData();
        cloudFd.append('file', params.file);
        cloudFd.append('api_key', String(sig.api_key));
        cloudFd.append('timestamp', String(sig.timestamp));
        cloudFd.append('folder', String(sig.folder));
        cloudFd.append('signature', String(sig.signature));

        const cloudRes = await sendXhrFormData(sig.upload_url, cloudFd, {}, (pct) => {
          progress.value = pct;
        });
        if (cloudRes.status >= 200 && cloudRes.status < 300 && cloudRes.json?.secure_url) {
          stageLabel.value = 'Finalizando e fixando vídeo...';
          progress.value = 99;
          // Persist URL using captured token directly so it succeeds even if user logged out mid-upload
          const saveResp = await fetch(resolveUrl(ENDPOINTS.DASHBOARD_CONFIG_SETUP_VIDEO), {
            method: 'PUT',
            headers: {
              'Content-Type': 'application/json',
              ...authHeaders,
            },
            body: JSON.stringify({
              title: params.title,
              description: params.description,
              video_url: cloudRes.json.secure_url,
              enabled: true,
            }),
          });
          if (saveResp.ok) {
            const saveJson = await saveResp.json();
            savedVideo = saveJson?.setup_video || null;
          } else {
            // Fallback via standard apiPut (handles token refresh if still logged in)
            const fallbackSave = await apiPut<any>(ENDPOINTS.DASHBOARD_CONFIG_SETUP_VIDEO, {
              title: params.title,
              description: params.description,
              video_url: cloudRes.json.secure_url,
              enabled: true,
            });
            savedVideo = fallbackSave?.setup_video || null;
          }
        }
      }
    } catch {
      // Fall through cleanly to streaming backend upload
    }

    // 2. Fallback: streaming backend upload (1 MB chunks -> instant save + Celery CDN sync)
    if (!savedVideo) {
      stageLabel.value = 'Enviando vídeo para o servidor...';
      progress.value = Math.max(progress.value, 2);
      const backendFd = new FormData();
      backendFd.append('file', params.file);
      backendFd.append('title', params.title);
      backendFd.append('description', params.description);

      const res = await sendXhrFormData(
        resolveUrl(ENDPOINTS.DASHBOARD_CONFIG_SETUP_VIDEO_UPLOAD),
        backendFd,
        authHeaders,
        (pct) => {
          progress.value = pct;
        },
      );
      if (res.status < 200 || res.status >= 300) {
        const msg =
          res.json?.detail ||
          res.json?.error ||
          `Erro HTTP ${res.status} ao enviar vídeo.`;
        throw new Error(msg);
      }
      savedVideo = res.json?.setup_video || null;
    }

    progress.value = 100;
    lastSavedVideo.value = savedVideo;
    if (typeof window !== 'undefined') {
      window.dispatchEvent(
        new CustomEvent('dashboard-updated', {
          detail: { section: 'config', action: 'setup_video_updated', setup_video: savedVideo },
        }),
      );
    }
    toast.success('Vídeo tutorial enviado e fixado no topo das Configurações!');
    return savedVideo;
  } catch (err: any) {
    const msg = err?.message || 'Erro ao enviar vídeo tutorial.';
    error.value = msg;
    toast.error(msg);
    return null;
  } finally {
    isUploading.value = false;
    stageLabel.value = '';
    detachUnloadGuard();
  }
}

function cancelVideoUpload() {
  if (activeXhr) {
    activeXhr.abort();
    activeXhr = null;
  }
}

export function useSetupVideoUpload() {
  return {
    isUploading,
    progress,
    fileName,
    stageLabel,
    error,
    lastSavedVideo,
    startVideoUpload,
    cancelVideoUpload,
  };
}
