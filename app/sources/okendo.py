"""Okendo review source.

Checked 2026-12-07 on tentree.ca: ``GET https://api.okendo.io/v1/stores/<subscriberId>/
products/shopify-<id>/reviews?limit=25&orderBy=date desc`` answers JSON ``{"reviews": [...],
"nextUrl": "/stores/.../reviews?...&lastEvaluated=..."}`` (no ``nextUrl`` on the last page).
Each review: ``reviewId``, ``productId`` (reviews of the store's collection are mixed in),
``rating``, ``title``, ``body``, ``dateCreated`` (ISO), ``languageCode``,
``reviewer.isVerified``, ``isIncentivized``, ``syndicatedFromSubscriberId`` (copied from
another store of the brand), ``externalProvider`` (imported) and ``media`` (photos).
"""

from datetime import date
from typing import Any

from app.models import Circle, Review
from app.sources.widgets import WidgetSource, language, text, web_urls

_API = "https://api.okendo.io/v1"
_PER_PAGE = 25


def _day(stamp: object) -> date | None:
    try:
        return date.fromisoformat(stamp[:10]) if isinstance(stamp, str) else None
    except ValueError:
        return None


def _origin(item: dict[str, Any]) -> str | None:
    if item.get("isIncentivized") is True:
        return "incentivized"
    if item.get("syndicatedFromSubscriberId"):
        return "syndicated"
    if item.get("externalProvider"):
        return "another_provider"
    return None


class OkendoSource(WidgetSource):
    name = "okendo"
    widget = "okendo"

    async def _page(self, params: dict[str, str], cursor: Any) -> tuple[list[Any], Any]:
        if cursor is None:
            url = f"{_API}/stores/{params['subscriber']}/products/{params['product']}/reviews"
            payload = await self._get_json(url, {"limit": _PER_PAGE, "orderBy": "date desc"})
        else:
            payload = await self._get_json(f"{_API}{cursor}")
        if not isinstance(payload, dict):
            return [], None
        items = payload.get("reviews")
        next_url = payload.get("nextUrl")
        return (
            items if isinstance(items, list) else [],
            next_url if isinstance(next_url, str) and next_url.startswith("/") else None,
        )

    def _is_this_product(self, item: dict[str, Any], params: dict[str, str]) -> bool:
        return item.get("productId") == params["product"]

    def _review(self, item: dict[str, Any], circle: Circle, url: str) -> Review | None:
        review_id = text(item.get("reviewId"))
        body = text(item.get("body"))
        if not review_id or not body:
            return None
        rating = item.get("rating")
        reviewer = item.get("reviewer")
        verified = reviewer.get("isVerified") if isinstance(reviewer, dict) else None
        media = item.get("media")
        photos = [
            m.get("fullSizeUrl") or m.get("largeUrl")
            for m in (media if isinstance(media, list) else [])
            if isinstance(m, dict) and m.get("type") == "image"
        ]
        return Review(
            id=f"{self.name}:{review_id}",
            source=self.name,
            circle=circle,
            rating=float(rating) if isinstance(rating, (int, float)) else None,
            title=text(item.get("title")),
            body=body,
            language=language(item.get("languageCode"), body),
            author_country=None,
            date=_day(item.get("dateCreated")),
            verified=verified if isinstance(verified, bool) else None,
            photo_urls=web_urls(photos),
            url=url,
            origin=_origin(item),
        )
