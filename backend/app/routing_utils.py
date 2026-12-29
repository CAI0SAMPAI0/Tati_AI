import re
from typing import Any, Optional

from django.urls import re_path
from rest_framework.routers import SimpleRouter

_CONVERTER_PATTERNS = {
    "str": r"[^/]+",
    "int": r"[0-9]+",
    "slug": r"[-a-zA-Z0-9_]+",
    "uuid": r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",
    "path": r".+",
}
_PARAM_RE = re.compile(
    r"<(?:(?P<converter>[a-zA-Z_]+):)?(?P<name>[a-zA-Z_][a-zA-Z0-9_]*)>"
)


def compat_path(
    route: str, view: Any, kwargs: Optional[dict] = None, name: Optional[str] = None
):
    """
    Constrói um `re_path` equivalente a `django.urls.path`, aceitando opcionalmente
    uma barra final (`/?`) sem provocar redirect 301.

    Exemplos:
        compat_path("", RootView.as_view())              -> r"^$"
        compat_path("health", HealthView.as_view())      -> r"^health/?$"
        compat_path("tasks/<str:task_id>", ...)          -> r"^tasks/(?P<task_id>[^/]+)/?$"
    """
    cleaned = route.strip("/")
    if not cleaned:
        pattern = r"^$"
    else:
        parts: list[str] = []
        last_idx = 0
        for match in _PARAM_RE.finditer(cleaned):
            parts.append(re.escape(cleaned[last_idx : match.start()]))
            converter = match.group("converter") or "str"
            param_name = match.group("name")
            regex_body = _CONVERTER_PATTERNS.get(converter, _CONVERTER_PATTERNS["str"])
            parts.append(f"(?P<{param_name}>{regex_body})")
            last_idx = match.end()
        parts.append(re.escape(cleaned[last_idx:]))
        pattern = "^" + "".join(parts) + r"/?$"

    return re_path(pattern, view, kwargs=kwargs, name=name)


class OptionalSlashRouter(SimpleRouter):
    """Router DRF que aceita URLs com ou sem barra final (`/?`)."""

    def __init__(self):
        super().__init__(trailing_slash=True)
        # DRF SimpleRouter converte booleano para '/' ou ''; atribuímos '/?' após super().__init__
        self.trailing_slash = "/?"
