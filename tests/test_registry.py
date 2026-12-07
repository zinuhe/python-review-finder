from app.models import Circle, Product, Review
from app.sources.base import ReviewSource
from app.sources.registry import SourceRegistry


class FakeSource(ReviewSource):
    def __init__(self, name: str, unsupported: frozenset[Circle] = frozenset()) -> None:
        self.name = name
        self._unsupported = unsupported

    def supports(self, product: Product, circle: Circle) -> bool:
        return circle not in self._unsupported

    async def fetch(self, product: Product, circle: Circle) -> list[Review]:
        return []


PRODUCT = Product(url="https://x/p", title="T", brand=None, identifiers={}, identified_by="title")


def test_returns_only_supporting_sources_in_registration_order() -> None:
    a = FakeSource("a")
    b = FakeSource("b", frozenset({Circle.USA}))
    c = FakeSource("c")
    registry = SourceRegistry([a, b, c])
    assert registry.for_circle(PRODUCT, Circle.USA) == [a, c]
    assert registry.for_circle(PRODUCT, Circle.QUEBEC) == [a, b, c]


def test_empty_registry() -> None:
    assert SourceRegistry([]).for_circle(PRODUCT, Circle.CANADA) == []


async def test_fake_fetch_is_awaitable() -> None:
    assert await FakeSource("a").fetch(PRODUCT, Circle.CANADA) == []
