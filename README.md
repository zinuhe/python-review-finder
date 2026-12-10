<div align="center">

<img src="app/web/icon.svg" alt="" width="96">

# Review Finder

**Paste a product link and get its reviews from Quebec, Canada and the US on one page, with pros,
cons, possible fakes and a verdict written by an LLM that runs on your own machine.**

[![CI](https://github.com/zinuhe/python-review-finder/actions/workflows/ci.yml/badge.svg)](https://github.com/zinuhe/python-review-finder/actions/workflows/ci.yml)
![Python 3.14+](https://img.shields.io/badge/python-3.14%2B-3776AB?logo=python&logoColor=white)
![Ollama](https://img.shields.io/badge/LLM-Ollama%20%C2%B7%20Qwen3%2014B-000000?logo=ollama&logoColor=white)
![PydanticAI](https://img.shields.io/badge/agents-PydanticAI-E92063?logo=pydantic&logoColor=white)
![Playwright](https://img.shields.io/badge/browser-Playwright%20%C2%B7%20CDP-2EAD33?logo=playwright&logoColor=white)
![mypy strict](https://img.shields.io/badge/types-mypy%20strict-2A6DB2)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

</div>

Review Finder reads the store's own reviews and Amazon's, then works in widening circles:
first reviews from Quebec, then the rest of Canada, then the US. A local model (Qwen3 14B through
[Ollama](https://ollama.com)) summarizes each circle and writes the verdict. There is no cloud LLM
and no per-token bill. The report is a Markdown file plus a single-file HTML page, written in
Spanish.

## Highlights

- **Widening circles.** Quebec, then Canada, then the US, each summarized on its own; the US
  circle runs only when a store sells the product there.
- **Many sources, one page.** Shopify review widgets (Judge.me, Okendo, Yotpo, Stamped),
  amazon.ca and amazon.com. When two sources carry the same review, it is kept once.
- **Every claim cites its reviews.** The model cites short aliases; the code checks every one and
  sends bad answers back. Each citation links to the review in the full list.
- **Nothing hidden.** Every review is in the report, full text, grouped by stars. Reviews the
  model finds suspicious go apart, each with its reason.
- **A polite reader.** It sends an honest user agent, respects HTTP 429, stops at a CAPTCHA and
  never types your password. Amazon is read in a browser you sign in to yourself, which works in
  the background.
- **Optional extras.** Reddit read through [Decodo](https://decodo.com), related YouTube videos
  (Decodo or the official API) and a small local web page. All off by default.
- **Well tested.** 459 tests that never touch the network, a browser or a real model,
  `mypy --strict`, CI on Linux and macOS.

## How it works

1. **Identify the product** from the page: JSON-LD, the Shopify `.json` or the Amazon page.
2. **Collect each circle** (Quebec, Canada, US): the sources of a circle run in parallel, results
   are cached for 7 days and duplicates are merged.
3. **Summarize each circle** with PydanticAI and Qwen3, then write the verdict and the
   contradictions between circles.
4. **Write the report** as Markdown and as a single-file HTML page.

Before any of this, `run` checks that Ollama is up and the model is present.

The order of circles and sources is plain code, not an agent: it is predictable, testable and
spends no tokens. The model only summarizes ([`app/summarizer.py`](app/summarizer.py)). What keeps
a 14B model honest:

- **Validated citations.** The model sees `r1`, `r2`… instead of long review ids. An output
  validator rejects any alias the circle does not have and raises `ModelRetry`; on the last
  attempt the claim is dropped instead of failing the circle.
- **One idea per claim.** Claims longer than 240 characters, or with ids inside their text, go
  back to the model once.
- **Hints, not proof.** The code counts same-day bursts, very short texts and imported reviews
  and gives them to the model as hints; the report calls them possible fakes, never fakes.
- **Thinking off, 16k context.** Qwen3's reasoning is disabled (`reasoning_effort: none`), long
  circles are split into batches of about 24,000 characters, and the [`Modelfile`](Modelfile)
  raises Ollama's default 4096-token window, which silently drops the instructions.
- **Nothing aborts the run.** A failing source or summary is listed as unavailable and the
  report is still written.

## Quick start

You need Python 3.14+ and [Ollama](https://ollama.com) (the model takes about 9 GB of disk and 10
to 12 GB of memory). For Amazon, and for stores that refuse plain HTTP clients, you also need
Brave or another Chromium browser.

```bash
git clone https://github.com/zinuhe/python-review-finder.git
cd python-review-finder
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/pip install -e .                  # installs the `review-finder` command

ollama pull qwen3:14b
ollama create qwen3:14b-16k -f Modelfile    # the same model with a 16k context window

.venv/bin/review-finder login               # once: sign in to amazon.ca by hand
.venv/bin/review-finder run "https://www.eonfitfitness.com/en-ca/products/eonfitomni-e2-2-0-power-rack-ca"
```

`run` writes `report-<product>.md` and `report-<product>.html` in the current folder.

### Where the reviews come from

| Source | Circles | How it is read |
|---|---|---|
| Judge.me, Okendo, Yotpo, Stamped | Quebec, Canada | Public widget endpoints, when the widget is on a Canadian Shopify store's page |
| amazon.ca | Quebec, Canada, US | Dedicated browser; each review goes to the circle of the country it was written in |
| amazon.com | US | Dedicated browser; needs its own sign-in |
| Reddit | all | Public JSON, which answers 403 without OAuth; or rendered pages through Decodo (`--reddit-provider decodo`) |

Given an Amazon link, the ASIN comes from the URL. Given any other store, Amazon is searched by
brand and model, and the match must have both; with no clear match it returns nothing rather than
guess.

## Using it

```bash
review-finder identify <url>                # the product data only, no model
review-finder sources                       # registered sources and their circles
review-finder run <url> --out ~/rack.md     # choose where the report goes
review-finder run <url> --no-cache          # fetch again instead of the 7-day cache
review-finder --verbose run <url>           # log progress
review-finder login --market com            # sign in to amazon.com
review-finder web                           # a local page to paste a link (http://127.0.0.1:8765)
```

`run` checks Ollama and the model before touching any source and exits with code 1 if either is
missing. If every circle with reviews failed to summarize, the report is still written and the
exit code is 2. A run takes roughly 6 to 15 minutes with the default sources, most of it the
summaries (an estimate, not yet timed); the cache makes the fetching of a second run much faster.

**The dedicated browser.** Brave by default, with its own profile in
`~/.review-finder/browser-profile`, driven over its debugging port (9222). It starts with no window
and opens its tabs in the background, so it does not take the focus from the app you are using.
You sign in there by hand, 2FA included: the tool never reads or stores passwords, codes or
cookies. It loads a page every 3 seconds and at most 50 reviews per Amazon market. If it cannot
start, store pages are read over plain HTTP and Amazon is listed as unavailable.

### Optional: Reddit through Decodo and related videos

Reddit blocks anonymous requests, so it can be read through Decodo, which renders the pages in its
own browsers and proxies. The report can also end with related YouTube videos, as links. Both are
off until you choose them:

```bash
cp .env.example .env                          # then add only the keys you use
review-finder run <url> --reddit-provider decodo
review-finder run <url> --video-provider decodo     # or: api
review-finder decodo-usage                    # this month's Decodo requests, counted locally
```

| Option | Key in `.env` | Cost of one run |
|---|---|---|
| Reddit through Decodo | `REVIEW_FINDER_DECODO_KEY` | about 6 to 8 requests per circle (free plan: 10,000 a month) |
| Videos through Decodo | `REVIEW_FINDER_DECODO_KEY` | 1 request |
| Videos through the YouTube Data API v3 | `REVIEW_FINDER_YOUTUBE_API_KEY` | 101 quota units (10,000 a day) |

Keys are `SecretStr` values: they are never printed, logged or put in a URL. Decodo requests stop
at `REVIEW_FINDER_DECODO_MONTHLY_CAP`. Videos are kept when their title or channel names the brand
or the model, and they are links for you, not evidence for the summaries.

## Configuration

Environment variables with the `REVIEW_FINDER_` prefix (see [`app/config.py`](app/config.py)):

| Variable | Default | Meaning |
|---|---|---|
| `MODEL_NAME` | `qwen3:14b-16k` | Ollama model that writes the summaries |
| `OLLAMA_BASE_URL` | `http://localhost:11434/v1` | Ollama's OpenAI-compatible endpoint |
| `DATA_DIR` | `~/.review-finder` | cache and browser profile |
| `BROWSER_EXECUTABLE` | Brave in `~/Applications` or `/Applications` | any Chromium browser, such as Google Chrome |
| `BROWSER_DEBUG_PORT` | `9222` | the dedicated browser's debugging port |
| `REDDIT_PROVIDER` | `native` | `native` or `decodo` |
| `VIDEO_PROVIDER` | `off` | `off`, `decodo` or `api` |
| `DECODO_MONTHLY_CAP` | `10000` | Decodo requests per month before its sources stop |
| `YOUTUBE_MAX_VIDEOS` | `8` | related videos kept (1 to 20) |

They can also go in a `.env` file in the folder you run from; git ignores it, and
[`.env.example`](.env.example) is the template.

## Development

```bash
.venv/bin/pytest -q && .venv/bin/ruff check . && .venv/bin/mypy app   # what CI runs
```

No test touches the network, a browser or a real model: the model is PydanticAI's
`FunctionModel`, HTTP runs on `httpx.MockTransport` and every source parses saved fixtures.

## Troubleshooting

<details>
<summary><b>Common problems and their fixes</b></summary>

- **Connection refused / "Could not reach Ollama":** start it with `ollama serve` (or the menu bar
  app) and run again.
- **"Model ... not found" / model not found:** run the two `ollama` commands of the quick start,
  then check with `ollama list`.
- **Exit code 2, "no se pudo generar el resumen" in the report:** the model's answer was rejected
  or the call failed; run again with `--verbose` to see why.
- **Amazon asks to sign in:** `review-finder login --market ca` (or `com`).
- **"the browser did not open its debugging port":** another window of that browser is using the
  profile without the debugging port; quit it and run again.
- **"could not connect to the browser at http://127.0.0.1:9222":** another program uses the
  port; set `REVIEW_FINDER_BROWSER_DEBUG_PORT` to a free one.
- **`review-finder: command not found`:** run `.venv/bin/pip install -e .`.

</details>

## Known limits

- The Quebec circle is a guess: stores give the country, not the province, so a review counts as
  Quebec when it is written in French or its location says Quebec.
- A 14B model can repeat the same citations across claims or misread a review; the full list is
  there to check it.
- Amazon's HTML changes often: its selectors live in `SELECTORS` at the top of
  [`app/sources/amazon.py`](app/sources/amazon.py), and when reviews are present but none parse,
  the source reports an error instead of an empty result.
- Judge.me's endpoint is not documented and may change without notice.
- Reddit through Decodo reads only the comments a thread loads first, and related videos can
  include other models of the same brand.
- Automating your own Amazon account may go against Amazon's terms, and reading Reddit or YouTube
  through Decodo goes against theirs (the official YouTube API is the permitted route). This is a
  personal research tool and that call is yours.

## License

[MIT](LICENSE)
