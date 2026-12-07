from pathlib import Path

import pytest

from app.config import Settings, get_settings


def test_settings_defaults() -> None:
    settings = Settings()
    assert settings.model_name == "qwen3:14b-16k"
    assert settings.ollama_base_url == "http://localhost:11434/v1"
    assert settings.data_dir == Path.home() / ".review-finder"
    assert settings.cache_dir == settings.data_dir / "cache"
    assert settings.chrome_profile_dir == settings.data_dir / "chrome-profile"
    assert settings.quebec_subreddits == ["Quebec", "montreal", "QuebecLibre"]
    assert settings.canada_subreddits == ["canada", "CanadianFitness"]
    assert settings.chrome_debug_port == 9222


def test_settings_env_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REVIEW_FINDER_MODEL_NAME", "x")
    assert Settings().model_name == "x"


def test_derived_dirs_follow_data_dir(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path)
    assert settings.cache_dir == tmp_path / "cache"
    assert settings.chrome_profile_dir == tmp_path / "chrome-profile"


def test_get_settings_returns_settings() -> None:
    assert isinstance(get_settings(), Settings)
