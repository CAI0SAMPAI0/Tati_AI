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


@shared_task(name="apps.activities.tasks.sync_single_material_task")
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


@shared_task(name="apps.activities.tasks.process_cefr_reference_task")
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

