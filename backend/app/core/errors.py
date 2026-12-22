import json
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.request_id import request_id_var


class AppError(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        status_code: int = 400,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details or {}


class Unauthorized(AppError):
    def __init__(self) -> None:
        super().__init__("unauthorized", "Authentication required", 401)


class Forbidden(AppError):
    def __init__(self) -> None:
        super().__init__("forbidden", "Not allowed", 403)


class NotFound(AppError):
    def __init__(self, resource: str) -> None:
        super().__init__("not_found", f"{resource} not found", 404)


class Conflict(AppError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(code, message, 409)


class RateLimited(AppError):
    def __init__(self) -> None:
        super().__init__("rate_limited", "Too many requests", 429)


def error_body(code: str, message: str, details: dict[str, Any], request_id: str) -> bytes:
    payload = {
        "error": {"code": code, "message": message, "details": details, "request_id": request_id}
    }
    return json.dumps(payload).encode()


def _response(status: int, code: str, message: str, details: dict[str, Any]) -> JSONResponse:
    return JSONResponse(
        status_code=status,
        content=json.loads(error_body(code, message, details, request_id_var.get())),
    )


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def _app_error(_: Request, exc: AppError) -> JSONResponse:
        return _response(exc.status_code, exc.code, exc.message, exc.details)

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError) -> JSONResponse:
        errors = json.loads(json.dumps(exc.errors(), default=str))
        return _response(422, "validation_error", "Invalid request", {"errors": errors})

    @app.exception_handler(StarletteHTTPException)
    async def _http(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = "not_found" if exc.status_code == 404 else "http_error"
        return _response(exc.status_code, code, str(exc.detail), {})
