"""YAML configuration loader for the retrieval evaluation runner."""

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator


class EvalConfig(BaseModel):
    """Runtime configuration for retrieval evaluation runs."""

    model_config = ConfigDict(extra="forbid")

    api_base_url: str = Field(default="http://localhost:8000", min_length=1)
    search_endpoint: str = Field(default="/api/v1/memories/search", min_length=1)
    default_top_k: int = Field(default=10, ge=1, le=100)
    default_min_similarity: float = Field(default=0.0, ge=0.0, le=1.0)
    dataset_path: str = Field(default="evaluation/datasets", min_length=1)
    results_dir: str = Field(default="evaluation/results", min_length=1)
    timeout_seconds: float = Field(default=30.0, gt=0.0, le=300.0)

    @field_validator("api_base_url")
    @classmethod
    def _strip_trailing_slash(cls, value: str) -> str:
        return value.strip().rstrip("/")

    @field_validator("search_endpoint")
    @classmethod
    def _ensure_leading_slash(cls, value: str) -> str:
        cleaned = value.strip()
        return cleaned if cleaned.startswith("/") else f"/{cleaned}"

    @property
    def search_url(self) -> str:
        """Full URL for the RepoMind memory search API endpoint."""
        return f"{self.api_base_url}{self.search_endpoint}"


def load_config(config_path: Path) -> EvalConfig:
    """Load and validate evaluation configuration from a YAML file."""
    if not config_path.is_file():
        raise FileNotFoundError(f"Evaluation config file not found: {config_path}")
    raw = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    if not isinstance(raw, dict):
        raise ValueError(f"Expected a YAML mapping in {config_path}")
    return EvalConfig.model_validate(raw)
