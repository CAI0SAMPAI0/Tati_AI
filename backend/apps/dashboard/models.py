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
    )
    source_identifier = models.CharField(max_length=512, blank=True, null=True)
    file_url = models.URLField(blank=True, null=True)
    file_size = models.IntegerField(default=0)
    chunk_count = models.IntegerField(default=0)
    metadata_info = models.JSONField(default=dict, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "rag_materials"
        ordering = ["-created_at"]

    def __str__(self):
        return f"[{self.source}] {self.title}"
