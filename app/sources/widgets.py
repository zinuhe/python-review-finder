"""Review widgets of Shopify stores other than Judge.me: detection and the shared source.

Recon (2026-12-07, design in docs/superpowers/specs/2026-12-07-shopify-review-widgets-design.md):
Okendo (tentree.ca, fitnessavenue.ca), Yotpo (frankandoak.com) and Stamped
(provinceofcanada.com) serve the reviews their widget shows through public, unauthenticated
JSON endpoints, keyed by a public id written in the product page. ``detect_widgets`` reads those
ids once, when the product is identified (``Product.widgets``); each source then supports a
product only when its widget is on the page.

All three can group reviews of several products of the store ("collections", "product
groups"); only the product's own reviews are kept.
"""

import logging
import re
from abc import abstractmethod
from typing import Any
from urllib.parse import urlsplit

import httpx

from app.errors import SourceError
from app.http import USER_AGENT, describe_http_error
from app.models import Circle, Product, Review
from app.sources.base import ReviewSource
from app.sources.language import guess_language, is_quebec

logger = logging.getLogger(__name__)

DEFAULT_MAX_REVIEWS = 500
# A Canadian Shopify locale as the first path segment: /en-ca/, /fr-ca/, ...
_CA_LOCALE = re.compile(r"^/[a-z]{2}-ca/", re.IGNORECASE)
_WEB_URL = re.compile(r"^https?://", re.IGNORECASE)
# What Shopify writes in every store page: Shopify.country = "CA";
_STORE_COUNTRY = re.compile(r'Shopify\.country\s*=\s*"([A-Z]{2})"')

# Judge.me's widget markup (class names "jdgm-..."): its endpoint needs no key from the page.
_JUDGEME = re.compile(r"""class=["'][^"']*\bjdgm-""")
_OKENDO_SUBSCRIBER = re.compile(r'"subscriberId"\s*:\s*"([0-9a-f-]{36})"')
_OKENDO_PRODUCT = re.compile(r'data-oke-reviews-product-id="(shopify-\d+)"')
_YOTPO_KEY = re.compile(
    r"(?:cdn-widgetsrepository\.yotpo\.com/v1/loader/|staticw2\.yotpo\.com/)([A-Za-z0-9]{20,})"
)
_STAMPED_KEY = re.compile(r'data-api-key="(pubkey-[A-Za-z0-9]+)"')
_STAMPED_PRODUCT = re.compile(r'id="stamped-main-widget"[^>]*?data-product-id="(\d+)"')


def store_country(html: str) -> str | None:
    """The country a Shopify store page says it serves (Shopify.country), if it says one."""
    found = _STORE_COUNTRY.search(html)
    return found.group(1) if found else None


def is_canadian_store(product: Product) -> bool:
    """A .ca store, a Canadian locale (/en-ca/, /fr-ca/) of another one, or a store whose page
    says Canada (Canadian brands on .com: frankandoak.com, provinceofcanada.com).

    Shopify.country is the market the page is served for. For a visitor in Canada, a foreign
    store selling in Canada may say "CA" too; no page or endpoint tells the store's home
    country apart (meta.json answers 403).
    """
    parts = urlsplit(product.url)
    host = (parts.hostname or "").lower()
    if host == "amazon.ca" or host.endswith(".amazon.ca"):
        return False  # not a Shopify store
    return (
        host.endswith(".ca")
        or bool(_CA_LOCALE.search(parts.path + "/"))
        or product.store_country == "CA"
    )


def detect_widgets(url: str, html: str, shopify_id: str | None) -> dict[str, dict[str, str]]:
    """The review widgets on a product page, with the public ids their endpoints need."""
    found: dict[str, dict[str, str]] = {}
    if _JUDGEME.search(html):
        found["judgeme"] = {}
    if subscriber := _OKENDO_SUBSCRIBER.search(html):
        product = _OKENDO_PRODUCT.search(html)
        if product or shopify_id:
            found["okendo"] = {
                "subscriber": subscriber.group(1),
                "product": product.group(1) if product else f"shopify-{shopify_id}",
            }
    if (key := _YOTPO_KEY.search(html)) and shopify_id:
        found["yotpo"] = {"app_key": key.group(1), "product": shopify_id}
    if key := _STAMPED_KEY.search(html):
        product = _STAMPED_PRODUCT.search(html)
        if product or shopify_id:
            found["stamped"] = {
                "api_key": key.group(1),
                "product": product.group(1) if product else str(shopify_id),
                "store": urlsplit(url).hostname or "",
            }
    return found


def web_urls(urls: list[object]) -> list[str]:
    return list(dict.fromkeys(u.strip() for u in urls if isinstance(u, str) and _WEB_URL.match(u)))


def text(value: object) -> str | None:
    return value.strip() or None if isinstance(value, str) else None


def language(given: object, body: str) -> str | None:
    """The widget's language, unless the French check says French (widgets mislabel it)."""
    guessed = guess_language(body)
    return "fr" if guessed == "fr" else text(given) or guessed


class WidgetSource(ReviewSource):
    """A review widget read page by page; subclasses know one widget's endpoint and fields."""

    widget: str

    def __init__(self, client: httpx.AsyncClient, max_reviews: int = DEFAULT_MAX_REVIEWS) -> None:
        self._client = client
        self._max_reviews = max_reviews

    def supports(self, product: Product, circle: Circle) -> bool:
        return (
            circle is not Circle.USA
            and self.widget in product.widgets
            and is_canadian_store(product)
        )

    async def fetch(self, product: Product, circle: Circle) -> list[Review]:
        params = product.widgets[self.widget]
        reviews: list[Review] = []
        read = parsed = 0
        cursor: Any = None
        while True:
            items, cursor = await self._page(params, cursor)
            for item in items:
                if not isinstance(item, dict) or not self._is_this_product(item, params):
                    continue
                parsed += 1
                if review := self._review(item, circle, product.url):
                    reviews.append(review)
            read += len(items)
            if not items or cursor is None or read >= self._max_reviews:
                break
        if parsed and not reviews:
            # The fields changed under us: failing keeps the empty result out of the cache.
            raise SourceError(self.name, "reviews present but none parsed")
        return [r for r in reviews if circle is not Circle.QUEBEC or is_quebec(r)]

    @abstractmethod
    async def _page(self, params: dict[str, str], cursor: Any) -> tuple[list[Any], Any]:
        """One page of raw items and the cursor of the next one (None at the end)."""

    @abstractmethod
    def _is_this_product(self, item: dict[str, Any], params: dict[str, str]) -> bool:
        """False for a review of another product the store groups with this one."""

    @abstractmethod
    def _review(self, item: dict[str, Any], circle: Circle, url: str) -> Review | None:
        """The review, or None when a required field is missing."""

    async def _get_json(self, url: str, params: dict[str, str | int] | None = None) -> Any:
        try:
            response = await self._client.get(
                url, params=params, headers={"User-Agent": USER_AGENT}, follow_redirects=True
            )
            response.raise_for_status()
            return response.json()
        except httpx.HTTPStatusError as error:
            raise SourceError(self.name, describe_http_error(error)) from error
        except (httpx.HTTPError, ValueError) as error:
            raise SourceError(self.name, f"could not read {url}: {error}") from error
