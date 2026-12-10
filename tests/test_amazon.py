import unicodedata
from datetime import date
from pathlib import Path

import pytest

from app.browser import LoadedPage
from app.errors import BrowserError, CaptchaDetected, LoginRequired, SourceError
from app.models import Circle, Product
from app.sources.amazon import (
    SELECTORS,
    AmazonSource,
    asin_from_url,
    match_search_result,
    parse_product_page,
    parse_review_date,
    parse_reviews,
    parse_search_results,
    product_from_url,
    raise_if_blocked,
)

FIXTURES = Path(__file__).parent / "fixtures"
REVIEWS_CA = "https://www.amazon.ca/product-reviews/B0TESTASIN"


def _html(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def _product(
    identifiers: dict[str, str] | None = None,
    title: str = "EonfitOmni E2 2.0 Power Rack",
    brand: str | None = "Eonfit Fitness",
) -> Product:
    return Product(
        url="https://www.eonfitfitness.com/en-ca/products/eonfitomni-e2-2-0-power-rack-ca",
        title=title,
        brand=brand,
        identifiers=identifiers if identifiers is not None else {"asin": "B0TESTASIN"},
        identified_by="sku",
    )


class FakeSession:
    def __init__(self, pages: dict[str, str], final_urls: dict[str, str] | None = None) -> None:
        self.pages = pages
        self.final_urls = final_urls or {}
        self.loaded: list[str] = []
        self.more: list[tuple[str, str, str, int, float]] = []
        self.stopped: Exception | None = None

    async def load(self, url: str) -> LoadedPage:
        if self.stopped:
            raise self.stopped
        self.loaded.append(url)
        return LoadedPage(url=self.final_urls.get(url, url), html=self.pages.get(url, "<html/>"))

    async def load_more(
        self, url: str, button: str, items: str, clicks: int, pause: float
    ) -> LoadedPage:
        # The fake's page for ``url`` stands for the page after every "show more" click.
        self.more.append((url, button, items, clicks, pause))
        return await self.load(url)

    def stop(self, error: Exception) -> None:
        self.stopped = error


class Sleeps:
    def __init__(self) -> None:
        self.calls: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.calls.append(seconds)


def _expanded(market_url: str = REVIEWS_CA) -> dict[str, str]:
    """The review page after "show more" added the second batch of reviews."""
    page = _html("amazon_reviews_page1.html") + _html("amazon_reviews_page2.html")
    return {market_url: page}


# --- selectors and pure parsing ------------------------------------------------------------


def test_every_selector_lives_in_one_mapping() -> None:
    expected = {"review", "review_rating", "review_title", "review_body", "review_date"}
    assert expected <= set(SELECTORS)
    assert {"captcha", "sign_in", "product_title", "product_byline", "search_result"} <= set(
        SELECTORS
    )


def test_parse_reviews_reads_every_field() -> None:
    reviews = parse_reviews(
        _html("amazon_reviews_page1.html"), "amazon.ca", "https://www.amazon.ca", Circle.CANADA
    )
    assert [r.id for r in reviews] == [
        "amazon.ca:R1AAAAAAAAAAAA",
        "amazon.ca:R2BBBBBBBBBBBB",
        "amazon.ca:R3CCCCCCCCCCCC",
    ]
    first, french, foreign = reviews
    assert first.rating == 5.0
    assert first.title == "Solid rack & easy assembly"
    assert first.body == "Very sturdy, no wobble at all.\nTook two hours to build."
    assert first.date == date(2025, 3, 3)
    assert first.author_country == "Canada"
    assert first.verified is True
    # Full size, without the grey placeholder of a photo still loading (its data-src is used).
    assert first.photo_urls == [
        "https://m.media-amazon.com/images/I/71aaa.jpg",
        "https://m.media-amazon.com/images/I/71bbb.jpg",
        "https://m.media-amazon.com/images/I/71ccc.jpg",
    ]
    assert first.url == "https://www.amazon.ca/gp/customer-reviews/R1AAAAAAAAAAAA"
    assert first.language == "en"
    assert first.source == "amazon.ca"
    assert french.rating == 4.0
    assert french.title == "Très bon produit"
    assert french.date == date(2025, 2, 1)
    assert french.language == "fr"
    assert french.verified is True
    assert foreign.rating == 2.0
    assert foreign.title == "Bolts missing"
    assert foreign.author_country == "United States"
    assert foreign.verified is False
    assert foreign.photo_urls == []


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Reviewed in Canada on March 3, 2025", (date(2025, 3, 3), "Canada")),
        (
            "Reviewed in the United States on December 24, 2024",
            (date(2024, 12, 24), "United States"),
        ),
        ("Commenté au Canada le 3 mars 2025", (date(2025, 3, 3), "Canada")),
        ("Commenté aux États-Unis le 1er août 2024", (date(2024, 8, 1), "États-Unis")),
        ("Commenté en France le 12 décembre 2023", (date(2023, 12, 12), "France")),
        (
            unicodedata.normalize("NFD", "Commenté au Canada le 3 mars 2025"),
            (date(2025, 3, 3), "Canada"),
        ),
        (
            unicodedata.normalize("NFD", "Commenté au Canada le 1er décembre 2025"),
            (date(2025, 12, 1), "Canada"),
        ),
        ("Reviewed in Canada on Smarch 3, 2025", (None, "Canada")),
        ("something else", (None, None)),
    ],
)
def test_parse_review_date(text: str, expected: tuple[date | None, str | None]) -> None:
    assert parse_review_date(text) == expected


def test_asin_from_url() -> None:
    assert asin_from_url("https://www.amazon.ca/EonfitOmni-Rack/dp/B0TESTASIN/ref=sr_1_1?k=x") == (
        "B0TESTASIN"
    )
    assert asin_from_url("https://amazon.com/gp/product/B0TESTASIN") == "B0TESTASIN"
    assert asin_from_url("https://www.amazon.ca/product-reviews/B0TESTASIN") is None
    assert asin_from_url("https://www.eonfitfitness.com/dp/B0TESTASIN") is None
    assert asin_from_url("https://www.amazon.fr/dp/B0TESTASIN") is None


def test_product_from_url_uses_slug_and_asin() -> None:
    product = product_from_url("https://www.amazon.ca/EonfitOmni-E2-Power-Rack/dp/B0TESTASIN")
    assert product.title == "EonfitOmni E2 Power Rack"
    assert product.identifiers == {"asin": "B0TESTASIN"}
    assert product.identified_by == "asin"
    assert product_from_url("https://www.amazon.ca/dp/B0TESTASIN").title == "Amazon B0TESTASIN"


def test_parse_product_page() -> None:
    url = "https://www.amazon.ca/dp/B0TESTASIN"
    product = parse_product_page(url, _html("amazon_product.html"))
    assert product is not None
    assert product.title == "EonfitOmni E2 2.0 Power Rack with Pulley System"
    assert product.brand == "Eonfit"
    assert product.identifiers == {"asin": "B0TESTASIN"}
    assert product.identified_by == "asin"
    assert parse_product_page(url, "<html><body>nothing</body></html>") is None


# Shaped like amazon.ca's product page (checked 2026-12-07): photos in the image-block
# script ("hiRes"), "About this item" bullets, the detail bullets (with the invisible
# left-to-right marks Amazon puts around the colon) and the twister's variation data.
AMAZON_DETAILS_PAGE = """<html><body>
<span id="productTitle"> Eonfit E2 Power Rack </span>
<a id="bylineInfo">Brand: Eonfit</a>
<img id="landingImage" data-old-hires="https://m.media-amazon.com/images/I/61a._AC_SL1500_.jpg">
<script>
'colorImages': { 'initial': A.$.parseJSON('[{"hiRes":"https://m.media-amazon.com/images/I/61a._AC_SL1500_.jpg","large":"x"},{"hiRes":"https://m.media-amazon.com/images/I/71b._AC_SL1500_.jpg"},{"hiRes":null}]')}
"colorImages":{"Black STD":[{"hiRes":"https://m.media-amazon.com/images/I/61a._AC_SL1500_.jpg"}]}
</script>
<div id="feature-bullets"><ul>
<li><span class="a-list-item"> An All Around Power rack -- for beginners &amp; pros </span></li>
<li><span class="a-list-item">Accessories Included -- j-hooks x2</span></li>
</ul></div>
<div id="detailBullets_feature_div"><ul>
<li><span class="a-list-item"><span class="a-text-bold">Product Dimensions \u200f : \u200e</span>
<span>154.94 x 158.75 x 215.9 cm; 99.79 kg</span></span></li>
<li><span class="a-list-item"><span class="a-text-bold">Manufacturer \u200f : \u200e</span>
<span>EonfitOmni</span></span></li>
<li><span class="a-list-item"><span class="a-text-bold">ASIN \u200f : \u200e</span>
<span>B0F291YTTT</span></span></li>
<li><span class="a-list-item"><span class="a-text-bold">Customer Reviews:</span>
4.8 out of 5 stars</span></li>
</ul></div>
<script>
var dataToReturn = {
  "dimensionToAsinMap" : {"0_0":"B0F291YTTT","1_2":"B0FHH3RPPM"},
  "variationValues" : {"size_name":["PRO","STD"],"color_name":["Black","Red"]},
  "dimensions" : ["color_name","size_name"],
  "dimensionValuesDisplayData" : {"B0F291YTTT":["Black","PRO"],"B0FHH3RPPM":["Red","STD"]},
  "variationDisplayLabels" : {"size_name":"Size","color_name":"Colour Name"},
};
</script>
</body></html>"""


def test_parse_product_page_reads_photos_bullets_specs_and_variants() -> None:
    product = parse_product_page("https://www.amazon.ca/dp/B0F291YTTT", AMAZON_DETAILS_PAGE)
    assert product is not None
    assert product.images == [
        "https://m.media-amazon.com/images/I/61a._AC_SL1500_.jpg",
        "https://m.media-amazon.com/images/I/71b._AC_SL1500_.jpg",
    ]
    assert product.description == [
        "An All Around Power rack -- for beginners & pros",
        "Accessories Included -- j-hooks x2",
    ]
    # ASIN and the rating are shown elsewhere in the report.
    assert product.specs == {
        "Product Dimensions": "154.94 x 158.75 x 215.9 cm; 99.79 kg",
        "Manufacturer": "EonfitOmni",
    }
    assert [(o.name, o.values) for o in product.options] == [
        ("Colour Name", ["Black", "Red"]),
        ("Size", ["PRO", "STD"]),
    ]
    assert [(v.title, v.price, v.sku) for v in product.variants] == [
        ("Black / PRO", None, "B0F291YTTT"),
        ("Red / STD", None, "B0FHH3RPPM"),
    ]


def test_amazon_page_without_details_has_empty_details() -> None:
    product = parse_product_page(
        "https://www.amazon.ca/dp/B0TESTASIN",
        '<span id="productTitle">Rack</span><script>"variationValues" : {bad json</script>',
    )
    assert product is not None
    assert (product.images, product.description, product.specs) == ([], [], {})
    assert (product.options, product.variants) == ([], [])


def test_landing_image_is_used_when_no_hires_list() -> None:
    html = (
        '<span id="productTitle">Rack</span>'
        '<img id="landingImage" data-old-hires="https://m.media-amazon.com/images/I/61a.jpg">'
    )
    product = parse_product_page("https://www.amazon.ca/dp/B0TESTASIN", html)
    assert product is not None
    assert product.images == ["https://m.media-amazon.com/images/I/61a.jpg"]


@pytest.mark.parametrize(
    ("byline", "brand"),
    [
        ("Visit the Eonfit Store", "Eonfit"),
        ("Brand: Eonfit", "Eonfit"),
        ("Visiter la boutique Eonfit", "Eonfit"),
        ("Marque : Eonfit", "Eonfit"),
    ],
)
def test_byline_variants(byline: str, brand: str) -> None:
    html = f'<span id="productTitle">Rack</span><a id="bylineInfo">{byline}</a>'
    product = parse_product_page("https://www.amazon.ca/dp/B0TESTASIN", html)
    assert product is not None
    assert product.brand == brand


def test_parse_search_results_and_match() -> None:
    results = parse_search_results(_html("amazon_search.html"))
    assert [asin for asin, _ in results] == ["B0OTHERRACK", "B0WRONGEON", "B0TESTASIN"]
    assert match_search_result(_product({}), results) == "B0TESTASIN"


def test_match_needs_brand_and_model_token() -> None:
    results = [("B1", "Generic E2 2.0 Rack"), ("B2", "Eonfit Plate Tree")]
    assert match_search_result(_product({}), results) is None
    assert match_search_result(_product({}, brand=None), [("B3", "Eonfit E2 rack")]) is None


def test_model_token_needs_a_letter_and_a_digit() -> None:
    product = _product({}, title="Power Rack 2 with 50 lb plates", brand="Eonfit")
    assert match_search_result(product, [("B1", "Eonfit 50 lb bumper set 2 pack")]) is None
    assert match_search_result(_product({}), [("B2", "Eonfit 2.0 bench")]) is None
    assert match_search_result(_product({}), [("B3", "Eonfit E2 bench")]) == "B3"


def test_review_id_prefix_is_stripped_for_permalink() -> None:
    html = (
        '<div id="customer_review-R9ZZZZZZZZZZZZ" data-hook="review">'
        '<span data-hook="review-body">Great rack</span></div>'
    )
    (only,) = parse_reviews(html, "amazon.com", "https://www.amazon.com", Circle.USA)
    assert only.id == "amazon.com:R9ZZZZZZZZZZZZ"
    assert only.url == "https://www.amazon.com/gp/customer-reviews/R9ZZZZZZZZZZZZ"


def test_match_without_digits_needs_two_distinctive_words() -> None:
    product = _product({}, title="Omni Power Rack", brand="Eonfit")
    assert match_search_result(product, [("B1", "Eonfit Rack Storage")]) is None
    assert match_search_result(product, [("B2", "EONFIT Omni Power Rack")]) == "B2"


def _page(name: str, url: str = "https://www.amazon.ca/x") -> LoadedPage:
    return LoadedPage(url=url, html=_html(name))


def test_raise_if_blocked() -> None:
    with pytest.raises(CaptchaDetected):
        raise_if_blocked(
            LoadedPage(url="https://www.amazon.ca/x", html=_html("amazon_captcha.html"))
        )
    with pytest.raises(LoginRequired, match="review-finder login"):
        raise_if_blocked(
            LoadedPage(url="https://www.amazon.ca/x", html=_html("amazon_signin.html"))
        )
    with pytest.raises(LoginRequired):
        raise_if_blocked(LoadedPage(url="https://www.amazon.ca/ap/signin?openid=x", html="<html/>"))
    raise_if_blocked(
        LoadedPage(url="https://www.amazon.ca/x", html=_html("amazon_reviews_page1.html"))
    )


# --- the source ----------------------------------------------------------------------------


def test_names_markets_and_circles() -> None:
    session = FakeSession({})
    ca = AmazonSource(session, "ca")
    com = AmazonSource(session, "com")
    assert (ca.name, com.name) == ("amazon.ca", "amazon.com")
    assert ca.is_store and com.is_store
    product = _product()
    # amazon.ca also shows the reviews written in the United States: it feeds the USA circle.
    assert [c for c in Circle if ca.supports(product, c)] == [
        Circle.QUEBEC,
        Circle.CANADA,
        Circle.USA,
    ]
    assert [c for c in Circle if com.supports(product, c)] == [Circle.USA]
    with pytest.raises(ValueError):
        AmazonSource(session, "fr")


async def test_reviews_page_is_expanded_with_show_more_clicks() -> None:
    # Amazon ignores ?pageNumber= (page 2 repeats page 1); more reviews come from its
    # "Show 10 more reviews" button, clicked in the browser with a pause before each click.
    session = FakeSession(_expanded())
    sleeps = Sleeps()
    reviews = await AmazonSource(session, "ca", sleep=sleeps).fetch(_product(), Circle.CANADA)
    assert session.more == [
        (REVIEWS_CA, '[data-hook="show-more-button"]', '[data-hook="review"]', 4, 3.0)
    ]
    assert len(reviews) == 3  # the "Reviewed in the United States" review is not amazon.ca's
    assert all(r.circle is Circle.CANADA for r in reviews)
    assert len(sleeps.calls) == 1
    assert all(s >= 3 for s in sleeps.calls)


FRANCE_REVIEW = (
    '<div id="R5EEEEEEEEEEEE" data-hook="review">'
    '<span data-hook="review-date">Commenté en France le 12 décembre 2023</span>'
    '<span data-hook="review-body">Le produit est très bien et facile.</span></div>'
)


async def test_ca_market_keeps_only_canadian_reviews() -> None:
    page1 = _html("amazon_reviews_page1.html").replace(
        '<div class="a-form-actions', FRANCE_REVIEW + '<div class="a-form-actions'
    )
    pages = {REVIEWS_CA: page1 + _html("amazon_reviews_page2.html")}
    source = AmazonSource(FakeSession(pages), "ca", sleep=Sleeps())
    canada = await source.fetch(_product(), Circle.CANADA)
    quebec = await source.fetch(_product(), Circle.QUEBEC)
    ids = {r.id for r in canada}
    assert "amazon.ca:R3CCCCCCCCCCCC" not in ids  # Reviewed in the United States
    assert "amazon.ca:R5EEEEEEEEEEEE" not in ids  # Commenté en France
    assert len(canada) == 3
    assert [r.id for r in quebec] == ["amazon.ca:R2BBBBBBBBBBBB"]


async def test_com_market_keeps_only_us_reviews() -> None:
    reviews_com = "https://www.amazon.com/product-reviews/B0TESTASIN"
    us_fr = (
        '<div id="R6FFFFFFFFFFFF" data-hook="review">'
        '<span data-hook="review-date">Commenté aux États-Unis le 3 mars 2025</span>'
        '<span data-hook="review-body">Très bon.</span></div>'
    )
    unknown = (
        '<div id="R7GGGGGGGGGGGG" data-hook="review"><span data-hook="review-body">ok</span></div>'
    )
    page = _html("amazon_reviews_page1.html").replace(
        '<div class="a-form-actions', us_fr + unknown + '<div class="a-form-actions'
    )
    source = AmazonSource(FakeSession({reviews_com: page}), "com", sleep=Sleeps())
    usa = await source.fetch(_product(), Circle.USA)
    assert [r.id for r in usa] == [
        "amazon.com:R3CCCCCCCCCCCC",
        "amazon.com:R6FFFFFFFFFFFF",
        "amazon.com:R7GGGGGGGGGGGG",
    ]


async def test_quebec_keeps_french_or_quebec_location_and_reuses_pages() -> None:
    session = FakeSession(_expanded())
    source = AmazonSource(session, "ca", sleep=Sleeps())
    canada = await source.fetch(_product(), Circle.CANADA)
    quebec = await source.fetch(_product(), Circle.QUEBEC)
    assert len(canada) == 3
    assert [r.id for r in quebec] == ["amazon.ca:R2BBBBBBBBBBBB"]
    assert quebec[0].circle is Circle.QUEBEC
    assert len(session.loaded) == 1  # the second circle reused the page already read


async def test_max_pages_caps_show_more_clicks() -> None:
    session = FakeSession(_expanded())
    await AmazonSource(session, "ca", sleep=Sleeps(), max_pages=3).fetch(_product(), Circle.CANADA)
    assert [clicks for *_, clicks, _ in session.more] == [2]  # first batch + 2 more


async def test_repeated_review_is_kept_once() -> None:
    page1 = _html("amazon_reviews_page1.html")
    session = FakeSession({REVIEWS_CA: page1 + page1})
    reviews = await AmazonSource(session, "ca", sleep=Sleeps()).fetch(_product(), Circle.CANADA)
    assert len(reviews) == 2  # page 1 minus its "Reviewed in the United States" review


async def test_captcha_raises_and_stops_the_session() -> None:
    session = FakeSession({REVIEWS_CA: _html("amazon_captcha.html")})
    source = AmazonSource(session, "ca", sleep=Sleeps())
    with pytest.raises(CaptchaDetected):
        await source.fetch(_product(), Circle.CANADA)
    assert isinstance(session.stopped, CaptchaDetected)
    with pytest.raises(CaptchaDetected):
        await AmazonSource(session, "com", sleep=Sleeps()).fetch(_product(), Circle.USA)
    assert session.loaded == [REVIEWS_CA]


async def test_sign_in_redirect_raises_login_required_and_is_remembered() -> None:
    session = FakeSession(
        {REVIEWS_CA: _html("amazon_signin.html")},
        final_urls={REVIEWS_CA: "https://www.amazon.ca/ap/signin?openid.return_to=x"},
    )
    source = AmazonSource(session, "ca", sleep=Sleeps())
    with pytest.raises(LoginRequired, match="review-finder login --market ca"):
        await source.fetch(_product(), Circle.QUEBEC)
    with pytest.raises(LoginRequired):
        await source.fetch(_product(), Circle.CANADA)
    assert len(session.loaded) == 1


async def test_browser_failure_becomes_source_error() -> None:
    class Broken(FakeSession):
        async def load(self, url: str) -> LoadedPage:
            raise BrowserError("Chrome could not be started")

        async def load_more(
            self, url: str, button: str, items: str, clicks: int, pause: float
        ) -> LoadedPage:
            raise BrowserError("Chrome could not be started")

    with pytest.raises(SourceError, match="Chrome could not be started") as info:
        await AmazonSource(Broken({}), "com", sleep=Sleeps()).fetch(_product(), Circle.USA)
    assert info.value.source == "amazon.com"


async def test_reviews_present_but_none_parsed_is_an_error() -> None:
    html = '<div data-hook="review" id="R1"><span>no body hook here</span></div>'
    session = FakeSession({REVIEWS_CA: html})
    with pytest.raises(SourceError, match="none parsed"):
        await AmazonSource(session, "ca", sleep=Sleeps()).fetch(_product(), Circle.CANADA)


async def test_no_asin_searches_by_brand_and_model() -> None:
    search = "https://www.amazon.ca/s?k=Eonfit+Fitness+EonfitOmni+E2+2.0+Power+Rack"
    pages = {search: _html("amazon_search.html"), **_expanded()}
    session = FakeSession(pages)
    source = AmazonSource(session, "ca", sleep=Sleeps())
    reviews = await source.fetch(_product({}), Circle.CANADA)
    assert session.loaded[0] == search
    assert len(reviews) == 3
    await source.fetch(_product({}), Circle.QUEBEC)
    assert session.loaded.count(search) == 1


async def test_product_page_is_the_one_found_by_searching() -> None:
    search = "https://www.amazon.ca/s?k=Eonfit+Fitness+EonfitOmni+E2+2.0+Power+Rack"
    source = AmazonSource(
        FakeSession({search: _html("amazon_search.html"), **_expanded()}), "ca", sleep=Sleeps()
    )
    assert source.product_page(_product({})) is None
    await source.fetch(_product({}), Circle.CANADA)
    assert source.product_page(_product({})) == "https://www.amazon.ca/dp/B0TESTASIN"


async def test_no_product_page_without_a_match() -> None:
    search = "https://www.amazon.ca/s?k=Eonfit+Fitness+EonfitOmni+E2+2.0+Power+Rack"
    session = FakeSession({search: "<html><body>no results</body></html>"})
    source = AmazonSource(session, "ca", sleep=Sleeps())
    await source.fetch(_product({}), Circle.CANADA)
    assert source.product_page(_product({})) is None


async def test_no_match_in_search_returns_nothing() -> None:
    search = "https://www.amazon.ca/s?k=Eonfit+Fitness+EonfitOmni+E2+2.0+Power+Rack"
    session = FakeSession({search: "<html><body>no results</body></html>"})
    source = AmazonSource(session, "ca", sleep=Sleeps())
    assert source.supports(_product({}), Circle.CANADA)
    assert await source.fetch(_product({}), Circle.CANADA) == []
    assert session.loaded == [search]


async def test_no_brand_skips_search() -> None:
    session = FakeSession({})
    assert (
        await AmazonSource(session, "ca", sleep=Sleeps()).fetch(
            _product({}, brand=None), Circle.CANADA
        )
        == []
    )
    assert session.loaded == []


async def test_brand_already_in_title_is_not_repeated_in_search() -> None:
    session = FakeSession({})
    product = _product({}, title="Eonfit Omni E2 Rack", brand="Eonfit")
    await AmazonSource(session, "com", sleep=Sleeps()).fetch(product, Circle.USA)
    assert session.loaded == ["https://www.amazon.com/s?k=Eonfit+Omni+E2+Rack"]


async def test_ca_market_gives_usa_circle_the_reviews_written_in_the_united_states() -> None:
    unknown = (
        '<div id="R7GGGGGGGGGGGG" data-hook="review"><span data-hook="review-body">ok</span></div>'
    )
    page = _expanded()[REVIEWS_CA].replace(
        '<div class="a-form-actions', unknown + '<div class="a-form-actions', 1
    )
    session = FakeSession({REVIEWS_CA: page})
    source = AmazonSource(session, "ca", sleep=Sleeps())
    canada = await source.fetch(_product(), Circle.CANADA)
    usa = await source.fetch(_product(), Circle.USA)
    assert [r.id for r in usa] == ["amazon.ca:R3CCCCCCCCCCCC"]  # "Reviewed in the United States"
    assert usa[0].circle is Circle.USA
    # A review without a country stays with amazon.ca's own circles only.
    assert "amazon.ca:R7GGGGGGGGGGGG" in {r.id for r in canada}
    assert len(session.loaded) == 1  # the USA circle reused the page already read
