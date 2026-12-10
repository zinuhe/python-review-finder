import re
from collections.abc import Mapping
from datetime import date
from urllib.parse import urlsplit

from app.models import Circle, CircleSummary, Claim, Report, Review, Video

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
# How each source says it got a review (Review.origin), in words.
ORIGINS = {
    "another_provider": "importada de otra plataforma",
    "store_visitor": "dejada por un visitante de la tienda",
    "store_invitation": "pedida por la tienda tras la compra",
    "incentivized": "incentivada (recibió algo a cambio)",
    "syndicated": "copiada de otra tienda de la marca",
}
IMPORTED_ORIGIN = "another_provider"
POSITIVE, MIXED, NEGATIVE, SUSPECT = "positive", "mixed", "negative", "suspect"
GROUP_HEADINGS = {
    POSITIVE: "Positivas (4–5 estrellas)",
    MIXED: "Mixtas (3 estrellas o sin puntuación)",
    NEGATIVE: "Negativas (1–2 estrellas)",
    SUSPECT: "Posibles falsas",
}
MAX_REFS = 6
WEB_SCHEMES = frozenset({"http", "https"})
URL_UNSAFE = {" ": "%20", "(": "%28", ")": "%29", "<": "%3C", ">": "%3E"}


def is_web_url(url: str | None) -> bool:
    """Only http(s) URLs become links; anything else (javascript:, data:, file:) is text."""
    return urlsplit((url or "").strip()).scheme.lower() in WEB_SCHEMES


def safe_url(url: str) -> str:
    """Percent-encode characters that would break a Markdown link target."""
    return "".join(URL_UNSAFE.get(ch, ch) for ch in url.strip())


def escape(text: str) -> str:
    """Neutralize Markdown that could break link text, emphasis or list layout."""
    flat = re.sub(r"\s*\n\s*", " ", text.strip())
    flat = flat.replace("\\", "\\\\").replace("[", "\\[").replace("]", "\\]")
    flat = flat.replace("*", "\\*").replace("`", "\\`")
    flat = flat.replace("<", "&lt;").replace(">", "&gt;")
    return re.sub(r"^(\s*)#", r"\1\\#", flat)


def _plain(text: str) -> str:
    """Text compared loosely: case, spacing and final punctuation do not count."""
    return " ".join(text.casefold().split()).rstrip(".!;:")


def origin_label(origin: str) -> str:
    return ORIGINS.get(origin, origin)


def circle_sections(summary: CircleSummary) -> list[tuple[str, list[Claim]]]:
    """The summary's claim sections, in order; a complaint repeating a con is left out."""
    con_texts = {_plain(c.text) for c in summary.cons}
    complaints = [c for c in summary.recurring_complaints if _plain(c.text) not in con_texts]
    return [
        ("A favor", summary.pros),
        ("En contra", summary.cons),
        ("Quejas recurrentes", complaints),
    ]


def star_group(review: Review) -> str:
    if review.rating is None or 2 < review.rating < 4:
        return MIXED
    return POSITIVE if review.rating >= 4 else NEGATIVE


def _newest_first(review: Review) -> tuple[int, int, str]:
    day = review.date or date.min
    return (0 if review.date else 1, -day.toordinal(), review.id)


class Listing:
    """Every review once, report-wide, grouped and numbered in the order it is printed.

    Built before the circles are rendered, so a claim's numbers point into the full list.
    """

    def __init__(
        self, reviews: Mapping[Circle, Mapping[str, Review]], summaries: list[CircleSummary]
    ) -> None:
        self.circles: dict[str, list[Circle]] = {}
        self.reviews: dict[str, Review] = {}
        for circle in CIRCLE_HEADINGS:
            for rid, review in reviews.get(circle, {}).items():
                self.reviews.setdefault(rid, review)
                self.circles.setdefault(rid, []).append(circle)
        self.reasons: dict[str, list[str]] = {}
        for summary in summaries:
            for suspect in summary.suspects:
                if suspect.review_id in self.reviews:
                    reasons = self.reasons.setdefault(suspect.review_id, [])
                    reason = suspect.reason.strip().rstrip(".")
                    if reason not in reasons:
                        reasons.append(reason)
        self.groups: dict[str, list[Review]] = {group: [] for group in GROUP_HEADINGS}
        for review in sorted(self.reviews.values(), key=_newest_first):
            self.groups[self.group(review.id)].append(review)
        ordered = [review.id for group in self.groups.values() for review in group]
        self.numbers = {rid: n for n, rid in enumerate(ordered, 1)}

    def group(self, rid: str) -> str:
        return SUSPECT if rid in self.reasons else star_group(self.reviews[rid])

    def ref_numbers(self, claim: Claim) -> tuple[list[int], list[str]]:
        """The claim's review numbers, ascending, and the ids that are not in the list."""
        known = sorted({self.numbers[r] for r in claim.review_ids if r in self.numbers})
        return known, [r for r in claim.review_ids if r not in self.numbers]

    def refs(self, claim: Claim) -> str:
        known, unknown = self.ref_numbers(claim)
        refs = [str(n) for n in known] + [f"`{r}`" for r in unknown]
        if len(refs) > MAX_REFS:
            return f"{', '.join(refs[:MAX_REFS])} y {len(refs) - MAX_REFS} más"
        return ", ".join(refs)

    def counts(self, rids: list[str]) -> str:
        groups = [self.group(rid) for rid in rids]
        imported = sum(self.reviews[rid].origin == IMPORTED_ORIGIN for rid in rids)
        parts = ", ".join(
            f"{label} {groups.count(group)}"
            for group, label in [
                (POSITIVE, "positivas"),
                (MIXED, "mixtas"),
                (NEGATIVE, "negativas"),
                (SUSPECT, "posibles falsas"),
            ]
        )
        extra = f"; importadas de otra plataforma {imported}" if imported else ""
        return f"Reseñas: {len(rids)} ({parts}{extra})."

    def render(self, product_url: str) -> list[str]:
        if not self.reviews:
            return []
        lines = [
            "## Todas las reseñas",
            "",
            "Agrupadas por estrellas; las posibles falsas van aparte. Los números son los que "
            "citan los resúmenes.",
            "",
        ]
        for group, heading in GROUP_HEADINGS.items():
            if self.groups[group]:
                lines += [f"### {heading}", ""]
                for review in self.groups[group]:
                    lines += self._entry(review, product_url)
        return lines

    def _entry(self, review: Review, product_url: str) -> list[str]:
        rating = "sin puntuación" if review.rating is None else f"{review.rating:g}/5"
        meta = [
            rating,
            review.date.isoformat() if review.date else "sin fecha",
            escape(review.source),
            ", ".join(CIRCLE_HEADINGS[c] for c in self.circles[review.id]),
        ]
        if review.author_country:
            meta.append(f"desde {escape(review.author_country)}")
        if review.verified:
            meta.append("compra verificada")
        if review.origin:
            meta.append(escape(origin_label(review.origin)))
        lines = [f"**{self.numbers[review.id]}.** {' · '.join(meta)}", ""]
        if review.title:
            lines.append(f"> **{escape(review.title)}**")
            lines.append(">")
        paragraphs = [p for p in review.body.splitlines() if p.strip()]
        for i, paragraph in enumerate(paragraphs):
            if i:
                lines.append(">")
            lines.append(f"> {escape(paragraph)}")
        lines.append("")
        if reasons := self.reasons.get(review.id):
            lines += [f"Motivo: {escape('; '.join(reasons))}.", ""]
        links = []
        photos = list(dict.fromkeys(u for u in review.photo_urls if is_web_url(u)))
        if photos:
            links.append(
                "Fotos: " + ", ".join(f"[{n}]({safe_url(u)})" for n, u in enumerate(photos, 1))
            )
        if review.url and review.url != product_url:
            if is_web_url(review.url):
                links.append(f"[enlace]({safe_url(review.url)})")
            else:
                links.append(escape(review.url))
        if links:
            lines += [" · ".join(links), ""]
        return lines


def video_meta(video: Video) -> list[str]:
    """Channel, publication, views and length of a video, for both report formats."""
    meta = [video.channel]
    if video.published:
        meta.append(video.published)
    if video.views is not None:
        meta.append(f"{video.views:,} vistas")
    if video.duration:
        meta.append(video.duration)
    return meta


class MarkdownReport:
    def render(self, report: Report, reviews: Mapping[Circle, Mapping[str, Review]]) -> str:
        """``reviews`` holds, per circle, every review that circle collected (by review id)."""
        product = report.product
        where = f"<{safe_url(product.url)}>" if is_web_url(product.url) else escape(product.url)
        lines = [f"# {escape(product.title)}", "", where, ""]
        lines += ["## Veredicto", "", escape(report.verdict), ""]
        listing = Listing(reviews, report.summaries)
        by_circle = {s.circle: s for s in report.summaries}
        for circle in CIRCLE_HEADINGS:
            if circle in by_circle:
                lines += self._circle(by_circle[circle], list(reviews.get(circle, {})), listing)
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
        if pages := [(s, u) for s, u in report.product_pages.items() if is_web_url(u)]:
            lines += ["", "Encontrado por marca y modelo en:"]
            lines += [f"- {escape(source)}: <{safe_url(url)}>" for source, url in pages]
        lines += ["", *listing.render(product.url)]
        if report.videos:
            lines += ["## Videos relacionados", ""]
            lines += ["Enlaces a videos sobre el producto; no cuentan como reseñas.", ""]
            for video in report.videos:
                title = escape(video.title)
                head = f"[{title}]({safe_url(video.url)})" if is_web_url(video.url) else title
                lines.append(f"- {head} · {' · '.join(escape(m) for m in video_meta(video))}")
            lines.append("")
        return "\n".join(lines).rstrip() + "\n"

    def _circle(self, summary: CircleSummary, rids: list[str], listing: Listing) -> list[str]:
        lines = [f"## {CIRCLE_HEADINGS[summary.circle]}", ""]
        if rids:
            lines += [listing.counts(rids), ""]
        if summary.summary_failed:
            return [
                *lines,
                f"Se encontraron {summary.evidence_count} reseñas, pero no se pudo generar el "
                "resumen (ver Fuentes no disponibles).",
                "",
            ]
        if summary.evidence_count == 0:
            return [*lines, "Sin evidencia encontrada.", ""]
        for label, claims in circle_sections(summary):
            if claims:
                lines += [f"### {label}", ""]
                lines += [f"- {escape(c.text)} ({listing.refs(c)})" for c in claims]
                lines.append("")
        if summary.fake_signals:
            lines += ["### Señales de reseñas falsas", ""]
            lines += [f"- {escape(s)}" for s in summary.fake_signals]
            lines.append("")
        return lines
