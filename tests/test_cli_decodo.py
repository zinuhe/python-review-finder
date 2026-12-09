from datetime import date
from pathlib import Path

import httpx
import pytest
from typer.testing import CliRunner

from app import cli
from app.config import RedditProvider, Settings
from app.decodo import DecodoUsage
from app.sources.reddit import RedditSource
from app.sources.reddit_decodo import RedditDecodoSource

from .test_cli import StubFinder, use_finder

runner = CliRunner()


def test_reddit_provider_defaults_to_native() -> None:
    assert Settings().reddit_provider is RedditProvider.NATIVE


async def test_the_provider_setting_picks_the_reddit_class() -> None:
    async with httpx.AsyncClient() as client:
        native = cli.build_reddit_source(Settings(), client)
        decodo = cli.build_reddit_source(Settings(reddit_provider=RedditProvider.DECODO), client)
    assert isinstance(native, RedditSource)
    assert isinstance(decodo, RedditDecodoSource)


async def test_the_provider_setting_comes_from_its_env_variable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("REVIEW_FINDER_REDDIT_PROVIDER", "decodo")
    async with httpx.AsyncClient() as client:
        sources = cli.build_sources(Settings(), client)
    assert [s.name for s in sources].count("reddit-decodo") == 1
    assert "reddit" not in [s.name for s in sources]


def test_an_unknown_provider_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REVIEW_FINDER_REDDIT_PROVIDER", "nope")
    with pytest.raises(ValueError, match="reddit_provider"):
        Settings()


def test_sources_lists_the_decodo_source_when_picked(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REVIEW_FINDER_REDDIT_PROVIDER", "decodo")
    result = runner.invoke(cli.app, ["sources"])
    assert result.exit_code == 0, result.output
    assert "reddit-decodo" in result.output


def test_run_with_decodo_and_no_key_fails_before_running(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    finder = StubFinder()
    use_finder(monkeypatch, finder)
    result = runner.invoke(
        cli.app,
        [
            "run",
            "https://shop.example/p",
            "--out",
            str(tmp_path / "r.md"),
            "--reddit-provider",
            "decodo",
        ],
    )
    assert result.exit_code == 1
    assert "REVIEW_FINDER_DECODO_KEY" in result.output
    assert finder.calls == []


def test_run_passes_the_chosen_provider_to_the_sources(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("REVIEW_FINDER_DECODO_KEY", "fake")
    use_finder(monkeypatch, StubFinder())  # also stubs the browser session
    seen: list[RedditProvider] = []

    def fake_finder(settings: Settings, client: object, session: object = None) -> StubFinder:
        seen.append(settings.reddit_provider)
        return StubFinder()

    monkeypatch.setattr(cli, "build_finder", fake_finder)
    out = tmp_path / "r.md"
    for option, expected in (
        (["--reddit-provider", "decodo"], RedditProvider.DECODO),
        ([], RedditProvider.NATIVE),
    ):
        result = runner.invoke(
            cli.app, ["run", "https://shop.example/p", "--out", str(out), *option]
        )
        assert result.exit_code == 0, result.output
        assert seen[-1] is expected


def test_decodo_usage_shows_the_local_count(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("REVIEW_FINDER_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("REVIEW_FINDER_DECODO_MONTHLY_CAP", "50")
    usage = DecodoUsage(Settings().decodo_usage_path, 50)
    usage.record(billed=True)
    usage.record(billed=True)
    usage.record(billed=False)
    month = date.today().strftime("%Y-%m")
    result = runner.invoke(cli.app, ["decodo-usage"])
    assert result.exit_code == 0, result.output
    assert f"Month: {month}" in result.output
    assert "Requests billed: 2 of 50 (48 left)" in result.output
    assert "failed (not billed): 1" in result.output


# --- related videos -------------------------------------------------------------------------


async def test_the_video_provider_setting_picks_the_class() -> None:
    from app.config import VideoProvider
    from app.videos import DecodoVideoSource, YoutubeApiSource

    async with httpx.AsyncClient() as client:
        assert cli.build_video_source(Settings(), client) is None
        off = cli.build_video_source(Settings(video_provider=VideoProvider.OFF), client)
        decodo = cli.build_video_source(Settings(video_provider=VideoProvider.DECODO), client)
        api = cli.build_video_source(Settings(video_provider=VideoProvider.API), client)
    assert off is None
    assert isinstance(decodo, DecodoVideoSource)
    assert isinstance(api, YoutubeApiSource)


def test_run_with_the_api_video_provider_and_no_key_fails_before_running(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    finder = StubFinder()
    use_finder(monkeypatch, finder)
    result = runner.invoke(
        cli.app,
        [
            "run",
            "https://shop.example/p",
            "--out",
            str(tmp_path / "r.md"),
            "--video-provider",
            "api",
        ],
    )
    assert result.exit_code == 1
    assert "REVIEW_FINDER_YOUTUBE_API_KEY" in result.output
    assert finder.calls == []


def test_run_with_the_decodo_video_provider_and_no_decodo_key_fails_before_running(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    finder = StubFinder()
    use_finder(monkeypatch, finder)
    result = runner.invoke(
        cli.app,
        [
            "run",
            "https://shop.example/p",
            "--out",
            str(tmp_path / "r.md"),
            "--video-provider",
            "decodo",
        ],
    )
    assert result.exit_code == 1
    assert "REVIEW_FINDER_DECODO_KEY" in result.output
    assert finder.calls == []


def test_run_passes_the_chosen_video_provider_to_the_finder(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from app.config import VideoProvider

    monkeypatch.setenv("REVIEW_FINDER_YOUTUBE_API_KEY", "fake")
    use_finder(monkeypatch, StubFinder())
    seen: list[VideoProvider] = []

    def fake_finder(settings: Settings, client: object, session: object = None) -> StubFinder:
        seen.append(settings.video_provider)
        return StubFinder()

    monkeypatch.setattr(cli, "build_finder", fake_finder)
    out = tmp_path / "r.md"
    for option, expected in (
        (["--video-provider", "api"], VideoProvider.API),
        ([], VideoProvider.OFF),
    ):
        result = runner.invoke(
            cli.app, ["run", "https://shop.example/p", "--out", str(out), *option]
        )
        assert result.exit_code == 0, result.output
        assert seen[-1] is expected


def test_the_video_provider_comes_from_its_env_variable(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.config import VideoProvider

    monkeypatch.setenv("REVIEW_FINDER_VIDEO_PROVIDER", "api")
    monkeypatch.setenv("REVIEW_FINDER_YOUTUBE_API_KEY", "k-from-env")
    settings = Settings()
    assert settings.video_provider is VideoProvider.API
    assert settings.youtube_api_key is not None
    assert "k-from-env" not in repr(settings)
