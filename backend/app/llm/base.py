"""Provider-agnostic LLM interface for the report-narration layer.

The synopsis constrains the LLM to a single job: turn an already-complete
evidence record into readable prose. It does not decide anything. This module
defines the interface that makes that constraint enforceable rather than
merely intended:

* Providers receive a prompt and return text. They have no tools, no network
  access beyond their own endpoint, and no view of the original document.
* Every provider is interchangeable, including `template`, which uses no model
  at all. If report quality depended on the model, swapping in `template`
  would change verdicts — it cannot, because the verdict is already fixed
  before any provider runs.
* Failures degrade to `template`. A narration timeout must never fail a
  verification whose evidence was gathered successfully.
"""

from __future__ import annotations

import abc
from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class LLMResponse:
    """Result of one narration attempt."""

    text: str
    provider: str
    model: str
    success: bool = True
    error: str | None = None
    duration_ms: int = 0
    tokens_used: int | None = None
    fell_back: bool = False
    """True when the configured provider failed and `template` produced this."""

    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "model": self.model,
            "success": self.success,
            "error": self.error,
            "duration_ms": self.duration_ms,
            "tokens_used": self.tokens_used,
            "fell_back": self.fell_back,
        }


class LLMProvider(abc.ABC):
    """Base class for every narration backend."""

    name: str = "base"

    @property
    @abc.abstractmethod
    def model(self) -> str:
        """Identifier of the model this provider will use."""

    @abc.abstractmethod
    async def is_available(self) -> bool:
        """Whether this provider can currently serve a request.

        Must not raise. A provider that cannot be reached is unavailable, not
        an error condition — the caller falls back.
        """

    @abc.abstractmethod
    async def generate(
        self, system_prompt: str, user_prompt: str, *, max_tokens: int, temperature: float
    ) -> LLMResponse:
        """Generate text. Must not raise; return `success=False` instead."""

    async def close(self) -> None:
        """Release any held connections. Default: nothing to release."""
        return None


class ProviderUnavailableError(RuntimeError):
    """Raised only by the registry, when no provider at all can be built."""
