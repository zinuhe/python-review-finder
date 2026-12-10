from datetime import date
from enum import StrEnum
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Frozen(BaseModel):
    model_config = ConfigDict(frozen=True)


class Circle(StrEnum):
    QUEBEC = "quebec"
    CANADA = "canada"
    USA = "usa"


class ProductOption(Frozen):
    name: str
    values: list[str]


class Variant(Frozen):
    title: str
    price: str | None = None
    sku: str | None = None


class Product(Frozen):
    # The URL exactly as the user gave it.
    url: str
    title: str
    brand: str | None
    identifiers: dict[str, str]
    identified_by: Literal["gtin", "asin", "sku", "title"]
    # What the store page says about the product (for the report; never used to search).
    images: list[str] = []
    description: list[str] = []
    options: list[ProductOption] = []
    variants: list[Variant] = []
    # Technical details as the store labels them, e.g. {"Product Dimensions": "..."}.
    specs: dict[str, str] = {}
    # Review widgets on the store page and their public ids,
    # e.g. {"okendo": {"subscriber": ..., "product": ...}}.
    widgets: dict[str, dict[str, str]] = {}
    # The country a Shopify store writes in its page (Shopify.country), e.g. "CA".
    store_country: str | None = None


class Review(Frozen):
    id: str
    source: str
    circle: Circle
    rating: float | None
    title: str | None
    body: str = Field(min_length=1)
    language: str | None
    author_country: str | None
    date: date | None
    verified: bool | None
    photo_urls: list[str]
    url: str | None
    # How the source says it got the review, e.g. Judge.me's "another_provider" (imported from
    # another platform), "store_visitor" or "store_invitation". None when the source does not say.
    origin: str | None = None

    @model_validator(mode="after")
    def _id_has_source_prefix(self) -> Self:
        if not self.id.startswith(f"{self.source}:"):
            raise ValueError(f"review id {self.id!r} must start with '{self.source}:'")
        return self


class SourceResult(Frozen):
    source: str
    circle: Circle
    reviews: list[Review]
    error: str | None
    # The product page the source found by searching (e.g. amazon.ca's /dp/<ASIN>), if any.
    product_page: str | None = None


class Claim(Frozen):
    text: str
    review_ids: list[str] = Field(min_length=1)


class Suspect(Frozen):
    """A review the model finds suspicious, with its reason (a hint, never a verdict)."""

    review_id: str
    reason: str = Field(min_length=1)


class CircleSummary(Frozen):
    circle: Circle
    pros: list[Claim]
    cons: list[Claim]
    recurring_complaints: list[Claim]
    fake_signals: list[str]
    evidence_count: int
    suspects: list[Suspect] = []
    # True when the circle had reviews but the model could not summarize them.
    summary_failed: bool = False


class Video(Frozen):
    """A video about the product (a link for the reader, not evidence for the summaries)."""

    id: str
    title: str
    channel: str
    url: str
    # As the source gives it: a date ("2025-09-26") or a relative text ("1y ago").
    published: str | None = None
    views: int | None = None
    duration: str | None = None


class Report(Frozen):
    product: Product
    summaries: list[CircleSummary]
    unavailable: list[str]
    verdict: str
    contradictions: list[str]
    videos: list[Video] = []
    # Product pages other sources found by searching, by source (e.g. {"amazon.ca": url}).
    product_pages: dict[str, str] = {}
