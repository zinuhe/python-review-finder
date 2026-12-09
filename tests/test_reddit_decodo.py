import json
from collections.abc import Callable
from datetime import date
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr

from app.decodo import DecodoClient, DecodoUsage
from app.errors import SourceError
from app.models import Circle, Product
from app.sources.reddit_decodo import RedditDecodoSource, parse_comments, thread_links

FIXTURES = Path(__file__).parent / "fixtures"
SEARCH = (FIXTURES / "decodo_reddit_search.html").read_text(encoding="utf-8")
THREAD = (FIXTURES / "decodo_reddit_thread.html").read_text(encoding="utf-8")
SUBS = {Circle.QUEBEC: ["Quebec", "montreal"], Circle.CANADA: ["canada"], Circle.USA: []}


def _product() -> Product:
    return Product(
        url="https://x.ca/p",
        title="Eonfit® E2 power rack",
        brand="Eonfit",
        identifiers={},
        identified_by="title",
    )


def _page(html: str) -> httpx.Response:
    return httpx.Response(200, json={"results": [{"content": html}]})


def _source(
    tmp_path: Path,
    handler: Callable[[httpx.Request], httpx.Response] | None = None,
    max_threads: int = 5,
) -> tuple[RedditDecodoSource, list[str], DecodoUsage]:
    urls: list[str] = []

    def default(request: httpx.Request) -> httpx.Response:
        target = json.loads(request.content)["url"]
        return _page(SEARCH if "/search/" in target else THREAD)

    def wrapped(request: httpx.Request) -> httpx.Response:
        urls.append(json.loads(request.content)["url"])
        return (handler or default)(request)

    usage = DecodoUsage(tmp_path / "usage.json", 100, today=lambda: date(2026, 12, 9))
    http = httpx.AsyncClient(transport=httpx.MockTransport(wrapped))
    decodo = DecodoClient(http, SecretStr("k"), usage)
    return RedditDecodoSource(decodo, SUBS, max_threads=max_threads), urls, usage


def test_thread_links_keep_search_order_without_repeats() -> None:
    assert thread_links(SEARCH) == [
        "/r/GarageGym/comments/1uo98p3/need_help_deciding_eonfit_or/",
        "/r/GarageGym/comments/1s04w44/pros_and_cons_eonfit_e5_smith_machine/",
        "/r/homegym/comments/1y2zfwv/eonfitomni_e3_20_smith_machine/",
    ]


def test_thread_links_empty_when_the_page_has_no_threads() -> None:
    assert thread_links("<html><body>nothing</body></html>") == []


def test_parse_comments_reads_each_body_once_with_nested_replies() -> None:
    comments = parse_comments(THREAD)
    assert [c.id for c in comments] == ["ow7931c", "ow7a111", "ow7b222", "ow7c333"]
    parent, reply = comments[0], comments[1]
    # the parent's text does not include the reply that sits inside its element
    assert "Halifax" not in "".join(parent.parts)
    assert "Halifax" in "".join(reply.parts)
    assert parent.author == "the_explode_man"
    assert parent.permalink == "/r/GarageGym/comments/1uo98p3/comment/ow7931c/"


async def test_fetch_keeps_relevant_comments_as_reviews(tmp_path: Path) -> None:
    source, _, _ = _source(tmp_path, max_threads=1)
    reviews = await source.fetch(_product(), Circle.CANADA)
    assert [r.id for r in reviews] == ["reddit-decodo:ow7931c", "reddit-decodo:ow7a111"]
    first = reviews[0]
    assert first.source == "reddit-decodo"
    assert first.circle is Circle.CANADA
    assert first.date == date(2026, 7, 8)
    assert first.url == "https://www.reddit.com/r/GarageGym/comments/1uo98p3/comment/ow7931c/"
    assert first.rating is None
    # paragraphs stay apart and spaces collapse
    assert first.body == (
        "I've been loving the Eonfit rack, solid steel and it shipped fast.\n"
        "The holes line up well too."
    )


async def test_fetch_skips_bots_and_comments_that_do_not_mention_the_product(
    tmp_path: Path,
) -> None:
    source, _, _ = _source(tmp_path, max_threads=1)
    bodies = [r.body for r in await source.fetch(_product(), Circle.CANADA)]
    assert not any("bot" in body for body in bodies)  # AutoModerator
    assert not any("Spartaks" in body for body in bodies)  # no brand or model


async def test_fetch_searches_each_subreddit_then_reads_at_most_max_threads(
    tmp_path: Path,
) -> None:
    source, urls, usage = _source(tmp_path, max_threads=2)
    await source.fetch(_product(), Circle.QUEBEC)
    searches = [u for u in urls if "/search/" in u]
    threads = [u for u in urls if "/comments/" in u]
    assert len(searches) == 2
    assert "/r/Quebec/search/" in searches[0] and "restrict_sr=1" in searches[0]
    assert "/r/montreal/search/" in searches[1]
    assert len(threads) == 2  # the same three threads came from both searches, read once
    assert len(set(threads)) == 2
    assert usage.status().billed == 4


async def test_usa_circle_searches_all_of_reddit(tmp_path: Path) -> None:
    source, urls, _ = _source(tmp_path, max_threads=1)
    await source.fetch(_product(), Circle.USA)
    assert urls[0].startswith("https://www.reddit.com/search/?q=")
    assert "restrict_sr" not in urls[0]


async def test_a_failed_thread_is_skipped_when_another_one_works(tmp_path: Path) -> None:
    calls = {"threads": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        target = json.loads(request.content)["url"]
        if "/search/" in target:
            return _page(SEARCH)
        calls["threads"] += 1
        if calls["threads"] == 1:
            return httpx.Response(200, json={"status": "failed", "status_code": 613})
        return _page(THREAD)

    source, _, _ = _source(tmp_path, handler, max_threads=2)
    reviews = await source.fetch(_product(), Circle.CANADA)
    assert [r.id for r in reviews] == ["reddit-decodo:ow7931c", "reddit-decodo:ow7a111"]


async def test_every_thread_failing_makes_the_source_fail(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if "/search/" in json.loads(request.content)["url"]:
            return _page(SEARCH)
        return httpx.Response(200, json={"status": "failed", "status_code": 613})

    source, _, _ = _source(tmp_path, handler, max_threads=2)
    with pytest.raises(SourceError, match="613"):
        await source.fetch(_product(), Circle.CANADA)


async def test_a_failed_search_makes_the_source_fail(tmp_path: Path) -> None:
    source, _, _ = _source(
        tmp_path, lambda r: httpx.Response(200, json={"status": "failed", "status_code": 613})
    )
    with pytest.raises(SourceError, match="613"):
        await source.fetch(_product(), Circle.CANADA)


async def test_threads_without_any_parseable_comment_are_an_error_not_an_empty_result(
    tmp_path: Path,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if "/search/" in json.loads(request.content)["url"]:
            return _page(SEARCH)
        return _page("<html><body>markup changed</body></html>")

    source, _, _ = _source(tmp_path, handler, max_threads=1)
    with pytest.raises(SourceError, match="markup changed"):
        await source.fetch(_product(), Circle.CANADA)


async def test_no_threads_found_is_an_empty_result(tmp_path: Path) -> None:
    source, _, _ = _source(tmp_path, lambda r: _page("<html><body>no results</body></html>"))
    assert await source.fetch(_product(), Circle.CANADA) == []
