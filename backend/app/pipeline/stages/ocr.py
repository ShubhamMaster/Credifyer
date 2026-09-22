"""Stage 2 — OCR: recover text and per-word confidence from the certificate.

Objective 1 of the synopsis. Three engines are supported behind one interface,
probed in order of availability:

    rapidocr   pip-only ONNX (PP-OCRv4). The default: no system binary needed.
    tesseract  Best accuracy on clean printed text, but needs a system install.
    easyocr    PyTorch-based; heavy, but useful if torch is already present.

If no engine loads, the stage reports `unavailable` rather than returning empty
text — a silent empty extraction would cascade into "organisation not found"
and produce a confident, wrong verdict.

Confidence is propagated rather than discarded: a low-confidence extraction
sets `needs_manual_review` instead of being silently trusted (synopsis §G,
efficiency issue 2).
"""

from __future__ import annotations

import functools
import logging
import re
from dataclasses import dataclass, field
from typing import Any, Protocol

import cv2
import numpy as np
from PIL import Image

from app.core.config import settings

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class TextBlock:
    """One recognised text region."""

    text: str
    confidence: float
    box: tuple[int, int, int, int]  # x, y, w, h

    @property
    def area(self) -> int:
        return self.box[2] * self.box[3]


@dataclass(slots=True)
class OCRResult:
    text: str = ""
    blocks: list[TextBlock] = field(default_factory=list)
    mean_confidence: float = 0.0
    engine: str = "none"
    available: bool = False
    error: str | None = None
    duration_ms: int = 0
    preprocessing: list[str] = field(default_factory=list)

    @property
    def word_count(self) -> int:
        return len(self.text.split())


class OCREngine(Protocol):
    """Minimal contract every engine adapter satisfies."""

    name: str

    def is_available(self) -> bool: ...

    def recognise(self, image: np.ndarray) -> list[TextBlock]: ...


# ----------------------------------------------------------- preprocessing ---


def preprocess(image: np.ndarray) -> tuple[np.ndarray, list[str]]:
    """Improve recognisability of a photographed or low-contrast scan.

    Kept conservative and reversible in spirit: the goal is legibility, not a
    "better looking" image. This copy is never shown to the forensic stage,
    which must see untouched pixels.
    """
    applied: list[str] = []
    gray = cv2.cvtColor(image, cv2.COLOR_RGB2GRAY) if image.ndim == 3 else image.copy()

    # Deskew: certificates photographed by hand are rarely square to the frame,
    # and even 2-3 degrees measurably degrades line segmentation.
    angle = _estimate_skew(gray)
    if abs(angle) > 0.4:
        gray = _rotate(gray, angle)
        applied.append(f"deskew({angle:+.1f}deg)")

    # Contrast: CLAHE is local, so it lifts faint text without blowing out a
    # bright seal or logo the way global equalisation would.
    if gray.std() < 55:
        clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
        gray = clahe.apply(gray)
        applied.append("clahe")

    # Denoise only when the image is actually noisy — the filter softens edges,
    # which costs accuracy on an already-clean scan.
    if _noise_estimate(gray) > 6.0:
        gray = cv2.fastNlMeansDenoising(gray, None, h=7, templateWindowSize=7,
                                        searchWindowSize=21)
        applied.append("denoise")

    # Upscale small scans: recognisers need roughly 20px of glyph height.
    height, width = gray.shape[:2]
    if max(height, width) < 1000:
        scale = 1000 / max(height, width)
        gray = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
        applied.append(f"upscale({scale:.2f}x)")

    return cv2.cvtColor(gray, cv2.COLOR_GRAY2RGB), applied


def _estimate_skew(gray: np.ndarray) -> float:
    """Estimate page skew in degrees via the dominant Hough line angle."""
    try:
        edges = cv2.Canny(gray, 60, 180, apertureSize=3)
        lines = cv2.HoughLinesP(
            edges, 1, np.pi / 360, threshold=110,
            minLineLength=max(60, gray.shape[1] // 5), maxLineGap=12,
        )
        if lines is None or len(lines) == 0:
            return 0.0

        # OpenCV 4 returns (N, 1, 4) and OpenCV 5 returns (N, 4). Reshaping
        # handles both without branching on the library version.
        segments = np.asarray(lines).reshape(-1, 4)

        angles: list[float] = []
        for x1, y1, x2, y2 in segments:
            degrees = np.degrees(np.arctan2(y2 - y1, x2 - x1))
            # Only near-horizontal lines describe text baselines; vertical
            # borders would otherwise dominate the median.
            if abs(degrees) < 20:
                angles.append(float(degrees))

        return float(np.median(angles)) if angles else 0.0
    except cv2.error:  # pragma: no cover - defensive
        return 0.0


def _rotate(image: np.ndarray, angle: float) -> np.ndarray:
    height, width = image.shape[:2]
    matrix = cv2.getRotationMatrix2D((width / 2, height / 2), angle, 1.0)
    return cv2.warpAffine(
        image, matrix, (width, height),
        flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE,
    )


def _noise_estimate(gray: np.ndarray) -> float:
    """Rough noise sigma from the Laplacian residual."""
    return float(cv2.Laplacian(gray, cv2.CV_64F).std())


# --------------------------------------------------------------- adapters ---


class RapidOCREngine:
    """PP-OCRv4 via onnxruntime. Default engine: pip-installable, no binary."""

    name = "rapidocr"

    def __init__(self) -> None:
        self._engine: Any | None = None

    def is_available(self) -> bool:
        return self._load() is not None

    @functools.lru_cache(maxsize=1)  # noqa: B019 - one engine per process by design
    def _load(self) -> Any | None:
        try:
            from rapidocr_onnxruntime import RapidOCR

            return RapidOCR()
        except Exception as exc:
            logger.info("RapidOCR unavailable: %s", exc)
            return None

    def recognise(self, image: np.ndarray) -> list[TextBlock]:
        engine = self._load()
        if engine is None:
            return []

        result, _elapsed = engine(image)
        if not result:
            return []

        blocks: list[TextBlock] = []
        for entry in result:
            # Each entry is [box_points, text, score].
            points, text, score = entry[0], entry[1], entry[2]
            if not text or not str(text).strip():
                continue

            xs = [int(p[0]) for p in points]
            ys = [int(p[1]) for p in points]
            blocks.append(
                TextBlock(
                    text=str(text).strip(),
                    confidence=float(score),
                    box=(min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)),
                )
            )
        return blocks


class TesseractEngine:
    """Tesseract via pytesseract. Optional upgrade; needs a system install."""

    name = "tesseract"

    def is_available(self) -> bool:
        try:
            import pytesseract

            if settings.TESSERACT_CMD:
                pytesseract.pytesseract.tesseract_cmd = settings.TESSERACT_CMD
            pytesseract.get_tesseract_version()
            return True
        except Exception as exc:
            logger.info("Tesseract unavailable: %s", exc)
            return False

    def recognise(self, image: np.ndarray) -> list[TextBlock]:
        import pytesseract
        from pytesseract import Output

        if settings.TESSERACT_CMD:
            pytesseract.pytesseract.tesseract_cmd = settings.TESSERACT_CMD

        # PSM 3 = automatic page segmentation, correct for a mixed-layout
        # certificate (headings, body, seal, signature block).
        data = pytesseract.image_to_data(
            Image.fromarray(image), output_type=Output.DICT, config="--oem 3 --psm 3"
        )

        blocks: list[TextBlock] = []
        for index, text in enumerate(data["text"]):
            text = (text or "").strip()
            if not text:
                continue
            raw_conf = float(data["conf"][index])
            if raw_conf < 0:  # -1 marks layout-only rows
                continue
            blocks.append(
                TextBlock(
                    text=text,
                    confidence=raw_conf / 100.0,
                    box=(
                        int(data["left"][index]),
                        int(data["top"][index]),
                        int(data["width"][index]),
                        int(data["height"][index]),
                    ),
                )
            )
        return blocks


class EasyOCREngine:
    """EasyOCR (PyTorch). Heavy, but free if torch is already installed."""

    name = "easyocr"

    def __init__(self) -> None:
        self._reader: Any | None = None

    def is_available(self) -> bool:
        return self._load() is not None

    @functools.lru_cache(maxsize=1)  # noqa: B019 - one reader per process by design
    def _load(self) -> Any | None:
        try:
            import easyocr

            return easyocr.Reader(settings.OCR_LANGUAGES, gpu=False, verbose=False)
        except Exception as exc:
            logger.info("EasyOCR unavailable: %s", exc)
            return None

    def recognise(self, image: np.ndarray) -> list[TextBlock]:
        reader = self._load()
        if reader is None:
            return []

        blocks: list[TextBlock] = []
        for points, text, score in reader.readtext(image):
            if not text or not text.strip():
                continue
            xs = [int(p[0]) for p in points]
            ys = [int(p[1]) for p in points]
            blocks.append(
                TextBlock(
                    text=text.strip(),
                    confidence=float(score),
                    box=(min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)),
                )
            )
        return blocks


_ENGINE_CLASSES: dict[str, type] = {
    "rapidocr": RapidOCREngine,
    "tesseract": TesseractEngine,
    "easyocr": EasyOCREngine,
}

# Probe order for OCR_ENGINE="auto": cheapest-to-install first.
_AUTO_ORDER = ("rapidocr", "tesseract", "easyocr")

_engine_cache: dict[str, OCREngine] = {}


def _resolve_engine() -> OCREngine | None:
    """Return the first available engine, honouring the configured preference.

    An explicitly configured engine is never silently swapped for another —
    that would make results irreproducible across machines. Only "auto" probes.
    """
    configured = settings.OCR_ENGINE

    candidates = (
        _AUTO_ORDER if configured == "auto" else (configured,)
    )

    for name in candidates:
        engine = _engine_cache.get(name)
        if engine is None:
            engine_class = _ENGINE_CLASSES.get(name)
            if engine_class is None:
                continue
            engine = engine_class()
            _engine_cache[name] = engine

        if engine.is_available():
            return engine

    return None


def _assemble_text(blocks: list[TextBlock]) -> str:
    """Reconstruct reading order from block geometry.

    Engines return regions in detection order, which is not reading order.
    Grouping by vertical band and sorting each band left-to-right recovers the
    layout well enough that "Name: X" stays on one line — which the field
    extractor depends on.
    """
    if not blocks:
        return ""

    ordered = sorted(blocks, key=lambda b: (b.box[1], b.box[0]))
    median_height = float(np.median([b.box[3] for b in ordered])) or 12.0
    tolerance = median_height * 0.6

    lines: list[list[TextBlock]] = []
    for block in ordered:
        placed = False
        for line in lines:
            if abs(block.box[1] - line[0].box[1]) <= tolerance:
                line.append(block)
                placed = True
                break
        if not placed:
            lines.append([block])

    return "\n".join(
        " ".join(b.text for b in sorted(line, key=lambda b: b.box[0]))
        for line in lines
    ).strip()


def run_ocr(
    image: np.ndarray, embedded_text: str = "", *, enable_preprocessing: bool = True
) -> OCRResult:
    """Extract text from a certificate image.

    When `embedded_text` is supplied (a digital PDF's real text layer) it is
    used directly: it is exact, instant, and strictly better than recognising
    a rasterised render of the same text.
    """
    import time

    started = time.perf_counter()

    if embedded_text and len(embedded_text.strip()) > 40:
        return OCRResult(
            text=embedded_text.strip(),
            blocks=[],
            mean_confidence=1.0,  # not a guess: the characters are stored
            engine="pdf-text-layer",
            available=True,
            duration_ms=int((time.perf_counter() - started) * 1000),
            preprocessing=["none (embedded text layer)"],
        )

    engine = _resolve_engine()
    if engine is None:
        return OCRResult(
            engine="none",
            available=False,
            error=(
                "No OCR engine is available. Install one with: "
                "pip install rapidocr-onnxruntime"
            ),
            duration_ms=int((time.perf_counter() - started) * 1000),
        )

    applied: list[str] = []
    prepared = image
    if enable_preprocessing:
        prepared, applied = preprocess(image)

    try:
        blocks = engine.recognise(prepared)
    except Exception as exc:
        logger.exception("OCR engine %s failed", engine.name)
        return OCRResult(
            engine=engine.name,
            available=True,
            error=f"{engine.name} failed: {exc}",
            duration_ms=int((time.perf_counter() - started) * 1000),
            preprocessing=applied,
        )

    kept = [b for b in blocks if b.confidence >= settings.OCR_MIN_CONFIDENCE]
    # If filtering removed everything, keep the raw blocks: a uniformly
    # low-confidence result is still better than nothing, and the caller is
    # told about the low confidence.
    if not kept and blocks:
        kept = blocks

    text = _assemble_text(kept)

    if kept:
        # Weight by block area: a confidently-read page number should not
        # outweigh a hesitantly-read organisation name in the headline figure.
        weights = np.array([max(1, b.area) for b in kept], dtype=np.float64)
        scores = np.array([b.confidence for b in kept], dtype=np.float64)
        mean_confidence = float(np.average(scores, weights=weights))
    else:
        mean_confidence = 0.0

    return OCRResult(
        text=text,
        blocks=kept,
        mean_confidence=mean_confidence,
        engine=engine.name,
        available=True,
        duration_ms=int((time.perf_counter() - started) * 1000),
        preprocessing=applied,
    )


def normalise_whitespace(text: str) -> str:
    """Collapse runs of spaces/blank lines while preserving line structure."""
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line)


# ------------------------------------------------- word-boundary repair ---

# Recognisers routinely drop inter-word spaces in tight serif typesetting,
# which certificates use heavily. Observed on real output:
#   "SANDIPUNIVERSITY", "hassuccessfully", "aSoftwareDevelopmentIntern",
#   "from02June2025to29August2025", "Duration:3months"
# Left unrepaired this silently destroys field extraction downstream — the
# organisation, role and dates all become unmatchable.

# Vocabulary of the language certificates are actually written in. Small and
# domain-specific on purpose: a general dictionary would over-segment names.
_SEGMENT_VOCAB: frozenset[str] = frozenset(
    """
    a an the of in on at to for and or by with from is are was were be been
    this that these those it its has have had do does did will would shall
    not no as if then than so such all any each both
    certificate certification certified certify certifies certifying
    university college institute institution academy school polytechnic
    department faculty campus centre center board council society foundation
    trust organisation organization company corporation limited private
    technologies technology solutions systems services software labs
    laboratories consultancy consulting industries enterprises group
    internship intern trainee training programme program course courses
    workshop bootcamp seminar project projects degree diploma bachelor
    master doctor doctorate philosophy science sciences engineering
    technology computer computing information application applications
    business administration management commerce arts
    successfully completed completion complete completing
    participation participated participant attendance attended achievement
    merit excellence distinction award awarded presented conferred granted
    issued issue date dates duration period from until till through
    student candidate employee name recipient holder
    developer development developing engineer engineering analyst analysis
    scientist designer design manager consultant specialist architect
    administrator executive associate assistant senior junior lead principal
    research researcher scholar teaching
    web full stack frontend backend mobile android ios cloud data machine
    learning artificial intelligence cyber security network quality
    assurance testing marketing digital sales finance human resources
    during which their conduct performance found satisfactory
    authorised authorized signatory signature seal registrar director
    principal dean head office official
    january february march april may june july august september october
    november december
    monday tuesday wednesday thursday friday saturday sunday
    year years month months week weeks day days hour hours
    number no serial reference registration enrolment enrollment
    sample generated testing verified verification valid
    """.split()
)

# Tokens matching these are identifiers, not prose. Never segmented.
_IDENTIFIER_LIKE = re.compile(
    r"^(?:[A-Z0-9]{1,8}[-/][A-Z0-9/-]+|\d+[./-]\d+[./-]\d+|[A-Z]{2,6}\d+)$"
)


def _segment_token(token: str) -> list[str] | None:
    """Split a space-stripped token into words, or None if it cannot be.

    Dynamic programming over the vocabulary, minimising the number of unknown
    segments and then preferring longer words. Returns None unless the whole
    token decomposes with at most one unknown segment — an all-or-nothing rule
    that stops proper nouns and acronyms ("NPTEL", "Aarav") from being
    shredded into fragments.
    """
    length = len(token)
    if length < 6 or length > 40:
        return None

    lowered = token.lower()

    # best[i] = (unknown_count, segment_count, -length_score, segments) for
    # token[:i]. Lower tuples win, compared left to right.
    #
    # `segment_count` ranks above the length score deliberately. Without it,
    # "INFOSYSLIMITED" segments as "in" + "fosys" + "limited" — the short known
    # word "in" is cheap and the squared-length reward on "limited" pays for
    # the bad split — producing the organisation name "In fosys Limited".
    # Preferring fewer segments picks "infosys" + "limited" instead.
    best: list[tuple[int, int, float, list[str]] | None] = [None] * (length + 1)
    best[0] = (0, 0, 0.0, [])

    for end in range(1, length + 1):
        for start in range(max(0, end - 20), end):
            prefix = best[start]
            if prefix is None:
                continue

            piece = lowered[start:end]
            if len(piece) < 2:
                continue

            known = piece in _SEGMENT_VOCAB
            if known:
                # Prefer longer known words: squaring rewards "university"
                # over "uni" + "verse" + "city".
                candidate = (
                    prefix[0],
                    prefix[1] + 1,
                    prefix[2] - len(piece) ** 2,
                    [*prefix[3], token[start:end]],
                )
            else:
                # An unknown run must be substantial to be plausible as a
                # proper noun; 2-3 letter junk is almost always a bad split.
                if len(piece) < 4:
                    continue
                # Reject the whole token as a single unknown segment. It is
                # always available and, being one segment, always wins the
                # segment-count tie-break — which would suppress every real
                # split ("INFOSYSLIMITED" would never become two words).
                # Rejecting it here still lets the function return None when no
                # genuine multi-word split exists, which is the same outcome.
                if start == 0 and end == length:
                    continue
                candidate = (
                    prefix[0] + 1,
                    prefix[1] + 1,
                    prefix[2] - len(piece),
                    [*prefix[3], token[start:end]],
                )

            if best[end] is None or candidate[:3] < best[end][:3]:  # type: ignore[index]
                best[end] = candidate

    result = best[length]
    if result is None:
        return None

    unknown_count, _segment_count, _score, segments = result
    if len(segments) < 2 or unknown_count > 1:
        return None

    # Require most of the token to be recognised vocabulary.
    #
    # Without this, any word beginning with a short function word decomposes:
    # "Infosys" -> "in" + "fosys" (2 of 7 characters recognised), which then
    # propagates into the extracted organisation name as "In fosys Limited".
    # Demanding that known words cover at least half the characters keeps real
    # merges ("INFOSYSLIMITED" -> 7/14) while rejecting these.
    known_characters = sum(
        len(piece) for piece in segments if piece.lower() in _SEGMENT_VOCAB
    )
    if known_characters / length < 0.5:
        return None

    return segments


def repair_word_boundaries(text: str) -> str:
    """Reinsert spaces that the recogniser dropped between words.

    Three passes, cheapest and safest first:

    1. Letter/digit transitions  — "from02June2025" -> "from 02 June 2025"
    2. Case transitions          — "aSoftwareDevelopment" -> "a Software Development"
    3. Vocabulary segmentation   — "hassuccessfully" -> "has successfully"

    Pass 3 only fires on tokens the first two could not resolve, and only when
    the whole token decomposes cleanly (see `_segment_token`), so it cannot
    mangle names or acronyms.
    """
    repaired_lines: list[str] = []

    for line in text.splitlines():
        tokens = line.split()
        output: list[str] = []

        for token in tokens:
            if len(token) < 6 or _IDENTIFIER_LIKE.match(token):
                output.append(token)
                continue

            # Preserve leading/trailing punctuation ("Duration:3months").
            prefix_match = re.match(r"^([^\w]*)(.*?)([^\w]*)$", token, re.DOTALL)
            leading, core, trailing = (
                prefix_match.groups() if prefix_match else ("", token, "")
            )
            if not core:
                output.append(token)
                continue

            # Pass 1 — letter <-> digit boundaries, and after a label colon.
            work = re.sub(r"(?<=[A-Za-z])(?=\d)", " ", core)
            work = re.sub(r"(?<=\d)(?=[A-Za-z])", " ", work)
            work = re.sub(r"(?<=[:;,])(?=[A-Za-z0-9])", " ", work)

            # Pass 2 — lower -> Upper, and ACRONYMWord boundaries.
            work = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", work)
            work = re.sub(r"(?<=[A-Z]{2})(?=[A-Z][a-z])", " ", work)

            # Pass 3 — vocabulary segmentation on whatever is still fused.
            pieces: list[str] = []
            for piece in work.split():
                if len(piece) >= 6 and piece.isalpha():
                    segmented = _segment_token(piece)
                    pieces.extend(segmented if segmented else [piece])
                else:
                    pieces.append(piece)

            output.append(leading + " ".join(pieces) + trailing)

        repaired_lines.append(" ".join(output))

    return "\n".join(repaired_lines)
