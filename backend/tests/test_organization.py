"""Tests for organisation identity matching and social-presence extraction.

These cover the two judgements that decide whether a certificate's issuer is
confirmed, and both have produced real false results during development:

* Name agreement — too loose and an unrelated site verifies the wrong
  organisation; too strict and an institution's own website is rejected
  because it brands itself by acronym.
* Social presence — the discriminator between a real employer and a domain
  that merely shares the organisation's name.

Everything here is offline. Live lookups are exercised separately; unit tests
must not depend on the network.
"""

from __future__ import annotations

import pytest

from app.pipeline.stages.organization import (
    _domain_label,
    _name_similarity,
    _name_variants,
    _significant_tokens,
    candidate_domains,
)
from app.services.web_intel import (
    _classify_social_url,
    extract_social_links,
    looks_parked,
)

GATE = 0.62


# ------------------------------------------------------- name agreement ----


@pytest.mark.parametrize(
    ("org", "title", "domain"),
    [
        # Institutions that brand by acronym. The domain carries the identity.
        ("MIT World Peace University", "MIT-WPU, Pune: UG Programs", "mitwpu.edu.in"),
        ("Larsen and Toubro", "L&T India", "larsentoubro.com"),
        # Full name present in the page title.
        ("Sandip University", "Sandip University, Nashik", "sandipuniversity.edu.in"),
        ("Infosys Limited", "Infosys - Consulting | Technology", "infosys.com"),
        # Company that drops its generic suffix in its own branding.
        ("Zensar Technologies", "AI-Led Digital Transformation | Zensar", "zensar.com"),
    ],
)
def test_real_organisation_sites_clear_the_gate(
    org: str, title: str, domain: str
) -> None:
    assert _name_similarity(org, title, domain=domain) >= GATE


@pytest.mark.parametrize(
    ("org", "title", "domain"),
    [
        # A real but unrelated company that happens to share a name fragment.
        # This one verified the wrong organisation in an earlier revision.
        (
            "Zentherix Global Institute of Applied Sciences",
            "Carrier-Grade Network Engineering, Security Software",
            "zentryxglobal.com",
        ),
        # Domain equal to only the first token of a longer claimed name.
        (
            "Quantavia Institute of Advanced Learning",
            "Quantavia",
            "quantavia.net",
        ),
        (
            "Brightpath Global Academy of Excellence",
            "Brightpath Academy",
            "brightpathacademy.org",
        ),
        # Nothing in common beyond a single word.
        ("Nordvale Technical Institute", "Nordvale Hardware Store", "nordvaleshop.com"),
    ],
)
def test_unrelated_sites_do_not_clear_the_gate(
    org: str, title: str, domain: str
) -> None:
    assert _name_similarity(org, title, domain=domain) < GATE


def test_name_variants_always_combine_at_least_two_tokens() -> None:
    """A bare first token must never be a variant.

    Otherwise "brightpathacademy.org" satisfies a claim from "Brightpath
    Global Academy of Excellence" on the strength of one shared word.
    """
    tokens = _significant_tokens("Brightpath Global Academy of Excellence")
    variants = _name_variants(tokens)

    assert "brightpath" not in variants
    assert all(len(variant) >= 4 for variant in variants)


def test_acronym_variant_matches_an_abbreviated_domain() -> None:
    tokens = _significant_tokens("MIT World Peace University")
    assert "mitwpu" in _name_variants(tokens)


def test_single_token_name_produces_no_variants() -> None:
    assert _name_variants(["acme"]) == set()


def test_domain_label_strips_suffix_and_punctuation() -> None:
    assert _domain_label("mitwpu.edu.in") == "mitwpu"
    assert _domain_label("larsen-toubro.com") == "larsentoubro"
    assert _domain_label(None) == ""


def test_candidate_domains_are_derived_from_the_name() -> None:
    domains = candidate_domains("Acme Technologies", 6)
    assert any(domain.startswith("acmetechnologies.") for domain in domains)
    assert len(domains) <= 6


# ------------------------------------------------------ social presence ----


def test_extracts_organisation_social_profiles() -> None:
    html = """
    <html><body>
      <footer>
        <a href="https://www.linkedin.com/company/acme-tech">LinkedIn</a>
        <a href="https://twitter.com/acmetech">Twitter</a>
        <a href="https://www.facebook.com/acmetech">Facebook</a>
        <a href="https://www.youtube.com/@acmetech">YouTube</a>
      </footer>
    </body></html>
    """
    social = extract_social_links(html)

    assert social.has_linkedin
    assert social.linkedin == "https://www.linkedin.com/company/acme-tech"
    assert set(social.platforms) == {"linkedin", "twitter", "facebook", "youtube"}
    assert social.count == 4


def test_ignores_share_and_widget_links() -> None:
    """Share buttons are page furniture, not the organisation's profiles."""
    html = """
    <html><body>
      <a href="https://www.facebook.com/sharer/sharer.php?u=x">Share</a>
      <a href="https://twitter.com/intent/tweet?url=x">Tweet</a>
      <a href="https://www.linkedin.com/shareArticle?url=x">Share</a>
    </body></html>
    """
    assert extract_social_links(html).count == 0


def test_personal_linkedin_profile_is_not_organisation_evidence() -> None:
    """A /in/ URL is a person. It does not show the organisation exists."""
    html = '<a href="https://www.linkedin.com/in/some-person">Founder</a>'
    assert extract_social_links(html).linkedin is None


def test_bare_platform_link_is_not_a_profile() -> None:
    assert _classify_social_url("https://twitter.com") is None
    assert _classify_social_url("https://www.linkedin.com/") is None


def test_classifies_linkedin_school_pages() -> None:
    """Universities use /school/ rather than /company/."""
    classified = _classify_social_url("https://www.linkedin.com/school/some-university")
    assert classified is not None
    assert classified[0] == "linkedin"


def test_social_presence_merge_fills_gaps_only() -> None:
    from app.services.web_intel import SocialPresence

    primary = SocialPresence(linkedin="https://linkedin.com/company/a")
    secondary = SocialPresence(
        linkedin="https://linkedin.com/company/b", twitter="https://twitter.com/b"
    )
    primary.merge(secondary)

    # The value already known wins; only the missing one is filled.
    assert primary.linkedin == "https://linkedin.com/company/a"
    assert primary.twitter == "https://twitter.com/b"


# -------------------------------------------------------- parked domains ---


@pytest.mark.parametrize(
    "text",
    [
        "This domain is for sale. Buy this domain today.",
        "Welcome to nginx! If you see this page, the web server is working.",
        "Coming soon. Our website is under construction.",
    ],
)
def test_detects_parked_pages(text: str) -> None:
    parked, reason = looks_parked(None, text)
    assert parked
    assert reason


def test_real_page_is_not_parked() -> None:
    text = (
        "Acme Technologies is an engineering consultancy founded in 1998, "
        "serving clients across manufacturing and logistics. Our teams in "
        "Pune and Bengaluru deliver software, automation and analytics "
        "programmes for industrial customers throughout South Asia and beyond."
    )
    parked, _reason = looks_parked("Acme Technologies | Home", text)
    assert not parked


def test_near_empty_page_counts_as_parked() -> None:
    parked, reason = looks_parked("Acme", "Hello")
    assert parked
    assert reason is not None
