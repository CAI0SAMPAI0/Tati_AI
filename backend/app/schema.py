import re

from drf_spectacular.openapi import AutoSchema
from drf_spectacular.types import OpenApiTypes


class TatiAutoSchema(AutoSchema):
    def get_response_serializers(self):
        # Usa serializer explícito quando definido em @extend_schema ou na view;
        # caso contrário usa objeto JSON genérico sem disparar aviso/erro do drf-spectacular.
        if getattr(self, "_is_explicit_response_defined", None):
            return super().get_response_serializers()
        view_serializer = getattr(self.view, "serializer_class", None)
        if view_serializer is not None or hasattr(self.view, "get_serializer_class"):
            return super().get_response_serializers()
        return OpenApiTypes.OBJECT

    def get_request_serializer(self):
        view_serializer = getattr(self.view, "serializer_class", None)
        if view_serializer is not None or hasattr(self.view, "get_serializer_class"):
            return super().get_request_serializer()
        # Quando o método não tem @extend_schema(request=...), retorna None para não falhar
        return None

    def get_operation_id(self) -> str:
        raw_path = (self.path or "/").strip("/")
        if not raw_path:
            slug = "root"
        else:
            slug = re.sub(r"[^a-zA-Z0-9]+", "_", raw_path).strip("_").lower()
        method = (self.method or "get").lower()
        return f"{method}_{slug}"
