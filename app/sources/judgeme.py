"""Judge.me review source.

Spike findings (2026-12-07, https://www.eonfitfitness.com/en-ca/products/eonfitomni-e2-2-0-power-rack-ca):

* The product page loads Judge.me through ``loader.js`` (Shopify app extension). The widget
  keeps ``Shopify.shop``/``jdgm.SHOP_DOMAIN`` as the store's *public* domain and pages reviews
  with an unauthenticated GET to
  ``https://cdn.judge.me/reviews/reviews_for_widget`` (the widget's ``SPECIAL_CDN_HOST_HTTPS``;
  ``api.judge.me``/``judge.me`` return 404 for it, and ``/api/v1/...`` needs a private token).
* Query: ``url`` and ``shop_domain`` (both the store host, ``www.eonfitfitness.com``; the
  ``*.myshopify.com`` name returns 404), ``platform=shopify``, ``product_id`` (the numeric
  Shopify product id, 9211439743231, found in ``<product url>.json`` as ``product.id``; the
  endpoint 404s without it), ``page`` (1-based) and ``per_page`` (the server caps it at 30).
* Response: JSON ``{"html": "<div class='jdgm-rev-widg__reviews'>...", "total_count": 55,
  "page": "1"}``. The reviews are HTML inside the JSON. A page past the end has an empty
  reviews block, ``total_count`` stays the product's review count.
* Each ``div.jdgm-rev`` carries ``data-review-id`` (uuid), ``data-verified-buyer`` (true/false),
  ``data-review-language`` (empty for every review seen), ``span.jdgm-rev__rating[data-score]``,
  ``time[datetime]`` (ISO UTC), ``strong.jdgm-rev__title``, ``div.jdgm-rev__body`` (paragraphs),
  ``span.jdgm-rev__author``, ``span.jdgm-rev__location`` ("(Canada)": country only, no province
  and sometimes absent), and ``a.jdgm-rev__pic-link[href]`` for each photo (``review-images.
  judgeme.com``). There is no per-review URL, so Review.url is the product page.
* Consequences: language comes from a French-stopword heuristic when Judge.me leaves it empty;
  the Quebec circle keeps French reviews or a Quebec/QC location. Shop host = host of
  ``Product.url``; the Shopify product id costs one extra ``<url>.json`` request.

The fixtures in tests/fixtures/judgeme_page{1,2}.json are real responses trimmed to two reviews
each, with ``total_count`` rewritten to 4 so that pagination ends after page 2.
"""

import html
import re
from datetime import date
from urllib.parse import urlsplit, urlunsplit

import httpx

from app.errors import SourceError
from app.models import Circle, Product, Review
from app.sources.base import ReviewSource

_MAX_PER_PAGE = 30
_WIDGET_URL = "https://cdn.judge.me/reviews/reviews_for_widget"
_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
_REVIEW_SPLIT = re.compile(r"(?=<div class='jdgm-rev )")
_TAG = re.compile(r"<[^>]+>")
# A Canadian Shopify locale as the first path segment: /en-ca/, /fr-ca/, ...
_CA_LOCALE = re.compile(r"^/[a-z]{2}-ca/", re.IGNORECASE)
_QUEBEC = re.compile(r"qu[eé]bec|\bqc\b", re.IGNORECASE)
_WORD = re.compile(r"[a-zà-ÿ'’]+")
_FRENCH_WORDS = frozenset(
    {
        "le",
        "la",
        "les",
        "un",
        "une",
        "des",
        "du",
        "de",
        "et",
        "est",
        "très",
        "pas",
        "pour",
        "que",
        "qui",
        "dans",
        "avec",
        "sur",
        "au",
        "aux",
        "ce",
        "cette",
        "ces",
        "il",
        "elle",
        "ils",
        "je",
        "nous",
        "vous",
        "mais",
        "ou",
        "où",
        "produit",
        "facile",
        "bon",
        "bien",
        "j'ai",
        "c'est",
        "qualité",
        "montage",
        "livraison",
    }
)
_ENGLISH_WORDS = frozenset(
    {
        "the",
        "a",
        "an",
        "and",
        "is",
        "are",
        "was",
        "very",
        "not",
        "for",
        "that",
        "this",
        "with",
        "on",
        "it",
        "of",
        "to",
        "in",
        "but",
        "my",
        "i",
        "we",
        "you",
        "great",
        "good",
        "easy",
        "product",
        "quality",
    }
)


def _first(pattern: str, text: str) -> str | None:
    match = re.search(pattern, text, re.DOTALL)
    return html.unescape(match.group(1)).strip() or None if match else None


def _plain(fragment: str) -> str:
    paragraphs = re.findall(r"<p>(.*?)</p>", fragment, re.DOTALL) or [fragment]
    cleaned = (html.unescape(_TAG.sub("", p)).strip() for p in paragraphs)
    return "\n".join(p for p in cleaned if p)


def _guess_language(text: str) -> str | None:
    """Tiny heuristic: French vs English stopword counts; None when there is no signal."""
    words = [w.replace("’", "'") for w in _WORD.findall(text.lower())]
    french = sum(word in _FRENCH_WORDS for word in words)
    english = sum(word in _ENGLISH_WORDS for word in words)
    if french == english == 0:
        return None
    return "fr" if french > english else "en"


def _rating(score: str | None) -> float | None:
    try:
        return float(score) if score else None
    except ValueError:
        return None


def _day(stamp: str | None) -> date | None:
    try:
        return date.fromisoformat(stamp[:10]) if stamp else None
    except ValueError:
        return None


def _json_url(product_url: str) -> str:
    parts = urlsplit(product_url)
    return urlunsplit((parts.scheme, parts.netloc, parts.path.rstrip("/") + ".json", "", ""))


class JudgeMeSource(ReviewSource):
    name = "judge.me"

    def __init__(self, client: httpx.AsyncClient, per_page: int = 30, max_pages: int = 50) -> None:
        self._client = client
        self._per_page = min(per_page, _MAX_PER_PAGE)
        self._max_pages = max_pages

    def supports(self, product: Product, circle: Circle) -> bool:
        if circle is Circle.USA:
            return False
        parts = urlsplit(product.url)
        host = (parts.hostname or "").lower()
        return host.endswith(".ca") or bool(_CA_LOCALE.search(parts.path + "/"))

    async def fetch(self, product: Product, circle: Circle) -> list[Review]:
        host = urlsplit(product.url).hostname or ""
        product_id = await self._product_id(product.url)
        reviews: list[Review] = []
        total = 0
        seen_blocks = 0
        for page in range(1, self._max_pages + 1):
            payload = await self._get_json(
                _WIDGET_URL,
                {
                    "url": host,
                    "shop_domain": host,
                    "platform": "shopify",
                    "product_id": product_id,
                    "page": page,
                    "per_page": self._per_page,
                },
            )
            fragment = payload.get("html")
            if not isinstance(fragment, str):
                raise SourceError(self.name, "unexpected response: no html field")
            parsed = [
                r
                for chunk in _REVIEW_SPLIT.split(fragment)
                if (r := self._parse(chunk, circle, product.url))
            ]
            count = fragment.count("data-review-id=")
            if count == 0:
                break
            seen_blocks += count
            reviews.extend(parsed)
            total_value = payload.get("total_count")
            total = total_value if isinstance(total_value, int) else 0
            fetched = (page - 1) * self._per_page + count
            if fetched >= total or total == 0:
                break
        if seen_blocks and not reviews:
            # The markup changed under us: failing keeps the empty result out of the cache.
            raise SourceError(self.name, "reviews present but none parsed")
        return [r for r in reviews if circle is not Circle.QUEBEC or self._is_quebec(r)]

    async def _product_id(self, product_url: str) -> str:
        payload = await self._get_json(_json_url(product_url), None)
        product = payload.get("product")
        product_id = product.get("id") if isinstance(product, dict) else None
        if not isinstance(product_id, int):
            raise SourceError(self.name, f"no Shopify product id at {_json_url(product_url)}")
        return str(product_id)

    async def _get_json(self, url: str, params: dict[str, str | int] | None) -> dict[str, object]:
        try:
            response = await self._client.get(
                url, params=params, headers={"User-Agent": _USER_AGENT}, follow_redirects=True
            )
            response.raise_for_status()
            data = response.json()
        except httpx.HTTPStatusError as error:
            status = error.response.status_code
            message = f"HTTP {status} from {url}"
            if status == 404 and url == _WIDGET_URL:
                message += ": the store does not appear to use Judge.me (or the endpoint changed)"
            raise SourceError(self.name, message) from error
        except (httpx.HTTPError, ValueError) as error:
            raise SourceError(self.name, f"could not read {url}: {error}") from error
        if not isinstance(data, dict):
            raise SourceError(self.name, f"unexpected JSON from {url}")
        return data

    def _parse(self, chunk: str, circle: Circle, url: str) -> Review | None:
        review_id = _first(r"data-review-id='([^']*)'", chunk)
        body_match = re.search(r"<div class='jdgm-rev__body'>(.*?)</div>", chunk, re.DOTALL)
        body = _plain(body_match.group(1)) if body_match else ""
        if not review_id or not body:
            return None
        score = _first(r"jdgm-rev__rating'[^>]*data-score='([^']*)'", chunk) or _first(
            r"data-score='([^']*)'", chunk
        )
        stamp = _first(r"<time[^>]*datetime='([^']*)'", chunk)
        verified = _first(r"data-verified-buyer='([^']*)'", chunk)
        location = _first(r"jdgm-rev__location'[^>]*>\s*\((.*?)\)\s*</span>", chunk)
        photos = [
            html.unescape(url)
            for url in re.findall(r"class='jdgm-rev__pic-link[^']*'[^>]*href='([^']*)'", chunk)
        ]
        return Review(
            id=f"{self.name}:{review_id}",
            source=self.name,
            circle=circle,
            rating=_rating(score),
            title=_first(r"<strong class='jdgm-rev__title'>(.*?)</strong>", chunk),
            body=body,
            language=_first(r"data-review-language='([^']*)'", chunk) or _guess_language(body),
            author_country=location,
            date=_day(stamp),
            verified=None if verified is None else verified == "true",
            photo_urls=photos,
            url=url,
        )

    @staticmethod
    def _is_quebec(review: Review) -> bool:
        return (review.language or "").startswith("fr") or bool(
            _QUEBEC.search(review.author_country or "")
        )
