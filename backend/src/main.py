"""FastAPI application entrypoint."""

import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from src.services.companion_service import CompanionNotFoundError
from src.api.hardening import BodyLimitMiddleware, SecurityHeadersMiddleware
from src.api.routes.auth import router as auth_router
from src.api.routes.chat import router as chat_router
from src.api.routes.chat_sessions import router as chat_sessions_router
from src.api.routes.companions import router as companions_router
from src.api.routes.health import router as health_router
from src.api.routes.models import router as models_router
from src.api.routes.age_verification import router as age_verification_router
from src.api.routes.memory import router as memory_router
from src.api.routes.usage import router as usage_router
from src.api.routes.billing import router as billing_router
from src.api.routes.account import router as account_router
from src.api.routes.password import router as password_router
from src.api.routes.email_verification import router as email_verification_router
from src.api.routes.legal import router as legal_router
from src.api.routes.safety import router as safety_router
from src.api.routes.personas import router as personas_router
from src.api.routes.personas import shared_router
from src.api.routes.site import router as site_router
from src.config import get_settings
from src.db import dispose_engine


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Release pooled database connections on shutdown.

    Nothing is opened on startup: a well-formed `DATABASE_URL` is validated by
    `Settings` (fail-fast), while actual reachability is a transient condition
    reported by `/health` rather than a reason to refuse to boot.

    Args:
        app: The application being started.

    Yields:
        Control for the lifetime of the application.
    """
    yield
    await dispose_engine()


async def redacted_validation_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    """Return 422 details without echoing the submitted values.

    FastAPI's default response includes each failing field's `input`, which for
    a rejected password reflects the password back to the client (and into any
    proxy or access log that records bodies). Locations and messages are kept.

    Args:
        request: The failing request.
        exc: The validation error.

    Returns:
        A 422 response with `input` and `ctx` removed from every error.
    """
    errors = [{k: v for k, v in err.items() if k not in {"input", "ctx"}} for err in exc.errors()]
    return JSONResponse(status_code=422, content={"detail": jsonable_encoder(errors)})


async def companion_not_found_handler(request: Request, exc: Exception) -> JSONResponse:
    """Answer 404 for a companion that does not exist or is not the user's (one answer, so ids cannot be probed)."""
    return JSONResponse(status_code=404, content={"detail": "Companion not found"})


def create_app() -> FastAPI:
    """Build and configure the FastAPI application.

    Loads `Settings` at call time (i.e. at module import, before uvicorn
    binds a port) so a missing `ANTHROPIC_API_KEY` fails immediately with a
    clear message rather than surfacing as an obscure error on the first
    chat request.

    Returns:
        The configured `FastAPI` app.
    """
    try:
        settings = get_settings()
    except ValidationError as exc:
        sys.stderr.write(
            f"\nFATAL: invalid backend configuration.\n{exc}\n\n"
            "Check backend/.env against backend/.env.example — a required "
            "setting (ANTHROPIC_API_KEY, DATABASE_URL) is missing or "
            "malformed.\n\n"
        )
        raise

    if settings.billing_provider == "dev_stub":
        sys.stderr.write("WARNING: BILLING_PROVIDER=dev_stub: subscriptions are free and instant. Development only.\n")
        if settings.billing_webhook_secret is None:
            sys.stderr.write("WARNING: BILLING_WEBHOOK_SECRET is not set: every billing webhook will be rejected.\n")

    app = FastAPI(title="AI Companion API", lifespan=lifespan)
    app.add_exception_handler(RequestValidationError, redacted_validation_handler)
    app.add_exception_handler(CompanionNotFoundError, companion_not_found_handler)
    app.add_middleware(SecurityHeadersMiddleware, hsts=settings.app_env == "production")
    app.add_middleware(BodyLimitMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_allow_origins,
        # Cookies carry the login session. The browser only sends them
        # cross-origin if this is true, and it refuses `true` together with a
        # wildcard origin, so `cors_allow_origins` must stay an explicit list.
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        # A browser hides every response header except a short safelist from cross-origin JavaScript. These two
        # are how the UI learns *when* a usage limit frees up (S4.2.2); without them it can only say "no".
        expose_headers=["Retry-After", "X-Usage-Limit", "X-Required-Tier", "X-Required-Feature"],
    )
    app.include_router(health_router)
    app.include_router(auth_router)
    app.include_router(companions_router)
    app.include_router(chat_sessions_router)
    app.include_router(chat_router)
    app.include_router(age_verification_router)
    app.include_router(safety_router)
    app.include_router(legal_router)
    app.include_router(email_verification_router)
    app.include_router(password_router)
    app.include_router(account_router)
    app.include_router(billing_router)
    app.include_router(usage_router)
    app.include_router(memory_router)
    app.include_router(personas_router)
    app.include_router(shared_router)
    app.include_router(site_router)
    app.include_router(models_router)
    return app


app = create_app()
