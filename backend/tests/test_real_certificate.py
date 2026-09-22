"""Extraction against a real certificate, not a generated sample.

The synthetic samples in `scripts/generate_samples.py` are clean and
predictable. A real certificate uploaded during testing broke extraction in
four separate ways at once, and every one of them is pinned here:

* The organisation appeared only as "...internship at Civora Nexus, starting
  from..." — no legal suffix, so the suffix-anchored pattern missed it and the
  whole organisation check was skipped with "no organisation name".
* The period was a standalone banner, "5 JAN 2026 TO 11 FEBRUARY 2026", with
  no "from". The end date was lost and a fallback substituted today's date.
* The duration read "a 5-weekremote internship"; a trailing \\b after the unit
  meant it matched nothing.
* A verification URL was printed on the certificate and ignored entirely,
  despite naming the issuer's own domain.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from app.pipeline.stages.extraction import extract_fields, extract_issuer_domain
from app.services.web_intel import looks_like_spa, looks_parked

FIXTURE = Path(__file__).parent / "fixtures" / "real_certificate.txt"


@pytest.fixture(scope="module")
def certificate_text() -> str:
    return FIXTURE.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def fields(certificate_text: str):
    return extract_fields(certificate_text, ocr_confidence=0.977)


def test_extracts_organisation_without_a_legal_suffix(fields) -> None:
    """"at Civora Nexus," — no Ltd, no Pvt, no University."""
    assert fields.organization == "Civora Nexus"


def test_extracts_recipient(fields) -> None:
    assert fields.recipient_name == "Vaibhavi Menghani"


def test_extracts_standalone_date_range(fields) -> None:
    """"5 JAN 2026 TO 11 FEBRUARY 2026" on its own line, with no "from"."""
    assert fields.start_date == date(2026, 1, 5)
    assert fields.end_date == date(2026, 2, 11)


def test_end_date_is_not_silently_replaced_by_today(fields) -> None:
    """The loose-date fallback previously substituted the current date."""
    assert fields.end_date != date.today()


def test_extracts_duration_fused_to_the_next_word(fields) -> None:
    """"a 5-weekremote internship" — OCR dropped the space after the unit."""
    assert fields.duration_text is not None
    assert "5" in fields.duration_text
    assert "week" in fields.duration_text.lower()


def test_extracts_certificate_id(fields) -> None:
    assert fields.certificate_id == "CNI-1892"


def test_detects_credential_type(fields) -> None:
    assert fields.credential_type == "internship"


def test_extracts_the_printed_verification_domain(fields) -> None:
    """The issuer's own domain, taken from the URL on the certificate.

    This is the strongest lead available: it names the domain the issuer
    claims, which can then be checked rather than guessed at.
    """
    assert fields.issuer_domain == "civoranexus.com"
    assert fields.issuer_url is not None


# -------------------------------------------------- issuer-domain parsing ---


def test_survives_ocr_mangling_the_url_scheme() -> None:
    """OCR read "https://" as "nttps://"; the domain must still be found."""
    domain, _url = extract_issuer_domain("nttps://civoranexus.com/intern-verification")
    assert domain == "civoranexus.com"


def test_prefers_a_verification_path_over_an_incidental_mention() -> None:
    text = (
        "Questions? email us via acmehost.com \n"
        "Verify this certificate at https://acme-institute.org/verify/12345"
    )
    domain, _url = extract_issuer_domain(text)
    assert domain == "acme-institute.org"


def test_reduces_a_subdomain_to_the_registrable_domain() -> None:
    domain, _url = extract_issuer_domain("https://verify.acme.co.in/cert/9")
    assert domain == "acme.co.in"


def test_ignores_generic_and_social_domains() -> None:
    text = "Follow us on facebook.com and email hr@gmail.com or see google.com"
    domain, _url = extract_issuer_domain(text)
    assert domain is None


def test_returns_nothing_when_no_url_is_present() -> None:
    assert extract_issuer_domain("Certificate of Completion") == (None, None)


# ------------------------------------------------ client-rendered websites ---


def test_single_page_application_is_not_parked() -> None:
    """A React shell serves an empty body until JavaScript runs.

    Treating that as a parked domain marked real company websites as
    placeholders — civoranexus.com scored 0 despite being a live site whose
    title matched the organisation exactly.
    """
    html = (
        '<html><head><title>Civora Nexus</title></head>'
        '<body><div id="root"></div>'
        '<script src="/assets/index-abc123.js"></script></body></html>'
    )
    parked, _reason = looks_parked("Civora Nexus", " ", html)
    assert not parked


def test_empty_page_without_an_app_shell_is_still_parked() -> None:
    html = "<html><head><title>x</title></head><body></body></html>"
    parked, reason = looks_parked("x", "", html)
    assert parked
    assert reason


def test_explicit_parking_markers_beat_the_spa_exemption() -> None:
    """An app shell must not launder a genuine for-sale page."""
    html = (
        '<html><head><title>Buy this domain</title></head>'
        '<body><div id="root">This domain is for sale</div>'
        "<script></script></body></html>"
    )
    parked, reason = looks_parked("Buy this domain", "This domain is for sale", html)
    assert parked
    assert reason


def test_detects_common_spa_frameworks() -> None:
    for marker in ('<div id="root">', '<div id="__next">', "<div data-reactroot>"):
        assert looks_like_spa(f"<body>{marker}<script src='a.js'></script></body>")


def test_static_page_is_not_an_spa() -> None:
    assert not looks_like_spa("<html><body><p>Hello world</p></body></html>")
