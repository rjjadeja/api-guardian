"""RFC 7807 problem responses."""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DBAPIError, InterfaceError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from starlette.exceptions import HTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

logger = logging.getLogger(__name__)

PROBLEMS: Mapping[str, tuple[int, str]] = {
    "malformed-json": (400, "Malformed JSON"),
    "invalid-credentials": (401, "Invalid credentials"),
    "invalid-token": (401, "Invalid token"),
    "invalid-ingest-key": (401, "Invalid ingestion key"),
    "forbidden": (403, "Forbidden"),
    "key-service-mismatch": (403, "Key belongs to another service"),
    "demo-only": (403, "Only available in the demo workspace"),
    "not-found": (404, "Not found"),
    "conflict": (409, "Conflict"),
    "invalid-transition": (409, "Status change not allowed"),
    "last-admin": (409, "Last administrator"),
    "scenario-running": (409, "A scenario is already running"),
    "scenario-unavailable": (409, "Scenario not available"),
    "payload-too-large": (413, "Payload too large"),
    "too-many-events": (413, "Too many events"),
    "unsupported-media-type": (415, "Unsupported media type"),
    "validation-error": (422, "Validation failed"),
    "no-valid-events": (422, "No valid events"),
    "rate-limited": (429, "Too many requests"),
    "internal-error": (500, "Internal error"),
    "queue-unavailable": (503, "Queue unavailable"),
    "storage-limit": (503, "Storage limit reached"),
    "database-unavailable": (503, "Database unavailable"),
}

TYPE_PREFIX = "https://api-guardian.dev/problems/"


class ProblemError(Exception):
    def __init__(
        self,
        code: str,
        detail: str,
        *,
        errors: Sequence[Mapping[str, str]] | None = None,
        retry_after: int | None = None,
    ) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail
        self.errors = errors
        self.retry_after = retry_after


def not_found(what: str) -> ProblemError:
    return ProblemError("not-found", f"{what} does not exist.")


def problem_response(
    code: str,
    detail: str,
    instance: str,
    *,
    errors: Sequence[Mapping[str, str]] | None = None,
    retry_after: int | None = None,
    status: int | None = None,
) -> JSONResponse:
    default_status, title = PROBLEMS[code]
    body: dict[str, Any] = {
        "type": TYPE_PREFIX + code,
        "title": title,
        "status": status or default_status,
        "detail": detail,
        "instance": instance,
        "code": code,
    }
    if errors:
        body["errors"] = [dict(item) for item in errors]
    headers = {"Retry-After": str(retry_after)} if retry_after is not None else {}
    if body["status"] == 401 and code != "invalid-ingest-key":
        headers["WWW-Authenticate"] = "Bearer"
    return JSONResponse(body, body["status"], headers, media_type="application/problem+json")


def is_connection_problem(error: BaseException) -> bool:
    if isinstance(error, (PoolTimeoutError, OSError)):
        return True
    if isinstance(error, DBAPIError):
        return error.connection_invalidated or isinstance(error, (OperationalError, InterfaceError))
    return False


def validation_errors(error: RequestValidationError) -> list[dict[str, str]]:
    items = []
    for item in error.errors():
        location = [str(part) for part in item["loc"] if part not in ("body", "query", "path", "header")]
        message = str(item["msg"]).removeprefix("Value error, ")
        items.append({"field": ".".join(location) or "body", "message": message})
    return items


def register_problem_handlers(app: FastAPI) -> None:
    @app.exception_handler(ProblemError)
    async def handle_problem(request: Request, error: ProblemError) -> JSONResponse:
        return problem_response(
            error.code, error.detail, request.url.path, errors=error.errors, retry_after=error.retry_after
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation(request: Request, error: RequestValidationError) -> JSONResponse:
        if any(item["type"] == "json_invalid" for item in error.errors()):
            return problem_response("malformed-json", "The body is not valid JSON.", request.url.path)
        return problem_response(
            "validation-error",
            "One or more fields are invalid.",
            request.url.path,
            errors=validation_errors(error),
        )

    @app.exception_handler(HTTPException)
    async def handle_http(request: Request, error: HTTPException) -> JSONResponse:
        if error.status_code == 404:
            return problem_response("not-found", "This address does not exist.", request.url.path)
        code = {400: "malformed-json", 403: "forbidden", 415: "unsupported-media-type"}.get(
            error.status_code, "internal-error" if error.status_code >= 500 else "validation-error"
        )
        response = problem_response(code, str(error.detail), request.url.path, status=error.status_code)
        response.headers.update(error.headers or {})
        return response

    @app.exception_handler(DBAPIError)
    @app.exception_handler(PoolTimeoutError)
    @app.exception_handler(OSError)
    async def handle_database(request: Request, error: Exception) -> JSONResponse:
        if is_connection_problem(error):
            logger.warning("database unavailable", extra={"error": type(error).__name__})
            return problem_response(
                "database-unavailable", "Please try again shortly.", request.url.path, retry_after=5
            )
        return unexpected(request, error)


class UnexpectedErrorMiddleware:
    """Answers errors that nobody handled. A handler of the framework would do so outside of the CORS
    layer, and browsers would report a network failure instead of the error."""

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        started = False

        async def observed(message: Message) -> None:
            nonlocal started
            started = started or message["type"] == "http.response.start"
            await send(message)

        try:
            await self._app(scope, receive, observed)
        except Exception as error:
            if scope["type"] != "http" or started:
                raise
            await unexpected(Request(scope), error)(scope, receive, send)


def unexpected(request: Request, error: Exception) -> JSONResponse:
    logger.error("unhandled error", exc_info=error)
    return problem_response("internal-error", "Something went wrong.", request.url.path)
