"""Verification routes — upload, poll, list, inspect, delete."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    HTTPException,
    Query,
    Response,
    UploadFile,
    status,
)
from sqlalchemy import case, func, select
from sqlalchemy.orm import selectinload

from app.api.deps import (
    CurrentUser,
    DbSession,
    PaginationDep,
    general_rate_limit,
    upload_rate_limit,
)
from app.core.config import settings
from app.core.security import sha256_hex
from app.models.verification import Verification, VerificationStatus
from app.pipeline.evidence import PIPELINE_VERSION
from app.pipeline.stages.ingest import IngestError, persist_upload, validate_upload
from app.schemas.verification import (
    PaginatedVerifications,
    StatsResponse,
    UploadAcceptedResponse,
    VerificationDetailResponse,
    VerificationStatusResponse,
    VerificationSummaryResponse,
)
from app.services.verification_service import (
    evidence_to_checks,
    process_verification,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/verifications", tags=["Verifications"])


async def _get_owned(
    db: DbSession, verification_id: str, user: CurrentUser, *, with_checks: bool = False
) -> Verification:
    """Fetch a verification the caller is allowed to see, or 404/403."""
    query = select(Verification).where(Verification.id == verification_id)
    if with_checks:
        query = query.options(selectinload(Verification.checks))

    result = await db.execute(query)
    verification = result.scalar_one_or_none()

    if verification is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No verification was found with that ID.",
        )

    # Admins may audit any verification; reviewers see only their own.
    if verification.user_id != user.id and not user.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have access to this verification.",
        )

    return verification


@router.post(
    "",
    response_model=UploadAcceptedResponse,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(upload_rate_limit)],
    summary="Upload a certificate for verification",
)
async def upload_certificate(
    background_tasks: BackgroundTasks,
    db: DbSession,
    user: CurrentUser,
    file: Annotated[UploadFile, File(description="Certificate image or PDF")],
    force: Annotated[
        bool, Query(description="Re-run even if this exact file was verified before.")
    ] = False,
) -> UploadAcceptedResponse:
    """Accept a certificate and start verification in the background.

    Returns 202 immediately: the pipeline can take tens of seconds, and holding
    the connection open for it would time out through most proxies. The client
    polls `GET /verifications/{id}/status`.
    """
    data = await file.read()

    try:
        mime = validate_upload(data, file.filename or "upload", file.content_type)
    except IngestError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc

    digest = sha256_hex(data)

    # Identical bytes produce an identical verdict — the pipeline is
    # deterministic apart from the external lookups, which are cached. Offer
    # the previous result rather than repeating the work.
    #
    # Only while the pipeline itself is unchanged, though. Reusing a result
    # produced by an older version silently served stale evidence after the
    # checks were improved: re-uploading the same certificate kept showing the
    # previous, thinner report with no indication why.
    if not force:
        existing = await db.execute(
            select(Verification)
            .where(
                Verification.file_sha256 == digest,
                Verification.user_id == user.id,
                Verification.status == VerificationStatus.COMPLETED.value,
            )
            .order_by(Verification.created_at.desc())
            .limit(1)
        )
        previous = existing.scalar_one_or_none()

        if previous is not None:
            previous_version = (previous.evidence or {}).get("pipeline_version")
            if previous_version == PIPELINE_VERSION:
                return UploadAcceptedResponse(
                    id=previous.id,
                    status=previous.status,
                    message=(
                        "This exact file has already been verified. Showing "
                        "the previous result — re-upload with force=true to "
                        "run the checks again."
                    ),
                    duplicate_of=previous.id,
                )

            logger.info(
                "Re-verifying %s: stored result used pipeline %s, current is %s",
                digest[:12], previous_version, PIPELINE_VERSION,
            )

    verification = Verification(
        user_id=user.id,
        original_filename=(file.filename or "upload")[:255],
        stored_filename="",
        mime_type=mime,
        file_size_bytes=len(data),
        file_sha256=digest,
        status=VerificationStatus.PENDING.value,
    )
    db.add(verification)
    await db.commit()
    await db.refresh(verification)

    try:
        stored_path = persist_upload(data, verification.id, file.filename or "upload")
        verification.stored_filename = stored_path.name
        await db.commit()
    except OSError as exc:
        logger.error("Could not store upload for %s: %s", verification.id, exc)
        verification.status = VerificationStatus.FAILED.value
        verification.error_message = "The uploaded file could not be stored on the server."
        await db.commit()
        raise HTTPException(
            status_code=status.HTTP_507_INSUFFICIENT_STORAGE,
            detail="The uploaded file could not be stored.",
        ) from exc

    background_tasks.add_task(
        process_verification, verification.id, data, file.filename or "upload", mime
    )

    return UploadAcceptedResponse(
        id=verification.id,
        status=verification.status,
        message="The certificate was accepted and verification has started.",
    )


@router.get(
    "/{verification_id}/status",
    response_model=VerificationStatusResponse,
    summary="Poll verification progress",
)
async def get_status(
    verification_id: str, db: DbSession, user: CurrentUser, response: Response
) -> VerificationStatusResponse:
    """Lightweight polling endpoint, safe to call once per second."""
    verification = await _get_owned(db, verification_id, user)

    # Never cache: this is the endpoint whose whole purpose is to change.
    response.headers["Cache-Control"] = "no-store"

    return VerificationStatusResponse.model_validate(verification)


@router.get(
    "/{verification_id}",
    response_model=VerificationDetailResponse,
    summary="Full verification record",
)
async def get_verification(
    verification_id: str,
    db: DbSession,
    user: CurrentUser,
    include_text: Annotated[
        bool, Query(description="Include the full extracted OCR text.")
    ] = False,
) -> VerificationDetailResponse:
    """The complete auditable record: evidence, checks and narrated report."""
    verification = await _get_owned(db, verification_id, user, with_checks=True)
    evidence: dict[str, Any] = verification.evidence or {}

    return VerificationDetailResponse(
        id=verification.id,
        status=verification.status,
        progress=verification.progress,
        error_message=verification.error_message,
        verdict=verification.verdict,
        confidence_score=verification.confidence_score,
        verdict_rationale=verification.verdict_rationale or [],
        document=evidence.get("document"),
        fields=evidence.get("fields"),
        checks=evidence_to_checks(evidence),
        report_markdown=verification.report_markdown,
        report_provider=verification.report_provider,
        report_model=verification.report_model,
        report_generated_at=verification.report_generated_at,
        warnings=evidence.get("warnings", []),
        created_at=verification.created_at,
        started_at=verification.started_at,
        completed_at=verification.completed_at,
        duration_ms=verification.duration_ms,
        ocr_text=verification.ocr_text if include_text else None,
    )


@router.get(
    "",
    response_model=PaginatedVerifications,
    dependencies=[Depends(general_rate_limit)],
    summary="List verifications",
)
async def list_verifications(
    db: DbSession,
    user: CurrentUser,
    pagination: PaginationDep,
    verdict: Annotated[str | None, Query(description="Filter by verdict.")] = None,
    status_filter: Annotated[
        str | None, Query(alias="status", description="Filter by run status.")
    ] = None,
    search: Annotated[
        str | None, Query(description="Search filename, organisation or recipient.")
    ] = None,
) -> PaginatedVerifications:
    """This user's verification history, newest first."""
    conditions = []
    # Admins see everything, for the audit trail; reviewers see their own.
    if not user.is_admin:
        conditions.append(Verification.user_id == user.id)

    if verdict:
        conditions.append(Verification.verdict == verdict)
    if status_filter:
        conditions.append(Verification.status == status_filter)
    if search:
        pattern = f"%{search.strip()}%"
        conditions.append(
            Verification.original_filename.ilike(pattern)
            | Verification.extracted_organization.ilike(pattern)
            | Verification.extracted_recipient.ilike(pattern)
        )

    total_query = select(func.count()).select_from(Verification)
    if conditions:
        total_query = total_query.where(*conditions)
    total = (await db.execute(total_query)).scalar_one()

    items_query = select(Verification).order_by(Verification.created_at.desc())
    if conditions:
        items_query = items_query.where(*conditions)
    items_query = items_query.offset(pagination.offset).limit(pagination.page_size)

    rows = (await db.execute(items_query)).scalars().all()

    return PaginatedVerifications(
        items=[VerificationSummaryResponse.model_validate(row) for row in rows],
        total=total,
        page=pagination.page,
        page_size=pagination.page_size,
        pages=max(1, -(-total // pagination.page_size)),  # ceiling division
    )


@router.get(
    "/stats/summary",
    response_model=StatsResponse,
    summary="Dashboard statistics",
)
async def get_stats(db: DbSession, user: CurrentUser) -> StatsResponse:
    """Aggregate counts for the dashboard."""
    scope = [] if user.is_admin else [Verification.user_id == user.id]

    # One pass for the status counts rather than five separate COUNT queries.
    totals_query = select(
        func.count().label("total"),
        func.sum(
            case((Verification.status == VerificationStatus.COMPLETED.value, 1), else_=0)
        ).label("completed"),
        func.sum(
            case(
                (
                    Verification.status.in_(
                        [
                            VerificationStatus.PROCESSING.value,
                            VerificationStatus.PENDING.value,
                        ]
                    ),
                    1,
                ),
                else_=0,
            )
        ).label("processing"),
        func.sum(
            case((Verification.status == VerificationStatus.FAILED.value, 1), else_=0)
        ).label("failed"),
        func.avg(Verification.confidence_score).label("avg_score"),
        func.avg(Verification.duration_ms).label("avg_duration"),
    ).select_from(Verification)
    if scope:
        totals_query = totals_query.where(*scope)

    totals = (await db.execute(totals_query)).one()

    verdict_query = (
        select(Verification.verdict, func.count())
        .where(Verification.verdict.is_not(None), *scope)
        .group_by(Verification.verdict)
    )
    by_verdict = {
        verdict: count for verdict, count in (await db.execute(verdict_query)).all()
    }

    week_ago = datetime.now(UTC) - timedelta(days=7)
    recent_query = (
        select(func.count())
        .select_from(Verification)
        .where(Verification.created_at >= week_ago, *scope)
    )
    recent = (await db.execute(recent_query)).scalar_one()

    return StatsResponse(
        total=totals.total or 0,
        completed=int(totals.completed or 0),
        processing=int(totals.processing or 0),
        failed=int(totals.failed or 0),
        by_verdict=by_verdict,
        average_score=(
            round(float(totals.avg_score), 1) if totals.avg_score is not None else None
        ),
        average_duration_ms=(
            int(totals.avg_duration) if totals.avg_duration is not None else None
        ),
        recent_7_days=recent,
    )


@router.delete(
    "/{verification_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    # Both are required for a 204: FastAPI would otherwise infer a response
    # model from the `-> None` annotation, and a 204 must not carry a body.
    response_class=Response,
    response_model=None,
    summary="Delete a verification",
)
async def delete_verification(
    verification_id: str, db: DbSession, user: CurrentUser
) -> None:
    """Delete a verification and its stored upload."""
    verification = await _get_owned(db, verification_id, user)

    if verification.stored_filename:
        stored_path = settings.UPLOAD_DIR / verification.stored_filename
        try:
            stored_path.unlink(missing_ok=True)
        except OSError as exc:  # pragma: no cover - file may be locked
            logger.warning("Could not delete %s: %s", stored_path, exc)

    await db.delete(verification)
    await db.commit()
    return None
