"""The dedicated Chrome: the user's real Chrome with its own profile, driven over CDP.

Chrome refuses remote debugging on the default profile, so the tool uses a separate one in
``settings.chrome_profile_dir`` (outside the repo). The user signs in to Amazon there by hand
(``review-finder login``); the tool never types, reads or stores passwords, 2FA codes or
cookies: they stay inside that Chrome profile.

``ChromeSession`` starts that Chrome if nothing listens on the debugging port, connects with
Playwright's ``connect_over_cdp`` and loads pages in new tabs of the profile's own context.
``close()`` only disconnects: Chrome stays open for the user.
"""

import asyncio
import logging
import socket
import subprocess
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Protocol

from playwright.async_api import Browser, Page, Playwright, async_playwright
from playwright.async_api import Error as PlaywrightError

from app.config import Settings
from app.errors import BrowserError, ReviewFinderError

logger = logging.getLogger(__name__)

CHROME_EXECUTABLE = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
STARTUP_TIMEOUT_SECONDS = 15.0
_POLL_SECONDS = 0.25
_PAGE_TIMEOUT_MS = 45_000


@dataclass(frozen=True)
class LoadedPage:
    """A page as the browser ended up showing it: final URL (after redirects) and HTML."""

    url: str
    html: str


class BrowserHandle(Protocol):
    """A connection to the running Chrome."""

    async def load(self, url: str) -> LoadedPage: ...

    async def show(self, url: str) -> None: ...

    async def close(self) -> None: ...


Launcher = Callable[[list[str]], None]
Connector = Callable[[str], Awaitable[BrowserHandle]]
Probe = Callable[[int], bool]
Sleep = Callable[[float], Awaitable[None]]


def chrome_command(settings: Settings) -> list[str]:
    """Command line of the dedicated Chrome (pure: tests check it without launching Chrome)."""
    return [
        CHROME_EXECUTABLE,
        f"--remote-debugging-port={settings.chrome_debug_port}",
        f"--user-data-dir={settings.chrome_profile_dir}",
        "--no-first-run",
        "--no-default-browser-check",
    ]


def _launch_detached(command: list[str]) -> None:
    """Start Chrome in its own session so it outlives this process."""
    subprocess.Popen(
        command,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def _port_is_listening(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        return sock.connect_ex(("127.0.0.1", port)) == 0


class _PlaywrightHandle:
    """Thin adapter over Playwright; not unit-tested (it needs a real Chrome)."""

    def __init__(self, playwright: Playwright, browser: Browser) -> None:
        self._playwright = playwright
        self._browser = browser

    async def _new_tab(self, url: str) -> Page:
        if not self._browser.contexts:
            raise BrowserError("the dedicated Chrome has no browser context to use")
        try:
            page = await self._browser.contexts[0].new_page()
        except PlaywrightError as error:
            raise BrowserError(f"could not open a tab in Chrome: {error}") from error
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=_PAGE_TIMEOUT_MS)
        except PlaywrightError as error:
            await page.close()
            raise BrowserError(f"could not load {url}: {error}") from error
        return page

    async def load(self, url: str) -> LoadedPage:
        page = await self._new_tab(url)
        try:
            return LoadedPage(url=page.url, html=await page.content())
        except PlaywrightError as error:
            raise BrowserError(f"could not read {url}: {error}") from error
        finally:
            await page.close()

    async def show(self, url: str) -> None:
        page = await self._new_tab(url)
        try:
            await page.bring_to_front()
        except PlaywrightError as error:
            raise BrowserError(f"could not bring the {url} tab to the front: {error}") from error

    async def close(self) -> None:
        # Stopping the driver drops the CDP connection; Chrome and its tabs stay open.
        await self._playwright.stop()


async def _connect_with_playwright(endpoint: str) -> BrowserHandle:
    playwright = await async_playwright().start()
    try:
        browser = await playwright.chromium.connect_over_cdp(endpoint)
    except BaseException:
        await playwright.stop()
        raise
    return _PlaywrightHandle(playwright, browser)


class ChromeSession:
    """Opens the dedicated Chrome lazily, on the first page load, and shares it."""

    def __init__(
        self,
        settings: Settings,
        launcher: Launcher | None = None,
        connect: Connector | None = None,
        probe: Probe | None = None,
        sleep: Sleep = asyncio.sleep,
    ) -> None:
        self._settings = settings
        self._launcher = launcher or _launch_detached
        self._connect = connect or _connect_with_playwright
        self._probe = probe or _port_is_listening
        self._sleep = sleep
        self._handle: BrowserHandle | None = None
        self._lock = asyncio.Lock()
        self._stopped: ReviewFinderError | None = None
        # A failed start or connect is remembered: Chrome is not relaunched on every load.
        self._failed: BrowserError | None = None

    @property
    def _port(self) -> int:
        return self._settings.chrome_debug_port

    async def open(self) -> BrowserHandle:
        async with self._lock:
            if self._failed is not None:
                raise self._failed
            if self._handle is None:
                try:
                    self._handle = await self._start_and_connect()
                except BrowserError as error:
                    self._failed = error
                    raise
            return self._handle

    async def _start_and_connect(self) -> BrowserHandle:
        if not self._probe(self._port):
            await self._start_chrome()
        endpoint = f"http://127.0.0.1:{self._port}"
        try:
            return await self._connect(endpoint)
        except Exception as error:
            raise BrowserError(
                f"could not connect to Chrome at {endpoint}: {error}. Another program may be "
                f"using port {self._port}; set REVIEW_FINDER_CHROME_DEBUG_PORT to a free port"
            ) from error

    async def _start_chrome(self) -> None:
        command = chrome_command(self._settings)
        self._settings.chrome_profile_dir.mkdir(parents=True, exist_ok=True)
        logger.info("starting the dedicated Chrome on port %s", self._port)
        try:
            self._launcher(command)
        except OSError as error:
            raise BrowserError(f"Chrome could not be started ({command[0]}): {error}") from error
        waited = 0.0
        while waited < STARTUP_TIMEOUT_SECONDS:
            await self._sleep(_POLL_SECONDS)
            waited += _POLL_SECONDS
            if self._probe(self._port):
                return
        raise BrowserError(
            f"Chrome did not open its debugging port {self._port} within "
            f"{STARTUP_TIMEOUT_SECONDS:.0f} s (another Chrome may be using the profile)"
        )

    def stop(self, error: ReviewFinderError) -> None:
        """Refuse every later load with ``error`` (used after a CAPTCHA: stop, do not retry)."""
        self._stopped = error

    async def load(self, url: str) -> LoadedPage:
        if self._stopped is not None:
            raise self._stopped
        return await (await self.open()).load(url)

    async def show(self, url: str) -> None:
        """Open ``url`` in a tab that stays open for the user (used by ``login``)."""
        await (await self.open()).show(url)

    async def close(self) -> None:
        """Disconnect; Chrome itself stays open."""
        async with self._lock:
            handle, self._handle = self._handle, None
        if handle is not None:
            await handle.close()
