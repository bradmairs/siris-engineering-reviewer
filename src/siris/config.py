from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="SIRIS_", env_file=".env", extra="ignore")

    data_dir: Path = Path("./data")
    # Extra directory of YAML standards profiles/rules that overrides the built-in library.
    standards_dir: Path | None = None
    default_profile: str = "vic-council-idm"
    # Siris Engineering Archive: when both are set, standards profiles are fetched live from
    # {archive_base_url}/api/external/standards using a read-scoped key from the Archive's
    # Integrations page. Unset -> bundled YAML profiles only.
    archive_base_url: str | None = None
    archive_api_key: str | None = None
    archive_timeout_s: float = 10.0

    # LLM provider: "anthropic", "ollama" or "none"
    llm_provider: str = "anthropic"
    anthropic_model: str = "claude-opus-5"
    anthropic_effort: str = "high"
    ollama_url: str = "http://ollama:11434"
    ollama_model: str = "qwen2.5vl:32b"
    llm_timeout_s: float = 600.0
    # Images sent to the AI reviewers per review (cost control). Each sheet is sent as an
    # overview plus, when ai_tiles is on, a 2x2 grid of zoomed tiles so small text is legible.
    ai_max_images: int = 20
    ai_tiles: bool = True
    ai_image_long_edge_px: int = 1568

    # Optional HTTP basic auth for the web UI (recommended if exposed beyond your LAN).
    auth_user: str | None = None
    auth_password: str | None = None


@lru_cache
def get_settings() -> Settings:
    return Settings()
