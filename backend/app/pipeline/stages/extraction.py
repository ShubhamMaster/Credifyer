"""Stage 3 — structured field extraction from recognised text.

Turns the flat OCR string into the fields the later checks need: issuing
organisation, recipient, role/course, dates and certificate ID (synopsis §D).

Deliberately rule-based rather than model-based. Two reasons:

1. Every extraction must be explainable — the report has to be able to say
   *why* it believes the organisation is "Acme Technologies", and a regex match
   with a captured span can say that. A transformer's attention cannot.
2. Extraction is upstream of the verdict. Putting a generative model here would
   reintroduce exactly the dependency the architecture is designed to avoid.

Each field carries its own confidence, derived from which pattern matched and
how strongly, so downstream checks know how much to trust what they were given.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Any

from dateutil import parser as date_parser

from app.pipeline.evidence import ExtractedFields

# --- Vocabulary ------------------------------------------------------------

# Corporate/academic suffixes, stripped when normalising an organisation name
# so "Acme Corp." and "Acme Corporation" resolve to the same cache key.
_ORG_SUFFIXES = (
    "private limited", "pvt ltd", "pvt. ltd.", "pvt limited",
    "limited", "ltd", "llp", "llc", "inc", "incorporated",
    "corporation", "corp", "company", "co", "gmbh", "plc", "sa", "nv", "bv",
    "foundation", "trust", "society",
)

# Tokens that make a line look like an organisation even without a suffix.
_ORG_KEYWORDS = (
    "university", "college", "institute", "institution", "academy", "school",
    "technologies", "technology", "solutions", "systems", "services",
    "labs", "laboratories", "software", "consultancy", "consulting",
    "industries", "enterprises", "group", "centre", "center", "council",
    "board", "department", "ministry", "association", "organisation",
    "organization", "polytechnic", "seminary", "campus",
)

_CREDENTIAL_TYPES: dict[str, tuple[str, ...]] = {
    "internship": ("internship", "intern ", "interned", "trainee", "traineeship"),
    "course_completion": (
        "course", "completed the course", "certificate of completion",
        "successfully completed", "training program", "training programme",
        "workshop", "bootcamp", "certification program",
    ),
    "degree": (
        "bachelor", "master", "doctor", "b.tech", "btech", "b.e.", "m.tech",
        "mtech", "b.sc", "m.sc", "bca", "mca", "mba", "ph.d", "phd", "diploma",
        "degree of", "has been awarded the degree",
    ),
    "experience": (
        "experience letter", "service certificate", "relieving letter",
        "employment certificate", "worked as", "has been employed",
        "to whom it may concern",
    ),
    "achievement": (
        "certificate of achievement", "certificate of merit", "award",
        "first prize", "runner up", "participation",
    ),
}

# Labelled-field patterns. Ordered: the earliest match wins, so an explicit
# "Organisation:" label beats a heuristic guess from the header.
#
# These are matched CASE-SENSITIVELY. Several rely on `[A-Z]` to find proper
# nouns, and a blanket re.IGNORECASE silently defeats that — it lets
# "has successfully completed" satisfy a pattern meant to capture a person's
# name. Label words that genuinely vary in case use an inline `(?i:...)` group,
# which scopes case-insensitivity to the label without relaxing the capture.
_ORG_PATTERNS: tuple[tuple[str, float], ...] = (
    (r"(?i:issued|awarded|presented)\s+(?i:by)[:\s]+([^\n]{3,90})", 0.90),
    (r"(?i:organi[sz]ation|company|institute|institution|employer)\s*[:\-]\s*([^\n]{3,90})", 0.95),
    (r"\b(?i:at)\s+((?:[A-Z][\w&.'-]*\s+){0,4}[A-Z][\w&.'-]*(?:\s+(?:Pvt\.?|Private|Ltd\.?|Limited|LLP|Inc\.?|Technologies|Solutions|Systems|University|College|Institute))+)", 0.78),
    # "...internship at Civora Nexus, starting from..." — an organisation with
    # no corporate suffix at all. Anchored on a following clause boundary so it
    # stops at the name rather than swallowing the rest of the sentence.
    (r"\b(?i:at)\s+([A-Z][\w&.'-]+(?:\s+[A-Z][\w&.'-]+){0,3})(?=\s*[,.]|\s+(?i:starting|from|during|where|on)\b)", 0.74),
    # "...under the Acme Internship Program 2026 at..." / "presented by ..."
    (r"(?i:under\s+the)\s+([A-Z][\w&.'-]+(?:\s+[A-Z][\w&.'-]+){0,3})\s+(?i:internship|program|programme|scheme)", 0.70),
    (r"([A-Z][\w&.'-]*(?:\s+[A-Z][\w&.'-]*){0,5}\s+(?i:University|College|Institute|Academy|Polytechnic))\b", 0.85),
    (r"([A-Z][\w&.'-]*(?:\s+[\w&.'-]+){0,4}\s+(?i:Pvt\.?\s*Ltd\.?|Private\s+Limited|Ltd\.?|LLP|Inc\.?|Corporation|Technologies|Solutions))", 0.82),
)

_NAME_PATTERNS: tuple[tuple[str, float], ...] = (
    (r"(?i:this\s+is\s+to\s+certify\s+that|certify\s+that)\s+(?:Mr\.?|Ms\.?|Mrs\.?|Dr\.?\s+)?([A-Z][a-zA-Z.'-]+(?:\s+[A-Z][a-zA-Z.'-]+){1,3})", 0.92),
    (r"(?i:name\s+of\s+(?:the\s+)?(?:student|candidate|employee|intern)|name)\s*[:\-]\s*([A-Z][a-zA-Z.'-]+(?:\s+[A-Z][a-zA-Z.'-]+){0,3})", 0.90),
    (r"(?i:awarded|presented|conferred)\s+(?i:to)\s+(?:Mr\.?|Ms\.?|Mrs\.?|Dr\.?\s+)?([A-Z][a-zA-Z.'-]+(?:\s+[A-Z][a-zA-Z.'-]+){1,3})", 0.88),
    (r"\bMr\.?\s+([A-Z][a-zA-Z.'-]+(?:\s+[A-Z][a-zA-Z.'-]+){1,3})", 0.70),
    (r"\bMs\.?\s+([A-Z][a-zA-Z.'-]+(?:\s+[A-Z][a-zA-Z.'-]+){1,3})", 0.70),
)

_ROLE_PATTERNS: tuple[tuple[str, float], ...] = (
    (r"(?i:designation|position|role|job\s+title)\s*[:\-]\s*([^\n]{3,70})", 0.95),
    (r"(?i:course|program(?:me)?|subject|specia[ls]i[sz]ation)\s*[:\-]\s*([^\n]{3,70})", 0.92),
    (r"(?i:degree\s+of)\s+([^\n]{3,70})", 0.88),
    (r"(?i:\bas\s+an?)\s+([A-Z][\w\s/&+-]{2,60}?)(?=\s+(?i:at|in|with|from|for|during)\b|[,.]|$)", 0.85),
    (r"(?i:successfully\s+completed(?:\s+the)?)\s+([^\n]{3,70}?)(?=\s+(?i:course|program(?:me)?|training|internship)\b)", 0.86),
    (r"(?i:internship\s+(?:in|on))\s+([^\n]{3,60})", 0.84),
    # "...under the Civora X Internship Program 2026 at..." — the programme is
    # what the certificate actually names, so it stands in for the role.
    (r"(?i:under\s+the)\s+([A-Z][\w\s&.'-]{3,48}?)\s*(?i:program|programme)\b", 0.72),
    # "...completed a 5-week remote internship..." / "...a summer internship..."
    (r"(?i:completed)\s+(?:an?\s+)?([\w\s-]{3,40}?internship)\b", 0.70),
)

_CERT_ID_PATTERNS: tuple[tuple[str, float], ...] = (
    (r"(?i:certificate|cert\.?|registration|enrol(?:l)?ment|reference|ref\.?|serial|id)\s*(?i:no\.?|number|#|id)?\s*[:\-]\s*([A-Z0-9][A-Z0-9/\-]{4,30})", 0.95),
    (r"\b([A-Z]{2,6}[-/]\d{2,6}[-/]\d{2,8})\b", 0.75),
    (r"\b(\d{4}[-/][A-Z]{2,6}[-/]\d{3,8})\b", 0.72),
)

# Trailing text that belongs to a *different* field but lands on the same OCR
# line. A certificate footer typically reads
# "Organisation: Acme Ltd        Authorised Signatory"
# across two columns, which OCR correctly merges into one line — so the capture
# has to be cut at whichever of these labels appears first.
_ORG_TRAILING_NOISE = re.compile(
    r"\s+(?:authoris(?:ed)?|authoriz(?:ed)?|signator|signature|date\b|"
    r"certificate\s+no|cert\.?\s*no|seal\b|registrar|director\b|principal\b|"
    r"dean\b|head\s+of|place\b|sample\b|verified\b)",
    re.IGNORECASE,
)

# The trailing \b was dropped deliberately. OCR routinely fuses the next word
# onto the unit ("a 5-weekremote internship"), and requiring a word boundary
# after "week" lost the duration entirely on real certificates.
_DURATION_PATTERN = re.compile(
    r"\b(\d{1,3})\s*[-–]?\s*(day|week|month|year)s?", re.IGNORECASE
)

# URLs and bare domains printed on the certificate. OCR frequently mangles the
# scheme ("nttps://" for "https://"), so the scheme is optional and loosely
# matched rather than required.
_URL_PATTERN = re.compile(
    r"(?:(?:ht|nt|h)t?tps?://|www\.)?"
    r"((?:[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\.)+"
    r"(?:com|org|net|in|edu|ac|io|co|dev|app|tech|info|biz|me|us|uk|edu\.in|ac\.in|co\.in|org\.in))"
    r"(/[^\s]*)?",
    re.IGNORECASE,
)

# Hosts that are never the issuer's own verification domain.
_NON_ISSUER_DOMAINS = frozenset(
    {
        "example.com", "google.com", "gmail.com", "yahoo.com", "outlook.com",
        "hotmail.com", "facebook.com", "linkedin.com", "twitter.com", "x.com",
        "instagram.com", "youtube.com", "w3.org", "adobe.com", "microsoft.com",
        "canva.com", "wordpress.com", "wixsite.com", "github.io",
    }
)

# Date ranges: "from X to Y", "X - Y", "between X and Y".
_RANGE_PATTERNS = (
    re.compile(
        r"from\s+(?P<start>[\w\s,./-]{6,28}?)\s+(?:to|till|until|through|-|–)\s+(?P<end>[\w\s,./-]{6,28}?)(?=[,.\n]|$)",
        re.IGNORECASE,
    ),
    re.compile(
        r"between\s+(?P<start>[\w\s,./-]{6,28}?)\s+and\s+(?P<end>[\w\s,./-]{6,28}?)(?=[,.\n]|$)",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:period|duration)\s*[:\-]\s*(?P<start>[\w\s,./-]{6,28}?)\s*(?:to|till|until|-|–)\s*(?P<end>[\w\s,./-]{6,28}?)(?=[,.\n]|$)",
        re.IGNORECASE,
    ),
    # A bare range on its own line: "5 JAN 2026 TO 11 FEBRUARY 2026".
    # Certificates print the period as a standalone banner as often as they
    # write "from ... to ...", and without this the end date was lost and a
    # fallback picked up an unrelated date instead.
    re.compile(
        r"(?P<start>\d{1,2}\s+[A-Za-z]{3,9},?\s+\d{4})\s*(?:to|till|until|through|[-–—])\s*(?P<end>\d{1,2}\s+[A-Za-z]{3,9},?\s+\d{4})",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?P<start>[A-Za-z]{3,9}\s+\d{1,2},?\s+\d{4})\s*(?:to|till|until|through|[-–—])\s*(?P<end>[A-Za-z]{3,9}\s+\d{1,2},?\s+\d{4})",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?P<start>\d{1,2}[/-]\d{1,2}[/-]\d{2,4})\s*(?:to|till|until|through|[-–—])\s*(?P<end>\d{1,2}[/-]\d{1,2}[/-]\d{2,4})",
        re.IGNORECASE,
    ),
)

_ISSUE_DATE_PATTERNS = (
    re.compile(r"(?:date\s+of\s+issue|issued\s+on|dated?|issue\s+date)\s*[:\-]?\s*([\w\s,./-]{6,28}?)(?=[,.\n]|$)", re.IGNORECASE),
)

# Standalone dates in the formats certificates actually use.
_LOOSE_DATE = re.compile(
    r"\b("
    r"\d{1,2}[/-]\d{1,2}[/-]\d{2,4}"                                    # 12/03/2024
    r"|\d{4}-\d{2}-\d{2}"                                               # 2024-03-12
    r"|\d{1,2}(?:st|nd|rd|th)?\s+[A-Za-z]{3,9},?\s+\d{4}"               # 12th March 2024
    r"|[A-Za-z]{3,9}\s+\d{1,2}(?:st|nd|rd|th)?,?\s+\d{4}"               # March 12, 2024
    r"|[A-Za-z]{3,9},?\s+\d{4}"                                         # March 2024
    r")\b"
)

# Lines that are decoration, not data — excluded from organisation guessing.
_NOISE_LINE = re.compile(
    r"^(?:certificate|certification|of|completion|achievement|participation|"
    r"internship|training|merit|excellence|award|this\s+is\s+to\s+certify)"
    r"[\s\W]*$",
    re.IGNORECASE,
)


def _clean(value: str | None) -> str | None:
    """Trim OCR noise from a captured span."""
    if not value:
        return None
    cleaned = re.sub(r"\s+", " ", value).strip(" \t\n\r.,;:-–—_|*\"'()[]")
    # Drop captures that are mostly punctuation or single characters.
    if len(cleaned) < 2 or not re.search(r"[A-Za-z]{2}", cleaned):
        return None
    return cleaned


def _first_match(
    text: str, patterns: tuple[tuple[str, float], ...]
) -> tuple[str | None, float]:
    """Return the first successful capture and the pattern's confidence.

    Matched case-sensitively: the patterns encode capitalisation deliberately
    to find proper nouns. Labels that vary in case carry their own inline
    `(?i:...)` scope.
    """
    for pattern, confidence in patterns:
        match = re.search(pattern, text, re.MULTILINE)
        if match:
            value = _clean(match.group(1))
            if value:
                return value, confidence
    return None, 0.0


def _trim_organization(value: str) -> str | None:
    """Cut an organisation capture at the next field's label.

    Two-column certificate footers put "Organisation: X" and "Authorised
    Signatory" on the same visual line, so the raw capture runs into the
    neighbouring column.
    """
    trimmed = _ORG_TRAILING_NOISE.split(value, maxsplit=1)[0]
    cleaned = _clean(trimmed)
    if not cleaned:
        return None

    # An organisation name running past ~10 words is a run-on line, not a name.
    words = cleaned.split()
    if len(words) > 10:
        cleaned = " ".join(words[:10])

    return cleaned


def _parse_date(raw: str | None) -> date | None:
    """Parse a date string tolerantly, rejecting implausible results.

    `dayfirst=True` matches the DD/MM/YYYY convention used across Indian and
    European certificates, which is the dominant format for this project's
    intended users.
    """
    if not raw:
        return None

    candidate = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", raw.strip(), flags=re.IGNORECASE)
    candidate = candidate.strip(" .,-–—")
    if len(candidate) < 4:
        return None

    try:
        parsed = date_parser.parse(candidate, dayfirst=True, fuzzy=True).date()
    except (ValueError, OverflowError, TypeError):
        return None

    # A certificate dated 1780 or 2190 is an OCR misread, not a date.
    if not (1950 <= parsed.year <= date.today().year + 2):
        return None
    return parsed


def normalise_org_name(name: str) -> str:
    """Canonical cache key for an organisation name."""
    lowered = re.sub(r"[^\w\s&-]", " ", name.lower())
    lowered = re.sub(r"\s+", " ", lowered).strip()

    changed = True
    while changed:
        changed = False
        for suffix in _ORG_SUFFIXES:
            if lowered.endswith(" " + suffix):
                lowered = lowered[: -(len(suffix) + 1)].strip()
                changed = True
    return lowered


def _guess_organization_from_layout(text: str) -> tuple[str | None, float]:
    """Fall back to layout: the issuer is usually the certificate's masthead.

    Scans the first lines for one containing an organisation keyword, skipping
    the decorative "CERTIFICATE OF COMPLETION" banner lines.
    """
    lines = [line.strip() for line in text.splitlines() if line.strip()]

    for index, line in enumerate(lines[:12]):
        if _NOISE_LINE.match(line) or len(line) < 5 or len(line) > 90:
            continue

        lowered = line.lower()
        if any(keyword in lowered for keyword in _ORG_KEYWORDS):
            # Earlier lines are more likely to be the masthead.
            confidence = 0.72 if index < 4 else 0.62
            cleaned = _clean(line)
            if cleaned:
                return cleaned, confidence

    return None, 0.0


def extract_issuer_domain(text: str) -> tuple[str | None, str | None]:
    """Find the issuer's own domain from a URL printed on the certificate.

    Returns (registrable_domain, full_url).

    A "verify at ..." link names the domain the issuer claims as its own. That
    is far stronger than guessing a domain from the organisation's name — and
    it is checkable rather than trusted: a forger printing a domain that does
    not resolve, or that was registered last month, is caught by the
    organisation check that follows.

    Verification paths are preferred over an incidental mention, since that is
    the link the issuer intends a verifier to use.
    """
    best: tuple[str, str] | None = None
    best_score = -1

    for match in _URL_PATTERN.finditer(text):
        host = match.group(1).lower().strip(".")
        path = (match.group(2) or "").lower()

        host = re.sub(r"^www\.", "", host)

        # Reduce to the registrable domain so a subdomain still resolves to
        # the issuer: "verify.acme.co.in" -> "acme.co.in".
        try:
            import tldextract

            parts = tldextract.extract(host)
            if parts.domain and parts.suffix:
                host = f"{parts.domain}.{parts.suffix}".lower()
        except Exception:
            pass

        if host in _NON_ISSUER_DOMAINS or host.count(".") == 0:
            continue
        if len(host) < 5:
            continue

        score = 0
        if any(
            hint in path
            for hint in ("verif", "validate", "authentic", "certificate", "cert")
        ):
            score += 2
        if path:
            score += 1

        if score > best_score:
            best_score = score
            best = (host, match.group(0))

    return best if best else (None, None)


def _detect_credential_type(text: str) -> tuple[str | None, float]:
    """Classify the credential by keyword density, not first hit.

    An internship letter frequently contains the word "course"; counting
    matches per category and taking the strongest is more stable than
    returning whichever keyword appeared first.
    """
    lowered = text.lower()
    scores: dict[str, int] = {}

    for credential_type, keywords in _CREDENTIAL_TYPES.items():
        hits = sum(lowered.count(keyword) for keyword in keywords)
        if hits:
            scores[credential_type] = hits

    if not scores:
        return None, 0.0

    best = max(scores, key=lambda key: scores[key])
    total = sum(scores.values())
    # Confidence reflects how dominant the winner is over the alternatives.
    confidence = min(0.95, 0.55 + 0.4 * (scores[best] / total))
    return best, confidence


def _extract_dates(text: str) -> tuple[date | None, date | None, date | None, str | None]:
    """Recover start, end, issue dates and the free-text duration."""
    start = end = issue = None
    duration_text: str | None = None

    for pattern in _RANGE_PATTERNS:
        match = pattern.search(text)
        if match:
            start = _parse_date(match.group("start"))
            end = _parse_date(match.group("end"))
            if start or end:
                break

    for pattern in _ISSUE_DATE_PATTERNS:
        match = pattern.search(text)
        if match:
            issue = _parse_date(match.group(1))
            if issue:
                break

    duration_match = _DURATION_PATTERN.search(text)
    if duration_match:
        duration_text = duration_match.group(0).strip()

    # Last resort: harvest loose dates and assign by ordering. Only done when a
    # labelled pattern found nothing, since positional guessing is weaker.
    if not (start and end):
        found = [
            parsed
            for parsed in (_parse_date(m.group(1)) for m in _LOOSE_DATE.finditer(text))
            if parsed
        ]
        unique = sorted(set(found))
        if len(unique) >= 2 and not start and not end:
            start, end = unique[0], unique[-1]
        if not issue and unique:
            # The issue date is the latest date on the document: a certificate
            # cannot be issued before the period it certifies has ended.
            issue = unique[-1]

    return start, end, issue, duration_text


def extract_fields(text: str, ocr_confidence: float) -> ExtractedFields:
    """Extract structured fields from recognised certificate text."""
    fields = ExtractedFields(raw_text=text, ocr_confidence=ocr_confidence)

    if not text or not text.strip():
        fields.needs_manual_review = True
        return fields

    confidences: dict[str, float] = {}

    organization, org_conf = _first_match(text, _ORG_PATTERNS)
    if not organization:
        organization, org_conf = _guess_organization_from_layout(text)
    if organization:
        fields.organization = _trim_organization(organization)
        if fields.organization:
            confidences["organization"] = org_conf

    recipient, name_conf = _first_match(text, _NAME_PATTERNS)
    if recipient:
        fields.recipient_name = recipient
        confidences["recipient_name"] = name_conf

    role, role_conf = _first_match(text, _ROLE_PATTERNS)
    if role:
        fields.role = role
        confidences["role"] = role_conf

    certificate_id, id_conf = _first_match(text, _CERT_ID_PATTERNS)
    if certificate_id:
        fields.certificate_id = certificate_id
        confidences["certificate_id"] = id_conf

    issuer_domain, issuer_url = extract_issuer_domain(text)
    fields.issuer_domain = issuer_domain
    fields.issuer_url = issuer_url
    if issuer_domain:
        confidences["issuer_domain"] = 0.9

    credential_type, type_conf = _detect_credential_type(text)
    if credential_type:
        fields.credential_type = credential_type
        confidences["credential_type"] = type_conf

    start, end, issue, duration_text = _extract_dates(text)
    fields.start_date = start
    fields.end_date = end
    fields.issue_date = issue
    fields.duration_text = duration_text
    if start:
        confidences["start_date"] = 0.8
    if end:
        confidences["end_date"] = 0.8
    if issue:
        confidences["issue_date"] = 0.75

    fields.field_confidence = confidences

    # Flag for manual review when OCR was shaky OR the essential fields are
    # missing. Either way, continuing silently would produce a confident
    # verdict built on nothing (synopsis §G, efficiency issue 2).
    from app.core.config import settings

    essential_missing = not fields.organization and not fields.role
    fields.needs_manual_review = (
        ocr_confidence < settings.OCR_REVIEW_THRESHOLD or essential_missing
    )

    return fields


def extraction_summary(fields: ExtractedFields) -> dict[str, Any]:
    """Compact coverage summary, used in findings and the API response."""
    tracked = (
        "organization", "recipient_name", "role", "credential_type",
        "start_date", "end_date", "issue_date", "certificate_id",
    )
    found = [name for name in tracked if getattr(fields, name)]
    return {
        "fields_found": found,
        "fields_missing": [name for name in tracked if name not in found],
        "coverage": round(len(found) / len(tracked), 3),
    }
