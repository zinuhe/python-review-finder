import json

from app.html_report import HtmlReport, report_data
from app.models import Circle, Product, Report, Review, Video
from app.report import MarkdownReport, video_meta

PRODUCT = Product(
    url="https://shop.example/p",
    title="Widget",
    brand="Acme",
    identifiers={},
    identified_by="title",
)
VIDEOS = [
    Video(
        id="v1",
        title="Acme Widget review [honest]",
        channel="Gym Guy",
        url="https://www.youtube.com/watch?v=v1",
        published="2025-09-26",
        views=14285,
        duration="17:37",
    ),
    Video(
        id="v2", title="Acme unboxing", channel="Unboxer", url="https://www.youtube.com/watch?v=v2"
    ),
    Video(id="v3", title="Odd link", channel="X", url="javascript:alert(1)"),
]


def _report(videos: list[Video]) -> Report:
    return Report(
        product=PRODUCT,
        summaries=[],
        unavailable=[],
        verdict="Buen producto.",
        contradictions=[],
        videos=videos,
    )


REVIEWS: dict[Circle, dict[str, Review]] = {}


def test_video_meta_skips_what_the_source_did_not_give() -> None:
    assert video_meta(VIDEOS[0]) == ["Gym Guy", "2025-09-26", "14,285 vistas", "17:37"]
    assert video_meta(VIDEOS[1]) == ["Unboxer"]


def test_markdown_lists_the_videos_at_the_end() -> None:
    text = MarkdownReport().render(_report(VIDEOS), REVIEWS)
    section = text.split("## Videos relacionados")[1]
    assert text.index("## Cómo se identificó el producto") < text.index("## Videos relacionados")
    assert "no cuentan como reseñas" in section
    assert (
        "- [Acme Widget review \\[honest\\]](https://www.youtube.com/watch?v=v1)"
        " · Gym Guy · 2025-09-26 · 14,285 vistas · 17:37"
    ) in section
    assert "- [Acme unboxing](https://www.youtube.com/watch?v=v2) · Unboxer" in section


def test_markdown_does_not_link_a_non_web_video_url() -> None:
    text = MarkdownReport().render(_report(VIDEOS), REVIEWS)
    assert "javascript:alert" not in text.replace("Odd link", "")
    assert "- Odd link · X" in text


def test_markdown_has_no_videos_section_without_videos() -> None:
    assert "Videos relacionados" not in MarkdownReport().render(_report([]), REVIEWS)


def test_html_data_carries_the_videos_with_safe_links_only() -> None:
    data = report_data(_report(VIDEOS), REVIEWS)
    assert data["videos"][0] == {
        "title": "Acme Widget review [honest]",
        "url": "https://www.youtube.com/watch?v=v1",
        "meta": ["Gym Guy", "2025-09-26", "14,285 vistas", "17:37"],
    }
    assert data["videos"][2]["url"] is None  # not an http(s) link


def test_html_page_embeds_the_videos_and_the_script_that_shows_them() -> None:
    page = HtmlReport().render(_report(VIDEOS), REVIEWS)
    assert "Videos relacionados" in page  # the script's section title
    start = page.index('id="report-data">') + len('id="report-data">')
    data = json.loads(page[start : page.index("</script>", start)])
    assert [v["title"] for v in data["videos"]][:2] == [
        "Acme Widget review [honest]",
        "Acme unboxing",
    ]


def test_html_data_has_an_empty_video_list_without_videos() -> None:
    assert report_data(_report([]), REVIEWS)["videos"] == []
