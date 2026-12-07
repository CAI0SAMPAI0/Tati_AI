from .routers import (
    activities_router,
    admin_premium_router,
    catalog_router,
    cefr_admin_router,
    cefr_images_router,
    exams_router,
    flashcard_assets_router,
    grammar_router,
    speech_router,
)

# Importa os módulos de domínio para registrar todos os endpoints nos routers
from . import flashcards as _flashcards  # noqa: F401
from . import media as _media  # noqa: F401
from . import gamification as _gamification  # noqa: F401
from . import submissions as _submissions  # noqa: F401
from . import hub as _hub  # noqa: F401
from . import grammar_speech as _grammar_speech  # noqa: F401
from . import cefr_admin as _cefr_admin  # noqa: F401
from . import exams as _exams  # noqa: F401

# Retrocompatibilidade com testes e integrações que importam helpers diretamente de apps.activities.api
from .cefr_admin import _broadcast_cefr_content_updated
from .hub import get_hub_page
from .media import _is_safe_activity_image_url

__all__ = [
    "activities_router",
    "catalog_router",
    "grammar_router",
    "speech_router",
    "exams_router",
    "flashcard_assets_router",
    "admin_premium_router",
    "cefr_admin_router",
    "cefr_images_router",
    "_broadcast_cefr_content_updated",
    "get_hub_page",
    "_is_safe_activity_image_url",
]
