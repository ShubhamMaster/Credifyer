"""Verification schemas — the API's view of an evidence record."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.common import UtcDateTime


class FindingResponse(BaseModel):
    code: str
    summary: str
    severity: str
    source: str | None = None
    detail: dict[str, Any] = Field(default_factory=dict)


class CheckResponse(BaseModel):
    name: str
    status: str
    score: float
    confidence: float
    counts_toward_score: bool
    findings: list[FindingResponse] = Field(default_factory=list)
    duration_ms: int = 0
    error: str | None = None


class ExtractedFieldsResponse(BaseModel):
    organization: str | None = None
    recipient_name: str | None = None
    role: str | None = None
    credential_type: str | None = None
    start_date: str | None = None
    end_date: str | None = None
    issue_date: str | None = None
    certificate_id: str | None = None
    duration_text: str | None = None
    ocr_confidence: float = 0.0
    needs_manual_review: bool = False
    field_confidence: dict[str, float] = Field(default_factory=dict)


class DocumentResponse(BaseModel):
    filename: str
    mime_type: str
    size_bytes: int
    sha256: str
    page_count: int = 1
    width: int = 0
    height: int = 0
    is_pdf: bool = False
    has_embedded_text: bool = False


class VerificationStatusResponse(BaseModel):
    """Lightweight polling payload while a verification is running.

    Deliberately small: the UI polls this every second, so it carries only what
    a progress bar needs, never the evidence record.
    """

    model_config = ConfigDict(from_attributes=True)

    id: str
    status: str
    progress: int
    current_stage: str | None = None
    error_message: str | None = None
    verdict: str | None = None
    confidence_score: float | None = None


class VerificationSummaryResponse(BaseModel):
    """One row in the history list."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    original_filename: str
    mime_type: str
    file_size_bytes: int
    status: str
    verdict: str | None = None
    confidence_score: float | None = None
    extracted_organization: str | None = None
    extracted_recipient: str | None = None
    extracted_role: str | None = None
    created_at: UtcDateTime
    completed_at: UtcDateTime | None = None
    duration_ms: int | None = None


class VerificationDetailResponse(BaseModel):
    """The full auditable record for one verification."""

    id: str
    status: str
    progress: int
    error_message: str | None = None

    verdict: str | None = None
    confidence_score: float | None = None
    verdict_rationale: list[str] = Field(default_factory=list)

    document: DocumentResponse | None = None
    fields: ExtractedFieldsResponse | None = None
    checks: list[CheckResponse] = Field(default_factory=list)

    report_markdown: str | None = None
    report_provider: str | None = None
    report_model: str | None = None
    report_generated_at: UtcDateTime | None = None

    warnings: list[str] = Field(default_factory=list)
    created_at: UtcDateTime
    started_at: UtcDateTime | None = None
    completed_at: UtcDateTime | None = None
    duration_ms: int | None = None

    ocr_text: str | None = None
    """Only populated on the detail endpoint with `?include_text=true`."""


class PaginatedVerifications(BaseModel):
    items: list[VerificationSummaryResponse]
    total: int
    page: int
    page_size: int
    pages: int


class StatsResponse(BaseModel):
    """Dashboard aggregates."""

    total: int = 0
    completed: int = 0
    processing: int = 0
    failed: int = 0
    by_verdict: dict[str, int] = Field(default_factory=dict)
    average_score: float | None = None
    average_duration_ms: int | None = None
    recent_7_days: int = 0


class UploadAcceptedResponse(BaseModel):
    """Returned immediately on upload; the client then polls the status."""

    id: str
    status: str
    message: str
    duplicate_of: str | None = None
    """Set when this exact file (same SHA-256) was verified before."""
