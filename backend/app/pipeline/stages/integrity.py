"""Stage 7 — cryptographic and structural integrity signals.

Objective 4 (second half): verify whatever integrity signals the certificate
actually carries — SHA-256 fingerprint, embedded digital signature, or QR code.

Three signals, in descending strength:

    1. Digital signature  — PKCS#7/CMS inside a PDF. Cryptographic proof that
                            the bytes have not changed since signing.
    2. QR code            — a verification URL or embedded hash. Machine
                            readable, but only as trustworthy as its target.
    3. SHA-256            — always computed. Proves nothing on its own (any
                            file has a hash); it is the fingerprint that lets a
                            verifier compare against an issuer's published
                            value, and it anchors the audit trail.

A certificate with no integrity signal is not suspicious — most printed
certificates have none. That case is INSUFFICIENT, and it is precisely why
`VERIFIED` (which requires a real cryptographic signal) is separated from
`LIKELY_AUTHENTIC` in the verdict scale.
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import cv2
import numpy as np

from app.pipeline.evidence import (
    CheckName,
    CheckResult,
    CheckStatus,
    Severity,
)

if TYPE_CHECKING:
    from app.pipeline.stages.ingest import WorkingDocument

logger = logging.getLogger(__name__)

_HASH_IN_TEXT = re.compile(r"\b([a-fA-F0-9]{64})\b")
_URL_PATTERN = re.compile(r"https?://[^\s<>\"']{4,}", re.IGNORECASE)

# Editors that stamp their name into image/PDF metadata. Their presence is a
# weak signal — a scanner's driver also writes metadata — so it is reported as
# an observation, never as proof of tampering.
_EDITOR_SIGNATURES = (
    "photoshop", "gimp", "paint.net", "pixlr", "canva", "illustrator",
    "coreldraw", "inkscape", "affinity", "figma", "snapseed", "picsart",
)


@dataclass(slots=True)
class IntegrityEvidence:
    """Integrity signals found on the document."""

    sha256: str = ""

    has_signature: bool = False
    signature_valid: bool | None = None
    signature_count: int = 0
    signers: list[dict[str, Any]] = field(default_factory=list)
    signature_error: str | None = None

    has_qr: bool = False
    qr_payloads: list[str] = field(default_factory=list)
    qr_urls: list[str] = field(default_factory=list)
    qr_contains_hash: bool = False
    qr_hash_matches: bool | None = None

    embedded_hash: str | None = None
    embedded_hash_matches: bool | None = None

    editor_metadata: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    @property
    def has_any_signal(self) -> bool:
        """Whether a *verifiable* signal exists. The hash alone is not one."""
        return self.has_signature or self.has_qr or self.embedded_hash is not None

    def to_dict(self) -> dict[str, Any]:
        return {
            "sha256": self.sha256,
            "has_signature": self.has_signature,
            "signature_valid": self.signature_valid,
            "signature_count": self.signature_count,
            "signers": self.signers,
            "signature_error": self.signature_error,
            "has_qr": self.has_qr,
            "qr_payloads": self.qr_payloads,
            "qr_urls": self.qr_urls,
            "qr_contains_hash": self.qr_contains_hash,
            "qr_hash_matches": self.qr_hash_matches,
            "embedded_hash": self.embedded_hash,
            "embedded_hash_matches": self.embedded_hash_matches,
            "editor_metadata": self.editor_metadata,
            "metadata": self.metadata,
            "notes": self.notes,
        }


def detect_qr_codes(image: np.ndarray) -> list[str]:
    """Decode QR codes using OpenCV's detector.

    OpenCV is used rather than pyzbar deliberately: pyzbar needs the zbar
    shared library installed system-wide, which would break the project's
    pip-only install promise on Windows.
    """
    payloads: list[str] = []

    try:
        gray = cv2.cvtColor(image, cv2.COLOR_RGB2GRAY) if image.ndim == 3 else image
        detector = cv2.QRCodeDetector()

        # Multi-detection first: certificates sometimes carry a verification QR
        # and a separate issuer QR.
        ok, decoded, _points, _straight = detector.detectAndDecodeMulti(gray)
        if ok and decoded:
            payloads.extend(text for text in decoded if text)

        if not payloads:
            text, _points, _straight = detector.detectAndDecode(gray)
            if text:
                payloads.append(text)

        # Low-contrast prints often fail until binarised.
        if not payloads:
            _threshold, binary = cv2.threshold(
                gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU
            )
            text, _points, _straight = detector.detectAndDecode(binary)
            if text:
                payloads.append(text)

    except cv2.error as exc:  # pragma: no cover - defensive
        logger.debug("QR detection failed: %s", exc)

    # Preserve order while de-duplicating.
    return list(dict.fromkeys(payload.strip() for payload in payloads if payload.strip()))


def verify_pdf_signatures(pdf_document: Any, raw_bytes: bytes) -> dict[str, Any]:
    """Inspect a PDF for digital signature fields and validate what is found.

    Reports what can be established without a trust store: that a signature
    exists, who it claims to be from, and whether its ByteRange covers the
    whole file. Full chain validation against a trusted CA list is deliberately
    out of scope — claiming it without a curated trust store would be a
    stronger assertion than the evidence supports.
    """
    outcome: dict[str, Any] = {
        "has_signature": False,
        "count": 0,
        "signers": [],
        "valid": None,
        "error": None,
        "covers_whole_file": None,
    }

    try:
        from pypdf import PdfReader
    except ImportError:  # pragma: no cover - dependency guard
        outcome["error"] = "pypdf is not installed; PDF signatures were not checked."
        return outcome

    try:
        import io

        reader = PdfReader(io.BytesIO(raw_bytes))
        fields = reader.get_fields() or {}

        signature_fields = [
            (name, field_data)
            for name, field_data in fields.items()
            if field_data.get("/FT") == "/Sig"
        ]

        populated = [
            (name, field_data)
            for name, field_data in signature_fields
            if field_data.get("/V")
        ]

        outcome["count"] = len(populated)
        outcome["has_signature"] = bool(populated)

        if not populated:
            if signature_fields:
                outcome["error"] = (
                    "The PDF contains empty signature fields — it is prepared "
                    "for signing but has not been signed."
                )
            return outcome

        for name, field_data in populated:
            value = field_data["/V"]
            signer: dict[str, Any] = {"field": str(name)}

            for key, label in (
                ("/Name", "name"),
                ("/Reason", "reason"),
                ("/Location", "location"),
                ("/M", "signed_at"),
                ("/ContactInfo", "contact"),
            ):
                if key in value:
                    signer[label] = str(value[key])

            byte_range = value.get("/ByteRange")
            if byte_range:
                try:
                    covered = int(byte_range[1]) + int(byte_range[3] or 0)
                    ranges_end = int(byte_range[2]) + int(byte_range[3])
                    signer["byte_range"] = [int(b) for b in byte_range]
                    # A signature whose ByteRange stops short of EOF leaves the
                    # tail of the file unsigned and freely modifiable.
                    signer["covers_whole_file"] = ranges_end >= len(raw_bytes) - 64
                    outcome["covers_whole_file"] = signer["covers_whole_file"]
                    signer["covered_bytes"] = covered
                except (TypeError, ValueError, IndexError):
                    signer["covers_whole_file"] = None

            outcome["signers"].append(signer)

        # Structural validity only — see the docstring on trust-store scope.
        outcome["valid"] = outcome.get("covers_whole_file")

    except Exception as exc:
        outcome["error"] = f"Signature inspection failed: {exc}"[:300]

    return outcome


def extract_metadata_signals(document: WorkingDocument) -> tuple[list[str], dict[str, Any]]:
    """Collect editing-software hints from image EXIF / PDF metadata."""
    editors: list[str] = []
    collected: dict[str, Any] = {}

    metadata = document.info.metadata or {}

    exif = metadata.get("exif") or {}
    pdf_metadata = metadata.get("pdf_metadata") or {}

    haystack_parts: list[str] = []
    for source in (exif, pdf_metadata):
        for key, value in source.items():
            if isinstance(value, str):
                haystack_parts.append(value.lower())
                collected[str(key)] = value

    haystack = " ".join(haystack_parts)
    for editor in _EDITOR_SIGNATURES:
        if editor in haystack:
            editors.append(editor)

    return editors, collected


def analyse_integrity(document: WorkingDocument, ocr_text: str = "") -> IntegrityEvidence:
    """Gather every integrity signal the document carries."""
    evidence = IntegrityEvidence(sha256=document.info.sha256)

    # --- QR codes -----------------------------------------------------------
    payloads = detect_qr_codes(document.original_array)
    if not payloads and document.working_image.size != document.original_image.size:
        # A QR can survive downscaling even when it failed at full resolution.
        payloads = detect_qr_codes(document.working_array)

    if payloads:
        evidence.has_qr = True
        evidence.qr_payloads = payloads
        for payload in payloads:
            evidence.qr_urls.extend(_URL_PATTERN.findall(payload))

            hash_match = _HASH_IN_TEXT.search(payload)
            if hash_match:
                evidence.qr_contains_hash = True
                found = hash_match.group(1).lower()
                evidence.qr_hash_matches = found == evidence.sha256.lower()

    # --- Hash printed in the document text ----------------------------------
    if ocr_text:
        text_hash = _HASH_IN_TEXT.search(ocr_text)
        if text_hash:
            evidence.embedded_hash = text_hash.group(1).lower()
            evidence.embedded_hash_matches = (
                evidence.embedded_hash == evidence.sha256.lower()
            )

    # --- PDF digital signatures ---------------------------------------------
    if document.info.is_pdf and document.pdf_document is not None:
        outcome = verify_pdf_signatures(document.pdf_document, document.raw_bytes)
        evidence.has_signature = outcome["has_signature"]
        evidence.signature_count = outcome["count"]
        evidence.signers = outcome["signers"]
        evidence.signature_valid = outcome["valid"]
        evidence.signature_error = outcome["error"]

    # --- Metadata -----------------------------------------------------------
    evidence.editor_metadata, evidence.metadata = extract_metadata_signals(document)

    return evidence


def build_check(evidence: IntegrityEvidence, duration_ms: int) -> CheckResult:
    """Turn integrity evidence into a CheckResult."""
    result = CheckResult(
        name=CheckName.INTEGRITY,
        status=CheckStatus.INSUFFICIENT,
        score=0.0,
        duration_ms=duration_ms,
    )

    # The fingerprint is always recorded: it is what makes this verification
    # reproducible and what a verifier compares against an issuer's records.
    result.add(
        "integrity.sha256",
        f"Document fingerprint (SHA-256): {evidence.sha256}",
        Severity.INFO,
        sha256=evidence.sha256,
    )

    if not evidence.has_any_signal:
        result.add(
            "integrity.no_signal",
            "This certificate carries no digital signature, QR code or "
            "published hash, so its integrity cannot be cryptographically "
            "confirmed. Most printed certificates carry none — this is not "
            "itself a sign of forgery.",
            Severity.INFO,
        )
        if evidence.editor_metadata:
            result.add(
                "integrity.editor_metadata",
                "The file's metadata names image-editing software: "
                + ", ".join(sorted(set(evidence.editor_metadata)))
                + ". Scanning software also writes metadata, so this is an "
                "observation rather than evidence of tampering.",
                Severity.LOW,
                editors=sorted(set(evidence.editor_metadata)),
            )
        result.confidence = 0.0
        return result

    score = 0.0
    weight = 0.0
    failed = False

    # --- Digital signature (strongest) --------------------------------------
    if evidence.has_signature:
        weight += 0.6
        if evidence.signature_valid is True:
            score += 0.6
            signer_names = [
                s.get("name", "unnamed") for s in evidence.signers
            ] or ["unnamed"]
            result.add(
                "integrity.signature_valid",
                f"The PDF carries {evidence.signature_count} digital "
                f"signature(s) covering the whole file "
                f"(signed by: {', '.join(signer_names)}).",
                Severity.INFO,
                signers=evidence.signers,
            )
        elif evidence.signature_valid is False:
            failed = True
            result.add(
                "integrity.signature_partial",
                "The PDF's digital signature does not cover the entire file, "
                "so content may have been appended after signing.",
                Severity.CRITICAL,
                signers=evidence.signers,
            )
        else:
            score += 0.25
            result.add(
                "integrity.signature_unverified",
                "A digital signature is present but could not be fully "
                "validated: "
                + (evidence.signature_error or "no trust store is configured."),
                Severity.MEDIUM,
            )

    # --- Published hash -----------------------------------------------------
    for label, matches, where in (
        ("QR code", evidence.qr_hash_matches, "the QR code"),
        ("printed text", evidence.embedded_hash_matches, "the certificate text"),
    ):
        if matches is None:
            continue
        weight += 0.3
        if matches:
            score += 0.3
            result.add(
                "integrity.hash_match",
                f"The SHA-256 hash published in {where} matches this file "
                "exactly — the document is byte-for-byte unmodified.",
                Severity.INFO,
                channel=label,
            )
        else:
            failed = True
            result.add(
                "integrity.hash_mismatch",
                f"The SHA-256 hash published in {where} does NOT match this "
                "file. The document has been altered since it was issued.",
                Severity.CRITICAL,
                channel=label,
                expected=evidence.embedded_hash,
                actual=evidence.sha256,
            )

    # --- QR presence --------------------------------------------------------
    if evidence.has_qr:
        weight += 0.2
        score += 0.15
        if evidence.qr_urls:
            result.add(
                "integrity.qr_url",
                "The certificate carries a QR code pointing to "
                f"{evidence.qr_urls[0]}. Open it to confirm the issuer's own "
                "record of this certificate.",
                Severity.INFO,
                source=evidence.qr_urls[0],
                urls=evidence.qr_urls,
            )
        else:
            result.add(
                "integrity.qr_present",
                "The certificate carries a QR code: "
                f"{evidence.qr_payloads[0][:120]}",
                Severity.INFO,
            )

    result.score = round(min(1.0, score / weight) if weight else 0.0, 4)
    result.confidence = 0.9

    if failed:
        result.status = CheckStatus.FAIL
        result.score = 0.0
    elif result.score >= 0.7:
        result.status = CheckStatus.PASS
    else:
        result.status = CheckStatus.WARN

    return result


def analyse_with_timing(
    document: WorkingDocument, ocr_text: str = ""
) -> tuple[IntegrityEvidence, CheckResult]:
    """Run the analysis and package it as a timed CheckResult."""
    started = time.perf_counter()
    evidence = analyse_integrity(document, ocr_text)
    duration_ms = int((time.perf_counter() - started) * 1000)
    return evidence, build_check(evidence, duration_ms)
