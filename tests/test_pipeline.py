"""Cross-module test: real Judge.me parsing -> ReviewFinder -> MarkdownReport, all offline."""

import json
from pathlib import Path

import httpx
from pydantic_ai.messages import ModelMessage, ModelResponse, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from app.cache import FileCache
from app.config import Settings
from app.models import Product
from app.orchestrator import ReviewFinder
from app.report import MarkdownReport
from app.sources.judgeme import JudgeMeSource
from app.sources.registry import SourceRegistry
from app.summarizer import Summarizer

FIXTURES = Path(__file__).parent / "fixtures"
URL = "https://www.eonfitfitness.com/en-ca/products/eonfitomni-e2-2-0-power-rack-ca"
PRODUCT = Product(
    url=URL,
    title="Rack",
    brand="Eonfit",
    identifiers={},
    identified_by="title",
    widgets={"judgeme": {}},
)


class FixedIdentifier:
    async def identify(self, url: str) -> Product:
        return PRODUCT


def judgeme_client() -> httpx.AsyncClient:
    page1 = json.loads((FIXTURES / "judgeme_page1.json").read_text(encoding="utf-8"))
    page2 = json.loads((FIXTURES / "judgeme_page2.json").read_text(encoding="utf-8"))
    # Make the first review (two photos) a Quebec one, so the Quebec circle keeps it.
    page1["html"] = page1["html"].replace("(Canada)", "(Laval, QC)", 1)
    pages = [page1, page2]

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith(".json"):
            return httpx.Response(200, json={"product": {"id": 9211439743231}})
        number = int(request.url.params["page"])
        if number > len(pages):
            return httpx.Response(200, json={"html": "", "total_count": 0})
        return httpx.Response(200, json=pages[number - 1])

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
    tool = info.output_tools[0]
    if "verdict" in tool.parameters_json_schema.get("properties", {}):
        args = {"verdict": "Buen rack.", "contradictions": []}
    else:
        claim = {"text": "Sólido", "review_ids": ["r1"]}
        args = {"pros": [claim], "cons": [], "recurring_complaints": [], "fake_signals": []}
    return ModelResponse(parts=[ToolCallPart(tool.name, json.dumps(args))])


async def test_quebec_photos_reach_the_report(tmp_path: Path) -> None:
    async with judgeme_client() as client:
        finder = ReviewFinder(
            FixedIdentifier(),
            SourceRegistry([JudgeMeSource(client)]),
            FileCache(tmp_path),
            Summarizer(Settings(), FunctionModel(model)),
        )
        report, reviews = await finder.run(URL)
    out = MarkdownReport().render(report, reviews)

    quebec = out.split("## Quebec")[1].split("## Canadá")[0]
    assert "Sólido" in quebec
    # Photos sit with their review in the full list, which says it came from Quebec.
    listing = out.split("## Todas las reseñas")[1]
    entry = next(block for block in listing.split("\n**") if "review-images.judgeme.com" in block)
    assert "Quebec" in entry.splitlines()[0]
    assert report.verdict == "Buen rack."
