import json
import re
from typing import Any, Literal
from urllib.parse import urlsplit, urlunsplit

import httpx

from app.errors import ProductNotFound
from app.models import Product

_LD_JSON = re.compile(
    r"<script[^>]*type=[\"']application/ld\+json[\"'][^>]*>(.*?)</script>",
    re.DOTALL | re.IGNORECASE,
)
_SHOPIFY_MARKERS = ("cdn.shopify.com", "Shopify.shop")
_PRODUCT_TYPES = {"Product", "ProductGroup"}
_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)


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
        raise ProductNotFound(f"no product name found at {url}")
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


class ProductIdentifier:
    """Identifies a product from its page: JSON-LD first, then Shopify's <url>.json."""

    def __init__(self, client: httpx.AsyncClient) -> None:
        self._client = client

    async def _get(self, url: str) -> httpx.Response:
        try:
            response = await self._client.get(
                url, headers={"User-Agent": _USER_AGENT}, follow_redirects=True
            )
            response.raise_for_status()
        except httpx.HTTPError as error:
            raise ProductNotFound(f"could not fetch {url}: {error}") from error
        return response

    async def identify(self, url: str) -> Product:
        html = (await self._get(url)).text
        if product := _from_json_ld(url, html):
            return product
        if any(marker in html for marker in _SHOPIFY_MARKERS):
            parts = urlsplit(url)
            json_url = urlunsplit(
                (parts.scheme, parts.netloc, parts.path.rstrip("/") + ".json", "", "")
            )
            try:
                payload = (await self._get(json_url)).json()
            except ProductNotFound, ValueError:
                payload = None
            if product := _from_shopify_json(url, payload):
                return product
        raise ProductNotFound(f"no product data found at {url}")
