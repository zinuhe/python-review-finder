import asyncio
import logging
import os
from pathlib import Path
from typing import Annotated, Protocol

import httpx
import typer

from app.browser import DedicatedBrowser
from app.cache import FileCache, product_key
from app.config import RedditProvider, Settings, VideoProvider, get_settings
from app.decodo import DecodoClient, DecodoUsage
from app.errors import ReviewFinderError
from app.html_report import HtmlReport
from app.models import Circle, Product, Report, Review
from app.orchestrator import ReviewFinder, is_model_failure
from app.product import ProductIdentifier
from app.report import MarkdownReport
from app.sources.amazon import AmazonSource, Market
from app.sources.base import ReviewSource
from app.sources.judgeme import JudgeMeSource
from app.sources.okendo import OkendoSource
from app.sources.reddit import RedditSource
from app.sources.reddit_decodo import RedditDecodoSource
from app.sources.registry import SourceRegistry
from app.sources.stamped import StampedSource
from app.sources.yotpo import YotpoSource
from app.summarizer import Summarizer, ollama_hint
from app.videos import DecodoVideoSource, VideoSource, YoutubeApiSource

HTTP_TIMEOUT = 20.0

# pydantic-ai prints an observability banner on the first model call; it is noise here.
os.environ.setdefault("PYDANTIC_AI_NO_BANNER", "1")

# Typer builds the CLI from type hints: each parameter becomes an argument or an option.
app = typer.Typer(
    help="Collect product reviews in widening circles and summarize them in Spanish.",
    no_args_is_help=True,
    add_completion=False,
)


class Finder(Protocol):
    async def preflight(self) -> None: ...

    async def run(
        self, url: str, use_cache: bool = True
    ) -> tuple[Report, dict[Circle, dict[str, Review]]]: ...


class Identifier(Protocol):
    async def identify(self, url: str) -> Product: ...


class BrowserSession(Protocol):
    """What the CLI needs from DedicatedBrowser (tests pass a fake)."""

    async def show(self, url: str) -> None: ...

    async def close(self) -> None: ...


def build_session(settings: Settings) -> DedicatedBrowser:
    """The dedicated browser, opened lazily on the first Amazon page."""
    return DedicatedBrowser(settings)


def build_reddit_source(settings: Settings, client: httpx.AsyncClient) -> ReviewSource:
    """The Reddit reader the settings pick (``reddit_provider``): both read the same circles."""
    subreddits = {
        Circle.QUEBEC: settings.quebec_subreddits,
        Circle.CANADA: settings.canada_subreddits,
        Circle.USA: [],
    }
    if settings.reddit_provider is RedditProvider.DECODO:
        usage = DecodoUsage(settings.decodo_usage_path, settings.decodo_monthly_cap)
        decodo = DecodoClient(client, settings.decodo_key, usage, geo=settings.decodo_geo)
        return RedditDecodoSource(decodo, subreddits)
    return RedditSource(client, subreddits)


def build_video_source(settings: Settings, client: httpx.AsyncClient) -> VideoSource | None:
    """The related-videos provider the settings pick (``video_provider``); None when off."""
    if settings.video_provider is VideoProvider.DECODO:
        usage = DecodoUsage(settings.decodo_usage_path, settings.decodo_monthly_cap)
        decodo = DecodoClient(client, settings.decodo_key, usage, geo=settings.decodo_geo)
        return DecodoVideoSource(decodo, settings.youtube_max_videos)
    if settings.video_provider is VideoProvider.API:
        return YoutubeApiSource(client, settings.youtube_api_key, settings.youtube_max_videos)
    return None


def missing_key(settings: Settings) -> str | None:
    """A message when the providers the settings pick need a key that is not set."""
    needs_decodo = (
        settings.reddit_provider is RedditProvider.DECODO
        or settings.video_provider is VideoProvider.DECODO
    )
    if needs_decodo and settings.decodo_key is None:
        return "The decodo provider needs REVIEW_FINDER_DECODO_KEY (see .env.example)."
    if settings.video_provider is VideoProvider.API and settings.youtube_api_key is None:
        return "The api video provider needs REVIEW_FINDER_YOUTUBE_API_KEY (see .env.example)."
    return None


def build_sources(
    settings: Settings, client: httpx.AsyncClient, session: DedicatedBrowser | None = None
) -> list[ReviewSource]:
    """The registered sources. Reddit's USA circle has no subreddits: it searches all of Reddit.

    Both Amazon markets share one browser session; if the browser cannot start they are unavailable.
    """
    browser = session or build_session(settings)
    return [
        JudgeMeSource(client, pages=browser),
        OkendoSource(client),
        YotpoSource(client),
        StampedSource(client),
        build_reddit_source(settings, client),
        AmazonSource(browser, Market.CA),
        AmazonSource(browser, Market.COM),
    ]


def build_identifier(
    client: httpx.AsyncClient, session: DedicatedBrowser | None = None
) -> Identifier:
    return ProductIdentifier(client, pages=session)


def build_finder(
    settings: Settings, client: httpx.AsyncClient, session: DedicatedBrowser | None = None
) -> Finder:
    """Composition root: the only place where the real components are wired together."""
    browser = session or build_session(settings)
    return ReviewFinder(
        ProductIdentifier(client, pages=browser),
        SourceRegistry(build_sources(settings, client, browser)),
        FileCache(settings.cache_dir),
        Summarizer(settings, client=client),
        videos=build_video_source(settings, client),
    )


def new_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=HTTP_TIMEOUT, follow_redirects=True)


def fail(message: str) -> typer.Exit:
    typer.secho(message, fg=typer.colors.RED, err=True)
    return typer.Exit(code=1)


def check_output_path(path: Path) -> None:
    """Fail early (before the slow run) if the report cannot be written there."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        raise fail(f"Cannot use --out {path}: {error}") from error
    if path.is_dir() or not os.access(path.parent, os.W_OK):
        raise fail(f"Cannot write the report to {path}: not a writable file path.")


@app.callback()
def main(
    verbose: Annotated[bool, typer.Option("--verbose", help="Log progress (INFO).")] = False,
) -> None:
    logging.basicConfig(level=logging.INFO if verbose else logging.WARNING)


async def _run(
    settings: Settings, url: str, use_cache: bool
) -> tuple[Report, dict[Circle, dict[str, Review]]]:
    session = build_session(settings)
    try:
        async with new_client() as client:
            finder = build_finder(settings, client, session)
            await finder.preflight()  # fail fast, before any source is queried
            return await finder.run(url, use_cache=use_cache)
    finally:
        await session.close()  # disconnects; the dedicated browser stays open


def every_summary_failed(report: Report) -> bool:
    """True when at least one circle had reviews and none of those could be summarized."""
    with_reviews = [s for s in report.summaries if s.evidence_count > 0]
    return bool(with_reviews) and all(s.summary_failed for s in with_reviews)


async def _identify(url: str) -> Product:
    session = build_session(get_settings())
    try:
        async with new_client() as client:
            return await build_identifier(client, session).identify(url)
    finally:
        await session.close()


@app.command("run")
def run_command(
    url: Annotated[str, typer.Argument(help="Product page URL.")],
    out: Annotated[
        Path | None,
        typer.Option(
            "--out",
            "-o",
            help="Report file. Default: ./report-<product key>.md; the HTML page goes next to "
            "it with the .html extension.",
        ),
    ] = None,
    no_cache: Annotated[bool, typer.Option("--no-cache", help="Ignore cached reviews.")] = False,
    reddit_provider: Annotated[
        RedditProvider | None,
        typer.Option(
            "--reddit-provider",
            help="How to read Reddit: native (default, public JSON) or decodo (rendered pages "
            "through Decodo; needs REVIEW_FINDER_DECODO_KEY).",
        ),
    ] = None,
    video_provider: Annotated[
        VideoProvider | None,
        typer.Option(
            "--video-provider",
            help="Related YouTube videos: off (default), decodo (needs REVIEW_FINDER_DECODO_KEY) "
            "or api (YouTube Data API; needs REVIEW_FINDER_YOUTUBE_API_KEY).",
        ),
    ] = None,
) -> None:
    """Collect the reviews, summarize them and write the report (Markdown and HTML page)."""
    if out is not None:
        check_output_path(out)
    settings = get_settings()
    if reddit_provider is not None:
        settings = settings.model_copy(update={"reddit_provider": reddit_provider})
    if video_provider is not None:
        settings = settings.model_copy(update={"video_provider": video_provider})
    if message := missing_key(settings):
        raise fail(message)
    try:
        report, reviews = asyncio.run(_run(settings, url, use_cache=not no_cache))
    except ReviewFinderError as error:
        raise fail(str(error)) from error
    path = out or Path(f"report-{product_key(report.product)}.md")
    page = path.with_suffix(".html")
    try:
        path.write_text(MarkdownReport().render(report, reviews), encoding="utf-8")
        page.write_text(HtmlReport().render(report, reviews), encoding="utf-8")
    except OSError as error:
        raise fail(f"Could not write the report to {path}: {error}") from error
    typer.echo(f"Report written to {path}")
    typer.echo(f"Page written to {page}")
    sources = [u for u in report.unavailable if not is_model_failure(u)]
    model_steps = [u for u in report.unavailable if is_model_failure(u)]
    if sources:
        typer.echo(f"{len(sources)} source(s) unavailable: " + "; ".join(sources))
    else:
        typer.echo("All sources available.")
    if model_steps:
        typer.echo(f"{len(model_steps)} model step(s) failed: " + "; ".join(model_steps))
    if every_summary_failed(report):
        typer.secho(
            f"No circle could be summarized. {ollama_hint(settings.model_name)}",
            fg=typer.colors.RED,
            err=True,
        )
        raise typer.Exit(code=2)


@app.command("identify")
def identify_command(url: Annotated[str, typer.Argument(help="Product page URL.")]) -> None:
    """Identify the product only (no reviews, no model)."""
    try:
        product = asyncio.run(_identify(url))
    except ReviewFinderError as error:
        raise fail(str(error)) from error
    typer.echo(f"Title: {product.title}")
    typer.echo(f"Brand: {product.brand or '-'}")
    typer.echo(f"Identified by: {product.identified_by}")
    for key, value in product.identifiers.items():
        typer.echo(f"  {key}: {value}")


def _circles(source: ReviewSource) -> list[str]:
    """Circles the source can serve in general: probed with a Canadian and a non-Canadian URL."""
    probes = [
        Product(url=url, title="probe", brand=None, identifiers={}, identified_by="title")
        for url in ("https://shop.example.ca/products/x", "https://shop.example.com/products/x")
    ]
    return [
        circle.value for circle in Circle if any(source.supports(probe, circle) for probe in probes)
    ]


def sign_in_url(market: Market) -> str:
    """Amazon's "Your Account" page: it sends a signed-out visitor to the sign-in form."""
    return f"https://www.amazon.{market.value}/gp/css/homepage.html"


async def _login(session: BrowserSession, market: Market) -> None:
    try:
        await session.show(sign_in_url(market))
    finally:
        await session.close()


@app.command("login")
def login_command(
    market: Annotated[
        Market, typer.Option("--market", help="Amazon market: ca (amazon.ca) or com (amazon.com).")
    ] = Market.CA,
) -> None:
    """Open Amazon's sign-in page in the dedicated browser so you can sign in by hand."""
    settings = get_settings()
    try:
        asyncio.run(_login(build_session(settings), market))
    except ReviewFinderError as error:
        raise fail(str(error)) from error
    typer.echo(
        f"The dedicated browser is open on amazon.{market.value} with the dedicated profile "
        f"({settings.browser_profile_dir}).\n"
        "Sign in there by hand, including any 2FA step. review-finder never types or stores "
        "your password, codes or cookies; they stay in that browser profile.\n"
        "Leave the window open (closing it is fine too: the next run starts it again), "
        "then run `review-finder run <url>`."
    )


@app.command("decodo-usage")
def decodo_usage_command() -> None:
    """Show this month's Decodo requests counted here (the Decodo dashboard is the authority)."""
    settings = get_settings()
    status = DecodoUsage(settings.decodo_usage_path, settings.decodo_monthly_cap).status()
    typer.echo(f"Month: {status.month}")
    typer.echo(f"Requests billed: {status.billed} of {status.cap} ({status.remaining} left)")
    typer.echo(f"Tasks that failed (not billed): {status.failed}")
    typer.echo("Local count only: check the Decodo dashboard for the real figure.")


@app.command("web")
def web_command(
    port: Annotated[int, typer.Option("--port", help="Local port for the page.")] = 8765,
) -> None:
    """Serve a small local page to paste a product link and pick options (127.0.0.1 only)."""
    from app.webui import serve

    typer.echo(f"Open http://127.0.0.1:{port} (Ctrl+C to stop)")
    try:
        serve(port)
    except OSError as error:
        raise fail(f"Could not listen on port {port}: {error}") from error
    except KeyboardInterrupt:
        typer.echo("Stopped.")


@app.command("sources")
def sources_command() -> None:
    """List the registered sources."""
    client = new_client()
    try:
        for source in build_sources(get_settings(), client):
            kind = "store" if source.is_store else "community"
            typer.echo(f"{source.name}  ({kind})  circles: {', '.join(_circles(source))}")
    finally:
        asyncio.run(client.aclose())


if __name__ == "__main__":
    app()
