import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest

from app.browser import (
    DedicatedBrowser,
    LoadedPage,
    _PlaywrightHandle,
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
        "--no-startup-window",
        "--disable-backgrounding-occluded-windows",
    ]


def test_browser_command_starts_without_a_window(tmp_path: Path) -> None:
    # A normal start brings the browser to the front, taking the focus from the user's app.
    command = browser_command(Settings(data_dir=tmp_path))
    assert "--no-startup-window" in command
    assert "--disable-backgrounding-occluded-windows" in command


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


class FakeResponse:
    status = 200


class FakeTab:
    def __init__(self, url: str) -> None:
        self.url = url
        self.closed = False
        self.fronted = False

    async def goto(self, url: str, **_: Any) -> FakeResponse:
        self.url = url
        return FakeResponse()

    async def content(self) -> str:
        return "<html></html>"

    async def close(self) -> None:
        self.closed = True

    async def bring_to_front(self) -> None:
        self.fronted = True


class FakeWaiter:
    def __init__(self) -> None:
        self.future: asyncio.Future[FakeTab] = asyncio.get_running_loop().create_future()

    @property
    def value(self) -> asyncio.Future[FakeTab]:
        return self.future


class FakeContext:
    def __init__(self) -> None:
        self.front_tabs: list[FakeTab] = []
        self.tabs: list[FakeTab] = []
        self.waiters: list[tuple[Callable[[FakeTab], bool] | None, FakeWaiter]] = []

    async def new_page(self) -> FakeTab:
        tab = FakeTab("about:blank")
        self.front_tabs.append(tab)
        return tab

    @asynccontextmanager
    async def expect_page(
        self, predicate: Callable[[FakeTab], bool] | None = None
    ) -> AsyncIterator[FakeWaiter]:
        waiter = FakeWaiter()
        self.waiters.append((predicate, waiter))
        yield waiter

    def open_tab(self, url: str) -> None:
        tab = FakeTab(url)
        self.tabs.append(tab)
        for predicate, waiter in self.waiters:
            if not waiter.future.done() and (predicate is None or predicate(tab)):
                waiter.future.set_result(tab)


class FakeCDP:
    def __init__(self, context: FakeContext) -> None:
        self.context = context
        self.sent: list[tuple[str, dict[str, Any]]] = []

    async def send(self, method: str, params: dict[str, Any]) -> dict[str, str]:
        self.sent.append((method, params))
        await asyncio.sleep(0)
        self.context.open_tab(params["url"])
        return {"targetId": f"t{len(self.sent)}"}


class FakeBrowser:
    def __init__(self) -> None:
        self.contexts = [FakeContext()]
        self.sessions: list[FakeCDP] = []

    async def new_browser_cdp_session(self) -> FakeCDP:
        self.sessions.append(FakeCDP(self.contexts[0]))
        return self.sessions[-1]


def _handle(browser: FakeBrowser) -> _PlaywrightHandle:
    return _PlaywrightHandle(playwright=Any, browser=browser)  # type: ignore[arg-type]


async def test_pages_load_in_background_tabs() -> None:
    # Playwright's new_page brings the browser window to the front; a background tab does not.
    browser = FakeBrowser()
    handle = _handle(browser)
    await asyncio.gather(
        handle.load("https://shop.example/a"), handle.load("https://shop.example/b")
    )
    context = browser.contexts[0]
    assert context.front_tabs == []
    assert len(browser.sessions) == 1
    assert browser.sessions[0].sent == [
        ("Target.createTarget", {"url": "about:blank", "background": True}),
        ("Target.createTarget", {"url": "about:blank", "background": True}),
    ]
    assert sorted(tab.url for tab in context.tabs) == [
        "https://shop.example/a",
        "https://shop.example/b",
    ]
    assert all(tab.closed for tab in context.tabs)


async def test_show_brings_its_tab_to_the_front() -> None:
    browser = FakeBrowser()
    await _handle(browser).show("https://www.amazon.ca/gp/sign-in.html")
    (tab,) = browser.contexts[0].front_tabs
    assert tab.url == "https://www.amazon.ca/gp/sign-in.html"
    assert tab.fronted
    assert not tab.closed
    assert browser.sessions == []
