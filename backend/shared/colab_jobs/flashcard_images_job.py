"""
Job executado remotamente em VM GPU T4 do Google Colab via `google-colab-cli`.

Gera imagens didáticas padronizadas, coerentes e estritamente SEM TEXTO em lote para flashcards
usando `stabilityai/stable-diffusion-xl-base-1.0` com `DPMSolverMultistepScheduler` (Karras sigmas,
18 steps, guidance_scale=7.5 e negative_prompt rigoroso contra letras/números/scoreboards),
ou outro modelo configurado em `model`, e compacta tudo em `/content/flashcard_images.tar.gz`
no formato WebP leve e nítido.

Entradas esperadas em `/content/`:
  - `/content/flashcard_prompts.json`:
      {
        "model": "stabilityai/stable-diffusion-xl-base-1.0",
        "steps": 18,
        "guidance_scale": 7.5,
        "width": 768,
        "height": 768,
        "output_size": 640,
        "quality": 85,
        "negative_prompt": "...",
        "items": [{"id": "card-uuid", "prompt": "...", "negative_prompt": "..."}]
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


DEFAULT_MODEL_ID = "stabilityai/stable-diffusion-xl-base-1.0"
DEFAULT_NEGATIVE_PROMPT = (
    "text, words, letters, numbers, digits, alphabet, typography, font, handwriting, "
    "chalkboard, blackboard, whiteboard, classroom board, speech bubble, comic caption, "
    "scoreboard, table, list, chart text, infographic, diagram, labels, captions, signage, subtitle, watermark, "
    "signature, logo, gibberish, alien symbols, blurry, out of focus, low quality, ugly, "
    "deformed, distorted, mutated, extra fingers, extra limbs, messy, cluttered, collage, "
    "split screen, frame, border, dark horror, grotesque, surreal, nonsensical, abstract art"
)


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

    model_id = str(payload.get("model") or DEFAULT_MODEL_ID)
    is_turbo = "turbo" in model_id.lower()
    default_steps = 4 if is_turbo else 22
    steps = max(1, min(35, int(payload.get("steps") or default_steps)))
    default_guidance = 0.0 if is_turbo else 7.5
    guidance_scale = float(
        payload.get("guidance_scale")
        if payload.get("guidance_scale") is not None
        else default_guidance
    )
    width = int(payload.get("width") or (512 if is_turbo else 768))
    height = int(payload.get("height") or (512 if is_turbo else 768))
    output_size = int(payload.get("output_size") or 640)
    quality = int(payload.get("quality") or 85)
    global_neg = str(payload.get("negative_prompt") or DEFAULT_NEGATIVE_PROMPT).strip()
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
    from PIL import Image
    from diffusers import AutoPipelineForText2Image, DPMSolverMultistepScheduler

    device = "cuda" if torch.cuda.is_available() else "cpu"
    print(
        f"[colab-img] Carregando '{model_id}' em {device} "
        f"(steps={steps}, cfg={guidance_scale}, {width}x{height}) para {len(items)} card(s)...",
        flush=True,
    )

    if device == "cuda":
        pipe = AutoPipelineForText2Image.from_pretrained(
            model_id,
            torch_dtype=torch.float16,
            variant="fp16",
            use_safetensors=True,
        )
        if not is_turbo:
            try:
                pipe.scheduler = DPMSolverMultistepScheduler.from_config(
                    pipe.scheduler.config,
                    use_karras_sigmas=True,
                    algorithm_type="dpmsolver++",
                )
            except Exception:
                pass
        pipe.to("cuda")
        for opt_method in ("enable_attention_slicing", "enable_vae_slicing"):
            fn = getattr(pipe, opt_method, None)
            if callable(fn):
                try:
                    fn()
                except Exception:
                    pass
    else:
        pipe = AutoPipelineForText2Image.from_pretrained(model_id)
        pipe.to("cpu")

    generated = []
    failed = []

    for idx, item in enumerate(items, start=1):
        card_id = str(item["id"]).strip()
        prompt = str(item.get("prompt") or "").strip()
        neg_prompt = str(item.get("negative_prompt") or global_neg).strip()
        if not card_id or not prompt:
            continue
        try:
            kwargs = {
                "prompt": prompt,
                "num_inference_steps": steps,
                "guidance_scale": guidance_scale,
                "width": width,
                "height": height,
            }
            if guidance_scale > 0.0 and neg_prompt:
                kwargs["negative_prompt"] = neg_prompt

            image = pipe(**kwargs).images[0]
            if output_size and (image.width > output_size or image.height > output_size):
                image = image.resize((output_size, output_size), Image.LANCZOS)
            filename = f"{card_id}.webp"
            out_path = os.path.join(out_dir, filename)
            image.save(out_path, format="WEBP", quality=quality, method=4)
            generated.append({"id": card_id, "file": filename})
            if idx % 3 == 0 or idx == len(items):
                print(f"[colab-img] Progresso: {idx}/{len(items)} imagens geradas.", flush=True)
        except Exception as exc:
            print(f"[colab-img] Falha no card {card_id}: {exc}", flush=True)
            failed.append({"id": card_id, "error": str(exc)[:200]})

    manifest = {
        "model": model_id,
        "device": device,
        "steps": steps,
        "guidance_scale": guidance_scale,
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
