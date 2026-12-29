from django.core.management.base import BaseCommand
from apps.dashboard.rag import ExistingMaterialsSyncService


class Command(BaseCommand):
    help = "Varre e cadastra automaticamente todos os materiais existentes (VectorStore, CEFR, Drive, Local) na tabela de gestão RAG."

    def handle(self, *args, **options):
        self.stdout.write("Iniciando varredura de materiais existentes no RAG...")
        result = ExistingMaterialsSyncService.sync_all(
            include_notion=False, broadcast=False
        )
        self.stdout.write(
            self.style.SUCCESS(
                f"Sucesso! {result['imported_count']} materiais novos importados e "
                f"{result['updated_count']} atualizados (total indexado: {result['stats']['vector_store_chunks']} chunks)."
            )
        )
