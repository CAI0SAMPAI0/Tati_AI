import os
from django.conf import settings
from apps.dashboard.models import RagMaterial, RagMaterialSource
from apps.activities.models import Module


class ExistingMaterialsSyncService:

    @staticmethod
    def sync_all():
        count_imported = 0

        # 1. Sync existing CEFR modules/flashcard decks
        for mod in Module.objects.all():
            material, created = RagMaterial.objects.get_or_create(
                source_identifier=str(mod.id),
                defaults={
                    "title": f"Módulo CEFR: {mod.title}",
                    "source": RagMaterialSource.CEFR,
                    "file_url": "",
                    "chunk_count": (
                        len(mod.flashcards)
                        if isinstance(mod.flashcards, list)
                        else 0
                    ),
                    "metadata_info": {
                        "level": mod.level,
                        "description": mod.description,
                    },
                },
            )
            if created:
                count_imported += 1

        # 2. Sync Google Drive mirror / local RAG files
        drive_mirror_path = getattr(
            settings,
            "RAG_DRIVE_MIRROR_PATH",
            "/root/repos/Tati_AI/backend/data/drive_mirror",
        )
        if os.path.exists(drive_mirror_path):
            for root, dirs, files in os.walk(drive_mirror_path):
                for file in files:
                    if file.endswith((".pdf", ".txt", ".docx", ".md")):
                        file_path = os.path.join(root, file)
                        rel_path = os.path.relpath(file_path, drive_mirror_path)
                        file_size = os.path.getsize(file_path)

                        material, created = RagMaterial.objects.get_or_create(
                            source_identifier=rel_path,
                            defaults={
                                "title": file,
                                "source": RagMaterialSource.GOOGLE_DRIVE,
                                "file_url": f"/media/drive/{rel_path}",
                                "file_size": file_size,
                                "chunk_count": 10,
                                "metadata_info": {"path": file_path},
                            },
                        )
                        if created:
                            count_imported += 1

        return {"imported_count": count_imported, "status": "success"}
