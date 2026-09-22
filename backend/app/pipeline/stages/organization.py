"""Stage 4 — organisation existence and web-presence verification.

This is the stage that distinguishes Credifyer from the prior art. The
literature review found that blockchain systems verify *issuance* and forensic
systems verify *pixels*, but neither asks whether the organisation named on the
certificate exists at all (synopsis §B). The Axact case shows that is exactly
where large-scale credential fraud lives.

Verification runs in three phases:

    1. DISCOVERY — find the organisation's real website
         registry    curated known issuers, instant and offline
         Wikidata    authoritative official-website records
         search      keyless web search (DuckDuckGo) or a configured API
         derived     guessed domains, as a last resort

    2. PROBING — establish what is actually at each candidate domain
         DNS         does it resolve, does it run mail
         HTTP/TLS    is it reachable, is the certificate valid
         content     does the site identify itself as this organisation
         parking     is it a real site or a for-sale placeholder

    3. LEGITIMACY — weigh the evidence
         RDAP domain age, Wikidata corroboration, site structure, mail records

Two rules govern the outcome:

* **Name agreement is a gate, not a weighted term.** A reachable domain proves
  a website exists, not that it belongs to the named organisation.
* **"Not found" is INSUFFICIENT, never FAIL.** A small training provider with
  no website is not a forger, and treating absence of evidence as evidence of
  absence would manufacture false accusations (synopsis §G, issue 1).
"""

from __future__ import annotations

import asyncio
import logging
import re
import ssl
import time
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any, Protocol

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
from app.services.web_intel import (
    DnsFacts,
    DomainRegistration,
    SearchOutcome,
    SocialPresence,
    WikidataEntity,
    extract_social_links,
    find_linkedin_page,
    looks_parked,
    lookup_dns,
    lookup_registration,
    lookup_wikidata,
    search_for_domains,
)

logger = logging.getLogger(__name__)

# Curated issuers that resolve without a network round-trip. Keeps the common
# case instant and correct even offline.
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
    "university of mumbai": {
        "domain": "mu.ac.in",
        "display": "University of Mumbai",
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

_CANDIDATE_TLDS = (".com", ".org", ".in", ".edu.in", ".ac.in", ".net", ".io", ".edu")

_STRUCTURE_HINTS = ("about", "contact", "careers", "privacy", "team", "courses")

_STOPWORDS = {"the", "of", "and", "for", "a", "an", "at", "in", "on"}


class OrgCache(Protocol):
    """Cache of previous organisation lookups.

    Organisation verification is the slowest check in the pipeline because it
    depends on external lookups. Caching it is the remedy the synopsis names
    for that cost (§G, issue 4).
    """

    async def get(self, normalized_name: str) -> dict[str, Any] | None: ...

    async def put(self, evidence: OrganizationEvidence) -> None: ...


@dataclass(slots=True)
class DomainEvidence:
    """What was learned about one candidate domain."""

    domain: str
    url: str
    source: str = "derived"
    """Where the candidate came from: registry | wikidata | search | derived."""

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

    parked: bool = False
    parked_reason: str | None = None

    dns: DnsFacts | None = None
    registration: DomainRegistration | None = None
    social: SocialPresence | None = None
    error: str | None = None

    content_read: bool = False
    """Whether the page body was actually retrieved and parsed.

    A WAF block page returns HTTP 403 with no content. Without this flag the
    empty result was indistinguishable from a real page carrying no social
    links, and the report stated "no LinkedIn page was found" for sites it had
    never managed to read."""

    @property
    def score(self) -> float:
        """0.0-1.0 legitimacy score for this domain."""
        if not self.reachable or self.parked:
            return 0.0

        score = 0.0

        # Name agreement dominates: everything else establishes that *a* site
        # exists, only this establishes whose it is.
        score += 0.35 * self.name_similarity

        if self.https and self.ssl_valid:
            score += 0.15
        elif self.reachable:
            score += 0.04

        if self.http_status and 200 <= self.http_status < 300:
            score += 0.10

        score += 0.10 * min(1.0, len(self.structure_hits) / 3.0)

        if self.dns and self.dns.has_mail:
            score += 0.08

        # Social profiles the site publishes for itself. A LinkedIn company
        # page is the strongest of these for an employer, so it is weighted
        # above the rest combined.
        if self.social is not None:
            if self.social.has_linkedin:
                score += 0.08
            score += 0.04 * min(1.0, self.social.count / 3.0)

        if self.registration is not None:
            age_days = self.registration.age_days
            if age_days is not None:
                if age_days >= settings.DOMAIN_AGE_ESTABLISHED_DAYS:
                    score += 0.10
                elif age_days >= settings.DOMAIN_AGE_SUSPICIOUS_DAYS:
                    score += 0.05

        # A domain Wikidata records as this organisation's official site is
        # independently corroborated, not merely guessed.
        if self.source in ("wikidata", "registry"):
            score += 0.10
        # No bonus for "certificate": the issuer printed it, so it evidences
        # which domain to examine, not that the domain is legitimate.

        return round(min(1.0, score), 4)

    def to_dict(self) -> dict[str, Any]:
        return {
            "domain": self.domain,
            "url": self.url,
            "source": self.source,
            "reachable": self.reachable,
            "http_status": self.http_status,
            "https": self.https,
            "ssl_valid": self.ssl_valid,
            "ssl_error": self.ssl_error,
            "title": self.title,
            "description": self.description,
            "name_similarity": round(self.name_similarity, 4),
            "structure_hits": self.structure_hits,
            "parked": self.parked,
            "parked_reason": self.parked_reason,
            "dns": self.dns.to_dict() if self.dns else None,
            "registration": (
                self.registration.to_dict() if self.registration else None
            ),
            "social": self.social.to_dict() if self.social else None,
            "content_read": self.content_read,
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
    wikidata: WikidataEntity | None = None
    registration: DomainRegistration | None = None
    dns: DnsFacts | None = None
    social: SocialPresence | None = None

    known_roles: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    from_cache: bool = False

    timed_out: bool = False
    """True when the lookup was cancelled before reaching a conclusion."""

    content_read: bool = False
    """Whether the organisation's homepage could actually be read."""

    search_available: bool = True
    """Whether web-search discovery actually ran.

    A throttled search and an organisation with no web presence produce the
    same empty result. Recording which happened keeps a tool outage from
    reading as evidence against the certificate."""

    wikidata_checked: bool = False
    """Whether Wikidata was actually consulted.

    Distinguishes "looked and found nothing" from "never looked". Reporting
    "no entry was found" when no lookup happened is a claim the evidence does
    not support.
    """

    @property
    def domain_age_days(self) -> int | None:
        return self.registration.age_days if self.registration else None

    @property
    def sectors(self) -> list[str]:
        """Sectors implied by the Wikidata entity type, if any."""
        return self.wikidata.sectors if self.wikidata else []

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
            "wikidata": self.wikidata.to_dict() if self.wikidata else None,
            "registration": (
                self.registration.to_dict() if self.registration else None
            ),
            "dns": self.dns.to_dict() if self.dns else None,
            "social": self.social.to_dict() if self.social else None,
            "known_roles": self.known_roles,
            "notes": self.notes,
            "from_cache": self.from_cache,
            "wikidata_checked": self.wikidata_checked,
            "search_available": self.search_available,
        }


# ------------------------------------------------------------- discovery ---


def _significant_tokens(name: str) -> list[str]:
    normalized = normalise_org_name(name)
    return [
        token
        for token in re.split(r"[\s&-]+", normalized)
        if token and token not in _STOPWORDS and len(token) > 1
    ]


def candidate_domains(name: str, limit: int) -> list[str]:
    """Derive plausible domains for an organisation name.

    A weak last resort, used only when discovery found nothing. Real
    organisations often do own the obvious domain, but an unrelated party owns
    it just as often — which is why the name-agreement gate exists.
    """
    tokens = _significant_tokens(name)
    if not tokens:
        return []

    stems: list[str] = []
    joined = "".join(tokens)
    if 2 < len(joined) <= 30:
        stems.append(joined)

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
    # Interleave by TLD so the strongest stem is tried on .com before a weaker
    # stem is tried on anything.
    for tld in _CANDIDATE_TLDS:
        for stem in stems:
            domain = f"{stem}{tld}"
            if domain not in seen:
                seen.add(domain)
                domains.append(domain)
            if len(domains) >= limit:
                return domains
    return domains


def _domain_of(url: str) -> str | None:
    try:
        import tldextract

        parts = tldextract.extract(url)
        if parts.domain and parts.suffix:
            return f"{parts.domain}.{parts.suffix}".lower()
    except Exception:
        match = re.search(r"https?://([^/]+)", url)
        if match:
            return match.group(1).lower()
    return None


# --------------------------------------------------------------- probing ---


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
    for selector in ('meta[name="description"]', 'meta[property="og:description"]'):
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
    sample = (
        re.sub(r"\s+", " ", body.text(separator=" ", strip=True))[:5000]
        if body
        else ""
    )

    return title, description, structure_hits, sample


# Industry and structural words that appear in thousands of organisation
# names. They carry little identifying power, and companies routinely drop
# them in their own branding — "Zensar Technologies" titles its homepage
# "Zensar". Weighting them equally with the distinctive part of the name made
# correct sites fail the agreement gate.
_GENERIC_NAME_TOKENS = frozenset(
    {
        "technologies", "technology", "solutions", "systems", "services",
        "software", "digital", "infotech", "labs", "laboratories",
        "consultancy", "consulting", "industries", "enterprises", "group",
        "international", "global", "worldwide", "corporation", "company",
        "institute", "institution", "university", "college", "academy",
        "school", "centre", "center", "foundation", "trust", "society",
        "association", "council", "board", "department", "division",
        "private", "public", "national", "regional", "india", "indian",
    }
)


def _name_variants(tokens: list[str]) -> set[str]:
    """Compact forms an organisation might use in its own domain name.

    Institutions routinely brand by abbreviation — "MIT World Peace
    University" runs mitwpu.edu.in and titles its homepage "MIT-WPU". Matching
    only the full name rejects the organisation's real website.

    Every variant combines at least two tokens. A bare first token would let
    an unrelated "Brightpath Academy" satisfy a claim from "Brightpath Global
    Academy of Excellence".
    """
    if len(tokens) < 2:
        return set()

    variants: set[str] = set()

    concatenated = "".join(tokens)
    if len(concatenated) >= 4:
        variants.add(concatenated)

    acronym = "".join(token[0] for token in tokens)
    if len(acronym) >= 4:
        variants.add(acronym)

    # First word spelled out, remainder abbreviated: "mit" + "wpu".
    tail_acronym = "".join(token[0] for token in tokens[1:])
    if len(tail_acronym) >= 2:
        variants.add(tokens[0] + tail_acronym)

    # First two words spelled out, remainder dropped: "larsen" + "toubro".
    if len(tokens) >= 2:
        pair = tokens[0] + tokens[1]
        if len(pair) >= 6:
            variants.add(pair)

    return {variant for variant in variants if len(variant) >= 4}


def _domain_label(domain: str | None) -> str:
    """The registrable label of a domain: 'mitwpu.edu.in' -> 'mitwpu'."""
    if not domain:
        return ""
    return re.sub(r"[^a-z0-9]", "", domain.split(".")[0].lower())


def _name_similarity(
    org_name: str, *haystacks: str | None, domain: str | None = None
) -> float:
    """How strongly a page identifies itself as this organisation."""
    tokens = _significant_tokens(org_name)
    if not tokens:
        return 0.0

    # The domain itself is specific evidence of identity — far more so than
    # marketing copy, which is why an abbreviated variant matching it counts
    # as strong agreement on its own.
    label = _domain_label(domain)
    if label:
        # The DOMAIN must contain the multi-token variant, not the reverse.
        # Testing `label in variant` too let any domain equal to the first
        # token alone match — "quantavia.net" satisfied a claim from
        # "Quantavia Institute of Advanced Learning" because "quantavia" is a
        # substring of the variant "quantaviaial".
        for variant in _name_variants(tokens):
            if variant in label:
                return 0.85

    # Weight the distinctive part of the name above the generic part. Finding
    # "zensar" matters far more than finding "technologies".
    weights = [0.25 if token in _GENERIC_NAME_TOKENS else 1.0 for token in tokens]
    total_weight = sum(weights) or 1.0

    best = 0.0
    normalized_org = " ".join(tokens)
    distinctive = [
        token for token, weight in zip(tokens, weights, strict=True) if weight == 1.0
    ]

    for haystack in haystacks:
        if not haystack:
            continue
        lowered = haystack.lower()

        # partial_ratio tolerates the boilerplate around a name in a page
        # title ("Acme Technologies | Home | Careers").
        ratio = fuzz.partial_ratio(normalized_org, lowered) / 100.0

        # Weighted token coverage guards against partial_ratio scoring a
        # single shared word highly.
        present = sum(
            weight
            for token, weight in zip(tokens, weights, strict=True)
            if token in lowered
        )
        coverage = present / total_weight

        # The cap rises from a low base with coverage. An earlier `0.35 +
        # 0.65 * coverage` cleared the 0.62 gate at only half the name
        # matching, letting "Brightpath Academy" satisfy a claim from
        # "Brightpath Global Academy of Excellence".
        score = min(max(ratio, coverage * 0.9), 0.15 + 0.85 * coverage)

        # Every distinctive token present is strong agreement on its own, even
        # if the site omits the generic remainder of the legal name.
        if distinctive and all(token in lowered for token in distinctive):
            score = max(score, 0.80)

        best = max(best, score)

    return round(min(1.0, best), 4)


async def _probe_domain(
    client: httpx.AsyncClient, domain: str, org_name: str, source: str
) -> DomainEvidence:
    """Resolve, fetch and assess one candidate domain."""
    evidence = DomainEvidence(domain=domain, url=f"https://{domain}", source=source)

    # DNS runs alongside the fetch rather than gating it. Gating on DNS made
    # any resolver hiccup mark a live site unreachable — a 4s timeout on
    # zensar.com was enough to lose the correct, Wikidata-confirmed domain.
    # Only NXDOMAIN is authoritative enough to skip the fetch.
    dns_task = asyncio.create_task(lookup_dns(domain))

    try:
        dns_facts = await asyncio.wait_for(
            asyncio.shield(dns_task), timeout=settings.DNS_TIMEOUT_SECONDS
        )
        evidence.dns = dns_facts
        if dns_facts.nxdomain:
            evidence.reachable = False
            return evidence
    except TimeoutError:
        # Let it finish in the background; the fetch is the real test.
        pass

    try:
        response = await client.get(evidence.url, follow_redirects=True)
        evidence.reachable = True
        evidence.http_status = response.status_code
        evidence.https = str(response.url).startswith("https://")
        evidence.ssl_valid = evidence.https  # reaching it over TLS validated it
        evidence.url = str(response.url)

        if 200 <= response.status_code < 300:
            content_type = response.headers.get("content-type", "")
            if "html" in content_type.lower():
                title, description, structure, sample = _extract_page_facts(
                    response.text
                )
                evidence.title = title
                evidence.description = description
                evidence.structure_hits = structure
                evidence.content_sample = sample
                evidence.name_similarity = _name_similarity(
                    org_name, title, description, sample[:2000], domain=domain
                )

                parked, reason = looks_parked(title, sample, response.text)
                evidence.parked = parked
                evidence.parked_reason = reason

                # The page is already fetched and parsed, so reading the
                # footer's social links costs nothing extra — and is far more
                # reliable than probing LinkedIn or Instagram directly, both
                # of which serve bots a login wall.
                evidence.social = extract_social_links(response.text)

                # Only claim the content was read when there is content. A
                # client-rendered shell yields a title but no body, and
                # treating that as "read" made the report state that the
                # organisation has no social profiles when the page listing
                # them had simply not been executed.
                evidence.content_read = len(sample.strip()) >= 180

    except ssl.SSLCertVerificationError as exc:
        # The host exists but presents an invalid certificate — itself a
        # legitimacy signal from the phishing-detection literature.
        evidence.reachable = True
        evidence.https = True
        evidence.ssl_valid = False
        evidence.ssl_error = str(exc)[:200]
    except (httpx.ConnectError, httpx.ConnectTimeout, httpx.ReadTimeout):
        evidence.reachable = False
    except Exception as exc:  # pragma: no cover - the network is unpredictable
        evidence.error = f"{type(exc).__name__}: {exc}"[:200]

    # Collect the DNS result if it arrived while the fetch was in flight.
    if evidence.dns is None:
        if dns_task.done() and not dns_task.cancelled():
            try:
                evidence.dns = dns_task.result()
            except Exception:
                evidence.dns = None
        else:
            dns_task.cancel()

    return evidence


# ------------------------------------------------------------ orchestration ---


async def verify_organization(
    org_name: str | None,
    cache: OrgCache | None = None,
    reference_date: date | None = None,
    printed_domain: str | None = None,
) -> OrganizationEvidence:
    """Verify that an organisation exists and has a legitimate web presence.

    `reference_date` is a date claimed by the certificate (its start or issue
    date). When supplied it is cross-checked against the organisation's
    recorded founding date and its domain registration — a certificate
    predating the organisation that issued it is a contradiction.
    """
    if not org_name or not org_name.strip():
        # A printed verification domain is still something to check even when
        # the organisation's name could not be read. Fall back to the domain's
        # own label as the query so the lookup can proceed.
        if printed_domain:
            org_name = _domain_label(printed_domain) or printed_domain
        else:
            evidence = OrganizationEvidence(query="", normalized="")
            evidence.notes.append(
                "No organisation name was extracted from the certificate."
            )
            return evidence

    normalized = normalise_org_name(org_name)
    evidence = OrganizationEvidence(query=org_name, normalized=normalized)

    # --- 0. Cache ------------------------------------------------------------
    if cache is not None:
        try:
            cached = await cache.get(normalized)
            if cached:
                return _from_cache(org_name, normalized, cached)
        except Exception as exc:  # pragma: no cover - cache is an optimisation
            logger.debug("Organisation cache read failed: %s", exc)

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

            # The registry supplies the domain, not the legitimacy evidence.
            # Enrich it anyway: skipping this made the report state "no
            # Wikidata entry was found" for organisations that were never
            # looked up — asserting a negative the evidence did not support.
            await _enrich(evidence, entry["domain"], org_name, reference_date)

            if cache is not None:
                await _safe_put(cache, evidence)
            return evidence

    if not settings.ORG_VERIFICATION_ENABLED:
        evidence.notes.append(
            "Organisation verification is disabled by configuration."
        )
        return evidence

    try:
        evidence = await asyncio.wait_for(
            _run_discovery(evidence, org_name, reference_date, printed_domain),
            timeout=settings.ORG_TOTAL_BUDGET_SECONDS,
        )
    except TimeoutError:
        # `_run_discovery` mutates the evidence it was given, so a cancellation
        # leaves a partially-populated record. Mark it explicitly: presenting a
        # half-finished lookup as "no web presence found" would turn a timeout
        # into evidence against the certificate.
        evidence.timed_out = True
        evidence.exists = False
        evidence.notes.append(
            "The organisation lookup exceeded its "
            f"{settings.ORG_TOTAL_BUDGET_SECONDS:.0f}s budget and was cut "
            "short before it could reach a conclusion."
        )

    if cache is not None and evidence.exists:
        await _safe_put(cache, evidence)

    return evidence


async def _run_discovery(
    evidence: OrganizationEvidence,
    org_name: str,
    reference_date: date | None,
    printed_domain: str | None = None,
) -> OrganizationEvidence:
    """Discovery, probing and legitimacy assessment, under the time budget."""
    limits = httpx.Limits(max_connections=settings.ORG_MAX_CANDIDATES + 4)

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
        # --- 2. Discovery, concurrently -------------------------------------
        wikidata_task = asyncio.create_task(lookup_wikidata(org_name, client))
        search_task = asyncio.create_task(search_for_domains(org_name, client))

        wikidata_result, search_result = await asyncio.gather(
            wikidata_task, search_task, return_exceptions=True
        )

        wikidata = (
            wikidata_result if isinstance(wikidata_result, WikidataEntity) else None
        )
        evidence.wikidata = wikidata
        evidence.wikidata_checked = not isinstance(wikidata_result, BaseException)

        search = (
            search_result
            if isinstance(search_result, SearchOutcome)
            else SearchOutcome(available=False, error="the search step failed")
        )
        evidence.search_available = search.available
        searched = search.domains

        # Ordered candidate list, strongest provenance first.
        candidates: list[tuple[str, str]] = []
        seen: set[str] = set()

        def add(domain: str | None, source: str) -> None:
            if not domain or domain in seen:
                return
            seen.add(domain)
            candidates.append((domain, source))

        # The domain printed on the certificate goes first. It is what the
        # issuer directs a verifier to, so it is the thing to check — though
        # being printed by the issuer, it is checked, never trusted.
        if printed_domain:
            add(printed_domain, "certificate")

        if wikidata and wikidata.official_site:
            add(_domain_of(wikidata.official_site), "wikidata")

        for domain in searched:
            add(domain, "search")

        # Guessed domains are the weakest source and the slowest to rule out
        # (each one costs a DNS timeout when it does not exist). Skip them
        # entirely once an authoritative source has supplied a domain —
        # probing eight guesses alongside a Wikidata-confirmed answer only
        # spends the time budget.
        has_authoritative = any(
            source in ("wikidata", "certificate") for _domain, source in candidates
        )
        if not has_authoritative:
            derived_budget = max(2, settings.ORG_MAX_CANDIDATES - len(candidates))
            for domain in candidate_domains(org_name, derived_budget):
                add(domain, "derived")

        if not candidates:
            evidence.notes.append(
                "No candidate websites were found for this organisation."
            )
            return evidence

        candidates = candidates[: settings.ORG_MAX_CANDIDATES + 2]

        # --- 3. Probe candidates concurrently -------------------------------
        results = await asyncio.gather(
            *(
                _probe_domain(client, domain, org_name, source)
                for domain, source in candidates
            ),
            return_exceptions=True,
        )
        evidence.candidates = [r for r in results if isinstance(r, DomainEvidence)]

    # --- 4. Decide ----------------------------------------------------------
    scored = sorted(evidence.candidates, key=lambda c: c.score, reverse=True)
    best = scored[0] if scored else None

    # Name agreement is a GATE. A reachable domain proves a website exists, not
    # that it belongs to the named organisation. A fictitious issuer resolved
    # to a real but unrelated software company on 48% agreement before this.
    #
    # A domain Wikidata records as this organisation's official website is
    # exempt: the association is already established by an independent
    # authority, and requiring the homepage to also repeat the full legal name
    # rejects correct sites for companies that brand themselves shortly.
    independently_confirmed = best is not None and best.source in (
        "wikidata",
        "registry",
        "certificate",
    )

    if (
        best is not None
        and not independently_confirmed
        and best.name_similarity < settings.ORG_MIN_NAME_AGREEMENT
    ):
        evidence.confidence = round(best.score, 4)
        evidence.notes.append(
            f"A website was found at {best.domain}, but it identifies itself as "
            f"{best.title or 'something else'!r} — only "
            f"{best.name_similarity:.0%} agreement with '{evidence.query}'. "
            "That is too weak to treat as the same organisation."
        )
        await _add_negative_signals(evidence, best)
        return evidence

    if best is None or best.score < 0.35:
        await _add_negative_signals(evidence, best)
        return evidence

    # --- 5. Confirmed: enrich with registration data ------------------------
    evidence.exists = True
    evidence.confidence = best.score
    evidence.primary_domain = best.domain
    evidence.website_url = best.url
    evidence.website_title = best.title
    evidence.description = best.description or (
        evidence.wikidata.description if evidence.wikidata else None
    )
    evidence.has_valid_ssl = best.ssl_valid
    evidence.http_status = best.http_status
    evidence.dns = best.dns
    evidence.source = best.source

    # Wikidata was already consulted during discovery.
    evidence.registration = await lookup_registration(best.domain)
    best.registration = evidence.registration
    evidence.social = best.social
    evidence.content_read = best.content_read

    # If the site publishes no LinkedIn link, search for the company page
    # directly. An employer with neither is a meaningful gap.
    if settings.SOCIAL_CHECK_ENABLED and (
        evidence.social is None or not evidence.social.has_linkedin
    ):
        linkedin = await find_linkedin_page(org_name)
        if linkedin:
            if evidence.social is None:
                evidence.social = SocialPresence(source="search")
            evidence.social.linkedin = linkedin

    evidence.notes.append(
        f"Found a live website at {best.url} whose content matches "
        f"'{evidence.query}' with {best.name_similarity:.0%} name agreement."
    )

    if best.content_sample:
        evidence.known_roles = _harvest_role_terms(best.content_sample)

    _check_timeline(evidence, reference_date)
    return evidence


async def _enrich(
    evidence: OrganizationEvidence,
    domain: str,
    org_name: str,
    reference_date: date | None,
) -> None:
    """Gather legitimacy evidence for a confirmed domain.

    Wikidata, DNS, RDAP and the homepage fetch are independent, so they run
    concurrently: the whole step costs one round-trip rather than four.

    The homepage fetch matters even on the registry path, where the domain is
    already known. Skipping it meant social-media presence was never read for
    registry-matched issuers — Infosys reported "no LinkedIn page found" while
    linking one from its own footer.
    """
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(settings.ORG_HTTP_TIMEOUT_SECONDS),
        headers={
            "User-Agent": settings.ORG_USER_AGENT,
            "Accept": "text/html,application/xhtml+xml",
            "Accept-Language": "en",
        },
        follow_redirects=True,
    ) as client:
        (
            wikidata_result,
            dns_result,
            registration_result,
            probe_result,
        ) = await asyncio.gather(
            lookup_wikidata(org_name),
            lookup_dns(domain),
            lookup_registration(domain),
            _probe_domain(client, domain, org_name, evidence.source),
            return_exceptions=True,
        )

    if isinstance(probe_result, DomainEvidence):
        evidence.candidates = [probe_result]
        evidence.social = probe_result.social
        evidence.content_read = probe_result.content_read
        evidence.http_status = probe_result.http_status
        if probe_result.title:
            evidence.website_title = probe_result.title
        if probe_result.description:
            evidence.description = probe_result.description
        if probe_result.content_sample:
            evidence.known_roles = _harvest_role_terms(probe_result.content_sample)

    evidence.wikidata_checked = not isinstance(wikidata_result, BaseException)
    if isinstance(wikidata_result, WikidataEntity):
        evidence.wikidata = wikidata_result
        if not evidence.description:
            evidence.description = wikidata_result.description

    if isinstance(dns_result, DnsFacts):
        evidence.dns = dns_result

    if isinstance(registration_result, DomainRegistration):
        evidence.registration = registration_result

    if settings.SOCIAL_CHECK_ENABLED and evidence.social is None:
        linkedin = await find_linkedin_page(org_name)
        if linkedin:
            evidence.social = SocialPresence(linkedin=linkedin, source="search")

    _check_timeline(evidence, reference_date)


async def _add_negative_signals(
    evidence: OrganizationEvidence, best: DomainEvidence | None
) -> None:
    """Record why no confirmation was reached."""
    reachable = [c for c in evidence.candidates if c.reachable]
    parked = [c for c in evidence.candidates if c.parked]

    if evidence.wikidata is None and evidence.wikidata_checked:
        evidence.notes.append(
            "No entry for this organisation was found in Wikidata, the public "
            "knowledge base that records established companies and "
            "institutions."
        )

    if parked:
        evidence.notes.append(
            f"{len(parked)} candidate domain(s) host a parked or for-sale "
            "placeholder page rather than a real website."
        )

    if not reachable:
        evidence.notes.append(
            f"No reachable website was found for '{evidence.query}' among "
            f"{len(evidence.candidates)} candidate domain(s) checked."
        )

    # Registration data for the strongest candidate is still worth having:
    # a very new domain is informative even when the name did not match.
    if best is not None and best.reachable and evidence.registration is None:
        evidence.registration = await lookup_registration(best.domain)


def _check_timeline(
    evidence: OrganizationEvidence, reference_date: date | None
) -> None:
    """Cross-check the certificate's date against the organisation's age.

    A certificate cannot predate the organisation that issued it. Both the
    Wikidata founding year and the domain registration date bound this, and
    either being violated is a strong signal.
    """
    if reference_date is None:
        return

    wikidata = evidence.wikidata
    if wikidata is not None:
        inception_year = wikidata.inception_year
        if inception_year and reference_date.year < inception_year:
            evidence.notes.append(
                f"The certificate is dated {reference_date.year}, but "
                f"{wikidata.label} is recorded as founded in {inception_year}."
            )

    registration = evidence.registration
    if registration is not None and registration.registered is not None:
        registered = registration.registered
        if registered.tzinfo is None:
            registered = registered.replace(tzinfo=UTC)
        # A year of slack: an organisation can predate its current domain.
        cutoff = registered - timedelta(days=365)
        reference_dt = datetime(
            reference_date.year, reference_date.month, reference_date.day, tzinfo=UTC
        )
        if reference_dt < cutoff:
            evidence.notes.append(
                f"The certificate is dated {reference_date.isoformat()}, but "
                f"the organisation's domain was only registered on "
                f"{registered.date().isoformat()}."
            )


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


# ------------------------------------------------------------------ cache ---


def _from_cache(
    org_name: str, normalized: str, cached: dict[str, Any]
) -> OrganizationEvidence:
    """Rebuild evidence from a cached lookup."""
    evidence = OrganizationEvidence(query=org_name, normalized=normalized)
    evidence.exists = bool(cached.get("exists"))
    evidence.confidence = float(cached.get("confidence") or 0.0)
    evidence.primary_domain = cached.get("primary_domain")
    evidence.website_url = cached.get("website_url")
    evidence.website_title = cached.get("website_title")
    evidence.description = cached.get("description")
    evidence.has_valid_ssl = bool(cached.get("has_valid_ssl"))
    evidence.known_roles = cached.get("known_roles") or []
    evidence.source = cached.get("source") or "cache"
    evidence.from_cache = True

    registration = cached.get("registration")
    if registration and registration.get("registered"):
        try:
            evidence.registration = DomainRegistration(
                domain=registration.get("domain", evidence.primary_domain or ""),
                registered=datetime.fromisoformat(registration["registered"]),
                registrar=registration.get("registrar"),
            )
        except (ValueError, TypeError):
            pass

    social = cached.get("social")
    if social and social.get("platforms"):
        evidence.social = SocialPresence(
            linkedin=social.get("linkedin"),
            twitter=social.get("twitter"),
            facebook=social.get("facebook"),
            instagram=social.get("instagram"),
            youtube=social.get("youtube"),
            github=social.get("github"),
            source=social.get("source", "website"),
        )
        # A cached hit never re-reads the site, so the "could the page be
        # read?" question was answered when the entry was written.
        evidence.content_read = True

    wikidata = cached.get("wikidata")
    if wikidata and wikidata.get("qid"):
        evidence.wikidata = WikidataEntity(
            qid=wikidata["qid"],
            label=wikidata.get("label", ""),
            description=wikidata.get("description", ""),
            official_site=wikidata.get("official_site"),
            inception=wikidata.get("inception"),
            sectors=wikidata.get("sectors") or [],
            match_score=wikidata.get("match_score") or 0.0,
        )

    evidence.notes.append(
        "This organisation was verified previously; the cached result was "
        "reused instead of repeating the external lookups."
    )
    return evidence


async def _safe_put(cache: OrgCache, evidence: OrganizationEvidence) -> None:
    try:
        await cache.put(evidence)
    except Exception as exc:  # pragma: no cover - cache is an optimisation
        logger.debug("Organisation cache write failed: %s", exc)


def cache_expiry() -> datetime:
    """When a freshly written cache entry should expire."""
    return datetime.now(UTC) + timedelta(hours=settings.ORG_CACHE_TTL_HOURS)


# ------------------------------------------------------------ check result ---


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

    if evidence.timed_out:
        # A cut-short lookup establishes nothing either way.
        result.status = CheckStatus.INSUFFICIENT
        result.score = 0.0
        result.confidence = 0.0
        result.add(
            "org.timed_out",
            f"The organisation lookup for '{evidence.query}' did not complete "
            "within its time budget, so its web presence could not be "
            "established. This is a limitation of the check, not a finding "
            "about the certificate.",
            Severity.MEDIUM,
        )
        for note in evidence.notes:
            result.add("org.note", note, Severity.INFO)
        return result

    if evidence.exists:
        _add_positive_findings(result, evidence)
    else:
        _add_negative_findings(result, evidence)

    for note in evidence.notes:
        result.add("org.note", note, Severity.INFO)

    return result


def _add_positive_findings(
    result: CheckResult, evidence: OrganizationEvidence
) -> None:
    result.status = CheckStatus.PASS
    result.score = evidence.confidence
    result.confidence = (
        0.95 if evidence.source in ("registry", "wikidata") else 0.85
    )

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

    if evidence.source == "certificate":
        result.add(
            "org.printed_domain_verified",
            "The certificate directs verification to "
            f"{evidence.primary_domain}, and that domain hosts a live site "
            "for the named organisation.",
            Severity.INFO,
            source=evidence.website_url,
        )

    # --- Independent corroboration ------------------------------------------
    wikidata = evidence.wikidata
    if wikidata is not None:
        founded = (
            f", founded {wikidata.inception_year}" if wikidata.inception_year else ""
        )
        result.add(
            "org.wikidata_match",
            f"Independently listed in Wikidata as {wikidata.label} — "
            f"{wikidata.description or 'an organisation'}{founded}.",
            Severity.INFO,
            source=f"https://www.wikidata.org/wiki/{wikidata.qid}",
            qid=wikidata.qid,
            sectors=wikidata.sectors,
        )

    # --- Domain age ----------------------------------------------------------
    registration = evidence.registration
    if registration is not None and registration.age_days is not None:
        age_days = registration.age_days
        years = registration.age_years

        if age_days >= settings.DOMAIN_AGE_ESTABLISHED_DAYS:
            result.add(
                "org.domain_established",
                f"The organisation's domain has been registered for "
                f"{years:.0f} years, consistent with an established "
                "organisation.",
                Severity.INFO,
                age_days=age_days,
                registered=registration.registered.date().isoformat()
                if registration.registered
                else None,
            )
        elif age_days < settings.DOMAIN_AGE_SUSPICIOUS_DAYS:
            # A very new domain is the strongest single signal of a shell
            # organisation in the phishing-detection literature.
            result.status = CheckStatus.WARN
            result.score = min(result.score, 0.55)
            result.add(
                "org.domain_very_new",
                f"The organisation's domain was registered only {age_days} "
                "days ago. Established institutions normally hold their "
                "domain for years.",
                Severity.HIGH,
                age_days=age_days,
                registered=registration.registered.date().isoformat()
                if registration.registered
                else None,
            )
        else:
            result.add(
                "org.domain_age",
                f"The organisation's domain has been registered for about "
                f"{years:.1f} years.",
                Severity.INFO,
                age_days=age_days,
            )

    # --- TLS -----------------------------------------------------------------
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

    # --- Social presence -----------------------------------------------------
    social = evidence.social
    if social is not None and social.count:
        if social.has_linkedin:
            result.add(
                "org.linkedin",
                "The organisation has a LinkedIn company page, which is "
                "strong corroboration that it operates as a real employer.",
                Severity.INFO,
                source=social.linkedin,
                discovered_via=social.source,
            )

        other = [name for name in social.platforms if name != "linkedin"]
        if other:
            result.add(
                "org.social_profiles",
                "The organisation maintains social media profiles on "
                + ", ".join(name.title() for name in other)
                + ".",
                Severity.INFO,
                profiles={
                    name: getattr(social, name)
                    for name in other
                    if getattr(social, name)
                },
            )
    elif settings.SOCIAL_CHECK_ENABLED and evidence.content_read:
        # Absent social presence is weak evidence, not a failure: plenty of
        # legitimate institutions run nothing beyond their own website.
        result.add(
            "org.no_social_presence",
            "No LinkedIn company page or social media profile was found for "
            "this organisation. Established employers usually maintain at "
            "least a LinkedIn presence, though smaller institutions "
            "legitimately may not.",
            Severity.LOW,
        )
        result.confidence = min(result.confidence, 0.78)

    # --- Mail records --------------------------------------------------------
    dns = evidence.dns
    if dns is not None and dns.resolves:
        if dns.has_mail:
            result.add(
                "org.mail_configured",
                "The domain has mail records configured, so it is used for "
                "the organisation's email.",
                Severity.INFO,
                mx_count=dns.mx_count,
            )
        else:
            result.add(
                "org.no_mail",
                "The domain has no mail records. Established organisations "
                "normally run email on their own domain.",
                Severity.LOW,
            )

    # --- No Wikidata entry, despite a working site --------------------------
    # Only stated when the lookup actually ran: reporting "no entry was found"
    # after skipping the lookup asserts a negative the evidence cannot support.
    if wikidata is None and evidence.wikidata_checked:
        result.add(
            "org.no_public_record",
            "No entry was found for this organisation in Wikidata. Smaller "
            "organisations legitimately have none, so this reduces "
            "corroboration rather than counting against the certificate.",
            Severity.INFO,
        )
        result.confidence = min(result.confidence, 0.8)


def _add_negative_findings(
    result: CheckResult, evidence: OrganizationEvidence
) -> None:
    responded = [c for c in evidence.candidates if c.reachable]
    parked = [c for c in evidence.candidates if c.parked]

    printed = [c for c in evidence.candidates if c.source == "certificate"]
    if printed and not printed[0].reachable:
        result.status = CheckStatus.WARN
        result.score = 0.1
        result.confidence = 0.75
        result.add(
            "org.printed_domain_dead",
            "The certificate directs verification to "
            f"{printed[0].domain}, but that domain does not resolve to a "
            "working website. An issuer printing a verification address that "
            "does not exist is a significant concern.",
            Severity.HIGH,
            domain=printed[0].domain,
        )
        return

    if parked and not responded:
        result.status = CheckStatus.WARN
        result.score = 0.15
        result.confidence = 0.7
        result.add(
            "org.parked_domain",
            f"The expected domain for '{evidence.query}' hosts a parked or "
            "for-sale placeholder rather than an organisation's website.",
            Severity.HIGH,
            domains=[c.domain for c in parked],
        )
        return

    if responded:
        # Something answered, but it is not this organisation — a real negative
        # signal, distinct from finding nothing at all.
        result.status = CheckStatus.WARN
        result.score = 0.25
        result.confidence = 0.6
        best = max(responded, key=lambda c: c.name_similarity)
        result.add(
            "org.presence_mismatch",
            f"Websites were found at the expected domains for "
            f"'{evidence.query}', but none identify themselves as that "
            f"organisation (best name match {best.name_similarity:.0%}).",
            Severity.MEDIUM,
            domains_checked=[c.domain for c in responded],
            best_match=best.domain,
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

    # A search outage reduces coverage; it is not evidence about the
    # certificate. Saying so prevents a reviewer reading "not found" as
    # "does not exist" when the lookup never actually ran.
    if not evidence.search_available:
        result.add(
            "org.search_unavailable",
            "Web-search discovery was unavailable for this check, so the "
            "organisation may simply not have been found. Re-run the "
            "verification before drawing a conclusion from this.",
            Severity.MEDIUM,
        )
        result.confidence = min(result.confidence, 0.3)

    # Absence from Wikidata compounds a failed web lookup: an organisation with
    # neither a website nor a public record has no verifiable existence at all.
    if evidence.wikidata is None and evidence.wikidata_checked and responded:
        result.add(
            "org.no_corroboration",
            "No independent record of this organisation was found in "
            "Wikidata either.",
            Severity.MEDIUM,
        )


async def verify_with_timing(
    org_name: str | None,
    cache: OrgCache | None = None,
    reference_date: date | None = None,
    printed_domain: str | None = None,
) -> tuple[OrganizationEvidence, CheckResult]:
    """Run the lookup and package it as a timed CheckResult."""
    started = time.perf_counter()
    evidence = await verify_organization(
        org_name, cache, reference_date, printed_domain
    )
    duration_ms = int((time.perf_counter() - started) * 1000)
    return evidence, build_check(evidence, duration_ms)
