"""FastAPI application entry point.

Run with::

    uvicorn app.main:app --reload
"""

from __future__ import annotations

import logging
import time
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.routes import api_router
from app.core.config import settings
from app.core.database import close_db, init_db
from app.core.logging import configure_logging

configure_logging()
logger = logging.getLogger(__name__)


async def _bootstrap_admin() -> None:
    """Create the configured first admin account, if it does not exist."""
    if not (settings.FIRST_ADMIN_EMAIL and settings.FIRST_ADMIN_PASSWORD):
        return

    from sqlalchemy import select

    from app.core.database import SessionLocal
    from app.core.security import hash_password
    from app.models.user import User, UserRole

    email = settings.FIRST_ADMIN_EMAIL.lower().strip()

    async with SessionLocal() as session:
        existing = await session.execute(select(User).where(User.email == email))
        if existing.scalar_one_or_none() is not None:
            return

        session.add(
            User(
                email=email,
                hashed_password=hash_password(settings.FIRST_ADMIN_PASSWORD),
                full_name="Administrator",
                role=UserRole.ADMIN.value,
            )
        )
        await session.commit()
        logger.info("Created the initial administrator account: %s", email)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncGenerator[None, None]:
    """Start-up and shutdown."""
    logger.info(
        "Starting %s v%s (%s)",
        settings.APP_NAME, settings.VERSION, settings.ENVIRONMENT,
    )

    await init_db()
    logger.info(
        "Database ready: %s",
        "SQLite" if settings.is_sqlite else settings.DATABASE_URL.split("@")[-1],
    )

    await _bootstrap_admin()

    # Report degraded components at boot rather than leaving them to be
    # discovered mid-verification.
    from app.pipeline.stages import ocr as ocr_stage

    engine = ocr_stage._resolve_engine()  # noqa: SLF001 - startup diagnostics
    if engine:
        logger.info("OCR engine: %s", engine.name)
    else:
        logger.warning(
            "No OCR engine is available — text extraction will be skipped. "
            "Install one with: pip install rapidocr-onnxruntime"
        )

    from app.ml.registry import get_mfan_predictor

    predictor = get_mfan_predictor()
    if predictor.available:
        logger.info(
            "MFAN model loaded on %s (%s parameters)",
            predictor.device, f"{predictor.parameter_count:,}",
        )
    else:
        logger.info(
            "MFAN unavailable — forensics will use the classical methods only."
        )

    logger.info("API docs: http://localhost:8000/docs")

    yield

    from app.llm.narrator import close_providers

    await close_providers()
    await close_db()
    logger.info("Shutdown complete.")


app = FastAPI(
    title=settings.APP_NAME,
    description=(
        f"{settings.APP_DESCRIPTION}\n\n"
        "Combines OCR field extraction, organisation-existence verification, "
        "role plausibility checking, internal consistency analysis, "
        "cryptographic integrity verification and image forensics into one "
        "evidence-based workflow.\n\n"
        "**Architectural guarantee:** the authenticity verdict is computed by "
        "rule-based checks over the evidence record. The language model only "
        "converts that record into readable prose — it never decides the "
        "outcome."
    ),
    version=settings.VERSION,
    lifespan=lifespan,
    docs_url="/docs",
    redoc_url="/redoc",
    openapi_url="/openapi.json",
)

# --- Middleware --------------------------------------------------------------

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "Accept"],
    # Lets the frontend read the timing header for its own diagnostics.
    expose_headers=["X-Process-Time"],
    max_age=3600,
)

# Evidence records are large, repetitive JSON: they compress extremely well.
app.add_middleware(GZipMiddleware, minimum_size=1000)


@app.middleware("http")
async def add_process_time_header(request: Request, call_next):  # noqa: ANN001,ANN201
    """Attach request duration and baseline security headers."""
    started = time.perf_counter()
    response = await call_next(request)
    elapsed_ms = (time.perf_counter() - started) * 1000

    response.headers["X-Process-Time"] = f"{elapsed_ms:.1f}ms"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"

    if elapsed_ms > 5000:
        logger.warning(
            "Slow request: %s %s took %.0fms",
            request.method, request.url.path, elapsed_ms,
        )

    return response


# --- Error handlers ----------------------------------------------------------


@app.exception_handler(RequestValidationError)
async def validation_error_handler(
    _request: Request, exc: RequestValidationError
) -> JSONResponse:
    """Return validation errors in a form the UI can show next to a field."""
    errors = [
        {
            # Drop the "body"/"query" prefix: the client cares about the field.
            "field": ".".join(str(part) for part in error["loc"][1:]) or "request",
            "message": error["msg"],
            "type": error["type"],
        }
        for error in exc.errors()
    ]

    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        content={
            "detail": "The request could not be processed.",
            "errors": errors,
        },
    )


@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(
    _request: Request, exc: StarletteHTTPException
) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": exc.detail},
        headers=getattr(exc, "headers", None),
    )


@app.exception_handler(Exception)
async def unhandled_exception_handler(
    request: Request, exc: Exception
) -> JSONResponse:
    """Last-resort handler.

    The message is only echoed back in development: an exception string can
    disclose file paths, queries and configuration.
    """
    logger.exception("Unhandled error on %s %s", request.method, request.url.path)

    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={
            "detail": (
                f"{type(exc).__name__}: {exc}"
                if settings.DEBUG
                else "An internal error occurred. Please try again."
            )
        },
    )


# --- Routes ------------------------------------------------------------------

app.include_router(api_router, prefix=settings.API_PREFIX)


@app.get("/", tags=["System"], summary="API root")
async def root() -> dict[str, str]:
    return {
        "name": settings.APP_NAME,
        "description": settings.APP_DESCRIPTION,
        "version": settings.VERSION,
        "docs": "/docs",
        "api": settings.API_PREFIX,
        "health": f"{settings.API_PREFIX}/health",
    }


if __name__ == "__main__":  # pragma: no cover
    import uvicorn

    uvicorn.run(
        "app.main:app",
        host="127.0.0.1",
        port=8000,
        reload=settings.DEBUG,
        log_config=None,  # configure_logging() owns the handlers
    )
