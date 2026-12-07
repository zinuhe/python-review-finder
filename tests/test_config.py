from pathlib import Path

import pytest

from app.config import Settings, get_settings


def test_settings_defaults() -> None:
    settings = Settings()
    assert settings.model_name == "qwen3:14b-16k"
    assert settings.ollama_base_url == "http://localhost:11434/v1"
    assert settings.data_dir == Path.home() / ".review-finder"
    assert settings.cache_dir == settings.data_dir / "cache"
    assert settings.browser_profile_dir == settings.data_dir / "browser-profile"
    assert settings.quebec_subreddits == ["Quebec", "montreal", "QuebecLibre"]
    assert settings.canada_subreddits == ["canada", "CanadianFitness"]
    assert settings.browser_debug_port == 9222


def test_settings_env_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REVIEW_FINDER_MODEL_NAME", "x")
    assert Settings().model_name == "x"


def test_derived_dirs_follow_data_dir(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path)
    assert settings.cache_dir == tmp_path / "cache"
    assert settings.browser_profile_dir == tmp_path / "browser-profile"


def test_get_settings_returns_settings() -> None:
    assert isinstance(get_settings(), Settings)


BRAVE = Path("Brave Browser.app/Contents/MacOS/Brave Browser")


def test_default_browser_is_brave_in_user_applications(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / "Applications" / BRAVE).parent.mkdir(parents=True)
    (tmp_path / "Applications" / BRAVE).touch()
    assert Settings().browser_executable == tmp_path / "Applications" / BRAVE


def test_default_browser_falls_back_to_system_brave(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    assert Settings().browser_executable == Path("/Applications") / BRAVE


def test_browser_executable_env_override(monkeypatch: pytest.MonkeyPatch) -> None:
    chrome = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
    monkeypatch.setenv("REVIEW_FINDER_BROWSER_EXECUTABLE", chrome)
    assert Settings().browser_executable == Path(chrome)
