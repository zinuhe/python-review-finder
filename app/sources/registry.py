from collections.abc import Sequence

from app.models import Circle, Product
from app.sources.base import ReviewSource


class SourceRegistry:
    def __init__(self, sources: Sequence[ReviewSource]) -> None:
        self._sources = tuple(sources)

    def for_circle(self, product: Product, circle: Circle) -> list[ReviewSource]:
        return [s for s in self._sources if s.supports(product, circle)]
