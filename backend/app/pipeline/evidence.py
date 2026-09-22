"""The structured evidence record — the heart of Credifyer's architecture.

The synopsis is explicit that evidence-gathering and report-generation must be
architecturally separate, so that the authenticity outcome is always computed
independently of the LLM (synopsis §E, §F.3, §G).

This module defines the boundary that enforces that separation:

    stages  ->  EvidenceRecord  ->  scoring.py  ->  verdict
                      |
                      +---------->  llm/narrator.py  ->  prose

`scoring.py` reads the record and produces the verdict. The narrator reads the
SAME record plus the already-computed verdict, and may only describe them. It
is never in the path that determines the outcome — so an LLM failure, timeout
or hallucination cannot change whether a certificate passes.

Nothing in this module imports a database, a web framework or a model runtime.
It is plain data, which is what makes the boundary auditable.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from enum import StrEnum
from typing import Any


# Bumped whenever a check gains a signal or changes how it scores.
#
# Re-uploading an identical file normally returns the stored result instead of
# re-running the pipeline, which is right when the pipeline is unchanged and
# wrong the moment it is not: after the checks were improved, uploading the
# same certificate kept showing the old, thinner evidence with no indication
# why. Results produced by an older version are now re-verified rather than
# served.
#
#   1.0.0  initial pipeline
#   1.1.0  organisation presence: Wikidata, RDAP domain age, LinkedIn and
#          social profiles, parked-domain detection, issuer-domain extraction
PIPELINE_VERSION = "1.1.0"


class CheckStatus(StrEnum):
    """Outcome of a single verification check.

    `INSUFFICIENT` is deliberately distinct from `FAIL`. A small training
    provider with no web presence is not evidence of forgery — reporting it as
    a failure would manufacture false negatives (synopsis §G, efficiency
    issue 1). Absence of evidence is reported as absence of evidence.
    """

    PASS = "pass"
    FAIL = "fail"
    WARN = "warn"
    INSUFFICIENT = "insufficient"
    SKIPPED = "skipped"


class Verdict(StrEnum):
    """Overall authenticity outcome. Derived only from rules, never the LLM."""

    VERIFIED = "verified"
    LIKELY_AUTHENTIC = "likely_authentic"
    INCONCLUSIVE = "inconclusive"
    SUSPICIOUS = "suspicious"
    LIKELY_FAKE = "likely_fake"


class CheckName(StrEnum):
    """The five evidence checks described in synopsis §E."""

    OCR = "ocr"
    ORGANIZATION = "organization"
    ROLE = "role"
    CONSISTENCY = "consistency"
    INTEGRITY = "integrity"
    FORENSICS = "forensics"


class Severity(StrEnum):
    """How much a single finding should move the outcome."""

    INFO = "info"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


@dataclass(slots=True)
class Finding:
    """One atomic, traceable observation made by a check.

    Every sentence the report makes must trace back to a Finding — that is what
    makes the report auditable for a non-technical reviewer (synopsis §G,
    outcome 2). `source` records *where* the observation came from (a URL, a
    filename, an algorithm name), so a reviewer can independently re-check it.
    """

    code: str
    """Stable machine identifier, e.g. `org.domain_resolved`."""

    summary: str
    """One plain-English sentence. Shown directly in the UI."""

    severity: Severity = Severity.INFO
    source: str | None = None
    detail: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "summary": self.summary,
            "severity": self.severity.value,
            "source": self.source,
            "detail": self.detail,
        }


@dataclass(slots=True)
class CheckResult:
    """The result of one verification check."""

    name: CheckName
    status: CheckStatus
    score: float
    """Normalised 0.0–1.0 contribution. Meaningless when status is
    INSUFFICIENT or SKIPPED — see `counts_toward_score`."""

    confidence: float = 1.0
    """How much the check trusts its own score, 0.0–1.0. A check running on a
    blurry 400px scan reports the same score with lower confidence."""

    findings: list[Finding] = field(default_factory=list)
    duration_ms: int = 0
    error: str | None = None

    @property
    def counts_toward_score(self) -> bool:
        """Whether this check should influence the confidence score.

        A check with no evidence must not drag the score down, or every
        certificate from a small issuer would be scored as suspicious. Such
        checks are excluded from the weighted mean and their weight is
        redistributed across the checks that did produce evidence.
        """
        return self.status not in (CheckStatus.INSUFFICIENT, CheckStatus.SKIPPED)

    @property
    def worst_severity(self) -> Severity:
        if not self.findings:
            return Severity.INFO
        order = list(Severity)
        return max(self.findings, key=lambda f: order.index(f.severity)).severity

    def add(
        self,
        code: str,
        summary: str,
        severity: Severity = Severity.INFO,
        source: str | None = None,
        **detail: Any,
    ) -> Finding:
        """Record a finding and return it."""
        finding = Finding(
            code=code,
            summary=summary,
            severity=severity,
            source=source,
            detail=detail,
        )
        self.findings.append(finding)
        return finding

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name.value,
            "status": self.status.value,
            "score": round(self.score, 4),
            "confidence": round(self.confidence, 4),
            "counts_toward_score": self.counts_toward_score,
            "findings": [f.to_dict() for f in self.findings],
            "duration_ms": self.duration_ms,
            "error": self.error,
        }


@dataclass(slots=True)
class ExtractedFields:
    """Structured fields recovered from the certificate by OCR (synopsis §D)."""

    organization: str | None = None
    recipient_name: str | None = None
    role: str | None = None
    credential_type: str | None = None
    """e.g. internship / degree / course completion / experience letter."""

    start_date: date | None = None
    end_date: date | None = None
    issue_date: date | None = None
    certificate_id: str | None = None
    duration_text: str | None = None

    issuer_domain: str | None = None
    """Domain printed on the certificate itself, e.g. from a verification URL.

    Certificates increasingly carry a "verify at ..." link. That names the
    domain the issuer claims as its own, which is far stronger than guessing
    one from the organisation's name — and checkable, since a forger printing
    a domain that does not exist or was registered last month is caught by it.
    """

    issuer_url: str | None = None
    """The full URL the domain was taken from, kept for the audit trail."""

    raw_text: str = ""
    ocr_confidence: float = 0.0
    """Mean per-word confidence across the document, 0.0–1.0."""

    needs_manual_review: bool = False
    """True when OCR confidence fell below the review threshold. The pipeline
    continues but flags the extraction rather than silently trusting it."""

    field_confidence: dict[str, float] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        def iso(value: date | None) -> str | None:
            return value.isoformat() if value else None

        return {
            "organization": self.organization,
            "recipient_name": self.recipient_name,
            "role": self.role,
            "credential_type": self.credential_type,
            "start_date": iso(self.start_date),
            "end_date": iso(self.end_date),
            "issue_date": iso(self.issue_date),
            "certificate_id": self.certificate_id,
            "duration_text": self.duration_text,
            "issuer_domain": self.issuer_domain,
            "issuer_url": self.issuer_url,
            "ocr_confidence": round(self.ocr_confidence, 4),
            "needs_manual_review": self.needs_manual_review,
            "field_confidence": {
                k: round(v, 4) for k, v in self.field_confidence.items()
            },
            # raw_text is intentionally excluded: it is large and is surfaced
            # through a separate endpoint rather than embedded in every record.
        }


@dataclass(slots=True)
class DocumentInfo:
    """Facts about the uploaded file itself."""

    filename: str
    mime_type: str
    size_bytes: int
    sha256: str
    page_count: int = 1
    width: int = 0
    height: int = 0
    is_pdf: bool = False
    has_embedded_text: bool = False
    """PDFs with a real text layer skip OCR entirely — faster and exact."""

    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "filename": self.filename,
            "mime_type": self.mime_type,
            "size_bytes": self.size_bytes,
            "sha256": self.sha256,
            "page_count": self.page_count,
            "width": self.width,
            "height": self.height,
            "is_pdf": self.is_pdf,
            "has_embedded_text": self.has_embedded_text,
            "metadata": self.metadata,
        }


@dataclass(slots=True)
class EvidenceRecord:
    """Everything gathered about one certificate, before any report exists.

    This object is complete and frozen in meaning *before* the narrator is
    invoked. That ordering is the architectural guarantee of the project.
    """

    verification_id: str
    document: DocumentInfo
    fields: ExtractedFields = field(default_factory=ExtractedFields)
    checks: dict[CheckName, CheckResult] = field(default_factory=dict)

    # Populated by scoring.py — still before the LLM runs.
    confidence_score: float = 0.0
    verdict: Verdict = Verdict.INCONCLUSIVE
    verdict_rationale: list[str] = field(default_factory=list)
    """Rule-derived reasons, in plain English. These are computed, not written
    by the LLM — the narrator elaborates on them but cannot contradict them."""

    started_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    completed_at: datetime | None = None
    pipeline_version: str = PIPELINE_VERSION
    warnings: list[str] = field(default_factory=list)

    def record(self, result: CheckResult) -> None:
        self.checks[result.name] = result

    def get(self, name: CheckName) -> CheckResult | None:
        return self.checks.get(name)

    @property
    def duration_ms(self) -> int:
        end = self.completed_at or datetime.now(UTC)
        return int((end - self.started_at).total_seconds() * 1000)

    @property
    def all_findings(self) -> list[Finding]:
        return [f for check in self.checks.values() for f in check.findings]

    def findings_at_least(self, severity: Severity) -> list[Finding]:
        order = list(Severity)
        floor = order.index(severity)
        return [f for f in self.all_findings if order.index(f.severity) >= floor]

    def to_dict(self) -> dict[str, Any]:
        """Serialise for storage, the API and the narrator prompt.

        The narrator receives exactly this structure — nothing more. It has no
        access to the raw image, the model weights or the network, so it can
        only describe evidence that was actually collected.
        """
        return {
            "verification_id": self.verification_id,
            "pipeline_version": self.pipeline_version,
            "document": self.document.to_dict(),
            "fields": self.fields.to_dict(),
            "checks": {
                name.value: result.to_dict() for name, result in self.checks.items()
            },
            "confidence_score": round(self.confidence_score, 2),
            "verdict": self.verdict.value,
            "verdict_rationale": self.verdict_rationale,
            "started_at": self.started_at.isoformat(),
            "completed_at": (
                self.completed_at.isoformat() if self.completed_at else None
            ),
            "duration_ms": self.duration_ms,
            "warnings": self.warnings,
        }
