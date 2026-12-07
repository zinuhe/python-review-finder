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


class Product(Frozen):
    url: str
    title: str
    brand: str | None
    identifiers: dict[str, str]
    identified_by: Literal["gtin", "asin", "sku", "title"]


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


class Claim(Frozen):
    text: str
    review_ids: list[str] = Field(min_length=1)


class CircleSummary(Frozen):
    circle: Circle
    pros: list[Claim]
    cons: list[Claim]
    recurring_complaints: list[Claim]
    fake_signals: list[str]
    evidence_count: int
    # True when the circle had reviews but the model could not summarize them.
    summary_failed: bool = False


class Report(Frozen):
    product: Product
    summaries: list[CircleSummary]
    unavailable: list[str]
    verdict: str
    contradictions: list[str]
