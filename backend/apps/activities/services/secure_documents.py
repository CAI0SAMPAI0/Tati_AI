import logging
import io
import os
import shutil
import subprocess
import threading
import time
import zipfile
from typing import Any

from django.conf import settings
from supabase import create_client


def get_client():
    url = getattr(settings, "SUPABASE_URL", os.getenv("SUPABASE_URL", ""))
    key = getattr(
        settings,
        "SUPABASE_SERVICE_ROLE_KEY",
        os.getenv("SUPABASE_SERVICE_ROLE_KEY", os.getenv("SUPABASE_KEY", "")),
    )
    return create_client(url, key)


import pathlib
import tempfile
import hashlib
from collections import OrderedDict
from functools import lru_cache
import httpx
from pdf2image import convert_from_path
from PIL import Image, ImageDraw, ImageFont
from shared.cache import BoundedBytesCache

PREVIEW_BUCKET = "hub-previews"
SECURE_BUCKET = "hub-secure-pages"
# Limite estrito de 10 MB / 30 páginas em RAM por worker (páginas continuam persistidas em disco)
_RAW_IMAGE_CACHE = BoundedBytesCache(max_items=30, max_bytes=10 * 1024 * 1024)

# Cache em memória das máscaras 1-canal ('L') de marca d'água por (email, width, height)
# Evita recriar RGBA + loop de texto + rotate(BICUBIC) em toda requisição (derruba ~4s -> ~30ms)
_WM_MASK_CACHE: "OrderedDict[tuple[str, int, int], Image.Image]" = OrderedDict()
_WM_MASK_LOCK = threading.Lock()
_WM_MASK_MAX_ITEMS = 24

# Cache bounded em disco (/tmp) das páginas WebP já com marca d'água por (content_id, page, email)
_WM_DISK_CACHE_DIR = os.path.join(tempfile.gettempdir(), "tati_hub_wm_cache")
_WM_DISK_CACHE_TTL_SEC = 3600
_WM_DISK_CACHE_MAX_BYTES = 64 * 1024 * 1024
_WM_DISK_LOCK = threading.Lock()
_WM_DISK_WRITE_COUNT = 0


def safe_download_supabase_storage(
    bucket: str,
    path: str,
    is_private: bool = True,
    timeout: float = 15.0,
) -> bytes | None:
    """
    Baixa objeto do Supabase Storage de maneira segura, resiliente e tipada.
    Distingue buckets privados (autenticados via service_role_key) de públicos.
    Trata status 402 (Payment Required/Quota Exceeded) e 404 sem lançar exceções não tratadas.
    """
    clean_path = path.lstrip("/")
    base_url = (
        getattr(settings, "SUPABASE_URL", os.getenv("SUPABASE_URL", "")) or ""
    ).rstrip("/")
    if not base_url:
        logging.warning("[Supabase Storage] SUPABASE_URL não configurada.")
        return None

    key = getattr(
        settings,
        "SUPABASE_SERVICE_ROLE_KEY",
        os.getenv("SUPABASE_SERVICE_ROLE_KEY", os.getenv("SUPABASE_KEY", "")),
    )

    if is_private:
        # Buckets privados devem obrigatoriamente usar endpoint autenticado com token do backend
        url = f"{base_url}/storage/v1/object/{bucket}/{clean_path}"
        headers = {
            "apikey": key,
            "Authorization": f"Bearer {key}",
        }
    else:
        url = f"{base_url}/storage/v1/object/public/{bucket}/{clean_path}"
        headers = {"apikey": key} if key else {}

    try:
        with httpx.Client(timeout=timeout) as client:
            resp = client.get(url, headers=headers)
            if resp.status_code == 200:
                return resp.content
            elif resp.status_code == 402:
                logging.warning(
                    f"[Supabase Storage] Status 402 Payment Required para '{bucket}/{clean_path}'. "
                    "Cota de armazenamento ou tráfego do Supabase atingida. Usando cache local/regeneração."
                )
                return None
            elif resp.status_code == 404:
                logging.info(
                    f"[Supabase Storage] Objeto '{clean_path}' não encontrado no bucket '{bucket}' (404)."
                )
                return None
            elif resp.status_code in (401, 403):
                logging.warning(
                    f"[Supabase Storage] Status {resp.status_code} Não autorizado para '{bucket}/{clean_path}'. "
                    "Verifique SUPABASE_SERVICE_ROLE_KEY."
                )
                return None
            else:
                logging.warning(
                    f"[Supabase Storage] Erro HTTP {resp.status_code} ao baixar '{bucket}/{clean_path}': {resp.text[:150]}"
                )
                return None
    except Exception as exc:
        logging.warning(
            f"[Supabase Storage] Exceção de rede ao baixar '{bucket}/{clean_path}': {exc}"
        )
        return None


# Serializa as execuções do LibreOffice no processo: instâncias simultâneas (várias páginas
# requisitadas ao mesmo tempo) disputavam o mesmo arquivo e derrubavam o soffice com
# "WrappedTargetRuntimeException / Unspecified Application Error".
_SOFFICE_LOCK = threading.Lock()
_SOFFICE_MAX_ATTEMPTS = 3
_SOFFICE_TIMEOUT = 120

_OFFICE_EXTENSIONS = (
    ".pptx",
    ".ppt",
    ".pps",
    ".ppsx",
    ".odp",
    ".docx",
    ".doc",
    ".odt",
    ".rtf",
    ".xlsx",
    ".xls",
    ".ods",
)


def detect_document_extension(data: bytes, hint_name: str = "") -> str:
    """
    Detecta a extensão real do documento a partir dos magic bytes.
    O LibreOffice escolhe o filtro de importação pela extensão; um DOCX salvo como
    `.pptx` (ou vice-versa) faz o soffice abortar com WrappedTargetRuntimeException.
    """
    hint_ext = os.path.splitext((hint_name or "").split("?")[0])[1].lower()

    if data.startswith(b"%PDF"):
        return ".pdf"

    if data.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                names = zf.namelist()
                if "mimetype" in names:
                    mime = zf.read("mimetype").decode("ascii", "ignore").strip()
                    if "presentation" in mime:
                        return ".odp"
                    if "spreadsheet" in mime:
                        return ".ods"
                    if "text" in mime:
                        return ".odt"
                if any(n.startswith("ppt/") for n in names):
                    return ".ppsx" if hint_ext == ".ppsx" else ".pptx"
                if any(n.startswith("word/") for n in names):
                    return ".docx"
                if any(n.startswith("xl/") for n in names):
                    return ".xlsx"
        except Exception:
            pass
        return hint_ext if hint_ext in _OFFICE_EXTENSIONS else ".pptx"

    if data.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        # Formato binário OLE (Office 97-2003)
        if hint_ext in (".ppt", ".pps", ".doc", ".xls"):
            return hint_ext
        head = data[: 1024 * 1024]
        if b"P\x00o\x00w\x00e\x00r\x00P\x00o\x00i\x00n\x00t" in head:
            return ".ppt"
        if b"W\x00o\x00r\x00d\x00D\x00o\x00c\x00u\x00m\x00e\x00n\x00t" in head:
            return ".doc"
        if b"W\x00o\x00r\x00k\x00b\x00o\x00o\x00k" in head:
            return ".xls"
        return ".ppt"

    if data.lstrip().startswith(b"{\\rtf"):
        return ".rtf"

    return hint_ext if hint_ext in _OFFICE_EXTENSIONS else ".pptx"


def _find_soffice() -> str | None:
    soffice_path = (
        "libreoffice"
        if shutil.which("libreoffice")
        else ("soffice" if shutil.which("soffice") else None)
    )
    if not soffice_path:
        possible_paths = [
            "/usr/bin/libreoffice",
            "/usr/bin/soffice",
            r"C:\Program Files\LibreOffice\program\soffice.exe",
            r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
        ]
        for p in possible_paths:
            if os.path.exists(p):
                soffice_path = p
                break

    if not soffice_path or (
        not shutil.which(soffice_path) and not os.path.exists(soffice_path)
    ):
        return None
    return soffice_path


def _run_soffice_once(
    soffice_path: str, input_path: str, work_dir: str, attempt: int
) -> str | None:
    """Executa uma única conversão em diretório isolado com perfil descartável."""
    temp_profile_dir = tempfile.mkdtemp(prefix="soffice_profile_")
    try:
        profile_uri = pathlib.Path(temp_profile_dir).as_uri()

        env = os.environ.copy()
        # HOME gravável e isolado: o soffice grava ~/.config e caches mesmo com UserInstallation
        env["HOME"] = temp_profile_dir
        env["TMPDIR"] = temp_profile_dir
        # Backend gráfico "headless puro" (sem X11/GTK)
        env["SAL_USE_VCLPLUGIN"] = "svp"
        # Informa Java para rodar headless se invocado por extensões do LibreOffice
        env["JAVA_TOOL_OPTIONS"] = "-Djava.awt.headless=true"

        logging.info(
            f"[SecureDoc] Convertendo {input_path} para PDF usando {soffice_path} "
            f"(perfil: {profile_uri}, tentativa {attempt}/{_SOFFICE_MAX_ATTEMPTS})..."
        )

        cmd = [
            soffice_path,
            "--headless",
            "--invisible",
            "--nodefault",
            "--nofirststartwizard",
            "--nolockcheck",
            "--norestore",
            f"-env:UserInstallation={profile_uri}",
            "--convert-to",
            "pdf",
            "--outdir",
            work_dir,
            input_path,
        ]

        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=_SOFFICE_TIMEOUT,
            env=env,
        )

        base_name = os.path.splitext(os.path.basename(input_path))[0]
        pdf_path = os.path.join(work_dir, f"{base_name}.pdf")

        if os.path.exists(pdf_path) and os.path.getsize(pdf_path) > 0:
            if result.returncode != 0:
                logging.info(
                    f"[SecureDoc] LibreOffice retornou {result.returncode}, mas o PDF foi gerado corretamente."
                )
            return pdf_path

        log = logging.error if attempt >= _SOFFICE_MAX_ATTEMPTS else logging.warning
        log(
            f"[SecureDoc] LibreOffice retorno={result.returncode} (tentativa {attempt}/{_SOFFICE_MAX_ATTEMPTS}): "
            f"stdout={result.stdout.strip()} stderr={result.stderr.strip()}"
        )
        return None
    except subprocess.TimeoutExpired:
        log = logging.error if attempt >= _SOFFICE_MAX_ATTEMPTS else logging.warning
        log(
            f"[SecureDoc] Timeout ({_SOFFICE_TIMEOUT}s) na conversão LibreOffice de {input_path} "
            f"(tentativa {attempt}/{_SOFFICE_MAX_ATTEMPTS})"
        )
        return None
    finally:
        shutil.rmtree(temp_profile_dir, ignore_errors=True)


def _convert_to_pdf(input_path: str, output_dir: str) -> str | None:
    """
    Usa LibreOffice para converter arquivos (PPTX, DOCX, ...) em PDF de forma confiável.

    - Serializa as execuções (lock de processo) para nunca rodar dois soffice ao mesmo tempo;
    - Copia o arquivo para um diretório de trabalho isolado e com a extensão correta
      (detectada pelos magic bytes), evitando que outra thread sobrescreva o arquivo
      durante a leitura;
    - Usa perfil temporário único por tentativa e re-tenta em caso de falha.
    Retorna o caminho do PDF dentro de `output_dir` ou None.
    """
    work_dir = None
    try:
        soffice_path = _find_soffice()
        if not soffice_path:
            logging.warning(
                "[SecureDoc] Binário do LibreOffice não encontrado no sistema."
            )
            return None

        if not os.path.exists(input_path) or os.path.getsize(input_path) == 0:
            logging.error(
                f"[SecureDoc] Arquivo de entrada inexistente ou vazio: {input_path}"
            )
            return None

        with open(input_path, "rb") as f:
            data = f.read()
        ext = detect_document_extension(data, input_path)
        base_name = os.path.splitext(os.path.basename(input_path))[0]
        if ext == ".pdf":
            os.makedirs(output_dir, exist_ok=True)
            final_pdf = os.path.join(output_dir, f"{base_name}.pdf")
            if os.path.abspath(final_pdf) != os.path.abspath(input_path):
                shutil.copyfile(input_path, final_pdf)
            return final_pdf

        work_dir = tempfile.mkdtemp(prefix="soffice_work_")
        isolated_input = os.path.join(work_dir, f"{base_name}{ext}")
        with open(isolated_input, "wb") as f:
            f.write(data)

        with _SOFFICE_LOCK:
            for attempt in range(1, _SOFFICE_MAX_ATTEMPTS + 1):
                pdf_tmp = _run_soffice_once(
                    soffice_path, isolated_input, work_dir, attempt
                )
                if pdf_tmp:
                    os.makedirs(output_dir, exist_ok=True)
                    final_pdf = os.path.join(output_dir, f"{base_name}.pdf")
                    shutil.move(pdf_tmp, final_pdf)
                    return final_pdf
                if attempt < _SOFFICE_MAX_ATTEMPTS:
                    time.sleep(1.5 * attempt)
        return None
    except Exception as e:
        logging.error(f"[SecureDoc] Erro inesperado na conversão para PDF: {e}")
        return None
    finally:
        if work_dir and os.path.exists(work_dir):
            shutil.rmtree(work_dir, ignore_errors=True)


def extract_links_from_pdf(pdf_path: str) -> list[dict[str, Any]]:
    extracted_links = []
    try:
        try:
            import pymupdf as fitz
        except ImportError:
            import fitz

        doc = fitz.open(pdf_path)
        for page_idx, page in enumerate(doc):
            page_width = page.rect.width
            page_height = page.rect.height

            for link in page.get_links():
                uri = link.get("uri")
                if uri and uri.startswith("http"):
                    rect = link.get("from")
                    if rect:
                        left_pct = rect.x0 / page_width
                        top_pct = rect.y0 / page_height
                        # ✅ Diferença explícita em vez de .width / .height
                        width_pct = (rect.x1 - rect.x0) / page_width
                        height_pct = (rect.y1 - rect.y0) / page_height

                        extracted_links.append(
                            {
                                "uri": uri,
                                "page": page_idx,
                                "left": round(left_pct, 4),
                                "top": round(top_pct, 4),
                                "width": round(width_pct, 4),
                                "height": round(height_pct, 4),
                            }
                        )
        doc.close()
    except Exception as e:
        logging.info(f"[SecureDoc] Erro ao extrair links do PDF: {e}")
    return extracted_links


VALID_CATEGORIES = frozenset(
    {
        "grammar",
        "speaking",
        "travel",
        "business",
        "vocabulary",
        "writing",
        "other",
    }
)


class SecureDocumentService:
    def __init__(self):
        self.db = get_client()
        self.poppler_path = os.getenv("POPPLER_PATH")

        # Se não houver no .env, tenta detectar automaticamente
        if not self.poppler_path:
            import shutil

            # 1. Tenta ver se já está no PATH do Windows
            path_check = shutil.which("pdftocairo")
            if path_check:
                self.poppler_path = os.path.dirname(path_check)

            # 2. Busca agressiva no Chocolatey (Pasta Real)
            if not self.poppler_path and os.name == "nt":
                import glob

                choco_lib = r"C:\ProgramData\chocolatey\lib\poppler\**\pdftocairo.exe"
                matches = glob.glob(choco_lib, recursive=True)
                if matches:
                    self.poppler_path = os.path.dirname(matches[0])
                else:
                    # 3. Caminhos comuns
                    possible_popplers = [
                        r"C:\Program Files\Release-26.02.0-0\poppler-26.02.0\Library\bin",
                        r"C:\Program Files\poppler\Library\bin",
                        r"C:\poppler\bin",
                    ]
                    for p in possible_popplers:
                        if os.path.exists(p):
                            self.poppler_path = p
                            break

        logging.info(f"[SecureDoc] Poppler Path em uso: {self.poppler_path}")
        self.drive_folder_id = os.getenv("DRIVE_HUB_BACKUP_FOLDER_ID") or os.getenv(
            "DRIVE_TATI_FILES"
        )
        sa_path = os.getenv("GOOGLE_SERVICE_ACCOUNT_PATH", "")
        if not sa_path:
            sa_path = os.path.join(os.getcwd(), "tatichatbot-491215-033b31817edf.json")

        self.drive_service = None
        if sa_path and os.path.exists(sa_path):
            try:
                from google.oauth2 import service_account
                from googleapiclient.discovery import build

                credentials = service_account.Credentials.from_service_account_file(
                    sa_path,
                    scopes=["https://www.googleapis.com/auth/drive.file"],
                )
                self.drive_service = build("drive", "v3", credentials=credentials)
            except ImportError:
                logging.info(
                    "[SecureDoc] google-api-python-client não instalado. Backup secundário do Drive desativado."
                )
            except Exception as e:
                logging.info(f"[SecureDoc] Erro ao inicializar Google Drive: {e}")

    def _set_processing_status(
        self,
        content_id: str,
        status: str,
        error: str | None = None,
    ) -> None:
        payload: dict[str, Any] = {"processing_status": status}
        try:
            self.db.table("premium_content").update(payload).eq(
                "id", content_id
            ).execute()
            try:
                from django.core.cache import cache
                from shared.cache import bump_cache_version

                cache.delete_many(["catalog:public_list", "hub:active_contents"])
                bump_cache_version("public_hub_materials_ver")
                logging.info(
                    f"[Cache] Caches do catálogo invalidados pós-status: {status}"
                )
            except Exception as cache_err:
                logging.info(f"[Cache] Erro ao invalidar cache pós-status: {cache_err}")
        except Exception as e:
            logging.info(f"[SecureDoc] Erro ao atualizar status: {e}")

    def upload_to_drive(self, local_path: str, filename: str) -> str | None:
        if not self.drive_service or not self.drive_folder_id:
            logging.info("[SecureDoc] Drive Service ou Folder ID não configurados.")
            return None

        try:
            from googleapiclient.http import MediaFileUpload

            file_metadata = {"name": filename, "parents": [self.drive_folder_id]}
            media = MediaFileUpload(local_path, resumable=True)
            file = (
                self.drive_service.files()
                .create(
                    body=file_metadata,
                    media_body=media,
                    fields="id",
                )
                .execute()
            )
            return file.get("id")
        except ImportError:
            logging.warning(
                "[SecureDoc] googleapiclient não disponível para upload no Drive."
            )
            return None
        except Exception as e:
            logging.info(f"[SecureDoc] Erro no upload para o Drive: {e}")
            return None

    def process_pdf_to_images(self, pdf_path: str, output_dir: str) -> list[str]:
        try:
            os.makedirs(output_dir, exist_ok=True)
            pages = convert_from_path(pdf_path, 200, poppler_path=self.poppler_path)
            image_paths: list[str] = []
            for i, page in enumerate(pages):
                img_name = f"page_{i + 1}.webp"
                img_path = os.path.join(output_dir, img_name)
                page.save(img_path, "WEBP", quality=80)
                image_paths.append(img_path)
            return image_paths
        except Exception as e:
            logging.info(f"[SecureDoc] Erro ao converter PDF em imagens: {e}")
            return []

    def upload_preview(self, first_page_path: str, content_id: str) -> str | None:
        """Envia capa para bucket público hub-previews."""
        storage_path = f"{content_id}/cover.webp"
        try:
            with open(first_page_path, "rb") as f:
                self.db.storage.from_(PREVIEW_BUCKET).upload(
                    path=storage_path,
                    file=f,
                    file_options={"cache-control": "86400", "upsert": "true"},
                )
            return storage_path
        except Exception as e:
            logging.info(f"[SecureDoc] Erro no upload do preview: {e}")
            return None

    def upload_pages_to_supabase(
        self, image_paths: list[str], content_id: str
    ) -> list[str]:
        storage_paths: list[str] = []
        try:
            for path in image_paths:
                filename = os.path.basename(path)
                storage_path = f"{content_id}/{filename}"
                with open(path, "rb") as f:
                    self.db.storage.from_(SECURE_BUCKET).upload(
                        path=storage_path,
                        file=f,
                        file_options={"cache-control": "3600", "upsert": "true"},
                    )
                storage_paths.append(storage_path)
            return storage_paths
        except Exception as e:
            logging.info(f"[SecureDoc] Erro no upload das páginas: {e}")
            return []

    def secure_process_document(
        self,
        local_path: str,
        filename: str,
        content_id: str,
    ) -> dict[str, Any]:
        """Orquestra: Conversão para PDF → Extração de Links → Drive backup → imagens seguras."""
        self._set_processing_status(content_id, "processing")

        actual_pdf_path = local_path
        is_converted = False

        # 1. SE NÃO FOR PDF, CONVERTE PRIMEIRO (Para que o PPTX gere um
        # PDF com links clicáveis)
        if not local_path.lower().endswith(".pdf"):
            temp_conv_dir = os.path.join("temp", f"conv_{content_id}")
            os.makedirs(temp_conv_dir, exist_ok=True)

            converted_path = _convert_to_pdf(local_path, temp_conv_dir)
            if converted_path:
                actual_pdf_path = converted_path
                is_converted = True
                logging.info(
                    f"[SecureDoc] Arquivo convertido com sucesso para: {actual_pdf_path}"
                )
            else:
                self._set_processing_status(
                    content_id,
                    "skipped",
                    "Falha ao converter para PDF ou formato não suportado.",
                )
                return {"success": False, "error": "Conversão falhou"}

        # 2. AGORA QUE É GARANTIDO UM PDF, EXTRAI OS LINKS DELE
        extracted_links = extract_links_from_pdf(actual_pdf_path)

        # 3. SEGUE O FLUXO NORMAL DE BACKUP E GERAÇÃO DE IMAGENS
        drive_id = self.upload_to_drive(local_path, filename)
        temp_dir = os.path.join("temp", f"process_{content_id}")

        image_paths = self.process_pdf_to_images(actual_pdf_path, temp_dir)

        if not image_paths:
            self._set_processing_status(
                content_id, "failed", "Falha na conversão do PDF para imagens."
            )
            if is_converted and os.path.exists(actual_pdf_path):
                try:
                    os.remove(actual_pdf_path)
                except BaseException:
                    pass
            return {"success": False, "error": "Falha na conversão de imagens"}

        preview_path = self.upload_preview(image_paths[0], content_id)
        storage_paths = self.upload_pages_to_supabase(image_paths, content_id)

        # Limpeza das imagens locais geradas
        for p in image_paths:
            try:
                os.remove(p)
            except OSError:
                pass

        # Limpa o PDF convertido temporário se houver
        if is_converted and os.path.exists(actual_pdf_path):
            try:
                os.remove(actual_pdf_path)
                shutil.rmtree(os.path.dirname(actual_pdf_path), ignore_errors=True)
            except BaseException:
                pass

        try:
            shutil.rmtree(temp_dir, ignore_errors=True)
        except OSError:
            pass

        # Hack inteligente para evitar alteração de DB: salva os links
        # no final do array de páginas
        if extracted_links:
            import json

            storage_paths.append(json.dumps({"external_links": extracted_links}))

        # Salva o payload com a lista completa de links encontrados
        update_payload: dict[str, Any] = {
            "secure_pages": storage_paths,
            "original_drive_id": drive_id,
            "is_secure": True,
            "processing_status": "ready",
            "thumbnail_url": preview_path if preview_path else None,
            # 'external_links': extracted_links  # Removido porque a tabela não possui essa coluna
        }

        self.db.table("premium_content").update(update_payload).eq(
            "id", content_id
        ).execute()

        try:
            from django.core.cache import cache
            from shared.cache import bump_cache_version

            cache.delete_many(["catalog:public_list", "hub:active_contents"])
            bump_cache_version("public_hub_materials_ver")
            logging.info(
                "[Cache] Caches do catálogo invalidados pós-processamento completo"
            )
        except Exception as cache_err:
            logging.info(
                f"[Cache] Erro ao invalidar cache pós-processamento completo: {cache_err}"
            )

        return {
            "success": True,
            "drive_id": drive_id,
            "pages_count": len(storage_paths),
            "preview_path": preview_path,
            "storage_paths": storage_paths,
        }


def public_preview_url(preview_path: str | None) -> str | None:
    """Monta URL pública do bucket hub-previews."""
    if not preview_path:
        return None
    base = (
        getattr(settings, "SUPABASE_URL", os.getenv("SUPABASE_URL", "")) or ""
    ).rstrip("/")
    if not base:
        return None
    return f"{base}/storage/v1/object/public/{PREVIEW_BUCKET}/{preview_path}"


@lru_cache(maxsize=8)
def _load_watermark_font(size: int = 34):
    """Carrega fonte TrueType disponível no Linux (VPS) ou Windows com cache em memória."""
    candidates = (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/freefont/FreeSans.ttf",
        "DejaVuSans.ttf",
        "arial.ttf",
    )
    for path in candidates:
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _get_watermark_alpha_mask(text: str, width: int, height: int) -> Image.Image:
    """
    Gera (ou recupera do cache LRU) uma máscara 1-canal ('L') com o padrão diagonal de marca d'água.
    1 canal usa 4x menos RAM que RGBA e elimina rotate(BICUBIC) + loop de texto nas páginas seguintes
    do mesmo documento/usuário.
    """
    key = (text, width, height)
    with _WM_MASK_LOCK:
        cached = _WM_MASK_CACHE.get(key)
        if cached is not None:
            _WM_MASK_CACHE.move_to_end(key)
            return cached.copy()

    font = _load_watermark_font(34)
    # Desenha em modo 'L' (grayscale) onde o valor do pixel é diretamente o alpha (0..255)
    mask = Image.new("L", (width, height), 0)
    d = ImageDraw.Draw(mask)

    if hasattr(font, "getbbox"):
        bbox = font.getbbox(text)
        tw = max(1, bbox[2] - bbox[0])
        th = max(1, bbox[3] - bbox[1])
    else:
        tw, th = d.textsize(text, font=font)

    alpha_val = 42
    sx, sy = tw + 150, th + 200
    for y in range(-height, height * 2, sy):
        for x in range(-width, width * 2, sx):
            ox = x if (y // sy) % 2 == 0 else x - (sx // 2)
            d.text((ox, y), text, fill=alpha_val, font=font)

    rotated = mask.rotate(35, expand=False, resample=Image.BILINEAR)
    mask.close()

    with _WM_MASK_LOCK:
        _WM_MASK_CACHE[key] = rotated
        _WM_MASK_CACHE.move_to_end(key)
        while len(_WM_MASK_CACHE) > _WM_MASK_MAX_ITEMS:
            # Remove apenas a referência do cache LRU; NÃO chama evicted.close() para evitar use-after-close em threads simultâneas
            _WM_MASK_CACHE.popitem(last=False)
        return rotated.copy()


def _prune_watermark_disk_cache() -> None:
    """Remove arquivos expirados ou excedentes do cache em disco para manter <= 64 MB."""
    try:
        if not os.path.isdir(_WM_DISK_CACHE_DIR):
            return
        now = time.time()
        entries = []
        total_size = 0
        for name in os.listdir(_WM_DISK_CACHE_DIR):
            fpath = os.path.join(_WM_DISK_CACHE_DIR, name)
            try:
                st = os.stat(fpath)
            except OSError:
                continue
            if now - st.st_mtime > _WM_DISK_CACHE_TTL_SEC:
                try:
                    os.remove(fpath)
                except OSError:
                    pass
                continue
            entries.append((st.st_mtime, st.st_size, fpath))
            total_size += st.st_size

        if total_size > _WM_DISK_CACHE_MAX_BYTES:
            entries.sort(key=lambda item: item[0])
            for _, fsize, fpath in entries:
                if total_size <= int(_WM_DISK_CACHE_MAX_BYTES * 0.75):
                    break
                try:
                    os.remove(fpath)
                    total_size -= fsize
                except OSError:
                    pass
    except Exception:
        pass


def apply_watermark(image_bytes: bytes, text: str) -> bytes:
    """Aplica marca d'água transversal usando máscara 1-canal cacheada e libera buffers imediatamente."""
    try:
        with Image.open(io.BytesIO(image_bytes)) as src:
            img = src.convert("RGB")
        try:
            width, height = img.size
            mask = _get_watermark_alpha_mask(text, width, height)
            img.paste((150, 150, 150), (0, 0), mask)

            output = io.BytesIO()
            img.save(output, format="WEBP", quality=78, method=2)
            return output.getvalue()
        finally:
            img.close()
    except Exception as e:
        logging.info(f"[SecureDoc] Erro ao aplicar marca d'água: {e}")
        return image_bytes


def apply_watermark_cached(
    image_bytes: bytes,
    text: str,
    *,
    content_id: str = "",
    page_index: int = 0,
) -> bytes:
    """
    Aplica marca d'água com cache em disco por (content_id, page_index, email, fingerprint).
    Na 2ª leitura (ou reconexão/reload) responde em ~2ms sem acionar Pillow.
    """
    global _WM_DISK_WRITE_COUNT
    if not content_id:
        return apply_watermark(image_bytes, text)

    fp = hashlib.sha1(image_bytes[:512]).hexdigest()[:12]
    cache_key = hashlib.sha256(
        f"{content_id}:{page_index}:{text}:{len(image_bytes)}:{fp}".encode("utf-8")
    ).hexdigest()[:32]
    cache_path = os.path.join(_WM_DISK_CACHE_DIR, f"{cache_key}.webp")

    try:
        if os.path.isfile(cache_path):
            age = time.time() - os.path.getmtime(cache_path)
            if age <= _WM_DISK_CACHE_TTL_SEC:
                with open(cache_path, "rb") as f:
                    data = f.read()
                if data:
                    return data
    except OSError:
        pass

    watermarked = apply_watermark(image_bytes, text)

    try:
        import uuid

        os.makedirs(_WM_DISK_CACHE_DIR, exist_ok=True)
        tmp_path = f"{cache_path}.{os.getpid()}.{uuid.uuid4().hex[:6]}.tmp"
        with open(tmp_path, "wb") as f:
            f.write(watermarked)
        os.replace(tmp_path, cache_path)
        with _WM_DISK_LOCK:
            _WM_DISK_WRITE_COUNT += 1
            should_prune = _WM_DISK_WRITE_COUNT % 40 == 0
        if should_prune:
            _prune_watermark_disk_cache()
    except OSError:
        pass

    return watermarked
