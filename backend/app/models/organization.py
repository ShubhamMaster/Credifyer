"""Cached organisation-verification results.

Organisation existence is the slowest check in the pipeline: it depends on
external web lookups. Caching it is the direct remedy the synopsis names for
that cost (§G, efficiency issue 4 — "caching of previously verified
organisations"). A second certificate from the same issuer resolves instantly.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import JSON, Boolean, DateTime, Float, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, TimestampMixin, UUIDMixin


class OrganizationCache(UUIDMixin, TimestampMixin, Base):
    __tablename__ = "organization_cache"

    normalized_name: Mapped[str] = mapped_column(
        String(300), unique=True, index=True, nullable=False
    )
    """Lookup key: the organisation name lowercased with legal suffixes and
    punctuation stripped, so "Acme Corp." and "ACME Corporation" share a row."""

    display_name: Mapped[str] = mapped_column(String(300), nullable=False)

    exists: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    confidence: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)

    primary_domain: Mapped[str | None] = mapped_column(String(255), nullable=True)
    website_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    website_title: Mapped[str | None] = mapped_column(String(500), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Web-presence legitimacy signals, adapted from the phishing/e-commerce
    # literature (synopsis §B, refs 36-40).
    has_valid_ssl: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    domain_age_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)

    evidence: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    """Full lookup evidence: candidate domains probed, sources consulted."""

    known_roles: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    """Roles/programmes observed on the organisation's own site. Feeds the
    role-plausibility check without re-fetching the site."""

    source: Mapped[str] = mapped_column(String(40), default="web", nullable=False)
    """Where the answer came from: registry | web | search_api."""

    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    hit_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    @property
    def is_expired(self) -> bool:
        expires = self.expires_at
        # SQLite round-trips datetimes without tzinfo; treat those as UTC
        # rather than raising on a naive/aware comparison.
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=UTC)
        return datetime.now(UTC) >= expires

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<OrganizationCache {self.normalized_name} exists={self.exists}>"
