"""Report export routes — Markdown, JSON evidence, and a printable HTML report."""

from __future__ import annotations

import html
import json
from typing import Any

from fastapi import APIRouter, HTTPException, Response, status
from fastapi.responses import HTMLResponse, PlainTextResponse
from sqlalchemy import select

from app.api.deps import CurrentUser, DbSession
from app.models.verification import Verification, VerificationStatus

router = APIRouter(prefix="/reports", tags=["Reports"])


async def _load_completed(
    db: DbSession, verification_id: str, user: CurrentUser
) -> Verification:
    result = await db.execute(
        select(Verification).where(Verification.id == verification_id)
    )
    verification = result.scalar_one_or_none()

    if verification is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No verification was found with that ID.",
        )

    if verification.user_id != user.id and not user.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have access to this verification.",
        )

    if verification.status != VerificationStatus.COMPLETED.value:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"This verification is {verification.status}; a report is only "
                "available once it has completed."
            ),
        )

    return verification


def _safe_filename(verification: Verification, extension: str) -> str:
    """A download filename that is safe to put in a Content-Disposition header."""
    stem = "".join(
        char if char.isalnum() or char in "-_" else "-"
        for char in (verification.extracted_organization or "certificate")
    )[:40].strip("-")
    return f"credifyer-{stem or 'certificate'}-{verification.id[:8]}.{extension}"


@router.get(
    "/{verification_id}/markdown",
    response_class=PlainTextResponse,
    summary="Download the report as Markdown",
)
async def report_markdown(
    verification_id: str, db: DbSession, user: CurrentUser
) -> Response:
    verification = await _load_completed(db, verification_id, user)

    if not verification.report_markdown:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No report has been generated for this verification.",
        )

    return PlainTextResponse(
        verification.report_markdown,
        media_type="text/markdown; charset=utf-8",
        headers={
            "Content-Disposition": (
                f'attachment; filename="{_safe_filename(verification, "md")}"'
            )
        },
    )


@router.get(
    "/{verification_id}/evidence",
    summary="Download the raw evidence record as JSON",
)
async def report_evidence(
    verification_id: str, db: DbSession, user: CurrentUser
) -> Response:
    """The complete, machine-readable evidence record.

    This is the artefact that makes a verification auditable: every statement
    in the human-readable report traces back to a finding in here.
    """
    verification = await _load_completed(db, verification_id, user)

    payload: dict[str, Any] = verification.evidence or {}
    payload["_export"] = {
        "exported_by": user.email,
        "report_provider": verification.report_provider,
        "report_model": verification.report_model,
        "note": (
            "The verdict in this record was computed by rule-based checks. "
            "The language model named above only narrated it."
        ),
    }

    return Response(
        content=json.dumps(payload, indent=2, default=str),
        media_type="application/json",
        headers={
            "Content-Disposition": (
                f'attachment; filename="{_safe_filename(verification, "json")}"'
            )
        },
    )


# Self-contained print stylesheet: an exported report must render identically
# on a machine that has never seen this application, so it cannot reference the
# app's token stylesheet.
_PRINT_CSS = """
:root{--ink:#0f172a;--muted:#64748b;--line:#e2e8f0;--brand:#4f46e5;
--ok:#059669;--warn:#d97706;--bad:#e11d48;--soft:#f8fafc}
*{box-sizing:border-box}
body{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;
color:var(--ink);line-height:1.6;max-width:820px;margin:0 auto;padding:48px 32px;
font-size:15px;-webkit-font-smoothing:antialiased}
header{border-bottom:3px solid var(--brand);padding-bottom:20px;margin-bottom:32px}
.brand{font-size:13px;font-weight:700;letter-spacing:.12em;text-transform:uppercase;
color:var(--brand);margin-bottom:6px}
h1{font-size:27px;margin:0 0 6px;letter-spacing:-.02em}
h2{font-size:19px;margin:32px 0 12px;padding-bottom:8px;border-bottom:1px solid var(--line)}
h3{font-size:15px;margin:20px 0 8px}
.sub{color:var(--muted);font-size:13px}
.verdict{display:flex;align-items:center;gap:20px;padding:20px 24px;border-radius:12px;
background:var(--soft);border:1px solid var(--line);margin:24px 0}
.verdict .score{font-size:40px;font-weight:700;line-height:1}
.verdict .label{font-size:19px;font-weight:600}
.v-ok{color:var(--ok)}.v-warn{color:var(--warn)}.v-bad{color:var(--bad)}
.v-neutral{color:var(--muted)}
table{width:100%;border-collapse:collapse;margin:14px 0;font-size:14px}
th,td{text-align:left;padding:9px 12px;border-bottom:1px solid var(--line);
vertical-align:top}
th{background:var(--soft);font-weight:600;width:34%}
ul{padding-left:20px;margin:8px 0}
li{margin:5px 0}
code{background:var(--soft);padding:2px 5px;border-radius:4px;font-size:12px;
font-family:ui-monospace,Menlo,Consolas,monospace;word-break:break-all}
footer{margin-top:44px;padding-top:18px;border-top:1px solid var(--line);
font-size:12px;color:var(--muted)}
@media print{body{padding:0;max-width:none}h2{page-break-after:avoid}
table,.verdict{page-break-inside:avoid}}
"""

_VERDICT_CLASS = {
    "verified": "v-ok",
    "likely_authentic": "v-ok",
    "inconclusive": "v-neutral",
    "suspicious": "v-warn",
    "likely_fake": "v-bad",
}


def _markdown_to_html(markdown: str) -> str:
    """Render the narrated Markdown subset the reports actually use.

    A dedicated Markdown library would be a heavier dependency than this needs:
    the narrator emits headings, bold, bullets, tables and blockquotes, and
    nothing else. Every value is HTML-escaped before any tag is introduced, so
    OCR text lifted from an uploaded document cannot inject markup.
    """
    import re

    lines = markdown.split("\n")
    output: list[str] = []
    in_list = False
    in_table = False

    def close_blocks() -> None:
        nonlocal in_list, in_table
        if in_list:
            output.append("</ul>")
            in_list = False
        if in_table:
            output.append("</table>")
            in_table = False

    def inline(text: str) -> str:
        escaped = html.escape(text)
        escaped = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", escaped)
        escaped = re.sub(r"(?<!\*)\*(?!\*)(.+?)(?<!\*)\*(?!\*)", r"<em>\1</em>", escaped)
        escaped = re.sub(r"`(.+?)`", r"<code>\1</code>", escaped)
        return escaped

    for raw_line in lines:
        line = raw_line.rstrip()
        stripped = line.strip()

        if not stripped:
            close_blocks()
            continue

        if stripped.startswith("### "):
            close_blocks()
            output.append(f"<h3>{inline(stripped[4:])}</h3>")
        elif stripped.startswith("## "):
            close_blocks()
            output.append(f"<h2>{inline(stripped[3:])}</h2>")
        elif stripped.startswith("# "):
            close_blocks()
            output.append(f"<h2>{inline(stripped[2:])}</h2>")
        elif stripped.startswith("|"):
            cells = [cell.strip() for cell in stripped.strip("|").split("|")]
            # The |---|---| separator row carries no content.
            if all(set(cell) <= set("-: ") for cell in cells if cell):
                continue
            if not in_table:
                close_blocks()
                output.append("<table>")
                in_table = True
            row = "".join(f"<td>{inline(cell)}</td>" for cell in cells)
            output.append(f"<tr>{row}</tr>")
        elif stripped.startswith(("- ", "* ")):
            if in_table:
                output.append("</table>")
                in_table = False
            if not in_list:
                output.append("<ul>")
                in_list = True
            output.append(f"<li>{inline(stripped[2:])}</li>")
        elif stripped.startswith("> "):
            close_blocks()
            output.append(
                f'<p style="border-left:3px solid var(--warn);padding-left:14px;'
                f'color:var(--muted)">{inline(stripped[2:])}</p>'
            )
        else:
            close_blocks()
            output.append(f"<p>{inline(stripped)}</p>")

    close_blocks()
    return "\n".join(output)


@router.get(
    "/{verification_id}/print",
    response_class=HTMLResponse,
    summary="Printable HTML report",
)
async def report_print(
    verification_id: str, db: DbSession, user: CurrentUser
) -> HTMLResponse:
    """A self-contained HTML report, suitable for printing or saving as PDF."""
    verification = await _load_completed(db, verification_id, user)

    evidence: dict[str, Any] = verification.evidence or {}
    document = evidence.get("document", {})
    verdict = verification.verdict or "inconclusive"
    verdict_label = verdict.replace("_", " ").title()
    verdict_class = _VERDICT_CLASS.get(verdict, "v-neutral")
    score = verification.confidence_score or 0

    body = _markdown_to_html(verification.report_markdown or "_No report available._")

    completed = (
        verification.completed_at.strftime("%d %B %Y at %H:%M UTC")
        if verification.completed_at
        else "n/a"
    )

    page = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Credifyer verification report — {html.escape(verification.original_filename)}</title>
<style>{_PRINT_CSS}</style>
</head>
<body>
<header>
  <div class="brand">Credifyer</div>
  <h1>Certificate Verification Report</h1>
  <div class="sub">
    {html.escape(verification.original_filename)} &middot;
    verified {completed}
  </div>
</header>

<div class="verdict">
  <div class="score {verdict_class}">{score:.0f}</div>
  <div>
    <div class="label {verdict_class}">{html.escape(verdict_label)}</div>
    <div class="sub">Confidence score out of 100</div>
  </div>
</div>

{body}

<footer>
  <p><strong>Verification ID:</strong> <code>{html.escape(verification.id)}</code></p>
  <p><strong>Document SHA-256:</strong>
     <code>{html.escape(document.get("sha256", "n/a"))}</code></p>
  <p><strong>Report generated by:</strong>
     {html.escape(verification.report_provider or "template")}
     ({html.escape(verification.report_model or "n/a")})</p>
  <p>The verdict above was computed by rule-based, evidence-driven checks. The
     language model named here only converted that evidence into prose; it did
     not determine the outcome.</p>
  <p>Exported by {html.escape(user.email)} &middot; Credifyer v1.0</p>
</footer>
</body>
</html>"""

    return HTMLResponse(content=page)
