from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

_BRAVE = Path("Brave Browser.app/Contents/MacOS/Brave Browser")


def default_browser() -> Path:
    """Brave from ~/Applications if it is there, else from /Applications."""
    in_home = Path.home() / "Applications" / _BRAVE
    return in_home if in_home.exists() else Path("/Applications") / _BRAVE


class Settings(BaseSettings):
    """Application settings; every field can be overridden with a REVIEW_FINDER_* variable."""

    model_config = SettingsConfigDict(env_prefix="REVIEW_FINDER_")

    model_name: str = "qwen3:14b-16k"
    ollama_base_url: str = "http://localhost:11434/v1"
    data_dir: Path = Field(default_factory=lambda: Path.home() / ".review-finder")
    quebec_subreddits: list[str] = ["Quebec", "montreal", "QuebecLibre"]
    canada_subreddits: list[str] = ["canada", "CanadianFitness"]
    # Any Chromium browser works (Brave, Chrome, ...): it is started with its own profile.
    browser_executable: Path = Field(default_factory=default_browser)
    browser_debug_port: int = 9222

    @property
    def cache_dir(self) -> Path:
        return self.data_dir / "cache"

    @property
    def browser_profile_dir(self) -> Path:
        return self.data_dir / "browser-profile"


def get_settings() -> Settings:
    return Settings()
