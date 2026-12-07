import asyncio
import logging
from typing import Protocol

from app.cache import FileCache, product_key
from app.errors import SourceError
from app.models import Circle, CircleSummary, Product, Report, Review, SourceResult
from app.sources.base import ReviewSource
from app.sources.registry import SourceRegistry
from app.summarizer import VERDICT_FAILED

logger = logging.getLogger(__name__)

CIRCLES = (Circle.QUEBEC, Circle.CANADA, Circle.USA)
# Labels of model failures in Report.unavailable (the rest of the entries are sources).
SUMMARY_LABEL = "resumen"
VERDICT_LABEL = "veredicto"


def is_model_failure(entry: str) -> bool:
    """True for a summary/verdict entry of Report.unavailable, False for a source entry."""
    return entry.startswith((f"{SUMMARY_LABEL} (", f"{VERDICT_LABEL}:"))


class Identifier(Protocol):
    async def identify(self, url: str) -> Product: ...


class SummarizerLike(Protocol):
    async def summarize(
        self, product: Product, circle: Circle, reviews: list[Review]
    ) -> CircleSummary: ...

    async def verdict(
        self, product: Product, summaries: list[CircleSummary]
    ) -> tuple[str, list[str]]: ...

    async def preflight(self) -> None: ...


def _reason(error: Exception) -> str:
    if isinstance(error, SourceError):
        return error.message
    return str(error) or type(error).__name__


class ReviewFinder:
    """Identifies the product, collects reviews per circle, summarizes and writes the verdict."""

    def __init__(
        self,
        identifier: Identifier,
        registry: SourceRegistry,
        cache: FileCache,
        summarizer: SummarizerLike,
    ) -> None:
        self._identifier = identifier
        self._registry = registry
        self._cache = cache
        self._summarizer = summarizer

    async def preflight(self) -> None:
        """Cheap check that the model is reachable, before any source is queried."""
        await self._summarizer.preflight()

    async def run(
        self, url: str, use_cache: bool = True
    ) -> tuple[Report, dict[Circle, dict[str, Review]]]:
        """Return the report and, per circle, the reviews it summarized (keyed by review id).

        The same review can reach several circles (a Quebec review is also Canadian); each
        circle keeps its own copy so that its photos and citations come from its own reviews.
        """
        product = await self._identifier.identify(url)
        key = product_key(product)
        summaries: list[CircleSummary] = []
        unavailable: list[str] = []
        reviews_by_circle: dict[Circle, dict[str, Review]] = {}
        for circle in CIRCLES:
            sources = self._registry.for_circle(product, circle)
            if circle is Circle.USA and not any(s.is_store for s in sources):
                continue
            results = await self._collect(product, key, circle, sources, use_cache)
            circle_reviews: dict[str, Review] = {}
            for result in results:
                if result.error is not None:
                    unavailable.append(f"{result.source} ({circle.value}): {result.error}")
                for item in result.reviews:
                    circle_reviews.setdefault(item.id, item)
            reviews_by_circle[circle] = circle_reviews
            summaries.append(await self._summarize(product, circle, circle_reviews, unavailable))
        try:
            verdict, contradictions = await self._summarizer.verdict(product, summaries)
        except Exception as error:
            logger.warning("verdict failed: %s", error, exc_info=True)
            unavailable.append(f"{VERDICT_LABEL}: {_reason(error)}")
            verdict, contradictions = VERDICT_FAILED, []
        report = Report(
            product=product,
            summaries=summaries,
            unavailable=unavailable,
            verdict=verdict,
            contradictions=contradictions,
        )
        return report, reviews_by_circle

    async def _collect(
        self,
        product: Product,
        key: str,
        circle: Circle,
        sources: list[ReviewSource],
        use_cache: bool,
    ) -> list[SourceResult]:
        outcomes = await asyncio.gather(
            *(self._one(product, key, circle, s, use_cache) for s in sources),
            return_exceptions=True,
        )
        results: list[SourceResult] = []
        for source, outcome in zip(sources, outcomes, strict=True):
            if isinstance(outcome, SourceResult):
                results.append(outcome)
            elif isinstance(outcome, Exception):
                # A SourceError is an expected, already-explained failure; anything else is a bug.
                level = logging.DEBUG if isinstance(outcome, SourceError) else logging.WARNING
                logger.log(
                    level,
                    "source %s failed for %s: %s",
                    source.name,
                    circle.value,
                    outcome,
                    exc_info=outcome,
                )
                results.append(
                    SourceResult(
                        source=source.name, circle=circle, reviews=[], error=_reason(outcome)
                    )
                )
            else:
                raise outcome
        return results

    async def _one(
        self, product: Product, key: str, circle: Circle, source: ReviewSource, use_cache: bool
    ) -> SourceResult:
        if use_cache:
            try:
                cached = self._cache.get(key, circle, source.name)
            except Exception as error:
                logger.warning(
                    "cache read failed for %s (%s): %s", source.name, circle.value, error
                )
                cached = None
            if cached is not None:
                return cached
        reviews = await source.fetch(product, circle)
        result = SourceResult(source=source.name, circle=circle, reviews=reviews, error=None)
        try:
            self._cache.put(key, result)
        except Exception as error:
            logger.warning("cache write failed for %s (%s): %s", source.name, circle.value, error)
        return result

    async def _summarize(
        self,
        product: Product,
        circle: Circle,
        reviews: dict[str, Review],
        unavailable: list[str],
    ) -> CircleSummary:
        try:
            return await self._summarizer.summarize(product, circle, list(reviews.values()))
        except Exception as error:
            logger.warning("summary failed for %s: %s", circle.value, error, exc_info=True)
            unavailable.append(f"{SUMMARY_LABEL} ({circle.value}): {_reason(error)}")
            return CircleSummary(
                circle=circle,
                pros=[],
                cons=[],
                recurring_complaints=[],
                fake_signals=[],
                evidence_count=len(reviews),
                summary_failed=True,
            )
