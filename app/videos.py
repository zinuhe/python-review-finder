"""Related videos for the report, from Decodo's YouTube search or YouTube's official API.

Videos are links for the reader, not evidence for the summaries. Both providers search with the
brand and model, then keep only the videos whose title or channel mention the brand or a model
token (the same rule the Reddit sources use), so unrelated "best budget rack" videos are left
out. Pick the provider with ``--video-provider decodo|api`` (default: none).

Decodo: one ``youtube_search`` template request per run, counted against its monthly cap.
Official API: ``search.list`` (100 quota units) plus ``videos.list`` (1 unit) per run, out of the
10 000 units YouTube gives a project each day. The API key travels in the ``x-goog-api-key``
header, never in the URL, so an error message can never carry it.
"""

import json
import re
from abc import ABC, abstractmethod
from collections.abc import Mapping

import httpx
from pydantic import SecretStr

from app.decodo import DecodoClient
from app.errors import SourceError
from app.models import Product, Video
from app.sources.reddit import _build_query, _relevance_pattern, _words

WATCH_URL = "https://www.youtube.com/watch?v="
API_URL = "https://www.googleapis.com/youtube/v3"
_SEARCH_POOL = 25
_COUNT = re.compile(r"([\d][\d.,]*)\s*([KMB])?", re.IGNORECASE)
_SUFFIX = {"K": 1_000, "M": 1_000_000, "B": 1_000_000_000}
_ISO_DURATION = re.compile(r"^PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?$")


class VideoSource(ABC):
    name: str

    @abstractmethod
    async def search(self, product: Product) -> list[Video]:
        """Videos about the product, most relevant first; raises SourceError on failure."""


def video_query(product: Product) -> str:
    return f"{_build_query(product)} review"


def _model_pattern(product: Product) -> re.Pattern[str] | None:
    """The model tokens alone (letters and digits, like "E2"); None when the title has none."""
    tokens = [w for w in _words(product) if re.search(r"[a-z]", w, re.I) and re.search(r"\d", w)]
    if not tokens:
        return None
    alternatives = "|".join(re.escape(t) for t in tokens)
    return re.compile(rf"(?<!\w)(?:{alternatives})(?!\w)", re.IGNORECASE)


def _video_pattern(product: Product) -> re.Pattern[str]:
    """The brand at the start of a word ("EonfitOmni" counts) or a whole model token."""
    parts: list[str] = []
    if product.brand:
        parts.append(rf"(?<!\w){re.escape(product.brand)}")
    model = _model_pattern(product)
    if model is not None:
        parts.append(model.pattern)
    if not parts:
        return _relevance_pattern(product)
    return re.compile("|".join(parts), re.IGNORECASE)


def _relevant(product: Product, videos: list[Video], limit: int) -> list[Video]:
    """Videos that mention the brand or a model token, those naming the model first.

    A brand alone also matches the brand's other products (an "E5" video for an "E2" search), so
    those come after the ones that name the model, in the order the search gave them.
    """
    pattern = _video_pattern(product)
    model = _model_pattern(product)
    texts = {v.id: f"{v.title} {v.channel}" for v in videos}
    matches = [v for v in videos if pattern.search(texts[v.id])]
    if model is not None:
        matches.sort(key=lambda v: model.search(texts[v.id]) is None)
    return matches[:limit]


def parse_view_count(text: str | None) -> int | None:
    """``"14,282 views"`` -> 14282; ``"1.2M views"`` -> 1200000; None when there is no number."""
    match = _COUNT.search(text or "")
    if match is None:
        return None
    number, suffix = match.group(1), (match.group(2) or "").upper()
    if suffix:
        try:
            return int(float(number.replace(",", "")) * _SUFFIX[suffix])
        except ValueError:
            return None
    digits = re.sub(r"\D", "", number)
    return int(digits) if digits else None


def _runs(node: object) -> str:
    runs = node.get("runs") if isinstance(node, dict) else None
    if not isinstance(runs, list):
        return ""
    return "".join(r.get("text", "") for r in runs if isinstance(r, dict))


def _simple(node: object) -> str | None:
    text = node.get("simpleText") if isinstance(node, dict) else None
    return text if isinstance(text, str) and text else None


def parse_decodo_search(content: object) -> list[Video]:
    """Videos from Decodo's ``youtube_search`` content (a list, or a JSON string of it)."""
    if isinstance(content, str):
        try:
            content = json.loads(content)
        except ValueError:
            return []
    if not isinstance(content, list):
        return []
    videos: list[Video] = []
    for item in content:
        if not isinstance(item, dict) or not isinstance(item.get("videoId"), str):
            continue
        title = _runs(item.get("title"))
        if not title:
            continue
        channel = _runs(item.get("longBylineText")) or _runs(item.get("ownerText"))
        videos.append(
            Video(
                id=item["videoId"],
                title=title,
                channel=channel or "?",
                url=WATCH_URL + item["videoId"],
                published=_simple(item.get("publishedTimeText")),
                views=parse_view_count(_simple(item.get("viewCountText"))),
                duration=_simple(item.get("lengthText")),
            )
        )
    return videos


class DecodoVideoSource(VideoSource):
    name = "youtube-decodo"

    def __init__(self, decodo: DecodoClient, max_videos: int = 8) -> None:
        self._decodo = decodo
        self._max = max_videos

    async def search(self, product: Product) -> list[Video]:
        content = await self._decodo.scrape(
            {"target": "youtube_search", "query": video_query(product)}
        )
        return _relevant(product, parse_decodo_search(content), self._max)


def format_duration(iso: str | None) -> str | None:
    """``"PT17M37S"`` -> ``"17:37"``; ``"PT1H2M3S"`` -> ``"1:02:03"``; None if unreadable."""
    match = _ISO_DURATION.match(iso or "")
    if match is None or not any(match.groups()):
        return None
    hours, minutes, seconds = (int(g or 0) for g in match.groups())
    if hours:
        return f"{hours}:{minutes:02d}:{seconds:02d}"
    return f"{minutes}:{seconds:02d}"


def _api_reason(response: httpx.Response) -> str:
    """The machine reason in a Google API error body ("quotaExceeded"), never the key."""
    try:
        errors = response.json()["error"]["errors"]
        reason = errors[0]["reason"]
    except ValueError, KeyError, IndexError, TypeError:
        return ""
    return f": {reason}" if isinstance(reason, str) else ""


class YoutubeApiSource(VideoSource):
    name = "youtube-api"

    def __init__(
        self, client: httpx.AsyncClient, key: SecretStr | None, max_videos: int = 8
    ) -> None:
        self._client = client
        self._key = key
        self._max = max_videos

    async def search(self, product: Product) -> list[Video]:
        if self._key is None:
            raise SourceError(self.name, "no key: set REVIEW_FINDER_YOUTUBE_API_KEY (see README)")
        found = await self._get(
            "search",
            {
                "part": "snippet",
                "type": "video",
                "q": video_query(product),
                "maxResults": _SEARCH_POOL,
            },
        )
        candidates = _relevant(product, self._candidates(found), self._max)
        if not candidates:
            return []
        details = await self._get(
            "videos",
            {"part": "statistics,contentDetails", "id": ",".join(v.id for v in candidates)},
        )
        extra = self._details(details)
        return [v.model_copy(update=extra[v.id]) if v.id in extra else v for v in candidates]

    async def _get(self, path: str, params: Mapping[str, str | int]) -> object:
        assert self._key is not None
        try:
            response = await self._client.get(
                f"{API_URL}/{path}",
                params=dict(params),
                headers={"x-goog-api-key": self._key.get_secret_value()},
            )
            response.raise_for_status()
            return response.json()
        except httpx.HTTPStatusError as error:
            code = error.response.status_code
            raise SourceError(self.name, f"HTTP {code}{_api_reason(error.response)}") from error
        except (httpx.HTTPError, ValueError) as error:
            raise SourceError(self.name, f"request failed: {type(error).__name__}") from error

    def _candidates(self, data: object) -> list[Video]:
        items = data.get("items") if isinstance(data, dict) else None
        videos: list[Video] = []
        for item in items if isinstance(items, list) else []:
            ident = item.get("id", {}).get("videoId") if isinstance(item, dict) else None
            snippet = item.get("snippet") if isinstance(item, dict) else None
            if not isinstance(ident, str) or not isinstance(snippet, dict):
                continue
            title, channel = snippet.get("title"), snippet.get("channelTitle")
            if not isinstance(title, str) or not title:
                continue
            published = snippet.get("publishedAt")
            videos.append(
                Video(
                    id=ident,
                    title=title,
                    channel=channel if isinstance(channel, str) and channel else "?",
                    url=WATCH_URL + ident,
                    published=published[:10] if isinstance(published, str) else None,
                )
            )
        return videos

    def _details(self, data: object) -> dict[str, dict[str, object]]:
        items = data.get("items") if isinstance(data, dict) else None
        extra: dict[str, dict[str, object]] = {}
        for item in items if isinstance(items, list) else []:
            if not isinstance(item, dict) or not isinstance(item.get("id"), str):
                continue
            stats = item.get("statistics")
            views = stats.get("viewCount") if isinstance(stats, dict) else None
            content = item.get("contentDetails")
            duration = content.get("duration") if isinstance(content, dict) else None
            extra[item["id"]] = {
                "views": int(views) if isinstance(views, str) and views.isdigit() else None,
                "duration": format_duration(duration if isinstance(duration, str) else None),
            }
        return extra
