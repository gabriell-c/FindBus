# FindBus — CI

GitHub Actions pipelines for FindBus. Files:

| File | Triggers | Purpose |
|---|---|---|
| `.github/workflows/ci.yml` | push / PR to `main` | Fast gates: lint + no-network test suite (linux + windows), webapp build |
| `.github/workflows/integration-daily.yml` | daily cron (`0 12 * * *` UTC) + manual dispatch | Real-network tests (`-m integration`) + offline/deterministic browser e2e |
| `.github/dependabot.yml` | weekly | Dependency updates (pip + npm + github-actions) |

## Design principles

- **One Python version (3.13).** The repo requires `>=3.11`; a matrix buys
  nothing and burns minutes.
- **Locked dependencies.** `uv sync --locked` installs exactly what
  `uv.lock` pins; the job fails if the lock file is out of sync with
  `pyproject.toml`. The `backend` extra (fastapi, uvicorn, requests,
  beautifulsoup4 — the API server and its test imports) is declared in
  `pyproject.toml` and resolved through the same `uv.lock`.
- **Windows parity.** The fast gates run on both `ubuntu-latest`
  (`fast`) and `windows-latest` (`fast-windows`): development happens on
  Windows, so platform-specific failures must surface in CI.
- **No `continue-on-error`.** A failed gate fails the run.
- **Cheap by default.** No unnecessary matrix; uv's cache (keyed on
  `uv.lock`) makes installs fast; the nightly integration job is the only
  one allowed to be slow (`timeout-minutes: 60`, network included).
- **Least privilege.** All fast/integration jobs run with
  `permissions: read-all` — the repo only reads itself and runs checks.

## Jobs: `fast`, `fast-windows`, `webapp` (ci.yml)

Run on every push/PR to `main` (in-flight `fast`/`fast-windows` runs on the
same ref are cancelled by newer pushes).

### `fast` (ubuntu-latest) / `fast-windows` (windows-latest)

1. `astral-sh/setup-uv@v5` (uv `0.12.x`, Python `3.13`, `cache: true` keyed
   on `uv.lock`), then `uv sync --locked --extra dev --extra backend` —
   locked env + dev extras
   (pytest, ruff, black) + backend extra (fastapi & friends). Needed even at
   collection time: `tests/test_api_search.py` imports `fastapi` (the test
   itself is marker-excluded from the fast suite, but pytest still imports
   the module).
2. **Lint gate:** `ruff check src/ tests/` — uses the repository's
   `[tool.ruff]` configuration (`select = E,F,I,UP,B` + curated ignore
   list). The full configured rule set is clean locally; the old narrowed
   `--select "E9,F821,F63"` subset was removed with it.
3. **Fast test suite:**
   `pytest tests/ -q --ignore=tests/test_e2e.py --ignore=tests/test_e2e_browser.py`
   — everything except real-network tests (excluded by the
   `-m 'not integration'` addopt in `pyproject.toml`) and the two manual
   e2e scripts (script-style, not pytest-marked; they need running
   servers). **150 tests** (plus 4 `integration`-marked ones, run by the
   nightly job instead), seconds on a runner.

### `webapp` (ubuntu-latest)

Node 24 LTS runner (alinhado com `@types/node` ^24 do `webapp/package.json`;
Next.js `engines` floor: `>=20.9.0`):

1. `npm ci` in `webapp/` — installs against the committed
   `webapp/package-lock.json` (npm cache keyed on that file).
2. `npm run build` — production Next.js build (`next build`).
3. `npm run lint` — `eslint .` (ESLint 9 flat config in
   `webapp/eslint.config.mjs`). The `lint` script is present in
   `webapp/package.json`, so this step runs for real; a `typecheck`
   script (`tsc --noEmit`) also exists but is not part of the CI gate.

## Job: `integration` (integration-daily.yml)

Runs nightly at 12:00 UTC and on manual dispatch (`workflow_dispatch`).
The daily cron is isolated from the PR flow so a push never cancels an
in-flight nightly run (different concurrency groups).

1. `uv sync --locked --extra dev --extra backend` — same environment as the
   fast jobs.
2. Browser binaries for the stealth orchestrator's fallbacks (job pinned to
   `ubuntu-24.04`: on ubuntu-latest/26.04 the plain `libasound2` no longer
   resolves — the apt list uses `libasound2t64`):
   - `python -m patchright install-deps chromium` (system libraries)
   - `python -m patchright install chromium` (chromium binary)
   - `python -m camoufox fetch` (Camoufox, a stealth Firefox build)
   - apt packages for Firefox-family runtime libs on the headless runner
3. `pytest tests/ -m integration -q` — only the tests explicitly marked
   `integration` (currently: the real API search in `test_api_search.py`
   and three real FlixBus cases). `timeout-minutes: 60` because this hits
   the real network through the scrapers; a single red daily run does not
   block merges. The job sets `FINDBUS_PACING_DISABLED=1` so the human
   pacer (quiet-hours/coffee/cap waits) does not block the suite for hours
   when the run lands in the quiet window (01–06); production default is
   unchanged (flag off).

### `e2e` job — offline/deterministic browser flow

`tests/test_e2e_browser.py` is a script-style browser test that drives the
Next.js frontend (`webapp/`) against `http://localhost:3000` while the
backend API is up on `:8000`. It runs on the **same daily cron + manual
dispatch** as `integration`, but it is **offline and deterministic**: no
scraper touches the real OTAs and the proxy pool is never burned.

The e2e job also sets `FINDBUS_PACING_DISABLED=1` (defensive: the cached
path skips the pacer, but any cache miss would run a real scrape).

How it stays offline — the search results come from a **seeded scraper
cache** (`data/scraper_cache.db`), not from the network:

1. `uv run python tests/e2e_seed_cache.py` inserts deterministic
   `TripSegment`s for the routes/dates the browser test exercises
   (`São Paulo → Curitiba` and `São Paulo → Rio de Janeiro`, plus their
   return legs `Curitiba → São Paulo` and `Rio de Janeiro → São Paulo` —
   the round-trip flow, P06, `return_date`, stays offline), for *today*
   and *tomorrow* — the front defaults its departure date to "today" via
   `new Date()`, and the extra day covers a runner that rolls over UTC
   midnight). Timestamps are written "now", so they are fresh within the
   cache TTL (`settings.scraping.cache_ttl_hours`, 6h). The seed covers
   direct legs for every enabled provider **and** the legs of the top hub
   (the API only checks the closest hub once it has ≥15 direct trips, and
   the seed provides 21), so even the combined-route path is a cache hit.
2. Both servers start: `uvicorn backend.main:app` on `:8000` and
   `next start` on `:3000`, each with its PID registered in
   `.e2e_backend.pid` / `.e2e_webapp.pid` and a short curl health retry.
3. `uv run pytest tests/test_e2e.py tests/test_e2e_browser.py -v` runs the
   hermetic TestClient pipeline test plus the full browser flow.
4. An `always()` teardown kills **only** the two registered PIDs.

Job steps: check out → `astral-sh/setup-uv@v5` (Python 3.13, same pattern
as the fast job) → `uv sync --locked --extra dev --extra backend` →
Playwright
Chromium (`install-deps` + `install`) → seed → backend → webapp
(`npm ci` + `npm run build` + `next start`) → e2e suite → teardown.

## Local equivalents

```bash
# 1. Environment (mirrors the CI setup)
uv sync --locked --extra dev --extra backend

# 2. Lint gate (repo [tool.ruff] config)
uv run ruff check src/ tests/

# 3. Fast suite
uv run pytest tests/ -q --ignore=tests/test_e2e.py --ignore=tests/test_e2e_browser.py

# 4. Webapp build
cd webapp && npm ci && npm run build && npm run lint

# 5. Integration suite (needs network; browsers optional but recommended)
uv run python -m patchright install chromium   # if available locally
uv run python -m camoufox fetch
uv run pytest tests/ -m integration -q

# 6. Offline/deterministic e2e (mirrors the `e2e` CI job, no real network):
#    seed the cache, start both servers, then run the suite.
uv run python tests/e2e_seed_cache.py                      # a) deterministic seed
uv run uvicorn backend.main:app --host 127.0.0.1 --port 8000 &  # b) API on :8000
cd webapp && npm ci && npm run build && npm run start -p 3000 & # c) front on :3000
uv run python -m playwright install chromium   # one-time (browser half)
uv run pytest tests/test_e2e.py tests/test_e2e_browser.py -v  # d) suite (repo root)
# The CI job registers the two server PIDs in `.e2e_backend.pid` /
# `.e2e_webapp.pid` and an `always()` teardown kills only those PIDs.
```

## Dependabot

Weekly checks:

- **pip** — `pyproject.toml` (core deps + the `backend` extra: fastapi,
  uvicorn, requests, beautifulsoup4). The locked core env (`uv.lock`) is
  not covered by the pip ecosystem; add a `uv` ecosystem entry to
  `dependabot.yml` if Dependabot's uv support is enabled later.
- **npm** — `webapp/package-lock.json` (Next.js frontend).
- **github-actions** — keeps `actions/checkout`, `astral-sh/setup-uv`,
  `actions/setup-node` current; also the expected source for SHA-pinned
  action versions once we move off the `@vN` tags.
