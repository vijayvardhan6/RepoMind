"""Provider-independent embedding abstractions and implementations."""

from repomind.embeddings.base import EmbeddingProvider, EmbeddingResult
from repomind.embeddings.factory import create_embedding_provider

__all__ = ["EmbeddingProvider", "EmbeddingResult", "create_embedding_provider"]
