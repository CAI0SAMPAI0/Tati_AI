import logging
from typing import Any

from django.conf import settings
from django.http import Http404
from rest_framework import status
from rest_framework.exceptions import APIException, ValidationError
from rest_framework.response import Response
from rest_framework.views import exception_handler as drf_default_exception_handler

from shared.exceptions import DomainHttpError

logger = logging.getLogger(__name__)


def _flatten_validation_detail(data: Any) -> str:
    """Extrai a primeira mensagem legível de erros de validação DRF para compatibilidade com `hub-core`."""
    if isinstance(data, str):
        return data
    if isinstance(data, list) and data:
        return _flatten_validation_detail(data[0])
    if isinstance(data, dict):
        if "detail" in data and isinstance(data["detail"], str):
            return data["detail"]
        for field, val in data.items():
            msg = _flatten_validation_detail(val)
            if msg:
                if field in ("non_field_errors", "detail"):
                    return msg
                return f"{field}: {msg}"
    return "Dados inválidos na requisição."


def custom_exception_handler(exc: Exception, context: dict[str, Any]) -> Response:
    request = context.get("request")
    request_path = getattr(request, "path", "") if request is not None else ""

    # 1. Exceções de domínio lançadas por `services/` (substituto neutro de ninja.errors.HttpError)
    if isinstance(exc, DomainHttpError):
        payload: dict[str, Any] = {"detail": exc.message}
        if exc.code:
            payload["code"] = exc.code
        if exc.extra:
            payload.update(exc.extra)
        return Response(payload, status=exc.status_code)

    # 2. Exceções padrão do DRF e Django (400, 401, 403, 404, 405, 429, etc.)
    response = drf_default_exception_handler(exc, context)
    if response is not None:
        if isinstance(exc, ValidationError):
            raw_errors = response.data
            # Se o serializer explicitamente já emitiu {"detail": "..."} único, preserva
            if isinstance(raw_errors, dict) and set(raw_errors.keys()) == {"detail"}:
                detail_val = raw_errors["detail"]
                if isinstance(detail_val, list) and len(detail_val) == 1:
                    response.data = {"detail": str(detail_val[0])}
                elif isinstance(detail_val, str):
                    response.data = {"detail": detail_val}
                else:
                    response.data = {
                        "detail": _flatten_validation_detail(raw_errors),
                        "errors": raw_errors,
                    }
            else:
                response.data = {
                    "detail": _flatten_validation_detail(raw_errors),
                    "errors": raw_errors,
                }
            # Permite que views/serializers que exigem 422 (contrato legado) sinalizem o status
            custom_status = getattr(exc, "status_code_override", None)
            if custom_status:
                response.status_code = int(custom_status)
        elif isinstance(response.data, dict) and "detail" in response.data:
            response.data["detail"] = str(response.data["detail"])
        elif isinstance(response.data, list):
            response.data = {"detail": _flatten_validation_detail(response.data)}
        return response

    if isinstance(exc, Http404):
        return Response(
            {"detail": "Recurso não encontrado."}, status=status.HTTP_404_NOT_FOUND
        )

    if isinstance(exc, APIException):
        return Response({"detail": str(exc.detail)}, status=exc.status_code)

    # 3. Erro interno não tratado (preserva contrato exato de app/api.py legado)
    logger.exception("Erro não tratado em %s: %s", request_path, exc)
    return Response(
        {
            "detail": "Internal Server Error",
            "error": (
                str(exc)
                if getattr(settings, "DEBUG", False)
                else "Erro interno no servidor."
            ),
            "path": request_path,
        },
        status=status.HTTP_500_INTERNAL_SERVER_ERROR,
    )
