from abc import ABC, abstractmethod

from app.models import Circle, Product, Review


class ReviewSource(ABC):
    """A place reviews can be collected from."""

    name: str
    is_store: bool = True

    @abstractmethod
    def supports(self, product: Product, circle: Circle) -> bool:
        """Whether this source can provide reviews for the product in the circle."""

    @abstractmethod
    async def fetch(self, product: Product, circle: Circle) -> list[Review]:
        """Collect reviews; raises SourceError on failure."""
