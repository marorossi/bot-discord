"""FastAPI application factory for the dashboard and JSON API."""

from __future__ import annotations

import time
from typing import Any, Awaitable, Callable

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.base import BaseHTTPMiddleware

from config import Settings
from core.database import Database
from core.logger import get_logger
from dashboard.auth import (
    AuthorizationService,
    OAuthError,
    OAuthService,
    SessionExpiredError,
)
from dashboard.routes import api, auth, pages

logger = get_logger("dashboard")

_CONTENT_SECURITY_POLICY = "; ".join(
    [
        "default-src 'self'",
        "script-src 'self'",
        "style-src 'self' 'unsafe-inline'",
        "img-src 'self' data: https://cdn.discordapp.com",
        "font-src 'self'",
        "connect-src 'self'",
        "object-src 'none'",
        "base-uri 'self'",
        "form-action 'self'",
        "frame-ancestors 'none'",
    ]
)


class SecurityAndLoggingMiddleware(BaseHTTPMiddleware):
    """Adds security headers and writes privacy-conscious API logs."""

    def __init__(self, app: Any, settings: Settings) -> None:
        super().__init__(app)
        self.settings = settings

    async def dispatch(
        self, request: Request, call_next: Callable[[Request], Awaitable[Any]]
    ) -> Any:
        started = time.perf_counter()
        path = request.url.path
        method = request.method
        try:
            response = await call_next(request)
        except Exception:
            # The global exception handler builds the response; log the path
            # without query parameters because OAuth callbacks contain codes.
            raise

        elapsed_ms = (time.perf_counter() - started) * 1000
        headers = response.headers
        headers.setdefault("X-Content-Type-Options", "nosniff")
        headers.setdefault("X-Frame-Options", "DENY")
        headers.setdefault("Referrer-Policy", "no-referrer")
        headers.setdefault(
            "Permissions-Policy", "camera=(), microphone=(), geolocation=(), payment=()"
        )
        headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        headers.setdefault("Cross-Origin-Resource-Policy", "same-origin")
        headers.setdefault("Content-Security-Policy", _CONTENT_SECURITY_POLICY)
        if self.settings.cookie_secure:
            headers.setdefault(
                "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
            )

        if path.startswith("/api") or path.startswith("/auth") or path == "/":
            headers["Cache-Control"] = "no-store"
            headers.setdefault("Pragma", "no-cache")

        if path.startswith("/api") or path.startswith("/auth"):
            is_mutation = method not in {"GET", "HEAD", "OPTIONS"}
            if is_mutation or path.startswith("/auth"):
                level = 20  # logging.INFO
            else:
                level = 10  # logging.DEBUG
            logger.log(
                level,
                "%s %s -> %s (%.1f ms)",
                method,
                path,
                response.status_code,
                elapsed_ms,
            )
        return response


def create_app(
    settings: Settings,
    db: Database,
    bot: Any,
    *,
    oauth: OAuthService | None = None,
    authorization: AuthorizationService | None = None,
) -> FastAPI:
    """Build the dashboard application.

    ``oauth`` and ``authorization`` can be supplied for tests; production uses
    the real Discord-backed implementations.
    """

    oauth_service = oauth if oauth is not None else OAuthService(settings)
    authorization_service = (
        authorization
        if authorization is not None
        else AuthorizationService(settings, oauth_service, db)
    )

    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        debug=False,
    )
    app.state.settings = settings
    app.state.db = db
    app.state.bot = bot
    app.state.oauth = oauth_service
    app.state.authorization = authorization_service

    static_dir = settings.base_dir / "dashboard" / "static"
    app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")
    app.add_middleware(SecurityAndLoggingMiddleware, settings=settings)

    # ------------------------------------------------------------------
    # Exception handlers
    # ------------------------------------------------------------------
    async def session_expired_handler(
        request: Request, exc: SessionExpiredError
    ) -> JSONResponse:
        response = JSONResponse(
            {"detail": "Your dashboard session has expired. Please sign in again."},
            status_code=401,
        )
        response.delete_cookie(
            key=settings.session_cookie_name,
            path="/",
            secure=settings.cookie_secure,
            httponly=True,
            samesite="lax",
        )
        return response

    async def oauth_error_handler(request: Request, exc: OAuthError) -> JSONResponse:
        return JSONResponse(
            {"detail": str(exc) or "Discord is unavailable right now. Please try again."},
            status_code=502,
        )

    async def validation_error_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        errors: list[dict[str, str]] = []
        raw_errors = exc.errors()
        if isinstance(raw_errors, list):
            for error in raw_errors:
                location = [
                    str(part)
                    for part in error.get("loc", ())
                    if part not in {"body", "query", "path"}
                ]
                field = ".".join(location)
                message = str(error.get("msg", "Invalid value"))
                if message.startswith("Value error, "):
                    message = message[len("Value error, ") :]
                errors.append({"field": field, "message": message})
        if errors:
            first = errors[0]
            label = first["field"].replace("_", " ").strip().title()
            detail = f"{label}: {first['message']}" if label else first["message"]
        else:
            detail = "Invalid request."
        return JSONResponse({"detail": detail, "errors": errors}, status_code=422)

    async def unhandled_error_handler(request: Request, exc: Exception) -> JSONResponse:
        logger.error(
            "Unhandled dashboard error on %s %s: %s",
            request.method,
            request.url.path,
            exc,
            exc_info=(type(exc), exc, exc.__traceback__),
        )
        return JSONResponse(
            {"detail": "An unexpected server error occurred. The error has been logged."},
            status_code=500,
        )

    app.add_exception_handler(SessionExpiredError, session_expired_handler)
    app.add_exception_handler(OAuthError, oauth_error_handler)
    app.add_exception_handler(RequestValidationError, validation_error_handler)
    app.add_exception_handler(Exception, unhandled_error_handler)

    app.include_router(pages.router)
    app.include_router(auth.router)
    app.include_router(api.router)
    return app
