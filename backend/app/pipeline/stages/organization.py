"""Stage 4 — organisation existence and web-presence verification.

This is the stage that distinguishes Credifyer from the prior art. The
literature review found that blockchain systems verify *issuance* and forensic
systems verify *pixels*, but neither asks whether the organisation named on the
certificate exists at all (synopsis §B). The Axact case shows that is exactly
where large-scale credential fraud lives.

Method, adapted from the web-legitimacy features used in phishing and
e-commerce fraud detection (synopsis refs 36-40), which have not previously
been applied to certificate verification:

    1. Curated registry lookup   — known issuers resolve instantly, no network.
    2. Candidate domain probing  — derive plausible domains, resolve them over
                                   HTTPS and confirm the site is really theirs.
    3. Optional search API       — broader coverage when a key is configured.

Legitimacy signals collected: HTTPS reachability, certificate validity, name
agreement between the certificate and the site, and presence of the structural
pages (about / contact) that real organisations have and shell sites lack.

Critically, "no web presence found" is reported as INSUFFICIENT, never FAIL. A
small training provider with no website is not a forger, and treating absence
of evidence as evidence of absence would manufacture false accusations
(synopsis §G, efficiency issue 1).
"""

from __future__ import annotations

import asyncio
import logging
import re
import ssl
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import httpx
from rapidfuzz import fuzz

from app.core.config import settings
from app.pipeline.evidence import (
    CheckName,
    CheckResult,
    CheckStatus,
    Severity,
)
from app.pipeline.stages.extraction import normalise_org_name

logger = logging.getLogger(__name__)

# Curated issuers that resolve without a network round-trip. Keeps the common
# case fast and correct even offline. Extending this list is the cheapest way
# to improve coverage for a particular institution's intake.
KNOWN_ISSUERS: dict[str, dict[str, Any]] = {
    "sandip university": {
        "domain": "sandipuniversity.edu.in",
        "display": "Sandip University",
        "kind": "university",
    },
    "savitribai phule pune university": {
        "domain": "unipune.ac.in",
        "display": "Savitribai Phule Pune University",
        "kind": "university",
    },
    "indian institute of technology": {
        "domain": "iitsystem.ac.in",
        "display": "Indian Institute of Technology",
        "kind": "university",
    },
    "coursera": {"domain": "coursera.org", "display": "Coursera", "kind": "mooc"},
    "udemy": {"domain": "udemy.com", "display": "Udemy", "kind": "mooc"},
    "edx": {"domain": "edx.org", "display": "edX", "kind": "mooc"},
    "nptel": {"domain": "nptel.ac.in", "display": "NPTEL", "kind": "mooc"},
    "great learning": {
        "domain": "mygreatlearning.com",
        "display": "Great Learning",
        "kind": "mooc",
    },
    "internshala": {
        "domain": "internshala.com",
        "display": "Internshala",
        "kind": "platform",
    },
    "tata consultancy services": {
        "domain": "tcs.com",
        "display": "Tata Consultancy Services",
        "kind": "company",
    },
    "infosys": {"domain": "infosys.com", "display": "Infosys", "kind": "company"},
    "wipro": {"domain": "wipro.com", "display": "Wipro", "kind": "company"},
    "microsoft": {"domain": "microsoft.com", "display": "Microsoft", "kind": "company"},
    "google": {"domain": "google.com", "display": "Google", "kind": "company"},
    "amazon web services": {
        "domain": "aws.amazon.com",
        "display": "Amazon Web Services",
        "kind": "company",
    },
}

# TLDs tried when deriving candidate domains, most probable first.
_CANDIDATE_TLDS = (".com", ".org", ".in", ".edu.in", ".ac.in", ".net", ".io", ".edu")

# Structural pages real organisations almost always have.
_STRUCTURE_HINTS = ("about", "contact", "careers", "privacy", "team", "courses")

_STOPWORDS = {"the", "of", "and", "for", "a", "an", "at", "in", "on"}

# Minimum agreement between the certificate's organisation name and the name
# the discovered website gives for itself. Below this the site is treated as a
# different organisation, however healthy its TLS and HTTP status.
_MIN_NAME_AGREEMENT = 0.62


@dataclass(slots=True)
class DomainEvidence:
    """What was learned about one candidate domain."""

    domain: str
    url: str
    reachable: bool = False
    http_status: int | None = None
    https: bool = False
    ssl_valid: bool = False
    ssl_error: str | None = None
    title: str | None = None
    description: str | None = None
    name_similarity: float = 0.0
    structure_hits: list[str] = field(default_factory=list)
    content_sample: str = ""
    error: str | None = None

    @property
    def score(self) -> float:
        """0.0-1.0 legitimacy score for this domain."""
        if not self.reachable:
            return 0.0

        score = 0.0
        score += 0.30 if self.https and self.ssl_valid else 0.10
        # Name agreement is the strongest signal: a reachable domain proves a
        # website exists, not that it belongs to the named organisation.
        score += 0.40 * self.name_similarity
        score += 0.15 * min(1.0, len(self.structure_hits) / 3.0)
        if self.http_status and 200 <= self.http_status < 300:
            score += 0.15
        return round(min(1.0, score), 4)

    def to_dict(self) -> dict[str, Any]:
        return {
            "domain": self.domain,
            "url": self.url,
            "reachable": self.reachable,
            "http_status": self.http_status,
            "https": self.https,
            "ssl_valid": self.ssl_valid,
            "ssl_error": self.ssl_error,
            "title": self.title,
            "description": self.description,
            "name_similarity": round(self.name_similarity, 4),
            "structure_hits": self.structure_hits,
            "score": self.score,
            "error": self.error,
        }


@dataclass(slots=True)
class OrganizationEvidence:
    """Aggregate result of the organisation lookup."""

    query: str
    normalized: str
    exists: bool = False
    confidence: float = 0.0
    primary_domain: str | None = None
    website_url: str | None = None
    website_title: str | None = None
    description: str | None = None
    has_valid_ssl: bool = False
    http_status: int | None = None
    source: str = "web"
    candidates: list[DomainEvidence] = field(default_factory=list)
    known_roles: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "query": self.query,
            "normalized": self.normalized,
            "exists": self.exists,
            "confidence": round(self.confidence, 4),
            "primary_domain": self.primary_domain,
            "website_url": self.website_url,
            "website_title": self.website_title,
            "description": self.description,
            "has_valid_ssl": self.has_valid_ssl,
            "http_status": self.http_status,
            "source": self.source,
            "candidates": [c.to_dict() for c in self.candidates],
            "known_roles": self.known_roles,
            "notes": self.notes,
        }


def _significant_tokens(name: str) -> list[str]:
    """Meaningful words in an organisation name, for domain construction."""
    normalized = normalise_org_name(name)
    return [
        token
        for token in re.split(r"[\s&-]+", normalized)
        if token and token not in _STOPWORDS and len(token) > 1
    ]


def candidate_domains(name: str, limit: int) -> list[str]:
    """Derive plausible domains for an organisation name.

    Real organisations overwhelmingly own the obvious domain: the concatenated
    name, the acronym, or the first significant word.
    """
    tokens = _significant_tokens(name)
    if not tokens:
        return []

    stems: list[str] = []
    joined = "".join(tokens)
    if 2 < len(joined) <= 30:
        stems.append(joined)

    # Acronym, which is how most universities are actually addressed.
    if len(tokens) >= 2:
        acronym = "".join(token[0] for token in tokens)
        if 2 < len(acronym) <= 8:
            stems.append(acronym)

    if len(tokens[0]) > 3:
        stems.append(tokens[0])

    if len(tokens) >= 2:
        hyphenated = "-".join(tokens)
        if len(hyphenated) <= 32:
            stems.append(hyphenated)

    domains: list[str] = []
    seen: set[str] = set()
    # Interleave by TLD rather than by stem, so the most likely stem gets tried
    # on .com before a weaker stem gets tried on anything.
    for tld in _CANDIDATE_TLDS:
        for stem in stems:
            domain = f"{stem}{tld}"
            if domain not in seen:
                seen.add(domain)
                domains.append(domain)
            if len(domains) >= limit:
                return domains
    return domains


def _extract_page_facts(html: str) -> tuple[str | None, str | None, list[str], str]:
    """Pull title, meta description, structural links and a text sample."""
    try:
        from selectolax.parser import HTMLParser
    except ImportError:  # pragma: no cover - dependency guard
        return None, None, [], ""

    try:
        tree = HTMLParser(html)
    except Exception:
        return None, None, [], ""

    title_node = tree.css_first("title")
    title = title_node.text(strip=True)[:300] if title_node else None

    description: str | None = None
    for selector in (
        'meta[name="description"]',
        'meta[property="og:description"]',
    ):
        node = tree.css_first(selector)
        if node:
            content = node.attributes.get("content")
            if content:
                description = content.strip()[:500]
                break

    structure_hits: list[str] = []
    for anchor in tree.css("a")[:300]:
        href = (anchor.attributes.get("href") or "").lower()
        label = anchor.text(strip=True).lower()
        for hint in _STRUCTURE_HINTS:
            if hint in structure_hits:
                continue
            if hint in href or hint == label:
                structure_hits.append(hint)

    body = tree.css_first("body")
    sample = re.sub(r"\s+", " ", body.text(separator=" ", strip=True))[:4000] if body else ""

    return title, description, structure_hits, sample


def _name_similarity(org_name: str, *haystacks: str | None) -> float:
    """How strongly the page identifies itself as this organisation."""
    tokens = _significant_tokens(org_name)
    if not tokens:
        return 0.0

    best = 0.0
    normalized_org = " ".join(tokens)

    for haystack in haystacks:
        if not haystack:
            continue
        lowered = haystack.lower()
        # partial_ratio tolerates the boilerplate that surrounds the name in a
        # page title ("Acme Technologies | Home | Careers").
        ratio = fuzz.partial_ratio(normalized_org, lowered) / 100.0

        # Token coverage guards against partial_ratio's habit of scoring a
        # single shared word highly.
        present = sum(1 for token in tokens if token in lowered)
        coverage = present / len(tokens)

        best = max(best, min(ratio, 0.35 + 0.65 * coverage))

    return round(best, 4)


async def _probe_domain(
    client: httpx.AsyncClient, domain: str, org_name: str
) -> DomainEvidence:
    """Fetch one candidate domain and score its legitimacy."""
    url = f"https://{domain}"
    evidence = DomainEvidence(domain=domain, url=url)

    try:
        response = await client.get(url, follow_redirects=True)
        evidence.reachable = True
        evidence.http_status = response.status_code
        evidence.https = str(response.url).startswith("https://")
        evidence.ssl_valid = evidence.https  # reaching it over TLS validated it
        evidence.url = str(response.url)

        if 200 <= response.status_code < 300:
            content_type = response.headers.get("content-type", "")
            if "html" in content_type.lower():
                title, description, structure, sample = _extract_page_facts(response.text)
                evidence.title = title
                evidence.description = description
                evidence.structure_hits = structure
                evidence.content_sample = sample
                evidence.name_similarity = _name_similarity(
                    org_name, title, description, sample[:1500]
                )

    except ssl.SSLCertVerificationError as exc:
        # The host exists but presents an invalid certificate — itself a
        # legitimacy signal from the phishing-detection literature.
        evidence.reachable = True
        evidence.https = True
        evidence.ssl_valid = False
        evidence.ssl_error = str(exc)[:200]
    except (httpx.ConnectError, httpx.ConnectTimeout, httpx.ReadTimeout):
        evidence.reachable = False
    except Exception as exc:  # pragma: no cover - network is unpredictable
        evidence.error = f"{type(exc).__name__}: {exc}"[:200]

    return evidence


async def _search_api_lookup(org_name: str) -> list[str]:
    """Discover domains via a configured search API. Optional."""
    if settings.SEARCH_API_PROVIDER == "none" or not settings.SEARCH_API_KEY:
        return []

    provider = settings.SEARCH_API_PROVIDER
    query = f"{org_name} official website"

    try:
        async with httpx.AsyncClient(timeout=settings.ORG_HTTP_TIMEOUT_SECONDS) as client:
            if provider == "brave":
                response = await client.get(
                    "https://api.search.brave.com/res/v1/web/search",
                    params={"q": query, "count": 5},
                    headers={
                        "X-Subscription-Token": settings.SEARCH_API_KEY,
                        "Accept": "application/json",
                    },
                )
                payload = response.json()
                results = payload.get("web", {}).get("results", [])
                return [r["url"] for r in results if r.get("url")][:5]

            if provider == "tavily":
                response = await client.post(
                    "https://api.tavily.com/search",
                    json={
                        "api_key": settings.SEARCH_API_KEY,
                        "query": query,
                        "max_results": 5,
                    },
                )
                payload = response.json()
                return [r["url"] for r in payload.get("results", []) if r.get("url")][:5]

            if provider == "serpapi":
                response = await client.get(
                    "https://serpapi.com/search",
                    params={
                        "q": query,
                        "api_key": settings.SEARCH_API_KEY,
                        "num": 5,
                        "engine": "google",
                    },
                )
                payload = response.json()
                return [
                    r["link"] for r in payload.get("organic_results", []) if r.get("link")
                ][:5]
    except Exception as exc:
        logger.warning("Search API (%s) lookup failed: %s", provider, exc)

    return []


def _domain_from_url(url: str) -> str | None:
    try:
        import tldextract

        parts = tldextract.extract(url)
        if parts.domain and parts.suffix:
            return f"{parts.domain}.{parts.suffix}"
    except Exception:  # pragma: no cover
        match = re.search(r"https?://([^/]+)", url)
        if match:
            return match.group(1)
    return None


async def verify_organization(org_name: str | None) -> OrganizationEvidence:
    """Verify that an organisation exists and has a legitimate web presence."""
    if not org_name or not org_name.strip():
        evidence = OrganizationEvidence(query="", normalized="")
        evidence.notes.append("No organisation name was extracted from the certificate.")
        return evidence

    normalized = normalise_org_name(org_name)
    evidence = OrganizationEvidence(query=org_name, normalized=normalized)

    # --- 1. Curated registry: instant, offline, authoritative ---------------
    for known_key, entry in KNOWN_ISSUERS.items():
        if known_key in normalized or fuzz.ratio(known_key, normalized) >= 90:
            evidence.exists = True
            evidence.confidence = 0.97
            evidence.primary_domain = entry["domain"]
            evidence.website_url = f"https://{entry['domain']}"
            evidence.website_title = entry["display"]
            evidence.has_valid_ssl = True
            evidence.source = "registry"
            evidence.notes.append(
                f"Matched the curated registry of known issuers as "
                f"{entry['display']} ({entry['kind']})."
            )
            return evidence

    if not settings.ORG_VERIFICATION_ENABLED:
        evidence.notes.append("Organisation verification is disabled by configuration.")
        return evidence

    # --- 2. Assemble candidate domains --------------------------------------
    domains = candidate_domains(org_name, settings.ORG_MAX_CANDIDATES)

    searched = await _search_api_lookup(org_name)
    if searched:
        evidence.source = "search_api"
        for url in searched:
            domain = _domain_from_url(url)
            # Search results go to the front: they are better evidence than a
            # guessed domain.
            if domain and domain not in domains:
                domains.insert(0, domain)

    if not domains:
        evidence.notes.append(
            "The organisation name did not yield any candidate domains to check."
        )
        return evidence

    domains = domains[: settings.ORG_MAX_CANDIDATES]

    # --- 3. Probe candidates concurrently, under a total time budget --------
    limits = httpx.Limits(max_connections=settings.ORG_MAX_CANDIDATES)
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(settings.ORG_HTTP_TIMEOUT_SECONDS),
        headers={
            "User-Agent": settings.ORG_USER_AGENT,
            "Accept": "text/html,application/xhtml+xml",
            "Accept-Language": "en",
        },
        limits=limits,
        follow_redirects=True,
    ) as client:
        try:
            results = await asyncio.wait_for(
                asyncio.gather(
                    *(_probe_domain(client, domain, org_name) for domain in domains),
                    return_exceptions=True,
                ),
                timeout=settings.ORG_TOTAL_BUDGET_SECONDS,
            )
        except TimeoutError:
            evidence.notes.append(
                "The organisation lookup exceeded its "
                f"{settings.ORG_TOTAL_BUDGET_SECONDS:.0f}s budget and was cut short."
            )
            results = []

    evidence.candidates = [r for r in results if isinstance(r, DomainEvidence)]

    # --- 4. Decide -----------------------------------------------------------
    scored = sorted(evidence.candidates, key=lambda c: c.score, reverse=True)
    best = scored[0] if scored else None

    # Name agreement is a GATE, not merely a weighted term. A reachable domain
    # proves only that *a* website exists there; without the site identifying
    # itself as the named organisation, that is no evidence at all.
    #
    # Real failure this prevents: a certificate naming the fictitious
    # "Zentherix Global Institute of Applied Sciences" resolved to a genuine
    # but unrelated software company at zentherix.com. HTTPS, valid TLS and a
    # 200 response carried the weighted score over the line on 48% name
    # agreement — verifying the wrong organisation entirely.
    if best is not None and best.name_similarity < _MIN_NAME_AGREEMENT:
        evidence.confidence = round(best.score, 4)
        evidence.notes.append(
            f"A website was found at {best.domain}, but it identifies itself "
            f"as {best.title or 'something else'!r} — only "
            f"{best.name_similarity:.0%} agreement with "
            f"'{org_name}'. That is too weak to treat as the same "
            "organisation."
        )
        return evidence

    if best is None or best.score < 0.35:
        reachable = [c for c in evidence.candidates if c.reachable]
        if reachable and best:
            # Something answered, but it did not identify itself as this
            # organisation — a parked domain or an unrelated site.
            evidence.notes.append(
                f"{len(reachable)} candidate domain(s) responded, but none "
                f"identified themselves as '{org_name}' "
                f"(best name match {best.name_similarity:.0%})."
            )
        else:
            evidence.notes.append(
                f"No reachable website was found for '{org_name}' among "
                f"{len(domains)} candidate domain(s) checked."
            )
        evidence.confidence = round(best.score if best else 0.0, 4)
        return evidence

    evidence.exists = True
    evidence.confidence = best.score
    evidence.primary_domain = best.domain
    evidence.website_url = best.url
    evidence.website_title = best.title
    evidence.description = best.description
    evidence.has_valid_ssl = best.ssl_valid
    evidence.http_status = best.http_status
    evidence.notes.append(
        f"Found a live website at {best.url} whose content matches "
        f"'{org_name}' with {best.name_similarity:.0%} name agreement."
    )
    if best.content_sample:
        # Handed to the role-plausibility stage so it need not refetch the site.
        evidence.known_roles = _harvest_role_terms(best.content_sample)

    return evidence


_ROLE_TERM_PATTERN = re.compile(
    r"\b((?:senior|junior|lead|associate|assistant|principal)?\s*"
    r"(?:software|web|data|machine\s+learning|ml|ai|full[\s-]?stack|front[\s-]?end|"
    r"back[\s-]?end|mobile|android|ios|cloud|devops|qa|test|business|marketing|"
    r"sales|hr|finance|research|design|ux|ui|product|project|network|security)"
    r"\s*(?:engineer|developer|analyst|scientist|intern|internship|designer|"
    r"manager|consultant|associate|specialist|architect|administrator|trainee))\b",
    re.IGNORECASE,
)


def _harvest_role_terms(text: str) -> list[str]:
    """Collect role/programme terms the organisation's own site mentions."""
    found: list[str] = []
    for match in _ROLE_TERM_PATTERN.finditer(text):
        term = re.sub(r"\s+", " ", match.group(1)).strip().lower()
        if term and term not in found:
            found.append(term)
        if len(found) >= 40:
            break
    return found


def build_check(evidence: OrganizationEvidence, duration_ms: int) -> CheckResult:
    """Turn organisation evidence into a CheckResult for the record."""
    result = CheckResult(
        name=CheckName.ORGANIZATION,
        status=CheckStatus.INSUFFICIENT,
        score=0.0,
        duration_ms=duration_ms,
    )

    if not evidence.query:
        result.add(
            "org.no_name",
            "No issuing organisation could be read from the certificate, so "
            "its existence could not be checked.",
            Severity.MEDIUM,
        )
        result.confidence = 0.0
        return result

    if evidence.exists:
        result.status = CheckStatus.PASS
        result.score = evidence.confidence
        result.confidence = 0.95 if evidence.source == "registry" else 0.85
        result.add(
            "org.exists",
            f"'{evidence.query}' has a verifiable web presence at "
            f"{evidence.primary_domain}.",
            Severity.INFO,
            source=evidence.website_url,
            domain=evidence.primary_domain,
            title=evidence.website_title,
            match_source=evidence.source,
        )
        if evidence.has_valid_ssl:
            result.add(
                "org.ssl_valid",
                "The organisation's website presents a valid TLS certificate.",
                Severity.INFO,
                source=evidence.website_url,
            )
        else:
            result.add(
                "org.ssl_invalid",
                "The organisation's website does not present a valid TLS "
                "certificate, which is unusual for an established organisation.",
                Severity.LOW,
                source=evidence.website_url,
            )
        return result

    # Not found. Distinguish "nothing answered" (insufficient) from "something
    # answered and it is not them" (a real negative signal).
    responded = [c for c in evidence.candidates if c.reachable]
    if responded:
        result.status = CheckStatus.WARN
        result.score = 0.25
        result.confidence = 0.6
        result.add(
            "org.presence_mismatch",
            f"Websites were found at the expected domains for "
            f"'{evidence.query}', but none identify themselves as that "
            "organisation.",
            Severity.MEDIUM,
            domains_checked=[c.domain for c in responded],
        )
    else:
        result.status = CheckStatus.INSUFFICIENT
        result.score = 0.0
        result.confidence = 0.0
        result.add(
            "org.no_presence",
            f"No web presence was found for '{evidence.query}'. This is "
            "reported as insufficient evidence, not as a failure — smaller or "
            "informal issuers legitimately have no website.",
            Severity.LOW,
            domains_checked=[c.domain for c in evidence.candidates],
        )

    for note in evidence.notes:
        result.add("org.note", note, Severity.INFO)

    return result


def cache_expiry() -> datetime:
    """When a freshly written cache entry should expire."""
    from datetime import timedelta

    return datetime.now(UTC) + timedelta(hours=settings.ORG_CACHE_TTL_HOURS)


async def verify_with_timing(
    org_name: str | None,
) -> tuple[OrganizationEvidence, CheckResult]:
    """Run the lookup and package it as a timed CheckResult."""
    started = time.perf_counter()
    evidence = await verify_organization(org_name)
    duration_ms = int((time.perf_counter() - started) * 1000)
    return evidence, build_check(evidence, duration_ms)
