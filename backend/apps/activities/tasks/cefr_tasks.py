import json
import logging
import os
import shutil
import tarfile
import tempfile
import time
import httpx
from celery import shared_task
from django.conf import settings
from django.core.cache import cache

logger = logging.getLogger(__name__)


@shared_task(
    name="apps.activities.tasks.process_cefr_reference_task",
    soft_time_limit=1080,
    time_limit=1200,
    acks_late=True,
    reject_on_worker_lost=True,
)
def process_cefr_reference_task(reference_id: str, force_colab: bool = False):
    """
    Task assíncrona Celery para extrair texto/OCR e indexar chunks de apostilas CEFR grandes
    ou escaneadas utilizando Google Colab GPU (T4) com fallback local seguro.
    """
    import uuid
    from django.db import connection
    from psycopg2.extras import Json
    from ..models import CEFRReference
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
                logger.error(
                    f"[CEFR Task] Arquivo fonte indisponível para {ref.filename}."
                )
                return {"success": False, "error": "missing_source"}
            input_pdf = os.path.join(work_dir, "cefr_source.pdf")
            with httpx.Client(timeout=90.0, follow_redirects=True) as client:
                resp = client.get(ref.storage_url)
            if resp.status_code != 200 or not resp.content:
                logger.error(
                    f"[CEFR Task] Falha ao baixar {ref.filename} (HTTP {resp.status_code})."
                )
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
            from ..services.cefr_generator import CEFRGeneratorService

            CEFRGeneratorService.extract_topics_from_references([str(ref.id)])
        except Exception as topic_err:
            logger.warning(
                f"[CEFR Task] Erro ao pré-aquecer tópicos de '{ref.filename}': {topic_err}"
            )

        cache.delete(proc_cache_key)
        try:
            from ..api import _broadcast_cefr_content_updated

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
        logger.error(
            f"[CEFR Task] Erro ao processar referência {reference_id}: {exc}",
            exc_info=True,
        )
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
    acks_late=True,
    reject_on_worker_lost=True,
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
    from shared.colab_runner import (
        ColabRunner,
        ColabUnavailableError,
        get_colab_script_path,
    )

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
                    items.append(
                        {"id": f"pg:{row_id}", "text": str(content).strip()[:2000]}
                    )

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
                        items.append(
                            {"id": f"vs:{idx}", "text": chunk.text.strip()[:2000]}
                        )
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
                logger.warning(
                    f"[CEFR Embed] Colab indisponível ({exc}); usando fallback local."
                )

        if not vectors:
            emb_svc = EmbeddingService(model_name=model_name)
            for it in items:
                vectors[it["id"]] = emb_svc.get_embedding(it["text"])
            engine_used = "local-embedding-service"

        # Persiste vetores no PostgreSQL pgvector (cefr_documents)
        pg_updates = [
            (key[3:], vec)
            for key, vec in vectors.items()
            if key.startswith("pg:")
            and isinstance(vec, list)
            and len(vec) == EmbeddingService.TARGET_DIMENSION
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
                if (
                    isinstance(vec, list)
                    and len(vec) == EmbeddingService.TARGET_DIMENSION
                ):
                    chunk.embedding = vec
                    updated_vs += 1
                    changed_vs = True
            if changed_vs:
                vs._save_to_disk()

        try:
            from ..api import _broadcast_cefr_content_updated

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


@shared_task(
    name="apps.activities.tasks.hermes_autonomous_cefr_review_task",
    soft_time_limit=420,
    time_limit=480,
    acks_late=True,
    reject_on_worker_lost=True,
)
def hermes_autonomous_cefr_review_task(
    trigger: str = "periodic",
    schedule_id: str | None = None,
    max_groups: int = 5,
    max_simulations: int = 5,
):
    """
    Revisor autônomo do Taty's Agent (Hermes) para CEFR Materials gerados nos agendamentos.
    Audita qualidade pedagógica (alinhamento CEFR, inglês natural, distratores, imagens),
    corrige problemas automaticamente e NUNCA sobrescreve edições manuais de professores/programadores.
    """
    try:
        from shared.hermes_autonomous_reviewer import HermesAutonomousCEFRReviewer

        if (
            trigger == "periodic"
            and not HermesAutonomousCEFRReviewer.is_proactive_enabled_globally()
        ):
            return {
                "success": True,
                "skipped": True,
                "reason": "proactive_cefr_review_disabled",
            }

        return HermesAutonomousCEFRReviewer.review_recent_cefr_materials(
            trigger=trigger,
            schedule_id=schedule_id,
            max_groups=max_groups,
            max_simulations=max_simulations,
        )
    except Exception as exc:
        logger.error(
            f"[Hermes Auto-Review] Erro na revisão autônoma CEFR: {exc}", exc_info=True
        )
        return {"success": False, "error": str(exc)}
    finally:
        try:
            from django.db import close_old_connections

            close_old_connections()
        except Exception:
            pass


@shared_task(
    name="apps.activities.tasks.run_cefr_schedules_task",
    soft_time_limit=420,
    time_limit=480,
    acks_late=True,
    reject_on_worker_lost=True,
)
def run_cefr_schedules_task():
    """
    Tarefa periódica que checa e executa os agendamentos ativos de geração de materiais CEFR.
    """
    try:
        from ..services.cefr_generator import CEFRGeneratorService

        logger.info(
            "[CEFR Scheduler] Executando verificação periódica de agendamentos..."
        )
        res = CEFRGeneratorService.check_and_run_schedules(force=False)
        return res
    except Exception as e:
        logger.error(
            f"[CEFR Scheduler] Erro ao executar agendamentos CEFR: {e}", exc_info=True
        )
        return {"success": False, "error": str(e)}
    finally:
        try:
            from django.db import close_old_connections

            close_old_connections()
        except Exception:
            pass
