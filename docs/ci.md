# FindBus — CI

GitHub Actions pipelines for FindBus. Files:

| File | Triggers | Purpose |
|---|---|---|
| `.github/workflows/ci.yml` | push / PR to `main` | Fast gates: lint + no-network test suite (linux + windows), webapp build |
| `.github/workflows/integration-daily.yml` | daily cron (`0 12 * * *` UTC) + manual dispatch | Real-network tests (`-m integration`) |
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
  one allowed to be slow (`timeout-minutes: 30`, network included).
- **Least privilege.** All fast/integration jobs run with
  `permissions: read-all` — the repo only reads itself and runs checks.

## Jobs: `fast`, `fast-windows`, `webapp` (ci.yml)

Run on every push/PR to `main` (in-flight `fast`/`fast-windows` runs on the
same ref are cancelled by newer pushes).

### `fast` (ubuntu-latest) / `fast-windows` (windows-latest)

1. `uv sync --locked --extra dev --extra backend` — locked env + dev extras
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
   servers). ~120 tests, seconds on a runner.

### `webapp` (ubuntu-latest)

Node 26 toolchain (matches `@types/node` 26.x in `webapp/package.json`):

1. `npm ci` in `webapp/` — installs against the committed
   `webapp/package-lock.json` (npm cache keyed on that file).
2. `npm run build` — production Next.js build (`next build`).
3. `npm run lint` — eslint step. The `lint` script is being added in
   parallel on the webapp track; this CI step is already in place and will
   turn green as soon as the script lands.

## Job: `integration` (integration-daily.yml)

Runs nightly at 12:00 UTC and on manual dispatch (`workflow_dispatch`).
The daily cron is isolated from the PR flow so a push never cancels an
in-flight nightly run (different concurrency groups).

1. `uv sync --locked --extra dev --extra backend` — same environment as the
   fast jobs.
2. Browser binaries for the stealth orchestrator's fallbacks:
   - `python -m patchright install-deps chromium` (system libraries)
   - `python -m patchright install chromium` (chromium binary)
   - `python -m camoufox fetch` (Camoufox, a stealth Firefox build)
   - apt packages for Firefox-family runtime libs on the headless runner
3. `pytest tests/ -m integration -q` — only the tests explicitly marked
   `integration` (currently: the real API search in `test_api_search.py`
   and three real FlixBus cases). `timeout-minutes: 30` because this hits
   the real network through the scrapers; a single red daily run does not
   block merges.

### `e2e` job — intentionally not enabled

`tests/test_e2e_browser.py` is a script-style browser test that drives the
Next.js frontend (`webapp/`) against `http://localhost:3000` while the
backend API is up. It is **not** marked `integration`, and running it
on CI would need a Node.js toolchain, `npm ci` in `webapp/`,
both servers started, and dev-server stabilization — a pipeline with no
current value. It is documented as a commented-out job inside
`integration-daily.yml`; re-enable it only when that pipeline is built.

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
```

## Dependabot

Weekly checks:

- **pip** — `pyproject.toml` (core deps + the `backend` extra: fastapi,
  uvicorn, requests, beautifulsoup4). The locked core env (`uv.lock`) is
  not covered by the pip ecosystem; add a `uv` ecosystem entry to
  `dependabot.yml` if Dependabot's uv support is enabled later.
- **npm** — `webapp/package-lock.json` (Next.js frontend).
- **github-actions** — keeps `actions/checkout`, `actions/setup-uv`,
  `actions/setup-node` current; also the expected source for SHA-pinned
  action versions once we move off the `@vN` tags.
