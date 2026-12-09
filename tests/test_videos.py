import json
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from app.cache import FileCache
from app.decodo import DecodoClient, DecodoUsage
from app.errors import SourceError
from app.models import Product, Video
from app.orchestrator import ReviewFinder
from app.sources.registry import SourceRegistry
from app.videos import (
    DecodoVideoSource,
    VideoSource,
    YoutubeApiSource,
    format_duration,
    parse_decodo_search,
    parse_view_count,
    video_query,
)

from .test_orchestrator import FakeIdentifier, FakeSummarizer

FIXTURES = Path(__file__).parent / "fixtures"
SEARCH = json.loads((FIXTURES / "decodo_youtube_search.json").read_text(encoding="utf-8"))
EONFIT = Product(
    url="https://www.eonfitfitness.com/p",
    title="EonfitOmni E2 2.0 Power Rack",
    brand="Eonfit",
    identifiers={},
    identified_by="title",
)
KEY = "yt-secret-key-456"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("14,282 views", 14282),
        ("1 view", 1),
        ("1.2M views", 1_200_000),
        ("57K views", 57_000),
        ("No views", None),
        ("", None),
        (None, None),
    ],
)
def test_parse_view_count(text: str | None, expected: int | None) -> None:
    assert parse_view_count(text) == expected


@pytest.mark.parametrize(
    ("iso", "expected"),
    [
        ("PT17M37S", "17:37"),
        ("PT1H2M3S", "1:02:03"),
        ("PT45S", "0:45"),
        ("P0D", None),
        (None, None),
    ],
)
def test_format_duration(iso: str | None, expected: str | None) -> None:
    assert format_duration(iso) == expected


def test_video_query_uses_brand_and_model_words() -> None:
    assert video_query(EONFIT) == "Eonfit Omni E2 2.0 review"


def test_parse_decodo_search_reads_real_result_rows_and_skips_the_rest() -> None:
    videos = parse_decodo_search(SEARCH)
    assert len(videos) == 8  # the ad row is skipped
    first = videos[0]
    assert first.id == "a5qTBnckL8U"
    assert first.title.startswith("Eonfit E2/E3 Rack")
    assert first.channel == "Weston's Gym Reviews"
    assert first.url == "https://www.youtube.com/watch?v=a5qTBnckL8U"
    assert first.published == "1y ago"
    assert first.views == 14282
    assert first.duration is not None


def test_parse_decodo_search_accepts_a_json_string_and_garbage() -> None:
    assert len(parse_decodo_search(json.dumps(SEARCH))) == 8
    assert parse_decodo_search("not json") == []
    assert parse_decodo_search({"unexpected": 1}) == []
    assert parse_decodo_search(None) == []


def _decodo_source(
    tmp_path: Path,
    handler: Callable[[httpx.Request], httpx.Response] | None = None,
    max_videos: int = 8,
) -> tuple[DecodoVideoSource, list[dict[str, Any]], DecodoUsage]:
    bodies: list[dict[str, Any]] = []

    def default(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"results": [{"content": SEARCH}]})

    def wrapped(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return (handler or default)(request)

    usage = DecodoUsage(tmp_path / "usage.json", 100, today=lambda: date(2026, 12, 9))
    http = httpx.AsyncClient(transport=httpx.MockTransport(wrapped))
    decodo = DecodoClient(http, SecretStr("k"), usage)
    return DecodoVideoSource(decodo, max_videos), bodies, usage


async def test_decodo_source_searches_with_the_youtube_template_and_counts_one_request(
    tmp_path: Path,
) -> None:
    source, bodies, usage = _decodo_source(tmp_path)
    await source.search(EONFIT)
    assert bodies == [{"target": "youtube_search", "query": "Eonfit Omni E2 2.0 review"}]
    assert usage.status().billed == 1


async def test_decodo_source_keeps_only_videos_that_mention_the_brand_or_model(
    tmp_path: Path,
) -> None:
    source, _, _ = _decodo_source(tmp_path)
    titles = [v.title for v in await source.search(EONFIT)]
    assert any("Eonfit E2/E3 Rack" in t for t in titles)
    assert any("EonfitOmni" in t or "E6 is here" in t for t in titles)  # model token or channel
    # generic videos with no brand or model are left out
    assert not any(t.startswith("This Is The Best Budget Squat Rack") for t in titles)
    assert not any(t.startswith("Cheap vs Expensive Squat Racks") for t in titles)


async def test_videos_that_name_the_model_come_before_the_brands_other_products(
    tmp_path: Path,
) -> None:
    source, _, _ = _decodo_source(tmp_path)
    videos = await source.search(EONFIT)
    ids = [v.id for v in videos]
    named = [v.id for v in videos if "E2" in f"{v.title} {v.channel}"]
    assert named and named == ids[: len(named)]  # every "E2" video first
    assert ids.index("a5qTBnckL8U") < ids.index(
        "Jf7-z0v9yKk"
    )  # "EonfitOmni Assembly" is brand-only


async def test_without_a_model_token_the_search_order_is_kept(tmp_path: Path) -> None:
    source, _, _ = _decodo_source(tmp_path)
    plain = Product(
        url="https://x/p",
        title="Eonfit Rack",
        brand="Eonfit",
        identifiers={},
        identified_by="title",
    )
    ids = [v.id for v in await source.search(plain)]
    all_ids = [v.id for v in parse_decodo_search(SEARCH)]
    assert ids == [i for i in all_ids if i in ids]


async def test_decodo_source_stops_at_max_videos(tmp_path: Path) -> None:
    source, _, _ = _decodo_source(tmp_path, max_videos=2)
    assert len(await source.search(EONFIT)) == 2


async def test_decodo_source_failed_task_is_an_error(tmp_path: Path) -> None:
    source, _, usage = _decodo_source(
        tmp_path, lambda r: httpx.Response(200, json={"status": "failed", "status_code": 613})
    )
    with pytest.raises(SourceError, match="613"):
        await source.search(EONFIT)
    assert usage.status().billed == 0


# --- official API ---------------------------------------------------------------------------

API_SEARCH = {
    "items": [
        {
            "id": {"videoId": "aaa"},
            "snippet": {
                "title": "Eonfit E2 rack review",
                "channelTitle": "Gym Guy",
                "publishedAt": "2025-09-26T12:00:00Z",
            },
        },
        {
            "id": {"videoId": "bbb"},
            "snippet": {
                "title": "Best squat racks",
                "channelTitle": "Other",
                "publishedAt": "2025-01-01T00:00:00Z",
            },
        },
        {"id": {"kind": "youtube#channel"}, "snippet": {"title": "Eonfit channel"}},
        {
            "id": {"videoId": "ccc"},
            "snippet": {
                "title": "Assembly",
                "channelTitle": "Eonfit",
                "publishedAt": "2026-01-02T00:00:00Z",
            },
        },
    ]
}
API_VIDEOS = {
    "items": [
        {
            "id": "aaa",
            "statistics": {"viewCount": "14285"},
            "contentDetails": {"duration": "PT17M37S"},
        },
        {"id": "ccc", "statistics": {}, "contentDetails": {"duration": "PT1H2M3S"}},
    ]
}


def _api_source(
    handler: Callable[[httpx.Request], httpx.Response] | None = None,
    key: str | None = KEY,
    max_videos: int = 8,
) -> tuple[YoutubeApiSource, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def default(request: httpx.Request) -> httpx.Response:
        body = API_SEARCH if request.url.path.endswith("/search") else API_VIDEOS
        return httpx.Response(200, json=body)

    def wrapped(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return (handler or default)(request)

    http = httpx.AsyncClient(transport=httpx.MockTransport(wrapped))
    return YoutubeApiSource(http, SecretStr(key) if key else None, max_videos), seen


async def test_api_source_searches_then_adds_views_and_duration() -> None:
    source, seen = _api_source()
    videos = await source.search(EONFIT)
    assert [v.id for v in videos] == [
        "aaa",
        "ccc",
    ]  # "bbb" has no brand or model; the channel row is skipped
    first, second = videos
    assert first.published == "2025-09-26"
    assert first.views == 14285
    assert first.duration == "17:37"
    assert first.url == "https://www.youtube.com/watch?v=aaa"
    assert second.views is None
    assert second.duration == "1:02:03"
    search, details = seen
    assert search.url.path == "/youtube/v3/search"
    assert dict(search.url.params) == {
        "part": "snippet",
        "type": "video",
        "q": "Eonfit Omni E2 2.0 review",
        "maxResults": "25",
    }
    assert details.url.path == "/youtube/v3/videos"
    assert details.url.params["id"] == "aaa,ccc"


async def test_api_source_sends_the_key_in_a_header_never_in_the_url() -> None:
    source, seen = _api_source()
    await source.search(EONFIT)
    for request in seen:
        assert request.headers["x-goog-api-key"] == KEY
        assert KEY not in str(request.url)


async def test_api_source_without_a_key_sends_nothing() -> None:
    source, seen = _api_source(key=None)
    with pytest.raises(SourceError, match="REVIEW_FINDER_YOUTUBE_API_KEY"):
        await source.search(EONFIT)
    assert seen == []


async def test_api_source_skips_the_details_call_when_no_video_is_relevant() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"items": [API_SEARCH["items"][1]]})

    source, seen = _api_source(handler)
    assert await source.search(EONFIT) == []
    assert len(seen) == 1


async def test_api_source_stops_at_max_videos() -> None:
    source, _ = _api_source(max_videos=1)
    assert [v.id for v in await source.search(EONFIT)] == ["aaa"]


async def test_api_errors_name_the_reason_and_never_contain_the_key() -> None:
    def quota(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            403,
            json={
                "error": {
                    "code": 403,
                    "message": f"quota for {KEY}",
                    "errors": [{"reason": "quotaExceeded"}],
                }
            },
        )

    source, _ = _api_source(quota)
    with pytest.raises(SourceError) as error:
        await source.search(EONFIT)
    assert str(error.value) == "youtube-api: HTTP 403: quotaExceeded"
    assert KEY not in str(error.value)

    def broken(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("boom", request=request)

    source, _ = _api_source(broken)
    with pytest.raises(SourceError) as error:
        await source.search(EONFIT)
    assert KEY not in str(error.value)


async def test_api_error_without_a_json_body_still_reports_the_status() -> None:
    source, _ = _api_source(lambda r: httpx.Response(500, text="oops"))
    with pytest.raises(SourceError, match="HTTP 500"):
        await source.search(EONFIT)


# --- in the finder --------------------------------------------------------------------------

VIDEO = Video(
    id="v1", title="Widget review", channel="Chan", url="https://www.youtube.com/watch?v=v1"
)


class FakeVideos(VideoSource):
    name = "youtube-fake"

    def __init__(self, videos: list[Video] | None = None, error: Exception | None = None) -> None:
        self.calls = 0
        self._videos = [VIDEO] if videos is None else videos
        self._error = error

    async def search(self, product: Product) -> list[Video]:
        self.calls += 1
        if self._error:
            raise self._error
        return self._videos


def _finder(tmp_path: Path, videos: VideoSource | None) -> ReviewFinder:
    return ReviewFinder(
        FakeIdentifier(),
        SourceRegistry([]),
        FileCache(tmp_path / "cache"),
        FakeSummarizer(),
        videos=videos,
    )


async def test_finder_puts_the_videos_in_the_report(tmp_path: Path) -> None:
    report, _ = await _finder(tmp_path, FakeVideos()).run("https://shop/p")
    assert report.videos == [VIDEO]


async def test_finder_without_a_video_source_has_no_videos(tmp_path: Path) -> None:
    report, _ = await _finder(tmp_path, None).run("https://shop/p")
    assert report.videos == []
    assert not any("youtube" in item for item in report.unavailable)


async def test_finder_lists_a_failing_video_source_and_goes_on(tmp_path: Path) -> None:
    source = FakeVideos(error=SourceError("youtube-fake", "HTTP 403: quotaExceeded"))
    report, _ = await _finder(tmp_path, source).run("https://shop/p")
    assert report.videos == []
    assert "youtube-fake: HTTP 403: quotaExceeded" in report.unavailable
    assert report.verdict  # the rest of the report is intact


async def test_finder_caches_videos_and_no_cache_asks_again(tmp_path: Path) -> None:
    source = FakeVideos()
    finder = _finder(tmp_path, source)
    await finder.run("https://shop/p")
    await finder.run("https://shop/p")
    assert source.calls == 1
    await finder.run("https://shop/p", use_cache=False)
    assert source.calls == 2


async def test_finder_does_not_cache_an_empty_video_search(tmp_path: Path) -> None:
    source = FakeVideos(videos=[])
    finder = _finder(tmp_path, source)
    await finder.run("https://shop/p")
    await finder.run("https://shop/p")
    assert source.calls == 2
