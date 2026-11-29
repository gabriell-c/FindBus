# FindBus — CI

GitHub Actions pipelines for FindBus. Files:

| File | Triggers | Purpose |
|---|---|---|
| `.github/workflows/ci.yml` | push / PR to `main` | Fast gates: lint + no-network test suite |
| `.github/workflows/integration-daily.yml` | daily cron (`0 12 * * *` UTC) + manual dispatch | Real-network tests (`-m integration`) |
| `.github/dependabot.yml` | weekly | Dependency updates (pip + github-actions) |

## Design principles

- **One Python version (3.13).** The repo requires `>=3.11`; a matrix buys nothing and burns minutes.
- **Locked dependencies.** `uv sync --locked` installs exactly what `uv.lock` pins; the job fails if the lock file is out of sync with `pyproject.toml`. Backend-only deps (`fastapi`, `uvicorn`, …) live in `requirements.txt` and are installed on top with `uv pip install -r requirements.txt`.
- **No `continue-on-error`.** A failed gate fails the run.
- **Cheap by default.** No unnecessary matrix; uv's cache (keyed on `uv.lock`) makes installs fast; the nightly integration job is the only one allowed to be slow (`timeout-minutes: 30`, network included).

## Job: `fast` (ci.yml)

Runs on every push/PR to `main` (in-flight runs on the same ref are
cancelled by newer pushes):

1. `uv sync --locked --extra dev` — locked env + dev extras (pytest, ruff, black).
2. `uv pip install -r requirements.txt` — backend deps. Needed even at
   collection time: `tests/test_api_search.py` imports `fastapi` (the test
   itself is marker-excluded from the fast suite, but pytest still imports
   the module).
3. **Lint gate (narrowed):** `ruff check src/ tests/ --select "E9,F821,F63"`
   — syntax/runtime errors, undefined names, invalid comparisons. This is
   deliberately a correctness-only subset: the repo has no `[tool.ruff]`
   config yet and the full default rule set reports ~400 pre-existing
   style violations (UP/I001/F401/…). Once a project-wide ruff config is
   adopted (or `ruff check --fix` is committed), remove the `--select` and
   let ruff use the repo configuration.
4. **Fast test suite:**
   `pytest tests/ -q --ignore=tests/test_e2e.py --ignore=tests/test_e2e_browser.py`
   — everything except real-network tests (excluded by the
   `-m 'not integration'` addopt in `pyproject.toml`) and the manual e2e
   scripts. ~120 tests, seconds on a runner.

## Job: `integration` (integration-daily.yml)

Runs nightly at 12:00 UTC and on manual dispatch (`workflow_dispatch`).
The daily cron is isolated from the PR flow so a push never cancels an
in-flight nightly run (different concurrency groups).

1. Same environment setup as `fast`.
2. Browser binaries for the stealth orchestrator's fallbacks:
   - `python -m patchright install-deps chromium` (system libraries)
   - `python -m patchright install chromium` (chromium binary)
   - `python -m camoufox fetch` (Camoufox, a stealth Firefox build)
   - apt packages for Firefox-family runtime libs on the headless runner
3. `pytest tests/ -m integration -q` — only the tests explicitly marked
   `integration` (currently: the real API search in `test_api_search.py` and
   three real FlixBus cases). `timeout-minutes: 30` because this hits the
   real network through the scrapers; a single red daily run does not
   block merges.

### `e2e` job — intentionally not enabled

`tests/test_e2e_browser.py` is a script-style browser test that drives the
Next.js frontend (`frontend_next/`) against `http://localhost:3000` while
the backend API is up. It is **not** marked `integration`, and running it
on CI would need a Node.js toolchain, `npm install` in `frontend_next/`,
both servers started, and dev-server stabilization — a pipeline with no
current value. It is documented as a commented-out job inside
`integration-daily.yml`; re-enable it only when that pipeline is built.

## Local equivalents

```bash
# 1. Environment (mirrors the CI setup)
uv sync --locked --extra dev
uv pip install -r requirements.txt

# 2. Lint gate (same narrowed subset CI enforces)
uv run ruff check src/ tests/ --select "E9,F821,F63"

# 3. Fast suite
uv run pytest tests/ -q --ignore=tests/test_e2e.py --ignore=tests/test_e2e_browser.py

# 4. Integration suite (needs network; browsers optional but recommended)
uv run python -m patchright install chromium   # if available locally
uv run python -m camoufox fetch
uv run pytest tests/ -m integration -q
```

## Dependabot

Weekly checks:

- **pip** — `requirements.txt` (backend-only deps). The locked core env
  (`uv.lock`) is not covered by the pip ecosystem; add a `uv` ecosystem
  entry to `dependabot.yml` if Dependabot's uv support is enabled later.
- **github-actions** — keeps `actions/checkout`, `actions/setup-uv` (and
  any future actions) current.
