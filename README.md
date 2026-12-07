# python-review-finder

A local tool that collects reviews of a product in widening circles (Quebec, then Canada, then the USA) and writes a Spanish report to help decide a purchase. Everything runs on your machine with Ollama.

> Status: the whole pipeline (identify, fetch, filter, summarize, report) is implemented and tested with fixtures: no test touches the network or Ollama. A real end-to-end run has not happened yet because the network was blocked while this was written; expect rough edges on the first one.

## How it works

Give it a product URL. It identifies the product (JSON-LD, brand, SKUs), then walks the circles:

1. **Quebec**: store reviews that Judge.me marks as French (language field, when present) or that look French (stopword guess when the field is empty), or whose location matches Quebec/QC, plus r/Quebec, r/montreal and r/QuebecLibre.
2. **Canada**: `.ca` store reviews without the filter, plus Canadian subreddits.
3. **USA**: only if a store source sells the product there (see known limits).

Sources (`app/sources/`):

- `judgeme.py`: Judge.me reviews of Shopify stores (no browser needed).
- `reddit.py`: Reddit threads that mention the product.

Rules that keep the report trustworthy:

- **The model only summarizes.** The order of circles and sources is plain code, not an agent. The model (PydanticAI + Ollama, `qwen3:14b-16k`) summarizes each circle and writes a verdict, with typed output.
- **Every claim cites reviews, validated in code.** The model sees short aliases (`r1`, `r2`, ...) instead of long review ids; a claim must cite aliases that exist in the circle it summarizes, otherwise the model is asked again, and on the last attempt the claims with unknown aliases are dropped. Each cited review gets a number that points to the "Reseñas citadas" appendix at the end of the report. Quotes keep their original language with the Spanish translation next to them.
- **A failing source never aborts the run.** It is listed as "unavailable" in the report; the same goes for a failed summary.
- **Cache.** Fetched reviews are cached in `~/.review-finder/cache` for 7 days; empty results and errors are never cached; `--no-cache` skips it.

## Setup

```
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/pip install -e .                      # installs the `review-finder` command
ollama pull qwen3:14b
ollama create qwen3:14b-16k -f Modelfile       # qwen3:14b with a 16k context window
```

Ollama must be running (`ollama serve`, or the menu bar app). The 16k alias exists because Ollama's default 4096-token window silently drops the oldest tokens, instructions included. Playwright is not needed yet (Amazon arrives in a later step). Settings can be overridden with `REVIEW_FINDER_*` variables (see `app/config.py`).

## Using it

```
URL=https://www.eonfitfitness.com/en-ca/products/eonfitomni-e2-2-0-power-rack-ca

.venv/bin/review-finder identify $URL                  # no model, just the product data
.venv/bin/review-finder sources                        # registered sources and their circles
.venv/bin/review-finder run $URL                       # writes ./report-<product key>.md
.venv/bin/review-finder run $URL --out /tmp/rack.md --no-cache
.venv/bin/review-finder --verbose run $URL             # log progress
.venv/bin/review-finder --help
```

(With the venv activated, plain `review-finder run $URL` works too; `python -m app.cli` is equivalent.)

`run` needs Ollama running: before touching any source it asks Ollama for its model list and exits with code 1 if Ollama is down or the model is missing. It prints the path of the report, the sources that were unavailable and, separately, the model steps (summaries, verdict) that failed. If the product cannot be identified it exits with code 1. If every circle that had reviews failed to summarize, the report is still written but the exit code is 2.

## Troubleshooting

- **Connection refused / "Could not reach Ollama"**: Ollama is not running. Start it with `ollama serve` (or the menu bar app) and retry.
- **"Model ... not found" / model not found**: the 16k alias was not created. Run `ollama pull qwen3:14b` and `ollama create qwen3:14b-16k -f Modelfile`, then check with `ollama list`.
- **Exit code 2, "no se pudo generar el resumen" in the report**: the model answered but its output was rejected or the call failed mid-run; rerun with `--verbose` to see the traceback.
- **`review-finder: command not found`**: run `.venv/bin/pip install -e .` (or use `.venv/bin/python -m app.cli`).

Checks: `.venv/bin/pytest -q`, `.venv/bin/ruff check .`, `.venv/bin/mypy app`.

## Known limits

- Reddit answers 403 to anonymous requests (it needs OAuth), so it shows up as unavailable in the report for now.
- The Judge.me endpoint is not documented and may change without notice; it only works on Shopify stores that use Judge.me.
- The Quebec filter is a heuristic: Judge.me gives the country but not the province, so a review counts as Quebec when its language field says French, when the text looks French (stopword guess if the field is empty), or when its location matches Quebec/QC.
- The USA circle runs only when a store source sells the product there. Reddit alone does not trigger it, so it is skipped until Amazon.com is registered.
- Fake-review signals are signals, not verdicts: the report flags patterns, it does not say a review is fake.
- The first model call is slow while Ollama loads qwen3:14b into memory; Ollama unloads it after its default keep-alive (5 minutes idle).
- Amazon is not implemented yet; only Shopify stores with Judge.me and Reddit are registered. When added, it will depend on a dedicated Chrome profile logged in manually, will stop on a CAPTCHA, and its HTML changes often, so it will be fragile.

See `docs/design.md` for the design and `docs/ESTADO.md` for status and next steps.
