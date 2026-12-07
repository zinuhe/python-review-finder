from collections import defaultdict
from datetime import date

from app.models import Circle, CircleSummary, Claim, Product, Report, Review
from app.report import MarkdownReport


def make_review(
    rid: str, circle: Circle, url: str | None, photos: list[str] | None = None
) -> Review:
    return Review(
        id=rid,
        source=rid.split(":")[0],
        circle=circle,
        rating=4.0,
        title=None,
        body="body",
        language="en",
        author_country=None,
        date=None,
        verified=None,
        photo_urls=photos or [],
        url=url,
    )


def make_product(identified_by: str = "gtin") -> Product:
    return Product(
        url="https://shop.example/p",
        title="Widget",
        brand="Acme",
        identifiers={"gtin": "123"},
        identified_by=identified_by,  # type: ignore[arg-type]
    )


def summary(circle: Circle, **kw: object) -> CircleSummary:
    data: dict[str, object] = {
        "circle": circle,
        "pros": [],
        "cons": [],
        "recurring_complaints": [],
        "fake_signals": [],
        "evidence_count": 1,
    }
    data.update(kw)
    return CircleSummary(**data)  # type: ignore[arg-type]


REVIEWS = {
    "a:1": make_review("a:1", Circle.QUEBEC, "https://r/1", ["https://img/1"]),
    "a:2": make_review("a:2", Circle.QUEBEC, "https://r/2"),
    "a:3": make_review("a:3", Circle.QUEBEC, "https://r/1"),
    "a:4": make_review("a:4", Circle.QUEBEC, None),
}


def by_circle(reviews: dict[str, Review]) -> dict[Circle, dict[str, Review]]:
    grouped: dict[Circle, dict[str, Review]] = defaultdict(dict)
    for rid, item in reviews.items():
        grouped[item.circle][rid] = item
    return dict(grouped)


def render(report: Report, reviews: dict[str, Review] | None = None) -> str:
    return MarkdownReport().render(report, by_circle(REVIEWS if reviews is None else reviews))


def make_report(**kw: object) -> Report:
    data: dict[str, object] = {
        "product": make_product(),
        "summaries": [
            summary(
                Circle.QUEBEC,
                pros=[Claim(text="Solid", review_ids=["a:1", "a:2", "a:3"])],
                cons=[Claim(text="Noisy", review_ids=["a:2"])],
                recurring_complaints=[Claim(text="Breaks", review_ids=["a:1"])],
                fake_signals=["Many identical reviews"],
            ),
            summary(Circle.USA, evidence_count=0),
        ],
        "unavailable": ["amazon: blocked"],
        "verdict": "Buy it.",
        "contradictions": ["USA says X, Quebec says Y"],
    }
    data.update(kw)
    return Report(**data)  # type: ignore[arg-type]


def test_headings_and_sections() -> None:
    out = render(make_report())
    for text in [
        "Widget",
        "## Veredicto",
        "Buy it.",
        "## Quebec",
        "## Estados Unidos",
        "### A favor",
        "### En contra",
        "### Quejas recurrentes",
        "### Señales de reviews falsas",
        "### Fotos de usuarios",
        "## Contradicciones entre círculos",
        "## Fuentes no disponibles",
        "## Cómo se identificó el producto",
        "Many identical reviews",
        "USA says X, Quebec says Y",
        "amazon: blocked",
        "por código GTIN",
        "gtin: 123",
    ]:
        assert text in out


def test_each_cited_review_gets_its_own_number_even_when_urls_repeat() -> None:
    out = render(make_report())
    # a:1 and a:3 share a URL (Judge.me points every review to the product page).
    assert "- Solid ([1](https://r/1), [2](https://r/2), [3](https://r/1))" in out
    claim_lines = [line for line in out.splitlines() if line.startswith(("- Noisy", "- Breaks"))]
    assert claim_lines
    assert all("](http" in line for line in claim_lines)


def test_review_without_url_is_numbered_and_unknown_id_in_backticks() -> None:
    claims = [Claim(text="Odd", review_ids=["a:4", "zz:9"])]
    out = render(make_report(summaries=[summary(Circle.QUEBEC, pros=claims)]))
    assert "- Odd (1, `zz:9`)" in out


def test_empty_circle() -> None:
    out = render(make_report())
    assert "Sin evidencia encontrada." in out
    usa = out.split("## Estados Unidos")[1]
    assert "### A favor" not in usa


def test_unavailable_omitted_when_empty() -> None:
    out = render(make_report(unavailable=[], contradictions=[]))
    assert "Fuentes no disponibles" not in out
    assert "Contradicciones" not in out


def test_photos_capped_at_12() -> None:
    reviews = {
        "a:1": make_review(
            "a:1", Circle.QUEBEC, "https://r/1", [f"https://img/{i}" for i in range(20)]
        )
    }
    out = render(make_report(), reviews)
    assert "[foto 12](https://img/11)" in out
    assert "[foto 13]" not in out


def test_escapes_markdown_in_claim_text() -> None:
    claims = [Claim(text="# Hi [x](http://evil)", review_ids=["a:1"])]
    out = render(make_report(summaries=[summary(Circle.QUEBEC, pros=claims)]))
    assert "[x](http://evil)" not in out
    assert "- \\# Hi \\[x\\](http://evil) ([1](https://r/1))" in out


def test_identification_variants() -> None:
    sku = render(make_report(product=make_product("sku")))
    assert "por SKU de la tienda (sin GTIN; la búsqueda en otras tiendas usa marca y modelo)" in sku
    title = render(make_report(product=make_product("title")))
    assert "solo por título (identificación débil)" in title


def test_circles_in_fixed_order_and_absent_not_invented() -> None:
    report = make_report(
        summaries=[
            summary(Circle.USA, evidence_count=0),
            summary(Circle.QUEBEC, evidence_count=0),
            summary(Circle.CANADA, evidence_count=0),
        ]
    )
    out = render(report)
    assert out.index("## Quebec") < out.index("## Canadá") < out.index("## Estados Unidos")
    only = render(make_report(summaries=[summary(Circle.USA, evidence_count=0)]))
    assert "## Quebec" not in only


def test_urls_are_percent_encoded() -> None:
    reviews = {
        "a:1": make_review("a:1", Circle.QUEBEC, "https://r/a b(1)", ["https://img/x (y)<z>"])
    }
    claims = [Claim(text="Odd", review_ids=["a:1"])]
    prod = Product(
        url="https://shop/p (1)", title="W", brand=None, identifiers={}, identified_by="title"
    )
    out = render(
        make_report(summaries=[summary(Circle.QUEBEC, pros=claims)], product=prod),
        reviews,
    )
    assert "[1](https://r/a%20b%281%29)" in out
    assert "[foto 1](https://img/x%20%28y%29%3Cz%3E)" in out
    assert "<https://shop/p%20%281%29>" in out


def test_html_escaped_and_photos_deduped() -> None:
    claims = [Claim(text="<b>x</b>", review_ids=["a:1"])]
    reviews = {
        "a:1": make_review("a:1", Circle.QUEBEC, "https://r/1", ["https://i/1"]),
        "a:2": make_review("a:2", Circle.QUEBEC, "https://r/2", ["https://i/1"]),
    }
    out = render(make_report(summaries=[summary(Circle.QUEBEC, pros=claims)]), reviews)
    assert "&lt;b&gt;x&lt;/b&gt;" in out
    assert out.count("](https://i/1)") == 1


def test_only_http_urls_become_links() -> None:
    reviews = {
        "a:1": make_review(
            "a:1", Circle.QUEBEC, "javascript:alert(1)", ["data:text/html,x", "https://img/ok"]
        )
    }
    claims = [Claim(text="Odd", review_ids=["a:1"])]
    prod = Product(
        url="file:///etc/passwd", title="W", brand=None, identifiers={}, identified_by="title"
    )
    out = render(
        make_report(summaries=[summary(Circle.QUEBEC, pros=claims)], product=prod), reviews
    )
    assert "](javascript:" not in out and "](data:" not in out
    assert "<file:" not in out
    assert "file:///etc/passwd" in out  # shown as plain text
    assert "[foto 1](https://img/ok)" in out


def test_failed_summary_says_reviews_were_found_but_not_summarized() -> None:
    failed = summary(Circle.QUEBEC, evidence_count=7, summary_failed=True)
    out = render(make_report(summaries=[failed]))
    quebec = out.split("## Quebec")[1]
    assert (
        "Se encontraron 7 reseñas, pero no se pudo generar el resumen "
        "(ver Fuentes no disponibles)." in quebec
    )
    assert "Sin evidencia encontrada." not in quebec


def test_photos_come_from_each_circles_own_copy_of_a_review() -> None:
    quebec_copy = make_review("a:1", Circle.QUEBEC, "https://r/1", ["https://img/q"])
    canada_copy = quebec_copy.model_copy(update={"circle": Circle.CANADA})
    report = make_report(
        summaries=[
            summary(Circle.QUEBEC, pros=[Claim(text="Solid", review_ids=["a:1"])]),
            summary(Circle.CANADA, pros=[Claim(text="Solid", review_ids=["a:1"])]),
        ]
    )
    out = MarkdownReport().render(
        report, {Circle.QUEBEC: {"a:1": quebec_copy}, Circle.CANADA: {"a:1": canada_copy}}
    )
    quebec = out.split("## Quebec")[1].split("## Canadá")[0]
    canada = out.split("## Canadá")[1]
    assert "(https://img/q)" in quebec
    assert "(https://img/q)" in canada


def test_cited_reviews_appendix_matches_claim_numbers() -> None:
    out = render(make_report())
    assert "- Noisy ([2](https://r/2))" in out
    assert "- Breaks ([1](https://r/1))" in out
    appendix = out.split("## Reseñas citadas")[1]
    entries = [line for line in appendix.splitlines() if line[:1].isdigit()]
    assert [e.split(".")[0] for e in entries] == ["1", "2", "3"]
    assert entries[0].startswith("1. a · ")
    assert "4/5" in entries[0] and "body" in entries[0]
    assert entries[0].endswith("[enlace](https://r/1)")
    assert entries[1].endswith("[enlace](https://r/2)")
    assert out.index("## Reseñas citadas") > out.index("## Cómo se identificó el producto")


def test_appendix_excerpt_is_short_escaped_and_dated() -> None:
    long = make_review("a:1", Circle.QUEBEC, "https://r/1").model_copy(
        update={"body": "[x](http://evil) " + "z" * 400, "date": date(2025, 10, 20)}
    )
    claims = [Claim(text="Odd", review_ids=["a:1"])]
    out = render(make_report(summaries=[summary(Circle.QUEBEC, pros=claims)]), {"a:1": long})
    entry = next(
        ln for ln in out.split("## Reseñas citadas")[1].splitlines() if ln.startswith("1.")
    )
    assert "2025-10-20" in entry
    assert "\\[x\\](http://evil)" in entry
    assert "z" * 133 in entry and "z" * 134 not in entry  # 150 chars in all
    assert "…" in entry


def test_no_appendix_without_citations() -> None:
    out = render(make_report(summaries=[summary(Circle.USA, evidence_count=0)]))
    assert "Reseñas citadas" not in out
