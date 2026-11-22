import { apiGet, apiPost } from '@/api/client';

export interface ColabCardImageRequestItem {
  key: string;
  prompt?: string;
  front?: string;
  back?: string;
  topic?: string;
  card_id?: string;
}

export interface ColabCardImageJobResult {
  status: 'processing' | 'ready' | 'error';
  results?: Record<string, string>;
  updated?: number;
  total?: number;
  engine?: string;
  error?: string;
}

/**
 * Dispara geração de 1 ou N fotos didáticas no Google Colab GPU T4 (SDXL-Turbo)
 * e faz polling leve em `/flashcard-assets/ai-image/colab/{job_id}` até concluir.
 */
export async function generateFlashcardImagesViaColab(
  items: ColabCardImageRequestItem[],
  options: { pollIntervalMs?: number; maxWaitMs?: number; moduleId?: string } = {}
): Promise<ColabCardImageJobResult> {
  const pollIntervalMs = options.pollIntervalMs ?? 3000;
  const maxWaitMs = options.maxWaitMs ?? 240000; // até 4 min (cold start VM + batch)

  const startRes = await apiPost<{
    success: boolean;
    job_id: string;
    status: string;
    total: number;
  }>('/flashcard-assets/ai-image/colab', {
    items,
    ...(options.moduleId ? { module_id: options.moduleId } : {}),
  });

  if (!startRes?.job_id) {
    throw new Error('Failed to queue Colab GPU image job.');
  }

  const startedAt = Date.now();
  while (Date.now() - startedAt < maxWaitMs) {
    await new Promise((r) => setTimeout(r, pollIntervalMs));
    const statusRes = await apiGet<ColabCardImageJobResult>(
      `/flashcard-assets/ai-image/colab/${encodeURIComponent(startRes.job_id)}`
    );
    if (statusRes.status === 'ready') {
      return statusRes;
    }
    if (statusRes.status === 'error') {
      throw new Error(statusRes.error || 'Colab GPU failed to generate image(s).');
    }
  }

  throw new Error('Colab GPU image generation timed out. Please try again.');
}
