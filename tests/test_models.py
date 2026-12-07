from datetime import date

import pytest
from pydantic import ValidationError

from app.errors import (
    CaptchaDetected,
    LoginRequired,
    ProductNotFound,
    ReviewFinderError,
    SourceError,
)
from app.models import (
    Circle,
    CircleSummary,
    Claim,
    Product,
    Report,
    Review,
    SourceResult,
)


def make_review(**overrides: object) -> Review:
    data: dict[str, object] = {
        "id": "reddit:abc",
        "source": "reddit",
        "circle": Circle.QUEBEC,
        "rating": None,
        "title": None,
        "body": "Great product",
        "language": "fr",
        "author_country": "CA-QC",
        "date": date(2026, 1, 2),
        "verified": None,
        "photo_urls": [],
        "url": None,
    }
    data.update(overrides)
    return Review.model_validate(data)


def make_product() -> Product:
    return Product(
        url="https://x.test/p",
        title="Widget",
        brand=None,
        identifiers={"gtin": "123"},
        identified_by="gtin",
    )


def test_review_requires_non_empty_body() -> None:
    with pytest.raises(ValidationError):
        make_review(body="")


def test_review_id_must_start_with_source_prefix() -> None:
    with pytest.raises(ValidationError):
        make_review(id="amazon:abc", source="reddit")
    assert make_review(id="reddit:abc").id == "reddit:abc"


def test_review_is_immutable() -> None:
    review = make_review()
    with pytest.raises(ValidationError):
        review.body = "other"


def test_claim_requires_review_ids() -> None:
    with pytest.raises(ValidationError):
        Claim(text="x", review_ids=[])
    assert Claim(text="x", review_ids=["reddit:abc"]).review_ids == ["reddit:abc"]


def test_source_result_with_error_and_no_reviews_is_valid() -> None:
    result = SourceResult(source="reddit", circle=Circle.USA, reviews=[], error="boom")
    assert result.error == "boom"
    assert result.reviews == []


def test_product_identified_by_is_restricted() -> None:
    with pytest.raises(ValidationError):
        Product.model_validate(
            {"url": "u", "title": "t", "brand": None, "identifiers": {}, "identified_by": "upc"}
        )


def test_report_round_trip() -> None:
    summary = CircleSummary(
        circle=Circle.CANADA,
        pros=[Claim(text="p", review_ids=["reddit:abc"])],
        cons=[],
        recurring_complaints=[],
        fake_signals=[],
        evidence_count=1,
    )
    report = Report(
        product=make_product(),
        summaries=[summary],
        unavailable=["amazon"],
        verdict="ok",
        contradictions=[],
    )
    assert Report.model_validate_json(report.model_dump_json()) == report


def test_circle_values() -> None:
    assert [c.name for c in Circle] == ["QUEBEC", "CANADA", "USA"]


def test_errors_hierarchy() -> None:
    err = SourceError("reddit", "down")
    assert isinstance(err, ReviewFinderError)
    assert err.source == "reddit"
    assert err.message == "down"
    assert "reddit" in str(err)
    for cls in (ProductNotFound, LoginRequired, CaptchaDetected):
        assert issubclass(cls, ReviewFinderError)
