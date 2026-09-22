"""Stage 8 — image-forensic authenticity analysis.

This is the sub-problem the base paper addresses: Xu et al., "MFAN: Multi-Level
Features Attention Network for Fake Certificate Image Detection", *Entropy*
24(1):118, 2022. MFAN detects the four manipulation families that matter for
certificates — copy-move, splicing, removal and enhancement — directly in the
image.

Two tiers run here, and the split is deliberate:

    CLASSICAL (always available)
        Error Level Analysis, copy-move keypoint matching, noise-residual
        inconsistency and JPEG-ghost analysis. No training, no GPU, no weights.
        These work on a fresh clone, today.

    MFAN (when weights are present)
        The base-paper CNN. Contributes a learned manipulation probability that
        is fused with the classical signals.

The fusion is conservative: MFAN *strengthens* a conclusion the classical
signals already support, and on its own can only raise a warning. A single
learned score should not be able to condemn a certificate by itself — the
project's whole argument is that evidence must be traceable, and "the network
said so" is not traceable.

All analysis runs on the ORIGINAL image. Resizing destroys the compression
artefacts every one of these methods depends on.
"""

from __future__ import annotations

import io
import logging
import time
from dataclasses import dataclass, field
from typing import Any

import cv2
import numpy as np
from PIL import Image

from app.core.config import settings
from app.pipeline.evidence import (
    CheckName,
    CheckResult,
    CheckStatus,
    Severity,
)

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class ForensicSignal:
    """One forensic measurement."""

    name: str
    suspicious: bool
    score: float
    """0.0 (clean) - 1.0 (strongly manipulated)."""

    detail: dict[str, Any] = field(default_factory=dict)
    explanation: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "suspicious": self.suspicious,
            "score": round(self.score, 4),
            "explanation": self.explanation,
            "detail": self.detail,
        }


@dataclass(slots=True)
class ForensicEvidence:
    signals: list[ForensicSignal] = field(default_factory=list)
    mfan_available: bool = False
    mfan_probability: float | None = None
    mfan_device: str | None = None
    combined_score: float = 0.0
    """0.0 (clean) - 1.0 (manipulated)."""

    analysed: bool = False
    notes: list[str] = field(default_factory=list)

    @property
    def suspicious_signals(self) -> list[ForensicSignal]:
        return [signal for signal in self.signals if signal.suspicious]

    def to_dict(self) -> dict[str, Any]:
        return {
            "signals": [signal.to_dict() for signal in self.signals],
            "mfan_available": self.mfan_available,
            "mfan_probability": (
                round(self.mfan_probability, 4)
                if self.mfan_probability is not None
                else None
            ),
            "mfan_device": self.mfan_device,
            "combined_score": round(self.combined_score, 4),
            "analysed": self.analysed,
            "notes": self.notes,
        }


# ------------------------------------------------------- classical methods ---


def error_level_analysis(image: Image.Image) -> ForensicSignal:
    """Error Level Analysis.

    Re-saving a JPEG at a known quality and differencing against the original
    reveals regions at a *different* compression generation. A spliced-in
    region has been compressed a different number of times from its
    surroundings, so it lights up.

    Reported as the ratio of high-error area to total area, plus how clustered
    that area is — uniform noise across the whole image is just a low-quality
    scan, whereas a tight cluster is a pasted region.
    """
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=settings.ELA_QUALITY)
    buffer.seek(0)
    recompressed = Image.open(buffer).convert("RGB")

    original = np.asarray(image.convert("RGB"), dtype=np.int16)
    resaved = np.asarray(recompressed, dtype=np.int16)
    difference = np.abs(original - resaved).astype(np.uint8)

    ela_gray = cv2.cvtColor(difference, cv2.COLOR_RGB2GRAY)
    peak = float(ela_gray.max())

    if peak < 1e-6:
        return ForensicSignal(
            name="error_level_analysis",
            suspicious=False,
            score=0.0,
            explanation=(
                "Error Level Analysis found no measurable recompression "
                "difference, which is typical of a losslessly stored image."
            ),
            detail={"peak_error": peak},
        )

    normalised = (ela_gray.astype(np.float32) / peak * 255).astype(np.uint8)

    # Regions well above the mean are candidate edits.
    threshold = float(np.mean(normalised) + 2.2 * np.std(normalised))
    threshold = min(max(threshold, 40.0), 230.0)
    _ret, mask = cv2.threshold(normalised, threshold, 255, cv2.THRESH_BINARY)

    # Morphological opening removes isolated hot pixels (sensor noise, text
    # antialiasing) so only coherent regions survive.
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (5, 5))
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel, iterations=1)

    total_pixels = mask.size
    hot_ratio = float(np.count_nonzero(mask)) / total_pixels

    contours, _hierarchy = cv2.findContours(
        mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
    )
    significant = [
        contour for contour in contours if cv2.contourArea(contour) > total_pixels * 0.0015
    ]

    largest_ratio = 0.0
    if significant:
        largest_ratio = max(cv2.contourArea(c) for c in significant) / total_pixels

    # A single large coherent hot region is the real signal. Diffuse hot area
    # across the whole image is compression history, not an edit.
    suspicious = (
        largest_ratio > settings.ELA_SUSPICION_THRESHOLD * 0.35
        and hot_ratio < 0.45
        and len(significant) <= 12
    )

    score = min(1.0, largest_ratio / max(settings.ELA_SUSPICION_THRESHOLD, 1e-6))
    if hot_ratio > 0.45:
        # Whole-image noise: down-weight rather than flag.
        score *= 0.3
        suspicious = False

    return ForensicSignal(
        name="error_level_analysis",
        suspicious=suspicious,
        score=round(float(score), 4),
        explanation=(
            f"Error Level Analysis found {len(significant)} region(s) at a "
            f"different compression level from the rest of the image, the "
            f"largest covering {largest_ratio:.1%} of it."
            if suspicious
            else "Error Level Analysis found a uniform compression level "
            "across the image, with no isolated regions standing out."
        ),
        detail={
            "hot_area_ratio": round(hot_ratio, 5),
            "largest_region_ratio": round(largest_ratio, 5),
            "region_count": len(significant),
            "threshold": round(threshold, 2),
        },
    )


def copy_move_detection(image: np.ndarray) -> ForensicSignal:
    """Copy-move detection via ORB keypoint self-matching.

    A region duplicated inside the same image produces keypoint pairs that are
    near-identical in descriptor space but far apart in pixel space. Genuine
    repeated structure (a ruled line, a repeated border motif) also does this,
    so matches are filtered by: minimum spatial separation, descriptor
    distance, and — decisively — whether the matches share a *consistent*
    translation vector, which is what an actual paste produces.
    """
    gray = cv2.cvtColor(image, cv2.COLOR_RGB2GRAY) if image.ndim == 3 else image

    orb = cv2.ORB_create(nfeatures=3000, scaleFactor=1.2, nlevels=8)
    keypoints, descriptors = orb.detectAndCompute(gray, None)

    if descriptors is None or len(keypoints) < 24:
        return ForensicSignal(
            name="copy_move",
            suspicious=False,
            score=0.0,
            explanation=(
                "Too few distinctive features were found to test for "
                "duplicated regions."
            ),
            detail={"keypoints": len(keypoints) if keypoints else 0},
        )

    matcher = cv2.BFMatcher(cv2.NORM_HAMMING, crossCheck=False)
    # k=3: the nearest neighbour is the keypoint itself, so real duplicates
    # appear at ranks 2 and 3.
    matches = matcher.knnMatch(descriptors, descriptors, k=3)

    diagonal = float(np.hypot(*gray.shape[:2]))
    min_separation = diagonal * 0.06  # ignore neighbouring keypoints

    vectors: list[tuple[float, float]] = []
    pairs: list[tuple[int, int, float]] = []

    for match_group in matches:
        for match in match_group[1:]:  # skip the self-match
            if match.distance > 42:  # Hamming distance over 256-bit descriptors
                continue

            source = keypoints[match.queryIdx].pt
            target = keypoints[match.trainIdx].pt
            dx, dy = target[0] - source[0], target[1] - source[1]
            separation = float(np.hypot(dx, dy))

            if separation < min_separation:
                continue

            vectors.append((dx, dy))
            pairs.append((match.queryIdx, match.trainIdx, separation))

    if len(vectors) < settings.COPY_MOVE_MIN_MATCHES:
        return ForensicSignal(
            name="copy_move",
            suspicious=False,
            score=0.0,
            explanation="No duplicated regions were detected within the image.",
            detail={"keypoints": len(keypoints), "candidate_pairs": len(vectors)},
        )

    # Cluster the translation vectors. A genuine copy-move yields many pairs
    # sharing one offset; coincidental matches scatter.
    #
    # Quantisation only GROUPS the vectors. Verification then uses the median
    # of each group's actual members, because a quantised offset is up to 6px
    # from the truth and the region test relies on exact pixel alignment — at
    # the wrong offset a real paste cancels to nothing and is missed entirely.
    array = np.array(vectors, dtype=np.float32)
    quantised = np.round(array / 12.0).astype(np.int32)
    unique, inverse, counts = np.unique(
        quantised, axis=0, return_inverse=True, return_counts=True
    )
    inverse = inverse.reshape(-1)

    # --- Region verification -------------------------------------------------
    # Keypoint agreement alone is NOT sufficient evidence on a document, for
    # two reasons that both fire on a perfectly genuine certificate:
    #
    #   * Text is full of repeated glyphs and words, which produce many
    #     descriptor matches sharing one horizontal offset.
    #   * Decorative borders and rules are translation-invariant along their
    #     own axis — a horizontal line shifted horizontally still matches
    #     itself exactly.
    #
    # So each candidate offset is verified by checking that a contiguous,
    # two-dimensional REGION is genuinely duplicated there. The top candidates
    # are all tested rather than only the most popular, because the border
    # artefact often outvotes the real paste.
    ranked = np.argsort(counts)[::-1][:10]

    best_ratio = 0.0
    best_box: list[int] | None = None
    best_verified_offset: np.ndarray | None = None
    best_verified_count = 0

    line_mask = _long_line_mask(gray)

    # Candidates from two independent sources: ORB feature clusters (good at
    # seals, logos and signatures) and block self-matching (good at pasted
    # blocks of body text). Each finds duplications the other misses.
    candidates: list[tuple[np.ndarray, int]] = [
        (np.median(array[inverse == index], axis=0), int(counts[index]))
        for index in ranked
        if int(counts[index]) >= settings.COPY_MOVE_MIN_MATCHES
    ]
    candidates.extend(
        (offset, 0) for offset in _block_match_offsets(gray, min_separation)
    )

    for candidate_offset, candidate_count in candidates:
        ratio, box = _verify_duplicate_region(gray, candidate_offset, line_mask)

        if ratio > best_ratio:
            best_ratio = ratio
            best_box = box
            best_verified_offset = candidate_offset
            best_verified_count = candidate_count

    top_index = int(np.argmax(counts))
    top_count = int(counts[top_index])
    top_offset = np.median(array[inverse == top_index], axis=0)

    # A pasted block is one coherent area; repeated glyphs are scattered
    # specks and borders are thin strips. Both are excluded by this point.
    if best_ratio < _MIN_DUPLICATE_RATIO or best_verified_offset is None:
        return ForensicSignal(
            name="copy_move",
            suspicious=False,
            score=0.0,
            explanation=(
                f"{top_count} feature pairs shared a translation offset, but "
                "no contiguous duplicated region was found at any candidate "
                "offset. This is the expected pattern for repeated text and "
                "decorative borders rather than a copied region."
            ),
            detail={
                "keypoints": len(keypoints),
                "candidate_pairs": len(vectors),
                "clustered_matches": top_count,
                "dominant_offset": [float(top_offset[0]), float(top_offset[1])],
                "best_region_ratio": round(best_ratio, 6),
                "offsets_tested": len(ranked),
                "verified": False,
            },
        )

    score = min(1.0, best_ratio / 0.01)

    return ForensicSignal(
        name="copy_move",
        suspicious=True,
        score=round(float(score), 4),
        explanation=(
            f"A contiguous region covering {best_ratio:.2%} of the image is "
            f"duplicated at an offset of ({best_verified_offset[0]:+.0f}, "
            f"{best_verified_offset[1]:+.0f}) px, confirmed by "
            f"{best_verified_count} matching feature pairs. This indicates a "
            "region was copied and pasted elsewhere in the document."
        ),
        detail={
            "keypoints": len(keypoints),
            "candidate_pairs": len(vectors),
            "clustered_matches": best_verified_count,
            "dominant_offset": [
                float(best_verified_offset[0]),
                float(best_verified_offset[1]),
            ],
            "duplicated_area_ratio": round(best_ratio, 6),
            "region_box": best_box,
            "offsets_tested": len(ranked),
            "verified": True,
        },
    )


def _block_match_offsets(
    gray: np.ndarray, min_separation: float, limit: int = 8
) -> list[np.ndarray]:
    """Candidate translation offsets found by block self-matching.

    Complements the ORB search rather than duplicating it. ORB locates corner
    *features*, so it reliably finds duplicated logos and seals but can miss a
    pasted block of body text, whose interior is smooth and corner-poor. This
    hashes overlapping blocks and pairs up those that are near-identical yet
    far apart, which finds duplicated *regions* directly.

    Runs on a downscaled copy: a duplicated region large enough to matter
    survives the downscale, and the cost drops by more than an order of
    magnitude.
    """
    height, width = gray.shape[:2]
    # 900px keeps a modest pasted strip (a footer line, a date field) larger
    # than the 16px block grid; 600px shrinks it below detectability.
    scale = 900.0 / max(height, width) if max(height, width) > 900 else 1.0
    if scale < 1.0:
        small = cv2.resize(
            gray, (int(width * scale), int(height * scale)),
            interpolation=cv2.INTER_AREA,
        )
    else:
        small = gray

    small_h, small_w = small.shape[:2]
    block, stride = 16, 8
    scaled_separation = min_separation * scale

    buckets: dict[bytes, list[tuple[int, int]]] = {}

    for y in range(0, small_h - block + 1, stride):
        for x in range(0, small_w - block + 1, stride):
            patch = small[y : y + block, x : x + block]
            # Blank paper hashes identically everywhere; skip it.
            if patch.std() < 10.0:
                continue

            thumbnail = cv2.resize(patch, (8, 8), interpolation=cv2.INTER_AREA)
            # Median threshold gives a 64-bit hash invariant to brightness
            # shifts, so a re-compressed paste still collides with its source.
            bits = thumbnail > np.median(thumbnail)
            key = np.packbits(bits.flatten()).tobytes()
            buckets.setdefault(key, []).append((x, y))

    offsets: list[tuple[float, float]] = []
    for positions in buckets.values():
        if len(positions) < 2:
            continue
        # Bucket sizes are O(n^2) to pair; a huge bucket is repeated texture,
        # not a paste, so cap it rather than paying for it.
        if len(positions) > 24:
            continue

        for index, (x1, y1) in enumerate(positions):
            for x2, y2 in positions[index + 1 :]:
                dx, dy = x2 - x1, y2 - y1
                if float(np.hypot(dx, dy)) < scaled_separation:
                    continue
                offsets.append((dx / scale, dy / scale))

    if not offsets:
        return []

    array = np.array(offsets, dtype=np.float32)
    quantised = np.round(array / 12.0).astype(np.int32)
    unique, inverse, counts = np.unique(
        quantised, axis=0, return_inverse=True, return_counts=True
    )
    inverse = inverse.reshape(-1)

    ranked = np.argsort(counts)[::-1][:limit]
    return [
        np.median(array[inverse == index], axis=0)
        for index in ranked
        if counts[index] >= 2
    ]


def _long_line_mask(gray: np.ndarray) -> np.ndarray:
    """Mask of long straight rules and borders.

    These are translation-invariant along their own axis, so they self-match
    under any shift in that direction and would otherwise dominate every
    duplicate-region test on a bordered document.
    """
    height, width = gray.shape[:2]

    # Ink is dark on light paper, so invert before extracting structure.
    _threshold, binary = cv2.threshold(
        gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU
    )

    horizontal_len = max(30, width // 12)
    vertical_len = max(30, height // 12)

    horizontal = cv2.morphologyEx(
        binary, cv2.MORPH_OPEN,
        cv2.getStructuringElement(cv2.MORPH_RECT, (horizontal_len, 1)),
    )
    vertical = cv2.morphologyEx(
        binary, cv2.MORPH_OPEN,
        cv2.getStructuringElement(cv2.MORPH_RECT, (1, vertical_len)),
    )

    lines = cv2.bitwise_or(horizontal, vertical)
    # Dilate generously: the goal is to exclude the line's whole neighbourhood,
    # including its antialiased edges.
    return cv2.dilate(
        lines, cv2.getStructuringElement(cv2.MORPH_RECT, (15, 15)), iterations=2
    )


# Block-level verification parameters.
_BLOCK = 24                  # px per block
_BLOCK_MATCH_FRACTION = 0.94 # fraction of a block's pixels that must match
_BLOCK_MIN_STD = 12.0        # a block must carry real content, not blank paper
_BLOCK_LINE_COVERAGE = 0.25  # blocks this covered by a rule/border are ignored
_MIN_REGION_BLOCKS = 10      # smallest credible paste (~5x2 blocks = 120x48 px)
_MIN_REGION_EDGE_BLOCKS = 2  # a region must be 2-D, not a 1-block-tall strip

# Fraction of the image a verified duplicate region must cover to be reported.
# Set from measured separation between genuine certificates (whose residual
# self-similarity sits below this) and edited ones.
_MIN_DUPLICATE_RATIO = 0.0022


def _verify_duplicate_region(
    gray: np.ndarray, offset: np.ndarray, line_mask: np.ndarray
) -> tuple[float, list[int] | None]:
    """Confirm that a contiguous 2-D region really is duplicated at `offset`.

    Works on a grid of blocks rather than on individual pixels, which is what
    makes it robust on documents. A block counts as duplicated only when it
    BOTH carries real content (standard deviation above a floor) AND matches
    its shifted counterpart across almost all of its pixels.

    That conjunction is the whole point. Pixel-level matching alone declares
    the blank paper between text lines "duplicated" — blank matches blank at
    any offset — and morphological closing then fuses those gaps into one
    large phantom region spanning several genuine lines of text. Requiring
    per-block content rules those blocks out before they can ever be joined.

    Returns the largest qualifying region's area as a fraction of the image,
    and its bounding box in original-image coordinates.
    """
    dx, dy = int(round(float(offset[0]))), int(round(float(offset[1])))
    if dx == 0 and dy == 0:
        return 0.0, None

    height, width = gray.shape[:2]
    if abs(dx) >= width or abs(dy) >= height:
        return 0.0, None

    # Overlapping windows of the image and its shifted self.
    x_start, x_end = max(0, dx), min(width, width + dx)
    y_start, y_end = max(0, dy), min(height, height + dy)

    window_h = ((y_end - y_start) // _BLOCK) * _BLOCK
    window_w = ((x_end - x_start) // _BLOCK) * _BLOCK
    if window_h < _BLOCK * 2 or window_w < _BLOCK * 2:
        return 0.0, None

    y_end, x_end = y_start + window_h, x_start + window_w

    original = gray[y_start:y_end, x_start:x_end].astype(np.float32)
    shifted = gray[
        y_start - dy : y_end - dy, x_start - dx : x_end - dx
    ].astype(np.float32)
    lines = line_mask[y_start:y_end, x_start:x_end].astype(np.float32) / 255.0

    rows, cols = window_h // _BLOCK, window_w // _BLOCK

    def blockify(array: np.ndarray) -> np.ndarray:
        return array.reshape(rows, _BLOCK, cols, _BLOCK)

    # Per-block: how much of it matches, how much content it has, how much of
    # it is decorative rule.
    matching_pixels = (np.abs(original - shifted) <= 12.0).astype(np.float32)
    block_match = blockify(matching_pixels).mean(axis=(1, 3))
    block_std = blockify(original).std(axis=(1, 3))
    block_lines = blockify(lines).mean(axis=(1, 3))

    qualifying = (
        (block_match >= _BLOCK_MATCH_FRACTION)
        & (block_std >= _BLOCK_MIN_STD)
        & (block_lines <= _BLOCK_LINE_COVERAGE)
    )

    if not qualifying.any():
        return 0.0, None

    count, _labels, stats, _centroids = cv2.connectedComponentsWithStats(
        qualifying.astype(np.uint8) * 255, connectivity=8
    )
    if count <= 1:
        return 0.0, None

    total_pixels = float(gray.shape[0] * gray.shape[1])
    best_ratio = 0.0
    best_box: list[int] | None = None

    # Index 0 is the background.
    for label in range(1, count):
        block_w = int(stats[label, cv2.CC_STAT_WIDTH])
        block_h = int(stats[label, cv2.CC_STAT_HEIGHT])
        block_area = int(stats[label, cv2.CC_STAT_AREA])

        if block_area < _MIN_REGION_BLOCKS:
            continue
        # Reject 1-block strips: a duplicated *region* has both dimensions.
        if min(block_w, block_h) < _MIN_REGION_EDGE_BLOCKS:
            continue

        ratio = (block_area * _BLOCK * _BLOCK) / total_pixels
        if ratio > best_ratio:
            best_ratio = ratio
            best_box = [
                int(stats[label, cv2.CC_STAT_LEFT]) * _BLOCK + x_start,
                int(stats[label, cv2.CC_STAT_TOP]) * _BLOCK + y_start,
                block_w * _BLOCK,
                block_h * _BLOCK,
            ]

    return best_ratio, best_box


def noise_residual_analysis(image: np.ndarray) -> ForensicSignal:
    """Block-wise noise inconsistency.

    Every capture device imprints a characteristic noise floor. Content spliced
    in from another source carries a different one. The image is split into
    blocks, each block's high-frequency residual energy measured, and the
    spread across blocks examined: a uniform original has consistent noise, a
    composite does not.
    """
    gray = cv2.cvtColor(image, cv2.COLOR_RGB2GRAY) if image.ndim == 3 else image
    gray = gray.astype(np.float32)

    # High-pass residual: original minus its smoothed version.
    residual = gray - cv2.GaussianBlur(gray, (5, 5), 0)

    block = 48
    height, width = residual.shape
    if height < block * 3 or width < block * 3:
        return ForensicSignal(
            name="noise_residual",
            suspicious=False,
            score=0.0,
            explanation="The image is too small for block-wise noise analysis.",
            detail={"size": [int(width), int(height)]},
        )

    energies: list[float] = []
    positions: list[tuple[int, int]] = []

    for y in range(0, height - block + 1, block):
        for x in range(0, width - block + 1, block):
            patch = residual[y : y + block, x : x + block]
            # Flat paper regions carry almost no texture; their noise estimate
            # is meaningless and would dominate the variance.
            if gray[y : y + block, x : x + block].std() < 4.0:
                continue
            energies.append(float(patch.std()))
            positions.append((x, y))

    if len(energies) < 12:
        return ForensicSignal(
            name="noise_residual",
            suspicious=False,
            score=0.0,
            explanation=(
                "Too few textured regions were available for noise analysis."
            ),
            detail={"blocks_measured": len(energies)},
        )

    values = np.array(energies, dtype=np.float32)
    median = float(np.median(values))
    if median < 1e-6:
        return ForensicSignal(
            name="noise_residual",
            suspicious=False,
            score=0.0,
            explanation="The image carries no measurable noise floor.",
            detail={"blocks_measured": len(values)},
        )

    # Median absolute deviation is robust to the handful of genuine outliers a
    # seal or photograph produces.
    mad = float(np.median(np.abs(values - median))) or 1e-6
    deviation = np.abs(values - median) / (mad * 1.4826)

    outlier_mask = deviation > 3.5
    outlier_ratio = float(outlier_mask.sum()) / len(values)

    # A few scattered outliers are normal. A cluster of them is not.
    suspicious = 0.02 < outlier_ratio < 0.35 and int(outlier_mask.sum()) >= 4
    score = min(1.0, outlier_ratio / 0.15) if suspicious else min(0.3, outlier_ratio)

    return ForensicSignal(
        name="noise_residual",
        suspicious=suspicious,
        score=round(float(score), 4),
        explanation=(
            f"{int(outlier_mask.sum())} of {len(values)} image regions have a "
            "noise signature inconsistent with the rest of the document, which "
            "can indicate content from a different source."
            if suspicious
            else "The image's noise signature is consistent across the "
            "document."
        ),
        detail={
            "blocks_measured": len(values),
            "outlier_blocks": int(outlier_mask.sum()),
            "outlier_ratio": round(outlier_ratio, 5),
            "median_noise": round(median, 4),
        },
    )


def jpeg_ghost_analysis(image: Image.Image) -> ForensicSignal:
    """JPEG-ghost analysis.

    Content saved at one JPEG quality and pasted into an image saved at another
    shows a local minimum in reconstruction error at its *original* quality.
    Recompressing across a range of qualities and looking for regions whose
    error minimum sits at a different quality than the rest exposes the paste.
    """
    rgb = image.convert("RGB")
    original = np.asarray(rgb, dtype=np.float32)

    # Downscale for speed: ghosts are a low-frequency effect and survive it.
    height, width = original.shape[:2]
    if max(height, width) > 900:
        scale = 900 / max(height, width)
        small = cv2.resize(
            original, (int(width * scale), int(height * scale)),
            interpolation=cv2.INTER_AREA,
        )
    else:
        small = original

    qualities = list(range(55, 100, 5))
    error_maps: list[np.ndarray] = []

    for quality in qualities:
        buffer = io.BytesIO()
        Image.fromarray(small.astype(np.uint8)).save(
            buffer, format="JPEG", quality=quality
        )
        buffer.seek(0)
        recompressed = np.asarray(
            Image.open(buffer).convert("RGB"), dtype=np.float32
        )
        difference = np.mean((small - recompressed) ** 2, axis=2)
        # Averaging over 16x16 blocks suppresses per-pixel noise.
        error_maps.append(cv2.blur(difference, (16, 16)))

    stack = np.stack(error_maps, axis=0)
    # Which quality minimises the error at each location?
    argmin = np.argmin(stack, axis=0)

    values, counts = np.unique(argmin, return_counts=True)
    dominant_index = int(values[int(np.argmax(counts))])
    dominant_ratio = float(counts.max()) / argmin.size

    # Regions minimising at a clearly different quality are candidate pastes.
    deviant = np.abs(argmin - dominant_index) >= 3
    deviant_ratio = float(deviant.sum()) / argmin.size

    suspicious = deviant_ratio > 0.035 and dominant_ratio > 0.35
    score = min(1.0, deviant_ratio / 0.12) if suspicious else min(0.25, deviant_ratio)

    return ForensicSignal(
        name="jpeg_ghost",
        suspicious=suspicious,
        score=round(float(score), 4),
        explanation=(
            f"{deviant_ratio:.1%} of the image reaches its lowest "
            "recompression error at a different JPEG quality from the rest, "
            "which suggests content was inserted from a differently compressed "
            "source."
            if suspicious
            else "The whole image shares a consistent JPEG compression "
            "history."
        ),
        detail={
            "dominant_quality": qualities[dominant_index],
            "dominant_ratio": round(dominant_ratio, 4),
            "deviant_ratio": round(deviant_ratio, 5),
            "qualities_tested": qualities,
        },
    )


# ------------------------------------------------------------------- MFAN ---


def run_mfan(image: Image.Image) -> tuple[float | None, str | None, str | None]:
    """Run the MFAN model, returning (probability, device, error).

    Returns (None, None, reason) whenever the model cannot run — torch missing,
    weights absent, load failure. Never raises: an unavailable model must
    degrade the analysis, not fail the verification.
    """
    if not settings.MFAN_ENABLED:
        return None, None, "MFAN is disabled by configuration."

    try:
        from app.ml.registry import get_mfan_predictor
    except ImportError as exc:  # pragma: no cover - defensive
        return None, None, f"MFAN registry unavailable: {exc}"

    predictor = get_mfan_predictor()
    if predictor is None or not predictor.available:
        reason = (
            predictor.unavailable_reason
            if predictor is not None
            else "The MFAN predictor could not be constructed."
        )
        return None, None, reason

    try:
        probability = predictor.predict(image)
        return probability, predictor.device, None
    except Exception as exc:
        logger.exception("MFAN inference failed")
        return None, predictor.device, f"MFAN inference failed: {exc}"


# ---------------------------------------------------------------- pipeline ---


def analyse_forensics(image: Image.Image) -> ForensicEvidence:
    """Run every available forensic method against the original image."""
    evidence = ForensicEvidence()

    if not settings.FORENSICS_ENABLED:
        evidence.notes.append("Forensic analysis is disabled by configuration.")
        return evidence

    array = np.asarray(image.convert("RGB"), dtype=np.uint8)

    if settings.CLASSICAL_FORENSICS_ENABLED:
        # Each method is independently guarded: one failing must not cost the
        # findings of the other three.
        for name, runner in (
            ("error_level_analysis", lambda: error_level_analysis(image)),
            ("copy_move", lambda: copy_move_detection(array)),
            ("noise_residual", lambda: noise_residual_analysis(array)),
            ("jpeg_ghost", lambda: jpeg_ghost_analysis(image)),
        ):
            try:
                evidence.signals.append(runner())
            except Exception as exc:
                logger.warning("Forensic method %s failed: %s", name, exc)
                evidence.notes.append(f"The {name} analysis could not be completed.")

    probability, device, error = run_mfan(image)
    if probability is not None:
        evidence.mfan_available = True
        evidence.mfan_probability = probability
        evidence.mfan_device = device
    elif error:
        evidence.notes.append(error)

    evidence.analysed = bool(evidence.signals) or evidence.mfan_available
    evidence.combined_score = _fuse(evidence)
    return evidence


def _fuse(evidence: ForensicEvidence) -> float:
    """Combine classical signals and MFAN into one manipulation score.

    Classical signals are fused with a noisy-OR rather than a mean: these are
    independent detectors of *different* manipulations, so one confident
    detection should not be diluted by three methods that found nothing (a
    splice is invisible to copy-move detection by construction).
    """
    if not evidence.signals and evidence.mfan_probability is None:
        return 0.0

    classical = 0.0
    if evidence.signals:
        product = 1.0
        for signal in evidence.signals:
            # Only signals that actually flagged contribute; an unflagged
            # method is "no information", not "evidence of innocence".
            if signal.suspicious:
                product *= 1.0 - min(0.95, signal.score)
        classical = 1.0 - product

    if evidence.mfan_probability is None:
        return round(min(1.0, classical), 4)

    if not evidence.signals:
        # MFAN alone is capped: a learned score with no traceable corroboration
        # may raise a warning but must not be able to condemn on its own.
        return round(min(0.65, evidence.mfan_probability), 4)

    # Both available: weight classical higher, because its findings are
    # explainable and MFAN's are not.
    fused = 0.6 * classical + 0.4 * evidence.mfan_probability

    # Agreement between independent tiers is genuinely stronger evidence.
    if classical > 0.5 and evidence.mfan_probability > settings.MFAN_DECISION_THRESHOLD:
        fused = min(1.0, fused * 1.18)

    return round(min(1.0, fused), 4)


def build_check(evidence: ForensicEvidence, duration_ms: int) -> CheckResult:
    """Turn forensic evidence into a CheckResult."""
    result = CheckResult(
        name=CheckName.FORENSICS,
        status=CheckStatus.SKIPPED,
        score=0.0,
        duration_ms=duration_ms,
    )

    if not evidence.analysed:
        result.status = CheckStatus.SKIPPED
        result.confidence = 0.0
        for note in evidence.notes:
            result.add("forensics.note", note, Severity.INFO)
        if not evidence.notes:
            result.add(
                "forensics.unavailable",
                "Forensic analysis could not be performed on this document.",
                Severity.INFO,
            )
        return result

    # Score is authenticity: 1.0 clean, 0.0 manipulated.
    result.score = round(1.0 - evidence.combined_score, 4)

    suspicious = evidence.suspicious_signals

    if suspicious:
        # A CRITICAL finding vetoes the verdict outright (see scoring.py), so
        # it is reserved for corroborated evidence. No single classical
        # heuristic earns it alone: each has known false-positive modes on
        # documents, and condemning a real certificate is a worse failure than
        # missing a forged one. Two independent methods agreeing — or one
        # agreeing with MFAN — is a different matter.
        mfan_agrees = (
            evidence.mfan_probability is not None
            and evidence.mfan_probability > settings.MFAN_DECISION_THRESHOLD
        )
        corroborated = len(suspicious) >= 2 or mfan_agrees

        for signal in suspicious:
            if signal.score > 0.65:
                severity = (
                    Severity.CRITICAL
                    if corroborated and signal.score > 0.8
                    else Severity.HIGH
                )
            else:
                severity = Severity.MEDIUM

            result.add(
                f"forensics.{signal.name}",
                signal.explanation,
                severity,
                source=signal.name,
                corroborated=corroborated,
                **signal.detail,
            )
    else:
        for signal in evidence.signals:
            result.add(
                f"forensics.{signal.name}_clean",
                signal.explanation,
                Severity.INFO,
                source=signal.name,
            )

    if evidence.mfan_available and evidence.mfan_probability is not None:
        above = evidence.mfan_probability > settings.MFAN_DECISION_THRESHOLD
        result.add(
            "forensics.mfan",
            f"The MFAN forensic model (base paper: Xu et al., Entropy 2022) "
            f"estimates a {evidence.mfan_probability:.0%} probability that "
            "this image was manipulated."
            + (
                " This supports the findings above."
                if above and suspicious
                else ""
            ),
            Severity.MEDIUM if above else Severity.INFO,
            probability=round(evidence.mfan_probability, 4),
            device=evidence.mfan_device,
            threshold=settings.MFAN_DECISION_THRESHOLD,
        )
    else:
        result.add(
            "forensics.mfan_unavailable",
            "The MFAN model is not loaded; analysis used the classical "
            "forensic methods only (Error Level Analysis, copy-move, noise "
            "residual and JPEG ghost).",
            Severity.INFO,
        )

    # Status from the combined score.
    if evidence.combined_score >= 0.7:
        result.status = CheckStatus.FAIL
    elif evidence.combined_score >= 0.4:
        result.status = CheckStatus.WARN
    else:
        result.status = CheckStatus.PASS

    # Confidence grows with the number of methods that produced a measurement.
    method_count = len(evidence.signals) + (1 if evidence.mfan_available else 0)
    result.confidence = round(min(0.95, 0.4 + 0.12 * method_count), 4)

    for note in evidence.notes:
        result.add("forensics.note", note, Severity.INFO)

    return result


def analyse_with_timing(
    image: Image.Image,
) -> tuple[ForensicEvidence, CheckResult]:
    """Run the analysis and package it as a timed CheckResult."""
    started = time.perf_counter()
    evidence = analyse_forensics(image)
    duration_ms = int((time.perf_counter() - started) * 1000)
    return evidence, build_check(evidence, duration_ms)
