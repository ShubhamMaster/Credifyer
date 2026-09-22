"""Tests for the rule-based scoring and verdict engine.

This module is the one that decides whether a certificate passes, so its
behaviour is pinned here — particularly the two rules that are easy to
regress and costly to get wrong:

* Absence of evidence must not count against a certificate.
* A disqualifying finding must override a high numeric score.
"""

from __future__ import annotations

import pytest

from app.pipeline.evidence import (
    CheckName,
    CheckResult,
    CheckStatus,
    DocumentInfo,
    EvidenceRecord,
    Severity,
    Verdict,
)
from app.pipeline.scoring import compute_confidence, score_record


def make_record() -> EvidenceRecord:
    return EvidenceRecord(
        verification_id="test",
        document=DocumentInfo(
            filename="cert.jpg",
            mime_type="image/jpeg",
            size_bytes=1024,
            sha256="0" * 64,
        ),
    )


def add(
    record: EvidenceRecord,
    name: CheckName,
    status: CheckStatus,
    score: float,
    confidence: float = 1.0,
) -> CheckResult:
    result = CheckResult(
        name=name, status=status, score=score, confidence=confidence
    )
    record.record(result)
    return result


def test_all_checks_pass_yields_high_score() -> None:
    record = make_record()
    for name in (
        CheckName.ORGANIZATION,
        CheckName.ROLE,
        CheckName.CONSISTENCY,
        CheckName.FORENSICS,
        CheckName.INTEGRITY,
    ):
        add(record, name, CheckStatus.PASS, 1.0)

    assert compute_confidence(record) == pytest.approx(100.0)


def test_insufficient_evidence_does_not_reduce_the_score() -> None:
    """A check with no evidence is excluded, not scored as zero.

    Otherwise a genuine certificate from a small issuer with no website would
    be scored identically to one whose organisation was proven not to exist.
    """
    with_evidence = make_record()
    add(with_evidence, CheckName.FORENSICS, CheckStatus.PASS, 1.0)
    add(with_evidence, CheckName.CONSISTENCY, CheckStatus.PASS, 1.0)

    with_gap = make_record()
    add(with_gap, CheckName.FORENSICS, CheckStatus.PASS, 1.0)
    add(with_gap, CheckName.CONSISTENCY, CheckStatus.PASS, 1.0)
    add(with_gap, CheckName.ORGANIZATION, CheckStatus.INSUFFICIENT, 0.0, 0.0)

    assert compute_confidence(with_gap) == compute_confidence(with_evidence)


def test_failed_organisation_does_reduce_the_score() -> None:
    """A check that found contradicting evidence must count against."""
    baseline = make_record()
    add(baseline, CheckName.FORENSICS, CheckStatus.PASS, 1.0)
    add(baseline, CheckName.CONSISTENCY, CheckStatus.PASS, 1.0)

    contradicted = make_record()
    add(contradicted, CheckName.FORENSICS, CheckStatus.PASS, 1.0)
    add(contradicted, CheckName.CONSISTENCY, CheckStatus.PASS, 1.0)
    add(contradicted, CheckName.ORGANIZATION, CheckStatus.WARN, 0.2)

    assert compute_confidence(contradicted) < compute_confidence(baseline)


def test_critical_finding_overrides_a_high_score() -> None:
    """A disqualifying finding vetoes the verdict regardless of the score."""
    record = make_record()
    for name in (CheckName.ORGANIZATION, CheckName.ROLE, CheckName.INTEGRITY):
        add(record, name, CheckStatus.PASS, 1.0)

    failed = add(record, CheckName.CONSISTENCY, CheckStatus.FAIL, 0.0)
    failed.add(
        "consistency.reversed_dates",
        "The end date is before the start date.",
        Severity.CRITICAL,
    )

    score_record(record)
    assert record.verdict is Verdict.LIKELY_FAKE


def test_too_few_checks_is_inconclusive_not_authentic() -> None:
    """One passing check is not enough to claim a certificate is authentic."""
    record = make_record()
    add(record, CheckName.CONSISTENCY, CheckStatus.PASS, 1.0)
    add(record, CheckName.ORGANIZATION, CheckStatus.INSUFFICIENT, 0.0, 0.0)

    score_record(record)
    assert record.verdict is Verdict.INCONCLUSIVE


def test_verified_requires_a_cryptographic_signal() -> None:
    """A perfect score without an integrity signal caps at likely_authentic."""
    record = make_record()
    for name in (
        CheckName.ORGANIZATION,
        CheckName.ROLE,
        CheckName.CONSISTENCY,
        CheckName.FORENSICS,
    ):
        add(record, name, CheckStatus.PASS, 1.0)
    add(record, CheckName.INTEGRITY, CheckStatus.INSUFFICIENT, 0.0, 0.0)

    score_record(record)
    assert record.confidence_score == pytest.approx(100.0)
    assert record.verdict is Verdict.LIKELY_AUTHENTIC

    # With a passing integrity signal, the same evidence reaches VERIFIED.
    integrity = record.get(CheckName.INTEGRITY)
    assert integrity is not None
    integrity.status = CheckStatus.PASS
    integrity.score = 1.0
    integrity.confidence = 1.0
    integrity.add("integrity.hash_match", "The published hash matches.")

    score_record(record)
    assert record.verdict is Verdict.VERIFIED


def test_unconfirmed_organisation_caps_the_verdict() -> None:
    """A site found at the expected domain that is NOT the named organisation
    prevents a supportive conclusion, however strong the other checks."""
    record = make_record()
    for name in (CheckName.ROLE, CheckName.CONSISTENCY, CheckName.FORENSICS):
        add(record, name, CheckStatus.PASS, 1.0)
    add(record, CheckName.ORGANIZATION, CheckStatus.WARN, 0.25, 0.6)

    score_record(record)
    assert record.verdict is Verdict.INCONCLUSIVE


def test_no_usable_evidence_is_inconclusive() -> None:
    record = make_record()
    add(record, CheckName.ORGANIZATION, CheckStatus.INSUFFICIENT, 0.0, 0.0)
    add(record, CheckName.ROLE, CheckStatus.INSUFFICIENT, 0.0, 0.0)

    score_record(record)
    assert record.confidence_score == pytest.approx(50.0)
    assert record.verdict is Verdict.INCONCLUSIVE


def test_scoring_is_deterministic() -> None:
    """The same evidence must always produce the same verdict.

    This is what makes a verification reproducible months later.
    """
    def build() -> EvidenceRecord:
        record = make_record()
        add(record, CheckName.ORGANIZATION, CheckStatus.PASS, 0.9)
        add(record, CheckName.ROLE, CheckStatus.WARN, 0.55, 0.7)
        add(record, CheckName.CONSISTENCY, CheckStatus.PASS, 1.0)
        add(record, CheckName.FORENSICS, CheckStatus.PASS, 0.95, 0.8)
        return score_record(record)

    first, second = build(), build()
    assert first.confidence_score == second.confidence_score
    assert first.verdict == second.verdict
    assert first.verdict_rationale == second.verdict_rationale
