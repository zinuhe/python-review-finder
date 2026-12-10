"""The report as one self-contained HTML page.

Python puts the report's data in the page as JSON; ``app/web/report.js`` builds the view from
it, styled by ``app/web/report.css`` (both copied into the page, so it opens with a double
click, offline). Grouping and numbering come from ``app.report.Listing``, the same as the
Markdown report, so both formats always agree.

Safety: the JSON is escaped so no text can close its ``<script>`` tag, links are only http(s)
URLs, and the JS writes every text with ``textContent`` (never as HTML).
"""

import base64
import html
import json
import re
from collections.abc import Mapping
from importlib.resources import files
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from app.models import Circle, CircleSummary, Report, Review
from app.report import (
    CIRCLE_HEADINGS,
    GROUP_HEADINGS,
    IDENTIFIED_BY,
    Listing,
    circle_sections,
    is_web_url,
    origin_label,
    video_meta,
)

_WEB = files("app") / "web"
THUMB_WIDTH = 240
# Hosts that resize an image from a ``width`` query parameter.
_RESIZING_HOSTS = ("cdn.shopify.com", "review-images.judgeme.com")
# Amazon's size suffix before the extension, e.g. "._SY88_." or "._AC_UL320_.".
_AMAZON_SIZE = re.compile(r"\._[A-Za-z0-9_,]+_?\.(?=[a-z]+$)")


def _with_width(url: str, width: int) -> str:
    parts = urlsplit(url)
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k != "width"]
    query.append(("width", str(width)))
    return urlunsplit(parts._replace(query=urlencode(query)))


def photo(url: str) -> dict[str, str]:
    """A small image for the thumbnail and the real photo it opens."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if host.endswith(_RESIZING_HOSTS) or "/cdn/shop/" in parts.path:
        return {"thumb": _with_width(url, THUMB_WIDTH), "full": url}
    if "amazon" in host:
        # Without the size suffix Amazon serves the original; "._SL240_." asks for 240 px.
        full = urlunsplit(parts._replace(path=_AMAZON_SIZE.sub(".", parts.path)))
        stem, dot, ext = full.rpartition(".")
        thumb = f"{stem}._SL{THUMB_WIDTH}_.{ext}" if dot and ext.isalpha() else full
        return {"thumb": thumb, "full": full}
    return {"thumb": url, "full": url}


def _web_url(url: str | None) -> str | None:
    return url.strip() if url and is_web_url(url) else None


def _review(review: Review, listing: Listing, product_url: str) -> dict[str, Any]:
    link = review.url if review.url and review.url != product_url else None
    return {
        "number": listing.numbers[review.id],
        "rating": None if review.rating is None else f"{review.rating:g}/5",
        "date": review.date.isoformat() if review.date else None,
        "source": review.source,
        "circles": [CIRCLE_HEADINGS[c] for c in listing.circles[review.id]],
        "location": review.author_country,
        "verified": bool(review.verified),
        "origin": origin_label(review.origin) if review.origin else None,
        "title": review.title,
        "paragraphs": [p.strip() for p in review.body.splitlines() if p.strip()],
        "photos": [photo(u) for u in dict.fromkeys(review.photo_urls) if is_web_url(u)],
        "link": _web_url(link),
        "reasons": listing.reasons.get(review.id, []),
    }


def _circle(summary: CircleSummary, rids: list[str], listing: Listing) -> dict[str, Any]:
    if summary.summary_failed:
        state = "failed"
    elif summary.evidence_count == 0:
        state = "empty"
    else:
        state = "ok"
    sections = []
    if state == "ok":
        for label, claims in circle_sections(summary):
            items = []
            for claim in claims:
                numbers, unknown = listing.ref_numbers(claim)
                items.append({"text": claim.text, "refs": numbers, "unknown": unknown})
            if items:
                sections.append({"label": label, "claims": items})
    return {
        "name": CIRCLE_HEADINGS[summary.circle],
        "state": state,
        "evidence_count": summary.evidence_count,
        "counts": listing.counts(rids) if rids else None,
        "sections": sections,
        "fake_signals": summary.fake_signals if state == "ok" else [],
    }


def report_data(report: Report, reviews: Mapping[Circle, Mapping[str, Review]]) -> dict[str, Any]:
    """Everything the page shows, as plain JSON-ready data."""
    product = report.product
    listing = Listing(reviews, report.summaries)
    by_circle = {s.circle: s for s in report.summaries}
    return {
        "product": {
            "title": product.title,
            "url": _web_url(product.url),
            "url_text": product.url,
            "identified_by": f"Identificado {IDENTIFIED_BY[product.identified_by]}.",
            "identifiers": [[k, v] for k, v in product.identifiers.items()],
            "pages": [[s, u] for s, u in report.product_pages.items() if is_web_url(u)],
            "brand": product.brand,
            "images": [photo(u) for u in product.images if is_web_url(u)],
            "options": [[o.name, o.values] for o in product.options],
            "variants": [[v.title, v.price, v.sku] for v in product.variants],
            "code_label": "ASIN" if product.identified_by == "asin" else "SKU",
            "specs": [[k, v] for k, v in product.specs.items()],
            "description": product.description,
        },
        "verdict": report.verdict,
        "contradictions": report.contradictions,
        "unavailable": report.unavailable,
        "circles": [
            _circle(by_circle[c], list(reviews.get(c, {})), listing)
            for c in CIRCLE_HEADINGS
            if c in by_circle
        ],
        "videos": [
            {"title": v.title, "url": _web_url(v.url), "meta": video_meta(v)} for v in report.videos
        ],
        "groups": [
            {
                "key": key,
                "heading": heading,
                "reviews": [_review(r, listing, product.url) for r in listing.groups[key]],
            }
            for key, heading in GROUP_HEADINGS.items()
            if listing.groups[key]
        ],
    }


def _script_json(data: object) -> str:
    """JSON safe inside <script>: no '<', '>' or '&' can end the tag or start a comment."""
    text = json.dumps(data, ensure_ascii=False)
    return text.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


class HtmlReport:
    def render(self, report: Report, reviews: Mapping[Circle, Mapping[str, Review]]) -> str:
        css = (_WEB / "report.css").read_text(encoding="utf-8")
        js = (_WEB / "report.js").read_text(encoding="utf-8")
        data = _script_json(report_data(report, reviews))
        title = html.escape(report.product.title)
        icon = base64.b64encode((_WEB / "icon.svg").read_bytes()).decode("ascii")
        return f"""<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title} · reseñas</title>
<link rel="icon" type="image/svg+xml" href="data:image/svg+xml;base64,{icon}">
<style>
{css}
</style>
</head>
<body>
<main id="app"><noscript>Esta página necesita JavaScript para mostrar el reporte.</noscript></main>
<script type="application/json" id="report-data">{data}</script>
<script>
{js}
</script>
</body>
</html>
"""
