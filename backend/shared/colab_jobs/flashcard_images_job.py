"""
Job executado remotamente em VM GPU T4 do Google Colab via `google-colab-cli`.

Gera imagens didáticas padronizadas (sem texto) em lote para flashcards usando
`stabilityai/sdxl-turbo` (4 steps, ~1.5s/imagem na T4, pesos abertos sem token gated)
e compacta tudo em `/content/flashcard_images.tar.gz` no formato WebP leve.

Entradas esperadas em `/content/`:
  - `/content/flashcard_prompts.json`:
      {
        "model": "stabilityai/sdxl-turbo",
        "steps": 4,
        "width": 512,
        "height": 512,
        "quality": 82,
        "items": [{"id": "card-uuid", "prompt": "..."}]
      }

Saída gerada em `/content/`:
  - `/content/flashcard_images.tar.gz`:
      - `<card_id>.webp`
      - `manifest.json`
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tarfile
import time


def _ensure_deps() -> None:
    missing = []
    for pkg in ("diffusers", "transformers", "accelerate", "PIL"):
        try:
            __import__(pkg)
        except ImportError:
            missing.append("Pillow" if pkg == "PIL" else pkg)
    if missing:
        print(f"[colab-img] Instalando dependências: {', '.join(missing)}...", flush=True)
        subprocess.run(
            [sys.executable, "-m", "pip", "install", "-q", *missing],
            check=True,
        )


def main() -> None:
    t0 = time.monotonic()
    input_path = "/content/flashcard_prompts.json"
    out_dir = "/content/generated_images"
    archive_path = "/content/flashcard_images.tar.gz"

    if not os.path.exists(input_path):
        raise FileNotFoundError(f"Arquivo de prompts ausente: {input_path}")

    with open(input_path, "r", encoding="utf-8") as f:
        payload = json.load(f)

    model_id = str(payload.get("model") or "stabilityai/sdxl-turbo")
    steps = max(1, min(8, int(payload.get("steps") or 4)))
    width = int(payload.get("width") or 512)
    height = int(payload.get("height") or 512)
    quality = int(payload.get("quality") or 82)
    items = payload.get("items") or []

    os.makedirs(out_dir, exist_ok=True)
    if not items:
        manifest = {"model": model_id, "generated": [], "failed": [], "device": "none"}
        with open(os.path.join(out_dir, "manifest.json"), "w", encoding="utf-8") as mf:
            json.dump(manifest, mf)
        with tarfile.open(archive_path, "w:gz") as tar:
            tar.add(os.path.join(out_dir, "manifest.json"), arcname="manifest.json")
        return

    _ensure_deps()
    import torch
    from diffusers import AutoPipelineForText2Image

    device = "cuda" if torch.cuda.is_available() else "cpu"
    print(f"[colab-img] Carregando '{model_id}' em {device} para {len(items)} card(s)...", flush=True)

    if device == "cuda":
        pipe = AutoPipelineForText2Image.from_pretrained(
            model_id,
            torch_dtype=torch.float16,
            variant="fp16",
        )
        pipe.to("cuda")
        try:
            pipe.enable_attention_slicing()
        except Exception:
            pass
    else:
        pipe = AutoPipelineForText2Image.from_pretrained(model_id)
        pipe.to("cpu")

    generated = []
    failed = []
    is_turbo = "turbo" in model_id.lower()

    for idx, item in enumerate(items, start=1):
        card_id = str(item["id"]).strip()
        prompt = str(item.get("prompt") or "").strip()
        if not card_id or not prompt:
            continue
        try:
            kwargs = {
                "prompt": prompt,
                "num_inference_steps": steps,
                "guidance_scale": 0.0 if is_turbo else 6.5,
                "width": width,
                "height": height,
            }
            image = pipe(**kwargs).images[0]
            filename = f"{card_id}.webp"
            out_path = os.path.join(out_dir, filename)
            image.save(out_path, format="WEBP", quality=quality, method=4)
            generated.append({"id": card_id, "file": filename})
            if idx % 5 == 0 or idx == len(items):
                print(f"[colab-img] Progresso: {idx}/{len(items)} imagens geradas.", flush=True)
        except Exception as exc:
            print(f"[colab-img] Falha no card {card_id}: {exc}", flush=True)
            failed.append({"id": card_id, "error": str(exc)[:200]})

    manifest = {
        "model": model_id,
        "device": device,
        "steps": steps,
        "duration_sec": round(time.monotonic() - t0, 2),
        "generated": generated,
        "failed": failed,
    }
    manifest_path = os.path.join(out_dir, "manifest.json")
    with open(manifest_path, "w", encoding="utf-8") as mf:
        json.dump(manifest, mf, ensure_ascii=False)

    with tarfile.open(archive_path, "w:gz") as tar:
        tar.add(manifest_path, arcname="manifest.json")
        for g in generated:
            tar.add(os.path.join(out_dir, g["file"]), arcname=g["file"])

    print(
        f"[colab-img] Concluído: {len(generated)}/{len(items)} imagens empacotadas em {manifest['duration_sec']}s ({device}).",
        flush=True,
    )


if __name__ == "__main__":
    main()
