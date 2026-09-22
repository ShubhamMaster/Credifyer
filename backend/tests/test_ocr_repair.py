"""Tests for OCR word-boundary repair.

These cover a failure mode observed on real output: recognisers drop
inter-word spaces in the tight serif typesetting certificates use, and the
repair that fixes it must not corrupt proper nouns in the process. Both
directions are regressions that reached the UI during development —
"In fosys Limited" appeared as an extracted organisation name.
"""

from __future__ import annotations

import pytest

from app.pipeline.stages.ocr import repair_word_boundaries


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        # Vocabulary segmentation
        ("INFOSYSLIMITED", "INFOSYS LIMITED"),
        ("SANDIPUNIVERSITY", "SANDIP UNIVERSITY"),
        ("CERTIFICATEOFINTERNSHIP", "CERTIFICATE OF INTERNSHIP"),
        ("WIPROLIMITED", "WIPRO LIMITED"),
        ("hassuccessfully", "has successfully"),
        ("aninternship", "an internship"),
        ("duringwhich", "during which"),
        # Case-transition splitting
        ("SoftwareDevelopmentIntern", "Software Development Intern"),
        ("DataAnalystIntern", "Data Analyst Intern"),
        # Letter/digit boundaries
        ("from02June2025to29August2025", "from 02 June 2025 to 29 August 2025"),
        ("Duration:3months", "Duration: 3 months"),
    ],
)
def test_repairs_merged_words(raw: str, expected: str) -> None:
    assert repair_word_boundaries(raw) == expected


@pytest.mark.parametrize(
    "token",
    [
        # Proper nouns that contain a short vocabulary word and must survive.
        # "Infosys" decomposes as "in" + "fosys"; it must not.
        "Infosys",
        "Intervention",
        "Zentherix",
        "Sharma",
        "Malhotra",
        "NPTEL",
        # Known words that are already whole.
        "University",
        "Technologies",
        "Engineering",
        "Consultancy",
        "Internship",
        "Certificate",
        "Administrator",
    ],
)
def test_leaves_whole_words_alone(token: str) -> None:
    assert repair_word_boundaries(token) == token


def test_preserves_identifiers() -> None:
    """Certificate numbers and dates must never be split."""
    for identifier in ("SU-2025-CS-04817", "INFY/INT/2025/22104", "03/09/2025"):
        assert repair_word_boundaries(identifier) == identifier


def test_preserves_line_structure() -> None:
    """Line breaks carry layout meaning and must survive the repair."""
    raw = "SANDIPUNIVERSITY\nCERTIFICATEOFINTERNSHIP\nAarav Sharma"
    result = repair_word_boundaries(raw)
    assert result.splitlines() == [
        "SANDIP UNIVERSITY",
        "CERTIFICATE OF INTERNSHIP",
        "Aarav Sharma",
    ]


def test_handles_empty_and_short_input() -> None:
    assert repair_word_boundaries("") == ""
    assert repair_word_boundaries("of") == "of"
    assert repair_word_boundaries("a b c") == "a b c"
