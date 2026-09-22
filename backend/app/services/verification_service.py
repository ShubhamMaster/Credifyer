"""Verification orchestration and persistence.

Sits between the HTTP layer and the pipeline. Responsible for:

* running the pipeline in the background while the request returns immediately,
* streaming progress into the database so the UI can poll it,
* persisting the evidence record, per-check rows and narrated report,
* writing the organisation cache that makes repeat issuers instant.

The background task opens its own database session. The request-scoped session
is closed as soon as the response is sent, so reusing it would fail on the
first write after the upload response.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import SessionLocal
from app.models.organization import OrganizationCache
from app.models.verification import (
    Verification,
    VerificationCheck,
    VerificationStatus,
)
from app.pipeline.evidence import CheckName
from app.pipeline.orchestrator import PipelineError, run_with_timeout
from app.pipeline.stages.extraction import normalise_org_name
from app.pipeline.stages.organization import cache_expiry

logger = logging.getLogger(__name__)

# Bounds how many pipelines run at once. Forensics is CPU-heavy, so letting an
# unbounded number run concurrently would thrash rather than parallelise.
_semaphore = asyncio.Semaphore(settings.PIPELINE_MAX_CONCURRENT)


async def _update_progress(
    verification_id: str, stage: str, percent: int
) -> None:
    """Write pipeline progress so the polling endpoint can report it.

    Uses its own short-lived session and swallows failures: a progress write
    that fails must not abort a verification that is otherwise succeeding.
    """
    try:
        async with SessionLocal() as session:
            verification = await session.get(Verification, verification_id)
            if verification is not None:
                verification.current_stage = stage
                verification.progress = percent
                await session.commit()
    except Exception as exc:  # pragma: no cover - non-critical path
        logger.debug("Progress update failed for %s: %s", verification_id, exc)


async def _cache_organization(
    session: AsyncSession, evidence: dict[str, Any]
) -> None:
    """Persist a successful organisation lookup for reuse."""
    org = (evidence.get("checks") or {}).get(CheckName.ORGANIZATION.value)
    fields = evidence.get("fields") or {}
    org_name = fields.get("organization")

    if not org_name or not org or org.get("status") != "pass":
        return

    # Recover the resolved domain/URL from the finding that recorded it.
    domain = url = title = None
    for finding in org.get("findings", []):
        if finding.get("code") == "org.exists":
            detail = finding.get("detail", {})
            domain = detail.get("domain")
            title = detail.get("title")
            url = finding.get("source")
            break

    if not domain:
        return

    normalized = normalise_org_name(org_name)

    existing = await session.execute(
        select(OrganizationCache).where(
            OrganizationCache.normalized_name == normalized
        )
    )
    entry = existing.scalar_one_or_none()

    if entry is not None:
        entry.hit_count += 1
        entry.expires_at = cache_expiry()
        entry.exists = True
        entry.confidence = org.get("score", entry.confidence)
        entry.primary_domain = domain
        entry.website_url = url
        entry.website_title = title
    else:
        session.add(
            OrganizationCache(
                normalized_name=normalized,
                display_name=org_name,
                exists=True,
                confidence=org.get("score", 0.0),
                primary_domain=domain,
                website_url=url,
                website_title=title,
                has_valid_ssl=any(
                    f.get("code") == "org.ssl_valid" for f in org.get("findings", [])
                ),
                source="web",
                expires_at=cache_expiry(),
            )
        )


async def _persist_result(verification_id: str, result: Any) -> None:
    """Write the completed pipeline result to the database."""
    record = result.record
    evidence = record.to_dict()

    async with SessionLocal() as session:
        verification = await session.get(Verification, verification_id)
        if verification is None:  # pragma: no cover - deleted mid-run
            logger.warning("Verification %s vanished before persistence", verification_id)
            return

        verification.status = VerificationStatus.COMPLETED.value
        verification.progress = 100
        verification.current_stage = None
        verification.completed_at = datetime.now(UTC)
        verification.duration_ms = record.duration_ms

        verification.verdict = record.verdict.value
        verification.confidence_score = record.confidence_score
        verification.verdict_rationale = record.verdict_rationale

        verification.extracted_organization = record.fields.organization
        verification.extracted_recipient = record.fields.recipient_name
        verification.extracted_role = record.fields.role
        verification.extracted_fields = evidence["fields"]
        verification.ocr_confidence = record.fields.ocr_confidence
        # Bounded: a multi-page PDF's text layer can be very large, and the
        # full text is an aid to review rather than part of the evidence.
        verification.ocr_text = (result.raw_text or "")[:20000]

        verification.evidence = evidence
        verification.report_markdown = result.report_markdown
        verification.report_provider = result.report_provider
        verification.report_model = result.report_model
        verification.report_generated_at = datetime.now(UTC)

        for check in record.checks.values():
            session.add(
                VerificationCheck(
                    verification_id=verification_id,
                    name=check.name.value,
                    status=check.status.value,
                    score=check.score,
                    confidence=check.confidence,
                    counts_toward_score=1 if check.counts_toward_score else 0,
                    findings=[finding.to_dict() for finding in check.findings],
                    duration_ms=check.duration_ms,
                    error=check.error,
                )
            )

        try:
            await _cache_organization(session, evidence)
        except Exception as exc:  # pragma: no cover - cache is an optimisation
            logger.debug("Organisation cache write failed: %s", exc)

        await session.commit()

    logger.info(
        "Verification %s stored: %s (%.1f) in %dms",
        verification_id, record.verdict.value, record.confidence_score,
        record.duration_ms,
    )


async def _mark_failed(verification_id: str, message: str) -> None:
    """Record a pipeline failure against the verification."""
    try:
        async with SessionLocal() as session:
            verification = await session.get(Verification, verification_id)
            if verification is not None:
                verification.status = VerificationStatus.FAILED.value
                verification.error_message = message[:2000]
                verification.completed_at = datetime.now(UTC)
                verification.current_stage = None
                await session.commit()
    except Exception as exc:  # pragma: no cover
        logger.error("Could not mark %s as failed: %s", verification_id, exc)


async def process_verification(
    verification_id: str,
    data: bytes,
    filename: str,
    declared_mime: str | None,
) -> None:
    """Background entry point: run the pipeline and persist the outcome.

    Never raises. Any failure is recorded on the verification row, because the
    HTTP request that started this has already returned and there is nobody
    left to propagate an exception to.
    """
    async with _semaphore:
        try:
            async with SessionLocal() as session:
                verification = await session.get(Verification, verification_id)
                if verification is None:
                    logger.warning("Verification %s no longer exists", verification_id)
                    return
                verification.status = VerificationStatus.PROCESSING.value
                verification.started_at = datetime.now(UTC)
                verification.progress = 5
                await session.commit()

            async def progress(stage: str, percent: int) -> None:
                await _update_progress(verification_id, stage, percent)

            result = await run_with_timeout(
                data, filename, declared_mime, verification_id, progress
            )
            await _persist_result(verification_id, result)

        except PipelineError as exc:
            logger.warning("Pipeline failed for %s: %s", verification_id, exc)
            await _mark_failed(verification_id, str(exc))

        except Exception as exc:
            logger.exception("Unexpected pipeline error for %s", verification_id)
            await _mark_failed(
                verification_id,
                f"An unexpected error occurred during verification: "
                f"{type(exc).__name__}: {exc}",
            )


def evidence_to_checks(evidence: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Ordered check list for the API response.

    Fixed order rather than dictionary order, so the UI always renders the
    checks in pipeline order regardless of which ones ran.
    """
    if not evidence:
        return []

    checks = evidence.get("checks", {})
    order = [
        CheckName.OCR.value,
        CheckName.ORGANIZATION.value,
        CheckName.ROLE.value,
        CheckName.CONSISTENCY.value,
        CheckName.INTEGRITY.value,
        CheckName.FORENSICS.value,
    ]
    return [checks[name] for name in order if name in checks]
