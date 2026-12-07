from .generator import DocumentGeneratorMixin, get_media_docs_dir
from .reader import DocumentReaderMixin


class DocumentService(DocumentReaderMixin, DocumentGeneratorMixin):
    """
    Fachada unificada para leitura e geração de documentos pedagógicos (PDF, DOCX, PPTX, imagens).
    """


__all__ = [
    "DocumentService",
    "DocumentReaderMixin",
    "DocumentGeneratorMixin",
    "get_media_docs_dir",
]
