"""LLM narration layer.

Constrained by design to describing an already-complete evidence record. See
`narrator.py` for the three mechanisms that enforce that constraint.
"""

from app.llm.base import LLMProvider, LLMResponse

__all__ = ["LLMProvider", "LLMResponse"]
