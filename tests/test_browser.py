from pathlib import Path

import pytest

from app.browser import (
    DedicatedBrowser,
    LoadedPage,
    browser_command,
)
from app.config import Settings
from app.errors import BrowserError, CaptchaDetected


class FakeHandle:
    def __init__(self, pages: dict[str, LoadedPage] | None = None) -> None:
        self.pages = pages or {}
        self.loaded: list[str] = []
        self.shown: list[str] = []
        self.more: list[tuple[str, str, str, int, float]] = []
        self.closed = False

    async def load(self, url: str) -> LoadedPage:
        self.loaded.append(url)
        return self.pages.get(url, LoadedPage(url=url, html="<html></html>"))

    async def read(self, url: str) -> LoadedPage:
        self.loaded.append(url)
        return self.pages.get(url, LoadedPage(url=url, html="{}"))

    async def load_more(
        self, url: str, button: str, items: str, clicks: int, pause: float
    ) -> LoadedPage:
        self.more.append((url, button, items, clicks, pause))
        return await self.load(url)

    async def show(self, url: str) -> None:
        self.shown.append(url)

    async def close(self) -> None:
        self.closed = True


class Recorder:
    def __init__(self, listening: list[bool]) -> None:
        self.listening = listening
        self.launched: list[list[str]] = []
        self.endpoints: list[str] = []
        self.handle = FakeHandle()

    def launch(self, command: list[str]) -> None:
        self.launched.append(command)

    async def connect(self, endpoint: str) -> FakeHandle:
        self.endpoints.append(endpoint)
        return self.handle

    def probe(self, port: int) -> bool:
        return self.listening.pop(0) if len(self.listening) > 1 else self.listening[0]


async def _no_sleep(_: float) -> None:
    return None


def _session(tmp_path: Path, recorder: Recorder) -> DedicatedBrowser:
    return DedicatedBrowser(
        Settings(data_dir=tmp_path, browser_debug_port=9333),
        launcher=recorder.launch,
        connect=recorder.connect,
        probe=recorder.probe,
        sleep=_no_sleep,
    )


def test_browser_command_uses_dedicated_profile_and_debug_port(tmp_path: Path) -> None:
    brave = tmp_path / "Brave Browser"
    settings = Settings(data_dir=tmp_path, browser_debug_port=9333, browser_executable=brave)
    assert browser_command(settings) == [
        str(brave),
        "--remote-debugging-port=9333",
        f"--user-data-dir={tmp_path / 'browser-profile'}",
        "--no-first-run",
        "--no-default-browser-check",
    ]


async def test_open_launches_browser_when_port_is_free(tmp_path: Path) -> None:
    recorder = Recorder(listening=[False, False, True])
    session = _session(tmp_path, recorder)
    handle = await session.open()
    assert handle is recorder.handle
    assert recorder.launched == [
        browser_command(Settings(data_dir=tmp_path, browser_debug_port=9333))
    ]
    assert recorder.endpoints == ["http://127.0.0.1:9333"]
    assert (tmp_path / "browser-profile").is_dir()


async def test_open_reuses_running_browser_and_connects_once(tmp_path: Path) -> None:
    recorder = Recorder(listening=[True])
    session = _session(tmp_path, recorder)
    await session.open()
    await session.open()
    assert recorder.launched == []
    assert recorder.endpoints == ["http://127.0.0.1:9333"]


async def test_open_fails_when_browser_never_listens(tmp_path: Path) -> None:
    recorder = Recorder(listening=[False])
    with pytest.raises(BrowserError, match="9333"):
        await _session(tmp_path, recorder).open()


async def test_open_fails_when_browser_cannot_be_launched(tmp_path: Path) -> None:
    def missing(command: list[str]) -> None:
        raise FileNotFoundError(command[0])

    recorder = Recorder(listening=[False])
    session = DedicatedBrowser(
        Settings(data_dir=tmp_path),
        launcher=missing,
        connect=recorder.connect,
        probe=recorder.probe,
        sleep=_no_sleep,
    )
    with pytest.raises(BrowserError, match="browser could not be started"):
        await session.open()


async def test_connect_failure_is_a_browser_error(tmp_path: Path) -> None:
    async def refuse(endpoint: str) -> FakeHandle:
        raise ConnectionRefusedError(endpoint)

    recorder = Recorder(listening=[True])
    session = DedicatedBrowser(
        Settings(data_dir=tmp_path), connect=refuse, probe=recorder.probe, sleep=_no_sleep
    )
    with pytest.raises(BrowserError):
        await session.open()


async def test_load_opens_lazily_and_close_disconnects(tmp_path: Path) -> None:
    recorder = Recorder(listening=[True])
    session = _session(tmp_path, recorder)
    page = await session.load("https://www.amazon.ca/x")
    assert page.url == "https://www.amazon.ca/x"
    assert recorder.handle.loaded == ["https://www.amazon.ca/x"]
    await session.close()
    assert recorder.handle.closed
    await session.close()  # idempotent


async def test_close_without_open_does_nothing(tmp_path: Path) -> None:
    recorder = Recorder(listening=[True])
    await _session(tmp_path, recorder).close()
    assert recorder.endpoints == []


async def test_stopped_session_refuses_further_loads(tmp_path: Path) -> None:
    recorder = Recorder(listening=[True])
    session = _session(tmp_path, recorder)
    session.stop(CaptchaDetected("robot check"))
    with pytest.raises(CaptchaDetected):
        await session.load("https://www.amazon.ca/x")
    assert recorder.handle.loaded == []


async def test_show_opens_tab(tmp_path: Path) -> None:
    recorder = Recorder(listening=[True])
    session = _session(tmp_path, recorder)
    await session.show("https://www.amazon.ca/gp/sign-in.html")
    assert recorder.handle.shown == ["https://www.amazon.ca/gp/sign-in.html"]


async def test_failed_start_is_remembered_and_not_relaunched(tmp_path: Path) -> None:
    recorder = Recorder(listening=[False])
    session = _session(tmp_path, recorder)
    for _ in range(2):
        with pytest.raises(BrowserError):
            await session.load("https://www.amazon.ca/x")
    assert len(recorder.launched) == 1


async def test_failed_connect_is_remembered(tmp_path: Path) -> None:
    attempts: list[str] = []

    async def refuse(endpoint: str) -> FakeHandle:
        attempts.append(endpoint)
        raise ConnectionRefusedError(endpoint)

    recorder = Recorder(listening=[True])
    session = DedicatedBrowser(
        Settings(data_dir=tmp_path, browser_debug_port=9333),
        connect=refuse,
        probe=recorder.probe,
        sleep=_no_sleep,
    )
    for _ in range(2):
        with pytest.raises(BrowserError, match="REVIEW_FINDER_BROWSER_DEBUG_PORT"):
            await session.open()
    assert attempts == ["http://127.0.0.1:9333"]


async def test_read_returns_the_raw_body_and_respects_stop(tmp_path: Path) -> None:
    recorder = Recorder(listening=[True])
    recorder.handle.pages["https://shop.example/p.json"] = LoadedPage(
        url="https://shop.example/p.json", html='{"product": {"id": 1}}', status=200
    )
    session = _session(tmp_path, recorder)
    page = await session.read("https://shop.example/p.json")
    assert page.html == '{"product": {"id": 1}}'
    assert page.status == 200
    session.stop(CaptchaDetected("robot check"))
    with pytest.raises(CaptchaDetected):
        await session.read("https://shop.example/p.json")


def test_loaded_page_status_defaults_to_200() -> None:
    assert LoadedPage(url="u", html="h").status == 200


async def test_load_more_passes_the_clicks_to_the_browser(tmp_path: Path) -> None:
    recorder = Recorder(listening=[True])
    session = _session(tmp_path, recorder)
    page = await session.load_more("https://www.amazon.ca/r", "button.more", "li", 4, 3.0)
    assert page.url == "https://www.amazon.ca/r"
    assert recorder.handle.more == [("https://www.amazon.ca/r", "button.more", "li", 4, 3.0)]


async def test_stopped_session_refuses_load_more(tmp_path: Path) -> None:
    recorder = Recorder(listening=[True])
    session = _session(tmp_path, recorder)
    session.stop(CaptchaDetected("robot check"))
    with pytest.raises(CaptchaDetected):
        await session.load_more("https://www.amazon.ca/r", "button.more", "li", 4, 3.0)
    assert recorder.handle.more == []
