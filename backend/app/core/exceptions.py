"""Application exception hierarchy and FastAPI handlers."""

from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse


class DevSageError(Exception):
    """Base application error."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "internal_error",
        status_code: int = status.HTTP_500_INTERNAL_SERVER_ERROR,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.status_code = status_code


class ConfigurationError(DevSageError):
    """Raised when required service configuration is missing or invalid."""

    def __init__(self, message: str) -> None:
        super().__init__(
            message,
            code="configuration_error",
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        )


class AuthenticationError(DevSageError):
    """Raised when authentication credentials or tokens are invalid."""

    def __init__(self, message: str = "Invalid authentication credentials") -> None:
        super().__init__(
            message,
            code="authentication_error",
            status_code=status.HTTP_401_UNAUTHORIZED,
        )


class AuthorizationError(DevSageError):
    """Raised when an authenticated user lacks permission for a resource."""

    def __init__(self, message: str = "You do not have access to this resource") -> None:
        super().__init__(
            message,
            code="authorization_error",
            status_code=status.HTTP_403_FORBIDDEN,
        )


class NotFoundError(DevSageError):
    """Raised when a requested resource does not exist."""

    def __init__(self, message: str = "Resource not found") -> None:
        super().__init__(
            message,
            code="not_found",
            status_code=status.HTTP_404_NOT_FOUND,
        )


class ConflictError(DevSageError):
    """Raised when a resource already exists or conflicts with current state."""

    def __init__(self, message: str = "Resource conflict") -> None:
        super().__init__(
            message,
            code="conflict",
            status_code=status.HTTP_409_CONFLICT,
        )


class ValidationError(DevSageError):
    """Raised when domain validation fails."""

    def __init__(self, message: str) -> None:
        super().__init__(
            message,
            code="validation_error",
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        )


class ExternalServiceError(DevSageError):
    """Raised when an upstream service (e.g., GitHub API) fails."""

    def __init__(self, message: str, *, status_code: int = status.HTTP_502_BAD_GATEWAY) -> None:
        super().__init__(
            message,
            code="external_service_error",
            status_code=status_code,
        )


def register_exception_handlers(app: FastAPI) -> None:
    """Attach structured JSON exception handlers to the FastAPI app."""

    @app.exception_handler(DevSageError)
    async def handle_devsage_error(_request: Request, exc: DevSageError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error": {
                    "code": exc.code,
                    "message": exc.message,
                }
            },
        )
