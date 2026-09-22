"""Tests for structured field extraction and internal consistency."""

from __future__ import annotations

from datetime import date

from app.pipeline.evidence import CheckStatus, Severity
from app.pipeline.stages.consistency import check_with_timing
from app.pipeline.stages.extraction import (
    extract_fields,
    normalise_org_name,
)

# A realistic certificate as it reaches extraction: after OCR and word-boundary
# repair, with the two-column footer merged onto one line as OCR produces it.
CERTIFICATE_TEXT = """SANDIP UNIVERSITY
CERTIFICATE OF INTERNSHIP
This is to certify that
Aarav Sharma
has successfully completed an internship as a Software Development Intern
from 02 June 2025 to 29 August 2025
Duration: 3 months
during which their conduct and performance were found to be satisfactory.
Certificate No: SU-2025-CS-04817
Date of Issue: 03/09/2025
Organisation: Sandip University Authorised Signatory"""


def test_extracts_every_field() -> None:
    fields = extract_fields(CERTIFICATE_TEXT, ocr_confidence=0.97)

    assert fields.organization == "Sandip University"
    assert fields.recipient_name == "Aarav Sharma"
    assert fields.role == "Software Development Intern"
    assert fields.credential_type == "internship"
    assert fields.start_date == date(2025, 6, 2)
    assert fields.end_date == date(2025, 8, 29)
    assert fields.issue_date == date(2025, 9, 3)
    assert fields.certificate_id == "SU-2025-CS-04817"
    assert fields.duration_text == "3 months"
    assert not fields.needs_manual_review


def test_organisation_is_trimmed_at_the_next_column() -> None:
    """A two-column footer merges into one OCR line.

    "Organisation: Sandip University    Authorised Signatory" must not become
    the organisation name "Sandip University Authorised Signatory", which would
    then fail every web lookup.
    """
    fields = extract_fields(CERTIFICATE_TEXT, ocr_confidence=0.97)
    assert "Signatory" not in (fields.organization or "")


def test_prose_is_not_mistaken_for_a_name() -> None:
    """Case-sensitive matching keeps sentence text out of the name field.

    Matching case-insensitively let "has successfully completed" satisfy the
    pattern meant to capture a capitalised personal name.
    """
    fields = extract_fields(CERTIFICATE_TEXT, ocr_confidence=0.97)
    assert fields.recipient_name is not None
    assert "successfully" not in fields.recipient_name.lower()


def test_low_confidence_is_flagged_for_review() -> None:
    fields = extract_fields(CERTIFICATE_TEXT, ocr_confidence=0.30)
    assert fields.needs_manual_review


def test_empty_text_is_flagged_not_crashed() -> None:
    fields = extract_fields("", ocr_confidence=0.0)
    assert fields.organization is None
    assert fields.needs_manual_review


def test_normalise_org_name_strips_legal_suffixes() -> None:
    assert normalise_org_name("Acme Technologies Pvt. Ltd.") == "acme technologies"
    assert normalise_org_name("ACME Corporation") == "acme"
    assert normalise_org_name("Infosys Limited") == "infosys"


# --------------------------------------------------------- consistency ----


def test_reversed_dates_are_critical() -> None:
    text = CERTIFICATE_TEXT.replace(
        "from 02 June 2025 to 29 August 2025",
        "from 01 July 2025 to 15 March 2025",
    )
    fields = extract_fields(text, ocr_confidence=0.97)
    _evidence, check = check_with_timing(fields)

    assert check.status is CheckStatus.FAIL
    assert any(f.severity is Severity.CRITICAL for f in check.findings)


def test_consistent_certificate_passes() -> None:
    fields = extract_fields(CERTIFICATE_TEXT, ocr_confidence=0.97)
    _evidence, check = check_with_timing(fields)

    assert check.status is CheckStatus.PASS
    assert check.score > 0.9


def test_duration_mismatch_is_reported() -> None:
    """A stated duration that contradicts the date range is a finding."""
    text = CERTIFICATE_TEXT.replace("Duration: 3 months", "Duration: 18 months")
    fields = extract_fields(text, ocr_confidence=0.97)
    _evidence, check = check_with_timing(fields)

    assert check.status is not CheckStatus.PASS
    assert any("duration" in f.code for f in check.findings)


def test_future_issue_date_is_reported() -> None:
    """A certificate issued in the future is flagged.

    The date used is deliberately near-future. A wildly future year (2099) is
    rejected at parse time as an OCR misread and never reaches this check —
    which is intended, but means it cannot exercise it.
    """
    next_year = date.today().year + 1
    text = CERTIFICATE_TEXT.replace(
        "Date of Issue: 03/09/2025", f"Date of Issue: 03/09/{next_year}"
    )
    fields = extract_fields(text, ocr_confidence=0.97)
    _evidence, check = check_with_timing(fields)

    assert fields.issue_date is not None and fields.issue_date.year == next_year
    assert any("future" in f.code for f in check.findings)


def test_implausible_year_is_rejected_at_parse_time() -> None:
    """A year far outside the plausible range is treated as an OCR misread."""
    text = CERTIFICATE_TEXT.replace(
        "Date of Issue: 03/09/2025", "Date of Issue: 03/09/2099"
    )
    fields = extract_fields(text, ocr_confidence=0.97)

    assert fields.issue_date is None or fields.issue_date.year != 2099
