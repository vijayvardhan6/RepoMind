"""Provider-independent embedding interface and result contract."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from repomind.schemas.enums import EmbeddingTaskType


@dataclass(frozen=True, slots=True)
class EmbeddingResult:
    """Normalized embedding output returned by any EmbeddingProvider."""

    vector: list[float]
    provider: str
    model: str
    dimensions: int


class EmbeddingProvider(Protocol):
    """Protocol abstracting vector embedding generation across providers."""

    @property
    def provider_name(self) -> str: ...

    @property
    def model_name(self) -> str: ...

    @property
    def dimensions(self) -> int: ...

    async def embed(
        self,
        text: str,
        *,
        task_type: EmbeddingTaskType,
    ) -> EmbeddingResult: ...
