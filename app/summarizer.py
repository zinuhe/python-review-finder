import logging
import re
from collections import defaultdict

import httpx
from pydantic import BaseModel
from pydantic_ai import Agent, ModelRetry, RunContext
from pydantic_ai.models import Model
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.ollama import OllamaProvider
from pydantic_ai.settings import ModelSettings

from app.config import Settings
from app.errors import ModelUnavailable
from app.models import Circle, CircleSummary, Claim, Product, Review, Suspect

# Approximate characters per model call: ~24k chars is about 6-8k tokens of reviews, which leaves
# room for the instructions, the answer and Spanish text inside the 16k context.
BATCH_CHAR_BUDGET = 24_000
MAX_BODY_CHARS = 1_200
MAX_TITLE_CHARS = 200
OUTPUT_RETRIES = 2
NO_EVIDENCE_VERDICT = "Sin evidencia suficiente para un veredicto."
VERDICT_FAILED = "No se pudo generar el veredicto."
PREFLIGHT_TIMEOUT = 5.0
# A claim is one idea in one short sentence; longer texts are sent back once to be split.
MAX_CLAIM_CHARS = 240
# Hints computed by code for the model: dates shared by this many reviews, bodies this short.
SAME_DAY_MIN = 3
SHORT_BODY_CHARS = 10
IMPORTED_ORIGIN = "another_provider"

logger = logging.getLogger(__name__)

_COMMON_RULES = (
    "Escribe todos los textos en español. "
    "Si citas una reseña, conserva la cita en su idioma original y añade la traducción al español "
    "al lado. "
    "No inventes nada: usa solo lo que dicen las reseñas. "
    "Cada afirmación (pros, contras, quejas recurrentes) es UNA sola idea en una oración corta "
    "(máximo 25 palabras); si hay varias ideas, escribe varias afirmaciones. "
    "Cada afirmación cita en review_ids los ids exactos de las reseñas que respaldan esa idea, "
    "tal como aparecen entre corchetes, y solo esas. "
    "Nunca escribas ids (r1, r2...) dentro de los textos: van solo en review_ids y review_id. "
    "fake_signals son patrones generales del conjunto de reseñas; suspects son reseñas concretas "
    "que parecen sospechosas, cada una con su review_id y el motivo. Ambos son indicios, no "
    "veredictos: descríbelos con cautela y nunca afirmes que una reseña es falsa. "
    "Las pistas calculadas por código son indicios: úsalas con criterio; que una reseña sea "
    "importada de otra plataforma no basta para marcarla. "
    "El idioma tampoco es señal: en Quebec se escribe en francés."
)
SUMMARIZE_INSTRUCTIONS = (
    "Resumes reseñas de un producto para un círculo de compradores. "
    "Cada reseña tiene el formato: [id] (puntuación, fecha, fuente) título — texto. "
    "Devuelve pros, contras, quejas recurrentes, señales generales de reseñas falsas "
    "(fake_signals) y reseñas sospechosas (suspects). " + _COMMON_RULES
)
MERGE_INSTRUCTIONS = (
    "Recibes varios resúmenes parciales de reseñas del mismo producto y círculo. "
    "Combínalos en un solo resumen: une las afirmaciones repetidas, conserva los review_ids de "
    "cada una y no pierdas quejas recurrentes, señales de reseñas falsas ni reseñas "
    "sospechosas (las líneas SOSPECHOSA [id]: motivo). " + _COMMON_RULES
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
    suspects: list[Suspect] = []


class _VerdictDraft(BaseModel):
    verdict: str
    contradictions: list[str]


_ALIAS = re.compile(r"\br\d+\b")
_EMPTY_BRACKETS = re.compile(r"[(\[](?:[\s,;]|\by\b|\band\b)*[)\]]")
_TRAILING_JOINERS = re.compile(r"(?:[\s,;:]|\by\b|\band\b)+$")


def _has_alias(text: str, known: frozenset[str]) -> bool:
    """True if ``text`` names one of this call's aliases ("r17" in "llantas r17" may not be one)."""
    return any(token in known for token in _ALIAS.findall(text))


def _strip_aliases(text: str, known: frozenset[str]) -> str:
    """Remove this call's aliases and the punctuation they leave; other texts stay as they are."""
    if not _has_alias(text, known):
        return text
    cleaned = _ALIAS.sub(lambda m: "" if m.group() in known else m.group(), text)
    cleaned = _EMPTY_BRACKETS.sub("", cleaned)
    cleaned = " ".join(_TRAILING_JOINERS.sub("", cleaned).split())
    return cleaned if re.search(r"\w", cleaned) else ""


def _claims(draft: _CircleDraft) -> list[Claim]:
    return [*draft.pros, *draft.cons, *draft.recurring_complaints]


def _problems(draft: _CircleDraft, known: frozenset[str], check_length: bool) -> list[str]:
    cited = {rid for claim in _claims(draft) for rid in claim.review_ids}
    cited |= {suspect.review_id for suspect in draft.suspects}
    problems: list[str] = []
    if unknown := sorted(cited - known):
        problems.append(
            f"These review_ids are not in the input: {unknown}. "
            "Cite only ids exactly as they appear in square brackets."
        )
    texts = [c.text for c in _claims(draft)] + draft.fake_signals
    texts += [s.reason for s in draft.suspects]
    if with_ids := [t for t in texts if _has_alias(t, known)]:
        problems.append(
            f"These texts contain review ids: {with_ids}. Never write ids inside a text: they "
            "go only in review_ids and review_id."
        )
    long = [c.text for c in _claims(draft) if len(c.text) > MAX_CLAIM_CHARS]
    if check_length and long:
        problems.append(
            f"These claims are too long: {long}. Each claim is una sola idea in one short "
            "sentence; split them into several claims."
        )
    return problems


def _check_draft(ctx: RunContext[frozenset[str]], output: _CircleDraft) -> _CircleDraft:
    """Ids must be the aliases shown in this call; texts carry no ids; one idea per claim.

    Problems trigger a retry; a long claim only the first time (retries are shared with
    malformed answers, so length must not use them up). On the final attempt the summary is
    cleaned instead of failing: claims and suspects citing unknown aliases are dropped, aliases
    are removed from the texts that have them (texts left empty are dropped) and long claims
    are kept as they are.
    """
    problems = _problems(output, ctx.deps, check_length=ctx.retry == 0)
    if not problems:
        return output
    if ctx.retry < ctx.max_retries:
        raise ModelRetry(" ".join(problems))
    logger.warning("cleaning the model's summary on its final attempt: %s", " ".join(problems))

    def claims(items: list[Claim]) -> list[Claim]:
        kept = []
        for claim in items:
            text = _strip_aliases(claim.text, ctx.deps)
            if text and set(claim.review_ids) <= ctx.deps:
                kept.append(Claim(text=text, review_ids=claim.review_ids))
        return kept

    suspects = []
    for suspect in output.suspects:
        reason = _strip_aliases(suspect.reason, ctx.deps)
        if reason and suspect.review_id in ctx.deps:
            suspects.append(Suspect(review_id=suspect.review_id, reason=reason))
    return output.model_copy(
        update={
            "pros": claims(output.pros),
            "cons": claims(output.cons),
            "recurring_complaints": claims(output.recurring_complaints),
            "fake_signals": [t for s in output.fake_signals if (t := _strip_aliases(s, ctx.deps))],
            "suspects": suspects,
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
    agent.output_validator(_check_draft)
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


def review_hints(items: list[tuple[str, Review]]) -> list[str]:
    """Patterns code can see for sure, handed to the model as hints (never as proof)."""
    by_day: dict[str, list[str]] = defaultdict(list)
    for alias, review in items:
        if review.date:
            by_day[review.date.isoformat()].append(alias)
    hints = [
        f"{len(aliases)} reseñas con la misma fecha {day}: {', '.join(aliases)}"
        for day, aliases in sorted(by_day.items())
        if len(aliases) >= SAME_DAY_MIN
    ]
    if short := [a for a, r in items if len(r.body.strip()) < SHORT_BODY_CHARS]:
        hints.append(f"Texto muy corto: {', '.join(short)}")
    if imported := [a for a, r in items if r.origin == IMPORTED_ORIGIN]:
        hints.append(
            f"{len(imported)} de {len(items)} reseñas importadas de otra plataforma: "
            + ", ".join(imported)
        )
    return hints


def ollama_hint(model_name: str) -> str:
    return f"Is Ollama running? Did you run `ollama create {model_name} -f Modelfile`?"


def _format_draft(index: int, draft: _CircleDraft, suspect_ids: bool = True) -> str:
    def claims(label: str, items: list[Claim]) -> list[str]:
        return [f"{label}: {c.text} [{', '.join(c.review_ids)}]" for c in items]

    lines = [
        f"Resumen parcial {index}",
        *claims("PRO", draft.pros),
        *claims("CONTRA", draft.cons),
        *claims("QUEJA", draft.recurring_complaints),
        *(f"SEÑAL: {s}" for s in draft.fake_signals),
        *(
            f"SOSPECHOSA [{s.review_id}]: {s.reason}" if suspect_ids else f"SOSPECHOSA: {s.reason}"
            for s in draft.suspects
        ),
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
        reviews_by_alias = dict(zip(real_ids, reviews, strict=True))
        drafts: list[_CircleDraft] = []
        for batch in make_batches(lines_by_alias):
            aliases = frozenset(alias for alias, _ in batch)
            lines = "\n".join(line for _, line in batch)
            hints = review_hints([(alias, reviews_by_alias[alias]) for alias, _ in batch])
            hint_block = (
                "Pistas calculadas por código (indicios, no pruebas):\n"
                + "\n".join(f"- {hint}" for hint in hints)
                + "\n\n"
                if hints
                else ""
            )
            result = await self._summarize_agent.run(header + hint_block + lines, deps=aliases)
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
            + _format_draft(0, _as_draft(s), suspect_ids=False)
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
            suspects=draft.suspects if draft else [],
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
            "suspects": list(
                {
                    (real_ids[s.review_id], s.reason): Suspect(
                        review_id=real_ids[s.review_id], reason=s.reason
                    )
                    for s in draft.suspects
                }.values()
            ),
        }
    )


def _as_draft(summary: CircleSummary) -> _CircleDraft:
    return _CircleDraft(
        pros=summary.pros,
        cons=summary.cons,
        recurring_complaints=summary.recurring_complaints,
        fake_signals=summary.fake_signals,
        suspects=summary.suspects,
    )
