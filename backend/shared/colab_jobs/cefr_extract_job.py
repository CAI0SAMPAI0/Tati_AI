"""
Script autocontido executado dentro de uma VM efêmera Google Colab (GPU T4)
para extração avançada de texto e OCR em apostilas CEFR grandes ou escaneadas.

Entradas esperadas em /content/:
- /content/job_config.json {"input_file": "/content/cefr_source.pdf", "chunk_size": 1200, "min_native_chars": 120}
- /content/cefr_source.pdf

Saída gerada:
- /content/cefr_chunks.json {"chunks": [...], "pages": N, "ocr_pages": M, "engine": "..."}
"""

import json
import os
import subprocess
import sys


def _ensure_deps() -> None:
    try:
        import fitz  # noqa: F401
    except ImportError:
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", "pymupdf"], check=True)

    try:
        import rapidocr_onnxruntime  # noqa: F401
    except ImportError:
        subprocess.run(
            [sys.executable, "-m", "pip", "install", "-q", "rapidocr-onnxruntime", "Pillow", "numpy"],
            check=True,
        )


def _split_chunks(text: str, chunk_size: int = 1200, overlap: int = 150) -> list[str]:
    clean = "\n".join(line.rstrip() for line in text.splitlines())
    if not clean.strip():
        return []
    chunks = []
    step = max(200, chunk_size - overlap)
    idx = 0
    total = len(clean)
    while idx < total:
        segment = clean[idx : idx + chunk_size].strip()
        if segment:
            chunks.append(segment)
        if idx + chunk_size >= total:
            break
        idx += step
    return chunks


def main() -> None:
    cfg_path = "/content/job_config.json"
    with open(cfg_path, "r", encoding="utf-8") as f:
        cfg = json.load(f)

    input_file = cfg["input_file"]
    chunk_size = int(cfg.get("chunk_size", 1200))
    min_native_chars = int(cfg.get("min_native_chars", 120))

    _ensure_deps()

    import fitz
    import numpy as np
    from PIL import Image
    from rapidocr_onnxruntime import RapidOCR

    ocr_engine = None
    doc = fitz.open(input_file)
    total_pages = len(doc)
    ocr_pages = 0
    page_texts: list[str] = []

    try:
        for page_idx in range(total_pages):
            page = doc[page_idx]
            # sort=True preserva leitura correta em layouts de 2 colunas / caixas didáticas
            native_text = (page.get_text("text", sort=True) or "").strip()
            if len(native_text) >= min_native_chars:
                page_texts.append(f"## Page {page_idx + 1}\n{native_text}")
                continue

            # Página escaneada ou baseada em imagem -> aplica RapidOCR
            if ocr_engine is None:
                ocr_engine = RapidOCR()
            pix = page.get_pixmap(matrix=fitz.Matrix(2.0, 2.0), alpha=False)
            img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
            ocr_res, _ = ocr_engine(np.array(img))
            extracted_lines = []
            if ocr_res:
                for item in ocr_res:
                    if len(item) >= 2 and item[1]:
                        extracted_lines.append(str(item[1]).strip())
            ocr_text = "\n".join(extracted_lines).strip()
            if ocr_text:
                ocr_pages += 1
                page_texts.append(f"## Page {page_idx + 1} (OCR)\n{ocr_text}")
            elif native_text:
                page_texts.append(f"## Page {page_idx + 1}\n{native_text}")
    finally:
        doc.close()

    full_markdown = "\n\n".join(page_texts)
    chunks = _split_chunks(full_markdown, chunk_size=chunk_size, overlap=150)

    out_path = "/content/cefr_chunks.json"
    payload = {
        "ok": True,
        "engine": "pymupdf+rapidocr",
        "pages": total_pages,
        "ocr_pages": ocr_pages,
        "chunks_count": len(chunks),
        "chunks": chunks,
    }
    with open(out_path, "w", encoding="utf-8") as out_f:
        json.dump(payload, out_f, ensure_ascii=False)

    print(
        json.dumps(
            {
                "ok": True,
                "pages": total_pages,
                "ocr_pages": ocr_pages,
                "chunks_count": len(chunks),
            }
        )
    )


if __name__ == "__main__":
    main()
