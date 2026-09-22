"""OpenAI provider — optional cloud narration backend.

Configure with::

    LLM_PROVIDER=openai
    OPENAI_API_KEY=sk-...
    OPENAI_MODEL=gpt-4o-mini

`OPENAI_BASE_URL` also points this at any OpenAI-compatible endpoint
(vLLM, LM Studio, Together, OpenRouter), which covers most self-hosted setups
without a dedicated provider class.

Requires: pip install openai
"""

from __future__ import annotations

import logging
import time

from app.core.config import settings
from app.llm.base import LLMProvider, LLMResponse

logger = logging.getLogger(__name__)


class OpenAIProvider(LLMProvider):
    name = "openai"

    def __init__(self) -> None:
        self._model = settings.OPENAI_MODEL
        self._client = None

    @property
    def model(self) -> str:
        return self._model

    def _get_client(self):  # noqa: ANN202 - type depends on an optional import
        if self._client is not None:
            return self._client

        if not settings.OPENAI_API_KEY:
            return None

        try:
            from openai import AsyncOpenAI

            kwargs = {
                "api_key": settings.OPENAI_API_KEY,
                "timeout": settings.LLM_TIMEOUT_SECONDS,
                "max_retries": 2,
            }
            if settings.OPENAI_BASE_URL:
                kwargs["base_url"] = settings.OPENAI_BASE_URL

            self._client = AsyncOpenAI(**kwargs)
            return self._client
        except ImportError:
            logger.warning(
                "LLM_PROVIDER=openai but the SDK is not installed. "
                "Install with: pip install openai"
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
                    "The OpenAI provider is not configured. Set OPENAI_API_KEY "
                    "and install the SDK: pip install openai"
                ),
            )

        try:
            completion = await client.chat.completions.create(
                model=self._model,
                max_tokens=max_tokens,
                temperature=temperature,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            )

            text = (completion.choices[0].message.content or "").strip()
            usage = completion.usage

            return LLMResponse(
                text=text,
                provider=self.name,
                model=self._model,
                success=bool(text),
                error=None if text else "OpenAI returned an empty response.",
                duration_ms=int((time.perf_counter() - started) * 1000),
                tokens_used=usage.completion_tokens if usage else None,
                metadata={
                    "prompt_tokens": usage.prompt_tokens if usage else None,
                    "finish_reason": completion.choices[0].finish_reason,
                },
            )

        except Exception as exc:
            logger.exception("OpenAI generation failed")
            return LLMResponse(
                text="", provider=self.name, model=self._model, success=False,
                error=f"{type(exc).__name__}: {exc}",
                duration_ms=int((time.perf_counter() - started) * 1000),
            )

    async def close(self) -> None:
        if self._client is not None:
            await self._client.close()
