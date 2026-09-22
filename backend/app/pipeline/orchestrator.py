"""Pipeline orchestration — runs the stages and assembles the evidence record.

Execution order, and why it is this order:

    ingest -> OCR -> extraction
        Sequential: everything downstream needs the extracted fields.

    [organization] + [consistency, integrity, forensics]   (concurrent)
        Organisation verification is network-bound and slow; the other three
        are CPU-bound and local. Running them concurrently means the whole
        pipeline costs roughly max(network, CPU) instead of their sum — the
        direct answer to the response-time concern in synopsis §G.

    role
        Depends on the organisation result (it reuses the site content already
        fetched), so it waits for that branch only.

    scoring -> narration
        Scoring computes the verdict from the evidence. ONLY THEN is the
        narrator invoked. This ordering is the project's central architectural
        guarantee and is not negotiable.

The CPU-bound stages run in a thread pool: OpenCV and PIL release the GIL for
their heavy work, so this keeps the event loop responsive to other requests.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from app.core.config import settings
from app.pipeline import scoring
from app.pipeline.evidence import (
    CheckName,
    CheckResult,
    CheckStatus,
    EvidenceRecord,
    Severity,
)
from app.pipeline.stages import (
    consistency,
    extraction,
    forensics,
    ingest,
    integrity,
    ocr,
    organization,
    role,
)

logger = logging.getLogger(__name__)

# Stage weights for the progress bar. Rough wall-clock shares, so the bar moves
# at a roughly constant rate instead of hanging at 40% during the web lookups.
_PROGRESS_STEPS: list[tuple[str, int]] = [
    ("Reading document", 10),
    ("Extracting text", 30),
    ("Extracting fields", 40),
    ("Running checks", 80),
    ("Scoring evidence", 88),
    ("Writing report", 100),
]

ProgressCallback = Callable[[str, int], Awaitable[None]]


@dataclass(slots=True)
class PipelineResult:
    """Everything one verification produced."""

    record: EvidenceRecord
    report_markdown: str
    report_provider: str
    report_model: str
    report_fell_back: bool = False
    raw_text: str = ""
    stage_timings: dict[str, int] | None = None


class PipelineError(RuntimeError):
    """Raised when the pipeline cannot proceed at all (e.g. undecodable file)."""


async def _noop_progress(_stage: str, _percent: int) -> None:
    return None


async def _to_thread(func: Callable[..., Any], *args: Any) -> Any:
    """Run a blocking function off the event loop."""
    return await asyncio.to_thread(func, *args)


def _failed_check(name: CheckName, exc: BaseException) -> CheckResult:
    """A uniform result for a stage that raised.

    One stage crashing must not lose the other four. The failure is recorded as
    evidence in its own right rather than being swallowed.
    """
    result = CheckResult(
        name=name, status=CheckStatus.SKIPPED, score=0.0, confidence=0.0,
        error=f"{type(exc).__name__}: {exc}",
    )
    result.add(
        f"{name.value}.error",
        f"The {name.value} check could not be completed: {exc}",
        Severity.MEDIUM,
    )
    return result


async def run_pipeline(
    data: bytes,
    filename: str,
    declared_mime: str | None,
    verification_id: str,
    progress: ProgressCallback | None = None,
    org_cache: organization.OrgCache | None = None,
) -> PipelineResult:
    """Run the full verification pipeline on one uploaded document."""
    report_progress = progress or _noop_progress
    timings: dict[str, int] = {}
    document: ingest.WorkingDocument | None = None

    try:
        # --- 1. Ingest ------------------------------------------------------
        stage_name, percent = _PROGRESS_STEPS[0]
        await report_progress(stage_name, percent)

        started = time.perf_counter()
        try:
            document = await _to_thread(ingest.ingest, data, filename, declared_mime)
        except ingest.IngestError as exc:
            raise PipelineError(str(exc)) from exc
        timings["ingest"] = int((time.perf_counter() - started) * 1000)

        record = EvidenceRecord(
            verification_id=verification_id, document=document.info
        )

        # --- 2. OCR ---------------------------------------------------------
        stage_name, percent = _PROGRESS_STEPS[1]
        await report_progress(stage_name, percent)

        started = time.perf_counter()
        ocr_result = await _to_thread(
            ocr.run_ocr, document.working_array, document.embedded_text
        )
        timings["ocr"] = int((time.perf_counter() - started) * 1000)

        ocr_check = CheckResult(
            name=CheckName.OCR,
            status=CheckStatus.PASS if ocr_result.available else CheckStatus.SKIPPED,
            score=ocr_result.mean_confidence,
            confidence=1.0 if ocr_result.available else 0.0,
            duration_ms=ocr_result.duration_ms,
            error=ocr_result.error,
        )

        if not ocr_result.available:
            ocr_check.add(
                "ocr.unavailable",
                ocr_result.error or "No OCR engine was available.",
                Severity.HIGH,
            )
        elif not ocr_result.text.strip():
            ocr_check.status = CheckStatus.WARN
            ocr_check.add(
                "ocr.no_text",
                "No readable text was found in the document. It may be a "
                "photograph of poor quality, or not a certificate.",
                Severity.HIGH,
            )
        else:
            ocr_check.add(
                "ocr.extracted",
                f"Extracted {ocr_result.word_count} words using "
                f"{ocr_result.engine} with "
                f"{ocr_result.mean_confidence:.0%} mean confidence.",
                Severity.INFO,
                engine=ocr_result.engine,
                word_count=ocr_result.word_count,
                preprocessing=ocr_result.preprocessing,
            )
            if ocr_result.mean_confidence < settings.OCR_REVIEW_THRESHOLD:
                ocr_check.status = CheckStatus.WARN
                ocr_check.add(
                    "ocr.low_confidence",
                    f"Text was recognised with only "
                    f"{ocr_result.mean_confidence:.0%} confidence, so the "
                    "extracted fields should be confirmed by eye.",
                    Severity.MEDIUM,
                )

        record.record(ocr_check)

        # --- 3. Field extraction --------------------------------------------
        stage_name, percent = _PROGRESS_STEPS[2]
        await report_progress(stage_name, percent)

        started = time.perf_counter()
        # Repair dropped inter-word spaces before extraction: recognisers fuse
        # words in the tight serif typesetting certificates use, and every
        # downstream field pattern depends on word boundaries.
        normalised_text = ocr.repair_word_boundaries(
            ocr.normalise_whitespace(ocr_result.text)
        )
        fields = await _to_thread(
            extraction.extract_fields, normalised_text, ocr_result.mean_confidence
        )
        record.fields = fields
        timings["extraction"] = int((time.perf_counter() - started) * 1000)

        summary = extraction.extraction_summary(fields)
        ocr_check.add(
            "ocr.fields",
            f"Recovered {len(summary['fields_found'])} of 8 expected fields "
            f"({summary['coverage']:.0%} coverage).",
            Severity.INFO if summary["coverage"] >= 0.4 else Severity.MEDIUM,
            **summary,
        )

        # --- 4. Checks, concurrently ----------------------------------------
        stage_name, percent = _PROGRESS_STEPS[3]
        await report_progress(stage_name, percent)

        started = time.perf_counter()

        # The certificate's own dates bound when the organisation must already
        # have existed, so the lookup can flag a certificate that predates its
        # issuer's founding or domain registration.
        reference_date = fields.start_date or fields.issue_date or fields.end_date

        async def organisation_branch() -> tuple[Any, CheckResult]:
            """Organisation lookup, then the role check that depends on it."""
            org_evidence, org_check = await organization.verify_with_timing(
                fields.organization,
                org_cache,
                reference_date,
                fields.issuer_domain,
            )
            return org_evidence, org_check

        organisation_task = asyncio.create_task(organisation_branch())
        consistency_task = asyncio.create_task(
            _to_thread(consistency.check_with_timing, fields)
        )
        integrity_task = asyncio.create_task(
            _to_thread(integrity.analyse_with_timing, document, normalised_text)
        )
        forensics_task = asyncio.create_task(
            _to_thread(forensics.analyse_with_timing, document.original_image)
        )

        results = await asyncio.gather(
            organisation_task,
            consistency_task,
            integrity_task,
            forensics_task,
            return_exceptions=True,
        )

        org_evidence: Any = None
        for check_name, outcome in zip(
            (
                CheckName.ORGANIZATION,
                CheckName.CONSISTENCY,
                CheckName.INTEGRITY,
                CheckName.FORENSICS,
            ),
            results,
            strict=True,
        ):
            if isinstance(outcome, BaseException):
                logger.warning("Stage %s failed: %s", check_name.value, outcome)
                record.record(_failed_check(check_name, outcome))
                record.warnings.append(
                    f"The {check_name.value} check could not be completed."
                )
                continue

            stage_evidence, check_result = outcome
            record.record(check_result)
            if check_name is CheckName.ORGANIZATION:
                org_evidence = stage_evidence

        # --- 5. Role plausibility (needs the organisation result) -----------
        try:
            _role_evidence, role_check = await _to_thread(
                role.assess_with_timing,
                fields.role,
                fields.credential_type,
                fields.organization,
                org_evidence,
            )
            record.record(role_check)
        except Exception as exc:
            logger.warning("Role check failed: %s", exc)
            record.record(_failed_check(CheckName.ROLE, exc))

        timings["checks"] = int((time.perf_counter() - started) * 1000)

        # --- 6. Scoring — the verdict is decided HERE, not by the LLM -------
        stage_name, percent = _PROGRESS_STEPS[4]
        await report_progress(stage_name, percent)

        started = time.perf_counter()
        scoring.score_record(record)
        record.completed_at = datetime.now(UTC)
        timings["scoring"] = int((time.perf_counter() - started) * 1000)

        logger.info(
            "Verification %s -> %s (score %.1f) in %dms",
            verification_id, record.verdict.value, record.confidence_score,
            record.duration_ms,
        )

        # --- 7. Narration — strictly after the verdict exists ---------------
        stage_name, percent = _PROGRESS_STEPS[5]
        await report_progress(stage_name, percent)

        from app.llm.narrator import narrate

        started = time.perf_counter()
        narration = await narrate(record.to_dict())
        timings["narration"] = int((time.perf_counter() - started) * 1000)

        if narration.fell_back:
            reason = narration.metadata.get("reason", "the provider was unavailable")
            record.warnings.append(
                f"The report was generated deterministically because {reason}"
            )

        return PipelineResult(
            record=record,
            report_markdown=narration.text,
            report_provider=narration.provider,
            report_model=narration.model,
            report_fell_back=narration.fell_back,
            raw_text=normalised_text,
            stage_timings=timings,
        )

    finally:
        # Release image/PDF handles even when a stage raised: on Windows an
        # open handle prevents the uploaded file from being cleaned up later.
        if document is not None:
            document.close()


async def run_with_timeout(
    data: bytes,
    filename: str,
    declared_mime: str | None,
    verification_id: str,
    progress: ProgressCallback | None = None,
    org_cache: organization.OrgCache | None = None,
) -> PipelineResult:
    """Run the pipeline under the configured total timeout."""
    try:
        return await asyncio.wait_for(
            run_pipeline(
                data, filename, declared_mime, verification_id, progress, org_cache
            ),
            timeout=settings.PIPELINE_TOTAL_TIMEOUT_SECONDS,
        )
    except TimeoutError as exc:
        raise PipelineError(
            f"Verification exceeded the "
            f"{settings.PIPELINE_TOTAL_TIMEOUT_SECONDS:.0f}s time limit. "
            "The document may be unusually large, or an external lookup may be "
            "hanging."
        ) from exc
