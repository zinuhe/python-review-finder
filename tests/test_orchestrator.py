import logging
from pathlib import Path

import pytest
from pydantic_ai.exceptions import UnexpectedModelBehavior

from app.cache import FileCache
from app.errors import CaptchaDetected, ProductNotFound, SourceError
from app.models import Circle, CircleSummary, Product, Review, SourceResult
from app.orchestrator import ReviewFinder
from app.sources.base import ReviewSource
from app.sources.registry import SourceRegistry

PRODUCT = Product(
    url="https://shop/p",
    title="Widget",
    brand="Acme",
    identifiers={"gtin": "123"},
    identified_by="gtin",
)


def review(
    source: str, native: str, circle: Circle, body: str = "good", origin: str | None = None
) -> Review:
    return Review(
        id=f"{source}:{native}",
        source=source,
        circle=circle,
        rating=5,
        title=None,
        body=body,
        language="en",
        author_country=None,
        date=None,
        verified=None,
        photo_urls=[],
        url=None,
        origin=origin,
    )


class FakeSource(ReviewSource):
    def __init__(
        self,
        name: str,
        *,
        store: bool = True,
        circles: frozenset[Circle] = frozenset(Circle),
        error: str | None = None,
        native_ids: tuple[str, ...] = ("1",),
        bodies: tuple[str, ...] = (),
        origin: str | None = None,
        page: str | None = None,
    ) -> None:
        self.name = name
        self.is_store = store
        self._circles = circles
        self._error = error
        self._native_ids = native_ids
        self._bodies = bodies or ("good",) * len(native_ids)
        self._origin = origin
        self._page = page
        self.calls: list[Circle] = []

    def supports(self, product: Product, circle: Circle) -> bool:
        return circle in self._circles

    async def fetch(self, product: Product, circle: Circle) -> list[Review]:
        self.calls.append(circle)
        if self._error:
            raise SourceError(self.name, self._error)
        return [
            review(self.name, n, circle, body, self._origin)
            for n, body in zip(self._native_ids, self._bodies, strict=True)
        ]

    def product_page(self, product: Product) -> str | None:
        return self._page


class FakeIdentifier:
    async def identify(self, url: str) -> Product:
        if "bad" in url:
            raise ProductNotFound("nope")
        return PRODUCT


class FakeSummarizer:
    def __init__(self, failing: frozenset[Circle] = frozenset()) -> None:
        self.circles: list[Circle] = []
        self._failing = failing
        self.verdict_error: Exception | None = None

    async def summarize(
        self, product: Product, circle: Circle, reviews: list[Review]
    ) -> CircleSummary:
        self.circles.append(circle)
        if circle in self._failing:
            raise UnexpectedModelBehavior("model exploded")
        return CircleSummary(
            circle=circle,
            pros=[],
            cons=[],
            recurring_complaints=[],
            fake_signals=[],
            evidence_count=len(reviews),
        )

    async def verdict(
        self, product: Product, summaries: list[CircleSummary]
    ) -> tuple[str, list[str]]:
        if self.verdict_error:
            raise self.verdict_error
        return f"verdict:{[s.circle.value for s in summaries]}", ["c1"]

    async def preflight(self) -> None:
        return None


def finder(
    sources: list[ReviewSource], tmp_path: Path, summarizer: FakeSummarizer | None = None
) -> tuple[ReviewFinder, FakeSummarizer]:
    summ = summarizer or FakeSummarizer()
    return (
        ReviewFinder(FakeIdentifier(), SourceRegistry(sources), FileCache(tmp_path), summ),
        summ,
    )


async def test_circles_in_order_and_verdict(tmp_path: Path) -> None:
    f, summ = finder([FakeSource("shop")], tmp_path)
    report, by_id = await f.run("https://shop/p")
    assert [s.circle for s in report.summaries] == [Circle.QUEBEC, Circle.CANADA, Circle.USA]
    assert summ.circles == [Circle.QUEBEC, Circle.CANADA, Circle.USA]
    assert report.verdict == "verdict:['quebec', 'canada', 'usa']"
    assert report.contradictions == ["c1"]
    assert report.product == PRODUCT
    assert report.unavailable == []
    assert {c: set(r) for c, r in by_id.items()} == {c: {"shop:1"} for c in Circle}


async def test_each_circle_keeps_its_own_copy_of_a_shared_review(tmp_path: Path) -> None:
    f, _ = finder([FakeSource("shop")], tmp_path)
    _, by_circle = await f.run("https://shop/p")
    assert by_circle[Circle.QUEBEC]["shop:1"].circle is Circle.QUEBEC
    assert by_circle[Circle.CANADA]["shop:1"].circle is Circle.CANADA


async def test_failing_source_is_unavailable_and_rest_summarize(tmp_path: Path) -> None:
    f, _ = finder(
        [FakeSource("shop"), FakeSource("reddit", store=False, error="HTTP 403")], tmp_path
    )
    report, _ = await f.run("https://shop/p")
    assert "reddit (quebec): HTTP 403" in report.unavailable
    assert report.summaries[0].evidence_count == 1


async def test_second_run_uses_cache(tmp_path: Path) -> None:
    src = FakeSource("shop")
    f, _ = finder([src], tmp_path)
    await f.run("https://shop/p")
    await f.run("https://shop/p")
    assert len(src.calls) == 3  # one per circle, first run only


async def test_use_cache_false_refetches(tmp_path: Path) -> None:
    src = FakeSource("shop")
    f, _ = finder([src], tmp_path)
    await f.run("https://shop/p")
    await f.run("https://shop/p", use_cache=False)
    assert len(src.calls) == 6


async def test_errors_are_not_cached(tmp_path: Path) -> None:
    src = FakeSource("shop", error="boom")
    f, _ = finder([src], tmp_path)
    await f.run("https://shop/p")
    await f.run("https://shop/p")
    assert len(src.calls) == 6


async def test_usa_skipped_when_unsupported(tmp_path: Path) -> None:
    src = FakeSource("shop", circles=frozenset({Circle.QUEBEC, Circle.CANADA}))
    f, summ = finder([src], tmp_path)
    report, _ = await f.run("https://shop/p")
    assert [s.circle for s in report.summaries] == [Circle.QUEBEC, Circle.CANADA]
    assert summ.circles == [Circle.QUEBEC, Circle.CANADA]


async def test_usa_skipped_when_only_non_store_supports(tmp_path: Path) -> None:
    reddit = FakeSource("reddit", store=False)
    f, _ = finder([reddit], tmp_path)
    report, _ = await f.run("https://shop/p")
    assert Circle.USA not in [s.circle for s in report.summaries]
    assert Circle.USA not in reddit.calls


async def test_usa_runs_with_store_and_reddit(tmp_path: Path) -> None:
    shop = FakeSource("shop", circles=frozenset({Circle.USA}))
    reddit = FakeSource("reddit", store=False)
    f, _ = finder([shop, reddit], tmp_path)
    report, by_id = await f.run("https://shop/p")
    usa = report.summaries[-1]
    assert usa.circle == Circle.USA and usa.evidence_count == 2
    assert set(by_id[Circle.USA]) == {"shop:1", "reddit:1"}


async def test_same_amazon_review_from_two_markets_is_kept_once(tmp_path: Path) -> None:
    # Amazon review ids are the same on amazon.ca and amazon.com (the stores share reviews).
    ca = FakeSource("amazon.ca", native_ids=("R1", "R2"))
    com = FakeSource("amazon.com", circles=frozenset({Circle.USA}), native_ids=("R1", "R3"))
    f, _ = finder([ca, com], tmp_path)
    _, by_circle = await f.run("https://shop/p")
    assert set(by_circle[Circle.USA]) == {"amazon.ca:R1", "amazon.ca:R2", "amazon.com:R3"}


async def test_reviews_deduplicated_by_id(tmp_path: Path) -> None:
    src = FakeSource("shop", native_ids=("1", "1", "2"))
    f, _ = finder([src], tmp_path)
    report, by_id = await f.run("https://shop/p")
    assert report.summaries[0].evidence_count == 2
    assert set(by_id[Circle.QUEBEC]) == {"shop:1", "shop:2"}


async def test_summarizer_failure_recorded_and_run_continues(tmp_path: Path) -> None:
    f, _ = finder(
        [FakeSource("shop")], tmp_path, FakeSummarizer(failing=frozenset({Circle.CANADA}))
    )
    report, _ = await f.run("https://shop/p")
    assert "resumen (canada): model exploded" in report.unavailable
    canada = report.summaries[1]
    assert canada.circle == Circle.CANADA
    assert report.summaries[0].evidence_count == 1


async def test_failed_summary_keeps_evidence_count_and_is_flagged(tmp_path: Path) -> None:
    f, _ = finder(
        [FakeSource("shop", native_ids=("1", "2"))],
        tmp_path,
        FakeSummarizer(failing=frozenset({Circle.CANADA})),
    )
    report, _ = await f.run("https://shop/p")
    canada = report.summaries[1]
    assert canada.summary_failed is True
    assert canada.evidence_count == 2
    assert report.summaries[0].summary_failed is False


async def test_product_not_found_propagates(tmp_path: Path) -> None:
    f, _ = finder([FakeSource("shop")], tmp_path)
    with pytest.raises(ProductNotFound):
        await f.run("https://bad")


class BrokenCache(FileCache):
    def __init__(self, root: Path, *, get_fails: bool = False, put_fails: bool = False) -> None:
        super().__init__(root)
        self._get_fails = get_fails
        self._put_fails = put_fails

    def get(self, key: str, circle: Circle, source: str) -> SourceResult | None:
        if self._get_fails:
            raise OSError("unreadable")
        return super().get(key, circle, source)

    def put(self, key: str, result: SourceResult) -> None:
        if self._put_fails:
            raise OSError("disk full")
        super().put(key, result)


async def test_cache_write_failure_keeps_reviews(tmp_path: Path) -> None:
    f = ReviewFinder(
        FakeIdentifier(),
        SourceRegistry([FakeSource("shop")]),
        BrokenCache(tmp_path, put_fails=True),
        FakeSummarizer(),
    )
    report, by_id = await f.run("https://shop/p")
    assert report.unavailable == []
    assert "shop:1" in by_id[Circle.QUEBEC]
    assert report.summaries[0].evidence_count == 1


async def test_cache_read_failure_fetches_live(tmp_path: Path) -> None:
    src = FakeSource("shop")
    f = ReviewFinder(
        FakeIdentifier(),
        SourceRegistry([src]),
        BrokenCache(tmp_path, get_fails=True),
        FakeSummarizer(),
    )
    report, _ = await f.run("https://shop/p")
    assert report.unavailable == []
    assert len(src.calls) == 3


async def test_verdict_failure_does_not_abort(tmp_path: Path) -> None:
    f, summ = finder([FakeSource("shop")], tmp_path)
    summ.verdict_error = UnexpectedModelBehavior("bad output")
    report, _ = await f.run("https://shop/p")
    assert report.verdict == "No se pudo generar el veredicto."
    assert report.contradictions == []
    assert "veredicto: bad output" in report.unavailable
    assert len(report.summaries) == 3


async def test_cached_source_plus_live_failure_in_same_circle(tmp_path: Path) -> None:
    good = FakeSource("shop")
    f, _ = finder([good], tmp_path)
    await f.run("https://shop/p")
    bad = FakeSource("reddit", store=False, error="HTTP 403")
    f2, _ = finder([good, bad], tmp_path)
    report, by_id = await f2.run("https://shop/p")
    assert len(good.calls) == 3
    assert "reddit (quebec): HTTP 403" in report.unavailable
    assert report.summaries[0].evidence_count == 1
    assert "shop:1" in by_id[Circle.QUEBEC]


class DuplicatingSource(FakeSource):
    async def fetch(self, product: Product, circle: Circle) -> list[Review]:
        return [review("shop", "1", circle)]


async def test_same_id_from_two_sources_kept_once(tmp_path: Path) -> None:
    f, _ = finder([DuplicatingSource("a"), DuplicatingSource("b")], tmp_path)
    report, by_id = await f.run("https://shop/p")
    assert report.summaries[0].evidence_count == 1
    assert list(by_id[Circle.QUEBEC]) == ["shop:1"]


class CrashingSource(FakeSource):
    async def fetch(self, product: Product, circle: Circle) -> list[Review]:
        raise RuntimeError("parser bug")


def _records(caplog: pytest.LogCaptureFixture, text: str) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.name == "app.orchestrator" and text in r.getMessage()]


async def test_expected_source_error_logged_at_debug_with_traceback(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG, logger="app.orchestrator")
    f, _ = finder([FakeSource("shop", error="HTTP 403")], tmp_path)
    await f.run("https://shop/p")
    records = _records(caplog, "source shop failed")
    assert records
    assert all(r.levelno == logging.DEBUG and r.exc_info for r in records)


async def test_unexpected_source_error_logged_as_warning_with_traceback(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG, logger="app.orchestrator")
    f, _ = finder([CrashingSource("shop")], tmp_path)
    report, _ = await f.run("https://shop/p")
    assert "shop (quebec): parser bug" in report.unavailable
    records = _records(caplog, "source shop failed")
    assert records
    assert all(r.levelno == logging.WARNING and r.exc_info for r in records)


async def test_summary_failure_logged_with_traceback(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG, logger="app.orchestrator")
    f, _ = finder(
        [FakeSource("shop")], tmp_path, FakeSummarizer(failing=frozenset({Circle.QUEBEC}))
    )
    await f.run("https://shop/p")
    (record,) = _records(caplog, "summary failed for quebec")
    assert record.levelno == logging.WARNING and record.exc_info


async def test_verdict_failure_logged_with_traceback(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG, logger="app.orchestrator")
    f, summ = finder([FakeSource("shop")], tmp_path)
    summ.verdict_error = UnexpectedModelBehavior("bad output")
    await f.run("https://shop/p")
    (record,) = _records(caplog, "verdict failed")
    assert record.levelno == logging.WARNING and record.exc_info


class BlockedSource(FakeSource):
    async def fetch(self, product: Product, circle: Circle) -> list[Review]:
        raise CaptchaDetected("Amazon showed a robot check (CAPTCHA)")


async def test_captcha_is_an_expected_failure_reported_as_unavailable(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG, logger="app.orchestrator")
    f, _ = finder([BlockedSource("amazon.ca", circles=frozenset({Circle.CANADA}))], tmp_path)
    report, _ = await f.run("https://shop/p")
    assert "amazon.ca (canada): Amazon showed a robot check (CAPTCHA)" in report.unavailable
    records = _records(caplog, "source amazon.ca failed")
    assert records
    assert all(r.levelno == logging.DEBUG for r in records)


async def test_usa_skipped_when_store_sources_return_no_reviews(tmp_path: Path) -> None:
    shop = FakeSource("shop", circles=frozenset({Circle.USA}), native_ids=())
    reddit = FakeSource("reddit", store=False)
    f, summ = finder([shop, reddit], tmp_path)
    report, by_id = await f.run("https://shop/p")
    assert Circle.USA not in [s.circle for s in report.summaries]
    assert Circle.USA not in summ.circles
    assert Circle.USA not in reddit.calls
    assert Circle.USA not in by_id
    assert shop.calls == [Circle.USA]


async def test_usa_store_error_recorded_and_circle_skipped(tmp_path: Path) -> None:
    shop = FakeSource("shop", circles=frozenset({Circle.USA}), error="robot check")
    reddit = FakeSource("reddit", store=False)
    f, summ = finder([shop, reddit], tmp_path)
    report, _ = await f.run("https://shop/p")
    assert "shop (usa): robot check" in report.unavailable
    assert Circle.USA not in summ.circles
    assert Circle.USA not in reddit.calls


async def test_usa_with_store_reviews_also_fetches_community_sources(tmp_path: Path) -> None:
    shop = FakeSource("shop", circles=frozenset({Circle.USA}))
    reddit = FakeSource("reddit", store=False)
    f, summ = finder([shop, reddit], tmp_path)
    report, by_id = await f.run("https://shop/p")
    assert Circle.USA in reddit.calls
    assert Circle.USA in summ.circles
    assert set(by_id[Circle.USA]) == {"shop:1", "reddit:1"}


LONG = "I've used all types of gyms from commercial to home gyms and this one is great quality."


async def test_same_text_in_two_sources_is_kept_once_as_the_original(tmp_path: Path) -> None:
    # The store imported its Amazon reviews: the copy goes, the Amazon review stays.
    shop = FakeSource(
        "judge.me", native_ids=("1", "2"), bodies=(LONG, "other"), origin="another_provider"
    )
    amazon = FakeSource("amazon.ca", native_ids=("R1",), bodies=(LONG.upper() + "!",))
    f, _ = finder([shop, amazon], tmp_path)
    _, by_circle = await f.run("https://shop/p")
    assert set(by_circle[Circle.CANADA]) == {"judge.me:2", "amazon.ca:R1"}


async def test_same_text_keeps_the_first_when_neither_is_imported(tmp_path: Path) -> None:
    first = FakeSource("judge.me", bodies=(LONG,))
    second = FakeSource("amazon.ca", native_ids=("R1",), bodies=(LONG,))
    f, _ = finder([first, second], tmp_path)
    _, by_circle = await f.run("https://shop/p")
    assert set(by_circle[Circle.CANADA]) == {"judge.me:1"}


async def test_same_short_text_is_not_merged(tmp_path: Path) -> None:
    # "Great product!" from two people is two reviews.
    shop = FakeSource("judge.me", bodies=("Great product!",), origin="another_provider")
    amazon = FakeSource("amazon.ca", native_ids=("R1",), bodies=("Great product!",))
    f, _ = finder([shop, amazon], tmp_path)
    _, by_circle = await f.run("https://shop/p")
    assert set(by_circle[Circle.CANADA]) == {"judge.me:1", "amazon.ca:R1"}


async def test_product_pages_found_by_sources_reach_the_report_and_the_cache(
    tmp_path: Path,
) -> None:
    page = "https://www.amazon.ca/dp/B0TESTASIN"
    amazon = FakeSource("amazon.ca", native_ids=("R1",), page=page)
    f, _ = finder([amazon, FakeSource("shop")], tmp_path)
    report, _ = await f.run("https://shop/p")
    assert report.product_pages == {"amazon.ca": page}
    cached, _ = await f.run("https://shop/p")
    assert len(amazon.calls) == 3  # second run from the cache, the page with it
    assert cached.product_pages == {"amazon.ca": page}
