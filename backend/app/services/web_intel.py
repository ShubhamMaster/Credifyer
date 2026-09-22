"""External intelligence sources for organisation verification.

Every source here is free and needs no API key, so organisation verification
works properly on a fresh clone rather than degrading to guessed domains.

    Wikidata   Authoritative organisation records: official website, founding
               date, description, entity type. Discovery AND corroboration —
               a real university is in Wikidata; an invented one is not.

    RDAP       Domain registration data. Domain age is one of the strongest
               legitimacy signals in the phishing-detection literature the
               synopsis draws on (refs 36-40), and it is decisive here: a
               "Global Institute" whose domain was registered five months ago
               is telling you something.

    DNS        A/MX/NS records. A domain with no mail exchanger is not running
               an organisation's email, which real institutions always do.

    Search     DuckDuckGo's HTML endpoint, as a keyless fallback when Wikidata
               has no entry and the derived domains miss.

Every function fails soft. A source being unreachable degrades coverage and is
recorded as such; it never raises into the pipeline.
"""

from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import httpx

from app.core.config import settings

logger = logging.getLogger(__name__)

# Wikimedia blocks generic user agents outright (HTTP 403). Their policy wants
# an identifiable application with a contact URL.
_WIKIMEDIA_UA = (
    "Credifyer/1.0 (academic credential-verification research; "
    "https://github.com/shubhammaster/Credifyer) python-httpx"
)

_WIKIDATA_API = "https://www.wikidata.org/w/api.php"
_RDAP_BASE = "https://rdap.org/domain"
_DDG_HTML = "https://html.duckduckgo.com/html/"

# Wikidata entity types (P31) that indicate an organisation capable of issuing
# credentials, mapped to the sector vocabulary used by the role check.
_WIKIDATA_TYPE_SECTORS: dict[str, str] = {
    "Q3918": "academic",        # university
    "Q189004": "academic",      # college
    "Q875538": "academic",      # public university
    "Q902104": "academic",      # private university
    "Q38723": "academic",       # higher education institution
    "Q2385804": "academic",     # educational institution
    "Q31855": "academic",       # research institute
    "Q4830453": "business",     # business
    "Q783794": "business",      # company
    "Q6881511": "business",     # enterprise
    "Q891723": "business",      # public company
    "Q43229": "business",       # organization
    "Q1664720": "academic",     # institute
    "Q163740": "business",      # nonprofit organization
    "Q4438121": "business",     # sports organization
    "Q16917": "medical",        # hospital
    "Q1774898": "academic",     # training centre
}


@dataclass(slots=True)
class WikidataEntity:
    """An organisation record from Wikidata."""

    qid: str
    label: str
    description: str = ""
    official_site: str | None = None
    inception: str | None = None
    """ISO date of founding, where recorded."""

    sectors: list[str] = field(default_factory=list)
    type_ids: list[str] = field(default_factory=list)
    match_score: float = 0.0

    @property
    def inception_year(self) -> int | None:
        if not self.inception:
            return None
        match = re.search(r"(\d{4})", self.inception)
        return int(match.group(1)) if match else None

    def to_dict(self) -> dict[str, Any]:
        return {
            "qid": self.qid,
            "label": self.label,
            "description": self.description,
            "official_site": self.official_site,
            "inception": self.inception,
            "inception_year": self.inception_year,
            "sectors": self.sectors,
            "match_score": round(self.match_score, 4),
            "url": f"https://www.wikidata.org/wiki/{self.qid}",
        }


@dataclass(slots=True)
class DomainRegistration:
    """Registration facts for a domain, from RDAP."""

    domain: str
    registered: datetime | None = None
    expires: datetime | None = None
    registrar: str | None = None
    available: bool = False
    """True when RDAP reports the domain as unregistered."""

    error: str | None = None

    @property
    def age_days(self) -> int | None:
        if self.registered is None:
            return None
        registered = self.registered
        if registered.tzinfo is None:
            registered = registered.replace(tzinfo=UTC)
        return max(0, (datetime.now(UTC) - registered).days)

    @property
    def age_years(self) -> float | None:
        days = self.age_days
        return round(days / 365.25, 1) if days is not None else None

    def to_dict(self) -> dict[str, Any]:
        return {
            "domain": self.domain,
            "registered": self.registered.isoformat() if self.registered else None,
            "expires": self.expires.isoformat() if self.expires else None,
            "registrar": self.registrar,
            "age_days": self.age_days,
            "age_years": self.age_years,
            "error": self.error,
        }


@dataclass(slots=True)
class DnsFacts:
    """DNS records for a domain."""

    domain: str
    resolves: bool = False
    address_count: int = 0
    mx_count: int = 0
    ns_count: int = 0
    error: str | None = None

    nxdomain: bool = False
    """The registry authoritatively reports no such domain.

    Distinguished from a timeout or a resolver error. Only NXDOMAIN proves a
    domain does not exist; a slow resolver proves nothing, and treating the
    two alike marked live sites unreachable.
    """

    @property
    def has_mail(self) -> bool:
        return self.mx_count > 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "domain": self.domain,
            "resolves": self.resolves,
            "address_count": self.address_count,
            "mx_count": self.mx_count,
            "ns_count": self.ns_count,
            "has_mail": self.has_mail,
            "nxdomain": self.nxdomain,
            "error": self.error,
        }


# --------------------------------------------------------------- Wikidata ---


def _wikidata_claim_values(claims: dict[str, Any], prop: str) -> list[Any]:
    return [
        claim["mainsnak"]["datavalue"]["value"]
        for claim in claims.get(prop, [])
        if claim.get("mainsnak", {}).get("datavalue")
    ]


async def lookup_wikidata(
    name: str, client: httpx.AsyncClient | None = None
) -> WikidataEntity | None:
    """Find an organisation in Wikidata.

    Returns the best-matching entity that looks like an organisation, or None.
    None is meaningful evidence in its own right: a real university or company
    of any size generally has a Wikidata entry, and an invented one does not.
    """
    if not settings.WIKIDATA_ENABLED or not name.strip():
        return None

    owns_client = client is None
    if client is None:
        client = httpx.AsyncClient(
            timeout=settings.ORG_HTTP_TIMEOUT_SECONDS,
            headers={"User-Agent": _WIKIMEDIA_UA, "Accept": "application/json"},
        )

    try:
        response = await client.get(
            _WIKIDATA_API,
            params={
                "action": "wbsearchentities",
                "search": name[:200],
                "language": "en",
                "uselang": "en",
                "format": "json",
                "limit": 5,
                "type": "item",
            },
            headers={"User-Agent": _WIKIMEDIA_UA},
        )
        if response.status_code != 200:
            logger.debug("Wikidata search returned %s", response.status_code)
            return None

        hits = response.json().get("search", [])
        if not hits:
            return None

        qids = [hit["id"] for hit in hits[:4]]
        detail = await client.get(
            _WIKIDATA_API,
            params={
                "action": "wbgetentities",
                "ids": "|".join(qids),
                "format": "json",
                "props": "claims|labels|descriptions",
                "languages": "en",
            },
            headers={"User-Agent": _WIKIMEDIA_UA},
        )
        if detail.status_code != 200:
            return None

        entities = detail.json().get("entities", {})

        from rapidfuzz import fuzz

        best: WikidataEntity | None = None

        for hit in hits[:4]:
            qid = hit["id"]
            entity = entities.get(qid)
            if not entity:
                continue

            claims = entity.get("claims", {})

            type_ids = [
                value["id"]
                for value in _wikidata_claim_values(claims, "P31")
                if isinstance(value, dict) and "id" in value
            ]
            sectors = sorted(
                {
                    _WIKIDATA_TYPE_SECTORS[type_id]
                    for type_id in type_ids
                    if type_id in _WIKIDATA_TYPE_SECTORS
                }
            )

            # Only accept entities that are actually organisations. Without
            # this a search for a person's name returns the person.
            if not sectors:
                continue

            sites = [
                value
                for value in _wikidata_claim_values(claims, "P856")
                if isinstance(value, str)
            ]
            inceptions = [
                value.get("time", "").lstrip("+")
                for value in _wikidata_claim_values(claims, "P571")
                if isinstance(value, dict)
            ]

            label = hit.get("label") or entity.get("labels", {}).get("en", {}).get(
                "value", qid
            )
            score = fuzz.token_set_ratio(name.lower(), label.lower()) / 100.0

            candidate = WikidataEntity(
                qid=qid,
                label=label,
                description=hit.get("description", "")[:300],
                official_site=sites[0] if sites else None,
                inception=inceptions[0] if inceptions else None,
                sectors=sectors,
                type_ids=type_ids,
                match_score=score,
            )

            if best is None or candidate.match_score > best.match_score:
                best = candidate

        # A weak name match is a different organisation, not this one.
        if best is not None and best.match_score < settings.WIKIDATA_MIN_MATCH:
            logger.debug(
                "Wikidata best match %r scored %.2f, below threshold",
                best.label, best.match_score,
            )
            return None

        return best

    except Exception as exc:
        logger.info("Wikidata lookup failed for %r: %s", name, exc)
        return None
    finally:
        if owns_client:
            await client.aclose()


# ------------------------------------------------------------------- RDAP ---

_RDAP_DATE_FORMATS = ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%d")


def _parse_rdap_date(raw: str) -> datetime | None:
    if not raw:
        return None
    cleaned = raw.strip()
    # Trim fractional seconds, which strptime cannot parse consistently.
    cleaned = re.sub(r"\.\d+", "", cleaned)
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+0000"
    cleaned = re.sub(r"([+-]\d{2}):(\d{2})$", r"\1\2", cleaned)

    for fmt in _RDAP_DATE_FORMATS:
        try:
            parsed = datetime.strptime(cleaned, fmt)
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
        except ValueError:
            continue
    return None


async def lookup_registration(
    domain: str, client: httpx.AsyncClient | None = None
) -> DomainRegistration:
    """Fetch a domain's registration record over RDAP.

    RDAP is the IETF successor to WHOIS, served over HTTPS as JSON with no key
    and no rate-limit registration. `rdap.org` bootstraps to the authoritative
    registry for each TLD.
    """
    result = DomainRegistration(domain=domain)

    if not settings.DOMAIN_AGE_ENABLED or not domain:
        return result

    owns_client = client is None
    if client is None:
        client = httpx.AsyncClient(
            timeout=settings.RDAP_TIMEOUT_SECONDS, follow_redirects=True
        )

    try:
        response = await client.get(
            f"{_RDAP_BASE}/{domain}",
            headers={"Accept": "application/rdap+json, application/json"},
            follow_redirects=True,
        )

        if response.status_code == 404:
            # RDAP 404 means the registry has no record — the domain is not
            # registered. A certificate naming an organisation whose domain
            # does not exist is a meaningful finding.
            result.available = True
            return result

        if response.status_code != 200:
            result.error = f"RDAP returned HTTP {response.status_code}"
            return result

        payload = response.json()

        for event in payload.get("events", []):
            action = (event.get("eventAction") or "").lower()
            when = _parse_rdap_date(event.get("eventDate", ""))
            if when is None:
                continue
            if action == "registration":
                result.registered = when
            elif action == "expiration":
                result.expires = when

        for entity in payload.get("entities", []):
            roles = [role.lower() for role in entity.get("roles", [])]
            if "registrar" not in roles:
                continue
            # vCard: ["vcard", [["version",...], ["fn", {}, "text", "Name"], ...]]
            vcard = entity.get("vcardArray") or []
            if len(vcard) > 1:
                for entry in vcard[1]:
                    if len(entry) >= 4 and entry[0] == "fn":
                        result.registrar = str(entry[3])[:120]
                        break
            break

        return result

    except Exception as exc:
        result.error = f"{type(exc).__name__}: {exc}"[:160]
        logger.debug("RDAP lookup failed for %s: %s", domain, exc)
        return result
    finally:
        if owns_client:
            await client.aclose()


# -------------------------------------------------------------------- DNS ---


def _resolve_dns_blocking(domain: str) -> DnsFacts:
    """Synchronous DNS resolution. Called via a worker thread."""
    facts = DnsFacts(domain=domain)

    try:
        import dns.resolver
    except ImportError:
        facts.error = "dnspython is not installed"
        return facts

    resolver = dns.resolver.Resolver()
    resolver.timeout = settings.DNS_TIMEOUT_SECONDS
    resolver.lifetime = settings.DNS_TIMEOUT_SECONDS * 2

    try:
        answers = resolver.resolve(domain, "A")
        facts.resolves = True
        facts.address_count = len(answers)
    except dns.resolver.NXDOMAIN:
        # Authoritative: the domain is not registered.
        facts.nxdomain = True
        facts.error = "NXDOMAIN"
        return facts
    except Exception as exc:
        # A timeout, SERVFAIL or NoAnswer says nothing about whether the
        # domain exists. Record it and let the HTTP probe decide.
        facts.error = type(exc).__name__
        return facts

    for record_type, attribute in (("MX", "mx_count"), ("NS", "ns_count")):
        try:
            setattr(facts, attribute, len(resolver.resolve(domain, record_type)))
        except Exception:
            # Absent MX/NS is informative, not an error.
            pass

    return facts


async def lookup_dns(domain: str) -> DnsFacts:
    """Resolve A, MX and NS records for a domain."""
    if not settings.DNS_CHECK_ENABLED or not domain:
        return DnsFacts(domain=domain)

    try:
        return await asyncio.to_thread(_resolve_dns_blocking, domain)
    except Exception as exc:
        logger.debug("DNS lookup failed for %s: %s", domain, exc)
        return DnsFacts(domain=domain, error=str(exc)[:120])


# ----------------------------------------------------------------- Search ---

_DDG_UA = (
    "Mozilla/5.0 (compatible; Credifyer/1.0; "
    "+https://github.com/shubhammaster/Credifyer)"
)

# Aggregators, directories and social platforms. A hit here is not the
# organisation's own web presence, which is what this check is about.
_NON_OFFICIAL_HOSTS = frozenset(
    {
        # Social and general platforms
        "facebook.com", "linkedin.com", "twitter.com", "x.com", "instagram.com",
        "youtube.com", "wikipedia.org", "wikidata.org", "blogspot.com",
        "wordpress.com", "medium.com", "quora.com", "reddit.com",
        # Company directories and data aggregators
        "crunchbase.com", "zaubacorp.com", "tofler.in", "tracxn.com",
        "zoominfo.com", "pitchbook.com", "owler.com", "similarweb.com",
        "dnb.com", "opencorporates.com", "indiamart.com",
        # Jobs and reviews
        "glassdoor.com", "indeed.com", "naukri.com", "ambitionbox.com",
        "trustpilot.com", "justdial.com", "sulekha.com", "monster.com",
        "shine.com", "timesjobs.com", "foundit.in",
        # Education portals
        "shiksha.com", "collegedunia.com", "careers360.com", "getmyuni.com",
        "collegedekho.com", "collegesearch.in", "idp.com", "studyabroad.com",
        # Financial and news portals. These carry company profile pages that
        # mention the organisation prominently, which scores highly on name
        # agreement while being someone else's website entirely.
        "moneycontrol.com", "bloomberg.com", "reuters.com", "economictimes.com",
        "business-standard.com", "livemint.com", "nseindia.com", "bseindia.com",
        "screener.in", "marketscreener.com", "investing.com", "yahoo.com",
        "tickertape.in", "trendlyne.com", "goodreturns.in",
        # Hosting and cloud endpoints that are never an organisation's site
        "amazonaws.com", "oraclecloud.com", "azurewebsites.net",
        "cloudfront.net", "herokuapp.com", "netlify.app", "vercel.app",
        "github.io", "sites.google.com", "wixsite.com",
    }
)


def is_official_looking(url: str) -> bool:
    """Whether a URL could plausibly be an organisation's own website."""
    try:
        import tldextract

        parts = tldextract.extract(url)
        registered = f"{parts.domain}.{parts.suffix}".lower()
        return bool(parts.domain) and registered not in _NON_OFFICIAL_HOSTS
    except Exception:
        return True


@dataclass(slots=True)
class SearchOutcome:
    """Result of a domain-discovery search.

    `available` is reported separately from an empty result. A search that was
    throttled and a search that genuinely found nothing look identical
    otherwise, and conflating them would let a tool outage read as evidence
    that an organisation does not exist.
    """

    domains: list[str] = field(default_factory=list)
    available: bool = True
    error: str | None = None


async def search_for_domains(
    name: str, client: httpx.AsyncClient | None = None, limit: int = 5
) -> SearchOutcome:
    """Discover candidate domains for an organisation via web search.

    Uses a configured search API when one is available, otherwise DuckDuckGo's
    keyless HTML endpoint. Aggregator and social-media results are filtered
    out — this check is about the organisation's *own* web presence.
    """
    if not name.strip():
        return SearchOutcome()

    if settings.SEARCH_API_PROVIDER != "none" and settings.SEARCH_API_KEY:
        urls = await _search_via_api(name)
        if urls:
            return SearchOutcome(domains=_to_domains(urls, limit))

    if not settings.DUCKDUCKGO_ENABLED:
        return SearchOutcome(available=False, error="Web search is disabled.")

    owns_client = client is None
    if client is None:
        client = httpx.AsyncClient(
            timeout=settings.ORG_HTTP_TIMEOUT_SECONDS, follow_redirects=True
        )

    try:
        response = await client.post(
            _DDG_HTML,
            data={"q": f"{name} official website"},
            headers={
                "User-Agent": _DDG_UA,
                "Content-Type": "application/x-www-form-urlencoded",
            },
            follow_redirects=True,
        )
        if response.status_code != 200:
            logger.debug("DuckDuckGo returned HTTP %s", response.status_code)
            return SearchOutcome(
                available=False,
                error=f"the search provider returned HTTP {response.status_code}",
            )

        from selectolax.parser import HTMLParser

        tree = HTMLParser(response.text)
        urls: list[str] = []
        for anchor in tree.css("a.result__a")[:12]:
            href = anchor.attributes.get("href", "")
            if href:
                urls.append(href)

        if not urls:
            # An empty result page from DuckDuckGo usually means throttling
            # rather than a genuinely unknown organisation.
            blocked = "anomaly" in response.text.lower() or len(response.text) < 2000
            if blocked:
                return SearchOutcome(
                    available=False,
                    error="the search provider rate-limited this request",
                )

        return SearchOutcome(domains=_to_domains(urls, limit))

    except Exception as exc:
        logger.info("Web search failed for %r: %s", name, exc)
        return SearchOutcome(
            available=False, error=f"{type(exc).__name__}: {exc}"[:140]
        )
    finally:
        if owns_client:
            await client.aclose()


def _to_domains(urls: list[str], limit: int) -> list[str]:
    """Registered domains from result URLs, de-duplicated, order preserved."""
    import tldextract

    domains: list[str] = []
    for url in urls:
        if not is_official_looking(url):
            continue
        try:
            parts = tldextract.extract(url)
            if not parts.domain or not parts.suffix:
                continue
            domain = f"{parts.domain}.{parts.suffix}".lower()
            if domain not in domains:
                domains.append(domain)
            if len(domains) >= limit:
                break
        except Exception:
            continue
    return domains


async def _search_via_api(name: str) -> list[str]:
    """Discovery through a configured commercial search API."""
    provider = settings.SEARCH_API_PROVIDER
    query = f"{name} official website"

    try:
        async with httpx.AsyncClient(
            timeout=settings.ORG_HTTP_TIMEOUT_SECONDS
        ) as client:
            if provider == "brave":
                response = await client.get(
                    "https://api.search.brave.com/res/v1/web/search",
                    params={"q": query, "count": 5},
                    headers={
                        "X-Subscription-Token": settings.SEARCH_API_KEY or "",
                        "Accept": "application/json",
                    },
                )
                results = response.json().get("web", {}).get("results", [])
                return [r["url"] for r in results if r.get("url")]

            if provider == "tavily":
                response = await client.post(
                    "https://api.tavily.com/search",
                    json={
                        "api_key": settings.SEARCH_API_KEY,
                        "query": query,
                        "max_results": 5,
                    },
                )
                return [
                    r["url"] for r in response.json().get("results", []) if r.get("url")
                ]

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
                return [
                    r["link"]
                    for r in response.json().get("organic_results", [])
                    if r.get("link")
                ]
    except Exception as exc:
        logger.warning("Search API (%s) failed: %s", provider, exc)

    return []


# --------------------------------------------------------- social presence ---

# Canonical profile-URL shapes per platform. Keyed by the host we match on.
_SOCIAL_PLATFORMS: dict[str, tuple[str, ...]] = {
    "linkedin": ("linkedin.com",),
    "twitter": ("twitter.com", "x.com"),
    "facebook": ("facebook.com", "fb.com"),
    "instagram": ("instagram.com",),
    "youtube": ("youtube.com", "youtu.be"),
    "github": ("github.com",),
}

# Share, intent and widget URLs. Every site has these in its page furniture;
# they say nothing about whether the organisation has a profile.
_SOCIAL_NOISE = (
    "/sharer", "/share?", "/share.php", "/intent/", "/dialog/",
    "sharearticle", "/sharing/", "shareopenurl", "/plugins/",
    "/widgets/", "/embed", "/oauth", "/login", "/signup", "/help",
    "/legal", "/privacy", "/tos", "/policies",
)

# LinkedIn organisation profiles live under these paths. `/in/` is a *person*,
# which is not evidence that the organisation exists.
_LINKEDIN_ORG_PATHS = ("/company/", "/school/", "/showcase/")


@dataclass(slots=True)
class SocialPresence:
    """Social-media profiles an organisation publishes for itself."""

    linkedin: str | None = None
    twitter: str | None = None
    facebook: str | None = None
    instagram: str | None = None
    youtube: str | None = None
    github: str | None = None

    source: str = "website"
    """Where the profiles were found: website | search."""

    @property
    def platforms(self) -> list[str]:
        return [
            name
            for name in ("linkedin", "twitter", "facebook", "instagram", "youtube", "github")
            if getattr(self, name)
        ]

    @property
    def count(self) -> int:
        return len(self.platforms)

    @property
    def has_linkedin(self) -> bool:
        return self.linkedin is not None

    def merge(self, other: SocialPresence) -> None:
        """Fill any gaps from another source, keeping what is already known."""
        for name in ("linkedin", "twitter", "facebook", "instagram", "youtube", "github"):
            if getattr(self, name) is None and getattr(other, name) is not None:
                setattr(self, name, getattr(other, name))

    def to_dict(self) -> dict[str, Any]:
        return {
            "linkedin": self.linkedin,
            "twitter": self.twitter,
            "facebook": self.facebook,
            "instagram": self.instagram,
            "youtube": self.youtube,
            "github": self.github,
            "platforms": self.platforms,
            "count": self.count,
            "source": self.source,
        }


def _classify_social_url(url: str) -> tuple[str, str] | None:
    """Map a URL to (platform, cleaned_url), or None if it is not a profile."""
    lowered = url.lower()

    if any(noise in lowered for noise in _SOCIAL_NOISE):
        return None

    for platform, hosts in _SOCIAL_PLATFORMS.items():
        if not any(host in lowered for host in hosts):
            continue

        # A LinkedIn link must point at an organisation, not a person.
        if platform == "linkedin" and not any(
            path in lowered for path in _LINKEDIN_ORG_PATHS
        ):
            return None

        # Require something after the host: a bare "twitter.com" is a link to
        # the platform, not to a profile on it.
        cleaned = url.split("?")[0].rstrip("/")
        remainder = cleaned.split("//", 1)[-1]
        if remainder.count("/") < 1:
            return None

        return platform, cleaned[:300]

    return None


def extract_social_links(html: str) -> SocialPresence:
    """Find the social profiles an organisation links from its own website.

    Reading the organisation's own footer is far more reliable than probing the
    platforms directly: LinkedIn and Instagram block automated requests, while
    a homepage is already being fetched for other checks. It is self-asserted,
    but a shell site with no real organisation behind it has nothing to assert.
    """
    presence = SocialPresence(source="website")

    try:
        from selectolax.parser import HTMLParser

        tree = HTMLParser(html)
    except Exception:
        return presence

    for anchor in tree.css("a")[:600]:
        href = anchor.attributes.get("href") or ""
        if not href.startswith(("http://", "https://", "//")):
            continue

        classified = _classify_social_url(href)
        if classified is None:
            continue

        platform, cleaned = classified
        # Keep the first occurrence: footers list the canonical profile, while
        # later links tend to be campaign or post URLs.
        if getattr(presence, platform) is None:
            setattr(presence, platform, cleaned)

    return presence


async def find_linkedin_page(
    name: str, client: httpx.AsyncClient | None = None
) -> str | None:
    """Search for an organisation's LinkedIn company page.

    Fallback for when the organisation's website does not link to it. Searched
    rather than fetched: LinkedIn serves bots an HTTP 999 login wall, so the
    page itself cannot be retrieved without an account.
    """
    if not settings.SOCIAL_CHECK_ENABLED or not settings.DUCKDUCKGO_ENABLED:
        return None
    if not name.strip():
        return None

    owns_client = client is None
    if client is None:
        client = httpx.AsyncClient(
            timeout=settings.ORG_HTTP_TIMEOUT_SECONDS, follow_redirects=True
        )

    try:
        response = await client.post(
            _DDG_HTML,
            data={"q": f'site:linkedin.com/company "{name}"'},
            headers={
                "User-Agent": _DDG_UA,
                "Content-Type": "application/x-www-form-urlencoded",
            },
            follow_redirects=True,
        )
        if response.status_code != 200:
            return None

        from selectolax.parser import HTMLParser

        tree = HTMLParser(response.text)
        for anchor in tree.css("a.result__a")[:5]:
            href = anchor.attributes.get("href", "")
            classified = _classify_social_url(href)
            if classified and classified[0] == "linkedin":
                return classified[1]
        return None

    except Exception as exc:
        logger.debug("LinkedIn search failed for %r: %s", name, exc)
        return None
    finally:
        if owns_client:
            await client.aclose()


# ------------------------------------------------------ parked-domain check ---

# Phrases that appear on parking pages, domain-for-sale listings and default
# server responses. A shell organisation's "website" is usually one of these.
_PARKED_MARKERS = (
    "this domain is for sale",
    "domain for sale",
    "buy this domain",
    "the domain name",
    "is parked",
    "parked domain",
    "parked free",
    "godaddy.com/domainsearch",
    "sedoparking",
    "hugedomains",
    "afternic",
    "dan.com",
    "under construction",
    "coming soon",
    "default web page",
    "it works!",
    "welcome to nginx",
    "apache2 ubuntu default page",
    "index of /",
    "future home of something",
)


# Mount points and framework hooks that mark a client-rendered application.
# The served HTML of a React/Next/Vue/Angular site is an empty shell; its
# content only exists after JavaScript runs.
_SPA_MARKERS = (
    'id="root"',
    "id='root'",
    'id="app"',
    "id='app'",
    'id="__next"',
    'id="__nuxt"',
    'id="___gatsby"',
    "data-reactroot",
    "data-server-rendered",
    "ng-app",
    "ng-version",
    'id="svelte"',
    "__NEXT_DATA__",
)


def looks_like_spa(html: str) -> bool:
    """Whether the HTML is a client-rendered application shell."""
    if not html:
        return False

    lowered = html.lower()
    has_mount = any(marker.lower() in lowered for marker in _SPA_MARKERS)
    has_scripts = lowered.count("<script") >= 1
    return has_mount and has_scripts


def looks_parked(
    title: str | None, text: str, html: str = ""
) -> tuple[bool, str | None]:
    """Whether a page looks like a parking page rather than a real site."""
    haystack = f"{title or ''} {text[:2500]}".lower()

    for marker in _PARKED_MARKERS:
        if marker in haystack:
            return True, marker

    # A page with almost no text is usually a placeholder — but a
    # client-rendered application also serves an empty shell, and treating
    # those alike flagged real company sites as parked. A React/Next site with
    # a real <title> is not a parking page; its content simply has not been
    # executed.
    if len(text.strip()) < 180:
        if looks_like_spa(html) and title and len(title.strip()) > 2:
            return False, None
        return True, "the page contains almost no content"

    return False, None
