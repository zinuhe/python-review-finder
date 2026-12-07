import re
from collections.abc import Mapping
from urllib.parse import urlsplit

from app.models import Circle, CircleSummary, Claim, Report, Review

CIRCLE_HEADINGS = {
    Circle.QUEBEC: "Quebec",
    Circle.CANADA: "Canadá",
    Circle.USA: "Estados Unidos",
}
IDENTIFIED_BY = {
    "gtin": "por código GTIN",
    "asin": "por ASIN de Amazon",
    "sku": "por SKU de la tienda (sin GTIN; la búsqueda en otras tiendas usa marca y modelo)",
    "title": "solo por título (identificación débil)",
}
MAX_PHOTOS = 12
EXCERPT_CHARS = 150
WEB_SCHEMES = frozenset({"http", "https"})
URL_UNSAFE = {" ": "%20", "(": "%28", ")": "%29", "<": "%3C", ">": "%3E"}


def is_web_url(url: str | None) -> bool:
    """Only http(s) URLs become links; anything else (javascript:, data:, file:) is text."""
    return urlsplit((url or "").strip()).scheme.lower() in WEB_SCHEMES


def safe_url(url: str) -> str:
    """Percent-encode characters that would break a Markdown link target."""
    return "".join(URL_UNSAFE.get(ch, ch) for ch in url.strip())


def escape(text: str) -> str:
    """Neutralize Markdown that could break link text or list layout."""
    flat = re.sub(r"\s*\n\s*", " ", text.strip())
    flat = flat.replace("\\", "\\\\").replace("[", "\\[").replace("]", "\\]")
    flat = flat.replace("<", "&lt;").replace(">", "&gt;")
    return re.sub(r"^(\s*)#", r"\1\\#", flat)


class _Citations:
    """Numbers each cited review once, report-wide, so claims and the appendix agree."""

    def __init__(self) -> None:
        self._numbers: dict[str, int] = {}
        self._reviews: list[Review] = []

    def ref(self, rid: str, review: Review | None) -> str:
        if review is None:
            return f"`{rid}`"
        number = self._numbers.get(rid)
        if number is None:
            self._reviews.append(review)
            number = self._numbers[rid] = len(self._reviews)
        if review.url and is_web_url(review.url):
            return f"[{number}]({safe_url(review.url)})"
        return str(number)

    def appendix(self) -> list[str]:
        if not self._reviews:
            return []
        lines = ["## Reseñas citadas", ""]
        for number, review in enumerate(self._reviews, 1):
            lines.append(f"{number}. {self._entry(review)}")
        return [*lines, ""]

    @staticmethod
    def _entry(review: Review) -> str:
        when = review.date.isoformat() if review.date else "sin fecha"
        rating = "sin puntuación" if review.rating is None else f"{review.rating:g}/5"
        body = " ".join(review.body.split())
        excerpt = body[:EXCERPT_CHARS] + ("…" if len(body) > EXCERPT_CHARS else "")
        parts = [escape(review.source), when, rating, f"«{escape(excerpt)}»"]
        if review.url and is_web_url(review.url):
            parts.append(f"[enlace]({safe_url(review.url)})")
        elif review.url:
            parts.append(escape(review.url))
        return " · ".join(parts)


class MarkdownReport:
    def render(self, report: Report, reviews: Mapping[Circle, Mapping[str, Review]]) -> str:
        """``reviews`` holds, per circle, the reviews that circle summarized (by review id)."""
        product = report.product
        where = f"<{safe_url(product.url)}>" if is_web_url(product.url) else escape(product.url)
        lines = [f"# {escape(product.title)}", "", where, ""]
        lines += ["## Veredicto", "", escape(report.verdict), ""]
        by_circle = {s.circle: s for s in report.summaries}
        citations = _Citations()
        for circle in CIRCLE_HEADINGS:
            if circle in by_circle:
                lines += self._circle(by_circle[circle], reviews.get(circle, {}), citations)
        if report.contradictions:
            lines += ["## Contradicciones entre círculos", ""]
            lines += [f"- {escape(item)}" for item in report.contradictions]
            lines.append("")
        if report.unavailable:
            lines += ["## Fuentes no disponibles", ""]
            lines += [f"- {escape(item)}" for item in report.unavailable]
            lines.append("")
        lines += ["## Cómo se identificó el producto", ""]
        lines.append(f"Identificado {IDENTIFIED_BY[product.identified_by]}.")
        lines += [f"- {escape(k)}: {escape(v)}" for k, v in product.identifiers.items()]
        lines += ["", *citations.appendix()]
        return "\n".join(lines).rstrip() + "\n"

    def _circle(
        self,
        summary: CircleSummary,
        reviews_by_id: Mapping[str, Review],
        citations: _Citations,
    ) -> list[str]:
        lines = [f"## {CIRCLE_HEADINGS[summary.circle]}", ""]
        if summary.summary_failed:
            return [
                *lines,
                f"Se encontraron {summary.evidence_count} reseñas, pero no se pudo generar el "
                "resumen (ver Fuentes no disponibles).",
                "",
            ]
        if summary.evidence_count == 0:
            return [*lines, "Sin evidencia encontrada.", ""]
        sections = [
            ("A favor", summary.pros),
            ("En contra", summary.cons),
            ("Quejas recurrentes", summary.recurring_complaints),
        ]
        for label, claims in sections:
            if claims:
                lines += [f"### {label}", ""]
                lines += [self._claim(c, reviews_by_id, citations) for c in claims]
                lines.append("")
        if summary.fake_signals:
            lines += ["### Señales de reviews falsas", ""]
            lines += [f"- {escape(s)}" for s in summary.fake_signals]
            lines.append("")
        all_photos = [
            url for review in reviews_by_id.values() for url in review.photo_urls if is_web_url(url)
        ]
        photos = list(dict.fromkeys(all_photos))[:MAX_PHOTOS]
        if photos:
            lines += ["### Fotos de usuarios", ""]
            lines += [f"- [foto {n}]({safe_url(url)})" for n, url in enumerate(photos, 1)]
            lines.append("")
        return lines

    def _claim(
        self, claim: Claim, reviews_by_id: Mapping[str, Review], citations: _Citations
    ) -> str:
        refs = [citations.ref(rid, reviews_by_id.get(rid)) for rid in claim.review_ids]
        return f"- {escape(claim.text)} ({', '.join(refs)})"
