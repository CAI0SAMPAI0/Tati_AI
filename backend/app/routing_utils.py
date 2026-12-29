import functools
import re
import uuid
from typing import Any, Callable, Optional

from django.urls import re_path
from rest_framework.routers import SimpleRouter

_CONVERTER_PATTERNS = {
    "str": r"[^/]+",
    "int": r"[0-9]+",
    "slug": r"[-a-zA-Z0-9_]+",
    "uuid": r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",
    "path": r".+",
}
_CONVERTER_CASTERS: dict[str, Callable[[str], Any]] = {
    "int": int,
    "uuid": uuid.UUID,
}
_PARAM_RE = re.compile(
    r"<(?:(?P<converter>[a-zA-Z_]+):)?(?P<name>[a-zA-Z_][a-zA-Z0-9_]*)>"
)


def compat_path(
    route: str, view: Any, kwargs: Optional[dict] = None, name: Optional[str] = None
):
    """
    Constrói um `re_path` equivalente a `django.urls.path`, aceitando opcionalmente
    uma barra final (`/?`) sem provocar redirect 301, e aplicando conversão de tipo
    (`int`, `uuid`) igual aos path converters nativos do Django.

    Exemplos:
        compat_path("", RootView.as_view())              -> r"^$"
        compat_path("health", HealthView.as_view())      -> r"^health/?$"
        compat_path("tasks/<str:task_id>", ...)          -> r"^tasks/(?P<task_id>[^/]+)/?$"
    """
    cleaned = route.strip("/")
    casters: dict[str, Callable[[str], Any]] = {}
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
            if converter in _CONVERTER_CASTERS:
                casters[param_name] = _CONVERTER_CASTERS[converter]
            last_idx = match.end()
        parts.append(re.escape(cleaned[last_idx:]))
        pattern = "^" + "".join(parts) + r"/?$"

    target_view = view
    if casters and callable(view):

        @functools.wraps(view)
        def _typed_view(request, *args, **view_kwargs):
            for param_name, caster in casters.items():
                if param_name in view_kwargs and isinstance(
                    view_kwargs[param_name], str
                ):
                    view_kwargs[param_name] = caster(view_kwargs[param_name])
            return view(request, *args, **view_kwargs)

        target_view = _typed_view

    return re_path(pattern, target_view, kwargs=kwargs, name=name)


class OptionalSlashRouter(SimpleRouter):
    """Router DRF que aceita URLs com ou sem barra final (`/?`)."""

    def __init__(self):
        super().__init__(trailing_slash=True)
        # DRF SimpleRouter converte booleano para '/' ou ''; atribuímos '/?' após super().__init__
        self.trailing_slash = "/?"
