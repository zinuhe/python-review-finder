import json
import logging
import re
from typing import Any, Literal, Protocol
from urllib.parse import urlsplit, urlunsplit

import httpx

from app.browser import LoadedPage
from app.errors import BrowserError, CaptchaDetected, ProductNotFound, ReviewFinderError
from app.http import USER_AGENT, describe_http_error, describe_status
from app.models import Product
from app.sources.amazon import asin_from_url, parse_product_page, product_from_url, raise_if_blocked

logger = logging.getLogger(__name__)

_LD_JSON = re.compile(
    r"<script[^>]*type=[\"']application/ld\+json[\"'][^>]*>(.*?)</script>",
    re.DOTALL | re.IGNORECASE,
)
_SHOPIFY_MARKERS = ("cdn.shopify.com", "Shopify.shop")
_PRODUCT_TYPES = {"Product", "ProductGroup"}


def _shown(url: str) -> str:
    """URL for error messages: no query string or fragment (they may carry tracking ids)."""
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))


def _types(node: dict[str, Any]) -> set[str]:
    raw = node.get("@type")
    if isinstance(raw, list):
        return {item for item in raw if isinstance(item, str)}
    return {raw} if isinstance(raw, str) else set()


def _walk(data: Any) -> list[dict[str, Any]]:
    """Every dict reachable through lists and @graph, outermost first."""
    if isinstance(data, list):
        return [node for item in data for node in _walk(item)]
    if isinstance(data, dict):
        return [data, *_walk(data.get("@graph", []))]
    return []


def _text(value: object) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    return None


def _brand(value: object) -> str | None:
    if isinstance(value, dict):
        return _text(value.get("name"))
    return _text(value)


def _identifiers(node: dict[str, Any]) -> dict[str, str]:
    found: dict[str, str] = {}
    for key, value in node.items():
        if (key == "sku" or key.startswith("gtin")) and (text := _text(value)):
            found[key] = text
    return found


def _build(url: str, title: str | None, brand: str | None, identifiers: dict[str, str]) -> Product:
    if not title:
        raise ProductNotFound(f"no product name found at {_shown(url)}")
    kind: Literal["gtin", "sku", "title"] = "title"
    if any(key.startswith("gtin") for key in identifiers):
        kind = "gtin"
    elif "sku" in identifiers:
        kind = "sku"
    return Product(url=url, title=title, brand=brand, identifiers=identifiers, identified_by=kind)


def _from_json_ld(url: str, html: str) -> Product | None:
    for raw in _LD_JSON.findall(html):
        try:
            data = json.loads(raw)
        except ValueError:
            continue
        for node in _walk(data):
            if not _types(node) & _PRODUCT_TYPES:
                continue
            title = _text(node.get("name"))
            if not title:
                continue
            identifiers = _identifiers(node)
            if not identifiers:
                # ProductGroup: the identifiers live on the variants; take the first in page order.
                for variant in _walk(node.get("hasVariant", [])):
                    if identifiers := _identifiers(variant):
                        break
            return _build(url, title, _brand(node.get("brand")), identifiers)
    return None


def _from_shopify_json(url: str, payload: object) -> Product | None:
    product = payload.get("product") if isinstance(payload, dict) else None
    if not isinstance(product, dict):
        return None
    variants = [v for v in product.get("variants", []) if isinstance(v, dict)]
    identifiers: dict[str, str] = {}
    if sku := next((s for v in variants if (s := _text(v.get("sku")))), None):
        identifiers["sku"] = sku
    if gtin := next((b for v in variants if (b := _text(v.get("barcode")))), None):
        identifiers["gtin"] = gtin
    title = _text(product.get("title"))
    return _build(url, title, _text(product.get("vendor")), identifiers) if title else None


class PageLoader(Protocol):
    async def load(self, url: str) -> LoadedPage: ...

    async def read(self, url: str) -> LoadedPage: ...

    def stop(self, error: ReviewFinderError) -> None: ...


class ProductIdentifier:
    """Identifies a product from its page: JSON-LD first, then Shopify's <url>.json.

    With ``pages`` (the dedicated browser), store pages and their .json are read through it,
    since some stores refuse plain HTTP clients; if the browser cannot be started they are
    fetched over HTTP instead. An HTTP error status from either path is reported, not retried.

    Amazon product URLs are never fetched with plain HTTP: the ASIN comes from the URL, and
    the title and brand from the page loaded in the dedicated browser when ``pages`` is given
    (the CLI passes its DedicatedBrowser). Without it, or if the browser cannot be started, the
    product is identified from the URL alone. A CAPTCHA stops the browser session for the rest
    of the run and the product is identified from the URL; a sign-in page raises.
    """

    def __init__(self, client: httpx.AsyncClient, pages: PageLoader | None = None) -> None:
        self._client = client
        self._pages = pages

    async def _get(self, url: str) -> httpx.Response:
        try:
            response = await self._client.get(
                url, headers={"User-Agent": USER_AGENT}, follow_redirects=True
            )
            response.raise_for_status()
        except httpx.HTTPStatusError as error:
            raise ProductNotFound(
                f"could not fetch {_shown(url)}: {describe_http_error(error)}"
            ) from error
        except httpx.HTTPError as error:
            raise ProductNotFound(f"could not fetch {_shown(url)}: {error}") from error
        return response

    async def _get_text(self, url: str) -> str:
        if self._pages is not None:
            try:
                page = await self._pages.read(url)
            except BrowserError as error:
                logger.warning("browser unavailable, fetching %s over HTTP: %s", _shown(url), error)
            else:
                if page.status >= 400:
                    reason = describe_status(url, page.status, page.retry_after)
                    raise ProductNotFound(f"could not fetch {_shown(url)}: {reason}")
                return page.html
        return (await self._get(url)).text

    async def _identify_amazon(self, url: str) -> Product:
        if self._pages is None:
            return product_from_url(url)
        try:
            page = await self._pages.load(url)
            raise_if_blocked(page, (urlsplit(url).hostname or "").rsplit(".", 1)[-1])
        except BrowserError as error:
            logger.warning(
                "browser unavailable, identifying %s from its URL: %s", _shown(url), error
            )
            return product_from_url(url)
        except CaptchaDetected as error:
            # Stop Amazon for the rest of the run (never retry a robot check); the URL still
            # gives the ASIN, so the other sources can go on.
            self._pages.stop(error)
            logger.warning("Amazon robot check while identifying %s: %s", _shown(url), error)
            return product_from_url(url)
        found = parse_product_page(url, page.html)
        return found if found and "asin" in found.identifiers else product_from_url(url)

    async def identify(self, url: str) -> Product:
        if asin_from_url(url):
            return await self._identify_amazon(url)
        html = await self._get_text(url)
        if product := _from_json_ld(url, html):
            return product
        if any(marker in html for marker in _SHOPIFY_MARKERS):
            parts = urlsplit(url)
            json_url = urlunsplit(
                (parts.scheme, parts.netloc, parts.path.rstrip("/") + ".json", "", "")
            )
            try:
                payload = json.loads(await self._get_text(json_url))
            except ProductNotFound, ValueError:
                payload = None
            if product := _from_shopify_json(url, payload):
                return product
        raise ProductNotFound(f"no product data found at {_shown(url)}")
