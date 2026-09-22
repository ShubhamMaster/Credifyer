"""Generate sample certificates for testing and demonstration.

Produces a set of certificates that exercise different pipeline paths:

    genuine-*        clean, internally consistent, real issuing organisation
    tampered-*       a genuine certificate with a copy-move edit applied
    inconsistent-*   dates that contradict each other
    unknown-org-*    a plausible-looking certificate from a fictitious issuer

Usage::

    python scripts/generate_samples.py --out ../samples

These are synthetic documents for testing this software. They are not real
credentials and are watermarked as samples.
"""

from __future__ import annotations

import argparse
import random
from datetime import date, timedelta
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

A4_LANDSCAPE = (1754, 1240)  # 150 DPI


def _load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    """Load a system font, falling back to PIL's bitmap default.

    Font availability differs across platforms, and a missing font must not
    stop sample generation.
    """
    candidates = (
        ["georgiab.ttf", "timesbd.ttf", "arialbd.ttf", "DejaVuSerif-Bold.ttf"]
        if bold
        else ["georgia.ttf", "times.ttf", "arial.ttf", "DejaVuSerif.ttf"]
    )
    for name in candidates:
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default(size)


def _centre(draw: ImageDraw.ImageDraw, y: int, text: str, font, fill: str, width: int) -> int:
    """Draw horizontally centred text, returning the y below it."""
    left, top, right, bottom = draw.textbbox((0, 0), text, font=font)
    draw.text(((width - (right - left)) / 2 - left, y), text, font=font, fill=fill)
    return y + (bottom - top) + 10


def build_certificate(
    organization: str,
    recipient: str,
    role: str,
    start: date,
    end: date,
    issued: date,
    certificate_id: str,
    duration_text: str | None = None,
    credential_line: str = "CERTIFICATE OF INTERNSHIP",
) -> Image.Image:
    """Render a realistic certificate."""
    width, height = A4_LANDSCAPE
    image = Image.new("RGB", (width, height), "#fdfdfb")
    draw = ImageDraw.Draw(image)

    ink = "#1a1a2e"
    accent = "#4f46e5"
    muted = "#5a5a6e"

    # Border
    draw.rectangle([28, 28, width - 28, height - 28], outline=accent, width=4)
    draw.rectangle([44, 44, width - 44, height - 44], outline="#c9c9d6", width=1)

    y = 120
    y = _centre(draw, y, organization.upper(), _load_font(46, bold=True), ink, width)
    y += 6
    draw.line([(width / 2 - 200, y), (width / 2 + 200, y)], fill=accent, width=3)
    y += 42

    y = _centre(draw, y, credential_line, _load_font(30, bold=True), accent, width)
    y += 34

    y = _centre(draw, y, "This is to certify that", _load_font(22), muted, width)
    y += 12
    y = _centre(draw, y, recipient, _load_font(44, bold=True), ink, width)
    y += 24

    y = _centre(
        draw, y,
        f"has successfully completed an internship as a {role}",
        _load_font(23), ink, width,
    )
    y += 8
    y = _centre(
        draw, y,
        f"from {start.strftime('%d %B %Y')} to {end.strftime('%d %B %Y')}",
        _load_font(23), ink, width,
    )

    if duration_text:
        y += 8
        y = _centre(draw, y, f"Duration: {duration_text}", _load_font(21), muted, width)

    y += 20
    y = _centre(
        draw, y,
        "during which their conduct and performance were found to be satisfactory.",
        _load_font(20), muted, width,
    )

    # Footer block
    footer_y = height - 230
    small = _load_font(19)
    small_bold = _load_font(19, bold=True)

    draw.text((140, footer_y), "Certificate No:", font=small, fill=muted)
    draw.text((300, footer_y), certificate_id, font=small_bold, fill=ink)

    draw.text((140, footer_y + 34), "Date of Issue:", font=small, fill=muted)
    draw.text((300, footer_y + 34), issued.strftime("%d/%m/%Y"), font=small_bold, fill=ink)

    draw.text((140, footer_y + 68), "Organisation:", font=small, fill=muted)
    draw.text((300, footer_y + 68), organization, font=small_bold, fill=ink)

    # Signature block
    sign_x = width - 480
    draw.line([(sign_x, footer_y + 58), (sign_x + 300, footer_y + 58)], fill=ink, width=2)
    draw.text((sign_x + 40, footer_y + 68), "Authorised Signatory", font=small, fill=muted)
    draw.text((sign_x + 50, footer_y + 96), organization[:28], font=small, fill=muted)

    # Seal
    seal_x, seal_y = 200, height - 340
    draw.ellipse(
        [seal_x - 55, seal_y - 55, seal_x + 55, seal_y + 55], outline=accent, width=3
    )
    draw.ellipse(
        [seal_x - 44, seal_y - 44, seal_x + 44, seal_y + 44], outline=accent, width=1
    )
    draw.text((seal_x - 34, seal_y - 10), "VERIFIED", font=_load_font(16, bold=True), fill=accent)

    # Sample watermark — these must never be mistaken for real credentials.
    draw.text(
        (width - 300, height - 60),
        "SAMPLE - GENERATED FOR TESTING",
        font=_load_font(15),
        fill="#b0b0c0",
    )

    return image


def apply_tampering(image: Image.Image, seed: int = 7) -> Image.Image:
    """Copy-move a block of the certificate, simulating an edit."""
    rng = random.Random(seed)
    result = image.copy()
    width, height = result.size

    # Lift a slab from the body text and paste it over another line: this is
    # what overwriting a name or a date actually looks like.
    patch = result.crop((420, 470, 420 + 520, 470 + 78))
    result.paste(patch, (420, 560))

    small = result.crop((140, height - 230, 480, height - 190))
    result.paste(small, (140, height - 160))

    _ = rng  # seed retained so output is reproducible across runs
    return result


SAMPLES = [
    {
        "key": "genuine-sandip-university",
        "organization": "Sandip University",
        "recipient": "Aarav Sharma",
        "role": "Software Development Intern",
        "start": date(2025, 6, 2),
        "end": date(2025, 8, 29),
        "issued": date(2025, 9, 3),
        "certificate_id": "SU-2025-CS-04817",
        "duration_text": "3 months",
    },
    {
        "key": "genuine-infosys",
        "organization": "Infosys Limited",
        "recipient": "Priya Nair",
        "role": "Data Analyst Intern",
        "start": date(2025, 1, 13),
        "end": date(2025, 6, 13),
        "issued": date(2025, 6, 20),
        "certificate_id": "INFY/INT/2025/22104",
        "duration_text": "5 months",
    },
    {
        "key": "inconsistent-dates",
        "organization": "Wipro Limited",
        "recipient": "Rohan Mehta",
        "role": "Cloud Engineer Intern",
        # End before start, and a duration that matches neither: should trip
        # the consistency check as a critical finding.
        "start": date(2025, 7, 1),
        "end": date(2025, 3, 15),
        "issued": date(2025, 3, 20),
        "certificate_id": "WIP-2025-0091",
        "duration_text": "6 months",
    },
    {
        "key": "unknown-organisation",
        "organization": "Zentherix Global Institute of Applied Sciences",
        "recipient": "Kabir Malhotra",
        "role": "Aerospace Systems Intern",
        "start": date(2025, 2, 3),
        "end": date(2025, 5, 2),
        "issued": date(2025, 5, 10),
        "certificate_id": "ZG-2025-AP-771",
        "duration_text": "3 months",
    },
]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out", default="../samples", help="Directory to write samples into."
    )
    args = parser.parse_args()

    out_dir = Path(args.out).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    written: list[Path] = []

    for spec in SAMPLES:
        key = spec.pop("key")
        image = build_certificate(**spec)

        path = out_dir / f"{key}.png"
        image.save(path, "PNG")
        written.append(path)

        # A JPEG copy of each genuine sample: the forensic methods need real
        # compression artefacts to analyse, and PNG has none.
        if key.startswith("genuine"):
            jpeg_path = out_dir / f"{key}.jpg"
            image.save(jpeg_path, "JPEG", quality=92)
            written.append(jpeg_path)

            tampered = apply_tampering(image)
            tampered_path = out_dir / f"tampered-{key.removeprefix('genuine-')}.jpg"
            tampered.save(tampered_path, "JPEG", quality=92)
            written.append(tampered_path)

    print(f"Wrote {len(written)} sample certificates to {out_dir}:")
    for path in sorted(written):
        print(f"  {path.name:<44} {path.stat().st_size / 1024:>7.0f} KB")


if __name__ == "__main__":
    main()
