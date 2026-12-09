"""Reddit review source that reads rendered pages through Decodo.

Reddit blocks anonymous clients and answers Decodo's JSON requests with a failed task, but the
rendered search page and thread pages load. The search page lists the threads (links marked
``data-testid="post-title"``); each thread page holds ``<shreddit-comment>`` elements, nested
for replies, each with a ``<div slot="comment">`` body. Only the comments loaded in the first
page are read (long threads load the rest on scroll). Reddit changes this markup without notice:
when no thread or comment parses, the source reports an error instead of an empty result.

Every request goes through ``DecodoClient``, which counts them against the monthly cap. Reddit's
terms forbid automated access; the choice to use this source is explicit (``--reddit-provider
decodo``) and never the default.
"""

import re
from collections.abc import Mapping
from datetime import date, datetime
from html.parser import HTMLParser
from urllib.parse import quote_plus

from app.decodo import DecodoClient
from app.errors import SourceError
from app.models import Circle, Product, Review
from app.sources.base import ReviewSource
from app.sources.reddit import (
    _BASE,
    _SKIPPED_AUTHORS,
    _SKIPPED_BODIES,
    _build_query,
    _relevance_pattern,
)

_THREAD_LINK = re.compile(r'data-testid="post-title"\s+href="(/r/[^"/]+/comments/[^"]+)"')


def thread_links(html: str) -> list[str]:
    """Thread paths in the order the search page lists them, without repeats."""
    return list(dict.fromkeys(_THREAD_LINK.findall(html)))


class _Comment:
    def __init__(self, attrs: dict[str, str | None]) -> None:
        self.id = (attrs.get("thingid") or "").removeprefix("t1_")
        self.author = attrs.get("author") or ""
        self.permalink = attrs.get("permalink") or ""
        self.created = attrs.get("created") or ""
        self.parts: list[str] = []


class _CommentParser(HTMLParser):
    """Collects each ``shreddit-comment`` with the text of its own ``slot="comment"`` div."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.comments: list[_Comment] = []
        self._current: _Comment | None = None
        self._body: _Comment | None = None
        self._depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if tag == "shreddit-comment":
            self._current = _Comment(values)
            self.comments.append(self._current)
        elif self._body is not None:
            if tag == "div":
                self._depth += 1
            elif tag in ("p", "br"):
                self._body.parts.append("\n")
        elif tag == "div" and values.get("slot") == "comment" and self._current is not None:
            self._body = self._current
            self._depth = 1

    def handle_endtag(self, tag: str) -> None:
        if tag == "div" and self._body is not None:
            self._depth -= 1
            if self._depth == 0:
                self._body = None

    def handle_data(self, data: str) -> None:
        if self._body is not None:
            self._body.parts.append(data)


def parse_comments(html: str) -> list[_Comment]:
    parser = _CommentParser()
    parser.feed(html)
    parser.close()
    return parser.comments


def _text(comment: _Comment) -> str:
    lines = (" ".join(line.split()) for line in "".join(comment.parts).split("\n"))
    return "\n".join(line for line in lines if line)


def _day(stamp: str) -> date | None:
    try:
        return datetime.fromisoformat(stamp).date()
    except ValueError:
        return None


class RedditDecodoSource(ReviewSource):
    name = "reddit-decodo"
    is_store = False

    def __init__(
        self,
        decodo: DecodoClient,
        subreddits_by_circle: Mapping[Circle, list[str]],
        max_threads: int = 5,
    ) -> None:
        self._decodo = decodo
        self._subreddits = subreddits_by_circle
        self._max_threads = max_threads

    def supports(self, product: Product, circle: Circle) -> bool:
        return True

    def _search_urls(self, circle: Circle, query: str) -> list[str]:
        q = quote_plus(query)
        if circle is Circle.USA:
            return [f"{_BASE}/search/?q={q}"]
        return [
            f"{_BASE}/r/{sub}/search/?q={q}&restrict_sr=1"
            for sub in self._subreddits.get(circle, [])
        ]

    async def fetch(self, product: Product, circle: Circle) -> list[Review]:
        query = _build_query(product)
        relevant = _relevance_pattern(product)
        paths: list[str] = []
        for url in self._search_urls(circle, query):
            for path in thread_links(await self._decodo.render(url)):
                if path not in paths:
                    paths.append(path)
        reviews: dict[str, Review] = {}
        failures: list[SourceError] = []
        parsed = 0
        for path in paths[: self._max_threads]:
            try:
                html = await self._decodo.render(_BASE + path)
            except SourceError as error:
                failures.append(error)
                continue
            parsed += len(parse_comments(html))
            for review in self._reviews(html, circle, relevant):
                reviews.setdefault(review.id, review)
        if failures and not reviews:
            raise failures[0]
        if paths and not failures and parsed == 0:
            raise SourceError(self.name, "no comments found in the thread pages; markup changed?")
        return list(reviews.values())

    def _reviews(self, html: str, circle: Circle, relevant: re.Pattern[str]) -> list[Review]:
        found: list[Review] = []
        for comment in parse_comments(html):
            text = _text(comment)
            if not comment.id or not text or text in _SKIPPED_BODIES:
                continue
            if comment.author in _SKIPPED_AUTHORS or not relevant.search(text):
                continue
            found.append(
                Review(
                    id=f"{self.name}:{comment.id}",
                    source=self.name,
                    circle=circle,
                    rating=None,
                    title=None,
                    body=text,
                    language=None,
                    author_country=None,
                    date=_day(comment.created),
                    verified=None,
                    photo_urls=[],
                    url=_BASE + comment.permalink if comment.permalink else None,
                )
            )
        return found
