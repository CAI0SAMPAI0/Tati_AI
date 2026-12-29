import json
import logging
import os
import re
import shutil
import tarfile
import tempfile
import threading
import time
import httpx
from celery import shared_task
from django.conf import settings
from django.core.cache import cache
from pdf2image import convert_from_path

from ..models import PremiumContent
from ..services.secure_documents import _RAW_IMAGE_CACHE

logger = logging.getLogger(__name__)


_SYNC_LOCKS: dict[str, threading.Lock] = {}


_SYNC_LOCKS_GUARD = threading.Lock()


_ACTIVE_SYNCS: set[str] = set()


_LAST_SYNC_FAILURE: dict[str, float] = {}


SYNC_FAILURE_COOLDOWN = 45.0


SYNC_WAIT_TIMEOUT = 240.0


_PAGE_RE = re.compile(r"^page_(\d+)\.webp$")


def _get_sync_lock(content_id: str) -> threading.Lock:
    with _SYNC_LOCKS_GUARD:
        lock = _SYNC_LOCKS.get(content_id)
        if lock is None:
            lock = threading.Lock()
            _SYNC_LOCKS[content_id] = lock
        return lock


def is_sync_running(content_id: str) -> bool:
    with _SYNC_LOCKS_GUARD:
        if str(content_id) in _ACTIVE_SYNCS:
            return True
        lock = _SYNC_LOCKS.get(str(content_id))
        return bool(lock and lock.locked())


def _list_local_pages(local_dir: str) -> list[str]:
    """Lista page_N.webp (não vazias) ordenadas pelo número da página."""
    try:
        files = []
        for f in os.listdir(local_dir):
            m = _PAGE_RE.match(f)
            if m and os.path.getsize(os.path.join(local_dir, f)) > 0:
                files.append((int(m.group(1)), f))
        return [f for _, f in sorted(files)]
    except OSError:
        return []


def _load_pages_into_cache(content_id: str, local_dir: str, pages: list[str]) -> None:
    for p in pages:
        try:
            with open(os.path.join(local_dir, p), "rb") as f:
                _RAW_IMAGE_CACHE[f"{content_id}/{p}"] = f.read()
        except OSError:
            pass


def _invalidate_catalog_cache() -> None:
    try:
        from django.core.cache import cache
        from shared.cache import bump_cache_version

        cache.delete_many(["catalog:public_list", "hub:active_contents"])
        bump_cache_version("public_hub_materials_ver")
    except Exception as exc:
        logger.debug(f"[HubSync] Falha ao invalidar cache do catálogo: {exc}")


def _count_pdf_pages_fast(pdf_path: str) -> int:
    try:
        try:
            import pymupdf as fitz
        except ImportError:
            import fitz

        doc = fitz.open(pdf_path)
        try:
            return len(doc)
        finally:
            doc.close()
    except Exception:
        try:
            import pypdf

            return len(pypdf.PdfReader(pdf_path).pages)
        except Exception:
            return 0


def _should_offload_hub_to_colab(temp_input: str, ext: str) -> tuple[bool, int, float]:
    """
    Decide se uma apostila do Hub deve ser processada em VM efêmera CPU High-RAM do Google Colab.
    Arquivos PDF pequenos ficam locais na VPS (~2s) para evitar cold start do Colab.
    """
    from shared.colab_runner import ColabRunner

    size_mb = (
        round(os.path.getsize(temp_input) / (1024 * 1024), 2)
        if os.path.exists(temp_input)
        else 0.0
    )
    page_count = _count_pdf_pages_fast(temp_input) if ext == ".pdf" else 0

    if not ColabRunner.is_available():
        return False, page_count, size_mb

    if ext != ".pdf":
        return True, page_count, size_mb
    if size_mb >= ColabRunner.hub_min_mb():
        return True, page_count, size_mb
    if page_count > ColabRunner.hub_min_pages():
        return True, page_count, size_mb
    return False, page_count, size_mb


def _render_hub_via_colab(
    temp_input: str,
    ext: str,
    work_dir: str,
    pages_dir: str,
) -> tuple[list[str], list[dict]]:
    """
    Executa conversão/renderização do material do Hub em uma VM efêmera Google Colab CPU High-RAM
    (0,16 un/h) e extrai com segurança as páginas WEBP + links.json do bundle retornado.
    """
    from shared.colab_runner import (
        ColabRunner,
        get_colab_script_path,
        make_job_config_file,
    )

    remote_src = f"/content/source{ext}"
    cfg_path = make_job_config_file(
        work_dir,
        {"input_file": remote_src, "dpi": 130, "quality": 75},
    )
    bundle_local = os.path.join(work_dir, "hub_output.tar.gz")
    script_path = get_colab_script_path("hub_render_job.py")

    ColabRunner.run_ephemeral_job(
        job_name="hub-render",
        script_path=script_path,
        uploads={
            cfg_path: "/content/job_config.json",
            temp_input: remote_src,
        },
        remote_output_path="/content/hub_output.tar.gz",
        local_output_path=bundle_local,
        gpu=None,
        high_mem=True,
    )

    extracted_links: list[dict] = []
    rendered_pages: list[tuple[int, str]] = []
    with tarfile.open(bundle_local, "r:gz") as tar:
        for member in tar.getmembers():
            if not member.isfile():
                continue
            base_name = os.path.basename(member.name)
            if base_name == "links.json":
                fh = tar.extractfile(member)
                if fh:
                    parsed = json.loads(fh.read().decode("utf-8", errors="ignore"))
                    if isinstance(parsed, dict) and isinstance(
                        parsed.get("links"), list
                    ):
                        extracted_links = parsed["links"]
            else:
                m = _PAGE_RE.match(base_name)
                if m:
                    fh = tar.extractfile(member)
                    if fh:
                        out_path = os.path.join(pages_dir, base_name)
                        with open(out_path, "wb") as out_f:
                            out_f.write(fh.read())
                        if os.path.getsize(out_path) > 0:
                            rendered_pages.append((int(m.group(1)), base_name))

    rendered_pages.sort(key=lambda pair: pair[0])
    return [name for _, name in rendered_pages], extracted_links


def _sync_from_source(content: PremiumContent, content_id: str, local_dir: str) -> bool:
    """
    Baixa o arquivo fonte (Cloudinary/Drive/HTTP), converte para PDF se necessário e gera as
    páginas WEBP. Todo o trabalho ocorre em diretório temporário isolado; somente páginas
    válidas são publicadas em `local_dir` (nunca deixa o material em estado parcial/quebrado).
    Arquivos grandes ou DOCX/PPTX podem ser offloaded automaticamente para o Google Colab CLI (CPU High-RAM).
    """
    source_url = content.content_source or ""
    if not source_url.startswith("http"):
        return False

    from ..services.secure_documents import (
        _convert_to_pdf,
        detect_document_extension,
        extract_links_from_pdf,
    )

    work_dir = tempfile.mkdtemp(prefix="hubsync_")
    try:
        logger.info(
            f"[HubSync] Baixando arquivo fonte para '{content.title}': {source_url}"
        )
        with httpx.Client(timeout=60.0, follow_redirects=True) as client:
            resp = client.get(source_url)
        if resp.status_code != 200 or not resp.content:
            logger.warning(
                f"[HubSync] Download do arquivo fonte de '{content.title}' falhou (HTTP {resp.status_code})."
            )
            return False

        ext = detect_document_extension(resp.content, source_url)
        temp_input = os.path.join(work_dir, f"source{ext}")
        with open(temp_input, "wb") as f:
            f.write(resp.content)

        pages_dir = os.path.join(work_dir, "pages")
        os.makedirs(pages_dir, exist_ok=True)
        new_files: list[str] = []
        extracted_links: list[dict] = []

        use_colab, page_count, size_mb = _should_offload_hub_to_colab(temp_input, ext)
        if use_colab:
            from shared.colab_runner import ColabUnavailableError

            try:
                logger.info(
                    f"[HubSync] Enviando '{content.title}' ({ext}, {size_mb}MB, {page_count} págs) "
                    "para Google Colab CPU High-RAM..."
                )
                new_files, extracted_links = _render_hub_via_colab(
                    temp_input, ext, work_dir, pages_dir
                )
                logger.info(
                    f"[HubSync] Colab concluiu '{content.title}': "
                    f"{len(new_files)} páginas e {len(extracted_links)} links."
                )
            except ColabUnavailableError as colab_err:
                logger.warning(
                    f"[HubSync] Colab indisponível para '{content.title}' ({colab_err}); "
                    "usando fallback local na VPS."
                )
                new_files = []
                extracted_links = []

        if not new_files:
            if ext == ".pdf":
                actual_pdf = temp_input
            else:
                actual_pdf = _convert_to_pdf(temp_input, work_dir)
                if not actual_pdf or not os.path.exists(actual_pdf):
                    logger.error(
                        f"[HubSync] Falha na conversão LibreOffice de '{content.title}' ({ext}) para PDF."
                    )
                    return False

            # Extrai links clicáveis diretamente do PDF (PyMuPDF)
            extracted_links = extract_links_from_pdf(actual_pdf)
            logger.info(
                f"[HubSync] Extraídos {len(extracted_links)} links clicáveis de '{content.title}'."
            )

            poppler = os.getenv("POPPLER_PATH")
            # 130 DPI oferece visualização nítida em alta definição com conversão 3x mais rápida
            pages = convert_from_path(actual_pdf, 130, poppler_path=poppler)
            if not pages:
                logger.error(
                    f"[HubSync] PDF de '{content.title}' não gerou nenhuma página."
                )
                return False

            for i, page in enumerate(pages):
                img_name = f"page_{i + 1}.webp"
                page.save(os.path.join(pages_dir, img_name), "WEBP", quality=75)
                new_files.append(img_name)
            del pages
            import gc

            gc.collect()

        # Publica as páginas novas (substituição atômica arquivo a arquivo)
        os.makedirs(local_dir, exist_ok=True)
        for old in _list_local_pages(local_dir):
            if old not in new_files:
                try:
                    os.remove(os.path.join(local_dir, old))
                except OSError:
                    pass
                _RAW_IMAGE_CACHE.pop(f"{content_id}/{old}", None)

        storage_paths = []
        for img_name in new_files:
            dest = os.path.join(local_dir, img_name)
            shutil.move(os.path.join(pages_dir, img_name), dest)
            storage_paths.append(f"{content_id}/{img_name}")
            with open(dest, "rb") as f:
                _RAW_IMAGE_CACHE[f"{content_id}/{img_name}"] = f.read()

        # Se Cloudinary estiver disponível, persiste as páginas na nuvem para sobreviver a restarts do servidor
        try:
            from ..services.assets import CloudinaryService

            CloudinaryService.configure()
            if CloudinaryService._configured:
                logger.info(
                    f"[HubSync] Persistindo {len(new_files)} páginas no Cloudinary..."
                )
                cloud_urls = []
                for img_name in new_files:
                    dest = os.path.join(local_dir, img_name)
                    with open(dest, "rb") as f:
                        c_url = CloudinaryService.upload_file(
                            f.read(),
                            filename=f"{content_id}_{img_name}",
                            folder=f"tati_ai/hub_pages/{content_id}",
                        )
                        if c_url:
                            cloud_urls.append(c_url)
                if len(cloud_urls) == len(new_files):
                    storage_paths = cloud_urls
                    content.thumbnail_url = cloud_urls[0]
                    logger.info(
                        f"[HubSync] Todas as páginas salvas no Cloudinary com sucesso."
                    )
        except Exception as c_err:
            logger.warning(f"[HubSync] Persistência Cloudinary ignorada: {c_err}")

        # Se encontrou links clicáveis, salva no final do array de páginas
        if extracted_links:
            storage_paths.append(json.dumps({"external_links": extracted_links}))

        # Atualiza secure_pages no banco
        content.processing_status = "ready"
        content.is_secure = True
        if not getattr(
            content, "thumbnail_url", None
        ) or not content.thumbnail_url.startswith("http"):
            content.thumbnail_url = f"{content_id}/page_1.webp"
        try:
            from django.db import connection

            with connection.cursor() as cursor:
                cursor.execute(
                    "UPDATE premium_content SET secure_pages = %s, processing_status = 'ready', is_secure = true, thumbnail_url = %s WHERE id = %s",
                    [json.dumps(storage_paths), content.thumbnail_url, content_id],
                )
        except Exception as db_err:
            logger.warning(
                f"[HubSync] Erro ao atualizar DB para {content.title}: {db_err}"
            )

        _invalidate_catalog_cache()

        logger.info(
            f"[HubSync] Material '{content.title}' reconvertido com sucesso! "
            f"{len(new_files)} páginas e {len(extracted_links)} links salvos."
        )
        return True
    except Exception as e:
        logger.warning(
            f"[HubSync] Erro ao sincronizar a partir do content_source ({source_url}): {e}"
        )
        return False
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


def sync_material_pages(
    content: PremiumContent,
    force: bool = False,
    wait_timeout: float = SYNC_WAIT_TIMEOUT,
) -> bool:
    """
    Garante que as imagens de um material premium estejam salvas e persistidas no cache local do servidor.
    Extrai todos os links clicáveis (NotebookLM, sites, etc.) e reconverte as páginas automaticamente.

    Retorna True somente se, ao final, existirem páginas reais em disco.
    Chamadas concorrentes para o mesmo material aguardam o sync em andamento (lock por material).
    """
    content_id = str(content.id)
    local_dir = os.path.join(settings.MEDIA_ROOT, "hub_pages", content_id)
    os.makedirs(local_dir, exist_ok=True)

    def _pages_ready() -> bool:
        existing = _list_local_pages(local_dir)
        if existing:
            _load_pages_into_cache(content_id, local_dir, existing)
            logger.info(
                f"[HubSync] Material {content.title} ({content_id}) possui {len(existing)} páginas salvas em disco."
            )
            return True
        return False

    def _in_cooldown() -> bool:
        last_fail = _LAST_SYNC_FAILURE.get(content_id)
        return bool(last_fail and (time.time() - last_fail) < SYNC_FAILURE_COOLDOWN)

    # 1. Se já tem páginas no disco local e não é forçado, carrega para memória e valida
    if not force and _pages_ready():
        return True
    if not force and _in_cooldown():
        logger.info(
            f"[HubSync] Sync de '{content.title}' falhou recentemente; aguardando cooldown antes de nova tentativa."
        )
        return False

    lock = _get_sync_lock(content_id)
    if not lock.acquire(timeout=wait_timeout):
        logger.warning(
            f"[HubSync] Timeout aguardando sync em andamento de '{content.title}' ({content_id})."
        )
        return bool(_list_local_pages(local_dir))

    with _SYNC_LOCKS_GUARD:
        _ACTIVE_SYNCS.add(content_id)

    try:
        # Outra thread pode ter concluído (ou falhado) enquanto aguardávamos o lock
        if not force:
            if _pages_ready():
                return True
            if _in_cooldown():
                return False

        # 2. Reconverte a partir do arquivo fonte (Cloudinary, Drive ou HTTP)
        if _sync_from_source(content, content_id, local_dir):
            _LAST_SYNC_FAILURE.pop(content_id, None)
            return True

        # Páginas antigas ainda válidas em disco no volume
        if _list_local_pages(local_dir):
            return True

        _LAST_SYNC_FAILURE[content_id] = time.time()
        logger.error(
            f"[HubSync] Não foi possível gerar as páginas de '{content.title}' ({content_id})."
        )
        return False
    finally:
        with _SYNC_LOCKS_GUARD:
            _ACTIVE_SYNCS.discard(content_id)
        lock.release()
        try:
            from django.db import close_old_connections

            close_old_connections()
        except Exception:
            pass


@shared_task(
    name="apps.activities.tasks.sync_hub_materials_task",
    soft_time_limit=420,
    time_limit=480,
    acks_late=True,
    reject_on_worker_lost=True,
)
def sync_hub_materials_task():
    """
    Tarefa periódica que verifica e sincroniza todos os materiais premium do Hub.
    """
    try:
        logger.info(
            "[HubSync] Iniciando sincronização periódica dos materiais do Hub..."
        )
        materials = PremiumContent.objects.filter(is_active=True)
        count = 0
        for m in materials:
            if sync_material_pages(m):
                count += 1
        logger.info(
            f"[HubSync] Sincronização concluída: {count}/{materials.count()} materiais persistidos localmente."
        )
        return {"total": materials.count(), "synced": count}
    finally:
        try:
            from django.db import close_old_connections

            close_old_connections()
        except Exception:
            pass


@shared_task(
    name="apps.activities.tasks.sync_single_material_task",
    soft_time_limit=1080,
    time_limit=1200,
    acks_late=True,
    reject_on_worker_lost=True,
)
def sync_single_material_task(content_id: str, force: bool = True):
    """
    Task assíncrona Celery para sincronizar e renderizar páginas de um único material do Hub
    (localmente na VPS para PDFs pequenos, ou via Google Colab CPU High-RAM para apostilas grandes).
    """
    try:
        m = PremiumContent.objects.filter(id=content_id).first()
        if not m:
            logger.warning(
                f"[HubSync] Material {content_id} não encontrado para sync assíncrono."
            )
            return {"success": False, "error": "not_found"}

        ok = sync_material_pages(m, force=force)
        if not ok:
            try:
                from django.db import connection

                with connection.cursor() as cursor:
                    cursor.execute(
                        "UPDATE premium_content SET processing_status = 'error' WHERE id = %s",
                        [content_id],
                    )
            except Exception:
                pass

        try:
            from apps.notifications.realtime.websocket import notify_teacher

            notify_teacher(
                "dashboard_updated",
                {
                    "section": "premium",
                    "action": "synced",
                    "id": str(content_id),
                    "processing_status": "ready" if ok else "error",
                },
            )
        except Exception:
            pass

        return {"success": ok, "id": str(content_id)}
    finally:
        try:
            from django.db import close_old_connections

            close_old_connections()
        except Exception:
            pass
