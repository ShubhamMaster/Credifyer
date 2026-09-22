"""Verification request, its per-check results, and the generated report.

Persisting the full evidence record alongside the report is what makes
verifications *auditable* (synopsis §D: "verification requests and their
supporting evidence remain auditable"). The report can always be regenerated
from the stored evidence, and a stored report can always be traced back to the
evidence that produced it.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    JSON,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base, TimestampMixin, UUIDMixin

if TYPE_CHECKING:
    from app.models.user import User


class VerificationStatus(StrEnum):
    """Lifecycle of a verification run (distinct from its *verdict*)."""

    PENDING = "pending"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"


class Verification(UUIDMixin, TimestampMixin, Base):
    __tablename__ = "verifications"
    __table_args__ = (
        # The dashboard's default query: this user's runs, newest first.
        Index("ix_verifications_user_created", "user_id", "created_at"),
        # Re-uploading an identical file is detected by digest, letting the API
        # offer the previous result instead of re-running the whole pipeline.
        Index("ix_verifications_sha256", "file_sha256"),
    )

    user_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user: Mapped["User"] = relationship(back_populates="verifications")

    # --- uploaded document --------------------------------------------------
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    stored_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(100), nullable=False)
    file_size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    file_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    """The document's integrity fingerprint, and the cache key for re-uploads."""

    # --- run state ----------------------------------------------------------
    status: Mapped[str] = mapped_column(
        String(20), default=VerificationStatus.PENDING.value, nullable=False, index=True
    )
    progress: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    """0–100, polled by the UI so a long run shows real progress."""

    current_stage: Mapped[str | None] = mapped_column(String(60), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # --- outcome (computed by scoring.py, never by the LLM) -----------------
    verdict: Mapped[str | None] = mapped_column(String(30), nullable=True, index=True)
    confidence_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    verdict_rationale: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)

    # --- extracted fields ---------------------------------------------------
    extracted_organization: Mapped[str | None] = mapped_column(String(300), nullable=True)
    extracted_recipient: Mapped[str | None] = mapped_column(String(200), nullable=True)
    extracted_role: Mapped[str | None] = mapped_column(String(300), nullable=True)
    extracted_fields: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    ocr_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    ocr_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)

    # --- full evidence record (the auditable artefact) ----------------------
    evidence: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)

    # --- narrated report ----------------------------------------------------
    report_markdown: Mapped[str | None] = mapped_column(Text, nullable=True)
    report_provider: Mapped[str | None] = mapped_column(String(40), nullable=True)
    """Which narrator produced the prose — ollama, anthropic, openai or
    template. Recorded so a reader knows whether an LLM was involved at all."""

    report_model: Mapped[str | None] = mapped_column(String(80), nullable=True)
    report_generated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    checks: Mapped[list["VerificationCheck"]] = relationship(
        back_populates="verification",
        cascade="all, delete-orphan",
        lazy="selectin",
        order_by="VerificationCheck.name",
    )

    @property
    def is_terminal(self) -> bool:
        return self.status in (
            VerificationStatus.COMPLETED.value,
            VerificationStatus.FAILED.value,
        )

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<Verification {self.id} {self.status} verdict={self.verdict}>"


class VerificationCheck(UUIDMixin, TimestampMixin, Base):
    """One check's result, denormalised out of the evidence JSON.

    The full evidence record already contains this, but a relational copy makes
    the data queryable — "how often does organisation verification come back
    insufficient?" is a report a JSON blob cannot answer efficiently.
    """

    __tablename__ = "verification_checks"
    __table_args__ = (
        Index("ix_checks_verification_name", "verification_id", "name"),
    )

    verification_id: Mapped[str] = mapped_column(
        String(32),
        ForeignKey("verifications.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    verification: Mapped["Verification"] = relationship(back_populates="checks")

    name: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    score: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    confidence: Mapped[float] = mapped_column(Float, default=1.0, nullable=False)
    counts_toward_score: Mapped[bool] = mapped_column(
        Integer, default=1, nullable=False
    )
    findings: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON, nullable=True)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<Check {self.name}={self.status} score={self.score:.2f}>"
