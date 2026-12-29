import html
import logging
import os
import re
import tempfile
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

import httpx

from .ingestion import DocumentIngestion, FORBIDDEN_KEYWORDS
from .models import DocumentChunk
from .vector_store import VectorStore

logger = logging.getLogger(__name__)

# Pasta atual compartilhada com o acervo pedagógico "2 - AULAS"
DEFAULT_TATIANA_DRIVE_FOLDER_ID = "11V1PBdnTc51UC2giYb8kUwKuzgpodlMY"
DEFAULT_TATIANA_DRIVE_URL = f"https://drive.google.com/drive/folders/{DEFAULT_TATIANA_DRIVE_FOLDER_ID}?usp=sharing"

INDEXABLE_EXTENSIONS = {".pdf", ".txt", ".md", ".pptx", ".ppt", ".docx"}
MEDIA_SKIP_FOLDER_KEYWORDS = (
    "audio",
    "audios",
    "vídeo",
    "video",
    "videos",
    "imagens",
    "images",
    "diplomas",
    "songs",
    "zoom",
)
MAX_DRIVE_FILE_BYTES = (
    int(os.getenv("RAG_DRIVE_MAX_FILE_MB", "300")) * 1024 * 1024
)  # 300 MB cap per individual document


def extract_drive_folder_id(url_or_id: Optional[str]) -> str:
    raw = (url_or_id or "").strip()
    if not raw:
        return DEFAULT_TATIANA_DRIVE_FOLDER_ID
    m = re.search(r"/folders/([a-zA-Z0-9_-]{10,})", raw)
    if m:
        return m.group(1)
    m2 = re.search(r"[?&]id=([a-zA-Z0-9_-]{10,})", raw)
    if m2:
        return m2.group(1)
    if re.fullmatch(r"[a-zA-Z0-9_-]{10,}", raw):
        return raw
    return DEFAULT_TATIANA_DRIVE_FOLDER_ID


def is_media_only_folder_name(name: str) -> bool:
    low = (name or "").strip().lower()
    if not low:
        return False
    # Não pula "Video Worksheets" pois contém PDFs de exercícios
    if "worksheet" in low:
        return False
    return any(kw in low for kw in MEDIA_SKIP_FOLDER_KEYWORDS)


class PublicDriveCrawler:
    """
    Crawler streaming para pastas públicas/compartilhadas por link do Google Drive.
    - Lista pastas e arquivos recursivamente sem precisar baixar 20 GB para o disco.
    - Bloqueia estritamente qualquer pasta/arquivo contendo PESSOAIS / personal / privado.
    - Baixa 1 arquivo indexável por vez para arquivo temporário e remove imediatamente após extração.
    """

    USER_AGENT = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    )

    @classmethod
    def list_folder_entries(
        cls, folder_id: str, timeout: float = 20.0
    ) -> List[Dict[str, Any]]:
        clean_id = extract_drive_folder_id(folder_id)
        url = f"https://drive.google.com/embeddedfolderview?id={clean_id}#list"
        with httpx.Client(
            follow_redirects=True,
            timeout=timeout,
            headers={"User-Agent": cls.USER_AGENT},
        ) as client:
            resp = client.get(url)
            resp.raise_for_status()
            if "accounts.google.com" in str(resp.url):
                raise PermissionError(
                    "Esta pasta do Google Drive exige login. Ative o compartilhamento "
                    "'Qualquer pessoa com o link (Leitor)' nas configurações da pasta."
                )
            text = resp.text

        raw_matches = re.findall(
            r'href="https://drive\.google\.com/(drive/folders|file/d)/([a-zA-Z0-9_-]+)[^"]*"[^>]*>.*?class="flip-entry-title">([^<]+)<',
            text,
            re.S,
        )

        entries: List[Dict[str, Any]] = []
        seen_ids: Set[str] = set()
        for kind, entry_id, raw_name in raw_matches:
            if entry_id in seen_ids:
                continue
            seen_ids.add(entry_id)
            name = html.unescape(raw_name).strip()
            is_folder = kind == "drive/folders"
            is_forbidden = DocumentIngestion.is_forbidden_path(name)
            ext = os.path.splitext(name)[1].lower() if not is_folder else ""
            is_media = (
                is_media_only_folder_name(name)
                if is_folder
                else (ext not in INDEXABLE_EXTENSIONS)
            )
            entry_url = (
                f"https://drive.google.com/drive/folders/{entry_id}"
                if is_folder
                else f"https://drive.google.com/file/d/{entry_id}/view"
            )
            entries.append(
                {
                    "id": entry_id,
                    "name": name,
                    "type": "folder" if is_folder else "file",
                    "extension": ext,
                    "url": entry_url,
                    "is_forbidden": is_forbidden,
                    "is_media_only": is_media,
                    "is_indexable": (not is_folder)
                    and (not is_forbidden)
                    and (ext in INDEXABLE_EXTENSIONS),
                    "recommended": (not is_forbidden) and (not is_media),
                }
            )
        return entries

    @classmethod
    def discover_indexable_files(
        cls,
        root_folder_id: str,
        selected_subfolder_ids: Optional[List[str]] = None,
        max_depth: int = 5,
        max_files: int = 2000,
        progress_cb: Optional[Callable[[str], None]] = None,
    ) -> List[Dict[str, Any]]:
        """
        Percorre a árvore de pastas selecionadas do Google Drive retornando apenas
        documentos indexáveis (.pdf, .docx, .pptx, .txt, .md), pulando PESSOAIS e mídia pura.
        """
        clean_root = extract_drive_folder_id(root_folder_id)
        selected_set = {
            str(x).strip() for x in (selected_subfolder_ids or []) if str(x).strip()
        }
        discovered: List[Dict[str, Any]] = []
        visited_folders: Set[str] = set()

        def _walk(fid: str, breadcrumb: str, depth: int) -> None:
            if (
                len(discovered) >= max_files
                or depth > max_depth
                or fid in visited_folders
            ):
                return
            visited_folders.add(fid)

            if progress_cb:
                progress_cb(f"Escaneando pasta: {breadcrumb or 'Raiz'}")

            try:
                entries = cls.list_folder_entries(fid)
            except Exception as exc:
                logger.warning(
                    f"[DriveCrawler] Falha ao listar pasta {fid} ({breadcrumb}): {exc}"
                )
                return

            for entry in entries:
                if len(discovered) >= max_files:
                    break
                name = entry["name"]
                if entry["is_forbidden"] or DocumentIngestion.is_forbidden_path(
                    f"{breadcrumb}/{name}"
                ):
                    continue

                if entry["type"] == "folder":
                    # Na raiz, respeita o filtro de subpastas escolhidas (ou pula pastas de mídia pura se nenhum filtro for enviado)
                    if depth == 0:
                        if selected_set:
                            if entry["id"] not in selected_set:
                                continue
                        elif entry["is_media_only"]:
                            continue
                    elif entry["is_media_only"]:
                        continue

                    next_crumb = f"{breadcrumb} / {name}" if breadcrumb else name
                    _walk(entry["id"], next_crumb, depth + 1)
                else:
                    # Arquivos soltos na raiz entram apenas quando nenhum filtro restrito foi marcado ou quando raiz foi incluída
                    if (
                        depth == 0
                        and selected_set
                        and clean_root not in selected_set
                        and "__ROOT__" not in selected_set
                    ):
                        continue
                    if not entry["is_indexable"]:
                        continue
                    discovered.append(
                        {
                            "id": entry["id"],
                            "name": name,
                            "extension": entry["extension"],
                            "url": entry["url"],
                            "folder_path": breadcrumb or "Root",
                            "relative_path": (
                                f"{breadcrumb}/{name}" if breadcrumb else name
                            ),
                        }
                    )

        _walk(clean_root, "", 0)
        return discovered

    @classmethod
    def download_file_to_temp(
        cls,
        file_id: str,
        filename: str,
        max_bytes: int = MAX_DRIVE_FILE_BYTES,
        timeout: float = 300.0,
    ) -> Tuple[str, int]:
        """
        Faz download em streaming de um arquivo público do Google Drive para arquivo temporário.
        O chamador DEVE remover o arquivo temporário após extrair os chunks.
        """
        ext = os.path.splitext(filename or "doc.pdf")[1].lower() or ".pdf"
        download_url = f"https://drive.usercontent.google.com/download?id={file_id}&export=download&confirm=t"

        fd, tmp_path = tempfile.mkstemp(prefix="tati_gdrive_", suffix=ext)
        os.close(fd)
        total_bytes = 0

        try:
            with httpx.Client(
                follow_redirects=True,
                timeout=timeout,
                headers={"User-Agent": cls.USER_AGENT},
            ) as client:
                with client.stream("GET", download_url) as resp:
                    resp.raise_for_status()
                    ctype = (resp.headers.get("content-type") or "").lower()
                    if "text/html" in ctype:
                        body = resp.read().decode("utf-8", errors="ignore")
                        # Tenta extrair formulário de confirmação de vírus para arquivos grandes
                        confirm_m = re.search(r'name="confirm"\s+value="([^"]+)"', body)
                        uuid_m = re.search(r'name="uuid"\s+value="([^"]+)"', body)
                        if confirm_m:
                            retry_url = (
                                f"https://drive.usercontent.google.com/download?id={file_id}"
                                f"&export=download&confirm={confirm_m.group(1)}"
                            )
                            if uuid_m:
                                retry_url += f"&uuid={uuid_m.group(1)}"
                            with client.stream("GET", retry_url) as resp2:
                                resp2.raise_for_status()
                                with open(tmp_path, "wb") as out:
                                    for chunk in resp2.iter_bytes(chunk_size=262144):
                                        total_bytes += len(chunk)
                                        if total_bytes > max_bytes:
                                            raise ValueError(
                                                f"Arquivo excede o limite de {max_bytes // (1024 * 1024)} MB."
                                            )
                                        out.write(chunk)
                        else:
                            raise ValueError(
                                "Google Drive retornou página HTML em vez do documento (verifique permissão pública)."
                            )
                    else:
                        with open(tmp_path, "wb") as out:
                            for chunk in resp.iter_bytes(chunk_size=262144):
                                total_bytes += len(chunk)
                                if total_bytes > max_bytes:
                                    raise ValueError(
                                        f"Arquivo excede o limite de {max_bytes // (1024 * 1024)} MB."
                                    )
                                out.write(chunk)

            if total_bytes == 0:
                raise ValueError("Arquivo baixado do Google Drive está vazio.")

            if ext == ".pdf":
                with open(tmp_path, "rb") as f:
                    magic = f.read(5)
                if not magic.startswith(b"%PDF"):
                    raise ValueError("Conteúdo baixado não é um PDF válido.")

            return tmp_path, total_bytes
        except Exception:
            try:
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)
            except Exception:
                pass
            raise


class GoogleDriveIngester:
    """
    Ingestor para o acervo de materiais pedagógicos da Teacher Tatiana Duarte.

    REGRA CRÍTICA DE PRIVACIDADE:
    Nunca acessa, lista ou ingere pastas com o nome 'PESSOAIS'.
    """

    def __init__(
        self,
        vector_store: Optional[VectorStore] = None,
        ingestion_pipeline: Optional[DocumentIngestion] = None,
    ):
        self.vector_store = vector_store or VectorStore()
        self.ingestion = ingestion_pipeline or DocumentIngestion(
            vector_store=self.vector_store
        )

    def ingest_local_drive_mirror(self, local_folder_path: str) -> int:
        if not os.path.exists(local_folder_path):
            logger.error(
                f"[DriveIngester] Caminho local não encontrado: {local_folder_path}"
            )
            return 0

        logger.info(
            f"[DriveIngester] Iniciando ingestão do espelho local do Drive em: {local_folder_path}"
        )
        chunks = self.ingestion.ingest_directory(local_folder_path)
        logger.info(
            f"[DriveIngester] Ingestão concluída com sucesso: {len(chunks)} chunks indexados."
        )
        return len(chunks)

    def sync_public_drive_folder(
        self,
        folder_id: str = DEFAULT_TATIANA_DRIVE_FOLDER_ID,
        selected_subfolder_ids: Optional[List[str]] = None,
        max_files: int = 200,
    ) -> int:
        """
        Faz streaming dos arquivos permitidos de uma pasta pública do Drive (excluindo PESSOAIS),
        extraindo chunks página a página sem acumular gigabytes no disco local.
        """
        files = PublicDriveCrawler.discover_indexable_files(
            root_folder_id=folder_id,
            selected_subfolder_ids=selected_subfolder_ids,
            max_files=max_files,
        )
        total_chunks = 0
        for item in files:
            tmp_path = None
            try:
                tmp_path, _ = PublicDriveCrawler.download_file_to_temp(
                    item["id"], item["name"]
                )
                chunks = self.ingestion.ingest_file(
                    tmp_path,
                    title=os.path.splitext(item["name"])[0],
                    extra_metadata={
                        "drive_file_id": item["id"],
                        "drive_url": item["url"],
                        "folder_path": item["folder_path"],
                    },
                )
                total_chunks += len(chunks)
            except Exception as exc:
                logger.warning(
                    f"[DriveIngester] Erro ao processar '{item['name']}': {exc}"
                )
            finally:
                if tmp_path and os.path.exists(tmp_path):
                    try:
                        os.remove(tmp_path)
                    except Exception:
                        pass
        return total_chunks
