"""Stage 6 — internal consistency of the certificate's own claims.

Objective 4 (first half). This check needs no network and no model: it asks
whether the document contradicts *itself*. That makes it the cheapest check in
the pipeline and often the most decisive, because forgers editing a real
certificate routinely change one date and forget the other.

Checks performed:

    * Chronology      — start before end, issue not before end, nothing future.
    * Duration        — stated duration agrees with the date range.
    * Plausibility    — no impossible spans (a 40-year internship).
    * Completeness    — are the fields a certificate of this kind must carry
                        actually present?
    * Text integrity  — repeated/garbled artefacts suggesting text was pasted.

Unlike the external checks, a contradiction here is *hard* evidence: a document
that says one thing and its opposite is defective regardless of who issued it.
That is why chronology violations are CRITICAL and can veto the verdict.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from app.pipeline.evidence import (
    CheckName,
    CheckResult,
    CheckStatus,
    ExtractedFields,
    Severity,
)

# Plausible spans per credential type, in days. Outside these a claim is
# suspicious on its face.
_DURATION_BOUNDS: dict[str, tuple[int, int]] = {
    "internship": (7, 730),          # a week to two years
    "course_completion": (1, 1095),  # a day to three years
    "degree": (180, 3650),           # six months to ten years
    "experience": (1, 18250),        # a day to fifty years
    "achievement": (0, 3650),
}

_UNIT_DAYS: dict[str, float] = {
    "day": 1.0,
    "week": 7.0,
    "month": 30.44,
    "year": 365.25,
}

# Fields a credential of each kind should carry to be meaningful.
_REQUIRED_FIELDS: dict[str, tuple[str, ...]] = {
    "internship": ("organization", "recipient_name", "role"),
    "course_completion": ("organization", "recipient_name"),
    "degree": ("organization", "recipient_name"),
    "experience": ("organization", "recipient_name", "role"),
    "achievement": ("organization", "recipient_name"),
}

_FIELD_LABELS = {
    "organization": "issuing organisation",
    "recipient_name": "recipient name",
    "role": "role or programme",
    "start_date": "start date",
    "end_date": "end date",
    "issue_date": "issue date",
}


@dataclass(slots=True)
class ConsistencyEvidence:
    """Outcome of the internal-consistency analysis."""

    violations: list[dict[str, Any]] = field(default_factory=list)
    observations: list[dict[str, Any]] = field(default_factory=list)
    computed_days: int | None = None
    stated_days: float | None = None
    completeness: float = 0.0
    checks_run: int = 0

    def violate(self, code: str, message: str, severity: Severity, **detail: Any) -> None:
        self.violations.append(
            {"code": code, "message": message, "severity": severity.value, **detail}
        )

    def observe(self, code: str, message: str, **detail: Any) -> None:
        self.observations.append({"code": code, "message": message, **detail})

    def to_dict(self) -> dict[str, Any]:
        return {
            "violations": self.violations,
            "observations": self.observations,
            "computed_days": self.computed_days,
            "stated_days": self.stated_days,
            "completeness": round(self.completeness, 4),
            "checks_run": self.checks_run,
        }


def _parse_duration_days(duration_text: str | None) -> float | None:
    """Convert "6 months" / "12 weeks" into a day count."""
    if not duration_text:
        return None

    match = re.search(
        r"(\d{1,3})\s*[-–]?\s*(day|week|month|year)s?", duration_text, re.IGNORECASE
    )
    if not match:
        return None

    quantity = int(match.group(1))
    unit = match.group(2).lower()
    return quantity * _UNIT_DAYS.get(unit, 1.0)


def check_consistency(fields: ExtractedFields) -> ConsistencyEvidence:
    """Run every internal-consistency check against the extracted fields."""
    evidence = ConsistencyEvidence()
    today = date.today()

    start, end, issue = fields.start_date, fields.end_date, fields.issue_date

    # --- Chronology ---------------------------------------------------------
    if start and end:
        evidence.checks_run += 1
        if end < start:
            evidence.violate(
                "consistency.reversed_dates",
                f"The end date ({end.isoformat()}) is before the start date "
                f"({start.isoformat()}).",
                Severity.CRITICAL,
                start=start.isoformat(),
                end=end.isoformat(),
            )
        else:
            evidence.computed_days = (end - start).days
            evidence.observe(
                "consistency.span",
                f"The certificate covers {evidence.computed_days} days, from "
                f"{start.isoformat()} to {end.isoformat()}.",
                days=evidence.computed_days,
            )

    if issue and end and issue < end:
        evidence.checks_run += 1
        # A few days' slack absorbs certificates dated on the final day.
        if (end - issue).days > 3:
            evidence.violate(
                "consistency.issued_before_end",
                f"The certificate is dated {issue.isoformat()}, which is "
                f"before the period it certifies ends ({end.isoformat()}).",
                Severity.HIGH,
                issue=issue.isoformat(),
                end=end.isoformat(),
            )

    # --- Future dates -------------------------------------------------------
    for label, value in (("start", start), ("end", end), ("issue", issue)):
        if value is None:
            continue
        evidence.checks_run += 1
        if value > today + timedelta(days=1):
            severity = Severity.CRITICAL if label == "issue" else Severity.HIGH
            evidence.violate(
                f"consistency.future_{label}_date",
                f"The {label} date ({value.isoformat()}) is in the future.",
                severity,
                value=value.isoformat(),
            )

    # --- Stated duration vs computed span -----------------------------------
    stated_days = _parse_duration_days(fields.duration_text)
    evidence.stated_days = stated_days

    if stated_days is not None and evidence.computed_days is not None:
        evidence.checks_run += 1
        computed = evidence.computed_days
        # 25% tolerance, floor 14 days: "6 months" for a 172-day span is fine,
        # calendar months vary, and OCR dates can be a day out.
        tolerance = max(14.0, stated_days * 0.25)
        if abs(computed - stated_days) > tolerance:
            evidence.violate(
                "consistency.duration_mismatch",
                f"The certificate states a duration of "
                f"'{fields.duration_text}' (about {stated_days:.0f} days) but "
                f"the dates span {computed} days.",
                Severity.HIGH,
                stated_days=round(stated_days),
                computed_days=computed,
            )
        else:
            evidence.observe(
                "consistency.duration_agrees",
                f"The stated duration '{fields.duration_text}' agrees with the "
                "date range.",
            )

    # --- Span plausibility for the credential type --------------------------
    if evidence.computed_days is not None and fields.credential_type:
        bounds = _DURATION_BOUNDS.get(fields.credential_type)
        if bounds:
            evidence.checks_run += 1
            minimum, maximum = bounds
            span = evidence.computed_days
            if span < minimum:
                evidence.violate(
                    "consistency.span_too_short",
                    f"A {fields.credential_type.replace('_', ' ')} lasting "
                    f"{span} days is shorter than is plausible "
                    f"(expected at least {minimum} days).",
                    Severity.MEDIUM,
                    span_days=span,
                    expected_min=minimum,
                )
            elif span > maximum:
                evidence.violate(
                    "consistency.span_too_long",
                    f"A {fields.credential_type.replace('_', ' ')} lasting "
                    f"{span} days is longer than is plausible "
                    f"(expected at most {maximum} days).",
                    Severity.MEDIUM,
                    span_days=span,
                    expected_max=maximum,
                )

    # --- Completeness -------------------------------------------------------
    required = _REQUIRED_FIELDS.get(
        fields.credential_type or "", ("organization", "recipient_name")
    )
    present = [name for name in required if getattr(fields, name, None)]
    evidence.completeness = len(present) / len(required) if required else 1.0
    evidence.checks_run += 1

    missing = [name for name in required if name not in present]
    if missing:
        labels = ", ".join(_FIELD_LABELS.get(name, name) for name in missing)
        evidence.violate(
            "consistency.missing_fields",
            f"Expected fields are missing from the certificate: {labels}.",
            Severity.MEDIUM if len(missing) < len(required) else Severity.HIGH,
            missing=missing,
        )

    if not any((start, end, issue)):
        evidence.violate(
            "consistency.no_dates",
            "No dates could be read from the certificate, so its claims could "
            "not be checked for chronological consistency.",
            Severity.MEDIUM,
        )

    # --- Text artefacts -----------------------------------------------------
    if fields.raw_text:
        evidence.checks_run += 1
        _check_text_artefacts(fields.raw_text, evidence)

    return evidence


def _check_text_artefacts(text: str, evidence: ConsistencyEvidence) -> None:
    """Look for textual signs that content was pasted or duplicated.

    Editing a certificate in an image editor and re-flowing text often leaves
    duplicated lines or doubled name fragments behind.
    """
    lines = [line.strip() for line in text.splitlines() if len(line.strip()) > 15]
    seen: dict[str, int] = {}
    for line in lines:
        key = re.sub(r"\s+", " ", line.lower())
        seen[key] = seen.get(key, 0) + 1

    duplicates = [line for line, count in seen.items() if count > 2]
    if duplicates:
        evidence.observe(
            "consistency.duplicate_lines",
            f"{len(duplicates)} line(s) appear three or more times in the "
            "document text.",
            count=len(duplicates),
        )

    # A name immediately repeated ("John John Smith") is a classic artefact of
    # overwriting a name field without clearing the original.
    doubled = re.findall(r"\b([A-Z][a-z]{2,})\s+\1\b", text)
    if doubled:
        evidence.violate(
            "consistency.doubled_words",
            "Immediately repeated words were found in the text "
            f"({', '.join(sorted(set(doubled))[:3])}), which can indicate an "
            "edited text field.",
            Severity.LOW,
            words=sorted(set(doubled))[:5],
        )


def build_check(evidence: ConsistencyEvidence, duration_ms: int) -> CheckResult:
    """Turn consistency evidence into a CheckResult."""
    result = CheckResult(
        name=CheckName.CONSISTENCY,
        status=CheckStatus.PASS,
        score=1.0,
        duration_ms=duration_ms,
    )

    if evidence.checks_run == 0:
        result.status = CheckStatus.INSUFFICIENT
        result.score = 0.0
        result.confidence = 0.0
        result.add(
            "consistency.nothing_to_check",
            "Too few fields were extracted to check the certificate's internal "
            "consistency.",
            Severity.LOW,
        )
        return result

    severity_penalty = {
        Severity.CRITICAL.value: 1.00,
        Severity.HIGH.value: 0.40,
        Severity.MEDIUM.value: 0.18,
        Severity.LOW.value: 0.06,
        Severity.INFO.value: 0.0,
    }

    penalty = 0.0
    worst = Severity.INFO
    order = list(Severity)

    for violation in evidence.violations:
        penalty += severity_penalty.get(violation["severity"], 0.1)
        severity = Severity(violation["severity"])
        if order.index(severity) > order.index(worst):
            worst = severity

        result.add(
            violation["code"],
            violation["message"],
            severity,
            **{
                key: value
                for key, value in violation.items()
                if key not in ("code", "message", "severity")
            },
        )

    for observation in evidence.observations:
        result.add(
            observation["code"],
            observation["message"],
            Severity.INFO,
            **{
                key: value
                for key, value in observation.items()
                if key not in ("code", "message")
            },
        )

    result.score = round(max(0.0, 1.0 - penalty), 4)

    if worst is Severity.CRITICAL:
        result.status = CheckStatus.FAIL
    elif worst in (Severity.HIGH, Severity.MEDIUM):
        result.status = CheckStatus.WARN
    else:
        result.status = CheckStatus.PASS

    # This check reasons only over fields OCR handed it, so its confidence is
    # bounded by how much of the certificate was actually read.
    result.confidence = round(0.5 + 0.5 * evidence.completeness, 4)
    return result


def check_with_timing(
    fields: ExtractedFields,
) -> tuple[ConsistencyEvidence, CheckResult]:
    """Run the checks and package them as a timed CheckResult."""
    started = time.perf_counter()
    evidence = check_consistency(fields)
    duration_ms = int((time.perf_counter() - started) * 1000)
    return evidence, build_check(evidence, duration_ms)
