import base64
import io
import logging
import os
import shutil
import subprocess
import tempfile
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


class DocumentReaderMixin:
    """Leitura e extração integral de arquivos (PDF, DOCX/DOC, PPTX/PPT, texto e imagens)."""

    @classmethod
    def read_uploaded_files(cls, files: List[Dict[str, Any]]) -> str:
        """
        Recebe até 3 arquivos enviados pelo aluno e extrai o conteúdo textual integral de cada um.
        """
        if not files:
            return ""

        extracted_texts = []
        safe_files = files[:3]

        for idx, f in enumerate(safe_files, start=1):
            filename = f.get("filename") or f.get("name") or f"arquivo_{idx}"
            b64_data = f.get("base64") or f.get("file") or f.get("content") or ""

            if "," in b64_data:
                b64_data = b64_data.split(",", 1)[1]

            if not b64_data:
                continue

            try:
                raw_bytes = base64.b64decode(b64_data)
                ext = os.path.splitext(filename)[1].lower()
                text = cls._extract_text_from_bytes(filename, ext, raw_bytes)
                if text and text.strip():
                    extracted_texts.append(
                        f"=== [ARQUIVO {idx}/3: {filename}] ===\n{text.strip()}\n"
                    )
                else:
                    extracted_texts.append(
                        f"=== [ARQUIVO {idx}/3: {filename}] ===\n(Arquivo processado, sem texto legível extraído)\n"
                    )
            except Exception as e:
                logger.error(f"[DocReader] Erro ao processar '{filename}': {e}")
                extracted_texts.append(
                    f"=== [ARQUIVO {idx}/3: {filename}] ===\n(Erro ao extrair conteúdo do arquivo: {str(e)})\n"
                )

        if not extracted_texts:
            return ""

        return (
            "\n\n=== CONTEÚDO INTEGRAL DOS DOCUMENTOS ENVIADOS PELO ALUNO (MÁXIMO 3) ===\n"
            + "\n".join(extracted_texts)
            + "\n=========================================================================\n"
        )

    @classmethod
    def _extract_text_from_bytes(cls, filename: str, ext: str, raw_bytes: bytes) -> str:
        """Extrai texto dependendo da extensão do arquivo."""
        if ext == ".pdf":
            return cls._extract_from_pdf(raw_bytes)
        if ext == ".docx":
            return cls._extract_from_docx(raw_bytes)
        if ext == ".doc":
            return cls._extract_from_doc_legacy(filename, raw_bytes)
        if ext == ".pptx":
            return cls._extract_from_pptx(raw_bytes)
        if ext == ".ppt":
            return cls._extract_from_ppt_legacy(filename, raw_bytes)
        if ext in [
            ".txt",
            ".md",
            ".csv",
            ".json",
            ".xml",
            ".html",
            ".py",
            ".js",
            ".ts",
            ".srt",
        ]:
            return cls._extract_from_text(raw_bytes)
        if ext in [".png", ".jpg", ".jpeg", ".webp", ".bmp"]:
            return cls._extract_from_image(ext, raw_bytes)
        return cls._extract_from_text(raw_bytes)

    @staticmethod
    def _extract_from_pdf(raw_bytes: bytes) -> str:
        pages_text = []
        try:
            import pypdf

            reader = pypdf.PdfReader(io.BytesIO(raw_bytes))
            for i, page in enumerate(reader.pages):
                txt = page.extract_text() or ""
                if txt.strip():
                    pages_text.append(f"[Página {i+1}]\n{txt.strip()}")
        except Exception as e:
            logger.warning(f"[DocReader] pypdf falhou: {e}")

        if not pages_text or len("\n".join(pages_text)) < 50:
            try:
                import fitz

                doc = fitz.open(stream=raw_bytes, filetype="pdf")
                pages_text = []
                for i in range(len(doc)):
                    txt = doc[i].get_text() or ""
                    if txt.strip():
                        pages_text.append(f"[Página {i+1}]\n{txt.strip()}")
            except Exception as e:
                logger.warning(f"[DocReader] PyMuPDF falhou: {e}")

        return "\n\n".join(pages_text)

    @staticmethod
    def _extract_from_docx(raw_bytes: bytes) -> str:
        try:
            import docx

            doc = docx.Document(io.BytesIO(raw_bytes))
            paragraphs = [p.text for p in doc.paragraphs if p.text.strip()]
            for table in doc.tables:
                for row in table.rows:
                    row_text = " | ".join(
                        cell.text.strip() for cell in row.cells if cell.text.strip()
                    )
                    if row_text:
                        paragraphs.append(row_text)
            return "\n".join(paragraphs)
        except Exception as e:
            logger.error(f"[DocReader] Erro em docx: {e}")
            return ""

    @classmethod
    def _extract_from_doc_legacy(cls, filename: str, raw_bytes: bytes) -> str:
        soffice = cls._get_soffice_cmd()
        if soffice:
            with tempfile.TemporaryDirectory() as tmpdir:
                in_path = os.path.join(tmpdir, filename)
                with open(in_path, "wb") as f:
                    f.write(raw_bytes)
                cmd = [
                    soffice,
                    "--headless",
                    "--convert-to",
                    "docx",
                    in_path,
                    "--outdir",
                    tmpdir,
                ]
                subprocess.run(cmd, capture_output=True, timeout=30)
                out_name = os.path.splitext(filename)[0] + ".docx"
                out_path = os.path.join(tmpdir, out_name)
                if os.path.exists(out_path):
                    with open(out_path, "rb") as f:
                        return cls._extract_from_docx(f.read())

        return cls._extract_printable_strings(raw_bytes)

    @staticmethod
    def _extract_from_pptx(raw_bytes: bytes) -> str:
        try:
            import pptx

            prs = pptx.Presentation(io.BytesIO(raw_bytes))
            slides_text = []
            for i, slide in enumerate(prs.slides, start=1):
                slide_lines = []
                for shape in slide.shapes:
                    if shape.has_text_frame:
                        for paragraph in shape.text_frame.paragraphs:
                            line = "".join(run.text for run in paragraph.runs).strip()
                            if line:
                                slide_lines.append(line)
                if slide_lines:
                    slides_text.append(f"[Slide {i}]\n" + "\n".join(slide_lines))
            return "\n\n".join(slides_text)
        except Exception as e:
            logger.error(f"[DocReader] Erro em pptx: {e}")
            return ""

    @classmethod
    def _extract_from_ppt_legacy(cls, filename: str, raw_bytes: bytes) -> str:
        soffice = cls._get_soffice_cmd()
        if soffice:
            with tempfile.TemporaryDirectory() as tmpdir:
                in_path = os.path.join(tmpdir, filename)
                with open(in_path, "wb") as f:
                    f.write(raw_bytes)
                cmd = [
                    soffice,
                    "--headless",
                    "--convert-to",
                    "pptx",
                    in_path,
                    "--outdir",
                    tmpdir,
                ]
                subprocess.run(cmd, capture_output=True, timeout=30)
                out_name = os.path.splitext(filename)[0] + ".pptx"
                out_path = os.path.join(tmpdir, out_name)
                if os.path.exists(out_path):
                    with open(out_path, "rb") as f:
                        return cls._extract_from_pptx(f.read())

        return cls._extract_printable_strings(raw_bytes)

    @staticmethod
    def _extract_from_text(raw_bytes: bytes) -> str:
        for enc in ["utf-8", "latin-1", "cp1252"]:
            try:
                return raw_bytes.decode(enc)
            except UnicodeDecodeError:
                pass
        return raw_bytes.decode("utf-8", errors="replace")

    @staticmethod
    def _extract_from_image(ext: str, raw_bytes: bytes) -> str:
        gemini_key = os.getenv("GEMINI_API_KEY") or os.getenv("GEMINI_API_KEY_1")
        if not gemini_key:
            return "(Imagem recebida para análise visual)"

        try:
            import google.generativeai as genai

            genai.configure(api_key=gemini_key)
            model = genai.GenerativeModel("gemini-1.5-flash")
            mime_map = {
                ".png": "image/png",
                ".jpg": "image/jpeg",
                ".jpeg": "image/jpeg",
                ".webp": "image/webp",
                ".bmp": "image/bmp",
            }
            mime = mime_map.get(ext, "image/jpeg")
            response = model.generate_content(
                [
                    {"mime_type": mime, "data": raw_bytes},
                    "Transcreva e descreva com detalhes pedagógicos todo o texto e informações contidas nesta imagem para Teacher Tatiana Duarte e seu aluno.",
                ]
            )
            return response.text or ""
        except Exception as e:
            logger.warning(f"[DocReader] Gemini Vision falhou: {e}")
            return "(Imagem recebida pelo aluno)"

    @staticmethod
    def _extract_printable_strings(raw_bytes: bytes) -> str:
        try:
            text = "".join(
                chr(b) if (32 <= b <= 126 or b in [10, 13]) else " " for b in raw_bytes
            )
            words = [w for w in text.split() if len(w) > 3]
            return " ".join(words[:2000])
        except Exception:
            return ""

    @staticmethod
    def _get_soffice_cmd() -> Optional[str]:
        soffice_path = (
            "libreoffice"
            if shutil.which("libreoffice")
            else ("soffice" if shutil.which("soffice") else None)
        )
        if not soffice_path:
            for p in [
                "/usr/bin/libreoffice",
                "/usr/bin/soffice",
                r"C:\Program Files\LibreOffice\program\soffice.exe",
                r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
            ]:
                if os.path.exists(p):
                    return p
        return soffice_path
