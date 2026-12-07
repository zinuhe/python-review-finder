from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings; every field can be overridden with a REVIEW_FINDER_* variable."""

    model_config = SettingsConfigDict(env_prefix="REVIEW_FINDER_")

    model_name: str = "qwen3:14b-16k"
    ollama_base_url: str = "http://localhost:11434/v1"
    data_dir: Path = Field(default_factory=lambda: Path.home() / ".review-finder")
    quebec_subreddits: list[str] = ["Quebec", "montreal", "QuebecLibre"]
    canada_subreddits: list[str] = ["canada", "CanadianFitness"]
    chrome_debug_port: int = 9222

    @property
    def cache_dir(self) -> Path:
        return self.data_dir / "cache"

    @property
    def chrome_profile_dir(self) -> Path:
        return self.data_dir / "chrome-profile"


def get_settings() -> Settings:
    return Settings()
