from apps.dashboard.services.rag_sync import ExistingMaterialsSyncService
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Varre e cadastra automaticamente todos os materiais existentes (Drive, CEFR, Local) na tabela de gestão RAG."

    def handle(self, *args, **options):
        self.stdout.write(
            "Iniciando varredura de materiais existentes no RAG..."
        )
        result = ExistingMaterialsSyncService.sync_all()
        self.stdout.write(
            self.style.SUCCESS(
                f"Sucesso! {result['imported_count']} materiais novos importados para a base de gestão."
            )
        )
