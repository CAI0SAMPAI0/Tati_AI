import os
import json
import logging
import threading
import uuid
from typing import List, Optional, Dict, Any, Tuple
from django.conf import settings
from .models import DocumentChunk
from .embeddings import EmbeddingService

logger = logging.getLogger(__name__)


class VectorStore:
    """
    Banco Vetorial e Gerenciador de Índices para RAG da Teacher Tatiana.
    - Indexação semântica com suporte a busca híbrida (vetorial + palavras-chave).
    - Persistência automática em disco no diretório MEDIA_ROOT/rag_index/.
    - Filtragem flexível por metadados (curso, título, categoria).
    """

    def __init__(
        self,
        index_name: str = "tati_course_materials",
        embedding_service: Optional[EmbeddingService] = None,
    ):
        self.index_name = index_name
        self.embedding_service = embedding_service or EmbeddingService()
        self.chunks: List[DocumentChunk] = []
        self._io_lock = threading.RLock()

        try:
            media_root = (
                getattr(settings, "MEDIA_ROOT", "/app/media")
                if settings.configured
                else "media"
            )
        except Exception:
            media_root = os.getenv("MEDIA_ROOT", "media")

        self.storage_dir = os.path.join(media_root, "rag_index")
        self.storage_file = os.path.join(self.storage_dir, f"{self.index_name}.json")
        self._load_from_disk()

    def add_chunks(self, chunks: List[DocumentChunk]):
        """Calcula embeddings faltantes e adiciona os chunks ao índice com escrita atômica."""
        with self._io_lock:
            for c in chunks:
                if not c.embedding:
                    c.embedding = self.embedding_service.get_embedding(c.text)
                self.chunks.append(c)

            self._save_to_disk()
            logger.info(
                f"[VectorStore] {len(chunks)} chunks adicionados. Total no índice: {len(self.chunks)}."
            )

    _pgvector_ready: Optional[bool] = None

    @classmethod
    def ensure_pgvector_ready(cls) -> bool:
        """
        Garante (uma única vez por processo) que a coluna `embedding vector(384)` e o índice HNSW
        existam na tabela `rag_chunks` quando rodando em PostgreSQL + pgvector.
        """
        if cls._pgvector_ready is not None:
            return cls._pgvector_ready
        try:
            from django.db import connection

            if connection.vendor != "postgresql":
                cls._pgvector_ready = False
                return False

            with connection.cursor() as cur:
                cur.execute("CREATE EXTENSION IF NOT EXISTS vector")
                cur.execute("""
                    SELECT 1 FROM information_schema.tables
                    WHERE table_name = 'rag_chunks'
                    """)
                if not cur.fetchone():
                    return False
                cur.execute(
                    "ALTER TABLE rag_chunks ADD COLUMN IF NOT EXISTS embedding vector(384)"
                )
                try:
                    cur.execute(
                        "CREATE INDEX IF NOT EXISTS rag_chunks_embedding_hnsw_idx "
                        "ON rag_chunks USING hnsw (embedding vector_cosine_ops)"
                    )
                except Exception:
                    pass
            cls._pgvector_ready = True
            return True
        except Exception as exc:
            logger.debug(
                f"[VectorStore] pgvector indisponível (usando fallback JSON): {exc}"
            )
            cls._pgvector_ready = False
            return False

    def upsert_material_chunks_to_db(
        self, material, chunks: List[DocumentChunk]
    ) -> int:
        """
        Substitui os chunks de um `RagMaterial` diretamente na tabela `rag_chunks`
        (com coluna `vector(384)` no PostgreSQL pgvector), mantendo consumo de RAM próximo de zero
        mesmo com milhares de páginas do Google Drive.
        """
        from django.db import connection
        from apps.dashboard.models import RagChunk

        RagChunk.objects.filter(material=material).delete()
        if not chunks:
            return 0

        use_pgvector = self.ensure_pgvector_ready()
        rows_to_create: List[RagChunk] = []
        pg_updates: List[Tuple[str, str]] = []

        for idx, c in enumerate(chunks):
            vec = c.embedding or self.embedding_service.get_embedding(c.text)
            meta = dict(c.metadata) if isinstance(c.metadata, dict) else {}
            meta["material_id"] = str(material.id)
            row = RagChunk(
                material=material,
                title=(c.title or material.title)[:255],
                source=(c.source or material.source_identifier or str(material.id))[
                    :512
                ],
                doc_type=(c.doc_type or "pdf")[:32],
                page=c.page,
                chunk_index=idx,
                text=c.text,
                metadata=meta,
                embedding_json=None if use_pgvector else vec,
            )
            rows_to_create.append(row)
            if use_pgvector:
                pg_updates.append((EmbeddingService.format_pgvector(vec), str(row.id)))

        RagChunk.objects.bulk_create(rows_to_create, batch_size=250)

        if use_pgvector and pg_updates:
            try:
                with connection.cursor() as cur:
                    try:
                        from psycopg2.extras import execute_values

                        # Bulk UPDATE em lote (1 round-trip SQL por 200 chunks — até 100x mais rápido)
                        for i in range(0, len(pg_updates), 200):
                            batch = [
                                (rid, vec_str)
                                for vec_str, rid in pg_updates[i : i + 200]
                            ]
                            execute_values(
                                cur,
                                """
                                UPDATE rag_chunks AS rc
                                SET embedding = v.emb::vector
                                FROM (VALUES %s) AS v(id, emb)
                                WHERE rc.id = v.id::uuid
                                """,
                                batch,
                                page_size=200,
                            )
                    except ImportError:
                        for i in range(0, len(pg_updates), 200):
                            batch = pg_updates[i : i + 200]
                            cur.executemany(
                                "UPDATE rag_chunks SET embedding = %s::vector WHERE id = %s::uuid",
                                batch,
                            )
            except Exception as exc:
                logger.warning(
                    f"[VectorStore] Falha ao gravar pgvector em rag_chunks: {exc}"
                )

        logger.info(
            f"[VectorStore] {len(rows_to_create)} chunks persistidos em rag_chunks "
            f"(pgvector={use_pgvector}) para '{material.title}'."
        )
        return len(rows_to_create)

    def _search_db_chunks(
        self,
        query: str,
        query_vector: List[float],
        query_words_set: set,
        top_k: int,
        score_threshold: float,
        filter_metadata: Optional[Dict[str, Any]] = None,
    ) -> List[Tuple[DocumentChunk, float]]:
        """
        Busca chunks ativos armazenados em `rag_chunks` (via distância de cosseno nativa
        pgvector no PostgreSQL ou fallback rápido em SQLite/testes), preservando `page` exata.
        """
        import re
        from django.db import connection

        candidates: List[Tuple[DocumentChunk, float]] = []
        try:
            use_pgvector = self.ensure_pgvector_ready()
            if use_pgvector and connection.vendor == "postgresql":
                vec_lit = EmbeddingService.format_pgvector(query_vector)
                limit = max(top_k * 6, 24)
                with connection.cursor() as cur:
                    cur.execute(
                        """
                        SELECT c.id, c.title, c.source, c.doc_type, c.page, c.text, c.metadata,
                               m.id AS material_id, m.source AS rag_source,
                               1 - (c.embedding <=> %s::vector) AS cos_sim
                        FROM rag_chunks c
                        INNER JOIN rag_materials m ON m.id = c.material_id
                        WHERE m.is_active = TRUE AND c.embedding IS NOT NULL
                        ORDER BY c.embedding <=> %s::vector ASC
                        LIMIT %s
                        """,
                        [vec_lit, vec_lit, limit],
                    )
                    rows = cur.fetchall()

                for row in rows:
                    (
                        cid,
                        title,
                        source,
                        doc_type,
                        page,
                        text,
                        meta,
                        mid,
                        rag_src,
                        cos_sim,
                    ) = row
                    meta_dict = dict(meta) if isinstance(meta, dict) else {}
                    meta_dict.setdefault("material_id", str(mid))
                    meta_dict.setdefault("rag_source", rag_src)
                    chunk = DocumentChunk(
                        id=str(cid),
                        text=text or "",
                        source=source or "",
                        title=title or "",
                        doc_type=doc_type or "pdf",
                        page=page,
                        metadata=meta_dict,
                    )
                    if filter_metadata and not all(
                        chunk.metadata.get(k) == v or getattr(chunk, k, None) == v
                        for k, v in filter_metadata.items()
                    ):
                        continue
                    chunk_tokens = set(
                        re.findall(r"[a-zA-ZÀ-ÿ0-9]+", chunk.text.lower())
                    )
                    lex_sim = (
                        len(query_words_set.intersection(chunk_tokens))
                        / max(len(query_words_set), 1)
                        if query_words_set
                        else 0.0
                    )
                    hybrid = (max(0.0, float(cos_sim or 0.0)) * 0.60) + (lex_sim * 0.40)
                    if hybrid >= score_threshold:
                        candidates.append((chunk, hybrid))
                return candidates

            # Fallback portátil (SQLite em testes ou Postgres sem pgvector)
            from apps.dashboard.models import RagChunk

            qs = RagChunk.objects.filter(material__is_active=True).select_related(
                "material"
            )
            for rc in qs.iterator(chunk_size=250):
                meta_dict = dict(rc.metadata) if isinstance(rc.metadata, dict) else {}
                meta_dict.setdefault("material_id", str(rc.material_id))
                meta_dict.setdefault("rag_source", rc.material.source)
                chunk = DocumentChunk(
                    id=str(rc.id),
                    text=rc.text or "",
                    source=rc.source or "",
                    title=rc.title or "",
                    doc_type=rc.doc_type or "pdf",
                    page=rc.page,
                    metadata=meta_dict,
                )
                if filter_metadata and not all(
                    chunk.metadata.get(k) == v or getattr(chunk, k, None) == v
                    for k, v in filter_metadata.items()
                ):
                    continue
                cos_sim = (
                    self.embedding_service.cosine_similarity(
                        query_vector, rc.embedding_json
                    )
                    if isinstance(rc.embedding_json, list) and rc.embedding_json
                    else 0.0
                )
                chunk_tokens = set(re.findall(r"[a-zA-ZÀ-ÿ0-9]+", chunk.text.lower()))
                lex_sim = (
                    len(query_words_set.intersection(chunk_tokens))
                    / max(len(query_words_set), 1)
                    if query_words_set
                    else 0.0
                )
                hybrid = (cos_sim * 0.60) + (lex_sim * 0.40)
                if hybrid >= score_threshold:
                    candidates.append((chunk, hybrid))
        except Exception as exc:
            logger.debug(f"[VectorStore] Busca em rag_chunks ignorada: {exc}")

        return candidates

    def count_total_active_chunks(self) -> int:
        """Retorna total combinado de chunks ativos (memória + tabela rag_chunks)."""
        mem_count = len(self.chunks)
        try:
            from apps.dashboard.models import RagChunk

            db_count = RagChunk.objects.filter(material__is_active=True).count()
            return mem_count + db_count
        except Exception:
            return mem_count

    def search(
        self,
        query: str,
        top_k: int = 4,
        score_threshold: float = 0.20,
        filter_metadata: Optional[Dict[str, Any]] = None,
    ) -> List[Tuple[DocumentChunk, float]]:
        """
        Executa busca híbrida (similaridade de cosseno vetorial + overlap léxico refinado)
        combinando chunks em memória e chunks persistidos em `rag_chunks` (pgvector/DB).
        Retorna lista de tuplas (DocumentChunk, score) ordenada por relevância decrescente.
        """
        import re

        if not query.strip():
            return []

        stopwords = {
            "o",
            "a",
            "os",
            "as",
            "um",
            "uma",
            "de",
            "do",
            "da",
            "dos",
            "das",
            "em",
            "no",
            "na",
            "nos",
            "nas",
            "por",
            "para",
            "com",
            "como",
            "que",
            "e",
            "é",
            "se",
            "qual",
            "quais",
            "quando",
            "onde",
            "você",
            "posso",
            "dizer",
            "significa",
            "the",
            "an",
            "at",
            "to",
            "for",
            "of",
            "and",
            "is",
            "are",
        }

        query_vector = self.embedding_service.get_embedding(query)
        raw_tokens = re.findall(r"[a-zA-ZÀ-ÿ0-9]+", query.lower())
        query_words = [w for w in raw_tokens if w not in stopwords]
        if not query_words:
            query_words = raw_tokens

        query_words_set = set(query_words)
        scored_results: List[Tuple[DocumentChunk, float]] = []

        for chunk in self.chunks:
            if filter_metadata:
                match = True
                for k, v in filter_metadata.items():
                    if chunk.metadata.get(k) != v and getattr(chunk, k, None) != v:
                        match = False
                        break
                if not match:
                    continue

            if chunk.embedding:
                cos_sim = self.embedding_service.cosine_similarity(
                    query_vector, chunk.embedding
                )
            else:
                cos_sim = 0.0

            chunk_tokens = set(re.findall(r"[a-zA-ZÀ-ÿ0-9]+", chunk.text.lower()))
            intersection = query_words_set.intersection(chunk_tokens)
            lex_sim = (
                len(intersection) / max(len(query_words_set), 1)
                if query_words_set
                else 0.0
            )

            hybrid_score = (cos_sim * 0.60) + (lex_sim * 0.40)

            if hybrid_score >= score_threshold:
                scored_results.append((chunk, hybrid_score))

        # Combina resultados de chunks persistidos no banco (pgvector / Google Drive / uploads)
        db_hits = self._search_db_chunks(
            query=query,
            query_vector=query_vector,
            query_words_set=query_words_set,
            top_k=top_k,
            score_threshold=score_threshold,
            filter_metadata=filter_metadata,
        )
        scored_results.extend(db_hits)

        # Ordena decrescente e deduplica por (title, page, início do texto)
        scored_results.sort(key=lambda x: x[1], reverse=True)
        unique_results: List[Tuple[DocumentChunk, float]] = []
        seen_keys = set()
        for ch, sc in scored_results:
            dedup_key = (ch.title, ch.page, (ch.text or "")[:120])
            if dedup_key in seen_keys:
                continue
            seen_keys.add(dedup_key)
            unique_results.append((ch, sc))
            if len(unique_results) >= top_k:
                break

        return unique_results

    def _save_to_disk(self):
        """Persiste o índice no disco de forma atômica (temp file + os.replace) segura para multi-thread/multi-worker."""
        tmp_path = f"{self.storage_file}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
        with self._io_lock:
            try:
                os.makedirs(self.storage_dir, exist_ok=True)
                data = [
                    {
                        **c.to_dict(),
                        "embedding": c.embedding,
                    }
                    for c in list(self.chunks)
                ]
                with open(tmp_path, "w", encoding="utf-8") as f:
                    json.dump(data, f, ensure_ascii=False)
                os.replace(tmp_path, self.storage_file)
            except Exception as e:
                try:
                    if os.path.exists(tmp_path):
                        os.remove(tmp_path)
                except OSError:
                    pass
                logger.warning(f"[VectorStore] Falha ao persistir índice em disco: {e}")

    def _load_from_disk(self):
        """Carrega índice pré-existente do disco."""
        if not os.path.exists(self.storage_file):
            return

        try:
            with open(self.storage_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            self.chunks = [DocumentChunk.from_dict(d) for d in data]
            logger.info(
                f"[VectorStore] {len(self.chunks)} chunks carregados de {self.storage_file}."
            )
        except Exception as e:
            logger.warning(f"[VectorStore] Falha ao carregar índice do disco: {e}")

    def remove_chunks(
        self,
        material_id: Optional[str] = None,
        source: Optional[str] = None,
    ) -> int:
        """
        Remove chunks associados a um material específico (por material_id em metadata ou por source)
        e persiste o índice atualizado em disco.
        """
        if not material_id and not source:
            return 0

        target_mid = str(material_id).strip() if material_id else None
        target_src = str(source).strip() if source else None

        with self._io_lock:
            before = len(self.chunks)
            kept: List[DocumentChunk] = []
            for c in self.chunks:
                meta = c.metadata if isinstance(c.metadata, dict) else {}
                matches_mid = bool(
                    target_mid and str(meta.get("material_id") or "") == target_mid
                )
                matches_src = bool(
                    target_src
                    and (
                        c.source == target_src
                        or str(meta.get("source_identifier") or "") == target_src
                    )
                )
                if matches_mid or matches_src:
                    continue
                kept.append(c)

            removed = before - len(kept)
            if removed > 0:
                self.chunks = kept
                self._save_to_disk()
                logger.info(
                    f"[VectorStore] {removed} chunks removidos (material_id={target_mid}, source={target_src}). "
                    f"Restantes no índice: {len(self.chunks)}."
                )
            return removed

    def count_chunks(
        self,
        material_id: Optional[str] = None,
        source: Optional[str] = None,
    ) -> int:
        """Conta quantos chunks estão atualmente indexados para um material ou source."""
        target_mid = str(material_id).strip() if material_id else None
        target_src = str(source).strip() if source else None
        count = 0
        for c in self.chunks:
            meta = c.metadata if isinstance(c.metadata, dict) else {}
            if target_mid and str(meta.get("material_id") or "") == target_mid:
                count += 1
            elif target_src and (
                c.source == target_src
                or str(meta.get("source_identifier") or "") == target_src
            ):
                count += 1
        return count

    def list_indexed_sources(self) -> List[Dict[str, Any]]:
        """
        Agrupa os chunks existentes no VectorStore por source, permitindo descobrir
        materiais já vetorizados (incluindo os materiais curriculares fundamentais).
        """
        grouped: Dict[str, Dict[str, Any]] = {}
        for c in self.chunks:
            src_key = (c.source or c.title or c.id or "unknown").strip()
            entry = grouped.get(src_key)
            if entry is None:
                meta = dict(c.metadata) if isinstance(c.metadata, dict) else {}
                grouped[src_key] = {
                    "source": src_key,
                    "title": c.title or os.path.basename(src_key) or src_key,
                    "doc_type": c.doc_type or "md",
                    "author": c.author or "Teacher Tatiana Duarte",
                    "chunk_count": 1,
                    "total_chars": len(c.text or ""),
                    "metadata": meta,
                }
            else:
                entry["chunk_count"] += 1
                entry["total_chars"] += len(c.text or "")
        return list(grouped.values())

    def clear(self):
        """Limpa o índice em memória e no disco."""
        self.chunks.clear()
        if os.path.exists(self.storage_file):
            try:
                os.remove(self.storage_file)
            except Exception:
                pass
