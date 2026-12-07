import json
from collections.abc import Callable
from datetime import date

import httpx
import pytest
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    ToolCallPart,
    UserPromptPart,
)
from pydantic_ai.models.function import AgentInfo, FunctionModel

from app.config import Settings
from app.errors import ModelUnavailable
from app.models import Circle, CircleSummary, Claim, Product, Review
from app.summarizer import MAX_TITLE_CHARS, Summarizer, format_review, make_batches

PRODUCT = Product(
    url="https://example.com/p",
    title="Widget",
    brand=None,
    identifiers={},
    identified_by="title",
)


def make_review(n: int, body: str = "Great widget") -> Review:
    return Review(
        id=f"reddit:{n}",
        source="reddit",
        circle=Circle.QUEBEC,
        rating=4.0,
        title="Title",
        body=body,
        language="en",
        author_country=None,
        date=date(2026, 1, 1),
        verified=None,
        photo_urls=[],
        url=None,
    )


def answer(info: AgentInfo, **output: object) -> ModelResponse:
    """Reply through the output tool, whatever its name is."""
    tool = info.output_tools[0]
    return ModelResponse(parts=[ToolCallPart(tool.name, json.dumps(output))])


def prompt_text(messages: list[ModelMessage]) -> str:
    return "\n".join(
        str(part.content)
        for message in messages
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, UserPromptPart)
    )


def first_alias(text: str) -> str:
    first = next(line for line in text.splitlines() if line.startswith("[r"))
    return first[1 : first.index("]")]


def draft(*ids: str, evidence_count: int = 999) -> dict[str, object]:
    claim = [{"text": "Buena", "review_ids": list(ids)}]
    return {
        "pros": claim,
        "cons": [],
        "recurring_complaints": [],
        "fake_signals": [],
        "evidence_count": evidence_count,
    }


async def test_unknown_id_triggers_retry_then_succeeds() -> None:
    calls = 0

    def model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        nonlocal calls
        calls += 1
        if calls == 1:
            return answer(info, **draft("r999"))
        retry_text = str(messages[-1])
        assert "r999" in retry_text
        return answer(info, **draft("r1"))

    summarizer = Summarizer(Settings(), FunctionModel(model))
    summary = await summarizer.summarize(PRODUCT, Circle.QUEBEC, [make_review(1)])

    assert calls == 2
    assert summary.pros == [Claim(text="Buena", review_ids=["reddit:1"])]


async def test_no_reviews_never_calls_model() -> None:
    def model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        raise AssertionError("model must not be called")

    summarizer = Summarizer(Settings(), FunctionModel(model))
    summary = await summarizer.summarize(PRODUCT, Circle.USA, [])

    assert summary == CircleSummary(
        circle=Circle.USA,
        pros=[],
        cons=[],
        recurring_complaints=[],
        fake_signals=[],
        evidence_count=0,
    )


async def test_evidence_count_comes_from_input_not_model() -> None:
    def model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        return answer(info, **draft("r1", evidence_count=999))

    summarizer = Summarizer(Settings(), FunctionModel(model))
    reviews = [make_review(1), make_review(2)]
    summary = await summarizer.summarize(PRODUCT, Circle.QUEBEC, reviews)

    assert summary.evidence_count == 2
    assert summary.circle is Circle.QUEBEC


async def test_many_long_reviews_are_batched_and_merged() -> None:
    prompts: list[str] = []

    def model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        text = prompt_text(messages)
        prompts.append(text)
        if "Resúmenes parciales" in text:
            return answer(info, **draft("r1"))
        return answer(info, **draft(first_alias(text)))

    reviews = [make_review(n, "x" * 5000) for n in range(200)]
    summarizer = Summarizer(Settings(), FunctionModel(model))
    summary = await summarizer.summarize(PRODUCT, Circle.QUEBEC, reviews)

    assert len(prompts) > 2
    assert summary.evidence_count == 200
    # The last call is the merge: it receives batch summaries, not raw reviews.
    assert "Resúmenes parciales" in prompts[-1]
    assert "Buena" in prompts[-1]
    assert all("x" * 1200 in p for p in prompts[:-1])
    assert all("x" * 1201 not in p for p in prompts)


async def test_merge_validates_ids_against_union() -> None:
    calls = 0

    def model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        nonlocal calls
        calls += 1
        text = prompt_text(messages)
        if "Resúmenes parciales" in text:
            return answer(info, **draft("r1", "r40"))
        return answer(info, **draft(first_alias(text)))

    reviews = [make_review(n, "y" * 5000) for n in range(40)]
    summarizer = Summarizer(Settings(), FunctionModel(model))
    summary = await summarizer.summarize(PRODUCT, Circle.QUEBEC, reviews)

    assert set(summary.pros[0].review_ids) == {"reddit:0", "reddit:39"}


async def test_single_batch_has_no_merge_call() -> None:
    calls = 0

    def model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        nonlocal calls
        calls += 1
        return answer(info, **draft("r1"))

    await Summarizer(Settings(), FunctionModel(model)).summarize(
        PRODUCT, Circle.QUEBEC, [make_review(1), make_review(2)]
    )
    assert calls == 1


def summary(circle: Circle, count: int) -> CircleSummary:
    return CircleSummary(
        circle=circle,
        pros=[],
        cons=[],
        recurring_complaints=[],
        fake_signals=[],
        evidence_count=count,
    )


async def test_verdict_without_evidence_skips_model() -> None:
    def model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        raise AssertionError("model must not be called")

    text, contradictions = await Summarizer(Settings(), FunctionModel(model)).verdict(
        PRODUCT, [summary(Circle.QUEBEC, 0), summary(Circle.USA, 0)]
    )
    assert text == "Sin evidencia suficiente para un veredicto."
    assert contradictions == []


async def test_verdict_calls_model() -> None:
    def model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        return answer(info, verdict="Recomendado.", contradictions=["Quebec vs USA"])

    text, contradictions = await Summarizer(Settings(), FunctionModel(model)).verdict(
        PRODUCT, [summary(Circle.QUEBEC, 3)]
    )
    assert text == "Recomendado."
    assert contradictions == ["Quebec vs USA"]


def test_default_model_built_from_settings_without_network() -> None:
    summarizer = Summarizer(Settings())
    assert summarizer is not None


def test_format_review_with_missing_fields() -> None:
    review = make_review(1, "body text").model_copy(
        update={"rating": None, "date": None, "title": None}
    )
    assert format_review(review, "r1") == "[r1] (?, ?, reddit) body text"


def test_format_review_full_and_truncated() -> None:
    review = make_review(1, "b" * 2000).model_copy(update={"title": "t" * 500})
    line = format_review(review, "r1")
    assert line.startswith("[r1] (4, 2026-01-01, reddit) " + "t" * MAX_TITLE_CHARS + " — ")
    assert line.endswith("b" * 1200)
    assert "b" * 1201 not in line
    assert "t" * (MAX_TITLE_CHARS + 1) not in line


def test_make_batches_oversized_item_gets_own_batch() -> None:
    items = [("a", "x" * 5), ("b", "y" * 50), ("c", "z" * 5)]
    assert make_batches(items, budget=20) == [[items[0]], [items[1]], [items[2]]]


def test_make_batches_exact_fill_stays_and_newline_counts() -> None:
    # Each item costs len + 1 (newline): 9 + 1 = 10, so two fit exactly in 20.
    items = [("a", "x" * 9), ("b", "y" * 9), ("c", "z" * 9)]
    assert make_batches(items, budget=20) == [items[:2], items[2:]]
    # Without the newline accounting 19 would still fit two; with it, only one.
    assert make_batches(items, budget=19) == [[items[0]], [items[1]], [items[2]]]
    assert make_batches([], budget=20) == []


async def test_merge_prompt_carries_batch_claim_ids() -> None:
    prompts: list[str] = []

    def model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        text = prompt_text(messages)
        prompts.append(text)
        if "Resúmenes parciales" in text:
            return answer(info, **draft("r1"))
        return answer(info, **draft(first_alias(text)))

    reviews = [make_review(n, "y" * 5000) for n in range(40)]
    await Summarizer(Settings(), FunctionModel(model)).summarize(PRODUCT, Circle.QUEBEC, reviews)

    merge_prompt = prompts[-1]
    batch_prompts = prompts[:-1]
    assert len(batch_prompts) > 1
    for batch_prompt in batch_prompts:
        assert f"[{first_alias(batch_prompt)}]" in merge_prompt


async def test_merge_rejects_id_outside_union_then_retries() -> None:
    merge_calls = 0

    def model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        nonlocal merge_calls
        text = prompt_text(messages)
        if "Resúmenes parciales" in text:
            merge_calls += 1
            if merge_calls == 1:
                return answer(info, **draft("r1", "r4040"))
            assert "r4040" in str(messages[-1])
            return answer(info, **draft("r1"))
        return answer(info, **draft(first_alias(text)))

    reviews = [make_review(n, "y" * 5000) for n in range(40)]
    summary = await Summarizer(Settings(), FunctionModel(model)).summarize(
        PRODUCT, Circle.QUEBEC, reviews
    )
    assert merge_calls == 2
    assert summary.pros[0].review_ids == ["reddit:0"]


def test_format_review_collapses_newlines_and_whitespace_to_one_line() -> None:
    review = make_review(1, "First paragraph.\n\n  Second\tparagraph.\r\nThird.").model_copy(
        update={"title": "Great\n  rack"}
    )
    line = format_review(review, "r1")
    assert "\n" not in line and "\r" not in line and "\t" not in line
    assert line.endswith("Great rack — First paragraph. Second paragraph. Third.")


async def test_prompt_uses_short_aliases_and_claims_map_back_to_real_ids() -> None:
    prompts: list[str] = []

    def model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        prompts.append(prompt_text(messages))
        return answer(info, **draft("r2"))

    reviews = [make_review(7), make_review(8)]
    summary = await Summarizer(Settings(), FunctionModel(model)).summarize(
        PRODUCT, Circle.QUEBEC, reviews
    )
    assert "[r1] " in prompts[0] and "[r2] " in prompts[0]
    assert "reddit:7" not in prompts[0] and "reddit:8" not in prompts[0]
    assert summary.pros == [Claim(text="Buena", review_ids=["reddit:8"])]


async def test_unknown_alias_on_final_attempt_drops_the_claim_instead_of_failing() -> None:
    calls = 0

    def model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        nonlocal calls
        calls += 1
        claims = [
            {"text": "Buena", "review_ids": ["r1"]},
            {"text": "Inventada", "review_ids": ["r1", "r77"]},
        ]
        return answer(info, pros=claims, cons=[], recurring_complaints=[], fake_signals=["s"])

    summary = await Summarizer(Settings(), FunctionModel(model)).summarize(
        PRODUCT, Circle.QUEBEC, [make_review(5)]
    )
    assert calls == 3  # first try plus OUTPUT_RETRIES retries
    assert summary.pros == [Claim(text="Buena", review_ids=["reddit:5"])]
    assert summary.fake_signals == ["s"]
    assert summary.evidence_count == 1


def failed_summary(circle: Circle, count: int) -> CircleSummary:
    return summary(circle, count).model_copy(update={"summary_failed": True})


async def test_verdict_leaves_failed_circles_out_of_the_prompt() -> None:
    prompts: list[str] = []

    def model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        prompts.append(prompt_text(messages))
        return answer(info, verdict="Bien.", contradictions=[])

    text, _ = await Summarizer(Settings(), FunctionModel(model)).verdict(
        PRODUCT, [failed_summary(Circle.QUEBEC, 4), summary(Circle.CANADA, 3)]
    )
    assert text == "Bien."
    assert "Círculo canada" in prompts[0]
    assert "quebec" not in prompts[0]


async def test_verdict_fails_without_model_when_every_circle_with_reviews_failed() -> None:
    def model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        raise AssertionError("model must not be called")

    text, contradictions = await Summarizer(Settings(), FunctionModel(model)).verdict(
        PRODUCT, [failed_summary(Circle.QUEBEC, 4), summary(Circle.CANADA, 0)]
    )
    assert text == "No se pudo generar el veredicto."
    assert contradictions == []


def _ollama(handler: Callable[[httpx.Request], httpx.Response]) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def test_preflight_passes_when_ollama_lists_the_model() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(200, json={"object": "list", "data": [{"id": "qwen3:14b-16k"}]})

    await Summarizer(Settings(), client=_ollama(handler)).preflight()
    assert seen == ["http://localhost:11434/v1/models"]


async def test_preflight_fails_with_hint_when_model_missing() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"object": "list", "data": [{"id": "qwen3:14b"}]})

    with pytest.raises(ModelUnavailable) as error:
        await Summarizer(Settings(), client=_ollama(handler)).preflight()
    assert "Did you run `ollama create qwen3:14b-16k -f Modelfile`?" in str(error.value)


async def test_preflight_fails_with_hint_when_ollama_is_down() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Connection refused")

    with pytest.raises(ModelUnavailable) as error:
        await Summarizer(Settings(), client=_ollama(handler)).preflight()
    assert "Is Ollama running?" in str(error.value)


async def test_preflight_skipped_when_model_is_injected() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("no request expected")

    def model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        raise AssertionError("model must not be called")

    await Summarizer(Settings(), FunctionModel(model), client=_ollama(handler)).preflight()
