"""The dedicated browser: a real Chromium browser (Brave by default) with its own profile,
driven over CDP.

Chromium browsers refuse remote debugging on the default profile, so the tool uses a separate
one in ``settings.browser_profile_dir`` (outside the repo). The user signs in to Amazon there by
hand (``review-finder login``); the tool never types, reads or stores passwords, 2FA codes or
cookies: they stay inside that profile.

``DedicatedBrowser`` starts ``settings.browser_executable`` if nothing listens on the debugging
port, connects with Playwright's ``connect_over_cdp`` and loads pages in new tabs of the
profile's own context. ``close()`` only disconnects: the browser stays open for the user.

The browser works without taking the focus from the app the user is in (measured on macOS):
it starts with no window (``--no-startup-window``; a normal start brings it to the front, even
through ``open -g``) and opens its tabs in the background with CDP's ``Target.createTarget``
(Playwright's ``new_page`` brings the window to the front). ``--disable-backgrounding-occluded-
windows`` keeps pages behind other windows running normally. Only ``show`` (``login``) brings
its tab to the front, because the user has to type there.
"""

import asyncio
import logging
import socket
import subprocess
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Protocol

from playwright.async_api import (
    Browser,
    BrowserContext,
    CDPSession,
    Page,
    Playwright,
    Response,
    async_playwright,
)
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from app.config import Settings
from app.errors import BrowserError, ReviewFinderError

logger = logging.getLogger(__name__)

STARTUP_TIMEOUT_SECONDS = 15.0
_POLL_SECONDS = 0.25
_PAGE_TIMEOUT_MS = 45_000
_MORE_TIMEOUT_MS = 15_000
_BUTTON_TIMEOUT_MS = 5_000


@dataclass(frozen=True)
class LoadedPage:
    """A page as the browser got it: final URL (after redirects), body and HTTP status.

    ``load`` gives the rendered HTML; ``read`` gives the server's raw body (HTML or JSON).
    """

    url: str
    html: str
    status: int = 200
    retry_after: str | None = None


class PageReader(Protocol):
    """Reads a URL's raw body through the dedicated browser (sources that need it take this)."""

    async def read(self, url: str) -> LoadedPage: ...


class BrowserHandle(Protocol):
    """A connection to the running browser."""

    async def load(self, url: str) -> LoadedPage: ...

    async def read(self, url: str) -> LoadedPage: ...

    async def load_more(
        self, url: str, button: str, items: str, clicks: int, pause: float
    ) -> LoadedPage: ...

    async def show(self, url: str) -> None: ...

    async def close(self) -> None: ...


Launcher = Callable[[list[str]], None]
Connector = Callable[[str], Awaitable[BrowserHandle]]
Probe = Callable[[int], bool]
Sleep = Callable[[float], Awaitable[None]]


def browser_command(settings: Settings) -> list[str]:
    """Command line of the dedicated browser (pure: tests check it without launching it)."""
    return [
        str(settings.browser_executable),
        f"--remote-debugging-port={settings.browser_debug_port}",
        f"--user-data-dir={settings.browser_profile_dir}",
        "--no-first-run",
        "--no-default-browser-check",
        "--no-startup-window",
        "--disable-backgrounding-occluded-windows",
    ]


def _launch_detached(command: list[str]) -> None:
    """Start the browser in its own session so it outlives this process."""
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
    """Thin adapter over Playwright; tests cover how it opens tabs with a fake browser."""

    def __init__(self, playwright: Playwright, browser: Browser) -> None:
        self._playwright = playwright
        self._browser = browser
        self._cdp: CDPSession | None = None
        # Tabs are created one at a time, so each caller gets the tab it asked for.
        self._tab_lock = asyncio.Lock()

    async def _background_page(self, context: BrowserContext) -> Page:
        """A new tab that does not bring the browser to the front."""
        async with self._tab_lock:
            if self._cdp is None:
                self._cdp = await self._browser.new_browser_cdp_session()
            async with context.expect_page(lambda page: page.url == "about:blank") as tab:
                await self._cdp.send(
                    "Target.createTarget", {"url": "about:blank", "background": True}
                )
            return await tab.value

    async def _new_tab(self, url: str, front: bool = False) -> tuple[Page, Response | None]:
        if not self._browser.contexts:
            raise BrowserError("the dedicated browser has no browser context to use")
        context = self._browser.contexts[0]
        try:
            page = await (context.new_page() if front else self._background_page(context))
        except PlaywrightError as error:
            raise BrowserError(f"could not open a tab in the browser: {error}") from error
        try:
            response = await page.goto(url, wait_until="domcontentloaded", timeout=_PAGE_TIMEOUT_MS)
        except PlaywrightError as error:
            await page.close()
            raise BrowserError(f"could not load {url}: {error}") from error
        return page, response

    async def load(self, url: str) -> LoadedPage:
        page, response = await self._new_tab(url)
        try:
            return LoadedPage(
                url=page.url,
                html=await page.content(),
                status=response.status if response else 200,
            )
        except PlaywrightError as error:
            raise BrowserError(f"could not read {url}: {error}") from error
        finally:
            await page.close()

    async def load_more(
        self, url: str, button: str, items: str, clicks: int, pause: float
    ) -> LoadedPage:
        page, response = await self._new_tab(url)
        try:
            for click in range(1, clicks + 1):
                await asyncio.sleep(pause)
                # After a click the page adds the items first and redraws the button after:
                # wait for it to come back instead of reading "no button" as "no more items".
                more = page.locator(button).first
                try:
                    await more.wait_for(state="visible", timeout=_BUTTON_TIMEOUT_MS)
                except PlaywrightTimeoutError:
                    logger.info("%s: no %s before click %d: all loaded", url, button, click)
                    break
                before = await page.locator(items).count()
                await more.click(timeout=_MORE_TIMEOUT_MS)
                try:
                    await page.wait_for_function(
                        "([selector, count]) => document.querySelectorAll(selector).length > count",
                        arg=[items, before],
                        timeout=_MORE_TIMEOUT_MS,
                    )
                except PlaywrightTimeoutError:
                    logger.info("%s: click %d on %s added no %s", url, click, button, items)
                    break
            return LoadedPage(
                url=page.url,
                html=await page.content(),
                status=response.status if response else 200,
            )
        except PlaywrightError as error:
            raise BrowserError(f"could not read {url}: {error}") from error
        finally:
            await page.close()

    async def read(self, url: str) -> LoadedPage:
        page, response = await self._new_tab(url)
        try:
            if response is None:
                raise BrowserError(f"no response for {url}")
            return LoadedPage(
                url=page.url,
                html=await response.text(),
                status=response.status,
                retry_after=await response.header_value("retry-after"),
            )
        except PlaywrightError as error:
            raise BrowserError(f"could not read {url}: {error}") from error
        finally:
            await page.close()

    async def show(self, url: str) -> None:
        page, _ = await self._new_tab(url, front=True)
        try:
            await page.bring_to_front()
        except PlaywrightError as error:
            raise BrowserError(f"could not bring the {url} tab to the front: {error}") from error

    async def close(self) -> None:
        # Stopping the driver drops the CDP connection; the browser and its tabs stay open.
        await self._playwright.stop()


async def _connect_with_playwright(endpoint: str) -> BrowserHandle:
    playwright = await async_playwright().start()
    try:
        browser = await playwright.chromium.connect_over_cdp(endpoint)
    except BaseException:
        await playwright.stop()
        raise
    return _PlaywrightHandle(playwright, browser)


class DedicatedBrowser:
    """Opens the dedicated browser lazily, on the first page load, and shares it."""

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
        # A failed start or connect is remembered: the browser is not relaunched on every load.
        self._failed: BrowserError | None = None

    @property
    def _port(self) -> int:
        return self._settings.browser_debug_port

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
            await self._start_browser()
        endpoint = f"http://127.0.0.1:{self._port}"
        try:
            return await self._connect(endpoint)
        except Exception as error:
            raise BrowserError(
                f"could not connect to the browser at {endpoint}: {error}. Another program may be "
                f"using port {self._port}; set REVIEW_FINDER_BROWSER_DEBUG_PORT to a free port"
            ) from error

    async def _start_browser(self) -> None:
        command = browser_command(self._settings)
        self._settings.browser_profile_dir.mkdir(parents=True, exist_ok=True)
        logger.info("starting the dedicated browser (%s) on port %s", command[0], self._port)
        try:
            self._launcher(command)
        except OSError as error:
            raise BrowserError(
                f"the browser could not be started ({command[0]}): {error}. Set "
                "REVIEW_FINDER_BROWSER_EXECUTABLE to a Chromium browser (Brave, Chrome)"
            ) from error
        waited = 0.0
        while waited < STARTUP_TIMEOUT_SECONDS:
            await self._sleep(_POLL_SECONDS)
            waited += _POLL_SECONDS
            if self._probe(self._port):
                return
        raise BrowserError(
            f"the browser did not open its debugging port {self._port} within "
            f"{STARTUP_TIMEOUT_SECONDS:.0f} s (another browser window may be using the profile)"
        )

    def stop(self, error: ReviewFinderError) -> None:
        """Refuse every later load with ``error`` (used after a CAPTCHA: stop, do not retry)."""
        self._stopped = error

    async def load(self, url: str) -> LoadedPage:
        if self._stopped is not None:
            raise self._stopped
        return await (await self.open()).load(url)

    async def read(self, url: str) -> LoadedPage:
        """The server's raw body for ``url`` (HTML or JSON) with its HTTP status."""
        if self._stopped is not None:
            raise self._stopped
        return await (await self.open()).read(url)

    async def load_more(
        self, url: str, button: str, items: str, clicks: int, pause: float
    ) -> LoadedPage:
        """Load ``url``, then click ``button`` up to ``clicks`` times, ``pause`` seconds before
        each click, while each click adds ``items``; the page as it is at the end."""
        if self._stopped is not None:
            raise self._stopped
        return await (await self.open()).load_more(url, button, items, clicks, pause)

    async def show(self, url: str) -> None:
        """Open ``url`` in a tab that stays open for the user (used by ``login``)."""
        await (await self.open()).show(url)

    async def close(self) -> None:
        """Disconnect; the browser itself stays open."""
        async with self._lock:
            handle, self._handle = self._handle, None
        if handle is not None:
            await handle.close()
