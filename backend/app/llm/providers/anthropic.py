"""Anthropic Claude provider — optional cloud narration backend.

Not the project default (Ollama is), since local inference keeps certificate
evidence on the user's machine. Configure with::

    LLM_PROVIDER=anthropic
    ANTHROPIC_API_KEY=sk-ant-...
    ANTHROPIC_MODEL=claude-sonnet-5

Requires: pip install anthropic
"""

from __future__ import annotations

import logging
import time

from app.core.config import settings
from app.llm.base import LLMProvider, LLMResponse

logger = logging.getLogger(__name__)


class AnthropicProvider(LLMProvider):
    name = "anthropic"

    def __init__(self) -> None:
        self._model = settings.ANTHROPIC_MODEL
        self._client = None

    @property
    def model(self) -> str:
        return self._model

    def _get_client(self):  # noqa: ANN202 - type depends on an optional import
        if self._client is not None:
            return self._client

        if not settings.ANTHROPIC_API_KEY:
            return None

        try:
            from anthropic import AsyncAnthropic

            self._client = AsyncAnthropic(
                api_key=settings.ANTHROPIC_API_KEY,
                timeout=settings.LLM_TIMEOUT_SECONDS,
                max_retries=2,
            )
            return self._client
        except ImportError:
            logger.warning(
                "LLM_PROVIDER=anthropic but the SDK is not installed. "
                "Install with: pip install anthropic"
            )
            return None

    async def is_available(self) -> bool:
        return self._get_client() is not None

    async def generate(
        self, system_prompt: str, user_prompt: str, *, max_tokens: int, temperature: float
    ) -> LLMResponse:
        started = time.perf_counter()
        client = self._get_client()

        if client is None:
            return LLMResponse(
                text="", provider=self.name, model=self._model, success=False,
                error=(
                    "The Anthropic provider is not configured. Set "
                    "ANTHROPIC_API_KEY and install the SDK: pip install anthropic"
                ),
            )

        try:
            message = await client.messages.create(
                model=self._model,
                max_tokens=max_tokens,
                temperature=temperature,
                # The system prompt carries the narration constraints; keeping
                # it in the dedicated field rather than the user turn makes it
                # harder for evidence text to override.
                system=system_prompt,
                messages=[{"role": "user", "content": user_prompt}],
            )

            text = "".join(
                block.text for block in message.content if block.type == "text"
            ).strip()

            return LLMResponse(
                text=text,
                provider=self.name,
                model=self._model,
                success=bool(text),
                error=None if text else "Anthropic returned an empty response.",
                duration_ms=int((time.perf_counter() - started) * 1000),
                tokens_used=message.usage.output_tokens,
                metadata={
                    "input_tokens": message.usage.input_tokens,
                    "stop_reason": message.stop_reason,
                },
            )

        except Exception as exc:
            logger.exception("Anthropic generation failed")
            return LLMResponse(
                text="", provider=self.name, model=self._model, success=False,
                error=f"{type(exc).__name__}: {exc}",
                duration_ms=int((time.perf_counter() - started) * 1000),
            )

    async def close(self) -> None:
        if self._client is not None:
            await self._client.close()
