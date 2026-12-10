import asyncio
import logging
import re
from typing import Protocol

from app.cache import FileCache, product_key
from app.errors import ReviewFinderError, SourceError
from app.models import Circle, CircleSummary, Product, Report, Review, SourceResult, Video
from app.sources.base import ReviewSource
from app.sources.registry import SourceRegistry
from app.summarizer import VERDICT_FAILED
from app.videos import VideoSource

logger = logging.getLogger(__name__)

CIRCLES = (Circle.QUEBEC, Circle.CANADA, Circle.USA)
# Labels of model failures in Report.unavailable (the rest of the entries are sources).
SUMMARY_LABEL = "resumen"
VERDICT_LABEL = "veredicto"
# Shorter texts ("Great product!") are written alike by different people: never merged.
MIN_DUPLICATE_CHARS = 60
# Judge.me's origin for a review the store imported from another platform (often Amazon).
IMPORTED = "another_provider"
_WORD = re.compile(r"\w+")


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


def _same_review(review: Review) -> str:
    """Key for "the same review": Amazon's review ids are shared by amazon.ca and amazon.com."""
    if review.source.startswith("amazon."):
        return "amazon:" + review.id.partition(":")[2]
    return review.id


def _same_text(review: Review) -> str | None:
    """Key for "the same text in two sources" (a store that imported its Amazon reviews)."""
    text = " ".join(_WORD.findall(review.body.lower()))
    return text if len(text) >= MIN_DUPLICATE_CHARS else None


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
        videos: VideoSource | None = None,
    ) -> None:
        self._identifier = identifier
        self._registry = registry
        self._cache = cache
        self._summarizer = summarizer
        self._videos = videos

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
        product_pages: dict[str, str] = {}
        for circle in CIRCLES:
            sources = self._registry.for_circle(product, circle)
            if circle is Circle.USA:
                results = await self._collect_usa(product, key, sources, use_cache, unavailable)
                if results is None:
                    continue
            else:
                results = await self._collect(product, key, circle, sources, use_cache)
            circle_reviews: dict[str, Review] = {}
            seen: set[str] = set()
            # Same text in two sources: keep one, the original rather than a store's import.
            by_text: dict[str, str] = {}
            for result in results:
                if result.error is not None:
                    unavailable.append(f"{result.source} ({circle.value}): {result.error}")
                if result.product_page is not None:
                    product_pages.setdefault(result.source, result.product_page)
                for item in result.reviews:
                    if (same := _same_review(item)) in seen:
                        continue
                    seen.add(same)
                    text = _same_text(item)
                    if text is not None and (kept := by_text.get(text)) is not None:
                        if circle_reviews[kept].origin == IMPORTED and item.origin != IMPORTED:
                            del circle_reviews[kept]
                            circle_reviews[item.id] = item
                            by_text[text] = item.id
                        continue
                    if text is not None:
                        by_text[text] = item.id
                    circle_reviews.setdefault(item.id, item)
            reviews_by_circle[circle] = circle_reviews
            summaries.append(await self._summarize(product, circle, circle_reviews, unavailable))
        try:
            verdict, contradictions = await self._summarizer.verdict(product, summaries)
        except Exception as error:
            logger.warning("verdict failed: %s", error, exc_info=True)
            unavailable.append(f"{VERDICT_LABEL}: {_reason(error)}")
            verdict, contradictions = VERDICT_FAILED, []
        videos = await self._find_videos(product, key, use_cache, unavailable)
        report = Report(
            product=product,
            summaries=summaries,
            unavailable=unavailable,
            verdict=verdict,
            contradictions=contradictions,
            videos=videos,
            product_pages=product_pages,
        )
        return report, reviews_by_circle

    async def _find_videos(
        self, product: Product, key: str, use_cache: bool, unavailable: list[str]
    ) -> list[Video]:
        """Related videos from the chosen provider; a failure is listed, never fatal."""
        if self._videos is None:
            return []
        source = self._videos
        if use_cache:
            try:
                cached = self._cache.get_videos(key, source.name)
            except Exception as error:
                logger.warning("cache read failed for %s: %s", source.name, error)
                cached = None
            if cached is not None:
                return cached
        try:
            videos = await source.search(product)
        except Exception as error:
            level = logging.DEBUG if isinstance(error, ReviewFinderError) else logging.WARNING
            logger.log(level, "video source %s failed: %s", source.name, error, exc_info=error)
            unavailable.append(f"{source.name}: {_reason(error)}")
            return []
        try:
            self._cache.put_videos(key, source.name, videos)
        except Exception as error:
            logger.warning("cache write failed for %s: %s", source.name, error)
        return videos

    async def _collect_usa(
        self,
        product: Product,
        key: str,
        sources: list[ReviewSource],
        use_cache: bool,
        unavailable: list[str],
    ) -> list[SourceResult] | None:
        """USA runs only when a store sells the product there: stores first, then the rest.

        When no store source returns a review, their errors are recorded and the circle is
        skipped entirely (no community fetch, no summary). Returns None in that case.
        """
        stores = [s for s in sources if s.is_store]
        if not stores:
            return None
        store_results = await self._collect(product, key, Circle.USA, stores, use_cache)
        if not any(result.reviews for result in store_results):
            unavailable.extend(
                f"{r.source} ({Circle.USA.value}): {r.error}"
                for r in store_results
                if r.error is not None
            )
            return None
        others = [s for s in sources if not s.is_store]
        return store_results + await self._collect(product, key, Circle.USA, others, use_cache)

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
                # A SourceError (or LoginRequired/CaptchaDetected) is an expected, already-explained
                # failure; anything else is a bug.
                expected = isinstance(outcome, ReviewFinderError)
                level = logging.DEBUG if expected else logging.WARNING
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
        result = SourceResult(
            source=source.name,
            circle=circle,
            reviews=reviews,
            error=None,
            product_page=source.product_page(product),
        )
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
