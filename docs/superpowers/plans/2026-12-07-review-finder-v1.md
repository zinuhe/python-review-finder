# python-review-finder v1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Given a product URL, collect reviews in widening circles (Quebec, Canada, USA) and write a Spanish Markdown report with cited pros, cons, recurring complaints, fake-review signals, photo links and a short verdict.

**Architecture:** Deterministic Python orchestrates sources (one class per source, same interface) circle by circle. A local model (Ollama, through PydanticAI with typed output) only summarizes each circle. Amazon is read through a dedicated Chrome profile the user logs into by hand.

**Tech Stack:** Python 3.14+, pydantic, pydantic-settings, pydantic-ai-slim[openai], httpx, typer, playwright; dev: pytest, ruff, mypy.

**Spec:** `docs/design.md`

## Global Constraints

- Layout follows the sibling repos: `app/`, `tests/`, `requirements.txt`, `requirements-dev.txt`, plus `pyproject.toml` (ruff, mypy strict, pytest) and a CI like `python-banner`'s. Code, README and commit messages in English; only the report and chat are Spanish.
- Python >= 3.14, no `uv`: `python3 -m venv .venv`, `pip`.
- Model: `qwen3:14b-16k` via Ollama's OpenAI-compatible API (`http://localhost:11434/v1`). Quotes stay in their original language with the translation next to them.
- Secrets, cookies, the Chrome profile (`~/.review-finder/chrome-profile`) and the cache (`~/.review-finder/cache`) never enter the repo. The assistant never types the Amazon password or 2FA; the user logs in by hand. On a CAPTCHA the run stops and says so; it never tries to get past it.
- A source that fails is recorded as "unavailable" in the report; it does not abort the run.
- Git: repo-local `user.email = zinuhe@users.noreply.github.com`, remote `git@github-personal:zinuhe/python-review-finder.git`. Commit steps below are checkpoints: commit only when Jimmy asks; no `Co-Authored-By` trailer, no "Generated with Claude Code" footer.
- Every fix to a bug found later needs a test proven to fail on the old code.
- Tests never touch the network or Ollama: fixtures under `tests/fixtures/`, PydanticAI `TestModel`/`FunctionModel`, `httpx.MockTransport`.

## Review Focus

1. Product page with no GTIN/UPC/ASIN (the test URL has SKUs only): identification must fall back to brand + title and say so in the report.
2. A circle with zero reviews: the report says "no evidence found", never an invented summary.
3. The model cites a review id that was not in its input: the output validator rejects it and the model is retried.
4. Reddit returns 429 or an empty listing: `SourceError`, report shows the source as unavailable.
5. Amazon session not logged in, or a CAPTCHA appears: stop with a clear message; no partial Amazon data is passed off as complete.

---

### Task 1: Skeleton, tooling and settings

**Files:**
- Create: `pyproject.toml`, `requirements.txt`, `requirements-dev.txt`, `.gitignore`, `LICENSE` (MIT, copy of `python-banner`'s), `README.md` (stub), `.github/workflows/ci.yml` (copy of `python-banner`'s, test + ruff + mypy), `app/__init__.py`, `app/config.py`, `tests/__init__.py`, `tests/conftest.py`, `tests/test_config.py`

**Interfaces:**
- Produces: `class Settings(BaseSettings)` with `model_name: str = "qwen3:14b-16k"`, `ollama_base_url: str = "http://localhost:11434/v1"`, `data_dir: Path = ~/.review-finder`, `cache_dir` and `chrome_profile_dir` derived from it, `quebec_subreddits: list[str] = ["Quebec", "montreal", "QuebecLibre"]`, `canada_subreddits: list[str] = ["canada", "CanadianFitness"]`, `chrome_debug_port: int = 9222`. Env prefix `REVIEW_FINDER_`. `get_settings() -> Settings`.

- [ ] **Step 1:** `git init`, set the repo-local email and remote; create `.venv`, install `requirements-dev.txt`.
- [ ] **Step 2: Write failing test** `test_settings_defaults` (model name, URL, cache under data_dir) and `test_settings_env_override` (`REVIEW_FINDER_MODEL_NAME=x` wins).
- [ ] **Step 3:** Run `.venv/bin/pytest tests/test_config.py -v`. Expected: FAIL (module missing).
- [ ] **Step 4:** Implement `Settings` and `get_settings`; write the config files and CI.
- [ ] **Step 5:** Run `pytest -q`, `ruff check .`, `mypy app`. Expected: all pass.
- [ ] **Step 6:** Checkpoint commit "Add project skeleton and settings".

### Task 2: Domain models and errors

**Files:** Create `app/models.py`, `app/errors.py`, `tests/test_models.py`

**Interfaces:**
- Produces (Pydantic models, all frozen): `Circle` (StrEnum: `QUEBEC`, `CANADA`, `USA`), `Product(url: str, title: str, brand: str | None, identifiers: dict[str, str], identified_by: str)` where `identified_by` is `"gtin" | "sku" | "title"`; `Review(id: str, source: str, circle: Circle, rating: float | None, title: str | None, body: str, language: str | None, author_country: str | None, date: date | None, verified: bool | None, photo_urls: list[str], url: str | None)`; `SourceResult(source: str, circle: Circle, reviews: list[Review], error: str | None)`; `CircleSummary(circle, pros: list[Claim], cons: list[Claim], recurring_complaints: list[Claim], fake_signals: list[str], evidence_count: int)` with `Claim(text: str, review_ids: list[str])`; `Report(product, summaries: list[CircleSummary], unavailable: list[str], verdict: str, contradictions: list[str])`.
- Errors: `ReviewFinderError`, `SourceError(source: str, message: str)`, `ProductNotFound`, `LoginRequired`, `CaptchaDetected`.

- [ ] **Step 1:** Tests: `Review` requires non-empty `body`; `Claim` requires at least one `review_ids`; `SourceResult` with `error` set and reviews empty is valid; models are immutable.
- [ ] **Step 2:** Run, expect FAIL. **Step 3:** Implement. **Step 4:** Run, expect PASS. **Step 5:** Checkpoint commit.

### Task 3: File cache

**Files:** Create `app/cache.py`, `tests/test_cache.py`

**Interfaces:**
- Produces: `class FileCache(root: Path)` with `get(product_key: str, circle: Circle, source: str) -> SourceResult | None` and `put(product_key: str, result: SourceResult) -> None` (JSON files under `root/<product_key>/<circle>/<source>.json`); `product_key(product: Product) -> str` (stable slug from the best identifier, falling back to a hash of the URL).

- [ ] **Step 1:** Tests: round trip returns an equal `SourceResult`; missing entry returns `None`; a result with `error` is **not** cached; corrupt JSON returns `None` instead of raising.
- [ ] **Steps 2-5:** fail, implement, pass, checkpoint.

### Task 4: Source interface and registry

**Files:** Create `app/sources/__init__.py`, `app/sources/base.py`, `app/sources/registry.py`, `tests/test_registry.py`

**Interfaces:**
- Produces: `class ReviewSource(ABC)` with `name: str`, `supports(product: Product, circle: Circle) -> bool`, `async fetch(product: Product, circle: Circle) -> list[Review]` (raises `SourceError`). `class SourceRegistry(sources: Sequence[ReviewSource])` with `for_circle(product, circle) -> list[ReviewSource]`.

- [ ] **Steps:** tests with two fake sources (one unsupported for `USA`); registry returns only supporting ones, in registration order. Fail, implement, pass, checkpoint.

### Task 5: Product identification

**Files:** Create `app/product.py`, `tests/test_product.py`, `tests/fixtures/eonfit_product.html`, `tests/fixtures/eonfit_product.json`

**Interfaces:**
- Consumes: `Product`, `ProductNotFound`.
- Produces: `class ProductIdentifier(client: httpx.AsyncClient)` with `async identify(url: str) -> Product`. Order: JSON-LD `Product` block (`name`, `brand`, `gtin*`, `sku`), then Shopify `<url>.json` when the host is a Shopify store, then `ProductNotFound`. Amazon URLs: ASIN from the path (`/dp/<ASIN>`), title from the page via Task 12's session (identification for Amazon is added there).

- [ ] **Step 1:** Save the real page and `.json` of the Eonfit URL as fixtures. Tests with `httpx.MockTransport`: title is "EonfitOmni® E2 2.0 Power Rack", brand "Eonfit Fitness", `identified_by == "sku"` (the page has SKUs, no GTIN); a page with a GTIN yields `identified_by == "gtin"`; a page with no product data raises `ProductNotFound`.
- [ ] **Steps 2-5:** fail, implement, pass, checkpoint.

### Task 6: Judge.me source (first real source)

**Files:** Create `app/sources/judgeme.py`, `tests/test_judgeme.py`, `tests/fixtures/judgeme_page*.json`

**Interfaces:**
- Produces: `class JudgeMeSource(ReviewSource)`, `name = "judge.me"`, built with `httpx.AsyncClient`; `supports` is true for the store's own market only (a `.ca` URL maps to `QUEBEC` and `CANADA`).

- [ ] **Step 1 (spike, no code kept):** With the real product page, find how the Judge.me widget loads reviews (its public endpoint, parameters, pagination, whether it returns reviewer country and photos). Record 2 pages as fixtures and write what was found at the top of `judgeme.py`. If Judge.me exposes no usable endpoint, stop and report to Jimmy before continuing.
- [ ] **Step 2:** Tests: pages are concatenated until the last one; photos map to `photo_urls`; `Circle.QUEBEC` keeps only French reviews or reviewers with a Quebec location, `CANADA` keeps all; HTTP 4xx/5xx raises `SourceError("judge.me", ...)`.
- [ ] **Steps 3-5:** fail, implement, pass, checkpoint.

### Task 7: Reddit source

**Files:** Create `app/sources/reddit.py`, `tests/test_reddit.py`, `tests/fixtures/reddit_search.json`, `tests/fixtures/reddit_thread.json`

**Interfaces:**
- Produces: `class RedditSource(ReviewSource)`, `name = "reddit"`, constructed with `client: httpx.AsyncClient`, `subreddits_by_circle: Mapping[Circle, list[str]]`. Queries the public JSON search for brand + model per subreddit, reads the top threads' comments, one `Review` per relevant comment (`rating=None`, `url` set). A descriptive `User-Agent` and a minimum delay between requests.

- [ ] **Steps:** tests: Quebec circle queries only the Quebec subreddits; USA queries general subreddits; comments not mentioning the product are dropped; HTTP 429 raises `SourceError` (Review Focus 4); deleted/removed comments are skipped. Fail, implement, pass, checkpoint.

### Task 8: Summarizer (PydanticAI)

**Files:** Create `app/summarizer.py`, `tests/test_summarizer.py`

**Interfaces:**
- Consumes: `Review`, `Circle`, `CircleSummary`, `Product`, `Settings`.
- Produces: `class Summarizer(model: Model | None = None, settings: Settings)` with `async summarize(product: Product, circle: Circle, reviews: list[Review]) -> CircleSummary` and `async verdict(product: Product, summaries: list[CircleSummary]) -> tuple[str, list[str]]` (verdict text and contradictions). Agent with `output_type=CircleSummary`, instructions in Spanish, reviews passed as a list with ids. An output validator rejects any `Claim.review_ids` not in the input (Review Focus 3). With zero reviews it returns a summary with `evidence_count=0` **without calling the model** (Review Focus 2). Long inputs are batched to fit the 16k context.

- [ ] **Step 1:** Tests with `FunctionModel`: a cited id that does not exist triggers a retry and then succeeds; with no reviews the model is never called; `evidence_count` equals the number of reviews passed in, not what the model says; 200 long reviews are split into several calls.
- [ ] **Steps 2-5:** fail, implement, pass, checkpoint.

### Task 9: Markdown report

**Files:** Create `app/report.py`, `tests/test_report.py`

**Interfaces:**
- Produces: `class MarkdownReport` with `render(report: Report, reviews_by_id: Mapping[str, Review]) -> str`. Sections: product, verdict, one per circle (pros, cons, recurring complaints, fake signals, photo links), contradictions, unavailable sources, how the product was identified. Each claim lists its sources as links.

- [ ] **Steps:** snapshot-style test on a small `Report` (checks headings and that every claim line has a link); a circle with `evidence_count == 0` renders "sin evidencia encontrada"; unavailable sources are listed. Fail, implement, pass, checkpoint.

### Task 10: Orchestrator

**Files:** Create `app/orchestrator.py`, `tests/test_orchestrator.py`

**Interfaces:**
- Consumes: Tasks 3-9.
- Produces: `class ReviewFinder(identifier, registry, cache, summarizer)` with `async run(url: str) -> tuple[Report, dict[str, Review]]`. Circles in order `QUEBEC`, `CANADA`, `USA`; `USA` runs only if some source in the registry reports the product available there (by GTIN, then model/title match); sources of a circle run concurrently (`asyncio.gather`, errors captured per source); cached results are reused.

- [ ] **Steps:** tests with fake sources: order of circles; one failing source becomes `unavailable` and the rest still summarize; second run reads from the cache (fake source called once); `USA` skipped when no source supports it; a circle's reviews are deduplicated by `id`. Fail, implement, pass, checkpoint.

### Task 11: CLI and first real run without Amazon

**Files:** Create `app/cli.py`, `tests/test_cli.py`; modify `README.md`

**Interfaces:**
- Produces: Typer app: `review-finder run URL [--out report.md] [--no-cache]` (writes the report, prints its path), `review-finder identify URL` (only identification, no model), `review-finder sources` (lists registered sources). Entry point `python -m app.cli`.

- [ ] **Steps:** tests with `CliRunner` and a stub finder (`identify` output, `--out` writes a file, non-zero exit and a readable message on `ProductNotFound`). Then a **manual run** on the Eonfit URL with Ollama running; keep the generated report out of the repo and review it with Jimmy. Document setup (like the sibling README: `ollama create qwen3:14b-16k -f Modelfile`) in `README.md`. Checkpoint.

### Task 12: Chrome session and Amazon source

**Files:** Create `app/browser.py`, `app/sources/amazon.py`, `tests/test_browser.py`, `tests/test_amazon.py`, `tests/fixtures/amazon_*.html`; modify `app/product.py` (ASIN path), `app/sources/registry.py`

**Interfaces:**
- Produces: `class ChromeSession(settings)` with `async open() -> Browser` (launches `Google Chrome` with `--remote-debugging-port` and `--user-data-dir=<chrome_profile_dir>` if not already listening, then Playwright `connect_over_cdp`), `async close()`; `review-finder login` command opens that profile on amazon.ca for Jimmy to sign in by hand. `class AmazonSource(ReviewSource)`, `name = "amazon"`, one instance per market (`amazon.ca` for `QUEBEC` and `CANADA`, `amazon.com` for `USA`); all selectors live in one `SELECTORS` mapping at the top. Raises `LoginRequired` / `CaptchaDetected`.

- [ ] **Steps:** tests on saved HTML fixtures: parse rating, body, date, verified flag, photos; login page raises `LoginRequired`; CAPTCHA page raises `CaptchaDetected` (Review Focus 5); `ChromeSession` builds the right command line (no real Chrome launched in tests). Fail, implement, pass. Then a **manual run** with Jimmy logged in through `review-finder login`; one product, low request rate. Checkpoint.

### Task 13: Docs and handoff

**Files:** Modify `README.md`; create `docs/ESTADO.md`

- [ ] **Steps:** README: what it does, setup, usage, known limits (Amazon fragility, fake-review signals are signals); `docs/ESTADO.md`: status and next steps (Walmart, Canadian Tire, Best Buy, Claude model mode, photo description). Run `pytest -q`, `ruff check .`, `mypy app`; all green. Checkpoint.

---

## Self-review

- **Spec coverage:** circles (Task 10), Judge.me/Reddit/Amazon (6, 7, 12), local model with PydanticAI (8), Spanish report with citations (8, 9), dedicated Chrome (12), cache (3), standards: types, ruff, mypy, injected dependencies (1, all), failure isolation (10), repo/secret rules (Global Constraints). Walmart, Canadian Tire and Best Buy are deferred as stated in the design.
- **Types:** `Circle`, `Product`, `Review`, `SourceResult`, `CircleSummary`, `Claim`, `Report` are defined in Task 2 and used with the same names afterwards.
- **Open risk:** Task 6 depends on what Judge.me exposes; its spike step may change the source or stop the plan.
