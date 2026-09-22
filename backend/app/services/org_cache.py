"""Database-backed organisation lookup cache.

Organisation verification is the slowest check in the pipeline: it depends on
Wikidata, web search, HTTP probes and RDAP. Caching it is the remedy the
synopsis names for that cost (§G, efficiency issue 4) — a second certificate
from the same issuer resolves with no external calls at all.

Implements the `OrgCache` protocol declared in the organisation stage, which
keeps the stage itself free of any database dependency.
"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import select

from app.core.database import SessionLocal
from app.models.organization import OrganizationCache
from app.pipeline.stages.organization import OrganizationEvidence, cache_expiry

logger = logging.getLogger(__name__)

# Bumped whenever the organisation check gains a signal or changes how it
# scores. Entries written by an older version are treated as misses rather
# than served: without this, adding LinkedIn and domain-age checks would have
# left every previously-seen issuer returning the old, thinner evidence for
# the full 7-day TTL.
CACHE_SCHEMA_VERSION = 2


class DatabaseOrgCache:
    """Reads and writes `organization_cache` rows.

    Opens its own short-lived session per operation. The pipeline runs in a
    background task whose request-scoped session is already closed, and a cache
    miss must never be able to fail a verification.
    """

    async def get(self, normalized_name: str) -> dict[str, Any] | None:
        """Return a cached lookup, or None when absent or expired."""
        if not normalized_name:
            return None

        async with SessionLocal() as session:
            result = await session.execute(
                select(OrganizationCache).where(
                    OrganizationCache.normalized_name == normalized_name
                )
            )
            entry = result.scalar_one_or_none()

            if entry is None:
                return None

            stale_schema = (entry.evidence or {}).get(
                "schema_version"
            ) != CACHE_SCHEMA_VERSION

            if entry.is_expired or stale_schema:
                # Dropped rather than refreshed in place: the caller is about
                # to perform a fresh lookup and will write a new row.
                await session.delete(entry)
                await session.commit()
                return None

            entry.hit_count += 1
            await session.commit()

            payload: dict[str, Any] = dict(entry.evidence or {})
            # Authoritative columns win over whatever the JSON blob holds, so a
            # schema change cannot silently serve stale shapes.
            payload.update(
                {
                    "exists": entry.exists,
                    "confidence": entry.confidence,
                    "primary_domain": entry.primary_domain,
                    "website_url": entry.website_url,
                    "website_title": entry.website_title,
                    "description": entry.description,
                    "has_valid_ssl": entry.has_valid_ssl,
                    "known_roles": entry.known_roles or [],
                    "source": entry.source,
                }
            )
            return payload

    async def put(self, evidence: OrganizationEvidence) -> None:
        """Store (or refresh) a successful lookup."""
        if not evidence.exists or not evidence.normalized:
            return

        # Persist the enrichment that is expensive to recompute. Candidate
        # probe results are deliberately excluded — they are large, and the
        # confirmed answer is what a cache hit needs.
        blob: dict[str, Any] = {
            "schema_version": CACHE_SCHEMA_VERSION,
            "registration": (
                evidence.registration.to_dict() if evidence.registration else None
            ),
            "wikidata": evidence.wikidata.to_dict() if evidence.wikidata else None,
            "dns": evidence.dns.to_dict() if evidence.dns else None,
            "social": evidence.social.to_dict() if evidence.social else None,
        }

        async with SessionLocal() as session:
            result = await session.execute(
                select(OrganizationCache).where(
                    OrganizationCache.normalized_name == evidence.normalized
                )
            )
            entry = result.scalar_one_or_none()

            if entry is None:
                entry = OrganizationCache(
                    normalized_name=evidence.normalized,
                    display_name=evidence.query[:300],
                    expires_at=cache_expiry(),
                )
                session.add(entry)

            entry.display_name = evidence.query[:300]
            entry.exists = evidence.exists
            entry.confidence = evidence.confidence
            entry.primary_domain = evidence.primary_domain
            entry.website_url = evidence.website_url
            entry.website_title = evidence.website_title
            entry.description = evidence.description
            entry.has_valid_ssl = evidence.has_valid_ssl
            entry.http_status = evidence.http_status
            entry.domain_age_days = evidence.domain_age_days
            entry.known_roles = evidence.known_roles
            entry.source = evidence.source
            entry.evidence = blob
            entry.expires_at = cache_expiry()

            await session.commit()

        logger.debug("Cached organisation lookup for %r", evidence.normalized)
