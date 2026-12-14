"""Google GenAI embedding provider using the google-genai SDK."""

from __future__ import annotations

import asyncio
import logging

from google import genai
from google.genai import errors as genai_errors
from google.genai import types as genai_types

from repomind.core.exceptions import EmbeddingProviderError
from repomind.embeddings.base import EmbeddingResult
from repomind.schemas.enums import EmbeddingTaskType

logger = logging.getLogger(__name__)

_RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}


class GoogleGenAIEmbeddingProvider:
    """EmbeddingProvider backed by Google's Gemini embedding models."""

    def __init__(
        self,
        *,
        api_key: str | None,
        model_name: str = "gemini-embedding-001",
        dimensions: int = 1536,
        timeout_seconds: float = 15.0,
        max_retries: int = 3,
        retry_backoff_seconds: float = 0.5,
    ) -> None:
        self._api_key = api_key
        self._model_name = model_name
        self._dimensions = dimensions
        self._timeout_seconds = timeout_seconds
        self._max_retries = max_retries
        self._retry_backoff_seconds = retry_backoff_seconds
        self._client: genai.Client | None = (
            genai.Client(api_key=api_key) if api_key else None
        )

    @property
    def provider_name(self) -> str:
        return "google"

    @property
    def model_name(self) -> str:
        return self._model_name

    @property
    def dimensions(self) -> int:
        return self._dimensions

    async def embed(
        self,
        text: str,
        *,
        task_type: EmbeddingTaskType,
    ) -> EmbeddingResult:
        """Generate an embedding vector with timeout, retry, and dimension validation."""
        if not text or not text.strip():
            raise EmbeddingProviderError(
                "Cannot generate embedding for empty text.",
                details={"provider": self.provider_name, "model": self._model_name},
            )
        if self._client is None:
            raise EmbeddingProviderError(
                "Google GenAI API key is not configured.",
                details={"provider": self.provider_name, "model": self._model_name},
            )

        config = genai_types.EmbedContentConfig(
            task_type=task_type.value,
            output_dimensionality=self._dimensions,
        )

        last_error: Exception | None = None
        for attempt in range(self._max_retries + 1):
            try:
                response = await asyncio.wait_for(
                    self._client.aio.models.embed_content(
                        model=self._model_name,
                        contents=text,
                        config=config,
                    ),
                    timeout=self._timeout_seconds,
                )
                return self._parse_and_validate(response)
            except TimeoutError as exc:
                last_error = exc
                logger.warning(
                    "Embedding request timed out (attempt %s/%s, model=%s)",
                    attempt + 1,
                    self._max_retries + 1,
                    self._model_name,
                )
            except genai_errors.APIError as exc:
                last_error = exc
                status_code = getattr(exc, "code", None)
                if status_code not in _RETRYABLE_STATUS_CODES:
                    raise EmbeddingProviderError(
                        f"Google GenAI embedding API error: {exc}",
                        details={
                            "provider": self.provider_name,
                            "model": self._model_name,
                            "api_status_code": status_code,
                        },
                    ) from exc
                logger.warning(
                    "Transient Google GenAI API error (status=%s, attempt %s/%s): %s",
                    status_code,
                    attempt + 1,
                    self._max_retries + 1,
                    exc,
                )
            except EmbeddingProviderError:
                raise
            except Exception as exc:
                last_error = exc
                logger.warning(
                    "Unexpected embedding provider failure (attempt %s/%s): %s",
                    attempt + 1,
                    self._max_retries + 1,
                    exc,
                )

            if attempt < self._max_retries:
                delay = self._retry_backoff_seconds * (2**attempt)
                if delay > 0:
                    await asyncio.sleep(delay)

        raise EmbeddingProviderError(
            f"Embedding generation failed after {self._max_retries + 1} attempts: {last_error}",
            details={"provider": self.provider_name, "model": self._model_name},
        ) from last_error

    def _parse_and_validate(self, response: genai_types.EmbedContentResponse) -> EmbeddingResult:
        embeddings = getattr(response, "embeddings", None)
        if not embeddings:
            raise EmbeddingProviderError(
                "Google GenAI returned an empty embeddings response.",
                details={"provider": self.provider_name, "model": self._model_name},
            )
        values = getattr(embeddings[0], "values", None)
        if not values:
            raise EmbeddingProviderError(
                "Google GenAI returned an embedding without vector values.",
                details={"provider": self.provider_name, "model": self._model_name},
            )
        vector = [float(v) for v in values]
        if len(vector) != self._dimensions:
            raise EmbeddingProviderError(
                f"Embedding dimension mismatch: expected {self._dimensions}, got {len(vector)}.",
                details={
                    "provider": self.provider_name,
                    "model": self._model_name,
                    "expected_dimensions": self._dimensions,
                    "actual_dimensions": len(vector),
                },
            )
        return EmbeddingResult(
            vector=vector,
            provider=self.provider_name,
            model=self._model_name,
            dimensions=len(vector),
        )
