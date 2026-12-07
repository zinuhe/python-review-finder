"""Yotpo review source.

Checked 2026-12-07 on frankandoak.com: ``GET https://api-cdn.yotpo.com/v1/widget/<appKey>/
products/<shopify product id>/reviews.json?per_page=N&page=P`` answers
``{"response": {"pagination": {"page", "per_page", "total"}, "products": [{"id",
"domain_key", ...}], "reviews": [...]}}``. A review's ``product_id`` is Yotpo's own id; the
``products`` list maps it to the Shopify id (``domain_key``), which tells grouped reviews of
other products apart. Each review: ``id``, ``score``, ``title``, ``content``, ``created_at``
(ISO), ``verified_buyer``, ``language`` (sometimes wrong), ``is_incentivized``,
``source_review_id`` (imported) and ``images_data`` (photos).
"""

from datetime import date
from typing import Any

import httpx

from app.models import Circle, Review
from app.sources.widgets import DEFAULT_MAX_REVIEWS, WidgetSource, language, text, web_urls

_API = "https://api-cdn.yotpo.com/v1/widget"


def _day(stamp: object) -> date | None:
    try:
        return date.fromisoformat(stamp[:10]) if isinstance(stamp, str) else None
    except ValueError:
        return None


class YotpoSource(WidgetSource):
    name = "yotpo"
    widget = "yotpo"

    def __init__(
        self,
        client: httpx.AsyncClient,
        max_reviews: int = DEFAULT_MAX_REVIEWS,
        per_page: int = 50,
    ) -> None:
        super().__init__(client, max_reviews)
        self._per_page = per_page
        # Yotpo product id -> Shopify id, from each page's "products" list.
        self._shopify_ids: dict[object, str] = {}

    async def _page(self, params: dict[str, str], cursor: Any) -> tuple[list[Any], Any]:
        page = cursor or 1
        url = f"{_API}/{params['app_key']}/products/{params['product']}/reviews.json"
        payload = await self._get_json(url, {"per_page": self._per_page, "page": page})
        response = payload.get("response") if isinstance(payload, dict) else None
        if not isinstance(response, dict):
            return [], None
        for product in response.get("products") or []:
            if isinstance(product, dict) and product.get("domain_key") is not None:
                self._shopify_ids[product.get("id")] = str(product["domain_key"])
        items = response.get("reviews")
        items = items if isinstance(items, list) else []
        pagination = response.get("pagination")
        total = pagination.get("total") if isinstance(pagination, dict) else None
        more = isinstance(total, int) and page * self._per_page < total
        return items, page + 1 if more else None

    def _is_this_product(self, item: dict[str, Any], params: dict[str, str]) -> bool:
        # A review whose product is not in the list is kept: nothing says it is another one.
        shopify_id = self._shopify_ids.get(item.get("product_id"))
        return shopify_id is None or shopify_id == params["product"]

    def _review(self, item: dict[str, Any], circle: Circle, url: str) -> Review | None:
        review_id = item.get("id")
        body = text(item.get("content"))
        if not isinstance(review_id, int) or not body:
            return None
        score = item.get("score")
        verified = item.get("verified_buyer")
        images = item.get("images_data")
        photos = [
            image.get("original_url")
            for image in (images if isinstance(images, list) else [])
            if isinstance(image, dict)
        ]
        if item.get("is_incentivized") is True:
            origin: str | None = "incentivized"
        elif item.get("source_review_id") is not None:
            origin = "another_provider"
        else:
            origin = None
        return Review(
            id=f"{self.name}:{review_id}",
            source=self.name,
            circle=circle,
            rating=float(score) if isinstance(score, (int, float)) else None,
            title=text(item.get("title")),
            body=body,
            language=language(item.get("language"), body),
            author_country=None,
            date=_day(item.get("created_at")),
            verified=verified if isinstance(verified, bool) else None,
            photo_urls=web_urls(photos),
            url=url,
            origin=origin,
        )
