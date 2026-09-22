"""Forensic detector regression tests.

Runs against the generated sample certificates. The property being pinned is
specificity: a genuine certificate must never be flagged as manipulated.

Copy-move detection on documents is adversarial in a way natural photographs
are not. Repeated glyphs produce many descriptor matches sharing one
horizontal offset, and decorative borders are translation-invariant along
their own axis, so both self-match under a naive test. An earlier revision
flagged every genuine certificate here as a critical copy-move — which would
have condemned real people's credentials.

Generate the fixtures with:
    python scripts/generate_samples.py --out ../samples
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from app.pipeline.stages.forensics import (
    analyse_forensics,
    copy_move_detection,
    error_level_analysis,
    jpeg_ghost_analysis,
    noise_residual_analysis,
)

SAMPLES = Path(__file__).resolve().parents[2] / "samples"

GENUINE = [
    "genuine-sandip-university.jpg",
    "genuine-sandip-university.png",
    "genuine-infosys.jpg",
    "genuine-infosys.png",
    "inconsistent-dates.png",
    "unknown-organisation.png",
]

pytestmark = pytest.mark.skipif(
    not SAMPLES.exists(),
    reason="Sample certificates not generated; run scripts/generate_samples.py",
)


def load(name: str) -> Image.Image:
    path = SAMPLES / name
    if not path.exists():
        pytest.skip(f"Sample {name} not generated")
    return Image.open(path).convert("RGB")


@pytest.mark.parametrize("name", GENUINE)
def test_genuine_certificates_are_not_flagged_as_copy_move(name: str) -> None:
    """The specificity guarantee: no false accusations on genuine documents."""
    image = load(name)
    signal = copy_move_detection(np.asarray(image, dtype=np.uint8))

    assert not signal.suspicious, (
        f"{name} was wrongly flagged as copy-move: {signal.explanation}"
    )


@pytest.mark.parametrize("name", GENUINE)
def test_genuine_certificates_score_clean_overall(name: str) -> None:
    """The fused forensic score stays in the clean band for real documents."""
    evidence = analyse_forensics(load(name))

    assert evidence.analysed
    assert evidence.combined_score < 0.4, (
        f"{name} scored {evidence.combined_score:.3f}: "
        f"{[s.name for s in evidence.suspicious_signals]}"
    )


def test_tampered_certificate_is_detected() -> None:
    """A pasted region is found once it is large enough to matter."""
    image = load("tampered-sandip-university.jpg")
    signal = copy_move_detection(np.asarray(image, dtype=np.uint8))

    assert signal.suspicious
    assert signal.detail.get("verified") is True
    assert signal.detail.get("duplicated_area_ratio", 0) > 0.002


def test_individual_methods_run_without_error() -> None:
    """Each classical method must return a usable signal, never raise."""
    image = load("genuine-sandip-university.jpg")
    array = np.asarray(image, dtype=np.uint8)

    for signal in (
        error_level_analysis(image),
        copy_move_detection(array),
        noise_residual_analysis(array),
        jpeg_ghost_analysis(image),
    ):
        assert 0.0 <= signal.score <= 1.0
        assert signal.explanation


def test_forensics_degrades_without_mfan() -> None:
    """With no MFAN weights the classical methods still produce a result.

    The whole pipeline must work on a fresh clone with no trained model.
    """
    evidence = analyse_forensics(load("genuine-sandip-university.jpg"))

    assert evidence.analysed
    assert len(evidence.signals) == 4
    if not evidence.mfan_available:
        assert any("MFAN" in note or "PyTorch" in note for note in evidence.notes)
