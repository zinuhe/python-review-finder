"""Reddit review source.

Reddit has no review API, so this source searches the public JSON listing
(``/r/<sub>/search.json?q=...&restrict_sr=1``, or ``/search.json`` for the USA circle, which has no
dedicated subreddits), reads the comments of the top threads (``/comments/<id>.json``) and keeps
the comments that mention the brand or a distinctive model token. Reddit rate-limits anonymous
clients hard, so requests are spaced by ``min_delay`` and a 429 (or any HTTP error) becomes a
``SourceError`` so the run records the source as unavailable.

Note: the fixtures in tests/fixtures/reddit_*.json follow Reddit's documented listing shape; the
unauthenticated endpoint answered 403 when the fixtures were prepared, so they are hand-built.
"""

import asyncio
import re
from collections.abc import Awaitable, Callable, Iterator, Mapping
from datetime import UTC, date, datetime

import httpx

from app.errors import SourceError
from app.models import Circle, Product, Review
from app.sources.base import ReviewSource

_BASE = "https://www.reddit.com"
_USER_AGENT = "python-review-finder/0.1 (personal research tool)"
_SYMBOLS = re.compile(r"[®™©]")
_MODEL_WORDS = 3
_SKIPPED_AUTHORS = frozenset({"[deleted]", "[removed]", "AutoModerator"})
_SKIPPED_BODIES = frozenset({"[deleted]", "[removed]"})

Sleep = Callable[[float], Awaitable[None]]


def _words(product: Product) -> list[str]:
    title = _SYMBOLS.sub("", product.title)
    if product.brand:
        title = re.sub(re.escape(product.brand), " ", title, flags=re.IGNORECASE)
    return title.split()[:_MODEL_WORDS]


def _build_query(product: Product) -> str:
    """Brand plus the first few words of the title (symbols and the brand name stripped)."""
    parts = ([product.brand] if product.brand else []) + _words(product)
    return " ".join(parts)


def _relevance_pattern(product: Product) -> re.Pattern[str]:
    """Brand or a distinctive model token (letters and digits, like "E2"); case-insensitive."""
    words = _words(product)
    tokens = [w for w in words if re.search(r"[a-z]", w, re.I) and re.search(r"\d", w)]
    if product.brand:
        tokens.append(product.brand)
    elif not tokens:
        tokens = [w for w in words if len(w) >= 4]
    if not tokens:
        return re.compile(r"(?!)")
    alternatives = "|".join(re.escape(t) for t in tokens)
    return re.compile(rf"(?<!\w)(?:{alternatives})(?!\w)", re.IGNORECASE)


def _day(stamp: object) -> date | None:
    if not isinstance(stamp, int | float):
        return None
    return datetime.fromtimestamp(stamp, tz=UTC).date()


def _children(listing: object) -> list[dict[str, object]]:
    data = listing.get("data") if isinstance(listing, dict) else None
    children = data.get("children") if isinstance(data, dict) else None
    if not isinstance(children, list):
        return []
    return [c for c in children if isinstance(c, dict)]


def _walk(children: list[dict[str, object]]) -> Iterator[dict[str, object]]:
    """Yield every ``t1`` comment's data, descending into replies."""
    for child in children:
        data = child.get("data")
        if child.get("kind") != "t1" or not isinstance(data, dict):
            continue
        yield data
        yield from _walk(_children(data.get("replies")))


class RedditSource(ReviewSource):
    name = "reddit"
    is_store = False

    def __init__(
        self,
        client: httpx.AsyncClient,
        subreddits_by_circle: Mapping[Circle, list[str]],
        min_delay: float = 1.0,
        max_threads: int = 5,
        sleep: Sleep = asyncio.sleep,
    ) -> None:
        self._client = client
        self._subreddits = subreddits_by_circle
        self._min_delay = min_delay
        self._max_threads = max_threads
        self._sleep = sleep
        self._requested = False

    def supports(self, product: Product, circle: Circle) -> bool:
        return True

    async def fetch(self, product: Product, circle: Circle) -> list[Review]:
        query = _build_query(product)
        relevant = _relevance_pattern(product)
        reviews: dict[str, Review] = {}
        for search_path, params in self._searches(circle, query):
            listing = await self._get_json(search_path, params)
            for permalink in self._thread_permalinks(listing):
                thread = await self._get_json(f"{permalink.rstrip('/')}.json", {"limit": 100})
                for review in self._reviews(thread, circle, relevant):
                    reviews.setdefault(review.id, review)
        return list(reviews.values())

    def _searches(self, circle: Circle, query: str) -> list[tuple[str, dict[str, str | int]]]:
        if circle is Circle.USA:
            return [("/search.json", {"q": query, "sort": "relevance", "limit": 25})]
        return [
            (
                f"/r/{sub}/search.json",
                {"q": query, "restrict_sr": 1, "sort": "relevance", "limit": 25},
            )
            for sub in self._subreddits.get(circle, [])
        ]

    def _thread_permalinks(self, listing: object) -> list[str]:
        ranked: list[tuple[int, str]] = []
        for child in _children(listing):
            data = child.get("data")
            if not isinstance(data, dict):
                continue
            permalink = data.get("permalink")
            score = data.get("score")
            if isinstance(permalink, str):
                ranked.append((score if isinstance(score, int) else 0, permalink))
        ranked.sort(key=lambda item: item[0], reverse=True)
        return [link for _, link in ranked[: self._max_threads]]

    def _reviews(self, thread: object, circle: Circle, relevant: re.Pattern[str]) -> list[Review]:
        if not isinstance(thread, list) or len(thread) < 2:
            return []
        found: list[Review] = []
        for data in _walk(_children(thread[1])):
            body = data.get("body")
            author = data.get("author")
            comment_id = data.get("id")
            permalink = data.get("permalink")
            if not (isinstance(body, str) and isinstance(comment_id, str)):
                continue
            text = body.strip()
            if not text or text in _SKIPPED_BODIES or author in _SKIPPED_AUTHORS:
                continue
            if not relevant.search(text):
                continue
            found.append(
                Review(
                    id=f"{self.name}:{comment_id}",
                    source=self.name,
                    circle=circle,
                    rating=None,
                    title=None,
                    body=text,
                    language=None,
                    author_country=None,
                    date=_day(data.get("created_utc")),
                    verified=None,
                    photo_urls=[],
                    url=_BASE + permalink if isinstance(permalink, str) else None,
                )
            )
        return found

    async def _get_json(self, path: str, params: Mapping[str, str | int]) -> object:
        url = _BASE + path
        if self._requested:
            await self._sleep(self._min_delay)
        self._requested = True
        try:
            response = await self._client.get(
                url, params=dict(params), headers={"User-Agent": _USER_AGENT}
            )
            response.raise_for_status()
            return response.json()
        except httpx.HTTPStatusError as error:
            status = error.response.status_code
            raise SourceError(self.name, f"HTTP {status} from {url}") from error
        except (httpx.HTTPError, ValueError) as error:
            raise SourceError(self.name, f"could not read {url}: {error}") from error
