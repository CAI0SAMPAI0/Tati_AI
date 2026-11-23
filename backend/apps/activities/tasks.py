import os
import re
import json
import shutil
import tarfile
import logging
import tempfile
import threading
import time
import httpx
from django.conf import settings
from django.core.cache import cache
from celery import shared_task
from pdf2image import convert_from_path
from .models import PremiumContent
from .secure_document_service import _RAW_IMAGE_CACHE

logger = logging.getLogger(__name__)

# Um único sync por material: requisições simultâneas das páginas aguardam o sync em andamento
# em vez de dispararem várias conversões LibreOffice sobre o mesmo arquivo.
_SYNC_LOCKS: dict[str, threading.Lock] = {}
_SYNC_LOCKS_GUARD = threading.Lock()
_ACTIVE_SYNCS: set[str] = set()
# Evita martelar o LibreOffice quando um material acabou de falhar (as N páginas em espera
# recebem a falha imediatamente e o frontend re-tenta depois).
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
        from app.shared.services.upstash import upstash_service

        if upstash_service._ensure_connected() and upstash_service._redis:
            upstash_service._redis.delete("catalog:public_list")
            upstash_service._redis.delete("hub:active_contents")
    except Exception:
        pass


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

    size_mb = round(os.path.getsize(temp_input) / (1024 * 1024), 2) if os.path.exists(temp_input) else 0.0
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
                    if isinstance(parsed, dict) and isinstance(parsed.get("links"), list):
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

    from .secure_document_service import (
        _convert_to_pdf,
        detect_document_extension,
        extract_links_from_pdf,
    )

    work_dir = tempfile.mkdtemp(prefix="hubsync_")
    try:
        logger.info(f"[HubSync] Baixando arquivo fonte para '{content.title}': {source_url}")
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
                logger.error(f"[HubSync] PDF de '{content.title}' não gerou nenhuma página.")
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
            os.replace(os.path.join(pages_dir, img_name), dest)
            storage_paths.append(f"{content_id}/{img_name}")
            with open(dest, "rb") as f:
                _RAW_IMAGE_CACHE[f"{content_id}/{img_name}"] = f.read()

        # Se Cloudinary estiver disponível, persiste as páginas na nuvem para sobreviver a restarts do servidor
        try:
            from .assets_service import CloudinaryService
            CloudinaryService.configure()
            if CloudinaryService._configured:
                logger.info(f"[HubSync] Persistindo {len(new_files)} páginas no Cloudinary...")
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
                    logger.info(f"[HubSync] Todas as páginas salvas no Cloudinary com sucesso.")
        except Exception as c_err:
            logger.warning(f"[HubSync] Persistência Cloudinary ignorada: {c_err}")

        # Se encontrou links clicáveis, salva no final do array de páginas
        if extracted_links:
            storage_paths.append(json.dumps({"external_links": extracted_links}))

        # Atualiza secure_pages no banco
        content.processing_status = "ready"
        content.is_secure = True
        if not getattr(content, "thumbnail_url", None) or not content.thumbnail_url.startswith("http"):
            content.thumbnail_url = f"{content_id}/page_1.webp"
        try:
            from django.db import connection

            with connection.cursor() as cursor:
                cursor.execute(
                    "UPDATE premium_content SET secure_pages = %s, processing_status = 'ready', is_secure = true, thumbnail_url = %s WHERE id = %s",
                    [json.dumps(storage_paths), content.thumbnail_url, content_id],
                )
        except Exception as db_err:
            logger.warning(f"[HubSync] Erro ao atualizar DB para {content.title}: {db_err}")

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


@shared_task(name="apps.activities.tasks.sync_hub_materials_task")
def sync_hub_materials_task():
    """
    Tarefa periódica que verifica e sincroniza todos os materiais premium do Hub.
    """
    try:
        logger.info("[HubSync] Iniciando sincronização periódica dos materiais do Hub...")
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
)
def sync_single_material_task(content_id: str, force: bool = True):
    """
    Task assíncrona Celery para sincronizar e renderizar páginas de um único material do Hub
    (localmente na VPS para PDFs pequenos, ou via Google Colab CPU High-RAM para apostilas grandes).
    """
    try:
        m = PremiumContent.objects.filter(id=content_id).first()
        if not m:
            logger.warning(f"[HubSync] Material {content_id} não encontrado para sync assíncrono.")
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
            from apps.notifications.websocket import notify_teacher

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


@shared_task(
    name="apps.activities.tasks.process_cefr_reference_task",
    soft_time_limit=1080,
    time_limit=1200,
)
def process_cefr_reference_task(reference_id: str, force_colab: bool = False):
    """
    Task assíncrona Celery para extrair texto/OCR e indexar chunks de apostilas CEFR grandes
    ou escaneadas utilizando Google Colab GPU (T4) com fallback local seguro.
    """
    import uuid
    from django.db import connection
    from psycopg2.extras import Json
    from .models import CEFRReference
    from shared.colab_runner import (
        ColabRunner,
        ColabUnavailableError,
        get_colab_script_path,
        make_job_config_file,
    )

    proc_cache_key = f"cefr:ref_processing:{reference_id}"
    work_dir = tempfile.mkdtemp(prefix="cefr_ocr_")

    try:
        ref = CEFRReference.objects.filter(id=reference_id).first()
        if not ref:
            logger.warning(f"[CEFR Task] Referência {reference_id} não encontrada.")
            return {"success": False, "error": "not_found"}

        # Localiza o PDF no volume local ou baixa da storage_url
        cefr_dir = os.path.join(settings.MEDIA_ROOT, "cefr_references")
        local_ref_path = os.path.join(cefr_dir, f"{ref.id}_{ref.filename}")
        input_pdf = local_ref_path

        if not os.path.exists(input_pdf):
            if not ref.storage_url or not str(ref.storage_url).startswith("http"):
                logger.error(f"[CEFR Task] Arquivo fonte indisponível para {ref.filename}.")
                return {"success": False, "error": "missing_source"}
            input_pdf = os.path.join(work_dir, "cefr_source.pdf")
            with httpx.Client(timeout=90.0, follow_redirects=True) as client:
                resp = client.get(ref.storage_url)
            if resp.status_code != 200 or not resp.content:
                logger.error(f"[CEFR Task] Falha ao baixar {ref.filename} (HTTP {resp.status_code}).")
                return {"success": False, "error": "download_failed"}
            with open(input_pdf, "wb") as f:
                f.write(resp.content)

        chunks: list[str] = []
        engine_used = "local-pypdf"

        if ColabRunner.is_available():
            try:
                cfg_path = make_job_config_file(
                    work_dir,
                    {
                        "input_file": "/content/cefr_source.pdf",
                        "chunk_size": 1200,
                        "min_native_chars": ColabRunner.cefr_min_chars_per_page(),
                    },
                )
                out_json = os.path.join(work_dir, "cefr_chunks.json")
                script_path = get_colab_script_path("cefr_extract_job.py")
                cefr_gpu = os.getenv("COLAB_CEFR_GPU", "T4").strip() or "T4"
                cefr_timeout = int(os.getenv("COLAB_CEFR_TIMEOUT_SEC", "900"))

                logger.info(
                    f"[CEFR Task] Enviando '{ref.filename}' para Google Colab (GPU {cefr_gpu})..."
                )
                ColabRunner.run_ephemeral_job(
                    job_name="cefr-ocr",
                    script_path=script_path,
                    uploads={
                        cfg_path: "/content/job_config.json",
                        input_pdf: "/content/cefr_source.pdf",
                    },
                    remote_output_path="/content/cefr_chunks.json",
                    local_output_path=out_json,
                    gpu=cefr_gpu,
                    high_mem=True,
                    timeout_sec=cefr_timeout,
                )
                with open(out_json, "r", encoding="utf-8") as f:
                    data = json.load(f)
                raw_chunks = data.get("chunks") or []
                chunks = [str(c).strip() for c in raw_chunks if str(c).strip()]
                engine_used = f"colab-{cefr_gpu}-{data.get('engine', 'ocr')}"
                logger.info(
                    f"[CEFR Task] Colab extraiu {len(chunks)} chunks "
                    f"({data.get('ocr_pages', 0)}/{data.get('pages', 0)} páginas OCR) de '{ref.filename}'."
                )
            except ColabUnavailableError as colab_err:
                logger.warning(
                    f"[CEFR Task] Colab indisponível para '{ref.filename}' ({colab_err}); "
                    "usando fallback local."
                )

        if not chunks:
            # Fallback local leve via PyMuPDF / pypdf
            full_text = ""
            try:
                try:
                    import pymupdf as fitz
                except ImportError:
                    import fitz

                doc = fitz.open(input_pdf)
                try:
                    full_text = "\n\n".join(
                        (p.get_text("text", sort=True) or "").strip() for p in doc
                    )
                finally:
                    doc.close()
                engine_used = "local-pymupdf"
            except Exception:
                import pypdf

                reader = pypdf.PdfReader(input_pdf)
                full_text = "\n".join(p.extract_text() or "" for p in reader.pages)
                engine_used = "local-pypdf"

            chunk_size = 1200
            chunks = [
                full_text[i : i + chunk_size].strip()
                for i in range(0, len(full_text), chunk_size)
                if full_text[i : i + chunk_size].strip()
            ]

        # Substitui chunks antigos deste reference_id e grava os novos
        with connection.cursor() as cur:
            cur.execute(
                """
                DELETE FROM cefr_documents
                WHERE metadata->>'reference_id' = %s
                  AND COALESCE(metadata->>'type', '') <> 'extracted_topics_cache';
                """,
                [str(ref.id)],
            )
            for idx, chunk in enumerate(chunks):
                cur.execute(
                    """
                    INSERT INTO cefr_documents (id, level, source_file, content, metadata, created_at)
                    VALUES (%s, %s, %s, %s, %s, now());
                    """,
                    (
                        str(uuid.uuid4()),
                        ref.cefr_level,
                        ref.filename,
                        chunk,
                        Json(
                            {
                                "original_name": ref.filename,
                                "reference_id": str(ref.id),
                                "chunk_index": idx,
                                "extraction_engine": engine_used,
                            }
                        ),
                    ),
                )

        ref.chunks_indexed = len(chunks)
        ref.save(update_fields=["chunks_indexed"])

        # Pré-aquece cache de tópicos agora que os chunks estão prontos
        try:
            from .generator import CEFRGeneratorService

            CEFRGeneratorService.extract_topics_from_references([str(ref.id)])
        except Exception as topic_err:
            logger.warning(f"[CEFR Task] Erro ao pré-aquecer tópicos de '{ref.filename}': {topic_err}")

        cache.delete(proc_cache_key)
        try:
            from .api import _broadcast_cefr_content_updated

            _broadcast_cefr_content_updated(
                "reference_processed",
                {
                    "id": str(ref.id),
                    "filename": ref.filename,
                    "chunks_indexed": len(chunks),
                    "engine": engine_used,
                },
            )
        except Exception:
            pass

        return {
            "success": True,
            "id": str(ref.id),
            "chunks_indexed": len(chunks),
            "engine": engine_used,
        }
    except Exception as exc:
        logger.error(f"[CEFR Task] Erro ao processar referência {reference_id}: {exc}", exc_info=True)
        cache.delete(proc_cache_key)
        return {"success": False, "error": str(exc)}
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)
        try:
            from django.db import close_old_connections

            close_old_connections()
        except Exception:
            pass


@shared_task(
    name="apps.activities.tasks.reindex_cefr_embeddings_task",
    soft_time_limit=1080,
    time_limit=1200,
)
def reindex_cefr_embeddings_task(
    only_missing: bool = False,
    reference_id: str | None = None,
):
    """
    Recalcula embeddings semânticos reais (`BAAI/bge-small-en-v1.5`, 384d) para chunks em
    `cefr_documents` (PostgreSQL pgvector) e para o `VectorStore` local em lote usando
    GPU T4 no Google Colab (com fallback automático para `EmbeddingService` local).
    """
    import json
    from django.db import connection
    from apps.chat.rag.embeddings import EmbeddingService
    from shared.colab_runner import ColabRunner, ColabUnavailableError, get_colab_script_path

    model_name = os.getenv("COLAB_EMBED_MODEL", EmbeddingService.DEFAULT_MODEL)
    work_dir = tempfile.mkdtemp(prefix="tati_cefr_embed_")
    engine_used = "local-fallback"
    updated_pg = 0
    updated_vs = 0

    try:
        items: list[dict] = []
        where_clauses = ["COALESCE(metadata->>'type', '') <> 'extracted_topics_cache'"]
        params: list = []

        if reference_id:
            where_clauses.append("metadata->>'reference_id' = %s")
            params.append(str(reference_id))
        if only_missing:
            where_clauses.append(
                "(embedding IS NULL OR COALESCE(metadata->>'embedding_model', '') <> %s)"
            )
            params.append(model_name)

        where_sql = " AND ".join(where_clauses)
        with connection.cursor() as cur:
            cur.execute(
                f"""
                SELECT id::text, content
                FROM cefr_documents
                WHERE {where_sql}
                ORDER BY created_at DESC
                LIMIT 5000;
                """,
                params,
            )
            for row_id, content in cur.fetchall():
                if content and str(content).strip():
                    items.append({"id": f"pg:{row_id}", "text": str(content).strip()[:2000]})

        # Também inclui chunks do VectorStore local da Teacher Tati (se existirem)
        vs_chunks = []
        vs = None
        if not reference_id:
            try:
                from apps.chat.rag.vector_store import VectorStore

                vs = VectorStore()
                for idx, chunk in enumerate(vs.chunks):
                    if chunk.text and chunk.text.strip():
                        vs_chunks.append((idx, chunk))
                        items.append({"id": f"vs:{idx}", "text": chunk.text.strip()[:2000]})
            except Exception as vs_err:
                logger.debug(f"[CEFR Embed] VectorStore indisponível: {vs_err}")

        if not items:
            return {
                "success": True,
                "updated_pg": 0,
                "updated_vs": 0,
                "engine": "noop",
                "message": "Todos os chunks já possuem embeddings atualizados.",
            }

        vectors: dict[str, list[float]] = {}

        if ColabRunner.is_available():
            try:
                input_json = os.path.join(work_dir, "embed_input.json")
                output_json = os.path.join(work_dir, "embed_output.json")
                with open(input_json, "w", encoding="utf-8") as f:
                    json.dump(
                        {"model": model_name, "batch_size": 64, "items": items},
                        f,
                        ensure_ascii=False,
                    )

                gpu = os.getenv("COLAB_CEFR_GPU", "T4").strip() or "T4"
                timeout_sec = int(os.getenv("COLAB_CEFR_TIMEOUT_SEC", "900"))
                ColabRunner.run_ephemeral_job(
                    job_name="cefr-embed",
                    script_path=get_colab_script_path("cefr_embed_job.py"),
                    uploads={input_json: "/content/embed_input.json"},
                    remote_output_path="/content/embed_output.json",
                    local_output_path=output_json,
                    gpu=gpu,
                    high_mem=True,
                    timeout_sec=timeout_sec,
                )

                with open(output_json, "r", encoding="utf-8") as f:
                    out_data = json.load(f)
                vectors = out_data.get("vectors") or {}
                engine_used = f"colab-gpu-{gpu}"
            except ColabUnavailableError as exc:
                logger.warning(f"[CEFR Embed] Colab indisponível ({exc}); usando fallback local.")

        if not vectors:
            emb_svc = EmbeddingService(model_name=model_name)
            for it in items:
                vectors[it["id"]] = emb_svc.get_embedding(it["text"])
            engine_used = "local-embedding-service"

        # Persiste vetores no PostgreSQL pgvector (cefr_documents)
        pg_updates = [
            (key[3:], vec)
            for key, vec in vectors.items()
            if key.startswith("pg:") and isinstance(vec, list) and len(vec) == EmbeddingService.TARGET_DIMENSION
        ]
        if pg_updates:
            meta_patch = json.dumps(
                {"embedding_model": model_name, "embedding_engine": engine_used}
            )
            with connection.cursor() as cur:
                for row_id, vec in pg_updates:
                    vec_lit = EmbeddingService.format_pgvector(vec)
                    cur.execute(
                        """
                        UPDATE cefr_documents
                        SET embedding = %s::vector,
                            metadata = COALESCE(metadata, '{}'::jsonb) || %s::jsonb
                        WHERE id = %s::uuid;
                        """,
                        (vec_lit, meta_patch, row_id),
                    )
                    updated_pg += cur.rowcount or 0

        # Persiste vetores no VectorStore local
        if vs is not None and vs_chunks:
            changed_vs = False
            for idx, chunk in vs_chunks:
                vec = vectors.get(f"vs:{idx}")
                if isinstance(vec, list) and len(vec) == EmbeddingService.TARGET_DIMENSION:
                    chunk.embedding = vec
                    updated_vs += 1
                    changed_vs = True
            if changed_vs:
                vs._save_to_disk()

        try:
            from .api import _broadcast_cefr_content_updated

            _broadcast_cefr_content_updated(
                "embeddings_reindexed",
                {
                    "updated_pg": updated_pg,
                    "updated_vs": updated_vs,
                    "model": model_name,
                    "engine": engine_used,
                },
            )
        except Exception:
            pass

        return {
            "success": True,
            "updated_pg": updated_pg,
            "updated_vs": updated_vs,
            "model": model_name,
            "engine": engine_used,
        }
    except Exception as exc:
        logger.error(f"[CEFR Embed] Erro ao reindexar embeddings: {exc}", exc_info=True)
        return {"success": False, "error": str(exc)}
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)
        try:
            from django.db import close_old_connections

            close_old_connections()
        except Exception:
            pass


_COLAB_DEFAULT_IMG_MODEL = "stabilityai/stable-diffusion-xl-base-1.0"
_COLAB_DEFAULT_NEG_PROMPT = (
    "text, words, letters, numbers, digits, alphabet, typography, font, handwriting, "
    "scoreboard, table, list, chart text, labels, captions, signage, subtitle, watermark, "
    "signature, logo, gibberish, alien symbols, blurry, out of focus, low quality, ugly, "
    "deformed, distorted, mutated, extra fingers, extra limbs, messy, cluttered, collage, "
    "split screen, frame, border, dark horror, grotesque"
)

_TEXT_INDUCING_PROMPT_RE = re.compile(
    r"\b(scoreboard|ranking\s+list|command\s+console|terminal\s+screen|blinking\s+cursor|"
    r"text\s+lines|written\s+text|with\s+labels|labeled|numbered\s+list|chart\s+showing|"
    r"top\s+\d+\s+ranking|spreadsheet|code\s+editor|words\s+on|letters\s+on)\b",
    re.IGNORECASE,
)

_ABSTRACT_TECH_HINTS = (
    "rag", "embedding", "vector", "chunk", "retrieval", "rerank", "re-rank", "pipeline",
    "ingestion", "llm", "prompt", "token", "context", "hallucination", "top-k", "index",
    "database", "api", "algorithm", "software", "cloud", "latency", "cache", "semantic",
    "query", "transformer", "neural", "metadata", "workflow", "architecture", "microservice",
)


def _build_colab_job_payload(prompt_items: list[dict]) -> dict:
    model_id = (os.getenv("COLAB_IMAGE_MODEL") or _COLAB_DEFAULT_IMG_MODEL).strip()
    is_turbo = "turbo" in model_id.lower()
    default_steps = 4 if is_turbo else 18
    steps = int(os.getenv("COLAB_IMAGE_STEPS", str(default_steps)))
    guidance = 0.0 if is_turbo else float(os.getenv("COLAB_IMAGE_GUIDANCE", "7.5"))
    size = 512 if is_turbo else int(os.getenv("COLAB_IMAGE_SIZE", "768"))
    return {
        "model": model_id,
        "steps": steps,
        "guidance_scale": guidance,
        "width": size,
        "height": size,
        "output_size": 640,
        "quality": 85,
        "negative_prompt": _COLAB_DEFAULT_NEG_PROMPT,
        "items": prompt_items,
    }


def _build_didactic_flashcard_prompt(card) -> str:
    """Constrói prompt didático padronizado e sem texto para geração em lote no Colab GPU."""
    term = (getattr(card, "front", "") or "").strip()
    back = (getattr(card, "back", "") or "").strip()
    topic = (getattr(card, "topic", "") or "").strip()
    return _build_custom_colab_prompt(custom_prompt="", front=term, back=back, topic=topic)


def _build_custom_colab_prompt(
    *,
    custom_prompt: str = "",
    front: str = "",
    back: str = "",
    topic: str = "",
) -> str:
    """
    Constrói prompt final de alta fidelidade visual para SDXL no Colab GPU:
    - Bloqueia descrições que induzem texto ilegível/gibberish (ex: scoreboards, consoles, listas escritas).
    - Adapta automaticamente conceitos técnicos/abstratos (ex: RAG, Chunking, Top-K) para ilustrações
      3D isométricas limpas estilo editorial em estúdio, e vocabulário concreto para fotografia editorial nítida.
    """
    raw_custom = (custom_prompt or "").strip()
    term = (front or "").strip()
    clean_lower = f"{raw_custom} {term} {back} {topic}".lower()
    is_tech_abstract = any(k in clean_lower for k in _ABSTRACT_TECH_HINTS)

    if raw_custom:
        sanitized = _TEXT_INDUCING_PROMPT_RE.sub("clean glowing visual symbols without any text", raw_custom)
        sanitized = re.sub(r"\s+", " ", sanitized).strip()
        if is_tech_abstract and "isometric" not in sanitized.lower() and "3d" not in sanitized.lower():
            style = (
                "modern clean isometric 3D editorial illustration, soft studio lighting, "
                "pastel minimalist background, Apple Keynote visual metaphor style, crystal clear subject, "
                "strictly no text, no letters, no numbers, no watermark"
            )
            return f"{sanitized}, {style}"
        suffix = ""
        if "no text" not in sanitized.lower() and "sem texto" not in sanitized.lower():
            suffix = ", clean bright editorial lighting, sharp focus, minimalist uncluttered background, strictly no text, no letters, no numbers, no watermark"
        return f"{sanitized}{suffix}"

    is_food = any(
        k in clean_lower
        for k in ("diet", "food", "nutrition", "salad", "meal", "eating", "fruit", "vegetable", "snack", "breakfast", "dinner", "lunch")
    )
    if is_food:
        return (
            f"Clean bright editorial photograph illustrating '{term}' with fresh appetizing food on a warm wooden table, "
            "natural soft daylight, shallow depth of field, minimalist uncluttered background, "
            "strictly no text, no letters, no numbers, no watermark, no medical equipment"
        )
    if is_tech_abstract:
        meaning_hint = f" representing {back[:110]}" if back else ""
        return (
            f"Modern clean isometric 3D editorial visual metaphor illustrating the software concept of '{term}'{meaning_hint}, "
            "translucent glass geometric modules, glowing soft blue and amber light accents, organized studio composition, "
            "clean light grey studio background, ultra sharp, strictly no text, no letters, no numbers, no code, no watermark"
        )
    context_hint = f" in an everyday {topic} setting" if topic else ""
    return (
        f"Clean bright editorial lifestyle photograph clearly showing '{term}'{context_hint}, "
        "single clear focal subject centered in frame, natural daylight, sharp focus, uncluttered background, "
        "strictly no text, no letters, no numbers, no signage, no watermark"
    )


def _persist_colab_generated_webp(
    *,
    file_id: str,
    img_bytes: bytes,
    version_ts: int,
) -> str:
    """Salva WebP gerado no Colab em MEDIA_ROOT/flashcard_images/ e opcionalmente envia para Cloudinary."""
    media_root = getattr(settings, "MEDIA_ROOT", "/app/media")
    dest_dir = os.path.join(media_root, "flashcard_images")
    os.makedirs(dest_dir, exist_ok=True)

    safe_id = re.sub(r"[^a-zA-Z0-9_-]", "_", str(file_id))[:80]
    filename = f"{safe_id}.webp"
    local_out = os.path.join(dest_dir, filename)
    with open(local_out, "wb") as out_f:
        out_f.write(img_bytes)

    api_base = (os.getenv("API_URL") or "").strip().rstrip("/")
    final_url = (
        f"{api_base}/media/flashcard_images/{filename}?v={version_ts}"
        if api_base
        else f"/media/flashcard_images/{filename}?v={version_ts}"
    )

    use_cloudinary = bool(
        os.getenv("CLOUDINARY_URL")
        or (os.getenv("CLOUDINARY_CLOUD_NAME") and os.getenv("CLOUDINARY_API_KEY"))
    )
    if use_cloudinary:
        try:
            from .assets_service import CloudinaryService

            cdn_url = CloudinaryService.upload_file(img_bytes, f"colab_fc_{safe_id}.webp")
            if cdn_url:
                final_url = cdn_url
        except Exception as cdn_err:
            logger.debug(f"[Colab Flashcard Img] Cloudinary opcional falhou ({cdn_err}); usando /media/.")

    return final_url


@shared_task(
    name="apps.activities.tasks.generate_flashcard_images_colab_task",
    soft_time_limit=1080,
    time_limit=1200,
)
def generate_flashcard_images_colab_task(
    card_ids: list[str],
    overwrite: bool = True,
    prompts_by_id: dict[str, str] | None = None,
):
    """
    Gera imagens didáticas padronizadas (sem texto) em lote para flashcards selecionados
    usando GPU T4 no Google Colab (`stabilityai/sdxl-turbo`, ~1.5s/card) e salva em
    `MEDIA_ROOT/flashcard_images/{card_id}.webp` (com upload opcional para Cloudinary).
    """
    import json
    import tarfile
    from .models import Flashcard
    from shared.colab_runner import ColabRunner, ColabUnavailableError, get_colab_script_path

    if not card_ids:
        return {"success": False, "error": "Nenhum flashcard informado."}

    # Limite de segurança por lote (<= 40 cards ≈ ~1 min na T4)
    limited_ids = [str(cid) for cid in card_ids[:40]]
    cards = list(Flashcard.objects.filter(id__in=limited_ids))
    if not overwrite:
        cards = [
            c
            for c in cards
            if not c.image_url or "flashcard_images/" not in str(c.image_url)
        ]

    if not cards:
        return {"success": True, "updated": 0, "message": "Nenhum card elegível para geração."}

    if not ColabRunner.is_available():
        return {
            "success": False,
            "error": "Google Colab CLI não está habilitado/disponível neste ambiente.",
        }

    custom_prompts = prompts_by_id or {}
    work_dir = tempfile.mkdtemp(prefix="tati_fc_img_")
    try:
        prompt_items = []
        for c in cards:
            cid = str(c.id)
            custom_p = str(custom_prompts.get(cid) or "").strip()
            if not custom_p and not (c.front or "").strip():
                continue
            prompt_items.append(
                {
                    "id": cid,
                    "prompt": _build_custom_colab_prompt(
                        custom_prompt=custom_p,
                        front=getattr(c, "front", "") or "",
                        back=getattr(c, "back", "") or "",
                        topic=getattr(c, "topic", "") or "",
                    ),
                }
            )
        if not prompt_items:
            return {"success": True, "updated": 0}

        prompts_json = os.path.join(work_dir, "flashcard_prompts.json")
        output_tar = os.path.join(work_dir, "flashcard_images.tar.gz")
        with open(prompts_json, "w", encoding="utf-8") as f:
            json.dump(
                _build_colab_job_payload(prompt_items),
                f,
                ensure_ascii=False,
            )

        gpu = os.getenv("COLAB_CEFR_GPU", "T4").strip() or "T4"
        timeout_sec = int(os.getenv("COLAB_CEFR_TIMEOUT_SEC", "900"))
        ColabRunner.run_ephemeral_job(
            job_name="flashcard-imgs",
            script_path=get_colab_script_path("flashcard_images_job.py"),
            uploads={prompts_json: "/content/flashcard_prompts.json"},
            remote_output_path="/content/flashcard_images.tar.gz",
            local_output_path=output_tar,
            gpu=gpu,
            high_mem=True,
            timeout_sec=timeout_sec,
        )

        updated = 0
        version_ts = int(time.time())
        cards_by_id = {str(c.id): c for c in cards}

        with tarfile.open(output_tar, "r:gz") as tar:
            for member in tar.getmembers():
                base = os.path.basename(member.name)
                if not member.isfile() or not base.endswith(".webp"):
                    continue
                card_id = base[:-5]
                card = cards_by_id.get(card_id)
                if not card:
                    continue
                src_f = tar.extractfile(member)
                if not src_f:
                    continue
                img_bytes = src_f.read()
                if not img_bytes:
                    continue
                final_url = _persist_colab_generated_webp(
                    file_id=card_id,
                    img_bytes=img_bytes,
                    version_ts=version_ts,
                )
                card.image_url = final_url
                card.save(update_fields=["image_url"])
                updated += 1

        try:
            from .api import _broadcast_cefr_content_updated, _invalidate_cefr_admin_caches

            _invalidate_cefr_admin_caches()
            _broadcast_cefr_content_updated(
                "flashcard_images_generated",
                {"updated": updated, "total_requested": len(prompt_items), "engine": f"colab-gpu-{gpu}"},
            )
        except Exception:
            pass

        return {
            "success": True,
            "updated": updated,
            "total_requested": len(prompt_items),
            "engine": f"colab-gpu-{gpu}",
        }
    except ColabUnavailableError as exc:
        logger.warning(f"[Colab Flashcard Img] Colab indisponível: {exc}")
        return {"success": False, "error": str(exc)}
    except Exception as exc:
        logger.error(f"[Colab Flashcard Img] Erro inesperado: {exc}", exc_info=True)
        return {"success": False, "error": str(exc)}
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)
        try:
            from django.db import close_old_connections

            close_old_connections()
        except Exception:
            pass


def _set_colab_fc_job_state(job_id: str, payload: dict, timeout: int = 1800) -> None:
    """Persiste estado do job de imagem Colab em Redis compartilhado (entre backend e Celery worker) com fallback para cache Django."""
    cache_key = f"tati:colab:fc_img_job:{job_id}"
    try:
        cache.set(cache_key, payload, timeout=timeout)
    except Exception:
        pass
    redis_url = (os.getenv("REDIS_URL") or os.getenv("CELERY_RESULT_BACKEND") or "").strip()
    if redis_url.startswith(("redis://", "rediss://")):
        try:
            import redis as _redis

            r = _redis.from_url(redis_url, socket_connect_timeout=2, socket_timeout=2)
            r.setex(cache_key, timeout, json.dumps(payload, ensure_ascii=False))
        except Exception as r_err:
            logger.debug(f"[Colab Manual Img] Redis state write fallback ({r_err})")


def _get_colab_fc_job_state(job_id: str) -> dict | None:
    """Lê estado do job de imagem Colab priorizando Redis compartilhado entre containers."""
    cache_key = f"tati:colab:fc_img_job:{job_id}"
    redis_url = (os.getenv("REDIS_URL") or os.getenv("CELERY_RESULT_BACKEND") or "").strip()
    if redis_url.startswith(("redis://", "rediss://")):
        try:
            import redis as _redis

            r = _redis.from_url(redis_url, socket_connect_timeout=2, socket_timeout=2)
            raw = r.get(cache_key)
            if raw:
                parsed = json.loads(raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else raw)
                if isinstance(parsed, dict):
                    return parsed
        except Exception as r_err:
            logger.debug(f"[Colab Manual Img] Redis state read fallback ({r_err})")
    try:
        data = cache.get(cache_key)
        if isinstance(data, dict):
            return data
    except Exception:
        pass
    return None


@shared_task(
    name="apps.activities.tasks.generate_custom_flashcard_images_colab_task",
    soft_time_limit=1080,
    time_limit=1200,
)
def generate_custom_flashcard_images_colab_task(
    job_id: str,
    items: list[dict],
    module_id: str | None = None,
):
    """
    Gera 1 ou N imagens sob demanda no Google Colab GPU T4 a partir de prompts manuais
    digitados no editor de Flashcards (funciona mesmo para cards ainda não salvos no banco).
    Salva progresso e URLs finais no Redis (`tati:colab:fc_img_job:{job_id}`) por 30 min.
    """
    import json
    import tarfile
    import uuid
    from .models import Flashcard
    from shared.colab_runner import ColabRunner, ColabUnavailableError, get_colab_script_path

    limited = (items or [])[:40]
    if not limited:
        _set_colab_fc_job_state(job_id, {"status": "error", "error": "Nenhum item informado."}, timeout=1800)
        return {"success": False, "error": "empty"}

    if not ColabRunner.is_available():
        _set_colab_fc_job_state(
            job_id,
            {"status": "error", "error": "Google Colab CLI não está ativo no servidor."},
            timeout=1800,
        )
        return {"success": False, "error": "colab_disabled"}

    work_dir = tempfile.mkdtemp(prefix="tati_fc_manual_")
    try:
        prompt_items = []
        meta_by_id: dict[str, dict] = {}
        for idx, raw in enumerate(limited):
            key = str(raw.get("key") if raw.get("key") is not None else idx)
            file_id = f"manual_{job_id[:8]}_{idx}_{uuid.uuid4().hex[:6]}"
            prompt_text = _build_custom_colab_prompt(
                custom_prompt=str(raw.get("prompt") or ""),
                front=str(raw.get("front") or ""),
                back=str(raw.get("back") or ""),
                topic=str(raw.get("topic") or ""),
            )
            prompt_items.append({"id": file_id, "prompt": prompt_text})
            meta_by_id[file_id] = {
                "key": key,
                "card_id": str(raw.get("card_id") or "").strip(),
            }

        prompts_json = os.path.join(work_dir, "flashcard_prompts.json")
        output_tar = os.path.join(work_dir, "flashcard_images.tar.gz")
        with open(prompts_json, "w", encoding="utf-8") as f:
            json.dump(
                _build_colab_job_payload(prompt_items),
                f,
                ensure_ascii=False,
            )

        gpu = os.getenv("COLAB_CEFR_GPU", "T4").strip() or "T4"
        timeout_sec = int(os.getenv("COLAB_CEFR_TIMEOUT_SEC", "900"))
        ColabRunner.run_ephemeral_job(
            job_name="flashcard-manual",
            script_path=get_colab_script_path("flashcard_images_job.py"),
            uploads={prompts_json: "/content/flashcard_prompts.json"},
            remote_output_path="/content/flashcard_images.tar.gz",
            local_output_path=output_tar,
            gpu=gpu,
            high_mem=True,
            timeout_sec=timeout_sec,
        )

        results: dict[str, str] = {}
        version_ts = int(time.time())
        with tarfile.open(output_tar, "r:gz") as tar:
            for member in tar.getmembers():
                base = os.path.basename(member.name)
                if not member.isfile() or not base.endswith(".webp"):
                    continue
                file_id = base[:-5]
                meta = meta_by_id.get(file_id)
                if not meta:
                    continue
                src_f = tar.extractfile(member)
                if not src_f:
                    continue
                img_bytes = src_f.read()
                if not img_bytes:
                    continue
                final_url = _persist_colab_generated_webp(
                    file_id=meta["card_id"] or file_id,
                    img_bytes=img_bytes,
                    version_ts=version_ts,
                )
                results[meta["key"]] = final_url

                if meta["card_id"]:
                    try:
                        Flashcard.objects.filter(id=meta["card_id"]).update(image_url=final_url)
                    except Exception:
                        pass

        # Se a geração manual foi disparada de um deck existente (Module), persiste direto no banco
        # para que as imagens nunca se percam mesmo se o usuário fechar o modal antes de clicar em Salvar
        if module_id and results and not str(module_id).startswith("cefr_fc_"):
            try:
                from .models import Module

                mod = Module.objects.filter(id=module_id).first()
                if mod and isinstance(mod.flashcards, list):
                    updated_cards = list(mod.flashcards)
                    changed = False
                    for k_str, img_url in results.items():
                        try:
                            idx_num = int(k_str)
                        except (TypeError, ValueError):
                            continue
                        if 0 <= idx_num < len(updated_cards) and isinstance(updated_cards[idx_num], dict):
                            updated_cards[idx_num]["image_url"] = img_url
                            changed = True
                    if changed:
                        mod.flashcards = updated_cards
                        mod.save(update_fields=["flashcards"])
                        try:
                            from apps.dashboard.services import _notify_dashboard_section

                            _notify_dashboard_section(
                                "flashcards",
                                "updated",
                                {"id": str(mod.id), "colab_images_updated": len(results)},
                            )
                        except Exception:
                            pass
            except Exception as mod_err:
                logger.warning(f"[Colab Manual Img] Falha ao persistir imagens no Module {module_id}: {mod_err}")

        payload = {
            "status": "ready",
            "results": results,
            "updated": len(results),
            "total": len(prompt_items),
            "engine": f"colab-gpu-{gpu}",
        }
        _set_colab_fc_job_state(job_id, payload, timeout=1800)
        return {"success": True, **payload}
    except ColabUnavailableError as exc:
        _set_colab_fc_job_state(job_id, {"status": "error", "error": str(exc)}, timeout=1800)
        return {"success": False, "error": str(exc)}
    except Exception as exc:
        logger.error(f"[Colab Manual Img] Erro inesperado no job {job_id}: {exc}", exc_info=True)
        _set_colab_fc_job_state(job_id, {"status": "error", "error": str(exc)}, timeout=1800)
        return {"success": False, "error": str(exc)}
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)
        try:
            from django.db import close_old_connections

            close_old_connections()
        except Exception:
            pass


def set_module_colab_img_status(module_id: str, payload: dict, timeout: int = 1800) -> None:
    """Persiste estado de geração automática de fotos GPU Colab de um Module deck no Redis."""
    if not module_id:
        return
    cache_key = f"tati:colab:module_img_status:{module_id}"
    try:
        cache.set(cache_key, payload, timeout=timeout)
    except Exception:
        pass
    redis_url = (os.getenv("REDIS_URL") or os.getenv("CELERY_RESULT_BACKEND") or "").strip()
    if redis_url.startswith(("redis://", "rediss://")):
        try:
            import redis as _redis

            r = _redis.from_url(redis_url, socket_connect_timeout=2, socket_timeout=2)
            r.setex(cache_key, timeout, json.dumps(payload, ensure_ascii=False))
        except Exception:
            pass


def get_module_colab_img_status(module_id: str) -> dict | None:
    """Lê estado de geração automática de fotos GPU Colab de um Module deck."""
    if not module_id:
        return None
    cache_key = f"tati:colab:module_img_status:{module_id}"
    redis_url = (os.getenv("REDIS_URL") or os.getenv("CELERY_RESULT_BACKEND") or "").strip()
    if redis_url.startswith(("redis://", "rediss://")):
        try:
            import redis as _redis

            r = _redis.from_url(redis_url, socket_connect_timeout=2, socket_timeout=2)
            raw = r.get(cache_key)
            if raw:
                parsed = json.loads(raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else raw)
                if isinstance(parsed, dict):
                    return parsed
        except Exception:
            pass
    try:
        data = cache.get(cache_key)
        if isinstance(data, dict):
            return data
    except Exception:
        pass
    return None


@shared_task(
    name="apps.activities.tasks.generate_module_flashcard_images_colab_task",
    soft_time_limit=1080,
    time_limit=1200,
)
def generate_module_flashcard_images_colab_task(
    module_id: str,
    overwrite: bool = False,
):
    """
    Gera imagens didáticas padronizadas (sem texto) em segundo plano no Google Colab GPU T4
    para todos os cards de um baralho `Module.flashcards`,
    atualizando exclusivamente o campo `image_url` de cada card e notificando o Dashboard em tempo real.
    """
    from .models import Module
    from shared.colab_runner import ColabRunner, ColabUnavailableError, get_colab_script_path

    if not module_id:
        return {"success": False, "error": "module_id obrigatório."}

    module = Module.objects.filter(id=module_id).first()
    if not module:
        set_module_colab_img_status(module_id, {"status": "error", "error": "Module not found"}, timeout=120)
        return {"success": False, "error": f"Module '{module_id}' não encontrado."}

    cards = list(module.flashcards or [])
    if not cards:
        set_module_colab_img_status(module_id, {"status": "ready", "updated": 0, "total": 0}, timeout=120)
        return {"success": True, "updated": 0, "message": "Baralho sem cards."}

    if not ColabRunner.is_available():
        logger.warning(
            f"[Colab Module Img] Google Colab CLI indisponível para o baralho {module_id}."
        )
        set_module_colab_img_status(
            module_id,
            {"status": "error", "error": "Google Colab CLI indisponível."},
            timeout=300,
        )
        return {
            "success": False,
            "error": "Google Colab CLI não está habilitado/disponível neste ambiente.",
        }

    work_dir = tempfile.mkdtemp(prefix="tati_mod_fc_img_")
    try:
        prompt_items = []
        idx_by_file_id: dict[str, int] = {}
        clean_mod = re.sub(r"[^a-zA-Z0-9]", "", str(module.id))[:12]

        for idx, raw_card in enumerate(cards[:40]):
            if not isinstance(raw_card, dict):
                continue
            existing_url = str(raw_card.get("image_url") or "").strip()
            if not overwrite and existing_url and (
                "flashcard_images/" in existing_url or "res.cloudinary.com/" in existing_url
            ):
                continue
            front = str(raw_card.get("front") or "").strip()
            custom_p = str(raw_card.get("image_prompt") or "").strip()
            if not front and not custom_p:
                continue
            file_id = f"mod_{clean_mod}_{idx}"
            prompt_items.append(
                {
                    "id": file_id,
                    "prompt": _build_custom_colab_prompt(
                        custom_prompt=custom_p,
                        front=front,
                        back=str(raw_card.get("explanation") or raw_card.get("back") or ""),
                        topic=module.title or "",
                    ),
                }
            )
            idx_by_file_id[file_id] = idx

        if not prompt_items:
            set_module_colab_img_status(module_id, {"status": "ready", "updated": 0, "total": 0}, timeout=120)
            return {"success": True, "updated": 0, "message": "Nenhum card elegível."}

        set_module_colab_img_status(
            str(module.id),
            {
                "status": "running",
                "total": len(prompt_items),
                "updated": 0,
                "started_at": int(time.time()),
            },
            timeout=1800,
        )
        try:
            from apps.dashboard.services import _notify_dashboard_section

            _notify_dashboard_section(
                "flashcards",
                "colab_images_running",
                {
                    "id": str(module.id),
                    "colab_images_status": "running",
                    "total_requested": len(prompt_items),
                },
            )
        except Exception:
            pass

        prompts_json = os.path.join(work_dir, "flashcard_prompts.json")
        output_tar = os.path.join(work_dir, "flashcard_images.tar.gz")
        with open(prompts_json, "w", encoding="utf-8") as f:
            json.dump(
                _build_colab_job_payload(prompt_items),
                f,
                ensure_ascii=False,
            )

        gpu = os.getenv("COLAB_CEFR_GPU", "T4").strip() or "T4"
        timeout_sec = int(os.getenv("COLAB_CEFR_TIMEOUT_SEC", "900"))
        ColabRunner.run_ephemeral_job(
            job_name="module-fc-imgs",
            script_path=get_colab_script_path("flashcard_images_job.py"),
            uploads={prompts_json: "/content/flashcard_prompts.json"},
            remote_output_path="/content/flashcard_images.tar.gz",
            local_output_path=output_tar,
            gpu=gpu,
            high_mem=True,
            timeout_sec=timeout_sec,
        )

        # Re-read latest module state before saving so concurrent edits aren't clobbered
        module.refresh_from_db(fields=["flashcards"])
        latest_cards = list(module.flashcards or cards)
        updated = 0
        version_ts = int(time.time())

        with tarfile.open(output_tar, "r:gz") as tar:
            for member in tar.getmembers():
                base = os.path.basename(member.name)
                if not member.isfile() or not base.endswith(".webp"):
                    continue
                file_id = base[:-5]
                idx = idx_by_file_id.get(file_id)
                if idx is None or idx >= len(latest_cards) or not isinstance(latest_cards[idx], dict):
                    continue
                src_f = tar.extractfile(member)
                if not src_f:
                    continue
                img_bytes = src_f.read()
                if not img_bytes:
                    continue
                final_url = _persist_colab_generated_webp(
                    file_id=file_id,
                    img_bytes=img_bytes,
                    version_ts=version_ts,
                )
                latest_cards[idx]["image_url"] = final_url
                updated += 1

        set_module_colab_img_status(
            str(module.id),
            {
                "status": "ready",
                "total": len(prompt_items),
                "updated": updated,
                "engine": f"colab-gpu-{gpu}",
                "finished_at": int(time.time()),
            },
            timeout=120,
        )

        if updated > 0:
            module.flashcards = latest_cards
            module.save(update_fields=["flashcards"])
            try:
                from apps.dashboard.services import _notify_dashboard_section

                _notify_dashboard_section(
                    "flashcards",
                    "updated",
                    {
                        "id": str(module.id),
                        "colab_images_status": "ready",
                        "colab_images_updated": updated,
                        "engine": f"colab-gpu-{gpu}",
                    },
                )
            except Exception:
                pass

        return {
            "success": True,
            "module_id": str(module.id),
            "updated": updated,
            "total_requested": len(prompt_items),
            "engine": f"colab-gpu-{gpu}",
        }
    except ColabUnavailableError as exc:
        logger.warning(f"[Colab Module Img] Colab indisponível: {exc}")
        set_module_colab_img_status(str(module.id), {"status": "error", "error": str(exc)[:200]}, timeout=300)
        return {"success": False, "error": str(exc)}
    except Exception as exc:
        logger.error(f"[Colab Module Img] Erro inesperado no baralho {module_id}: {exc}", exc_info=True)
        set_module_colab_img_status(str(module.id), {"status": "error", "error": str(exc)[:200]}, timeout=300)
        return {"success": False, "error": str(exc)}
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)
        try:
            from django.db import close_old_connections

            close_old_connections()
        except Exception:
            pass


@shared_task(
    name="apps.activities.tasks.hermes_autonomous_cefr_review_task",
    soft_time_limit=420,
    time_limit=480,
)
def hermes_autonomous_cefr_review_task(
    trigger: str = "periodic",
    schedule_id: str | None = None,
    max_groups: int = 5,
    max_simulations: int = 5,
):
    """
    Revisor autônomo do Hermes Agent para CEFR Materials gerados nos agendamentos.
    Audita qualidade pedagógica (alinhamento CEFR, inglês natural, distratores, imagens),
    corrige problemas automaticamente e NUNCA sobrescreve edições manuais de professores/programadores.
    """
    try:
        from shared.hermes_autonomous_reviewer import HermesAutonomousCEFRReviewer

        return HermesAutonomousCEFRReviewer.review_recent_cefr_materials(
            trigger=trigger,
            schedule_id=schedule_id,
            max_groups=max_groups,
            max_simulations=max_simulations,
        )
    except Exception as exc:
        logger.error(f"[Hermes Auto-Review] Erro na revisão autônoma CEFR: {exc}", exc_info=True)
        return {"success": False, "error": str(exc)}
    finally:
        try:
            from django.db import close_old_connections

            close_old_connections()
        except Exception:
            pass


@shared_task(
    name="apps.activities.tasks.upload_setup_video_to_cloudinary_task",
    soft_time_limit=420,
    time_limit=480,
)
def upload_setup_video_to_cloudinary_task(
    local_path: str,
    filename: str,
    title: str,
    description: str,
    username: str = "programador",
):
    """
    Envia o vídeo tutorial salvo localmente em MEDIA_ROOT/setup_videos/ para o Cloudinary CDN
    em segundo plano e atualiza o JSON/DB + broadcast WebSocket (sobrevive mesmo se o usuário sair).
    """
    if not local_path or not os.path.isfile(local_path):
        return {"success": False, "error": "Local setup video file not found."}
    try:
        import cloudinary
        import cloudinary.uploader
        from apps.activities.assets_service import CloudinaryService
        from shared.integrations_service import StaffIntegrationsService

        CloudinaryService.configure()
        if not CloudinaryService._configured:
            return {"success": False, "error": "Cloudinary not configured."}

        res = cloudinary.uploader.upload_large(
            local_path,
            folder="tati_ai/setup_videos",
            resource_type="video",
            chunk_size=6 * 1024 * 1024,
            use_filename=True,
            unique_filename=True,
        )
        secure_url = res.get("secure_url") or res.get("url") or ""
        if not secure_url:
            return {"success": False, "error": "Cloudinary returned empty URL."}

        class _StaffStub:
            def __init__(self, uname: str):
                self.username = uname

        StaffIntegrationsService.save_setup_tutorial_video(
            _StaffStub(username),
            video_url=secure_url,
            title=title,
            description=description,
            enabled=True,
            source_type="upload",
        )
        try:
            os.remove(local_path)
        except OSError:
            pass
        try:
            from apps.notifications.websocket import notify_teacher

            notify_teacher("dashboard_updated", {"section": "config", "action": "setup_video_updated"})
        except Exception:
            pass
        logger.info(f"[SetupVideo CDN] Vídeo tutorial sincronizado no Cloudinary: {secure_url}")
        return {"success": True, "video_url": secure_url}
    except Exception as exc:
        logger.warning(f"[SetupVideo CDN] Falha ao sincronizar vídeo tutorial no Cloudinary: {exc}")
        return {"success": False, "error": str(exc)}
    finally:
        try:
            from django.db import close_old_connections

            close_old_connections()
        except Exception:
            pass


@shared_task(name="apps.activities.tasks.run_cefr_schedules_task")
def run_cefr_schedules_task():
    """
    Tarefa periódica que checa e executa os agendamentos ativos de geração de materiais CEFR.
    """
    try:
        from .generator import CEFRGeneratorService
        logger.info("[CEFR Scheduler] Executando verificação periódica de agendamentos...")
        res = CEFRGeneratorService.check_and_run_schedules(force=False)
        return res
    except Exception as e:
        logger.error(f"[CEFR Scheduler] Erro ao executar agendamentos CEFR: {e}", exc_info=True)
        return {"success": False, "error": str(e)}
    finally:
        try:
            from django.db import close_old_connections
            close_old_connections()
        except Exception:
            pass


@shared_task(name="apps.activities.tasks.sync_google_drive_rag_task")
def sync_google_drive_rag_task(
    folder_url_or_id=None,
    selected_folder_ids=None,
    max_files: int = 120,
    force_reindex: bool = False,
):
    """
    Executa sincronização streaming dos documentos públicos do Google Drive para o índice RAG
    (PostgreSQL pgvector `rag_chunks`), preservando citações por página do PDF e ocupando 0 GB em disco.
    """
    try:
        from apps.dashboard.rag_materials_service import RagMaterialsService

        logger.info(f"[DriveRagSync Task] Iniciando sync streaming do Google Drive (max_files={max_files})...")
        return RagMaterialsService.run_drive_sync(
            folder_url_or_id=folder_url_or_id,
            selected_folder_ids=selected_folder_ids,
            max_files=max_files,
            force_reindex=force_reindex,
        )
    except Exception as exc:
        logger.error(f"[DriveRagSync Task] Erro fatal: {exc}", exc_info=True)
        return {"status": "error", "error": str(exc)}
    finally:
        try:
            from django.db import close_old_connections

            close_old_connections()
        except Exception:
            pass

