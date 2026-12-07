import json
from pathlib import Path

import httpx
import pytest

from app.browser import LoadedPage
from app.errors import BrowserError, CaptchaDetected, ProductNotFound
from app.product import ProductIdentifier

FIXTURES = Path(__file__).parent / "fixtures"
URL = "https://www.eonfitfitness.com/en-ca/products/eonfitomni-e2-2-0-power-rack-ca"
TITLE = "EonfitOmni® E2 2.0 Power Rack"


def _identifier(routes: dict[str, httpx.Response]) -> tuple[ProductIdentifier, list[str]]:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return routes.get(str(request.url), httpx.Response(404))

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return ProductIdentifier(client), seen


def _html(*ld_blocks: object, extra: str = "") -> httpx.Response:
    scripts = "".join(
        f'<script type="application/ld+json">{json.dumps(block)}</script>' for block in ld_blocks
    )
    return httpx.Response(200, text=f"<html><head>{scripts}{extra}</head><body></body></html>")


async def test_eonfit_page_identified_by_first_variant_sku() -> None:
    page = (FIXTURES / "eonfit_product.html").read_text(encoding="utf-8")
    identifier, seen = _identifier({URL: httpx.Response(200, text=page)})
    product = await identifier.identify(URL)
    assert product.title == TITLE
    assert product.brand == "Eonfit Fitness"
    assert product.identified_by == "sku"
    assert product.identifiers == {"sku": "EONFIT-E2-V2-BK-SD-CA"}
    assert product.url == URL
    assert seen == [URL]  # JSON-LD was enough: no .json request


async def test_gtin_wins_over_sku() -> None:
    block = {
        "@type": "Product",
        "name": "Widget",
        "brand": "Acme",
        "sku": "W-1",
        "gtin13": "0123456789012",
    }
    identifier, _ = _identifier({URL: _html(block)})
    product = await identifier.identify(URL)
    assert product.identified_by == "gtin"
    assert product.identifiers == {"sku": "W-1", "gtin13": "0123456789012"}
    assert product.brand == "Acme"


async def test_graph_and_list_blocks_are_searched() -> None:
    graph = {
        "@graph": [{"@type": "WebSite"}, {"@type": ["Thing", "Product"], "name": "G", "gtin": "42"}]
    }
    identifier, _ = _identifier({URL: _html([{"@type": "Organization"}], graph)})
    product = await identifier.identify(URL)
    assert (product.title, product.identified_by) == ("G", "gtin")


async def test_title_only_product_is_identified_by_title() -> None:
    identifier, _ = _identifier({URL: _html({"@type": "Product", "name": "Plain"})})
    product = await identifier.identify(URL)
    assert product.identified_by == "title"
    assert product.identifiers == {}
    assert product.brand is None


async def test_malformed_json_ld_is_skipped() -> None:
    page = httpx.Response(
        200,
        text='<script type="application/ld+json">{not json</script>'
        '<script type="application/ld+json">{"@type":"Product","name":"Ok"}</script>',
    )
    identifier, _ = _identifier({URL: page})
    assert (await identifier.identify(URL)).title == "Ok"


async def test_shopify_json_used_when_json_ld_has_no_product() -> None:
    shop_page = _html(
        {"@type": "BreadcrumbList"}, extra='<link href="https://cdn.shopify.com/x.css">'
    )
    data = (FIXTURES / "eonfit_product.json").read_text(encoding="utf-8")
    identifier, seen = _identifier({URL: shop_page, URL + ".json": httpx.Response(200, text=data)})
    product = await identifier.identify(URL)
    assert product.title == TITLE
    assert product.brand == "Eonfit Fitness"
    assert product.identified_by == "sku"
    assert product.identifiers == {"sku": "EONFIT-E2-V2-BK-SD-CA"}
    assert seen == [URL, URL + ".json"]


async def test_shopify_json_barcode_becomes_gtin() -> None:
    data = {
        "product": {
            "title": "T",
            "vendor": "V",
            "variants": [{"sku": "S", "barcode": "0123456789012"}],
        }
    }
    page = _html(extra="<script>Shopify.shop = 'x.myshopify.com'</script>")
    identifier, _ = _identifier({URL: page, URL + ".json": httpx.Response(200, json=data)})
    product = await identifier.identify(URL)
    assert product.identified_by == "gtin"
    assert product.identifiers == {"sku": "S", "gtin": "0123456789012"}


async def test_shopify_json_with_query_string_url() -> None:
    data = {"product": {"title": "T", "vendor": "V", "variants": []}}
    page = _html(extra='<link href="https://cdn.shopify.com/x.css">')
    url = URL + "?variant=1"
    identifier, seen = _identifier({url: page, URL + ".json": httpx.Response(200, json=data)})
    assert (await identifier.identify(url)).title == "T"
    assert seen[-1] == URL + ".json"


async def test_page_without_product_data_raises() -> None:
    identifier, seen = _identifier({URL: _html({"@type": "WebSite"})})
    with pytest.raises(ProductNotFound):
        await identifier.identify(URL)
    assert seen == [URL]  # not a Shopify page: no .json attempt


async def test_shopify_without_usable_json_raises() -> None:
    page = _html(extra='<link href="https://cdn.shopify.com/x.css">')
    identifier, _ = _identifier({URL: page, URL + ".json": httpx.Response(404)})
    with pytest.raises(ProductNotFound):
        await identifier.identify(URL)


async def test_http_error_raises_product_not_found() -> None:
    identifier, _ = _identifier({URL: httpx.Response(500)})
    with pytest.raises(ProductNotFound):
        await identifier.identify(URL)


async def test_transport_error_raises_product_not_found() -> None:
    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    identifier = ProductIdentifier(httpx.AsyncClient(transport=httpx.MockTransport(boom)))
    with pytest.raises(ProductNotFound):
        await identifier.identify(URL)


async def test_unhashable_type_entries_are_skipped() -> None:
    block = {"@type": ["Product", {"x": 1}, ["nested"]], "name": "Ok"}
    identifier, _ = _identifier({URL: _html(block)})
    product = await identifier.identify(URL)
    assert product.title == "Ok"


# --- Amazon URLs -----------------------------------------------------------------------------

AMAZON_URL = "https://www.amazon.ca/EonfitOmni-E2-Power-Rack/dp/B0TESTASIN/ref=sr_1_1"


class FakePages:
    def __init__(self, html: str = "", error: Exception | None = None, final_url: str = "") -> None:
        self.html = html
        self.error = error
        self.final_url = final_url
        self.loaded: list[str] = []
        self.stopped: Exception | None = None

    def stop(self, error: Exception) -> None:
        self.stopped = error

    async def load(self, url: str) -> LoadedPage:
        self.loaded.append(url)
        if self.error:
            raise self.error
        return LoadedPage(url=self.final_url or url, html=self.html)


async def test_amazon_url_without_browser_uses_url_only() -> None:
    identifier, seen = _identifier({})
    product = await identifier.identify(AMAZON_URL)
    assert seen == []  # never fetched with plain HTTP
    assert product.identifiers == {"asin": "B0TESTASIN"}
    assert product.identified_by == "asin"
    assert product.title == "EonfitOmni E2 Power Rack"


async def test_amazon_url_with_browser_reads_title_and_brand() -> None:
    pages = FakePages((FIXTURES / "amazon_product.html").read_text(encoding="utf-8"))
    client = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(500)))
    product = await ProductIdentifier(client, pages=pages).identify(AMAZON_URL)
    assert pages.loaded == [AMAZON_URL]
    assert product.title == "EonfitOmni E2 2.0 Power Rack with Pulley System"
    assert product.brand == "Eonfit"
    assert product.identifiers == {"asin": "B0TESTASIN"}
    assert product.identified_by == "asin"


async def test_amazon_browser_unavailable_falls_back_to_url() -> None:
    pages = FakePages(error=BrowserError("Chrome could not be started"))
    client = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(500)))
    product = await ProductIdentifier(client, pages=pages).identify(AMAZON_URL)
    assert product.identifiers == {"asin": "B0TESTASIN"}


async def test_amazon_captcha_on_product_page_stops_session_and_uses_url() -> None:
    pages = FakePages((FIXTURES / "amazon_captcha.html").read_text(encoding="utf-8"))
    client = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(500)))
    product = await ProductIdentifier(client, pages=pages).identify(AMAZON_URL)
    assert product.identifiers == {"asin": "B0TESTASIN"}
    assert product.title == "EonfitOmni E2 Power Rack"
    assert isinstance(pages.stopped, CaptchaDetected)
