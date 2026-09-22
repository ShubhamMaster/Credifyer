"""Template provider — deterministic narration with no model at all.

This is the safety floor of the whole narration layer. It renders the report
straight from the evidence record using fixed templates, which means:

* It always works — offline, with no API key, no GPU and no Ollama.
* It provably cannot hallucinate. Every sentence is assembled from values that
  exist in the record.
* It is the fallback whenever a real provider times out or errors, so an LLM
  problem degrades report *prose* and never report *content*.

It ignores the prompt text and reads the evidence record from the caller
instead, which is why its output can be guaranteed faithful where a model's
cannot.
"""

from __future__ import annotations

import time
from typing import Any

from app.llm.base import LLMProvider, LLMResponse
from app.pipeline.evidence import CheckStatus, Severity, Verdict

_VERDICT_HEADLINE: dict[str, str] = {
    Verdict.VERIFIED.value: (
        "This certificate passed every check and carries a verifiable "
        "integrity signal."
    ),
    Verdict.LIKELY_AUTHENTIC.value: (
        "The evidence gathered supports this certificate, with no "
        "contradicting findings."
    ),
    Verdict.INCONCLUSIVE.value: (
        "The available evidence does not support a conclusion either way."
    ),
    Verdict.SUSPICIOUS.value: (
        "Several checks returned findings that should be reviewed manually "
        "before this certificate is accepted."
    ),
    Verdict.LIKELY_FAKE.value: (
        "Critical checks failed. This certificate should be treated as "
        "unverified."
    ),
}

_CHECK_TITLES: dict[str, str] = {
    "ocr": "Text extraction",
    "organization": "Organisation verification",
    "role": "Role and claim plausibility",
    "consistency": "Internal consistency",
    "integrity": "Integrity signals",
    "forensics": "Image forensics",
}

_STATUS_WORDS: dict[str, str] = {
    CheckStatus.PASS.value: "Passed",
    CheckStatus.FAIL.value: "Failed",
    CheckStatus.WARN.value: "Warning",
    CheckStatus.INSUFFICIENT.value: "Insufficient evidence",
    CheckStatus.SKIPPED.value: "Not applicable",
}

_FIELD_LABELS: list[tuple[str, str]] = [
    ("organization", "Issuing organisation"),
    ("recipient_name", "Recipient"),
    ("role", "Role / programme"),
    ("credential_type", "Credential type"),
    ("start_date", "Start date"),
    ("end_date", "End date"),
    ("issue_date", "Issue date"),
    ("certificate_id", "Certificate ID"),
]


class TemplateProvider(LLMProvider):
    name = "template"

    @property
    def model(self) -> str:
        return "deterministic-template-v1"

    async def is_available(self) -> bool:
        return True  # by construction

    async def generate(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        max_tokens: int,
        temperature: float,
    ) -> LLMResponse:
        """Unused in normal operation — see `render()`, which the narrator calls."""
        return LLMResponse(
            text=user_prompt,
            provider=self.name,
            model=self.model,
            success=True,
        )

    def render(self, record: dict[str, Any]) -> LLMResponse:
        """Render a Markdown report directly from the evidence record."""
        started = time.perf_counter()
        sections: list[str] = []

        verdict = record.get("verdict", Verdict.INCONCLUSIVE.value)
        score = record.get("confidence_score", 0.0)
        fields = record.get("fields", {})
        document = record.get("document", {})
        checks: dict[str, Any] = record.get("checks", {})

        # --- Summary --------------------------------------------------------
        sections.append("## Verification summary\n")
        sections.append(
            f"**Outcome:** {verdict.replace('_', ' ').title()}  \n"
            f"**Confidence score:** {score:.0f} / 100\n"
        )
        sections.append(
            _VERDICT_HEADLINE.get(verdict, "The verification has completed.") + "\n"
        )

        for reason in record.get("verdict_rationale", []):
            sections.append(f"- {reason}")
        if record.get("verdict_rationale"):
            sections.append("")

        # --- Extracted details ----------------------------------------------
        present = [
            (label, fields.get(key)) for key, label in _FIELD_LABELS if fields.get(key)
        ]
        if present:
            sections.append("## Certificate details\n")
            sections.append("| Field | Value |")
            sections.append("| --- | --- |")
            for label, value in present:
                sections.append(f"| {label} | {value} |")
            sections.append("")

            if fields.get("needs_manual_review"):
                confidence = fields.get("ocr_confidence", 0.0)
                sections.append(
                    f"> Text was extracted with {confidence:.0%} confidence. "
                    "Please confirm the fields above against the original "
                    "document before relying on them.\n"
                )

        # --- Per-check detail -----------------------------------------------
        sections.append("## What was checked\n")

        for check_name, title in _CHECK_TITLES.items():
            check = checks.get(check_name)
            if not check:
                continue

            status = check.get("status", "skipped")
            word = _STATUS_WORDS.get(status, status.title())
            sections.append(f"### {title} — {word}\n")

            findings = check.get("findings", [])
            if not findings:
                sections.append("_No observations were recorded._\n")
                continue

            # Most severe first, so a reviewer skimming reads what matters.
            order = [s.value for s in Severity]
            ranked = sorted(
                findings,
                key=lambda f: order.index(f.get("severity", "info")),
                reverse=True,
            )

            for finding in ranked:
                severity = finding.get("severity", "info")
                marker = "**" if severity in ("critical", "high") else ""
                summary = finding.get("summary", "")
                line = f"- {marker}{summary}{marker}"
                if finding.get("source"):
                    line += f"  \n  _Source: {finding['source']}_"
                sections.append(line)
            sections.append("")

        # --- Audit trail ----------------------------------------------------
        sections.append("## Audit trail\n")
        sections.append(
            f"- **Document:** {document.get('filename', 'unknown')} "
            f"({document.get('size_bytes', 0):,} bytes, "
            f"{document.get('mime_type', 'unknown type')})"
        )
        sections.append(f"- **SHA-256:** `{document.get('sha256', 'n/a')}`")
        sections.append(f"- **Verification ID:** `{record.get('verification_id', 'n/a')}`")
        sections.append(f"- **Completed:** {record.get('completed_at', 'n/a')}")
        sections.append(
            f"- **Processing time:** {record.get('duration_ms', 0) / 1000:.1f}s"
        )
        sections.append(f"- **Pipeline version:** {record.get('pipeline_version', 'n/a')}")
        sections.append("")
        sections.append(
            "_This report was generated deterministically from the evidence "
            "record above. No language model was involved in producing it, and "
            "no language model determined the outcome._"
        )

        return LLMResponse(
            text="\n".join(sections),
            provider=self.name,
            model=self.model,
            success=True,
            duration_ms=int((time.perf_counter() - started) * 1000),
        )
