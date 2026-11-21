"""
Script autocontido executado dentro de uma VM efêmera Google Colab (CPU High-RAM)
para converter apostilas grandes do Hub (PDF / DOCX / PPTX) em páginas WEBP + links.json.

Entradas esperadas em /content/:
- /content/job_config.json  {"input_file": "/content/source.pdf", "dpi": 130, "quality": 75}
- /content/source.<ext>

Saída gerada:
- /content/hub_output.tar.gz contendo:
    - links.json
    - page_1.webp, page_2.webp, ...
"""

import json
import os
import subprocess
import sys
import tarfile
from concurrent.futures import ProcessPoolExecutor


def _ensure_deps(need_libreoffice: bool) -> None:
    try:
        import fitz  # noqa: F401
        from PIL import Image  # noqa: F401
    except ImportError:
        subprocess.run(
            [sys.executable, "-m", "pip", "install", "-q", "pymupdf", "Pillow"],
            check=True,
        )

    if need_libreoffice:
        chk = subprocess.run(["which", "libreoffice"], capture_output=True)
        if chk.returncode != 0:
            subprocess.run(["apt-get", "update", "-qq"], check=True)
            subprocess.run(
                [
                    "apt-get",
                    "install",
                    "-y",
                    "-qq",
                    "--no-install-recommends",
                    "libreoffice-writer",
                    "libreoffice-impress",
                    "libreoffice-calc",
                ],
                check=True,
            )


def _convert_to_pdf(input_path: str, out_dir: str) -> str:
    proc = subprocess.run(
        [
            "libreoffice",
            "--headless",
            "--norestore",
            "--convert-to",
            "pdf",
            "--outdir",
            out_dir,
            input_path,
        ],
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"LibreOffice falhou: {proc.stderr or proc.stdout}")
    stem = os.path.splitext(os.path.basename(input_path))[0]
    pdf_path = os.path.join(out_dir, f"{stem}.pdf")
    if not os.path.exists(pdf_path):
        for f in os.listdir(out_dir):
            if f.lower().endswith(".pdf"):
                return os.path.join(out_dir, f)
        raise RuntimeError("LibreOffice não gerou arquivo PDF.")
    return pdf_path


def _extract_links(pdf_path: str) -> list:
    import fitz

    links = []
    seen = set()
    doc = fitz.open(pdf_path)
    try:
        for page_num in range(len(doc)):
            page = doc[page_num]
            for link in page.get_links():
                uri = link.get("uri")
                if not uri or not str(uri).startswith(("http://", "https://")):
                    continue
                uri_clean = str(uri).strip()
                if uri_clean in seen:
                    continue
                seen.add(uri_clean)
                rect = link.get("from")
                label = ""
                if rect:
                    try:
                        label = page.get_textbox(rect).strip()
                    except Exception:
                        label = ""
                if not label:
                    label = uri_clean
                links.append(
                    {
                        "url": uri_clean,
                        "label": label[:120],
                        "page": page_num + 1,
                    }
                )
    finally:
        doc.close()
    return links


def _render_page_worker(args: tuple) -> str:
    pdf_path, page_index, out_dir, dpi, quality = args
    import fitz
    from PIL import Image

    doc = fitz.open(pdf_path)
    try:
        page = doc[page_index]
        zoom = dpi / 72.0
        pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
        img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
        img_name = f"page_{page_index + 1}.webp"
        out_path = os.path.join(out_dir, img_name)
        img.save(out_path, "WEBP", quality=quality, method=4)
        return img_name
    finally:
        doc.close()


def main() -> None:
    cfg_path = "/content/job_config.json"
    with open(cfg_path, "r", encoding="utf-8") as f:
        cfg = json.load(f)

    input_file = cfg["input_file"]
    dpi = int(cfg.get("dpi", 130))
    quality = int(cfg.get("quality", 75))
    ext = os.path.splitext(input_file)[1].lower()
    need_lo = ext != ".pdf"

    _ensure_deps(need_libreoffice=need_lo)

    work_dir = "/content/hub_work"
    pages_dir = os.path.join(work_dir, "pages")
    os.makedirs(pages_dir, exist_ok=True)

    actual_pdf = input_file if ext == ".pdf" else _convert_to_pdf(input_file, work_dir)
    extracted_links = _extract_links(actual_pdf)

    import fitz

    doc = fitz.open(actual_pdf)
    total_pages = len(doc)
    doc.close()

    if total_pages == 0:
        raise RuntimeError("PDF não contém páginas.")

    max_workers = max(1, min(os.cpu_count() or 2, total_pages, 12))
    tasks = [(actual_pdf, i, pages_dir, dpi, quality) for i in range(total_pages)]
    with ProcessPoolExecutor(max_workers=max_workers) as pool:
        rendered_files = list(pool.map(_render_page_worker, tasks))

    links_path = os.path.join(work_dir, "links.json")
    with open(links_path, "w", encoding="utf-8") as lf:
        json.dump(
            {"links": extracted_links, "total_pages": len(rendered_files)},
            lf,
            ensure_ascii=False,
        )

    bundle_path = "/content/hub_output.tar.gz"
    with tarfile.open(bundle_path, "w:gz") as tar:
        tar.add(links_path, arcname="links.json")
        for img_name in rendered_files:
            tar.add(os.path.join(pages_dir, img_name), arcname=img_name)

    print(
        json.dumps(
            {
                "ok": True,
                "pages": len(rendered_files),
                "links": len(extracted_links),
                "workers": max_workers,
            }
        )
    )


if __name__ == "__main__":
    main()
