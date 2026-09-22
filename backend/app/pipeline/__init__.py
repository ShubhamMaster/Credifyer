"""Verification pipeline.

The package boundary that keeps evidence-gathering separate from
report-generation:

    evidence.py      the structured record every stage writes into
    stages/          the individual checks
    scoring.py       rule-based verdict derivation (NOT the LLM)
    orchestrator.py  execution order and concurrency
"""

from app.pipeline.evidence import (
    CheckName,
    CheckResult,
    CheckStatus,
    EvidenceRecord,
    ExtractedFields,
    Finding,
    Severity,
    Verdict,
)

__all__ = [
    "CheckName",
    "CheckResult",
    "CheckStatus",
    "EvidenceRecord",
    "ExtractedFields",
    "Finding",
    "Severity",
    "Verdict",
]
