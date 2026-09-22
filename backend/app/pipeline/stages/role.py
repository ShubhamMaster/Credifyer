"""Stage 5 — role and claim plausibility.

Objective 3 of the synopsis: is the claimed role, course or programme plausible
*for that specific organisation*?

A certificate can name a real organisation and still be fraudulent, by claiming
a role that organisation does not offer — an "Aerospace Engineering Internship"
from a two-person accounting firm, or a "Doctor of Medicine" from a coding
bootcamp. Neither blockchain systems nor image forensics look at this.

Three independent signals, combined:

    1. Taxonomy sanity   — is this a recognised role at all, or invented?
    2. Sector alignment  — does the role's sector match the organisation's?
    3. Site corroboration — does the organisation's own site mention this role?

Only signal 3 depends on the network, and it reuses the page content already
fetched by the organisation stage rather than issuing new requests.

As with organisation verification, silence is not guilt: an unrecognised role
at an organisation whose website could not be read yields INSUFFICIENT.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Any

from rapidfuzz import fuzz, process

from app.pipeline.evidence import (
    CheckName,
    CheckResult,
    CheckStatus,
    Severity,
)
from app.pipeline.stages.organization import OrganizationEvidence

# Recognised role vocabulary by sector. Not exhaustive — it does not need to
# be. A role absent from this list is treated as unknown (insufficient), never
# as fake, so gaps cost coverage rather than causing false accusations.
ROLE_TAXONOMY: dict[str, tuple[str, ...]] = {
    "software": (
        "software engineer", "software developer", "web developer",
        "full stack developer", "frontend developer", "backend developer",
        "mobile app developer", "android developer", "ios developer",
        "python developer", "java developer", "software development intern",
        "programmer analyst", "devops engineer", "site reliability engineer",
        "cloud engineer", "systems engineer", "qa engineer", "test engineer",
        "software architect", "technical lead",
    ),
    "data": (
        "data scientist", "data analyst", "data engineer",
        "machine learning engineer", "ml engineer", "ai engineer",
        "business intelligence analyst", "research analyst",
        "deep learning intern", "data science intern", "statistician",
    ),
    "security": (
        "security analyst", "cyber security analyst", "security engineer",
        "penetration tester", "soc analyst", "information security officer",
        "cyber security intern", "security researcher",
    ),
    "design": (
        "ui designer", "ux designer", "ui ux designer", "graphic designer",
        "product designer", "visual designer", "design intern",
        "interaction designer",
    ),
    "business": (
        "business analyst", "business development executive", "marketing intern",
        "digital marketing executive", "sales executive", "hr intern",
        "human resources executive", "finance intern", "accounts assistant",
        "operations executive", "project manager", "product manager",
        "management trainee", "content writer",
    ),
    "engineering": (
        "mechanical engineer", "civil engineer", "electrical engineer",
        "electronics engineer", "chemical engineer", "aerospace engineer",
        "automobile engineer", "production engineer", "design engineer",
    ),
    "academic": (
        "bachelor of technology", "bachelor of engineering",
        "master of technology", "bachelor of science", "master of science",
        "bachelor of computer applications", "master of computer applications",
        "master of business administration", "doctor of philosophy",
        "diploma in engineering", "research scholar", "teaching assistant",
    ),
    "medical": (
        "doctor of medicine", "bachelor of medicine", "registered nurse",
        "medical intern", "clinical research associate", "pharmacist",
        "physiotherapist", "lab technician",
    ),
}

# Sectors an organisation kind can credibly certify. Used to flag a medical
# degree issued by a software company.
_ORG_KIND_SECTORS: dict[str, frozenset[str]] = {
    "university": frozenset(ROLE_TAXONOMY),  # universities may certify anything
    "college": frozenset(ROLE_TAXONOMY),
    "mooc": frozenset({"software", "data", "security", "design", "business", "academic"}),
    "platform": frozenset({"software", "data", "security", "design", "business"}),
    "company": frozenset(
        {"software", "data", "security", "design", "business", "engineering"}
    ),
}

# Signals in an organisation's name/site that reveal its own sector.
_ORG_SECTOR_HINTS: dict[str, tuple[str, ...]] = {
    "software": ("software", "technologies", "technology", "it services", "systems",
                 "digital", "infotech", "solutions", "computing", "cyber", "web"),
    "data": ("analytics", "data", "artificial intelligence", "machine learning"),
    "security": ("security", "cyber", "infosec", "forensics"),
    "design": ("design", "creative", "studio", "media", "advertising"),
    "business": ("consulting", "consultancy", "finance", "bank", "marketing",
                 "retail", "logistics", "insurance"),
    "engineering": ("engineering", "manufacturing", "industries", "construction",
                    "automobile", "motors", "infrastructure"),
    "academic": ("university", "college", "institute", "school", "academy",
                 "polytechnic", "education", "campus"),
    "medical": ("hospital", "medical", "healthcare", "clinic", "pharma",
                "nursing", "diagnostics"),
}

_ALL_ROLES: list[str] = [
    role for roles in ROLE_TAXONOMY.values() for role in roles
]
_ROLE_TO_SECTOR: dict[str, str] = {
    role: sector for sector, roles in ROLE_TAXONOMY.items() for role in roles
}


@dataclass(slots=True)
class RoleEvidence:
    """What was learned about the plausibility of the claimed role."""

    claimed_role: str | None
    normalized: str = ""
    matched_role: str | None = None
    match_score: float = 0.0
    role_sector: str | None = None
    org_sectors: list[str] = field(default_factory=list)
    sector_aligned: bool | None = None
    site_corroborated: bool = False
    site_matches: list[str] = field(default_factory=list)
    plausibility: float = 0.0
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "claimed_role": self.claimed_role,
            "normalized": self.normalized,
            "matched_role": self.matched_role,
            "match_score": round(self.match_score, 4),
            "role_sector": self.role_sector,
            "org_sectors": self.org_sectors,
            "sector_aligned": self.sector_aligned,
            "site_corroborated": self.site_corroborated,
            "site_matches": self.site_matches,
            "plausibility": round(self.plausibility, 4),
            "notes": self.notes,
        }


def normalise_role(role: str) -> str:
    """Canonical form of a role string for matching."""
    lowered = role.lower().strip()
    # Drop seniority prefixes: "Senior Software Engineer" and "Software
    # Engineer" are the same role for plausibility purposes.
    lowered = re.sub(
        r"^(senior|junior|jr\.?|sr\.?|lead|principal|associate|assistant|trainee)\s+",
        "",
        lowered,
    )
    lowered = re.sub(r"\b(intern(ship)?|trainee)\b", "intern", lowered)
    lowered = re.sub(r"[^\w\s]", " ", lowered)
    return re.sub(r"\s+", " ", lowered).strip()


def infer_org_sectors(
    org_name: str | None, org_evidence: OrganizationEvidence | None
) -> list[str]:
    """Infer which sectors an organisation plausibly operates in."""
    haystack_parts: list[str] = []
    if org_name:
        haystack_parts.append(org_name.lower())
    if org_evidence:
        for value in (
            org_evidence.website_title,
            org_evidence.description,
            org_evidence.primary_domain,
        ):
            if value:
                haystack_parts.append(value.lower())

    haystack = " ".join(haystack_parts)
    if not haystack:
        return []

    sectors = [
        sector
        for sector, hints in _ORG_SECTOR_HINTS.items()
        if any(hint in haystack for hint in hints)
    ]

    # Educational institutions certify across every discipline, so an academic
    # signal widens rather than narrows the plausible set.
    if "academic" in sectors:
        return sorted(set(ROLE_TAXONOMY))

    return sectors


def assess_role(
    role: str | None,
    credential_type: str | None,
    org_name: str | None,
    org_evidence: OrganizationEvidence | None,
) -> RoleEvidence:
    """Assess whether a claimed role is plausible for the organisation."""
    evidence = RoleEvidence(claimed_role=role)

    if not role or not role.strip():
        evidence.notes.append("No role, course or programme was extracted.")
        return evidence

    normalized = normalise_role(role)
    evidence.normalized = normalized

    # --- Signal 1: is this a recognised role at all? ------------------------
    match = process.extractOne(normalized, _ALL_ROLES, scorer=fuzz.token_set_ratio)
    if match:
        matched_role, raw_score, _index = match
        evidence.matched_role = matched_role
        evidence.match_score = raw_score / 100.0
        if evidence.match_score >= 0.72:
            evidence.role_sector = _ROLE_TO_SECTOR[matched_role]

    # --- Signal 2: does the role's sector fit the organisation? -------------
    evidence.org_sectors = infer_org_sectors(org_name, org_evidence)

    if evidence.role_sector and evidence.org_sectors:
        evidence.sector_aligned = evidence.role_sector in evidence.org_sectors
        if not evidence.sector_aligned:
            evidence.notes.append(
                f"A '{evidence.role_sector}' role is unusual for an "
                f"organisation whose apparent sector is "
                f"{', '.join(evidence.org_sectors)}."
            )

    # --- Signal 3: does the organisation's own site mention this role? ------
    if org_evidence and org_evidence.known_roles:
        for known in org_evidence.known_roles:
            if fuzz.token_set_ratio(normalized, known) >= 78:
                evidence.site_corroborated = True
                if known not in evidence.site_matches:
                    evidence.site_matches.append(known)

        if evidence.site_corroborated:
            evidence.notes.append(
                "The organisation's own website mentions this role or a close "
                "equivalent."
            )

    evidence.plausibility = _combine(evidence, credential_type)
    return evidence


def _combine(evidence: RoleEvidence, credential_type: str | None) -> float:
    """Fuse the three signals into a 0.0-1.0 plausibility score."""
    # Base: a recognised role starts credible, an unrecognised one starts
    # neutral (0.5) rather than low — the taxonomy is not exhaustive.
    if evidence.match_score >= 0.85:
        score = 0.80
    elif evidence.match_score >= 0.72:
        score = 0.68
    elif evidence.match_score >= 0.55:
        score = 0.55
    else:
        score = 0.45

    if evidence.sector_aligned is True:
        score += 0.12
    elif evidence.sector_aligned is False:
        # A real mismatch is the strongest negative signal this stage produces.
        score -= 0.35

    if evidence.site_corroborated:
        score += 0.20

    # A degree awarded by a non-academic organisation is implausible regardless
    # of how ordinary the degree itself is.
    if credential_type == "degree" and evidence.org_sectors:
        if "academic" not in evidence.org_sectors:
            score -= 0.25
            evidence.notes.append(
                "A degree is being claimed, but the issuing organisation does "
                "not appear to be an educational institution."
            )

    return round(max(0.0, min(1.0, score)), 4)


def build_check(evidence: RoleEvidence, duration_ms: int) -> CheckResult:
    """Turn role evidence into a CheckResult."""
    result = CheckResult(
        name=CheckName.ROLE,
        status=CheckStatus.INSUFFICIENT,
        score=0.0,
        duration_ms=duration_ms,
    )

    if not evidence.claimed_role:
        result.add(
            "role.not_extracted",
            "No role, course or programme could be read from the certificate, "
            "so its plausibility could not be assessed.",
            Severity.LOW,
        )
        result.confidence = 0.0
        return result

    result.score = evidence.plausibility

    # Confidence reflects how much independent evidence backed the assessment.
    signals = sum(
        (
            evidence.match_score >= 0.72,
            evidence.sector_aligned is not None,
            evidence.site_corroborated,
        )
    )
    result.confidence = {0: 0.25, 1: 0.55, 2: 0.78, 3: 0.92}[signals]

    if evidence.sector_aligned is False:
        result.status = CheckStatus.WARN
        result.add(
            "role.sector_mismatch",
            f"The claimed role '{evidence.claimed_role}' does not match the "
            f"apparent sector of the issuing organisation.",
            Severity.HIGH,
            role_sector=evidence.role_sector,
            org_sectors=evidence.org_sectors,
        )
    elif evidence.plausibility >= 0.7:
        result.status = CheckStatus.PASS
        result.add(
            "role.plausible",
            f"The claimed role '{evidence.claimed_role}' is a recognised role "
            "and is consistent with the issuing organisation.",
            Severity.INFO,
            matched_role=evidence.matched_role,
            match_score=round(evidence.match_score, 3),
        )
    elif signals == 0:
        result.status = CheckStatus.INSUFFICIENT
        result.confidence = 0.0
        result.add(
            "role.unknown",
            f"'{evidence.claimed_role}' is not in the recognised role "
            "taxonomy and no corroborating evidence was available. Reported as "
            "insufficient evidence rather than as a failure.",
            Severity.LOW,
        )
    else:
        result.status = CheckStatus.WARN
        result.add(
            "role.weak_support",
            f"The claimed role '{evidence.claimed_role}' could only be "
            "partially corroborated.",
            Severity.MEDIUM,
            plausibility=evidence.plausibility,
        )

    if evidence.site_corroborated:
        result.add(
            "role.site_corroborated",
            "The organisation's own website mentions this role: "
            + ", ".join(evidence.site_matches[:3]),
            Severity.INFO,
        )

    for note in evidence.notes:
        result.add("role.note", note, Severity.INFO)

    return result


def assess_with_timing(
    role: str | None,
    credential_type: str | None,
    org_name: str | None,
    org_evidence: OrganizationEvidence | None,
) -> tuple[RoleEvidence, CheckResult]:
    """Run the assessment and package it as a timed CheckResult."""
    started = time.perf_counter()
    evidence = assess_role(role, credential_type, org_name, org_evidence)
    duration_ms = int((time.perf_counter() - started) * 1000)
    return evidence, build_check(evidence, duration_ms)
