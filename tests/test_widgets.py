import json
from datetime import date
from pathlib import Path

import httpx
import pytest

from app.errors import SourceError
from app.models import Circle, Product
from app.sources.okendo import OkendoSource
from app.sources.stamped import StampedSource
from app.sources.widgets import detect_widgets, store_country
from app.sources.yotpo import YotpoSource

FIXTURES = Path(__file__).parent / "fixtures"
URL = "https://shop.example.ca/products/socks"
SUB = "b3974889-3333-4a2e-86bb-b6565d52bb7c"
YOTPO_KEY = "3fixx46VeDjeNx54EebjgdynTAXZQSD0PesVY1Hn"


def _fixture(name: str) -> object:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _product(
    widgets: dict[str, dict[str, str]], url: str = URL, store_country: str | None = None
) -> Product:
    return Product(
        url=url,
        title="Socks",
        brand="Shop",
        identifiers={},
        identified_by="title",
        widgets=widgets,
        store_country=store_country,
    )


def _client(responses: list[object]) -> tuple[httpx.AsyncClient, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        body = responses[len(seen) - 1] if len(seen) <= len(responses) else {}
        return httpx.Response(200, json=body)

    return httpx.AsyncClient(transport=httpx.MockTransport(handler)), seen


# --- detection ------------------------------------------------------------------------------


def test_detects_okendo_yotpo_and_stamped_with_their_public_keys() -> None:
    page = (
        f'<script>window.okeReviewsWidgetSettings = {{"subscriberId":"{SUB}"}}</script>'
        '<div data-oke-widget data-oke-reviews-product-id="shopify-8326298468538"></div>'
        f'<script src="https://cdn-widgetsrepository.yotpo.com/v1/loader/{YOTPO_KEY}"></script>'
        '<div class="stamped-x" data-api-key="pubkey-54Qe4p740S8EfNd69S10Ys039b25uX"></div>'
        '<div id="stamped-main-widget" data-product-id="9063852343508" data-name="x"></div>'
    )
    assert detect_widgets(URL, page, "8326298468538") == {
        "okendo": {"subscriber": SUB, "product": "shopify-8326298468538"},
        "yotpo": {"app_key": YOTPO_KEY, "product": "8326298468538"},
        "stamped": {
            "api_key": "pubkey-54Qe4p740S8EfNd69S10Ys039b25uX",
            "product": "9063852343508",
            "store": "shop.example.ca",
        },
    }


def test_detects_judgeme_from_its_markup() -> None:
    page = "<div class='jdgm-widget jdgm-review-widget' data-id='9211439743231'></div>"
    assert detect_widgets(URL, page, None) == {"judgeme": {}}


def test_page_without_widgets_detects_nothing() -> None:
    # The word alone (e.g. in a list of the theme's apps) is not a widget.
    assert detect_widgets(URL, "<p>okendo yotpo stamped</p>", "1") == {}


def test_widget_needing_the_shopify_id_is_skipped_without_it() -> None:
    page = f'<script src="https://staticw2.yotpo.com/{YOTPO_KEY}/widget.js"></script>'
    assert detect_widgets(URL, page, None) == {}
    assert detect_widgets(URL, page, "42") == {"yotpo": {"app_key": YOTPO_KEY, "product": "42"}}


def test_okendo_product_falls_back_to_the_shopify_id() -> None:
    page = f'<script>{{"subscriberId":"{SUB}"}}</script>'
    assert detect_widgets(URL, page, "7") == {"okendo": {"subscriber": SUB, "product": "shopify-7"}}


def test_reads_the_store_country_shopify_writes_in_the_page() -> None:
    page = '<script>Shopify.country = "CA";\nShopify.currency = {"active":"CAD"};</script>'
    assert store_country(page) == "CA"
    assert store_country("<p>no Shopify here</p>") is None


# --- which products and circles ------------------------------------------------------------

COM = "https://shop.example.com/products/socks"
OKENDO = {"okendo": {"subscriber": SUB, "product": "shopify-8326298468538"}}


@pytest.mark.parametrize(
    ("widgets", "url", "country", "circle", "expected"),
    [
        (OKENDO, URL, None, Circle.QUEBEC, True),
        (OKENDO, URL, None, Circle.CANADA, True),
        (OKENDO, URL, None, Circle.USA, False),
        ({}, URL, None, Circle.CANADA, False),  # the store does not use Okendo
        (OKENDO, COM, None, Circle.CANADA, False),
        (OKENDO, "https://shop.example.com/fr-ca/products/socks", None, Circle.QUEBEC, True),
        # A Canadian brand on a .com domain (frankandoak.com, provinceofcanada.com).
        (OKENDO, COM, "CA", Circle.QUEBEC, True),
        (OKENDO, COM, "CA", Circle.USA, False),
        (OKENDO, COM, "US", Circle.CANADA, False),
        (OKENDO, "https://www.amazon.ca/dp/B0F291YTTT", "CA", Circle.CANADA, False),
    ],
)
def test_supports_canadian_stores_using_the_widget(
    widgets: dict[str, dict[str, str]],
    url: str,
    country: str | None,
    circle: Circle,
    expected: bool,
) -> None:
    client, _ = _client([])
    assert OkendoSource(client).supports(_product(widgets, url, country), circle) is expected


# --- Okendo ---------------------------------------------------------------------------------


async def test_okendo_follows_next_url_and_keeps_only_this_product() -> None:
    client, seen = _client([_fixture("okendo_page1.json"), _fixture("okendo_page2.json")])
    reviews = await OkendoSource(client).fetch(_product(OKENDO), Circle.CANADA)
    assert [str(r.url) for r in seen] == [
        f"https://api.okendo.io/v1/stores/{SUB}/products/shopify-8326298468538/reviews"
        "?limit=25&orderBy=date+desc",
        "https://api.okendo.io/v1/stores/SUB/products/shopify-8326298468538/reviews"
        "?limit=25&orderBy=date%20desc&lastEvaluated=abc",
    ]
    # Okendo groups reviews of other products of the store's collection: they are left out.
    assert len(reviews) == 4
    assert all(r.id.startswith("okendo:") and r.source == "okendo" for r in reviews)
    assert all(r.url == URL and r.circle is Circle.CANADA for r in reviews)
    first = reviews[0]
    assert (first.rating, first.language, first.verified) == (5, "fr", True)
    assert (first.title, first.date) == ("Bas très Comfo 👍", date(2026, 9, 1))
    assert reviews[3].verified is None  # Okendo leaves isVerified out
    assert [r.origin for r in reviews] == [
        "syndicated",  # syndicatedFromSubscriberId: copied from another store of the brand
        "incentivized",  # isIncentivized
        "incentivized",  # incentivized and syndicated: the incentive is the stronger signal
        "another_provider",  # externalProvider: imported
    ]


async def test_okendo_quebec_keeps_the_french_review() -> None:
    client, _ = _client([_fixture("okendo_page1.json"), _fixture("okendo_page2.json")])
    reviews = await OkendoSource(client).fetch(_product(OKENDO), Circle.QUEBEC)
    assert [r.language for r in reviews] == ["fr"]
    assert reviews[0].circle is Circle.QUEBEC


async def test_widget_language_is_corrected_to_french() -> None:
    item = {
        "reviewId": "r1",
        "productId": "shopify-8326298468538",
        "rating": 5,
        "body": "Très bonne qualité, je les recommande pour le travail et pour la maison.",
        "languageCode": "en",
    }
    client, _ = _client([{"reviews": [item]}])
    [review] = await OkendoSource(client).fetch(_product(OKENDO), Circle.CANADA)
    assert review.language == "fr"


async def test_okendo_photos() -> None:
    item = {
        "reviewId": "r1",
        "productId": "shopify-8326298468538",
        "rating": 4,
        "body": "Nice",
        "reviewer": {},
        "media": [
            {"type": "image", "fullSizeUrl": "https://d3hw6dc1ow8pp2.cloudfront.net/a.jpg"},
            {"type": "video", "fullSizeUrl": "https://x/v.mp4"},
            {"type": "image", "largeUrl": "javascript:alert(1)"},
        ],
    }
    client, _ = _client([{"reviews": [item]}])
    [review] = await OkendoSource(client).fetch(_product(OKENDO), Circle.CANADA)
    assert review.photo_urls == ["https://d3hw6dc1ow8pp2.cloudfront.net/a.jpg"]


async def test_okendo_cap_stops_paging() -> None:
    page = _fixture("okendo_page1.json")
    client, seen = _client([page] * 10)
    await OkendoSource(client, max_reviews=3).fetch(_product(OKENDO), Circle.CANADA)
    assert len(seen) == 1  # 3 items read: the cap is reached


async def test_items_present_but_none_parsed_is_an_error() -> None:
    client, _ = _client([{"reviews": [{"productId": "shopify-8326298468538"}]}])
    with pytest.raises(SourceError, match="none parsed"):
        await OkendoSource(client).fetch(_product(OKENDO), Circle.CANADA)


async def test_http_error_is_a_source_error() -> None:
    client = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(500)))
    with pytest.raises(SourceError) as info:
        await OkendoSource(client).fetch(_product(OKENDO), Circle.CANADA)
    assert info.value.source == "okendo"


# --- Yotpo ----------------------------------------------------------------------------------

YOTPO = {"yotpo": {"app_key": YOTPO_KEY, "product": "8747341709490"}}


async def test_yotpo_pages_until_the_total_and_reads_fields() -> None:
    client, seen = _client([_fixture("yotpo_page1.json"), _fixture("yotpo_page2.json")])
    reviews = await YotpoSource(client, per_page=2).fetch(_product(YOTPO), Circle.CANADA)
    base = f"https://api-cdn.yotpo.com/v1/widget/{YOTPO_KEY}/products/8747341709490/reviews.json"
    assert [str(r.url) for r in seen] == [f"{base}?per_page=2&page=1", f"{base}?per_page=2&page=2"]
    assert len(reviews) == 3
    assert reviews[0].id == "yotpo:932011697"
    assert (reviews[0].rating, reviews[0].title, reviews[0].body) == (
        5,
        "great shirt",
        "great shirt",
    )
    assert reviews[0].verified is True
    assert reviews[0].date == date(2026, 12, 6)
    assert reviews[0].language == "en"


async def test_yotpo_keeps_only_this_product_and_reads_photos_and_origin() -> None:
    payload = _fixture("yotpo_page1.json")
    assert isinstance(payload, dict)
    response = payload["response"]
    response["pagination"] = {"page": 1, "per_page": 2, "total": 2}
    response["products"].append({"id": 99, "domain_key": "111", "name": "Other"})
    response["reviews"][1]["product_id"] = 99
    response["reviews"][0]["images_data"] = [
        {
            "id": 1,
            "thumb_url": "https://cdn-yotpo-images-production.yotpo.com/t.jpg",
            "original_url": "https://cdn-yotpo-images-production.yotpo.com/o.jpg",
        }
    ]
    response["reviews"][0]["is_incentivized"] = True
    client, _ = _client([payload])
    reviews = await YotpoSource(client, per_page=2).fetch(_product(YOTPO), Circle.CANADA)
    assert [r.id for r in reviews] == ["yotpo:932011697"]
    assert reviews[0].photo_urls == ["https://cdn-yotpo-images-production.yotpo.com/o.jpg"]
    assert reviews[0].origin == "incentivized"


# --- Stamped --------------------------------------------------------------------------------

STAMPED = {
    "stamped": {
        "api_key": "pubkey-54Qe4p740S8EfNd69S10Ys039b25uX",
        "product": "9063852343508",
        "store": "shop.example.ca",
    }
}


async def test_stamped_keeps_only_this_product_with_country_and_date() -> None:
    client, seen = _client([_fixture("stamped_page1.json")])
    reviews = await StampedSource(client).fetch(_product(STAMPED), Circle.CANADA)
    assert str(seen[0].url) == (
        "https://stamped.io/api/widget/reviews?productId=9063852343508"
        "&apiKey=pubkey-54Qe4p740S8EfNd69S10Ys039b25uX&storeUrl=shop.example.ca"
        "&page=1&take=50&sortReviews=recent"
    )
    assert [r.id for r in reviews] == ["stamped:161391292", "stamped:160962084"]
    assert [r.author_country for r in reviews] == ["United States", "Canada"]
    assert reviews[0].date == date(2026, 4, 28)  # MM/DD/YYYY
    assert reviews[0].rating == 5


async def test_stamped_photos_from_a_list_or_a_comma_separated_string() -> None:
    base = {"id": 1, "productId": 9063852343508, "reviewRating": 5, "reviewMessage": "ok"}
    items = [
        {**base, "reviewUserPhotos": "https://cdn.stamped.io/a.jpg, https://cdn.stamped.io/b.jpg"},
        {**base, "id": 2, "reviewUserPhotos": ["https://cdn.stamped.io/c.jpg"]},
    ]
    client, _ = _client([{"page": 1, "total": 2, "data": items}])
    reviews = await StampedSource(client).fetch(_product(STAMPED), Circle.CANADA)
    assert [r.photo_urls for r in reviews] == [
        ["https://cdn.stamped.io/a.jpg", "https://cdn.stamped.io/b.jpg"],
        ["https://cdn.stamped.io/c.jpg"],
    ]
