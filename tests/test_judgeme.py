import json
from pathlib import Path

import httpx
import pytest

from app.browser import LoadedPage
from app.errors import BrowserError, SourceError
from app.models import Circle, Product
from app.sources.judgeme import JudgeMeSource

FIXTURES = Path(__file__).parent / "fixtures"
URL = "https://www.eonfitfitness.com/en-ca/products/eonfitomni-e2-2-0-power-rack-ca"
PRODUCT_JSON = {"product": {"id": 9211439743231}}


def _product(url: str = URL, widgets: dict[str, dict[str, str]] | None = None) -> Product:
    return Product(
        url=url,
        title="Rack",
        brand=None,
        identifiers={},
        identified_by="title",
        widgets={"judgeme": {}} if widgets is None else widgets,
    )


def _fixture(name: str) -> dict[str, object]:
    data: dict[str, object] = json.loads((FIXTURES / name).read_text(encoding="utf-8"))
    return data


def _review_html(review_id: str, body: str, location: str | None = None, language: str = "") -> str:
    where = f"<span class='jdgm-rev__location' > ({location}) </span>" if location else ""
    return (
        f"<div class='jdgm-rev jdgm-divider-top' data-verified-buyer='true' "
        f"data-review-id='{review_id}' data-review-language='{language}'>"
        "<span class='jdgm-rev__rating' data-score='4'></span>"
        "<time class='jdgm-rev__timestamp' datetime='2025-01-02T03:04:05Z'></time>"
        f"<span class='jdgm-rev__author'>Ann</span>{where}"
        f"<div class='jdgm-rev__body'><p>{body}</p></div></div>"
    )


def _page(*reviews: str, total: int | None = None, page: int = 1) -> dict[str, object]:
    html = "<div class='jdgm-rev-widg__reviews'>" + "".join(reviews) + "</div>"
    return {
        "html": html,
        "total_count": len(reviews) if total is None else total,
        "page": str(page),
    }


def _source(
    pages: list[dict[str, object]] | None = None,
    status: int = 200,
    product_status: int = 200,
) -> tuple[JudgeMeSource, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path.endswith(".json"):
            return httpx.Response(product_status, json=PRODUCT_JSON)
        if status != 200:
            return httpx.Response(status, text="nope")
        number = int(request.url.params["page"])
        pages_ = pages or []
        if number > len(pages_):
            return httpx.Response(200, json=_page(total=0))
        return httpx.Response(200, json=pages_[number - 1])

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return JudgeMeSource(client), seen


async def test_pages_are_concatenated_until_the_last_one() -> None:
    source, seen = _source([_fixture("judgeme_page1.json"), _fixture("judgeme_page2.json")])
    reviews = await source.fetch(_product(), Circle.CANADA)
    assert [r.id for r in reviews] == [
        "judge.me:9681a7db-8d82-4274-b22c-fbcdc2ce7794",
        "judge.me:3f2dde5c-42e7-4499-8efe-3e7271688ee3",
        "judge.me:51b3e999-1da8-48ef-b448-02c6867c19c6",
        "judge.me:c374caf1-5033-4a32-8a68-9508a81d78ee",
    ]
    pages = [r.url.params["page"] for r in seen if r.url.path.endswith("reviews_for_widget")]
    assert pages == ["1", "2"]


async def test_request_uses_store_host_and_shopify_product_id() -> None:
    source, seen = _source([_fixture("judgeme_page1.json"), _fixture("judgeme_page2.json")])
    await source.fetch(_product(), Circle.CANADA)
    assert str(seen[0].url) == URL + ".json"
    params = seen[1].url.params
    assert seen[1].url.host == "cdn.judge.me"
    assert params["shop_domain"] == "www.eonfitfitness.com"
    assert params["product_id"] == "9211439743231"
    assert params["platform"] == "shopify"


async def test_review_fields_are_mapped() -> None:
    source, _ = _source([_fixture("judgeme_page1.json"), _fixture("judgeme_page2.json")])
    first, second, *_ = await source.fetch(_product(), Circle.CANADA)
    assert first.source == "judge.me"
    assert first.circle is Circle.CANADA
    assert first.rating == 5.0
    assert first.title == "Amazing and a great customer services !"
    assert first.body.startswith("The best rack for the best price you’re gonna find !")
    assert "\n" in first.body  # paragraphs kept apart
    assert first.date is not None and first.date.isoformat() == "2025-10-20"
    assert first.verified is True
    assert first.author_country == "Canada"
    assert first.language == "en"
    assert second.verified is False
    assert second.author_country == "United States"


async def test_photos_map_to_photo_urls() -> None:
    source, _ = _source([_fixture("judgeme_page1.json"), _fixture("judgeme_page2.json")])
    reviews = await source.fetch(_product(), Circle.CANADA)
    assert [len(r.photo_urls) for r in reviews] == [2, 1, 1, 0]
    assert reviews[0].photo_urls[0].startswith("https://review-images.judgeme.com/")
    assert "&amp;" not in reviews[0].photo_urls[0]


async def test_quebec_keeps_french_or_quebec_located_reviews() -> None:
    pages = [
        _page(
            _review_html("a", "Très bon produit, il est solide et facile à monter.", "Canada"),
            _review_html("b", "Great rack, very sturdy and easy to build.", "Canada"),
            _review_html("c", "Great rack, very sturdy and easy to build.", "Montréal, Québec"),
            _review_html("d", "Great rack, very sturdy and easy to build.", "Laval, QC"),
            _review_html("e", "Great rack, very sturdy and easy to build.", "Quebec City"),
            _review_html("f", "Great rack, very sturdy.", None, language="fr"),
        )
    ]
    source, _ = _source(pages)
    reviews = await source.fetch(_product(), Circle.QUEBEC)
    assert [r.id for r in reviews] == [f"judge.me:{x}" for x in "acdef"]
    assert all(r.circle is Circle.QUEBEC for r in reviews)


async def test_canada_keeps_everything() -> None:
    pages = [_page(_review_html("a", "Très bon produit, solide."), _review_html("b", "Great."))]
    source, _ = _source(pages)
    assert len(await source.fetch(_product(), Circle.CANADA)) == 2


async def test_language_from_judgeme_wins_over_heuristic() -> None:
    pages = [_page(_review_html("a", "Great rack, very sturdy and easy.", language="fr"))]
    source, _ = _source(pages)
    (review,) = await source.fetch(_product(), Circle.CANADA)
    assert review.language == "fr"


async def test_stops_on_empty_page_even_if_total_is_larger() -> None:
    pages = [_page(_review_html("a", "Great."), total=99)]
    source, seen = _source(pages)
    assert len(await source.fetch(_product(), Circle.CANADA)) == 1
    assert len([r for r in seen if r.url.path.endswith("reviews_for_widget")]) == 2


@pytest.mark.parametrize("status", [404, 500, 503])
async def test_http_errors_raise_source_error(status: int) -> None:
    source, _ = _source(status=status)
    with pytest.raises(SourceError) as error:
        await source.fetch(_product(), Circle.CANADA)
    assert error.value.source == "judge.me"
    assert str(status) in error.value.message


async def test_product_lookup_failure_raises_source_error() -> None:
    source, _ = _source(product_status=404)
    with pytest.raises(SourceError, match="judge.me"):
        await source.fetch(_product(), Circle.CANADA)


async def test_invalid_json_raises_source_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith(".json"):
            return httpx.Response(200, json=PRODUCT_JSON)
        return httpx.Response(200, text="<html>not json</html>")

    source = JudgeMeSource(httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    with pytest.raises(SourceError):
        await source.fetch(_product(), Circle.CANADA)


def test_not_supported_when_the_page_has_no_judgeme_widget() -> None:
    # A store using another widget (Okendo, Yotpo...) answered 404 and showed up as unavailable.
    source, _ = _source()
    assert not source.supports(_product(widgets={"okendo": {}}), Circle.CANADA)


@pytest.mark.parametrize(
    ("url", "circle", "expected"),
    [
        (URL, Circle.QUEBEC, True),
        (URL, Circle.CANADA, True),
        (URL, Circle.USA, False),
        ("https://www.eonfitfitness.com/products/x", Circle.CANADA, False),
        ("https://shop.example.ca/products/x", Circle.CANADA, True),
        ("https://www.eonfitfitness.com/en-us/products/x", Circle.USA, False),
        ("https://www.eonfitfitness.com/fr-ca/products/x", Circle.QUEBEC, True),
        ("https://www.eonfitfitness.com/FR-CA/products/x", Circle.CANADA, True),
        ("https://www.eonfitfitness.com/fr-ca", Circle.CANADA, True),
        ("https://www.eonfitfitness.com/products/fr-ca-rack", Circle.CANADA, False),
        # Amazon is not a Shopify store: Judge.me has nothing there.
        ("https://www.amazon.ca/dp/B0F291YTTT", Circle.CANADA, False),
        ("https://amazon.ca/dp/B0F291YTTT", Circle.QUEBEC, False),
    ],
)
def test_supports_only_the_stores_own_market(url: str, circle: Circle, expected: bool) -> None:
    source, _ = _source()
    assert source.supports(_product(url), circle) is expected


async def test_review_url_is_the_product_page() -> None:
    source, _ = _source([_fixture("judgeme_page1.json"), _fixture("judgeme_page2.json")])
    reviews = await source.fetch(_product(), Circle.CANADA)
    assert {r.url for r in reviews} == {URL}


async def test_malformed_score_and_date_become_none() -> None:
    bad = _review_html("a", "Great.").replace("data-score='4'", "data-score='abc'")
    bad = bad.replace("2025-01-02T03:04:05Z", "not-a-date")
    source, _ = _source([_page(bad, _review_html("b", "Fine."))])
    first, second = await source.fetch(_product(), Circle.CANADA)
    assert first.rating is None and first.date is None
    assert second.rating == 4.0


async def test_french_regional_language_code_counts_for_quebec() -> None:
    pages = [_page(_review_html("a", "Great rack, very sturdy.", language="fr-CA"))]
    source, _ = _source(pages)
    assert len(await source.fetch(_product(), Circle.QUEBEC)) == 1


async def test_curly_apostrophe_french_is_detected() -> None:
    pages = [_page(_review_html("a", "j’ai adoré, c’est solide"))]
    source, _ = _source(pages)
    (review,) = await source.fetch(_product(), Circle.CANADA)
    assert review.language == "fr"


async def test_per_page_is_clamped_to_server_cap() -> None:
    client = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(404)))
    assert JudgeMeSource(client, per_page=100)._per_page == 30


async def test_reviews_present_but_none_parsed_raises() -> None:
    # The markup changed: review blocks are there but none has a body we can read.
    broken = _review_html("a", "Great.").replace("jdgm-rev__body", "jdgm-rev__content")
    source, _ = _source([_page(broken)])
    with pytest.raises(SourceError) as error:
        await source.fetch(_product(), Circle.CANADA)
    assert error.value.message == "reviews present but none parsed"


async def test_widget_404_says_store_may_not_use_judgeme() -> None:
    source, _ = _source(status=404)
    with pytest.raises(SourceError) as error:
        await source.fetch(_product(), Circle.CANADA)
    assert "the store does not appear to use Judge.me (or the endpoint changed)" in (
        error.value.message
    )


async def test_429_message_is_friendly_and_not_retried() -> None:
    source, seen = _source(status=429)
    with pytest.raises(SourceError) as error:
        await source.fetch(_product(), Circle.CANADA)
    assert "rate-limiting requests; try again later" in error.value.message
    assert "mozilla" not in error.value.message.lower()
    assert len([r for r in seen if r.url.path.endswith("reviews_for_widget")]) == 1


async def test_requests_identify_the_tool_honestly() -> None:
    source, seen = _source([_fixture("judgeme_page1.json")])
    await source.fetch(_product(), Circle.CANADA)
    agents = {r.headers["User-Agent"] for r in seen}
    assert agents == {"python-review-finder/0.1 (personal research tool)"}


class FakePages:
    def __init__(self, page: LoadedPage | None = None, error: Exception | None = None) -> None:
        self.page = page
        self.error = error
        self.read_urls: list[str] = []

    async def read(self, url: str) -> LoadedPage:
        self.read_urls.append(url)
        if self.error:
            raise self.error
        assert self.page is not None
        return self.page


def _source_with_pages(pages: FakePages) -> tuple[JudgeMeSource, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path.endswith(".json"):
            return httpx.Response(200, json=PRODUCT_JSON)
        return httpx.Response(200, json=_fixture("judgeme_page2.json"))

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return JudgeMeSource(client, pages=pages), seen


async def test_product_json_is_read_through_the_browser_when_given() -> None:
    pages = FakePages(LoadedPage(url=URL + ".json", html=json.dumps(PRODUCT_JSON)))
    source, seen = _source_with_pages(pages)
    reviews = await source.fetch(_product(), Circle.CANADA)
    assert reviews
    assert pages.read_urls == [URL + ".json"]
    assert all(r.url.host == "cdn.judge.me" for r in seen)
    assert seen[0].url.params["product_id"] == "9211439743231"


async def test_browser_rate_limit_on_product_json_raises_source_error() -> None:
    pages = FakePages(LoadedPage(url=URL + ".json", html="", status=429))
    source, _ = _source_with_pages(pages)
    with pytest.raises(SourceError, match="rate-limiting requests; try again later"):
        await source.fetch(_product(), Circle.CANADA)


async def test_product_json_falls_back_to_http_when_browser_unavailable() -> None:
    pages = FakePages(error=BrowserError("the browser could not be started"))
    source, seen = _source_with_pages(pages)
    await source.fetch(_product(), Circle.CANADA)
    assert str(seen[0].url) == URL + ".json"


async def test_origin_comes_from_the_transparency_badge() -> None:
    source, _ = _source([_fixture("judgeme_page1.json"), _fixture("judgeme_page2.json")])
    reviews = await source.fetch(_product(), Circle.CANADA)
    assert sorted(r.origin or "" for r in reviews) == [
        "another_provider",
        "another_provider",
        "store_invitation",
        "store_visitor",
    ]


async def test_review_without_badge_has_no_origin() -> None:
    source, _ = _source([_page(_review_html("x1", "Nice rack"))])
    reviews = await source.fetch(_product(), Circle.CANADA)
    assert reviews[0].origin is None


def test_supports_a_canadian_store_on_a_com_domain() -> None:
    # Shopify writes the store's country in the page (Shopify.country): a .com URL alone
    # left Canadian brands such as frankandoak.com out.
    source, _ = _source()
    product = _product("https://www.eonfitfitness.com/products/x").model_copy(
        update={"store_country": "CA"}
    )
    assert source.supports(product, Circle.QUEBEC)
    assert not source.supports(product, Circle.USA)
