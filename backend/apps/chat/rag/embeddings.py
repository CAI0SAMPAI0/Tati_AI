import math
import os
import time
import logging
from typing import List, Optional
from django.conf import settings
from shared.ai_cache import AICache

logger = logging.getLogger(__name__)


class EmbeddingService:
    """
    Serviço de geração e cache consistente de Embeddings (384d) para o RAG e `pgvector`.
    - Padrão: `BAAI/bge-small-en-v1.5` (384 dimensões — compatível 1:1 com `cefr_documents.embedding vector(384)`).
    - Conecta-se diretamente ao AICache para nunca recalcular o mesmo vetor.
    - Suporta HuggingFace Inference Router (`router.huggingface.co`) e fallback algorítmico 384d determinístico.
    """

    DEFAULT_MODEL = "BAAI/bge-small-en-v1.5"
    TARGET_DIMENSION = 384
    _hf_cooldown_until: float = 0.0

    def __init__(self, model_name: Optional[str] = None):
        try:
            default_model = (
                getattr(settings, "EMBEDDING_MODEL", self.DEFAULT_MODEL)
                if settings.configured
                else self.DEFAULT_MODEL
            )
        except Exception:
            default_model = os.getenv("EMBEDDING_MODEL", self.DEFAULT_MODEL)

        # Mantém compatibilidade com a coluna `vector(384)` do PostgreSQL pgvector
        if default_model == "BAAI/bge-large-en-v1.5":
            default_model = self.DEFAULT_MODEL

        self.model_name = model_name or default_model

    @staticmethod
    def _l2_normalize(vec: List[float]) -> List[float]:
        norm = math.sqrt(sum(x * x for x in vec))
        if norm > 0:
            return [x / norm for x in vec]
        return vec

    @staticmethod
    def format_pgvector(vec: List[float]) -> str:
        """Formata lista de floats no literal SQL aceito pelo PostgreSQL pgvector."""
        return "[" + ",".join(f"{float(x):.6f}" for x in vec) + "]"

    def get_embedding(self, text: str) -> List[float]:
        """Gera vetor 384d normalizado para um texto com consulta prévia ao cache."""
        clean_text = text.strip()
        if not clean_text:
            return [0.0] * self.TARGET_DIMENSION

        # 1. Checa Cache
        cached = AICache.get_embedding(clean_text, self.model_name)
        if cached and len(cached) == self.TARGET_DIMENSION:
            return cached

        vector = None

        # 2. Tentativa via HuggingFace Inference Router (com circuit-breaker em caso de falha/timeout)
        hf_token = os.getenv("HF_TOKEN") or os.getenv("HUGGING_FACE_KEY")
        if (
            hf_token
            and not vector
            and time.monotonic() >= EmbeddingService._hf_cooldown_until
        ):
            try:
                import httpx

                url = f"https://router.huggingface.co/hf-inference/models/{self.model_name}/pipeline/feature-extraction"
                headers = {"Authorization": f"Bearer {hf_token}"}
                with httpx.Client(timeout=4.0) as client:
                    resp = client.post(
                        url, headers=headers, json={"inputs": clean_text[:1000]}
                    )
                    if resp.status_code == 200:
                        data = resp.json()
                        if isinstance(data, list) and len(data) > 0:
                            raw_v = data[0] if isinstance(data[0], list) else data
                            if (
                                isinstance(raw_v, list)
                                and raw_v
                                and isinstance(raw_v[0], list)
                            ):
                                # Mean pooling caso o modelo devolva vetores por token
                                token_count = len(raw_v)
                                dim = len(raw_v[0])
                                raw_v = [
                                    sum(float(tok[i]) for tok in raw_v) / token_count
                                    for i in range(dim)
                                ]
                            candidate = [float(x) for x in raw_v]
                            if len(candidate) == self.TARGET_DIMENSION:
                                vector = self._l2_normalize(candidate)
                    else:
                        EmbeddingService._hf_cooldown_until = time.monotonic() + 300.0
                        logger.debug(
                            f"[Embeddings] HF Router retornou HTTP {resp.status_code}; ativando fallback rápido por 5min."
                        )
            except Exception as e:
                EmbeddingService._hf_cooldown_until = time.monotonic() + 300.0
                logger.debug(
                    f"[Embeddings] HF Router falhou ({e}); ativando fallback rápido por 5min."
                )

        # 3. Fallback algorítmico determinístico normalizado (Dense Hash Vector 384d)
        if not vector:
            vector = self._generate_dense_hash_embedding(
                clean_text, dimension=self.TARGET_DIMENSION
            )

        # Salva no cache
        if vector:
            AICache.set_embedding(clean_text, vector, self.model_name)

        return vector

    def get_embeddings_batch(self, texts: List[str]) -> List[List[float]]:
        """Gera vetores para um lote de textos."""
        return [self.get_embedding(t) for t in texts]

    @staticmethod
    def _generate_dense_hash_embedding(text: str, dimension: int = 384) -> List[float]:
        """
        Gera um vetor denso determinístico normalizado baseado em hash de termos e n-gramas.
        Garante representação consistente e captura afinidade morfológica e lexical.
        """
        import hashlib
        import re

        vector = [0.0] * dimension
        tokens = re.findall(r"[a-zA-ZÀ-ÿ0-9]+", text.lower())
        if not tokens:
            return vector

        for i, word in enumerate(tokens):
            h = int(hashlib.md5(word.encode("utf-8")).hexdigest(), 16)
            idx = h % dimension
            sign = 1.0 if (h >> 4) % 2 == 0 else -1.0
            weight = 1.0 / (1.0 + (i * 0.02))
            vector[idx] += sign * weight

            # Sub-word 3-grams para robustez morfológica
            if len(word) >= 3:
                for j in range(len(word) - 2):
                    gram = word[j : j + 3]
                    hg = int(hashlib.md5(gram.encode("utf-8")).hexdigest(), 16)
                    vector[hg % dimension] += 0.35

        # Normalização L2 para produto interno ser idêntico à similaridade de cosseno
        norm = math.sqrt(sum(x * x for x in vector))
        if norm > 0:
            vector = [x / norm for x in vector]

        return vector

    @staticmethod
    def cosine_similarity(v1: List[float], v2: List[float]) -> float:
        """Calcula similaridade de cosseno entre dois vetores."""
        if not v1 or not v2 or len(v1) != len(v2):
            return 0.0

        dot = sum(a * b for a, b in zip(v1, v2))
        norm1 = math.sqrt(sum(a * a for a in v1))
        norm2 = math.sqrt(sum(b * b for b in v2))

        if norm1 <= 0 or norm2 <= 0:
            return 0.0

        return max(0.0, min(1.0, dot / (norm1 * norm2)))
