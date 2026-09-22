"""Ollama provider — local, offline LLM narration.

The project's default. Runs entirely on the user's machine, so no certificate
evidence leaves it, there is no API cost, and demonstrations work without
internet. The trade-off is report polish, which is acceptable because the
report's *content* is fixed by the evidence record either way.

Requires Ollama running locally::

    ollama serve
    ollama pull llama3.1:8b
"""

from __future__ import annotations

import logging
import time

import httpx

from app.core.config import settings
from app.llm.base import LLMProvider, LLMResponse

logger = logging.getLogger(__name__)


class OllamaProvider(LLMProvider):
    name = "ollama"

    def __init__(self) -> None:
        self._base_url = settings.OLLAMA_BASE_URL.rstrip("/")
        self._model = settings.OLLAMA_MODEL
        self._client: httpx.AsyncClient | None = None

    @property
    def model(self) -> str:
        return self._model

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                base_url=self._base_url,
                timeout=httpx.Timeout(settings.LLM_TIMEOUT_SECONDS, connect=5.0),
            )
        return self._client

    async def is_available(self) -> bool:
        """Check that Ollama is up and the configured model is pulled."""
        try:
            client = self._get_client()
            response = await client.get("/api/tags", timeout=4.0)
            if response.status_code != 200:
                return False

            models = response.json().get("models", [])
            names = {model.get("name", "") for model in models}

            # Ollama reports "llama3.1:8b"; a config of "llama3.1" should still
            # match, so compare on the base name too.
            base = self._model.split(":")[0]
            available = any(
                name == self._model or name.split(":")[0] == base for name in names
            )

            if not available:
                logger.warning(
                    "Ollama is running but model %r is not pulled. "
                    "Run: ollama pull %s",
                    self._model, self._model,
                )
            return available

        except Exception as exc:
            logger.debug("Ollama unavailable: %s", exc)
            return False

    async def generate(
        self, system_prompt: str, user_prompt: str, *, max_tokens: int, temperature: float
    ) -> LLMResponse:
        started = time.perf_counter()

        try:
            client = self._get_client()
            response = await client.post(
                "/api/chat",
                json={
                    "model": self._model,
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                    "stream": False,
                    "keep_alive": settings.OLLAMA_KEEP_ALIVE,
                    "options": {
                        "temperature": temperature,
                        "num_predict": max_tokens,
                        # Low top_p keeps the model close to the evidence it
                        # was given rather than embellishing it.
                        "top_p": 0.85,
                        "repeat_penalty": 1.1,
                    },
                },
            )
            response.raise_for_status()
            payload = response.json()

            text = (payload.get("message") or {}).get("content", "").strip()
            if not text:
                return LLMResponse(
                    text="", provider=self.name, model=self._model,
                    success=False, error="Ollama returned an empty response.",
                    duration_ms=int((time.perf_counter() - started) * 1000),
                )

            return LLMResponse(
                text=text,
                provider=self.name,
                model=self._model,
                success=True,
                duration_ms=int((time.perf_counter() - started) * 1000),
                tokens_used=payload.get("eval_count"),
                metadata={
                    "prompt_eval_count": payload.get("prompt_eval_count"),
                    "total_duration_ns": payload.get("total_duration"),
                },
            )

        except httpx.TimeoutException:
            return LLMResponse(
                text="", provider=self.name, model=self._model, success=False,
                error=(
                    f"Ollama did not respond within "
                    f"{settings.LLM_TIMEOUT_SECONDS:.0f}s. A larger model on "
                    "CPU can exceed this; raise LLM_TIMEOUT_SECONDS or use a "
                    "smaller model."
                ),
                duration_ms=int((time.perf_counter() - started) * 1000),
            )
        except httpx.ConnectError:
            return LLMResponse(
                text="", provider=self.name, model=self._model, success=False,
                error=(
                    f"Could not connect to Ollama at {self._base_url}. "
                    "Start it with: ollama serve"
                ),
                duration_ms=int((time.perf_counter() - started) * 1000),
            )
        except Exception as exc:
            logger.exception("Ollama generation failed")
            return LLMResponse(
                text="", provider=self.name, model=self._model, success=False,
                error=f"{type(exc).__name__}: {exc}",
                duration_ms=int((time.perf_counter() - started) * 1000),
            )

    async def close(self) -> None:
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()
