# python-review-finder

A local tool that collects reviews of a product in widening circles (Quebec, then Canada, then the USA) and writes a Spanish report to help decide a purchase. Everything runs on your machine with Ollama.

> Status (2026-12-09): the whole pipeline (identify, fetch, filter, summarize, report) is implemented and tested with fixtures: no test touches the network, the browser or Ollama. Verified by hand on real pages: Judge.me, Okendo, Yotpo and Stamped stores, amazon.ca (signed in, 35 reviews of the Eonfit E2), Reddit and YouTube through Decodo, and the HTML page. Not yet verified: a full `run` with Reddit through Decodo and videos together, the official YouTube API with a real key, and amazon.com (it has its own login). The summaries of the 14B local model still need tuning (see `docs/ESTADO.md`).

## How it works

Give it a product URL. It identifies the product (JSON-LD, brand, SKUs), then walks the circles:

1. **Quebec**: store reviews (Judge.me, amazon.ca) marked as French (language field, when present) or that look French (stopword guess otherwise), or whose location matches Quebec/QC, plus r/Quebec, r/montreal and r/QuebecLibre.
2. **Canada**: `.ca` store reviews and amazon.ca without the filter, plus Canadian subreddits.
3. **USA**: Amazon reviews written in the United States (amazon.ca shows them too; amazon.com when you are signed in there) plus a search of all of Reddit. The same Amazon review from both stores counts once. The circle runs only when the product is sold there: store sources (Amazon) are asked first, and if none returns a review the circle is skipped entirely (no Reddit search, no summary; store errors are still listed as unavailable).

Sources (`app/sources/`):

- `judgeme.py`: Judge.me reviews of Shopify stores (no browser needed).
- `okendo.py`, `yotpo.py`, `stamped.py`: the other review widgets Shopify stores use, read from their public widget endpoints (no browser needed). `widgets.py` finds which widgets a product page carries, and their public ids, when the product is identified; each of these sources, Judge.me included, runs only when its widget is on the page. Reviews of other products the store groups with this one are left out. They feed Quebec and Canada for Canadian stores: a `.ca` domain, a `-ca` locale (`/fr-ca/`) or a page that says `Shopify.country = "CA"`.
- `reddit.py`: Reddit threads that mention the product, from Reddit's public JSON (blocked today, see Known limits).
- `reddit_decodo.py`: the same Reddit circles, read as rendered pages through Decodo (optional, chosen with `--reddit-provider decodo`; see "Decodo (optional)" below). Only one of the two Reddit readers is registered in a run.
- `amazon.py`: amazon.ca (Quebec, Canada, and the USA reviews it shows) and amazon.com (USA) reviews, read in the dedicated browser where you signed in by hand. Checked on live amazon.ca pages; amazon.com needs its own sign-in and has not been tried (see Known limits).
- `app/videos.py` (not a review source): related YouTube videos at the end of the report, from Decodo or the official YouTube API (see "Related videos (optional)").

Give it an Amazon product URL (`/dp/<ASIN>`) and the ASIN is taken from the URL. Give it any other store and the Amazon sources search Amazon by brand and model; they use the first result whose title has the brand and a model token (like "E2" or "2.0"), and return nothing rather than guess when none matches.

Rules that keep the report trustworthy:

- **The model only summarizes.** The order of circles and sources is plain code, not an agent. The model (PydanticAI + Ollama, `qwen3:14b-16k`) summarizes each circle and writes a verdict, with typed output.
- **Every review is in the report.** "Todas las reseñas" lists them all, full text, grouped by stars (positive 4–5, mixed 3 or unrated, negative 1–2) plus "Posibles falsas": reviews the model flags, each with its reason. Each review says how the source got it (Judge.me tells whether it was imported from another platform). Code-computed hints (same-day bursts, very short texts, imports) go to the model as hints, not proof.
- **One idea per claim.** Long claims and review ids written inside texts are sent back to the model once; on the last attempt ids are removed rather than failing.
- **Every claim cites reviews, validated in code.** The model sees short aliases (`r1`, `r2`, ...) instead of long review ids; a claim must cite aliases that exist in the circle it summarizes, otherwise the model is asked again, and on the last attempt the claims with unknown aliases are dropped. Each cited review is a number in the full list at the end of the report. Quotes keep their original language with the Spanish translation next to them.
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

Ollama must be running (`ollama serve`, or the menu bar app). The 16k alias exists because Ollama's default 4096-token window silently drops the oldest tokens, instructions included. Settings can be overridden with `REVIEW_FINDER_*` variables (see `app/config.py`).

### Amazon: sign in once, by hand

Some pages need a real browser: Amazon review pages need a signed-in account, and some stores (Eonfit, for one) answer 429 to plain HTTP clients. The tool drives a real Chromium browser, **Brave** by default (`~/Applications` or `/Applications`; `REVIEW_FINDER_BROWSER_EXECUTABLE` picks another, such as Google Chrome), with a **separate profile** in `~/.review-finder/browser-profile` (outside the repo) through its remote-debugging port (9222; `REVIEW_FINDER_BROWSER_DEBUG_PORT` changes it). Store pages and their Shopify `.json` are read through it; Judge.me's own widget API stays plain HTTP. Playwright only connects to that browser, so `playwright install` is not needed. The browser works in the background: it starts with no window and opens its tabs without bringing itself to the front, so it does not take the focus from the app you are using (only `review-finder login` brings its tab to the front).

```
.venv/bin/review-finder login                # opens amazon.ca in the dedicated browser
.venv/bin/review-finder login --market com   # amazon.com
```

Sign in there yourself, including 2FA. The tool never types, reads or stores your password, codes or cookies: they stay in that browser profile. You can leave the window open; if you close it, the next `run` starts it again with the same profile. `run` disconnects at the end but leaves the browser open.

- **Signed out**: the Amazon sources are reported as unavailable with "run `review-finder login --market ca`".
- **CAPTCHA / robot check**: Amazon stops for the rest of the run and is reported as unavailable (on the product page itself, the product is identified from its URL and the other sources go on). The tool never tries to solve, wait out or get around it (no proxies, no user-agent tricks). Wait and run again later. The one exception is the optional Decodo source (see "Decodo (optional)" below), which uses Decodo's proxies and must be enabled by hand; the default sources never use it.
- **The browser cannot start** (not installed, port busy): the Amazon sources are unavailable, store pages are fetched over plain HTTP instead, and the run continues.
- **Low rate**: 3 seconds before every Amazon page load and at most 5 review pages per product and market.

### Decodo (optional)

Decodo is an optional way to read Reddit, which blocks anonymous requests. It renders Reddit's search and thread pages in its own browsers and proxies, and the tool reads the comments from that HTML (only the comments loaded in the first page of a thread). Reddit's terms forbid automated access and Decodo does not change that: use it knowingly. It is never the default; pick it with `--reddit-provider decodo`, `REVIEW_FINDER_REDDIT_PROVIDER=decodo`, or the web page's selector. The key lives in a `.env` file in the project folder. Git ignores `.env`; the template `.env.example` is committed, so you can set up another machine fast:

```bash
cp .env.example .env
```

Then open `.env` and paste your key after `REVIEW_FINDER_DECODO_KEY=`. Never commit `.env` and never paste the key in a chat. Check that the key loads without printing it:

```bash
.venv/bin/python -c "from app.config import get_settings; print('key set' if get_settings().decodo_key else 'key missing')"
```

If you prefer a `.env` file, keep it out of git (`.env` must be in `.gitignore`) and never commit it. The key is sent only to `https://data.decodo.com` and never printed or logged.

**Cost and the monthly cap.** The free plan allows 10 000 requests a month. A run reads one search page per subreddit (one for the USA circle) plus up to 5 thread pages per circle, so about 6 to 8 requests per circle. Each request is counted in `~/.review-finder/decodo-usage.json`, and the source stops (reported as unavailable) when the count reaches `REVIEW_FINDER_DECODO_MONTHLY_CAP` (10 000 by default). Pages Decodo fails to scrape (code 613) are not billed, so they are not counted against the cap. Show the local count with:

```bash
.venv/bin/review-finder decodo-usage
```

This count is local and starts empty: it misses requests made by hand outside the tool, and the Decodo API has no endpoint for the requests left. The Decodo dashboard is the real figure.

**Where it can fail.** Reddit changes its page markup without notice. If threads are found but no comment parses, the source reports an error instead of an empty result. The page requests take 15 to 25 seconds each, so a Decodo run is slower than the native one.

### Related videos (optional)

The report can end with a list of YouTube videos about the product (title, channel, date, views, length, link). They are links for you, not evidence: the summaries do not use them. Choose where they come from with `--video-provider` (or `REVIEW_FINDER_VIDEO_PROVIDER`, or the web page's selector); the default is `off`.

| Provider | Needs | Cost |
|---|---|---|
| `decodo` | `REVIEW_FINDER_DECODO_KEY` | 1 Decodo request per run (counted by `decodo-usage`) |
| `api` | `REVIEW_FINDER_YOUTUBE_API_KEY` | 101 YouTube quota units per run, out of the 10 000 a project gets each day |

```bash
.venv/bin/review-finder run $URL --video-provider decodo
.venv/bin/review-finder run $URL --video-provider api
```

**Getting a YouTube API key.** In the Google Cloud Console create a project, enable "YouTube Data API v3", then Credentials, Create credentials, API key. Restrict the key to that API. Put it in `.env` as `REVIEW_FINDER_YOUTUBE_API_KEY=` (see `.env.example`). It is sent in the `x-goog-api-key` header, never in the URL, and never printed. The quota numbers are YouTube's defaults; check your project's quota page.

Both providers search with the brand and model plus "review", then keep only videos whose title or channel mention the brand (at the start of a word, so "EonfitOmni" counts) or a model token, with the videos that name the model first. A brand's other products can still appear after those. Up to `REVIEW_FINDER_YOUTUBE_MAX_VIDEOS` (8) are kept, and the result is cached for 7 days like the reviews (`--no-cache` asks again). If the provider fails, the report is still written and says so under "Fuentes no disponibles". Using YouTube through Decodo goes against YouTube's terms for automated access, like the other Decodo uses; the official API is the permitted way.

## Running it on another machine

A checklist for a fresh computer (a home machine, for example). Python 3.14 or newer is required.

1. **Get the code and install it:**
   ```bash
   git clone git@github.com:zinuhe/python-review-finder.git
   cd python-review-finder
   python3 -m venv .venv
   .venv/bin/pip install -r requirements-dev.txt
   .venv/bin/pip install -e .
   ```
2. **Ollama and the model** (see Setup above): `ollama pull qwen3:14b`, then `ollama create qwen3:14b-16k -f Modelfile`, and make sure Ollama is running.
3. **A Chromium browser:** Brave by default (set `REVIEW_FINDER_BROWSER_EXECUTABLE` for another). Turn off any VPN: stores and Amazon block or redirect it.
4. **Keys, only for what you use:** `cp .env.example .env` and fill in `REVIEW_FINDER_DECODO_KEY` (Reddit or videos through Decodo) and `REVIEW_FINDER_YOUTUBE_API_KEY` (official YouTube API). Without keys the default sources still work. `.env` stays out of git.
5. **Amazon sign-in, once:** `review-finder login` and sign in by hand in the window it opens. The profile lives on that machine only; it does not travel with the repo.
6. **Check:** `.venv/bin/pytest -q`, then `review-finder sources`.
7. **Run:**
   ```bash
   .venv/bin/review-finder --verbose run "https://www.eonfitfitness.com/en-ca/products/eonfitomni-e2-2-0-power-rack-ca" --reddit-provider decodo --video-provider api --no-cache
   ```
   Drop `--reddit-provider decodo` to skip Reddit, and `--video-provider api` (or use `decodo`) to skip or change the videos. Open the `report-<key>.html` it writes.

The Decodo count (`~/.review-finder/decodo-usage.json`), the cache and the browser profile are per machine, so a second computer starts with an empty Decodo count: the Decodo dashboard is the real figure.

### How long a run takes (an estimate, not a measurement)

No full run has been timed. Adding up the parts for the Eonfit E2 (about 55 store reviews and 35 from Amazon):

| Part | Estimate |
|---|---|
| Identify the product and read the store | 20 to 50 s |
| Amazon (product, search, reviews, up to 4 "Show 10 more" clicks) | 1 to 2 min |
| Reddit, native | seconds (it answers 403) |
| Reddit through Decodo (about 21 pages at 15 to 25 s, one after the other) | 5 to 9 min |
| Videos: Decodo 1 page (about 20 s) or the official API (1 to 2 s) | under 1 min |
| Summaries and verdict (local qwen3:14b, 3 circles) | 4 to 13 min, the least certain part |

Roughly 6 to 15 minutes with native Reddit and no videos, and 11 to 25 minutes with Reddit through Decodo and videos. The cache makes a second run much faster for the fetching (reviews and videos are kept 7 days); the summaries are always redone. Run with `--verbose` and `time` to get your own numbers.

### The local web page

`review-finder web` serves a small page on `http://127.0.0.1:8765` (only your machine; `--port` changes it). Paste a product link, pick the Reddit reader (native or decodo) and the videos (off, decodo, api), tick "Ignorar la caché" if you want, and press the button: it starts `review-finder run`, shows its log and links the HTML report when it ends. Start it from the project folder so the runs find `.env`; the reports are saved under `~/.review-finder/web/<id>/`. It never shows or reads your keys.

## Using it

```
URL=https://www.eonfitfitness.com/en-ca/products/eonfitomni-e2-2-0-power-rack-ca

.venv/bin/review-finder identify $URL                  # no model, just the product data
.venv/bin/review-finder sources                        # registered sources and their circles
.venv/bin/review-finder login                          # sign in to Amazon by hand (once)
.venv/bin/review-finder run $URL                       # writes ./report-<product key>.md
.venv/bin/review-finder run $URL --out /tmp/rack.md --no-cache
.venv/bin/review-finder --verbose run $URL             # log progress
.venv/bin/review-finder --help
.venv/bin/review-finder run $URL --reddit-provider decodo   # Reddit through Decodo (see above)
.venv/bin/review-finder run $URL --video-provider api      # related videos (decodo or api)
.venv/bin/review-finder decodo-usage                        # this month's Decodo count
.venv/bin/review-finder web                                 # small local page (http://127.0.0.1:8765)
```

(With the venv activated, plain `review-finder run $URL` works too; `python -m app.cli` is equivalent.)

`run` needs Ollama running: before touching any source it asks Ollama for its model list and exits with code 1 if Ollama is down or the model is missing. It prints the path of the report, the sources that were unavailable and, separately, the model steps (summaries, verdict) that failed. If the product cannot be identified it exits with code 1. If every circle that had reviews failed to summarize, the report is still written but the exit code is 2.

## Troubleshooting

- **Connection refused / "Could not reach Ollama"**: Ollama is not running. Start it with `ollama serve` (or the menu bar app) and retry.
- **"Model ... not found" / model not found**: the 16k alias was not created. Run `ollama pull qwen3:14b` and `ollama create qwen3:14b-16k -f Modelfile`, then check with `ollama list`.
- **Exit code 2, "no se pudo generar el resumen" in the report**: the model answered but its output was rejected or the call failed mid-run; rerun with `--verbose` to see the traceback.
- **Amazon "asks to sign in"**: run `review-finder login --market ca` (or `com`) and sign in in the browser window.
- **"the browser did not open its debugging port"**: another window of that browser is already using `~/.review-finder/browser-profile` without the debugging port. Quit it and run again. A failed start is not retried within the same run.
- **"could not connect to the browser at http://127.0.0.1:9222"**: another program may use port 9222; set `REVIEW_FINDER_BROWSER_DEBUG_PORT` to a free port.
- **`review-finder: command not found`**: run `.venv/bin/pip install -e .` (or use `.venv/bin/python -m app.cli`).

Checks: `.venv/bin/pytest -q`, `.venv/bin/ruff check .`, `.venv/bin/mypy app`.

## Known limits

- Reddit answers 403 to anonymous requests (it needs OAuth), so with the default `native` reader it shows up as unavailable in the report. `--reddit-provider decodo` reads it through Decodo instead (see "Decodo (optional)").
- A site that answers HTTP 429 is reported as rate-limiting (with the Retry-After wait when it sends one); the tool never retries automatically or changes headers to get around it.
- The Judge.me endpoint is not documented and may change without notice; it only works on Shopify stores that use Judge.me.
- The Quebec filter is a heuristic: Judge.me gives the country but not the province, so a review counts as Quebec when its language field says French, when the text looks French (stopword guess if the field is empty), or when its location matches Quebec/QC.
- The USA circle runs only when a store source (amazon.ca or amazon.com) returns reviews there. Reddit alone never triggers it.
- Amazon shows reviews written in other countries; amazon.ca keeps only "Reviewed in Canada" reviews and amazon.com only United States ones (reviews whose country cannot be read are kept).
- Fake-review signals are signals, not verdicts: the report flags patterns, it does not say a review is fake.
- The first model call is slow while Ollama loads qwen3:14b into memory; Ollama unloads it after its default keep-alive (5 minutes idle).
- Amazon was checked on live amazon.ca pages (2026-12-07: the review list, the "Show 10 more reviews" button and the product page work), but its HTML changes often and its selectors (all in `SELECTORS` at the top of `app/sources/amazon.py`) are the first thing to break; when reviews are present but none parse, it reports an error instead of an empty result. amazon.com needs its own sign-in (`review-finder login --market com`) and has not been tried: the USA circle is fed by the "Reviewed in the United States" reviews amazon.ca shows.
- Reddit through Decodo reads only the comments a thread page loads first (15 of 27 in one thread), and the Decodo count is local (see "Decodo (optional)").
- Related videos are links only. The relevance rule (brand or model token in the title or channel) can let other models of the same brand through, and the official-API path has only been tested with simulated responses.
- Nothing here is timed end to end: see "How long a run takes".
- Amazon needs the dedicated browser profile signed in by hand, stops on a CAPTCHA, and automating your account may go against Amazon's terms: that call is yours.
- The Amazon search match (brand + model token) can miss a product listed under a different brand spelling, and an ASIN from an amazon.ca URL is reused on amazon.com, where it may not exist.

See `docs/design.md` for the design and `docs/ESTADO.md` for status and next steps.
