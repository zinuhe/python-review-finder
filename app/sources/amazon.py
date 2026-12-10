"""Amazon review source (amazon.ca and amazon.com) through the dedicated, signed-in browser.

UNVERIFIED: every selector below was written from Amazon's known review markup
(``data-hook="review"``, ``review-star-rating``, ``review-title``, ``review-body``,
``review-date``, ``avp-badge``, review image tiles; ``#productTitle``/``#bylineInfo`` on the
product page; ``s-search-result`` on search pages; the sign-in form and the robot-check
``validateCaptcha`` form). The fixtures in ``tests/fixtures/amazon_*.html`` are hand-built
from that markup, not saved live pages: no Amazon page was fetched while writing this. Check
each selector in DevTools during the first manual run and fix ``SELECTORS`` if one misses.
Also check the review block's ``id``: it is taken as the review id after dropping a
``customer_review-`` prefix (seen on some layouts) and used in the ``/gp/customer-reviews/``
permalink.

Rules:

* The review page (``/product-reviews/<ASIN>``) needs a signed-in session. A redirect to
  the sign-in page raises ``LoginRequired`` (run ``review-finder login``).
* A robot-check page raises ``CaptchaDetected`` and stops the shared browser session for the
  rest of the run. The tool never solves, waits out or gets around a CAPTCHA.
* Low rate: a pause of ``PAGE_DELAY_SECONDS`` before every page load and before every
  "show more" click, and at most ``max_pages`` batches of reviews per product and market.
  Reviews read for one circle are reused for the next circle of the same market (Quebec and
  Canada both read amazon.ca).
* Pagination (checked on amazon.ca, 2026-12-07): ``?pageNumber=N`` is ignored (page 2 repeats
  page 1). More reviews come from the "Show 10 more reviews" button, which loads them with
  a token through JS, so the browser clicks it (``load_more``) until it disappears.
"""

import asyncio
import json
import re
import unicodedata
from collections.abc import Awaitable, Callable
from datetime import date
from enum import StrEnum
from typing import Protocol
from urllib.parse import quote_plus, urljoin, urlsplit, urlunsplit

from app.browser import LoadedPage
from app.errors import BrowserError, CaptchaDetected, LoginRequired, ReviewFinderError, SourceError
from app.models import Circle, Product, ProductOption, Review, Variant
from app.sources.base import ReviewSource
from app.sources.dom import Node, parse_html
from app.sources.language import guess_language, is_quebec

# Every CSS selector of this module (see app/sources/dom.py for the supported subset).
SELECTORS: dict[str, str] = {
    "review": '[data-hook="review"]',
    "review_rating": '[data-hook="review-star-rating"], [data-hook="cmps-review-star-rating"]',
    "review_title": '[data-hook="review-title"], [data-hook="cmps-review-title"]',
    # Inside the title: the star icon and spacers, whose text is not part of the title.
    "review_title_noise": "i, .a-icon-alt, .a-letter-space",
    "review_body": '[data-hook="review-body"]',
    "review_date": '[data-hook="review-date"]',
    "review_verified": '[data-hook="avp-badge"], [data-hook="avp-badge-linkless"]',
    "review_images": 'img[data-hook="review-image-tile"], .review-image-tile-section img',
    "show_more": '[data-hook="show-more-button"]',
    "product_title": "#productTitle",
    "product_byline": "#bylineInfo",
    "product_asin": 'input#ASIN, input[name="ASIN"]',
    "product_image": "img#landingImage",
    "product_bullets": "#feature-bullets li",
    "product_detail_bullets": "#detailBullets_feature_div li",
    "product_spec_rows": "#productDetails_techSpec_section_1 tr, #productOverview_feature_div tr",
    "product_spec_cells": "th, td",
    "search_result": '[data-component-type="s-search-result"]',
    "search_result_title": "h2",
    "captcha": 'form[action*="validateCaptcha"], input#captchacharacters',
    "sign_in": 'form[name="signIn"], input#ap_email, input#ap_password',
}

PAGE_DELAY_SECONDS = 3.0
DEFAULT_MAX_PAGES = 5


class Market(StrEnum):
    CA = "ca"
    COM = "com"


# The circles each market's own reviews belong to (also those with no country shown).
_HOME_CIRCLES = {
    Market.CA: frozenset({Circle.QUEBEC, Circle.CANADA}),
    Market.COM: frozenset({Circle.USA}),
}
# amazon.ca also shows the reviews written in the United States ("Reviewed in the United
# States"), so it feeds the USA circle too, with those reviews only.
_CIRCLES = {
    Market.CA: frozenset({Circle.QUEBEC, Circle.CANADA, Circle.USA}),
    Market.COM: frozenset({Circle.USA}),
}
# "Reviewed in <country>" values that belong to each circle; other countries are dropped.
_CANADA = frozenset({"canada"})
_UNITED_STATES = frozenset({"united states", "états-unis"})
_COUNTRIES = {Circle.QUEBEC: _CANADA, Circle.CANADA: _CANADA, Circle.USA: _UNITED_STATES}
_REVIEW_ID_PREFIX = "customer_review-"
_AMAZON_HOST = re.compile(r"(?:^|\.)amazon\.(?:ca|com)$")
_ASIN_PATH = re.compile(r"/(?:dp|gp/product)/([A-Z0-9]{10})(?:[/?]|$)")
_SIGN_IN_PATH = re.compile(r"^/ap/(?:signin|mfa|cvf)")
_NUMBER = re.compile(r"\d+(?:[.,]\d+)?")
_ENGLISH_DATE = re.compile(
    r"Reviewed in (?:the )?(?P<country>.+?) on "
    r"(?P<month>[A-Za-z]+) (?P<day>\d{1,2}), (?P<year>\d{4})"
)
_FRENCH_DATE = re.compile(
    r"Comment[ée] (?:aux|au|en|à|dans les|dans le|dans la) (?P<country>.+?) le "
    r"(?P<day>\d{1,2})(?:er)? (?P<month>[^\s\d]+) (?P<year>\d{4})"
)
_MONTHS = {
    name: number
    for number, names in enumerate(
        [
            ("january", "janvier"),
            ("february", "février"),
            ("march", "mars"),
            ("april", "avril"),
            ("may", "mai"),
            ("june", "juin"),
            ("july", "juillet"),
            ("august", "août"),
            ("september", "septembre"),
            ("october", "octobre"),
            ("november", "novembre"),
            ("december", "décembre"),
        ],
        start=1,
    )
    for name in names
}
_BYLINE = re.compile(
    r"^(?:Visit the |Visiter la boutique |Brand\s*:\s*|Marque\s*:\s*)?(?P<brand>.+?)"
    r"(?: Store)?$",
    re.IGNORECASE,
)
_TOKEN = re.compile(r"[a-z0-9]+(?:\.[0-9]+)?")
# Amazon's size suffix before the extension, e.g. "._SY88_." or "._AC_UL320_.": without it
# Amazon serves the original photo.
_PHOTO_SIZE = re.compile(r"\._[A-Za-z0-9_,]+_?\.(?=[a-z]+$)")
# The grey square Amazon shows while a photo loads; the photo's own URL, if any, is in data-src.
_PHOTO_PLACEHOLDER = "/x-locale/common/grey-pixel.gif"


# --- pure helpers ----------------------------------------------------------------------------


def asin_from_url(url: str) -> str | None:
    """The ASIN of an amazon.ca / amazon.com product URL (``/dp/`` or ``/gp/product/``)."""
    parts = urlsplit(url)
    if not _AMAZON_HOST.search((parts.hostname or "").lower()):
        return None
    match = _ASIN_PATH.search(parts.path)
    return match.group(1) if match else None


def product_from_url(url: str) -> Product:
    """Identify an Amazon product from its URL alone (title from the slug before /dp/)."""
    asin = asin_from_url(url)
    path = urlsplit(url).path
    match = _ASIN_PATH.search(path)
    if asin is None or match is None:
        raise ValueError(f"not an Amazon product URL: {url}")
    slug = path[: match.start()].strip("/").rsplit("/", 1)[-1]
    title = slug.replace("-", " ").strip()
    return Product(
        url=url,
        title=title or f"Amazon {asin}",
        brand=None,
        identifiers={"asin": asin},
        identified_by="asin",
    )


_HIRES = re.compile(r'"hiRes"\s*:\s*"(https://[^"]+)"')
# The twister's (variation picker's) data, a JS object literal in a script.
_TWISTER_OBJECT = r'"{}"\s*:\s*(\{{[^{{}}]*\}}|\[[^\[\]]*\])'
_DIRECTION_MARKS = dict.fromkeys(map(ord, "\u200e\u200f"), None)
# Detail bullets shown elsewhere in the report (identifiers, the store's own rating).
_SKIPPED_SPECS = frozenset(
    {"asin", "customer reviews", "best sellers rank", "commentaires client"}
    | {"classement des meilleures ventes", "date first available"}
)


def _clean(text: str) -> str:
    return " ".join(text.translate(_DIRECTION_MARKS).split())


def _twister(html: str, key: str) -> object:
    match = re.search(_TWISTER_OBJECT.format(key), html)
    if not match:
        return None
    try:
        return json.loads(match.group(1))
    except ValueError:
        return None


def _variations(html: str) -> tuple[list[ProductOption], list[Variant]]:
    """Options and variants from the twister data; empty when any piece is missing."""
    values = _twister(html, "variationValues")
    labels = _twister(html, "variationDisplayLabels")
    dimensions = _twister(html, "dimensions")
    by_asin = _twister(html, "dimensionValuesDisplayData")
    if not (isinstance(values, dict) and isinstance(dimensions, list)):
        return [], []
    labels = labels if isinstance(labels, dict) else {}
    options = [
        ProductOption(name=str(labels.get(dim, dim)), values=[str(v) for v in values[dim]])
        for dim in dimensions
        if isinstance(values.get(dim), list) and values[dim]
    ]
    variants = [
        Variant(title=" / ".join(map(str, parts)), sku=asin)
        for asin, parts in (by_asin.items() if isinstance(by_asin, dict) else [])
        if isinstance(parts, list) and parts
    ]
    return options, variants


def _specs(root: Node) -> dict[str, str]:
    specs: dict[str, str] = {}
    pairs: list[tuple[str, str]] = []
    for item in root.select(SELECTORS["product_detail_bullets"]):
        key, sep, value = _clean(item.text()).partition(":")
        if sep:
            pairs.append((key, value))
    for row in root.select(SELECTORS["product_spec_rows"]):
        cells = [_clean(cell.text()) for cell in row.select(SELECTORS["product_spec_cells"])]
        if len(cells) == 2:
            pairs.append((cells[0], cells[1]))
    for key, value in pairs:
        key, value = key.strip(), value.strip()
        if key and value and key.lower() not in _SKIPPED_SPECS:
            specs.setdefault(key, value)
    return specs


def product_details(root: Node, html: str) -> dict[str, object]:
    """Photos, "About this item" bullets, technical details and variants of a product page."""
    images = list(dict.fromkeys(_HIRES.findall(html)))
    landing = root.select_one(SELECTORS["product_image"])
    hires = landing.attrs.get("data-old-hires", "") if landing else ""
    if not images and hires.startswith(("https://", "http://")):
        images = [hires]
    bullets = [
        text for item in root.select(SELECTORS["product_bullets"]) if (text := _clean(item.text()))
    ]
    options, variants = _variations(html)
    return {
        "images": images,
        "description": bullets,
        "specs": _specs(root),
        "options": options,
        "variants": variants,
    }


def parse_product_page(url: str, html: str) -> Product | None:
    """Title, brand and ASIN from a product page; None when the title is missing."""
    root = parse_html(html)
    title_node = root.select_one(SELECTORS["product_title"])
    title = title_node.text() if title_node else ""
    if not title:
        return None
    asin = asin_from_url(url)
    if asin is None and (field := root.select_one(SELECTORS["product_asin"])):
        asin = field.attrs.get("value") or None
    byline = root.select_one(SELECTORS["product_byline"])
    brand = None
    if byline and (match := _BYLINE.match(byline.text())):
        brand = match.group("brand").strip() or None
    return Product(
        url=url,
        title=title,
        brand=brand,
        identifiers={"asin": asin} if asin else {},
        identified_by="asin" if asin else "title",
    ).model_copy(update=product_details(root, html))


def raise_if_blocked(page: LoadedPage, market: str = "ca") -> None:
    """Raise CaptchaDetected on a robot check, LoginRequired on a sign-in page."""
    root = parse_html(page.html)
    if root.select_one(SELECTORS["captcha"]):
        raise CaptchaDetected(
            "Amazon showed a robot check (CAPTCHA); Amazon is stopped for this run. "
            "Nothing tries to get past it: wait, then run again later."
        )
    if _SIGN_IN_PATH.match(urlsplit(page.url).path) or root.select_one(SELECTORS["sign_in"]):
        raise LoginRequired(
            f"Amazon asks to sign in: run `review-finder login --market {market}` and sign in "
            "by hand in the browser window that opens"
        )


def parse_review_date(text: str) -> tuple[date | None, str | None]:
    """Date and country from "Reviewed in Canada on March 3, 2025" (or the French form)."""
    text = unicodedata.normalize("NFC", text)
    match = _ENGLISH_DATE.search(text) or _FRENCH_DATE.search(text)
    if not match:
        return None, None
    country = match.group("country").strip()
    month = _MONTHS.get(match.group("month").lower())
    if month is None:
        return None, country
    try:
        return date(int(match.group("year")), month, int(match.group("day"))), country
    except ValueError:
        return None, country


def _rating(node: Node | None) -> float | None:
    match = _NUMBER.search(node.text()) if node else None
    return float(match.group().replace(",", ".")) if match else None


def _review_id(node: Node, title: Node | None) -> str | None:
    if node_id := node.attrs.get("id"):
        return node_id.removeprefix(_REVIEW_ID_PREFIX) or None
    href = title.attrs.get("href", "") if title else ""
    match = re.search(r"/customer-reviews/([A-Z0-9]+)", href)
    return match.group(1) if match else None


def full_size_photo(url: str) -> str:
    """The original photo behind an Amazon thumbnail URL (the size suffix removed)."""
    parts = urlsplit(url)
    return urlunsplit(parts._replace(path=_PHOTO_SIZE.sub(".", parts.path)))


def _review_photos(node: Node, base_url: str) -> list[str]:
    """The review's photos in full size, without the grey placeholder of a photo still loading."""
    photos: list[str] = []
    for img in node.select(SELECTORS["review_images"]):
        url = img.attrs.get("data-src") or img.attrs.get("src")
        if url and not urlsplit(url).path.endswith(_PHOTO_PLACEHOLDER):
            photos.append(full_size_photo(urljoin(base_url, url)))
    return list(dict.fromkeys(photos))


def parse_reviews(html: str, source: str, base_url: str, circle: Circle) -> list[Review]:
    """Every review block of a review page that has an id and a body."""
    return _reviews_in(parse_html(html), source, base_url, circle)


def _reviews_in(root: Node, source: str, base_url: str, circle: Circle) -> list[Review]:
    reviews: list[Review] = []
    for node in root.select(SELECTORS["review"]):
        title_node = node.select_one(SELECTORS["review_title"])
        body_node = node.select_one(SELECTORS["review_body"])
        review_id = _review_id(node, title_node)
        body = body_node.text() if body_node else ""
        if not review_id or not body:
            continue
        date_node = node.select_one(SELECTORS["review_date"])
        day, country = parse_review_date(date_node.text()) if date_node else (None, None)
        title = title_node.text(skip=SELECTORS["review_title_noise"]) if title_node else ""
        reviews.append(
            Review(
                id=f"{source}:{review_id}",
                source=source,
                circle=circle,
                rating=_rating(node.select_one(SELECTORS["review_rating"])),
                title=title or None,
                body=body,
                language=guess_language(body),
                author_country=country,
                date=day,
                verified=node.select_one(SELECTORS["review_verified"]) is not None,
                photo_urls=_review_photos(node, base_url),
                url=f"{base_url}/gp/customer-reviews/{review_id}",
            )
        )
    return reviews


def parse_search_results(html: str) -> list[tuple[str, str]]:
    """(ASIN, title) of each search result, in page order."""
    results: list[tuple[str, str]] = []
    for node in parse_html(html).select(SELECTORS["search_result"]):
        asin = node.attrs.get("data-asin", "")
        title_node = node.select_one(SELECTORS["search_result_title"])
        if asin and title_node and (title := title_node.text()):
            results.append((asin, title))
    return results


def _tokens(text: str) -> list[str]:
    return _TOKEN.findall(text.lower())


def _is_model_token(token: str) -> bool:
    """A model token has a letter and a digit ("e2", "x500"); plain numbers are too common."""
    return any(c.isdigit() for c in token) and any(c.isalpha() for c in token)


def match_search_result(product: Product, results: list[tuple[str, str]]) -> str | None:
    """First result that shares the brand and the model; None rather than a wild guess.

    Brand: the brand's first word appears in the result title. Model: a shared token with a
    letter and a digit ("E2", "X500"); when the product title has no such token, two shared
    words of four letters or more that are not the brand.
    """
    brand_words = _tokens(product.brand or "")
    if not brand_words:
        return None
    brand = brand_words[0]
    title_tokens = [t for t in _tokens(product.title) if t not in brand_words]
    model = {t for t in title_tokens if _is_model_token(t)}
    words = {t for t in title_tokens if t.isalpha() and len(t) >= 4}
    for asin, title in results:
        if brand not in title.lower():
            continue
        tokens = set(_tokens(title))
        if model and model & tokens:
            return asin
        if not model and len(words & tokens) >= 2:
            return asin
    return None


def _search_query(product: Product) -> str:
    brand = product.brand or ""
    if brand and product.title.lower().startswith(brand.lower()):
        return product.title
    return f"{brand} {product.title}".strip()


# --- the source ------------------------------------------------------------------------------


class PageSession(Protocol):
    """What the source needs from DedicatedBrowser."""

    async def load(self, url: str) -> LoadedPage: ...

    async def load_more(
        self, url: str, button: str, items: str, clicks: int, pause: float
    ) -> LoadedPage: ...

    def stop(self, error: ReviewFinderError) -> None: ...


class AmazonSource(ReviewSource):
    is_store = True

    def __init__(
        self,
        session: PageSession,
        market: str,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        max_pages: int = DEFAULT_MAX_PAGES,
    ) -> None:
        self._market = Market(market)  # ValueError for anything but "ca" / "com"
        self.name = f"amazon.{self._market.value}"
        self._base_url = f"https://www.amazon.{self._market.value}"
        self._session = session
        self._sleep = sleep
        self._max_pages = max_pages
        self._asins: dict[str, str | None] = {}
        self._reviews: dict[str, list[Review]] = {}
        self._blocked: ReviewFinderError | None = None

    def supports(self, product: Product, circle: Circle) -> bool:
        return circle in _CIRCLES[self._market]

    async def fetch(self, product: Product, circle: Circle) -> list[Review]:
        if self._blocked is not None:
            raise self._blocked
        asin = await self._asin(product)
        if asin is None:
            return []
        if asin not in self._reviews:
            self._reviews[asin] = await self._read_reviews(asin)
        reviews = [
            r.model_copy(update={"circle": circle})
            for r in self._reviews[asin]
            if self._in_circle(r, circle)
        ]
        return [r for r in reviews if circle is not Circle.QUEBEC or is_quebec(r)]

    def _in_circle(self, review: Review, circle: Circle) -> bool:
        """Amazon shows reviews from several countries; keep the circle's own.

        A review with no country shown counts as the market's own (amazon.ca: Canada).
        """
        if review.author_country is None:
            return circle in _HOME_CIRCLES[self._market]
        return review.author_country.lower() in _COUNTRIES[circle]

    def product_page(self, product: Product) -> str | None:
        asin = self._asins.get(product.url)
        return f"{self._base_url}/dp/{asin}" if asin else None

    async def _asin(self, product: Product) -> str | None:
        if asin := product.identifiers.get("asin"):
            return asin
        if product.url not in self._asins:
            self._asins[product.url] = await self._search(product)
        return self._asins[product.url]

    async def _search(self, product: Product) -> str | None:
        if not product.brand:
            return None  # brand + model is the only safe match; without a brand, no guessing
        html = await self._load(f"{self._base_url}/s?k={quote_plus(_search_query(product))}")
        return match_search_result(product, parse_search_results(html))

    async def _read_reviews(self, asin: str) -> list[Review]:
        url = f"{self._base_url}/product-reviews/{asin}"
        root = parse_html(await self._load(url, more_clicks=self._max_pages - 1))
        blocks = len(root.select(SELECTORS["review"]))
        reviews: dict[str, Review] = {}
        for review in _reviews_in(root, self.name, self._base_url, Circle.CANADA):
            reviews.setdefault(review.id, review)
        if blocks and not reviews:
            # The markup changed under us: failing keeps the empty result out of the cache.
            raise SourceError(self.name, "reviews present but none parsed (selectors changed?)")
        return list(reviews.values())

    async def _load(self, url: str, more_clicks: int = 0) -> str:
        await self._sleep(PAGE_DELAY_SECONDS)
        try:
            if more_clicks > 0:
                page = await self._session.load_more(
                    url,
                    SELECTORS["show_more"],
                    SELECTORS["review"],
                    more_clicks,
                    PAGE_DELAY_SECONDS,
                )
            else:
                page = await self._session.load(url)
            raise_if_blocked(page, self._market.value)
        except CaptchaDetected as error:
            self._session.stop(error)
            self._blocked = error
            raise
        except LoginRequired as error:
            self._blocked = error
            raise
        except BrowserError as error:
            raise SourceError(self.name, str(error)) from error
        return page.html
