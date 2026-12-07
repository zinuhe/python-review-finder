from pathlib import Path

import httpx
import pytest
from typer.testing import CliRunner

from app import cli
from app.browser import DedicatedBrowser, LoadedPage
from app.config import Settings
from app.errors import BrowserError, ModelUnavailable, ProductNotFound
from app.models import Circle, CircleSummary, Product, Report, Review
from app.orchestrator import ReviewFinder
from app.sources.amazon import AmazonSource
from app.sources.reddit import RedditSource

PRODUCT = Product(
    url="https://shop.example/p",
    title="Widget",
    brand="Acme",
    identifiers={"gtin13": "123"},
    identified_by="gtin",
)
REVIEW = Review(
    id="judge.me:1",
    source="judge.me",
    circle=Circle.CANADA,
    rating=5,
    title=None,
    body="great",
    language="en",
    author_country=None,
    date=None,
    verified=None,
    photo_urls=[],
    url=None,
)
REPORT = Report(
    product=PRODUCT,
    summaries=[
        CircleSummary(
            circle=Circle.CANADA,
            pros=[],
            cons=[],
            recurring_complaints=[],
            fake_signals=[],
            evidence_count=0,
        )
    ],
    unavailable=["reddit (quebec): HTTP 403"],
    verdict="Buen producto.",
    contradictions=[],
)

runner = CliRunner()


class StubFinder:
    def __init__(
        self,
        error: Exception | None = None,
        report: Report = REPORT,
        preflight_error: Exception | None = None,
    ) -> None:
        self.error = error
        self.report = report
        self.preflight_error = preflight_error
        self.calls: list[tuple[str, bool]] = []

    async def preflight(self) -> None:
        if self.preflight_error:
            raise self.preflight_error

    async def run(
        self, url: str, use_cache: bool = True
    ) -> tuple[Report, dict[Circle, dict[str, Review]]]:
        self.calls.append((url, use_cache))
        if self.error:
            raise self.error
        return self.report, {Circle.CANADA: {REVIEW.id: REVIEW}}


class StubIdentifier:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error

    async def identify(self, url: str) -> Product:
        if self.error:
            raise self.error
        return PRODUCT


class FakeSession:
    def __init__(self) -> None:
        self.shown: list[str] = []
        self.closed = False

    async def load(self, url: str) -> LoadedPage:
        raise AssertionError("tests never load pages")

    def stop(self, error: Exception) -> None:
        return None

    async def show(self, url: str) -> None:
        self.shown.append(url)

    async def close(self) -> None:
        self.closed = True


def use_finder(monkeypatch: pytest.MonkeyPatch, finder: StubFinder) -> None:
    monkeypatch.setattr(cli, "build_finder", lambda settings, client, session=None: finder)
    monkeypatch.setattr(cli, "build_session", lambda settings: FakeSession())


def test_run_writes_report_to_out(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    finder = StubFinder()
    use_finder(monkeypatch, finder)
    out = tmp_path / "r.md"
    result = runner.invoke(cli.app, ["run", "https://shop.example/p", "--out", str(out)])
    assert result.exit_code == 0, result.output
    assert "Buen producto." in out.read_text(encoding="utf-8")
    assert str(out) in result.output
    assert "1 source(s) unavailable" in result.output
    assert "reddit (quebec)" in result.output
    assert finder.calls == [("https://shop.example/p", True)]


def test_run_no_cache(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    finder = StubFinder()
    use_finder(monkeypatch, finder)
    result = runner.invoke(
        cli.app, ["run", "https://shop.example/p", "--no-cache", "--out", str(tmp_path / "r.md")]
    )
    assert result.exit_code == 0, result.output
    assert finder.calls == [("https://shop.example/p", False)]


def test_run_default_out_uses_product_key(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    use_finder(monkeypatch, StubFinder())
    monkeypatch.chdir(tmp_path)
    result = runner.invoke(cli.app, ["run", "https://shop.example/p"])
    assert result.exit_code == 0, result.output
    written = list(tmp_path.glob("report-*.md"))
    assert len(written) == 1
    assert "123" in written[0].name


def test_run_product_not_found_exits_1_without_traceback(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    use_finder(monkeypatch, StubFinder(ProductNotFound("no product data at https://x")))
    result = runner.invoke(cli.app, ["run", "https://x", "--out", str(tmp_path / "r.md")])
    assert result.exit_code == 1
    assert "no product data at https://x" in result.output
    assert "Traceback" not in result.output
    assert not (tmp_path / "r.md").exists()


def test_identify_prints_product(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "build_identifier", lambda client, session=None: StubIdentifier())
    monkeypatch.setattr(cli, "build_session", lambda settings: FakeSession())
    result = runner.invoke(cli.app, ["identify", "https://shop.example/p"])
    assert result.exit_code == 0, result.output
    for text in ("Widget", "Acme", "gtin", "gtin13", "123"):
        assert text in result.output


def test_identify_not_found(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "build_session", lambda settings: FakeSession())
    monkeypatch.setattr(
        cli,
        "build_identifier",
        lambda client, session=None: StubIdentifier(ProductNotFound("nope")),
    )
    result = runner.invoke(cli.app, ["identify", "https://x"])
    assert result.exit_code == 1
    assert "nope" in result.output
    assert "Traceback" not in result.output


def test_sources_lists_registered_sources() -> None:
    result = runner.invoke(cli.app, ["sources"])
    assert result.exit_code == 0, result.output
    assert "judge.me" in result.output
    assert "reddit" in result.output
    assert "store" in result.output


async def test_build_finder_wires_real_components() -> None:
    async with httpx.AsyncClient() as client:
        assert isinstance(cli.build_finder(Settings(), client), ReviewFinder)


def test_run_creates_missing_out_directory(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    use_finder(monkeypatch, StubFinder())
    out = tmp_path / "a" / "b" / "r.md"
    result = runner.invoke(cli.app, ["run", "https://shop.example/p", "--out", str(out)])
    assert result.exit_code == 0, result.output
    assert out.exists()


def test_run_unwritable_out_fails_before_running(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    finder = StubFinder()
    use_finder(monkeypatch, finder)
    blocker = tmp_path / "file"
    blocker.write_text("x")
    result = runner.invoke(
        cli.app, ["run", "https://shop.example/p", "--out", str(blocker / "r.md")]
    )
    assert result.exit_code == 1
    assert "Traceback" not in result.output
    assert finder.calls == []


async def test_build_sources_reddit_usa_searches_all_of_reddit() -> None:
    settings = Settings()
    async with httpx.AsyncClient() as client:
        sources = cli.build_sources(settings, client)
    assert [s.name for s in sources] == [
        "judge.me",
        "okendo",
        "yotpo",
        "stamped",
        "reddit",
        "amazon.ca",
        "amazon.com",
    ]
    reddit = sources[4]
    assert isinstance(reddit, RedditSource)
    mapping = reddit._subreddits  # noqa: SLF001
    assert mapping[Circle.USA] == []
    assert mapping[Circle.QUEBEC] == settings.quebec_subreddits
    assert mapping[Circle.CANADA] == settings.canada_subreddits


HINT = "Is Ollama running? Did you run `ollama create qwen3:14b-16k -f Modelfile`?"


def _failed(circle: Circle, count: int) -> CircleSummary:
    return CircleSummary(
        circle=circle,
        pros=[],
        cons=[],
        recurring_complaints=[],
        fake_signals=[],
        evidence_count=count,
        summary_failed=True,
    )


def test_run_exits_2_with_hint_when_every_summary_with_reviews_failed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    report = REPORT.model_copy(
        update={
            "summaries": [_failed(Circle.QUEBEC, 3), REPORT.summaries[0]],
            "unavailable": ["resumen (quebec): Connection error."],
            "verdict": "No se pudo generar el veredicto.",
        }
    )
    use_finder(monkeypatch, StubFinder(report=report))
    out = tmp_path / "r.md"
    result = runner.invoke(cli.app, ["run", "https://shop.example/p", "--out", str(out)])
    assert result.exit_code == 2
    assert out.exists()  # the report is still written
    assert HINT in result.output


def test_run_preflight_failure_exits_1_before_collecting(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    finder = StubFinder(preflight_error=ModelUnavailable(f"Model not available. {HINT}"))
    use_finder(monkeypatch, finder)
    out = tmp_path / "r.md"
    result = runner.invoke(cli.app, ["run", "https://shop.example/p", "--out", str(out)])
    assert result.exit_code == 1
    assert HINT in result.output
    assert finder.calls == []
    assert not out.exists()


def test_run_reports_source_and_model_failures_separately(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    report = REPORT.model_copy(
        update={
            "unavailable": [
                "reddit (quebec): HTTP 403",
                "resumen (canada): model exploded",
                "veredicto: bad output",
            ]
        }
    )
    use_finder(monkeypatch, StubFinder(report=report))
    result = runner.invoke(
        cli.app, ["run", "https://shop.example/p", "--out", str(tmp_path / "r.md")]
    )
    assert "1 source(s) unavailable: reddit (quebec): HTTP 403\n" in result.output
    assert (
        "2 model step(s) failed: resumen (canada): model exploded; veredicto: bad output"
        in result.output
    )


def test_run_model_failure_only_still_says_all_sources_available(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    report = REPORT.model_copy(update={"unavailable": ["veredicto: bad output"]})
    use_finder(monkeypatch, StubFinder(report=report))
    result = runner.invoke(
        cli.app, ["run", "https://shop.example/p", "--out", str(tmp_path / "r.md")]
    )
    assert "All sources available." in result.output
    assert "1 model step(s) failed: veredicto: bad output" in result.output


async def test_build_sources_amazon_markets_share_one_session() -> None:
    session = DedicatedBrowser(Settings())
    async with httpx.AsyncClient() as client:
        sources = cli.build_sources(Settings(), client, session)
    amazon = [s for s in sources if isinstance(s, AmazonSource)]
    assert [s.name for s in amazon] == ["amazon.ca", "amazon.com"]
    assert all(s._session is session for s in amazon)  # noqa: SLF001


def test_sources_lists_amazon_markets_with_their_circles() -> None:
    result = runner.invoke(cli.app, ["sources"])
    assert result.exit_code == 0, result.output
    assert "amazon.ca  (store)  circles: quebec, canada" in result.output
    assert "amazon.com  (store)  circles: usa" in result.output


def test_run_closes_the_browser_session(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    session = FakeSession()
    use_finder(monkeypatch, StubFinder())
    monkeypatch.setattr(cli, "build_session", lambda settings: session)
    result = runner.invoke(cli.app, ["run", "https://shop.example/p", "--out", str(tmp_path / "r")])
    assert result.exit_code == 0, result.output
    assert session.closed


def test_run_closes_the_browser_session_on_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    session = FakeSession()
    use_finder(monkeypatch, StubFinder(error=ProductNotFound("nope")))
    monkeypatch.setattr(cli, "build_session", lambda settings: session)
    result = runner.invoke(cli.app, ["run", "https://shop.example/p"])
    assert result.exit_code == 1
    assert session.closed


@pytest.mark.parametrize(("market", "host"), [("ca", "www.amazon.ca"), ("com", "www.amazon.com")])
def test_login_opens_sign_in_page_in_dedicated_browser(
    monkeypatch: pytest.MonkeyPatch, market: str, host: str
) -> None:
    session = FakeSession()
    monkeypatch.setattr(cli, "build_session", lambda settings: session)
    result = runner.invoke(cli.app, ["login", "--market", market])
    assert result.exit_code == 0, result.output
    assert len(session.shown) == 1
    assert session.shown[0].startswith(f"https://{host}/")
    assert session.closed
    assert "by hand" in result.output
    assert "password" in result.output


def test_login_defaults_to_amazon_ca(monkeypatch: pytest.MonkeyPatch) -> None:
    session = FakeSession()
    monkeypatch.setattr(cli, "build_session", lambda settings: session)
    result = runner.invoke(cli.app, ["login"])
    assert result.exit_code == 0, result.output
    assert session.shown[0].startswith("https://www.amazon.ca/")


def test_login_reports_browser_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    class Broken(FakeSession):
        async def show(self, url: str) -> None:
            raise BrowserError("Chrome could not be started")

    monkeypatch.setattr(cli, "build_session", lambda settings: Broken())
    result = runner.invoke(cli.app, ["login"])
    assert result.exit_code == 1
    assert "Chrome could not be started" in result.output
    assert "Traceback" not in result.output


def test_pydantic_ai_banner_is_turned_off() -> None:
    import os

    import app.cli  # noqa: F401  (importing the CLI sets it)

    assert os.environ.get("PYDANTIC_AI_NO_BANNER") == "1"
