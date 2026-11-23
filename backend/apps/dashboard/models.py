import uuid
from django.db import models


class RagMaterialSource(models.TextChoices):
    CEFR = "CEFR", "CEFR Curriculum & Activity"
    GOOGLE_DRIVE = "GOOGLE_DRIVE", "Google Drive"
    NOTION = "NOTION", "Notion Workspace"
    LOCAL_UPLOAD = "LOCAL_UPLOAD", "Upload Local"


class RagMaterial(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    title = models.CharField(max_length=255)
    source = models.CharField(
        max_length=50,
        choices=RagMaterialSource.choices,
        default=RagMaterialSource.LOCAL_UPLOAD,
        db_index=True,
    )
    source_identifier = models.CharField(
        max_length=512,
        blank=True,
        null=True,
        db_index=True,
    )
    file_url = models.CharField(max_length=1000, blank=True, null=True)
    file_size = models.BigIntegerField(default=0)
    chunk_count = models.IntegerField(default=0)
    metadata_info = models.JSONField(default=dict, blank=True)
    is_active = models.BooleanField(default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "rag_materials"
        ordering = ["-created_at"]

    def __str__(self):
        return f"[{self.source}] {self.title}"


class RagChunk(models.Model):
    """
    Chunks vetorizados persistidos no banco de dados (com suporte nativo a pgvector vector(384)
    no PostgreSQL 18 e fallback JSON em SQLite/testes). Permite indexar acervos grandes
    (ex.: 20 GB no Google Drive) sem estourar a RAM dos workers, preservando a página exata do PDF.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    material = models.ForeignKey(
        RagMaterial,
        on_delete=models.CASCADE,
        related_name="chunks",
    )
    title = models.CharField(max_length=255)
    source = models.CharField(max_length=512, db_index=True)
    doc_type = models.CharField(max_length=32, default="pdf")
    page = models.IntegerField(null=True, blank=True, db_index=True)
    chunk_index = models.IntegerField(default=0)
    text = models.TextField()
    metadata = models.JSONField(default=dict, blank=True)
    embedding_json = models.JSONField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "rag_chunks"
        ordering = ["material", "page", "chunk_index"]
        indexes = [
            models.Index(fields=["material", "page"]),
            models.Index(fields=["material", "chunk_index"]),
        ]

    def __str__(self):
        page_label = f" p.{self.page}" if self.page else ""
        return f"{self.title}{page_label} (#{self.chunk_index})"


class RagDriveConfig(models.Model):
    """
    Configuração persistente da pasta do Google Drive conectada ao RAG
    (URL/ID da pasta raiz, subpastas selecionadas e resumo da última sincronização).
    """

    id = models.CharField(primary_key=True, max_length=64, default="default")
    folder_id = models.CharField(
        max_length=255,
        default="11V1PBdnTc51UC2giYb8kUwKuzgpodlMY",
    )
    folder_url = models.CharField(
        max_length=1000,
        blank=True,
        default="https://drive.google.com/drive/folders/11V1PBdnTc51UC2giYb8kUwKuzgpodlMY?usp=sharing",
    )
    selected_folder_ids = models.JSONField(default=list, blank=True)
    cached_subfolders = models.JSONField(default=list, blank=True)
    last_synced_at = models.DateTimeField(null=True, blank=True)
    last_sync_summary = models.JSONField(default=dict, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "rag_drive_config"

    def __str__(self):
        return f"DriveConfig({self.folder_id})"
