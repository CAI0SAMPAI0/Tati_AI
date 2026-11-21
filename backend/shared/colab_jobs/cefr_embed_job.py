"""
Job executado remotamente em VM GPU T4 do Google Colab via `google-colab-cli`.

Calcula embeddings semânticos reais (384 dimensões, compatíveis com `cefr_documents.embedding vector(384)`)
usando `BAAI/bge-small-en-v1.5` com `sentence-transformers` em GPU CUDA (fp16) e normalização L2.

Entradas esperadas em `/content/`:
  - `/content/embed_input.json`:
      {
        "model": "BAAI/bge-small-en-v1.5",
        "batch_size": 64,
        "items": [{"id": "uuid-or-key", "text": "..."}]
      }

Saída gerada em `/content/`:
  - `/content/embed_output.json`:
      {
        "model": "BAAI/bge-small-en-v1.5",
        "dimension": 384,
        "device": "cuda",
        "count": N,
        "vectors": {"uuid-or-key": [float, ...]}
      }
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time


def _ensure_deps() -> None:
    try:
        import sentence_transformers  # noqa: F401
    except ImportError:
        print("[colab-embed] Instalando sentence-transformers...", flush=True)
        subprocess.run(
            [sys.executable, "-m", "pip", "install", "-q", "sentence-transformers"],
            check=True,
        )


def main() -> None:
    t0 = time.monotonic()
    input_path = "/content/embed_input.json"
    output_path = "/content/embed_output.json"

    if not os.path.exists(input_path):
        raise FileNotFoundError(f"Arquivo de entrada ausente: {input_path}")

    with open(input_path, "r", encoding="utf-8") as f:
        payload = json.load(f)

    model_name = str(payload.get("model") or "BAAI/bge-small-en-v1.5")
    batch_size = int(payload.get("batch_size") or 64)
    items = payload.get("items") or []

    if not items:
        with open(output_path, "w", encoding="utf-8") as f:
            json.dump(
                {
                    "model": model_name,
                    "dimension": 384,
                    "device": "none",
                    "count": 0,
                    "vectors": {},
                },
                f,
            )
        return

    _ensure_deps()
    import torch
    from sentence_transformers import SentenceTransformer

    device = "cuda" if torch.cuda.is_available() else "cpu"
    print(f"[colab-embed] Carregando '{model_name}' em {device} ({len(items)} itens)...", flush=True)

    model_kwargs = {"torch_dtype": torch.float16} if device == "cuda" else {}
    model = SentenceTransformer(model_name, device=device, model_kwargs=model_kwargs)

    ids = [str(it["id"]) for it in items]
    texts = [str(it.get("text") or "").strip()[:2000] for it in items]

    embeddings = model.encode(
        texts,
        batch_size=batch_size,
        normalize_embeddings=True,
        show_progress_bar=False,
        convert_to_numpy=True,
    )

    dim = int(embeddings.shape[1]) if len(embeddings.shape) == 2 else 384
    vectors = {
        item_id: [round(float(x), 6) for x in vec.tolist()]
        for item_id, vec in zip(ids, embeddings)
    }

    result = {
        "model": model_name,
        "dimension": dim,
        "device": device,
        "count": len(vectors),
        "duration_sec": round(time.monotonic() - t0, 2),
        "vectors": vectors,
    }
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(result, f)

    print(
        f"[colab-embed] Concluído: {len(vectors)} vetores ({dim}d) em {result['duration_sec']}s ({device}).",
        flush=True,
    )


if __name__ == "__main__":
    main()
