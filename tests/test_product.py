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
    # A Shopify page: the .json is read for photos and details (404 here: JSON-LD is kept).
    assert seen == [URL, URL + ".json"]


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
    def __init__(
        self,
        html: str = "",
        error: Exception | None = None,
        final_url: str = "",
        routes: dict[str, LoadedPage] | None = None,
    ) -> None:
        self.html = html
        self.error = error
        self.final_url = final_url
        self.routes = routes or {}
        self.loaded: list[str] = []
        self.read_urls: list[str] = []
        self.stopped: Exception | None = None

    async def read(self, url: str) -> LoadedPage:
        self.read_urls.append(url)
        if self.error:
            raise self.error
        return self.routes.get(url, LoadedPage(url=url, html="", status=404))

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


async def test_page_request_identifies_the_tool_honestly() -> None:
    agents: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        agents.append(request.headers["User-Agent"])
        return httpx.Response(200, text=(FIXTURES / "eonfit_product.html").read_text("utf-8"))

    identifier = ProductIdentifier(httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    await identifier.identify(URL)
    assert agents == ["python-review-finder/0.1 (personal research tool)"] * 2


# --- Store pages through the dedicated browser -----------------------------------------------

JSON_URL = URL + ".json"


def _http_never() -> tuple[httpx.AsyncClient, list[str]]:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(429)

    return httpx.AsyncClient(transport=httpx.MockTransport(handler)), seen


async def test_store_page_is_read_through_the_browser_when_given() -> None:
    page = (FIXTURES / "eonfit_product.html").read_text(encoding="utf-8")
    pages = FakePages(routes={URL: LoadedPage(url=URL, html=page)})
    client, seen = _http_never()
    product = await ProductIdentifier(client, pages=pages).identify(URL)
    assert product.identifiers == {"sku": "EONFIT-E2-V2-BK-SD-CA"}
    assert pages.read_urls == [URL, JSON_URL]
    assert seen == []


async def test_shopify_json_is_read_through_the_browser_when_given() -> None:
    shop_page = "<html><script>Shopify.shop = 'x'</script></html>"
    payload = {"product": {"title": "Rack", "vendor": "Eonfit", "variants": [{"sku": "S1"}]}}
    pages = FakePages(
        routes={
            URL: LoadedPage(url=URL, html=shop_page),
            JSON_URL: LoadedPage(url=JSON_URL, html=json.dumps(payload)),
        }
    )
    client, seen = _http_never()
    product = await ProductIdentifier(client, pages=pages).identify(URL)
    assert product.identifiers == {"sku": "S1"}
    assert pages.read_urls == [URL, JSON_URL]
    assert seen == []


async def test_browser_rate_limit_on_store_page_raises_product_not_found() -> None:
    pages = FakePages(routes={URL: LoadedPage(url=URL, html="", status=429, retry_after="120")})
    client, _ = _http_never()
    with pytest.raises(ProductNotFound, match="rate-limiting requests; try again in 2 minutes"):
        await ProductIdentifier(client, pages=pages).identify(URL)


async def test_store_page_falls_back_to_http_when_browser_unavailable() -> None:
    page = (FIXTURES / "eonfit_product.html").read_text(encoding="utf-8")
    pages = FakePages(error=BrowserError("the browser could not be started"))
    identifier, seen = _identifier({URL: httpx.Response(200, text=page)})
    product = await ProductIdentifier(identifier._client, pages=pages).identify(URL)
    assert product.identifiers == {"sku": "EONFIT-E2-V2-BK-SD-CA"}
    assert seen == [URL, JSON_URL]


# --- Photos and characteristics ---------------------------------------------------------------

SHOPIFY_MARK = '<link href="https://cdn.shopify.com/x.css">'


async def test_shopify_json_adds_photos_options_variants_and_description() -> None:
    page = (FIXTURES / "eonfit_product.html").read_text(encoding="utf-8")
    data = (FIXTURES / "eonfit_product.json").read_text(encoding="utf-8")
    identifier, _ = _identifier(
        {URL: httpx.Response(200, text=page), URL + ".json": httpx.Response(200, text=data)}
    )
    product = await identifier.identify(URL)
    # Identification still comes from JSON-LD; the .json only adds details.
    assert product.identifiers == {"sku": "EONFIT-E2-V2-BK-SD-CA"}
    assert product.images == [
        "https://cdn.shopify.com/s/files/1/0703/2327/3983/files/"
        "EonfitOmniE22.0PowerRackstdbk_7.png?v=1771057110"
    ]
    assert [(o.name, o.values[:2]) for o in product.options] == [
        ("Color", ["Black", "Red"]),
        ("Type", ["Standard", "Pro"]),
    ]
    assert [(v.title, v.price, v.sku) for v in product.variants] == [
        ("Black / Standard", "499.00", "EONFIT-E2-V2-BK-SD-CA"),
        ("Black / Pro", "589.00", "EONFIT-E2-V2-BK-PRO-CA"),
    ]
    assert product.description[0] == "About this item"
    assert product.description[1].startswith("An All Around Power rack -- N")


async def test_body_html_becomes_plain_text_blocks() -> None:
    body = (
        "<h2>About</h2><ul><li><span>Strong &amp; <strong>safe</strong></span></li>"
        "<li>Two<br>lines</li></ul><p><img src='x.png'></p><p>  </p><script>bad()</script>"
    )
    data = {"product": {"title": "T", "variants": [], "body_html": body}}
    identifier, _ = _identifier(
        {URL: _html(extra=SHOPIFY_MARK), URL + ".json": httpx.Response(200, json=data)}
    )
    product = await identifier.identify(URL)
    assert product.description == ["About", "Strong & safe", "Two", "lines"]


async def test_shopify_default_title_placeholders_are_dropped() -> None:
    data = {
        "product": {
            "title": "T",
            "options": [{"name": "Title", "values": ["Default Title"]}],
            "variants": [{"title": "Default Title", "price": "10.00", "sku": "S"}],
            "images": [{"src": "javascript:alert(1)"}, {"src": "https://cdn.shopify.com/a.png"}],
        }
    }
    identifier, _ = _identifier(
        {URL: _html(extra=SHOPIFY_MARK), URL + ".json": httpx.Response(200, json=data)}
    )
    product = await identifier.identify(URL)
    assert product.options == []
    assert [(v.title, v.price) for v in product.variants] == [("Única", "10.00")]
    assert product.images == ["https://cdn.shopify.com/a.png"]  # only http(s) URLs


async def test_json_ld_image_and_description_are_read() -> None:
    block = {
        "@type": "Product",
        "name": "Widget",
        "image": [
            "https://shop.example/a.jpg",
            {"@type": "ImageObject", "url": "https://shop.example/b.jpg"},
            "https://shop.example/a.jpg",
        ],
        "description": "First line.\n\nSecond &amp; last.",
    }
    identifier, seen = _identifier({URL: _html(block)})
    product = await identifier.identify(URL)
    assert product.images == ["https://shop.example/a.jpg", "https://shop.example/b.jpg"]
    assert product.description == ["First line.", "Second & last."]
    assert seen == [URL]  # not a Shopify page


async def test_shopify_details_replace_json_ld_ones() -> None:
    block = {"@type": "Product", "name": "W", "image": "https://shop.example/small.jpg"}
    data = {"product": {"title": "W", "images": [{"src": "https://cdn.shopify.com/big.png"}]}}
    identifier, _ = _identifier(
        {URL: _html(block, extra=SHOPIFY_MARK), URL + ".json": httpx.Response(200, json=data)}
    )
    product = await identifier.identify(URL)
    assert product.title == "W"
    assert product.images == ["https://cdn.shopify.com/big.png"]


async def test_unreadable_shopify_json_keeps_json_ld_details() -> None:
    block = {"@type": "Product", "name": "W", "image": "https://shop.example/a.jpg"}
    identifier, _ = _identifier(
        {URL: _html(block, extra=SHOPIFY_MARK), URL + ".json": httpx.Response(200, text="{bad")}
    )
    product = await identifier.identify(URL)
    assert product.images == ["https://shop.example/a.jpg"]


async def test_review_widgets_on_the_page_are_recorded() -> None:
    sub = "b3974889-3333-4a2e-86bb-b6565d52bb7c"
    page = _html(
        {"@type": "Product", "name": "Socks"},
        extra=SHOPIFY_MARK + f'<script>{{"subscriberId":"{sub}"}}</script>',
    )
    data = {"product": {"id": 8326298468538, "title": "Socks"}}
    identifier, _ = _identifier({URL: page, URL + ".json": httpx.Response(200, json=data)})
    product = await identifier.identify(URL)
    assert product.widgets == {"okendo": {"subscriber": sub, "product": "shopify-8326298468538"}}


async def test_no_widgets_without_markers() -> None:
    identifier, _ = _identifier({URL: _html({"@type": "Product", "name": "Plain"})})
    assert (await identifier.identify(URL)).widgets == {}


async def test_shopify_store_country_is_recorded() -> None:
    page = _html(
        {"@type": "Product", "name": "Socks"},
        extra=SHOPIFY_MARK + '<script>Shopify.country = "CA";</script>',
    )
    data = {"product": {"id": 1, "title": "Socks"}}
    identifier, _ = _identifier({URL: page, URL + ".json": httpx.Response(200, json=data)})
    assert (await identifier.identify(URL)).store_country == "CA"
