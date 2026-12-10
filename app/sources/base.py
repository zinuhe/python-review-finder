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

    def product_page(self, product: Product) -> str | None:
        """The page of the product this source found by searching, once ``fetch`` ran.

        Shown in the report so the user can check the match; None when the source did not
        search (it read the product the user gave) or found nothing.
        """
        return None
