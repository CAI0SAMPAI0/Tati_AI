from typing import Any, Optional


class DomainHttpError(Exception):
    """
    Exceção padronizada para regras de negócio em `services/` que precisam sinalizar
    um código HTTP específico sem acoplar a camada de serviço ao framework web.
    Capturada automaticamente por `app.exceptions.custom_exception_handler`.
    """

    def __init__(
        self,
        status_code: int,
        message: str,
        *,
        code: Optional[str] = None,
        extra: Optional[dict[str, Any]] = None,
    ):
        self.status_code = int(status_code)
        self.message = str(message)
        self.code = code
        self.extra = extra or {}
        super().__init__(self.message)
