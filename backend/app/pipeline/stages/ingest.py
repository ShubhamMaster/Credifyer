"""Stage 1 — ingest: validate the upload and normalise it for every later stage.

Produces two things that the rest of the pipeline depends on:

* `DocumentInfo` — filename, MIME, size and the SHA-256 digest that serves as
  both the integrity fingerprint and the re-upload cache key.
* A `WorkingDocument` — the raw bytes (forensics must see the ORIGINAL
  compression artefacts) plus a downscaled RGB array for OCR and preview.

Those two images are kept separate on purpose: resizing an image destroys the
JPEG ghosts and noise residuals the forensic stage looks for, so forensics
never sees the resized copy.
"""

from __future__ import annotations

import io
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError

from app.core.config import settings
from app.core.security import sha256_hex
from app.pipeline.evidence import DocumentInfo

logger = logging.getLogger(__name__)

# Pillow refuses very large images as a decompression-bomb guard. Certificate
# scans at 600 DPI legitimately exceed the default, so raise it to a still-safe
# ceiling rather than disabling the protection entirely.
Image.MAX_IMAGE_PIXELS = 120_000_000

_MAGIC_SIGNATURES: tuple[tuple[bytes, str], ...] = (
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"%PDF-", "application/pdf"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
    (b"BM", "image/bmp"),
    (b"II*\x00", "image/tiff"),
    (b"MM\x00*", "image/tiff"),
)


class IngestError(ValueError):
    """Raised when an upload cannot be accepted or decoded."""


@dataclass(slots=True)
class WorkingDocument:
    """Normalised representations of one uploaded certificate."""

    info: DocumentInfo

    raw_bytes: bytes
    """Original file bytes, untouched. Forensics and hashing use only these."""

    original_image: Image.Image
    """Full-resolution RGB render. For PDFs, page 1 rasterised at
    PDF_RENDER_DPI. Forensic analysis runs on this."""

    working_image: Image.Image
    """Downscaled copy (long edge capped) used for OCR and previews."""

    embedded_text: str = ""
    """Text layer lifted straight out of a digital PDF. When present this is
    exact, so the OCR stage uses it instead of running recognition."""

    pdf_document: Any | None = None
    """Open PyMuPDF document, when the upload was a PDF. The integrity stage
    reads signature fields from it."""

    page_images: list[Image.Image] = field(default_factory=list)
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def working_array(self) -> np.ndarray:
        """Working image as an RGB uint8 array."""
        return np.asarray(self.working_image, dtype=np.uint8)

    @property
    def original_array(self) -> np.ndarray:
        return np.asarray(self.original_image, dtype=np.uint8)

    def close(self) -> None:
        """Release image and PDF handles."""
        for image in (self.original_image, self.working_image, *self.page_images):
            try:
                image.close()
            except Exception:  # pragma: no cover - best-effort cleanup
                pass
        if self.pdf_document is not None:
            try:
                self.pdf_document.close()
            except Exception:  # pragma: no cover
                pass


def sniff_mime_type(data: bytes, declared: str | None = None) -> str:
    """Determine the real MIME type from magic bytes.

    The browser-declared Content-Type is attacker-controlled and routinely
    wrong; the file's own signature is not. Where they disagree, the signature
    wins.
    """
    header = data[:16]
    for signature, mime in _MAGIC_SIGNATURES:
        if header.startswith(signature):
            return mime

    # WebP: "RIFF" .... "WEBP"
    if header.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "image/webp"

    return declared or "application/octet-stream"


def validate_upload(data: bytes, filename: str, declared_mime: str | None) -> str:
    """Validate size and type, returning the detected MIME type."""
    if not data:
        raise IngestError("The uploaded file is empty.")

    if len(data) > settings.max_upload_bytes:
        actual_mb = len(data) / (1024 * 1024)
        raise IngestError(
            f"File is {actual_mb:.1f} MB, which exceeds the "
            f"{settings.MAX_UPLOAD_SIZE_MB} MB limit."
        )

    mime = sniff_mime_type(data, declared_mime)
    if mime not in settings.ALLOWED_MIME_TYPES:
        allowed = ", ".join(sorted(settings.ALLOWED_MIME_TYPES))
        raise IngestError(
            f"Unsupported file type '{mime}'. Accepted types: {allowed}."
        )

    if not filename or filename.strip() in (".", ".."):
        raise IngestError("A valid filename is required.")

    return mime


def _downscale(image: Image.Image, max_edge: int) -> Image.Image:
    """Cap the long edge, preserving aspect ratio. No upscaling."""
    width, height = image.size
    longest = max(width, height)
    if longest <= max_edge:
        return image.copy()

    scale = max_edge / longest
    new_size = (max(1, round(width * scale)), max(1, round(height * scale)))
    # LANCZOS keeps small printed text legible for OCR after downscaling.
    return image.resize(new_size, Image.Resampling.LANCZOS)


def _load_pdf(data: bytes) -> tuple[Image.Image, str, dict[str, Any], Any, list[Image.Image]]:
    """Rasterise a PDF and lift its embedded text layer, if any."""
    try:
        import fitz  # PyMuPDF
    except ImportError as exc:  # pragma: no cover - dependency guard
        raise IngestError(
            "PDF support requires PyMuPDF. Install it with: pip install PyMuPDF"
        ) from exc

    try:
        document = fitz.open(stream=data, filetype="pdf")
    except Exception as exc:
        raise IngestError(f"The PDF could not be opened: {exc}") from exc

    if document.page_count == 0:
        document.close()
        raise IngestError("The PDF contains no pages.")

    if document.needs_pass:
        document.close()
        raise IngestError(
            "The PDF is password-protected. Remove the password and re-upload."
        )

    zoom = settings.PDF_RENDER_DPI / 72.0
    matrix = fitz.Matrix(zoom, zoom)

    page_images: list[Image.Image] = []
    text_parts: list[str] = []
    # Certificates are single-page documents; cap the render to keep an
    # accidentally-uploaded 200-page PDF from stalling the pipeline.
    for index in range(min(document.page_count, 5)):
        page = document.load_page(index)
        pixmap = page.get_pixmap(matrix=matrix, alpha=False)
        page_images.append(
            Image.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples)
        )
        text_parts.append(page.get_text("text") or "")

    metadata: dict[str, Any] = {
        "pdf_metadata": {
            key: value
            for key, value in (document.metadata or {}).items()
            if value
        },
        "page_count": document.page_count,
        "is_encrypted": bool(document.is_encrypted),
    }

    embedded_text = "\n".join(part for part in text_parts if part.strip()).strip()
    return page_images[0], embedded_text, metadata, document, page_images


def _load_image(data: bytes) -> tuple[Image.Image, dict[str, Any]]:
    """Decode a raster image, honouring EXIF orientation."""
    try:
        image = Image.open(io.BytesIO(data))
        image.load()
    except (UnidentifiedImageError, OSError) as exc:
        raise IngestError(
            "The image could not be decoded. It may be corrupted or truncated."
        ) from exc

    metadata: dict[str, Any] = {"original_mode": image.mode, "format": image.format}

    # A phone photo of a certificate is usually stored rotated with an EXIF
    # flag. OCR on an unrotated image returns nothing useful.
    try:
        exif = image.getexif()
        if exif:
            metadata["exif"] = {
                str(tag): str(value)
                for tag, value in exif.items()
                if isinstance(value, (str, int, float))
            }
            # EXIF software tags are a weak but recorded editing signal; the
            # integrity stage reads them.
            image = ImageOps.exif_transpose(image)
    except Exception:  # pragma: no cover - malformed EXIF is common, not fatal
        logger.debug("EXIF could not be read; continuing without it")

    if image.mode != "RGB":
        image = image.convert("RGB")

    return image, metadata


def ingest(
    data: bytes, filename: str, declared_mime: str | None = None
) -> WorkingDocument:
    """Validate, decode and normalise an uploaded certificate."""
    mime = validate_upload(data, filename, declared_mime)
    digest = sha256_hex(data)

    pdf_document: Any | None = None
    page_images: list[Image.Image] = []
    embedded_text = ""
    is_pdf = mime == "application/pdf"

    if is_pdf:
        original, embedded_text, metadata, pdf_document, page_images = _load_pdf(data)
    else:
        original, metadata = _load_image(data)
        page_images = [original]

    working = _downscale(original, settings.MAX_WORKING_EDGE_PX)

    info = DocumentInfo(
        filename=Path(filename).name,
        mime_type=mime,
        size_bytes=len(data),
        sha256=digest,
        page_count=int(metadata.get("page_count", 1)),
        width=original.width,
        height=original.height,
        is_pdf=is_pdf,
        # A handful of stray characters is not a usable text layer — scanned
        # PDFs often carry a few glyphs of junk.
        has_embedded_text=len(embedded_text.strip()) > 40,
        metadata=metadata,
    )

    return WorkingDocument(
        info=info,
        raw_bytes=data,
        original_image=original,
        working_image=working,
        embedded_text=embedded_text,
        pdf_document=pdf_document,
        page_images=page_images,
    )


def persist_upload(data: bytes, verification_id: str, filename: str) -> Path:
    """Write the upload to disk under a non-guessable, sanitised name.

    The original filename is never used as a path component: it is
    user-controlled and a traversal risk. The extension is validated against an
    allowlist and everything else is discarded.
    """
    suffix = Path(filename).suffix.lower()
    if suffix not in {".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff", ".bmp", ".pdf"}:
        suffix = ".bin"

    destination = settings.UPLOAD_DIR / f"{verification_id}{suffix}"
    destination.write_bytes(data)
    return destination
