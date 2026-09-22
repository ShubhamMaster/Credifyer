"""Rule-based confidence scoring and verdict derivation.

This module — not the LLM — decides whether a certificate is authentic
(synopsis §F.3: "the authenticity outcome itself is derived from the
underlying rule-based and evidence-based checks, not from the LLM").

It is deliberately pure: given an `EvidenceRecord` it returns the same verdict
every time, with no I/O, no randomness and no model call. That determinism is
what makes a verification auditable and reproducible months later.
"""

from __future__ import annotations

from app.core.config import settings
from app.pipeline.evidence import (
    CheckName,
    CheckResult,
    CheckStatus,
    EvidenceRecord,
    Severity,
    Verdict,
)

# Checks whose failure is disqualifying on its own, regardless of how well the
# other checks scored. A certificate whose image shows splicing is not rescued
# by having a real issuing organisation.
_VETO_CHECKS: frozenset[CheckName] = frozenset(
    {CheckName.FORENSICS, CheckName.INTEGRITY}
)

# Which config weight applies to which check.
_WEIGHT_KEYS: dict[CheckName, str] = {
    CheckName.INTEGRITY: "integrity",
    CheckName.FORENSICS: "forensics",
    CheckName.ORGANIZATION: "organization",
    CheckName.ROLE: "role",
    CheckName.CONSISTENCY: "consistency",
}


def compute_confidence(record: EvidenceRecord) -> float:
    """Weighted confidence score in 0–100.

    Two design decisions matter here:

    1. Checks reporting INSUFFICIENT/SKIPPED are excluded and their weight is
       redistributed across the checks that did produce evidence. Without this,
       a legitimate certificate from an issuer with no website would be scored
       identically to one whose organisation was proven not to exist.

    2. Each check's weight is further scaled by its own self-reported
       confidence, so a low-quality scan contributes proportionally less.
    """
    weights = settings.score_weights

    numerator = 0.0
    denominator = 0.0

    for check_name, weight_key in _WEIGHT_KEYS.items():
        result = record.get(check_name)
        if result is None or not result.counts_toward_score:
            continue

        effective_weight = weights[weight_key] * max(0.0, min(1.0, result.confidence))
        if effective_weight <= 0:
            continue

        numerator += effective_weight * max(0.0, min(1.0, result.score))
        denominator += effective_weight

    if denominator == 0:
        # No check produced usable evidence. Return the midpoint, which maps to
        # INCONCLUSIVE — the honest answer, not a pass and not a failure.
        return 50.0

    return round((numerator / denominator) * 100.0, 2)


def _has_critical_failure(record: EvidenceRecord) -> list[str]:
    """Reasons a certificate is disqualified outright."""
    reasons: list[str] = []

    for check_name in _VETO_CHECKS:
        result = record.get(check_name)
        if result is None:
            continue
        if result.status is CheckStatus.FAIL:
            critical = [
                f
                for f in result.findings
                if f.severity in (Severity.CRITICAL, Severity.HIGH)
            ]
            if critical:
                reasons.extend(f.summary for f in critical)
            else:
                reasons.append(f"The {check_name.value} check failed.")

    # A CRITICAL finding anywhere is disqualifying even if its own check
    # otherwise passed — e.g. consistency noticing an end date before a start
    # date on a document that is forensically clean.
    for finding in record.findings_at_least(Severity.CRITICAL):
        if finding.summary not in reasons:
            reasons.append(finding.summary)

    return reasons


def derive_verdict(record: EvidenceRecord, score: float) -> tuple[Verdict, list[str]]:
    """Map evidence + score onto a verdict, with plain-English rationale.

    The rationale lines are the *computed* reasons. The narrator may expand on
    them but cannot contradict them, because the verdict is already fixed by
    the time it runs.
    """
    rationale: list[str] = []

    # --- 1. Vetoes: a disqualifying finding overrides the numeric score ------
    critical_reasons = _has_critical_failure(record)
    if critical_reasons:
        rationale.append(
            "One or more critical checks failed, which overrides the "
            "overall score."
        )
        rationale.extend(critical_reasons[:4])
        return Verdict.LIKELY_FAKE, rationale

    # --- 2. Coverage: how much evidence actually backs this score? ----------
    scored = [
        result
        for name, result in record.checks.items()
        if name in _WEIGHT_KEYS and result.counts_toward_score
    ]
    insufficient = [
        name.value
        for name, result in record.checks.items()
        if name in _WEIGHT_KEYS and result.status is CheckStatus.INSUFFICIENT
    ]

    # Fewer than two checks with real evidence is not enough to claim anything,
    # however high the score from those one or two checks happens to be.
    if len(scored) < 2:
        rationale.append(
            "Too few checks returned usable evidence to reach a conclusion "
            f"({len(scored)} of {len(_WEIGHT_KEYS)})."
        )
        if insufficient:
            rationale.append(
                "No evidence was available for: " + ", ".join(sorted(insufficient)) + "."
            )
        return Verdict.INCONCLUSIVE, rationale

    # --- 3. Score bands -----------------------------------------------------
    integrity = record.get(CheckName.INTEGRITY)
    has_cryptographic_proof = (
        integrity is not None
        and integrity.status is CheckStatus.PASS
        and bool(integrity.findings)
    )

    if score >= settings.VERDICT_VERIFIED_MIN and has_cryptographic_proof:
        verdict = Verdict.VERIFIED
        rationale.append(
            "All checks passed and the certificate carries a verifiable "
            "integrity signal."
        )
    elif score >= settings.VERDICT_LIKELY_AUTHENTIC_MIN:
        verdict = Verdict.LIKELY_AUTHENTIC
        rationale.append(
            "The gathered evidence supports this certificate, with no "
            "contradicting findings."
        )
        if score >= settings.VERDICT_VERIFIED_MIN and not has_cryptographic_proof:
            # Explain the ceiling, so a clean certificate scoring 94 doesn't
            # look arbitrarily downgraded.
            rationale.append(
                "A 'verified' outcome additionally requires a cryptographic "
                "integrity signal (hash, digital signature or QR code), which "
                "this certificate does not carry."
            )
    elif score >= settings.VERDICT_INCONCLUSIVE_MIN:
        verdict = Verdict.INCONCLUSIVE
        rationale.append(
            "The available evidence is mixed and does not support a "
            "conclusion either way."
        )
    elif score >= settings.VERDICT_SUSPICIOUS_MIN:
        verdict = Verdict.SUSPICIOUS
        rationale.append(
            "Several checks returned findings that warrant manual review "
            "before this certificate is accepted."
        )
    else:
        verdict = Verdict.LIKELY_FAKE
        rationale.append(
            "The majority of checks failed or contradicted the certificate's "
            "claims."
        )

    # --- 4. Organisation contradiction caps the verdict ---------------------
    # Organisation verification is this project's central contribution, so a
    # WARN there carries more weight than its share of the numeric score.
    # WARN specifically means sites WERE found at the expected domains and
    # none of them is this organisation — evidence against the certificate,
    # not merely absent evidence. A weighted mean lets strong forensic and
    # consistency scores wash that out; this does not.
    #
    # Note the asymmetry with INSUFFICIENT (no site found at all), which is
    # left alone: a small issuer with no website is not a forger.
    organisation = record.get(CheckName.ORGANIZATION)
    if (
        organisation is not None
        and organisation.status is CheckStatus.WARN
        and verdict in (Verdict.VERIFIED, Verdict.LIKELY_AUTHENTIC)
    ):
        verdict = Verdict.INCONCLUSIVE
        rationale.insert(
            0,
            "The issuing organisation could not be confirmed: a website was "
            "found at the expected address but it does not belong to the "
            "organisation named on the certificate. This prevents a "
            "supportive conclusion regardless of the other checks.",
        )

    # --- 5. Qualifiers appended to any verdict ------------------------------
    if insufficient:
        rationale.append(
            "No conclusive evidence was available for: "
            + ", ".join(sorted(insufficient))
            + ". This reduced coverage rather than counting against the "
            "certificate."
        )

    if record.fields.needs_manual_review:
        rationale.append(
            "Text extraction confidence was low "
            f"({record.fields.ocr_confidence:.0%}); the extracted fields "
            "should be confirmed by eye."
        )

    high_findings = [
        f
        for f in record.findings_at_least(Severity.HIGH)
        if f.summary not in rationale
    ]
    if high_findings and verdict in (Verdict.VERIFIED, Verdict.LIKELY_AUTHENTIC):
        # Never let a high-severity finding go unmentioned on a passing verdict.
        rationale.append("Note: " + high_findings[0].summary)

    return verdict, rationale


def score_record(record: EvidenceRecord) -> EvidenceRecord:
    """Compute the score and verdict and write them onto the record in place."""
    record.confidence_score = compute_confidence(record)
    record.verdict, record.verdict_rationale = derive_verdict(
        record, record.confidence_score
    )
    return record


def summarise_checks(record: EvidenceRecord) -> dict[str, int]:
    """Count checks by status — used for the dashboard summary strip."""
    counts = dict.fromkeys((status.value for status in CheckStatus), 0)
    for result in record.checks.values():
        counts[result.status.value] += 1
    return counts


def make_skipped(name: CheckName, reason: str) -> CheckResult:
    """A uniform SKIPPED result, so disabled stages still appear in the record.

    Silently omitting a disabled check would make the report look like it
    covered more ground than it did.
    """
    result = CheckResult(name=name, status=CheckStatus.SKIPPED, score=0.0, confidence=0.0)
    result.add(f"{name.value}.skipped", reason, Severity.INFO)
    return result
