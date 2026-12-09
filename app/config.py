from enum import StrEnum
from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

_BRAVE = Path("Brave Browser.app/Contents/MacOS/Brave Browser")


def default_browser() -> Path:
    """Brave from ~/Applications if it is there, else from /Applications."""
    in_home = Path.home() / "Applications" / _BRAVE
    return in_home if in_home.exists() else Path("/Applications") / _BRAVE


class RedditProvider(StrEnum):
    """How Reddit is read: ``native`` (public JSON, blocked today) or ``decodo`` (rendered)."""

    NATIVE = "native"
    DECODO = "decodo"


class VideoProvider(StrEnum):
    """Where related videos come from: nowhere (default), Decodo or YouTube's official API."""

    OFF = "off"
    DECODO = "decodo"
    API = "api"


class Settings(BaseSettings):
    """Application settings; every field can be overridden with a REVIEW_FINDER_* variable."""

    # Values also come from a .env file in the working directory (git ignores it; see .env.example).
    model_config = SettingsConfigDict(
        env_prefix="REVIEW_FINDER_", env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    model_name: str = "qwen3:14b-16k"
    ollama_base_url: str = "http://localhost:11434/v1"
    data_dir: Path = Field(default_factory=lambda: Path.home() / ".review-finder")
    quebec_subreddits: list[str] = ["Quebec", "montreal", "QuebecLibre"]
    canada_subreddits: list[str] = ["canada", "CanadianFitness"]
    # Any Chromium browser works (Brave, Chrome, ...): it is started with its own profile.
    browser_executable: Path = Field(default_factory=default_browser)
    browser_debug_port: int = 9222
    # Decodo key for the optional Decodo source; never printed or logged (SecretStr).
    decodo_key: SecretStr | None = None
    reddit_provider: RedditProvider = RedditProvider.NATIVE
    # Free plan: 10 000 requests a month; the source stops before going over this local count.
    decodo_monthly_cap: int = Field(default=10_000, ge=0)
    decodo_geo: str = "Canada"
    video_provider: VideoProvider = VideoProvider.OFF
    # YouTube Data API v3 key (Google Cloud Console); sent in a header, never printed.
    youtube_api_key: SecretStr | None = None
    youtube_max_videos: int = Field(default=8, ge=1, le=20)

    @property
    def cache_dir(self) -> Path:
        return self.data_dir / "cache"

    @property
    def decodo_usage_path(self) -> Path:
        return self.data_dir / "decodo-usage.json"

    @property
    def browser_profile_dir(self) -> Path:
        return self.data_dir / "browser-profile"


def get_settings() -> Settings:
    return Settings()
