from .routers import dashboard_router

# Importa módulos de domínio para registrar todas as rotas no dashboard_router
from . import overview as _overview  # noqa: F401
from . import students as _students  # noqa: F401
from . import trails as _trails  # noqa: F401
from . import content as _content  # noqa: F401
from . import whatsapp as _whatsapp  # noqa: F401
from . import exams as _exams  # noqa: F401
from . import config as _config  # noqa: F401
from . import hermes as _hermes  # noqa: F401
from . import rag_materials as _rag_materials  # noqa: F401

# Retrocompatibilidade com testes e helpers importados diretamente de apps.dashboard.api
from .overview import _inspect_celery_live
from ..permissions import (
    HttpRequest,
    require_programmer_user,
    require_staff_user,
    require_strict_programador_user,
)

__all__ = [
    "dashboard_router",
    "_inspect_celery_live",
    "HttpRequest",
    "require_staff_user",
    "require_programmer_user",
    "require_strict_programador_user",
]
