"""Factory for constructing the configured EmbeddingProvider."""

from __future__ import annotations

import os

from repomind.core.config import Settings
from repomind.core.exceptions import EmbeddingProviderError
from repomind.embeddings.base import EmbeddingProvider
from repomind.embeddings.google_genai import GoogleGenAIEmbeddingProvider


def create_embedding_provider(settings: Settings) -> EmbeddingProvider:
    """Instantiate the configured embedding provider from runtime settings."""
    provider = settings.embedding_provider.strip().lower()
    if provider == "google":
        api_key = (
            settings.google_api_key
            or os.getenv("GOOGLE_API_KEY")
            or os.getenv("GEMINI_API_KEY")
        )
        return GoogleGenAIEmbeddingProvider(
            api_key=api_key,
            model_name=settings.embedding_model,
            dimensions=settings.embedding_dimensions,
            timeout_seconds=settings.embedding_timeout_seconds,
            max_retries=settings.embedding_max_retries,
            retry_backoff_seconds=settings.embedding_retry_backoff_seconds,
        )
    raise EmbeddingProviderError(
        f"Unsupported embedding provider '{settings.embedding_provider}'.",
        details={"provider": settings.embedding_provider},
    )
