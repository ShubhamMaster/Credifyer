"""Health and capability endpoints.

`/health/capabilities` matters more than the usual liveness probe here: this
system degrades rather than fails when a component is missing (no OCR engine,
no MFAN weights, no Ollama). A reviewer needs to be able to see *which* parts
were actually available for a given verification, because that determines how
much the result is worth.
"""

from __future__ import annotations

import time
from typing import Any

from fastapi import APIRouter
from sqlalchemy import text

from app.api.deps import DbSession
from app.core.config import settings

router = APIRouter(prefix="/health", tags=["System"])

_STARTED_AT = time.time()


@router.get("", summary="Liveness check")
async def health() -> dict[str, Any]:
    """Minimal liveness probe."""
    return {
        "status": "ok",
        "app": settings.APP_NAME,
        "version": settings.VERSION,
        "environment": settings.ENVIRONMENT,
        "uptime_seconds": round(time.time() - _STARTED_AT, 1),
    }


@router.get("/ready", summary="Readiness check")
async def ready(db: DbSession) -> dict[str, Any]:
    """Readiness probe — verifies the database is actually reachable."""
    database_ok = True
    database_error: str | None = None

    try:
        await db.execute(text("SELECT 1"))
    except Exception as exc:
        database_ok = False
        database_error = f"{type(exc).__name__}: {exc}"

    return {
        "status": "ready" if database_ok else "degraded",
        "database": {"ok": database_ok, "error": database_error},
    }


@router.get("/capabilities", summary="Which pipeline components are available")
async def capabilities() -> dict[str, Any]:
    """Report every optional component's availability.

    Called by the frontend on load so the UI can warn honestly — for example,
    that forensic analysis is running without the MFAN model.
    """
    # --- OCR ----------------------------------------------------------------
    from app.pipeline.stages import ocr as ocr_stage

    engine = ocr_stage._resolve_engine()  # noqa: SLF001 - status introspection
    ocr_status = {
        "configured": settings.OCR_ENGINE,
        "active_engine": engine.name if engine else None,
        "available": engine is not None,
        "hint": (
            None
            if engine
            else "No OCR engine found. Install one with: "
            "pip install rapidocr-onnxruntime"
        ),
    }

    # --- Forensics / MFAN ---------------------------------------------------
    from app.ml.registry import registry_status

    forensics = {
        "enabled": settings.FORENSICS_ENABLED,
        "classical_methods": [
            "error_level_analysis",
            "copy_move",
            "noise_residual",
            "jpeg_ghost",
        ]
        if settings.CLASSICAL_FORENSICS_ENABLED
        else [],
        "mfan": registry_status(),
    }

    # --- Narration ----------------------------------------------------------
    from app.llm.narrator import provider_status

    llm = await provider_status()

    # --- Organisation verification ------------------------------------------
    organization = {
        "enabled": settings.ORG_VERIFICATION_ENABLED,
        "search_api": settings.SEARCH_API_PROVIDER,
        "search_api_configured": bool(settings.SEARCH_API_KEY),
        "cache_ttl_hours": settings.ORG_CACHE_TTL_HOURS,
    }

    degraded = [
        name
        for name, ok in (
            ("ocr", ocr_status["available"]),
            ("mfan", forensics["mfan"]["available"]),
            ("llm", llm["available"] or not llm["enabled"]),
        )
        if not ok
    ]

    return {
        "ocr": ocr_status,
        "forensics": forensics,
        "llm": llm,
        "organization": organization,
        "limits": {
            "max_upload_mb": settings.MAX_UPLOAD_SIZE_MB,
            "allowed_types": settings.ALLOWED_MIME_TYPES,
            "pipeline_timeout_seconds": settings.PIPELINE_TOTAL_TIMEOUT_SECONDS,
        },
        "degraded_components": degraded,
        "fully_operational": not degraded,
    }


@router.get("/scoring", summary="Scoring configuration")
async def scoring_config() -> dict[str, Any]:
    """Expose the scoring rules.

    The verdict must be explainable, which means the weights and thresholds
    that produced it have to be inspectable rather than buried in the binary.
    """
    return {
        "weights": settings.score_weights,
        "verdict_thresholds": {
            "verified": settings.VERDICT_VERIFIED_MIN,
            "likely_authentic": settings.VERDICT_LIKELY_AUTHENTIC_MIN,
            "inconclusive": settings.VERDICT_INCONCLUSIVE_MIN,
            "suspicious": settings.VERDICT_SUSPICIOUS_MIN,
        },
        "notes": [
            "The verdict is computed from these rules alone. The language "
            "model narrates the result and never determines it.",
            "Checks reporting 'insufficient evidence' are excluded from the "
            "weighted score, and their weight is redistributed across the "
            "checks that did produce evidence.",
            "A 'verified' outcome additionally requires a passing "
            "cryptographic integrity signal.",
        ],
    }
