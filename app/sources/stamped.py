"""Stamped review source.

Checked 2026-12-07 on provinceofcanada.com: ``GET https://stamped.io/api/widget/reviews?
productId=<id>&apiKey=<pubkey-...>&storeUrl=<store host>&page=P&take=N&sortReviews=recent``
answers ``{"page", "total", "data": [...]}``. With product groups the store gets reviews of
other products (the Clark shirt returned 171 reviews of other rugby shirts and none of its
own); each item's ``productId`` tells them apart. Each review: ``id``, ``reviewRating``,
``reviewTitle``, ``reviewMessage``, ``reviewDate`` (MM/DD/YYYY), ``location`` (country name)
and, when there are photos, ``reviewUserPhotos``. No language, no verified flag that is
documented (``reviewVerifiedType`` is left alone).
"""

from datetime import date, datetime
from typing import Any

from app.models import Circle, Review
from app.sources.widgets import WidgetSource, language, text, web_urls

_API = "https://stamped.io/api/widget/reviews"
_PER_PAGE = 50


def _day(stamp: object) -> date | None:
    try:
        return datetime.strptime(stamp, "%m/%d/%Y").date() if isinstance(stamp, str) else None
    except ValueError:
        return None


def _photos(value: object) -> list[str]:
    if isinstance(value, str):
        return web_urls([part.strip() for part in value.split(",")])
    return web_urls(value) if isinstance(value, list) else []


class StampedSource(WidgetSource):
    name = "stamped"
    widget = "stamped"

    async def _page(self, params: dict[str, str], cursor: Any) -> tuple[list[Any], Any]:
        page = cursor or 1
        payload = await self._get_json(
            _API,
            {
                "productId": params["product"],
                "apiKey": params["api_key"],
                "storeUrl": params["store"],
                "page": page,
                "take": _PER_PAGE,
                "sortReviews": "recent",
            },
        )
        if not isinstance(payload, dict):
            return [], None
        items = payload.get("data")
        items = items if isinstance(items, list) else []
        total = payload.get("total")
        more = isinstance(total, int) and page * _PER_PAGE < total
        return items, page + 1 if more else None

    def _is_this_product(self, item: dict[str, Any], params: dict[str, str]) -> bool:
        return str(item.get("productId")) == params["product"]

    def _review(self, item: dict[str, Any], circle: Circle, url: str) -> Review | None:
        review_id = item.get("id")
        body = text(item.get("reviewMessage"))
        if not isinstance(review_id, int) or not body:
            return None
        rating = item.get("reviewRating")
        return Review(
            id=f"{self.name}:{review_id}",
            source=self.name,
            circle=circle,
            rating=float(rating) if isinstance(rating, (int, float)) else None,
            title=text(item.get("reviewTitle")),
            body=body,
            language=language(None, body),
            author_country=text(item.get("location")),
            date=_day(item.get("reviewDate")),
            verified=None,
            photo_urls=_photos(item.get("reviewUserPhotos")),
            url=url,
        )
