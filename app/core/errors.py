from __future__ import annotations

import logging
import uuid

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.services.appointment_service import ServiceError

logger = logging.getLogger("smartmeet")


def error_response(status_code: int, code: str, message: str, details=None, request_id: str | None = None) -> JSONResponse:
    payload = {"code": code, "message": message}
    if details is not None:
        payload["details"] = details
    if request_id:
        payload["request_id"] = request_id
    return JSONResponse(status_code=status_code, content={"detail": payload})


def register_exception_handlers(app: FastAPI) -> None:
    @app.middleware("http")
    async def add_request_id(request: Request, call_next):
        request_id = request.headers.get("X-Request-Id") or str(uuid.uuid4())
        request.state.request_id = request_id
        response = await call_next(request)
        response.headers["X-Request-Id"] = request_id
        return response

    @app.exception_handler(ServiceError)
    async def service_error_handler(request: Request, exc: ServiceError):
        return error_response(exc.status_code, exc.code, exc.message, request_id=getattr(request.state, "request_id", None))

    @app.exception_handler(RequestValidationError)
    async def validation_handler(request: Request, exc: RequestValidationError):
        errors = []
        for e in exc.errors():
            errors.append(
                {
                    "field": ".".join(str(p) for p in e.get("loc", [])),
                    "message": e.get("msg"),
                }
            )
        return error_response(422, "validation_error", "Invalid request", details=errors, request_id=getattr(request.state, "request_id", None))

    @app.exception_handler(StarletteHTTPException)
    async def http_exception_handler(request: Request, exc: StarletteHTTPException):
        detail = exc.detail
        if isinstance(detail, dict):
            return JSONResponse(status_code=exc.status_code, content={"detail": detail})
        code = "http_error"
        if exc.status_code == 401:
            code = "unauthorized"
        elif exc.status_code == 403:
            code = "forbidden"
        elif exc.status_code == 404:
            code = "not_found"
        elif exc.status_code == 405:
            code = "method_not_allowed"
        return error_response(exc.status_code, code, str(detail), request_id=getattr(request.state, "request_id", None))

    @app.exception_handler(Exception)
    async def unexpected_handler(request: Request, exc: Exception):
        logger.exception("Unhandled exception during request", extra={"request_id": getattr(request.state, "request_id", None)})
        return error_response(
            500,
            "internal_error",
            "An unexpected error occurred",
            request_id=getattr(request.state, "request_id", None),
        )
