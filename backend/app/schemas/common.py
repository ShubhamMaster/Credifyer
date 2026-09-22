"""Shared schema types."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any

from pydantic import BeforeValidator


def _ensure_utc(value: Any) -> Any:
    """Attach UTC to a naive datetime.

    SQLite has no native timestamp type, so `DateTime(timezone=True)` columns
    round-trip through it as *naive* datetimes even though the values written
    were UTC-aware. Serialised without an offset, `new Date(...)` in the
    browser then interprets them as local time — which showed a verification
    created seconds ago as "6 hours ago" in a UTC+5:30 timezone.

    Every timestamp the application writes is UTC (see `database._utcnow`), so
    re-attaching UTC here is a correction, not an assumption.
    """
    if isinstance(value, datetime) and value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


UtcDateTime = Annotated[datetime, BeforeValidator(_ensure_utc)]
"""A datetime that is always serialised with an explicit UTC offset."""
