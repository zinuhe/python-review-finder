import logging

import httpx
from pydantic import BaseModel
from pydantic_ai import Agent, ModelRetry, RunContext
from pydantic_ai.models import Model
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.ollama import OllamaProvider
from pydantic_ai.settings import ModelSettings

from app.config import Settings
from app.errors import ModelUnavailable
from app.models import Circle, CircleSummary, Claim, Product, Review

# Approximate characters per model call: ~24k chars is about 6-8k tokens of reviews, which leaves
# room for the instructions, the answer and Spanish text inside the 16k context.
BATCH_CHAR_BUDGET = 24_000
MAX_BODY_CHARS = 1_200
MAX_TITLE_CHARS = 200
OUTPUT_RETRIES = 2
NO_EVIDENCE_VERDICT = "Sin evidencia suficiente para un veredicto."
VERDICT_FAILED = "No se pudo generar el veredicto."
PREFLIGHT_TIMEOUT = 5.0

logger = logging.getLogger(__name__)

_COMMON_RULES = (
    "Escribe todos los textos en español. "
    "Si citas una reseña, conserva la cita en su idioma original y añade la traducción al español "
    "al lado. "
    "No inventes nada: usa solo lo que dicen las reseñas. "
    "Cada afirmación (pros, contras, quejas recurrentes) debe citar en review_ids los ids "
    "exactos de las reseñas que la respaldan, tal como aparecen entre corchetes. "
    "Las señales de reseñas falsas (fake_signals) son indicios, no veredictos: descríbelas con "
    "cautela y nunca afirmes que una reseña es falsa."
)
SUMMARIZE_INSTRUCTIONS = (
    "Resumes reseñas de un producto para un círculo de compradores. "
    "Cada reseña tiene el formato: [id] (puntuación, fecha, fuente) título — texto. "
    "Devuelve pros, contras, quejas recurrentes y señales de reseñas falsas. " + _COMMON_RULES
)
MERGE_INSTRUCTIONS = (
    "Recibes varios resúmenes parciales de reseñas del mismo producto y círculo. "
    "Combínalos en un solo resumen: une las afirmaciones repetidas, conserva los review_ids de "
    "cada una y no pierdas quejas recurrentes ni señales de reseñas falsas importantes. "
    + _COMMON_RULES
)
VERDICT_INSTRUCTIONS = (
    "Recibes los resúmenes de un producto por círculo (Quebec, Canadá, USA). "
    "Escribe en español un veredicto breve y prudente basado solo en esos resúmenes, y en "
    "contradictions lista las contradicciones entre círculos o fuentes. "
    "No inventes nada; si la evidencia es escasa, dilo."
)


class _CircleDraft(BaseModel):
    """What the model produces; circle and evidence_count are filled in by code."""

    pros: list[Claim]
    cons: list[Claim]
    recurring_complaints: list[Claim]
    fake_signals: list[str]


class _VerdictDraft(BaseModel):
    verdict: str
    contradictions: list[str]


def _check_ids(ctx: RunContext[frozenset[str]], output: _CircleDraft) -> _CircleDraft:
    """Claims may cite only the aliases (r1, r2, ...) shown in this call's input.

    Unknown aliases trigger a retry; on the final attempt the claims that cite them are dropped
    instead, so one invented citation does not cost the whole circle its summary.
    """
    claims = [*output.pros, *output.cons, *output.recurring_complaints]
    unknown = sorted({rid for claim in claims for rid in claim.review_ids} - ctx.deps)
    if not unknown:
        return output
    if ctx.retry < ctx.max_retries:
        raise ModelRetry(
            f"These review_ids are not in the input: {unknown}. "
            "Cite only ids exactly as they appear in square brackets."
        )
    logger.warning("dropping claims that cite unknown review ids: %s", unknown)

    def known(items: list[Claim]) -> list[Claim]:
        return [c for c in items if set(c.review_ids) <= ctx.deps]

    return output.model_copy(
        update={
            "pros": known(output.pros),
            "cons": known(output.cons),
            "recurring_complaints": known(output.recurring_complaints),
        }
    )


def _draft_agent(model: Model, instructions: str) -> Agent[frozenset[str], _CircleDraft]:
    agent = Agent(
        model,
        deps_type=frozenset[str],
        output_type=_CircleDraft,
        instructions=instructions,
        # Qwen3 thinks for minutes by default; Ollama maps "none" to think=false.
        model_settings=ModelSettings(extra_body={"reasoning_effort": "none"}),
        retries=OUTPUT_RETRIES,
    )
    agent.output_validator(_check_ids)
    return agent


def _one_line(text: str) -> str:
    """Collapse every run of whitespace (newlines included) into a single space."""
    return " ".join(text.split())


def format_review(review: Review, alias: str) -> str:
    """One prompt line per review; ``alias`` (r1, r2, ...) stands in for the long review id."""
    rating = "?" if review.rating is None else f"{review.rating:g}"
    when = review.date.isoformat() if review.date else "?"
    body = _one_line(review.body)[:MAX_BODY_CHARS]
    title = f"{_one_line(review.title)[:MAX_TITLE_CHARS]} — " if review.title else ""
    return f"[{alias}] ({rating}, {when}, {review.source}) {title}{body}"


def make_batches(
    items: list[tuple[str, str]], budget: int = BATCH_CHAR_BUDGET
) -> list[list[tuple[str, str]]]:
    """Group (review id, formatted line) pairs; each line counts its length plus a newline."""
    batches: list[list[tuple[str, str]]] = []
    current: list[tuple[str, str]] = []
    size = 0
    for item in items:
        cost = len(item[1]) + 1
        if current and size + cost > budget:
            batches.append(current)
            current, size = [], 0
        current.append(item)
        size += cost
    if current:
        batches.append(current)
    return batches


def ollama_hint(model_name: str) -> str:
    return f"Is Ollama running? Did you run `ollama create {model_name} -f Modelfile`?"


def _format_draft(index: int, draft: _CircleDraft) -> str:
    def claims(label: str, items: list[Claim]) -> list[str]:
        return [f"{label}: {c.text} [{', '.join(c.review_ids)}]" for c in items]

    lines = [
        f"Resumen parcial {index}",
        *claims("PRO", draft.pros),
        *claims("CONTRA", draft.cons),
        *claims("QUEJA", draft.recurring_complaints),
        *(f"SEÑAL: {s}" for s in draft.fake_signals),
    ]
    return "\n".join(lines)


class Summarizer:
    """Summarizes reviews per circle and writes the final verdict, using a local model."""

    def __init__(
        self,
        settings: Settings,
        model: Model | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._settings = settings
        self._client = client
        # An injected model (tests, another provider) is not Ollama: nothing to preflight.
        self._uses_ollama = model is None
        if model is None:
            model = OpenAIChatModel(
                settings.model_name,
                provider=OllamaProvider(base_url=settings.ollama_base_url),
            )
        self._summarize_agent = _draft_agent(model, SUMMARIZE_INSTRUCTIONS)
        self._merge_agent = _draft_agent(model, MERGE_INSTRUCTIONS)
        self._verdict_agent = Agent(
            model,
            output_type=_VerdictDraft,
            instructions=VERDICT_INSTRUCTIONS,
            model_settings=ModelSettings(extra_body={"reasoning_effort": "none"}),
            retries=OUTPUT_RETRIES,
        )

    async def preflight(self) -> None:
        """Ask Ollama which models it has; fail fast if it is down or the model is missing."""
        if not self._uses_ollama:
            return
        name = self._settings.model_name
        url = self._settings.ollama_base_url.rstrip("/") + "/models"
        try:
            if self._client is None:
                async with httpx.AsyncClient(timeout=PREFLIGHT_TIMEOUT) as client:
                    response = await client.get(url)
            else:
                response = await self._client.get(url, timeout=PREFLIGHT_TIMEOUT)
            response.raise_for_status()
            data = response.json().get("data", [])
            listed = {item.get("id") for item in data if isinstance(item, dict)}
        except (httpx.HTTPError, ValueError, AttributeError, TypeError) as error:
            raise ModelUnavailable(
                f"Could not reach Ollama at {url} ({error}). {ollama_hint(name)}"
            ) from error
        if name not in listed:
            raise ModelUnavailable(f"Model {name} not found in Ollama. {ollama_hint(name)}")

    async def summarize(
        self, product: Product, circle: Circle, reviews: list[Review]
    ) -> CircleSummary:
        if not reviews:
            return self._build(circle, None, 0)
        header = f"Producto: {product.title}\nCírculo: {circle.value}\n\n"
        # The model cites short aliases (r1, r2, ...) instead of copying long review ids.
        real_ids = {f"r{n}": review.id for n, review in enumerate(reviews, 1)}
        lines_by_alias = [
            (alias, format_review(r, alias)) for (alias, r) in zip(real_ids, reviews, strict=True)
        ]
        drafts: list[_CircleDraft] = []
        for batch in make_batches(lines_by_alias):
            aliases = frozenset(alias for alias, _ in batch)
            lines = "\n".join(line for _, line in batch)
            result = await self._summarize_agent.run(header + lines, deps=aliases)
            drafts.append(result.output)
        if len(drafts) == 1:
            final = drafts[0]
        else:
            partials = "\n\n".join(_format_draft(i, d) for i, d in enumerate(drafts, 1))
            merged = await self._merge_agent.run(
                f"{header}Resúmenes parciales:\n\n{partials}", deps=frozenset(real_ids)
            )
            final = merged.output
        return self._build(circle, _resolve(final, real_ids), len(reviews))

    async def verdict(
        self, product: Product, summaries: list[CircleSummary]
    ) -> tuple[str, list[str]]:
        # A failed circle has reviews but no summary: it must not read as "no evidence".
        usable = [s for s in summaries if not s.summary_failed]
        if all(s.evidence_count == 0 for s in usable):
            if any(s.summary_failed and s.evidence_count for s in summaries):
                return VERDICT_FAILED, []
            return NO_EVIDENCE_VERDICT, []
        prompt = f"Producto: {product.title}\n\n" + "\n\n".join(
            f"Círculo {s.circle.value} ({s.evidence_count} reseñas)\n"
            + _format_draft(0, _as_draft(s))
            for s in usable
        )
        result = await self._verdict_agent.run(prompt)
        return result.output.verdict, result.output.contradictions

    @staticmethod
    def _build(circle: Circle, draft: _CircleDraft | None, evidence_count: int) -> CircleSummary:
        return CircleSummary(
            circle=circle,
            pros=draft.pros if draft else [],
            cons=draft.cons if draft else [],
            recurring_complaints=draft.recurring_complaints if draft else [],
            fake_signals=draft.fake_signals if draft else [],
            evidence_count=evidence_count,
        )


def _resolve(draft: _CircleDraft, real_ids: dict[str, str]) -> _CircleDraft:
    """Replace the aliases cited by the model with the real review ids."""

    def claims(items: list[Claim]) -> list[Claim]:
        return [
            Claim(text=c.text, review_ids=list(dict.fromkeys(real_ids[a] for a in c.review_ids)))
            for c in items
        ]

    return draft.model_copy(
        update={
            "pros": claims(draft.pros),
            "cons": claims(draft.cons),
            "recurring_complaints": claims(draft.recurring_complaints),
        }
    )


def _as_draft(summary: CircleSummary) -> _CircleDraft:
    return _CircleDraft(
        pros=summary.pros,
        cons=summary.cons,
        recurring_complaints=summary.recurring_complaints,
        fake_signals=summary.fake_signals,
    )
