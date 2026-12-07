import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.errors import SourceError
from app.models import Circle, Product
from app.sources.reddit import RedditSource, _build_query

FIXTURES = Path(__file__).parent / "fixtures"
SUBS = {
    Circle.QUEBEC: ["Quebec", "montreal"],
    Circle.CANADA: ["canada"],
    Circle.USA: ["homegym"],
}


def _product(title: str = "Eonfit® E2 power rack", brand: str | None = "Eonfit") -> Product:
    return Product(
        url="https://x.ca/p", title=title, brand=brand, identifiers={}, identified_by="title"
    )


def _load(name: str) -> Any:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _source(
    handler: Callable[[httpx.Request], httpx.Response] | None = None,
) -> tuple[RedditSource, list[httpx.Request], list[float]]:
    seen: list[httpx.Request] = []
    sleeps: list[float] = []

    def default(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("search.json"):
            return httpx.Response(200, json=_load("reddit_search.json"))
        return httpx.Response(200, json=_load("reddit_thread.json"))

    def wrapped(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return (handler or default)(request)

    async def sleep(seconds: float) -> None:
        sleeps.append(seconds)

    client = httpx.AsyncClient(transport=httpx.MockTransport(wrapped))
    return RedditSource(client, SUBS, min_delay=1.5, max_threads=1, sleep=sleep), seen, sleeps


def test_query_is_brand_plus_short_model_without_symbols() -> None:
    assert _build_query(_product()) == "Eonfit E2 power rack"
    assert _build_query(_product("EONFIT™ Omni E2 2.0 Power Rack Heavy Duty Edition")) == (
        "Eonfit Omni E2 2.0"
    )


def test_query_without_brand_uses_title_words() -> None:
    assert _build_query(_product("Zeta X1 Bench Pro Max", brand=None)) == "Zeta X1 Bench"


async def test_quebec_queries_only_quebec_subreddits() -> None:
    source, seen, _ = _source()
    await source.fetch(_product(), Circle.QUEBEC)
    searches = [r.url.path for r in seen if r.url.path.endswith("search.json")]
    assert searches == ["/r/Quebec/search.json", "/r/montreal/search.json"]
    assert all(
        r.url.params["restrict_sr"] == "1"
        for r in seen
        if "/r/" in r.url.path and "search" in r.url.path
    )
    assert seen[0].url.params["q"] == "Eonfit E2 power rack"


async def test_usa_searches_all_of_reddit() -> None:
    source, seen, _ = _source()
    await source.fetch(_product(), Circle.USA)
    assert seen[0].url.path == "/search.json"
    assert "restrict_sr" not in seen[0].url.params


async def test_only_relevant_live_comments_become_reviews() -> None:
    source, _, _ = _source()
    reviews = await source.fetch(_product(), Circle.CANADA)
    assert [r.id for r in reviews] == ["reddit:k1", "reddit:k2"]  # nested reply kept
    first = reviews[0]
    assert first.source == "reddit"
    assert first.circle is Circle.CANADA
    assert first.rating is None and first.language is None and first.author_country is None
    assert first.body.startswith("I bought the Eonfit E2")
    assert first.url == (
        "https://www.reddit.com/r/Quebec/comments/1abc23/eonfit_e2_power_rack_review/k1/"
    )
    assert first.date is not None and first.date.isoformat() == "2025-10-10"


async def test_model_token_alone_is_relevant() -> None:
    source, _, _ = _source()
    reviews = await source.fetch(_product(), Circle.CANADA)
    assert "reddit:k6" not in [r.id for r in reviews]  # AutoModerator skipped though it says E2
    thread = _load("reddit_thread.json")
    thread[1]["data"]["children"][1]["data"]["body"] = "the e2 is great"
    source, _, _ = _source(
        lambda r: httpx.Response(
            200, json=_load("reddit_search.json") if "search" in r.url.path else thread
        )
    )
    ids = [r.id for r in await source.fetch(_product(), Circle.CANADA)]
    assert "reddit:k3" in ids


async def test_waits_min_delay_between_requests() -> None:
    source, seen, sleeps = _source()
    await source.fetch(_product(), Circle.QUEBEC)
    assert len(seen) == 4  # 2 searches + 1 thread each (max_threads=1)
    assert sleeps == [1.5, 1.5, 1.5]


async def test_sends_descriptive_user_agent() -> None:
    source, seen, _ = _source()
    await source.fetch(_product(), Circle.CANADA)
    assert "python-review-finder" in seen[0].headers["user-agent"]


@pytest.mark.parametrize("status", [403, 500])
async def test_http_errors_raise_source_error(status: int) -> None:
    source, _, _ = _source(lambda r: httpx.Response(status, text="nope"))
    with pytest.raises(SourceError) as error:
        await source.fetch(_product(), Circle.CANADA)
    assert error.value.source == "reddit"
    assert str(status) in error.value.message


async def test_invalid_json_raises_source_error() -> None:
    source, _, _ = _source(lambda r: httpx.Response(200, text="<html>"))
    with pytest.raises(SourceError):
        await source.fetch(_product(), Circle.CANADA)


def test_supports_every_circle() -> None:
    source, _, _ = _source()
    assert all(source.supports(_product(), c) for c in Circle)


async def test_429_message_is_friendly_with_retry_after() -> None:
    source, seen, _ = _source(lambda r: httpx.Response(429, headers={"Retry-After": "300"}))
    with pytest.raises(SourceError) as error:
        await source.fetch(_product(), Circle.CANADA)
    assert "www.reddit.com is rate-limiting requests; try again in 5 minutes" in error.value.message
    assert len(seen) == 1
