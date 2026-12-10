from collections import defaultdict
from datetime import date

from app.models import Circle, CircleSummary, Claim, Product, Report, Review, Suspect
from app.report import MarkdownReport

PRODUCT_URL = "https://shop.example/p"


def make_review(
    rid: str,
    circle: Circle = Circle.QUEBEC,
    url: str | None = None,
    photos: list[str] | None = None,
    rating: float | None = 4.0,
    **kw: object,
) -> Review:
    data: dict[str, object] = {
        "id": rid,
        "source": rid.split(":")[0],
        "circle": circle,
        "rating": rating,
        "title": None,
        "body": "body",
        "language": "en",
        "author_country": None,
        "date": None,
        "verified": None,
        "photo_urls": photos or [],
        "url": url,
    }
    data.update(kw)
    return Review(**data)  # type: ignore[arg-type]


def make_product(identified_by: str = "gtin", url: str = PRODUCT_URL) -> Product:
    return Product(
        url=url,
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


# One review per group: positive (5), mixed (3 and no rating), negative (2).
REVIEWS = {
    "a:1": make_review("a:1", url="https://r/1", photos=["https://img/1"], rating=5.0),
    "a:2": make_review("a:2", url="https://r/2", rating=2.0),
    "a:3": make_review("a:3", url="https://r/1", rating=3.0),
    "a:4": make_review("a:4", rating=None),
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
                evidence_count=4,
            ),
            summary(Circle.USA, evidence_count=0),
        ],
        "unavailable": ["amazon: blocked"],
        "verdict": "Buy it.",
        "contradictions": ["USA says X, Quebec says Y"],
    }
    data.update(kw)
    return Report(**data)  # type: ignore[arg-type]


def section(out: str, heading: str) -> str:
    """Text under ``heading`` up to the next heading of the same or a higher level."""
    level = heading.split(" ")[0]
    rest = out.split(heading + "\n", 1)[1]
    cut = [i for i in (rest.find("\n## "), rest.find(f"\n{level} ")) if i != -1]
    return rest[: min(cut)] if cut else rest


def numbers_in(text: str) -> list[str]:
    return [line.split(".**")[0][2:] for line in text.splitlines() if line.startswith("**")]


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
        "### Señales de reseñas falsas",
        "## Contradicciones entre círculos",
        "## Fuentes no disponibles",
        "## Cómo se identificó el producto",
        "## Todas las reseñas",
        "### Positivas (4–5 estrellas)",
        "### Mixtas (3 estrellas o sin puntuación)",
        "### Negativas (1–2 estrellas)",
        "Many identical reviews",
        "USA says X, Quebec says Y",
        "amazon: blocked",
        "por código GTIN",
        "gtin: 123",
    ]:
        assert text in out
    assert "Reseñas citadas" not in out
    assert "### Fotos de usuarios" not in out
    assert out.index("## Todas las reseñas") > out.index("## Cómo se identificó el producto")


def test_every_review_is_listed_grouped_by_stars_and_numbered_in_list_order() -> None:
    out = render(make_report())
    assert numbers_in(section(out, "### Positivas (4–5 estrellas)")) == ["1"]
    assert numbers_in(section(out, "### Mixtas (3 estrellas o sin puntuación)")) == ["2", "3"]
    assert numbers_in(section(out, "### Negativas (1–2 estrellas)")) == ["4"]
    # a:4 is never cited and is still listed.
    assert "**3.** sin puntuación" in out


def test_claims_cite_the_numbers_of_the_full_list_without_repeating_links() -> None:
    out = render(make_report())
    assert "- Solid (1, 2, 4)" in out
    assert "- Noisy (4)" in out
    assert "- Breaks (1)" in out


def test_unknown_id_is_shown_in_backticks() -> None:
    claims = [Claim(text="Odd", review_ids=["a:4", "zz:9"])]
    out = render(make_report(summaries=[summary(Circle.QUEBEC, pros=claims)]))
    assert "- Odd (3, `zz:9`)" in out


def test_long_citation_lists_are_shortened() -> None:
    reviews = {f"a:{n}": make_review(f"a:{n}", rating=5.0) for n in range(1, 10)}
    claims = [Claim(text="Great", review_ids=list(reviews))]
    out = render(make_report(summaries=[summary(Circle.QUEBEC, pros=claims)]), reviews)
    assert "- Great (1, 2, 3, 4, 5, 6 y 3 más)" in out


def test_newer_reviews_come_first_within_a_group() -> None:
    reviews = {
        "a:1": make_review("a:1", rating=5.0, date=date(2024, 1, 1)),
        "a:2": make_review("a:2", rating=5.0, date=None),
        "a:3": make_review("a:3", rating=4.0, date=date(2025, 6, 1)),
    }
    claims = [Claim(text="Old", review_ids=["a:1"])]
    out = render(make_report(summaries=[summary(Circle.QUEBEC, pros=claims)]), reviews)
    assert "- Old (2)" in out
    assert "**1.** 4/5 · 2025-06-01" in out
    assert "**3.** 5/5 · sin fecha" in out


def test_suspects_get_their_own_group_with_the_reason() -> None:
    report = make_report(
        summaries=[
            summary(
                Circle.QUEBEC,
                pros=[Claim(text="Solid", review_ids=["a:1"])],
                suspects=[Suspect(review_id="a:1", reason="Texto genérico")],
            )
        ]
    )
    out = render(report)
    suspects = section(out, "### Posibles falsas")
    # a:1 was the only positive review: it moves out, so the group is not shown.
    assert "### Positivas" not in out
    assert numbers_in(suspects) == ["4"]
    assert "Motivo: Texto genérico" in suspects
    assert "- Solid (4)" in out


def test_suspect_reasons_from_several_circles_are_merged() -> None:
    quebec_copy = make_review("a:1", rating=5.0)
    canada_copy = quebec_copy.model_copy(update={"circle": Circle.CANADA})
    report = make_report(
        summaries=[
            summary(Circle.QUEBEC, suspects=[Suspect(review_id="a:1", reason="Genérica")]),
            summary(
                Circle.CANADA,
                suspects=[
                    Suspect(review_id="a:1", reason="Genérica"),
                    Suspect(review_id="a:1", reason="Misma fecha que otras"),
                ],
            ),
        ]
    )
    out = MarkdownReport().render(
        report, {Circle.QUEBEC: {"a:1": quebec_copy}, Circle.CANADA: {"a:1": canada_copy}}
    )
    assert "Motivo: Genérica; Misma fecha que otras" in out


def test_review_entry_shows_metadata_full_text_photos_and_own_link() -> None:
    body = "First paragraph " + "z" * 400 + "\n\nSecond [x](http://evil) <b>"
    reviews = {
        "a:1": make_review(
            "a:1",
            url="https://r/1",
            photos=["https://img/1", "https://img/2"],
            rating=5.0,
            title="Great *rack*",
            body=body,
            date=date(2025, 3, 12),
            author_country="Montréal, QC",
            verified=True,
            origin="another_provider",
        )
    }
    out = render(make_report(summaries=[summary(Circle.QUEBEC)]), reviews)
    entry = section(out, "### Positivas (4–5 estrellas)")
    assert (
        "**1.** 5/5 · 2025-03-12 · a · Quebec · desde Montréal, QC · compra verificada · "
        "importada de otra plataforma" in entry
    )
    assert "> **Great \\*rack\\***" in entry
    assert "> First paragraph " + "z" * 400 in entry  # never truncated
    assert "> Second \\[x\\](http://evil) &lt;b&gt;" in entry
    assert "Fotos: [1](https://img/1), [2](https://img/2) · [enlace](https://r/1)" in entry


def test_link_to_the_product_page_is_not_repeated_on_each_review() -> None:
    reviews = {"a:1": make_review("a:1", url=PRODUCT_URL, rating=5.0)}
    out = render(make_report(summaries=[summary(Circle.QUEBEC)]), reviews)
    assert "[enlace]" not in section(out, "## Todas las reseñas")


def test_a_review_in_two_circles_is_listed_once_with_both() -> None:
    quebec_copy = make_review("a:1", rating=5.0)
    canada_copy = quebec_copy.model_copy(update={"circle": Circle.CANADA})
    report = make_report(summaries=[summary(Circle.QUEBEC), summary(Circle.CANADA)])
    out = MarkdownReport().render(
        report, {Circle.QUEBEC: {"a:1": quebec_copy}, Circle.CANADA: {"a:1": canada_copy}}
    )
    listing = section(out, "## Todas las reseñas")
    assert listing.count("**1.**") == 1
    assert "· Quebec, Canadá" in listing


def test_circle_line_counts_each_group_and_imported_reviews() -> None:
    reviews = {
        **REVIEWS,
        "a:5": make_review("a:5", rating=5.0, origin="another_provider"),
    }
    report = make_report(
        summaries=[
            summary(
                Circle.QUEBEC,
                evidence_count=5,
                suspects=[Suspect(review_id="a:5", reason="x")],
            )
        ]
    )
    out = render(report, reviews)
    assert (
        "Reseñas: 5 (positivas 1, mixtas 2, negativas 1, posibles falsas 1; "
        "importadas de otra plataforma 1)." in section(out, "## Quebec")
    )


def test_empty_circle() -> None:
    out = render(make_report())
    assert "Sin evidencia encontrada." in out
    usa = out.split("## Estados Unidos")[1].split("## ")[0]
    assert "### A favor" not in usa


def test_no_review_list_without_reviews() -> None:
    out = render(make_report(summaries=[summary(Circle.USA, evidence_count=0)]), {})
    assert "Todas las reseñas" not in out


def test_unavailable_omitted_when_empty() -> None:
    out = render(make_report(unavailable=[], contradictions=[]))
    assert "Fuentes no disponibles" not in out
    assert "Contradicciones" not in out


def test_escapes_markdown_in_claim_text() -> None:
    claims = [Claim(text="# Hi [x](http://evil) <b>", review_ids=["a:1"])]
    out = render(make_report(summaries=[summary(Circle.QUEBEC, pros=claims)]))
    assert "[x](http://evil)" not in out
    assert "- \\# Hi \\[x\\](http://evil) &lt;b&gt; (1)" in out


def test_product_pages_found_by_searching_are_listed() -> None:
    out = render(make_report(product_pages={"amazon.ca": "https://www.amazon.ca/dp/B0TESTASIN"}))
    identified = out.split("## Cómo se identificó el producto")[1].split("## Todas")[0]
    assert "Encontrado por marca y modelo en:" in identified
    assert "- amazon.ca: <https://www.amazon.ca/dp/B0TESTASIN>" in identified
    assert "Encontrado por marca y modelo" not in render(make_report())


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
    reviews = {"a:1": make_review("a:1", url="https://r/a b(1)", photos=["https://img/x (y)<z>"])}
    prod = Product(
        url="https://shop/p (1)", title="W", brand=None, identifiers={}, identified_by="title"
    )
    out = render(make_report(summaries=[summary(Circle.QUEBEC)], product=prod), reviews)
    assert "[enlace](https://r/a%20b%281%29)" in out
    assert "[1](https://img/x%20%28y%29%3Cz%3E)" in out
    assert "<https://shop/p%20%281%29>" in out


def test_only_http_urls_become_links() -> None:
    reviews = {
        "a:1": make_review(
            "a:1", url="javascript:alert(1)", photos=["data:text/html,x", "https://img/ok"]
        )
    }
    prod = Product(
        url="file:///etc/passwd", title="W", brand=None, identifiers={}, identified_by="title"
    )
    out = render(make_report(summaries=[summary(Circle.QUEBEC)], product=prod), reviews)
    assert "](javascript:" not in out and "](data:" not in out
    assert "<file:" not in out
    assert "file:///etc/passwd" in out  # shown as plain text
    assert "Fotos: [1](https://img/ok)" in out


def test_photos_deduped_within_a_review() -> None:
    reviews = {"a:1": make_review("a:1", photos=["https://i/1", "https://i/1"])}
    out = render(make_report(summaries=[summary(Circle.QUEBEC)]), reviews)
    assert out.count("](https://i/1)") == 1


def test_failed_summary_says_reviews_were_found_but_not_summarized() -> None:
    failed = summary(Circle.QUEBEC, evidence_count=7, summary_failed=True)
    out = render(make_report(summaries=[failed]))
    quebec = section(out, "## Quebec")
    assert (
        "Se encontraron 7 reseñas, pero no se pudo generar el resumen "
        "(ver Fuentes no disponibles)." in quebec
    )
    assert "Sin evidencia encontrada." not in quebec
    # The reviews themselves are still listed.
    assert "## Todas las reseñas" in out


def test_failed_circle_still_shows_its_counts() -> None:
    failed = summary(Circle.QUEBEC, evidence_count=4, summary_failed=True)
    out = render(make_report(summaries=[failed]))
    assert "Reseñas: 4 (positivas 1, mixtas 2, negativas 1, posibles falsas 0)." in section(
        out, "## Quebec"
    )


def test_citations_are_in_ascending_order() -> None:
    claims = [Claim(text="Solid", review_ids=["a:2", "a:4", "a:1"])]
    out = render(make_report(summaries=[summary(Circle.QUEBEC, pros=claims)]))
    assert "- Solid (1, 3, 4)" in out


def test_a_complaint_repeating_a_con_is_not_shown_twice() -> None:
    report = make_report(
        summaries=[
            summary(
                Circle.QUEBEC,
                cons=[Claim(text="Piezas dañadas.", review_ids=["a:2"])],
                recurring_complaints=[
                    Claim(text="piezas dañadas", review_ids=["a:2"]),
                    Claim(text="Armado largo", review_ids=["a:3"]),
                ],
            )
        ]
    )
    out = render(report)
    assert out.count("dañadas") == 1
    assert "- Armado largo (2)" in section(out, "### Quejas recurrentes")


def test_suspect_reasons_are_joined_without_double_punctuation() -> None:
    report = make_report(
        summaries=[
            summary(
                Circle.QUEBEC,
                suspects=[
                    Suspect(review_id="a:1", reason="Genérica."),
                    Suspect(review_id="a:1", reason="Misma fecha."),
                ],
            )
        ]
    )
    assert "Motivo: Genérica; Misma fecha." in render(report)
